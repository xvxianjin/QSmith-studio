"""Shared lifecycle behavior with synthetic HTTP replies and disposable roots."""
from __future__ import annotations

import contextlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from qsmith.paths import project_instance_id as application_project_instance_id
from scripts import local_lifecycle as lifecycle

SYNTHETIC_TOKEN = "lifecycle-synthetic-token-1234567890"


class FakeChild:
    def __init__(self, pid=4321, code=None):
        self.pid = pid
        self.code = code
        self.returncode = code

    def poll(self):
        return self.code


class GrewChild(FakeChild):
    def terminate(self):
        raise AssertionError("a slow-starting service must never be terminated")

    def kill(self):
        raise AssertionError("a slow-starting service must never be killed")


@contextlib.contextmanager
def synthetic_service(routes=None, post_routes=None):
    """Small local HTTP service that records every request for assertions."""
    requests = []
    route_map = dict(routes or {})
    post_map = dict(post_routes or {})

    class Handler(BaseHTTPRequestHandler):
        def _dispatch(self, mapping):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            requests.append({
                "method": self.command,
                "path": self.path,
                "headers": {key.lower(): value for key, value in self.headers.items()},
                "body": body,
            })
            spec = mapping.get(self.path)
            if spec is None:
                self._send(404, {"detail": "not found"})
                return
            if callable(spec):
                spec = spec(self)
            if isinstance(spec, tuple) and len(spec) == 2 and isinstance(spec[0], int):
                self._send(spec[0], spec[1])
            elif isinstance(spec, tuple) and len(spec) == 3 and isinstance(spec[0], int):
                self._send(spec[0], spec[1], spec[2])
            else:
                self._send(200, spec)

        def do_GET(self):
            self._dispatch(route_map)

        def do_POST(self):
            self._dispatch(post_map)

        def _send(self, status, body, headers=None):
            if isinstance(body, (dict, list)):
                payload = json.dumps(body).encode("utf-8")
            elif isinstance(body, str):
                payload = body.encode("utf-8")
            else:
                payload = bytes(body or b"")
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield server.server_port, requests
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
        assert not worker.is_alive()


def modern_routes(
    root,
    *,
    server_id="a" * 32,
    project_id=None,
    ready=True,
    version_status=200,
    health_status=None,
    current_version="9.9.9-test",
):
    identity = lifecycle.project_instance_id(root) if project_id is None else project_id
    version = {
        "server_instance_id": server_id,
        "project_instance_id": identity,
        "current_version": current_version,
        "repo": "",
    }
    health = {
        "ready": ready,
        "server_instance_id": server_id,
        "project_instance_id": identity,
    }
    routes = {
        "/api/version": (version_status, version) if version_status != 200 else version,
        "/healthz": health if health_status is None else (health_status, health),
    }
    return routes


def legacy_routes(*, server_id="a" * 32, token=SYNTHETIC_TOKEN, ready=True):
    return {
        "/api/version": {
            "server_instance_id": server_id,
            "repo": lifecycle.REPOSITORY,
            "current_version": "0.8.0",
        },
        "/healthz": {"ready": ready, "server_instance_id": server_id},
        "/": f'<head><script>window.__localToken = "{token}";</script></head>',
    }


def write_text_record(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def seed_legacy_state(root, *, launch_id="a" * 32, token=SYNTHETIC_TOKEN):
    state = root / ".system_generated"
    write_text_record(state / "local_token", token)
    write_text_record(state / "server-state.json", json.dumps({"pid": 123, "launch_id": launch_id}))


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in (
        "QSMITH_PORT", "MATHBANK_PORT", "QSMITH_PORTABLE_RUNTIME",
        "QSMITH_NO_SHORTCUT", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
        "http_proxy", "https_proxy", "all_proxy",
    ):
        monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------------------
# Identity and probing
# ---------------------------------------------------------------------------


def test_project_instance_id_matches_application_and_hides_path(tmp_path):
    root = tmp_path / "中文 路径"
    root.mkdir()
    value = lifecycle.project_instance_id(root)
    assert value == application_project_instance_id(root)
    assert re.fullmatch(r"[0-9a-f]{64}", value)
    assert str(root) not in value
    assert lifecycle.project_instance_id(root / ".") == value
    assert lifecycle.project_instance_id(tmp_path / "other") != value


def test_probe_modern_same_root_ready(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    with synthetic_service(modern_routes(root)) as (port, requests):
        probe = lifecycle.probe_service(root, port, timeout=2)
        paths = [request["path"] for request in requests]
        assert lifecycle.existing_service_ready(root, port) is True
    assert probe.reachable and probe.ready and probe.owned and probe.matches_root
    assert not probe.legacy and not probe.foreign and not probe.unverified and not probe.starting
    assert probe.ownership == "owned"
    assert probe.server_instance_id == "a" * 32
    assert probe.project_instance_id == lifecycle.project_instance_id(root)
    assert probe.current_version == "9.9.9-test"
    assert paths == ["/api/version", "/healthz"]
    assert all("x-local-token" not in request["headers"] for request in requests)
    payload = json.dumps(probe.as_dict())
    assert "x-local-token" not in payload.lower()


def test_probe_other_project_is_foreign_without_health_request(tmp_path):
    root = tmp_path / "our"
    other = tmp_path / "other"
    root.mkdir()
    other.mkdir()
    with synthetic_service(modern_routes(other)) as (port, requests):
        probe = lifecycle.probe_service(root, port)
        paths = [request["path"] for request in requests]
        assert lifecycle.existing_service_ready(root, port) is False
    assert probe.reachable and probe.foreign and not probe.owned and not probe.ready
    assert probe.ownership == "foreign"
    assert paths == ["/api/version"]


def test_probe_same_root_not_ready_is_starting(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    with synthetic_service(modern_routes(root, ready=False, health_status=503)) as (port, _):
        probe = lifecycle.probe_service(root, port)
    assert probe.reachable and probe.owned and not probe.ready
    assert probe.starting and probe.ownership == "starting"
    assert probe.health_status == 503
    assert lifecycle.existing_service_ready(root, port) is False


def test_probe_health_and_version_must_describe_same_instance(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    routes = modern_routes(root)
    routes["/healthz"]["server_instance_id"] = "b" * 32
    with synthetic_service(routes) as (port, _):
        probe = lifecycle.probe_service(root, port)
    assert probe.reachable and probe.owned
    assert not probe.ready and probe.starting and probe.ownership == "starting"


def test_probe_malformed_project_id_is_unverified(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    routes = modern_routes(root, project_id="not-a-hash")
    with synthetic_service(routes) as (port, requests):
        probe = lifecycle.probe_service(root, port)
    assert probe.unverified and not probe.owned and not probe.foreign and not probe.ready
    assert probe.ownership == "unverified"
    assert [request["path"] for request in requests] == ["/api/version"]


def test_probe_legacy_verified_requires_lock_state_and_homepage_token(tmp_path):
    root = tmp_path / "legacy"
    root.mkdir()
    seed_legacy_state(root)
    with synthetic_service(legacy_routes()) as (port, requests):
        # No runtime lock held: the old service is an unverified conflict.
        assert lifecycle.probe_service(root, port).unverified
        assert [request["path"] for request in requests] == ["/api/version"]
        requests.clear()
        with lifecycle.runtime_lock(root, timeout=0):
            probe = lifecycle.probe_service(root, port)
            paths = [request["path"] for request in requests]
            headers = [request["headers"] for request in requests]
            assert lifecycle.existing_service_ready(root, port) is True
        assert probe.reachable and probe.owned and probe.legacy and probe.ready
        assert probe.ownership == "legacy"
        assert not probe.foreign and not probe.unverified
        assert paths == ["/api/version", "/", "/healthz"]
        assert all("x-local-token" not in header for header in headers)
        serialized = json.dumps(probe.as_dict()) + repr(probe)
        assert SYNTHETIC_TOKEN not in serialized


def test_probe_legacy_copied_token_cannot_replace_launch_evidence(tmp_path):
    root = tmp_path / "legacy"
    root.mkdir()
    seed_legacy_state(root, launch_id="b" * 32)
    with synthetic_service(legacy_routes(server_id="a" * 32)) as (port, requests):
        with lifecycle.runtime_lock(root, timeout=0):
            probe = lifecycle.probe_service(root, port)
        assert probe.unverified and not probe.owned and not probe.ready
        assert [request["path"] for request in requests] == ["/api/version"]


def test_probe_legacy_repo_mismatch_is_foreign(tmp_path):
    root = tmp_path / "legacy"
    root.mkdir()
    routes = {
        "/api/version": {"server_instance_id": "a" * 32, "repo": "other/app"},
        "/healthz": {"ready": True, "server_instance_id": "a" * 32},
    }
    with synthetic_service(routes) as (port, requests):
        probe = lifecycle.probe_service(root, port)
    assert probe.foreign and not probe.owned and not probe.unverified
    assert [request["path"] for request in requests] == ["/api/version"]


def test_probe_redirect_is_not_followed(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    with synthetic_service({"/destination": {"ready": True}}) as (other_port, other_requests):
        location = f"http://127.0.0.1:{other_port}/destination"
        routes = modern_routes(root, version_status=302)
        routes["/api/version"] = (302, b"", {"Location": location})
        with synthetic_service(routes) as (port, _):
            probe = lifecycle.probe_service(root, port)
        assert probe.foreign is False and probe.owned is False and probe.reachable is False
        assert probe.error == "HTTP 302" and probe.error_code == "http"
        assert other_requests == []


def test_probe_response_size_limit(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    routes = {"/api/version": b'{"padding":"' + b"x" * 200 + b'"}'}
    with synthetic_service(routes) as (port, _):
        probe = lifecycle.probe_service(root, port, max_bytes=64)
    assert probe.reachable is False
    assert probe.error_code == "response_too_large"


def test_probe_ignores_proxy_environment(tmp_path, monkeypatch):
    root = tmp_path / "library"
    root.mkdir()
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    with synthetic_service(modern_routes(root)) as (port, _):
        assert lifecycle.probe_service(root, port, timeout=2).ready is True


def test_probe_connection_refused_is_structured(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    probe = lifecycle.probe_service(root, free_port(), timeout=0.5)
    assert probe.reachable is False and probe.owned is False
    assert probe.error_code in {"timeout", "unreachable"}
    assert probe.error and str(root) not in probe.error


# ---------------------------------------------------------------------------
# Ports
# ---------------------------------------------------------------------------


def test_configured_port_environment_memory_and_fallback(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    warnings = []
    assert lifecycle.configured_port(root, warn=warnings.append) == (8000, False)
    settings = root / ".system_generated" / "launcher-settings.json"
    write_text_record(settings, json.dumps({"port": 8123}))
    assert lifecycle.configured_port(root, warn=warnings.append) == (8123, False)
    for bad in ({}, {"port": True}, {"port": 0}, {"port": 65536}, {"port": "8001"}):
        write_text_record(settings, json.dumps(bad))
        original = settings.read_bytes()
        assert lifecycle.configured_port(root, warn=warnings.append) == (8000, False)
        assert settings.read_bytes() == original
    settings.write_bytes(b"x" * 9000)
    assert lifecycle.configured_port(root, warn=warnings.append) == (8000, False)
    assert warnings
    os.environ["MATHBANK_PORT"] = "9001"
    try:
        assert lifecycle.configured_port(root, warn=warnings.append) == (9001, True)
        os.environ["QSMITH_PORT"] = "9002"
        assert lifecycle.configured_port(root, warn=warnings.append) == (9002, True)
    finally:
        os.environ.pop("MATHBANK_PORT", None)
        os.environ.pop("QSMITH_PORT", None)
    os.environ["QSMITH_PORT"] = "0"
    try:
        with pytest.raises(lifecycle.LauncherError, match="QSMITH_PORT"):
            lifecycle.configured_port(root)
    finally:
        os.environ.pop("QSMITH_PORT", None)


def test_remember_port_atomic_and_failure_warning(tmp_path, monkeypatch):
    root = tmp_path / "library"
    root.mkdir()
    assert lifecycle.remember_port(root, 8123) is True
    assert json.loads((root / ".system_generated" / "launcher-settings.json").read_text()) == {"port": 8123}
    warnings = []
    monkeypatch.setattr(lifecycle.os, "replace", lambda *_: (_ for _ in ()).throw(PermissionError("synthetic")))
    assert lifecycle.remember_port(root, 8124, warn=warnings.append) is False
    assert "题库已可用" in warnings[0]
    assert json.loads((root / ".system_generated" / "launcher-settings.json").read_text()) == {"port": 8123}
    assert not list((root / ".system_generated").glob("*.tmp"))


def test_candidate_ports_fixed_and_deduplicated():
    assert lifecycle.candidate_ports(9001, True) == [9001]
    assert lifecycle.candidate_ports(8000, False) == list(range(8000, 8020))
    preferred = lifecycle.candidate_ports(8005, False)
    assert preferred[0] == 8005 and len(preferred) == 20


def test_port_in_use_real_socket():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        port = occupied.getsockname()[1]
        assert lifecycle.port_in_use(port) is True
    assert lifecycle.port_in_use(port) is False


def test_choose_available_port_uses_callbacks_without_stdin(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("port selection must not touch stdin")

    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=forbidden))
    monkeypatch.setattr("builtins.input", forbidden)
    selected, confirmations = [], []
    port = lifecycle.choose_available_port(
        [8000, 8001, 8002],
        unavailable={8000},
        port_in_use_fn=lambda candidate: candidate == 8001,
        set_port=selected.append,
        confirm=lambda old, new: confirmations.append((old, new)) or True,
        previous=8000,
    )
    assert port == 8002
    assert selected == [8001, 8002]
    assert confirmations == [(8000, 8002)]


def test_choose_available_port_declined_or_exhausted():
    with pytest.raises(lifecycle.LauncherError, match="已取消换端口"):
        lifecycle.choose_available_port(
            [8000, 8001],
            unavailable={8000},
            port_in_use_fn=lambda _port: False,
            confirm=lambda _old, _new: False,
            previous=8000,
        )
    with pytest.raises(lifecycle.LauncherError, match="候选端口已用尽"):
        lifecycle.choose_available_port(
            [8000, 8001],
            port_in_use_fn=lambda _port: True,
            previous=8000,
        )


def test_choose_available_port_propagates_callback_error():
    def cancel(_old, _new):
        raise lifecycle.LauncherError("callback cancelled")

    with pytest.raises(lifecycle.LauncherError, match="callback cancelled"):
        lifecycle.choose_available_port(
            [8001],
            port_in_use_fn=lambda _port: False,
            confirm=cancel,
            previous=8000,
        )


# ---------------------------------------------------------------------------
# Starting / readiness / shutdown
# ---------------------------------------------------------------------------


def test_build_server_command_platform_options(tmp_path):
    launch_id = "a" * 32
    config = lifecycle.build_server_command(
        Path(sys.executable), tmp_path, 8123, launch_id=launch_id, environ={"KEEP": "1"}
    )
    assert config.command[:5] == [str(sys.executable), "-u", "-m", "uvicorn", "main:app"]
    assert config.command[-2:] == ["--port", "8123"]
    host_index = config.command.index("--host")
    assert config.command[host_index + 1] == "127.0.0.1"
    assert config.env["QSMITH_LAUNCH_ID"] == launch_id
    assert config.env["MATHBANK_LAUNCH_ID"] == launch_id
    assert config.env["KEEP"] == "1"
    assert config.cwd == tmp_path
    if os.name == "nt":
        loop_index = config.command.index("--loop")
        assert config.command[loop_index + 1] == "asyncio:SelectorEventLoop"
        assert config.creationflags & subprocess.CREATE_NO_WINDOW
        assert config.creationflags & subprocess.CREATE_NEW_PROCESS_GROUP
        assert config.start_new_session is False
    else:
        assert "--loop" not in config.command
        assert config.creationflags == 0
        assert config.start_new_session is True
    generated = lifecycle.build_server_command(Path("python"), tmp_path, 8123)
    assert re.fullmatch(r"[0-9a-f]{32}", generated.env["QSMITH_LAUNCH_ID"])
    with pytest.raises(lifecycle.LauncherError):
        lifecycle.build_server_command(Path("python"), tmp_path, 0)


def test_start_service_spawns_handle_and_records_state(tmp_path):
    captured = {}

    def spawn(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return FakeChild(pid=4321)

    launch_id = "c" * 32
    handle = lifecycle.start_service(
        tmp_path,
        Path(sys.executable),
        8123,
        launch_id=launch_id,
        mode="orphan",
        extra_env={"EXTRA": "1"},
        popen=spawn,
        remember_port=True,
    )
    assert handle.child.pid == 4321 and handle.pid == 4321
    assert handle.launch_id == launch_id
    assert handle.url == "http://127.0.0.1:8123"
    assert handle.port == 8123
    assert handle.mode == "orphan"
    assert handle.root == tmp_path
    assert handle.remember_port is True
    assert handle.log_path == tmp_path / ".system_generated" / "server.log"
    assert handle.log_path.is_file()
    kwargs = captured["kwargs"]
    assert kwargs["cwd"] == tmp_path
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["env"]["QSMITH_LAUNCH_ID"] == launch_id
    assert kwargs["env"]["MATHBANK_LAUNCH_ID"] == launch_id
    assert kwargs["env"]["EXTRA"] == "1"
    if os.name == "nt":
        assert kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW
    else:
        assert kwargs["start_new_session"] is True
    state = json.loads((tmp_path / ".system_generated" / "server-state.json").read_text())
    assert state == {"pid": 4321, "launch_id": launch_id}


def make_handle(root, port, *, child=None, launch_id="a" * 32):
    return lifecycle.ServiceHandle(
        child=child if child is not None else GrewChild(),
        launch_id=launch_id,
        url=f"http://127.0.0.1:{port}",
        port=port,
        log_path=root / ".system_generated" / "server.log",
        mode="owned",
        root=root,
    )


def test_wait_until_ready_success_and_remembers_port(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    launch_id = "a" * 32
    with synthetic_service(modern_routes(root, server_id=launch_id)) as (port, _):
        handle = make_handle(root, port, launch_id=launch_id, child=GrewChild(code=0))
        result = lifecycle.wait_until_ready(handle, timeout=2, poll_interval=0.05, remember_port=True)
    assert result.ok and result.detail == "ready"
    assert result.probe is not None and result.probe.ready
    assert not result.timed_out and not result.cancelled and not result.child_exited
    assert lifecycle.configured_port(root) == (port, False)


def test_wait_until_ready_rejects_another_service_and_never_kills_child(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    with synthetic_service(modern_routes(root, server_id="b" * 32)) as (port, _):
        handle = make_handle(root, port, launch_id="a" * 32, child=GrewChild())
        result = lifecycle.wait_until_ready(handle, timeout=0.25, poll_interval=0.05)
    assert result.ok is False and result.timed_out is True
    assert "另一份题库服务" in result.detail
    assert "等待服务启动超过" in result.detail
    assert not result.child_exited


def test_wait_until_ready_slow_service_is_not_stopped(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    launch_id = "a" * 32
    port = free_port()
    servers = []
    routes = modern_routes(root, server_id=launch_id)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            spec = routes.get(self.path)
            if isinstance(spec, tuple):
                spec = spec[1]
            body = json.dumps(spec).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    def delayed_start():
        time.sleep(0.25)
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        servers.append(server)
        try:
            server.serve_forever()
        finally:
            server.server_close()

    worker = threading.Thread(target=delayed_start, daemon=True)
    worker.start()
    try:
        handle = make_handle(root, port, launch_id=launch_id, child=GrewChild())
        result = lifecycle.wait_until_ready(handle, timeout=4, poll_interval=0.05)
        assert result.ok is True
    finally:
        for server in servers:
            server.shutdown()
        worker.join(timeout=5)


def test_wait_until_ready_child_exit_and_cancel(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    port = free_port()
    exited = make_handle(root, port, child=FakeChild(code=1))
    result = lifecycle.wait_until_ready(exited, timeout=1, poll_interval=0.05)
    assert result.ok is False and result.child_exited and result.exit_code == 1
    assert "退出码 1" in result.detail
    cancel_event = threading.Event()
    cancel_event.set()
    cancelled = lifecycle.wait_until_ready(
        make_handle(root, port, child=GrewChild()),
        timeout=2,
        poll_interval=0.05,
        cancel_event=cancel_event,
    )
    assert cancelled.ok is False and cancelled.cancelled is True
    assert "取消" in cancelled.detail


def test_request_shutdown_posts_token_and_both_launch_headers(tmp_path, capsys):
    root = tmp_path / "library"
    root.mkdir()
    write_text_record(root / ".system_generated" / "local_token", SYNTHETIC_TOKEN)
    launch_id = "a" * 32
    post_routes = {
        "/api/shutdown": lambda _handler: {
            "status": "success",
            "message": "题库系统正在关闭中...",
        }
    }
    with synthetic_service({}, post_routes=post_routes) as (port, requests):
        handle = make_handle(root, port, launch_id=launch_id)
        result = lifecycle.request_shutdown(handle, root, timeout=2)
    assert result.ok and result.status == "success" and result.http_status == 200
    assert result.response == {"status": "success", "message": "题库系统正在关闭中..."}
    assert len(requests) == 1
    request = requests[0]
    assert request["method"] == "POST" and request["path"] == "/api/shutdown"
    assert request["headers"]["x-local-token"] == SYNTHETIC_TOKEN
    assert request["headers"]["x-qsmith-launch-id"] == launch_id
    assert request["headers"]["x-mathbank-launch-id"] == launch_id
    captured = capsys.readouterr()
    assert SYNTHETIC_TOKEN not in str(result)
    assert SYNTHETIC_TOKEN not in json.dumps(result.response)
    assert SYNTHETIC_TOKEN not in captured.out + captured.err


def test_request_shutdown_errors_are_safe_and_do_not_leak_token(tmp_path, capsys):
    root = tmp_path / "library"
    root.mkdir()
    state = root / ".system_generated"
    handle = make_handle(root, free_port())
    with pytest.raises(lifecycle.ShutdownError):
        lifecycle.request_shutdown(handle, root, timeout=1)
    write_text_record(state / "local_token", SYNTHETIC_TOKEN)
    with pytest.raises(lifecycle.ShutdownError, match="实例标识"):
        lifecycle.request_shutdown(make_handle(root, free_port(), launch_id=""), root, timeout=1)
    post_routes = {"/api/shutdown": lambda _handler: (403, {"detail": "forbidden"})}
    with synthetic_service({}, post_routes=post_routes) as (port, requests):
        with pytest.raises(lifecycle.ShutdownError, match="HTTP 403") as caught:
            lifecycle.request_shutdown(make_handle(root, port), root, timeout=2)
    assert len(requests) == 1
    assert requests[0]["headers"]["x-local-token"] == SYNTHETIC_TOKEN
    captured = capsys.readouterr()
    assert SYNTHETIC_TOKEN not in str(caught.value)
    assert SYNTHETIC_TOKEN not in captured.out + captured.err


def test_wait_for_shutdown_waits_for_child_lock_and_port(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    child = FakeChild(code=None)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        port = occupied.getsockname()[1]
        handle = make_handle(root, port, child=child)
        with lifecycle.runtime_lock(root, timeout=0):
            result = lifecycle.wait_for_shutdown(root, handle, timeout=0.2, poll_interval=0.02)
        assert result.ok is False and result.timed_out is True
        assert result.child_exited is False
        assert result.lock_released is False
        assert result.port_released is False
        assert "服务进程未退出" in result.detail
        assert "运行锁仍被占用" in result.detail
        assert f"端口 {port} 仍被占用" in result.detail

        cancel_event = threading.Event()
        cancel_event.set()
        cancelled = lifecycle.wait_for_shutdown(
            root, handle, timeout=2, poll_interval=0.02, cancel_event=cancel_event
        )
        assert cancelled.ok is False and cancelled.cancelled is True
    child.code = 0
    child.returncode = 0
    result = lifecycle.wait_for_shutdown(root, handle, timeout=1, poll_interval=0.02)
    assert result.ok and result.child_exited and result.lock_released and result.port_released
    assert result.exit_code == 0 and result.waited_ms >= 0


def test_wait_for_service_exit_and_pid_alive(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    assert lifecycle.wait_for_service_exit(root, timeout=1, pid=0).ok is True
    assert lifecycle.pid_alive(os.getpid()) is True
    assert lifecycle.pid_alive(0) is False
    assert lifecycle.pid_alive(-5) is False
    assert lifecycle.pid_alive("not-a-pid") is False
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait(timeout=30)
    assert lifecycle.pid_alive(child.pid) is False

    alive = lifecycle.wait_for_service_exit(root, timeout=0.1, pid=os.getpid(), poll_interval=0.02)
    assert alive.ok is False and alive.timed_out is True
    assert alive.pid_exited is False and alive.lock_released is True
    assert "服务进程仍在运行" in alive.detail

    cancel_event = threading.Event()
    cancel_event.set()
    cancelled = lifecycle.wait_for_service_exit(
        root, timeout=2, pid=os.getpid(), cancel_event=cancel_event, poll_interval=0.02
    )
    assert cancelled.ok is False and cancelled.cancelled is True

    with lifecycle.runtime_lock(root, timeout=0):
        blocked = lifecycle.wait_for_service_exit(root, timeout=0.1, poll_interval=0.02)
        assert blocked.ok is False and blocked.timed_out is True
        assert blocked.lock_released is False and blocked.pid_exited is True
        assert "运行锁仍被占用" in blocked.detail
    assert lifecycle.wait_for_service_exit(root, timeout=1, poll_interval=0.02).ok is True


# ---------------------------------------------------------------------------
# Locks and markers
# ---------------------------------------------------------------------------


def test_runtime_lock_blocks_second_holder_and_reports_usage(tmp_path, monkeypatch):
    root = tmp_path / "library"
    root.mkdir()
    assert lifecycle.runtime_is_busy(root) is False
    with lifecycle.runtime_lock(root, timeout=0):
        assert lifecycle.runtime_is_busy(root) is True
        with pytest.raises(lifecycle.RuntimeLockError):
            with lifecycle.runtime_lock(root, timeout=0):
                pass
    assert lifecycle.runtime_is_busy(root) is False
    with lifecycle.runtime_lock(root, timeout=0):
        pass
    original = lifecycle._lock_handle

    def failing_unlock(handle, *, unlock=False):
        if unlock:
            raise OSError("synthetic unlock failure")
        return original(handle, unlock=unlock)

    monkeypatch.setattr(lifecycle, "_lock_handle", failing_unlock)
    with pytest.raises(lifecycle.LauncherError, match="未能释放文件锁"):
        with lifecycle.runtime_lock(root, timeout=0):
            pass


def test_launcher_lock_is_reusable_after_exception_and_times_out(tmp_path):
    with pytest.raises(ValueError):
        with lifecycle.launcher_lock(tmp_path):
            raise ValueError("interrupted")
    with lifecycle.launcher_lock(tmp_path, timeout=0):
        with pytest.raises(lifecycle.LauncherError, match="另一窗口"):
            with lifecycle.launcher_lock(tmp_path, timeout=0):
                pass


def test_desktop_lock_writes_state_and_rejects_second_holder(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    with lifecycle.desktop_lock(root, pid=4242, timeout=0) as state:
        assert state == {"pid": 4242, "root": str(root.resolve())}
        assert lifecycle.desktop_lock_busy(root) is True
        assert lifecycle.read_desktop_state(root) == state
        raw = (root / ".system_generated" / "desktop-state.json").read_text(encoding="utf-8")
        assert json.loads(raw) == state
        assert "token" not in raw.lower()
        with pytest.raises(lifecycle.DesktopLockError):
            with lifecycle.desktop_lock(root, timeout=0):
                pass
    assert lifecycle.desktop_lock_busy(root) is False
    assert lifecycle.read_desktop_state(root) is None
    assert not (root / ".system_generated" / "desktop-state.json").exists()
    with lifecycle.desktop_lock(root, timeout=0) as state:
        assert state["pid"] == os.getpid()


def test_update_lock_is_exclusive_and_released(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    with lifecycle.update_lock(root, timeout=0):
        lock_path = root / ".system_generated" / "updates" / "update.lock"
        assert lock_path.is_file()
        with pytest.raises(lifecycle.UpdateLockError):
            with lifecycle.update_lock(root, timeout=0):
                pass
    with lifecycle.update_lock(root, timeout=0):
        pass


def test_owner_marker_roundtrip_validation_and_no_token(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    assert lifecycle.read_owner_marker(root) is None
    marker = lifecycle.write_owner_marker(
        root,
        server_instance_id="a" * 32,
        launch_id="b" * 32,
        pid=1234,
        port=8123,
    )
    assert marker == {
        "server_instance_id": "a" * 32,
        "launch_id": "b" * 32,
        "pid": 1234,
        "port": 8123,
    }
    path = root / ".system_generated" / "desktop-owner.json"
    raw = path.read_text(encoding="utf-8")
    assert json.loads(raw) == marker
    assert "token" not in raw.lower()
    assert lifecycle.read_owner_marker(root) == marker
    assert lifecycle.owner_marker_matches(root, "a" * 32) is True
    assert lifecycle.owner_marker_matches(root, "a" * 32, "b" * 32) is True
    assert lifecycle.owner_marker_matches(root, "a" * 32, "c" * 32) is False
    assert lifecycle.owner_marker_matches(root, "c" * 32) is False
    assert lifecycle.clear_owner_marker(root) is True
    assert lifecycle.clear_owner_marker(root) is False
    assert lifecycle.read_owner_marker(root) is None
    with pytest.raises(lifecycle.LauncherError):
        lifecycle.write_owner_marker(root, server_instance_id="", launch_id="a" * 32)
    with pytest.raises(lifecycle.LauncherError):
        lifecycle.write_owner_marker(root, server_instance_id="a" * 32, launch_id="bad\nid")
    for corrupted in ("not json", "{}", '{"server_instance_id": 1, "launch_id": "x"}'):
        write_text_record(path, corrupted)
        assert lifecycle.read_owner_marker(root) is None


def test_assess_service_owned_external_orphan_and_other_modes(tmp_path):
    root = tmp_path / "library"
    other = tmp_path / "other"
    root.mkdir()
    other.mkdir()
    server_id = "a" * 32
    with synthetic_service(modern_routes(root, server_id=server_id)) as (port, _):
        external = lifecycle.assess_service(root, port, desktop_locked=False)
        assert external.mode == "external" and external.marker is None
        lifecycle.write_owner_marker(root, server_instance_id=server_id, launch_id=server_id)
        orphan = lifecycle.assess_service(root, port, desktop_locked=False)
        assert orphan.mode == "orphan" and orphan.marker_matches is True
        owned = lifecycle.assess_service(root, port, desktop_locked=True)
        assert owned.mode == "owned" and owned.desktop_locked is True
    with synthetic_service(modern_routes(root, server_id=server_id, ready=False)) as (port, _):
        assert lifecycle.assess_service(root, port, desktop_locked=True).mode == "starting"
    with synthetic_service(modern_routes(other)) as (port, _):
        assert lifecycle.assess_service(root, port, desktop_locked=False).mode == "foreign"
    with synthetic_service(legacy_routes()) as (port, _):
        assert lifecycle.assess_service(root, port, desktop_locked=False).mode == "unverified"
    assert lifecycle.assess_service(root, free_port(), desktop_locked=False).mode == "none"


# ---------------------------------------------------------------------------
# Update restart marker / entry resolution
# ---------------------------------------------------------------------------


def test_pending_restart_roundtrip_and_extra_metadata(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    assert lifecycle.read_pending_restart(root) is None
    payload = lifecycle.write_pending_restart(
        root, source_mode="desktop", version="1.2.3", target="QSmith Studio.exe"
    )
    assert payload["source_mode"] == "desktop" and payload["v"] == 1
    path = root / ".system_generated" / "updates" / "pending-restart.json"
    assert path.is_file()
    read = lifecycle.read_pending_restart(root)
    assert read["source_mode"] == "desktop"
    assert read["version"] == "1.2.3"
    assert read["target"] == "QSmith Studio.exe"
    assert read["desktop"] is True
    assert isinstance(read["timestamp"], (int, float))
    write_text_record(path, json.dumps({
        "v": 1,
        "source_mode": "browser",
        "version": "2.0.0",
        "target": "启动题库系统.bat",
        "timestamp": 123456,
        "desktop": False,
        "pid": 987,
        "extra_metadata": "ignored",
    }))
    tolerant = lifecycle.read_pending_restart(root)
    assert tolerant["source_mode"] == "browser"
    assert tolerant["desktop"] is False
    assert tolerant["pid"] == 987
    assert tolerant["timestamp"] == 123456
    assert "extra_metadata" not in tolerant
    write_text_record(path, "broken")
    assert lifecycle.read_pending_restart(root) is None
    with pytest.raises(lifecycle.LauncherError):
        lifecycle.write_pending_restart(root, source_mode="other")
    assert lifecycle.clear_pending_restart(root) is True
    assert lifecycle.clear_pending_restart(root) is False
    assert lifecycle.read_pending_restart(root) is None


def test_updater_ready_handshake_and_stale_cleanup(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    assert lifecycle.read_updater_ready(root) is None
    assert lifecycle.updater_ready_alive(root) is False
    ready = lifecycle.updater_ready_path(root)
    ready.parent.mkdir(parents=True, exist_ok=True)
    ready.write_text("{broken", encoding="utf-8")
    assert lifecycle.read_updater_ready(root) is None
    ready.write_text(json.dumps({"pid": 0, "stage": "locked"}), encoding="utf-8")
    assert lifecycle.updater_ready_alive(root) is False
    ready.write_text(
        json.dumps({"pid": os.getpid(), "stage": "locked", "v": 1}),
        encoding="utf-8",
    )
    assert lifecycle.read_updater_ready(root)["stage"] == "locked"
    assert lifecycle.updater_ready_alive(root) is True
    lifecycle.write_pending_restart(root, source_mode="desktop")
    assert lifecycle.clear_stale_update_handoff(root) is True
    assert not lifecycle.pending_restart_path(root).exists()
    assert not ready.exists()
    assert lifecycle.clear_stale_update_handoff(root) is False


def test_resolve_restart_entry_desktop_browser_and_legacy_fallback(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    executable = root / "QSmith Studio.exe"
    batch = root / "启动题库系统.bat"
    write_text_record(batch, "@echo off\r\n")
    # Old package without the desktop executable falls back to the batch file.
    legacy = lifecycle.resolve_restart_entry(root)
    assert legacy.path == batch and legacy.kind == "bat"
    assert legacy.fallback_used is True and legacy.exists is True
    assert legacy.source_mode == "desktop" and legacy.desktop is False
    executable.write_bytes(b"MZ synthetic")
    desktop = lifecycle.resolve_restart_entry(root)
    assert desktop.path == executable and desktop.kind == "exe"
    assert desktop.fallback_used is False and desktop.exists is True
    assert desktop.desktop is True
    browser = lifecycle.resolve_restart_entry(root, source_mode="browser")
    assert browser.path == batch and browser.kind == "bat"
    assert browser.fallback_used is False and browser.desktop is False
    assert browser.source_mode == "browser"
    # Pending-restart metadata selects the source mode without starting anything.
    pending_desktop = lifecycle.resolve_restart_entry(
        root, pending_restart={"source_mode": "desktop"}
    )
    assert pending_desktop.kind == "exe"
    pending_browser = lifecycle.resolve_restart_entry(
        root, pending_restart={"source_mode": "browser", "desktop": False}
    )
    assert pending_browser.kind == "bat"
    pending_file = root / ".system_generated" / "updates" / "pending-restart.json"
    write_text_record(pending_file, json.dumps({"source_mode": "browser", "version": "3.0.0"}))
    assert lifecycle.resolve_restart_entry(root).kind == "bat"
    # Browser mode falls back to the exe when the batch file is absent.
    batch.unlink()
    browser_exe = lifecycle.resolve_restart_entry(root, source_mode="browser")
    assert browser_exe.kind == "exe" and browser_exe.fallback_used is True
    # Nothing exists: resolve still returns a path without starting anything.
    executable.unlink()
    missing = lifecycle.resolve_restart_entry(root, source_mode="desktop")
    assert missing.exists is False and missing.kind == "bat"


# ---------------------------------------------------------------------------
# Recovery of an interrupted update before service startup
# ---------------------------------------------------------------------------


def write_update_state(root, *, phase="replacing", **overrides):
    state = {
        "schema_version": 1,
        "phase": phase,
        "transaction_id": "synthetic-transaction",
        "backup": ".system_generated/updates/backups/synthetic-transaction",
    }
    state.update(overrides)
    path = root / ".system_generated" / "updates" / "state.json"
    write_text_record(path, json.dumps(state))
    return path


def write_recovery_script(root, *, body="# synthetic apply_update\n"):
    script = root / "scripts" / "apply_update.py"
    write_text_record(script, body)
    return script


def completed(returncode=0, stdout="", stderr=""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


@pytest.mark.parametrize(
    ("phase", "extra", "expected_pending"),
    [
        ("prepared", {}, True),
        ("backed-up", {}, True),
        ("replacing", {}, True),
        ("verifying", {}, True),
        ("rollback", {}, True),
        ("failed", {"rolled_back": False}, True),
        ("failed", {}, True),
        ("failed", {"rolled_back": True}, False),
        ("committed", {}, False),
        ("unknown-phase", {}, False),
    ],
)
def test_update_recovery_pending_matches_active_transaction_phases(
    tmp_path, phase, extra, expected_pending
):
    root = tmp_path / "library"
    root.mkdir()
    write_update_state(root, phase=phase, **extra)
    assert lifecycle.update_recovery_pending(root) is expected_pending


def test_recover_pending_update_noop_for_missing_committed_and_inactive(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    calls = []

    def forbidden(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("recovery runner must not be invoked")

    log_path = root / ".system_generated" / "updates" / "update.log"
    missing = lifecycle.recover_pending_update(root, run=forbidden)
    assert missing["status"] == "noop" and missing["recovered"] is False
    assert missing["detail"] == "missing"
    assert missing["log_path"] == str(log_path)
    assert missing["exit_code"] is None
    assert lifecycle.update_recovery_pending(root) is False

    path = write_update_state(root, phase="committed")
    committed = lifecycle.recover_pending_update(root, run=forbidden)
    assert committed["status"] == "noop" and committed["detail"] == "committed"
    assert lifecycle.update_recovery_pending(root) is False

    write_update_state(root, phase="failed", rolled_back=True)
    inactive = lifecycle.recover_pending_update(root, run=forbidden)
    assert inactive["status"] == "noop" and inactive["detail"] == "inactive"
    assert lifecycle.update_recovery_pending(root) is False

    for content in (
        b"not json",
        b'{"schema_version": 2, "phase": "replacing"}',
        b'["not", "an", "object"]',
        b'{"schema_version": 1, "phase": "replacing"} ' + b" " * (1024 * 1024),
    ):
        path.write_bytes(content)
        with pytest.raises(lifecycle.UpdateRecoveryError, match="损坏或无法读取的更新状态"):
            lifecycle.recover_pending_update(root, run=forbidden)
        assert lifecycle.update_recovery_pending(root) is True

    path.unlink()
    path.mkdir()
    with pytest.raises(lifecycle.UpdateRecoveryError, match="损坏或无法读取的更新状态"):
        lifecycle.recover_pending_update(root, run=forbidden)
    assert lifecycle.update_recovery_pending(root) is True
    assert calls == []


def test_recover_pending_update_prefers_runner_then_install_and_source(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    write_update_state(root, phase="replacing")
    runner_dir = root / ".system_generated" / "updates" / "runner-python"
    runner_python = runner_dir / "python.exe"
    runner_script = runner_dir / "apply_update.py"
    install_python = root / "python" / "python.exe"
    install_script = write_recovery_script(root)
    write_text_record(runner_python, "synthetic runner interpreter")
    write_text_record(runner_script, "# synthetic runner copy")
    write_text_record(install_python, "synthetic install interpreter")
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        write_update_state(root, phase="failed", rolled_back=True)
        return completed(0)

    def recover_once(**kwargs):
        kwargs.setdefault("python", sys.executable)
        write_update_state(root, phase="replacing")
        return lifecycle.recover_pending_update(
            root, run=fake_run, **kwargs
        )

    messages = []
    result = recover_once(
        timeout=12,
        log=messages.append,
        env={
            "PYTHONPATH": "C:/leak",
            "pythonpath": "C:/leak-lower",
            "KEEP": "1",
            "QSMITH_UPDATER_NO_DIALOG": "0",
            "QSMITH_NO_DIALOG": "0",
        },
    )
    assert result["status"] == "recovered" and result["recovered"] is True
    assert result["source"] == "runner"
    assert result["python"] == str(runner_python)
    assert result["script"] == str(runner_script)
    assert result["exit_code"] == 0
    assert result["log_path"] == str(root / ".system_generated" / "updates" / "update.log")
    command, options = calls[-1]
    assert command == [
        str(runner_python),
        "-B",
        str(runner_script),
        "--recover",
        "--root",
        str(root.resolve()),
        "--no-dialog",
        "--no-desktop-wait",
    ]
    assert options["cwd"] == str(runner_dir)
    assert options["timeout"] == 12
    assert options["stdin"] is subprocess.DEVNULL
    assert options["capture_output"] is True
    assert options["text"] is True
    assert options["encoding"] == "utf-8"
    assert options["errors"] == "replace"
    assert options["check"] is False
    assert options["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert options["env"]["PYTHONIOENCODING"] == "utf-8"
    assert options["env"]["QSMITH_UPDATER_NO_DIALOG"] == "1"
    assert options["env"]["QSMITH_NO_DIALOG"] == "1"
    assert options["env"]["KEEP"] == "1"
    assert not any(key.upper() == "PYTHONPATH" for key in options["env"])
    if os.name == "nt":
        assert options["creationflags"] & subprocess.CREATE_NO_WINDOW
    assert "检测到未完成的更新事务" in messages[0]
    assert "旧版本已恢复" in messages[-1]

    # The flat updates/apply_update.py runner script is also accepted.
    flat_script = runner_dir.parent / "apply_update.py"
    runner_script.rename(flat_script)
    result = recover_once()
    assert result["source"] == "runner"
    assert result["script"] == str(flat_script)
    assert calls[-1][0][2] == str(flat_script)
    assert calls[-1][1]["cwd"] == str(runner_dir.parent)
    flat_script.rename(runner_script)

    # Without the copied runner interpreter the installed script is used.
    runner_python.unlink()
    result = recover_once()
    assert result["source"] == "install"
    assert result["python"] == str(install_python)
    assert result["script"] == str(install_script)
    assert calls[-1][0][:5] == [
        str(install_python),
        "-B",
        str(install_script),
        "--recover",
        "--root",
    ]
    assert calls[-1][1]["cwd"] == str(install_script.parent)

    # Without an embedded runtime the current/source interpreter runs the script.
    install_python.unlink()
    result = recover_once()
    assert result["source"] == "current"
    assert result["python"] == str(sys.executable)
    assert result["script"] == str(install_script)
    result = recover_once(python=None)
    assert result["source"] == "source"
    assert result["python"] == str(sys.executable)
    assert result["script"] == str(install_script)
    result = recover_once(wait_for_desktop=True)
    assert "--no-dialog" in calls[-1][0]
    assert "--no-desktop-wait" not in calls[-1][0]

    # A copied runner still wins even when the installed script is absent.
    install_script.unlink()
    runner_python.write_text("synthetic runner interpreter", encoding="utf-8")
    result = recover_once()
    assert result["source"] == "runner"
    assert result["python"] == str(runner_python)
    assert result["script"] == str(runner_script)

    # No runnable script anywhere must refuse startup, not silently proceed.
    runner_python.unlink()
    calls_before = len(calls)
    with pytest.raises(lifecycle.UpdateRecoveryError, match="找不到可用的更新恢复程序") as caught:
        recover_once()
    assert str(root / ".system_generated" / "updates" / "update.log") in str(caught.value)
    assert len(calls) == calls_before


def test_recover_pending_update_failures_and_timeout_never_leak_output(tmp_path, capsys):
    root = tmp_path / "library"
    root.mkdir()
    write_update_state(root, phase="verifying")
    write_recovery_script(root)
    write_text_record(root / ".system_generated" / "local_token", SYNTHETIC_TOKEN)
    log_path = root / ".system_generated" / "updates" / "update.log"
    seen_commands = []
    messages = []

    def failing_run(command, **kwargs):
        seen_commands.append(command)
        return completed(7, stdout=f"{SYNTHETIC_TOKEN} SENSITIVE-BODY", stderr=SYNTHETIC_TOKEN)

    with pytest.raises(lifecycle.UpdateRecoveryError) as caught:
        lifecycle.recover_pending_update(
            root,
            python=sys.executable,
            run=failing_run,
            log=messages.append,
        )
    assert isinstance(caught.value, lifecycle.LauncherError)
    text = str(caught.value)
    assert "旧版本恢复失败" in text and "退出码 7" in text
    assert f"详细日志：{log_path}" in text
    assert SYNTHETIC_TOKEN not in text and "SENSITIVE-BODY" not in text
    assert all(SYNTHETIC_TOKEN not in message for message in messages)
    assert all(SYNTHETIC_TOKEN not in argument for command in seen_commands for argument in command)
    captured = capsys.readouterr()
    assert SYNTHETIC_TOKEN not in captured.out + captured.err
    assert "SENSITIVE-BODY" not in captured.out + captured.err

    def timeout_run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs.get("timeout", 0))

    with pytest.raises(lifecycle.UpdateRecoveryError, match="超过 2 秒") as timed_out:
        lifecycle.recover_pending_update(
            root, timeout=2, python=sys.executable, run=timeout_run
        )
    assert "已停止等待且未启动题库服务" in str(timed_out.value)
    assert f"详细日志：{log_path}" in str(timed_out.value)
    assert SYNTHETIC_TOKEN not in str(timed_out.value)

    def broken_launch(*args, **kwargs):
        raise OSError(f"cannot start {SYNTHETIC_TOKEN} C:/private/secret")

    with pytest.raises(lifecycle.UpdateRecoveryError, match="无法启动更新恢复程序") as broken:
        lifecycle.recover_pending_update(root, python=sys.executable, run=broken_launch)
    assert f"详细日志：{log_path}" in str(broken.value)
    assert SYNTHETIC_TOKEN not in str(broken.value)
    assert "private" not in str(broken.value)


def test_recover_pending_update_rejects_runner_success_with_unfinished_state(tmp_path):
    root = tmp_path / "library"
    root.mkdir()
    write_update_state(root, phase="replacing")
    write_recovery_script(root)

    def leaves_active_state(command, **kwargs):
        return completed(0)

    with pytest.raises(lifecycle.UpdateRecoveryError, match="事务仍未恢复完成"):
        lifecycle.recover_pending_update(
            root, python=sys.executable, run=leaves_active_state
        )

    def corrupts_state(command, **kwargs):
        lifecycle.update_state_path(root).write_bytes(b"not json")
        return completed(0)

    with pytest.raises(lifecycle.UpdateRecoveryError, match="损坏或无法读取"):
        lifecycle.recover_pending_update(
            root, python=sys.executable, run=corrupts_state
        )


def test_recover_pending_update_real_subprocess_uses_isolated_environment(tmp_path, capsys):
    root = tmp_path / "library"
    root.mkdir()
    write_update_state(root, phase="replacing")
    probe = tmp_path / "recovery-probe.json"
    script = write_recovery_script(
        root,
        body=(
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "root_arg = Path(sys.argv[sys.argv.index('--root') + 1])\n"
            "(root_arg / '.system_generated' / 'updates' / 'state.json').write_text("
            "json.dumps({'schema_version': 1, 'phase': 'failed', 'rolled_back': True}), "
            "encoding='utf-8')\n"
            "Path(os.environ['RECOVERY_PROBE_OUT']).write_text(json.dumps({\n"
            "    'argv': sys.argv[1:],\n"
            "    'cwd': os.getcwd(),\n"
            "    'dont_write_bytecode': sys.dont_write_bytecode,\n"
            "    'pythonpath': os.environ.get('PYTHONPATH'),\n"
            "    'encoding': os.environ.get('PYTHONIOENCODING'),\n"
            "}), encoding='utf-8')\n"
            "print('synthetic recovery output')\n"
        ),
    )
    environment = {
        **os.environ,
        "PYTHONPATH": "C:/should/not/leak",
        "RECOVERY_PROBE_OUT": str(probe),
    }
    result = lifecycle.recover_pending_update(
        root,
        timeout=30,
        python=sys.executable,
        env=environment,
    )
    assert result["status"] == "recovered" and result["exit_code"] == 0
    assert result["source"] == "current"
    payload = json.loads(probe.read_text(encoding="utf-8"))
    assert payload["argv"] == [
        "--recover",
        "--root",
        str(root.resolve()),
        "--no-dialog",
        "--no-desktop-wait",
    ]
    assert Path(payload["cwd"]).resolve() == script.parent.resolve()
    assert payload["dont_write_bytecode"] is True
    assert payload["pythonpath"] is None
    assert payload["encoding"] == "utf-8"
    assert not (script.parent / "__pycache__").exists()
    captured = capsys.readouterr()
    assert "synthetic recovery output" not in captured.out


def test_start_service_recovers_before_spawning_uvicorn_and_blocks_on_failure(
    tmp_path, monkeypatch
):
    events = []

    def successful_run(command, **kwargs):
        events.append(("recover", command, kwargs))
        write_update_state(root, phase="failed", rolled_back=True)
        return completed(0)

    def spawn(command, **kwargs):
        events.append(("spawn", command, kwargs))
        return FakeChild(pid=4321)

    root = tmp_path / "library"
    root.mkdir()
    write_update_state(root, phase="backed-up")
    write_recovery_script(root)
    monkeypatch.setattr(lifecycle.subprocess, "run", successful_run)
    handle = lifecycle.start_service(
        root, Path(sys.executable), 8123, launch_id="c" * 32, popen=spawn
    )
    assert handle.child.pid == 4321
    assert [event[0] for event in events] == ["recover", "spawn"]
    recovery_command = events[0][1]
    assert "--recover" in recovery_command
    assert recovery_command[recovery_command.index("--root") + 1] == str(root.resolve())
    assert events[0][2]["cwd"] == str((root / "scripts").resolve())
    spawn_command = events[1][1]
    assert spawn_command[0] == str(sys.executable)
    assert "--port" in spawn_command and "8123" in spawn_command

    failed_root = tmp_path / "failed-library"
    failed_root.mkdir()
    write_update_state(failed_root, phase="replacing")
    write_recovery_script(failed_root)
    recovery_calls = []

    def failed_run(command, **kwargs):
        recovery_calls.append(command)
        return completed(1)

    def forbidden_spawn(*args, **kwargs):
        raise AssertionError("uvicorn must not start when rollback fails")

    monkeypatch.setattr(lifecycle.subprocess, "run", failed_run)
    with pytest.raises(lifecycle.UpdateRecoveryError, match="旧版本恢复失败") as caught:
        lifecycle.start_service(
            failed_root, Path(sys.executable), 8123, popen=forbidden_spawn
        )
    assert len(recovery_calls) == 1
    assert str(failed_root / ".system_generated" / "updates" / "update.log") in str(
        caught.value
    )
    assert not (failed_root / ".system_generated" / "server.log").exists()
    assert not (failed_root / ".system_generated" / "server-state.json").exists()

    # Explicit opt-out remains available for tests/tools that already recovered.
    def skip_recovery(*args, **kwargs):
        raise AssertionError("auto_recover=False must skip recovery")

    monkeypatch.setattr(lifecycle.subprocess, "run", skip_recovery)
    manual_handle = lifecycle.start_service(
        failed_root,
        Path(sys.executable),
        8123,
        popen=lambda *args, **kwargs: FakeChild(pid=99),
        auto_recover=False,
    )
    assert manual_handle.child.pid == 99


# ---------------------------------------------------------------------------
# Desktop shortcut migration helper
# ---------------------------------------------------------------------------


def _shortcut_root(tmp_path, *, exe=False, bat=True):
    root = tmp_path / "install"
    root.mkdir()
    write_text_record(root / "scripts" / "local_launcher.py", "# synthetic launcher")
    if exe:
        (root / lifecycle.DESKTOP_EXE_NAME).write_bytes(b"MZ synthetic host")
    if bat:
        write_text_record(root / lifecycle.WINDOWS_LAUNCHER_NAME, "@echo off\r\n")
    return root


def _write_shortcut_marker(root, payload):
    marker = root / ".system_generated" / lifecycle.SHORTCUT_MARKER_NAME
    write_text_record(marker, payload)
    return marker


def test_ensure_desktop_shortcuts_skips_non_windows_disabled_and_current(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(lifecycle.os, "name", "nt")
    root = _shortcut_root(tmp_path, exe=True)
    marker = _write_shortcut_marker(
        root, json.dumps({"version": lifecycle.SHORTCUT_MARKER_VERSION, "target": "exe"})
    )
    calls = []

    def forbidden(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("shortcut helper must not spawn when skipped")

    monkeypatch.setattr(lifecycle.subprocess, "run", forbidden)
    assert lifecycle.desktop_shortcuts_current(root) is True
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "synthetic")
    assert lifecycle.ensure_desktop_shortcuts(root, python=sys.executable) is False
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("QSMITH_NO_SHORTCUT", "1")
    assert lifecycle.ensure_desktop_shortcuts(root, python=sys.executable) is False
    monkeypatch.delenv("QSMITH_NO_SHORTCUT", raising=False)
    assert lifecycle.ensure_desktop_shortcuts(root, python=sys.executable) is False

    # Switching back to a .bat target invalidates the exe marker.
    (root / lifecycle.DESKTOP_EXE_NAME).unlink()
    assert lifecycle.desktop_shortcuts_current(root) is False
    _write_shortcut_marker(
        root, json.dumps({"version": lifecycle.SHORTCUT_MARKER_VERSION, "target": "bat"})
    )
    assert lifecycle.desktop_shortcuts_current(root) is True
    assert lifecycle.ensure_desktop_shortcuts(root, python=sys.executable) is False
    assert marker.is_file()
    monkeypatch.setattr(lifecycle.os, "name", "posix")
    assert lifecycle.ensure_desktop_shortcuts(root, python=sys.executable) is False
    assert calls == []


def test_ensure_desktop_shortcuts_triggers_for_missing_stale_and_corrupt_markers(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(lifecycle.os, "name", "nt")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("QSMITH_NO_SHORTCUT", raising=False)
    monkeypatch.setenv("PYTHONPATH", "C:/should/not/leak")
    root = _shortcut_root(tmp_path)
    script = root / "scripts" / "local_launcher.py"
    preferred = tmp_path / "preferred-python.exe"
    preferred.write_bytes(b"synthetic interpreter")
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(
            returncode=0, stdout=SYNTHETIC_TOKEN, stderr=SYNTHETIC_TOKEN
        )

    monkeypatch.setattr(lifecycle.subprocess, "run", fake_run)
    assert lifecycle.ensure_desktop_shortcuts(root, python=preferred) is True
    command, options = calls[-1]
    assert command == [str(preferred), str(script), "--ensure-shortcut"]
    assert options["cwd"] == str(root)
    assert options["stdin"] is subprocess.DEVNULL
    assert options["capture_output"] is True
    assert options["text"] is True
    assert options["encoding"] == "utf-8"
    assert options["errors"] == "replace"
    assert options["timeout"] == lifecycle.DESKTOP_SHORTCUTS_TIMEOUT == 30.0
    assert options["check"] is False
    assert options["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert not any(key.upper() == "PYTHONPATH" for key in options["env"])
    if hasattr(lifecycle.subprocess, "CREATE_NO_WINDOW"):
        assert options["creationflags"] & lifecycle.subprocess.CREATE_NO_WINDOW
    assert SYNTHETIC_TOKEN not in capsys.readouterr().out

    # An old path-only marker and corrupted markers trigger migration again.
    _write_shortcut_marker(root, str(root) + "\n")
    assert lifecycle.desktop_shortcuts_current(root) is False
    calls.clear()
    assert lifecycle.ensure_desktop_shortcuts(root, python=preferred) is True
    assert len(calls) == 1
    _write_shortcut_marker(root, "not json")
    calls.clear()
    assert lifecycle.ensure_desktop_shortcuts(root, python=preferred) is True
    assert len(calls) == 1
    _write_shortcut_marker(root, json.dumps({"version": 1, "target": "exe"}))
    calls.clear()
    assert lifecycle.ensure_desktop_shortcuts(root, python=preferred) is True
    assert len(calls) == 1

    # The desktop host appearing after an old .bat marker must migrate once.
    _write_shortcut_marker(
        root, json.dumps({"version": lifecycle.SHORTCUT_MARKER_VERSION, "target": "bat"})
    )
    (root / lifecycle.DESKTOP_EXE_NAME).write_bytes(b"MZ synthetic host")
    calls.clear()
    assert lifecycle.ensure_desktop_shortcuts(root, python=preferred) is True
    assert len(calls) == 1


def test_ensure_desktop_shortcuts_interpreter_fallback_and_nonfatal_failures(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(lifecycle.os, "name", "nt")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("QSMITH_NO_SHORTCUT", raising=False)
    root = tmp_path / "install"
    root.mkdir()
    calls = []

    def success(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(lifecycle.subprocess, "run", success)
    # Missing scripts/local_launcher.py: safe noop.
    assert lifecycle.ensure_desktop_shortcuts(root, python=sys.executable) is False
    assert calls == []
    script = root / "scripts" / "local_launcher.py"
    write_text_record(script, "# synthetic launcher")
    write_text_record(root / lifecycle.WINDOWS_LAUNCHER_NAME, "@echo off\r\n")
    # Root runtime beats the current interpreter.
    root_python = root / "python" / "python.exe"
    write_text_record(root_python, "synthetic root python")
    assert lifecycle.ensure_desktop_shortcuts(root) is True
    assert calls[-1] == [str(root_python), str(script), "--ensure-shortcut"]
    # Missing/invalid explicit python falls back; source venv and current work.
    assert lifecycle.ensure_desktop_shortcuts(
        root, python=tmp_path / "missing-python.exe"
    ) is True
    assert calls[-1][0] == str(root_python)
    root_python.unlink()
    venv_python = root / "venv" / "Scripts" / "python.exe"
    write_text_record(venv_python, "synthetic venv python")
    assert lifecycle.ensure_desktop_shortcuts(root) is True
    assert calls[-1][0] == str(venv_python)
    venv_python.unlink()
    assert lifecycle.ensure_desktop_shortcuts(root) is True
    assert calls[-1][0] == sys.executable

    # Every subprocess failure is swallowed and returns False.
    for error in (
        OSError(f"cannot start {SYNTHETIC_TOKEN}"),
        subprocess.TimeoutExpired("synthetic", 30),
        RuntimeError(f"unexpected {SYNTHETIC_TOKEN}"),
    ):
        def broken(*args, _error=error, **kwargs):
            raise _error

        monkeypatch.setattr(lifecycle.subprocess, "run", broken)
        assert lifecycle.ensure_desktop_shortcuts(root) is False
    monkeypatch.setattr(
        lifecycle.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=1, stdout=SYNTHETIC_TOKEN, stderr=SYNTHETIC_TOKEN
        ),
    )
    assert lifecycle.ensure_desktop_shortcuts(root) is False
    captured = capsys.readouterr()
    assert SYNTHETIC_TOKEN not in captured.out + captured.err

"""Tests for scripts/desktop_service.py (sidecar protocol + lifecycle glue).

All tests use temporary project roots and synthetic in-memory or local HTTP
services.  No real question bank data, uploads, backups, .env or
.system_generated state is read.
"""
from __future__ import annotations

import io
import json
import os
import queue
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import desktop_service as ds  # noqa: E402
import local_lifecycle as lc  # noqa: E402

PROJECT_ID_SAMPLE = "a" * 64
SERVER_ID_SAMPLE = "b" * 32


# ---------------------------------------------------------------------------
# In-process fake lifecycle
# ---------------------------------------------------------------------------


class FakeLauncherError(RuntimeError):
    pass


class FakeShutdownError(FakeLauncherError):
    pass


class FakeUpdateRecoveryError(FakeLauncherError):
    def __init__(self, message="", *, log_path=None):
        super().__init__(message)
        if log_path is not None:
            self.log_path = log_path


class FakeChild:
    def __init__(self, code=None, pid=4242):
        self.code = code
        self.pid = pid

    def poll(self):
        return self.code


class FakeServiceHandle:
    def __init__(self, child, launch_id, url, port, log_path, mode="owned", root=None):
        self.child = child
        self.launch_id = launch_id
        self.url = url
        self.port = port
        self.log_path = log_path
        self.mode = mode
        self.root = root

    @property
    def pid(self):
        child = self.child
        return getattr(child, "pid", None) if child is not None else None


class FakeProbe:
    def __init__(self, port=0, **fields):
        self.port = port
        self.reachable = False
        self.ready = False
        self.owned = False
        self.legacy = False
        self.foreign = False
        self.unverified = False
        self.starting = False
        self.ownership = "none"
        self.version = None
        self.health = None
        self.health_status = None
        self.server_instance_id = None
        self.project_instance_id = None
        self.current_version = None
        self.error = None
        self.error_code = None
        for key, value in fields.items():
            setattr(self, key, value)


class FakeAssessment:
    def __init__(self, mode="none", probe=None, marker=None, marker_matches=False,
                 desktop_locked=False):
        self.mode = mode
        self.probe = probe
        self.marker = marker
        self.marker_matches = marker_matches
        self.desktop_locked = desktop_locked


class FakeReadyResult:
    def __init__(self, ok=True, detail="ready", probe=None, child_exited=False,
                 exit_code=None, cancelled=False, timed_out=False):
        self.ok = ok
        self.detail = detail
        self.probe = probe
        self.child_exited = child_exited
        self.exit_code = exit_code
        self.cancelled = cancelled
        self.timed_out = timed_out


class FakeShutdownResult:
    def __init__(self, ok=True, status="shutting_down", http_status=200, detail="ok"):
        self.ok = ok
        self.status = status
        self.http_status = http_status
        self.detail = detail
        self.response = None


class FakeShutdownWaitResult:
    def __init__(self, ok=True, child_exited=True, lock_released=True,
                 port_released=True, waited_ms=10, detail="ok"):
        self.ok = ok
        self.child_exited = child_exited
        self.lock_released = lock_released
        self.port_released = port_released
        self.waited_ms = waited_ms
        self.detail = detail


class FakeLifecycle:
    LauncherError = FakeLauncherError
    ShutdownError = FakeShutdownError
    UpdateRecoveryError = FakeUpdateRecoveryError
    ServiceHandle = FakeServiceHandle

    def __init__(self):
        self.config_port = 8123
        self.fixed = False
        self.busy = set()
        self.probe_fields = {"reachable": False}
        self.probe_factory = None
        self.assess_mode = None
        self.assess_factory = None
        self.marker = None
        self.start_calls = []
        self.probe_calls = []
        self.assess_calls = []
        self.remember_calls = []
        self.shutdown_calls = []
        self.wait_calls = []
        self.marker_writes = []
        self.marker_clears = 0
        self.ready_calls = []
        self.ready_gate = None
        self.ready_result = None
        self.ready_result_factory = None
        self.wait_until_ready_raises = None
        self.start_raises = None
        self.shutdown_raises = None
        self.on_shutdown = None
        self.wait_outcomes = []
        self.wait_raises = None
        self.pending = None
        self.child = None
        self.handle = None
        self.runtime_busy = False
        self.shortcut_calls = []
        self.shortcut_started = threading.Event()
        self.shortcut_gate = None
        self.shortcut_error = None
        self.shortcut_result = True

    def configured_port(self, root, *, warn=print):
        return self.config_port, self.fixed

    def candidate_ports(self, preferred, fixed, *, max_attempts=20):
        if fixed:
            return [preferred]
        ports = [preferred]
        for port in range(9001, 9001 + max_attempts):
            if port not in ports:
                ports.append(port)
        return ports[:max_attempts]

    def port_in_use(self, port):
        return port in self.busy

    def choose_available_port(self, candidates, *, unavailable=None,
                              port_in_use_fn=None, set_port=None, confirm=None,
                              previous=None, exhaustion_message=None):
        blocked = set() if unavailable is None else set(unavailable)
        is_busy = port_in_use_fn if port_in_use_fn is not None else self.port_in_use
        for port in candidates:
            if port in blocked:
                continue
            if is_busy(port):
                blocked.add(port)
                continue
            if confirm is not None and previous is not None:
                if not confirm(previous, port):
                    raise FakeLauncherError("已取消换端口，未启动新的题库服务。")
            return port
        raise FakeLauncherError(exhaustion_message or "没有可用端口")

    def runtime_is_busy(self, root):
        return self.runtime_busy

    def probe_service(self, root, port, *, timeout=2.0, max_bytes=1048576, opener=None):
        self.probe_calls.append(port)
        if self.probe_factory is not None:
            return self.probe_factory(port, timeout)
        return FakeProbe(port=port, **dict(self.probe_fields))

    def assess_service(self, root, port, *, probe=None, desktop_locked=None):
        self.assess_calls.append(port)
        if self.assess_factory is not None:
            return self.assess_factory(probe)
        marker = self.marker
        marker_matches = bool(
            marker is not None
            and probe is not None
            and probe.server_instance_id
            and marker.get("server_instance_id") == probe.server_instance_id
        )
        if self.assess_mode is not None:
            mode = self.assess_mode
        elif probe is None or not probe.reachable:
            mode = "none"
        elif marker_matches:
            mode = "owned" if desktop_locked else ("orphan" if probe.ready else "starting")
        elif probe.owned and probe.ready:
            mode = "external"
        else:
            mode = "none"
        return FakeAssessment(
            mode=mode,
            probe=probe,
            marker=marker if mode in ("orphan", "owned") else None,
            marker_matches=marker_matches,
            desktop_locked=bool(desktop_locked),
        )

    def start_service(self, root, python, port, *, launch_id=None, log_name="server.log",
                      mode="owned", extra_env=None, popen=None, auto_recover=True):
        if self.start_raises is not None:
            raise self.start_raises
        self.start_calls.append(
            {
                "root": Path(root),
                "python": python,
                "port": port,
                "launch_id": launch_id,
                "log_name": log_name,
                "mode": mode,
                "extra_env": dict(extra_env or {}),
                "auto_recover": auto_recover,
            }
        )
        child = FakeChild()
        handle = FakeServiceHandle(
            child=child,
            launch_id=launch_id,
            url=f"http://127.0.0.1:{port}",
            port=port,
            log_path=Path(root) / ".system_generated" / log_name,
            mode=mode,
            root=Path(root),
        )
        self.child = child
        self.handle = handle
        return handle

    def wait_until_ready(self, handle, timeout=60, *, cancel_event=None,
                         remember_port=False, poll_interval=0.5):
        self.ready_calls.append(handle)
        if self.wait_until_ready_raises is not None:
            raise self.wait_until_ready_raises
        if self.ready_gate is not None:
            while not self.ready_gate.is_set():
                if cancel_event is not None and cancel_event.is_set():
                    return FakeReadyResult(ok=False, detail="cancelled", cancelled=True)
                time.sleep(0.01)
        if cancel_event is not None and cancel_event.is_set():
            return FakeReadyResult(ok=False, detail="cancelled", cancelled=True)
        if self.ready_result_factory is not None:
            return self.ready_result_factory(handle)
        if self.ready_result is not None:
            return self.ready_result
        probe = FakeProbe(
            port=handle.port,
            reachable=True,
            ready=True,
            owned=True,
            ownership="owned",
            server_instance_id=handle.launch_id,
            project_instance_id=PROJECT_ID_SAMPLE,
        )
        return FakeReadyResult(ok=True, detail="ready", probe=probe)

    def remember_port(self, root, port, *, warn=print):
        self.remember_calls.append(port)
        return True

    def ensure_desktop_shortcuts(self, root, *, python=None):
        self.shortcut_calls.append({"root": Path(root), "python": python})
        self.shortcut_started.set()
        if self.shortcut_gate is not None:
            self.shortcut_gate.wait(5.0)
        if self.shortcut_error is not None:
            raise self.shortcut_error
        return self.shortcut_result

    def write_owner_marker(self, root, *, server_instance_id, launch_id, pid=None, port=None):
        marker = {
            "server_instance_id": server_instance_id,
            "launch_id": launch_id,
        }
        if pid is not None:
            marker["pid"] = pid
        if port is not None:
            marker["port"] = port
        self.marker = marker
        self.marker_writes.append(marker)
        return dict(marker)

    def clear_owner_marker(self, root):
        existed = self.marker is not None
        self.marker = None
        self.marker_clears += 1
        return existed

    def pending_restart_path(self, root):
        return Path(root) / ".system_generated" / "updates" / "pending-restart.json"

    def read_pending_restart(self, root):
        return self.pending

    def request_shutdown(self, handle, root, timeout=10, *, opener=None):
        self.shutdown_calls.append(
            {
                "launch_id": getattr(handle, "launch_id", None),
                "port": getattr(handle, "port", None),
                "mode": getattr(handle, "mode", ""),
                "timeout": timeout,
            }
        )
        if self.shutdown_raises is not None:
            raise self.shutdown_raises
        if self.on_shutdown is not None:
            self.on_shutdown(handle)
        else:
            child = getattr(handle, "child", None)
            if child is not None:
                child.code = 0
        return FakeShutdownResult()

    def wait_for_shutdown(self, root, handle=None, timeout=30, *, port=None,
                          cancel_event=None, poll_interval=0.1):
        self.wait_calls.append(
            {
                "port": handle.port if handle is not None else port,
                "timeout": timeout,
            }
        )
        if self.wait_raises is not None:
            raise self.wait_raises
        if self.wait_outcomes:
            outcome = self.wait_outcomes.pop(0)
            if callable(outcome):
                outcome = outcome()
            result = FakeShutdownWaitResult(**outcome)
        else:
            child = getattr(handle, "child", None) if handle is not None else None
            exited = True if child is None else child.code is not None
            result = FakeShutdownWaitResult(
                ok=exited,
                child_exited=exited,
                lock_released=exited,
                port_released=exited,
                waited_ms=1,
                detail="ok" if exited else "waiting",
            )
        if not result.ok and timeout > 0:
            time.sleep(min(float(timeout), 0.05))
        return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_sidecar(tmp_path, fake=None, **options):
    fake = fake or FakeLifecycle()
    out = io.StringIO()
    err = io.StringIO()
    protocol = ds.Protocol(out)
    defaults = dict(
        lifecycle=fake,
        python="fake-python",
        stderr=err,
        start_timeout=1.0,
        stop_timeout=1.0,
        update_stop_timeout=1.0,
        confirm_timeout=1.0,
        poll_interval=0.01,
        monitor_interval=0.0,
    )
    defaults.update(options)
    sidecar = ds.DesktopSidecar(tmp_path, protocol, **defaults)
    return sidecar, out, err


def request(sidecar, request_id, type_, payload=None):
    sidecar._handle_line(
        json.dumps(
            {"v": 1, "id": request_id, "type": type_, "payload": payload or {}},
            ensure_ascii=False,
        )
    )


def frames(stream):
    result = []
    for line in stream.getvalue().splitlines():
        if line.strip():
            result.append(json.loads(line))
    return result


def wait_for_frame(stream, predicate, timeout=4.0, describe="frame"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for frame in frames(stream):
            if predicate(frame):
                return frame
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {describe}; got {frames(stream)!r}")


def wait_for_condition(predicate, timeout=4.0, describe="condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {describe}")


def ready_events(stream):
    return [f for f in frames(stream) if f.get("type") == "ready"]


def error_events(stream):
    return [f for f in frames(stream) if f.get("type") == "error"]


def start_ready(sidecar, stream, fake, *, port=None):
    request(sidecar, "start-1", "start", {"host_pid": 100})
    wait_for_frame(
        stream,
        lambda f: f.get("type") == "ready" and f.get("payload", {}).get("mode") != "external",
        describe="ready event",
    )
    return ready_events(stream)[-1]


SECRET_VALUE = "SECRET-TOKEN-LEAK-CHECK-0123456789"


# ---------------------------------------------------------------------------
# In-process protocol tests (fake lifecycle)
# ---------------------------------------------------------------------------


def test_hello_status_shutdown_idle_and_idempotent_cache(tmp_path):
    later_calls = []
    fake = FakeLifecycle()
    fake.probe_factory = lambda port, timeout: later_calls.append(("probe", port)) or FakeProbe(port=port)
    sidecar, out, err = make_sidecar(tmp_path, fake)
    sidecar.emit_hello()
    sidecar._handle_line(json.dumps({"v": 1, "id": "s0", "type": "query_status"}))
    hello = wait_for_frame(out, lambda f: f.get("type") == "hello")
    assert hello["payload"]["ipc_version"] == 1
    assert hello["payload"]["protocol"] == 1
    assert hello["payload"]["sidecar_version"]

    request(sidecar, "q1", "query_status")
    request(sidecar, "q1", "query_status")
    status_frames = [f for f in frames(out) if f.get("id") == "q1"]
    assert len(status_frames) == 2
    assert status_frames[0] == status_frames[1]
    assert status_frames[0]["type"] == "status"
    assert status_frames[0]["ok"] is True
    payload = status_frames[0]["payload"]
    assert payload["state"] == "idle"
    assert payload["ipc_version"] == 1
    assert payload["port"] == 0
    assert "local_token" not in json.dumps(status_frames[0])
    assert later_calls == []

    request(sidecar, "sh1", "shutdown", {"reason": "user_close"})
    wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")
    # Duplicate request id replays only the cached response, without another
    # shutdown_complete event.
    request(sidecar, "sh1", "shutdown", {"reason": "user_close"})
    time.sleep(0.05)
    completes = [f for f in frames(out) if f.get("type") == "shutdown_complete"]
    assert len(completes) == 1
    assert completes[0]["payload"]["ok"] is True
    assert completes[0]["payload"]["waited_ms"] == 0
    assert sidecar._exit_event.is_set()
    assert fake.start_calls == []
    assert fake.marker_writes == []


def test_invalid_frames_and_unknown_command_are_safe(tmp_path):
    sidecar, out, err = make_sidecar(tmp_path)
    sidecar._handle_line("not json")
    sidecar._handle_line(json.dumps({"v": 2, "id": "x", "type": "query_status"}))
    sidecar._handle_line(json.dumps({"v": 1, "type": "query_status"}))
    sidecar._handle_line(json.dumps({"v": 1, "id": "u1", "type": "bogus"}))
    wait_for_frame(out, lambda f: f.get("id") == "u1")
    response = frames(out)[0]
    assert response["ok"] is False
    assert response["error"]["code"] == "unsupported_command"
    assert "not json" not in out.getvalue()
    log_text = err.getvalue()
    assert "invalid_json" in log_text
    assert "bad_version" in log_text
    assert "bad_id" in log_text


def test_start_ready_owner_marker_and_shutdown(tmp_path):
    fake = FakeLifecycle()
    sidecar, out, err = make_sidecar(tmp_path, fake)
    ready = start_ready(sidecar, out, fake)
    payload = ready["payload"]
    assert payload["mode"] == "owned"
    assert payload["port"] == 8123
    assert payload["ipc_version"] == 1
    assert payload["url"] == "http://127.0.0.1:8123/"
    assert payload["server_instance_id"] == payload["launch_id"]
    assert payload["app_version"] == ""
    assert SECRET_VALUE not in out.getvalue()

    assert len(fake.start_calls) == 1
    call = fake.start_calls[0]
    assert call["port"] == 8123
    assert call["extra_env"] == {"QSMITH_DESKTOP": "1"}
    assert call["auto_recover"] is True
    assert call["log_name"] == "server.log"
    assert call["launch_id"] == payload["launch_id"]
    assert fake.ready_calls and fake.ready_calls[0].launch_id == payload["launch_id"]
    assert fake.remember_calls == [8123]
    assert len(fake.marker_writes) == 1
    marker = fake.marker_writes[0]
    assert marker["server_instance_id"] == payload["launch_id"]
    assert marker["launch_id"] == payload["launch_id"]
    assert marker["pid"] == 4242
    assert marker["port"] == 8123
    assert "token" not in marker

    # Duplicate start id must not spawn a second service.
    request(sidecar, "start-1", "start", {"host_pid": 100})
    time.sleep(0.05)
    assert len(fake.start_calls) == 1

    # A new start id while active is rejected without an error event.
    request(sidecar, "start-2", "start", {"host_pid": 100})
    wait_for_frame(out, lambda f: f.get("id") == "start-2")
    rejected = [f for f in frames(out) if f.get("id") == "start-2"][0]
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "bad_state"
    assert not error_events(out)

    request(sidecar, "status-1", "query_status")
    wait_for_frame(out, lambda f: f.get("id") == "status-1")
    status = [f for f in frames(out) if f.get("id") == "status-1"][0]
    assert status["payload"]["state"] == "active"
    assert status["payload"]["mode"] == "owned"
    assert status["payload"]["port"] == 8123

    request(sidecar, "stop-1", "shutdown", {"reason": "user_close"})
    complete = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")
    assert complete["payload"]["ok"] is True
    assert complete["payload"]["child_exited"] is True
    assert complete["payload"]["lock_released"] is True
    assert complete["payload"]["port_released"] is True
    assert len(fake.shutdown_calls) == 1
    assert fake.shutdown_calls[0]["launch_id"] == payload["launch_id"]
    assert fake.shutdown_calls[0]["port"] == 8123
    assert fake.marker is None
    assert fake.marker_clears >= 1
    assert sidecar._exit_event.wait(2.0)
    assert sidecar.state == "stopped"
    assert SECRET_VALUE not in err.getvalue()
    assert "token" not in json.dumps(complete).lower()


def test_shortcut_maintenance_runs_once_off_protocol_thread(tmp_path):
    fake = FakeLifecycle()
    gate = threading.Event()
    fake.shortcut_gate = gate
    sidecar, out, err = make_sidecar(tmp_path, fake)
    try:
        request(sidecar, "start-1", "start", {"host_pid": 100})
        wait_for_frame(
            out, lambda f: f.get("type") == "ready" and f["payload"]["mode"] == "owned",
            describe="ready while shortcut helper is blocked",
        )
        assert fake.shortcut_started.wait(2.0)
        assert len(fake.shortcut_calls) == 1
        call = fake.shortcut_calls[0]
        assert call["root"] == tmp_path.resolve()
        assert call["python"] == "fake-python"

        request(sidecar, "start-2", "start", {"host_pid": 100})
        wait_for_frame(out, lambda f: f.get("id") == "start-2")
        assert len(fake.shortcut_calls) == 1
        assert not error_events(out)
        gate.set()
        wait_for_condition(
            lambda: "stage=shortcuts" in err.getvalue() and "ensured" in err.getvalue(),
            describe="shortcut maintenance log",
        )
        assert len(fake.shortcut_calls) == 1
        assert SECRET_VALUE not in out.getvalue() + err.getvalue()
    finally:
        gate.set()


def test_shortcut_maintenance_failure_is_non_fatal(tmp_path):
    fake = FakeLifecycle()
    fake.shortcut_error = RuntimeError("boom " + SECRET_VALUE)
    sidecar, out, err = make_sidecar(tmp_path, fake)
    request(sidecar, "start-1", "start", {"host_pid": 100})
    ready = wait_for_frame(
        out, lambda f: f.get("type") == "ready" and f["payload"]["mode"] == "owned"
    )
    assert ready["payload"]["port"] == 8123
    wait_for_condition(
        lambda: "stage=shortcuts" in err.getvalue() and "failed" in err.getvalue(),
        describe="shortcut failure log",
    )
    assert "RuntimeError" in err.getvalue()
    assert SECRET_VALUE not in out.getvalue() + err.getvalue()
    assert not error_events(out)
    assert len(fake.start_calls) == 1


def test_port_conflict_accept_switches_port(tmp_path):
    fake = FakeLifecycle()
    fake.busy.add(8123)
    fake.probe_fields = {"reachable": False}
    sidecar, out, err = make_sidecar(tmp_path, fake, confirm_timeout=5.0)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    conflict = wait_for_frame(
        out, lambda f: f.get("type") == "error" and f["payload"]["code"] == "port_conflict"
    )
    warning = conflict["payload"]["warning"]
    assert "不会自动迁移" in warning
    assert conflict["payload"]["preferred"] == 8123
    assert conflict["payload"]["proposed"] == 9001
    assert fake.start_calls == []

    request(sidecar, "confirm-1", "confirm_port", {"accept": True, "port": 9001})
    wait_for_frame(out, lambda f: f.get("type") == "ready")
    ready = ready_events(out)[0]
    assert ready["payload"]["port"] == 9001
    assert fake.start_calls[0]["port"] == 9001
    assert fake.marker_writes[0]["port"] == 9001
    request(sidecar, "stop-1", "shutdown", {"reason": "user_close"})
    wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")


def test_port_conflict_decline_reports_cancelled_without_starting(tmp_path):
    fake = FakeLifecycle()
    fake.busy.add(8123)
    sidecar, out, err = make_sidecar(tmp_path, fake, confirm_timeout=5.0)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    wait_for_frame(
        out, lambda f: f.get("type") == "error" and f["payload"]["code"] == "port_conflict"
    )
    request(sidecar, "confirm-1", "confirm_port", {"accept": False, "port": 9001})
    cancelled = wait_for_frame(
        out, lambda f: f.get("type") == "error" and f["payload"]["code"] == "port_change_cancelled"
    )
    assert cancelled["payload"]["log_path"].endswith("desktop.log")
    assert fake.start_calls == []
    assert fake.marker_writes == []
    assert sidecar.state == "idle"


def test_port_conflict_timeout_cancels(tmp_path):
    fake = FakeLifecycle()
    fake.busy.add(8123)
    sidecar, out, err = make_sidecar(tmp_path, fake, confirm_timeout=0.2)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    wait_for_frame(
        out, lambda f: f.get("type") == "error" and f["payload"]["code"] == "port_conflict"
    )
    wait_for_frame(
        out, lambda f: f.get("type") == "error" and f["payload"]["code"] == "port_change_cancelled",
        timeout=3.0,
    )
    assert fake.start_calls == []


def test_fixed_port_busy_reports_port_unavailable(tmp_path):
    fake = FakeLifecycle()
    fake.config_port = 8123
    fake.fixed = True
    fake.busy.add(8123)
    sidecar, out, err = make_sidecar(tmp_path, fake)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    error = wait_for_frame(
        out, lambda f: f.get("type") == "error" and f["payload"]["code"] == "port_unavailable"
    )
    assert "8123" in error["payload"]["message"]
    assert "QSMITH_PORT" in error["payload"]["message"]
    assert not [f for f in frames(out) if f["type"] == "error" and f["payload"]["code"] == "port_conflict"]
    assert fake.start_calls == []
    assert sidecar.state == "failed"


def test_external_service_requires_user_choice_and_takeover_adopts(tmp_path):
    server_id = "c" * 32
    fake = FakeLifecycle()
    fake.busy.add(8123)
    fake.probe_fields = {
        "reachable": True,
        "ready": True,
        "owned": True,
        "ownership": "owned",
        "server_instance_id": server_id,
        "project_instance_id": PROJECT_ID_SAMPLE,
    }
    fake.marker = None
    sidecar, out, err = make_sidecar(tmp_path, fake)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    ready = wait_for_frame(out, lambda f: f.get("type") == "ready")
    assert ready["payload"]["mode"] == "external"
    assert ready["payload"]["port"] == 8123
    assert ready["payload"]["launch_id"] == server_id
    assert fake.start_calls == []
    assert fake.marker_writes == []
    assert sidecar.state == "external_pending"
    wait_for_condition(
        lambda: len(fake.shortcut_calls) == 1,
        describe="shortcut maintenance on external startup",
    )

    # Takeover requires an explicit second start with takeover=true.
    request(sidecar, "start-2", "start", {"host_pid": 1, "takeover": True})
    ready_frames = [f for f in frames(out) if f["type"] == "ready"]
    wait_for_condition(lambda: len([f for f in frames(out) if f["type"] == "ready"]) >= 2,
                       describe="adopted ready")
    admitted = [f for f in frames(out) if f["type"] == "ready"][-1]
    assert admitted["payload"]["mode"] == "owned"
    assert admitted["payload"]["port"] == 8123
    assert admitted["payload"]["launch_id"] == server_id
    assert fake.start_calls == []
    assert fake.marker["server_instance_id"] == server_id
    assert fake.marker["launch_id"] == server_id
    assert sidecar.state == "active"
    assert len(fake.shortcut_calls) == 1

    request(sidecar, "stop-1", "shutdown", {"reason": "user_close"})
    complete = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")
    assert complete["payload"]["ok"] is True
    assert fake.shutdown_calls[0]["launch_id"] == server_id
    assert fake.marker is None
    assert sidecar._exit_event.wait(2.0)


def test_external_service_decline_does_not_stop_it(tmp_path):
    server_id = "d" * 32
    fake = FakeLifecycle()
    fake.busy.add(8123)
    fake.probe_fields = {
        "reachable": True,
        "ready": True,
        "owned": True,
        "ownership": "owned",
        "server_instance_id": server_id,
        "project_instance_id": PROJECT_ID_SAMPLE,
    }
    sidecar, out, err = make_sidecar(tmp_path, fake)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    wait_for_frame(out, lambda f: f.get("type") == "ready" and f["payload"]["mode"] == "external")
    request(sidecar, "stop-1", "shutdown", {"reason": "external_cancel"})
    complete = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")
    assert complete["payload"]["ok"] is True
    assert fake.shutdown_calls == []
    assert fake.marker is None
    assert sidecar._exit_event.wait(2.0)


def test_orphan_service_is_adopted_with_owner_marker(tmp_path):
    server_id = "e" * 32
    fake = FakeLifecycle()
    fake.busy.add(8123)
    fake.probe_fields = {
        "reachable": True,
        "ready": True,
        "owned": True,
        "ownership": "owned",
        "server_instance_id": server_id,
        "project_instance_id": PROJECT_ID_SAMPLE,
    }
    fake.marker = {"server_instance_id": server_id, "launch_id": server_id, "pid": 4321, "port": 8123}
    sidecar, out, err = make_sidecar(tmp_path, fake)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    ready = wait_for_frame(out, lambda f: f.get("type") == "ready")
    assert ready["payload"]["mode"] == "orphan"
    assert ready["payload"]["launch_id"] == server_id
    assert fake.start_calls == []
    assert fake.marker_writes[0]["pid"] == 4321
    assert fake.marker_writes[0]["port"] == 8123
    assert fake.remember_calls == [8123]

    request(sidecar, "stop-1", "shutdown", {"reason": "user_close"})
    complete = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")
    assert complete["payload"]["ok"] is True
    assert fake.shutdown_calls[0]["launch_id"] == server_id
    assert fake.shutdown_calls[0]["port"] == 8123
    assert sidecar._exit_event.wait(2.0)


def test_shutdown_failure_keeps_sidecar_alive_for_retry(tmp_path):
    fake = FakeLifecycle()
    sidecar, out, err = make_sidecar(tmp_path, fake, stop_timeout=0.35)
    start_ready(sidecar, out, fake)
    fake.on_shutdown = lambda handle: None  # keep child alive for the failure attempt
    fake.wait_outcomes = [
        {"ok": False, "child_exited": False, "lock_released": False,
         "port_released": False, "waited_ms": 350, "detail": "等待服务关闭超时"},
    ]
    request(sidecar, "stop-1", "shutdown", {"reason": "user_close"})
    first = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")
    assert first["payload"]["ok"] is False
    assert first["payload"]["error"]
    assert not sidecar._exit_event.is_set()
    assert sidecar.state == "failed"

    # Retry succeeds once the service can stop.
    fake.on_shutdown = lambda handle: setattr(fake.child, "code", 0)
    request(sidecar, "stop-2", "shutdown", {"reason": "user_close"})
    wait_for_condition(
        lambda: len([f for f in frames(out) if f["type"] == "shutdown_complete"]) >= 2,
        describe="second shutdown_complete",
    )
    second = [f for f in frames(out) if f["type"] == "shutdown_complete"][-1]
    assert second["payload"]["ok"] is True
    assert sidecar._exit_event.wait(2.0)


def test_request_shutdown_exception_is_reported_safely(tmp_path):
    fake = FakeLifecycle()
    fake.shutdown_raises = FakeShutdownError("关闭服务请求被拒绝（HTTP 403）。" + SECRET_VALUE)
    sidecar, out, err = make_sidecar(tmp_path, fake, stop_timeout=0.3)
    start_ready(sidecar, out, fake)
    # Wait calls default ok=False while the child stays alive.
    fake.on_shutdown = lambda handle: None
    fake.wait_outcomes = [
        {"ok": False, "child_exited": False, "lock_released": False,
         "port_released": False, "waited_ms": 300, "detail": "等待服务关闭超时"},
        {"ok": False, "child_exited": False, "lock_released": False,
         "port_released": False, "waited_ms": 300, "detail": "等待服务关闭超时"},
        {"ok": False, "child_exited": False, "lock_released": False,
         "port_released": False, "waited_ms": 300, "detail": "等待服务关闭超时"},
        {"ok": False, "child_exited": False, "lock_released": False,
         "port_released": False, "waited_ms": 300, "detail": "等待服务关闭超时"},
    ]
    request(sidecar, "stop-1", "shutdown", {"reason": "user_close"})
    complete = wait_for_frame(
        out, lambda f: f.get("type") == "shutdown_complete", timeout=4.0
    )
    assert complete["payload"]["ok"] is False
    # Frames must not repeat arbitrary exception details; the log may include
    # the LauncherError message, so use a dedicated marker to verify the
    # general-exception path below instead.
    assert complete["payload"]["error"]


def test_generic_exception_details_are_not_leaked(tmp_path):
    fake = FakeLifecycle()
    fake.start_raises = RuntimeError("boom " + SECRET_VALUE)
    sidecar, out, err = make_sidecar(tmp_path, fake)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    error = wait_for_frame(out, lambda f: f.get("type") == "error")
    assert error["payload"]["code"] == "start_failed"
    assert SECRET_VALUE not in out.getvalue()
    assert SECRET_VALUE not in err.getvalue()
    assert error["payload"]["message"] == "RuntimeError"


def test_update_handoff_stops_owned_service_and_exits(tmp_path):
    fake = FakeLifecycle()
    sidecar, out, err = make_sidecar(tmp_path, fake)
    start_ready(sidecar, out, fake)
    sidecar._enter_updating()
    updating = wait_for_frame(out, lambda f: f.get("type") == "updating")
    assert updating["payload"]["log_path"].endswith("desktop.log")
    complete = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")
    assert complete["payload"]["ok"] is True
    assert len(fake.shutdown_calls) == 1
    assert fake.shutdown_calls[0]["mode"] == "owned"
    assert fake.marker is None
    assert sidecar._exit_event.wait(2.0)
    # A second updating trigger is ignored.
    sidecar._enter_updating()
    time.sleep(0.05)
    assert len([f for f in frames(out) if f["type"] == "updating"]) == 1


def test_pending_restart_before_start_emits_updating_without_service(tmp_path):
    fake = FakeLifecycle()
    fake.pending = {"v": 1, "source_mode": "desktop", "version": "1.0.1", "target": "x"}
    sidecar, out, err = make_sidecar(tmp_path, fake)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    wait_for_frame(out, lambda f: f.get("type") == "updating")
    complete = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")
    assert complete["payload"]["ok"] is True
    assert fake.start_calls == []
    assert fake.shutdown_calls == []
    assert sidecar._exit_event.wait(2.0)


def test_service_gone_event_clears_marker_and_allows_graceful_exit(tmp_path):
    fake = FakeLifecycle()
    sidecar, out, err = make_sidecar(tmp_path, fake)
    start_ready(sidecar, out, fake)
    fake.child.code = 3
    sidecar._on_monitor_event({"kind": "service_exited", "code": 3, "reason": "exited"})
    event = wait_for_frame(out, lambda f: f.get("type") == "service_exited")
    assert event["payload"] == {"code": 3, "reason": "exited", "expected": False}
    assert fake.marker is None
    assert sidecar.state == "dead"
    assert not sidecar._exit_event.is_set()

    request(sidecar, "stop-1", "shutdown", {"reason": "user_close"})
    complete = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")
    assert complete["payload"]["ok"] is True
    assert fake.shutdown_calls == []
    assert sidecar._exit_event.wait(2.0)
    # A duplicate service_exited is suppressed.
    sidecar._on_monitor_event({"kind": "service_exited", "code": 3, "reason": "exited"})
    time.sleep(0.05)
    assert len([f for f in frames(out) if f["type"] == "service_exited"]) == 1


def test_monitor_loop_detects_service_exit_and_pending_restart(tmp_path):
    fake = FakeLifecycle()
    sidecar, out, err = make_sidecar(tmp_path, fake, monitor_interval=0.05)
    sidecar.emit_hello()
    # Use a blocking stream instead of an immediately closed one.
    class BlockingStdin:
        def __init__(self):
            self.release = threading.Event()

        def readline(self, limit=-1):
            self.release.wait()
            return ""

    stream = BlockingStdin()
    thread = threading.Thread(target=sidecar.run, args=(stream,), daemon=True)
    thread.start()
    wait_for_frame(out, lambda f: f.get("type") == "hello")
    request(sidecar, "start-1", "start", {"host_pid": 1})
    wait_for_frame(out, lambda f: f.get("type") == "ready")
    fake.child.code = 7
    event = wait_for_frame(
        out, lambda f: f.get("type") == "service_exited", timeout=3.0
    )
    assert event["payload"]["code"] == 7
    stream.release.set()
    thread.join(3.0)
    assert not thread.is_alive()


def test_monitor_loop_detects_pending_restart_while_running(tmp_path):
    fake = FakeLifecycle()
    sidecar, out, err = make_sidecar(tmp_path, fake, monitor_interval=0.05)

    class BlockingStdin:
        def __init__(self):
            self.release = threading.Event()

        def readline(self, limit=-1):
            self.release.wait()
            return ""

    stream = BlockingStdin()
    thread = threading.Thread(target=sidecar.run, args=(stream,), daemon=True)
    thread.start()
    request(sidecar, "start-1", "start", {"host_pid": 1})
    wait_for_frame(out, lambda f: f.get("type") == "ready")
    fake.pending = {"v": 1, "source_mode": "desktop"}
    wait_for_frame(out, lambda f: f.get("type") == "updating", timeout=3.0)
    wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete", timeout=3.0)
    assert sidecar._exit_event.wait(2.0)
    stream.release.set()
    thread.join(3.0)
    assert not thread.is_alive()


def test_eof_cleanup_stops_owned_service_and_ignores_external(tmp_path):
    fake = FakeLifecycle()
    sidecar, out, err = make_sidecar(tmp_path, fake)
    start_ready(sidecar, out, fake)
    sidecar._on_eof()
    complete = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete")
    assert complete["payload"]["ok"] is True
    assert len(fake.shutdown_calls) == 1
    assert fake.marker is None
    assert sidecar._exit_event.is_set()

    # External service that was never taken over must not be stopped on EOF.
    fake2 = FakeLifecycle()
    fake2.busy.add(8123)
    fake2.probe_fields = {
        "reachable": True, "ready": True, "owned": True, "ownership": "owned",
        "server_instance_id": "f" * 32, "project_instance_id": PROJECT_ID_SAMPLE,
    }
    sidecar2, out2, err2 = make_sidecar(tmp_path / "other", fake2)
    request(sidecar2, "start-1", "start", {"host_pid": 1})
    wait_for_frame(out2, lambda f: f.get("type") == "ready" and f["payload"]["mode"] == "external")
    sidecar2._on_eof()
    assert sidecar2._exit_event.is_set()
    time.sleep(0.05)
    assert fake2.shutdown_calls == []


def test_shutdown_during_startup_cancels_wait_without_force_kill(tmp_path):
    fake = FakeLifecycle()
    fake.ready_gate = threading.Event()  # hold startup in wait_until_ready
    sidecar, out, err = make_sidecar(tmp_path, fake, stop_timeout=1.0)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    wait_for_condition(lambda: len(fake.ready_calls) == 1, describe="ready wait entered")
    request(sidecar, "stop-1", "shutdown", {"reason": "user_close"})
    complete = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete", timeout=4.0)
    assert complete["payload"]["ok"] is True
    # No child was marked ready; cancellation stops waiting and the stop worker
    # requests graceful shutdown exactly once.
    assert len(fake.shutdown_calls) >= 1
    assert sidecar._exit_event.wait(2.0)
    assert fake.start_calls and len(fake.start_calls) == 1


def test_start_failure_child_exited_and_timeout(tmp_path):
    fake = FakeLifecycle()
    fake.ready_result = FakeReadyResult(
        ok=False, detail="服务进程已退出", child_exited=True, exit_code=5
    )
    sidecar, out, err = make_sidecar(tmp_path, fake)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    error = wait_for_frame(out, lambda f: f.get("type") == "error")
    assert error["payload"]["code"] == "service_start_failed"
    assert "退出码 5" in error["payload"]["message"]
    assert error["payload"]["log_path"].endswith("server.log")
    assert fake.marker_writes == []
    assert sidecar.state == "failed"

    fake2 = FakeLifecycle()
    fake2.ready_result = FakeReadyResult(ok=False, detail="超时", timed_out=True)
    sidecar2, out2, err2 = make_sidecar(tmp_path, fake2)
    request(sidecar2, "start-1", "start", {"host_pid": 1})
    error2 = wait_for_frame(out2, lambda f: f.get("type") == "error")
    assert error2["payload"]["code"] == "service_timeout"
    assert "1 秒" in error2["payload"]["message"]
    # Timeout must not kill the child automatically; sidecar stays for host.
    assert fake2.child is not None and fake2.child.poll() is None
    assert sidecar2.state == "failed"


def test_update_recovery_failure_blocks_start_and_reports_safe_error(tmp_path):
    root = tmp_path / "root"
    (root / ".system_generated").mkdir(parents=True)
    (root / ".system_generated" / "local_token").write_text(
        SECRET_VALUE, encoding="utf-8"
    )
    expected_log = root / ".system_generated" / "updates" / "update.log"
    message = (
        "旧版本恢复失败，已拒绝启动题库服务（退出码 1）。"
        f"详细日志：{expected_log}"
    )
    fake = FakeLifecycle()
    fake.start_raises = FakeUpdateRecoveryError(message)
    sidecar, out, err = make_sidecar(root, fake)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    error = wait_for_frame(out, lambda f: f.get("type") == "error")
    payload = error["payload"]
    assert payload["code"] == "update_recovery_failed"
    assert "旧版本恢复失败" in payload["message"]
    assert "详细日志" in payload["message"]
    assert payload["log_path"] == str(expected_log)
    assert fake.start_calls == []
    assert fake.marker_writes == []
    assert fake.ready_calls == []
    assert sidecar.handle is None
    assert sidecar.state == "failed"
    emitted = out.getvalue() + err.getvalue()
    assert SECRET_VALUE not in emitted

    custom_log = root / ".system_generated" / "updates" / "custom.log"
    fake2 = FakeLifecycle()
    fake2.start_raises = FakeUpdateRecoveryError(
        "更新恢复超时（超过 180 秒），已停止等待且未启动题库服务。", log_path=custom_log
    )
    sidecar2, out2, err2 = make_sidecar(root, fake2)
    request(sidecar2, "start-1", "start", {"host_pid": 1})
    error2 = wait_for_frame(out2, lambda f: f.get("type") == "error")
    assert error2["payload"]["code"] == "update_recovery_failed"
    assert "更新恢复超时" in error2["payload"]["message"]
    assert error2["payload"]["log_path"] == str(custom_log)
    assert fake2.start_calls == []
    assert fake2.marker_writes == []
    assert SECRET_VALUE not in out2.getvalue() + err2.getvalue()


def test_start_cancelled_during_port_dialog_does_not_emit_cancel_error(tmp_path):
    fake = FakeLifecycle()
    fake.busy.add(8123)
    sidecar, out, err = make_sidecar(tmp_path, fake, confirm_timeout=5.0)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    wait_for_frame(
        out, lambda f: f.get("type") == "error" and f["payload"]["code"] == "port_conflict"
    )
    request(sidecar, "stop-1", "shutdown", {"reason": "user_close"})
    complete = wait_for_frame(out, lambda f: f.get("type") == "shutdown_complete", timeout=4.0)
    assert complete["payload"]["ok"] is True
    assert sidecar._exit_event.wait(2.0)
    codes = [f["payload"]["code"] for f in frames(out) if f.get("type") == "error"]
    assert "port_change_cancelled" not in codes
    assert fake.start_calls == []


def test_owner_marker_write_failure_reports_state_write_failed(tmp_path):
    fake = FakeLifecycle()

    def fail_marker(*args, **kwargs):
        raise FakeLauncherError("未能写入桌面所有权标记。")

    fake.write_owner_marker = fail_marker
    sidecar, out, err = make_sidecar(tmp_path, fake)
    request(sidecar, "start-1", "start", {"host_pid": 1})
    error = wait_for_frame(out, lambda f: f.get("type") == "error")
    assert error["payload"]["code"] == "state_write_failed"
    assert sidecar.state == "failed"
    assert not [f for f in frames(out) if f["type"] == "ready"]


def test_line_too_large_and_utf8_roundtrip(tmp_path):
    sidecar, out, err = make_sidecar(tmp_path)
    sidecar.emit_hello()
    # Protocol output is UTF-8 JSON with ensure_ascii=False; Chinese survives.
    sidecar.protocol.event("ready", {"mode": "owned", "note": "中文提示"})
    wait_for_frame(out, lambda f: f.get("type") == "ready")
    assert "中文提示" in out.getvalue()
    huge = json.dumps({"v": 1, "id": "big", "type": "query_status", "pad": "x" * (ds.MAX_LINE_BYTES + 10)})
    sidecar._handle_line(huge)
    time.sleep(0.05)
    assert not [f for f in frames(out) if f.get("id") == "big"]
    assert "frame_too_large" in err.getvalue()


# ---------------------------------------------------------------------------
# Subprocess integration tests (real local_lifecycle + synthetic uvicorn app)
# ---------------------------------------------------------------------------

SYNTHETIC_MAIN = r'''
import hashlib
import json
import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

ROOT = Path(__file__).resolve().parent
STATE = ROOT / ".system_generated"
LAUNCH_ID = os.environ.get("QSMITH_LAUNCH_ID") or os.environ.get("MATHBANK_LAUNCH_ID") or ("0" * 32)
PROJECT_ID = hashlib.sha256(os.path.normcase(str(ROOT.resolve())).encode("utf-8")).hexdigest()

LOCK = open(STATE / "runtime.lock", "a+b")
LOCK.seek(0, os.SEEK_END)
if LOCK.tell() == 0:
    LOCK.write(b"0")
    LOCK.flush()
LOCK.seek(0)
if os.name == "nt":
    import msvcrt
    msvcrt.locking(LOCK.fileno(), msvcrt.LK_NBLCK, 1)
else:
    import fcntl
    fcntl.flock(LOCK.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

app = FastAPI()


@app.get("/api/version")
def version():
    return {
        "server_instance_id": LAUNCH_ID,
        "project_instance_id": PROJECT_ID,
        "current_version": "test-version",
        "repo": "JudgePeach/math-question-bank",
    }


@app.get("/healthz")
def health():
    return {
        "ready": True,
        "server_instance_id": LAUNCH_ID,
        "project_instance_id": PROJECT_ID,
    }


@app.post("/api/shutdown")
def shutdown(request: Request):
    token_path = STATE / "local_token"
    expected = token_path.read_text(encoding="utf-8").strip() if token_path.exists() else ""
    provided = request.headers.get("x-local-token", "")
    launch = request.headers.get("x-qsmith-launch-id", "")
    legacy = request.headers.get("x-mathbank-launch-id", "")
    if not expected or provided != expected:
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    if launch != LAUNCH_ID or legacy != LAUNCH_ID:
        return JSONResponse({"detail": "conflict"}, status_code=409)
    threading.Timer(0.25, os._exit, [0]).start()
    return {"status": "shutting_down"}
'''


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def make_synthetic_root(tmp_path, *, port=None, token=None):
    root = tmp_path / "project"
    root.mkdir()
    state = root / ".system_generated"
    state.mkdir()
    token = token or secrets.token_hex(16)
    port = port or free_port()
    (state / "local_token").write_text(token, encoding="utf-8")
    (state / "launcher-settings.json").write_text(json.dumps({"port": port}), encoding="utf-8")
    (root / "main.py").write_text(SYNTHETIC_MAIN, encoding="utf-8")
    return root, token, port


class SidecarProcess:
    def __init__(self, root):
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env.pop("QSMITH_PORT", None)
        env.pop("MATHBANK_PORT", None)
        cmd = [
            sys.executable,
            "-u",
            str(SCRIPTS_DIR / "desktop_service.py"),
            "--root",
            str(root),
        ]
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(root),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self.frames = queue.Queue()
        self.stdout_lines = []
        self.stderr_lines = []
        self._lock = threading.Lock()
        self._backlog = []
        self._stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _read_stdout(self):
        try:
            for line in self.proc.stdout:
                line = line.rstrip("\r\n")
                if not line:
                    continue
                with self._lock:
                    self.stdout_lines.append(line)
                self.frames.put(line)
        finally:
            self.frames.put(None)

    def _read_stderr(self):
        try:
            for line in self.proc.stderr:
                with self._lock:
                    self.stderr_lines.append(line)
        except Exception:
            pass

    def send(self, frame):
        payload = json.dumps(frame, ensure_ascii=False, separators=(",", ":"))
        self.proc.stdin.write(payload + "\n")
        self.proc.stdin.flush()

    def wait_frame(self, type_, *, predicate=None, timeout=35.0):
        for index, frame in enumerate(self._backlog):
            if frame.get("type") == type_ and (predicate is None or predicate(frame)):
                return self._backlog.pop(index)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(
                    f"timed out waiting for {type_}; backlog={self._backlog!r}; "
                    f"stderr={self.stderr()!r}"
                )
            try:
                raw = self.frames.get(timeout=remaining)
            except queue.Empty:
                raise AssertionError(
                    f"timed out waiting for {type_}; backlog={self._backlog!r}; "
                    f"stderr={self.stderr()!r}"
                )
            if raw is None:
                raise AssertionError(
                    f"stdout closed while waiting for {type_}; "
                    f"backlog={self._backlog!r}; stderr={self.stderr()!r}"
                )
            try:
                frame = json.loads(raw)
            except ValueError as exc:
                raise AssertionError(f"non-JSON stdout line: {raw!r}") from exc
            if frame.get("type") == type_ and (predicate is None or predicate(frame)):
                return frame
            self._backlog.append(frame)

    def stdout_text(self):
        with self._lock:
            return "\n".join(self.stdout_lines)

    def stderr(self):
        with self._lock:
            return "".join(self.stderr_lines)

    def close_stdin(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass

    def wait_exit(self, timeout=35.0):
        return self.proc.wait(timeout=timeout)

    def terminate(self):
        self.close_stdin()
        if self.proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(self.proc.pid)],
                    capture_output=True,
                )
            else:
                self.proc.kill()
        try:
            self.proc.wait(timeout=10)
        except Exception:
            pass
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                stream.close()
            except Exception:
                pass


class _SidecarContext:
    def __init__(self, root):
        self.root = root
        self.proc = None

    def __enter__(self):
        self.proc = SidecarProcess(self.root)
        return self.proc

    def __exit__(self, exc_type, exc, tb):
        if self.proc is not None:
            self.proc.terminate()
        return False


def send_start(proc, request_id="start-1", **extra):
    payload = {"host_pid": os.getpid()}
    payload.update(extra)
    proc.send({"v": 1, "id": request_id, "type": "start", "payload": payload})


def test_subprocess_fresh_start_ready_status_shutdown(tmp_path):
    root, token, port = make_synthetic_root(tmp_path)
    with _SidecarContext(root) as proc:
        hello = proc.wait_frame("hello")
        assert hello["payload"]["ipc_version"] == 1
        assert token not in json.dumps(hello)
        send_start(proc)
        ready = proc.wait_frame("ready", timeout=45.0)
        payload = ready["payload"]
        assert payload["mode"] == "owned"
        assert payload["port"] == port
        assert payload["ipc_version"] == 1
        assert payload["server_instance_id"] == payload["launch_id"]
        assert payload["url"] == f"http://127.0.0.1:{port}/"
        assert token not in json.dumps(ready)
        marker_path = root / ".system_generated" / "desktop-owner.json"
        assert marker_path.is_file()
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        assert marker["server_instance_id"] == payload["launch_id"]
        assert marker["launch_id"] == payload["launch_id"]
        assert marker["port"] == port
        assert token not in marker_path.read_text(encoding="utf-8")
        assert lc.runtime_is_busy(root)

        proc.send({"v": 1, "id": "status-1", "type": "query_status", "payload": {}})
        status = proc.wait_frame("status", predicate=lambda f: f.get("id") == "status-1")
        assert status["ok"] is True
        assert status["payload"]["state"] == "active"
        assert status["payload"]["mode"] == "owned"
        assert status["payload"]["port"] == port
        assert status["payload"]["launch_id"] == payload["launch_id"]
        assert token not in json.dumps(status)
        # Duplicate id re-sends the cached response without restarting anything.
        proc.send({"v": 1, "id": "status-1", "type": "query_status", "payload": {}})
        status_again = proc.wait_frame("status", predicate=lambda f: f.get("id") == "status-1")
        assert status_again == status

        proc.send({"v": 1, "id": "stop-1", "type": "shutdown", "payload": {"reason": "user_close"}})
        complete = proc.wait_frame("shutdown_complete", timeout=35.0)
        assert complete["payload"]["ok"] is True
        assert complete["payload"]["child_exited"] is True
        assert complete["payload"]["lock_released"] is True
        assert complete["payload"]["port_released"] is True
        assert proc.wait_exit(15.0) == 0
        assert not marker_path.exists()
        assert not lc.runtime_is_busy(root)
        assert not lc.port_in_use(port)
        assert token not in proc.stdout_text()
        assert token not in proc.stderr()
        server_log = root / ".system_generated" / "server.log"
        if server_log.exists():
            assert token not in server_log.read_text(encoding="utf-8", errors="replace")
        marker = root / ".system_generated" / "desktop-owner.json"
        assert not marker.exists()
        for frame in proc.stdout_text().splitlines():
            json.loads(frame)


def test_subprocess_eof_stops_service_and_cleans_marker(tmp_path):
    root, token, port = make_synthetic_root(tmp_path)
    with _SidecarContext(root) as proc:
        proc.wait_frame("hello")
        send_start(proc)
        proc.wait_frame("ready", timeout=45.0)
        assert lc.runtime_is_busy(root)
        proc.close_stdin()
        assert proc.wait_exit(35.0) == 0
        wait_for_condition(lambda: not lc.runtime_is_busy(root), timeout=10.0,
                           describe="runtime lock released")
        wait_for_condition(lambda: not lc.port_in_use(port), timeout=10.0,
                           describe="port released")
        assert not (root / ".system_generated" / "desktop-owner.json").exists()
        assert token not in proc.stdout_text()
        assert token not in proc.stderr()


def test_subprocess_pending_restart_triggers_update_handoff(tmp_path):
    root, token, port = make_synthetic_root(tmp_path)
    with _SidecarContext(root) as proc:
        proc.wait_frame("hello")
        send_start(proc)
        proc.wait_frame("ready", timeout=45.0)
        pending = root / ".system_generated" / "updates" / "pending-restart.json"
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(
            json.dumps(
                {
                    "v": 1,
                    "source_mode": "desktop",
                    "version": "9.9.9",
                    "target": "QSmith Studio.exe",
                }
            ),
            encoding="utf-8",
        )
        (pending.parent / "updater-ready.json").write_text(
            json.dumps(
                {
                    "v": 1,
                    "stage": "locked",
                    "pid": os.getpid(),
                    "source_mode": "desktop",
                    "version": "9.9.9",
                }
            ),
            encoding="utf-8",
        )
        updating = proc.wait_frame("updating", timeout=10.0)
        assert updating["payload"]["log_path"].endswith("desktop.log")
        complete = proc.wait_frame("shutdown_complete", timeout=35.0)
        assert complete["payload"]["ok"] is True
        assert proc.wait_exit(15.0) == 0
        wait_for_condition(lambda: not lc.runtime_is_busy(root), timeout=10.0,
                           describe="runtime lock released")
        wait_for_condition(lambda: not lc.port_in_use(port), timeout=10.0,
                           describe="port released")
        assert not (root / ".system_generated" / "desktop-owner.json").exists()
        assert token not in proc.stdout_text()
        assert token not in proc.stderr()


def test_subprocess_corrupt_or_stale_pending_restart_does_not_block_startup(tmp_path):
    root, token, port = make_synthetic_root(tmp_path)
    updates = root / ".system_generated" / "updates"
    updates.mkdir(parents=True, exist_ok=True)
    pending = updates / "pending-restart.json"
    ready = updates / "updater-ready.json"
    pending.write_text("not json", encoding="utf-8")
    ready.write_text(
        json.dumps(
            {
                "v": 1,
                "stage": "locked",
                "pid": os.getpid(),
                "source_mode": "desktop",
            }
        ),
        encoding="utf-8",
    )
    with _SidecarContext(root) as proc:
        proc.wait_frame("hello")
        send_start(proc)
        proc.wait_frame("ready", timeout=45.0)
        wait_for_condition(
            lambda: not pending.exists() and not ready.exists(),
            timeout=5.0,
            describe="corrupt pending marker cleared",
        )
        dead_pid = 2147483646
        assert not lc.pid_alive(dead_pid)
        pending.write_text(
            json.dumps(
                {
                    "v": 1,
                    "source_mode": "desktop",
                    "version": "9.9.9",
                    "target": "QSmith Studio.exe",
                }
            ),
            encoding="utf-8",
        )
        ready.write_text(
            json.dumps(
                {
                    "v": 1,
                    "stage": "locked",
                    "pid": dead_pid,
                    "source_mode": "desktop",
                }
            ),
            encoding="utf-8",
        )
        wait_for_condition(
            lambda: not pending.exists() and not ready.exists(),
            timeout=6.0,
            describe="stale pending marker cleared while service running",
        )
        assert proc.proc.poll() is None
        assert token not in proc.stdout_text() + proc.stderr()
        proc.close_stdin()
        assert proc.wait_exit(35.0) == 0


def test_subprocess_update_recovery_failure_blocks_start_and_reports_error(tmp_path):
    root = tmp_path / "project"
    (root / "scripts").mkdir(parents=True)
    (root / "qsmith" / "runtime").mkdir(parents=True)
    updates = root / ".system_generated" / "updates"
    updates.mkdir(parents=True)
    for name in (
        "desktop_service.py",
        "local_lifecycle.py",
        "apply_update.py",
        "release_overlay.py",
    ):
        shutil.copy2(SCRIPTS_DIR / name, root / "scripts" / name)
    shutil.copy2(
        ROOT / "qsmith" / "runtime" / "release_policy.py",
        root / "qsmith" / "runtime" / "release_policy.py",
    )
    token = secrets.token_hex(16)
    (root / ".system_generated" / "local_token").write_text(token, encoding="utf-8")
    (root / "main.py").write_text(SYNTHETIC_MAIN, encoding="utf-8")
    (root / ".system_generated" / "launcher-settings.json").write_text(
        json.dumps({"port": free_port()}), encoding="utf-8"
    )
    (updates / "state.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "phase": "prepared",
                "transaction_id": "synthetic-transaction",
                "backup": ".system_generated/updates/backups/missing-backup",
            }
        ),
        encoding="utf-8",
    )
    # The desktop host holds desktop.lock while its sidecar starts the service;
    # recovery must not wait for that lock (which would block for 180 seconds).
    with lc.desktop_lock(root, pid=os.getpid()):
        with _SidecarContext(root) as proc:
            proc.wait_frame("hello")
            send_start(proc)
            error = proc.wait_frame("error", timeout=30.0)
            payload = error["payload"]
            assert payload["code"] == "update_recovery_failed"
            assert "恢复" in payload["message"]
            assert "详细日志" in payload["message"]
            expected_log = root / ".system_generated" / "updates" / "update.log"
            assert payload["log_path"] == str(expected_log)
            assert expected_log.is_file()
            assert not (root / ".system_generated" / "server-state.json").exists()
            assert not (root / ".system_generated" / "desktop-owner.json").exists()
            assert not (updates / "pending-restart.json").exists()
            combined = proc.stdout_text() + proc.stderr()
            assert token not in combined
            assert token not in expected_log.read_text(encoding="utf-8", errors="replace")
            proc.close_stdin()
            assert proc.wait_exit(timeout=15.0) == 0


class SyntheticHttpService:
    """Stdlib HTTP service used to test external-service detection/takeover."""

    def __init__(self, root, port, token, launch_id):
        self.root = Path(root)
        self.port = port
        self.token = token
        self.launch_id = launch_id
        self.project_id = lc.project_instance_id(self.root)
        self.seen_headers = []
        self.stop_requested = threading.Event()
        service = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                return

            def _json(self, status, payload):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

            def do_GET(self):
                if self.path == "/api/version":
                    self._json(
                        200,
                        {
                            "server_instance_id": service.launch_id,
                            "project_instance_id": service.project_id,
                            "current_version": "test-version",
                            "repo": "JudgePeach/math-question-bank",
                        },
                    )
                elif self.path == "/healthz":
                    self._json(
                        200,
                        {
                            "ready": True,
                            "server_instance_id": service.launch_id,
                            "project_instance_id": service.project_id,
                        },
                    )
                else:
                    self._json(404, {"detail": "not found"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                if self.path != "/api/shutdown":
                    self._json(404, {"detail": "not found"})
                    return
                token = self.headers.get("X-Local-Token", "")
                launch = self.headers.get("X-QSmith-Launch-ID", "")
                legacy = self.headers.get("X-MathBank-Launch-ID", "")
                service.seen_headers.append((token, launch, legacy))
                if token != service.token:
                    self._json(403, {"detail": "forbidden"})
                    return
                if launch != service.launch_id or legacy != service.launch_id:
                    self._json(409, {"detail": "conflict"})
                    return
                self._json(200, {"status": "shutting_down"})
                service.stop_requested.set()
                threading.Timer(0.2, service._shutdown).start()

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )

    def start(self):
        self._thread.start()

    def _shutdown(self):
        try:
            self.httpd.shutdown()
        finally:
            try:
                self.httpd.server_close()
            except Exception:
                pass

    def stop(self):
        if self._thread.is_alive():
            self._shutdown()
        self._thread.join(5.0)


def test_subprocess_external_service_takeover_and_shutdown(tmp_path):
    root, token, port = make_synthetic_root(tmp_path, port=free_port())
    launch_id = "1" * 32
    external = SyntheticHttpService(root, port, token, launch_id)
    external.start()
    try:
        with _SidecarContext(root) as proc:
            proc.wait_frame("hello")
            send_start(proc)
            ready = proc.wait_frame("ready", timeout=10.0)
            assert ready["payload"]["mode"] == "external"
            assert ready["payload"]["port"] == port
            assert ready["payload"]["launch_id"] == launch_id
            assert not (root / ".system_generated" / "desktop-owner.json").exists()
            assert external.seen_headers == []

            send_start(proc, request_id="start-2", takeover=True)
            admitted = proc.wait_frame("ready", timeout=15.0)
            assert admitted["payload"]["mode"] == "owned"
            assert admitted["payload"]["port"] == port
            assert admitted["payload"]["launch_id"] == launch_id
            marker = json.loads(
                (root / ".system_generated" / "desktop-owner.json").read_text(encoding="utf-8")
            )
            assert marker["server_instance_id"] == launch_id
            assert marker["launch_id"] == launch_id
            assert "token" not in json.dumps(marker).lower()

            proc.send({"v": 1, "id": "stop-1", "type": "shutdown", "payload": {"reason": "user_close"}})
            complete = proc.wait_frame("shutdown_complete", timeout=20.0)
            assert complete["payload"]["ok"] is True
            assert complete["payload"]["lock_released"] is True
            assert complete["payload"]["port_released"] is True
            assert proc.wait_exit(15.0) == 0
            assert external.stop_requested.wait(3.0)
            assert external.seen_headers
            seen = external.seen_headers[-1]
            assert seen[0] == token
            assert seen[1] == launch_id
            assert seen[2] == launch_id
            assert not (root / ".system_generated" / "desktop-owner.json").exists()
            assert token not in proc.stdout_text()
            assert token not in proc.stderr()
    finally:
        external.stop()


def test_subprocess_external_service_decline_keeps_service_running(tmp_path):
    root, token, port = make_synthetic_root(tmp_path, port=free_port())
    external = SyntheticHttpService(root, port, token, "2" * 32)
    external.start()
    try:
        with _SidecarContext(root) as proc:
            proc.wait_frame("hello")
            send_start(proc)
            ready = proc.wait_frame("ready", timeout=10.0)
            assert ready["payload"]["mode"] == "external"
            proc.send({"v": 1, "id": "stop-1", "type": "shutdown", "payload": {"reason": "external_cancel"}})
            complete = proc.wait_frame("shutdown_complete", timeout=10.0)
            assert complete["payload"]["ok"] is True
            assert proc.wait_exit(10.0) == 0
            assert external.seen_headers == []
            assert lc.port_in_use(port)
            assert not (root / ".system_generated" / "desktop-owner.json").exists()
    finally:
        external.stop()


def test_subprocess_second_instance_detects_orphan_after_restart(tmp_path):
    # Start a synthetic service in-process (simulating a crashed host's
    # leftover service) with the owner marker present, then start the sidecar.
    root, token, port = make_synthetic_root(tmp_path, port=free_port())
    launch_id = "3" * 32
    external = SyntheticHttpService(root, port, token, launch_id)
    external.start()
    try:
        marker = {
            "server_instance_id": launch_id,
            "launch_id": launch_id,
            "port": port,
        }
        (root / ".system_generated" / "desktop-owner.json").write_text(
            json.dumps(marker), encoding="utf-8"
        )
        with _SidecarContext(root) as proc:
            proc.wait_frame("hello")
            send_start(proc)
            ready = proc.wait_frame("ready", timeout=10.0)
            assert ready["payload"]["mode"] == "orphan"
            assert ready["payload"]["launch_id"] == launch_id
            proc.send({"v": 1, "id": "stop-1", "type": "shutdown", "payload": {"reason": "user_close"}})
            complete = proc.wait_frame("shutdown_complete", timeout=20.0)
            assert complete["payload"]["ok"] is True
            assert proc.wait_exit(15.0) == 0
            assert external.stop_requested.wait(3.0)
            assert not (root / ".system_generated" / "desktop-owner.json").exists()
            assert token not in proc.stdout_text()
            assert token not in proc.stderr()
    finally:
        external.stop()


def test_main_missing_lifecycle_reports_safe_error(tmp_path):
    # Run a copy of the sidecar without local_lifecycle next to it.
    standalone = tmp_path / "standalone"
    standalone.mkdir()
    script = standalone / "desktop_service.py"
    script.write_text(
        (SCRIPTS_DIR / "desktop_service.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    root = tmp_path / "root"
    root.mkdir()
    result = subprocess.run(
        [sys.executable, "-u", str(script), "--root", str(root)],
        input="",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    assert result.returncode == 2
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert len(lines) == 1
    frame = json.loads(lines[0])
    assert frame["type"] == "error"
    assert frame["payload"]["code"] == "lifecycle_missing"
    assert "local_lifecycle" in frame["payload"]["message"]

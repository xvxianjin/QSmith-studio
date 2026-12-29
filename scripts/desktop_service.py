"""QSmith Studio desktop sidecar (standard-library only).

The native host (``QSmith Studio.exe``) starts this script with:

    python -u scripts/desktop_service.py --root <project root>

Protocol: JSON lines on stdin/stdout (UTF-8, one compact object per line).
The original stdout file descriptor is reserved exclusively for protocol
frames; fd 1 and ``sys.stdout`` are redirected to stderr so accidental prints
and uvicorn output can never corrupt the protocol.  The host redirects stderr
to ``.system_generated/desktop.log`` and uvicorn output goes to
``.system_generated/server.log``.

Frames
------
host -> sidecar:
    {"v":1,"id":"req-1","type":"start","payload":{"host_pid":123}}
    {"v":1,"id":"req-2","type":"start","payload":{"host_pid":123,"takeover":true}}
    {"v":1,"id":"req-3","type":"confirm_port","payload":{"accept":true,"port":8001}}
    {"v":1,"id":"req-4","type":"shutdown","payload":{"reason":"user_close"}}
    {"v":1,"id":"req-5","type":"query_status","payload":{}}

sidecar -> host:
    {"v":1,"type":"hello","payload":{"ipc_version":1,...}}
    {"v":1,"type":"ready","payload":{"port":8000,"mode":"owned",...}}
    {"v":1,"type":"error","payload":{"code":"port_conflict",...}}
    {"v":1,"type":"service_exited","payload":{"code":1,"reason":"exited"}}
    {"v":1,"type":"updating","payload":{"log_path":"..."}}
    {"v":1,"type":"shutdown_complete","payload":{"ok":true,...}}
    {"v":1,"id":"req-5","ok":true,"type":"status","payload":{...}}
    {"v":1,"id":"req-4","ok":true,"type":"response","payload":{"accepted":true}}

Request ids are idempotent: responses are cached by id and re-sent without
repeating side effects.  No token, cookie or page content is ever placed in a
frame or a log line; shutdown credentials stay in memory inside
``scripts/local_lifecycle.py``.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import queue
import re
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Mapping, TextIO

PROTOCOL_VERSION = 1
SIDECAR_VERSION = "1.0.0"
MAX_LINE_BYTES = 1024 * 1024
MAX_ID_CHARS = 128
MAX_RESPONSE_CACHE = 512
START_TIMEOUT = 60.0
STOP_TIMEOUT = 25.0
UPDATE_STOP_TIMEOUT = 20.0
CONFIRM_TIMEOUT = 180.0
EXISTING_STARTING_TIMEOUT = 30.0
APP_VERSION_PATTERN = re.compile(r'__version__\s*=\s*["\']([^"\']{1,40})["\']')


class _PortCancelled(Exception):
    """The user declined the proposed port change."""


class _StartCancelled(Exception):
    """Startup was cancelled because the host is shutting down or updating."""


def _sanitize_text(value: Any, limit: int = 300) -> str:
    if value is None:
        return ""
    try:
        text = str(value)
    except Exception:
        return ""
    cleaned = "".join(
        " " if (ord(ch) < 32 or ord(ch) == 127) else ch for ch in text[: limit * 2]
    )
    return cleaned[:limit]


def _read_app_version(root: Path) -> str:
    """Read the public source version without importing ``qsmith``."""
    path = root / "qsmith" / "__init__.py"
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            text = handle.read(65536)
    except (OSError, UnicodeError):
        return ""
    match = APP_VERSION_PATTERN.search(text)
    return match.group(1) if match else ""


def load_lifecycle():
    """Import the sibling local_lifecycle module (single source of truth)."""
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import local_lifecycle  # type: ignore

    return local_lifecycle


class Protocol:
    """Thread-safe JSON-lines writer on the dedicated protocol stream."""

    def __init__(self, stream: TextIO):
        self._stream = stream
        self._lock = threading.Lock()

    def emit(self, frame: Mapping[str, Any]) -> None:
        line = json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._lock:
            try:
                self._stream.write(line)
                self._stream.flush()
            except Exception:
                pass

    def event(self, type_: str, payload: Mapping[str, Any] | None = None) -> None:
        self.emit(
            {
                "v": PROTOCOL_VERSION,
                "type": type_,
                "payload": dict(payload) if payload else {},
            }
        )

    def response(
        self,
        request_id: Any,
        *,
        ok: bool = True,
        payload: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
        type_: str = "response",
    ) -> dict:
        frame: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "id": request_id,
            "ok": bool(ok),
            "type": type_,
            "payload": dict(payload) if payload else {},
        }
        if error is not None:
            frame["error"] = dict(error)
        self.emit(frame)
        return frame


class DesktopSidecar:
    """Service lifecycle controller for one desktop host session."""

    def __init__(
        self,
        root: Path,
        protocol: Protocol,
        *,
        lifecycle: Any,
        python: str | None = None,
        stderr: TextIO | None = None,
        start_timeout: float = START_TIMEOUT,
        stop_timeout: float = STOP_TIMEOUT,
        update_stop_timeout: float = UPDATE_STOP_TIMEOUT,
        confirm_timeout: float = CONFIRM_TIMEOUT,
        poll_interval: float = 0.5,
        monitor_interval: float = 1.0,
    ):
        self.root = Path(root).resolve()
        self.protocol = protocol
        self.lc = lifecycle
        self.python = python or sys.executable
        self._stderr = stderr if stderr is not None else sys.stderr
        self.start_timeout = float(start_timeout)
        self.stop_timeout = float(stop_timeout)
        self.update_stop_timeout = float(update_stop_timeout)
        self.confirm_timeout = float(confirm_timeout)
        self.poll_interval = float(poll_interval)
        self.monitor_interval = float(monitor_interval)
        self.app_version = _read_app_version(self.root)

        self.state = "idle"
        self.mode = ""
        self.port = 0
        self.handle: Any = None
        self.launch_id = ""
        self.server_instance_id = ""
        self.project_instance_id = ""
        self._lock = threading.RLock()
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._exit_event = threading.Event()
        self._monitor_stop = threading.Event()
        self._cancel_event = threading.Event()
        self._shutdown_requested = False
        self._updating = False
        self._stdin_closed = False
        self._service_gone = False
        self._server_exit_reported = False
        self._monitor_fail_count = 0
        self._marker_written = False
        self._pending_confirm: dict[str, Any] | None = None
        self._responses: dict[str, dict] = {}
        self._response_order: list[str] = []
        self._start_thread: threading.Thread | None = None
        self._stop_thread: threading.Thread | None = None
        self._monitor_thread: threading.Thread | None = None
        self._reader_thread: threading.Thread | None = None
        self._shortcut_thread: threading.Thread | None = None
        self._shortcuts_started = False
        self._port_cancelled = False
        try:
            (self.root / ".system_generated").mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Logging (stderr only; never payloads, tokens or command lines)
    # ------------------------------------------------------------------
    def _log(self, stage: str, code: str, detail: Any = "") -> None:
        line = f"[desktop-service] stage={_sanitize_text(stage, 40)} code={_sanitize_text(code, 60)}"
        safe_detail = _sanitize_text(detail, 300)
        if safe_detail:
            line += " detail=" + safe_detail
        try:
            self._stderr.write(line + "\n")
            self._stderr.flush()
        except Exception:
            pass

    def _warn(self, message: Any) -> None:
        self._log("lifecycle", "warning", _sanitize_text(message))

    def _log_path(self) -> str:
        return str(self.root / ".system_generated" / "desktop.log")

    def _server_log_path(self) -> str:
        return str(self.root / ".system_generated" / "server.log")

    def _update_log_path(self) -> str:
        return str(self.root / ".system_generated" / "updates" / "update.log")

    def _is_update_recovery_error(self, exc: BaseException) -> bool:
        error_type = getattr(self.lc, "UpdateRecoveryError", None)
        return isinstance(error_type, type) and isinstance(exc, error_type)

    def _recovery_error_log_path(self, exc: BaseException) -> str:
        log_path = getattr(exc, "log_path", None)
        if isinstance(log_path, (str, Path)) and str(log_path):
            return str(log_path)
        return self._update_log_path()

    def _safe_message(self, exc: BaseException) -> str:
        base = getattr(self.lc, "LauncherError", None)
        if isinstance(base, type) and isinstance(exc, base):
            return _sanitize_text(exc)
        return _sanitize_text(type(exc).__name__)

    # ------------------------------------------------------------------
    # Entry / main loop
    # ------------------------------------------------------------------
    def emit_hello(self) -> None:
        self.protocol.event(
            "hello",
            {
                "ipc_version": PROTOCOL_VERSION,
                "protocol": PROTOCOL_VERSION,
                "sidecar_version": SIDECAR_VERSION,
                "app_version": self.app_version,
                "python": "ok",
            },
        )

    def run(self, stdin: TextIO) -> int:
        self.emit_hello()
        if self.monitor_interval > 0:
            self._monitor_thread = threading.Thread(
                target=self._monitor_loop, name="QSmithSidecarMonitor", daemon=True
            )
            self._monitor_thread.start()
        self._reader_thread = threading.Thread(
            target=self._reader_loop, args=(stdin,), name="QSmithSidecarReader", daemon=True
        )
        self._reader_thread.start()
        try:
            while not self._exit_event.is_set():
                try:
                    kind, value = self._queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                if kind == "line":
                    self._handle_line(value)
                elif kind == "eof":
                    self._on_eof()
                    break
                elif kind == "monitor":
                    self._on_monitor_event(value)
        finally:
            self._monitor_stop.set()
            self._resolve_pending_confirm(False)
        return 0

    def _reader_loop(self, stream: TextIO) -> None:
        try:
            while True:
                line = stream.readline(MAX_LINE_BYTES + 1)
                if not line:
                    break
                if len(line) > MAX_LINE_BYTES:
                    self._log("protocol", "line_too_large")
                    while line and not line.endswith("\n"):
                        line = stream.readline(65536)
                        if not line:
                            break
                    continue
                self._queue.put(("line", line))
        except Exception as exc:
            self._log("stdin", "read_failed", type(exc).__name__)
        self._queue.put(("eof", None))

    def _on_monitor_event(self, event: Mapping[str, Any]) -> None:
        kind = event.get("kind")
        if kind == "updating":
            self._enter_updating()
        elif kind == "service_exited":
            self._handle_service_gone(
                int(event.get("code", -1)), str(event.get("reason", "exited"))
            )

    def _on_eof(self) -> None:
        self._stdin_closed = True
        self._resolve_pending_confirm(False)
        self._log("stdin", "closed")
        with self._lock:
            state = self.state
            updating = self._updating
            stop_alive = self._stop_thread is not None and self._stop_thread.is_alive()
        if self._exit_event.is_set():
            return
        if updating or stop_alive:
            self._wait_for_stop_thread(self.stop_timeout + 10.0)
        elif state in ("active", "starting", "failed"):
            self._begin_stop("host_eof", exit_after=True)
            self._wait_for_stop_thread(self.stop_timeout + 10.0)
        # idle / external_pending / dead: never stop a browser-owned external
        # service on host disconnect.
        self._monitor_stop.set()
        self._exit_event.set()

    # ------------------------------------------------------------------
    # Request framing and idempotency
    # ------------------------------------------------------------------
    @staticmethod
    def _valid_id(value: Any) -> bool:
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            return True
        return isinstance(value, str) and 1 <= len(value) <= MAX_ID_CHARS

    @staticmethod
    def _id_key(value: Any) -> str:
        return f"{type(value).__name__}:{value}"

    def _respond(
        self,
        request_id: Any,
        *,
        ok: bool = True,
        payload: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
        type_: str = "response",
    ) -> dict:
        frame = self.protocol.response(
            request_id, ok=ok, payload=payload, error=error, type_=type_
        )
        key = self._id_key(request_id)
        if key not in self._responses:
            self._responses[key] = frame
            self._response_order.append(key)
            while len(self._response_order) > MAX_RESPONSE_CACHE:
                oldest = self._response_order.pop(0)
                self._responses.pop(oldest, None)
        return frame

    def _handle_line(self, line: str) -> None:
        text = line.strip()
        if not text:
            return
        if len(text) > MAX_LINE_BYTES:
            self._log("protocol", "frame_too_large")
            return
        try:
            frame = json.loads(text)
        except ValueError:
            self._log("protocol", "invalid_json", f"length={len(text)}")
            return
        if not isinstance(frame, dict):
            self._log("protocol", "invalid_frame")
            return
        if frame.get("v") != PROTOCOL_VERSION:
            self._log("protocol", "bad_version")
            return
        request_id = frame.get("id")
        if not self._valid_id(request_id):
            self._log("protocol", "bad_id")
            return
        cached = self._responses.get(self._id_key(request_id))
        if cached is not None:
            self._log("protocol", "duplicate_request", f"id={_sanitize_text(request_id, 40)}")
            self.protocol.emit(cached)
            return
        type_ = frame.get("type")
        if not isinstance(type_, str) or not type_:
            self._log("protocol", "bad_type")
            return
        payload = frame.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        if not isinstance(type_, str):
            return
        if type_ == "start":
            self._handle_start(request_id, payload)
        elif type_ == "shutdown":
            self._handle_shutdown(request_id, payload)
        elif type_ == "query_status":
            self._handle_query_status(request_id)
        elif type_ == "confirm_port":
            self._handle_confirm_port(request_id, payload)
        else:
            self._respond(
                request_id,
                ok=False,
                error={"code": "unsupported_command", "message": "不支持的命令。"},
            )

    # ------------------------------------------------------------------
    # Command handlers
    # ------------------------------------------------------------------
    def _handle_query_status(self, request_id: Any) -> None:
        with self._lock:
            state = self.state
            mode = self.mode
            port = self.port
            launch_id = self.launch_id
            updating = self._updating
        if self._updating:
            state = "updating"
        self._respond(
            request_id,
            ok=True,
            type_="status",
            payload={
                "ipc_version": PROTOCOL_VERSION,
                "sidecar_version": SIDECAR_VERSION,
                "app_version": self.app_version,
                "state": state,
                "mode": mode,
                "port": port,
                "launch_id": launch_id,
                "log_path": self._log_path(),
                "server_log_path": self._server_log_path(),
            },
        )

    def _handle_start(self, request_id: Any, payload: Mapping[str, Any]) -> None:
        takeover = payload.get("takeover") is True
        start_worker = None
        with self._lock:
            if self.state == "external_pending" and takeover:
                self.state = "starting"
                self._shutdown_requested = False
                self._cancel_event.clear()
                start_worker = threading.Thread(
                    target=self._takeover_worker, name="QSmithSidecarTakeover", daemon=True
                )
                accepted = True
                reason = ""
            elif self.state == "idle":
                self.state = "starting"
                self._shutdown_requested = False
                self._cancel_event.clear()
                start_worker = threading.Thread(
                    target=self._start_worker, name="QSmithSidecarStart", daemon=True
                )
                accepted = True
                reason = ""
            else:
                accepted = False
                reason = "服务已在运行或正在处理其他请求。"
        self._respond(request_id, ok=accepted, payload={"accepted": accepted},
                      error=None if accepted else {"code": "bad_state", "message": reason})
        if accepted and start_worker is not None:
            self._start_shortcut_maintenance()
            self._start_thread = start_worker
            start_worker.start()

    def _start_shortcut_maintenance(self) -> None:
        """Refresh legacy launcher shortcuts once, off the protocol thread."""
        helper = getattr(self.lc, "ensure_desktop_shortcuts", None)
        if not callable(helper):
            return
        with self._lock:
            if self._shortcuts_started:
                return
            self._shortcuts_started = True

        def worker() -> None:
            try:
                changed = bool(helper(self.root, python=self.python))
                self._log("shortcuts", "ensured", "changed=" + ("true" if changed else "false"))
            except Exception as exc:
                # Shortcut migration is best-effort and must never affect startup,
                # protocol output, or leak exception details.
                self._log("shortcuts", "failed", type(exc).__name__)

        thread = threading.Thread(
            target=worker, name="QSmithSidecarShortcuts", daemon=True
        )
        self._shortcut_thread = thread
        try:
            thread.start()
        except Exception as exc:
            self._log("shortcuts", "start_failed", type(exc).__name__)

    def _handle_shutdown(self, request_id: Any, payload: Mapping[str, Any]) -> None:
        reason = _sanitize_text(payload.get("reason", "unknown"), 40) or "unknown"
        self._respond(request_id, ok=True, payload={"accepted": True})
        with self._lock:
            state = self.state
            handle = self.handle
        if state in ("idle", "external_pending", "stopped"):
            if state == "external_pending":
                self._log("ownership", "external_declined")
            with self._lock:
                self.state = "stopped"
            self._emit_shutdown_complete(
                ok=True,
                waited_ms=0,
                child_exited=True,
                lock_released=True,
                port_released=True,
            )
            with self._lock:
                self.state = "stopped"
            self._request_exit()
            return
        if state == "failed" and handle is None:
            with self._lock:
                self.state = "stopped"
            self._emit_shutdown_complete(
                ok=True,
                waited_ms=0,
                child_exited=True,
                lock_released=True,
                port_released=True,
            )
            self._request_exit()
            return
        self._begin_stop(reason, exit_after=True)

    def _handle_confirm_port(self, request_id: Any, payload: Mapping[str, Any]) -> None:
        accept = payload.get("accept") is True
        port_value = payload.get("port")
        port: int | None = None
        if type(port_value) is int and 1 <= port_value <= 65535:
            port = port_value
        pending = self._pending_confirm
        if pending is None:
            self._respond(
                request_id,
                ok=False,
                error={"code": "no_pending_port", "message": "当前没有等待确认的端口切换。"},
            )
            return
        pending["result"] = (accept, port)
        pending["event"].set()
        self._respond(request_id, ok=True, payload={"accepted": accept, "port": port})

    # ------------------------------------------------------------------
    # Startup
    # ------------------------------------------------------------------
    def _check_update_pending(self) -> bool:
        lc = self.lc
        try:
            marker = None
            if callable(getattr(lc, "read_pending_restart", None)):
                marker = lc.read_pending_restart(self.root)
            pending_path = None
            path_fn = getattr(lc, "pending_restart_path", None)
            if callable(path_fn):
                pending_path = Path(path_fn(self.root))
            exists = isinstance(marker, dict)
            if not exists and pending_path is not None:
                try:
                    exists = pending_path.is_file() or pending_path.is_symlink()
                except OSError:
                    exists = False
            if not exists:
                return False
            if not isinstance(marker, dict):
                # A corrupt/empty marker must not leave every launch stuck in
                # the update handoff state.
                self._log("update", "invalid_pending_restart_cleared")
                self._clear_stale_pending_handoff()
                return False
            alive_check = getattr(lc, "updater_ready_alive", None)
            if callable(alive_check):
                try:
                    alive = bool(alive_check(self.root))
                except Exception:
                    alive = False
                if not alive:
                    # The updater that wrote the marker is gone. Starting the
                    # service will run pending transaction recovery if needed.
                    self._log("update", "stale_pending_restart_cleared")
                    self._clear_stale_pending_handoff()
                    return False
            return True
        except Exception:
            return False

    def _clear_stale_pending_handoff(self) -> None:
        lc = self.lc
        try:
            clear = getattr(lc, "clear_stale_update_handoff", None)
            if callable(clear):
                clear(self.root)
                return
            clear_pending = getattr(lc, "clear_pending_restart", None)
            if callable(clear_pending):
                clear_pending(self.root)
        except Exception:
            pass

    def _cancel_requested(self) -> bool:
        return bool(self._cancel_event.is_set() or self._shutdown_requested or self._updating)

    def _check_start_cancel(self) -> None:
        if self._cancel_requested() or self._stdin_closed:
            raise _StartCancelled()

    def _start_worker(self) -> None:
        try:
            self._start_sequence()
        except _PortCancelled:
            self._log("start", "port_change_cancelled")
            with self._lock:
                if not self._updating and not self._shutdown_requested:
                    self.state = "idle"
            if not self._updating and not self._shutdown_requested:
                self.protocol.event(
                    "error",
                    {
                        "code": "port_change_cancelled",
                        "message": "已取消换端口，未启动新的题库服务。",
                        "log_path": self._log_path(),
                    },
                )
        except _StartCancelled:
            self._log("start", "cancelled")
            with self._lock:
                if self.state == "starting":
                    self.state = "idle" if not self._updating and not self._shutdown_requested else self.state
        except Exception as exc:
            message = self._safe_message(exc)
            self._log("start", "failed", message)
            if self._updating or self._shutdown_requested:
                return
            with self._lock:
                self.state = "failed"
            self.protocol.event(
                "error",
                {
                    "code": "start_failed",
                    "message": message or "题库服务启动失败，请查看日志。",
                    "log_path": self._server_log_path(),
                },
            )

    def _start_sequence(self) -> None:
        self._check_start_cancel()
        if self._check_update_pending():
            self._enter_updating()
            return
        with self._lock:
            self.state = "starting"
            self._service_gone = False
            self._server_exit_reported = False
            self._marker_written = False
            self._monitor_fail_count = 0
        lc = self.lc
        preferred, fixed = lc.configured_port(self.root, warn=self._warn)
        self._log("start", "begin", f"preferred={preferred} fixed={fixed}")

        # 1. Existing service on the preferred port.
        try:
            preferred_busy = bool(lc.port_in_use(preferred))
        except Exception:
            preferred_busy = True
        if preferred_busy:
            probe, assessment = self._classify_existing(preferred)
        else:
            probe, assessment = None, None
        if assessment is not None:
            mode = assessment.mode
            if mode == "orphan":
                self._adopt(probe, preferred, report_mode="orphan", mode_label="orphan",
                            marker=assessment.marker, remember=True)
                return
            if mode == "external":
                self._enter_external(probe, preferred)
                return
            if mode == "starting":
                probe = self._wait_existing_starting(preferred)
                if probe is None:
                    self._check_start_cancel()
                    # Existing starter vanished while waiting; fall through to a
                    # fresh start on a free port.
                    probe2, assessment2 = self._classify_existing(preferred)
                    if assessment2 is not None:
                        if assessment2.mode == "orphan":
                            self._adopt(probe2, preferred, report_mode="orphan",
                                        mode_label="orphan", marker=assessment2.marker,
                                        remember=True)
                            return
                        if assessment2.mode == "external":
                            self._enter_external(probe2, preferred)
                            return
                else:
                    assessment2 = lc.assess_service(
                        self.root, preferred, probe=probe, desktop_locked=False
                    )
                    if assessment2.mode == "orphan":
                        self._adopt(probe, preferred, report_mode="orphan",
                                    mode_label="orphan", marker=assessment2.marker,
                                    remember=True)
                        return
                    if assessment2.mode == "external":
                        self._enter_external(probe, preferred)
                        return
            # foreign / unverified / none / owned: treat the port as occupied.

        # 2. Another port memory mismatch: runtime.lock is held but the
        # preferred port does not answer; look for our orphan on candidates.
        if assessment is None:
            self._check_start_cancel()
            try:
                busy = bool(lc.runtime_is_busy(self.root))
            except Exception:
                busy = False
            if busy:
                found = self._scan_owned_service(preferred, fixed)
                if found is not None:
                    port, probe = found
                    assessment = lc.assess_service(
                        self.root, port, probe=probe, desktop_locked=False
                    )
                    if assessment.mode == "orphan":
                        self._adopt(probe, port, report_mode="orphan",
                                    mode_label="orphan", marker=assessment.marker,
                                    remember=True)
                        return
                    if assessment.mode == "external":
                        self._enter_external(probe, port)
                        return

        # 3. Choose a free port (may ask the host to confirm a change).
        self._check_start_cancel()
        candidates = lc.candidate_ports(preferred, fixed)
        try:
            if not lc.port_in_use(preferred):
                port = preferred
            else:
                if fixed:
                    exhaustion = (
                        f"端口 {preferred} 被其他程序占用（QSMITH_PORT 固定端口）。"
                        "请关闭占用该端口的程序后重试。"
                    )
                else:
                    exhaustion = (
                        f"端口 {preferred} 被占用，候选端口已用尽。"
                        "请关闭占用端口的程序，或通过 QSMITH_PORT 指定其他端口。"
                    )
                port = lc.choose_available_port(
                    candidates,
                    unavailable={preferred},
                    confirm=self._confirm_port_change,
                    previous=preferred,
                    exhaustion_message=exhaustion,
                )
        except _PortCancelled:
            raise
        except lc.LauncherError as exc:
            message = self._safe_message(exc)
            self._log("start", "port_unavailable", message)
            with self._lock:
                self.state = "failed"
            if not self._updating and not self._shutdown_requested:
                self.protocol.event(
                    "error",
                    {
                        "code": "port_unavailable",
                        "message": message or "没有可用端口。",
                        "log_path": self._server_log_path(),
                    },
                )
            return
        self._check_start_cancel()
        with self._lock:
            self.port = port

        # 4. Spawn the service.
        launch_id = uuid.uuid4().hex
        self._log("start", "spawn", f"port={port}")
        try:
            handle = lc.start_service(
                self.root,
                self.python,
                port,
                launch_id=launch_id,
                log_name="server.log",
                mode="owned",
                extra_env={"QSMITH_DESKTOP": "1"},
            )
        except lc.LauncherError as exc:
            message = self._safe_message(exc)
            self._log("start", "spawn_failed", message)
            recovery_failed = self._is_update_recovery_error(exc)
            with self._lock:
                self.state = "failed"
            if not self._updating and not self._shutdown_requested:
                self.protocol.event(
                    "error",
                    {
                        "code": "update_recovery_failed" if recovery_failed else "start_failed",
                        "message": message or (
                            "更新恢复失败，已拒绝启动 QSmith Studio 服务。"
                            if recovery_failed
                            else "无法启动后台服务进程。"
                        ),
                        "log_path": (
                            self._recovery_error_log_path(exc)
                            if recovery_failed
                            else self._server_log_path()
                        ),
                    },
                )
            return
        with self._lock:
            self.handle = handle
            self.mode = "owned"
            self.port = port
        if self._cancel_requested():
            # The stop worker owns graceful cleanup of the spawned child.
            return

        result = lc.wait_until_ready(
            handle,
            timeout=self.start_timeout,
            cancel_event=self._cancel_event,
            remember_port=False,
            poll_interval=self.poll_interval,
        )
        if self._cancel_requested() or not result.ok and result.cancelled:
            self._log("start", "cancelled_wait")
            return
        if not result.ok:
            if result.child_exited:
                code = result.exit_code if result.exit_code is not None else -1
                self._log("start", "child_exited", f"code={code}")
                with self._lock:
                    self.state = "failed"
                if not self._updating and not self._shutdown_requested:
                    self.protocol.event(
                        "error",
                        {
                            "code": "service_start_failed",
                            "message": f"题库服务启动失败（退出码 {code}），请查看日志。",
                            "log_path": self._server_log_path(),
                        },
                    )
            elif result.timed_out:
                self._log("start", "timeout")
                with self._lock:
                    self.state = "failed"
                if not self._updating and not self._shutdown_requested:
                    self.protocol.event(
                        "error",
                        {
                            "code": "service_timeout",
                            "message": f"等待题库服务启动超过 {int(self.start_timeout)} 秒，请查看日志。",
                            "log_path": self._server_log_path(),
                        },
                    )
            else:
                detail = _sanitize_text(getattr(result, "detail", ""), 160)
                self._log("start", "not_ready", detail)
                with self._lock:
                    self.state = "failed"
                if not self._updating and not self._shutdown_requested:
                    self.protocol.event(
                        "error",
                        {
                            "code": "service_start_failed",
                            "message": detail or "题库服务尚未就绪，请查看日志。",
                            "log_path": self._server_log_path(),
                        },
                    )
            return
        try:
            lc.remember_port(self.root, port, warn=self._warn)
        except Exception:
            pass
        self._activate_from_probe(
            result.probe,
            launch_id=launch_id,
            handle=handle,
            mode="owned",
            report_mode="owned",
            pid=getattr(handle, "pid", None),
            port=port,
        )

    def _takeover_worker(self) -> None:
        try:
            if self._cancel_requested():
                return
            port = self.port
            probe = self.lc.probe_service(self.root, port, timeout=2.0)
            if not (probe.reachable and probe.owned and probe.ready):
                # The external service went away between the prompt and the
                # answer; start a fresh desktop-owned service instead.
                self._log("ownership", "takeover_service_gone")
                with self._lock:
                    self.state = "idle"
                self._start_sequence()
                return
            self._adopt(probe, port, report_mode="owned", mode_label="adopted",
                        marker=None, remember=False)
        except _StartCancelled:
            self._log("ownership", "takeover_cancelled")
        except Exception as exc:
            message = self._safe_message(exc)
            self._log("ownership", "takeover_failed", message)
            if self._updating or self._shutdown_requested:
                return
            with self._lock:
                self.state = "failed"
            self.protocol.event(
                "error",
                {
                    "code": "takeover_failed",
                    "message": message or "无法接管已有题库服务。",
                    "log_path": self._server_log_path(),
                },
            )

    def _classify_existing(self, port: int):
        lc = self.lc
        try:
            probe = lc.probe_service(self.root, port, timeout=1.5)
        except Exception as exc:
            self._log("probe", "failed", type(exc).__name__)
            return None, None
        if probe is None or not getattr(probe, "reachable", False):
            return None, None
        try:
            assessment = lc.assess_service(
                self.root, port, probe=probe, desktop_locked=False
            )
        except Exception as exc:
            self._log("probe", "assess_failed", type(exc).__name__)
            return None, None
        return probe, assessment

    def _wait_existing_starting(self, port: int):
        deadline = time.monotonic() + EXISTING_STARTING_TIMEOUT
        unreachable = 0
        lc = self.lc
        while time.monotonic() < deadline:
            if self._cancel_requested() or self._stdin_closed:
                raise _StartCancelled()
            probe = lc.probe_service(self.root, port, timeout=1.0)
            if getattr(probe, "ready", False) and getattr(probe, "owned", False):
                return probe
            if not getattr(probe, "reachable", False):
                unreachable += 1
                if unreachable >= 6 and not getattr(probe, "starting", False):
                    return None
            elif not getattr(probe, "owned", False):
                return None
            if self._cancel_event.wait(0.5):
                raise _StartCancelled()
        return None

    def _scan_owned_service(self, preferred: int, fixed: bool):
        lc = self.lc
        try:
            candidates = lc.candidate_ports(preferred, fixed)
        except Exception:
            candidates = [preferred]
        for port in candidates:
            if port == preferred:
                continue
            if self._cancel_requested() or self._stdin_closed:
                raise _StartCancelled()
            try:
                probe = lc.probe_service(self.root, port, timeout=0.4)
            except Exception:
                continue
            if (
                probe is not None
                and getattr(probe, "reachable", False)
                and getattr(probe, "owned", False)
                and getattr(probe, "ready", False)
            ):
                self._log("start", "found_owned_on_other_port", f"port={port}")
                return port, probe
        return None

    def _confirm_port_change(self, previous: int, proposed: int) -> bool:
        if self._cancel_requested() or self._stdin_closed:
            raise _StartCancelled()
        event = threading.Event()
        pending: dict[str, Any] = {"event": event, "result": None}
        with self._lock:
            self._pending_confirm = pending
        self._log("port", "conflict", f"preferred={previous} proposed={proposed}")
        self.protocol.event(
            "error",
            {
                "code": "port_conflict",
                "preferred": int(previous),
                "proposed": int(proposed),
                "warning": "草稿、选题篮和未保存的卷面信息仍保留在原地址，不会自动迁移到新端口。",
            },
        )
        deadline = time.monotonic() + self.confirm_timeout
        while True:
            if self._cancel_requested() or self._stdin_closed:
                with self._lock:
                    if self._pending_confirm is pending:
                        self._pending_confirm = None
                raise _StartCancelled()
            if event.wait(0.2):
                break
            if time.monotonic() >= deadline:
                with self._lock:
                    if self._pending_confirm is pending:
                        self._pending_confirm = None
                self._log("port", "confirm_timeout")
                raise _PortCancelled()
        with self._lock:
            if self._pending_confirm is pending:
                self._pending_confirm = None
            result = pending["result"]
        if result is None:
            raise _StartCancelled()
        accept, _host_port = result
        if not accept:
            raise _PortCancelled()
        return True

    def _resolve_pending_confirm(self, accept: bool) -> None:
        with self._lock:
            pending = self._pending_confirm
            if pending is None:
                return
            pending["result"] = (accept, None)
            pending["event"].set()

    def _adopt(
        self,
        probe: Any,
        port: int,
        *,
        report_mode: str,
        mode_label: str,
        marker: Mapping[str, Any] | None,
        remember: bool,
    ) -> None:
        lc = self.lc
        server_id = getattr(probe, "server_instance_id", None)
        if not isinstance(server_id, str) or not server_id:
            raise lc.LauncherError("已有题库服务缺少实例标识，无法接管。")
        handle = lc.ServiceHandle(
            child=None,
            launch_id=server_id,
            url=f"http://127.0.0.1:{port}",
            port=port,
            log_path=self.root / ".system_generated" / "server.log",
            mode=mode_label,
            root=self.root,
        )
        pid = None
        if isinstance(marker, Mapping) and type(marker.get("pid")) is int:
            pid = marker.get("pid")
        if remember:
            try:
                lc.remember_port(self.root, port, warn=self._warn)
            except Exception:
                pass
        self._log("ownership", "adopt", f"mode={mode_label} port={port}")
        self._activate_from_probe(
            probe,
            launch_id=server_id,
            handle=handle,
            mode=mode_label,
            report_mode=report_mode,
            pid=pid,
            port=port,
        )

    def _enter_external(self, probe: Any, port: int) -> None:
        server_id = getattr(probe, "server_instance_id", None)
        if not isinstance(server_id, str):
            server_id = ""
        with self._lock:
            self.state = "external_pending"
            self.mode = "external"
            self.port = port
            self.launch_id = server_id
            self.server_instance_id = server_id
            self.project_instance_id = getattr(probe, "project_instance_id", "") or ""
            self.handle = None
        self._log("ownership", "external_detected", f"port={port}")
        self.protocol.event(
            "ready",
            {
                "ipc_version": PROTOCOL_VERSION,
                "port": int(port),
                "url": f"http://127.0.0.1:{int(port)}/",
                "mode": "external",
                "launch_id": server_id,
                "server_instance_id": server_id,
                "project_instance_id": self.project_instance_id,
                "app_version": self.app_version,
                "service_version": "",
            },
        )

    def _activate_from_probe(
        self,
        probe: Any,
        *,
        launch_id: str,
        handle: Any,
        mode: str,
        report_mode: str,
        pid: Any,
        port: int,
    ) -> None:
        lc = self.lc
        server_id = getattr(probe, "server_instance_id", None)
        if not isinstance(server_id, str) or not server_id:
            server_id = launch_id
        if not isinstance(server_id, str) or not server_id:
            raise lc.LauncherError("服务实例标识无效。")
        marker_pid = pid if type(pid) is int and pid > 0 else None
        try:
            lc.write_owner_marker(
                self.root,
                server_instance_id=server_id,
                launch_id=launch_id,
                pid=marker_pid,
                port=int(port),
            )
        except Exception as exc:
            message = self._safe_message(exc)
            self._log("ownership", "marker_write_failed", message)
            with self._lock:
                self.state = "failed"
            if not self._updating and not self._shutdown_requested:
                self.protocol.event(
                    "error",
                    {
                        "code": "state_write_failed",
                        "message": message or "无法写入桌面服务所有权标记。",
                        "log_path": self._log_path(),
                    },
                )
            return
        with self._lock:
            self.state = "active"
            self.mode = mode
            self.port = int(port)
            self.launch_id = launch_id
            self.handle = handle
            self.server_instance_id = server_id
            self.project_instance_id = getattr(probe, "project_instance_id", "") or ""
            self._marker_written = True
            self._service_gone = False
            self._server_exit_reported = False
            self._monitor_fail_count = 0
        if self._cancel_requested():
            # A stop request raced with activation; the stop worker (or a
            # following shutdown command) will handle the marker/handle.
            self._log("ownership", "activated_during_cancel")
        self._log("service", "ready", f"mode={report_mode} port={port}")
        self.protocol.event(
            "ready",
            {
                "ipc_version": PROTOCOL_VERSION,
                "port": int(port),
                "url": f"http://127.0.0.1:{int(port)}/",
                "mode": report_mode,
                "launch_id": launch_id,
                "server_instance_id": server_id,
                "project_instance_id": self.project_instance_id,
                "app_version": self.app_version,
                "service_version": "",
            },
        )

    # ------------------------------------------------------------------
    # Shutdown / update handoff
    # ------------------------------------------------------------------
    def _emit_shutdown_complete(
        self,
        *,
        ok: bool,
        waited_ms: int,
        child_exited: bool,
        lock_released: bool,
        port_released: bool,
        error: str = "",
    ) -> None:
        payload: dict[str, Any] = {
            "ok": bool(ok),
            "waited_ms": int(max(0, waited_ms)),
            "child_exited": bool(child_exited),
            "lock_released": bool(lock_released),
            "port_released": bool(port_released),
        }
        if not ok:
            payload["error"] = _sanitize_text(error or "shutdown_failed", 200)
        self.protocol.event("shutdown_complete", payload)

    def _begin_stop(self, reason: str, *, exit_after: bool) -> None:
        with self._lock:
            if self._stop_thread is not None and self._stop_thread.is_alive():
                self._log("shutdown", "already_stopping", f"reason={reason}")
                return
            self._shutdown_requested = True
            self._cancel_event.set()
            self._resolve_pending_confirm(False)
            if self.state in ("active", "starting", "failed") and not self._updating:
                self.state = "stopping"
            worker = threading.Thread(
                target=self._stop_worker,
                args=(reason, exit_after),
                name="QSmithSidecarStop",
                daemon=True,
            )
            self._stop_thread = worker
        worker.start()

    def _wait_start_thread_for_stop(self, timeout: float) -> None:
        thread = self._start_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)

    def _wait_for_stop_thread(self, timeout: float) -> None:
        thread = self._stop_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)

    def _stop_worker(self, reason: str, exit_after: bool) -> None:
        started = time.monotonic()
        lc = self.lc
        self._wait_start_thread_for_stop(3.0)
        with self._lock:
            handle = self.handle
            port = self.port
            state = self.state
            service_gone = self._service_gone
        update_mode = reason == "update_handoff"
        timeout = self.update_stop_timeout if update_mode else self.stop_timeout
        deadline = started + timeout
        child_exited = False
        lock_released = False
        port_released = False
        ok = False
        error = ""
        try:
            if handle is None:
                ok = True
                child_exited = True
                lock_released = True
                port_released = True
            else:
                child = getattr(handle, "child", None)
                poll = getattr(child, "poll", None) if child is not None else None
                already_exited = bool(callable(poll) and poll() is not None) or service_gone
                final_wait = None
                request_error = ""
                if already_exited:
                    final_wait = lc.wait_for_shutdown(
                        self.root, handle if child is not None else None,
                        timeout=min(5.0, max(0.1, deadline - time.monotonic())),
                        port=port,
                    )
                else:
                    delivered = False
                    rejected = 0
                    while time.monotonic() < deadline:
                        if not delivered:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                break
                            try:
                                lc.request_shutdown(
                                    handle, self.root,
                                    timeout=max(1.0, min(5.0, remaining)),
                                )
                                delivered = True
                                self._log("shutdown", "request_accepted", f"reason={reason}")
                            except lc.ShutdownError as exc:
                                request_error = self._safe_message(exc)
                                self._log("shutdown", "request_failed",
                                          f"reason={reason} error={request_error}")
                                if "HTTP 403" in request_error or "HTTP 409" in request_error:
                                    rejected += 1
                                    if rejected >= 2:
                                        break
                            except Exception as exc:
                                request_error = self._safe_message(exc)
                                self._log("shutdown", "request_error",
                                          f"reason={reason} error={request_error}")
                        slice_timeout = min(1.0, max(0.0, deadline - time.monotonic()))
                        if slice_timeout <= 0:
                            break
                        wait = lc.wait_for_shutdown(
                            self.root,
                            handle if child is not None else None,
                            timeout=slice_timeout,
                            port=port,
                            poll_interval=0.1,
                        )
                        final_wait = wait
                        if wait.ok:
                            break
                        if child is not None:
                            poll2 = getattr(child, "poll", None)
                            if callable(poll2) and poll2() is not None:
                                final_wait = lc.wait_for_shutdown(
                                    self.root, handle,
                                    timeout=min(2.0, max(0.1, deadline - time.monotonic())),
                                    port=port,
                                )
                                break
                        if not delivered:
                            time.sleep(0.2)
                    if final_wait is None:
                        final_wait = lc.wait_for_shutdown(
                            self.root,
                            handle if child is not None else None,
                            timeout=0.5,
                            port=port,
                        )
                    elif not final_wait.ok and not delivered:
                        final_wait = lc.wait_for_shutdown(
                            self.root,
                            handle if child is not None else None,
                            timeout=min(1.0, max(0.1, deadline - time.monotonic())),
                            port=port,
                        )
                    if request_error and not final_wait.ok:
                        error = request_error
                if final_wait is not None:
                    ok = bool(final_wait.ok)
                    child_exited = bool(final_wait.child_exited)
                    lock_released = bool(final_wait.lock_released)
                    port_released = bool(final_wait.port_released)
                    if not ok:
                        detail = _sanitize_text(
                            getattr(final_wait, "detail", "") or "等待服务关闭超时。", 180
                        )
                        error = detail if not error else f"{error}；{detail}"
                if ok:
                    self._clear_marker_best_effort()
        except Exception as exc:
            ok = False
            error = self._safe_message(exc)
            self._log("shutdown", "stop_exception", error)
        waited_ms = int((time.monotonic() - started) * 1000)
        with self._lock:
            if ok:
                self.state = "stopped"
            elif state == "stopping":
                self.state = "failed"
        self._log("shutdown", "complete",
                  f"ok={'true' if ok else 'false'} waited_ms={waited_ms} reason={reason}")
        self._emit_shutdown_complete(
            ok=ok,
            waited_ms=waited_ms,
            child_exited=child_exited,
            lock_released=lock_released,
            port_released=port_released,
            error=error,
        )
        if exit_after and (ok or update_mode or reason == "host_eof"):
            self._request_exit()

    def _clear_marker_best_effort(self) -> None:
        try:
            self.lc.clear_owner_marker(self.root)
        except Exception:
            pass
        with self._lock:
            self._marker_written = False

    def _request_exit(self) -> None:
        self._exit_event.set()

    # ------------------------------------------------------------------
    # Update handoff
    # ------------------------------------------------------------------
    def _enter_updating(self) -> None:
        with self._lock:
            if self._updating:
                return
            self._updating = True
            self._cancel_event.set()
            self._resolve_pending_confirm(False)
            state = self.state
        self._log("update", "detected", f"state={state}")
        self.protocol.event("updating", {"log_path": self._log_path()})
        if state in ("idle", "external_pending", "stopped"):
            with self._lock:
                self.state = "stopped"
            self._emit_shutdown_complete(
                ok=True,
                waited_ms=0,
                child_exited=True,
                lock_released=True,
                port_released=True,
            )
            self._request_exit()
            return
        self._begin_stop("update_handoff", exit_after=True)

    # ------------------------------------------------------------------
    # Unexpected service exit
    # ------------------------------------------------------------------
    def _handle_service_gone(self, code: int, reason: str) -> None:
        with self._lock:
            if self._updating or self._shutdown_requested:
                return
            if self._stop_thread is not None and self._stop_thread.is_alive():
                return
            if self._server_exit_reported:
                return
            self._server_exit_reported = True
            self._service_gone = True
            self.state = "dead"
        self._clear_marker_best_effort()
        self._log("service", "exited", f"code={code} reason={reason}")
        self.protocol.event(
            "service_exited",
            {"code": int(code), "reason": _sanitize_text(reason, 40), "expected": False},
        )

    # ------------------------------------------------------------------
    # Health / update monitor
    # ------------------------------------------------------------------
    def _monitor_loop(self) -> None:
        lc = self.lc
        while not self._monitor_stop.wait(self.monitor_interval):
            try:
                with self._lock:
                    state = self.state
                    port = self.port
                    handle = self.handle
                    updating = self._updating
                    shutdown = self._shutdown_requested
                if updating or shutdown or self._exit_event.is_set():
                    continue
                if self._reader_thread is not None and self._stdin_closed:
                    continue
                if state in ("active", "starting", "external_pending"):
                    if self._check_update_pending():
                        self._log("update", "pending_restart_seen", f"state={state}")
                        self._queue.put(("monitor", {"kind": "updating"}))
                        return
                if state != "active":
                    continue
                with self._lock:
                    if self._server_exit_reported:
                        return
                child = getattr(handle, "child", None) if handle is not None else None
                if child is not None:
                    poll = getattr(child, "poll", None)
                    code = poll() if callable(poll) else None
                    if code is not None:
                        if self._check_update_pending():
                            self._queue.put(("monitor", {"kind": "updating"}))
                        else:
                            try:
                                exit_code = int(code) if code is not None else -1
                            except (TypeError, ValueError):
                                exit_code = -1
                            self._queue.put(
                                ("monitor", {"kind": "service_exited",
                                             "code": exit_code, "reason": "exited"})
                            )
                        return
                else:
                    try:
                        probe = lc.probe_service(self.root, port, timeout=1.0)
                    except Exception:
                        probe = None
                    healthy = bool(
                        probe is not None
                        and getattr(probe, "reachable", False)
                        and getattr(probe, "ready", False)
                        and getattr(probe, "owned", False)
                    )
                    if healthy:
                        self._monitor_fail_count = 0
                    else:
                        self._monitor_fail_count += 1
                        if self._monitor_fail_count >= 3:
                            if self._check_update_pending():
                                self._queue.put(("monitor", {"kind": "updating"}))
                            else:
                                self._queue.put(
                                    ("monitor", {"kind": "service_exited",
                                                 "code": -1, "reason": "unreachable"})
                                )
                            return
            except Exception as exc:
                self._log("monitor", "exception", type(exc).__name__)


def run_sidecar(
    root: Path,
    stdin: TextIO,
    stdout: TextIO,
    *,
    lifecycle: Any | None = None,
    python: str | None = None,
    stderr: TextIO | None = None,
    **options: Any,
) -> int:
    """Run the sidecar on the given streams (used by main and tests)."""
    lc = lifecycle if lifecycle is not None else load_lifecycle()
    protocol = stdout if isinstance(stdout, Protocol) else Protocol(stdout)
    sidecar = DesktopSidecar(
        root, protocol, lifecycle=lc, python=python, stderr=stderr, **options
    )
    return sidecar.run(stdin)


def _prepare_protocol_stream() -> TextIO:
    """Reserve the original stdout fd for protocol frames only."""
    try:
        sys.stdout.flush()
    except Exception:
        pass
    try:
        protocol_fd = os.dup(1)
    except OSError:
        return sys.stdout
    protocol_stream = os.fdopen(
        protocol_fd, "w", encoding="utf-8", newline="\n", buffering=1
    )
    try:
        os.dup2(2, 1)
    except OSError:
        pass
    try:
        sys.stdout = sys.stderr
    except Exception:
        pass
    return protocol_stream


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "QSmith Studio desktop sidecar: JSON-lines lifecycle protocol on "
            "stdin/stdout. Started by QSmith Studio.exe; not for direct use."
        )
    )
    parser.add_argument("--root", default=".", help="Project root directory")
    parser.add_argument("--python", default=None, help="Python used for uvicorn")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    # The sidecar is headless: update recovery failures must come back through
    # the protocol instead of blocking a hidden child on a native MessageBox.
    os.environ.setdefault("QSMITH_UPDATER_NO_DIALOG", "1")

    protocol_stream = _prepare_protocol_stream()
    protocol = Protocol(protocol_stream)
    try:
        lc = load_lifecycle()
    except Exception as exc:
        try:
            protocol.event(
                "error",
                {
                    "code": "lifecycle_missing",
                    "message": "缺少本地生命周期模块 scripts/local_lifecycle.py。",
                    "log_path": str(root / ".system_generated" / "desktop.log"),
                },
            )
        except Exception:
            pass
        print(f"[desktop-service] stage=startup code=lifecycle_missing error={type(exc).__name__}",
              file=sys.stderr, flush=True)
        return 2
    try:
        (root / ".system_generated").mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    except Exception:
        pass
    sidecar = DesktopSidecar(root, protocol, lifecycle=lc, python=args.python)
    return sidecar.run(sys.stdin)


if __name__ == "__main__":
    sys.exit(main())

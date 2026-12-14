"""Bounded, prompt-free records for AI request observability."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import threading
from typing import Any
from uuid import uuid4


class AIRequestLedger:
    """Keep a small in-process request history without retaining user content."""

    def __init__(self, max_records: int = 200):
        if type(max_records) is not int or max_records < 1:
            raise ValueError("max_records must be a positive integer")
        self._records = deque(maxlen=max_records)
        self._lock = threading.Lock()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def start(self, *, provider: str, model: str, operation: str) -> str:
        request_id = uuid4().hex
        with self._lock:
            self._records.append({
                "request_id": request_id,
                "provider": str(provider or ""),
                "model": str(model or ""),
                "operation": str(operation or "chat_completion"),
                "status": "started",
                "started_at": self._now(),
            })
        return request_id

    def finish(self, request_id: str, *, status: str, http_status: int | None = None,
               error_type: str | None = None, usage: dict[str, Any] | None = None) -> None:
        with self._lock:
            for record in reversed(self._records):
                if record["request_id"] != request_id:
                    continue
                record["status"] = str(status)
                record["finished_at"] = self._now()
                if type(http_status) is int and http_status >= 0:
                    record["http_status"] = http_status
                if error_type:
                    record["error_type"] = str(error_type)
                if isinstance(usage, dict):
                    safe_usage = {
                        key: value for key, value in usage.items()
                        if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
                        and type(value) is int and value >= 0
                    }
                    if safe_usage:
                        record["usage"] = safe_usage
                return

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(record) for record in self._records]


AI_REQUEST_LEDGER = AIRequestLedger()

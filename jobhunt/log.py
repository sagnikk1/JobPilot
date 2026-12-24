"""Lightweight structured logging for JobPilot."""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Any


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class _PlainFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        extra = getattr(record, "extra_fields", None)
        suffix = ""
        if isinstance(extra, dict) and extra:
            pairs = " ".join(f"{k}={v}" for k, v in extra.items())
            suffix = f" [{pairs}]"
        return f"{record.levelname:<7} {record.name}: {record.getMessage()}{suffix}"


def configure_logging(level: str | None = None, json_logs: bool | None = None) -> None:
    lvl_name = (level or os.getenv("JOBPILOT_LOG_LEVEL") or "INFO").upper()
    lvl = getattr(logging, lvl_name, logging.INFO)
    use_json = json_logs if json_logs is not None else (
        os.getenv("JOBPILOT_LOG_FORMAT", "").lower() == "json"
    )

    root = logging.getLogger("jobhunt")
    root.setLevel(lvl)
    root.handlers.clear()

    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(lvl)
    handler.setFormatter(_JsonFormatter() if use_json else _PlainFormatter())
    root.addHandler(handler)
    root.propagate = False


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logging.getLogger("jobhunt").handlers and os.getenv("JOBPILOT_AUTO_LOG", "1") == "1":
        # Keep default level WARNING unless explicitly configured by CLI/user,
        # so unit tests and clean CLI output are not cluttered.
        root = logging.getLogger("jobhunt")
        if not root.handlers:
            configure_logging(level=os.getenv("JOBPILOT_LOG_LEVEL", "WARNING"))
    return logger


def log_event(logger: logging.Logger, level: int, msg: str, **fields: Any) -> None:
    logger.log(level, msg, extra={"extra_fields": fields})

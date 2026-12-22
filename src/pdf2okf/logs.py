"""Structured logging to stderr, so stdout stays machine-readable."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

_RESERVED = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class _Formatter(logging.Formatter):
    def __init__(self, as_json: bool) -> None:
        super().__init__()
        self.as_json = as_json

    def format(self, record: logging.LogRecord) -> str:
        extra: dict[str, Any] = {k: v for k, v in vars(record).items() if k not in _RESERVED}
        if self.as_json:
            payload = {
                "time": self.formatTime(record),
                "level": record.levelname.lower(),
                "logger": record.name,
                "event": record.getMessage(),
                **extra,
            }
            if record.exc_info:
                payload["exception"] = self.formatException(record.exc_info)
            return json.dumps(payload, ensure_ascii=False, default=str)
        fields = " ".join(f"{k}={v}" for k, v in extra.items())
        line = f"{record.levelname.lower()}: {record.getMessage()}" + (f" [{fields}]" if fields else "")
        return line + ("\n" + self.formatException(record.exc_info) if record.exc_info else "")


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"pdf2okf.{name}")


def configure(verbosity: int = 0, as_json: bool = False) -> None:
    """0 shows warnings, 1 adds progress, 2 adds debug detail."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_Formatter(as_json))
    root = logging.getLogger("pdf2okf")
    root.handlers[:] = [handler]
    root.setLevel({-1: logging.ERROR, 0: logging.WARNING, 1: logging.INFO}.get(verbosity, logging.DEBUG))
    root.propagate = False

"""Logging with secret redaction (spec §11.4)."""

from __future__ import annotations

import logging
import re

_SECRET = re.compile(r"(?i)(password|passwd|token|secret|api[_-]?key|otp|pin)\s*[:=]\s*\S+")


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(str(record.msg))
        return True


def redact(text: str) -> str:
    return _SECRET.sub(lambda m: f"{m.group(1)}=***", text)


def get_logger(name: str = "psx_agent") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        h.addFilter(RedactingFilter())
        logger.addHandler(h)
        logger.setLevel(logging.INFO)
    return logger

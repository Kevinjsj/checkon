"""구조화(JSON Lines) 로그.

- 약관 원문, 사용자 입력 원문, 원본 파일명, 비밀 값은 로그에 남기지 않는다.
- 호출부는 extra={"fields": {...}}로 식별자·수치만 전달한다.
"""

from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)

_configured = False


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        rid = request_id_var.get()
        if rid:
            payload["request_id"] = rid
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(fields)
        if record.exc_info:
            # 스택 트레이스는 로컬 로그 파일에만 남기고 API 응답에는 노출하지 않는다.
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO", log_dir: Path | None = None) -> None:
    global _configured
    if _configured:
        return
    formatter = JsonFormatter()
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_dir / "app.jsonl", encoding="utf-8"))
    root = logging.getLogger("paper_company")
    root.setLevel(level)
    root.propagate = False
    for h in handlers:
        h.setFormatter(formatter)
        root.addHandler(h)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"paper_company.{name}")


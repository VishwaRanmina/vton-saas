import contextvars
import json
import logging
import sys
from datetime import UTC, datetime

from app.core.config import settings

# හැම async request එකකටම වෙන වෙනම Request ID එක තියාගන්න thread/task-safe box එකක්
request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)

# Standard Python LogRecord fields — මේවට අමතරව එන extra={} keys JSON එකට දානවා
_RESERVED_RECORD_ATTRS = frozenset(
    {
        "args", "asctime", "created", "exc_info", "exc_text", "filename",
        "funcName", "levelname", "levelno", "lineno", "module", "msecs",
        "message", "msg", "name", "pathname", "process", "processName",
        "relativeCreated", "stack_info", "thread", "threadName", "taskName",
    }
)


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_ctx.get(),
            "message": record.getMessage(),
        }

        # logger.info("done", extra={"store_id": "...", "cost_lkr": 22.5}) වගේ ඒවා catch කරනවා
        for key, value in record.__dict__.items():
            if key not in _RESERVED_RECORD_ATTRS and not key.startswith("_"):
                payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


class DevLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.now(UTC).strftime("%H:%M:%S")
        rid = request_id_ctx.get()
        base = f"{ts} | {record.levelname:<7} | req={rid} | {record.name} | {record.getMessage()}"
        if record.exc_info:
            return f"{base}\n{self.formatException(record.exc_info)}"
        return base


def setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(settings.LOG_LEVEL)

    # Uvicorn auto-reload වෙද්දී log පේළි 2-3 පාරක් duplicate වෙන එක නවත්වනවා
    root.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    if settings.ENVIRONMENT == "development":
        handler.setFormatter(DevLogFormatter())
    else:
        handler.setFormatter(JsonLogFormatter())

    root.addHandler(handler)

    # අනවශ්‍ය ලෙස spam වෙන third-party loggers නිහඬ කරනවා
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)
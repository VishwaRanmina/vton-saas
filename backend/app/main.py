import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.analytics import router as analytics_router
from app.api.shopify import router as shopify_router
from app.api.tryon import router as tryon_router
from app.core.config import settings
from app.core.database import engine, get_db
from app.core.logging import request_id_ctx, setup_logging
from app.services.jobs import reap_stuck_jobs
from app.services.storage import LocalStorageService, get_storage_service

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    logger.info(
        "API starting up",
        extra={
            "environment": settings.ENVIRONMENT,
            "mock_ai_mode": settings.MOCK_AI_MODE,
        },
    )
    async def cleanup_loop() -> None:
        while True:
            try:
                cutoff = time.time() - settings.AUTO_DELETE_MINUTES * 60
                deleted = await asyncio.to_thread(
                    get_storage_service().purge_expired,
                    cutoff,
                )
                reaped = await reap_stuck_jobs()
                if deleted:
                    logger.info("Expired try-on results deleted: %d", deleted)
                if reaped:
                    logger.info("Stuck try-on jobs refunded: %d", reaped)
            except Exception as exc:  # noqa: BLE001 - cleanup must not stop the API
                logger.error("Background cleanup failed: %s", type(exc).__name__)
            await asyncio.sleep(60)

    cleanup_task = asyncio.create_task(cleanup_loop())
    try:
        yield
    finally:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass
        logger.info("API shutting down")
        await engine.dispose()


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)
app.include_router(tryon_router)
app.include_router(analytics_router)
app.include_router(shopify_router)

_cors_origins = [
    origin.strip()
    for origin in settings.CORS_ALLOWED_ORIGINS.split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Publishable-Key", "X-Request-ID", "X-Turnstile-Token"],
)


class _BodyTooLarge(Exception):
    pass


class MaxRequestBodyMiddleware:
    def __init__(self, app, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        declared = headers.get(b"content-length")
        if declared:
            try:
                too_large = int(declared) > self.max_bytes
            except ValueError:
                too_large = True
            if too_large:
                await self._reject(send)
                return
        consumed = 0
        response_started = False

        async def guarded_receive():
            nonlocal consumed
            message = await receive()
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > self.max_bytes:
                    raise _BodyTooLarge
            return message

        async def guarded_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, guarded_receive, guarded_send)
        except _BodyTooLarge:
            if not response_started:
                await self._reject(send)

    async def _reject(self, send) -> None:
        body = b'{"detail":"Request body too large."}'
        await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


app.add_middleware(MaxRequestBodyMiddleware, max_bytes=settings.MAX_REQUEST_BODY_BYTES)


@app.get("/results/{object_key:path}")
async def read_local_result(
    object_key: str,
    expires: int,
    signature: str,
) -> Response:
    storage = get_storage_service()
    if not isinstance(storage, LocalStorageService) or not storage.verify_signed_request(
        object_key, expires, signature
    ):
        raise HTTPException(status_code=404, detail="Result not found.")
    try:
        path = storage._path(object_key)
        if not path.is_file() or path.is_symlink():
            raise HTTPException(status_code=404, detail="Result not found.")
        media_type = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
        }.get(path.suffix.lower(), "application/octet-stream")
        return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, no-store"})
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Result not found.") from exc


@app.get("/health")
async def health_check() -> dict[str, str | bool]:
    return {
        "status": "ok",
        "environment": settings.ENVIRONMENT,
        "mock_ai_mode": settings.MOCK_AI_MODE,
    }


@app.get("/ready")
async def readiness_check(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        logger.error("Database readiness check failed", extra={"exception_type": type(exc).__name__})
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ready", "database": "connected"}


@app.middleware("http")
async def request_id_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    req_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:8]
    token = request_id_ctx.set(req_id)
    start = time.perf_counter()
    try:
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000
        logger.info(
            "%s %s -> %d (%.1fms)",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
        )
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response
    finally:
        request_id_ctx.reset(token)

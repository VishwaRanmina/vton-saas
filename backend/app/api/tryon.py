import asyncio
import base64
import binascii
import hashlib
import io
import ipaddress
import logging
import math
import socket
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlparse, urlsplit

import httpx
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    HTTPException,
    Request,
    Response,
)
from PIL import Image, ImageOps
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import AsyncSessionLocal, get_db
from app.models import Product, ProductVariant, Store, TryOnJob, TryOnLog
from app.providers.base import ProviderError, ProviderRequest
from app.providers.registry import generate_with_fallback, get_provider
from app.schemas.tryon import TryOnRequest, TryOnResponse, fit_type_from_label
from app.services.alerts import send_error_alert
from app.services.billing import (
    InsufficientCreditsError,
    finalize_success,
    refund_credit,
    reserve_credit,
)
from app.services.cache import (
    build_cache_key_hash,
    has_cached_base_render,
    lookup_cache_entry,
    store_cache_entry,
)
from app.services.concurrency import run_with_store_limit
from app.services.quality_gate import (
    QualityGateError,
    enforce_rate_limit,
    validate_image_bytes,
)
from app.services.retention import cleanup_expired_result_files
from app.services.router import RouteDecision, RoutingInput, choose_route
from app.services.security import client_ip, verify_turnstile
from app.services.spend_guard import SpendCapExceededError, check_daily_spend_cap
from app.services.storage import get_storage_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["tryon"])

DbSession = Annotated[AsyncSession, Depends(get_db)]
PublishableKey = Annotated[str, Header(alias="X-Publishable-Key")]
OriginHeader = Annotated[str | None, Header(alias="Origin")]
RefererHeader = Annotated[str | None, Header(alias="Referer")]

_FORMAT_TO_MIME = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


def _decode_and_validate_image(data_b64: str, label: str) -> tuple[bytes, str, str]:
    raw_b64 = data_b64.strip()
    if "," in raw_b64 and raw_b64.lower().startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1]
    raw_b64 = "".join(raw_b64.split())
    try:
        raw_bytes = base64.b64decode(raw_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid base64 encoding for {label}.",
        ) from exc

    return _prepare_image_bytes(raw_bytes, label)


def _prepare_image_bytes(raw_bytes: bytes, label: str) -> tuple[bytes, str, str]:
    try:
        _, _, img_hash = validate_image_bytes(raw_bytes)
    except QualityGateError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=f"{label}: {exc.message}",
        ) from exc

    with Image.open(io.BytesIO(raw_bytes)) as img:
        fmt = (img.format or "JPEG").upper()
        if fmt in {"AVIF", "MPO"}:
            converted = io.BytesIO()
            ImageOps.exif_transpose(img).convert("RGB").save(
                converted,
                format="JPEG",
                quality=90,
                optimize=True,
            )
            raw_bytes = converted.getvalue()
            try:
                validate_image_bytes(raw_bytes)
            except QualityGateError as exc:
                raise HTTPException(
                    status_code=exc.http_status,
                    detail=f"{label}: converted image failed validation.",
                ) from exc
            return raw_bytes, "image/jpeg", img_hash
    return raw_bytes, _FORMAT_TO_MIME.get(fmt, "image/jpeg"), img_hash


def _validate_garment_image_url(url: str) -> str:
    parsed = urlsplit(url)
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or len(url) > 2048
    ):
        raise HTTPException(status_code=400, detail="Garment image URL is not allowed.")

    try:
        port = parsed.port or 443
        try:
            addresses = {ipaddress.ip_address(parsed.hostname)}
        except ValueError:
            addresses = {
                ipaddress.ip_address(record[4][0])
                for record in socket.getaddrinfo(
                    parsed.hostname,
                    port,
                    type=socket.SOCK_STREAM,
                )
            }
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail="Garment image host could not be validated.",
        ) from exc

    if not addresses or any(not address.is_global for address in addresses):
        raise HTTPException(
            status_code=400,
            detail="Garment image URL must resolve only to public IP addresses.",
        )
    return url


async def _fetch_garment_image(url: str) -> tuple[bytes, str, str]:
    try:
        safe_url = await asyncio.wait_for(
            asyncio.to_thread(_validate_garment_image_url, url),
            timeout=15.0,
        )
    except TimeoutError as exc:
        raise HTTPException(
            status_code=400,
            detail="Garment image host could not be validated.",
        ) from exc
    chunks = bytearray()
    try:
        async with asyncio.timeout(15.0):
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(15.0),
                follow_redirects=False,
                trust_env=False,
            ) as client, client.stream("GET", safe_url) as response:
                if 300 <= response.status_code < 400:
                    raise HTTPException(
                        status_code=400,
                        detail="Garment image redirects are not allowed.",
                    )
                response.raise_for_status()
                declared_length = response.headers.get("content-length")
                if declared_length and int(declared_length) > 5 * 1024 * 1024:
                    raise HTTPException(
                        status_code=413,
                        detail="Garment image exceeds 5 MB limit.",
                    )
                async for chunk in response.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > 5 * 1024 * 1024:
                        raise HTTPException(
                            status_code=413,
                            detail="Garment image exceeds 5 MB limit.",
                        )
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, TimeoutError) as exc:
        raise HTTPException(
            status_code=400,
            detail="Garment image could not be fetched safely.",
        ) from exc
    return _prepare_image_bytes(bytes(chunks), "garment_image")


def _normalize_allowed_domain(entry: str) -> str:
    cleaned = entry.strip().lower().rstrip("/")
    if "://" in cleaned:
        parsed = urlparse(cleaned)
        return (parsed.netloc or parsed.path).lower()
    return cleaned.split("/")[0]


def _is_origin_allowed(
    allowed_domains: list[str] | None,
    origin: str | None,
    referer: str | None,
    *,
    allow_empty: bool = False,
) -> bool:
    if not allowed_domains:
        return allow_empty

    source = origin or referer
    if not source:
        return False

    parsed = urlparse(source)
    if not parsed.netloc:
        return False

    req_netloc = parsed.netloc.lower()
    req_host = (parsed.hostname or "").lower()

    for raw in allowed_domains:
        allowed = _normalize_allowed_domain(raw)
        if not allowed:
            continue
        if allowed == "*":
            return True
        if ":" in allowed:
            if req_netloc == allowed:
                return True
        elif req_host == allowed:
            return True
    return False


async def _resolve_variant(
    db: AsyncSession,
    *,
    store_id: uuid.UUID,
    product_id: uuid.UUID | None,
    variant_id: uuid.UUID | None,
    external_sku: str | None,
) -> tuple[uuid.UUID | None, ProductVariant | None]:
    clean_sku = external_sku.strip() if external_sku else ""

    if variant_id is None and not clean_sku:
        if product_id is not None:
            exists = await db.scalar(
                select(Product.id).where(
                    Product.id == product_id,
                    Product.store_id == store_id,
                )
            )
            if exists is None:
                raise HTTPException(
                    status_code=404,
                    detail="Product not found for this store.",
                )
        return product_id, None

    if variant_id is not None:
        variant = await db.scalar(
            select(ProductVariant).where(
                ProductVariant.id == variant_id,
                ProductVariant.store_id == store_id,
            )
        )
    else:
        variant = await db.scalar(
            select(ProductVariant).where(
                ProductVariant.external_sku == clean_sku,
                ProductVariant.store_id == store_id,
            )
        )

    if variant is None:
        raise HTTPException(
            status_code=404,
            detail="Variant not found for this store.",
        )

    if clean_sku and variant.external_sku != clean_sku:
        raise HTTPException(
            status_code=400,
            detail="external_sku does not match variant_id.",
        )

    if product_id is not None and product_id != variant.product_id:
        raise HTTPException(
            status_code=400,
            detail="variant does not belong to product_id.",
        )

    return variant.product_id, variant


async def _decide_route(
    db: AsyncSession,
    *,
    store_id: uuid.UUID,
    product_id: uuid.UUID | None,
    variant: ProductVariant | None,
    model_source: str,
    selected_size: str,
    garment_category: str,
    fit_style: str,
    measurement_tag: str,
    img_hash: str,
) -> RouteDecision:
    if variant is None:
        if product_id is None:
            return choose_route(RoutingInput())
        category = await db.scalar(
            select(Product.category).where(
                Product.id == product_id,
                Product.store_id == store_id,
            )
        )
        return choose_route(RoutingInput(category=category or "tops"))

    category = await db.scalar(
        select(Product.category).where(
            Product.id == variant.product_id,
            Product.store_id == store_id,
        )
    )

    base_cached = False
    if (
        settings.MOCK_AI_MODE
        and variant.recolor_safe
        and not variant.is_base_variant
    ):
        base_cached = await has_cached_base_render(
            db,
            store_id=store_id,
            product_id=variant.product_id,
            model_source=model_source,
            selected_size=selected_size,
            garment_category=garment_category,
            fit_style=fit_style,
            measurement_tag=measurement_tag,
            img_hash=img_hash,
        )

    return choose_route(
        RoutingInput(
            has_logo_or_text=variant.has_logo_or_text,
            has_complex_print=variant.has_complex_print,
            recolor_safe=variant.recolor_safe,
            is_base_variant=variant.is_base_variant,
            garment_photo_type=variant.garment_photo_type,
            has_base_render_cached=base_cached,
            category=category or "tops",
        )
    )


async def _generate_provider_result(provider_req: ProviderRequest):
    if settings.MOCK_AI_MODE:
        provider = get_provider(provider_req.route, mock_ai_mode=True)
        return await provider.generate(provider_req)
    return await generate_with_fallback(provider_req, mock_ai_mode=False)


def _build_provider_request(
    payload: TryOnRequest,
    *,
    store_id: uuid.UUID,
    log_id: uuid.UUID,
    route: str,
    user_bytes: bytes | None,
    user_mime: str,
    garment_bytes: bytes | None,
    garment_mime: str,
) -> ProviderRequest:
    return ProviderRequest(
        tryon_log_id=log_id,
        store_id=store_id,
        route=route,
        model_source=payload.model_source,
        selected_size=payload.selected_size,
        simulate_failure=payload.simulate_failure,
        user_image_bytes=user_bytes,
        user_image_mime=user_mime,
        garment_image_bytes=garment_bytes,
        garment_image_mime=garment_mime,
        fit_style=payload.fit_style,
        shoulder_cm=payload.shoulder_cm,
        hip_cm=payload.hip_cm,
        garment_category=payload.garment_category,
    )


async def _run_queued_job(
    *,
    job_id: uuid.UUID,
    store_id: uuid.UUID,
    provider_req: ProviderRequest,
    cache_key_hash: str | None,
    variant_id: uuid.UUID | None,
) -> None:
    async with AsyncSessionLocal() as db:
        claimed_job_id = await db.scalar(
            update(TryOnJob)
            .where(
                TryOnJob.id == job_id,
                TryOnJob.store_id == store_id,
                TryOnJob.status == "queued",
            )
            .values(status="processing", updated_at=func.now())
            .returning(TryOnJob.id)
            .execution_options(synchronize_session=False)
        )
        if claimed_job_id is None:
            return
        await db.commit()
        job = await db.scalar(
            select(TryOnJob).where(
                TryOnJob.id == claimed_job_id,
                TryOnJob.store_id == store_id,
            )
        )
        if job is None:
            return
        result = None
        try:
            result = await run_with_store_limit(
                store_id,
                lambda: _generate_provider_result(provider_req),
                timeout_seconds=float(settings.JOB_TIMEOUT_SECONDS),
            )
            job.status = "succeeded"
            job.result_storage_key = result.result_storage_key
            job.expires_at = datetime.now(UTC) + timedelta(
                minutes=settings.AUTO_DELETE_MINUTES
            )
            log = await db.scalar(
                select(TryOnLog).where(
                    TryOnLog.id == provider_req.tryon_log_id,
                    TryOnLog.store_id == store_id,
                )
            )
            if log is not None:
                log.storage_object_key = result.result_storage_key
            finalized = await finalize_success(
                db,
                tryon_log_id=provider_req.tryon_log_id,
                store_id=store_id,
                provider_used=result.provider_used,
                processing_time_ms=result.processing_time_ms,
                api_cost_lkr=result.api_cost_lkr,
                expires_in_minutes=settings.AUTO_DELETE_MINUTES,
            )
            if not finalized:
                if result.result_storage_key:
                    get_storage_service().delete_object(result.result_storage_key)
                return
            if cache_key_hash and variant_id and result.result_storage_key:
                try:
                    await store_cache_entry(
                        db,
                        store_id=store_id,
                        variant_id=variant_id,
                        cache_key_hash=cache_key_hash,
                        result_storage_key=result.result_storage_key,
                    )
                except Exception as cache_exc:  # noqa: BLE001 - cache is optional
                    await db.rollback()
                    logger.warning(
                        "Try-on cache write failed log=%s exception_type=%s",
                        provider_req.tryon_log_id,
                        type(cache_exc).__name__,
                    )
        except Exception as exc:  # noqa: BLE001 - reserved credits must be refunded
            await db.rollback()
            error_code = (
                exc.error_code
                if isinstance(exc, ProviderError)
                else "PROVIDER_TIMEOUT"
                if isinstance(exc, TimeoutError)
                else "PROVIDER_INTERNAL_ERROR"
            )
            logger.error(
                "Queued try-on failed store=%s log=%s code=%s exception_type=%s",
                store_id,
                provider_req.tryon_log_id,
                error_code,
                type(exc).__name__,
            )
            if result is not None and result.result_storage_key:
                try:
                    get_storage_service().delete_object(result.result_storage_key)
                except (OSError, RuntimeError, ValueError):
                    logger.warning("Failed to remove uncommitted try-on result object.")
            await refund_credit(
                db,
                tryon_log_id=provider_req.tryon_log_id,
                store_id=store_id,
                error_code=error_code,
            )
            job = await db.scalar(
                select(TryOnJob).where(
                    TryOnJob.id == job_id,
                    TryOnJob.store_id == store_id,
                )
            )
            if job is not None:
                job.status = "failed"
                job.error_code = error_code
                await db.commit()
            await send_error_alert(
                "Queued Try-On Failed",
                f"store={store_id} log={provider_req.tryon_log_id} code={error_code}",
            )


@router.post("/tryon", response_model=TryOnResponse)
async def create_tryon(
    payload: TryOnRequest,
    request: Request,
    db: DbSession,
    publishable_key: PublishableKey,
    background_tasks: BackgroundTasks,
    response: Response,
    origin: OriginHeader = None,
    referer: RefererHeader = None,
) -> TryOnResponse:
    store = await db.scalar(
        select(Store).where(
            Store.publishable_key == publishable_key,
            Store.is_active.is_(True),
        )
    )
    if store is None:
        raise HTTPException(status_code=401, detail="Invalid or inactive store key.")

    allow_empty_domains = (
        settings.ENVIRONMENT == "development" and settings.ALLOW_EMPTY_ALLOWED_DOMAINS
    )
    if not _is_origin_allowed(
        store.allowed_domains,
        origin,
        referer,
        allow_empty=allow_empty_domains,
    ):
        raise HTTPException(
            status_code=403,
            detail="Origin not allowed for this store.",
        )

    try:
        enforce_rate_limit(
            store.id,
            payload.session_fingerprint,
            ip_address=client_ip(request),
        )
    except QualityGateError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.message,
        ) from exc

    resolved_product_id, variant = await _resolve_variant(
        db,
        store_id=store.id,
        product_id=payload.product_id,
        variant_id=payload.variant_id,
        external_sku=payload.external_sku,
    )
    resolved_variant_id = variant.id if variant is not None else None

    await asyncio.to_thread(
        cleanup_expired_result_files,
        settings.RESULTS_DIR,
        settings.AUTO_DELETE_MINUTES,
    )

    user_bytes: bytes | None = None
    user_mime = "image/jpeg"
    garment_bytes: bytes | None = None
    garment_mime = "image/jpeg"
    measurement = payload.shoulder_cm if payload.garment_category == "top" else payload.hip_cm
    measurement_tag = (
        f"sh:{measurement:.1f}"
        if payload.garment_category == "top" and measurement is not None
        else f"hip:{measurement:.1f}"
        if measurement is not None
        else "sh:auto"
        if payload.garment_category == "top"
        else "hip:auto"
    )
    effective_img_hash = hashlib.sha256(
        payload.session_fingerprint.encode("utf-8")
    ).hexdigest()

    if not settings.MOCK_AI_MODE:
        if not payload.user_image_base64:
            raise HTTPException(status_code=400, detail="Upload your photo first.")
        user_bytes, user_mime, user_hash = _decode_and_validate_image(
            payload.user_image_base64,
            "user_image",
        )
        if payload.garment_image_base64:
            garment_bytes, garment_mime, garment_hash = _decode_and_validate_image(
                payload.garment_image_base64,
                "garment_image",
            )
        else:
            garment_url = payload.garment_image_url or (
                variant.raw_image_url if variant is not None else None
            )
            if not garment_url:
                raise HTTPException(
                    status_code=400,
                    detail="A garment image is required for real AI mode.",
                )
            garment_bytes, garment_mime, garment_hash = await _fetch_garment_image(
                garment_url
            )
        effective_img_hash = hashlib.sha256(
            f"{user_hash}:{garment_hash}".encode()
        ).hexdigest()

    cache_key_hash: str | None = None
    if resolved_variant_id is not None and not payload.simulate_failure:
        cache_key_hash = build_cache_key_hash(
            store_id=store.id,
            variant_id=resolved_variant_id,
            model_source=payload.model_source,
            selected_size=payload.selected_size,
            garment_category=payload.garment_category,
            fit_style=payload.fit_style,
            measurement_tag=measurement_tag,
            img_hash=effective_img_hash,
        )
        cached = await lookup_cache_entry(
            db,
            store_id=store.id,
            cache_key_hash=cache_key_hash,
        )
        if cached is not None:
            return TryOnResponse(
                tryon_log_id=None,
                cache_entry_id=cached.id,
                status="success",
                replayed=False,
                cache_hit=True,
                provider_used="cache_hit",
                result_image_url=get_storage_service().get_signed_url(
                        cached.result_storage_key,
                        min(
                            settings.STORAGE_URL_EXPIRY_SECONDS,
                            (cached.expires_in_minutes or settings.AUTO_DELETE_MINUTES) * 60,
                        ),
                ),
                    credits_remaining=store.credits_remaining,
                expires_in_minutes=(
                    cached.expires_in_minutes or settings.AUTO_DELETE_MINUTES
                ),
            )

    try:
        ip_address = client_ip(request)
        if not await verify_turnstile(payload.turnstile_token, ip_address):
            raise HTTPException(status_code=403, detail="Bot verification failed.")
        await check_daily_spend_cap(db, cap_lkr=settings.DAILY_SPEND_CAP_LKR)
    except SpendCapExceededError as exc:
        await send_error_alert("Daily Spend Cap Reached", str(exc))
        raise HTTPException(
            status_code=503,
            detail="Daily AI limit reached. Please try again later.",
        ) from exc

    decision = await _decide_route(
        db,
        store_id=store.id,
        product_id=resolved_product_id,
        variant=variant,
        model_source=payload.model_source,
        selected_size=payload.selected_size,
        garment_category=payload.garment_category,
        fit_style=payload.fit_style,
        measurement_tag=measurement_tag,
        img_hash=effective_img_hash,
    )

    try:
        reserve = await reserve_credit(
            db,
            store_id=store.id,
            session_fingerprint=payload.session_fingerprint,
            model_source=payload.model_source,
            selected_size=payload.selected_size,
            fit_type=fit_type_from_label(payload.fit_style),
            expires_in_minutes=settings.AUTO_DELETE_MINUTES,
            idempotency_key=payload.idempotency_key,
            product_id=resolved_product_id,
            variant_id=resolved_variant_id,
        )
    except InsufficientCreditsError as exc:
        raise HTTPException(
            status_code=402,
            detail="Insufficient credits. Please top up.",
        ) from exc

    provider_req = _build_provider_request(
        payload,
        store_id=store.id,
        log_id=reserve.log.id,
        route=decision.route,
        user_bytes=user_bytes,
        user_mime=user_mime,
        garment_bytes=garment_bytes,
        garment_mime=garment_mime,
    )

    if reserve.replayed:
        existing_job = await db.scalar(
            select(TryOnJob).where(
                TryOnJob.store_id == store.id,
                TryOnJob.tryon_log_id == reserve.log.id,
            )
        )
        recovered_job = False
        if (
            existing_job is None
            and reserve.log.status == "pending"
            and settings.ASYNC_TRYON_JOBS
        ):
            existing_job = TryOnJob(
                id=reserve.log.id,
                store_id=store.id,
                tryon_log_id=reserve.log.id,
                status="queued",
                expires_at=datetime.now(UTC) + timedelta(seconds=settings.JOB_TIMEOUT_SECONDS),
            )
            try:
                db.add(existing_job)
                await db.flush()
                await db.commit()
                await db.refresh(existing_job)
                recovered_job = True
            except IntegrityError:
                await db.rollback()
                existing_job = await db.scalar(
                    select(TryOnJob).where(
                        TryOnJob.store_id == store.id,
                        TryOnJob.tryon_log_id == reserve.log.id,
                    )
                )
            except Exception as exc:  # noqa: BLE001 - refund if replay enqueue fails
                await db.rollback()
                await refund_credit(
                    db,
                    tryon_log_id=reserve.log.id,
                    store_id=store.id,
                    error_code="JOB_ENQUEUE_FAILED",
                )
                logger.error(
                    "Replay enqueue failed store=%s log=%s exception_type=%s",
                    store.id,
                    reserve.log.id,
                    type(exc).__name__,
                )
                return TryOnResponse(
                    tryon_log_id=reserve.log.id,
                    status="failed",
                    replayed=True,
                    error_code="JOB_ENQUEUE_FAILED",
                    expires_in_minutes=settings.AUTO_DELETE_MINUTES,
                )
        if (
            recovered_job
            and existing_job is not None
            and existing_job.status == "queued"
        ):
            background_tasks.add_task(
                _run_queued_job,
                job_id=existing_job.id,
                store_id=store.id,
                provider_req=provider_req,
                cache_key_hash=cache_key_hash,
                variant_id=resolved_variant_id,
            )
        if existing_job is not None and existing_job.status in {"queued", "processing"}:
            response.status_code = 202
        replay_status = (
            existing_job.status if existing_job is not None else reserve.log.status
        )
        replay_url = None
        if (
            existing_job is not None
            and existing_job.status == "succeeded"
            and existing_job.result_storage_key
            and get_storage_service().object_exists(existing_job.result_storage_key)
        ):
            replay_url = get_storage_service().get_signed_url(
                existing_job.result_storage_key, settings.STORAGE_URL_EXPIRY_SECONDS
            )
        elif existing_job is not None and existing_job.status == "succeeded":
            replay_status = "failed"
        return TryOnResponse(
            job_id=existing_job.id if existing_job is not None else None,
            tryon_log_id=reserve.log.id,
            status=replay_status,
            replayed=True,
            provider_used=reserve.log.provider_used,
            result_image_url=replay_url,
            credits_remaining=None,
            error_code=existing_job.error_code if existing_job is not None else reserve.log.error_code,
            expires_in_minutes=settings.AUTO_DELETE_MINUTES,
        )

    if settings.ASYNC_TRYON_JOBS:
        job = TryOnJob(
            id=reserve.log.id,
            store_id=store.id,
            tryon_log_id=reserve.log.id,
            status="queued",
            expires_at=datetime.now(UTC) + timedelta(seconds=settings.JOB_TIMEOUT_SECONDS),
        )
        enqueue_error: Exception | None = None
        try:
            db.add(job)
            await db.flush()
            await db.commit()
            await db.refresh(job)
        except IntegrityError:
            await db.rollback()
            job = await db.scalar(
                select(TryOnJob).where(
                    TryOnJob.store_id == store.id,
                    TryOnJob.tryon_log_id == reserve.log.id,
                )
            )
            if job is None:
                enqueue_error = RuntimeError("Job row could not be recovered.")
        except Exception as exc:  # noqa: BLE001 - refund if enqueue fails unexpectedly
            await db.rollback()
            enqueue_error = exc
        if enqueue_error is not None:
            new_balance = await refund_credit(
                db,
                tryon_log_id=reserve.log.id,
                store_id=store.id,
                error_code="JOB_ENQUEUE_FAILED",
            )
            logger.error(
                "Try-on enqueue failed store=%s log=%s exception_type=%s",
                store.id,
                reserve.log.id,
                type(enqueue_error).__name__,
            )
            return TryOnResponse(
                tryon_log_id=reserve.log.id,
                status="failed",
                replayed=False,
                credits_remaining=new_balance,
                error_code="JOB_ENQUEUE_FAILED",
                expires_in_minutes=settings.AUTO_DELETE_MINUTES,
            )
        if job.status == "queued":
            background_tasks.add_task(
                _run_queued_job,
                job_id=job.id,
                store_id=store.id,
                provider_req=provider_req,
                cache_key_hash=cache_key_hash,
                variant_id=resolved_variant_id,
            )
            response.status_code = 202
        return TryOnResponse(
            job_id=job.id,
            tryon_log_id=reserve.log.id,
            status=job.status,
            replayed=False,
            route_reason=decision.reason,
            credits_remaining=reserve.balance_after,
            expires_in_minutes=settings.AUTO_DELETE_MINUTES,
        )

    try:
        result = await run_with_store_limit(
            store.id,
            lambda: _generate_provider_result(provider_req),
            timeout_seconds=float(settings.PROVIDER_TIMEOUT_SECONDS + 5),
        )
    except Exception as exc:  # noqa: BLE001 - refund all provider-side failures
        error_code = (
            exc.error_code
            if isinstance(exc, ProviderError)
            else "PROVIDER_TIMEOUT"
            if isinstance(exc, TimeoutError)
            else "PROVIDER_INTERNAL_ERROR"
        )
        logger.error(
            "Try-on provider failed [%s] store=%s log=%s exception_type=%s",
            error_code,
            store.id,
            reserve.log.id,
            type(exc).__name__,
        )
        new_balance = await refund_credit(
            db,
            tryon_log_id=reserve.log.id,
            store_id=store.id,
            error_code=error_code,
        )
        await send_error_alert(
            "Try-On Provider Failed",
            f"store={store.id} log={reserve.log.id} code={error_code}",
        )
        return TryOnResponse(
            tryon_log_id=reserve.log.id,
            status="failed",
            replayed=False,
            route_reason=decision.reason,
            credits_remaining=new_balance,
            error_code=error_code,
            expires_in_minutes=settings.AUTO_DELETE_MINUTES,
        )

    reserve.log.storage_object_key = result.result_storage_key
    await finalize_success(
        db,
        tryon_log_id=reserve.log.id,
        store_id=store.id,
        provider_used=result.provider_used,
        processing_time_ms=result.processing_time_ms,
        api_cost_lkr=result.api_cost_lkr,
        expires_in_minutes=settings.AUTO_DELETE_MINUTES,
    )

    if (
        cache_key_hash is not None
        and resolved_variant_id is not None
        and result.result_storage_key is not None
    ):
        await store_cache_entry(
            db,
            store_id=store.id,
            variant_id=resolved_variant_id,
            cache_key_hash=cache_key_hash,
            result_storage_key=result.result_storage_key,
            mask_storage_key=None,
        )

    return TryOnResponse(
        tryon_log_id=reserve.log.id,
        status="success",
        replayed=False,
        cache_hit=False,
        provider_used=result.provider_used,
        route_reason=decision.reason,
        result_image_url=result.result_image_url,
        credits_remaining=reserve.balance_after,
        scan_summary=result.scan_summary,
        expires_in_minutes=settings.AUTO_DELETE_MINUTES,
    )


@router.get("/tryon/jobs/{job_id}", response_model=TryOnResponse)
async def get_tryon_job(
    job_id: uuid.UUID,
    db: DbSession,
    publishable_key: PublishableKey,
    origin: OriginHeader = None,
    referer: RefererHeader = None,
) -> TryOnResponse:
    store = await db.scalar(
        select(Store).where(
            Store.publishable_key == publishable_key,
            Store.is_active.is_(True),
        )
    )
    if store is None:
        raise HTTPException(status_code=401, detail="Invalid or inactive store key.")
    allow_empty_domains = (
        settings.ENVIRONMENT == "development" and settings.ALLOW_EMPTY_ALLOWED_DOMAINS
    )
    if not _is_origin_allowed(store.allowed_domains, origin, referer, allow_empty=allow_empty_domains):
        raise HTTPException(status_code=403, detail="Origin not allowed for this store.")
    job = await db.scalar(
        select(TryOnJob).where(TryOnJob.id == job_id, TryOnJob.store_id == store.id)
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Try-on job not found.")
    result_url = None
    expires_in_minutes = settings.AUTO_DELETE_MINUTES
    if job.status == "succeeded" and job.result_storage_key:
        if job.expires_at is not None:
            expires_in_minutes = max(
                0,
                math.ceil((job.expires_at - datetime.now(UTC)).total_seconds() / 60),
            )
        if expires_in_minutes <= 0 or not get_storage_service().object_exists(job.result_storage_key):
            get_storage_service().delete_object(job.result_storage_key)
            job.status = "failed"
            job.error_code = "RESULT_EXPIRED"
            job.result_storage_key = None
            await db.commit()
        else:
            result_url = get_storage_service().get_signed_url(
                job.result_storage_key,
                min(settings.STORAGE_URL_EXPIRY_SECONDS, expires_in_minutes * 60),
            )
    return TryOnResponse(
        job_id=job.id,
        tryon_log_id=job.tryon_log_id,
        status=job.status,
        replayed=False,
        result_image_url=result_url,
        credits_remaining=store.credits_remaining,
        error_code=job.error_code,
        expires_in_minutes=expires_in_minutes,
    )

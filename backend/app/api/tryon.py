import base64
import binascii
import hashlib
import io
import logging
import uuid
from typing import Annotated
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.models import Product, ProductVariant, Store
from app.providers.base import ProviderError, ProviderRequest
from app.providers.registry import get_provider
from app.schemas.tryon import TryOnRequest, TryOnResponse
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
from app.services.router import RouteDecision, RoutingInput, choose_route
from app.services.spend_guard import SpendCapExceededError, check_daily_spend_cap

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

    try:
        _, _, img_hash = validate_image_bytes(raw_bytes)
    except QualityGateError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=f"{label}: {exc.message}",
        ) from exc

    with Image.open(io.BytesIO(raw_bytes)) as img:
        fmt = (img.format or "JPEG").upper()
    return raw_bytes, _FORMAT_TO_MIME.get(fmt, "image/jpeg"), img_hash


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
) -> bool:
    if not allowed_domains:
        return True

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


@router.post("/tryon", response_model=TryOnResponse)
async def create_tryon(
    payload: TryOnRequest,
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

    if not _is_origin_allowed(store.allowed_domains, origin, referer):
        raise HTTPException(
            status_code=403,
            detail="Origin not allowed for this store.",
        )

    try:
        enforce_rate_limit(store.id, payload.session_fingerprint)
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

    user_bytes: bytes | None = None
    user_mime = "image/jpeg"
    garment_bytes: bytes | None = None
    garment_mime = "image/jpeg"
    shoulder_tag = (
        f"{payload.shoulder_cm:.1f}" if payload.shoulder_cm is not None else "auto"
    )
    effective_img_hash = hashlib.sha256(
        f"{payload.session_fingerprint}:{payload.fit_style}:{shoulder_tag}".encode()
    ).hexdigest()

    if not settings.MOCK_AI_MODE:
        if not payload.user_image_base64 or not payload.garment_image_base64:
            raise HTTPException(
                status_code=400,
                detail="Upload both your photo and garment photo first.",
            )
        user_bytes, user_mime, user_hash = _decode_and_validate_image(
            payload.user_image_base64,
            "user_image",
        )
        garment_bytes, garment_mime, garment_hash = _decode_and_validate_image(
            payload.garment_image_base64,
            "garment_image",
        )
        effective_img_hash = hashlib.sha256(
            f"{user_hash}:{garment_hash}:{payload.fit_style}:{shoulder_tag}".encode()
        ).hexdigest()

    cache_key_hash: str | None = None
    if resolved_variant_id is not None and not payload.simulate_failure:
        cache_key_hash = build_cache_key_hash(
            store_id=store.id,
            variant_id=resolved_variant_id,
            model_source=payload.model_source,
            selected_size=payload.selected_size,
            img_hash=effective_img_hash,
        )
        cached = await lookup_cache_entry(
            db,
            store_id=store.id,
            cache_key_hash=cache_key_hash,
        )
        if cached is not None:
            return TryOnResponse(
                tryon_log_id=cached.id,
                status="success",
                replayed=False,
                cache_hit=True,
                provider_used="cache_hit",
                result_image_url=cached.result_storage_key,
                credits_remaining=None,
            )

    try:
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
        img_hash=effective_img_hash,
    )

    try:
        reserve = await reserve_credit(
            db,
            store_id=store.id,
            session_fingerprint=payload.session_fingerprint,
            model_source=payload.model_source,
            selected_size=payload.selected_size,
            idempotency_key=payload.idempotency_key,
            product_id=resolved_product_id,
            variant_id=resolved_variant_id,
        )
    except InsufficientCreditsError as exc:
        raise HTTPException(
            status_code=402,
            detail="Insufficient credits. Please top up.",
        ) from exc

    if reserve.replayed:
        return TryOnResponse(
            tryon_log_id=reserve.log.id,
            status=reserve.log.status,
            replayed=True,
            provider_used=reserve.log.provider_used,
            credits_remaining=None,
            error_code=reserve.log.error_code,
        )

    provider = get_provider(
        decision.route,
        mock_ai_mode=settings.MOCK_AI_MODE,
    )
    provider_req = ProviderRequest(
        tryon_log_id=reserve.log.id,
        store_id=store.id,
        route=decision.route,
        model_source=payload.model_source,
        selected_size=payload.selected_size,
        simulate_failure=payload.simulate_failure,
        user_image_bytes=user_bytes,
        user_image_mime=user_mime,
        garment_image_bytes=garment_bytes,
        garment_image_mime=garment_mime,
        fit_style=payload.fit_style,
        shoulder_cm=payload.shoulder_cm,
    )

    try:
        result = await run_with_store_limit(
            store.id,
            lambda: provider.generate(provider_req),
            timeout_seconds=80.0,
        )
    except (ProviderError, TimeoutError) as exc:
        error_code = (
            exc.error_code
            if isinstance(exc, ProviderError)
            else "PROVIDER_TIMEOUT"
        )
        logger.error("Provider failed [%s]: %s", error_code, exc)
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
        )

    await finalize_success(
        db,
        tryon_log_id=reserve.log.id,
        store_id=store.id,
        provider_used=result.provider_used,
        processing_time_ms=result.processing_time_ms,
        api_cost_lkr=result.api_cost_lkr,
    )

    if cache_key_hash is not None and resolved_variant_id is not None:
        await store_cache_entry(
            db,
            store_id=store.id,
            variant_id=resolved_variant_id,
            cache_key_hash=cache_key_hash,
            result_storage_key=result.result_image_url,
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
    )
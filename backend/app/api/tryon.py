import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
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
from app.services.quality_gate import QualityGateError, enforce_rate_limit
from app.services.router import RouteDecision, RoutingInput, choose_route
from app.services.spend_guard import SpendCapExceededError, check_daily_spend_cap

router = APIRouter(prefix="/api/v1", tags=["tryon"])

DbSession = Annotated[AsyncSession, Depends(get_db)]
PublishableKey = Annotated[str, Header(alias="X-Publishable-Key")]


async def _resolve_variant_and_route(
    db: AsyncSession,
    *,
    store_id: uuid.UUID,
    product_id: uuid.UUID | None,
    variant_id: uuid.UUID | None,
    model_source: str,
    selected_size: str,
    img_hash: str,
) -> tuple[uuid.UUID | None, RouteDecision]:
    if variant_id is None:
        if product_id is None:
            return None, choose_route(RoutingInput())
        category = await db.scalar(
            select(Product.category).where(
                Product.id == product_id,
                Product.store_id == store_id,
            )
        )
        if category is None:
            raise HTTPException(
                status_code=404,
                detail="Product not found for this store.",
            )
        return product_id, choose_route(RoutingInput(category=category))

    variant = await db.scalar(
        select(ProductVariant).where(
            ProductVariant.id == variant_id,
            ProductVariant.store_id == store_id,
        )
    )
    if variant is None:
        raise HTTPException(
            status_code=404,
            detail="Variant not found for this store.",
        )

    if product_id is not None and product_id != variant.product_id:
        raise HTTPException(
            status_code=400,
            detail="variant_id does not belong to product_id.",
        )

    category = await db.scalar(
        select(Product.category).where(
            Product.id == variant.product_id,
            Product.store_id == store_id,
        )
    )

    base_cached = False
    if variant.recolor_safe and not variant.is_base_variant:
        base_cached = await has_cached_base_render(
            db,
            store_id=store_id,
            product_id=variant.product_id,
            model_source=model_source,
            selected_size=selected_size,
            img_hash=img_hash,
        )

    decision = choose_route(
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
    return variant.product_id, decision


@router.post("/tryon", response_model=TryOnResponse)
async def create_tryon(
    payload: TryOnRequest,
    db: DbSession,
    publishable_key: PublishableKey,
) -> TryOnResponse:
    if not settings.MOCK_AI_MODE:
        raise HTTPException(
            status_code=501,
            detail="Real AI providers are not enabled yet.",
        )

    store = await db.scalar(
        select(Store).where(
            Store.publishable_key == publishable_key,
            Store.is_active.is_(True),
        )
    )
    if store is None:
        raise HTTPException(status_code=401, detail="Invalid or inactive store key.")

    try:
        enforce_rate_limit(store.id, payload.session_fingerprint)
    except QualityGateError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.message,
        ) from exc

    cache_key_hash: str | None = None
    if payload.variant_id is not None and not payload.simulate_failure:
        cache_key_hash = build_cache_key_hash(
            store_id=store.id,
            variant_id=payload.variant_id,
            model_source=payload.model_source,
            selected_size=payload.selected_size,
            img_hash=payload.session_fingerprint,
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

    resolved_product_id, decision = await _resolve_variant_and_route(
        db,
        store_id=store.id,
        product_id=payload.product_id,
        variant_id=payload.variant_id,
        model_source=payload.model_source,
        selected_size=payload.selected_size,
        img_hash=payload.session_fingerprint,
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
            variant_id=payload.variant_id,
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
    )

    try:
        result = await run_with_store_limit(
            store.id,
            lambda: provider.generate(provider_req),
        )
    except (ProviderError, TimeoutError) as exc:
        error_code = (
            exc.error_code
            if isinstance(exc, ProviderError)
            else "PROVIDER_TIMEOUT"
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
        )

    await finalize_success(
        db,
        tryon_log_id=reserve.log.id,
        store_id=store.id,
        provider_used=result.provider_used,
        processing_time_ms=result.processing_time_ms,
        api_cost_lkr=result.api_cost_lkr,
    )

    if cache_key_hash is not None and payload.variant_id is not None:
        await store_cache_entry(
            db,
            store_id=store.id,
            variant_id=payload.variant_id,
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
    )
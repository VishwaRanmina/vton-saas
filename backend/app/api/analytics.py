from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.tryon import _is_origin_allowed
from app.core.config import settings
from app.core.database import get_db
from app.models import (
    Product,
    ProductVariant,
    Store,
    StorefrontEvent,
    TryOnFeedback,
    TryOnLog,
)
from app.schemas.analytics import StorefrontEventRequest, TryOnFeedbackRequest
from app.services.quality_gate import QualityGateError, enforce_rate_limit
from app.services.security import client_ip

router = APIRouter(prefix="/api/v1", tags=["analytics"])
DbSession = Annotated[AsyncSession, Depends(get_db)]
PublishableKey = Annotated[str, Header(alias="X-Publishable-Key")]


async def _verified_store(
    db: AsyncSession, publishable_key: str, origin: str | None, referer: str | None
) -> Store:
    store = await db.scalar(
        select(Store).where(
            Store.publishable_key == publishable_key,
            Store.is_active.is_(True),
        )
    )
    if store is None:
        raise HTTPException(status_code=401, detail="Invalid or inactive store key.")
    bypass = settings.ENVIRONMENT == "development" and settings.ALLOW_EMPTY_ALLOWED_DOMAINS
    if not _is_origin_allowed(store.allowed_domains, origin, referer, allow_empty=bypass):
        raise HTTPException(status_code=403, detail="Origin not allowed for this store.")
    return store


@router.post("/events", status_code=202)
async def create_event(
    payload: StorefrontEventRequest,
    request: Request,
    db: DbSession,
    publishable_key: PublishableKey,
    origin: Annotated[str | None, Header(alias="Origin")] = None,
    referer: Annotated[str | None, Header(alias="Referer")] = None,
) -> dict[str, str]:
    store = await _verified_store(db, publishable_key, origin, referer)
    try:
        enforce_rate_limit(
            store.id,
            payload.session_fingerprint,
            ip_address=client_ip(request),
            max_requests=60,
        )
    except QualityGateError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.message) from exc
    product_id = payload.product_id
    if product_id is not None:
        found = await db.scalar(
            select(Product.id).where(Product.id == product_id, Product.store_id == store.id)
        )
        if found is None:
            raise HTTPException(status_code=404, detail="Product not found.")
    if payload.variant_id is not None:
        variant = await db.scalar(
            select(ProductVariant).where(
                ProductVariant.id == payload.variant_id,
                ProductVariant.store_id == store.id,
            )
        )
        if variant is None:
            raise HTTPException(status_code=404, detail="Variant not found.")
        if product_id is not None and variant.product_id != product_id:
            raise HTTPException(status_code=404, detail="Variant not found.")
        product_id = variant.product_id
    if payload.tryon_log_id is not None:
        owns_log = await db.scalar(
            select(TryOnLog.id).where(
                TryOnLog.id == payload.tryon_log_id,
                TryOnLog.store_id == store.id,
            )
        )
        if owns_log is None:
            raise HTTPException(status_code=404, detail="Try-on log not found.")
    db.add(
        StorefrontEvent(
            store_id=store.id,
            product_id=product_id,
            variant_id=payload.variant_id,
            tryon_log_id=payload.tryon_log_id,
            session_fingerprint=payload.session_fingerprint,
            event_type=payload.event_type,
        )
    )
    await db.commit()
    return {"status": "accepted"}


@router.post("/feedback", status_code=202)
async def create_feedback(
    payload: TryOnFeedbackRequest,
    request: Request,
    db: DbSession,
    publishable_key: PublishableKey,
    origin: Annotated[str | None, Header(alias="Origin")] = None,
    referer: Annotated[str | None, Header(alias="Referer")] = None,
) -> dict[str, str]:
    store = await _verified_store(db, publishable_key, origin, referer)
    try:
        enforce_rate_limit(
            store.id,
            str(payload.tryon_log_id),
            ip_address=client_ip(request),
            max_requests=20,
        )
    except QualityGateError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.message) from exc
    owns_log = await db.scalar(
        select(TryOnLog.id).where(
            TryOnLog.id == payload.tryon_log_id,
            TryOnLog.store_id == store.id,
        )
    )
    if owns_log is None:
        raise HTTPException(status_code=404, detail="Try-on log not found.")
    feedback = await db.scalar(
        select(TryOnFeedback).where(
            TryOnFeedback.tryon_log_id == payload.tryon_log_id,
            TryOnFeedback.store_id == store.id,
        )
    )
    if feedback is None:
        feedback = TryOnFeedback(
            tryon_log_id=payload.tryon_log_id,
            store_id=store.id,
            rating=payload.rating,
            reason_code=payload.reason_code,
        )
        db.add(feedback)
    else:
        feedback.rating = payload.rating
        feedback.reason_code = payload.reason_code
    await db.commit()
    return {"status": "accepted"}

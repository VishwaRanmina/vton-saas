import asyncio
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.models import Store
from app.schemas.tryon import TryOnRequest, TryOnResponse
from app.services.billing import (
    InsufficientCreditsError,
    finalize_success,
    refund_credit,
    reserve_credit,
)

router = APIRouter(prefix="/api/v1", tags=["tryon"])

DbSession = Annotated[AsyncSession, Depends(get_db)]
PublishableKey = Annotated[str, Header(alias="X-Publishable-Key")]


@router.post("/tryon", response_model=TryOnResponse)
async def create_tryon(
    payload: TryOnRequest,
    db: DbSession,
    publishable_key: PublishableKey,
) -> TryOnResponse:
    if not settings.MOCK_AI_MODE:
        raise HTTPException(
            status_code=501,
            detail="Real AI providers are not enabled yet (Stage 4).",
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
        reserve = await reserve_credit(
            db,
            store_id=store.id,
            session_fingerprint=payload.session_fingerprint,
            model_source=payload.model_source,
            selected_size=payload.selected_size,
            idempotency_key=payload.idempotency_key,
            product_id=payload.product_id,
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

    start = time.perf_counter()
    await asyncio.sleep(0.3)

    if payload.simulate_failure:
        new_balance = await refund_credit(
            db,
            tryon_log_id=reserve.log.id,
            store_id=store.id,
            error_code="MOCK_SIMULATED_FAILURE",
        )
        return TryOnResponse(
            tryon_log_id=reserve.log.id,
            status="failed",
            replayed=False,
            credits_remaining=new_balance,
            error_code="MOCK_SIMULATED_FAILURE",
        )

    elapsed_ms = int((time.perf_counter() - start) * 1000)
    await finalize_success(
        db,
        tryon_log_id=reserve.log.id,
        store_id=store.id,
        provider_used="mock_v1",
        processing_time_ms=elapsed_ms,
    )
    return TryOnResponse(
        tryon_log_id=reserve.log.id,
        status="success",
        replayed=False,
        provider_used="mock_v1",
        result_image_url=f"https://example.com/mock-results/{reserve.log.id}.jpg",
        credits_remaining=reserve.balance_after,
    )
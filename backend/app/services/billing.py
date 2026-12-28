import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CreditTransaction, Store, TryOnLog


class InsufficientCreditsError(Exception):
    """Raised when a store has 0 credits left (or is inactive)."""


@dataclass(frozen=True)
class ReserveResult:
    log: TryOnLog
    balance_after: int | None
    replayed: bool


async def _get_by_idempotency(
    db: AsyncSession,
    store_id: uuid.UUID,
    idempotency_key: str,
) -> TryOnLog | None:
    return await db.scalar(
        select(TryOnLog).where(
            TryOnLog.store_id == store_id,
            TryOnLog.idempotency_key == idempotency_key,
        )
    )


async def reserve_credit(
    db: AsyncSession,
    *,
    store_id: uuid.UUID,
    session_fingerprint: str,
    model_source: str,
    selected_size: str,
    idempotency_key: str | None = None,
    product_id: uuid.UUID | None = None,
    variant_id: uuid.UUID | None = None,
    fit_type: str | None = None,
    expires_in_minutes: int = 15,
) -> ReserveResult:
    if idempotency_key is not None:
        existing = await _get_by_idempotency(db, store_id, idempotency_key)
        if existing is not None:
            return ReserveResult(log=existing, balance_after=None, replayed=True)

    deduct_stmt = (
        update(Store)
        .where(
            Store.id == store_id,
            Store.is_active.is_(True),
            Store.credits_remaining >= 1,
        )
        .values(credits_remaining=Store.credits_remaining - 1)
        .returning(Store.credits_remaining)
        .execution_options(synchronize_session=False)
    )
    new_balance = await db.scalar(deduct_stmt)
    if new_balance is None:
        await db.rollback()
        raise InsufficientCreditsError("Not enough credits or store inactive.")

    log = TryOnLog(
        store_id=store_id,
        product_id=product_id,
        variant_id=variant_id,
        idempotency_key=idempotency_key,
        session_fingerprint=session_fingerprint,
        model_source=model_source,
        selected_size=selected_size,
        fit_type=fit_type,
        expires_at=datetime.now(UTC) + timedelta(minutes=expires_in_minutes),
        status="pending",
    )
    db.add(log)

    try:
        await db.flush()
        db.add(
            CreditTransaction(
                store_id=store_id,
                tryon_log_id=log.id,
                txn_type="tryon_deduct",
                delta_credits=-1,
                balance_after=new_balance,
            )
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if idempotency_key is not None:
            existing = await _get_by_idempotency(db, store_id, idempotency_key)
            if existing is not None:
                return ReserveResult(
                    log=existing,
                    balance_after=None,
                    replayed=True,
                )
        raise

    await db.refresh(log)
    return ReserveResult(log=log, balance_after=new_balance, replayed=False)


async def finalize_success(
    db: AsyncSession,
    *,
    tryon_log_id: uuid.UUID,
    store_id: uuid.UUID,
    provider_used: str,
    processing_time_ms: int,
    api_cost_lkr: Decimal = Decimal("0.00"),
    expires_in_minutes: int = 15,
) -> bool:
    stmt = (
        update(TryOnLog)
        .where(
            TryOnLog.id == tryon_log_id,
            TryOnLog.store_id == store_id,
            TryOnLog.status == "pending",
        )
        .values(
            status="success",
            provider_used=provider_used,
            processing_time_ms=processing_time_ms,
            api_cost_lkr=api_cost_lkr,
            expires_at=datetime.now(UTC) + timedelta(minutes=expires_in_minutes),
        )
        .returning(TryOnLog.id)
        .execution_options(synchronize_session=False)
    )
    updated_id = await db.scalar(stmt)
    if updated_id is None:
        await db.rollback()
        return False
    await db.commit()
    return True

async def refund_credit(
    db: AsyncSession,
    *,
    tryon_log_id: uuid.UUID,
    store_id: uuid.UUID,
    error_code: str,
    status: str = "failed",
) -> int | None:
    if status not in ("failed", "rejected_quality"):
        raise ValueError(f"Invalid refund status: {status}")

    claim_stmt = (
        update(TryOnLog)
        .where(
            TryOnLog.id == tryon_log_id,
            TryOnLog.store_id == store_id,
            TryOnLog.status == "pending",
        )
        .values(status=status, error_code=error_code)
        .returning(TryOnLog.id)
        .execution_options(synchronize_session=False)
    )
    claimed_id = await db.scalar(claim_stmt)
    if claimed_id is None:
        await db.rollback()
        return None

    new_balance = await db.scalar(
        update(Store)
        .where(Store.id == store_id)
        .values(credits_remaining=Store.credits_remaining + 1)
        .returning(Store.credits_remaining)
        .execution_options(synchronize_session=False)
    )
    if new_balance is None:
        await db.rollback()
        return None

    db.add(
        CreditTransaction(
            store_id=store_id,
            tryon_log_id=tryon_log_id,
            txn_type="refund",
            delta_credits=1,
            balance_after=new_balance,
        )
    )
    await db.commit()
    return new_balance

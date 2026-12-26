from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TryOnLog


class SpendCapExceededError(Exception):
    """Raised when daily AI provider spend reaches the configured cap."""


async def get_today_spend_lkr(db: AsyncSession) -> Decimal:
    day_start = datetime.now(UTC).replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )
    total = await db.scalar(
        select(
            func.coalesce(func.sum(TryOnLog.api_cost_lkr), Decimal("0.00"))
        ).where(
            TryOnLog.created_at >= day_start,
            TryOnLog.status == "success",
        )
    )
    return Decimal(total) if total is not None else Decimal("0.00")


async def check_daily_spend_cap(
    db: AsyncSession,
    *,
    cap_lkr: Decimal,
) -> Decimal:
    spent = await get_today_spend_lkr(db)
    if cap_lkr > Decimal("0.00") and spent >= cap_lkr:
        raise SpendCapExceededError(
            f"Daily spend cap reached: LKR {spent} / {cap_lkr}"
        )
    return spent
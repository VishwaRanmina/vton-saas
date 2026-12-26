import asyncio

from sqlalchemy import select

from app.core.database import AsyncSessionLocal, engine
from app.models import Store, TryOnLog
from app.services.billing import refund_credit


async def main() -> None:
    try:
        async with AsyncSessionLocal() as db:
            store = await db.scalar(
                select(Store).where(Store.owner_email == "founder@ceylonthreads.lk")
            )
            log = await db.scalar(
                select(TryOnLog).where(
                    TryOnLog.store_id == store.id,
                    TryOnLog.idempotency_key == "dev-test-001",
                )
            )
            if log is None:
                print("Log not found")
                return

            new_balance = await refund_credit(
                db,
                tryon_log_id=log.id,
                store_id=store.id,
                error_code="MOCK_TIMEOUT",
            )
            print("refunded balance:", new_balance)
    finally:
        await engine.dispose()


asyncio.run(main())
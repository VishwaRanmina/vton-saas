import asyncio

from sqlalchemy import select

from app.core.database import AsyncSessionLocal, engine
from app.models import Store


async def main() -> None:
    try:
        async with AsyncSessionLocal() as db:
            store = await db.scalar(
                select(Store).where(Store.owner_email == "founder@ceylonthreads.lk")
            )
            if store is None:
                print("Store not found.")
                return
            print("BEFORE:", store.allowed_domains)
            store.allowed_domains = ["localhost:5500", "127.0.0.1:8000"]
            await db.commit()
            await db.refresh(store)
            print("AFTER:", store.allowed_domains)
    finally:
        await engine.dispose()


asyncio.run(main())
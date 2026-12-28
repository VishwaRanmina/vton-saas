from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime

from sqlalchemy import delete, select

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models import CacheEntry, Store
from app.services.storage import get_storage_service

# Run with `python -m scripts.cleanup_expired`; production cron may invoke this every 5 minutes.

async def cleanup() -> tuple[int, int]:
    cutoff_epoch = time.time() - settings.AUTO_DELETE_MINUTES * 60
    deleted_objects = await asyncio.to_thread(
        get_storage_service().purge_expired, cutoff_epoch
    )
    removed_cache_rows = 0
    async with AsyncSessionLocal() as db:
        store_ids = (await db.scalars(select(Store.id))).all()
        storage = get_storage_service()
        for store_id in store_ids:
            scoped = (
                await db.scalars(
                    select(CacheEntry).where(CacheEntry.store_id == store_id)
                )
            ).all()
            stale_ids = [
                entry.id
                for entry in scoped
                if entry.expires_at <= datetime.now(UTC)
                or not storage.object_exists(entry.result_storage_key)
            ]
            if stale_ids:
                result = await db.execute(
                    delete(CacheEntry).where(
                        CacheEntry.store_id == store_id,
                        CacheEntry.id.in_(stale_ids),
                    )
                )
                removed_cache_rows += int(result.rowcount or 0)
        await db.commit()
    return deleted_objects, removed_cache_rows


def main() -> int:
    objects, cache_rows = asyncio.run(cleanup())
    print(f"expired_objects_deleted={objects} stale_cache_rows_removed={cache_rows}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

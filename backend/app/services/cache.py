import hashlib
import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import CacheEntry, ProductVariant
from app.services.storage import get_storage_service


@dataclass(frozen=True)
class CachedRender:
    id: uuid.UUID
    result_storage_key: str
    mask_storage_key: str | None
    hit_count: int
    expires_in_minutes: int | None = None


def build_cache_key_hash(
    *,
    store_id: uuid.UUID,
    variant_id: uuid.UUID,
    model_source: str,
    selected_size: str,
    garment_category: str,
    fit_style: str,
    measurement_tag: str,
    img_hash: str,
) -> str:
    raw = (
        f"{store_id}|{variant_id}|{model_source}|{selected_size}|"
        f"{garment_category}|{fit_style}|{measurement_tag}|{img_hash}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def lookup_cache_entry(
    db: AsyncSession,
    *,
    store_id: uuid.UUID,
    cache_key_hash: str,
) -> CachedRender | None:
    now = datetime.now(UTC)
    stmt = (
        update(CacheEntry)
        .where(
            CacheEntry.store_id == store_id,
            CacheEntry.cache_key_hash == cache_key_hash,
            CacheEntry.expires_at > now,
        )
        .values(hit_count=CacheEntry.hit_count + 1)
        .returning(
            CacheEntry.id,
            CacheEntry.result_storage_key,
            CacheEntry.mask_storage_key,
            CacheEntry.hit_count,
            CacheEntry.expires_at,
        )
        .execution_options(synchronize_session=False)
    )
    row = (await db.execute(stmt)).first()
    if row is None:
        return None
    row_id, result_key, mask_key, hit_count, expires_at = row
    storage = get_storage_service()
    expires_in_minutes = max(1, math.ceil((expires_at - now).total_seconds() / 60))
    if not storage.object_exists(result_key):
        await db.execute(
            delete(CacheEntry).where(
                CacheEntry.store_id == store_id,
                CacheEntry.id == row_id,
            )
        )
        await db.commit()
        return None
    await db.commit()
    return CachedRender(
        id=row_id,
        result_storage_key=result_key,
        mask_storage_key=mask_key,
        hit_count=hit_count,
        expires_in_minutes=expires_in_minutes,
    )


async def has_cached_base_render(
    db: AsyncSession,
    *,
    store_id: uuid.UUID,
    product_id: uuid.UUID,
    model_source: str,
    selected_size: str,
    garment_category: str,
    fit_style: str,
    measurement_tag: str,
    img_hash: str,
) -> bool:
    base_ids = (
        await db.scalars(
            select(ProductVariant.id).where(
                ProductVariant.store_id == store_id,
                ProductVariant.product_id == product_id,
                ProductVariant.is_base_variant.is_(True),
            )
        )
    ).all()
    if not base_ids:
        return False

    now = datetime.now(UTC)
    for base_id in base_ids:
        key_hash = build_cache_key_hash(
            store_id=store_id,
            variant_id=base_id,
            model_source=model_source,
            selected_size=selected_size,
            garment_category=garment_category,
            fit_style=fit_style,
            measurement_tag=measurement_tag,
            img_hash=img_hash,
        )
        found = await db.scalar(
            select(CacheEntry.id).where(
                CacheEntry.store_id == store_id,
                CacheEntry.cache_key_hash == key_hash,
                CacheEntry.expires_at > now,
            )
        )
        if found is not None:
            return True
    return False


async def store_cache_entry(
    db: AsyncSession,
    *,
    store_id: uuid.UUID,
    variant_id: uuid.UUID,
    cache_key_hash: str,
    result_storage_key: str,
    mask_storage_key: str | None = None,
    ttl_minutes: int | None = None,
) -> CachedRender | None:
    retention_minutes = ttl_minutes or settings.AUTO_DELETE_MINUTES
    expires_at = datetime.now(UTC) + timedelta(minutes=retention_minutes)
    entry = CacheEntry(
        store_id=store_id,
        variant_id=variant_id,
        cache_key_hash=cache_key_hash,
        result_storage_key=result_storage_key,
        mask_storage_key=mask_storage_key,
        hit_count=0,
        expires_at=expires_at,
    )
    db.add(entry)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        row = (
            await db.execute(
                select(
                    CacheEntry.id,
                    CacheEntry.result_storage_key,
                    CacheEntry.mask_storage_key,
                    CacheEntry.hit_count,
                    CacheEntry.expires_at,
                ).where(
                    CacheEntry.store_id == store_id,
                    CacheEntry.cache_key_hash == cache_key_hash,
                )
            )
        ).first()
        if row is None:
            return None
        row_id, result_key, mask_key, hit_count, existing_expiry = row
        return CachedRender(
            id=row_id,
            result_storage_key=result_key,
            mask_storage_key=mask_key,
            hit_count=hit_count,
            expires_in_minutes=max(
                1, math.ceil((existing_expiry - datetime.now(UTC)).total_seconds() / 60)
            ),
        )
    return CachedRender(
        id=entry.id,
        result_storage_key=entry.result_storage_key,
        mask_storage_key=entry.mask_storage_key,
        hit_count=entry.hit_count,
        expires_in_minutes=retention_minutes,
    )

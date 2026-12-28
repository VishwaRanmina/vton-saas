from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, select, update

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models import Store, TryOnJob, TryOnLog
from app.services.billing import refund_credit


async def reap_stuck_jobs() -> int:
    cutoff = datetime.now(UTC) - timedelta(seconds=settings.JOB_TIMEOUT_SECONDS)
    async with AsyncSessionLocal() as db:
        reaped = 0
        store_ids = (await db.scalars(select(Store.id))).all()
        for store_id in store_ids:
            jobs = (
                await db.execute(
                    select(TryOnJob.id, TryOnJob.tryon_log_id).where(
                        TryOnJob.store_id == store_id,
                        TryOnJob.status.in_(["queued", "processing"]),
                        TryOnJob.updated_at < cutoff,
                    ).limit(100)
                )
            ).all()
            for job_id, log_id in jobs:
                refunded = await refund_credit(
                    db,
                    tryon_log_id=log_id,
                    store_id=store_id,
                    error_code="JOB_TIMEOUT",
                )
                log_status = await db.scalar(
                    select(TryOnLog.status).where(
                        TryOnLog.id == log_id,
                        TryOnLog.store_id == store_id,
                    )
                )
                if refunded is None and log_status == "success":
                    await db.rollback()
                    continue
                failed_job_id = await db.scalar(
                    update(TryOnJob)
                    .where(
                        TryOnJob.id == job_id,
                        TryOnJob.store_id == store_id,
                        TryOnJob.status.in_(["queued", "processing"]),
                        TryOnJob.updated_at < cutoff,
                    )
                    .values(status="failed", error_code="JOB_TIMEOUT")
                    .returning(TryOnJob.id)
                    .execution_options(synchronize_session=False)
                )
                if failed_job_id is not None:
                    await db.commit()
                    reaped += 1
                else:
                    await db.rollback()

            orphaned_log_ids = (
                await db.scalars(
                    select(TryOnLog.id)
                    .where(
                        TryOnLog.store_id == store_id,
                        TryOnLog.status == "pending",
                        TryOnLog.created_at < cutoff,
                        ~exists(
                            select(TryOnJob.id).where(
                                TryOnJob.tryon_log_id == TryOnLog.id,
                                TryOnJob.store_id == store_id,
                            )
                        ),
                    )
                    .limit(100)
                )
            ).all()
            for log_id in orphaned_log_ids:
                refunded = await refund_credit(
                    db,
                    tryon_log_id=log_id,
                    store_id=store_id,
                    error_code="JOB_TIMEOUT",
                )
                if refunded is not None:
                    reaped += 1
        return reaped

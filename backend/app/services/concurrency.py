import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")

DEFAULT_STORE_CONCURRENCY = 3
_store_semaphores: dict[uuid.UUID, asyncio.Semaphore] = {}


def get_store_semaphore(
    store_id: uuid.UUID,
    limit: int = DEFAULT_STORE_CONCURRENCY,
) -> asyncio.Semaphore:
    sem = _store_semaphores.get(store_id)
    if sem is None:
        sem = asyncio.Semaphore(limit)
        _store_semaphores[store_id] = sem
    return sem


async def run_with_store_limit(
    store_id: uuid.UUID,
    coro_factory: Callable[[], Awaitable[T]],
    *,
    limit: int = DEFAULT_STORE_CONCURRENCY,
    timeout_seconds: float = 25.0,
) -> T:
    sem = get_store_semaphore(store_id, limit=limit)
    async with sem:
        return await asyncio.wait_for(coro_factory(), timeout=timeout_seconds)
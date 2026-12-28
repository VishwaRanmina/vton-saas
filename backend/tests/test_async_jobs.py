import asyncio
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException, Request, Response

from app.api import tryon as tryon_api
from app.core.config import settings
from app.providers.base import ProviderError, ProviderResult
from app.schemas.tryon import TryOnRequest
from app.services import jobs as jobs_service


class _CreateDb:
    def __init__(self, store) -> None:
        self.store = store
        self.job = None

    async def scalar(self, _statement):
        return self.store

    def add(self, row):
        self.job = row

    async def flush(self):
        self.job.id = uuid.uuid4()

    async def commit(self):
        return None

    async def refresh(self, _row):
        return None


def test_async_tryon_queues_and_poll_returns_succeeded(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    store = SimpleNamespace(
        id=uuid.uuid4(),
        allowed_domains=["shop.test"],
        is_active=True,
        credits_remaining=11,
    )
    db = _CreateDb(store)
    tasks = BackgroundTasks()
    response = Response()

    async def reserve(*_args, **_kwargs):
        return SimpleNamespace(
            log=SimpleNamespace(id=uuid.uuid4(), status="pending"),
            balance_after=9,
            replayed=False,
        )

    async def no_spend(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(settings, "MOCK_AI_MODE", True)
    monkeypatch.setattr(settings, "ASYNC_TRYON_JOBS", True)
    monkeypatch.setattr(settings, "TURNSTILE_ENABLED", False)
    monkeypatch.setattr(settings, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(tryon_api, "reserve_credit", reserve)
    monkeypatch.setattr(tryon_api, "check_daily_spend_cap", no_spend)
    payload = TryOnRequest(session_fingerprint="c" * 64, idempotency_key="async-test-0001")
    queued = asyncio.run(
        tryon_api.create_tryon(
            payload,
            Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1234)}),
            db,
            "public-key",
            tasks,
            response,
            "https://shop.test",
            None,
        )
    )
    assert response.status_code == 202
    assert queued.status == "queued"
    assert queued.job_id == db.job.id
    assert len(tasks.tasks) == 1

    result = ProviderResult("mock", "https://example.test/result.jpg", Decimal(0))

    class _WorkerDb:
        calls = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def scalar(self, _statement):
            self.calls += 1
            return db.job.id if self.calls == 1 else db.job

        async def commit(self):
            return None

        async def rollback(self):
            return None

    async def run_limit(_store_id, operation, **_kwargs):
        return await operation()

    async def finalize(*_args, **_kwargs):
        return True

    monkeypatch.setattr(tryon_api, "AsyncSessionLocal", lambda: _WorkerDb())
    monkeypatch.setattr(tryon_api, "run_with_store_limit", run_limit)
    monkeypatch.setattr(tryon_api, "_generate_provider_result", lambda _request: _return_result(result))
    monkeypatch.setattr(tryon_api, "finalize_success", finalize)
    asyncio.run(tasks.tasks[0]())
    assert db.job.status == "succeeded"


async def _return_result(result):
    return result


def test_async_job_provider_failure_refunds_and_marks_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    store_id, log_id, job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    job = SimpleNamespace(id=job_id, store_id=store_id, tryon_log_id=log_id, status="queued")
    calls = {"refund": 0}

    class _WorkerDb:
        calls = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def scalar(self, _statement):
            self.calls += 1
            return job.id if self.calls == 1 else job

        async def commit(self):
            return None

        async def rollback(self):
            return None

    async def failed(_request):
        raise ProviderError("FASHN_RATE_LIMITED", "safe")

    async def run_limit(_store_id, operation, **_kwargs):
        return await operation()

    async def refund(*_args, **kwargs):
        calls["refund"] += 1
        assert kwargs["error_code"] == "FASHN_RATE_LIMITED"
        return 10

    async def alert(*_args, **_kwargs):
        return None

    monkeypatch.setattr(tryon_api, "AsyncSessionLocal", lambda: _WorkerDb())
    monkeypatch.setattr(tryon_api, "run_with_store_limit", run_limit)
    monkeypatch.setattr(tryon_api, "_generate_provider_result", failed)
    monkeypatch.setattr(tryon_api, "refund_credit", refund)
    monkeypatch.setattr(tryon_api, "send_error_alert", alert)
    request = SimpleNamespace(tryon_log_id=log_id)
    asyncio.run(
        tryon_api._run_queued_job(
            job_id=job_id,
            store_id=store_id,
            provider_req=request,
            cache_key_hash=None,
            variant_id=None,
        )
    )
    assert calls["refund"] == 1
    assert job.status == "failed"
    assert job.error_code == "FASHN_RATE_LIMITED"


def test_job_poll_is_scoped_to_verified_store() -> None:
    store = SimpleNamespace(
        id=uuid.uuid4(),
        publishable_key="public-key",
        allowed_domains=["shop.test"],
        is_active=True,
        credits_remaining=3,
    )

    class _Db:
        async def scalar(self, _statement):
            if not hasattr(self, "called"):
                self.called = True
                return store
            return None

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            tryon_api.get_tryon_job(
                uuid.uuid4(), _Db(), "public-key", "https://shop.test", None
            )
        )
    assert error.value.status_code == 404


def test_cache_hit_returns_immediately_without_credit_reservation(monkeypatch: pytest.MonkeyPatch) -> None:
    store = SimpleNamespace(
        id=uuid.uuid4(),
        allowed_domains=["shop.test"],
        is_active=True,
        credits_remaining=3,
    )
    variant = SimpleNamespace(id=uuid.uuid4(), product_id=uuid.uuid4())

    class _Db:
        async def scalar(self, _statement):
            return store

    async def resolve(*_args, **_kwargs):
        return variant.product_id, variant

    async def cached(*_args, **_kwargs):
        return SimpleNamespace(
            id=uuid.uuid4(),
            result_storage_key="stores/store/result.jpg",
            expires_in_minutes=7,
        )

    class _Storage:
        def get_signed_url(self, key, expires):
            assert key == "stores/store/result.jpg"
            assert expires == 420
            return "https://cdn.example.test/signed.jpg"

    async def no_reservation(*_args, **_kwargs):
        raise AssertionError("cache hit must be free")

    monkeypatch.setattr(settings, "MOCK_AI_MODE", True)
    monkeypatch.setattr(settings, "TURNSTILE_ENABLED", False)
    monkeypatch.setattr(tryon_api, "_resolve_variant", resolve)
    monkeypatch.setattr(tryon_api, "lookup_cache_entry", cached)
    monkeypatch.setattr(tryon_api, "get_storage_service", lambda: _Storage())
    monkeypatch.setattr(tryon_api, "reserve_credit", no_reservation)
    payload = TryOnRequest(
        session_fingerprint="e" * 64,
        variant_id=variant.id,
    )
    result = asyncio.run(
        tryon_api.create_tryon(
            payload,
            Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1234)}),
            _Db(),
            "public-key",
            BackgroundTasks(),
            Response(),
            "https://shop.test",
        )
    )
    assert result.cache_hit
    assert result.tryon_log_id is None
    assert result.result_image_url == "https://cdn.example.test/signed.jpg"
    assert result.expires_in_minutes == 7


def test_idempotency_replay_returns_existing_job(monkeypatch: pytest.MonkeyPatch) -> None:
    store_id, log_id, job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    store = SimpleNamespace(id=store_id, allowed_domains=["shop.test"], is_active=True)
    existing_job = SimpleNamespace(id=job_id, status="queued", error_code=None)

    class _Db:
        calls = 0

        async def scalar(self, _statement):
            self.calls += 1
            return store if self.calls == 1 else existing_job

    async def reserve(*_args, **_kwargs):
        return SimpleNamespace(
            log=SimpleNamespace(
                id=log_id, status="pending", provider_used=None, error_code=None
            ),
            balance_after=None,
            replayed=True,
        )

    async def no_spend(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(settings, "MOCK_AI_MODE", True)
    monkeypatch.setattr(settings, "TURNSTILE_ENABLED", False)
    monkeypatch.setattr(tryon_api, "reserve_credit", reserve)
    monkeypatch.setattr(tryon_api, "check_daily_spend_cap", no_spend)
    payload = TryOnRequest(
        session_fingerprint="f" * 64,
        idempotency_key="same-request-0001",
    )
    tasks = BackgroundTasks()
    response = Response()
    replay = asyncio.run(
        tryon_api.create_tryon(
            payload,
            Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1234)}),
            _Db(),
            "public-key",
            tasks,
            response,
            "https://shop.test",
        )
    )
    assert replay.replayed
    assert replay.job_id == job_id
    assert replay.status == "queued"
    assert response.status_code == 202
    assert tasks.tasks == []


def test_stuck_job_reaper_refunds_and_marks_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    store_id, log_id, job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    calls = {"refund": 0, "job_update": 0}

    class _Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def scalars(self, _statement):
            return SimpleNamespace(all=lambda: [store_id] if "stores" in str(_statement).lower() else [])

        async def execute(self, _statement):
            return SimpleNamespace(all=lambda: [(job_id, log_id)])

        async def scalar(self, _statement):
            calls["job_update"] += 1
            return "failed" if calls["job_update"] == 1 else job_id

        async def commit(self):
            return None

        async def rollback(self):
            return None

    async def refund(*_args, **kwargs):
        calls["refund"] += 1
        assert kwargs["error_code"] == "JOB_TIMEOUT"
        return 12

    monkeypatch.setattr(jobs_service, "AsyncSessionLocal", _Db)
    monkeypatch.setattr(jobs_service, "refund_credit", refund)
    assert asyncio.run(jobs_service.reap_stuck_jobs()) == 1
    assert calls == {"refund": 1, "job_update": 2}

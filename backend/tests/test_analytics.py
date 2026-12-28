import asyncio
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request
from pydantic import ValidationError

from app.api.analytics import create_event, create_feedback
from app.schemas.analytics import StorefrontEventRequest, TryOnFeedbackRequest


def test_analytics_event_enum_is_strict() -> None:
    with pytest.raises(ValidationError):
        StorefrontEventRequest(event_type="not-an-event", session_fingerprint="a" * 64)


def test_event_rejects_cross_store_product() -> None:
    store = SimpleNamespace(
        id=uuid.uuid4(),
        publishable_key="public-key",
        allowed_domains=["shop.test"],
        is_active=True,
    )

    class _Db:
        calls = 0

        async def scalar(self, _statement):
            self.calls += 1
            return store if self.calls == 1 else None

    payload = StorefrontEventRequest(
        event_type="tryon_opened",
        session_fingerprint="a" * 64,
        product_id=uuid.uuid4(),
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            create_event(
                payload,
                Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1234)}),
                _Db(),
                "public-key",
                "https://shop.test",
                None,
            )
        )
    assert error.value.status_code == 404


def test_feedback_rejects_cross_store_log() -> None:
    store = SimpleNamespace(
        id=uuid.uuid4(),
        publishable_key="public-key",
        allowed_domains=["shop.test"],
        is_active=True,
    )

    class _Db:
        calls = 0

        async def scalar(self, _statement):
            self.calls += 1
            return store if self.calls == 1 else None

    payload = TryOnFeedbackRequest(tryon_log_id=uuid.uuid4(), rating="down", reason_code="wrong_fit")
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            create_feedback(
                payload,
                Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1234)}),
                _Db(),
                "public-key",
                "https://shop.test",
                None,
            )
        )
    assert error.value.status_code == 404

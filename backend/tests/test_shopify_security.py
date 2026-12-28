import asyncio
import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from fastapi import HTTPException, Request

from app.api.shopify import (
    _store_for_shop,
    customer_data_request,
    customer_redact,
    shop_redact,
    shopify_proxy_config,
    verify_app_proxy_query,
    verify_shopify_webhook,
)
from app.core.config import settings


def _signed_query(
    secret: str,
    shop: str,
    timestamp: int,
    extra: list[tuple[str, str]] | None = None,
) -> str:
    pairs = [
        ("logged_in_customer_id", ""),
        ("path_prefix", "/apps/vton"),
        ("shop", shop),
        ("timestamp", str(timestamp)),
    ]
    pairs.extend(extra or [])
    entries = sorted(
        (f"{key}={value}" for key, value in pairs),
        key=lambda entry: entry.encode("utf-8"),
    )
    signed = "".join(entries)
    signature = hmac.new(secret.encode(), signed.encode(), hashlib.sha256).hexdigest()
    return urlencode(pairs) + f"&signature={signature}"


def _request(
    *,
    path: str = "/",
    body: bytes = b"",
    headers: list[tuple[bytes, bytes]] | None = None,
    query: bytes = b"",
) -> Request:
    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": path,
            "headers": headers or [],
            "query_string": query,
            "server": ("test", 443),
            "client": ("192.0.2.10", 12345),
            "scheme": "https",
        },
        receive,
    )


def _signed_webhook(body: bytes, secret: str) -> str:
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()


class _WebhookDb:
    def __init__(self) -> None:
        self.store = SimpleNamespace(
            id="shop-one",
            is_active=True,
            allowed_domains=["shop-one.myshopify.com"],
        )
        self.deleted = False
        self.committed = False

    async def scalar(self, _statement):
        return self.store

    async def delete(self, _store) -> None:
        self.deleted = True

    async def commit(self) -> None:
        self.committed = True


def test_shopify_proxy_signature_and_tampering() -> None:
    query = _signed_query("test-secret", "shop-one.myshopify.com", 1000)
    assert verify_app_proxy_query(query, "test-secret", now=1000) == "shop-one.myshopify.com"
    assert verify_app_proxy_query(query.replace("shop-one", "shop-two"), "test-secret", now=1000) is None
    assert verify_app_proxy_query(query, "test-secret", now=1301) is None


@pytest.mark.parametrize(
    ("query", "now"),
    [
        (
            _signed_query(
                "test-secret",
                "shop-one.myshopify.com",
                1000,
                extra=[("extra", "one"), ("extra", "two")],
            ),
            1000,
        ),
        (
            _signed_query(
                "test-secret",
                "shop-one.myshopify.com",
                1000,
                extra=[("extra", "shop=evil.myshopify.com")],
            ),
            1000,
        ),
        (_signed_query("test-secret", "evil.example.com", 1000), 1000),
        (_signed_query("test-secret", "shop-one.myshopify.com", 699), 1000),
    ],
)
def test_shopify_proxy_rejects_duplicate_ambiguous_invalid_and_expired_queries(
    query: str,
    now: int,
) -> None:
    assert verify_app_proxy_query(query, "test-secret", now=now) is None


def test_shopify_proxy_rejects_malformed_encoding_and_unicode_signature() -> None:
    now = int(time.time())
    valid = _signed_query("test-secret", "shop-one.myshopify.com", now)
    assert verify_app_proxy_query(valid + "&extra=%ZZ", "test-secret", now=now) is None
    assert verify_app_proxy_query(valid.replace(valid.rsplit("=", 1)[1], "💥"), "test-secret", now=now) is None


def test_shopify_proxy_valid_route_and_malformed_signature_is_401(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "SHOPIFY_API_SECRET", "test-secret")
    now = int(time.time())
    query = _signed_query("test-secret", "shop-one.myshopify.com", now).encode("ascii")
    result = asyncio.run(
        shopify_proxy_config(_request(path="/api/v1/shopify/proxy/config", query=query), _WebhookDb())
    )
    assert result == {"status": "ok", "shop": "shop-one.myshopify.com"}

    bad_query = query.rsplit(b"=", 1)[0] + b"=%ff"
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            shopify_proxy_config(
                _request(path="/api/v1/shopify/proxy/config", query=bad_query),
                _WebhookDb(),
            )
        )
    assert error.value.status_code == 401

    signature = query.rsplit(b"=", 1)[1]
    unicode_query = query.replace(signature, "💥".encode())
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            shopify_proxy_config(
                _request(path="/api/v1/shopify/proxy/config", query=unicode_query),
                _WebhookDb(),
            )
        )
    assert error.value.status_code == 401


@pytest.mark.parametrize(
    "case",
    [
        "duplicate-key",
        "ambiguous-value",
        "invalid-shop",
        "expired",
        "non-ascii",
    ],
)
def test_shopify_proxy_rejected_queries_return_401(
    case: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "SHOPIFY_API_SECRET", "test-secret")
    now = int(time.time())
    shop = "evil.example.com" if case == "invalid-shop" else "shop-one.myshopify.com"
    timestamp = now - 301 if case == "expired" else now
    extra = {
        "duplicate-key": [("extra", "one"), ("extra", "two")],
        "ambiguous-value": [("extra", "shop=evil.myshopify.com")],
        "non-ascii": [("extra", "café")],
    }.get(case, [])
    query = _signed_query("test-secret", shop, timestamp, extra=extra)
    with pytest.raises(HTTPException) as error:
        asyncio.run(
            shopify_proxy_config(
                _request(
                    path="/api/v1/shopify/proxy/config",
                    query=query.encode("ascii"),
                ),
                _WebhookDb(),
            )
        )
    assert error.value.status_code == 401


def test_shopify_webhook_raw_body_hmac() -> None:
    raw = b'{"id":123}'
    signature = base64.b64encode(hmac.new(b"test-secret", raw, hashlib.sha256).digest()).decode()
    assert verify_shopify_webhook(raw, signature, "test-secret")
    assert not verify_shopify_webhook(raw + b" ", signature, "test-secret")


_COMPLIANCE_HANDLERS = (customer_data_request, customer_redact, shop_redact)


async def _call_compliance_handler(handler, request: Request, db: _WebhookDb):
    if handler is shop_redact:
        return await handler(request, db)
    return await handler(request)


@pytest.mark.parametrize("handler", _COMPLIANCE_HANDLERS)
def test_compliance_webhooks_reject_mismatched_header_for_signed_body(
    handler,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "test-secret"
    monkeypatch.setattr(settings, "SHOPIFY_API_SECRET", secret)
    body = json.dumps({"shop_domain": "shop-one.myshopify.com"}).encode()
    request = _request(
        body=body,
        headers=[
            (b"x-shopify-hmac-sha256", _signed_webhook(body, secret).encode()),
            (b"x-shopify-shop-domain", b"shop-two.myshopify.com"),
        ],
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(_call_compliance_handler(handler, request, _WebhookDb()))
    assert error.value.status_code == 401


@pytest.mark.parametrize("handler", _COMPLIANCE_HANDLERS)
def test_compliance_webhooks_reject_missing_signed_body_shop_domain(
    handler,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "test-secret"
    monkeypatch.setattr(settings, "SHOPIFY_API_SECRET", secret)
    body = json.dumps({"shop_id": 123}).encode()
    request = _request(
        body=body,
        headers=[
            (b"x-shopify-hmac-sha256", _signed_webhook(body, secret).encode()),
            (b"x-shopify-shop-domain", b"shop-one.myshopify.com"),
        ],
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(_call_compliance_handler(handler, request, _WebhookDb()))
    assert error.value.status_code == 401


@pytest.mark.parametrize("handler", _COMPLIANCE_HANDLERS)
def test_compliance_webhooks_accept_matching_signed_body_and_header(
    handler,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "test-secret"
    monkeypatch.setattr(settings, "SHOPIFY_API_SECRET", secret)
    body = json.dumps({"shop_domain": "shop-one.myshopify.com"}).encode()
    request = _request(
        body=body,
        headers=[
            (b"x-shopify-hmac-sha256", _signed_webhook(body, secret).encode()),
            (b"x-shopify-shop-domain", b"SHOP-ONE.MYSHOPIFY.COM"),
        ],
    )
    db = _WebhookDb()
    result = asyncio.run(_call_compliance_handler(handler, request, db))
    assert result["status"] == "accepted"
    if handler is shop_redact:
        assert db.deleted
        assert db.committed


@pytest.mark.parametrize("handler", _COMPLIANCE_HANDLERS)
def test_compliance_webhooks_reject_non_ascii_hmac_without_500(
    handler,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "SHOPIFY_API_SECRET", "test-secret")
    body = json.dumps({"shop_domain": "shop-one.myshopify.com"}).encode()
    request = _request(
        body=body,
        headers=[
            (b"x-shopify-hmac-sha256", b"\xff"),
            (b"x-shopify-shop-domain", b"shop-one.myshopify.com"),
        ],
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(_call_compliance_handler(handler, request, _WebhookDb()))
    assert error.value.status_code == 401


def test_shopify_store_resolution_rejects_cross_shop_spoofing() -> None:
    store = SimpleNamespace(allowed_domains=["shop-one.myshopify.com"])

    class _Db:
        async def scalar(self, _statement):
            params = _statement.compile().params
            requested_domains = next(
                (value for value in params.values() if isinstance(value, list)), []
            )
            return store if requested_domains == store.allowed_domains else None

    assert asyncio.run(_store_for_shop(_Db(), "shop-one.myshopify.com")) is store
    assert asyncio.run(_store_for_shop(_Db(), "shop-two.myshopify.com")) is None

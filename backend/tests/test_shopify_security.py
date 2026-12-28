import asyncio
import base64
import hashlib
import hmac
from types import SimpleNamespace

from app.api.shopify import (
    _store_for_shop,
    verify_app_proxy_query,
    verify_shopify_webhook,
)


def _signed_query(secret: str, shop: str, timestamp: int) -> str:
    pairs = [
        ("shop", shop),
        ("timestamp", str(timestamp)),
        ("path_prefix", "/apps/vton"),
        ("logged_in_customer_id", ""),
    ]
    signed = "".join(f"{key}={value}" for key, value in sorted(pairs, key=lambda item: f"{item[0]}={item[1]}".encode()))
    signature = hmac.new(secret.encode(), signed.encode(), hashlib.sha256).hexdigest()
    return "&".join(f"{key}={value}" for key, value in pairs) + f"&signature={signature}"


def test_shopify_proxy_signature_and_tampering() -> None:
    query = _signed_query("test-secret", "shop-one.myshopify.com", 1000)
    assert verify_app_proxy_query(query, "test-secret", now=1000) == "shop-one.myshopify.com"
    assert verify_app_proxy_query(query.replace("shop-one", "shop-two"), "test-secret", now=1000) is None
    assert verify_app_proxy_query(query, "test-secret", now=1200) is None


def test_shopify_webhook_raw_body_hmac() -> None:
    raw = b'{"id":123}'
    signature = base64.b64encode(hmac.new(b"test-secret", raw, hashlib.sha256).digest()).decode()
    assert verify_shopify_webhook(raw, signature, "test-secret")
    assert not verify_shopify_webhook(raw + b" ", signature, "test-secret")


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

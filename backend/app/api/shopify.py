from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from typing import Annotated
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.models import Store

router = APIRouter(prefix="/api/v1/shopify", tags=["shopify"])
SHOP_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*\.myshopify\.com\Z")
DbSession = Annotated[AsyncSession, Depends(get_db)]


def verify_app_proxy_query(query: str, secret: str, now: int | None = None) -> str | None:
    if not secret:
        raise HTTPException(status_code=500, detail="Shopify integration is not configured.")
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=False)
    except ValueError:
        return None
    values: dict[str, list[str]] = {}
    for key, value in pairs:
        values.setdefault(key, []).append(value)
    for key in ("logged_in_customer_id", "path_prefix", "shop", "timestamp", "signature"):
        if len(values.get(key, [])) > 1:
            return None
    signature = values.get("signature", [None])[0]
    timestamp = values.get("timestamp", [""])[0]
    shop = values.get("shop", [""])[0]
    if not isinstance(signature, str) or not timestamp.isascii() or not timestamp.isdigit():
        return None
    if not SHOP_PATTERN.fullmatch(shop):
        return None
    if abs((int(time.time()) if now is None else now) - int(timestamp)) > 90:
        return None
    grouped: dict[str, list[str]] = {}
    for key, value in pairs:
        if key != "signature":
            grouped.setdefault(key, []).append(value)
    entries = [
        f"{key}={','.join(items)}" for key, items in grouped.items()
    ]
    signed = "".join(sorted(entries, key=lambda item: item.encode("utf-8")))
    expected = hmac.new(secret.encode(), signed.encode(), hashlib.sha256).hexdigest()
    return shop if hmac.compare_digest(expected, signature) else None


def verify_shopify_webhook(raw_body: bytes, supplied: str | None, secret: str) -> bool:
    if not secret or not supplied:
        return False
    expected = base64.b64encode(hmac.new(secret.encode(), raw_body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(expected, supplied)


async def _store_for_shop(db: AsyncSession, shop: str) -> Store | None:
    normalized = shop.lower()
    return await db.scalar(
        select(Store).where(
            Store.is_active.is_(True),
            Store.allowed_domains.contains([normalized]),
        )
    )


@router.get("/proxy/config")
async def shopify_proxy_config(request: Request, db: DbSession) -> dict[str, str]:
    shop = verify_app_proxy_query(request.scope.get("query_string", b"").decode("latin-1"), settings.SHOPIFY_API_SECRET)
    if shop is None:
        raise HTTPException(status_code=401, detail="Invalid Shopify proxy signature.")
    store = await _store_for_shop(db, shop)
    if store is None:
        raise HTTPException(status_code=404, detail="Shop is not connected.")
    return {"status": "ok", "shop": shop}


async def _verify_webhook(request: Request) -> dict[str, object]:
    raw_body = await request.body()
    signature = request.headers.get("X-Shopify-Hmac-Sha256")
    if not verify_shopify_webhook(raw_body, signature, settings.SHOPIFY_API_SECRET):
        raise HTTPException(status_code=401, detail="Invalid Shopify webhook signature.")
    try:
        payload = json.loads(raw_body or b"{}")
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid Shopify webhook payload.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid Shopify webhook payload.")
    return payload


@router.post("/webhooks/customers/data_request")
async def customer_data_request(request: Request) -> dict[str, str]:
    await _verify_webhook(request)
    return {"status": "accepted", "stored_customer_data": "none"}


@router.post("/webhooks/customers/redact")
async def customer_redact(request: Request) -> dict[str, str]:
    await _verify_webhook(request)
    return {"status": "accepted"}


@router.post("/webhooks/shop/redact")
async def shop_redact(request: Request, db: DbSession) -> dict[str, str]:
    payload = await _verify_webhook(request)
    shop = (
        request.headers.get("X-Shopify-Shop-Domain")
        or str(payload.get("shop_domain") or payload.get("shop") or "")
    ).lower()
    if not SHOP_PATTERN.fullmatch(shop):
        raise HTTPException(status_code=400, detail="Shop domain is missing or invalid.")
    store = await _store_for_shop(db, shop)
    if store is not None:
        await db.delete(store)
        await db.commit()
    return {"status": "accepted"}

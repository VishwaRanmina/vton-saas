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
SHOP_PATTERN = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.myshopify\.com\Z"
)
DbSession = Annotated[AsyncSession, Depends(get_db)]


def _normalize_shop_domain(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return normalized if SHOP_PATTERN.fullmatch(normalized) else None


def _proxy_query_pairs(query: str | bytes) -> list[tuple[str, str]] | None:
    try:
        raw_query = query.decode("ascii") if isinstance(query, bytes) else query.encode("ascii").decode("ascii")
    except UnicodeError:
        return None
    if not raw_query or re.search(r"%(?![0-9a-fA-F]{2})", raw_query):
        return None
    try:
        pairs = parse_qsl(
            raw_query,
            keep_blank_values=True,
            strict_parsing=True,
            encoding="utf-8",
            errors="strict",
            max_num_fields=100,
        )
    except (UnicodeError, ValueError):
        return None
    if not pairs or any(not key for key, _ in pairs):
        return None
    if len({key for key, _ in pairs}) != len(pairs):
        return None
    for key, value in pairs:
        if not key.isascii() or not value.isascii():
            return None
        if any(ord(char) < 32 or ord(char) == 127 for char in key + value):
            return None
        if any(separator in key or separator in value for separator in ("&", "=")):
            return None
    return pairs


def _proxy_string_is_unambiguous(signed: str, entries: list[str]) -> bool:
    reserved = ("logged_in_customer_id", "path_prefix", "shop", "timestamp")
    offsets: list[tuple[str, int]] = []
    offset = 0
    for entry in entries:
        key = entry.split("=", 1)[0]
        if key in reserved:
            offsets.append((key, offset))
        offset += len(entry)
    present = [name for name, _ in offsets]
    if present != sorted(present, key=reserved.index):
        return False
    for name in reserved:
        token = f"{name}="
        expected_positions = [position for key, position in offsets if key == name]
        actual_positions = [match.start() for match in re.finditer(re.escape(token), signed)]
        if actual_positions != expected_positions:
            return False
    return True


def verify_app_proxy_query(query: str | bytes, secret: str, now: int | None = None) -> str | None:
    if not secret:
        raise HTTPException(status_code=500, detail="Shopify integration is not configured.")
    pairs = _proxy_query_pairs(query)
    if pairs is None:
        return None
    values: dict[str, str] = {}
    for key, value in pairs:
        values[key] = value
    required = ("logged_in_customer_id", "path_prefix", "shop", "timestamp", "signature")
    if any(key not in values for key in required):
        return None
    signature = values["signature"]
    timestamp = values["timestamp"]
    shop = _normalize_shop_domain(values["shop"])
    if shop is None or not timestamp.isascii() or not timestamp.isdigit():
        return None
    customer_id = values["logged_in_customer_id"]
    if customer_id and (not customer_id.isascii() or not customer_id.isdigit()):
        return None
    if abs((int(time.time()) if now is None else now) - int(timestamp)) > 300:
        return None
    try:
        signature_bytes = signature.encode("ascii")
    except UnicodeEncodeError:
        return None
    if re.fullmatch(rb"[0-9a-f]{64}", signature_bytes) is None:
        return None
    entries = sorted(
        (f"{key}={value}" for key, value in pairs if key != "signature"),
        key=lambda item: item.encode("utf-8"),
    )
    signed = "".join(entries)
    if not _proxy_string_is_unambiguous(signed, entries):
        return None
    expected = hmac.new(secret.encode("utf-8"), signed.encode("utf-8"), hashlib.sha256).hexdigest()
    return shop if hmac.compare_digest(expected.encode("ascii"), signature_bytes) else None


def verify_shopify_webhook(raw_body: bytes, supplied: str | None, secret: str) -> bool:
    if not secret or not supplied:
        return False
    try:
        supplied_bytes = supplied.encode("ascii")
    except UnicodeEncodeError:
        return False
    if re.fullmatch(rb"[A-Za-z0-9+/]{43}=", supplied_bytes) is None:
        return False
    try:
        digest = base64.b64decode(supplied_bytes, validate=True)
    except ValueError:
        return False
    if len(digest) != hashlib.sha256().digest_size:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    return hmac.compare_digest(expected, digest)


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
    shop = verify_app_proxy_query(
        request.scope.get("query_string", b""), settings.SHOPIFY_API_SECRET
    )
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
    shop = _normalize_shop_domain(payload.get("shop_domain"))
    if shop is None:
        raise HTTPException(status_code=401, detail="Invalid Shopify webhook shop domain.")
    header_shop = request.headers.get("X-Shopify-Shop-Domain")
    if header_shop is not None and _normalize_shop_domain(header_shop) != shop:
        raise HTTPException(status_code=401, detail="Shopify webhook shop domain mismatch.")
    payload["shop_domain"] = shop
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
    shop = str(payload["shop_domain"])
    store = await _store_for_shop(db, shop)
    if store is not None:
        await db.delete(store)
        await db.commit()
    return {"status": "accepted"}

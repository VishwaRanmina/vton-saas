from __future__ import annotations

import httpx
from fastapi import Request

from app.core.config import settings


def client_ip(request: Request) -> str:
    if settings.TRUST_PROXY_HEADERS:
        forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
        if forwarded:
            return forwarded[:64]
    return request.client.host if request.client is not None else "unknown"


async def verify_turnstile(token: str | None, ip_address: str) -> bool:
    if not settings.TURNSTILE_ENABLED:
        return True
    if not settings.TURNSTILE_SECRET_KEY or not token:
        return False
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(5.0), follow_redirects=False, trust_env=False
        ) as client:
            response = await client.post(
                "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                data={
                    "secret": settings.TURNSTILE_SECRET_KEY,
                    "response": token,
                    "remoteip": ip_address,
                },
            )
            if response.status_code != 200:
                return False
            body = response.json()
            return body.get("success") is True
    except (httpx.HTTPError, ValueError):
        return False

from __future__ import annotations

import ipaddress

import httpx
from fastapi import Request

from app.core.config import settings


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client is not None else "unknown"
    if not settings.TRUST_PROXY_HEADERS or not settings.TRUSTED_PROXY_IPS:
        return peer
    try:
        peer_ip = ipaddress.ip_address(peer)
        trusted_networks = [
            ipaddress.ip_network(value, strict=False)
            for value in settings.TRUSTED_PROXY_IPS
        ]
    except ValueError:
        return peer
    if not any(peer_ip in network for network in trusted_networks):
        return peer

    forwarded_header = request.headers.get("x-forwarded-for", "")
    if not forwarded_header:
        return peer
    raw_hops = [part.strip() for part in forwarded_header.split(",")]
    try:
        forwarded_ips = [ipaddress.ip_address(value) for value in raw_hops]
    except ValueError:
        return peer
    trusted_count = settings.TRUSTED_PROXY_COUNT
    if len(forwarded_ips) < trusted_count:
        return peer
    return str(forwarded_ips[-trusted_count])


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

import asyncio
import json
import logging
import urllib.error
import urllib.request

from app.core.config import settings

logger = logging.getLogger(__name__)


def _post_json(url: str, payload: dict[str, str]) -> bool:
    if not url.startswith("https://"):
        return False
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        logger.warning("Alert webhook failed: %s", type(exc).__name__)
        return False


async def send_error_alert(title: str, detail: str) -> dict[str, bool]:
    text = f"[VTON SaaS] {title}\n{detail}"
    results: dict[str, bool] = {"discord": False, "telegram": False}

    if settings.DISCORD_WEBHOOK_URL:
        results["discord"] = await asyncio.to_thread(
            _post_json,
            settings.DISCORD_WEBHOOK_URL,
            {"content": text[:1900]},
        )

    if settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID:
        tg_url = (
            f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage"
        )
        results["telegram"] = await asyncio.to_thread(
            _post_json,
            tg_url,
            {"chat_id": settings.TELEGRAM_CHAT_ID, "text": text[:3900]},
        )

    return results

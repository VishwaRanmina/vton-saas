import asyncio
import uuid

import cv2
import numpy as np
import pytest

from app.services.quality_gate import (
    QualityGateError,
    enforce_rate_limit,
    validate_image_bytes,
)
from app.services.recolor import recolor_garment_lab
from app.services.router import RoutingInput, choose_route


def _make_textured_jpeg(width: int = 300, height: int = 300) -> bytes:
    rng = np.random.default_rng(42)
    img = rng.integers(80, 200, (height, width, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


def test_router_recolor_safe_with_cached_base() -> None:
    decision = choose_route(
        RoutingInput(
            recolor_safe=True,
            is_base_variant=False,
            has_base_render_cached=True,
            garment_photo_type="flat_lay",
        )
    )
    assert decision.route == "lab_recolor"
    assert decision.estimated_cost_tier == "zero"


def test_router_blocks_recolor_when_logo_present() -> None:
    decision = choose_route(
        RoutingInput(
            recolor_safe=True,
            is_base_variant=False,
            has_base_render_cached=True,
            has_logo_or_text=True,
        )
    )
    assert decision.route == "fashn_v1_6"


def test_router_plain_flat_lay_goes_to_gemini() -> None:
    decision = choose_route(RoutingInput(garment_photo_type="flat_lay"))
    assert decision.route == "gemini_flash_image"


def test_recolor_and_quality_gate_pass() -> None:
    img_bytes = _make_textured_jpeg(300, 300)
    mask = np.full((300, 300), 255, dtype=np.uint8)
    ok, mask_buf = cv2.imencode(".png", mask)
    assert ok

    out = recolor_garment_lab(img_bytes, mask_buf.tobytes(), "#6B1D2A")
    width, height, digest = validate_image_bytes(out)
    assert (width, height) == (300, 300)
    assert len(digest) == 64


def test_quality_gate_rejects_tiny_and_blank_images() -> None:
    tiny = _make_textured_jpeg(100, 100)
    with pytest.raises(QualityGateError) as exc_tiny:
        validate_image_bytes(tiny)
    assert exc_tiny.value.error_code == "IMAGE_TOO_SMALL"

    blank = np.full((300, 300, 3), 128, dtype=np.uint8)
    ok, blank_buf = cv2.imencode(".png", blank)
    assert ok
    with pytest.raises(QualityGateError) as exc_blank:
        validate_image_bytes(blank_buf.tobytes())
    assert exc_blank.value.error_code == "BLANK_IMAGE"


def test_rate_limit_blocks_after_max_requests() -> None:
    store_id = uuid.uuid4()
    fp = "c" * 64
    for _ in range(3):
        enforce_rate_limit(store_id, fp, max_requests=3, window_seconds=60.0)
    with pytest.raises(QualityGateError) as exc_rl:
        enforce_rate_limit(store_id, fp, max_requests=3, window_seconds=60.0)
    assert exc_rl.value.http_status == 429


def test_cache_key_hash_is_deterministic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://test:test@localhost:5432/test")
    from app.services.cache import build_cache_key_hash

    sid, vid = uuid.uuid4(), uuid.uuid4()
    h1 = build_cache_key_hash(
        store_id=sid,
        variant_id=vid,
        model_source="user_upload",
        selected_size="M",
        garment_category="top",
        fit_style="Regular Fit",
        measurement_tag="sh:45.0",
        img_hash="a" * 64,
    )
    h2 = build_cache_key_hash(
        store_id=sid,
        variant_id=vid,
        model_source="user_upload",
        selected_size="M",
        garment_category="top",
        fit_style="Regular Fit",
        measurement_tag="sh:45.0",
        img_hash="a" * 64,
    )
    assert h1 == h2
    assert len(h1) == 64


def test_alerts_noop_when_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://test:test@localhost:5432/test")
    from app.core.config import settings
    from app.services.alerts import send_error_alert

    monkeypatch.setattr(settings, "DISCORD_WEBHOOK_URL", "")
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", "")

    res = asyncio.run(send_error_alert("Test", "No webhook configured"))
    assert res == {"discord": False, "telegram": False}

import uuid
from typing import Literal

from pydantic import BaseModel, Field


class TryOnRequest(BaseModel):
    session_fingerprint: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-fA-F]{64}$",
    )
    model_source: Literal["user_upload", "preset_lk_model"] = "user_upload"
    selected_size: Literal["XS", "S", "M", "L", "XL", "XXL"] = "M"
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=64)
    product_id: uuid.UUID | None = None
    variant_id: uuid.UUID | None = None
    external_sku: str | None = None
    simulate_failure: bool = False
    user_image_base64: str | None = None
    garment_image_base64: str | None = None
    fit_style: Literal["Slim Fit", "Normal Fit", "Oversize"] = "Normal Fit"
    shoulder_cm: float | None = Field(default=None, ge=35.0, le=60.0)


class TryOnResponse(BaseModel):
    tryon_log_id: uuid.UUID
    status: str
    replayed: bool
    cache_hit: bool = False
    provider_used: str | None = None
    route_reason: str | None = None
    result_image_url: str | None = None
    credits_remaining: int | None = None
    error_code: str | None = None
    scan_summary: dict[str, str] | None = None
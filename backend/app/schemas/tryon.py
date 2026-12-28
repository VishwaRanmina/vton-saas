import uuid
from typing import Literal

from pydantic import BaseModel, Field, model_validator

FIT_STYLE_TO_TYPE = {
    "Regular Fit": "normal",
    "Slim Fit": "slim",
    "Oversize": "oversize",
}


def fit_type_from_label(fit_style: str) -> str:
    return FIT_STYLE_TO_TYPE[fit_style]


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
    fit_style: Literal["Regular Fit", "Slim Fit", "Oversize"] = "Regular Fit"
    garment_category: Literal["top", "bottom"] = "top"
    shoulder_cm: float | None = Field(default=None, ge=35.0, le=60.0)
    hip_cm: float | None = Field(default=None, ge=60.0, le=160.0)
    garment_image_url: str | None = Field(default=None, max_length=2048)
    turnstile_token: str | None = Field(default=None, max_length=4096)

    @model_validator(mode="after")
    def validate_measurement_for_category(self) -> "TryOnRequest":
        if self.garment_category == "top" and self.hip_cm is not None:
            raise ValueError("hip_cm is only valid for bottom garments.")
        if self.garment_category == "bottom" and self.shoulder_cm is not None:
            raise ValueError("shoulder_cm is only valid for top garments.")
        return self


class TryOnResponse(BaseModel):
    job_id: uuid.UUID | None = None
    tryon_log_id: uuid.UUID | None = None
    cache_entry_id: uuid.UUID | None = None
    status: str
    replayed: bool
    cache_hit: bool = False
    provider_used: str | None = None
    route_reason: str | None = None
    result_image_url: str | None = None
    credits_remaining: int | None = None
    error_code: str | None = None
    scan_summary: dict[str, str] | None = None
    expires_in_minutes: int | None = None

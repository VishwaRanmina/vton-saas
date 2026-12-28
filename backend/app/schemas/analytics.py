import uuid
from typing import Literal

from pydantic import BaseModel, Field

EventType = Literal[
    "product_view",
    "tryon_open",
    "tryon_opened",
    "tryon_completed",
    "size_selected",
    "add_to_cart",
    "add_to_cart_after_tryon",
    "order_placed",
    "order_returned",
]
FeedbackReason = Literal[
    "face_changed",
    "print_distorted",
    "logo_distorted",
    "wrong_fit",
    "bad_color",
    "bad_lighting",
    "jewelry_changed",
    "other",
]


class StorefrontEventRequest(BaseModel):
    event_type: EventType
    session_fingerprint: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")
    product_id: uuid.UUID | None = None
    variant_id: uuid.UUID | None = None
    tryon_log_id: uuid.UUID | None = None


class TryOnFeedbackRequest(BaseModel):
    tryon_log_id: uuid.UUID
    rating: Literal["up", "down"]
    reason_code: FeedbackReason | None = None

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol


class ProviderError(Exception):
    """Raised when a try-on provider fails, times out, or rejects input."""

    def __init__(self, error_code: str, message: str = "") -> None:
        self.error_code = error_code
        super().__init__(message or error_code)


@dataclass(frozen=True)
class ProviderRequest:
    tryon_log_id: uuid.UUID
    store_id: uuid.UUID
    route: str
    model_source: str
    selected_size: str
    simulate_failure: bool = False


@dataclass(frozen=True)
class ProviderResult:
    provider_used: str
    result_image_url: str
    api_cost_lkr: Decimal = Decimal("0.00")
    processing_time_ms: int = 0


class TryOnProvider(Protocol):
    async def generate(self, req: ProviderRequest) -> ProviderResult: ...
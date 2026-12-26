import asyncio
import time
from decimal import Decimal

from app.providers.base import ProviderError, ProviderRequest, ProviderResult


class MockTryOnProvider:
    def __init__(self, delay_seconds: float = 0.3) -> None:
        self.delay_seconds = delay_seconds

    async def generate(self, req: ProviderRequest) -> ProviderResult:
        start = time.perf_counter()
        await asyncio.sleep(self.delay_seconds)

        if req.simulate_failure:
            raise ProviderError(
                error_code="MOCK_SIMULATED_FAILURE",
                message="Simulated provider failure for refund testing.",
            )

        elapsed_ms = int((time.perf_counter() - start) * 1000)
        image_url = f"https://example.com/mock-results/{req.tryon_log_id}.jpg"
        return ProviderResult(
            provider_used=f"mock:{req.route}",
            result_image_url=image_url,
            api_cost_lkr=Decimal("0.00"),
            processing_time_ms=elapsed_ms,
        )
from app.core.config import settings
from app.providers.base import (
    ProviderError,
    ProviderRequest,
    ProviderResult,
    TryOnProvider,
)
from app.providers.fashn import FashnV16Provider
from app.providers.gemini import GeminiFlashImageProvider
from app.providers.mock import MockTryOnProvider

_mock_provider = MockTryOnProvider()
_gemini_provider = GeminiFlashImageProvider()
_fashn_provider = FashnV16Provider()


def get_provider(_route: str, *, mock_ai_mode: bool) -> TryOnProvider:
    if mock_ai_mode:
        return _mock_provider
    if settings.PRIMARY_PROVIDER == "fashn":
        return _fashn_provider
    return _gemini_provider


def _is_transient(error: ProviderError) -> bool:
    code = error.error_code
    return (
        "TIMEOUT" in code
        or "NETWORK" in code
        or "RATE_LIMITED" in code
        or code.endswith("_429")
        or "UPSTREAM_ERROR" in code
        or any(code.endswith(f"_{status}") for status in range(500, 600))
    )


async def generate_with_fallback(
    req: ProviderRequest,
    *,
    mock_ai_mode: bool,
    fallback_enabled: bool | None = None,
) -> ProviderResult:
    if mock_ai_mode:
        return await _mock_provider.generate(req)
    if settings.PRIMARY_PROVIDER == "fashn" and req.fit_style != "Regular Fit":
        # FASHN v1.6 has no fit-style input; Gemini is the only current adapter
        # that can faithfully apply Slim Fit and Oversize in its prompt.
        return await _gemini_provider.generate(req)
    primary = get_provider(req.route, mock_ai_mode=False)
    try:
        return await primary.generate(req)
    except ProviderError as exc:
        enabled = (
            settings.PROVIDER_FALLBACK_ENABLED
            if fallback_enabled is None
            else fallback_enabled
        )
        if mock_ai_mode or not enabled or not _is_transient(exc):
            raise
        secondary = _gemini_provider if primary is _fashn_provider else _fashn_provider
        if secondary is _fashn_provider and req.fit_style != "Regular Fit":
            raise
        return await secondary.generate(req)

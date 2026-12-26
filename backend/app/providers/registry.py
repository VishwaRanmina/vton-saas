from app.providers.base import TryOnProvider
from app.providers.fashn import FashnV16Provider
from app.providers.gemini import GeminiFlashImageProvider
from app.providers.mock import MockTryOnProvider

_mock_provider = MockTryOnProvider()
_gemini_provider = GeminiFlashImageProvider()
_fashn_provider = FashnV16Provider()


def get_provider(route: str, *, mock_ai_mode: bool) -> TryOnProvider:
    if mock_ai_mode:
        return _mock_provider
    if route == "fashn_v1_6":
        return _fashn_provider
    return _gemini_provider
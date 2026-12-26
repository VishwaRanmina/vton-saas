from app.providers.base import ProviderError, ProviderRequest, ProviderResult


class GeminiFlashImageProvider:
    async def generate(self, req: ProviderRequest) -> ProviderResult:
        raise ProviderError(
            error_code="GEMINI_NOT_CONFIGURED",
            message=f"Gemini adapter not yet wired for route {req.route}.",
        )
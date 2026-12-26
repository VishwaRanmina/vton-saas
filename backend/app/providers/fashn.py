from app.providers.base import ProviderError, ProviderRequest, ProviderResult


class FashnV16Provider:
    async def generate(self, req: ProviderRequest) -> ProviderResult:
        raise ProviderError(
            error_code="FASHN_NOT_CONFIGURED",
            message=f"FASHN v1.6 adapter not yet wired for route {req.route}.",
        )
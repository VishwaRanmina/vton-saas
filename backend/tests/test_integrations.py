import asyncio
import uuid
from dataclasses import replace
from decimal import Decimal

import pytest
from starlette.requests import Request

from app.core.config import settings
from app.providers import registry
from app.providers.base import ProviderError, ProviderRequest, ProviderResult
from app.providers.fashn import FashnV16Provider
from app.services import security
from scripts.import_catalog_csv import parse_catalog_rows


def _request() -> ProviderRequest:
    return ProviderRequest(
        tryon_log_id=uuid.uuid4(),
        store_id=uuid.uuid4(),
        route="gemini_flash_image",
        model_source="user_upload",
        selected_size="M",
        user_image_bytes=b"user",
        garment_image_bytes=b"garment",
        garment_category="bottom",
        fit_style="Oversize",
    )


@pytest.mark.parametrize(
    ("status", "error_code"),
    [
        (429, "FASHN_RATE_LIMITED"),
        (503, "FASHN_UPSTREAM_ERROR"),
        (400, "FASHN_REQUEST_REJECTED"),
    ],
)
def test_fashn_http_errors_are_typed_and_sanitized(status: int, error_code: str) -> None:
    error = FashnV16Provider._http_error(status)
    assert error.error_code == error_code
    assert "unit-test-secret" not in str(error)


def test_fashn_mocked_http_429_maps_to_typed_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "FASHN_API_KEY", "test-key")

    class _Response:
        status_code = 429

    class _Client:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            return _Response()

    monkeypatch.setattr("app.providers.fashn.httpx.AsyncClient", _Client)
    with pytest.raises(ProviderError) as error:
        asyncio.run(FashnV16Provider().generate(_request()))
    assert error.value.error_code == "FASHN_RATE_LIMITED"
    assert "test-key" not in str(error.value)


def test_provider_fallback_is_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FailingProvider:
        async def generate(self, _request):
            raise ProviderError("FASHN_RATE_LIMITED", "safe")

    class _FallbackProvider:
        async def generate(self, _request):
            return ProviderResult("gemini", "https://example.test/result", Decimal(0))

    monkeypatch.setattr(settings, "PRIMARY_PROVIDER", "fashn")
    monkeypatch.setattr(settings, "PROVIDER_FALLBACK_ENABLED", False)
    monkeypatch.setattr(registry, "_fashn_provider", _FailingProvider())
    monkeypatch.setattr(registry, "_gemini_provider", _FallbackProvider())
    with pytest.raises(ProviderError):
        asyncio.run(
            registry.generate_with_fallback(
                replace(_request(), fit_style="Regular Fit"), mock_ai_mode=False
            )
        )


def test_provider_fallback_runs_only_for_transient_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FailingProvider:
        async def generate(self, _request):
            raise ProviderError("FASHN_RATE_LIMITED", "safe")

    class _FallbackProvider:
        async def generate(self, _request):
            return ProviderResult("gemini", "https://example.test/result", Decimal(0))

    monkeypatch.setattr(settings, "PRIMARY_PROVIDER", "fashn")
    monkeypatch.setattr(registry, "_fashn_provider", _FailingProvider())
    monkeypatch.setattr(registry, "_gemini_provider", _FallbackProvider())
    result = asyncio.run(
        registry.generate_with_fallback(
            replace(_request(), fit_style="Regular Fit"),
            mock_ai_mode=False,
            fallback_enabled=True,
        )
    )
    assert result.provider_used == "gemini"


def test_fashn_primary_routes_unsupported_fit_styles_to_gemini(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []

    class _Provider:
        def __init__(self, name):
            self.name = name

        async def generate(self, _request):
            calls.append(self.name)
            return ProviderResult(self.name, "https://example.test/result", Decimal(0))

    monkeypatch.setattr(settings, "PRIMARY_PROVIDER", "fashn")
    monkeypatch.setattr(registry, "_fashn_provider", _Provider("fashn"))
    monkeypatch.setattr(registry, "_gemini_provider", _Provider("gemini"))
    result = asyncio.run(registry.generate_with_fallback(_request(), mock_ai_mode=False))
    assert result.provider_used == "gemini"
    assert calls == ["gemini"]


def test_gemini_failure_does_not_fallback_to_fashn_for_selected_fit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FailingGemini:
        async def generate(self, _request):
            raise ProviderError("GEMINI_RATE_LIMITED", "safe")

    class _Fashn:
        async def generate(self, _request):
            raise AssertionError("FASHN v1.6 cannot apply non-regular fit styles")

    monkeypatch.setattr(settings, "PRIMARY_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "PROVIDER_FALLBACK_ENABLED", True)
    monkeypatch.setattr(registry, "_gemini_provider", _FailingGemini())
    monkeypatch.setattr(registry, "_fashn_provider", _Fashn())
    with pytest.raises(ProviderError) as error:
        asyncio.run(
            registry.generate_with_fallback(
                replace(_request(), fit_style="Oversize"), mock_ai_mode=False
            )
        )
    assert error.value.error_code == "GEMINI_RATE_LIMITED"


def test_turnstile_disabled_and_mocked_pass_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "TURNSTILE_ENABLED", False)
    assert asyncio.run(security.verify_turnstile(None, "127.0.0.1"))
    monkeypatch.setattr(settings, "TURNSTILE_ENABLED", True)
    monkeypatch.setattr(settings, "TURNSTILE_SECRET_KEY", "test-secret")

    class _Response:
        status_code = 200

        def __init__(self, success: bool) -> None:
            self.success = success

        def json(self):
            return {"success": self.success}

    class _Client:
        success = True

        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            return _Response(self.success)

    monkeypatch.setattr(security.httpx, "AsyncClient", _Client)
    assert asyncio.run(security.verify_turnstile("token", "127.0.0.1"))
    _Client.success = False
    assert not asyncio.run(security.verify_turnstile("token", "127.0.0.1"))


def test_proxy_headers_are_ignored_unless_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    request = Request(
        {
            "type": "http",
            "headers": [(b"x-forwarded-for", b"198.51.100.99, 203.0.113.10")],
            "client": ("192.0.2.5", 1234),
        }
    )
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)
    assert security.client_ip(request) == "192.0.2.5"

    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", True)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", ["10.0.0.0/24"])
    monkeypatch.setattr(settings, "TRUSTED_PROXY_COUNT", 1)
    assert security.client_ip(request) == "192.0.2.5"

    trusted_request = Request(
        {
            "type": "http",
            "headers": [(b"x-forwarded-for", b"198.51.100.99, 203.0.113.10")],
            "client": ("10.0.0.2", 1234),
        }
    )
    assert security.client_ip(trusted_request) == "203.0.113.10"
    monkeypatch.setattr(settings, "TRUSTED_PROXY_COUNT", 2)
    two_hop_request = Request(
        {
            "type": "http",
            "headers": [
                (b"x-forwarded-for", b"198.51.100.99, 203.0.113.10, 10.0.0.8")
            ],
            "client": ("10.0.0.2", 1234),
        }
    )
    assert security.client_ip(two_hop_request) == "203.0.113.10"
    invalid_chain_request = Request(
        {
            "type": "http",
            "headers": [(b"x-forwarded-for", b"invalid, 203.0.113.10")],
            "client": ("10.0.0.2", 1234),
        }
    )
    assert security.client_ip(invalid_chain_request) == "10.0.0.2"


def test_catalog_csv_dry_run_parser_validates_rows() -> None:
    rows = parse_catalog_rows(
        [
            {
                "sku": "TSHIRT-1",
                "title": "Cotton shirt",
                "category": "top",
                "image_url": "https://cdn.example.test/shirt.jpg",
                "has_logo_or_text": "false",
                "has_complex_print": "true",
                "recolor_safe": "false",
                "size_chart_json": '{"M": 98}',
            }
        ]
    )
    assert rows[0]["category"] == "tops"
    assert rows[0]["has_complex_print"] is True
    assert rows[0]["size_chart"] == {"M": 98}
    with pytest.raises(ValueError, match="HTTPS"):
        parse_catalog_rows(
            [
                {
                    "sku": "BAD-1",
                    "title": "Bad shirt",
                    "category": "top",
                    "image_url": "http://example.test/image.jpg",
                }
            ]
        )

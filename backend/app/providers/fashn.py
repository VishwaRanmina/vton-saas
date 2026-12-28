from __future__ import annotations

import asyncio
import base64
import time
from decimal import Decimal
from urllib.parse import urlparse

import httpx

from app.core.config import settings
from app.providers.base import ProviderError, ProviderRequest, ProviderResult
from app.services.storage import get_storage_service


class FashnV16Provider:
    """Adapter for the FASHN v1.6 run/status API."""

    @staticmethod
    def _http_error(status_code: int) -> ProviderError:
        if status_code == 429:
            return ProviderError("FASHN_RATE_LIMITED", "FASHN is rate limited.")
        if status_code >= 500:
            return ProviderError("FASHN_UPSTREAM_ERROR", "FASHN is temporarily unavailable.")
        return ProviderError("FASHN_REQUEST_REJECTED", "FASHN rejected the request.")

    async def generate(self, req: ProviderRequest) -> ProviderResult:
        api_key = settings.FASHN_API_KEY.strip()
        if not api_key:
            raise ProviderError("FASHN_KEY_MISSING", "FASHN is not configured.")
        if not req.user_image_bytes or not req.garment_image_bytes:
            raise ProviderError("IMAGES_REQUIRED", "Both images are required.")

        def data_uri(data: bytes, mime: str) -> str:
            return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"

        category = "tops" if req.garment_category == "top" else "bottoms"
        # v1.6 has no fit-style parameter. Keep that preference in result metadata
        # while sending only documented input fields to avoid rejected requests.
        payload = {
            "model_name": "tryon-v1.6",
            "inputs": {
                "model_image": data_uri(req.user_image_bytes, req.user_image_mime),
                "garment_image": data_uri(req.garment_image_bytes, req.garment_image_mime),
                "category": category,
                "return_base64": True,
                "output_format": "jpeg",
                "mode": "balanced",
            },
        }
        api_base = settings.FASHN_API_BASE_URL.rstrip("/")
        if not api_base.startswith("https://"):
            raise ProviderError("FASHN_CONFIG_ERROR", "FASHN endpoint must use HTTPS.")
        started = time.perf_counter()
        try:
            async with asyncio.timeout(settings.PROVIDER_TIMEOUT_SECONDS):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(30.0), follow_redirects=False, trust_env=False
                ) as client:
                    response = await client.post(
                        f"{api_base}/v1/run",
                        json=payload,
                        headers={"Authorization": f"Bearer {api_key}"},
                    )
                    if response.status_code >= 400:
                        raise self._http_error(response.status_code)
                    try:
                        run_body = response.json()
                    except ValueError as exc:
                        raise ProviderError(
                            "FASHN_INVALID_RESPONSE", "FASHN returned an invalid response."
                        ) from exc
                    prediction_id = run_body.get("id")
                    if not isinstance(prediction_id, str) or not prediction_id:
                        raise ProviderError(
                            "FASHN_INVALID_RESPONSE", "FASHN returned no prediction ID."
                        )

                    while True:
                        await asyncio.sleep(settings.FASHN_POLL_INTERVAL_SECONDS)
                        status_response = await client.get(
                            f"{api_base}/v1/status/{prediction_id}",
                            headers={"Authorization": f"Bearer {api_key}"},
                        )
                        if status_response.status_code >= 400:
                            raise self._http_error(status_response.status_code)
                        try:
                            status_body = status_response.json()
                        except ValueError as exc:
                            raise ProviderError(
                                "FASHN_INVALID_RESPONSE", "FASHN returned an invalid status."
                            ) from exc
                        state = status_body.get("status")
                        if state == "failed":
                            raise ProviderError(
                                "FASHN_GENERATION_FAILED", "FASHN could not generate this try-on."
                            )
                        if state == "completed":
                            outputs = status_body.get("output")
                            if isinstance(outputs, list) and outputs:
                                output = outputs[0]
                                if isinstance(output, str) and output.startswith("data:"):
                                    header, encoded = output.split(",", 1)
                                    mime = header[5:].split(";", 1)[0]
                                    image_bytes = base64.b64decode(encoded, validate=True)
                                elif isinstance(output, str) and output.startswith("https://"):
                                    host = urlparse(output).hostname
                                    if host not in {"cdn.fashn.ai", "media.fashn.ai"}:
                                        raise ProviderError(
                                            "FASHN_INVALID_RESPONSE", "FASHN returned an invalid result URL."
                                        )
                                    image_response = await client.get(output)
                                    if image_response.status_code >= 400:
                                        raise ProviderError(
                                            "FASHN_RESULT_DOWNLOAD_FAILED", "FASHN result could not be downloaded."
                                        )
                                    image_bytes = image_response.content
                                    mime = image_response.headers.get("content-type", "image/jpeg").split(";", 1)[0]
                                else:
                                    raise ProviderError(
                                        "FASHN_INVALID_RESPONSE", "FASHN returned no usable image."
                                    )
                                break
                            raise ProviderError(
                                "FASHN_INVALID_RESPONSE", "FASHN completed without an image."
                            )
        except ProviderError:
            raise
        except TimeoutError as exc:
            raise ProviderError("FASHN_TIMEOUT", "FASHN request timed out.") from exc
        except httpx.TimeoutException as exc:
            raise ProviderError("FASHN_TIMEOUT", "FASHN request timed out.") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("FASHN_NETWORK_ERROR", "FASHN network request failed.") from exc
        except (ValueError, OSError) as exc:
            raise ProviderError("FASHN_INVALID_RESPONSE", "FASHN returned an invalid image.") from exc

        if len(image_bytes) > 20 * 1024 * 1024:
            raise ProviderError("FASHN_RESULT_TOO_LARGE", "FASHN result exceeded the storage limit.")

        try:
            storage = get_storage_service()
            object_key = storage.upload_result(image_bytes, mime, req.store_id, req.tryon_log_id)
            image_url = storage.get_signed_url(object_key, settings.STORAGE_URL_EXPIRY_SECONDS)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ProviderError("RESULT_STORAGE_ERROR", "Generated result could not be stored.") from exc

        return ProviderResult(
            provider_used="fashn_v1_6",
            result_image_url=image_url,
            api_cost_lkr=Decimal(settings.FASHN_ESTIMATED_COST_LKR),
            processing_time_ms=int((time.perf_counter() - started) * 1000),
            scan_summary={"garment_category": req.garment_category, "fit_style": req.fit_style},
            result_storage_key=object_key,
        )

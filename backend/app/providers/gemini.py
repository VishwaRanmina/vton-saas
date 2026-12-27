import asyncio
import base64
import json
import logging
import time
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path

from app.core.config import settings
from app.providers.base import ProviderError, ProviderRequest, ProviderResult

logger = logging.getLogger(__name__)

_MIME_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}

_FIT_INSTRUCTIONS = {
    "Slim Fit": (
        "snug, tailored, close-to-body fit across chest, torso, and shoulders "
        "with minimal excess fabric"
    ),
    "Oversize": (
        "relaxed, boxy oversized drape with slightly dropped shoulder seams "
        "and loose sleeves"
    ),
    "Normal Fit": (
        "clean, natural everyday regular fit with balanced drape across chest "
        "and shoulders"
    ),
}

_SCAN_PROMPT = (
    "Analyze these two images carefully. Image 1 is the customer photo. "
    "Image 2 is the clothing garment photo. Return a strict JSON object with "
    "exact string keys: body_type, shoulder_profile, background_summary, "
    "garment_category, garment_photo_type, fit_assessment. "
    "Requested size: {size}. Fit style: {fit_style}. Shoulder: {shoulder_label}."
)

_TRYON_PROMPT = (
    "Perform a photorealistic virtual try-on using BOTH provided images. "
    "Image 1 is the EXACT customer photo. Image 2 is the EXACT target garment. "
    "USER SPECS: size '{size}', fit style '{fit_style}' ({fit_instruction}), "
    "shoulder width {shoulder_label}. "
    "SCANNED BODY: body_type '{body_type}', shoulder_profile '{shoulder_profile}'. "
    "PRESERVATION: Strictly keep the person's EXACT face, identity, expression, "
    "hair, skin tone, body proportions, hands, lower clothing (if garment is a top), "
    "pose, lighting, and EXACT original background ({background_summary}). "
    "GARMENT TRANSFER: Replace only the target clothing area with the exact garment "
    "from Image 2. If Image 2 has another model, remove that model and transfer "
    "only the garment. Preserve exact color, fabric texture, collar, sleeves, "
    "buttons, stitching, and any logos/prints without warping. "
    "Return a single crisp photograph with no text, borders, or watermarks."
)


def _post_gemini(
    *,
    api_key: str,
    model: str,
    payload: dict[str, object],
    timeout: int,
) -> dict[str, object]:
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent"
    )
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="ignore")[:300]
        raise ProviderError(
            error_code=f"GEMINI_HTTP_{exc.code}",
            message=f"Gemini API error {exc.code}: {err_text}",
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(
            error_code="GEMINI_NETWORK_ERROR",
            message=str(exc),
        ) from exc


def _call_vision_scan_sync(
    *,
    api_key: str,
    model: str,
    user_bytes: bytes,
    user_mime: str,
    garment_bytes: bytes,
    garment_mime: str,
    selected_size: str,
    fit_style: str,
    shoulder_label: str,
) -> dict[str, str] | None:
    prompt = _SCAN_PROMPT.format(
        size=selected_size,
        fit_style=fit_style,
        shoulder_label=shoulder_label,
    )
    payload: dict[str, object] = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {
                        "inlineData": {
                            "mimeType": user_mime,
                            "data": base64.b64encode(user_bytes).decode("ascii"),
                        }
                    },
                    {
                        "inlineData": {
                            "mimeType": garment_mime,
                            "data": base64.b64encode(garment_bytes).decode("ascii"),
                        }
                    },
                ],
            }
        ],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    try:
        body = _post_gemini(api_key=api_key, model=model, payload=payload, timeout=25)
        candidates = body.get("candidates", [])
        if not isinstance(candidates, list) or not candidates:
            return None
        parts = candidates[0].get("content", {}).get("parts", [])
        text = parts[0].get("text", "{}") if parts else "{}"
        cleaned = str(text).replace("```json", "").replace("```", "").strip()
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items() if v is not None}
    except (ProviderError, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning("Vision scan skipped (fail-open): %s", exc)
    return None


def _call_image_tryon_sync(
    *,
    api_key: str,
    model: str,
    user_bytes: bytes,
    user_mime: str,
    garment_bytes: bytes,
    garment_mime: str,
    selected_size: str,
    fit_style: str,
    shoulder_label: str,
    scan: dict[str, str],
) -> tuple[bytes, str]:
    prompt = _TRYON_PROMPT.format(
        size=selected_size,
        fit_style=fit_style,
        fit_instruction=_FIT_INSTRUCTIONS.get(fit_style, _FIT_INSTRUCTIONS["Normal Fit"]),
        shoulder_label=shoulder_label,
        body_type=scan.get("body_type", "average"),
        shoulder_profile=scan.get("shoulder_profile", "balanced"),
        background_summary=scan.get("background_summary", "original setting"),
    )
    payload: dict[str, object] = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {
                        "inlineData": {
                            "mimeType": user_mime,
                            "data": base64.b64encode(user_bytes).decode("ascii"),
                        }
                    },
                    {
                        "inlineData": {
                            "mimeType": garment_mime,
                            "data": base64.b64encode(garment_bytes).decode("ascii"),
                        }
                    },
                ],
            }
        ],
        "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
    }
    body = _post_gemini(api_key=api_key, model=model, payload=payload, timeout=60)
    candidates = body.get("candidates", [])
    if isinstance(candidates, list):
        for candidate in candidates:
            parts = candidate.get("content", {}).get("parts", [])
            for part in parts:
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    mime = (
                        inline.get("mimeType")
                        or inline.get("mime_type")
                        or "image/png"
                    )
                    return base64.b64decode(inline["data"]), str(mime)

    raise ProviderError(
        error_code="GEMINI_NO_IMAGE",
        message="Gemini returned no image part (check model ID or safety block).",
    )


class GeminiFlashImageProvider:
    async def generate(self, req: ProviderRequest) -> ProviderResult:
        api_key = settings.GEMINI_API_KEY.strip()
        image_model = settings.GEMINI_IMAGE_MODEL.strip()
        vision_model = settings.GEMINI_VISION_MODEL.strip()

        if not api_key:
            raise ProviderError(
                error_code="GEMINI_KEY_MISSING",
                message="Set GEMINI_API_KEY in backend/.env first.",
            )
        if not image_model:
            raise ProviderError(
                error_code="GEMINI_MODEL_MISSING",
                message="Set GEMINI_IMAGE_MODEL in backend/.env.",
            )
        if not req.user_image_bytes or not req.garment_image_bytes:
            raise ProviderError(
                error_code="IMAGES_REQUIRED",
                message="Both user photo and garment photo are required.",
            )

        shoulder_label = (
            f"{req.shoulder_cm:.1f} cm" if req.shoulder_cm is not None else "auto"
        )
        start = time.perf_counter()

        scan_summary: dict[str, str] | None = None
        if vision_model:
            scan_summary = await asyncio.to_thread(
                _call_vision_scan_sync,
                api_key=api_key,
                model=vision_model,
                user_bytes=req.user_image_bytes,
                user_mime=req.user_image_mime,
                garment_bytes=req.garment_image_bytes,
                garment_mime=req.garment_image_mime,
                selected_size=req.selected_size,
                fit_style=req.fit_style,
                shoulder_label=shoulder_label,
            )

        img_bytes, mime = await asyncio.to_thread(
            _call_image_tryon_sync,
            api_key=api_key,
            model=image_model,
            user_bytes=req.user_image_bytes,
            user_mime=req.user_image_mime,
            garment_bytes=req.garment_image_bytes,
            garment_mime=req.garment_image_mime,
            selected_size=req.selected_size,
            fit_style=req.fit_style,
            shoulder_label=shoulder_label,
            scan=scan_summary or {},
        )

        ext = _MIME_TO_EXT.get(mime.lower(), ".png")
        out_dir = Path(settings.RESULTS_DIR)
        out_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{req.tryon_log_id}{ext}"
        (out_dir / filename).write_bytes(img_bytes)

        base_url = settings.PUBLIC_BASE_URL.rstrip("/")
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return ProviderResult(
            provider_used="gemini_flash_image",
            result_image_url=f"{base_url}/results/{filename}",
            api_cost_lkr=Decimal("0.00"),
            processing_time_ms=elapsed_ms,
            scan_summary=scan_summary,
        )
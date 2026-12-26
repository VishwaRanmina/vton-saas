import hashlib
import io
import time
import uuid
from collections import deque

from PIL import Image, ImageStat, UnidentifiedImageError

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MIN_IMAGE_DIM = 256
MAX_ASPECT_RATIO = 4.0
MIN_IMAGE_STDDEV = 8.0
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}

_rate_buckets: dict[str, deque[float]] = {}


class QualityGateError(Exception):
    """Raised when a request fails rate limits or image quality checks."""

    def __init__(
        self,
        error_code: str,
        message: str,
        http_status: int = 400,
    ) -> None:
        self.error_code = error_code
        self.message = message
        self.http_status = http_status
        super().__init__(message)


def enforce_rate_limit(
    store_id: uuid.UUID,
    session_fingerprint: str,
    *,
    max_requests: int = 10,
    window_seconds: float = 60.0,
) -> None:
    key = f"{store_id}:{session_fingerprint}"
    now = time.monotonic()
    bucket = _rate_buckets.setdefault(key, deque())

    while bucket and (now - bucket[0]) > window_seconds:
        bucket.popleft()

    if len(bucket) >= max_requests:
        raise QualityGateError(
            "RATE_LIMIT_EXCEEDED",
            "Too many try-on requests. Please wait a minute.",
            http_status=429,
        )

    bucket.append(now)


def validate_image_bytes(raw_bytes: bytes) -> tuple[int, int, str]:
    if not raw_bytes:
        raise QualityGateError("EMPTY_IMAGE", "Uploaded image is empty.")
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        raise QualityGateError("IMAGE_TOO_LARGE", "Image exceeds 5 MB limit.", 413)

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            fmt = (img.format or "").upper()
            width, height = img.size
            stat = ImageStat.Stat(img.convert("RGB"))
    except (UnidentifiedImageError, OSError) as exc:
        raise QualityGateError(
            "INVALID_IMAGE",
            "File is not a valid image.",
        ) from exc

    if fmt not in ALLOWED_FORMATS:
        raise QualityGateError("UNSUPPORTED_IMAGE", "Use JPEG, PNG, or WEBP.")
    if width < MIN_IMAGE_DIM or height < MIN_IMAGE_DIM:
        raise QualityGateError("IMAGE_TOO_SMALL", "Minimum image size is 256x256.")
    if max(width, height) / min(width, height) > MAX_ASPECT_RATIO:
        raise QualityGateError("BAD_ASPECT_RATIO", "Image aspect ratio too extreme.")
    if max(stat.stddev) < MIN_IMAGE_STDDEV:
        raise QualityGateError("BLANK_IMAGE", "Image appears blank or solid color.")

    img_hash = hashlib.sha256(raw_bytes).hexdigest()
    return width, height, img_hash
from __future__ import annotations

import argparse
import asyncio
import mimetypes
import time
import uuid
from decimal import Decimal
from pathlib import Path

from PIL import Image

from app.core.config import settings
from app.providers.base import ProviderError, ProviderRequest
from app.providers.fashn import FashnV16Provider
from app.providers.gemini import GeminiFlashImageProvider
from app.services.storage import get_storage_service


def image_mime(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "image/jpeg"


def validate_samples(root: Path) -> tuple[list[Path], list[Path]]:
    people = sorted(path for path in (root / "people").iterdir() if path.is_file())
    garments = sorted(path for path in (root / "garments").iterdir() if path.is_file())
    if not people or not garments:
        raise ValueError("Put at least one image in samples/people/ and samples/garments/.")
    for path in people + garments:
        with Image.open(path) as image:
            image.verify()
    return people, garments


def _providers() -> dict[str, object]:
    configured: dict[str, object] = {}
    if settings.FASHN_API_KEY.strip():
        configured["fashn"] = FashnV16Provider()
    if settings.GEMINI_API_KEY.strip() and settings.GEMINI_IMAGE_MODEL.strip():
        configured["gemini"] = GeminiFlashImageProvider()
    return configured


async def run_benchmark(args: argparse.Namespace) -> int:
    sample_root = Path(args.samples).resolve()
    people, garments = validate_samples(sample_root)
    providers = _providers()
    print("provider | garment | fit_style | latency_ms | estimated_cost | status/error_code")
    print("-------- | ------- | --------- | ---------- | -------------- | -----------------")
    if not providers:
        print("none | - | - | - | - | no provider credentials configured")
        return 0
    output_root = Path(args.output).resolve()
    if not args.dry_run:
        output_root.mkdir(parents=True, exist_ok=True)

    for provider_name, provider in providers.items():
        for person_path in people:
            for garment_path in garments:
                if args.dry_run:
                    print(
                        f"{provider_name} | {garment_path.name} | {args.fit_style} | - | - | dry-run"
                    )
                    continue
                req = ProviderRequest(
                    tryon_log_id=uuid.uuid4(),
                    store_id=uuid.uuid4(),
                    route="fashn_v1_6" if provider_name == "fashn" else "gemini_flash_image",
                    model_source="user_upload",
                    selected_size=args.size,
                    user_image_bytes=person_path.read_bytes(),
                    user_image_mime=image_mime(person_path),
                    garment_image_bytes=garment_path.read_bytes(),
                    garment_image_mime=image_mime(garment_path),
                    fit_style=args.fit_style,
                    garment_category=args.category,
                )
                started = time.perf_counter()
                try:
                    result = await provider.generate(req)
                    elapsed = int((time.perf_counter() - started) * 1000)
                    cost = Decimal(result.api_cost_lkr)
                    if result.result_storage_key:
                        output_path = output_root / provider_name / f"{garment_path.stem}-{person_path.stem}.jpg"
                        output_path.parent.mkdir(parents=True, exist_ok=True)
                        output_path.write_bytes(
                            get_storage_service().read_object(result.result_storage_key)
                        )
                    status = "succeeded"
                except ProviderError as exc:
                    elapsed = int((time.perf_counter() - started) * 1000)
                    cost = Decimal(0)
                    status = exc.error_code
                except Exception as exc:  # noqa: BLE001 - benchmark row must remain sanitized
                    elapsed = int((time.perf_counter() - started) * 1000)
                    cost = Decimal(0)
                    status = f"ERROR_{type(exc).__name__}"
                print(
                    f"{provider_name} | {garment_path.name} | {args.fit_style} | "
                    f"{elapsed} | {cost} | {status}"
                )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark configured VTON providers.")
    parser.add_argument("--samples", default="samples")
    parser.add_argument("--output", default="benchmark_outputs")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--fit-style", choices=["Regular Fit", "Slim Fit", "Oversize"], default="Regular Fit")
    parser.add_argument("--category", choices=["top", "bottom"], default="top")
    parser.add_argument("--size", choices=["XS", "S", "M", "L", "XL", "XXL"], default="M")
    args = parser.parse_args()
    try:
        return asyncio.run(run_benchmark(args))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

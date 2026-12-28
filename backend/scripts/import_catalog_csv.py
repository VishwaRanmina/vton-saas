from __future__ import annotations

import argparse
import asyncio
import csv
import json
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models import Product, ProductVariant, Store


def _bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "y"}


def parse_catalog_rows(rows: list[dict[str, str]]) -> list[dict[str, object]]:
    parsed: list[dict[str, object]] = []
    seen: set[str] = set()
    category_map = {"top": "tops", "tops": "tops", "bottom": "bottoms", "bottoms": "bottoms", "one_piece": "one_pieces", "one_pieces": "one_pieces"}
    for line, row in enumerate(rows, start=2):
        sku = (row.get("sku") or "").strip()
        title = (row.get("title") or "").strip()
        category_label = (row.get("category") or "").strip().lower()
        image_url = (row.get("image_url") or "").strip()
        parsed_url = urlparse(image_url)
        if not sku or not title:
            raise ValueError(f"Line {line}: SKU and title are required.")
        if sku in seen:
            raise ValueError(f"Line {line}: duplicate SKU {sku}.")
        seen.add(sku)
        if category_label not in category_map:
            raise ValueError(f"Line {line}: category must be top, bottom, or one_piece.")
        if parsed_url.scheme != "https" or not parsed_url.hostname:
            raise ValueError(f"Line {line}: image_url must be an HTTPS URL.")
        raw_chart = (row.get("size_chart_json") or "").strip()
        chart = None
        if raw_chart:
            try:
                chart = json.loads(raw_chart)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Line {line}: size_chart_json must be valid JSON.") from exc
            if not isinstance(chart, dict) or any(not isinstance(value, (int, float)) for value in chart.values()):
                raise ValueError(f"Line {line}: size_chart_json must be an object of numeric values.")
        parsed.append(
            {
                "sku": sku,
                "title": title,
                "external_product_id": (row.get("external_product_id") or title).strip(),
                "category": category_map[category_label],
                "image_url": image_url,
                "has_logo_or_text": _bool(row.get("has_logo_or_text", "")),
                "has_complex_print": _bool(row.get("has_complex_print", "")),
                "recolor_safe": _bool(row.get("recolor_safe", "")),
                "size_chart": chart,
            }
        )
    return parsed


async def import_rows(store_id: str, rows: list[dict[str, object]]) -> int:
    import uuid

    parsed_store_id = uuid.UUID(store_id)
    async with AsyncSessionLocal() as db:
        store = await db.scalar(select(Store.id).where(Store.id == parsed_store_id))
        if store is None:
            raise ValueError("Store ID does not exist.")
        for item in rows:
            external_product_id = str(item["external_product_id"])
            product = await db.scalar(
                select(Product).where(
                    Product.store_id == parsed_store_id,
                    Product.external_product_id == external_product_id,
                )
            )
            if product is None:
                product = Product(
                    store_id=parsed_store_id,
                    external_product_id=external_product_id,
                    title=str(item["title"]),
                    category=str(item["category"]),
                    shared_size_chart=item["size_chart"],
                )
                db.add(product)
                await db.flush()
            else:
                product.title = str(item["title"])
                product.category = str(item["category"])
                product.shared_size_chart = item["size_chart"]
            variant = await db.scalar(
                select(ProductVariant).where(
                    ProductVariant.store_id == parsed_store_id,
                    ProductVariant.external_sku == str(item["sku"]),
                )
            )
            values = {
                "store_id": parsed_store_id,
                "product_id": product.id,
                "external_sku": str(item["sku"]),
                "color_name": "Catalog import",
                "raw_image_url": str(item["image_url"]),
                "has_logo_or_text": bool(item["has_logo_or_text"]),
                "has_complex_print": bool(item["has_complex_print"]),
                "recolor_safe": bool(item["recolor_safe"]),
            }
            if variant is None:
                db.add(ProductVariant(**values))
            else:
                for field, value in values.items():
                    if field not in {"store_id", "external_sku"}:
                        setattr(variant, field, value)
        await db.commit()
    return len(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate and import a store catalog CSV.")
    parser.add_argument("csv_path")
    parser.add_argument("--store-id", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        with Path(args.csv_path).open(encoding="utf-8-sig", newline="") as handle:
            rows = parse_catalog_rows(list(csv.DictReader(handle)))
        if args.dry_run:
            print(f"validated_rows={len(rows)} no_database_changes=true")
            return 0
        count = asyncio.run(import_rows(args.store_id, rows))
        print(f"upserted_rows={count}")
        return 0
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

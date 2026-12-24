import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.models import CreditTransaction, Product, ProductVariant, Store

DEMO_EMAIL = "founder@ceylonthreads.lk"
START_CREDITS = 100

# අලුත් test shirt එකක් දාන්න ඕනේ නම් මේ list එකට තව block එකක් copy කරන්න
DEMO_PRODUCTS = [
    {
        "ext_id": "ct-solid-crew-001",
        "title": "Colombo Basic Crew Tee",
        "variants": [
            {
                "sku": "CT-CREW-GRY",
                "color": "Heather Grey",
                "hex": "#6B7280",
                "is_base": True,
                "photo_type": "flat_lay",
                "has_logo": False,
                "recolor_safe": True,
            },
            {
                "sku": "CT-CREW-MRN",
                "color": "Colombo Maroon",
                "hex": "#6B1D2A",
                "is_base": False,
                "photo_type": "flat_lay",
                "has_logo": False,
                "recolor_safe": True,
            },
        ],
    },
    {
        "ext_id": "ct-logo-tee-002",
        "title": "Kotte Logo Oversize Tee",
        "variants": [
            {
                "sku": "CT-LOGO-BLK",
                "color": "Jet Black",
                "hex": "#111827",
                "is_base": True,
                "photo_type": "on_model",
                "has_logo": True,
                "recolor_safe": False,
            },
        ],
    },
]


async def get_or_create_store(db: AsyncSession) -> Store:
    found = await db.scalar(select(Store).where(Store.owner_email == DEMO_EMAIL))
    if found:
        print("Store exists:", found.store_name)
        return found

    store = Store(
        store_name="CEYLON THREADS (Dev)",
        owner_email=DEMO_EMAIL,
        publishable_key="pk_dev_ceylon_001",
        allowed_domains=["localhost", "127.0.0.1"],
        credits_remaining=START_CREDITS,
    )
    db.add(store)
    await db.flush()
    db.add(
        CreditTransaction(
            store_id=store.id,
            txn_type="free_trial",
            delta_credits=START_CREDITS,
            balance_after=START_CREDITS,
            payment_ref="DEV-SEED-001",
        )
    )
    print("Created store:", store.store_name)
    return store


async def seed_products(db: AsyncSession, store: Store) -> int:
    added_variants = 0

    for item in DEMO_PRODUCTS:
        product = await db.scalar(
            select(Product).where(
                Product.store_id == store.id,
                Product.external_product_id == item["ext_id"],
            )
        )
        if not product:
            product = Product(
                store_id=store.id,
                external_product_id=item["ext_id"],
                title=item["title"],
                category="tops",
            )
            db.add(product)
            await db.flush()

        for v in item["variants"]:
            exists = await db.scalar(
                select(ProductVariant).where(
                    ProductVariant.store_id == store.id,
                    ProductVariant.external_sku == v["sku"],
                )
            )
            if exists:
                continue

            db.add(
                ProductVariant(
                    store_id=store.id,
                    product_id=product.id,
                    external_sku=v["sku"],
                    color_name=v["color"],
                    color_hex=v["hex"],
                    is_base_variant=v["is_base"],
                    raw_image_url=f"https://example.com/demo/{v['sku']}.jpg",
                    garment_photo_type=v["photo_type"],
                    has_logo_or_text=v["has_logo"],
                    has_complex_print=v["has_logo"],
                    recolor_safe=v["recolor_safe"],
                )
            )
            added_variants += 1

    return added_variants


async def main() -> None:
    if settings.ENVIRONMENT == "production":
        raise RuntimeError("Refusing to seed demo data in production.")

    try:
        async with AsyncSessionLocal() as db:
            store = await get_or_create_store(db)
            added = await seed_products(db, store)
            await db.commit()
            print("Added variants:", added)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
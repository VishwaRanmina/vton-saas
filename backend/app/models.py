import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


# ---------------------------------------------------------------------------
# 1. STORES (Multi-tenant merchant accounts + credit balance)
# ---------------------------------------------------------------------------
class Store(Base):
    __tablename__ = "stores"
    __table_args__ = (
        CheckConstraint("credits_remaining >= 0", name="credits_non_negative"),
        CheckConstraint(
            "plan_tier IN ('starter', 'growth', 'scale', 'enterprise')",
            name="valid_plan_tier",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    store_name: Mapped[str] = mapped_column(String(120), nullable=False)
    owner_email: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    publishable_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    allowed_domains: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    plan_tier: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default=text("'starter'")
    )
    credits_remaining: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("30")
    )
    default_size_chart: Mapped[dict[str, int]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("""'{"S": 92, "M": 98, "L": 104, "XL": 112}'::jsonb"""),
    )
    brand_primary_color: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'#10B981'")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
        onupdate=func.now(),
    )


# ---------------------------------------------------------------------------
# 2. PRODUCTS (Parent garment item — colors live in product_variants)
# ---------------------------------------------------------------------------
class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint(
            "store_id", "external_product_id", name="uq_products_store_ext_id"
        ),
        CheckConstraint(
            "category IN ('tops', 'bottoms', 'one_pieces')",
            name="valid_category",
        ),
        Index("idx_products_store_enabled", "store_id", "tryon_enabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    external_product_id: Mapped[str] = mapped_column(String(100), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    fabric_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    shared_size_chart: Mapped[dict[str, int] | None] = mapped_column(
        JSONB, nullable=True
    )
    tryon_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
        onupdate=func.now(),
    )


# ---------------------------------------------------------------------------
# 3. PRODUCT VARIANTS (Each color/print SKU + Smart Router & Parse-Once tags)
# ---------------------------------------------------------------------------
class ProductVariant(Base):
    __tablename__ = "product_variants"
    __table_args__ = (
        UniqueConstraint("store_id", "external_sku", name="uq_variants_store_sku"),
        CheckConstraint(
            "garment_photo_type IN ('flat_lay', 'on_model', 'unknown')",
            name="valid_photo_type",
        ),
        CheckConstraint(
            "parse_status IN ('pending', 'ready', 'low_quality', 'failed')",
            name="valid_parse_status",
        ),
        Index("idx_variants_product", "product_id"),
        # එක product එකකට උපරිම base variant 1ක් පමණයි (circular FK අවුල නැතුව!)
        Index(
            "idx_variants_one_base_per_product",
            "product_id",
            unique=True,
            postgresql_where=text("is_base_variant = true"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
    )
    external_sku: Mapped[str] = mapped_column(String(100), nullable=False)
    color_name: Mapped[str] = mapped_column(String(60), nullable=False)
    color_hex: Mapped[str | None] = mapped_column(CHAR(7), nullable=True)
    is_base_variant: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    raw_image_url: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_garment_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    logo_crop_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    garment_photo_type: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'unknown'")
    )
    # Smart Router flags (scanned once during onboarding!)
    has_logo_or_text: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    has_complex_print: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    recolor_safe: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    parse_status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'pending'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )


# ---------------------------------------------------------------------------
# 4. CACHE ENTRIES (SHA-256 smart cache + mask key for Rs. 0 solid recolor)
# ---------------------------------------------------------------------------
class CacheEntry(Base):
    __tablename__ = "cache_entries"
    __table_args__ = (
        Index("idx_cache_expires", "expires_at"),
        Index("idx_cache_store_variant", "store_id", "variant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    variant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_variants.id", ondelete="CASCADE"),
        nullable=False,
    )
    cache_key_hash: Mapped[str] = mapped_column(CHAR(64), unique=True, nullable=False)
    result_storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    mask_storage_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    hit_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )


# ---------------------------------------------------------------------------
# 5. TRY-ON LOGS (Every request, cost, latency, privacy auto-delete)
# ---------------------------------------------------------------------------
class TryOnLog(Base):
    __tablename__ = "tryon_logs"
    __table_args__ = (
        UniqueConstraint(
            "store_id", "idempotency_key", name="uq_tryon_store_idempotency"
        ),
        CheckConstraint(
            "model_source IN ('user_upload', 'preset_lk_model')",
            name="valid_model_source",
        ),
        CheckConstraint(
            "fit_type IS NULL OR fit_type IN ('slim', 'normal', 'oversize')",
            name="valid_fit_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'success', 'rejected_quality', 'failed')",
            name="valid_status",
        ),
        Index("idx_tryon_logs_store_created", "store_id", text("created_at DESC")),
        Index(
            "idx_tryon_pending_delete",
            "expires_at",
            postgresql_where=text("is_deleted = false AND expires_at IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="SET NULL"),
        nullable=True,
    )
    variant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_variants.id", ondelete="SET NULL"),
        nullable=True,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    session_fingerprint: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    model_source: Mapped[str] = mapped_column(String(20), nullable=False)
    selected_size: Mapped[str] = mapped_column(String(10), nullable=False)
    recommended_size: Mapped[str | None] = mapped_column(String(10), nullable=True)
    fit_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    cache_hit: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    recolor_used: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    provider_used: Mapped[str | None] = mapped_column(String(40), nullable=True)
    api_cost_lkr: Mapped[Decimal] = mapped_column(
        Numeric(8, 2), nullable=False, server_default=text("0.00")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    added_to_cart: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    storage_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    processing_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )


class TryOnJob(Base):
    __tablename__ = "tryon_jobs"
    __table_args__ = (
        UniqueConstraint("tryon_log_id", name="uq_tryon_jobs_log_id"),
        CheckConstraint(
            "status IN ('queued', 'processing', 'succeeded', 'failed')",
            name="valid_status",
        ),
        Index("idx_tryon_jobs_store_created", "store_id", text("created_at DESC")),
        Index("idx_tryon_jobs_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    tryon_log_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tryon_logs.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'queued'"))
    error_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    result_storage_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()"), onupdate=func.now()
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# 6. CREDIT TRANSACTIONS (Immutable passbook / ledger)
# ---------------------------------------------------------------------------
class CreditTransaction(Base):
    __tablename__ = "credit_transactions"
    __table_args__ = (
        UniqueConstraint("tryon_log_id", "txn_type", name="uq_credit_txn_log_type"),
        CheckConstraint(
            "txn_type IN ('topup_payhere', 'topup_manual', 'tryon_deduct', "
            "'refund', 'free_trial', 'monthly_grant')",
            name="valid_txn_type",
        ),
        CheckConstraint("delta_credits <> 0", name="delta_non_zero"),
        CheckConstraint("balance_after >= 0", name="balance_non_negative"),
        Index("idx_credit_txns_store_created", "store_id", text("created_at DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    tryon_log_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tryon_logs.id", ondelete="SET NULL"),
        nullable=True,
    )
    txn_type: Mapped[str] = mapped_column(String(30), nullable=False)
    delta_credits: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    payment_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )


# ---------------------------------------------------------------------------
# 7. PRODUCT BASELINE METRICS (Pre-install 30-60 days sales for Growth Report)
# ---------------------------------------------------------------------------
class ProductBaselineMetric(Base):
    __tablename__ = "product_baseline_metrics"
    __table_args__ = (
        UniqueConstraint(
            "product_id",
            "period_start",
            "period_end",
            name="uq_baseline_product_period",
        ),
        CheckConstraint("period_end >= period_start", name="valid_period"),
        CheckConstraint(
            "views_count >= 0 AND orders_count >= 0 "
            "AND returns_count >= 0 AND revenue_lkr >= 0",
            name="metrics_non_negative",
        ),
        Index("idx_baseline_store_product", "store_id", "product_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    views_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    orders_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    returns_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    revenue_lkr: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, server_default=text("0.00")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )


# ---------------------------------------------------------------------------
# 8. STOREFRONT EVENTS (Views, Cart, Orders, Returns — 3-Layer ROI)
# ---------------------------------------------------------------------------
class StorefrontEvent(Base):
    __tablename__ = "storefront_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('product_view', 'tryon_open', 'tryon_opened', "
            "'tryon_completed', 'size_selected', 'add_to_cart', "
            "'add_to_cart_after_tryon', 'order_placed', 'order_returned')",
            name="valid_event_type",
        ),
        CheckConstraint(
            "order_value_lkr IS NULL OR order_value_lkr >= 0",
            name="order_value_non_negative",
        ),
        Index(
            "idx_events_store_type_created",
            "store_id",
            "event_type",
            text("created_at DESC"),
        ),
        Index("idx_events_product_type", "product_id", "event_type"),
        # Shopify/WooCommerce webhook retry වුණත් එක order එක දෙපාරක් count නොවෙන්න
        Index(
            "idx_events_order_dedup",
            "store_id",
            "event_type",
            "external_order_id",
            unique=True,
            postgresql_where=text("external_order_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="SET NULL"),
        nullable=True,
    )
    variant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("product_variants.id", ondelete="SET NULL"),
        nullable=True,
    )
    tryon_log_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tryon_logs.id", ondelete="SET NULL"),
        nullable=True,
    )
    session_fingerprint: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    external_order_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    order_value_lkr: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )


# ---------------------------------------------------------------------------
# 9. TRY-ON FEEDBACK (1-tap thumbs up/down + reason codes)
# ---------------------------------------------------------------------------
class TryOnFeedback(Base):
    __tablename__ = "tryon_feedback"
    __table_args__ = (
        CheckConstraint("rating IN ('up', 'down')", name="valid_rating"),
        CheckConstraint(
            "reason_code IS NULL OR reason_code IN ('face_changed', "
            "'print_distorted', 'logo_distorted', 'wrong_fit', 'bad_color', "
            "'bad_lighting', 'jewelry_changed', 'other')",
            name="valid_reason_code",
        ),
        Index("idx_feedback_store_rating", "store_id", "rating"),
    )

    tryon_log_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tryon_logs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    rating: Mapped[str] = mapped_column(String(10), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )

    
    

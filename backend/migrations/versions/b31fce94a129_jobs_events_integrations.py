"""Add try-on jobs and extend analytics enums.

Revision ID: b31fce94a129
Revises: ca91ca8195c3
"""

from alembic import op
import sqlalchemy as sa

revision = "b31fce94a129"
down_revision = "ca91ca8195c3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tryon_jobs",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("store_id", sa.UUID(), nullable=False),
        sa.Column("tryon_log_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("error_code", sa.String(length=50), nullable=True),
        sa.Column("result_storage_key", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'succeeded', 'failed')",
            name=op.f("ck_tryon_jobs_valid_status"),
        ),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tryon_log_id"], ["tryon_logs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tryon_log_id", name="uq_tryon_jobs_log_id"),
    )
    op.create_index("idx_tryon_jobs_store_created", "tryon_jobs", ["store_id", sa.literal_column("created_at DESC")])
    op.create_index("idx_tryon_jobs_status_created", "tryon_jobs", ["status", "created_at"])

    op.drop_constraint(
        op.f("ck_storefront_events_valid_event_type"),
        "storefront_events",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_storefront_events_valid_event_type"),
        "storefront_events",
        "event_type IN ('product_view', 'tryon_open', 'tryon_opened', 'tryon_completed', "
        "'size_selected', 'add_to_cart', 'add_to_cart_after_tryon', 'order_placed', 'order_returned')",
    )
    op.drop_constraint(
        op.f("ck_tryon_feedback_valid_reason_code"),
        "tryon_feedback",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_tryon_feedback_valid_reason_code"),
        "tryon_feedback",
        "reason_code IS NULL OR reason_code IN ('face_changed', 'print_distorted', "
        "'logo_distorted', 'wrong_fit', 'bad_color', 'bad_lighting', 'jewelry_changed', 'other')",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_tryon_feedback_valid_reason_code"),
        "tryon_feedback",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_tryon_feedback_valid_reason_code"),
        "tryon_feedback",
        "reason_code IS NULL OR reason_code IN ('face_changed', 'print_distorted', 'wrong_fit', "
        "'bad_color', 'jewelry_changed', 'other')",
    )
    op.drop_constraint(
        op.f("ck_storefront_events_valid_event_type"),
        "storefront_events",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_storefront_events_valid_event_type"),
        "storefront_events",
        "event_type IN ('product_view', 'tryon_open', 'add_to_cart', 'order_placed', 'order_returned')",
    )
    op.drop_index("idx_tryon_jobs_status_created", table_name="tryon_jobs")
    op.drop_index("idx_tryon_jobs_store_created", table_name="tryon_jobs")
    op.drop_table("tryon_jobs")

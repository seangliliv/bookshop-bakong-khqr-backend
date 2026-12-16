"""add KHR inventory, orders, and payment attempts

Revision ID: 0003_orders_checkout
Revises: 0002_customer_auth
Create Date: 2026-12-16

"""

from alembic import op
import sqlalchemy as sa

revision = "0003_orders_checkout"
down_revision = "0002_customer_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE books "
        "SET price = ROUND(price * 4000, 0), "
        "was = CASE WHEN was IS NULL THEN NULL ELSE ROUND(was * 4000, 0) END"
    )
    op.add_column(
        "books",
        sa.Column("stock_quantity", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        "ck_books_stock_quantity_nonnegative", "books", "stock_quantity >= 0"
    )
    op.create_check_constraint("ck_books_price_nonnegative", "books", "price >= 0")
    op.drop_column("books", "in_stock")

    op.create_table(
        "orders",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="pending_payment",
        ),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="KHR"),
        sa.Column("subtotal", sa.Numeric(12, 0), nullable=False),
        sa.Column("delivery_fee", sa.Numeric(12, 0), nullable=False),
        sa.Column("total", sa.Numeric(12, 0), nullable=False),
        sa.Column("recipient_name", sa.String(length=120), nullable=False),
        sa.Column("recipient_phone", sa.String(length=32), nullable=False),
        sa.Column("delivery_city", sa.String(length=80), nullable=False),
        sa.Column("delivery_district", sa.String(length=120), nullable=False),
        sa.Column("delivery_commune", sa.String(length=120), nullable=False),
        sa.Column("delivery_address", sa.String(length=500), nullable=False),
        sa.Column("delivery_note", sa.Text(), nullable=True),
        sa.Column("reservation_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customer_accounts.id"]),
        sa.CheckConstraint("subtotal >= 0", name="ck_orders_subtotal_nonnegative"),
        sa.CheckConstraint("delivery_fee >= 0", name="ck_orders_delivery_nonnegative"),
        sa.CheckConstraint("total >= 0", name="ck_orders_total_nonnegative"),
        sa.CheckConstraint(
            "total = subtotal + delivery_fee",
            name="ck_orders_total_matches_amounts",
        ),
    )
    op.create_index("ix_orders_customer_id", "orders", ["customer_id"])
    op.create_index(
        "ix_orders_status_reservation_expires_at",
        "orders",
        ["status", "reservation_expires_at"],
    )

    op.create_table(
        "order_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.String(length=36), nullable=False),
        sa.Column("book_id", sa.String(length=120), nullable=False),
        sa.Column("book_title", sa.String(length=240), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 0), nullable=False),
        sa.Column("line_total", sa.Numeric(12, 0), nullable=False),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="CASCADE"),
        sa.CheckConstraint("quantity > 0", name="ck_order_items_quantity_positive"),
        sa.CheckConstraint("unit_price >= 0", name="ck_order_items_price_nonnegative"),
        sa.CheckConstraint("line_total >= 0", name="ck_order_items_total_nonnegative"),
        sa.CheckConstraint(
            "line_total = unit_price * quantity",
            name="ck_order_items_total_matches_quantity",
        ),
    )
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])
    op.create_index("ix_order_items_book_id", "order_items", ["book_id"])

    op.create_table(
        "payment_attempts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.String(length=36), nullable=False),
        sa.Column("reference", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("gateway_response", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("order_id"),
        sa.UniqueConstraint("reference"),
        sa.CheckConstraint(
            "status IN ('requesting', 'issued', 'unknown')",
            name="ck_payment_attempts_status",
        ),
    )


def downgrade() -> None:
    op.drop_table("payment_attempts")
    op.drop_index("ix_order_items_book_id", table_name="order_items")
    op.drop_index("ix_order_items_order_id", table_name="order_items")
    op.drop_table("order_items")
    op.drop_index("ix_orders_status_reservation_expires_at", table_name="orders")
    op.drop_index("ix_orders_customer_id", table_name="orders")
    op.drop_table("orders")

    op.add_column(
        "books",
        sa.Column("in_stock", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute("UPDATE books SET in_stock = stock_quantity > 0")
    op.drop_constraint(
        "ck_books_stock_quantity_nonnegative", "books", type_="check"
    )
    op.drop_constraint("ck_books_price_nonnegative", "books", type_="check")
    op.drop_column("books", "stock_quantity")
    op.execute(
        "UPDATE books "
        "SET price = ROUND(price / 4000, 2), "
        "was = CASE WHEN was IS NULL THEN NULL ELSE ROUND(was / 4000, 2) END"
    )

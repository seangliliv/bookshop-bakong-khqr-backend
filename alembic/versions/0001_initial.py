"""create bookshop catalog tables

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-18

"""

from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "categories",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.UniqueConstraint("name"),
        sa.UniqueConstraint("slug"),
    )
    op.create_table(
        "books",
        sa.Column("id", sa.String(length=120), primary_key=True),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("author", sa.String(length=240), nullable=False),
        sa.Column("category", sa.String(length=120), nullable=False),
        sa.Column("department", sa.String(length=120), nullable=False),
        sa.Column("price", sa.Numeric(10, 2), nullable=False),
        sa.Column("was", sa.Numeric(10, 2), nullable=True),
        sa.Column("rating", sa.Numeric(3, 2), nullable=False, server_default="5"),
        sa.Column("reviews", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cover", sa.String(length=500), nullable=False),
        sa.Column("badge_label", sa.String(length=80), nullable=True),
        sa.Column("badge_tone", sa.String(length=40), nullable=True),
        sa.Column("stars", sa.Numeric(3, 1), nullable=False, server_default="5"),
        sa.Column("in_stock", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("binding", sa.String(length=40), nullable=False, server_default="paperback"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("languages", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
        sa.Column("category_id", sa.Integer(), sa.ForeignKey("categories.id"), nullable=True),
    )
    op.create_table(
        "cart_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.String(length=120), nullable=False),
        sa.Column("book_id", sa.String(length=120), sa.ForeignKey("books.id"), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_index("ix_cart_lines_session_id", "cart_lines", ["session_id"])


def downgrade() -> None:
    op.drop_index("ix_cart_lines_session_id", table_name="cart_lines")
    op.drop_table("cart_lines")
    op.drop_table("books")
    op.drop_table("categories")

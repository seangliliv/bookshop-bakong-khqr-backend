"""add password reset and Telegram account linking

Revision ID: 0004_password_reset_and_telegram
Revises: 0003_orders_checkout
Create Date: 2026-12-22

"""

from alembic import op
import sqlalchemy as sa


revision = "0004_password_reset_and_telegram"
down_revision = "0003_orders_checkout"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "customer_accounts",
        sa.Column("telegram_id", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "customer_accounts",
        sa.Column("telegram_username", sa.String(length=255), nullable=True),
    )
    op.create_unique_constraint(
        "uq_customer_accounts_telegram_id",
        "customer_accounts",
        ["telegram_id"],
    )

    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customer_accounts.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(
        "ix_password_reset_tokens_customer_id",
        "password_reset_tokens",
        ["customer_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_password_reset_tokens_customer_id",
        table_name="password_reset_tokens",
    )
    op.drop_table("password_reset_tokens")
    op.drop_constraint(
        "uq_customer_accounts_telegram_id",
        "customer_accounts",
        type_="unique",
    )
    op.drop_column("customer_accounts", "telegram_username")
    op.drop_column("customer_accounts", "telegram_id")

"""Add NAT and protocol management fields to servers.

Revision ID: 012
Revises: 011
"""
from alembic import op
import sqlalchemy as sa


revision = "012"
down_revision = "011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "servers",
        sa.Column("nat_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "servers",
        sa.Column("public_host", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "servers",
        sa.Column("hysteria2_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "servers",
        sa.Column("hysteria2_public_port", sa.Integer(), nullable=True),
    )
    op.add_column(
        "servers",
        sa.Column("vless_reality_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "servers",
        sa.Column("vless_reality_public_port", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("servers", "vless_reality_public_port")
    op.drop_column("servers", "vless_reality_enabled")
    op.drop_column("servers", "hysteria2_public_port")
    op.drop_column("servers", "hysteria2_enabled")
    op.drop_column("servers", "public_host")
    op.drop_column("servers", "nat_enabled")

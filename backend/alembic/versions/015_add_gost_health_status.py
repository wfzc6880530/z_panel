"""Add independent TCP and UDP GOST health states.

Revision ID: 015
Revises: 014
"""
from alembic import op
import sqlalchemy as sa


revision = "015"
down_revision = "014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "server_jumphost_tunnels",
        sa.Column("tcp_health_status", sa.String(length=20), nullable=False, server_default="unknown"),
    )
    op.add_column(
        "server_jumphost_tunnels",
        sa.Column("udp_health_status", sa.String(length=20), nullable=False, server_default="unknown"),
    )


def downgrade() -> None:
    op.drop_column("server_jumphost_tunnels", "udp_health_status")
    op.drop_column("server_jumphost_tunnels", "tcp_health_status")

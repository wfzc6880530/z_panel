"""Add isolated UDP tunnel health probe port.

Revision ID: 016
Revises: 015
"""
from alembic import op
import sqlalchemy as sa


revision = "016"
down_revision = "015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "server_jumphost_tunnels",
        sa.Column("udp_probe_port", sa.Integer(), nullable=True),
    )
    op.create_index(
        "uq_sjt_jumphost_udp_probe_port",
        "server_jumphost_tunnels",
        ["jumphost_id", "udp_probe_port"],
        unique=True,
        postgresql_where=sa.text(
            "enabled IS TRUE AND hysteria2_enabled IS TRUE AND udp_probe_port IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index("uq_sjt_jumphost_udp_probe_port", table_name="server_jumphost_tunnels")
    op.drop_column("server_jumphost_tunnels", "udp_probe_port")

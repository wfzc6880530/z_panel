"""Add dedicated GOST transport listener ports.

Revision ID: 014
Revises: 013
"""
from alembic import op
import sqlalchemy as sa


revision = "014"
down_revision = "013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("server_jumphost_tunnels", sa.Column("tcp_tunnel_port", sa.Integer(), nullable=True))
    op.add_column("server_jumphost_tunnels", sa.Column("udp_tunnel_port", sa.Integer(), nullable=True))
    op.create_index(
        "uq_sjt_jumphost_tcp_tunnel_port",
        "server_jumphost_tunnels",
        ["jumphost_id", "tcp_tunnel_port"],
        unique=True,
        postgresql_where=sa.text(
            "enabled IS TRUE AND vless_reality_enabled IS TRUE AND tcp_tunnel_port IS NOT NULL"
        ),
    )
    op.create_index(
        "uq_sjt_jumphost_udp_tunnel_port",
        "server_jumphost_tunnels",
        ["jumphost_id", "udp_tunnel_port"],
        unique=True,
        postgresql_where=sa.text(
            "enabled IS TRUE AND hysteria2_enabled IS TRUE AND udp_tunnel_port IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index("uq_sjt_jumphost_udp_tunnel_port", table_name="server_jumphost_tunnels")
    op.drop_index("uq_sjt_jumphost_tcp_tunnel_port", table_name="server_jumphost_tunnels")
    op.drop_column("server_jumphost_tunnels", "udp_tunnel_port")
    op.drop_column("server_jumphost_tunnels", "tcp_tunnel_port")

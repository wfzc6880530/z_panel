"""Add server-to-jumphost GOST tunnel bindings.

Revision ID: 013
Revises: 012
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "013"
down_revision = "012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "server_jumphost_tunnels",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "server_id",
            UUID(as_uuid=True),
            sa.ForeignKey("servers.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "jumphost_id",
            UUID(as_uuid=True),
            sa.ForeignKey("jumphosts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("connection_mode", sa.String(length=20), nullable=False, server_default="reverse"),
        sa.Column("tcp_transport", sa.String(length=20), nullable=False, server_default="tls"),
        sa.Column("udp_transport", sa.String(length=20), nullable=False, server_default="quic"),
        sa.Column("vless_reality_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("hysteria2_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("tcp_relay_port", sa.Integer(), nullable=True),
        sa.Column("udp_relay_port", sa.Integer(), nullable=True),
        sa.Column("auth_secret", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="unconfigured"),
        sa.Column("status_message", sa.Text(), nullable=True),
        sa.Column("last_health_check", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index(
        "ix_server_jumphost_tunnels_jumphost_id",
        "server_jumphost_tunnels",
        ["jumphost_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_server_jumphost_tunnels_jumphost_id", table_name="server_jumphost_tunnels")
    op.drop_table("server_jumphost_tunnels")

"""Create explicit GOST tunnels between two Jumphost endpoints.

Revision ID: 017
Revises: 016
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "017"
down_revision = "016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gost_tunnels",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("endpoint_a_jumphost_id", UUID(as_uuid=True),
                  sa.ForeignKey("jumphosts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("endpoint_b_jumphost_id", UUID(as_uuid=True),
                  sa.ForeignKey("jumphosts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("tcp_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("tcp_transport", sa.String(length=20), nullable=False, server_default="tls"),
        sa.Column("tcp_listen_port", sa.Integer(), nullable=False),
        sa.Column("tcp_forward_port", sa.Integer(), nullable=False),
        sa.Column("target_host", sa.String(length=255), nullable=False, server_default="127.0.0.1"),
        sa.Column("target_port", sa.Integer(), nullable=False),
        sa.Column("auth_secret", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
        sa.Column("status_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("endpoint_a_jumphost_id <> endpoint_b_jumphost_id",
                           name="ck_gost_tunnels_distinct_endpoints"),
    )
    op.create_index("ix_gost_tunnels_endpoint_a", "gost_tunnels", ["endpoint_a_jumphost_id"])
    op.create_index("ix_gost_tunnels_endpoint_b", "gost_tunnels", ["endpoint_b_jumphost_id"])
    op.create_index("uq_gost_tunnels_a_listen_port", "gost_tunnels",
                    ["endpoint_a_jumphost_id", "tcp_listen_port"], unique=True)
    op.create_index("uq_gost_tunnels_a_forward_port", "gost_tunnels",
                    ["endpoint_a_jumphost_id", "tcp_forward_port"], unique=True)
    op.create_check_constraint(
        "ck_gost_tunnels_distinct_a_ports", "gost_tunnels",
        "tcp_listen_port <> tcp_forward_port",
    )


def downgrade() -> None:
    op.drop_constraint("ck_gost_tunnels_distinct_a_ports", "gost_tunnels", type_="check")
    op.drop_index("uq_gost_tunnels_a_forward_port", table_name="gost_tunnels")
    op.drop_index("uq_gost_tunnels_a_listen_port", table_name="gost_tunnels")
    op.drop_index("ix_gost_tunnels_endpoint_b", table_name="gost_tunnels")
    op.drop_index("ix_gost_tunnels_endpoint_a", table_name="gost_tunnels")
    op.drop_table("gost_tunnels")

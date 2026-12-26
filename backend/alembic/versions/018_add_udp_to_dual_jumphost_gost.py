"""Add UDP forwarding to dual-Jumphost GOST tunnels."""
from alembic import op
import sqlalchemy as sa

# Alembic's default alembic_version.version_num column is VARCHAR(32).
# Keep revision identifiers within that limit.
revision = "018_udp_dual_gost"
down_revision = "017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("gost_tunnels", sa.Column("udp_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("gost_tunnels", sa.Column("udp_forward_port", sa.Integer(), nullable=True))
    op.add_column("gost_tunnels", sa.Column("udp_probe_port", sa.Integer(), nullable=True))
    op.add_column("gost_tunnels", sa.Column("udp_target_port", sa.Integer(), nullable=True))
    op.add_column("gost_tunnels", sa.Column("tcp_health_status", sa.String(length=20), nullable=False, server_default="unknown"))
    op.add_column("gost_tunnels", sa.Column("udp_health_status", sa.String(length=20), nullable=False, server_default="unknown"))
    op.create_index(
        "uq_gost_tunnels_a_udp_forward_port", "gost_tunnels",
        ["endpoint_a_jumphost_id", "udp_forward_port"], unique=True,
        postgresql_where=sa.text("udp_enabled IS TRUE AND udp_forward_port IS NOT NULL"),
    )
    op.create_index(
        "uq_gost_tunnels_a_udp_probe_port", "gost_tunnels",
        ["endpoint_a_jumphost_id", "udp_probe_port"], unique=True,
        postgresql_where=sa.text("udp_enabled IS TRUE AND udp_probe_port IS NOT NULL"),
    )
    op.create_check_constraint(
        "ck_gost_tunnels_udp_ports_distinct", "gost_tunnels",
        "udp_enabled IS FALSE OR (udp_forward_port IS NOT NULL AND udp_probe_port IS NOT NULL "
        "AND udp_target_port IS NOT NULL AND udp_forward_port <> udp_probe_port)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_gost_tunnels_udp_ports_distinct", "gost_tunnels", type_="check")
    op.drop_index("uq_gost_tunnels_a_udp_probe_port", table_name="gost_tunnels")
    op.drop_index("uq_gost_tunnels_a_udp_forward_port", table_name="gost_tunnels")
    for column in ("udp_health_status", "tcp_health_status", "udp_target_port", "udp_probe_port", "udp_forward_port", "udp_enabled"):
        op.drop_column("gost_tunnels", column)

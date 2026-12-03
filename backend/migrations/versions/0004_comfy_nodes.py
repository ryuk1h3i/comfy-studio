from alembic import op
import sqlalchemy as sa


revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    if "comfy_node" not in {column["name"] for column in sa.inspect(op.get_bind()).get_columns("jobs")}:
        op.add_column("jobs", sa.Column("comfy_node", sa.String(64), nullable=True))


def downgrade():
    op.drop_column("jobs", "comfy_node")
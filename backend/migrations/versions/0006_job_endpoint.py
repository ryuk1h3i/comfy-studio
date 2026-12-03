from alembic import op
import sqlalchemy as sa


revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    if "comfy_url" not in {column["name"] for column in sa.inspect(op.get_bind()).get_columns("jobs")}:
        op.add_column("jobs", sa.Column("comfy_url", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("jobs", "comfy_url")
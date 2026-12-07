from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    if "hidden" not in {column["name"] for column in sa.inspect(op.get_bind()).get_columns("faces")}:
        op.add_column("faces", sa.Column("hidden", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("faces", "hidden")
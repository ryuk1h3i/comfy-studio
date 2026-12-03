from alembic import op
import sqlalchemy as sa


revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    for table in ("prompts", "assets"):
        if "media_type" not in {column["name"] for column in inspector.get_columns(table)}:
            op.add_column(table, sa.Column("media_type", sa.String(8), server_default="image", nullable=False))
    if "duration_seconds" not in {column["name"] for column in inspector.get_columns("assets")}:
        op.add_column("assets", sa.Column("duration_seconds", sa.Float(), nullable=True))


def downgrade():
    op.drop_column("assets", "duration_seconds")
    op.drop_column("assets", "media_type")
    op.drop_column("prompts", "media_type")
from alembic import op
import sqlalchemy as sa

from app.config import CLOTHING_TAGS_ENABLED

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

PRESETS = (
    ("Ritratto", "A portrait of a person, face and shoulders"),
    ("Persone", "A photo of people"),
    ("Paesaggio", "A landscape with natural scenery"),
    ("Montagna", "A landscape with mountains"),
    ("Mare", "A photo of the sea, ocean or beach"),
    ("Bosco", "A forest with trees"),
    ("Fiori", "A photo of flowers"),
    ("Animali", "A photo of animals"),
    ("Cani", "A photo of a dog"),
    ("Gatti", "A photo of a cat"),
    ("Architettura", "A photo of buildings and architecture"),
    ("Citta", "A city street with buildings"),
    ("Interni", "An interior room with furniture"),
    ("Cibo", "A photo of food or a meal"),
    ("Veicoli", "A photo of a car, motorcycle or other vehicle"),
    ("Illustrazione", "A drawing or digital illustration"),
    ("Pittura", "A painting or painted artwork"),
    ("Bianco e nero", "A black and white photograph"),
)


def upgrade():
    tags = sa.table("tags", sa.column("id"), sa.column("name"), sa.column("description"))
    assignments = sa.table("asset_tags", sa.column("tag_id"), sa.column("state"))
    op.execute(assignments.delete().where(assignments.c.state == "suggested"))
    op.execute(tags.delete().where(sa.or_(*(sa.and_(tags.c.name == name, tags.c.description == description)
                                         for name, description in PRESETS)),
                                  ~sa.exists(sa.select(assignments.c.tag_id).where(assignments.c.tag_id == tags.c.id))))
    if CLOTHING_TAGS_ENABLED:
        op.execute("UPDATE assets SET analysis = 'pending', analysis_attempts = 0, analysis_after = 0, "
                   "analysis_error = '' WHERE NOT deleted")


def downgrade():
    pass
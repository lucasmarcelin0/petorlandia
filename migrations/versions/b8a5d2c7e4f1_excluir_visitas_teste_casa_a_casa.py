"""Permite retirar visitas de teste sem aceitar de novo o mesmo UUID."""

from alembic import op
import sqlalchemy as sa


revision = "b8a5d2c7e4f1"
down_revision = "b3d5f7a9c1e2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("entomologia_visita_domiciliar", sa.Column("excluido_em", sa.DateTime(timezone=True)))


def downgrade():
    # Não reintroduz visitas excluídas nos boletins de versões anteriores.
    op.execute("DELETE FROM entomologia_visita_domiciliar WHERE excluido_em IS NOT NULL")
    op.drop_column("entomologia_visita_domiciliar", "excluido_em")

"""Papel "Estagiária SFA": acesso só à tela Contatos de hoje."""
from alembic import op
import sqlalchemy as sa

revision = "c7e4a2d9f1b3"
down_revision = "b3279ac111fe"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('sfa_estagiaria_acesso',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=False),
        sa.Column('concedido_por', sa.String(160), nullable=False),
        sa.Column('concedido_em', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revogado_em', sa.DateTime(timezone=True)),
        sa.Column('revogado_por', sa.String(160)))
    op.create_index('ix_sfa_estagiaria_acesso_user_id', 'sfa_estagiaria_acesso', ['user_id'])


def downgrade():
    op.drop_index('ix_sfa_estagiaria_acesso_user_id', table_name='sfa_estagiaria_acesso')
    op.drop_table('sfa_estagiaria_acesso')

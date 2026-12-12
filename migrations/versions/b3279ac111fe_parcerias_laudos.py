"""Pedidos, regras por parceria e recibos de laudos."""
from alembic import op
import sqlalchemy as sa

revision = "b3279ac111fe"
down_revision = "ea914d805acc"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('laudo_trabalho') as batch:
        batch.add_column(sa.Column('protocolo_envio', sa.String(64)))
        batch.add_column(sa.Column('pedido', sa.JSON()))
        batch.create_unique_constraint('uq_laudo_envio', ['protocolo_envio'])
    op.create_table('parceria_laudo',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('clinica_id', sa.Integer(), nullable=False),
    sa.Column('profissional_id', sa.Integer(), nullable=False),
    sa.Column('estado', sa.String(length=16), nullable=False),
    sa.Column('regras', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['clinica_id'], ['clinica.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['profissional_id'], ['user.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('clinica_id', 'profissional_id', name='uq_parceria_laudo')
    )
    op.create_index(op.f('ix_parceria_laudo_profissional_id'), 'parceria_laudo', ['profissional_id'], unique=False)
    op.create_table('entrega_laudo',
    sa.Column('exame_id', sa.Integer(), nullable=False),
    sa.Column('entregue', sa.DateTime(timezone=True), nullable=False),
    sa.Column('lido', sa.DateTime(timezone=True), nullable=True),
    sa.Column('lembrar_em', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['exame_id'], ['exame_imagem.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('exame_id')
    )
    op.create_index(op.f('ix_entrega_laudo_lembrar_em'), 'entrega_laudo', ['lembrar_em'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_entrega_laudo_lembrar_em'), table_name='entrega_laudo')
    op.drop_table('entrega_laudo')
    op.drop_index(op.f('ix_parceria_laudo_profissional_id'), table_name='parceria_laudo')
    op.drop_table('parceria_laudo')
    with op.batch_alter_table('laudo_trabalho') as batch:
        batch.drop_constraint('uq_laudo_envio', type_='unique')
        batch.drop_column('protocolo_envio')
        batch.drop_column('pedido')

"""Agenda: integração com o Calendly.

Revision ID: e4b7c2d9a1f6
Revises: c7e2a9f4b1d3
Create Date: 2026-12-11 12:30:00.000000

- ``calendly_integracao``: conexão da agenda de um veterinário no Calendly
  (webhook com assinatura própria; o token do Calendly não é guardado).
- ``calendly_agendamento``: cada convidado do Calendly e o agendamento que ele
  gerou, para remarcações e cancelamentos não duplicarem a agenda.

Só acrescenta tabelas: nada existente é alterado.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "e4b7c2d9a1f6"
down_revision = "c7e2a9f4b1d3"
branch_labels = None
depends_on = None


def upgrade():
    tabelas = set(sa.inspect(op.get_bind()).get_table_names())
    if "calendly_integracao" not in tabelas:
        op.create_table(
            "calendly_integracao",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("veterinario_id", sa.Integer(), sa.ForeignKey("veterinario.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
            sa.Column("clinica_id", sa.Integer(), sa.ForeignKey("clinica.id", ondelete="SET NULL"), nullable=True),
            sa.Column("webhook_token", sa.String(length=64), nullable=False, unique=True),
            sa.Column("signing_key", sa.String(length=128), nullable=False),
            sa.Column("calendly_user_uri", sa.String(length=255), nullable=True),
            sa.Column("calendly_nome", sa.String(length=160), nullable=True),
            sa.Column("webhook_uri", sa.String(length=255), nullable=True),
            sa.Column("ativo", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("criado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("desativado_em", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ultimo_evento_em", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ultimo_erro", sa.String(length=255), nullable=True),
        )
        op.create_index("ix_calendly_integracao_veterinario_id", "calendly_integracao", ["veterinario_id"])
    if "calendly_agendamento" not in tabelas:
        op.create_table(
            "calendly_agendamento",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "integracao_id", sa.Integer(),
                sa.ForeignKey("calendly_integracao.id", ondelete="CASCADE"), nullable=False,
            ),
            sa.Column("invitee_uri", sa.String(length=255), nullable=False, unique=True),
            sa.Column("evento_uri", sa.String(length=255), nullable=True),
            sa.Column("appointment_id", sa.Integer(), sa.ForeignKey("appointment.id", ondelete="SET NULL"), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="ativo"),
            sa.Column("criado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("atualizado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_calendly_agendamento_integracao_id", "calendly_agendamento", ["integracao_id"])


def downgrade():
    tabelas = set(sa.inspect(op.get_bind()).get_table_names())
    if "calendly_agendamento" in tabelas:
        op.drop_index("ix_calendly_agendamento_integracao_id", table_name="calendly_agendamento")
        op.drop_table("calendly_agendamento")
    if "calendly_integracao" in tabelas:
        op.drop_index("ix_calendly_integracao_veterinario_id", table_name="calendly_integracao")
        op.drop_table("calendly_integracao")

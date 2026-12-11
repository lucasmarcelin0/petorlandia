"""Google Drive das clínicas solicitantes: cópia dos laudos liberados.

Revision ID: a7d3e9b5c2f4
Revises: f2c8d4a6b1e3
Create Date: 2026-12-11 20:30:00.000000

- ``google_drive_conexao_clinica``: Drive conectado pela equipe da clínica.
- ``exame_imagem_drive_clinica``: cada laudo copiado para o Drive da clínica.

Só acrescenta tabelas: nada existente é alterado.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "a7d3e9b5c2f4"
down_revision = "f2c8d4a6b1e3"
branch_labels = None
depends_on = None


def upgrade():
    tabelas = set(sa.inspect(op.get_bind()).get_table_names())
    if "google_drive_conexao_clinica" not in tabelas:
        op.create_table(
            "google_drive_conexao_clinica",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "clinica_id", sa.Integer(),
                sa.ForeignKey("clinica.id", ondelete="CASCADE"), nullable=False, unique=True,
            ),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="SET NULL"), nullable=True),
            sa.Column("google_email", sa.String(length=255), nullable=True),
            sa.Column("refresh_token", sa.Text(), nullable=True),
            sa.Column("pasta_raiz_id", sa.String(length=128), nullable=True),
            sa.Column("ativo", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("criado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("atualizado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("ultimo_envio_em", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ultimo_erro", sa.String(length=255), nullable=True),
        )
    if "exame_imagem_drive_clinica" not in tabelas:
        op.create_table(
            "exame_imagem_drive_clinica",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "exame_imagem_id", sa.Integer(),
                sa.ForeignKey("exame_imagem.id", ondelete="CASCADE"), nullable=False,
            ),
            sa.Column("clinica_id", sa.Integer(), sa.ForeignKey("clinica.id", ondelete="CASCADE"), nullable=False),
            sa.Column("pasta_id", sa.String(length=128), nullable=True),
            sa.Column("pdf_id", sa.String(length=128), nullable=True),
            sa.Column("pdf_url", sa.String(length=500), nullable=True),
            sa.Column("ultima_imagem_id", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("imagens_enviadas", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="pendente"),
            sa.Column("erro", sa.String(length=255), nullable=True),
            sa.Column("atualizado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("enviado_em", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("exame_imagem_id", "clinica_id", name="uq_exame_imagem_drive_clinica"),
        )
        op.create_index("ix_exame_imagem_drive_clinica_exame_imagem_id", "exame_imagem_drive_clinica", ["exame_imagem_id"])
        op.create_index("ix_exame_imagem_drive_clinica_clinica_id", "exame_imagem_drive_clinica", ["clinica_id"])


def downgrade():
    tabelas = set(sa.inspect(op.get_bind()).get_table_names())
    if "exame_imagem_drive_clinica" in tabelas:
        op.drop_table("exame_imagem_drive_clinica")
    if "google_drive_conexao_clinica" in tabelas:
        op.drop_table("google_drive_conexao_clinica")

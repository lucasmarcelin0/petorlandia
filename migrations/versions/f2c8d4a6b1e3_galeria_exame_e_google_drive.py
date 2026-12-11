"""Exames de imagem: galeria de imagens e envio ao Google Drive do laudante.

Revision ID: f2c8d4a6b1e3
Revises: e4b7c2d9a1f6
Create Date: 2026-12-11 18:00:00.000000

- ``exame_imagem_arquivo``: imagens do exame guardadas no PetOrlândia.
- ``exame_imagem_drive``: pasta e PDF do exame no Google Drive do laudante.
- ``google_drive_conexao``: Drive conectado pelo laudante (token cifrado).

Só acrescenta tabelas: nada existente é alterado.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "f2c8d4a6b1e3"
down_revision = "e4b7c2d9a1f6"
branch_labels = None
depends_on = None


def upgrade():
    tabelas = set(sa.inspect(op.get_bind()).get_table_names())
    if "exame_imagem_arquivo" not in tabelas:
        op.create_table(
            "exame_imagem_arquivo",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "exame_imagem_id", sa.Integer(),
                sa.ForeignKey("exame_imagem.id", ondelete="CASCADE"), nullable=False,
            ),
            sa.Column("ordem", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("url", sa.String(length=500), nullable=False),
            sa.Column("filename", sa.String(length=255), nullable=True),
            sa.Column("content_type", sa.String(length=120), nullable=True),
            sa.Column("tamanho", sa.Integer(), nullable=True),
            sa.Column("origem", sa.String(length=20), nullable=False, server_default="upload"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_exame_imagem_arquivo_exame_imagem_id", "exame_imagem_arquivo", ["exame_imagem_id"])
    if "exame_imagem_drive" not in tabelas:
        op.create_table(
            "exame_imagem_drive",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "exame_imagem_id", sa.Integer(),
                sa.ForeignKey("exame_imagem.id", ondelete="CASCADE"), nullable=False, unique=True,
            ),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="SET NULL"), nullable=True),
            sa.Column("pasta_id", sa.String(length=128), nullable=True),
            sa.Column("pdf_id", sa.String(length=128), nullable=True),
            sa.Column("imagens_enviadas", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="pendente"),
            sa.Column("erro", sa.String(length=255), nullable=True),
            sa.Column("atualizado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("enviado_em", sa.DateTime(timezone=True), nullable=True),
        )
    if "google_drive_conexao" not in tabelas:
        op.create_table(
            "google_drive_conexao",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id", sa.Integer(),
                sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, unique=True,
            ),
            sa.Column("google_email", sa.String(length=255), nullable=True),
            sa.Column("refresh_token", sa.Text(), nullable=True),
            sa.Column("pasta_raiz_id", sa.String(length=128), nullable=True),
            sa.Column("ativo", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("criado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("atualizado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("ultimo_envio_em", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ultimo_erro", sa.String(length=255), nullable=True),
        )


def downgrade():
    tabelas = set(sa.inspect(op.get_bind()).get_table_names())
    if "google_drive_conexao" in tabelas:
        op.drop_table("google_drive_conexao")
    if "exame_imagem_drive" in tabelas:
        op.drop_table("exame_imagem_drive")
    if "exame_imagem_arquivo" in tabelas:
        op.drop_table("exame_imagem_arquivo")

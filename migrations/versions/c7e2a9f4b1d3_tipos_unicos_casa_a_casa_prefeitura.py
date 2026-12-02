"""Casa a Casa e Prefeitura integrada: uma lista só de tipos de problema.

Revision ID: c7e2a9f4b1d3
Revises: b8a5d2c7e4f1
Create Date: 2026-12-02 16:30:00.000000

- ``limpeza_tipo.criado_por_id`` (opcional): quem criou o tipo pelo Casa a Casa
  continua podendo renomeá-lo ou tirá-lo da lista por lá.
- Os tipos prontos do Casa a Casa (terreno, piscina, escorpião, morcego…) e os
  criados pela equipe entram em ``limpeza_tipo`` com as mesmas chaves; um nome
  que já existe na Prefeitura não é duplicado.
- Comunicações abertas a partir do Casa a Casa que foram como "Outro" por falta
  do tipo passam a ter o tipo certo.

Só acrescenta: nenhuma solicitação, comunicação ou tipo é apagado.
"""
from __future__ import annotations

import re
import unicodedata

from alembic import op
import sqlalchemy as sa


revision = "c7e2a9f4b1d3"
down_revision = "b8a5d2c7e4f1"
branch_labels = None
depends_on = None

TIPOS_CASA_A_CASA = [
    ("TERRENO", "Terreno baldio sem limpeza"),
    ("IMOVEL_ABANDONADO", "Imóvel abandonado"),
    ("PISCINA", "Piscina ou caixa d'água sem cuidado"),
    ("PONTO_ESTRATEGICO", "Pneus, ferro-velho ou sucata"),
    ("AGUA_PARADA", "Água parada em via pública, bueiro ou calha"),
    ("VAZAMENTO", "Vazamento de água ou esgoto"),
    ("ESCORPIAO", "Escorpião"),
    ("CARRAPATO", "Carrapato"),
    ("MORCEGO", "Morcego"),
    ("RATO", "Rato"),
]
INICIAIS = [
    ("lixo", "Lixo acumulado"), ("entulho", "Entulho"), ("moveis", "Móveis e objetos grandes"),
    ("galhos", "Galhos e poda"), ("canteiro", "Canteiro ou praça sem limpeza"), ("outro", "Outro"),
]


def _simples(texto) -> str:
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", texto.lower()).split())


def upgrade():
    bind = op.get_bind()
    inspetor = sa.inspect(bind)
    tabelas = set(inspetor.get_table_names())
    if "limpeza_tipo" not in tabelas:
        return
    colunas = {c["name"] for c in inspetor.get_columns("limpeza_tipo")}
    if "criado_por_id" not in colunas:
        with op.batch_alter_table("limpeza_tipo") as batch:
            batch.add_column(sa.Column("criado_por_id", sa.Integer(), nullable=True))
            batch.create_foreign_key("fk_limpeza_tipo_criado_por_id_user", "user", ["criado_por_id"], ["id"])

    tipo = sa.table("limpeza_tipo", sa.column("id", sa.Integer), sa.column("chave", sa.String),
                    sa.column("rotulo", sa.String), sa.column("ordem", sa.Integer), sa.column("ativo", sa.Boolean),
                    sa.column("criado_por", sa.String), sa.column("criado_por_id", sa.Integer))
    linhas = bind.execute(sa.select(tipo.c.chave, tipo.c.rotulo, tipo.c.ordem)).fetchall()
    if not linhas:
        for i, (chave, rotulo) in enumerate(INICIAIS):
            bind.execute(tipo.insert().values(chave=chave, rotulo=rotulo, ativo=True, criado_por="Sistema",
                                              ordem=999 if chave == "outro" else (i + 1) * 10))
        linhas = bind.execute(sa.select(tipo.c.chave, tipo.c.rotulo, tipo.c.ordem)).fetchall()
    chaves = {l.chave for l in linhas}
    por_nome = {_simples(l.rotulo): l.chave for l in linhas}
    ordem = max([l.ordem or 0 for l in linhas if l.chave != "outro"] or [0])

    def incluir(chave, rotulo, ativo=True, criado_por="Sistema", criado_por_id=None):
        nonlocal ordem
        if not chave or chave in chaves or _simples(rotulo) in por_nome or len(chave) > 30:
            return
        ordem += 10
        bind.execute(tipo.insert().values(chave=chave, rotulo=rotulo[:80], ordem=ordem, ativo=bool(ativo),
                                          criado_por=criado_por, criado_por_id=criado_por_id))
        chaves.add(chave)
        por_nome[_simples(rotulo)] = chave

    for chave, rotulo in TIPOS_CASA_A_CASA:
        incluir(chave, rotulo)
    if "entomologia_solicitacao_categoria" in tabelas:
        for c in bind.execute(sa.text(
                "SELECT chave, nome, ativo, criado_por, criado_por_id FROM entomologia_solicitacao_categoria "
                "ORDER BY id")).fetchall():
            incluir(c.chave, c.nome, c.ativo, c.criado_por or "Casa a Casa", c.criado_por_id)

    # Comunicações do Casa a Casa que foram como "Outro" por falta do tipo.
    if "limpeza_solicitacao" in tabelas and "entomologia_solicitacao" in tabelas:
        colunas_com = {c["name"] for c in inspetor.get_columns("limpeza_solicitacao")}
        if "entomologia_solicitacao_id" in colunas_com:
            nomes_antigos = dict(TIPOS_CASA_A_CASA)
            if "entomologia_solicitacao_categoria" in tabelas:
                nomes_antigos.update({c.chave: c.nome for c in bind.execute(sa.text(
                    "SELECT chave, nome FROM entomologia_solicitacao_categoria")).fetchall()})
            pendentes = bind.execute(sa.text(
                "SELECT l.id, e.categoria FROM limpeza_solicitacao l "
                "JOIN entomologia_solicitacao e ON e.id = l.entomologia_solicitacao_id "
                "WHERE l.categorias = 'outro'")).fetchall()
            for linha in pendentes:
                destino = linha.categoria if linha.categoria in chaves else por_nome.get(
                    _simples(nomes_antigos.get(linha.categoria)))
                if destino and destino != "outro":
                    bind.execute(sa.text("UPDATE limpeza_solicitacao SET categorias = :c WHERE id = :i"),
                                 {"c": destino, "i": linha.id})


def downgrade():
    # Os tipos incluídos ficam (nomeiam comunicações); só a coluna nova sai.
    colunas = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("limpeza_tipo")}
    if "criado_por_id" in colunas:
        with op.batch_alter_table("limpeza_tipo") as batch:
            batch.drop_constraint("fk_limpeza_tipo_criado_por_id_user", type_="foreignkey")
            batch.drop_column("criado_por_id")

"""Papel "Estagiária SFA": quem usa a tela Contatos de hoje sem ver o resto do SFA.

Administradores concedem e retiram na tela de Supervisão. O vínculo é um papel
adicional: ``User.role`` e os demais acessos da conta não mudam.
"""
from __future__ import annotations

from flask import g, has_request_context

ROTULO_PAPEL = "Estagiária SFA"


def eh_estagiaria(user) -> bool:
    if not getattr(user, "is_authenticated", False) or not getattr(user, "id", None):
        return False
    cache = g.setdefault("_sfa_estagiaria", {}) if has_request_context() else {}
    if user.id not in cache:
        from sqlalchemy.exc import SQLAlchemyError
        from extensions import db
        from models.sfa import SfaEstagiariaAcesso
        try:
            cache[user.id] = SfaEstagiariaAcesso.query.filter_by(
                user_id=user.id, revogado_em=None).first() is not None
        except SQLAlchemyError:
            db.session.rollback()
            cache[user.id] = False
    return cache[user.id]


def ativas():
    from models import User
    from models.sfa import SfaEstagiariaAcesso
    vinculos = (SfaEstagiariaAcesso.query.filter_by(revogado_em=None)
                .order_by(SfaEstagiariaAcesso.concedido_em).all())
    contas = {u.id: u for u in User.query.filter(User.id.in_([v.user_id for v in vinculos])).all()} if vinculos else {}
    return [{"vinculo": v, "conta": contas.get(v.user_id)} for v in vinculos]


def buscar_contas(texto, limite=10):
    """Contas cujo nome ou e-mail contém o texto (ignora maiúsculas)."""
    from sqlalchemy import func, or_
    from models import User
    texto = (texto or "").strip()
    if len(texto) < 3:
        return []
    termo = f"%{texto.lower()[:80]}%"
    return (User.query.filter(or_(func.lower(User.name).like(termo), func.lower(User.email).like(termo)))
            .order_by(User.name).limit(limite).all())


def conceder(user, por):
    """Idempotente: devolve (vínculo, criado)."""
    from extensions import db
    from models.sfa import SfaEstagiariaAcesso
    atual = SfaEstagiariaAcesso.query.filter_by(user_id=user.id, revogado_em=None).first()
    if atual:
        return atual, False
    vinculo = SfaEstagiariaAcesso(user_id=user.id, concedido_por=por[:160])
    db.session.add(vinculo)
    if has_request_context():
        g.pop("_sfa_estagiaria", None)
    return vinculo, True


def revogar(user_id, por):
    from models.sfa import SfaEstagiariaAcesso
    from time_utils import utcnow
    vinculos = SfaEstagiariaAcesso.query.filter_by(user_id=user_id, revogado_em=None).all()
    for vinculo in vinculos:
        vinculo.revogado_em, vinculo.revogado_por = utcnow(), por[:160]
    if has_request_context():
        g.pop("_sfa_estagiaria", None)
    return len(vinculos)

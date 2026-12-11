"""Portal de Resultados de exames de imagem (ultrassom, raio-X e afins).

Ponto único para quem emite o laudo (ex.: RS Serviços Veterinários) e para as
clínicas solicitantes acompanharem os resultados.

Acesso sem login: protocolo (id do exame) + código de acesso de 8 caracteres.
O código é derivado do ``SECRET_KEY`` por HMAC, então não precisa de coluna
nova nem de migração; só abre exames já liberados para a clínica ou para o
tutor. Revogar o acesso = retirar a liberação do exame.

Acesso com login: a clínica solicitante vê os exames liberados para ela; o
laudante vê os que emitiu; o dono da clínica laudante vê os emitidos pelos
veterinários da clínica; o tutor vê os liberados para ele.
"""

from __future__ import annotations

import hashlib
import hmac
import re

from flask import current_app, has_request_context, url_for
from sqlalchemy import or_
from sqlalchemy.orm import joinedload

from extensions import db

#: Alfabeto sem 0/O/1/I/L para o código poder ser ditado ou digitado no celular.
ALFABETO_CODIGO = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
TAMANHO_CODIGO = 8
LIMITE_LISTA = 200


def _segredo() -> bytes:
    secret = current_app.config.get('SECRET_KEY') or current_app.secret_key or ''
    if isinstance(secret, bytes):
        return secret
    return str(secret).encode('utf-8')


def codigo_acesso(exame_id: int) -> str:
    """Código estável de 8 caracteres para o protocolo ``exame_id``."""
    mensagem = f'portal-resultados:exame-imagem:{int(exame_id)}'.encode('utf-8')
    digest = hmac.new(_segredo(), mensagem, hashlib.sha256).digest()
    return ''.join(ALFABETO_CODIGO[byte % len(ALFABETO_CODIGO)] for byte in digest[:TAMANHO_CODIGO])


def normalizar_codigo(valor) -> str:
    return re.sub(r'[^A-Z0-9]', '', str(valor or '').upper())


def formatar_codigo(codigo: str) -> str:
    codigo = normalizar_codigo(codigo)
    if len(codigo) == TAMANHO_CODIGO:
        return f'{codigo[:4]}-{codigo[4:]}'
    return codigo


def codigo_confere(exame_id: int, codigo_informado) -> bool:
    informado = normalizar_codigo(codigo_informado)
    if len(informado) != TAMANHO_CODIGO:
        return False
    return hmac.compare_digest(informado, codigo_acesso(exame_id))


def normalizar_protocolo(valor) -> int | None:
    digitos = re.sub(r'\D', '', str(valor or ''))
    if not digitos or len(digitos) > 12:
        return None
    numero = int(digitos)
    return numero or None


def tem_conteudo(exame) -> bool:
    return bool(
        getattr(exame, 'arquivo_pdf_url', None)
        or (getattr(exame, 'descricao', None) or '').strip()
        or (getattr(exame, 'impressao_diagnostica', None) or '').strip()
    )


def exame_publicado(exame) -> bool:
    """Exame liberado (clínica ou tutor) e com laudo em PDF ou texto."""
    if not exame:
        return False
    liberado = bool(getattr(exame, 'liberado_para_clinica', False) or getattr(exame, 'liberado_para_tutor', False))
    return liberado and tem_conteudo(exame)


def url_resultado(exame, *, external: bool = True) -> str | None:
    if not exame or not getattr(exame, 'id', None) or not has_request_context():
        return None
    return url_for(
        'portal_resultado_exame',
        exame_id=exame.id,
        codigo=codigo_acesso(exame.id),
        _external=external,
    )


def url_portal(*, external: bool = True) -> str | None:
    if not has_request_context():
        return None
    return url_for('portal_resultados', _external=external)


def url_envio_pdf(exame, *, external: bool = True) -> str | None:
    if not exame or not getattr(exame, 'id', None) or not has_request_context():
        return None
    return url_for('exames_imagem_anexar_pdf', exame_id=exame.id, _external=external)


def mensagem_compartilhamento(exame) -> str:
    animal = getattr(getattr(exame, 'animal', None), 'name', None) or 'paciente'
    clinica = getattr(getattr(exame, 'clinica_requisitante', None), 'nome', None)
    linhas = [
        f'Resultado de {exame.tipo_exame} do paciente {animal} disponível no Portal de Resultados PetOrlândia.',
    ]
    if clinica:
        linhas[0] = (
            f'{clinica}: resultado de {exame.tipo_exame} do paciente {animal} '
            'disponível no Portal de Resultados PetOrlândia.'
        )
    link = url_resultado(exame)
    if link:
        linhas.append(f'Acesse: {link}')
    linhas.append(f'Protocolo {exame.id} · Código {formatar_codigo(codigo_acesso(exame.id))}')
    return '\n'.join(linhas)


def resumo_portal(exame) -> dict:
    """Bloco com link, protocolo e código para devolver ao laudante (web/MCP)."""
    publicado = exame_publicado(exame)
    payload = {
        'protocolo': exame.id,
        'publicado': publicado,
        'portal_url': url_portal(),
        'url': url_resultado(exame) if publicado else None,
        'codigo_acesso': formatar_codigo(codigo_acesso(exame.id)) if publicado else None,
        'mensagem_whatsapp': mensagem_compartilhamento(exame) if publicado else None,
        'envio_pdf_url': url_envio_pdf(exame),
    }
    if not publicado:
        if not tem_conteudo(exame):
            payload['pendencia'] = 'Inclua o texto do laudo ou anexe o PDF antes de publicar.'
        else:
            payload['pendencia'] = 'Libere o exame para a clínica (ou para o tutor) para publicar no portal.'
    return payload


# ---------------------------------------------------------------------------
# Escopo de quem está logado
# ---------------------------------------------------------------------------

def _papel(user) -> str:
    return (getattr(user, 'role', '') or '').lower()


def clinicas_solicitantes_do_usuario(user) -> set[int]:
    """Clínicas cuja equipe o usuário integra e pelas quais recebe resultados.

    ``User.clinica_id`` sozinho não basta: tutores cadastrados pela clínica
    também o recebem. Vale a mesma regra de equipe do painel de vacinados.
    """
    from app import _integration_user_clinic_id
    from models import Clinica, ClinicStaff
    from services.clinica_vacinados import e_equipe_da_clinica

    if not user or not getattr(user, 'is_authenticated', False):
        return set()
    candidatos: set[int] = set()
    clinic_id = _integration_user_clinic_id(user)
    if clinic_id:
        candidatos.add(clinic_id)
    candidatos.update(
        row[0] for row in Clinica.query.with_entities(Clinica.id).filter(Clinica.owner_id == user.id).all()
    )
    candidatos.update(
        row[0] for row in ClinicStaff.query.with_entities(ClinicStaff.clinic_id).filter(ClinicStaff.user_id == user.id).all()
    )
    if not candidatos:
        return set()
    clinicas = Clinica.query.filter(Clinica.id.in_(sorted(candidatos))).all()
    return {clinica.id for clinica in clinicas if e_equipe_da_clinica(user, clinica)}


def clinicas_laudantes_do_usuario(user) -> set[int]:
    """Clínicas das quais o usuário é dono: vê os laudos emitidos pela equipe."""
    from models import Clinica

    if not user:
        return set()
    owned = Clinica.query.with_entities(Clinica.id).filter(Clinica.owner_id == user.id).all()
    return {row[0] for row in owned}


def _query_base():
    from models import ExameImagem

    return ExameImagem.query.options(
        joinedload(ExameImagem.animal),
        joinedload(ExameImagem.tutor),
        joinedload(ExameImagem.clinica_requisitante),
    )


def _ordenar(query):
    from models import ExameImagem

    return query.order_by(
        ExameImagem.data_exame.desc().nullslast(),
        ExameImagem.created_at.desc(),
        ExameImagem.id.desc(),
    )


def exames_recebidos(user, clinic_ids: set[int] | None = None):
    from models import ExameImagem

    clinic_ids = clinic_ids if clinic_ids is not None else clinicas_solicitantes_do_usuario(user)
    if not clinic_ids:
        return []
    query = _query_base().filter(
        ExameImagem.clinica_requisitante_id.in_(sorted(clinic_ids)),
        ExameImagem.liberado_para_clinica.is_(True),
    )
    return _ordenar(query).limit(LIMITE_LISTA).all()


def _filtro_emitidos(user):
    from models import ExameImagem, Veterinario

    if _papel(user) == 'admin':
        return None
    condicoes = [ExameImagem.profissional_id == user.id]
    laudantes = clinicas_laudantes_do_usuario(user)
    if laudantes:
        vets = (
            db.session.query(Veterinario.user_id)
            .filter(Veterinario.clinica_id.in_(sorted(laudantes)))
        )
        condicoes.append(ExameImagem.profissional_id.in_(vets))
    return or_(*condicoes)


def exames_emitidos(user):
    from helpers import has_veterinarian_profile

    if not user:
        return []
    filtro = _filtro_emitidos(user)
    if filtro is None:
        query = _query_base()
    else:
        if not has_veterinarian_profile(user) and not clinicas_laudantes_do_usuario(user):
            return []
        query = _query_base().filter(filtro)
    return _ordenar(query).limit(LIMITE_LISTA).all()


def exames_do_tutor(user):
    from models import ExameImagem

    if not user:
        return []
    query = _query_base().filter(
        ExameImagem.tutor_id == user.id,
        ExameImagem.liberado_para_tutor.is_(True),
    )
    return _ordenar(query).limit(LIMITE_LISTA).all()


def usuario_pode_ver(user, exame) -> bool:
    """Quem abre o resultado no portal logado.

    Não reaproveita a regra genérica da API para a clínica porque ela aceita
    ``User.clinica_id`` de tutor; aqui a clínica exige vínculo de equipe.
    """
    from helpers import has_veterinarian_profile

    if not user or not exame:
        return False
    if _papel(user) == 'admin':
        return True
    if exame.profissional_id and exame.profissional_id == user.id and has_veterinarian_profile(user):
        return True
    if exame.tutor_id == user.id and exame.liberado_para_tutor:
        return True
    if exame.liberado_para_clinica and exame.clinica_requisitante_id in clinicas_solicitantes_do_usuario(user):
        return True
    laudantes = clinicas_laudantes_do_usuario(user)
    if laudantes and exame.profissional_id:
        from models import Veterinario

        vet = Veterinario.query.filter_by(user_id=exame.profissional_id).first()
        if vet and vet.clinica_id in laudantes:
            return True
    return False


def usuario_gerencia(user, exame) -> bool:
    """Pode anexar PDF e publicar: laudante criador ou admin."""
    if not user or not exame:
        return False
    return _papel(user) == 'admin' or exame.profissional_id == getattr(user, 'id', None)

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


def url_envio_imagens(exame, *, external: bool = True) -> str | None:
    if not exame or not getattr(exame, 'id', None) or not has_request_context():
        return None
    return url_for('exames_imagem_montar_laudo', exame_id=exame.id, _external=external)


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


def whatsapp_url(telefone, mensagem: str) -> str | None:
    """Link ``wa.me`` com a mensagem pronta; sem telefone, o WhatsApp pede o contato."""
    from urllib.parse import quote

    if not mensagem:
        return None
    digitos = re.sub(r'\D', '', str(telefone or ''))
    if digitos and not digitos.startswith('55'):
        digitos = f'55{digitos}'
    if digitos and len(digitos) < 12:
        digitos = ''
    return f'https://wa.me/{digitos}?text={quote(mensagem)}'


def whatsapp_url_clinica(exame, mensagem: str | None = None) -> str | None:
    """Um toque para o laudante avisar a clínica solicitante pelo WhatsApp dela."""
    if not exame:
        return None
    mensagem = mensagem or mensagem_compartilhamento(exame)
    telefone = getattr(getattr(exame, 'clinica_requisitante', None), 'telefone', None)
    return whatsapp_url(telefone, mensagem)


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
        'whatsapp_url': whatsapp_url_clinica(exame) if publicado else None,
        'envio_pdf_url': url_envio_pdf(exame),
        'envio_imagens_url': url_envio_imagens(exame),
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


def normalizar_busca(valor) -> str:
    """Termo da busca por animal ou tutor: espaços colapsados, até 80 caracteres."""
    return ' '.join(str(valor or '').split())[:80]


def _filtrar_busca(query, busca):
    """Restringe a lista ao animal ou ao tutor cujo nome contém o termo.

    Só filtra o que a lista já mostraria: a regra de quem vê o quê continua
    nas consultas de cada lista. Número puro também procura o protocolo.
    """
    from models import Animal, ExameImagem, User

    termo = normalizar_busca(busca)
    if not termo:
        return query
    escapado = termo.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    padrao = f'%{escapado}%'
    animais = db.session.query(Animal.id).filter(Animal.name.ilike(padrao, escape='\\'))
    tutores = db.session.query(User.id).filter(User.name.ilike(padrao, escape='\\'))
    condicoes = [ExameImagem.animal_id.in_(animais), ExameImagem.tutor_id.in_(tutores)]
    protocolo = termo.lstrip('#').strip()
    if protocolo.isdigit() and len(protocolo) <= 12:
        condicoes.append(ExameImagem.id == int(protocolo))
    return query.filter(or_(*condicoes))


def exames_recebidos(user, clinic_ids: set[int] | None = None, busca: str | None = None):
    from models import ExameImagem

    clinic_ids = clinic_ids if clinic_ids is not None else clinicas_solicitantes_do_usuario(user)
    if not clinic_ids:
        return []
    query = _query_base().filter(
        ExameImagem.clinica_requisitante_id.in_(sorted(clinic_ids)),
        ExameImagem.liberado_para_clinica.is_(True),
    )
    return _ordenar(_filtrar_busca(query, busca)).limit(LIMITE_LISTA).all()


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


def exames_emitidos(user, busca: str | None = None):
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
    return _ordenar(_filtrar_busca(query, busca)).limit(LIMITE_LISTA).all()


def exames_do_tutor(user, busca: str | None = None):
    from models import ExameImagem

    if not user:
        return []
    query = _query_base().filter(
        ExameImagem.tutor_id == user.id,
        ExameImagem.liberado_para_tutor.is_(True),
    )
    return _ordenar(_filtrar_busca(query, busca)).limit(LIMITE_LISTA).all()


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


# ---------------------------------------------------------------------------
# Acesso inicial da clínica solicitante
# ---------------------------------------------------------------------------
#
# O laudante envia um link (convite do tipo ``clinic``). Quem o abre ativa a
# conta da clínica e passa a ver no portal os laudos liberados para ela. A
# regra protege o que já existe: nunca troca a senha de uma conta existente
# (quem já tem conta entra com ela ou recupera a senha pelo próprio e-mail)
# e nunca toma a clínica de quem já é responsável ou integra a equipe.

SITUACAO_ATIVA = 'ativa'
SITUACAO_AGUARDANDO = 'aguardando'
SITUACAO_SEM_CONTA = 'sem_conta'


def _emails_validos(*valores) -> set[str]:
    from template_filters import normalize_email
    from models.usuarios import is_placeholder_email

    emails = set()
    for valor in valores:
        email = normalize_email(valor) or ''
        if email and not is_placeholder_email(email):
            emails.add(email)
    return emails


def _telefones_validos(*valores) -> list[str]:
    from document_utils import phone_national_digits

    return [valor for valor in valores if valor and phone_national_digits(valor)]


def contatos_conhecidos_da_clinica(clinica) -> tuple[set[str], list[str]]:
    """E-mails e celulares já registrados para a clínica e seu responsável."""
    dono = getattr(clinica, 'owner', None)
    emails = _emails_validos(getattr(clinica, 'email', None), getattr(dono, 'email', None))
    telefones = _telefones_validos(getattr(clinica, 'telefone', None), getattr(dono, 'phone', None))
    return emails, telefones


def contato_confere(clinica, email=None, telefone=None) -> bool:
    """O e-mail ou o celular informado é um contato conhecido da clínica.

    Sem nenhum contato registrado, o próprio link (segredo de 30 dias enviado
    pelo laudante) é a prova de acesso.
    """
    from document_utils import same_phone

    emails, telefones = contatos_conhecidos_da_clinica(clinica)
    if not emails and not telefones:
        return True
    if emails & _emails_validos(email):
        return True
    return bool(telefone and any(
        same_phone(telefone, conhecido) or _mesmo_celular_sem_nono_digito(telefone, conhecido)
        for conhecido in telefones
    ))


def _mesmo_celular_sem_nono_digito(a, b) -> bool:
    """Celular gravado como o WhatsApp mostra (sem o 9) e digitado com o 9, ou vice-versa."""
    from document_utils import phone_national_digits

    da, db_ = phone_national_digits(a), phone_national_digits(b)
    if not da or not db_ or {len(da), len(db_)} != {10, 11}:
        return False
    longo, curto = (da, db_) if len(da) == 11 else (db_, da)
    return longo[2] == '9' and longo[:2] + longo[3:] == curto


def finais_telefones_da_clinica(clinica) -> list[str]:
    """Últimos 4 dígitos dos telefones conhecidos: ajudam quem ativa o acesso sem expor o número."""
    from document_utils import phone_national_digits

    _, telefones = contatos_conhecidos_da_clinica(clinica)
    finais = []
    for telefone in telefones:
        final = phone_national_digits(telefone)[-4:]
        if final and final not in finais:
            finais.append(final)
    return finais


def membros_da_equipe(clinica) -> list:
    """Contas que já respondem pela clínica: dono, veterinários e equipe."""
    from models import ClinicStaff, User, Veterinario

    if not clinica:
        return []
    ids = set()
    if getattr(clinica, 'owner_id', None):
        ids.add(clinica.owner_id)
    ids.update(
        row[0] for row in Veterinario.query.with_entities(Veterinario.user_id)
        .filter(Veterinario.clinica_id == clinica.id, Veterinario.user_id.isnot(None)).all()
    )
    ids.update(
        row[0] for row in ClinicStaff.query.with_entities(ClinicStaff.user_id)
        .filter(ClinicStaff.clinic_id == clinica.id).all()
    )
    # Mesma regra de ``e_equipe_da_clinica``: ``clinica_id`` só conta com
    # função de equipe (tutores cadastrados pela clínica também o recebem).
    from sqlalchemy import and_, func

    from services.clinica_vacinados import WORKERS_DE_EQUIPE

    ids.update(
        row[0] for row in User.query.with_entities(User.id).filter(
            User.clinica_id == clinica.id,
            or_(
                func.lower(User.worker).in_(sorted(WORKERS_DE_EQUIPE)),
                and_(User.role.isnot(None), func.lower(User.role).notin_(['adotante', ''])),
            ),
        ).all()
    )
    if not ids:
        return []
    return User.query.filter(User.id.in_(sorted(ids))).all()


def situacao_acesso_clinica(clinica) -> str:
    """``ativa`` (alguém da equipe já entrou), ``aguardando`` ou ``sem_conta``."""
    membros = membros_da_equipe(clinica)
    if not membros:
        return SITUACAO_SEM_CONTA
    if any(getattr(membro, 'last_login', None) for membro in membros):
        return SITUACAO_ATIVA
    return SITUACAO_AGUARDANDO


def clinica_so_recebe_laudos(clinica) -> bool:
    """Clínica que usa o PetOrlândia só para receber laudos de imagem.

    Sem veterinário, horário ou agendamento próprios, e com laudo recebido ou
    convite do laudante. Para ela, a configuração de clínica completa
    (horários, agenda) não é o próximo passo: o portal é.
    """
    from app import _ensure_external_onboarding_invite_table
    from models import Appointment, ClinicHours, ExameImagem, ExternalOnboardingInvite, Veterinario

    if not clinica or not getattr(clinica, 'id', None):
        return False
    cid = clinica.id
    for modelo, coluna in (
        (Veterinario, Veterinario.clinica_id),
        (ClinicHours, ClinicHours.clinica_id),
        (Appointment, Appointment.clinica_id),
    ):
        if db.session.query(modelo.query.filter(coluna == cid).exists()).scalar():
            return False
    if db.session.query(ExameImagem.query.filter(ExameImagem.clinica_requisitante_id == cid).exists()).scalar():
        return True
    if not _ensure_external_onboarding_invite_table():
        return False
    return bool(db.session.query(
        ExternalOnboardingInvite.query.filter_by(invite_type='clinic', clinica_id=cid).exists()
    ).scalar())


def usuario_so_recebe_laudos(user) -> bool:
    """Conta de equipe cuja clínica só recebe laudos (e que não é veterinário)."""
    from helpers import has_veterinarian_profile
    from models import Clinica

    if not getattr(user, 'is_authenticated', False) or has_veterinarian_profile(user):
        return False
    if _papel(user) == 'admin':
        return False
    clinica_id = getattr(user, 'clinica_id', None)
    clinica = db.session.get(Clinica, clinica_id) if clinica_id else None
    return clinica_so_recebe_laudos(clinica)


def mascarar_email(email) -> str:
    email = (email or '').strip()
    if '@' not in email:
        return ''
    usuario, dominio = email.split('@', 1)
    visivel = usuario[:2] if len(usuario) > 3 else usuario[:1]
    return f'{visivel}{"*" * max(len(usuario) - len(visivel), 3)}@{dominio}'


def convite_clinica_valido(token):
    """Convite ``clinic`` ainda no prazo, ou ``None``."""
    from datetime import datetime

    from app import BR_TZ, _ensure_external_onboarding_invite_table
    from models import ExternalOnboardingInvite

    token = (token or '').strip()
    if not token or not _ensure_external_onboarding_invite_table():
        return None
    convite = ExternalOnboardingInvite.query.filter_by(token=token).first()
    if not convite or convite.invite_type != 'clinic' or not convite.clinica_id:
        return None
    expira = convite.expires_at
    if expira is not None:
        agora = datetime.now(BR_TZ)
        if expira.tzinfo is None:
            agora = agora.replace(tzinfo=None)
        if expira < agora:
            return None
    return convite


def url_acesso_clinica(convite, *, external: bool = True) -> str | None:
    if not convite or not has_request_context():
        return None
    return url_for('portal_acesso_clinica', token=convite.token, _external=external)


def convite_clinica_vigente(clinica):
    """Convite ``clinic`` mais recente e no prazo para a clínica, se houver."""
    from datetime import datetime

    from app import BR_TZ, _ensure_external_onboarding_invite_table
    from models import ExternalOnboardingInvite

    if not clinica or not _ensure_external_onboarding_invite_table():
        return None
    agora = datetime.now(BR_TZ)
    convites = (
        ExternalOnboardingInvite.query
        .filter_by(invite_type='clinic', clinica_id=clinica.id)
        .order_by(ExternalOnboardingInvite.created_at.desc(), ExternalOnboardingInvite.id.desc())
        .limit(10)
        .all()
    )
    for convite in convites:
        expira = convite.expires_at
        if expira is None:
            return convite
        referencia = agora if expira.tzinfo else agora.replace(tzinfo=None)
        if expira >= referencia:
            return convite
    return None


def clinicas_convidadas_por(user) -> set[int]:
    """Clínicas para as quais o usuário gerou link de acesso ao portal.

    É o vínculo "o laudante atende esta clínica" antes do primeiro laudo:
    a clínica cadastrada com o convite do laudante já aparece para ele.
    """
    from app import _ensure_external_onboarding_invite_table
    from models import ExternalOnboardingInvite

    if not user or not getattr(user, 'id', None) or not _ensure_external_onboarding_invite_table():
        return set()
    rows = (
        db.session.query(ExternalOnboardingInvite.clinica_id)
        .filter(
            ExternalOnboardingInvite.invite_type == 'clinic',
            ExternalOnboardingInvite.created_by_id == user.id,
            ExternalOnboardingInvite.clinica_id.isnot(None),
        )
        .distinct()
        .limit(200)
        .all()
    )
    return {row[0] for row in rows}


def clinicas_atendidas(user) -> list:
    """Clínicas solicitantes dos laudos que o usuário emitiu, com a situação do acesso."""
    from models import Clinica, ExameImagem

    if not user:
        return []
    filtro = _filtro_emitidos(user)
    query = db.session.query(ExameImagem.clinica_requisitante_id).filter(
        ExameImagem.clinica_requisitante_id.isnot(None)
    )
    if filtro is not None:
        from helpers import has_veterinarian_profile

        if not has_veterinarian_profile(user) and not clinicas_laudantes_do_usuario(user):
            return []
        query = query.filter(filtro)
    ids = {row[0] for row in query.distinct().limit(200).all()}
    ids |= clinicas_convidadas_por(user)
    if not ids:
        return []
    clinicas = Clinica.query.filter(Clinica.id.in_(sorted(ids))).order_by(Clinica.nome).all()
    return [
        {'clinica': clinica, 'situacao': situacao_acesso_clinica(clinica)}
        for clinica in clinicas
    ]


def usuario_atende_clinica(user, clinica) -> bool:
    """Laudante que emitiu exame para a clínica (ou admin) pode convidá-la."""
    from models import ExameImagem

    if not user or not clinica:
        return False
    if _papel(user) == 'admin':
        return True
    filtro = _filtro_emitidos(user)
    query = ExameImagem.query.filter(ExameImagem.clinica_requisitante_id == clinica.id)
    if filtro is not None:
        query = query.filter(filtro)
    if db.session.query(query.exists()).scalar():
        return True
    return clinica.id in clinicas_convidadas_por(user)


#: Palavras que quase todo nome de clínica tem e que não distinguem uma da outra.
_PALAVRAS_GENERICAS_CLINICA = {
    'clinica', 'clinicas', 'veterinaria', 'veterinario', 'veterinarias', 'veterinarios',
    'vet', 'vets', 'hospital', 'centro', 'medico', 'medica', 'consultorio', 'popular',
    'de', 'da', 'do', 'das', 'dos', 'e', 'em', 'the', 'ltda', 'me', 'eireli', 'sa',
}
#: Pontuação mínima para reconhecer a clínica por um nome curto ou parecido.
PONTUACAO_MINIMA_CLINICA = 0.6


def _normalizar_nome_clinica(nome) -> str:
    import unicodedata

    texto = unicodedata.normalize('NFKD', str(nome or '')).encode('ascii', 'ignore').decode('ascii')
    return re.sub(r'[^a-z0-9]+', ' ', texto.lower()).strip()


def _palavras_clinica(nome) -> list[str]:
    return [
        palavra
        for palavra in _normalizar_nome_clinica(nome).split()
        if len(palavra) > 1
        and palavra not in _PALAVRAS_GENERICAS_CLINICA
        and not any(char.isdigit() for char in palavra)
    ]


def _palavras_parecidas(a: str, b: str) -> bool:
    from difflib import SequenceMatcher

    if a == b:
        return True
    return min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.8


def _separar_juntas(consulta: set[str], palavras: list[str]) -> set[str]:
    """"petcenter" escrito junto vira "pet" + "center" quando a clínica tem as duas."""
    pares = {palavras[i] + palavras[i + 1]: (palavras[i], palavras[i + 1]) for i in range(len(palavras) - 1)}
    separada = set()
    for palavra in consulta:
        separada.update(pares.get(palavra, (palavra,)))
    return separada


def localizar_clinica_atendida(user, nome, *, incluir_divergentes: bool = True) -> tuple:
    """Acha, entre as clínicas que o laudante atende, a indicada por um nome curto.

    Devolve ``(clinica, [])`` quando uma só se destaca, ``(None, candidatas)``
    quando o nome serve para mais de uma e ``(None, [])`` quando nenhuma
    corresponde. "UBS Pet" acha "UBS Vet - Clínica Veterinária 24h"; "Una"
    sozinho serve para as duas unidades Una e volta como ambíguo. Nomes que
    divergem dos dois lados ("Teste Portal Beta" x "Teste Portal Alfa") nunca
    são escolhidos sozinhos: voltam como candidatas para confirmar na tela de
    cadastro ou, com ``incluir_divergentes=False`` (laudo pelo MCP), nem
    voltam: é outra clínica, que será cadastrada.
    """
    alvo = _normalizar_nome_clinica(nome)
    if not alvo:
        return None, []
    clinicas = [item['clinica'] for item in clinicas_atendidas(user)]
    if not clinicas:
        return None, []
    exatas = [clinica for clinica in clinicas if _normalizar_nome_clinica(clinica.nome) == alvo]
    if len(exatas) == 1:
        return exatas[0], []
    if len(exatas) > 1:
        return None, exatas

    consulta_original = set(_palavras_clinica(nome))
    if not consulta_original:
        return None, []
    palavras_por_clinica = {
        clinica.id: list(dict.fromkeys(_palavras_clinica(clinica.nome))) for clinica in clinicas
    }
    frequencia: dict[str, int] = {}
    for palavras in palavras_por_clinica.values():
        for palavra in palavras:
            frequencia[palavra] = frequencia.get(palavra, 0) + 1

    def peso(palavra: str) -> float:
        # Palavra que aparece em várias clínicas ("pet", "una") pesa menos.
        return 1.0 / frequencia.get(palavra, 1)

    pontuadas = []
    divergentes = []
    for clinica in clinicas:
        palavras = palavras_por_clinica[clinica.id]
        if not palavras:
            continue
        consulta = _separar_juntas(consulta_original, palavras)
        cobertas_consulta = sum(
            peso(p) for p in consulta if any(_palavras_parecidas(p, q) for q in palavras)
        )
        cobertas_clinica = sum(
            peso(q) for q in palavras if any(_palavras_parecidas(q, p) for p in consulta)
        )
        if not cobertas_consulta:
            continue
        pontos = max(
            cobertas_consulta / sum(peso(p) for p in consulta),
            cobertas_clinica / sum(peso(q) for q in palavras),
        )
        if pontos >= PONTUACAO_MINIMA_CLINICA:
            # "Teste Portal Beta" x "Teste Portal Alfa": cada nome tem uma
            # palavra própria que o outro não tem. Nome curto ("UBS Pet") ou
            # com um complemento ("Solaris (barreiro)") continua valendo; já
            # nomes que divergem dos dois lados nunca são escolhidos sozinhos:
            # o laudo iria para a clínica errada. Viram opção para confirmar.
            sobra_consulta = any(not any(_palavras_parecidas(p, q) for q in palavras) for p in consulta)
            sobra_clinica = any(not any(_palavras_parecidas(q, p) for p in consulta) for q in palavras)
            if sobra_consulta and sobra_clinica:
                divergentes.append((pontos, clinica))
            else:
                pontuadas.append((pontos, clinica))
    if not pontuadas:
        if not divergentes or not incluir_divergentes:
            return None, []
        divergentes.sort(key=lambda item: (-item[0], item[1].nome or ''))
        return None, [clinica for _pontos, clinica in divergentes]
    pontuadas.sort(key=lambda item: (-item[0], item[1].nome or ''))
    melhor_pontos, melhor = pontuadas[0]
    empatadas = [clinica for pontos, clinica in pontuadas if melhor_pontos - pontos < 0.2]
    if len(empatadas) == 1:
        return melhor, []
    return None, empatadas


def mensagem_convite_clinica(clinica, url: str, laudante_nome: str | None = None) -> str:
    """Convite que o laudante envia à clínica (WhatsApp ou e-mail).

    Usa "a clínica <nome>" para não errar a concordância com nomes como
    "Hospital Veterinário ..." ("da Hospital").
    """
    from template_filters import clinica_com_artigo

    destino = clinica_com_artigo(getattr(clinica, 'nome', None), 'para')
    apresentacao = f'Olá! Aqui é {laudante_nome}. ' if laudante_nome else 'Olá! '
    emissor = 'que eu emitir' if laudante_nome else 'emitidos'
    return (
        f'{apresentacao}Os laudos de ultrassom e raio-X {emissor} {destino} '
        'agora ficam no Portal de Resultados do PetOrlândia, reunidos por paciente, '
        'com o PDF pronto para imprimir ou enviar ao tutor.\n\n'
        f'Ative o acesso da clínica (gratuito, leva 1 minuto) pelo link: {url}'
    )


def email_mascarado_da_clinica(clinica) -> str:
    """E-mail conhecido da clínica, mascarado, para orientar quem ativa o acesso."""
    emails, _ = contatos_conhecidos_da_clinica(clinica)
    if not emails:
        return ''
    preferido = _emails_validos(getattr(clinica, 'email', None))
    return mascarar_email(sorted(preferido or emails)[0])


def email_valido_da_clinica(clinica) -> str | None:
    emails = _emails_validos(getattr(clinica, 'email', None))
    return sorted(emails)[0] if emails else None


def enviar_convite_por_email(clinica, url: str, laudante=None) -> bool:
    """Manda o link de acesso ao e-mail cadastrado da clínica.

    Devolve ``False`` sem e-mail válido ou se o envio falhar (SMTP fora do ar).
    """
    from html import escape

    from flask_mail import Message

    from extensions import mail

    destinatario = email_valido_da_clinica(clinica)
    if not destinatario or not url:
        return False
    laudante_nome = getattr(laudante, 'name', None)
    texto = mensagem_convite_clinica(clinica, url, laudante_nome)
    from template_filters import clinica_com_artigo

    convidada = escape(clinica_com_artigo(getattr(clinica, 'nome', None)))
    quem = escape(laudante_nome) if laudante_nome else 'O laudante'
    html = f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="UTF-8"><title>Acesso aos laudos</title></head>
<body style="font-family: Arial, sans-serif; color:#1f2937; padding:20px; max-width:560px;">
  <h2 style="margin:0 0 12px;">🐾 PetOrlândia — Portal de Resultados</h2>
  <p>Olá, equipe!</p>
  <p>{quem} convidou <strong>{convidada}</strong> para receber os laudos de ultrassom
  e raio-X pelo PetOrlândia: todos reunidos por paciente, com o PDF pronto para imprimir
  ou enviar ao tutor.</p>
  <p>Ativar o acesso é gratuito e leva 1 minuto:</p>
  <p><a href="{escape(url)}" style="background:#198754;color:#fff;padding:12px 22px;text-decoration:none;border-radius:6px;display:inline-block;">Ativar o acesso da clínica</a></p>
  <p style="font-size:13px;color:#6b7280;">Se o botão não abrir, copie este endereço no navegador:<br>{escape(url)}</p>
  <hr><small style="color:#6b7280;">O link vale por 30 dias. Se não reconhece este convite, ignore este e-mail.</small>
</body></html>"""
    try:
        mail.send(Message(
            subject=f'Acesso aos laudos de {getattr(clinica, "nome", None) or "sua clínica"} — PetOrlândia',
            sender=current_app.config.get('MAIL_DEFAULT_SENDER'),
            recipients=[destinatario],
            body=texto,
            html=html,
        ))
    except Exception as exc:  # noqa: BLE001 - SMTP ausente não pode derrubar a página
        current_app.logger.warning('Falha ao enviar convite da clínica %s por e-mail: %s', getattr(clinica, 'id', None), exc)
        return False
    return True


# ---------------------------------------------------------------------------
# Liberação para as clínicas atendidas e histórico
# ---------------------------------------------------------------------------

def clinicas_destino(user) -> list:
    """Clínicas para as quais o laudante pode liberar: as que já atende e a própria."""
    from app import _integration_user_clinic_id
    from models import Clinica

    if not user:
        return []
    clinicas = {item['clinica'].id: item['clinica'] for item in clinicas_atendidas(user)}
    propria_id = _integration_user_clinic_id(user)
    if propria_id and propria_id not in clinicas:
        propria = db.session.get(Clinica, propria_id)
        if propria:
            clinicas[propria.id] = propria
    return sorted(clinicas.values(), key=lambda clinica: (clinica.nome or '').lower())


def pode_liberar_para(user, clinica) -> bool:
    from app import _integration_user_clinic_id

    if not user or not clinica:
        return False
    if _papel(user) == 'admin':
        return True
    return clinica.id == _integration_user_clinic_id(user) or usuario_atende_clinica(user, clinica)


def _query_historico_pendente(user, clinica):
    from models import ExameImagem

    query = ExameImagem.query.filter(
        ExameImagem.clinica_requisitante_id == clinica.id,
        or_(ExameImagem.liberado_para_clinica.is_(False), ExameImagem.liberado_para_clinica.is_(None)),
        or_(
            ExameImagem.arquivo_pdf_url.isnot(None),
            ExameImagem.descricao.isnot(None),
            ExameImagem.impressao_diagnostica.isnot(None),
        ),
    )
    if _papel(user) != 'admin':
        # Liberar cabe ao laudante que emitiu (mesma regra da liberação individual).
        query = query.filter(ExameImagem.profissional_id == user.id)
    return query


def historico_da_clinica(user, clinica) -> dict:
    """Quantos laudos do usuário a clínica já vê e quantos ainda aguardam liberação."""
    from models import ExameImagem

    if not user or not clinica:
        return {'liberados': 0, 'pendentes': 0}
    liberados = ExameImagem.query.filter(
        ExameImagem.clinica_requisitante_id == clinica.id,
        ExameImagem.liberado_para_clinica.is_(True),
    )
    if _papel(user) != 'admin':
        liberados = liberados.filter(ExameImagem.profissional_id == user.id)
    pendentes = [exame for exame in _query_historico_pendente(user, clinica).all() if tem_conteudo(exame)]
    return {'liberados': liberados.count(), 'pendentes': len(pendentes)}


def liberar_historico(user, clinica) -> int:
    """Libera para a clínica os laudos já emitidos para ela que ainda não foram liberados."""
    from datetime import datetime

    from app import BR_TZ

    agora = datetime.now(BR_TZ)
    total = 0
    for exame in _query_historico_pendente(user, clinica).all():
        if not tem_conteudo(exame):
            continue
        exame.liberado_para_clinica = True
        exame.data_liberacao_clinica = agora
        if not exame.liberado_para_tutor:
            exame.status = 'liberado_para_clinica'
        exame.usuario_que_liberou_id = user.id
        db.session.add(exame)
        total += 1
    return total


# ---------------------------------------------------------------------------
# Pacientes examinados (visão da clínica solicitante)
# ---------------------------------------------------------------------------

def pacientes_examinados(exames) -> list[dict]:
    """Animais e tutores dos laudos liberados, um item por paciente, do mais recente.

    Recebe a lista já filtrada (``exames_recebidos``): só aparece quem tem
    laudo liberado para a clínica.
    """
    pacientes: dict = {}
    for exame in exames or []:
        animal = getattr(exame, 'animal', None)
        tutor = getattr(exame, 'tutor', None)
        if animal is not None:
            chave = ('animal', animal.id)
        elif tutor is not None:
            chave = ('tutor', tutor.id)
        else:
            continue
        item = pacientes.get(chave)
        if item is None:
            # ``exames`` vem do mais recente para o mais antigo.
            item = pacientes[chave] = {
                'animal': animal,
                'tutor': tutor,
                'exames': [],
                'ultimo_exame': exame,
            }
        item['exames'].append(exame)
        if item['tutor'] is None and tutor is not None:
            item['tutor'] = tutor
    return list(pacientes.values())

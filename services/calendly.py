"""Integração da agenda do Calendly com a agenda do PetOrlândia.

Fluxo:
1. O veterinário cola um token pessoal do Calendly na página da integração.
   O PetOrlândia usa o token só para descobrir a conta e criar um webhook
   (``invitee.created`` e ``invitee.canceled``) e não o guarda.
2. A cada agendamento, o Calendly avisa o webhook, que confere a assinatura
   (HMAC com a ``signing_key`` gerada aqui) e cria o agendamento na agenda do
   veterinário, cadastrando tutor e pet quando ainda não existem.
3. Cancelamento cancela o agendamento; remarcação move o mesmo agendamento.

Nada aqui apaga agendamentos: cancelar muda só o status.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone

import requests
from sqlalchemy import func

from extensions import db
from models import Appointment, CalendlyAgendamento, CalendlyIntegracao, Notification, User
from time_utils import BR_TZ, utcnow

API_BASE = 'https://api.calendly.com'
EVENTOS = ('invitee.created', 'invitee.canceled')
TOLERANCIA_ASSINATURA_S = 180
PET_A_CONFIRMAR = 'Pet (a confirmar)'


class CalendlyErro(ValueError):
    """Erro com mensagem pronta para o veterinário."""


# ---------------------------------------------------------------------------
# API do Calendly (só durante conectar/desconectar)
# ---------------------------------------------------------------------------

class CalendlyLimite(CalendlyErro):
    """O Calendly limitou as consultas (HTTP 429)."""


ESPERA_MAX_LIMITE_S = 65
_dormir = time.sleep  # trocado nos testes


def _espera_do_limite(resposta) -> float:
    for cabecalho in ('Retry-After', 'X-RateLimit-Reset'):
        valor = (resposta.headers or {}).get(cabecalho)
        try:
            segundos = float(valor)
        except (TypeError, ValueError):
            continue
        if segundos >= 0:
            return max(1.0, min(segundos, 3600.0))
    return 15.0


def _api(metodo: str, url: str, token: str, json: dict | None = None, params: dict | None = None,
         *, paciencia: float = 0) -> dict:
    """Chama a API. ``paciencia``: segundos que pode esperar quando o Calendly
    limita as consultas (só em segundo plano; na página a resposta é imediata)."""
    if not url.startswith(API_BASE + '/'):
        raise CalendlyErro('Endereço do Calendly inválido.')
    while True:
        try:
            resposta = requests.request(
                metodo,
                url,
                json=json,
                params=params,
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                timeout=15,
            )
        except requests.RequestException as exc:
            raise CalendlyErro('Não consegui falar com o Calendly agora. Tente de novo em instantes.') from exc
        if resposta.status_code != 429:
            break
        espera = _espera_do_limite(resposta)
        if espera > min(paciencia, ESPERA_MAX_LIMITE_S):
            raise CalendlyLimite(
                'O Calendly limitou as consultas por alguns minutos (muitas seguidas). '
                'Aguarde um pouco e tente de novo: o que já entrou na agenda não se repete.'
            )
        paciencia -= espera
        _dormir(espera)
    if resposta.status_code == 401:
        raise CalendlyErro('O Calendly não aceitou o token. Gere um token pessoal novo e cole aqui.')
    if resposta.status_code == 403:
        raise CalendlyErro(
            'O Calendly recusou criar o aviso automático (webhook) para esta conta. '
            'Confira se o plano do Calendly permite webhooks.'
        )
    if resposta.status_code >= 400:
        try:
            corpo = resposta.json()
        except ValueError:
            corpo = {}
        detalhe = corpo.get('message') or corpo.get('title') or f'HTTP {resposta.status_code}'
        raise CalendlyErro(f'O Calendly respondeu: {detalhe}')
    if resposta.status_code == 204 or not resposta.content:
        return {}
    try:
        return resposta.json()
    except ValueError as exc:
        raise CalendlyErro('Resposta inesperada do Calendly.') from exc


def integracao_ativa(veterinario_id: int) -> CalendlyIntegracao | None:
    return (
        CalendlyIntegracao.query
        .filter_by(veterinario_id=veterinario_id, ativo=True)
        .order_by(CalendlyIntegracao.id.desc())
        .first()
    )


def _desativar(integracao: CalendlyIntegracao) -> None:
    integracao.ativo = False
    integracao.desativado_em = utcnow()


def conectar(user: User, veterinario, token_pessoal: str, montar_url_webhook) -> CalendlyIntegracao:
    """Cria o webhook no Calendly e a conexão local. O token não é guardado."""
    token_pessoal = (token_pessoal or '').strip()
    if len(token_pessoal) < 20:
        raise CalendlyErro('Cole o token pessoal do Calendly (Integrações → API e Webhooks).')
    clinica = getattr(veterinario, 'clinica', None)
    if clinica is None:
        raise CalendlyErro('Vincule seu perfil veterinário a uma clínica antes de conectar o Calendly.')

    conta = (_api('GET', f'{API_BASE}/users/me', token_pessoal).get('resource') or {})
    usuario_uri = conta.get('uri')
    organizacao_uri = conta.get('current_organization')
    if not usuario_uri or not organizacao_uri:
        raise CalendlyErro('Não consegui identificar sua conta no Calendly.')

    integracao = CalendlyIntegracao(
        veterinario_id=veterinario.id,
        user_id=user.id,
        clinica_id=clinica.id,
        webhook_token=secrets.token_urlsafe(32),
        signing_key=secrets.token_urlsafe(48),
        calendly_user_uri=usuario_uri,
        calendly_nome=(conta.get('name') or '')[:160] or None,
        ativo=True,
    )
    db.session.add(integracao)
    db.session.flush()

    criado = _api('POST', f'{API_BASE}/webhook_subscriptions', token_pessoal, json={
        'url': montar_url_webhook(integracao.webhook_token),
        'events': list(EVENTOS),
        'organization': organizacao_uri,
        'user': usuario_uri,
        'scope': 'user',
        'signing_key': integracao.signing_key,
    })
    integracao.webhook_uri = ((criado.get('resource') or {}).get('uri') or '')[:255] or None

    # Uma conexão ativa por veterinário: a anterior para de receber avisos.
    anteriores = CalendlyIntegracao.query.filter(
        CalendlyIntegracao.veterinario_id == veterinario.id,
        CalendlyIntegracao.ativo.is_(True),
        CalendlyIntegracao.id != integracao.id,
    ).all()
    for anterior in anteriores:
        if anterior.webhook_uri:
            try:
                _api('DELETE', anterior.webhook_uri, token_pessoal)
            except CalendlyErro:
                pass
        _desativar(anterior)
    db.session.commit()
    return integracao


def desconectar(integracao: CalendlyIntegracao, token_pessoal: str | None = None) -> bool:
    """Desliga a conexão. Com o token, também apaga o webhook no Calendly."""
    removido_no_calendly = False
    token_pessoal = (token_pessoal or '').strip()
    if token_pessoal and integracao.webhook_uri:
        _api('DELETE', integracao.webhook_uri, token_pessoal)
        removido_no_calendly = True
    _desativar(integracao)
    db.session.commit()
    return removido_no_calendly


MAX_IMPORTACAO = 300
DIAS_IMPORTACAO = 180


def _pagina_seguinte(resposta: dict) -> str | None:
    proxima = ((resposta.get('pagination') or {}).get('next_page') or '').strip()
    return proxima if proxima.startswith(API_BASE + '/') else None


PACIENCIA_IMPORTACAO_S = 15 * 60


def importar_marcados(integracao: CalendlyIntegracao, token_pessoal: str, *, agora: datetime | None = None,
                      paciencia: float = 0) -> dict:
    """Lança na agenda os horários futuros que já estavam marcados no Calendly.

    O webhook só avisa agendamentos novos. Aqui o token (usado e descartado)
    lista os eventos ativos dos próximos meses e cada convidado passa pelo
    mesmo caminho do webhook: quem já entrou na agenda não é duplicado, e o
    evento que já tem agendamento nem é consultado de novo. Se o Calendly
    limitar as consultas, para e devolve o que já entrou (``interrompido``).
    """
    token_pessoal = (token_pessoal or '').strip()
    if len(token_pessoal) < 20:
        raise CalendlyErro('Cole o token pessoal do Calendly para importar os horários já marcados.')
    prazo = time.monotonic() + max(paciencia, 0)

    def _restante():
        return max(prazo - time.monotonic(), 0)

    conta = (_api('GET', f'{API_BASE}/users/me', token_pessoal, paciencia=_restante()).get('resource') or {})
    if not conta.get('uri') or (integracao.calendly_user_uri and conta['uri'] != integracao.calendly_user_uri):
        raise CalendlyErro('Este token é de outra conta do Calendly. Use o token da conta conectada.')

    agora = (agora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    ate = agora + timedelta(days=DIAS_IMPORTACAO)
    url = f'{API_BASE}/scheduled_events'
    params = {
        'user': conta['uri'],
        'status': 'active',
        'min_start_time': agora.strftime('%Y-%m-%dT%H:%M:%S.000000Z'),
        'max_start_time': ate.strftime('%Y-%m-%dT%H:%M:%S.000000Z'),
        'sort': 'start_time:asc',
        'count': 100,
    }
    eventos = []
    while url and len(eventos) < MAX_IMPORTACAO:
        resposta = _api('GET', url, token_pessoal, params=params, paciencia=_restante())
        eventos.extend(resposta.get('collection') or [])
        url, params = _pagina_seguinte(resposta), None

    ja_importados = dict(
        db.session.query(CalendlyAgendamento.evento_uri, func.count(CalendlyAgendamento.id))
        .filter(
            CalendlyAgendamento.integracao_id == integracao.id,
            CalendlyAgendamento.evento_uri.isnot(None),
            CalendlyAgendamento.status.in_(('ativo', 'remarcando')),
        )
        .group_by(CalendlyAgendamento.evento_uri)
        .all()
    )
    resultado = {'eventos': 0, 'importados': 0, 'ja_existiam': 0, 'falhas': 0, 'interrompido': False}
    for evento in eventos[:MAX_IMPORTACAO]:
        evento_uri = (evento.get('uri') or '').strip()
        if not evento_uri.startswith(API_BASE + '/scheduled_events/'):
            continue
        resultado['eventos'] += 1
        if evento_uri in ja_importados:
            # Já está na agenda: nem consulta o Calendly de novo (poupa o limite).
            resultado['ja_existiam'] += ja_importados[evento_uri]
            continue
        url, params = f'{evento_uri}/invitees', {'status': 'active', 'count': 100}
        while url:
            try:
                resposta = _api('GET', url, token_pessoal, params=params, paciencia=_restante())
            except CalendlyLimite:
                resultado['interrompido'] = True
                return resultado
            for convidado in resposta.get('collection') or []:
                corpo = {'event': 'invitee.created', 'payload': dict(convidado, scheduled_event=evento)}
                try:
                    acao = processar_evento(integracao, corpo, avisar=False).get('acao')
                except Exception:  # noqa: BLE001 - um convidado com problema não para a importação
                    db.session.rollback()
                    resultado['falhas'] += 1
                    continue
                if acao in ('criado', 'remarcado'):
                    resultado['importados'] += 1
                elif acao == 'ja_registrado':
                    resultado['ja_existiam'] += 1
            url, params = _pagina_seguinte(resposta), None
    return resultado


def resumo_importacao(resultado: dict) -> str:
    importados = resultado.get('importados', 0)
    partes = [f'{importados} horário(s) já marcado(s) entraram na agenda'] if importados else [
        'Nenhum horário futuro novo para importar'
    ]
    if resultado.get('ja_existiam'):
        partes.append(f"{resultado['ja_existiam']} já estavam na agenda")
    if resultado.get('falhas'):
        partes.append(f"{resultado['falhas']} não puderam ser lançados")
    texto = '; '.join(partes) + '.'
    if resultado.get('interrompido'):
        texto += (' O Calendly limitou as consultas antes do fim: toque em "Importar horários" de novo '
                  'daqui a alguns minutos para trazer o restante (nada se repete).')
    return texto


_IMPORTANDO: set[int] = set()
_TRAVA_IMPORTACAO = threading.Lock()


def _executar_importacao(app, integracao_id: int, token_pessoal: str) -> None:
    with app.app_context():
        try:
            integracao = db.session.get(CalendlyIntegracao, integracao_id)
            if integracao is None or not integracao.ativo:
                return
            try:
                resultado = importar_marcados(integracao, token_pessoal, paciencia=PACIENCIA_IMPORTACAO_S)
                mensagem = 'Calendly: ' + resumo_importacao(resultado)
            except CalendlyErro as exc:
                db.session.rollback()
                mensagem = f'Calendly: a importação dos horários já marcados parou. {exc}'
            _avisar(integracao, mensagem)
            db.session.commit()
        except Exception:  # noqa: BLE001
            db.session.rollback()
            app.logger.exception('Importação do Calendly falhou (integração %s)', integracao_id)
        finally:
            with _TRAVA_IMPORTACAO:
                _IMPORTANDO.discard(integracao_id)
            db.session.remove()


def agendar_importacao(integracao: CalendlyIntegracao, token_pessoal: str) -> dict | None:
    """Importa em segundo plano (a página responde na hora e o aviso chega
    por notificação). Devolve ``None`` se já há importação em andamento."""
    from flask import current_app

    token_pessoal = (token_pessoal or '').strip()
    if len(token_pessoal) < 20:
        raise CalendlyErro('Cole o token pessoal do Calendly para importar os horários já marcados.')
    with _TRAVA_IMPORTACAO:
        if integracao.id in _IMPORTANDO:
            return None
        _IMPORTANDO.add(integracao.id)
    app = current_app._get_current_object()
    if app.config.get('TESTING') or app.config.get('CALENDLY_IMPORT_INLINE'):
        try:
            resultado = importar_marcados(integracao, token_pessoal)
            if resultado.get('importados'):
                _avisar(integracao, 'Calendly: ' + resumo_importacao(resultado))
                db.session.commit()
            return resultado
        finally:
            with _TRAVA_IMPORTACAO:
                _IMPORTANDO.discard(integracao.id)
    threading.Thread(
        target=_executar_importacao, args=(app, integracao.id, token_pessoal),
        name=f'calendly-importacao-{integracao.id}', daemon=True,
    ).start()
    return {'em_andamento': True}


# ---------------------------------------------------------------------------
# Webhook
# ---------------------------------------------------------------------------

def assinatura_valida(signing_key: str, cabecalho: str | None, corpo: bytes, agora: float | None = None) -> bool:
    """Confere ``Calendly-Webhook-Signature: t=<unix>,v1=<hmac hex>``."""
    partes = {}
    for item in (cabecalho or '').split(','):
        chave, _, valor = item.strip().partition('=')
        if chave and valor:
            partes[chave] = valor
    momento, assinatura = partes.get('t'), partes.get('v1')
    if not momento or not assinatura or not momento.isdigit():
        return False
    agora = time.time() if agora is None else agora
    if abs(agora - int(momento)) > TOLERANCIA_ASSINATURA_S:
        return False
    esperada = hmac.new(
        signing_key.encode('utf-8'),
        momento.encode('utf-8') + b'.' + corpo,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(esperada, assinatura)


def _simples(texto) -> str:
    texto = unicodedata.normalize('NFKD', str(texto or '')).encode('ascii', 'ignore').decode().lower()
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', texto).split())


def _resposta(perguntas: list, condicao) -> str:
    for item in perguntas or []:
        pergunta = _simples(item.get('question'))
        resposta = str(item.get('answer') or '').strip()
        if resposta and condicao(pergunta):
            return resposta
    return ''


def _palavras(pergunta: str, *chaves) -> bool:
    """Alguma das palavras aparece inteira na pergunta (já simplificada)."""
    palavras = set(pergunta.split())
    return any(chave in palavras for chave in chaves)


def dados_do_convidado(payload: dict) -> dict:
    """Tutor, pet e horário a partir do aviso do Calendly."""
    perguntas = payload.get('questions_and_answers') or []
    evento = payload.get('scheduled_event') or {}

    nome_pet = _resposta(perguntas, lambda q: 'nome' in q and _palavras(q, 'pet', 'animal', 'paciente', 'cao', 'gato'))
    if not nome_pet:
        nome_pet = _resposta(
            perguntas,
            lambda q: _palavras(q, 'pet', 'animal', 'paciente')
            and not _palavras(q, 'especie', 'raca', 'idade', 'sexo', 'peso', 'tutor', 'motivo', 'queixa'),
        )
    especie = _resposta(perguntas, lambda q: 'especie' in q or 'cao ou gato' in q)
    raca = _resposta(perguntas, lambda q: 'raca' in q)
    telefone = (payload.get('text_reminder_number') or '').strip() or _resposta(
        perguntas, lambda q: _palavras(q, 'telefone', 'whatsapp', 'celular', 'fone'),
    )
    motivo = _resposta(perguntas, lambda q: _palavras(q, 'motivo', 'queixa', 'sintoma', 'observacao', 'observacoes'))

    inicio = evento.get('start_time') or ''
    try:
        horario = datetime.fromisoformat(inicio.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ValueError('Aviso do Calendly sem horário válido.') from exc
    if horario.tzinfo is None:
        horario = horario.replace(tzinfo=timezone.utc)

    return {
        'tutor': {
            'nome': (payload.get('name') or '').strip()
            or ' '.join(filter(None, [payload.get('first_name'), payload.get('last_name')])).strip(),
            'email': (payload.get('email') or '').strip().lower(),
            'telefone': telefone[:30],
        },
        'pet': {'nome': nome_pet[:100], 'especie': especie, 'raca': raca},
        'horario': horario.astimezone(timezone.utc),
        'evento_nome': (evento.get('name') or '').strip(),
        'evento_uri': (evento.get('uri') or payload.get('event') or '')[:255],
        'motivo': motivo,
        'perguntas': perguntas,
    }


def tipo_do_evento(nome_evento: str) -> str:
    nome = _simples(nome_evento)
    if 'retorno' in nome:
        return 'retorno'
    if 'vacin' in nome:
        return 'vacina'
    if any(chave in nome for chave in ('ultrass', 'ultra som', 'raio', 'radiograf', 'exame', 'ecocardio', 'eletrocardio')):
        return 'exame'
    return 'consulta'


def _observacoes(dados: dict, pet_informado: bool) -> str:
    linhas = [f"Agendado pelo Calendly: {dados['evento_nome'] or 'evento'}."]
    if not pet_informado:
        linhas.append('Nome do pet não informado no formulário do Calendly.')
    for item in dados['perguntas']:
        pergunta = str(item.get('question') or '').strip()
        resposta = str(item.get('answer') or '').strip()
        if pergunta and resposta:
            linhas.append(f'{pergunta}: {resposta}')
    return '\n'.join(linhas)[:2000]


def _tutor(integracao: CalendlyIntegracao, clinica, dados_tutor: dict) -> User:
    from app import _integration_find_or_create_tutor_for_clinic

    email = dados_tutor.get('email')
    if email:
        # A pessoa já tem conta com este e-mail (em qualquer clínica): é ela.
        existente = User.query.filter(func.lower(User.email) == email).first()
        if existente:
            return existente
    tutor, _criado, _provisorio = _integration_find_or_create_tutor_for_clinic(integracao.user, clinica, dados_tutor)
    return tutor


def _avisar(integracao: CalendlyIntegracao, mensagem: str) -> None:
    db.session.add(Notification(user_id=integracao.user_id, message=mensagem[:500], channel='app', kind='appointment'))


def _quando(horario: datetime) -> str:
    return horario.astimezone(BR_TZ).strftime('%d/%m às %H:%M')


def processar_evento(integracao: CalendlyIntegracao, corpo: dict, *, avisar: bool = True) -> dict:
    """Aplica um aviso do Calendly na agenda. Idempotente por convidado."""
    evento = corpo.get('event')
    payload = corpo.get('payload') or {}
    invitee_uri = (payload.get('uri') or '')[:255]
    if evento not in EVENTOS or not invitee_uri:
        return {'acao': 'ignorado'}
    integracao.ultimo_evento_em = utcnow()
    registro = CalendlyAgendamento.query.filter_by(invitee_uri=invitee_uri).first()

    if evento == 'invitee.canceled':
        if registro is None or registro.integracao_id != integracao.id:
            db.session.commit()
            return {'acao': 'ignorado'}
        if payload.get('rescheduled'):
            # O aviso do novo horário move este mesmo agendamento.
            registro.status = 'remarcando'
            db.session.commit()
            return {'acao': 'remarcando', 'appointment_id': registro.appointment_id}
        registro.status = 'cancelado'
        appointment = registro.appointment
        if appointment is not None and appointment.status not in ('completed', 'in_progress', 'canceled'):
            appointment.status = 'canceled'
            motivo = ((payload.get('cancellation') or {}).get('reason') or '').strip()
            nota = 'Cancelado pelo Calendly' + (f': {motivo}' if motivo else '.')
            appointment.notes = '\n'.join(filter(None, [appointment.notes, nota]))[:4000]
            _avisar(integracao, f'Calendly: {appointment.tutor.name if appointment.tutor else "tutor"} cancelou '
                                f'o horário de {_quando(appointment.scheduled_at)}.')
        db.session.commit()
        return {'acao': 'cancelado', 'appointment_id': registro.appointment_id}

    # invitee.created
    if registro is not None:
        return {'acao': 'ja_registrado', 'appointment_id': registro.appointment_id}
    dados = dados_do_convidado(payload)
    tipo = tipo_do_evento(dados['evento_nome'])

    anterior = None
    antigo_uri = payload.get('old_invitee')
    if antigo_uri:
        anterior = CalendlyAgendamento.query.filter_by(invitee_uri=str(antigo_uri)[:255], integracao_id=integracao.id).first()
    if anterior is not None and anterior.appointment is not None:
        appointment = anterior.appointment
        de = appointment.scheduled_at
        appointment.scheduled_at = dados['horario']
        if appointment.status == 'canceled':
            appointment.status = 'accepted'
        appointment.notes = '\n'.join(filter(None, [
            appointment.notes, f'Remarcado pelo Calendly para {_quando(dados["horario"])}.',
        ]))[:4000]
        anterior.status = 'remarcado'
        db.session.add(CalendlyAgendamento(
            integracao_id=integracao.id, invitee_uri=invitee_uri,
            evento_uri=dados['evento_uri'], appointment_id=appointment.id, status='ativo',
        ))
        if avisar:
            _avisar(integracao, f'Calendly: horário de {appointment.animal.name if appointment.animal else "paciente"} '
                                f'remarcado de {_quando(de)} para {_quando(dados["horario"])}.')
        db.session.commit()
        return {'acao': 'remarcado', 'appointment_id': appointment.id}

    from app import _integration_find_or_create_pet_for_tutor

    veterinario = integracao.veterinario
    clinica = getattr(veterinario, 'clinica', None)
    if clinica is None:
        raise ValueError('Perfil veterinário sem clínica vinculada.')
    tutor = _tutor(integracao, clinica, dados['tutor'])
    pet_informado = bool(dados['pet']['nome'])
    pet_dados = dict(dados['pet'], nome=dados['pet']['nome'] or PET_A_CONFIRMAR)
    animal, _criado = _integration_find_or_create_pet_for_tutor(integracao.user, clinica, tutor, pet_dados)

    appointment = Appointment(
        animal_id=animal.id,
        tutor_id=animal.user_id,
        veterinario_id=veterinario.id,
        scheduled_at=dados['horario'],
        status='accepted',
        kind=tipo,
        notes=_observacoes(dados, pet_informado),
        clinica_id=clinica.id,
        created_by=integracao.user_id,
        created_at=utcnow(),
    )
    db.session.add(appointment)
    db.session.flush()
    db.session.add(CalendlyAgendamento(
        integracao_id=integracao.id, invitee_uri=invitee_uri,
        evento_uri=dados['evento_uri'], appointment_id=appointment.id, status='ativo',
    ))
    if avisar:
        _avisar(integracao, f'Calendly: {tutor.name} agendou {dados["evento_nome"] or "um horário"} '
                            f'para {animal.name} em {_quando(dados["horario"])}.')
    integracao.ultimo_erro = None
    db.session.commit()
    return {'acao': 'criado', 'appointment_id': appointment.id}


def resumo_status(veterinario, url_pagina: str) -> dict:
    """Situação da conexão para o veterinário (MCP e página)."""
    integracao = integracao_ativa(veterinario.id)
    if integracao is None:
        return {
            'conectado': False,
            'url_conexao': url_pagina,
            'orientacao': (
                'O Calendly ainda não está conectado. Abra url_conexao, cole o token pessoal do Calendly '
                '(Integrações e apps → API e webhooks) e clique em Conectar. Não cole o token no chat.'
            ),
        }
    recentes = (
        CalendlyAgendamento.query.filter_by(integracao_id=integracao.id)
        .order_by(CalendlyAgendamento.id.desc())
        .limit(5)
        .all()
    )

    def _iso(valor):
        return valor.astimezone(BR_TZ).isoformat() if valor else None

    agendamentos = []
    for item in recentes:
        appointment = item.appointment
        agendamentos.append({
            'appointment_id': item.appointment_id,
            'situacao': item.status,
            'horario': _iso(appointment.scheduled_at) if appointment else None,
            'pet': appointment.animal.name if appointment and appointment.animal else None,
            'tutor': appointment.tutor.name if appointment and appointment.tutor else None,
        })
    return {
        'conectado': True,
        'conta_calendly': integracao.calendly_nome,
        'conectado_desde': _iso(integracao.criado_em),
        'ultimo_aviso_em': _iso(integracao.ultimo_evento_em),
        'ultimo_erro': integracao.ultimo_erro,
        'agendamentos_recentes': agendamentos,
        'url_conexao': url_pagina,
        'orientacao': (
            'Calendly conectado: novos horários entram sozinhos na agenda. Horários marcados antes da conexão '
            'entram pelo botão "Importar horários já marcados" em url_conexao. '
            + ('Há um erro no último aviso; veja ultimo_erro. ' if integracao.ultimo_erro else '')
            + 'Para desconectar ou trocar de conta, abra url_conexao.'
        ),
    }

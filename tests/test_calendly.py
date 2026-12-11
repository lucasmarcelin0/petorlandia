import hashlib
import hmac
import json
import time

import pytest

from extensions import db
from models import (
    Animal,
    Appointment,
    CalendlyAgendamento,
    CalendlyIntegracao,
    Clinica,
    Notification,
    User,
    Veterinario,
)


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess.clear()
        sess['_user_id'] = str(user_id)
        sess['_fresh'] = True


def _as(app, user_id):
    from flask import g

    g.pop('_login_user', None)
    client = app.test_client()
    _login(client, user_id)
    return client


def _seed(app):
    with app.app_context():
        vet_user = User(name='Robson Calendly', email='robson-calendly@example.com', role='veterinario', worker='veterinario')
        vet_user.set_password('secret123')
        tutor_comum = User(name='Tutor Comum', email='tutor-comum@example.com', role='adotante')
        tutor_comum.set_password('secret123')
        clinica = Clinica(nome='RS Calendly')
        db.session.add_all([vet_user, tutor_comum, clinica])
        db.session.flush()
        vet = Veterinario(user_id=vet_user.id, crmv='CRMV-MG 1', clinica_id=clinica.id)
        db.session.add(vet)
        db.session.commit()
        return {'vet_user_id': vet_user.id, 'vet_id': vet.id, 'clinica_id': clinica.id, 'tutor_comum_id': tutor_comum.id}


class _Resposta:
    def __init__(self, status_code, corpo=None, headers=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._corpo = corpo
        self.content = json.dumps(corpo).encode() if corpo is not None else b''

    def json(self):
        return self._corpo


def _api_falsa(monkeypatch, *, webhook_status=201, eventos=None, usuario='U1'):
    """Calendly simulado. ``eventos``: {evento_uri: (evento, [convidados])}."""
    import services.calendly as calendly

    chamadas = []
    eventos = {} if eventos is None else eventos

    def request(metodo, url, json=None, headers=None, timeout=None, params=None):
        chamadas.append({
            'metodo': metodo, 'url': url, 'json': json, 'params': params,
            'auth': (headers or {}).get('Authorization'),
        })
        if url.endswith('/scheduled_events') or url.endswith('/scheduled_events?page=2'):
            lista = [evento for evento, _ in eventos.values()]
            if url.endswith('?page=2'):
                return _Resposta(200, {'collection': lista[1:], 'pagination': {'next_page': None}})
            proxima = 'https://api.calendly.com/scheduled_events?page=2' if len(lista) > 1 else None
            return _Resposta(200, {'collection': lista[:1], 'pagination': {'next_page': proxima}})
        if url.endswith('/invitees'):
            _evento, convidados = eventos.get(url[:-len('/invitees')], (None, []))
            return _Resposta(200, {'collection': convidados, 'pagination': {'next_page': None}})
        if url.endswith('/users/me'):
            return _Resposta(200, {'resource': {
                'uri': f'https://api.calendly.com/users/{usuario}',
                'current_organization': 'https://api.calendly.com/organizations/O1',
                'name': 'Robson Oliveira',
            }})
        if url.endswith('/webhook_subscriptions'):
            if webhook_status >= 400:
                return _Resposta(webhook_status, {'message': 'Plano sem webhooks'})
            return _Resposta(201, {'resource': {'uri': 'https://api.calendly.com/webhook_subscriptions/W1'}})
        if metodo == 'DELETE':
            return _Resposta(204)
        return _Resposta(404, {'message': 'nao encontrado'})

    monkeypatch.setattr(calendly.requests, 'request', request)
    return chamadas


TOKEN_PESSOAL = 'pat-' + 'x' * 40


def _conectar(app, ids, monkeypatch):
    chamadas = _api_falsa(monkeypatch)
    client = _as(app, ids['vet_user_id'])
    response = client.post('/agenda/calendly', data={'acao': 'conectar', 'token': TOKEN_PESSOAL})
    assert response.status_code == 302
    with app.app_context():
        integracao = CalendlyIntegracao.query.filter_by(veterinario_id=ids['vet_id'], ativo=True).one()
        return integracao.webhook_token, integracao.signing_key, chamadas


def _enviar(client, token, signing_key, corpo, *, momento=None, assinatura=None):
    bruto = json.dumps(corpo).encode()
    momento = int(time.time()) if momento is None else momento
    if assinatura is None:
        assinatura = hmac.new(signing_key.encode(), f'{momento}.'.encode() + bruto, hashlib.sha256).hexdigest()
    return client.post(
        f'/integracoes/calendly/webhook/{token}',
        data=bruto,
        headers={'Content-Type': 'application/json', 'Calendly-Webhook-Signature': f't={momento},v1={assinatura}'},
    )


def _criado(invitee='I1', *, email='marta@example.com', pet='Luna', inicio='2026-12-15T13:00:00.000000Z',
            evento='Ultrassonografia abdominal', old_invitee=None):
    perguntas = [{'question': 'Espécie', 'answer': 'Felina', 'position': 1}]
    if pet:
        perguntas.insert(0, {'question': 'Nome do pet', 'answer': pet, 'position': 0})
    return {
        'event': 'invitee.created',
        'payload': {
            'uri': f'https://api.calendly.com/scheduled_events/E1/invitees/{invitee}',
            'email': email,
            'name': 'Marta Souza',
            'text_reminder_number': '+55 16 98888-7777',
            'questions_and_answers': perguntas,
            'old_invitee': f'https://api.calendly.com/scheduled_events/E1/invitees/{old_invitee}' if old_invitee else None,
            'scheduled_event': {
                'uri': 'https://api.calendly.com/scheduled_events/E1',
                'name': evento,
                'start_time': inicio,
                'end_time': inicio,
            },
        },
    }


def _cancelado(invitee='I1', *, rescheduled=False):
    return {
        'event': 'invitee.canceled',
        'payload': {
            'uri': f'https://api.calendly.com/scheduled_events/E1/invitees/{invitee}',
            'rescheduled': rescheduled,
            'cancellation': {'reason': 'Viagem'},
        },
    }


def test_somente_veterinario_abre_integracao(app):
    ids = _seed(app)
    assert _as(app, ids['tutor_comum_id']).get('/agenda/calendly').status_code in (403, 404)
    pagina = _as(app, ids['vet_user_id']).get('/agenda/calendly')
    assert pagina.status_code == 200
    assert 'token de acesso pessoal' in pagina.get_data(as_text=True)


def test_conectar_cria_webhook_assinado_e_nao_guarda_token(app, monkeypatch):
    ids = _seed(app)
    token, signing_key, chamadas = _conectar(app, ids, monkeypatch)

    webhook = next(c for c in chamadas if c['url'].endswith('/webhook_subscriptions'))
    assert webhook['json']['url'].startswith('https://')
    assert webhook['json']['url'].endswith(f'/integracoes/calendly/webhook/{token}')
    assert webhook['json']['events'] == ['invitee.created', 'invitee.canceled']
    assert webhook['json']['scope'] == 'user'
    assert webhook['json']['signing_key'] == signing_key
    assert webhook['auth'] == f'Bearer {TOKEN_PESSOAL}'
    with app.app_context():
        integracao = CalendlyIntegracao.query.filter_by(webhook_token=token).one()
        valores = [str(getattr(integracao, coluna.name)) for coluna in CalendlyIntegracao.__table__.columns]
        assert all(TOKEN_PESSOAL not in valor for valor in valores)
        assert integracao.webhook_uri == 'https://api.calendly.com/webhook_subscriptions/W1'

    pagina = _as(app, ids['vet_user_id']).get('/agenda/calendly').get_data(as_text=True)
    assert 'Conectado' in pagina and 'Robson Oliveira' in pagina


def test_calendly_sem_webhook_no_plano_explica_e_nao_conecta(app, monkeypatch):
    ids = _seed(app)
    _api_falsa(monkeypatch, webhook_status=403)
    response = _as(app, ids['vet_user_id']).post('/agenda/calendly', data={'acao': 'conectar', 'token': TOKEN_PESSOAL})
    assert response.status_code == 400
    assert 'plano do Calendly' in response.get_data(as_text=True)
    with app.app_context():
        assert CalendlyIntegracao.query.count() == 0


def test_agendamento_do_calendly_entra_na_agenda_uma_vez(app, monkeypatch):
    ids = _seed(app)
    token, signing_key, _ = _conectar(app, ids, monkeypatch)
    client = app.test_client()

    resposta = _enviar(client, token, signing_key, _criado())
    assert resposta.status_code == 200
    assert resposta.get_json()['acao'] == 'criado'
    # O Calendly reenvia avisos: o mesmo convidado não duplica a agenda.
    assert _enviar(client, token, signing_key, _criado()).get_json()['acao'] == 'ja_registrado'

    with app.app_context():
        appointment = Appointment.query.one()
        assert appointment.veterinario_id == ids['vet_id']
        assert appointment.clinica_id == ids['clinica_id']
        assert appointment.status == 'accepted'
        assert appointment.kind == 'exame'
        assert appointment.scheduled_at.replace(tzinfo=None).isoformat() == '2026-12-15T13:00:00'
        assert 'Ultrassonografia abdominal' in appointment.notes
        assert appointment.animal.name == 'Luna'
        tutor = appointment.tutor
        assert tutor.email == 'marta@example.com'
        assert tutor.clinica_id == ids['clinica_id']
        assert Notification.query.filter_by(user_id=ids['vet_user_id']).count() == 1


def test_webhook_recusa_assinatura_invalida_antiga_ou_token_desconhecido(app, monkeypatch):
    ids = _seed(app)
    token, signing_key, _ = _conectar(app, ids, monkeypatch)
    client = app.test_client()

    assert _enviar(client, token, signing_key, _criado(), assinatura='0' * 64).status_code == 401
    assert _enviar(client, token, signing_key, _criado(), momento=int(time.time()) - 3600).status_code == 401
    assert _enviar(client, token, 'outra-chave', _criado()).status_code == 401
    assert _enviar(client, 'token-inexistente', signing_key, _criado()).status_code == 404
    with app.app_context():
        assert Appointment.query.count() == 0


def test_remarcar_move_o_mesmo_agendamento_e_cancelar_muda_status(app, monkeypatch):
    ids = _seed(app)
    token, signing_key, _ = _conectar(app, ids, monkeypatch)
    client = app.test_client()

    _enviar(client, token, signing_key, _criado('I1'))
    assert _enviar(client, token, signing_key, _cancelado('I1', rescheduled=True)).get_json()['acao'] == 'remarcando'
    novo = _criado('I2', inicio='2026-12-16T17:30:00Z', old_invitee='I1')
    assert _enviar(client, token, signing_key, novo).get_json()['acao'] == 'remarcado'

    with app.app_context():
        appointment = Appointment.query.one()
        assert appointment.scheduled_at.replace(tzinfo=None).isoformat() == '2026-12-16T17:30:00'
        assert appointment.status == 'accepted'
        assert {r.status for r in CalendlyAgendamento.query.all()} == {'remarcado', 'ativo'}

    assert _enviar(client, token, signing_key, _cancelado('I2')).get_json()['acao'] == 'cancelado'
    with app.app_context():
        appointment = Appointment.query.one()
        assert appointment.status == 'canceled'
        assert 'Viagem' in appointment.notes


def test_tutor_existente_e_pet_sem_nome_nao_duplicam_cadastro(app, monkeypatch):
    ids = _seed(app)
    token, signing_key, _ = _conectar(app, ids, monkeypatch)
    client = app.test_client()

    _enviar(client, token, signing_key, _criado('A1', email='TUTOR-COMUM@example.com', pet=None, evento='Consulta'))
    _enviar(client, token, signing_key, _criado('A2', email='tutor-comum@example.com', pet=None, evento='Consulta',
                                                 inicio='2026-12-20T12:00:00Z'))
    with app.app_context():
        assert User.query.filter(User.email.ilike('tutor-comum@example.com')).count() == 1
        appointments = Appointment.query.order_by(Appointment.id).all()
        assert len(appointments) == 2
        assert {a.tutor_id for a in appointments} == {ids['tutor_comum_id']}
        assert {a.kind for a in appointments} == {'consulta'}
        pets = Animal.query.filter_by(user_id=ids['tutor_comum_id']).all()
        assert [p.name.lower() for p in pets] == ['pet (a confirmar)']
        assert 'Nome do pet não informado' in appointments[0].notes


def test_desconectar_para_de_aceitar_avisos(app, monkeypatch):
    ids = _seed(app)
    token, signing_key, chamadas = _conectar(app, ids, monkeypatch)
    client = _as(app, ids['vet_user_id'])
    assert client.post('/agenda/calendly', data={'acao': 'desconectar', 'token': TOKEN_PESSOAL}).status_code == 302
    assert any(c['metodo'] == 'DELETE' and c['url'].endswith('/webhook_subscriptions/W1') for c in chamadas)
    assert _enviar(app.test_client(), token, signing_key, _criado()).status_code == 404


@pytest.mark.parametrize('nome, tipo', [
    ('Ultrassom abdominal', 'exame'),
    ('Raio-X', 'exame'),
    ('Retorno', 'retorno'),
    ('Vacinação V10', 'vacina'),
    ('Consulta clínica', 'consulta'),
])
def test_tipo_do_evento(nome, tipo):
    from services.calendly import tipo_do_evento

    assert tipo_do_evento(nome) == tipo


def _mcp(client, user_id, scope, name):
    from datetime import timedelta

    from models import OAuthAccessToken
    from time_utils import utcnow

    import secrets

    token = f'calendly-mcp-{secrets.token_hex(8)}'
    db.session.add(OAuthAccessToken(
        client_id='integration-client', user_id=user_id, access_token=token, token_type='Bearer',
        resource='https://www.petorlandia.com.br/mcp', scope=scope, expires_at=utcnow() + timedelta(minutes=30),
    ))
    db.session.commit()
    return client.post(
        '/mcp', headers={'Authorization': f'Bearer {token}'},
        json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': {}}},
    ).get_json()


def test_mcp_status_calendly_mostra_conexao_e_link_sem_pedir_token(app, client, monkeypatch):
    ids = _seed(app)
    with app.app_context():
        antes = _mcp(client, ids['vet_user_id'], 'profile appointments:read', 'status_calendly')
    status = antes['result']['structuredContent']
    assert status['conectado'] is False
    assert status['url_conexao'].startswith('https://') and status['url_conexao'].endswith('/agenda/calendly')
    assert 'Não cole o token' in status['orientacao']

    token, signing_key, _ = _conectar(app, ids, monkeypatch)
    _enviar(app.test_client(), token, signing_key, _criado())
    with app.app_context():
        depois = _mcp(client, ids['vet_user_id'], 'profile appointments:read', 'status_calendly')
        tutor = _mcp(client, ids['tutor_comum_id'], 'profile appointments:read', 'status_calendly')
        sem_escopo = _mcp(client, ids['vet_user_id'], 'profile', 'status_calendly')
    status = depois['result']['structuredContent']
    assert status['conectado'] is True
    assert status['conta_calendly'] == 'Robson Oliveira'
    assert status['ultimo_aviso_em']
    assert status['agendamentos_recentes'][0]['pet'] == 'Luna'
    assert status['agendamentos_recentes'][0]['horario'].startswith('2026-12-15T10:00')
    assert 'error' in tutor
    # Sem o escopo, o MCP pede nova autorização em vez de responder.
    assert 'conectado' not in (sem_escopo.get('result') or {}).get('structuredContent', {})
    assert 'appointments:read' in str(sem_escopo)



def _evento_marcado(uuid, inicio, convidados):
    evento = {
        'uri': f'https://api.calendly.com/scheduled_events/{uuid}',
        'name': 'Ultrassom abdominal',
        'start_time': inicio,
        'end_time': inicio,
        'status': 'active',
    }
    lista = [
        {
            'uri': f'https://api.calendly.com/scheduled_events/{uuid}/invitees/{nome}',
            'email': f'{nome.lower()}@example.com',
            'name': nome,
            'status': 'active',
            'questions_and_answers': [{'question': 'Nome do pet', 'answer': pet, 'position': 0}],
        }
        for nome, pet in convidados
    ]
    return evento['uri'], (evento, lista)


def test_conectar_traz_horarios_que_ja_estavam_marcados(app, monkeypatch):
    ids = _seed(app)
    eventos = dict([
        _evento_marcado('M1', '2026-12-20T13:00:00.000000Z', [('Ana', 'Thor')]),
        _evento_marcado('M2', '2026-12-21T18:30:00.000000Z', [('Bia', 'Mel')]),
    ])
    chamadas = _api_falsa(monkeypatch, eventos=eventos)
    client = _as(app, ids['vet_user_id'])
    response = client.post('/agenda/calendly', data={'acao': 'conectar', 'token': TOKEN_PESSOAL}, follow_redirects=True)
    assert response.status_code == 200
    assert '2 horário(s) já marcado(s) entraram na agenda' in response.get_data(as_text=True)

    listagem = next(c for c in chamadas if c['url'].endswith('/scheduled_events'))
    assert listagem['params']['user'] == 'https://api.calendly.com/users/U1'
    assert listagem['params']['status'] == 'active'
    assert listagem['params']['min_start_time'].endswith('Z')
    with app.app_context():
        appointments = Appointment.query.order_by(Appointment.scheduled_at).all()
        assert [a.animal.name for a in appointments] == ['Thor', 'Mel']
        assert all(a.veterinario_id == ids['vet_id'] and a.status == 'accepted' for a in appointments)
        # Um aviso só com o resumo, em vez de um por horário importado.
        avisos = Notification.query.filter_by(user_id=ids['vet_user_id']).all()
        assert len(avisos) == 1 and '2 horário(s)' in avisos[0].message


def test_importar_depois_nao_duplica_e_exige_a_mesma_conta(app, monkeypatch):
    ids = _seed(app)
    token, signing_key, _ = _conectar(app, ids, monkeypatch)
    with app.app_context():
        assert Appointment.query.count() == 0

    eventos = dict([_evento_marcado('M1', '2026-12-20T13:00:00Z', [('Ana', 'Thor'), ('Caio', 'Bob')])])
    _api_falsa(monkeypatch, eventos=eventos)
    client = _as(app, ids['vet_user_id'])
    pagina = client.get('/agenda/calendly').get_data(as_text=True)
    assert 'Importar horários já marcados' in pagina

    primeira = client.post('/agenda/calendly', data={'acao': 'importar', 'token': TOKEN_PESSOAL}, follow_redirects=True)
    assert '2 horário(s) já marcado(s)' in primeira.get_data(as_text=True)
    segunda = client.post('/agenda/calendly', data={'acao': 'importar', 'token': TOKEN_PESSOAL}, follow_redirects=True)
    assert '2 já estavam na agenda' in segunda.get_data(as_text=True)
    # O aviso do webhook para o mesmo convidado também não duplica.
    aviso = {
        'event': 'invitee.created',
        'payload': dict(eventos['https://api.calendly.com/scheduled_events/M1'][1][0],
                        scheduled_event=eventos['https://api.calendly.com/scheduled_events/M1'][0]),
    }
    assert _enviar(app.test_client(), token, signing_key, aviso).get_json()['acao'] == 'ja_registrado'
    with app.app_context():
        assert Appointment.query.count() == 2

    _api_falsa(monkeypatch, eventos=eventos, usuario='OUTRA')
    outra = client.post('/agenda/calendly', data={'acao': 'importar', 'token': TOKEN_PESSOAL})
    assert outra.status_code == 400
    assert 'outra conta do Calendly' in outra.get_data(as_text=True)



def _com_limite(monkeypatch, eventos, *, limitar):
    """Calendly simulado que responde 429 nas consultas de convidados escolhidas."""
    import services.calendly as calendly

    chamadas = _api_falsa(monkeypatch, eventos=eventos)
    original = calendly.requests.request
    vezes = {'n': 0}

    def request(metodo, url, json=None, headers=None, timeout=None, params=None):
        if url.endswith('/invitees') and limitar(vezes['n']):
            vezes['n'] += 1
            chamadas.append({'metodo': metodo, 'url': url, 'limite': True})
            return _Resposta(429, {'message': 'Too many requests'}, headers={'X-RateLimit-Reset': '7'})
        if url.endswith('/invitees'):
            vezes['n'] += 1
        return original(metodo, url, json=json, headers=headers, timeout=timeout, params=params)

    monkeypatch.setattr(calendly.requests, 'request', request)
    return chamadas


def test_limite_do_calendly_na_pagina_guarda_o_que_entrou_e_retoma_sem_repetir(app, monkeypatch):
    ids = _seed(app)
    eventos = dict([
        _evento_marcado('L1', '2026-12-20T13:00:00Z', [('Ana', 'Thor')]),
        _evento_marcado('L2', '2026-12-21T13:00:00Z', [('Bia', 'Mel')]),
    ])
    # Ao conectar, a segunda consulta de convidados bate no limite.
    _com_limite(monkeypatch, eventos, limitar=lambda n: n == 1)
    client = _as(app, ids['vet_user_id'])
    pagina = client.post('/agenda/calendly', data={'acao': 'conectar', 'token': TOKEN_PESSOAL},
                         follow_redirects=True).get_data(as_text=True)
    assert '1 horário(s) já marcado(s) entraram na agenda' in pagina
    assert 'limitou as consultas' in pagina and 'HTTP 429' not in pagina
    with app.app_context():
        assert [a.animal.name for a in Appointment.query.all()] == ['Thor']

    # Depois do limite: o evento já importado nem é consultado de novo.
    chamadas = _com_limite(monkeypatch, eventos, limitar=lambda n: False)
    pagina = client.post('/agenda/calendly', data={'acao': 'importar', 'token': TOKEN_PESSOAL},
                         follow_redirects=True).get_data(as_text=True)
    assert '1 horário(s) já marcado(s) entraram na agenda; 1 já estavam na agenda.' in pagina
    consultados = [c['url'] for c in chamadas if c['url'].endswith('/invitees')]
    assert consultados == ['https://api.calendly.com/scheduled_events/L2/invitees']
    with app.app_context():
        assert sorted(a.animal.name for a in Appointment.query.all()) == ['Mel', 'Thor']


def test_importacao_em_segundo_plano_espera_o_limite_e_avisa(app, monkeypatch):
    import services.calendly as calendly

    ids = _seed(app)
    token, _signing_key, _ = _conectar(app, ids, monkeypatch)
    eventos = dict([_evento_marcado('B1', '2026-12-20T13:00:00Z', [('Ana', 'Thor')])])
    _com_limite(monkeypatch, eventos, limitar=lambda n: n == 0)
    esperas = []
    monkeypatch.setattr(calendly, '_dormir', esperas.append)

    with app.app_context():
        integracao_id = CalendlyIntegracao.query.filter_by(webhook_token=token).one().id
    calendly._IMPORTANDO.add(integracao_id)
    calendly._executar_importacao(app, integracao_id, TOKEN_PESSOAL)

    assert esperas == [7.0]
    assert integracao_id not in calendly._IMPORTANDO
    with app.app_context():
        assert [a.animal.name for a in Appointment.query.all()] == ['Thor']
        aviso = Notification.query.filter_by(user_id=ids['vet_user_id']).order_by(Notification.id.desc()).first()
        assert '1 horário(s) já marcado(s) entraram na agenda' in aviso.message


def test_importacao_em_andamento_nao_comeca_outra(app, monkeypatch):
    import services.calendly as calendly

    ids = _seed(app)
    token, _signing_key, chamadas = _conectar(app, ids, monkeypatch)
    with app.app_context():
        integracao_id = CalendlyIntegracao.query.filter_by(webhook_token=token).one().id
    antes = len(chamadas)
    calendly._IMPORTANDO.add(integracao_id)
    try:
        pagina = _as(app, ids['vet_user_id']).post(
            '/agenda/calendly', data={'acao': 'importar', 'token': TOKEN_PESSOAL}, follow_redirects=True,
        ).get_data(as_text=True)
    finally:
        calendly._IMPORTANDO.discard(integracao_id)
    assert 'Já existe uma importação em andamento' in pagina
    assert len(chamadas) == antes


def test_limite_ao_conectar_explica_sem_codigo_http(app, monkeypatch):
    import services.calendly as calendly

    ids = _seed(app)
    monkeypatch.setattr(
        calendly.requests, 'request',
        lambda *a, **k: _Resposta(429, {'message': 'Too many'}, headers={'Retry-After': '60'}),
    )
    response = _as(app, ids['vet_user_id']).post('/agenda/calendly', data={'acao': 'conectar', 'token': TOKEN_PESSOAL})
    assert response.status_code == 400
    texto = response.get_data(as_text=True)
    assert 'limitou as consultas' in texto and 'HTTP 429' not in texto

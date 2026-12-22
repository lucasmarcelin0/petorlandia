"""Área do dia da estagiária e área de supervisão do SFA."""
from datetime import date, datetime, timezone

import pytest

from extensions import db
from models.sfa import SfaAuditoria, SfaContato, SfaPaciente
from services import sfa_area_dia as area
from services import sfa_service as service
from services import sfa_workflow as flow
from services import sfa_workflow_ops as ops


@pytest.fixture
def hoje(monkeypatch):
    dia = [date(2027, 1, 5)]
    monkeypatch.setattr(flow, 'hoje_local', lambda: dia[0])
    monkeypatch.setattr(ops, 'hoje_local', lambda: dia[0])
    monkeypatch.setattr(area, '_agora', lambda: datetime(dia[0].year, dia[0].month, dia[0].day, 15, tzinfo=timezone.utc))
    monkeypatch.setenv('SFA_INICIO_PESQUISA', '2027-01-01')
    return dia


def novo(id_estudo, cadastro=date(2027, 1, 5), telefone='16991234567', nome='Maria Teste da Silva'):
    p = SfaPaciente(id_estudo=id_estudo, nome=nome, grupo='A', telefone=telefone,
                    timestamp_cadastro=datetime(cadastro.year, cadastro.month, cadastro.day, 12, tzinfo=timezone.utc))
    p.gerar_token()
    db.session.add(p)
    db.session.commit()
    return p


def com_t0(p):
    dados = dict(id_estudo=p.id_estudo, nome=p.nome, aceite_tcle=[service.T0_CONSENT_ACCEPTED],
                 respondent_role='A propria pessoa', data_inicio_sintomas='',
                 _instrument_version=flow.INTERVIEW_VERSION)
    assert service.on_submit_t0(dados)['ok']
    return p


def montar():
    return area.montar_area_do_dia(area.carregar_pacientes(), flow.hoje_local())


def ids(itens):
    return [i['paciente'].id_estudo for i in itens]


def test_lista_so_casos_de_2027_e_sem_testes(app, hoje):
    novo('SFA-100')
    novo('SFA-099', cadastro=date(2026, 12, 20))
    novo('SFA-TESTE-1')
    resultado = montar()
    assert ids(resultado['fazer']) == ['SFA-100']
    assert resultado['fora_da_pesquisa'] == 2
    item = resultado['fazer'][0]
    assert item['etapa'] == 'T0' and item['prazo_rotulo'] == 'Notificado hoje'
    assert item['link_whatsapp'].startswith('https://wa.me/5516991234567?text=')
    assert '/sfa/p/' in item['mensagem'] and 'SFA-100' in item['mensagem']


def test_t0_enviado_aguarda_e_volta_para_lembrar(app, hoje):
    p = novo('SFA-101')
    area.registrar_acao_dia({'id_estudo': p.id_estudo, 'etapa': 'T0', 'acao': 'enviado',
                             'responsavel': 'Laiane'}, 'teste')
    resultado = montar()
    assert ids(resultado['aguardando']) == ['SFA-101'] and not resultado['fazer']
    assert resultado['enviados_hoje'] == 1
    contato = SfaContato.query.one()
    assert (contato.etapa, contato.canal, contato.resultado, contato.responsavel) == \
        ('T0', 'WHATSAPP', 'MENSAGEM_ENVIADA', 'Laiane')
    assert p.status_whatsapp == 'ENVIADO' and p.retorno_contato != 'MENSAGEM_ENVIADA'
    assert SfaAuditoria.query.filter_by(categoria='AREA_DO_DIA').count() == 1

    hoje[0] = date(2027, 1, 5 + service.DIAS_LEMBRETE)
    resultado = montar()
    assert ids(resultado['fazer']) == ['SFA-101']
    assert 'Mandar de novo' in resultado['fazer'][0]['tarefa']


def test_desfazer_envio_do_mesmo_dia(app, hoje):
    p = novo('SFA-102')
    base = {'id_estudo': p.id_estudo, 'etapa': 'T0', 'responsavel': 'Laiane'}
    area.registrar_acao_dia({**base, 'acao': 'enviado'}, 'teste')
    area.registrar_acao_dia({**base, 'acao': 'desfazer'}, 'teste')
    assert SfaContato.query.count() == 0 and p.status_whatsapp == 'NAO_ENVIADO'
    assert ids(montar()['fazer']) == ['SFA-102']
    with pytest.raises(ValueError):
        area.registrar_acao_dia({**base, 'acao': 'desfazer'}, 'teste')


def test_t7_entra_quando_o_link_abre_e_atrasa_depois_do_alvo(app, hoje):
    p = com_t0(novo('SFA-103'))
    assert p.data_t7 == '12/01/2027'
    resultado = montar()
    assert not resultado['fazer'] and not resultado['proximos']  # T7 abre em 10/01

    hoje[0] = date(2027, 1, 8)
    resultado = montar()
    assert ids(resultado['proximos']) == ['SFA-103'] and resultado['proximos'][0]['etapa'] == 'T7'

    hoje[0] = date(2027, 1, 10)
    item = montar()['fazer'][0]
    assert item['etapa'] == 'T7' and item['prazo_rotulo'] == 'No prazo, até 12/01'
    assert '/t7' in item['mensagem']

    hoje[0] = date(2027, 1, 14)
    item = montar()['fazer'][0]
    assert item['prazo_rotulo'] == 'Atrasado 2 dias' and item['prazo_cor'] == 'danger'


def test_t7_perdido_passa_para_t30_e_responder_tira_da_lista(app, hoje):
    p = com_t0(novo('SFA-104'))
    hoje[0] = date(2027, 2, 2)  # T30 alvo 04/02, abre 01/02
    item = montar()['fazer'][0]
    assert item['etapa'] == 'T30' and item['t7_perdido']
    assert service.on_submit_t30({'id_estudo': p.id_estudo, '_instrument_version': flow.INTERVIEW_VERSION})['ok']
    assert not montar()['fazer']


def test_reagendar_sem_whatsapp_e_recusa(app, hoje):
    a, b, c = novo('SFA-105'), novo('SFA-106'), novo('SFA-107')
    area.registrar_acao_dia({'id_estudo': a.id_estudo, 'etapa': 'T0', 'acao': 'reagendar',
                             'proximo_contato': '2027-01-07', 'responsavel': 'Laiane'}, 'teste')
    area.registrar_acao_dia({'id_estudo': b.id_estudo, 'etapa': 'T0', 'acao': 'sem_whatsapp',
                             'responsavel': 'Laiane'}, 'teste')
    area.registrar_acao_dia({'id_estudo': c.id_estudo, 'etapa': 'T0', 'acao': 'recusou',
                             'motivo': 'Não tem interesse', 'responsavel': 'Laiane'}, 'teste')
    for contato in SfaContato.query.all():  # registrar_operacao usa o relógio real
        contato.ocorrido_em = area._agora()
    db.session.commit()
    resultado = montar()
    assert not resultado['fazer']
    assert ids(resultado['proximos']) == ['SFA-105']
    assert c.retorno_contato == 'RECUSOU'

    sup = area.montar_supervisao(area.carregar_pacientes(), flow.hoje_local())
    assert [i['paciente'].id_estudo for i in sup['precisa']] == ['SFA-106']
    assert sup['andamento']['recusas'] == 1 and sup['feitos_hoje'] == 3

    hoje[0] = date(2027, 1, 7)
    assert ids(montar()['fazer']) == ['SFA-105']


def test_supervisao_aponta_sem_telefone_e_t0_parado(app, hoje):
    novo('SFA-108', telefone='')
    p = novo('SFA-109', cadastro=date(2027, 1, 1))
    area.registrar_acao_dia({'id_estudo': p.id_estudo, 'etapa': 'T0', 'acao': 'enviado',
                             'responsavel': 'Laiane'}, 'teste')
    hoje[0] = date(2027, 1, 1 + service.DIAS_SEM_T0_ALERTA)
    sup = area.montar_supervisao(area.carregar_pacientes(), flow.hoje_local())
    motivos = {i['paciente'].id_estudo: i['acao'] for i in sup['precisa']}
    assert motivos == {'SFA-108': 'Buscar telefone na ficha SINAN ou na unidade',
                       'SFA-109': 'Decidir: ligar, visitar ou encerrar'}


def test_telas_abrem_e_registram(app, client, hoje):
    p = novo('SFA-110')
    html = client.get('/sfa/hoje').get_data(as_text=True)
    assert 'Fazer hoje' in html and 'Abrir no WhatsApp' in html and 'SFA-110' in html
    assert 'https://wa.me/5516991234567' in html
    resposta = client.post('/sfa/hoje/registrar', data={'id_estudo': p.id_estudo, 'etapa': 'T0',
                                                        'acao': 'enviado', 'responsavel': 'Laiane'})
    assert resposta.status_code == 302 and resposta.headers['Location'].endswith('/sfa/hoje')
    assert SfaContato.query.count() == 1
    resposta = client.post('/sfa/hoje/registrar', data={'id_estudo': p.id_estudo, 'etapa': 'T5', 'acao': 'enviado'})
    assert resposta.status_code == 302 and SfaContato.query.count() == 1

    html = client.get('/sfa/supervisao').get_data(as_text=True)
    assert 'Precisa de você' in html and 'Laiane' in html and 'Mensagem enviada' in html
    assert 'Contatos de hoje' in client.get('/sfa/').get_data(as_text=True)


def test_modo_demonstracao_mostra_antigos_sem_botoes_ativos(app, client, hoje):
    novo('SFA-098', cadastro=date(2026, 11, 2))
    assert 'SFA-098' not in client.get('/sfa/hoje').get_data(as_text=True)
    html = client.get('/sfa/hoje?ver=todos').get_data(as_text=True)
    assert 'Modo de demonstração' in html and 'SFA-098' in html and 'aria-disabled="true"' in html


@pytest.mark.parametrize('method,path', [('get', '/sfa/hoje'), ('get', '/sfa/supervisao'), ('post', '/sfa/hoje/registrar')])
def test_rotas_exigem_acesso_interno(app, client, monkeypatch, method, path):
    monkeypatch.setenv('SFA_ALLOW_OPEN_ACCESS', '0')
    monkeypatch.delenv('SFA_ADMIN_TOKEN', raising=False)
    monkeypatch.setitem(app.config, 'TESTING', False)
    resposta = getattr(client, method)(path)
    assert resposta.status_code == 302 and '/login' in resposta.headers['Location']


# --- Papel "Estagiária SFA" -------------------------------------------------

from flask import g  # noqa: E402

from models import User  # noqa: E402
from models.sfa import SfaEstagiariaAcesso  # noqa: E402


def conta(email, role='tutor', name='Laiane Teste'):
    user = User(name=name, email=email, password_hash='x', role=role)
    db.session.add(user)
    db.session.commit()
    return user


def entrar(client, user):
    with client.session_transaction() as session:
        session.clear()
        session['_user_id'] = str(user.id)
        session['_fresh'] = True
    for chave in ('_login_user', '_sfa_estagiaria', '_entomologia_membro', 'user_experience'):
        g.pop(chave, None)


# Uma negação 403 pode sair como 404 para clientes que pedem JSON.
NEGADO = (403, 404)


@pytest.fixture
def fechado(app, monkeypatch):
    monkeypatch.setenv('SFA_ALLOW_OPEN_ACCESS', '0')
    monkeypatch.delenv('SFA_ADMIN_TOKEN', raising=False)
    monkeypatch.setitem(app.config, 'TESTING', False)


def test_admin_procura_e_libera_estagiaria_que_ve_so_contatos_de_hoje(app, client, hoje, fechado):
    p = novo('SFA-120')
    novo('SFA-097', cadastro=date(2026, 11, 2))
    admin = conta('admin@exemplo.org', role='admin', name='Marcelino')
    laiane = conta('laiane@exemplo.org')
    conta('yasmin@exemplo.org', name='Yasmin Teste')

    entrar(client, laiane)
    assert client.get('/sfa/hoje').status_code in NEGADO

    entrar(client, admin)
    html = client.get('/sfa/supervisao?busca=laia').get_data(as_text=True)
    assert 'Laiane Teste' in html and 'laiane@exemplo.org' in html and 'Yasmin Teste' not in html
    resposta = client.post('/sfa/supervisao/estagiarias', data={'user_id': str(laiane.id)})
    assert resposta.status_code == 302 and resposta.headers['Location'].endswith('#estagiarias')
    assert SfaEstagiariaAcesso.query.filter_by(user_id=laiane.id, revogado_em=None).count() == 1
    assert SfaAuditoria.query.filter_by(categoria='ACESSO_ESTAGIARIA').count() == 1
    assert 'Tirar acesso' in client.get('/sfa/supervisao').get_data(as_text=True)

    entrar(client, laiane)
    html = client.get('/sfa/hoje').get_data(as_text=True)
    assert 'SFA-120' in html and 'Abrir no WhatsApp' in html
    assert 'Supervisão' not in html and 'Modo de demonstração' not in html
    assert 'SFA-097' not in client.get('/sfa/hoje?ver=todos').get_data(as_text=True)
    resposta = client.post('/sfa/hoje/registrar', data={'id_estudo': p.id_estudo, 'etapa': 'T0', 'acao': 'enviado'})
    assert resposta.status_code == 302
    assert SfaContato.query.one().responsavel == 'Laiane Teste'
    antigo = SfaPaciente.query.filter_by(id_estudo='SFA-097').one()
    resposta = client.post('/sfa/hoje/registrar', data={'id_estudo': antigo.id_estudo, 'etapa': 'T0',
                                                        'acao': 'recusou', 'motivo': 'x'})
    assert resposta.status_code == 302 and antigo.retorno_contato != 'RECUSOU'
    assert SfaContato.query.count() == 1
    from services.workspaces import current_experience
    g.pop('user_experience', None)
    with app.test_request_context('/'):
        from flask_login import login_user
        login_user(laiane)
        assert 'sfa_estagiaria' in [a.key for a in current_experience().workspaces]
    for caminho in ('/sfa/supervisao', '/sfa/', f'/sfa/paciente/{p.id_estudo}', '/sfa/pacientes'):
        assert client.get(caminho).status_code in NEGADO, caminho
    assert client.post('/sfa/supervisao/estagiarias', data={'user_id': str(laiane.id)}).status_code in NEGADO

    entrar(client, admin)
    client.post(f'/sfa/supervisao/estagiarias/{laiane.id}/revogar')
    entrar(client, laiane)
    assert client.get('/sfa/hoje').status_code in NEGADO


def test_so_admin_logado_libera_acesso(app, client, hoje, monkeypatch):
    laiane = conta('laiane@exemplo.org')
    # Em teste o acesso interno vem liberado, mas sem admin logado não há liberação.
    assert client.post('/sfa/supervisao/estagiarias', data={'user_id': str(laiane.id)}).status_code in NEGADO
    assert 'Quem usa a tela Contatos de hoje' not in client.get('/sfa/supervisao').get_data(as_text=True)
    assert SfaEstagiariaAcesso.query.count() == 0


def test_migracao_cria_tabela_de_acesso():
    import importlib.util
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec = importlib.util.spec_from_file_location(
        'migracao', 'migrations/versions/c7e4a2d9f1b3_sfa_estagiaria_acesso.py')
    migracao = importlib.util.module_from_spec(spec)
    engine = sa.create_engine('sqlite://')
    with engine.begin() as connection:
        connection.execute(sa.text('CREATE TABLE user (id INTEGER PRIMARY KEY)'))
        operations = Operations(MigrationContext.configure(connection))
        spec.loader.exec_module(migracao)
        migracao.op = operations
        migracao.upgrade()
        assert 'sfa_estagiaria_acesso' in sa.inspect(connection).get_table_names()
        migracao.downgrade()
        assert 'sfa_estagiaria_acesso' not in sa.inspect(connection).get_table_names()

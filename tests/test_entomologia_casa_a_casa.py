"""Casa a casa: base em branco, plano do dia, visitas do boletim oficial e acesso."""
import csv
import io
from datetime import datetime, timedelta, timezone

import pytest
from flask import g

from extensions import db
from models import User
from models.entomologia import EntomologiaQuarteiraoTrabalho as Plano, EntomologiaVisitaDomiciliar as Visita
from models.sfa import SfaAuditoria
from services import entomologia_casa_a_casa as servico
from services.entomologia_acesso import conceder
from services.sfa_workflow import hoje_local

HTTPS = {'base_url': 'https://localhost'}
RAIZ = '/sfa/entomologia/casa-a-casa'


def conta(email, role='tutor', name='Agente de Campo'):
    user = User(name=name, email=email, password_hash='x', role=role)
    db.session.add(user)
    db.session.commit()
    return user


def entrar(client, user):
    with client.session_transaction() as session:
        session.clear()
        session['_user_id'] = str(user.id)
        session['_fresh'] = True
    for chave in ('_login_user', '_entomologia_membro', '_sfa_unidades_usuario', 'user_experience'):
        g.pop(chave, None)


def sair(client):
    with client.session_transaction() as session:
        session.clear()
    for chave in ('_login_user', '_entomologia_membro', '_sfa_unidades_usuario', 'user_experience'):
        g.pop(chave, None)


def agente(email='agente@example.test', name='Ana Agente'):
    user = conta(email, name=name)
    conceder(user, 'Coordenação')
    db.session.commit()
    return user


def endereco(identificador, x, y, rua, numero, extra=''):
    # Como no atlas: o id do endereço leva um resumo da linha, então dois usos do mesmo código têm ids distintos.
    sufixo = 'abc' if not extra else extra.strip(' ·').lower()[:6]
    return {'type': 'Feature', 'id': 'cnefe-' + identificador + '-' + sufixo, 'geometry': {'type': 'Point', 'coordinates': [x, y]},
            'properties': {'house_number': numero, 'street': rua, 'cnefe_id': identificador,
                           'address': f'{rua}, {numero}{extra} · Centro'}}


@pytest.fixture()
def base(app, monkeypatch):
    """Dois quarteirões reais da malha, com imóveis fictícios dentro do primeiro."""
    from services.entomologia_service import load_field_territory
    primeiro, segundo = load_field_territory()['features'][:2]
    cx, cy = primeiro['properties']['label']
    casas = [endereco('1001', cx + 0.00002, cy + 0.00003, 'Rua Um', '10'),
             endereco('1002', cx - 0.00003, cy + 0.00001, 'Rua Um', '12'),
             endereco('1003', cx + 0.00001, cy - 0.00003, 'Rua Dois', '5', ' · Fundos'),
             endereco('1003', cx + 0.00001, cy - 0.00003, 'Rua Dois', '5', ' · Frente'),   # mesmo código, dois imóveis
             endereco('1004', cx, cy, 'Rua Dois', ''),                                      # sem número: fica de fora
             endereco('1005', -40.0, -10.0, 'Rua Longe', '1')]                              # fora da malha
    monkeypatch.setattr(servico, '_enderecos', lambda: casas)
    monkeypatch.setattr(servico, '_assinatura', lambda: 'teste')
    servico.esquecer_base()
    yield {'a': primeiro['properties']['source_id'], 'b': segundo['properties']['source_id']}
    servico.esquecer_base()


@pytest.fixture()
def restrito(app, monkeypatch):
    app.config['TESTING'] = False
    monkeypatch.setenv('SFA_ALLOW_OPEN_ACCESS', '0')
    monkeypatch.delenv('SFA_ADMIN_TOKEN', raising=False)
    return app


def visita(bloco, imovel='1001', situacao='TRABALHADO', uuid='visita-0001', **extra):
    return {'uuid': uuid, 'bloco': bloco, 'imovel': imovel, 'situacao': situacao, 'logradouro': 'Rua Um', 'numero': '10', **extra}


def enviar(client, *visitas):
    return client.post(RAIZ + '/visitas', json={'visitas': list(visitas)}, **HTTPS)


def planejar(client, acao, blocos, **extra):
    return client.post(RAIZ + '/plano', json={'acao': acao, 'blocos': blocos, **extra}, **HTTPS)


# ---------------------------------------------------------------------------
# Base em branco
# ---------------------------------------------------------------------------

def test_base_tem_quarteiroes_e_imoveis_no_quarteirao_certo(base):
    dados = servico.base()
    assert len(dados['blocos']) > 900 and {'id', 'n', 's', 'c', 'g'} <= set(dados['blocos'][0])
    posicao = next(i for i, bloco in enumerate(dados['blocos']) if bloco['id'] == base['a'])
    casas = [casa for casa in dados['imoveis'] if casa[6] == posicao]
    assert len(casas) == 4 and len(dados['imoveis']) == 4 and dados['sem_quarteirao'] == 1
    ids = sorted(casa[0] for casa in casas)
    assert ids == ['1001', '1002', '1003-frente', '1003-fundos']
    assert sorted(dados['ruas']) == ['Rua Dois', 'Rua Um']
    assert sorted(casa[5] for casa in casas if casa[4] == '5') == ['Frente', 'Fundos']
    # A mesma base devolve os mesmos ids: as visitas apontam para eles.
    servico.esquecer_base()
    assert servico.base()['versao'] == dados['versao']
    assert servico.indice()['casas'][base['a']] == 4 and servico.indice()['casas'][base['b']] == 0


def test_base_leva_o_nome_das_ruas_para_o_mapa_em_branco(base):
    vias = servico.base()['vias']
    assert len(vias['nomes']) > 200 and len(vias['pontos']) > 1500
    # Mesmo formato da lista de casas: número em algarismo, não por extenso.
    assert 'Rua 12' in vias['nomes'] and 'Rua 26' in vias['nomes'] and 'Rua Doze' not in vias['nomes']
    assert vias['linhas']
    for indice, linha in vias['linhas']:
        assert 0 <= indice < len(vias['nomes']) and len(linha) >= 2
        assert all(-48.2 < x < -47.6 and -21.0 < y < -20.4 for x, y in linha)
    assert servico.nome_de_rua('Rua  Vinte e Seis') == 'Rua 26' and servico.nome_de_rua('Avenida do Café') == 'Avenida do Café'
    for x, y, giro, indice in vias['pontos']:
        # Dentro do município, texto nunca de cabeça para baixo, nome existente.
        assert -48.2 < x < -47.6 and -21.0 < y < -20.4 and -90 <= giro <= 90 and 0 <= indice < len(vias['nomes'])
    # Rua comprida tem o nome repetido ao longo dela; via que ainda não existe fica de fora.
    por_nome = {}
    for _x, _y, _giro, indice in vias['pontos']:
        por_nome[vias['nomes'][indice]] = por_nome.get(vias['nomes'][indice], 0) + 1
    assert por_nome['Rua 12'] >= 5 and min(por_nome.values()) >= 1
    from services import entomologia_atlas_editor as editor
    propostas = {servico.nome_de_rua(f['properties']['name']) for f in editor.references()['features']
                 if f['properties'].get('category') == 'proposed'}
    construidas = {servico.nome_de_rua(f['properties']['name']) for f in editor.references()['features']
                   if f['geometry']['type'] == 'LineString' and f['properties'].get('category') != 'proposed'}
    assert not (propostas - construidas) & set(vias['nomes'])


def test_base_responde_304_quando_nao_mudou(client, base):
    entrar(client, conta('admin@example.test', role='admin'))
    primeira = client.get(RAIZ + '/base.json', **HTTPS)
    assert primeira.status_code == 200 and primeira.json['versao']
    assert client.get(RAIZ + '/base.json', headers={'If-None-Match': primeira.headers['ETag']}, **HTTPS).status_code == 304


# ---------------------------------------------------------------------------
# Acesso
# ---------------------------------------------------------------------------

def test_equipe_abre_e_registra_sem_ver_o_resto_do_sfa(client, restrito, base):
    membro = agente()
    entrar(client, membro)
    pagina = client.get(RAIZ, **HTTPS)
    assert pagina.status_code == 200 and pagina.headers['Cache-Control'] == 'private, no-store'
    html = pagina.get_data(as_text=True)
    assert 'id="cac-mapa"' in html and '"registra": true' in html and 'Ana Agente' in html
    assert client.get(RAIZ + '/estado', **HTTPS).json['registra'] is True
    assert enviar(client, visita(base['a'])).status_code == 200
    for rota in ('/sfa/', '/sfa/pacientes'):
        assert client.get(rota, **HTTPS).status_code in (403, 404), rota


def test_sem_conta_ou_sem_papel_nao_entra_nem_grava(client, restrito, base):
    for rota in ('', '/base.json', '/estado', '/visitas.csv', '/boletim.csv'):
        anonimo = client.get(RAIZ + rota, **HTTPS)
        assert anonimo.status_code == 302 and '/login' in anonimo.headers['Location'], rota
    assert enviar(client, visita(base['a'])).status_code in (302, 401, 403, 404)
    entrar(client, conta('tutor@example.test'))
    assert client.get(RAIZ, **HTTPS).status_code in (403, 404)
    assert enviar(client, visita(base['a'])).status_code in (403, 404)
    assert planejar(client, 'planejar', [base['a']]).status_code in (403, 404)
    assert Visita.query.count() == 0 and Plano.query.count() == 0


def test_admin_exclui_apenas_os_registros_conferidos_de_um_quarteirao_e_data(client, base):
    anterior = (hoje_local() - timedelta(days=1)).isoformat()
    hoje = hoje_local().isoformat()
    rota = RAIZ + '/excluir-testes'
    parametros = {'bloco': base['a']}
    membro = agente()
    entrar(client, membro)
    assert planejar(client, 'planejar', [base['a']], data=hoje, responsavel_id=membro.id).status_code == 200
    teste = visita(base['a'], uuid='visita-teste-1')
    assert enviar(client, visita(base['a'], data=anterior, uuid='visita-real-1'),
                  teste, visita(base['b'], imovel='1002', uuid='visita-real-2')).json['novas'] == 3
    antes = client.get(RAIZ + '/estado', **HTTPS).json
    assert client.get(rota, query_string=parametros, **HTTPS).status_code in (403, 404)
    assert client.post(rota, json=parametros, **HTTPS).status_code in (403, 404)
    assert '"excluir_testes": ""' in client.get(RAIZ, **HTTPS).get_data(as_text=True)

    admin = conta('admin-exclusao@example.test', role='admin')
    entrar(client, admin)
    previa = client.get(rota, query_string=parametros, **HTTPS).json['dias']
    assert [dia['data'] for dia in previa] == [hoje, anterior]
    assert previa[0]['visitas'] == previa[0]['planos'] == 1 and previa[0]['equipe'] == [membro.name]
    pedido = {**parametros, 'data': hoje, 'conferencia': previa[0]['conferencia']}
    assert client.post(rota, json={**pedido, 'bloco': base['b']}, **HTTPS).status_code == 409
    assert client.post(rota, json={**pedido, 'data': 'data inválida'}, **HTTPS).status_code == 400

    entrar(client, membro)
    outra = visita(base['a'], imovel='1003-frente', uuid='visita-teste-2')
    assert enviar(client, outra).json['novas'] == 1
    entrar(client, admin)
    assert client.post(rota, json=pedido, **HTTPS).status_code == 409
    previa = client.get(rota, query_string=parametros, **HTTPS).json['dias'][0]
    pedido['conferencia'] = previa['conferencia']
    exclusao = client.post(rota, json=pedido, **HTTPS)
    assert exclusao.status_code == 200 and exclusao.json['excluidos']['visitas'] == 2
    assert client.post(rota, json=pedido, **HTTPS).status_code == 409

    estado = client.get(RAIZ + '/estado', query_string={'desde': antes['cursor'], 'revisao': antes['revisao']},
                        **HTTPS).json
    assert estado['parcial'] is False and estado['revisao'] == antes['revisao'] + 2
    assert {v['u'] for v in estado['visitas']} == {'visita-real-1', 'visita-real-2'}
    assert all(p['b'] != base['a'] or p['d'] != hoje for p in estado['planos'])
    assert {v['u'] for v in client.get(RAIZ + '/historico?imovel=1001', **HTTPS).json['visitas']} == {'visita-real-1'}
    relatorio = client.get(RAIZ + '/relatorio.json', query_string={'inicio': hoje, 'fim': hoje}, **HTTPS).json
    assert [q['bloco'] for q in relatorio['dias'][0]['quarteiroes']] == [base['b']]
    assert SfaAuditoria.query.filter_by(funcao='casa_a_casa_excluir_testes').count() == 1

    entrar(client, membro)
    reenvio = enviar(client, teste, outra).json
    assert reenvio['novas'] == 0 and set(reenvio['aceitas']) == {'visita-teste-1', 'visita-teste-2'}
    assert {b['id'] for b in client.get(RAIZ + '/base.json', **HTTPS).json['blocos']} >= set(base.values())


def test_token_interno_le_mas_nao_grava(client, restrito, base, monkeypatch):
    monkeypatch.setenv('SFA_ADMIN_TOKEN', 'token-de-teste')
    assert client.get(RAIZ + '?token=token-de-teste', **HTTPS).status_code == 200
    estado = client.get(RAIZ + '/estado?token=token-de-teste', **HTTPS)
    assert estado.status_code == 200 and estado.json['registra'] is False
    resposta = client.post(RAIZ + '/visitas?token=token-de-teste', json={'visitas': [visita(base['a'])]}, **HTTPS)
    assert resposta.status_code in (302, 401, 403, 404) and Visita.query.count() == 0


# ---------------------------------------------------------------------------
# Plano do dia
# ---------------------------------------------------------------------------

def test_plano_desatualizado_nao_sobrescreve_o_lote(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia')
    entrar(client, ana)
    resposta = planejar(client, 'planejar', [base['a']], responsavel_id=ana.id)
    antigo = resposta.json['planos'][0]
    esperado = [{k: antigo[k] for k in ('b', 'id', 'ri', 'c', 'v')}, {'b': base['b']}]
    planejar(client, 'planejar', [base['a']], responsavel_id=bia.id)
    conflito = planejar(client, 'planejar', [base['a'], base['b']], responsavel_id=ana.id, esperado=esperado)
    assert conflito.status_code == 409
    assert Plano.query.count() == 1
    assert Plano.query.one().responsavel_id == bia.id


def test_reagendamento_move_sem_duplicar_e_preserva_visitas(client, base):
    ana = agente()
    entrar(client, ana)
    hoje = hoje_local()
    origem, destino = (hoje + timedelta(days=1)).isoformat(), (hoje + timedelta(days=4)).isoformat()
    resposta = planejar(client, 'planejar', [base['a'], base['b']], data=origem, responsavel_id=ana.id)
    esperado = [{k: p[k] for k in ('b', 'id', 'ri', 'c', 'v')} for p in resposta.json['planos']]
    movido = planejar(client, 'reagendar', [base['a'], base['b']], origem=origem, data=destino, responsavel_id=ana.id, esperado=esperado)
    assert movido.status_code == 200 and movido.json['feitos'] == 2
    assert Plano.query.count() == 2
    assert all(p.data.isoformat() == destino for p in Plano.query.all())
    # O lote inteiro é preservado se um dos destinos já estiver ocupado.
    planejar(client, 'planejar', [base['b']], data=origem)
    bloqueado = planejar(client, 'reagendar', [base['a'], base['b']], origem=destino, data=origem)
    assert bloqueado.status_code == 409
    assert Plano.query.filter_by(bloco=base['a']).one().data.isoformat() == destino
    planejar(client, 'planejar', [base['a']], data=hoje.isoformat())
    enviar(client, visita(base['a']))
    assert planejar(client, 'reagendar', [base['a']], origem=hoje.isoformat(), data=origem).status_code == 400
    assert Visita.query.count() == 1


def test_reagendamento_valida_equipe_e_datas(client, base):
    ana = agente()
    entrar(client, ana)
    hoje = hoje_local().isoformat()
    planejar(client, 'planejar', [base['a']], data=hoje)
    for dados in ({'data': hoje}, {'data': '1900-01-01'}, {'data': '2100-01-01'},
                  {'data': (hoje_local() + timedelta(days=1)).isoformat(), 'responsavel_id': 999999}):
        assert planejar(client, 'reagendar', [base['a']], origem=hoje, **dados).status_code == 400
    assert Plano.query.count() == 1 and Plano.query.one().data.isoformat() == hoje


def test_plano_recupera_csrf_json_com_token_atualizado(client, base, app):
    app.config['WTF_CSRF_ENABLED'] = True
    ana = agente()
    entrar(client, ana)
    dados = {'acao': 'planejar', 'blocos': [base['a']], 'responsavel_id': ana.id,
             'esperado': [{'b': base['a']}]}
    pagina = client.get(RAIZ, **HTTPS).get_data(as_text=True)
    assert 'casa_a_casa.js?v=20261202-tipos-unicos' in pagina
    rejeitada = client.post(RAIZ + '/plano', json=dados,
                           headers={'Accept': 'application/json', 'X-CSRFToken': 'vencido'}, **HTTPS)
    assert rejeitada.status_code == 400 and rejeitada.is_json
    assert rejeitada.json['errors']['csrf_token']
    assert Plano.query.count() == 0
    token = client.get(RAIZ + '/estado', headers={'Accept': 'application/json'}, **HTTPS).json['csrf']
    # A tela usa no-referrer. HTTPS exige também a origem do envio; o fetch
    # a fornece com referrerPolicy=same-origin sem abrir essa informação a terceiros.
    sem_origem = client.post(RAIZ + '/plano', json=dados,
                            headers={'Accept': 'application/json', 'X-CSRFToken': token}, **HTTPS)
    assert sem_origem.status_code == 400 and Plano.query.count() == 0
    salva = client.post(RAIZ + '/plano', json=dados,
                        headers={'Accept': 'application/json', 'X-CSRFToken': token,
                                 'Referer': 'https://localhost' + RAIZ}, **HTTPS)
    assert salva.status_code == 200 and salva.json['feitos'] == 1
    assert Plano.query.count() == 1

def test_escritorio_planeja_troca_responsavel_e_tira_do_plano(client, base):
    coordenadora, ana = agente('coord@example.test', 'Carla Coordenadora'), agente('ana@example.test', 'Ana Agente')
    entrar(client, coordenadora)
    hoje = hoje_local()

    resposta = planejar(client, 'planejar', [base['a'], base['b'], 'nao-existe'], responsavel_id=ana.id)
    assert resposta.status_code == 200 and resposta.json['feitos'] == 2
    planos = {p['b']: p for p in resposta.json['planos']}
    assert planos[base['a']]['r'] == 'Ana Agente' and planos[base['a']]['d'] == hoje.isoformat() and planos[base['a']]['c'] is None

    planejar(client, 'planejar', [base['a']])                      # de novo, sem responsável: troca, não duplica
    assert Plano.query.count() == 2 and Plano.query.filter_by(bloco=base['a']).one().responsavel is None
    amanha = (hoje + timedelta(days=1)).isoformat()
    assert planejar(client, 'planejar', [base['b']], data=amanha).json['feitos'] == 1
    assert Plano.query.filter_by(bloco=base['b']).count() == 2

    assert planejar(client, 'remover', [base['b']], data=amanha).json['feitos'] == 1
    assert planejar(client, 'planejar', [base['a']], data=(hoje - timedelta(days=1)).isoformat()).status_code == 400
    assert planejar(client, 'planejar', [base['a']], responsavel_id=999999).status_code == 400
    assert planejar(client, 'inventar', [base['a']]).status_code == 400
    assert planejar(client, 'planejar', []).status_code == 400
    assert SfaAuditoria.query.filter(SfaAuditoria.funcao.like('casa_a_casa_%')).count() == 4


def test_quarteirao_com_visita_nao_sai_do_plano_e_pode_ser_concluido_e_reaberto(client, base):
    ana = agente()
    entrar(client, ana)
    planejar(client, 'planejar', [base['a']], responsavel_id=ana.id)
    enviar(client, visita(base['a']))
    assert planejar(client, 'remover', [base['a']]).json['feitos'] == 0 and Plano.query.count() == 1

    concluido = planejar(client, 'concluir', [base['a']])
    plano = Plano.query.one()
    assert concluido.json['feitos'] == 1 and plano.concluido_em and plano.concluido_por == 'Ana Agente'
    eu = next(a for a in concluido.json['agentes'] if a['id'] == ana.id)
    assert (eu['visitas'], eu['hoje'], eu['quarteiroes'], eu['quarteiroes_hoje']) == (1, 1, 1, 1)
    assert planejar(client, 'concluir', [base['a']]).json['feitos'] == 0          # já concluído hoje
    assert planejar(client, 'reabrir', [base['a']]).json['feitos'] == 1 and Plano.query.one().concluido_em is None

    # Concluir quarteirão que nunca entrou no plano cria a linha já concluída.
    assert planejar(client, 'concluir', [base['b']]).json['feitos'] == 1
    assert Plano.query.filter_by(bloco=base['b']).one().concluido_por_id == ana.id


# ---------------------------------------------------------------------------
# Visitas
# ---------------------------------------------------------------------------

def test_visita_guarda_os_campos_do_boletim_e_reenvio_nao_duplica(client, base):
    ana = agente()
    entrar(client, ana)
    completa = visita(base['a'], recipientes_existentes=4, recipientes_agua=2, recipientes_larva=1, tubitos=2,
                      controle_mecanico=True, tratamento_focal=True, observacao=' Caixa d’água vedada ',
                      lat=-20.72, lng=-47.88, agente='Outra Pessoa')
    resposta = enviar(client, completa)
    assert resposta.json == {'ok': True, 'aceitas': ['visita-0001'], 'recusadas': [], 'novas': 1}
    v = Visita.query.one()
    assert (v.situacao, v.recipientes_existentes, v.recipientes_agua, v.recipientes_larva, v.tubitos) == ('TRABALHADO', 4, 2, 1, 2)
    assert (v.larvas_encontradas, v.controle_mecanico, v.controle_alternativo, v.tratamento_focal) == (True, True, False, True)
    assert (v.agente_id, v.agente, v.observacao, v.data_visita) == (ana.id, 'Ana Agente', 'Caixa d’água vedada', hoje_local())
    # Registrar em quarteirão fora do plano cria a linha dele.
    plano = Plano.query.one()
    assert (plano.bloco, plano.responsavel_id, plano.concluido_em) == (base['a'], ana.id, None)

    assert enviar(client, completa).json['novas'] == 0 and Visita.query.count() == 1 and Plano.query.count() == 1


def test_sem_inspecao_zera_recipientes_e_contagens_ficam_coerentes(client, base):
    entrar(client, agente())
    enviar(client,
           visita(base['a'], '1002', 'FECHADO', 'visita-0002', recipientes_existentes=9, tubitos=3, larvas=True, controle_mecanico=True),
           visita(base['a'], '1003-abc', 'PARCIAL', 'visita-0003', recipientes_existentes=1, recipientes_agua=0, recipientes_larva=3))
    fechado, parcial = Visita.query.order_by(Visita.id).all()
    assert (fechado.recipientes_existentes, fechado.tubitos, fechado.larvas_encontradas, fechado.controle_mecanico) == (0, 0, False, False)
    # existentes >= com água >= com larva, e recipiente com larva marca o imóvel.
    assert (parcial.recipientes_existentes, parcial.recipientes_agua, parcial.recipientes_larva, parcial.larvas_encontradas) == (3, 3, 3, True)


def test_recipientes_por_tipo_da_ficha_do_sisaweb(client, base):
    entrar(client, agente())
    tipos = [{'t': 30, 'e': 1}, {'t': 12, 'e': 2, 'a': 1, 'l': 1}, {'t': 12, 'e': 1}, {'t': 5, 'e': 0}]
    resposta = enviar(client,
                      visita(base['a'], '1001', 'TRABALHADO', 'visita-t1', recipientes_existentes=9, recipientes=tipos),
                      visita(base['a'], '1002', 'FECHADO', 'visita-t2', recipientes=tipos),
                      visita(base['a'], '1003-abc', 'TRABALHADO', 'visita-t3', recipientes=[{'t': 41, 'e': 1}]))
    assert resposta.json['aceitas'] == ['visita-t1', 'visita-t2']
    assert resposta.json['recusadas'] == [{'uuid': 'visita-t3', 'motivo': 'Tipo de recipiente inválido.'}]
    trabalhado, fechado = Visita.query.order_by(Visita.id).all()
    # Com tipo anotado, os totais do boletim são a soma dos tipos; um registro por tipo.
    assert (trabalhado.recipientes_existentes, trabalhado.recipientes_agua, trabalhado.recipientes_larva,
            trabalhado.larvas_encontradas) == (4, 1, 1, True)
    assert servico.recipientes_da_visita(trabalhado) == [{'t': 12, 'e': 3, 'a': 1, 'l': 1}, {'t': 30, 'e': 1, 'a': 0, 'l': 0}]
    assert fechado.recipientes_json is None and fechado.recipientes_existentes == 0

    estado = client.get(RAIZ + '/estado', **HTTPS).json
    assert next(v for v in estado['visitas'] if v['m'] == '1001')['rt'][0] == {'t': 12, 'e': 3, 'a': 1, 'l': 1}
    linhas = client.get(RAIZ + '/visitas.csv', **HTTPS).get_data(as_text=True).splitlines()
    assert linhas[0].endswith(';TIPOS DE RECIPIENTE')
    assert any(linha.endswith('C12 (3 exist., 1 água, 1 larva) | F30 (1 exist.)') for linha in linhas)
    planilha = client.get(RAIZ + '/recipientes.csv', **HTTPS)
    assert planilha.status_code == 200 and 'attachment' in planilha.headers['Content-Disposition']
    cabecalho, *corpo = planilha.get_data(as_text=True).lstrip('\ufeff').splitlines()
    assert cabecalho == ('DATA;SETOR;QUARTEIRAO;GRUPO;TIPO;RECIPIENTE;IMOVEIS;REC. EXIST.;REC. AGUA;REC. LARVA;'
                         'MECANICO;ALTERNATIVO;FOCAL NATULAR;FOCAL VECTOBAC')
    assert [linha.split(';')[3:10] for linha in corpo] == [['C', '12', 'Lata, frasco, plástico utilizáveis', '1', '3', '1', '1'],
                                                           ['F', '30', 'Lata, frasco, plástico', '1', '1', '0', '0']]


def test_tela_traz_os_40_tipos_de_recipiente_e_a_equipe(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    import json
    import re
    html = client.get(RAIZ, **HTTPS).get_data(as_text=True)
    config = json.loads(re.search(r'id="cac-config">(.*?)</script>', html, re.S).group(1))
    assert {pessoa['nome'] for pessoa in config['equipe']} == {'Ana Agente', 'Bia Agente'}
    assert config['recipientes'][0] == {'g': 'A', 'nome': 'Depósito elevado', 'tipos': [[1, 'Ligado à rede'], [2, 'Não ligado à rede']]}
    assert config['recipientes'][-1]['tipos'][1] == [39, 'Bromélias'] and config['urls']['recipientes_csv']
    assert sorted(servico.TIPOS_RECIPIENTE) == list(range(1, 41))
    assert [grupo['g'] for grupo in servico.grupos_recipiente()] == list('ABCDEFG')
    # O plano do dia aceita qualquer pessoa da equipe e troca o responsável com outro clique.
    assert planejar(client, 'planejar', [base['a']], responsavel_id=bia.id).json['feitos'] == 1
    assert planejar(client, 'planejar', [base['a']], responsavel_id=ana.id).json['planos'][0]['ri'] == ana.id


def test_lote_aceita_as_boas_e_explica_as_recusadas(client, base):
    entrar(client, agente())
    antiga = (hoje_local() - timedelta(days=servico.JANELA_DIAS + 5)).isoformat()
    resposta = enviar(client,
                      visita(base['a'], uuid='visita-boa-1'),
                      visita('quarteirao-inventado', uuid='visita-ruim-1'),
                      visita(base['a'], situacao='ABERTA', uuid='visita-ruim-2'),
                      visita(base['a'], uuid='visita-ruim-3', data=antiga),
                      visita(base['a'], uuid='visita-ruim-4', recipientes_existentes='muitos'),
                      visita(base['a'], uuid='x'))
    assert resposta.status_code == 200 and resposta.json['aceitas'] == ['visita-boa-1']
    motivos = {r['uuid']: r['motivo'] for r in resposta.json['recusadas']}
    assert motivos['visita-ruim-1'] == 'Quarteirão desconhecido.' and 'Situação' in motivos['visita-ruim-2']
    assert 'Data' in motivos['visita-ruim-3'] and 'recipientes existentes' in motivos['visita-ruim-4'] and 'x' in motivos
    assert Visita.query.count() == 1
    assert enviar(client).status_code == 400
    assert client.post(RAIZ + '/visitas', json={'visitas': [visita(base['a'])] * 301}, **HTTPS).status_code == 400


def test_recuperar_pendencia_fica_marcado(client, base):
    entrar(client, agente())
    enviar(client, visita(base['a'], situacao='FECHADO', uuid='visita-ida'))
    enviar(client, visita(base['a'], situacao='TRABALHADO', uuid='visita-volta'),
           visita(base['a'], '1002', 'TRABALHADO', 'visita-outra'))
    marcas = {v.uuid_local: v.recuperacao for v in Visita.query.all()}
    assert marcas == {'visita-ida': False, 'visita-volta': True, 'visita-outra': False}


# ---------------------------------------------------------------------------
# Ao vivo e exportação
# ---------------------------------------------------------------------------

def test_estado_traz_a_ultima_visita_de_cada_imovel_e_depois_so_as_novas(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    enviar(client, visita(base['a'], situacao='FECHADO', uuid='visita-ana-1'), visita(base['a'], uuid='visita-ana-2'))
    inicial = client.get(RAIZ + '/estado', **HTTPS).json
    assert inicial['parcial'] is False and inicial['hoje'] == hoje_local().isoformat() and inicial['csrf']
    assert [(v['u'], v['s'], v['rc']) for v in inicial['visitas']] == [('visita-ana-2', 'TRABALHADO', 1)]
    assert inicial['visitas'][0]['a'] == 'Ana Agente' and inicial['visitas'][0]['m'] == '1001'

    entrar(client, bia)
    enviar(client, visita(base['a'], '1002', 'RECUSA', 'visita-bia-1'))
    entrar(client, ana)
    depois = client.get(f"{RAIZ}/estado?desde={inicial['cursor']}", **HTTPS).json
    assert depois['parcial'] is True and [v['u'] for v in depois['visitas']] == ['visita-bia-1']
    assert depois['cursor'] > inicial['cursor'] and len(depois['planos']) == 1
    assert [(a['nome'], a['hoje'], a['recuperadas']) for a in depois['agentes']] == [('Ana Agente', 2, 1), ('Bia Agente', 1, 0)]
    assert client.get(f"{RAIZ}/estado?desde={depois['cursor']}", **HTTPS).json['visitas'] == []


def test_historico_traz_todas_as_visitas_do_imovel_inclusive_fora_da_janela(client, restrito, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    enviar(client, visita(base['a'], situacao='FECHADO', uuid='visita-ana-1'), visita(base['a'], uuid='visita-ana-2'),
           visita(base['a'], '1002', 'RECUSA', 'visita-outro-imovel'))
    entrar(client, bia)
    enviar(client, visita(base['a'], situacao='RECUSA', uuid='visita-bia-1'))
    # Visita antiga, fora da janela do mapa: some do estado, mas fica no histórico.
    antiga = Visita.query.filter_by(uuid_local='visita-ana-1').one()
    antiga.data_visita = hoje_local() - timedelta(days=servico.JANELA_DIAS + 30)
    db.session.commit()

    resposta = client.get(RAIZ + '/historico?imovel=1001', **HTTPS)
    assert resposta.status_code == 200 and resposta.headers['Cache-Control'] == 'private, no-store'
    dados = resposta.json
    assert dados['imovel'] == '1001' and dados['mais'] is False
    assert [(v['u'], v['s'], v['a']) for v in dados['visitas']] == [
        ('visita-bia-1', 'RECUSA', 'Bia Agente'), ('visita-ana-2', 'TRABALHADO', 'Ana Agente'), ('visita-ana-1', 'FECHADO', 'Ana Agente')]
    assert 'visita-ana-1' not in [v['u'] for v in client.get(RAIZ + '/estado', **HTTPS).json['visitas']]
    assert client.get(RAIZ + '/historico?imovel=sem-visita', **HTTPS).json['visitas'] == []
    assert client.get(RAIZ + '/historico', **HTTPS).status_code == 400
    assert client.get(RAIZ + '/historico?imovel=' + 'x' * 81, **HTTPS).status_code == 400
    assert [v['u'] for v in servico.historico('1001', limite=2)['visitas']] == ['visita-bia-1', 'visita-ana-2']
    assert servico.historico('1001', limite=2)['mais'] is True

    # Sem conta, não lê o histórico.
    client.get('/logout', **HTTPS)
    with client.session_transaction() as session:
        session.clear()
    anonimo = client.get(RAIZ + '/historico?imovel=1001', **HTTPS)
    assert anonimo.status_code == 302 and '/login' in anonimo.headers['Location']


def test_boletim_usa_as_colunas_do_arquivo_oficial(client, base):
    entrar(client, agente())
    enviar(client,
           visita(base['a'], '1001', 'FECHADO', 'visita-b1'),
           visita(base['a'], '1001', 'TRABALHADO', 'visita-b2', recipientes_existentes=5, recipientes_agua=2, recipientes_larva=1, controle_mecanico=True),
           visita(base['a'], '1002', 'RECUSA', 'visita-b3'),
           visita(base['a'], '1003-abc', 'TRABALHADO', 'visita-b4', recipientes_existentes=2, tratamento_focal=True))
    hoje = hoje_local()
    (linha,) = servico.boletim(hoje, hoje)
    # Vale a última visita de cada imóvel no dia: o 1001 conta como trabalhado, não como fechado.
    assert (linha['IM TRAB'], linha['IM FECH'], linha['IM RECUSA'], linha['IM. LARVA']) == (2, 0, 1, 1)
    assert (linha['REC. EXIST.'], linha['REC. AGUA'], linha['REC. LARVA'], linha['IM MECANICO'], linha['IM FOCAL']) == (7, 2, 1, 1, 1)
    from scripts.import_entomologia import METRICS
    assert set(servico.COLUNAS_BOLETIM) <= set(METRICS.values())

    planilha = client.get(RAIZ + '/boletim.csv', **HTTPS)
    assert planilha.status_code == 200 and 'attachment' in planilha.headers['Content-Disposition']
    texto = planilha.get_data(as_text=True)
    assert texto.splitlines()[0].lstrip('﻿').startswith('DATA;SETOR;QUARTEIRAO;IM TRAB;IM FECH') and len(texto.splitlines()) == 2
    visitas = client.get(RAIZ + '/visitas.csv', **HTTPS).get_data(as_text=True).splitlines()
    assert len(visitas) == 5 and 'Trabalhado' in visitas[2] and 'Ana Agente' in visitas[1]
    # Texto digitado na rua não vira fórmula na planilha.
    enviar(client, visita(base['a'], '1002', 'FECHADO', 'visita-b5', observacao='=SOMA(A1:A9)'))
    assert ";'=SOMA(A1:A9)" in client.get(RAIZ + '/visitas.csv', **HTTPS).get_data(as_text=True)
    assert client.get(RAIZ + '/boletim.csv?inicio=2026-13-40', **HTTPS).status_code == 400


def test_pagina_inicial_e_aba_levam_ao_casa_a_casa(client, base):
    entrar(client, agente())
    assert '/sfa/entomologia/casa-a-casa' in client.get('/', **HTTPS).get_data(as_text=True)
    painel = client.get('/sfa/entomologia', **HTTPS).get_data(as_text=True)
    assert 'Abrir o Casa a Casa' in painel and 'sfa_fieldwork' not in painel


# ---------------------------------------------------------------------------
# Quarteirão dividido em L, atividade, focal, imóveis de campo, relatório e equipe
# ---------------------------------------------------------------------------

def test_dividir_direto_da_selecao_preserva_atividade_e_detecta_agenda_alterada(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    divisao = [{'parte': 'NE', 'responsavel_id': ana.id}, {'parte': 'SO', 'responsavel_id': bia.id}]
    resposta = planejar(client, 'dividir', [base['a']], divisao=divisao,
                        atividade='ADL', esperado=[{'b': base['a']}])
    assert resposta.status_code == 200, resposta.json
    assert {p.atividade for p in Plano.query.filter_by(bloco=base['a']).all()} == {'ADL'}
    # A fotografia de antes da abertura da janela não pode sobrescrever uma agenda nova.
    assert planejar(client, 'dividir', [base['a']], divisao=divisao,
                    esperado=[{'b': base['a']}]).status_code == 409
    foto = [{k: p[k] for k in ('b', 'id', 'ri', 'c', 'v', 'pt')} for p in resposta.json['planos'] if p['b'] == base['a']]
    nova = [{'parte': 'NO', 'responsavel_id': bia.id}, {'parte': 'SE', 'responsavel_id': ana.id}]
    resposta = planejar(client, 'dividir', [base['a']], divisao=nova, atividade='VI_ROTINA', esperado=foto)
    assert resposta.status_code == 200, resposta.json
    linhas = Plano.query.filter_by(bloco=base['a']).all()
    assert {(p.parte, p.responsavel_id) for p in linhas} == {('NO', bia.id), ('SE', ana.id)}
    assert {p.atividade for p in linhas} == {'ADL'}


def test_quarteirao_dividido_em_dois_ls_e_juntado_de_novo(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    hoje = hoje_local().isoformat()
    planejar(client, 'planejar', [base['a']], responsavel_id=ana.id, atividade='VI_ROTINA')
    divisao = [{'parte': 'NE', 'responsavel_id': ana.id}, {'parte': 'SO', 'responsavel_id': bia.id}]
    resposta = planejar(client, 'dividir', [base['a']], data=hoje, divisao=divisao)
    assert resposta.status_code == 200, resposta.json
    linhas = {p.parte: p for p in Plano.query.filter_by(bloco=base['a']).all()}
    assert set(linhas) == {'NE', 'SO'} and linhas['SO'].responsavel == 'Bia Agente'
    # A atividade escolhida continua nas duas metades.
    assert {p.atividade for p in linhas.values()} == {'VI_ROTINA'}
    assert {(p['pt'], p['r']) for p in resposta.json['planos']} == {('NE', 'Ana Agente'), ('SO', 'Bia Agente')}
    # Ls que não são opostos não valem.
    ruim = [{'parte': 'NE', 'responsavel_id': ana.id}, {'parte': 'NO', 'responsavel_id': bia.id}]
    assert planejar(client, 'dividir', [base['a']], data=hoje, divisao=ruim).status_code == 400

    # Quem tem um L conclui só o seu; o quarteirão segue aberto para a outra pessoa.
    assert planejar(client, 'concluir', [base['a']]).json['feitos'] == 1
    linhas = {p.parte: p for p in Plano.query.filter_by(bloco=base['a']).all()}
    assert linhas['NE'].concluido_em is not None and linhas['SO'].concluido_em is None
    assert planejar(client, 'unir', [base['a']], data=hoje, responsavel_id=ana.id).status_code == 400
    assert planejar(client, 'reabrir', [base['a']]).json['feitos'] == 0      # ainda há L em aberto

    entrar(client, bia)
    assert planejar(client, 'concluir', [base['a']]).json['feitos'] == 1
    assert Plano.query.filter(Plano.bloco == base['a'], Plano.concluido_em.is_(None)).count() == 0
    assert planejar(client, 'reabrir', [base['a']]).json['feitos'] == 1
    assert Plano.query.filter(Plano.bloco == base['a'], Plano.concluido_em.is_(None)).count() == 2

    # Juntar volta a um quarteirão inteiro; planejar de novo também.
    assert planejar(client, 'unir', [base['a']], data=hoje, responsavel_id=bia.id).json['feitos'] == 1
    (linha,) = Plano.query.filter_by(bloco=base['a']).all()
    assert (linha.parte, linha.responsavel) == ('', 'Bia Agente')


def test_conferencia_do_plano_ve_as_duas_metades(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    amanha = (hoje_local() + timedelta(days=1)).isoformat()
    planejar(client, 'planejar', [base['a']], data=amanha, responsavel_id=ana.id)
    divisao = [{'parte': 'NO', 'responsavel_id': ana.id}, {'parte': 'SE', 'responsavel_id': bia.id}]
    planos = planejar(client, 'dividir', [base['a']], data=amanha, divisao=divisao).json['planos']
    foto = [{k: p[k] for k in ('b', 'id', 'ri', 'c', 'v', 'pt')} for p in planos if p['b'] == base['a']]
    assert len(foto) == 2
    # Fotografia com só uma metade: conflito, nada muda.
    assert planejar(client, 'planejar', [base['a']], data=amanha, responsavel_id=ana.id, esperado=foto[:1]).status_code == 409
    # Com as duas, planejar para uma pessoa junta o quarteirão.
    assert planejar(client, 'planejar', [base['a']], data=amanha, responsavel_id=ana.id, esperado=foto).status_code == 200
    assert [(p.parte, p.responsavel) for p in Plano.query.filter_by(bloco=base['a']).all()] == [('', 'Ana Agente')]


def test_atividade_vai_do_plano_para_a_visita_e_valores_desconhecidos_nao_entram(client, base):
    ana = agente()
    entrar(client, ana)
    planejar(client, 'planejar', [base['a']], responsavel_id=ana.id, atividade='ADL')
    planejar(client, 'planejar', [base['b']], responsavel_id=ana.id, atividade='INVENTADA')
    assert Plano.query.filter_by(bloco=base['b']).one().atividade is None
    enviar(client, visita(base['a']), visita(base['a'], '1002', uuid='visita-0002', atividade='CC_PENDENCIA'))
    primeira, segunda = Visita.query.order_by(Visita.id).all()
    assert (primeira.atividade, segunda.atividade) == ('ADL', 'CC_PENDENCIA')
    assert client.get(RAIZ + '/estado', **HTTPS).json['planos'][0]['at'] in ('ADL', '')


def test_focal_com_larvicida_e_controle_em_cada_recipiente(client, base):
    entrar(client, agente())
    linhas = [{'t': 28, 'e': 2, 'a': 2, 'l': 1, 'c': 'F', 'p': 'vectobac'},
              {'t': 30, 'e': 3, 'c': 'M'},
              {'t': 28, 'e': 1, 'c': 'M'}]
    resposta = enviar(client,
                      visita(base['a'], '1001', uuid='visita-f1', recipientes=linhas),
                      visita(base['a'], '1002', uuid='visita-f2', tratamento_focal=True, focal_produto=['NATULAR']),
                      visita(base['a'], '1003-abc', uuid='visita-f3', recipientes=[{'t': 5, 'e': 1, 'c': 'F', 'p': 'ABATE'}]),
                      visita(base['a'], '1003-def', uuid='visita-f4', recipientes=[{'t': 5, 'e': 1, 'c': 'X'}]))
    assert resposta.json['aceitas'] == ['visita-f1', 'visita-f2']
    assert {r['motivo'] for r in resposta.json['recusadas']} == {'Produto do tratamento focal inválido.',
                                                                'Controle do recipiente inválido.'}
    por_tipo, so_focal = Visita.query.order_by(Visita.id).all()
    # O controle anotado em cada recipiente vale para o imóvel; o mesmo tipo com controles diferentes fica em linhas separadas.
    assert (por_tipo.controle_mecanico, por_tipo.controle_alternativo, por_tipo.tratamento_focal) == (True, False, True)
    assert por_tipo.focal_produto == 'VECTOBAC' and por_tipo.recipientes_existentes == 6
    assert servico.recipientes_da_visita(por_tipo) == [
        {'t': 28, 'e': 2, 'a': 2, 'l': 1, 'c': 'F', 'p': 'VECTOBAC'}, {'t': 28, 'e': 1, 'a': 0, 'l': 0, 'c': 'M'},
        {'t': 30, 'e': 3, 'a': 0, 'l': 0, 'c': 'M'}]
    assert (so_focal.tratamento_focal, so_focal.focal_produto) == (True, 'NATULAR')

    planilha = client.get(RAIZ + '/recipientes.csv', **HTTPS).get_data(as_text=True).lstrip('\ufeff').splitlines()
    pneu = next(linha.split(';') for linha in planilha if ';28;' in linha)
    assert pneu[6:] == ['1', '3', '2', '1', '1', '0', '0', '2']
    visitas_csv = client.get(RAIZ + '/visitas.csv', **HTTPS).get_data(as_text=True)
    assert 'E28 (2 exist., 2 água, 1 larva, focal Vectobac)' in visitas_csv and ';Natular;' in visitas_csv


def test_imovel_acrescentado_em_campo_entra_na_base_para_todos(client, base, monkeypatch):
    from models.entomologia import EntomologiaImovelCampo
    entrar(client, agente())
    antes = servico.base()
    nova = visita(base['a'], 'novo-abc123def456', 'FECHADO', 'visita-n1', logradouro='Rua Um', numero='10A',
                  complemento='fundos', lat=-20.72, lng=-47.88)
    assert enviar(client, nova).json['novas'] == 1
    campo = EntomologiaImovelCampo.query.one()
    assert (campo.imovel, campo.numero, campo.complemento, campo.bloco) == ('novo-abc123def456', '10A', 'fundos', base['a'])
    depois = servico.base()
    assert depois['versao'] != antes['versao']
    casa = next(c for c in depois['imoveis'] if c[0] == 'novo-abc123def456')
    assert depois['blocos'][casa[6]]['id'] == base['a'] and casa[4] == '10A' and depois['ruas'][casa[3]] == 'Rua Um'
    assert servico.indice()['casas'][base['a']] == len([c for c in antes['imoveis'] if c[6] == casa[6]]) + 1
    # Reenviar ou registrar outra visita no mesmo imóvel não duplica.
    enviar(client, dict(nova, uuid='visita-n2', situacao='TRABALHADO'))
    assert EntomologiaImovelCampo.query.count() == 1


def test_relatorio_do_dia_por_quarteirao(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    hoje = hoje_local()
    planejar(client, 'planejar', [base['a'], base['b']], responsavel_id=ana.id, atividade='VI_ROTINA')
    planejar(client, 'dividir', [base['b']], data=hoje.isoformat(),
             divisao=[{'parte': 'NE', 'responsavel_id': ana.id}, {'parte': 'SO', 'responsavel_id': bia.id}])
    enviar(client,
           visita(base['a'], '1001', uuid='visita-r1', recipientes=[{'t': 1, 'e': 2}, {'t': 39, 'e': 1, 'l': 1}], tubitos=1,
                  tratamento_focal=True, focal_produto='NATULAR'),
           visita(base['a'], '1002', 'RECUSA', 'visita-r2'))
    planejar(client, 'concluir', [base['a']])
    resposta = client.get(f"{RAIZ}/relatorio.json?inicio={hoje}&fim={hoje}", **HTTPS)
    assert resposta.status_code == 200 and resposta.headers['Cache-Control'] == 'private, no-store'
    (dia,) = resposta.json['dias']
    assert dia['data'] == hoje.isoformat()
    t = dia['totais']
    assert (t['quarteiroes'], t['concluidos'], t['imoveis'], t['trabalhados'], t['recusas'], t['com_larva']) == (2, 1, 2, 1, 1, 1)
    assert (t['natular'], t['tubitos'], t['agentes']) == (1, 1, ['Ana Agente'])
    a = next(q for q in dia['quarteiroes'] if q['bloco'] == base['a'])
    assert a['grupos']['A'] == 2 and a['grupos']['G'] == 1 and a['atividades'] == ['VI_ROTINA'] and a['concluido']
    assert a['previstos'] == servico.indice()['casas'][base['a']]
    b = next(q for q in dia['quarteiroes'] if q['bloco'] == base['b'])
    assert {(p['responsavel'], p['parte']) for p in b['planos']} == {('Ana Agente', 'NE'), ('Bia Agente', 'SO')}
    assert b['imoveis'] == 0 and not b['concluido']

    planilha = client.get(f"{RAIZ}/relatorio.csv?inicio={hoje}&fim={hoje}", **HTTPS).get_data(as_text=True).splitlines()
    assert planilha[0].lstrip('\ufeff').startswith('DATA;SETOR;QUARTEIRAO;ATIVIDADE;RESPONSAVEIS') and len(planilha) == 3
    assert any('Ana Agente (L Nordeste) + Bia Agente (L Sudoeste)' in linha for linha in planilha)
    longe = (hoje - timedelta(days=90)).isoformat()
    assert client.get(f"{RAIZ}/relatorio.json?inicio={longe}&fim={hoje}", **HTTPS).status_code == 400


def test_historico_do_relatorio_fecha_com_o_relatorio_de_cada_dia(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    hoje = hoje_local()
    ontem, antigo, amanha = hoje - timedelta(days=1), hoje - timedelta(days=400), hoje + timedelta(days=1)
    assert client.get(f"{RAIZ}/relatorio-dias.json", **HTTPS).json == {'dias': []}
    planejar(client, 'planejar', [base['a'], base['b']], responsavel_id=ana.id, atividade='VI_ROTINA')
    planejar(client, 'dividir', [base['b']], data=hoje.isoformat(),
             divisao=[{'parte': 'NE', 'responsavel_id': ana.id}, {'parte': 'SO', 'responsavel_id': bia.id}])
    # A segunda visita do mesmo imóvel no dia substitui a primeira, inclusive a larva.
    enviar(client, visita(base['a'], '1001', uuid='visita-h1', larvas_encontradas=True),
           visita(base['a'], '1001', 'FECHADO', 'visita-h2'),
           visita(base['a'], '1002', uuid='visita-h3', recipientes=[{'t': 1, 'e': 1, 'l': 1}]))
    planejar(client, 'concluir', [base['a']])
    # Só uma das duas metades concluída: o quarteirão dividido continua em aberto.
    Plano.query.filter_by(bloco=base['b'], parte='NE').one().concluido_em = datetime.now(timezone.utc)

    def copiar(original, uuid, dia):
        colunas = {c.name: getattr(original, c.name) for c in Visita.__table__.columns if c.name != 'id'}
        db.session.add(Visita(**{**colunas, 'uuid_local': uuid, 'data_visita': dia}))
    copiar(Visita.query.filter_by(uuid_local='visita-h3').one(), 'visita-h4', ontem)
    copiar(Visita.query.filter_by(uuid_local='visita-h2').one(), 'visita-h5', antigo)
    db.session.add(Plano(bloco=base['a'], setor='1', quarteirao='1', data=amanha, criado_por='Ana Agente'))
    db.session.commit()

    resposta = client.get(f"{RAIZ}/relatorio-dias.json", **HTTPS)
    assert resposta.status_code == 200 and resposta.headers['Cache-Control'] == 'private, no-store'
    dias = resposta.json['dias']
    # Do mais novo ao mais antigo, sem limite de período e sem o que ainda vai acontecer.
    assert [d['data'] for d in dias] == [d.isoformat() for d in (hoje, ontem, antigo)]
    assert dias[0] == {'data': hoje.isoformat(), 'quarteiroes': 2, 'concluidos': 1, 'imoveis': 2, 'com_larva': 1,
                       'agentes': ['Ana Agente']}
    for dia in dias:
        (completo,) = client.get(f"{RAIZ}/relatorio.json?inicio={dia['data']}&fim={dia['data']}", **HTTPS).json['dias']
        assert {chave: completo['totais'][chave] for chave in dia if chave != 'data'} == {
            chave: valor for chave, valor in dia.items() if chave != 'data'}


def test_relatorio_casa_por_casa(client, base):
    ana = agente()
    entrar(client, ana)
    hoje = hoje_local()
    planejar(client, 'planejar', [base['a'], base['b']], responsavel_id=ana.id, atividade='VI_ROTINA')
    enviar(client,
           visita(base['a'], '1001', 'FECHADO', 'visita-c0'),
           visita(base['a'], '1001', uuid='visita-c1', recipientes=[{'t': 1, 'e': 2}, {'t': 39, 'e': 1, 'l': 1}],
                  tubitos=1, tratamento_focal=True, focal_produto='NATULAR', observacao='=portão azul'),
           visita(base['a'], '1002', 'RECUSA', 'visita-c2'),
           # Endereço que não está na base do quarteirão: não pode sumir da lista.
           visita(base['a'], 'fora-da-base', 'DESOCUPADO', 'visita-c3', logradouro='Rua Nova', numero='99'))

    # O relatório de sempre continua sem as casas (leve); elas só vão quando pedidas.
    simples = client.get(f"{RAIZ}/relatorio.json?inicio={hoje}&fim={hoje}", **HTTPS).json
    assert all('casas' not in q for q in simples['dias'][0]['quarteiroes'])

    (dia,) = client.get(f"{RAIZ}/relatorio.json?inicio={hoje}&fim={hoje}&casas=1", **HTTPS).json['dias']
    a = next(q for q in dia['quarteiroes'] if q['bloco'] == base['a'])
    b = next(q for q in dia['quarteiroes'] if q['bloco'] == base['b'])
    assert b['casas'] == []
    ordem = [imovel[0] for imovel in servico.base()['imoveis']]
    assert [casa['imovel'] for casa in a['casas']] == ordem + ['fora-da-base']
    casas = {casa['imovel']: casa for casa in a['casas']}
    # Vale a última visita do dia, com o endereço da base.
    um = casas['1001']
    assert (um['rua'], um['numero'], um['situacao'], um['agente']) == ('Rua Um', '10', 'TRABALHADO', 'Ana Agente')
    assert (um['larva'], um['tubitos'], um['focal'], um['produtos']) == (True, 1, True, 'Natular')
    assert (um['rec_existentes'], um['rec_agua'], um['rec_larva']) == (3, 1, 1) and 'G39' in um['recipientes']
    assert casas['1002']['situacao'] == 'RECUSA' and casas['1003-fundos']['situacao'] == ''
    assert casas['1003-fundos']['complemento'] == 'Fundos'
    assert (casas['fora-da-base']['rua'], casas['fora-da-base']['numero']) == ('Rua Nova', '99')
    # As linhas fecham com os totais do quarteirão.
    visitadas = [casa for casa in a['casas'] if casa['situacao']]
    assert len(visitadas) == a['imoveis'] == 3
    for conta in ('tubitos', 'rec_existentes', 'rec_agua', 'rec_larva'):
        assert sum(casa[conta] for casa in visitadas) == a[conta]

    # Um quarteirão só.
    (dia,) = client.get(f"{RAIZ}/relatorio.json?inicio={hoje}&fim={hoje}&casas=1&bloco={base['a']}", **HTTPS).json['dias']
    assert [q['bloco'] for q in dia['quarteiroes']] == [base['a']] and dia['quarteiroes'][0]['casas'] == a['casas']

    resposta = client.get(f"{RAIZ}/relatorio-casas.csv?inicio={hoje}&fim={hoje}&bloco={base['a']}", **HTTPS)
    assert resposta.status_code == 200 and resposta.headers['Cache-Control'] == 'private, no-store'
    planilha = list(csv.DictReader(io.StringIO(resposta.get_data(as_text=True).lstrip('\ufeff')), delimiter=';'))
    assert [linha['ORDEM'] for linha in planilha] == ['1', '2', '3', '4', '5']
    linha = next(linha for linha in planilha if linha['NUMERO'] == '10')
    assert (linha['SITUACAO'], linha['COM LARVA'], linha['OBSERVACAO']) == ('Trabalhado', 'SIM', "'=portão azul")
    sem = [linha for linha in planilha if linha['SITUACAO'] == 'Sem visita']
    assert len(sem) == 2 and all(linha['REC. EXIST.'] == linha['OBSERVACAO'] == '' for linha in sem)


def test_relatorio_por_casa_nao_abre_para_quem_esta_fora(client, restrito, base):
    hoje = hoje_local()
    sair(client)
    for caminho in ('relatorio.json', 'relatorio-dias.json', 'relatorio-casas.csv'):
        resposta = client.get(f"{RAIZ}/{caminho}?inicio={hoje}&fim={hoje}&casas=1", **HTTPS)
        assert resposta.status_code in (302, 401, 403, 404)


def test_administrador_inclui_trabalhador_pelo_email(client, base):
    admin = conta('chefe@example.test', role='admin', name='Chefe')
    novo = conta('novo@example.test', name='Nova Agente')
    entrar(client, admin)
    resposta = client.post(RAIZ + '/equipe', json={'email': 'NOVO@example.test'}, **HTTPS)
    assert resposta.status_code == 200 and resposta.json['criado'] is True
    assert {p['nome'] for p in resposta.json['equipe']} >= {'Nova Agente', 'Chefe'}
    assert client.post(RAIZ + '/equipe', json={'email': 'novo@example.test'}, **HTTPS).json['criado'] is False
    assert client.post(RAIZ + '/equipe', json={'email': 'ninguem@example.test'}, **HTTPS).status_code == 400
    # Quem é da equipe mas não é administrador não inclui ninguém.
    entrar(client, novo)
    assert client.post(RAIZ + '/equipe', json={'email': 'chefe@example.test'}, **HTTPS).status_code in (403, 404)


# ---------------------------------------------------------------------------
# Moradores do imóvel e solicitações para outros setores
# ---------------------------------------------------------------------------

def test_moradores_vao_com_a_visita_e_so_a_equipe_ve(client, restrito, base, monkeypatch):
    from models.entomologia import EntomologiaImovelMorador as Morador
    ana = agente()
    entrar(client, ana)
    com_moradores = visita(base['a'], uuid='visita-mor-1', moradores=[
        {'u': 'morador-0001', 'nome': '  Maria   da Silva ', 'telefone': '+55 (16) 99999-1234'},
        {'u': 'morador-0002', 'nome': '', 'telefone': '3826-1111'}])
    assert enviar(client, com_moradores).json['aceitas'] == ['visita-mor-1']
    # Reenviar não duplica.
    assert enviar(client, com_moradores).json['aceitas'] == ['visita-mor-1'] and Morador.query.count() == 2
    lista = client.get(RAIZ + '/moradores?imovel=1001', **HTTPS)
    assert lista.status_code == 200 and lista.headers['Cache-Control'] == 'private, no-store'
    assert [(m['u'], m['nome'], m['telefone']) for m in lista.json['moradores']] == [
        ('morador-0001', 'Maria da Silva', '16999991234'), ('morador-0002', '', '38261111')]

    # Corrigir um e tirar o outro, numa nova visita. A remoção apaga nome e telefone.
    enviar(client, visita(base['a'], uuid='visita-mor-2', moradores=[{'u': 'morador-0001', 'nome': 'Maria S.', 'telefone': '16999991234'}],
                          moradores_removidos=['morador-0002']))
    assert [(m['nome'], m['telefone']) for m in client.get(RAIZ + '/moradores?imovel=1001', **HTTPS).json['moradores']] == [('Maria S.', '16999991234')]
    removido = Morador.query.filter_by(uuid_local='morador-0002').one()
    assert (removido.nome, removido.telefone, removido.removido_por) == (None, None, 'Ana Agente') and removido.removido_em
    # Um reenvio antigo do aparelho não traz o removido de volta.
    enviar(client, com_moradores)
    assert len(client.get(RAIZ + '/moradores?imovel=1001', **HTTPS).json['moradores']) == 1

    # Telefone incompleto não derruba a visita: tudo é guardado como foi anotado e volta um aviso para corrigir.
    ruim = enviar(client, visita(base['a'], uuid='visita-mor-3', moradores=[{'u': 'morador-0003', 'nome': 'X', 'telefone': '123'}]))
    assert ruim.json['aceitas'] == ['visita-mor-3'] and ruim.json['recusadas'] == []
    assert [a['uuid'] for a in ruim.json['avisos']] == ['visita-mor-3']
    assert 'Rua Um, 10' in ruim.json['avisos'][0]['motivo'] and 'Telefone de X (123)' in ruim.json['avisos'][0]['motivo']
    assert Morador.query.filter_by(uuid_local='morador-0003').one().telefone == '123'
    # Morador sem identificador válido também fica (com um derivado da visita, que não duplica no reenvio).
    sem_id = visita(base['a'], uuid='visita-mor-4', moradores=[{'u': '!', 'nome': 'Zé', 'telefone': '16999990000'}])
    assert enviar(client, sem_id).json['aceitas'] == ['visita-mor-4']
    assert Morador.query.filter_by(nome='Zé').one().uuid_local == 'visita-mor-4-m0'
    estado = client.get(RAIZ + '/estado', **HTTPS).get_data(as_text=True)
    assert 'Maria' not in estado and '99999' not in estado
    assert client.get(RAIZ + '/moradores', **HTTPS).status_code == 400

    # Sem conta, sem papel ou só com o token interno: não lê.
    entrar(client, conta('tutor@example.test'))
    assert client.get(RAIZ + '/moradores?imovel=1001', **HTTPS).status_code in (403, 404)
    sair(client)
    assert client.get(RAIZ + '/moradores?imovel=1001', **HTTPS).status_code == 302
    monkeypatch.setenv('SFA_ADMIN_TOKEN', 'token-de-teste')
    assert client.get(RAIZ + '/moradores?imovel=1001&token=token-de-teste', **HTTPS).status_code in (302, 401, 403, 404)


def test_folha_de_assinatura_le_so_os_nomes_dos_moradores_e_so_a_equipe(client, restrito, base, monkeypatch):
    """A Folha de Assinatura impressa traz o nome dos moradores de cada casa; telefone nunca vai junto."""
    entrar(client, agente())
    enviar(client, visita(base['a'], uuid='visita-nome-1', moradores=[
        {'u': 'morador-n001', 'nome': 'Bon  Jovi', 'telefone': '16999991234'},
        {'u': 'morador-n002', 'nome': 'Ana Paula', 'telefone': ''},
        {'u': 'morador-n003', 'nome': '', 'telefone': '16999990000'}]))
    url = RAIZ + '/moradores/nomes'
    resposta = client.post(url, json={'imoveis': ['1001', '1002', 'nao-existe']}, **HTTPS)
    assert resposta.status_code == 200 and resposta.headers['Cache-Control'] == 'private, no-store'
    assert resposta.json == {'nomes': {'1001': ['Bon Jovi', 'Ana Paula']}}
    assert '9999' not in resposta.get_data(as_text=True)
    assert client.post(url, json={'imoveis': 'x'}, **HTTPS).status_code == 400
    assert client.post(url, json={'imoveis': ['1'] * 6000}, **HTTPS).status_code == 400

    # Sem conta, sem papel ou só com o token interno: não lê.
    entrar(client, conta('tutor2@example.test'))
    assert client.post(url, json={'imoveis': ['1001']}, **HTTPS).status_code in (403, 404)
    sair(client)
    monkeypatch.setenv('SFA_ADMIN_TOKEN', 'token-de-teste')
    assert client.post(url + '?token=token-de-teste', json={'imoveis': ['1001']}, **HTTPS).status_code in (302, 400, 401, 403, 404)


def _jpeg():
    import io
    from PIL import Image
    saida = io.BytesIO()
    Image.new('RGB', (40, 30), (200, 30, 30)).save(saida, 'JPEG')
    saida.seek(0)
    return saida


def solicitacao(bloco, uuid='solic-0001', **extra):
    return {'uuid': uuid, 'bloco': bloco, 'imovel': '1001', 'logradouro': 'Rua Um', 'numero': '10', 'lat': -20.72,
            'lng': -47.88, 'precisao': 6.4, 'categoria': 'LIXO_ENTULHO', 'destino': 'Obras',
            'descricao': 'Quintal com entulho e pneus acumulando água.', 'horario': '2026-10-28T14:05:00-03:00', **extra}


def enviar_solicitacao(client, dados, foto=True):
    import json
    corpo = {'dados': json.dumps(dados)}
    if foto:
        corpo['foto'] = (_jpeg(), 'foto.jpg', 'image/jpeg')
    return client.post(RAIZ + '/solicitacoes', data=corpo, content_type='multipart/form-data', **HTTPS)


def test_solicitacao_com_foto_e_coordenadas_vira_oficio(client, restrito, base, monkeypatch):
    from models.entomologia import EntomologiaSolicitacao as Solicitacao
    enviadas = []
    monkeypatch.setattr('app.upload_to_s3', lambda arquivo, nome, folder='uploads', **_: enviadas.append((nome, folder))
                        or f'https://bucket.example/{folder}/{nome}')
    ana = agente()
    entrar(client, ana)
    pagina = client.get(RAIZ, **HTTPS).get_data(as_text=True)
    # A lista de tipos é a da Prefeitura integrada; o tipo antigo (LIXO_ENTULHO) segue aceito de aparelhos desatualizados.
    assert 'PISCINA' in pagina and 'Lixo acumulado' in pagina and 'LIXO_ENTULHO' not in pagina and '/solicitacoes' in pagina

    resposta = enviar_solicitacao(client, solicitacao(base['a']))
    assert resposta.status_code == 200 and resposta.json['nova'] is True
    s = Solicitacao.query.one()
    assert (s.categoria, s.destino, s.imovel, s.bloco, s.status, s.agente_id, s.agente) == (
        'LIXO_ENTULHO', 'Obras', '1001', base['a'], 'ABERTA', ana.id, 'Ana Agente')
    assert (s.latitude, s.longitude, s.precisao_m) == (-20.72, -47.88, 6.4)
    assert s.foto_url.startswith('https://bucket.example/entomologia/solicitacoes/') and len(enviadas) == 1
    # Reenvio do aparelho: não grava de novo nem sobe a foto outra vez.
    assert enviar_solicitacao(client, solicitacao(base['a'])).json['nova'] is False
    assert Solicitacao.query.count() == 1 and len(enviadas) == 1
    # Sem foto também vale; dados inválidos são recusados com o motivo.
    assert enviar_solicitacao(client, solicitacao(base['a'], 'solic-0002', categoria='PISCINA'), foto=False).json['ok'] is True
    assert 'tipo do problema' in enviar_solicitacao(client, solicitacao(base['a'], 'solic-0003', categoria='X')).json['erro']
    assert enviar_solicitacao(client, solicitacao(base['a'], 'solic-0004', descricao=''), foto=False).status_code == 400
    assert Solicitacao.query.count() == 2

    lista = client.get(RAIZ + '/solicitacoes', **HTTPS)
    html = lista.get_data(as_text=True)
    assert lista.status_code == 200 and 'Lixo ou entulho acumulado' in html and 'google.com/maps?q=-20.720000,-47.880000' in html
    assert 'name="csrf_token"' in html
    atualizada = client.post(f'{RAIZ}/solicitacoes/{s.id}', json={'status': 'ENCAMINHADA', 'oficio': '123/2026'}, **HTTPS)
    assert atualizada.json['solicitacao']['status'] == 'ENCAMINHADA' and atualizada.json['solicitacao']['oficio'] == '123/2026'
    assert client.post(f'{RAIZ}/solicitacoes/{s.id}', json={'status': 'XYZ'}, **HTTPS).status_code == 400
    assert client.post(f'{RAIZ}/solicitacoes/99999', json={'status': 'RESOLVIDA'}, **HTTPS).status_code == 404
    assert 'Encaminhada' in client.get(RAIZ + '/solicitacoes?status=ENCAMINHADA', **HTTPS).get_data(as_text=True)
    oficio = client.get(f'{RAIZ}/solicitacoes/{s.id}/oficio', **HTTPS).get_data(as_text=True)
    assert 'Ofício nº 123/2026' in oficio and 'Ao setor de <b>Obras</b>' in oficio and s.foto_url in oficio

    # Quem não é da equipe não grava nem muda o andamento.
    entrar(client, conta('tutor@example.test'))
    assert enviar_solicitacao(client, solicitacao(base['a'], 'solic-0009')).status_code in (403, 404)
    assert client.post(f'{RAIZ}/solicitacoes/{s.id}', json={'status': 'RESOLVIDA'}, **HTTPS).status_code in (403, 404)
    sair(client)
    assert enviar_solicitacao(client, solicitacao(base['a'], 'solic-0010')).status_code == 302
    assert Solicitacao.query.count() == 2 and db.session.get(Solicitacao, s.id).status == 'ENCAMINHADA'


def test_foto_da_solicitacao_que_nao_sobe_fica_no_aparelho(client, base, monkeypatch):
    from models.entomologia import EntomologiaSolicitacao as Solicitacao
    monkeypatch.setattr('app.upload_to_s3', lambda *args, **kwargs: None)
    entrar(client, agente())
    resposta = enviar_solicitacao(client, solicitacao(base['a']))
    assert resposta.status_code == 502 and resposta.json['repetir'] is True and Solicitacao.query.count() == 0


def test_tipos_de_problema_criados_pela_equipe(client, restrito, base, monkeypatch):
    import json as json_mod
    from models import User as Conta
    from models.entomologia import EntomologiaSolicitacao as Solicitacao
    from models.limpeza import LimpezaTipo as Tipo
    monkeypatch.setattr('app.upload_to_s3', lambda arquivo, nome, folder='uploads', **_: f'https://bucket.example/{folder}/{nome}')
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    criado = client.post(RAIZ + '/categorias', json={'nome': '  calha   entupida '}, **HTTPS).json['categoria']
    assert criado['nova'] is True and criado['nome'] == 'Calha entupida' and criado['chave'].startswith('U-')
    # Nome repetido (até de um tipo pronto) devolve o que já existe.
    assert client.post(RAIZ + '/categorias', json={'nome': 'CALHA ENTUPIDA'}, **HTTPS).json['categoria']['chave'] == criado['chave']
    assert client.post(RAIZ + '/categorias', json={'nome': 'imóvel abandonado'}, **HTTPS).json['categoria']['chave'] == 'IMOVEL_ABANDONADO'
    assert client.post(RAIZ + '/categorias', json={'nome': 'ab'}, **HTTPS).status_code == 400

    # Na tela: a lista única (a mesma da Prefeitura) em ordem alfabética e "Outro" por último;
    # quem criou pode editar o seu tipo.
    config = json_mod.loads(client.get(RAIZ, **HTTPS).get_data(as_text=True).split('id="cac-config">')[1].split('</script>')[0])
    escolhas = config['categorias_solicitacao']
    chaves = [c['chave'] for c in escolhas]
    assert chaves[-1] == 'outro' and chaves[0] == 'AGUA_PARADA' and 'lixo' in chaves and criado['chave'] in chaves
    nomes = [c['nome'] for c in escolhas[:-1]]
    assert nomes == sorted(nomes, key=lambda n: n.replace('Á', 'A').replace('Ó', 'O').casefold())
    assert [c['chave'] for c in escolhas if c['pode_editar']] == [criado['chave']]
    assert Tipo.query.filter_by(chave=criado['chave']).one().rotulo == 'Calha entupida'

    # Tipo criado no aparelho sem internet chega junto com a solicitação.
    offline = solicitacao(base['a'], 'solic-tipo-1', categoria='u-offline0001', categoria_nome='bueiro sem tampa')
    assert enviar_solicitacao(client, offline, foto=False).json['solicitacao']['categoria_nome'] == 'Bueiro sem tampa'
    assert Tipo.query.filter_by(chave='U-OFFLINE0001').one().criado_por_id == ana.id
    assert Solicitacao.query.filter_by(uuid_local='solic-tipo-1').one().categoria == 'U-OFFLINE0001'
    assert 'tipo de problema' in enviar_solicitacao(client, solicitacao(base['a'], 'solic-tipo-2', categoria='U-SEMNOME0001'), foto=False).json['erro'].lower()

    # Bia não muda o tipo da Ana; a Ana renomeia e tira da lista; o nome segue nas solicitações antigas.
    entrar(client, bia)
    assert client.post(RAIZ + '/categorias/editar', json={'chave': 'U-OFFLINE0001', 'nome': 'Outro nome'}, **HTTPS).status_code == 403
    assert client.post(RAIZ + '/categorias/editar', json={'chave': 'LIXO_ENTULHO', 'nome': 'X'}, **HTTPS).status_code == 404
    config_bia = json_mod.loads(client.get(RAIZ, **HTTPS).get_data(as_text=True).split('id="cac-config">')[1].split('</script>')[0])
    assert not any(c['pode_editar'] for c in config_bia['categorias_solicitacao'])
    entrar(client, ana)
    assert client.post(RAIZ + '/categorias/editar', json={'chave': 'U-OFFLINE0001', 'nome': 'Calha entupida'}, **HTTPS).status_code == 400
    renomeado = client.post(RAIZ + '/categorias/editar', json={'chave': 'U-OFFLINE0001', 'nome': 'Bueiro aberto'}, **HTTPS).json
    assert renomeado['categoria']['nome'] == 'Bueiro aberto'
    assert client.post(RAIZ + '/categorias/editar', json={'chave': 'U-OFFLINE0001', 'ativo': False}, **HTTPS).json['categoria']['ativo'] is False
    config = json_mod.loads(client.get(RAIZ, **HTTPS).get_data(as_text=True).split('id="cac-config">')[1].split('</script>')[0])
    assert 'U-OFFLINE0001' not in [c['chave'] for c in config['categorias_solicitacao']]
    lista = client.get(RAIZ + '/solicitacoes', **HTTPS).get_data(as_text=True)
    assert 'Bueiro aberto' in lista and 'Voltar à lista' in lista and 'Novo tipo de problema' in lista
    # Formulário do escritório volta para a lista, com o aviso quando recusa.
    form = client.post(RAIZ + '/categorias', data={'nome': 'x'}, **HTTPS)
    assert form.status_code == 302 and 'aviso=' in form.headers['Location'] and form.headers['Location'].endswith('#tipos')
    assert client.post(RAIZ + '/categorias/editar', data={'chave': 'U-OFFLINE0001', 'ativo': '1'}, **HTTPS).status_code == 302
    assert db.session.get(Tipo, Tipo.query.filter_by(chave='U-OFFLINE0001').one().id).ativo is True

    # Administrador muda o tipo de qualquer um; quem não é da equipe nem cria.
    admin = conta('admin@example.test', role='admin', name='Admin')
    entrar(client, admin)
    assert client.post(RAIZ + '/categorias/editar', json={'chave': criado['chave'], 'nome': 'Calha cheia'}, **HTTPS).status_code == 200
    entrar(client, conta('tutor@example.test'))
    assert client.post(RAIZ + '/categorias', json={'nome': 'Qualquer'}, **HTTPS).status_code in (403, 404)
    sair(client)
    assert client.post(RAIZ + '/categorias', json={'nome': 'Qualquer'}, **HTTPS).status_code in (302, 401)
    assert Tipo.query.filter(Tipo.chave.like('U-%')).count() == 2 and Solicitacao.query.count() == 1 and Conta.query.count() == 4


def test_solicitacao_corrigida_excluida_e_restaurada_fica_no_historico(client, restrito, base, monkeypatch):
    import json as json_mod
    from models.entomologia import EntomologiaSolicitacao as Solicitacao
    monkeypatch.setattr('app.upload_to_s3', lambda arquivo, nome, folder='uploads', **_: f'https://bucket.example/{folder}/{nome}')
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    s = enviar_solicitacao(client, solicitacao(base['a'])).json['solicitacao']
    enviar_solicitacao(client, solicitacao(base['a'], 'solic-outro-imovel', imovel='1002'), foto=False)
    do_imovel = client.get(RAIZ + '/solicitacoes/do-imovel?imovel=1001', **HTTPS).json['solicitacoes']
    assert [x['id'] for x in do_imovel] == [s['id']] and do_imovel[0]['historico'] == []

    # Correção pelo app: multipart com foto nova; o que mudou fica no histórico.
    corpo = {'dados': json_mod.dumps({'categoria': 'PISCINA', 'descricao': 'Piscina verde no fundo.', 'destino': 'Vigilância Sanitária'}),
             'foto': (_jpeg(), 'nova.jpg', 'image/jpeg')}
    corrigida = client.post(f"{RAIZ}/solicitacoes/{s['id']}", data=corpo, content_type='multipart/form-data', **HTTPS).json['solicitacao']
    assert (corrigida['categoria'], corrigida['descricao'], corrigida['destino']) == ('PISCINA', 'Piscina verde no fundo.', 'Vigilância Sanitária')
    assert corrigida['foto'] != s['foto']
    evento = corrigida['historico'][0]
    assert evento['acao'] == 'Corrigida' and evento['por'] == 'Ana Agente'
    assert {m['campo']: (m['antes'], m['depois']) for m in evento['mudou']}['tipo'] == ('Lixo ou entulho acumulado', "Piscina ou caixa d'água sem cuidado")
    # Sem mudança, nada entra no histórico; andamento entra como andamento.
    client.post(f"{RAIZ}/solicitacoes/{s['id']}", json={'descricao': 'Piscina verde no fundo.'}, **HTTPS)
    andamento = client.post(f"{RAIZ}/solicitacoes/{s['id']}", json={'status': 'RESOLVIDA'}, **HTTPS).json['solicitacao']['historico']
    assert [e['acao'] for e in andamento] == ['Andamento', 'Corrigida']
    assert client.post(f"{RAIZ}/solicitacoes/{s['id']}", json={'descricao': 'x'}, **HTTPS).status_code == 400

    # Bia corrige (equipe), mas não exclui o que a Ana registrou.
    entrar(client, bia)
    assert client.post(f"{RAIZ}/solicitacoes/{s['id']}", json={'destino': 'Obras'}, **HTTPS).status_code == 200
    assert client.post(f"{RAIZ}/solicitacoes/{s['id']}/excluir", json={}, **HTTPS).status_code == 403
    entrar(client, ana)
    excluida = client.post(f"{RAIZ}/solicitacoes/{s['id']}/excluir", json={}, **HTTPS).json['solicitacao']
    assert excluida['excluida'] is True and excluida['historico'][0]['acao'] == 'Excluída'
    assert Solicitacao.query.count() == 2   # exclusão lógica: continua guardada
    assert client.get(RAIZ + '/solicitacoes/do-imovel?imovel=1001', **HTTPS).json['solicitacoes'] == []
    assert 'Piscina verde' not in client.get(RAIZ + '/solicitacoes', **HTTPS).get_data(as_text=True)
    lixeira = client.get(RAIZ + '/solicitacoes?status=EXCLUIDAS', **HTTPS).get_data(as_text=True)
    assert 'Piscina verde' in lixeira and 'Restaurar' in lixeira and 'Histórico (4)' in lixeira
    assert client.post(f"{RAIZ}/solicitacoes/{s['id']}", json={'destino': 'X'}, **HTTPS).status_code == 400
    # Restaurar pelo formulário do escritório.
    assert client.post(f"{RAIZ}/solicitacoes/{s['id']}/excluir", data={'restaurar': '1'}, **HTTPS).status_code == 302
    pagina = client.get(RAIZ + '/solicitacoes', **HTTPS).get_data(as_text=True)
    assert 'Piscina verde' in pagina and 'Restaurada' in pagina and '🗑️ Excluir' in pagina
    assert client.post(f'{RAIZ}/solicitacoes/99999/excluir', json={}, **HTTPS).status_code == 404

    # Quem não é da equipe não lê a lista do imóvel nem exclui.
    entrar(client, conta('tutor@example.test'))
    assert client.get(RAIZ + '/solicitacoes/do-imovel?imovel=1001', **HTTPS).status_code in (403, 404)
    assert client.post(f"{RAIZ}/solicitacoes/{s['id']}/excluir", json={}, **HTTPS).status_code in (403, 404)


def test_endereco_acrescentado_tem_local_ajustado_excluido_e_historico_para_o_admin(client, restrito, base):
    from models.entomologia import EntomologiaImovelCampo, EntomologiaImovelCampoEvento as Evento
    ana, bia = agente(), agente('bia@example.test', 'Bia Agente')
    entrar(client, ana)
    cx, cy = servico.indice()['blocos'][base['a']]['c']
    enviar(client, visita(base['a'], 'novo-abc123def456', 'FECHADO', 'visita-n1', logradouro='Rua Um', numero='995',
                          lat=cy, lng=cx))
    assert EntomologiaImovelCampo.query.count() == 1
    config = client.get(RAIZ, **HTTPS).get_data(as_text=True)
    assert '/imoveis-campo/mover' in config and '/imoveis-campo/historico' not in config   # histórico só para admin

    # Ajustar o local: perto do quarteirão vale e muda a base; longe demais é recusado.
    versao = servico.base()['versao']
    movido = client.post(RAIZ + '/imoveis-campo/mover', json={'imovel': 'novo-abc123def456', 'lat': cy + 0.0001, 'lng': cx + 0.0001}, **HTTPS)
    assert movido.status_code == 200 and movido.json['versao_base'] != versao
    casa = next(c for c in servico.base()['imoveis'] if c[0] == 'novo-abc123def456')
    assert (casa[1], casa[2]) == (round(cx + 0.0001, 6), round(cy + 0.0001, 6))
    longe = client.post(RAIZ + '/imoveis-campo/mover', json={'imovel': 'novo-abc123def456', 'lat': cy + 1, 'lng': cx}, **HTTPS)
    assert longe.status_code == 400 and 'dentro de um quarteirão' in longe.json['erro']
    assert client.post(RAIZ + '/imoveis-campo/mover', json={'imovel': 'cnefe-1001-abc', 'lat': cy, 'lng': cx}, **HTTPS).status_code == 404

    # Bia (equipe) exclui com motivo: some da base, as visitas ficam, e o reenvio antigo não o traz de volta.
    entrar(client, bia)
    excluido = client.post(RAIZ + '/imoveis-campo/excluir', json={'imovel': 'novo-abc123def456', 'motivo': 'número repetido'}, **HTTPS)
    assert excluido.status_code == 200
    dados = servico.base()
    assert 'novo-abc123def456' in dados['removidos'] and not any(c[0] == 'novo-abc123def456' for c in dados['imoveis'])
    assert client.post(RAIZ + '/imoveis-campo/mover', json={'imovel': 'novo-abc123def456', 'lat': cy, 'lng': cx}, **HTTPS).status_code == 400
    enviar(client, visita(base['a'], 'novo-abc123def456', 'TRABALHADO', 'visita-n2', logradouro='Rua Um', numero='995', lat=cy, lng=cx))
    assert EntomologiaImovelCampo.query.one().removido_em is not None
    # Quem não é administrador não vê o histórico nem restaura.
    assert client.get(RAIZ + '/imoveis-campo/historico', **HTTPS).status_code in (403, 404)
    assert client.post(RAIZ + '/imoveis-campo/restaurar', json={'imovel': 'novo-abc123def456'}, **HTTPS).status_code in (403, 404)

    admin = conta('admin@example.test', role='admin', name='Admin Geral')
    entrar(client, admin)
    assert '/imoveis-campo/historico' in client.get(RAIZ, **HTTPS).get_data(as_text=True)
    historico = client.get(RAIZ + '/imoveis-campo/historico', **HTTPS).get_data(as_text=True)
    for trecho in ('Rua Um, 995', 'Adicionado', 'Local ajustado', 'Excluído', 'Ana Agente', 'Bia Agente', 'número repetido',
                   'Restaurar endereço'):
        assert trecho in historico, trecho
    assert client.post(RAIZ + '/imoveis-campo/restaurar', data={'imovel': 'novo-abc123def456'}, **HTTPS).status_code == 302
    assert any(c[0] == 'novo-abc123def456' for c in servico.base()['imoveis'])
    assert [(e.acao, e.por) for e in Evento.query.order_by(Evento.id)] == [
        ('MOVIDO', 'Ana Agente'), ('EXCLUIDO', 'Bia Agente'), ('RESTAURADO', 'Admin Geral')]

    # Quem não é da equipe não mexe nos endereços.
    entrar(client, conta('tutor@example.test'))
    assert client.post(RAIZ + '/imoveis-campo/excluir', json={'imovel': 'novo-abc123def456'}, **HTTPS).status_code in (403, 404)
    sair(client)
    assert client.post(RAIZ + '/imoveis-campo/mover', json={'imovel': 'novo-abc123def456', 'lat': cy, 'lng': cx}, **HTTPS).status_code in (302, 401)


def test_ordem_da_volta_segue_o_boletim_de_papel():
    """Quarteirão 523 (30/11): a lista sai rua por rua, com os números na sequência da caminhada e frente,
    fundos e unidades logo depois do número — a mesma sequência que o agente anotou no papel. Antes, a
    casa de esquina (Rua 2, 640A) caía no meio da Avenida F e a Avenida F aparecia partida em duas."""
    pontos = [
        ('Avenida F', '378', '', -47.87449, -20.720543), ('Avenida F', '378', 'Fundos', -47.874497, -20.720507),
        ('Rua 2', '640A', '', -47.874466, -20.720443), ('Avenida F', '400', '', -47.874532, -20.7203),
        ('Avenida F', '462', '', -47.874581, -20.720178), ('Rua 2', '600', 'Casa A', -47.874345, -20.720028),
        ('Rua 2', '612A', '', -47.874244, -20.720074), ('Rua 2', '622A', '', -47.874182, -20.720029),
        ('Rua 2', '632A', '', -47.87405, -20.720072), ('Avenida G', '431A', 'Fundos', -47.873679, -20.720106),
        ('Avenida G', '431', '', -47.873656, -20.720098), ('Avenida G', '411', '', -47.87374, -20.72022),
        ('Avenida G', '387', '', -47.873726, -20.720464), ('Avenida G', '375', '', -47.873733, -20.720483),
        ('Avenida G', '343', '', -47.873647, -20.720827), ('Rua 1', '659', '', -47.873666, -20.720966),
        ('Rua 1', '639A', '', -47.873871, -20.72097), ('Rua 1', '631A', 'Fundos 2', -47.874073, -20.720993),
        ('Rua 1', '631A', '', -47.874128, -20.720982), ('Rua 1', '631A', 'Fundos', -47.874141, -20.721045),
        ('Rua 1', '617A', '', -47.874171, -20.721006), ('Avenida F', '340', '', -47.874285, -20.720851),
        ('Avenida F', '340', 'Fundos', -47.874355, -20.720855), ('Avenida F', '322', '', -47.874481, -20.7209),
        ('Avenida F', '342', 'Frente', -47.874533, -20.720759), ('Avenida F', '350', 'Fundos', -47.874465, -20.720693),
        ('Avenida F', '350', '', -47.874464, -20.720659), ('Avenida F', '368', '', -47.874513, -20.720568),
    ]
    ruas = {}
    casas = [[f'i{i}', x, y, ruas.setdefault(rua, len(ruas)), numero, cp, 0] for i, (rua, numero, cp, x, y) in enumerate(pontos)]
    cx, cy = sum(c[1] for c in casas) / len(casas), sum(c[2] for c in casas) / len(casas)
    nome = {indice: rua for rua, indice in ruas.items()}
    ordem = [f"{nome[c[3]]} {c[4]}{' ' + c[5] if c[5] else ''}" for c in servico._ordem_da_volta(list(reversed(casas)), cx, cy)]
    # A volta é um ciclo: começa pela rua que vier primeiro e segue no mesmo sentido.
    inicio = ordem.index('Avenida F 322')
    assert ordem[inicio:] + ordem[:inicio] == [
        'Avenida F 322', 'Avenida F 340', 'Avenida F 340 Fundos', 'Avenida F 342 Frente', 'Avenida F 350',
        'Avenida F 350 Fundos', 'Avenida F 368', 'Avenida F 378', 'Avenida F 378 Fundos', 'Avenida F 400',
        'Avenida F 462', 'Rua 2 600 Casa A', 'Rua 2 612A', 'Rua 2 622A', 'Rua 2 632A', 'Rua 2 640A',
        'Avenida G 431', 'Avenida G 431A Fundos', 'Avenida G 411', 'Avenida G 387', 'Avenida G 375',
        'Avenida G 343', 'Rua 1 659', 'Rua 1 639A', 'Rua 1 631A', 'Rua 1 631A Fundos', 'Rua 1 631A Fundos 2',
        'Rua 1 617A']


# ---------------------------------------------------------------------------
# Imóvel acrescentado com a posição de outro lugar
# ---------------------------------------------------------------------------
# Regra protegida (01/12): o GPS do escritório gravou imóveis a 517 m e a 659 m do quarteirão, onde ninguém
# os via. O servidor guarda a visita e põe o imóvel no centro do quarteirão; perto dele, respeita o local.

def test_imovel_novo_com_posicao_longe_fica_no_quarteirao_sem_perder_a_visita(client, base):
    from models.entomologia import EntomologiaImovelCampo as Campo
    entrar(client, agente())
    cx, cy = servico.indice()['blocos'][base['a']]['c']
    longe, perto = cy - 517 / 110_540, cy + 60 / 110_540
    resposta = enviar(client,
                      visita(base['a'], 'novo-longe000001', 'FECHADO', 'visita-longe', numero='995', lat=longe, lng=cx),
                      visita(base['a'], 'novo-perto000001', 'FECHADO', 'visita-perto', numero='997', lat=perto, lng=cx),
                      visita(base['a'], 'novo-semgps00001', 'FECHADO', 'visita-semgps', numero='999'))
    assert resposta.status_code == 200
    assert sorted(resposta.json['aceitas']) == ['visita-longe', 'visita-perto', 'visita-semgps']
    onde = {c.imovel: (c.latitude, c.longitude) for c in Campo.query.all()}
    assert onde['novo-longe000001'] == pytest.approx((cy, cx), abs=1e-7)
    assert onde['novo-perto000001'] == pytest.approx((perto, cx), abs=1e-7)
    assert onde['novo-semgps00001'] == pytest.approx((cy, cx), abs=1e-7)
    registrada = Visita.query.filter_by(uuid_local='visita-longe').one()
    assert (registrada.latitude, registrada.longitude) == pytest.approx((cy, cx), abs=1e-7)


def test_quarteirao_grande_aceita_imovel_na_ponta(base):
    """Em 4 quarteirões reais a ponta fica a mais de 400 m do centro: dentro deles nunca é longe."""
    from services.entomologia_casa_a_casa import MOVER_ATE_M, _longe_do_bloco
    import math
    grandes = 0
    for bloco in servico.indice()['blocos'].values():
        cx, cy = bloco['c']
        for poligono in bloco['g']:
            for x, y in poligono[0]:
                if math.hypot((x - cx) * 111_320 * math.cos(math.radians(cy)), (y - cy) * 110_540) > MOVER_ATE_M:
                    grandes += 1
                    assert not _longe_do_bloco(bloco, y, x), bloco['n']
        assert _longe_do_bloco(bloco, cy + 0.02, cx), bloco['n']
    assert grandes


# Regra protegida (Marcelo, 02/12, Q 575/576): a casa que a base pôs na quadra vizinha é arrastada para o
# lugar certo e passa ao quarteirão em que foi solta, para todos; fica no histórico e o admin desfaz.
def test_casa_da_base_arrastada_para_outro_quarteirao_muda_para_todos_e_o_admin_desfaz(client, restrito, base):
    from models.entomologia import EntomologiaImovelCampoEvento as Evento, EntomologiaVisitaDomiciliar as V
    blocos = servico.indice()['blocos']
    a, b = blocos[base['a']], blocos[base['b']]
    posicao = {bloco['id']: i for i, bloco in enumerate(servico.base()['blocos'])}
    da_casa = lambda: next(c for c in servico.base()['imoveis'] if c[0] == '1001')
    assert da_casa()[6] == posicao[a['id']]
    ana = agente()
    entrar(client, ana)
    enviar(client, visita(base['a'], '1001', uuid='visita-antes-1'))

    destino = servico.bloco_no_ponto(b['c'][1], b['c'][0])
    assert destino['id'] == b['id']
    movido = client.post(RAIZ + '/imoveis-campo/mover', json={'imovel': '1001', 'lat': b['c'][1], 'lng': b['c'][0]}, **HTTPS)
    assert movido.status_code == 200 and movido.json['mudou_quarteirao'] and movido.json['quarteirao'] == b['n']
    casa = da_casa()
    assert casa[6] == posicao[b['id']] and (casa[1], casa[2]) == (round(b['c'][0], 6), round(b['c'][1], 6))
    # A visita já feita continua no quarteirão em que foi registrada.
    assert V.query.filter_by(uuid_local='visita-antes-1').one().bloco == base['a']
    # Solta longe de qualquer quarteirão: recusado; imóvel desconhecido: 404.
    assert client.post(RAIZ + '/imoveis-campo/mover', json={'imovel': '1001', 'lat': 0, 'lng': 0}, **HTTPS).status_code == 400
    assert client.post(RAIZ + '/imoveis-campo/mover', json={'imovel': 'nao-existe', 'lat': a['c'][1], 'lng': a['c'][0]}, **HTTPS).status_code == 404
    # Só o administrador desfaz.
    evento = Evento.query.filter_by(imovel='1001', acao='MOVIDO').one()
    assert client.post(RAIZ + '/imoveis-campo/desfazer', data={'evento': evento.id}, **HTTPS).status_code in (403, 404)

    entrar(client, conta('admin@example.test', role='admin', name='Admin Geral'))
    historico = client.get(RAIZ + '/imoveis-campo/historico', **HTTPS).get_data(as_text=True)
    for trecho in ('Rua Um, 10', f"Quarteirão {a['n']} → {b['n']}", 'Ana Agente', 'endereço da base oficial', 'Desfazer este ajuste'):
        assert trecho in historico, trecho
    assert client.post(RAIZ + '/imoveis-campo/desfazer', data={'evento': evento.id}, **HTTPS).status_code == 302
    assert da_casa()[6] == posicao[a['id']]
    assert [e.acao for e in Evento.query.order_by(Evento.id)] == ['MOVIDO', 'DESFEITO']
    historico = client.get(RAIZ + '/imoveis-campo/historico', **HTTPS).get_data(as_text=True)
    assert 'Ajuste desfeito' in historico and 'Desfazer este ajuste' not in historico


def test_mover_aceita_a_ponta_do_quarteirao_grande(client, base):
    import math
    from models.entomologia import EntomologiaImovelCampo as Campo
    entrar(client, agente())
    distancia = lambda bloco, p: math.hypot((p[0] - bloco['c'][0]) * 111_320 * math.cos(math.radians(bloco['c'][1])),
                                            (p[1] - bloco['c'][1]) * 110_540)
    bloco, ponta = max(((b, p) for b in servico.indice()['blocos'].values() for poligono in b['g'] for p in poligono[0]),
                       key=lambda par: distancia(*par))
    assert enviar(client, visita(bloco['id'], 'novo-ponta000001', 'FECHADO', 'visita-ponta', numero='1')).status_code == 200
    resposta = client.post(RAIZ + '/imoveis-campo/mover',
                           json={'imovel': 'novo-ponta000001', 'lat': ponta[1], 'lng': ponta[0]}, **HTTPS)
    assert resposta.status_code == 200
    assert Campo.query.one().latitude == pytest.approx(ponta[1], abs=1e-6)


# ---------------------------------------------------------------------------
# Agenda: criar e mudar agendamentos, atrasados e planos abertos por registro
# ---------------------------------------------------------------------------

def agendamento(bloco, dias, quem=None, **extra):
    """Agendamento gravado direto no banco: os atrasados não se criam mais pela tela."""
    dados = servico.indice()['blocos'][bloco]
    linha = Plano(**{'bloco': bloco, 'setor': dados['s'], 'quarteirao': dados['n'], 'data': hoje_local() + timedelta(days=dias),
                     'parte': '', 'responsavel_id': quem.id if quem else None, 'responsavel': quem.name if quem else None,
                     'criado_por': 'Escritório', 'atividade': 'VI_ROTINA', **extra})
    db.session.add(linha)
    db.session.commit()
    return linha


def conferencia(client, *pares):
    """O que a tela mostra de cada (quarteirão, dia), como ela envia ao salvar."""
    planos = client.get(RAIZ + '/estado', **HTTPS).json['planos']
    dias = {}
    for bloco, dia in pares:
        linhas = [{k: p[k] for k in ('b', 'id', 'ri', 'c', 'v', 'pt')} for p in planos if p['b'] == bloco and p['d'] == dia]
        dias.setdefault(dia, []).extend(linhas or [{'b': bloco}])
    return [{'dia': dia, 'linhas': linhas} for dia, linhas in dias.items()]


def agendar(client, dia, *itens, conferido=None, **extra):
    """``itens``: ``(quarteirão, data de onde sai ou None)``."""
    if conferido is None:
        conferido = conferencia(client, *{(b, d) for b, de in itens for d in (dia, de) if d})
    return client.post(RAIZ + '/plano', json={'acao': 'agendar', 'data': dia, 'itens': [{'b': b, 'de': de} for b, de in itens],
                                              'conferencia': conferido, **extra}, **HTTPS)


def em(dias):
    return (hoje_local() + timedelta(days=dias)).isoformat()


def do_bloco(client, bloco):
    return [p for p in client.get(RAIZ + '/estado', **HTTPS).json['planos'] if p['b'] == bloco]


def test_agendar_cria_e_muda_o_atrasado_de_data_trabalhador_e_atividade(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia')
    entrar(client, ana)
    agendamento(base['a'], -33, bia)
    # Um lote mistura o atrasado, que muda de data, e um novo.
    salvo = agendar(client, em(2), (base['a'], em(-33)), (base['b'], None), responsavel_id=ana.id, atividade='ADL')
    assert salvo.status_code == 200 and salvo.json['feitos'] == 2
    assert {(p.bloco, p.data.isoformat(), p.responsavel, p.atividade) for p in Plano.query.all()} == {
        (base['a'], em(2), ana.name, 'ADL'), (base['b'], em(2), ana.name, 'ADL')}
    # Mudar só o dia mantém o trabalhador e a atividade de cada um.
    Plano.query.filter_by(bloco=base['b']).one().responsavel_id = bia.id
    Plano.query.filter_by(bloco=base['b']).one().responsavel = bia.name
    db.session.commit()
    assert agendar(client, em(5), (base['a'], em(2)), (base['b'], em(2)), manter_responsavel=True).status_code == 200
    assert {(p.bloco, p.data.isoformat(), p.responsavel, p.atividade) for p in Plano.query.all()} == {
        (base['a'], em(5), ana.name, 'ADL'), (base['b'], em(5), bia.name, 'ADL')}
    registro = SfaAuditoria.query.filter_by(funcao='casa_a_casa_agendar').order_by(SfaAuditoria.id.desc()).first()
    assert em(2) in registro.detalhes_json and em(5) in registro.detalhes_json


def test_agendar_e_tudo_ou_nada(client, base):
    ana = agente()
    entrar(client, ana)
    agendamento(base['a'], 1, ana)
    agendamento(base['b'], 1, ana)
    agendamento(base['b'], 4, ana)
    antes = sorted((p.bloco, p.data) for p in Plano.query.all())
    ocupado = agendar(client, em(4), (base['a'], em(1)), (base['b'], em(1)), responsavel_id=ana.id)
    assert ocupado.status_code == 409 and 'já tem outro agendamento' in ocupado.json['erro']
    for dia in (em(-1), em(61)):
        assert agendar(client, dia, (base['a'], em(1)), responsavel_id=ana.id).status_code == 400
        assert agendar(client, dia, (base['a'], None), responsavel_id=ana.id).status_code == 400
    assert agendar(client, em(2), (base['a'], em(1)), responsavel_id=999999).status_code == 400
    assert agendar(client, em(2), (base['a'], em(1)), (base['a'], None), responsavel_id=ana.id).status_code == 400
    assert agendar(client, em(2), responsavel_id=ana.id).status_code == 400
    assert sorted((p.bloco, p.data) for p in Plano.query.all()) == antes


def test_agendar_confere_origem_e_destino_antes_de_gravar(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia')
    entrar(client, ana)
    agendamento(base['a'], 1, ana)
    visto = conferencia(client, (base['a'], em(1)), (base['a'], em(3)))
    # Sem conferir os dois dias, nada é gravado.
    for falta in ([], visto[:1], visto[1:], 'x', [{'dia': em(1)}], [{'dia': em(1), 'linhas': ['x']}]):
        assert agendar(client, em(3), (base['a'], em(1)), conferido=falta, responsavel_id=bia.id).status_code == 400
    # Outra pessoa agenda o destino entre a tela e o salvar: o servidor recusa e mostra a agenda nova.
    agendamento(base['a'], 3, bia)
    conflito = agendar(client, em(3), (base['a'], em(1)), conferido=visto, responsavel_id=bia.id)
    assert conflito.status_code == 409 and Plano.query.filter_by(responsavel_id=ana.id).one().data.isoformat() == em(1)


def test_quem_ja_comecou_troca_de_trabalhador_mas_nao_de_data(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia')
    entrar(client, ana)
    agendamento(base['a'], -10, ana)
    enviar(client, visita(base['a']))
    assert do_bloco(client, base['a'])[0]['nv'] == 1
    recusa = agendar(client, em(1), (base['a'], em(-10)), responsavel_id=bia.id)
    assert recusa.status_code == 400 and 'já começou' in recusa.json['erro']
    assert planejar(client, 'remover', [base['a']], data=em(-10)).json['feitos'] == 0
    # Na mesma data, mesmo passada, a troca de trabalhador vale.
    assert agendar(client, em(-10), (base['a'], em(-10)), responsavel_id=bia.id).status_code == 200
    plano = Plano.query.one()
    assert (plano.data.isoformat(), plano.responsavel) == (em(-10), 'Bia')


def test_dividido_muda_de_data_com_as_duas_partes_e_as_mesmas_pessoas(client, base):
    ana, bia = agente(), agente('bia@example.test', 'Bia')
    entrar(client, ana)
    planejar(client, 'dividir', [base['a']], data=em(1), atividade='ADL',
             divisao=[{'parte': 'NE', 'responsavel_id': ana.id}, {'parte': 'SO', 'responsavel_id': bia.id}])
    assert agendar(client, em(3), (base['a'], em(1)), responsavel_id=ana.id, atividade='VI_ROTINA').status_code == 200
    assert {(p.parte, p.data.isoformat(), p.responsavel, p.atividade) for p in Plano.query.all()} == {
        ('NE', em(3), ana.name, 'VI_ROTINA'), ('SO', em(3), 'Bia', 'VI_ROTINA')}
    # "Novo" num dia em que ele já está dividido também não desfaz a divisão.
    assert agendar(client, em(3), (base['a'], None), responsavel_id=bia.id).status_code == 200
    assert {p.responsavel for p in Plano.query.all()} == {ana.name, 'Bia'}


def test_registro_em_endereco_excluido_nao_prende_o_quarteirao_na_agenda(client, base):
    """Caso do 321 (01/12): um teste abriu o plano, o endereço foi excluído e nada tirava o quarteirão da agenda."""
    ana = agente()
    entrar(client, ana)
    enviar(client, visita(base['a'], 'novo-teste000001', 'FECHADO', 'visita-teste', numero='Teste'))
    aberto, = do_bloco(client, base['a'])
    assert (aberto['nv'], aberto['au'], aberto['d'], aberto['r']) == (1, 1, em(0), ana.name)   # aberto por registro
    assert planejar(client, 'remover', [base['a']]).json['feitos'] == 0

    assert client.post(RAIZ + '/imoveis-campo/excluir', json={'imovel': 'novo-teste000001'}, **HTTPS).status_code == 200
    aberto, = do_bloco(client, base['a'])
    assert (aberto['nv'], aberto['au']) == (0, 1)
    assert agendar(client, em(1), (base['a'], em(0)), responsavel_id=ana.id, atividade='ADL').status_code == 200
    assert do_bloco(client, base['a'])[0]['au'] == 0        # agora foi agendado de verdade
    assert planejar(client, 'remover', [base['a']], data=em(1)).json['feitos'] == 1
    assert Plano.query.count() == 0 and Visita.query.count() == 1   # a visita continua guardada


def test_visita_conta_so_para_o_agendamento_da_epoca_dela(client, base):
    ana = agente()
    entrar(client, ana)
    agendamento(base['a'], -10, ana)
    agendamento(base['a'], -5, ana)
    agendamento(base['a'], 5, ana)
    enviar(client, visita(base['a'], uuid='visita-antiga-1', data=em(-7)))
    assert {p['d']: p['nv'] for p in do_bloco(client, base['a'])} == {em(-10): 1, em(-5): 0, em(5): 0}
    # O de -5 não começou: pode mudar ou sair. O de -10 começou e fica.
    assert agendar(client, em(2), (base['a'], em(-5)), responsavel_id=ana.id).status_code == 200
    assert planejar(client, 'remover', [base['a']], data=em(-10)).json['feitos'] == 0
    assert {p.data.isoformat() for p in Plano.query.all()} == {em(-10), em(2), em(5)}


def test_atrasado_concluido_aparece_reabre_e_nao_conta_duas_vezes(client, base):
    ana = agente()
    entrar(client, ana)
    agendamento(base['a'], -33, ana)
    feito = planejar(client, 'concluir', [base['a']])
    assert feito.json['feitos'] == 1 and [p['d'] for p in feito.json['planos'] if p['c']] == [em(-33)]
    # Concluir de novo não cria outra conclusão, e a visita que chega depois não abre plano novo.
    assert planejar(client, 'concluir', [base['a']]).json['feitos'] == 0
    enviar(client, visita(base['a']))
    assert Plano.query.count() == 1
    assert planejar(client, 'reabrir', [base['a']]).json['feitos'] == 1
    assert Plano.query.one().concluido_em is None


def test_data_antiga_esquecida_nao_reaparece_depois_de_concluir_a_mais_nova(client, base):
    ana = agente()
    entrar(client, ana)
    agendamento(base['a'], -20, ana)
    agendamento(base['a'], -10, ana)
    agendamento(base['a'], 5, ana)
    assert planejar(client, 'concluir', [base['a']]).json['feitos'] == 1
    depois = {p['d']: bool(p['c']) for p in do_bloco(client, base['a'])}
    assert depois == {em(-10): True, em(5): False}      # a de -20 foi superada; a futura continua
    assert Plano.query.count() == 3                     # nada é apagado do histórico
    # Reaberta a mais nova, a antiga volta a ser mostrada.
    assert planejar(client, 'reabrir', [base['a']]).json['feitos'] == 1
    assert {p['d'] for p in do_bloco(client, base['a'])} == {em(-20), em(-10), em(5)}


def test_dividido_com_uma_parte_concluida_ha_tempos_troca_so_a_que_falta(client, base):
    """Caso do 530: a parte concluída em outubro não ia para a tela e a conferência nunca batia (409 eterno)."""
    ana, bia = agente(), agente('bia@example.test', 'Bia')
    entrar(client, ana)
    antes = datetime.now(timezone.utc) - timedelta(days=47)
    agendamento(base['a'], -48, ana)                                        # esquecida, superada pela seguinte
    agendamento(base['a'], -47, ana, parte='NE')
    agendamento(base['a'], -47, bia, parte='SO', concluido_em=antes, concluido_por='Bia', concluido_por_id=bia.id)
    assert [(p['d'], p['pt'], bool(p['c'])) for p in do_bloco(client, base['a'])] == [
        (em(-47), 'NE', False), (em(-47), 'SO', True)]

    salvo = agendar(client, em(-47), (base['a'], em(-47)), responsavel_id=bia.id, atividade='ADL')
    assert salvo.status_code == 200
    partes = {p.parte: p for p in Plano.query.filter(Plano.parte != '').all()}
    assert (partes['NE'].responsavel, partes['NE'].atividade, partes['NE'].concluido_em) == ('Bia', 'ADL', None)
    assert (partes['SO'].atividade, partes['SO'].concluido_por) == ('VI_ROTINA', 'Bia')     # a concluída não muda
    # Nem outra data nem um agendamento novo por cima da parte concluída.
    assert agendar(client, em(1), (base['a'], em(-47)), responsavel_id=ana.id).status_code == 400
    # Concluída a parte que falta, o quarteirão sai dos atrasados e a data esquecida não volta.
    assert planejar(client, 'concluir', [base['a']]).json['feitos'] == 1
    assert all(p['c'] for p in do_bloco(client, base['a']))

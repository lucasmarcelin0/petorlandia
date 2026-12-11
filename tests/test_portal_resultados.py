import io
import sys
from datetime import date, timedelta

from extensions import db
from models import (
    Animal,
    Clinica,
    ExameImagem,
    ExameImagemPdfAccessLog,
    ExternalOnboardingInvite,
    OAuthAccessToken,
    User,
    Veterinario,
)
from time_utils import utcnow


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess.clear()
        sess['_user_id'] = str(user_id)
        sess['_fresh'] = True


def _as(app, user_id):
    """Cliente novo por usuário.

    O pytest-flask mantém um contexto aberto e o Flask-Login guarda o usuário em
    ``g``; sem limpar, a troca de usuário no mesmo teste não tem efeito.
    """
    from flask import g

    g.pop('_login_user', None)
    client = app.test_client()
    _login(client, user_id)
    return client


def _seed(app, *, liberado_clinica=True, descricao='Fígado com dimensões preservadas.', pdf_url=None):
    with app.app_context():
        laudante = User(name='Robson Laudante', email='robson-portal@example.com', role='veterinario', worker='veterinario')
        laudante.set_password('secret123')
        dono_rs = User(name='Dono RS', email='dono-rs@example.com', role='adotante')
        dono_rs.set_password('secret123')
        clinica_req = Clinica(nome='Clínica Solicitante', telefone='16999990000')
        outra = Clinica(nome='Outra Clínica')
        tutor = User(name='Rosa Tutora', email='rosa-portal@example.com', role='adotante')
        tutor.set_password('secret123')
        db.session.add_all([laudante, dono_rs, clinica_req, outra, tutor])
        db.session.flush()
        # Tutor cadastrado pela clínica recebe clinica_id, mas não é equipe.
        tutor.clinica_id = clinica_req.id
        rs = Clinica(nome='RS Serviços Veterinários', owner_id=dono_rs.id)
        db.session.add(rs)
        db.session.flush()
        db.session.add(Veterinario(user_id=laudante.id, crmv='CRMV-SP 12345', clinica_id=rs.id))
        membro = User(name='Recepção Solicitante', email='recepcao-sol@example.com', role='adotante', worker='colaborador', clinica_id=clinica_req.id)
        membro.set_password('secret123')
        membro_outra = User(name='Recepção Outra', email='recepcao-outra@example.com', role='adotante', worker='colaborador', clinica_id=outra.id)
        membro_outra.set_password('secret123')
        db.session.add_all([membro, membro_outra])
        animal = Animal(name='Sid', user_id=tutor.id, clinica_id=clinica_req.id)
        db.session.add(animal)
        db.session.flush()
        exame = ExameImagem(
            animal_id=animal.id,
            tutor_id=tutor.id,
            clinica_requisitante_id=clinica_req.id,
            profissional_id=laudante.id,
            tipo_exame='Radiografia de tórax',
            data_exame=date(2026, 12, 10),
            titulo='Radiografia de tórax',
            descricao=descricao,
            impressao_diagnostica='Sem alterações radiográficas significativas.',
            profissional_nome='Robson Laudante',
            profissional_crmv='CRMV-SP 12345',
            arquivo_pdf_url=pdf_url,
            status='liberado_para_clinica' if liberado_clinica else 'finalizado',
            liberado_para_clinica=liberado_clinica,
            liberado_para_tutor=False,
        )
        db.session.add(exame)
        db.session.commit()
        return {
            'exame_id': exame.id,
            'laudante_id': laudante.id,
            'dono_rs_id': dono_rs.id,
            'membro_id': membro.id,
            'membro_outra_id': membro_outra.id,
            'tutor_id': tutor.id,
        }


def _codigo(app, exame_id):
    from services.portal_resultados import codigo_acesso

    with app.app_context():
        return codigo_acesso(exame_id)


def test_portal_publico_mostra_formulario_de_acesso(client):
    response = client.get('/resultados')

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Acessar com protocolo e código' in html
    assert 'ultrassom e raio-X' in html


def test_home_publica_aponta_para_portal(client):
    response = client.get('/')

    assert response.status_code == 200
    assert '/resultados' in response.get_data(as_text=True)


def test_codigo_abre_resultado_liberado_e_registra_acesso(app, client):
    ids = _seed(app)
    codigo = _codigo(app, ids['exame_id'])

    assert len(codigo) == 8
    response = client.get(f"/resultados/{ids['exame_id']}/{codigo}")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Fígado com dimensões preservadas.' in html
    assert 'Sem alterações radiográficas significativas.' in html
    assert 'Clínica Solicitante' in html
    assert 'Criar acesso da clínica' in html

    # Código com hífen e minúsculas também vale no formulário.
    formatted = f'{codigo[:4]}-{codigo[4:]}'.lower()
    redirect = client.post('/resultados/acessar', data={'protocolo': str(ids['exame_id']), 'codigo': formatted})
    assert redirect.status_code == 302
    assert f"/resultados/{ids['exame_id']}/{codigo}" in redirect.headers['Location']

    with app.app_context():
        assert ExameImagemPdfAccessLog.query.filter_by(action='portal_codigo_view').count() == 1


def test_codigo_errado_ou_exame_nao_liberado_nao_abre(app, client):
    ids = _seed(app, liberado_clinica=False)
    codigo = _codigo(app, ids['exame_id'])

    assert client.get(f"/resultados/{ids['exame_id']}/{codigo}").status_code == 404
    assert client.get(f"/resultados/{ids['exame_id']}/AAAAAAAA").status_code == 404

    response = client.post('/resultados/acessar', data={'protocolo': str(ids['exame_id']), 'codigo': codigo})
    assert response.status_code == 302
    assert '#acessar' in response.headers['Location']


def test_codigo_de_um_exame_nao_abre_outro(app, client):
    ids = _seed(app)
    codigo = _codigo(app, ids['exame_id'])

    assert client.get(f"/resultados/{ids['exame_id'] + 1}/{codigo}").status_code == 404


def test_pdf_por_codigo_redireciona_para_arquivo(app, client):
    ids = _seed(app, pdf_url='https://bucket.s3.amazonaws.com/laudos_exames/rx.pdf')
    codigo = _codigo(app, ids['exame_id'])

    response = client.get(f"/resultados/{ids['exame_id']}/{codigo}/pdf")
    assert response.status_code == 302
    assert response.headers['Location'] == 'https://bucket.s3.amazonaws.com/laudos_exames/rx.pdf'


def test_clinica_solicitante_ve_lista_e_outra_clinica_nao(app, client):
    ids = _seed(app)

    client = _as(app, ids['membro_id'])
    html = client.get('/resultados').get_data(as_text=True)
    assert 'Resultados recebidos pela clínica' in html
    assert f"/resultados/laudo/{ids['exame_id']}" in html
    assert client.get(f"/resultados/laudo/{ids['exame_id']}").status_code == 200

    client = _as(app, ids['membro_outra_id'])
    html = client.get('/resultados').get_data(as_text=True)
    assert f"/resultados/laudo/{ids['exame_id']}" not in html
    assert client.get(f"/resultados/laudo/{ids['exame_id']}").status_code in (403, 404)

    # Tutor com clinica_id da clínica não vê a lista da clínica nem o laudo
    # antes de liberado para ele.
    client = _as(app, ids['tutor_id'])
    html = client.get('/resultados').get_data(as_text=True)
    assert f"/resultados/laudo/{ids['exame_id']}" not in html
    assert client.get(f"/resultados/laudo/{ids['exame_id']}").status_code in (403, 404)


def test_laudante_e_dono_da_clinica_laudante_veem_emitidos(app, client):
    ids = _seed(app)
    codigo = _codigo(app, ids['exame_id'])

    client = _as(app, ids['laudante_id'])
    html = client.get('/resultados').get_data(as_text=True)
    assert 'Laudos emitidos' in html
    assert 'Publicado' in html
    page = client.get(f"/resultados/laudo/{ids['exame_id']}").get_data(as_text=True)
    assert f'{codigo[:4]}-{codigo[4:]}' in page
    assert 'wa.me/5516999990000' in page

    client = _as(app, ids['dono_rs_id'])
    html = client.get('/resultados').get_data(as_text=True)
    assert 'Laudos emitidos' in html
    assert f"/resultados/laudo/{ids['exame_id']}" in html
    assert client.get(f"/resultados/laudo/{ids['exame_id']}").status_code == 200


def test_anexar_pdf_preserva_liberacao(app, client, monkeypatch):
    app_module = sys.modules[app.import_name]
    monkeypatch.setattr(
        app_module,
        'upload_to_s3',
        lambda file_storage, filename, folder='uploads': f'/static/uploads/{folder}/{filename}',
    )
    ids = _seed(app)

    client = _as(app, ids['membro_id'])
    assert client.get(f"/exames-imagem/{ids['exame_id']}/anexar-pdf").status_code in (403, 404)

    client = _as(app, ids['laudante_id'])
    assert client.get(f"/exames-imagem/{ids['exame_id']}/anexar-pdf").status_code == 200
    response = client.post(
        f"/exames-imagem/{ids['exame_id']}/anexar-pdf",
        data={'arquivo_pdf': (io.BytesIO(b'%PDF-1.4\nrx'), 'RX_Sid.pdf')},
        content_type='multipart/form-data',
    )
    assert response.status_code == 302

    with app.app_context():
        exame = db.session.get(ExameImagem, ids['exame_id'])
        assert exame.arquivo_pdf_filename == 'RX_Sid.pdf'
        assert exame.status == 'liberado_para_clinica'
        assert exame.liberado_para_clinica is True


def _mcp_token(user_id, scope):
    token_value = f'portal-token-{user_id}'
    db.session.add(OAuthAccessToken(
        client_id='integration-client',
        user_id=user_id,
        access_token=token_value,
        token_type='Bearer',
        resource='https://www.petorlandia.com.br/mcp',
        scope=scope,
        expires_at=utcnow() + timedelta(minutes=30),
    ))
    db.session.commit()
    return token_value


def _mcp_call(client, token, name, arguments):
    return client.post(
        '/mcp',
        headers={'Authorization': f'Bearer {token}'},
        json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}},
    )


def test_mcp_registrar_laudo_imagem_publica_no_portal(app, client):
    with app.app_context():
        vet = User(name='Robson MCP', email='robson-mcp@example.com', role='veterinario', worker='veterinario')
        vet.set_password('secret123')
        db.session.add(vet)
        db.session.flush()
        db.session.add(Veterinario(user_id=vet.id, crmv='CRMV-SP 999'))
        db.session.commit()
        token = _mcp_token(vet.id, 'profile exams:write exams:read')
        vet_id = vet.id

    tools = client.post(
        '/mcp',
        headers={'Authorization': f'Bearer {token}'},
        json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
    ).get_json()['result']['tools']
    names = {tool['name'] for tool in tools}
    assert {'registrar_laudo_imagem', 'listar_laudos_imagem'} <= names
    registrar = next(tool for tool in tools if tool['name'] == 'registrar_laudo_imagem')
    assert registrar['securitySchemes']
    assert registrar['outputSchema']['type'] == 'object'

    sem_confirmacao = _mcp_call(client, token, 'registrar_laudo_imagem', {
        'tipo_exame': 'Ultrassonografia abdominal', 'data_exame': '2026-12-10',
        'nome_clinica': 'Clínica Parceira', 'nome_animal': 'Luna', 'nome_tutor': 'Marta',
        'laudo_texto': 'Rins simétricos.',
    }).get_json()
    assert 'error' in sem_confirmacao

    response = _mcp_call(client, token, 'registrar_laudo_imagem', {
        'tipo_exame': 'Ultrassonografia abdominal',
        'data_exame': '10/12/2026',
        'nome_clinica': 'Clínica Parceira',
        'telefone_clinica': '16988887777',
        'email_clinica': 'parceira@example.com',
        'nome_tutor': 'Marta',
        'nome_animal': 'Luna',
        'especie': 'Felina',
        'laudo_texto': 'Rins simétricos, com relação corticomedular preservada.',
        'impressao_diagnostica': 'Exame dentro da normalidade.',
        'confirmar_gravacao': 'sim',
    })
    payload = response.get_json()['result']['structuredContent']
    portal = payload['portal_resultado']
    assert portal['publicado'] is True
    assert portal['codigo_acesso']
    assert '/resultados/' in portal['url']
    assert '/anexar-pdf' in portal['envio_pdf_url']
    assert 'Protocolo' in portal['mensagem_whatsapp']
    assert '/primeiro-acesso-clinica/' in payload['convite_primeiro_acesso_clinica_url']

    exame_id = portal['protocolo']
    with app.app_context():
        exame = db.session.get(ExameImagem, exame_id)
        assert exame.profissional_id == vet_id
        assert exame.liberado_para_clinica is True
        assert exame.liberado_para_tutor is False
        assert exame.profissional_crmv == 'CRMV-SP 999'
        assert exame.clinica_requisitante.nome == 'Clínica Parceira'
        assert ExternalOnboardingInvite.query.filter_by(exame_imagem_id=exame_id, invite_type='clinic').count() == 1

    path = portal['url'].split('localhost', 1)[-1]
    page = app.test_client().get(path)
    assert page.status_code == 200
    assert 'Rins simétricos' in page.get_data(as_text=True)

    listagem = _mcp_call(client, token, 'listar_laudos_imagem', {'nome_clinica': 'parceira'}).get_json()
    laudos = listagem['result']['structuredContent']['laudos']
    assert [item['protocolo'] for item in laudos] == [exame_id]
    assert laudos[0]['publicado_no_portal'] is True

    # No Claude o anexo não chega ao servidor: devolve o link de envio em vez de erro.
    anexo = _mcp_call(client, token, 'anexar_pdf_exame_imagem', {'exame_id': exame_id, 'confirmar_gravacao': 'sim'}).get_json()
    pendente = anexo['result']['structuredContent']
    assert pendente['pdf_anexado'] is False
    assert f'/exames-imagem/{exame_id}/anexar-pdf' in pendente['envio_pdf_url']


def test_mcp_registrar_laudo_exige_texto(app, client):
    with app.app_context():
        vet = User(name='Vet Sem Texto', email='vet-sem-texto@example.com', role='veterinario', worker='veterinario')
        vet.set_password('secret123')
        db.session.add(vet)
        db.session.flush()
        db.session.add(Veterinario(user_id=vet.id, crmv='CRMV-SP 1'))
        db.session.commit()
        token = _mcp_token(vet.id, 'profile exams:write exams:read')

    response = _mcp_call(client, token, 'registrar_laudo_imagem', {
        'tipo_exame': 'Radiografia', 'data_exame': '2026-12-10', 'nome_clinica': 'X',
        'nome_animal': 'Bob', 'nome_tutor': 'Ana', 'confirmar_gravacao': 'sim',
    }).get_json()
    assert 'laudo_texto' in response['error']['message']
    with app.app_context():
        assert ExameImagem.query.count() == 0

import io
import json
import sys
from datetime import date, timedelta

from extensions import db
from models import (
    Animal,
    Clinica,
    ExameImagem,
    ExameImagemPdfAccessLog,
    ExternalOnboardingInvite,
    Notification,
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


def _fake_upload(app, monkeypatch):
    """Guarda o conteúdo enviado em memória em vez de gravar no disco/S3."""
    enviados = {}

    def upload(file_storage, filename, folder='uploads'):
        enviados[filename] = file_storage.read()
        return f'/static/uploads/{folder}/{filename}'

    monkeypatch.setattr(sys.modules[app.import_name], 'upload_to_s3', upload)
    return enviados


def test_anexar_pdf_preserva_liberacao(app, client, monkeypatch):
    _fake_upload(app, monkeypatch)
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


def test_mcp_registrar_laudo_imagem_publica_no_portal(app, client, monkeypatch):
    _fake_upload(app, monkeypatch)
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
    # Clínica nova (conta criada pelo laudante, ninguém entrou): vai o link de ativação.
    acesso = payload['acesso_inicial_clinica']
    assert acesso['situacao'] == 'aguardando'
    assert '/resultados/acesso-clinica/' in acesso['url']
    assert acesso['url'] in portal['mensagem_whatsapp']
    ativacao = app.test_client().get(acesso['url'].split('localhost', 1)[-1])
    assert ativacao.status_code == 200
    assert 'pa' in ativacao.get_data(as_text=True) and '@example.com' in ativacao.get_data(as_text=True)
    assert 'parceira@example.com' not in ativacao.get_data(as_text=True)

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

    # O próprio PetOrlândia monta o PDF no modelo da clínica laudante.
    assert payload['pdf_laudo'] == {'montado': True, 'imagens': 0}
    assert f'/exames-imagem/{exame_id}/imagens' in portal['envio_imagens_url']
    with app.app_context():
        exame = db.session.get(ExameImagem, exame_id)
        assert exame.arquivo_pdf_url and exame.arquivo_pdf_filename.endswith('.pdf')
        assert exame.status == 'liberado_para_clinica'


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


# ---------------------------------------------------------------------------
# Acesso inicial da clínica solicitante
# ---------------------------------------------------------------------------

def _clinica_nova_com_convite(app, ids, *, telefone='(16) 98888-7777', email=None, expira_em_dias=30, tipo='clinic'):
    with app.app_context():
        clinica = Clinica(nome='Clínica Nova', telefone=telefone, email=email)
        db.session.add(clinica)
        db.session.flush()
        exame = db.session.get(ExameImagem, ids['exame_id'])
        animal = Animal(name='Mel', user_id=ids['tutor_id'], clinica_id=clinica.id)
        db.session.add(animal)
        db.session.flush()
        novo = ExameImagem(
            animal_id=animal.id,
            tutor_id=ids['tutor_id'],
            clinica_requisitante_id=clinica.id,
            profissional_id=ids['laudante_id'],
            tipo_exame='Ultrassonografia abdominal',
            data_exame=exame.data_exame,
            titulo='Ultrassonografia abdominal',
            descricao='Baço homogêneo.',
            status='liberado_para_clinica',
            liberado_para_clinica=True,
        )
        convite = ExternalOnboardingInvite(
            token=f'tok-{tipo}-{expira_em_dias}-{clinica.id}',
            invite_type=tipo,
            clinica_id=clinica.id,
            created_by_id=ids['laudante_id'],
            expires_at=utcnow() + timedelta(days=expira_em_dias),
        )
        db.session.add_all([novo, convite])
        db.session.commit()
        return clinica.id, convite.token


def test_clinica_sem_conta_ativa_acesso_pelo_link_e_ve_laudos(app):
    ids = _seed(app)
    clinica_id, token = _clinica_nova_com_convite(app, ids)
    url = f'/resultados/acesso-clinica/{token}'
    from flask import g
    g.pop('_login_user', None)
    anonimo = app.test_client()

    pagina = anonimo.get(url)
    assert pagina.status_code == 200
    assert 'Ativar acesso e ver os laudos' in pagina.get_data(as_text=True)

    # Contato que a clínica não usa: não ativa.
    errado = anonimo.post(url, data={
        'acao': 'ativar', 'nome': 'Intruso', 'email': 'intruso@example.com',
        'telefone': '11911112222', 'senha': 'segredo1', 'confirmar_senha': 'segredo1',
    })
    assert errado.status_code == 400
    with app.app_context():
        assert db.session.get(Clinica, clinica_id).owner_id is None
        assert User.query.filter_by(email='intruso@example.com').first() is None

    ok = anonimo.post(url, data={
        'acao': 'ativar', 'nome': 'Dra. Ana', 'email': 'Ana.Nova@Example.com',
        'telefone': '+55 16 98888-7777', 'senha': 'segredo1', 'confirmar_senha': 'segredo1',
    })
    assert ok.status_code == 302
    assert ok.headers['Location'].endswith('/resultados?bem_vindo=1')
    with app.app_context():
        clinica = db.session.get(Clinica, clinica_id)
        usuario = User.query.filter_by(email='ana.nova@example.com').one()
        assert clinica.owner_id == usuario.id
        assert usuario.clinica_id == clinica_id
        assert usuario.check_password('segredo1')
        assert ExternalOnboardingInvite.query.filter_by(token=token).one().used_at is not None
        assert Notification.query.filter_by(user_id=ids['laudante_id'], kind='exam_report').count() == 1
        usuario_id = usuario.id

    portal = _as(app, usuario_id).get('/resultados')
    html = portal.get_data(as_text=True)
    assert 'Mel' in html
    assert 'Sid' not in html  # exame de outra clínica

    # O mesmo link não ativa uma segunda conta nem troca o responsável.
    outro = app.test_client()
    from flask import g
    g.pop('_login_user', None)
    segunda = outro.post(url, data={
        'acao': 'ativar', 'nome': 'Outra', 'email': 'outra@example.com',
        'telefone': '16988887777', 'senha': 'segredo1', 'confirmar_senha': 'segredo1',
    })
    assert segunda.status_code == 200
    assert 'já tem conta' in segunda.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Clinica, clinica_id).owner_id == usuario_id
        assert User.query.filter_by(email='outra@example.com').first() is None


def test_clinica_com_conta_nunca_troca_senha_e_envia_link_ao_email(app, monkeypatch):
    ids = _seed(app)
    with app.app_context():
        dono = User(name='Conta da clínica', email='contato@clinicanova.com', role='adotante', worker='colaborador')
        dono.set_password('senha-original')
        db.session.add(dono)
        db.session.commit()
        dono_id = dono.id
    clinica_id, token = _clinica_nova_com_convite(app, ids, email='contato@clinicanova.com')
    with app.app_context():
        clinica = db.session.get(Clinica, clinica_id)
        clinica.owner_id = dono_id
        db.session.commit()
    url = f'/resultados/acesso-clinica/{token}'
    from flask import g
    g.pop('_login_user', None)
    cliente = app.test_client()

    pagina = cliente.get(url)
    html = pagina.get_data(as_text=True)
    assert 'co' in html and '@clinicanova.com' in html
    assert 'contato@clinicanova.com' not in html

    tentativa = cliente.post(url, data={
        'acao': 'ativar', 'nome': 'X', 'email': 'contato@clinicanova.com',
        'telefone': '16988887777', 'senha': 'nova-senha', 'confirmar_senha': 'nova-senha',
    })
    assert tentativa.status_code == 200
    with app.app_context():
        assert db.session.get(User, dono_id).check_password('senha-original')

    enviados = []
    import blueprints.auth as auth_bp
    monkeypatch.setattr(auth_bp.mail, 'send', lambda msg: enviados.append(msg))
    envio = cliente.post(url, data={'acao': 'enviar_senha'})
    assert envio.status_code == 302
    assert '/login' in envio.headers['Location']
    assert [m.recipients for m in enviados] == [['contato@clinicanova.com']]
    with app.app_context():
        assert db.session.get(User, dono_id).check_password('senha-original')


def test_link_invalido_expirado_ou_de_tutor_nao_abre(app, client):
    ids = _seed(app)
    _, expirado = _clinica_nova_com_convite(app, ids, expira_em_dias=-1)
    _, de_tutor = _clinica_nova_com_convite(app, ids, tipo='tutor')

    assert client.get('/resultados/acesso-clinica/nao-existe').status_code == 404
    assert client.get(f'/resultados/acesso-clinica/{expirado}').status_code == 404
    assert client.get(f'/resultados/acesso-clinica/{de_tutor}').status_code == 404
    resposta = client.post(f'/resultados/acesso-clinica/{de_tutor}', data={
        'acao': 'ativar', 'nome': 'X', 'email': 'x@example.com', 'telefone': '16988887777',
        'senha': 'segredo1', 'confirmar_senha': 'segredo1',
    })
    assert resposta.status_code == 404
    with app.app_context():
        assert User.query.filter_by(email='x@example.com').first() is None


def test_conta_logada_vincula_clinica_sem_conta_com_contato_conferido(app):
    ids = _seed(app)
    clinica_id, token = _clinica_nova_com_convite(app, ids)
    with app.app_context():
        com_celular = User(name='Vet da Nova', email='vet-nova@example.com', phone='16988887777', role='adotante')
        com_celular.set_password('x123456')
        sem_vinculo = User(name='Qualquer', email='qualquer@example.com', role='adotante')
        sem_vinculo.set_password('x123456')
        db.session.add_all([com_celular, sem_vinculo])
        db.session.commit()
        com_id, sem_id = com_celular.id, sem_vinculo.id
    url = f'/resultados/acesso-clinica/{token}'

    recusado = _as(app, sem_id).post(url, data={'acao': 'vincular'})
    assert recusado.status_code == 400
    with app.app_context():
        assert db.session.get(Clinica, clinica_id).owner_id is None

    aceito = _as(app, com_id).post(url, data={'acao': 'vincular'})
    assert aceito.status_code == 302
    with app.app_context():
        assert db.session.get(Clinica, clinica_id).owner_id == com_id


def test_equipe_da_clinica_vai_direto_ao_portal(app):
    ids = _seed(app)
    with app.app_context():
        clinica_req = db.session.get(ExameImagem, ids['exame_id']).clinica_requisitante_id
        convite = ExternalOnboardingInvite(
            token='tok-equipe', invite_type='clinic', clinica_id=clinica_req,
            created_by_id=ids['laudante_id'], expires_at=utcnow() + timedelta(days=5),
        )
        db.session.add(convite)
        db.session.commit()

    resposta = _as(app, ids['membro_id']).get('/resultados/acesso-clinica/tok-equipe')
    assert resposta.status_code == 302
    assert resposta.headers['Location'].endswith('/resultados')
    # Tutor com clinica_id não é equipe nem toma a clínica, que já tem equipe.
    tutor = _as(app, ids['tutor_id']).post('/resultados/acesso-clinica/tok-equipe', data={'acao': 'vincular'})
    assert tutor.status_code == 200
    with app.app_context():
        assert db.session.get(Clinica, clinica_req).owner_id is None


def test_laudante_gera_link_de_acesso_da_clinica(app):
    ids = _seed(app)
    clinica_id, _ = _clinica_nova_com_convite(app, ids, expira_em_dias=-1)
    laudante = _as(app, ids['laudante_id'])

    portal = laudante.get('/resultados').get_data(as_text=True)
    assert 'Clínicas que pedem exames' in portal
    assert 'Clínica Nova' in portal
    assert f'/resultados/clinicas/{clinica_id}/convite' in portal

    pagina = laudante.get(f'/resultados/clinicas/{clinica_id}/convite')
    assert pagina.status_code == 200
    assert 'Gerar link de acesso' in pagina.get_data(as_text=True)

    gerado = laudante.post(f'/resultados/clinicas/{clinica_id}/convite')
    assert gerado.status_code == 302
    pagina = laudante.get(f'/resultados/clinicas/{clinica_id}/convite').get_data(as_text=True)
    assert '/resultados/acesso-clinica/' in pagina
    assert 'wa.me/5516988887777' in pagina
    # Gerar de novo reaproveita o link vigente.
    laudante.post(f'/resultados/clinicas/{clinica_id}/convite')
    with app.app_context():
        assert ExternalOnboardingInvite.query.filter(
            ExternalOnboardingInvite.clinica_id == clinica_id,
            ExternalOnboardingInvite.expires_at > utcnow(),
        ).count() == 1

    # Quem não emitiu laudo para a clínica não gera link.
    assert _as(app, ids['membro_outra_id']).get(f'/resultados/clinicas/{clinica_id}/convite').status_code in (403, 404)
    assert _as(app, ids['membro_outra_id']).post(f'/resultados/clinicas/{clinica_id}/convite').status_code in (403, 404)


def test_convite_antigo_da_clinica_aponta_para_ativacao(app, client):
    ids = _seed(app)
    _, token = _clinica_nova_com_convite(app, ids)

    pagina = client.get(f'/primeiro-acesso-clinica/{token}')
    assert pagina.status_code == 200
    assert f'/resultados/acesso-clinica/{token}' in pagina.get_data(as_text=True)


# ---------------------------------------------------------------------------
# Liberação para clínicas atendidas e histórico
# ---------------------------------------------------------------------------

def test_sexo_do_laudo_nao_derruba_cadastro_do_paciente(app):
    from app import _integration_create_exame_imagem

    with app.app_context():
        clinica = Clinica(nome='RS Teste Sexo')
        vet = User(name='Laudante Sexo', email='laudante-sexo@example.com', role='veterinario', worker='veterinario')
        vet.set_password('x123456')
        db.session.add_all([clinica, vet])
        db.session.flush()
        db.session.add(Veterinario(user_id=vet.id, crmv='CRMV-MG 1', clinica_id=clinica.id))
        db.session.commit()
        resultado = _integration_create_exame_imagem(vet, {
            'tipo_exame': 'Ultrassonografia abdominal', 'data_exame': '2026-12-10',
            'nome_animal': 'Dilma', 'nome_tutor': 'Ticiane', 'especie': 'Felina',
            'sexo': 'Fêmea (castrada)', 'idade': '10 anos', 'descricao': 'Bexiga normal.',
            'finalizar': True,
        })
        animal = db.session.get(Animal, resultado['animal']['id'])
        assert animal.sex == 'Fêmea'
        assert animal.neutered is True
        assert animal.age == '10 anos'


def test_laudante_libera_para_outra_clinica_que_atende(app):
    ids = _seed(app, pdf_url='https://example.com/laudo.pdf')
    with app.app_context():
        laudante = db.session.get(User, ids['laudante_id'])
        exame_base = db.session.get(ExameImagem, ids['exame_id'])
        rs_id = laudante.veterinario.clinica_id
        # Exame sem clínica externa: ficou na própria RS, ainda não liberado.
        proprio = ExameImagem(
            animal_id=exame_base.animal_id, tutor_id=ids['tutor_id'], clinica_requisitante_id=rs_id,
            profissional_id=laudante.id, tipo_exame='Ultrassonografia abdominal', data_exame=exame_base.data_exame,
            titulo='US', descricao='Achados.', arquivo_pdf_url='https://example.com/b.pdf', status='finalizado',
            liberado_para_clinica=False,
        )
        db.session.add(proprio)
        db.session.commit()
        proprio_id = proprio.id
        solicitante_id = exame_base.clinica_requisitante_id
        outra_id = Clinica.query.filter_by(nome='Outra Clínica').one().id

    laudante = _as(app, ids['laudante_id'])
    painel = laudante.get('/exames-imagem').get_data(as_text=True)
    assert 'name="clinica_destino"' in painel
    assert 'Clínica Solicitante' in painel

    # Clínica que ele não atende: recusado e nada muda.
    laudante.post(f'/exames-imagem/{proprio_id}/compartilhar', data={'target': 'clinica', 'clinica_destino': outra_id})
    with app.app_context():
        exame = db.session.get(ExameImagem, proprio_id)
        assert exame.clinica_requisitante_id == rs_id
        assert not exame.liberado_para_clinica

    resposta = laudante.post(f'/exames-imagem/{proprio_id}/compartilhar', data={'target': 'clinica', 'clinica_destino': solicitante_id})
    assert resposta.status_code == 302
    with app.app_context():
        exame = db.session.get(ExameImagem, proprio_id)
        assert exame.clinica_requisitante_id == solicitante_id
        assert exame.liberado_para_clinica is True

    # A clínica solicitante passa a ver o exame no histórico.
    recebidos = _as(app, ids['membro_id']).get('/resultados').get_data(as_text=True)
    assert f'/resultados/laudo/{proprio_id}' in recebidos

    # Depois de liberado, não muda de clínica.
    laudante = _as(app, ids['laudante_id'])
    laudante.post(f'/exames-imagem/{proprio_id}/compartilhar', data={'target': 'clinica', 'nome_clinica_destino': 'Clínica Nova Digitada'})
    with app.app_context():
        assert db.session.get(ExameImagem, proprio_id).clinica_requisitante_id == solicitante_id


def test_laudante_libera_historico_da_clinica_de_uma_vez(app):
    ids = _seed(app, liberado_clinica=False)
    with app.app_context():
        base = db.session.get(ExameImagem, ids['exame_id'])
        clinica_id = base.clinica_requisitante_id
        sem_conteudo = ExameImagem(
            animal_id=base.animal_id, tutor_id=ids['tutor_id'], clinica_requisitante_id=clinica_id,
            profissional_id=ids['laudante_id'], tipo_exame='Radiografia', data_exame=base.data_exame,
            titulo='RX', status='rascunho', liberado_para_clinica=False,
        )
        db.session.add(sem_conteudo)
        db.session.commit()
        sem_conteudo_id = sem_conteudo.id

    assert 'Sid' not in _as(app, ids['membro_id']).get('/resultados').get_data(as_text=True)

    # Quem não emitiu laudo para a clínica não libera nada.
    assert _as(app, ids['membro_outra_id']).post(f'/resultados/clinicas/{clinica_id}/liberar-historico').status_code in (403, 404)

    laudante = _as(app, ids['laudante_id'])
    pagina = laudante.get(f'/resultados/clinicas/{clinica_id}/convite').get_data(as_text=True)
    assert 'Liberar o laudo anterior' in pagina
    resposta = laudante.post(f'/resultados/clinicas/{clinica_id}/liberar-historico')
    assert resposta.status_code == 302
    with app.app_context():
        assert db.session.get(ExameImagem, ids['exame_id']).liberado_para_clinica is True
        assert not db.session.get(ExameImagem, sem_conteudo_id).liberado_para_clinica

    assert 'Sid' in _as(app, ids['membro_id']).get('/resultados').get_data(as_text=True)


# ---------------------------------------------------------------------------
# PDF do laudo montado pelo PetOrlândia (texto + imagens)
# ---------------------------------------------------------------------------

def _png(cor=(40, 40, 40), tamanho=(800, 600)):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new('RGB', tamanho, cor).save(buffer, format='PNG')
    return buffer.getvalue()


def _paginas(pdf_bytes):
    import re

    return len(re.findall(rb'/Type\s*/Page[^s]', pdf_bytes))


def test_pdf_do_laudo_tem_texto_e_imagens_em_paginas(app):
    from services.laudo_imagem_pdf import gerar_pdf_laudo_imagem, nome_arquivo, preparar_imagem

    ids = _seed(app, descricao='Fígado: dimensões preservadas.\nRins: simétricos.')
    with app.app_context():
        exame = db.session.get(ExameImagem, ids['exame_id'])
        so_texto = gerar_pdf_laudo_imagem(exame)
        imagens = [preparar_imagem(_png()) for _ in range(7)]
        com_imagens = gerar_pdf_laudo_imagem(exame, imagens)
        assert nome_arquivo(exame).endswith('.pdf')

    assert so_texto.startswith(b'%PDF')
    assert _paginas(so_texto) == 1
    # 6 imagens por página: 7 imagens ocupam mais duas páginas além do texto.
    assert _paginas(com_imagens) == 3


def test_preparar_imagem_recusa_arquivo_que_nao_e_imagem():
    import pytest
    from services.laudo_imagem_pdf import LADO_MAX_PX, preparar_imagem

    with pytest.raises(ValueError):
        preparar_imagem(b'%PDF-1.4 nao e imagem')
    from PIL import Image

    reduzida = Image.open(io.BytesIO(preparar_imagem(_png(tamanho=(4000, 3000)))))
    assert reduzida.format == 'JPEG' and max(reduzida.size) <= LADO_MAX_PX


def test_links_do_drive_viram_download_direto():
    import pytest
    from services.laudo_imagem_pdf import id_drive, url_download

    arquivo = '1AbCdEfGhIjKlMnOpQrStUvWxYz012345'
    assert id_drive(f'https://drive.google.com/file/d/{arquivo}/view?usp=sharing') == arquivo
    assert id_drive(f'https://drive.google.com/open?id={arquivo}') == arquivo
    assert id_drive(arquivo) == arquivo
    assert id_drive('https://exemplo.com/foto.jpg') is None
    assert url_download(arquivo) == f'https://drive.usercontent.google.com/download?id={arquivo}&export=download'
    assert url_download('https://exemplo.com/foto.jpg') == 'https://exemplo.com/foto.jpg'
    with pytest.raises(ValueError):
        url_download('http://exemplo.com/foto.jpg')


def test_baixar_imagens_do_drive_explica_compartilhamento(monkeypatch):
    import pytest
    import security.url_safe as url_safe
    from services.laudo_imagem_pdf import baixar_imagens

    chamadas = []

    def fetch(url, **kwargs):
        chamadas.append(url)
        if 'privado' in url:
            return url_safe.SafeURLResponse(200, {'Content-Type': 'text/html'}, b'<html>login</html>')
        return url_safe.SafeURLResponse(200, {'Content-Type': 'image/png'}, _png())

    monkeypatch.setattr(url_safe, 'safe_fetch_url', fetch)
    publico = '1PublicoAbCdEfGhIjKlMnOpQrStUv'
    imagens = baixar_imagens(f'https://drive.google.com/file/d/{publico}/view\nhttps://exemplo.com/b.png')
    assert len(imagens) == 2
    assert chamadas[0].startswith('https://drive.usercontent.google.com/download?id=' + publico)

    with pytest.raises(ValueError, match='Qualquer pessoa com o link'):
        baixar_imagens(['https://drive.google.com/file/d/1privadoAbCdEfGhIjKlMnOpQrS/view'])


def test_laudante_monta_pdf_com_imagens_pela_pagina(app, monkeypatch):
    enviados = _fake_upload(app, monkeypatch)
    ids = _seed(app)

    outro = _as(app, ids['membro_id'])
    assert outro.get(f"/exames-imagem/{ids['exame_id']}/imagens").status_code in (403, 404)

    client = _as(app, ids['laudante_id'])
    pagina = client.get(f"/exames-imagem/{ids['exame_id']}/imagens")
    assert pagina.status_code == 200
    assert 'Google Drive' in pagina.get_data(as_text=True)

    invalido = client.post(
        f"/exames-imagem/{ids['exame_id']}/imagens",
        data={'imagens': [(io.BytesIO(b'texto'), 'nota.txt')]},
        content_type='multipart/form-data',
    )
    assert invalido.status_code == 400
    with app.app_context():
        assert db.session.get(ExameImagem, ids['exame_id']).arquivo_pdf_url is None

    response = client.post(
        f"/exames-imagem/{ids['exame_id']}/imagens",
        data={'imagens': [(io.BytesIO(_png()), 'a.png'), (io.BytesIO(_png((90, 90, 90))), 'b.png')]},
        content_type='multipart/form-data',
    )
    assert response.status_code == 302
    assert f"/resultados/laudo/{ids['exame_id']}" in response.headers['Location']

    with app.app_context():
        exame = db.session.get(ExameImagem, ids['exame_id'])
        assert exame.arquivo_pdf_filename.endswith('.pdf')
        # A liberação para a clínica continua valendo depois do novo PDF.
        assert exame.status == 'liberado_para_clinica'
        assert exame.liberado_para_clinica is True
    pdf = next(conteudo for nome, conteudo in enviados.items() if nome.endswith('.pdf'))
    assert pdf.startswith(b'%PDF') and _paginas(pdf) == 2


def test_mcp_monta_pdf_com_links_do_drive(app, client, monkeypatch):
    import security.url_safe as url_safe

    _fake_upload(app, monkeypatch)
    monkeypatch.setattr(
        url_safe, 'safe_fetch_url',
        lambda url, **kwargs: url_safe.SafeURLResponse(200, {'Content-Type': 'image/jpeg'}, _png()),
    )
    ids = _seed(app)
    with app.app_context():
        token = _mcp_token(ids['laudante_id'], 'profile exams:write exams:read')
        token_outro = _mcp_token(ids['membro_id'], 'profile exams:write exams:read')

    tools = client.post(
        '/mcp', headers={'Authorization': f'Bearer {token}'},
        json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
    ).get_json()['result']['tools']
    assert 'montar_laudo_pdf_exame_imagem' in {tool['name'] for tool in tools}

    # Exame ainda sem PDF: anexar sem arquivo devolve os links de envio.
    anexo = _mcp_call(client, token, 'anexar_pdf_exame_imagem', {
        'exame_id': ids['exame_id'], 'confirmar_gravacao': 'sim',
    }).get_json()['result']['structuredContent']
    assert anexo['pdf_anexado'] is False
    assert f"/exames-imagem/{ids['exame_id']}/imagens" in anexo['envio_imagens_url']

    links = ['https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0/view'] * 3
    negado = _mcp_call(client, token_outro, 'montar_laudo_pdf_exame_imagem', {
        'exame_id': ids['exame_id'], 'imagens': links, 'confirmar_gravacao': 'sim',
    }).get_json()
    assert 'error' in negado

    resultado = _mcp_call(client, token, 'montar_laudo_pdf_exame_imagem', {
        'exame_id': ids['exame_id'], 'imagens': links, 'confirmar_gravacao': 'sim',
    }).get_json()['result']['structuredContent']
    assert resultado['pdf_montado'] is True
    assert resultado['imagens_incluidas'] == 3
    with app.app_context():
        exame = db.session.get(ExameImagem, ids['exame_id'])
        assert exame.arquivo_pdf_url and exame.liberado_para_clinica is True


# ---------------------------------------------------------------------------
# Clínicas parceiras cadastradas antes do primeiro laudo, pacientes e WhatsApp
# ---------------------------------------------------------------------------

def _clinica_convidada_sem_exame(app, ids, *, telefone='3171306615', logotipo=None):
    with app.app_context():
        clinica = Clinica(nome='Centro Médico Veterinário Parceiro', telefone=telefone, logotipo=logotipo)
        db.session.add(clinica)
        db.session.flush()
        convite = ExternalOnboardingInvite(
            token=f'tok-parceira-{clinica.id}',
            invite_type='clinic',
            clinica_id=clinica.id,
            created_by_id=ids['laudante_id'],
            expires_at=utcnow() + timedelta(days=30),
        )
        db.session.add(convite)
        db.session.commit()
        return clinica.id, convite.token


def test_clinica_convidada_aparece_para_o_laudante_antes_do_primeiro_laudo(app):
    from services import portal_resultados as portal

    ids = _seed(app)
    clinica_id, _ = _clinica_convidada_sem_exame(app, ids)

    with app.app_context():
        laudante = db.session.get(User, ids['laudante_id'])
        clinica = db.session.get(Clinica, clinica_id)
        assert clinica_id in {item['clinica'].id for item in portal.clinicas_atendidas(laudante)}
        assert clinica_id in {c.id for c in portal.clinicas_destino(laudante)}
        assert portal.usuario_atende_clinica(laudante, clinica)
        assert portal.pode_liberar_para(laudante, clinica)
        # Quem não convidou nem emitiu laudo continua sem acesso.
        outro = db.session.get(User, ids['membro_outra_id'])
        assert not portal.usuario_atende_clinica(outro, clinica)

    pagina = _as(app, ids['laudante_id']).get(f'/resultados/clinicas/{clinica_id}/convite')
    assert pagina.status_code == 200
    assert 'wa.me/553171306615' in pagina.get_data(as_text=True)


def test_ativacao_aceita_celular_com_ou_sem_nono_digito(app, client):
    from services import portal_resultados as portal

    ids = _seed(app)
    clinica_id, token = _clinica_convidada_sem_exame(app, ids, telefone='3171306615')

    with app.app_context():
        clinica = db.session.get(Clinica, clinica_id)
        assert portal.contato_confere(clinica, telefone='(31) 97130-6615')
        assert portal.contato_confere(clinica, telefone='31 7130-6615')
        assert not portal.contato_confere(clinica, telefone='(31) 97130-6616')
        assert portal.finais_telefones_da_clinica(clinica) == ['6615']

    pagina = client.get(f'/resultados/acesso-clinica/{token}').get_data(as_text=True)
    assert 'termina em 6615' in pagina

    ativado = client.post(f'/resultados/acesso-clinica/{token}', data={
        'acao': 'ativar',
        'nome': 'Recepção Parceira',
        'email': 'recepcao-parceira@example.com',
        'telefone': '(31) 97130-6615',
        'senha': 'senha123',
        'confirmar_senha': 'senha123',
    })
    assert ativado.status_code == 302
    with app.app_context():
        usuario = User.query.filter_by(email='recepcao-parceira@example.com').one()
        assert db.session.get(Clinica, clinica_id).owner_id == usuario.id


def test_clinica_ve_pacientes_e_tutores_dos_laudos_liberados(app):
    ids = _seed(app)
    with app.app_context():
        exame = db.session.get(ExameImagem, ids['exame_id'])
        tutor = db.session.get(User, ids['tutor_id'])
        tutor.phone = '31988887777'
        # Segundo laudo do mesmo paciente e um não liberado de outro paciente.
        db.session.add(ExameImagem(
            animal_id=exame.animal_id,
            tutor_id=exame.tutor_id,
            clinica_requisitante_id=exame.clinica_requisitante_id,
            profissional_id=ids['laudante_id'],
            tipo_exame='Ultrassonografia abdominal',
            titulo='Ultrassonografia abdominal',
            data_exame=date(2026, 12, 11),
            descricao='Rins preservados.',
            status='liberado_para_clinica',
            liberado_para_clinica=True,
        ))
        oculto = Animal(name='Pipoca', user_id=ids['tutor_id'], clinica_id=exame.clinica_requisitante_id)
        db.session.add(oculto)
        db.session.flush()
        db.session.add(ExameImagem(
            animal_id=oculto.id,
            tutor_id=ids['tutor_id'],
            clinica_requisitante_id=exame.clinica_requisitante_id,
            profissional_id=ids['laudante_id'],
            tipo_exame='Ultrassonografia abdominal',
            titulo='Ultrassonografia abdominal',
            descricao='Não liberado.',
            status='finalizado',
            liberado_para_clinica=False,
        ))
        db.session.commit()

    html = _as(app, ids['membro_id']).get('/resultados').get_data(as_text=True)
    assert 'Pacientes examinados' in html
    secao = html.split('id="pacientes-examinados"', 1)[1].split('</section>', 1)[0]
    assert 'Sid' in secao
    assert 'Rosa Tutora' in secao
    assert '(31) 98888-7777' in secao
    assert 'último em 11/12/2026' in secao
    assert 'Pipoca' not in secao

    # Outra clínica não vê os pacientes desta.
    outra = _as(app, ids['membro_outra_id']).get('/resultados').get_data(as_text=True)
    assert 'Pacientes examinados' not in outra


def test_resumo_do_portal_traz_whatsapp_da_clinica_com_mensagem_pronta(app):
    from urllib.parse import unquote

    from services import portal_resultados as portal

    ids = _seed(app)
    with app.test_request_context('/'):
        exame = db.session.get(ExameImagem, ids['exame_id'])
        resumo = portal.resumo_portal(exame)
        assert resumo['publicado']
        assert resumo['whatsapp_url'].startswith('https://wa.me/5516999990000?text=')
        texto = unquote(resumo['whatsapp_url'].split('text=', 1)[1])
        assert 'Clínica Solicitante' in texto
        assert f'Protocolo {exame.id}' in texto

        exame.clinica_requisitante.telefone = None
        assert portal.whatsapp_url_clinica(exame).startswith('https://wa.me/?text=')

        exame.liberado_para_clinica = False
        assert portal.resumo_portal(exame)['whatsapp_url'] is None


def test_script_cadastra_clinicas_parceiras_sem_sobrescrever(app, monkeypatch):
    import importlib

    ids = _seed(app)
    with app.app_context():
        laudante = db.session.get(User, ids['laudante_id'])
        laudante.email = 'robson-script@example.com'
        # Clínica que já pediu exame, com nome do apelido e telefone próprio.
        angrisano = Clinica(nome='Angrisano', telefone='31999990000')
        # Homônima que nunca pediu exame: não pode ser tocada.
        homonima = Clinica(nome='Pet Center', telefone='16999990000')
        db.session.add_all([angrisano, homonima])
        db.session.flush()
        db.session.add(ExameImagem(
            animal_id=db.session.get(ExameImagem, ids['exame_id']).animal_id,
            tutor_id=ids['tutor_id'],
            clinica_requisitante_id=angrisano.id,
            profissional_id=laudante.id,
            tipo_exame='Ultrassonografia abdominal',
            titulo='Ultrassonografia abdominal',
            status='finalizado',
        ))
        db.session.commit()
        angrisano_id, homonima_id = angrisano.id, homonima.id
        total_antes = Clinica.query.count()

    script = importlib.import_module('scripts.cadastrar_clinicas_parceiras')
    monkeypatch.setattr('app.app', app)

    # Simulação não grava nada.
    assert script.main(['--laudante-email', 'robson-script@example.com']) == 0
    with app.app_context():
        assert Clinica.query.count() == total_antes

    assert script.main(['--laudante-email', 'robson-script@example.com', '--aplicar']) == 0
    with app.app_context():
        angrisano = db.session.get(Clinica, angrisano_id)
        assert angrisano.nome == 'Angrisano'
        assert angrisano.telefone == '31999990000'  # não sobrescreve
        assert angrisano.cnpj == '48.496.099/0001-90'
        assert angrisano.logotipo == '/static/clinicas_parceiras/angrisano.png'
        homonima = db.session.get(Clinica, homonima_id)
        assert homonima.telefone == '16999990000' and not homonima.logotipo
        criadas = Clinica.query.filter(Clinica.registered_by_id == ids['laudante_id']).all()
        nomes = {c.nome for c in criadas}
        assert 'Hospital Veterinário Pet Center' in nomes
        assert 'Centro Médico Veterinário Una Linha Verde' in nomes
        assert len(criadas) == len(script.CLINICAS) - 1
        convites = ExternalOnboardingInvite.query.filter_by(
            invite_type='clinic', created_by_id=ids['laudante_id'],
        ).count()
        assert convites == len(script.CLINICAS)
        total_depois = Clinica.query.count()

    # Rodar de novo não duplica.
    assert script.main(['--laudante-email', 'robson-script@example.com', '--aplicar']) == 0
    with app.app_context():
        assert Clinica.query.count() == total_depois
        assert ExternalOnboardingInvite.query.filter_by(
            invite_type='clinic', created_by_id=ids['laudante_id'],
        ).count() == len(script.CLINICAS)


# ---------------------------------------------------------------------------
# Galeria de imagens do exame e Google Drive do laudante
# ---------------------------------------------------------------------------

def _guardar_bytes_da_galeria(monkeypatch, enviados):
    """A galeria lê de volta o que o upload falso guardou em memória."""
    import services.exame_imagem_galeria as galeria

    monkeypatch.setattr(galeria, 'ler', lambda arquivo: enviados[arquivo.url.rsplit('/', 1)[-1]])


def test_imagens_ficam_na_galeria_do_laudo_para_laudante_e_clinica(app, monkeypatch):
    from models import ExameImagemArquivo

    enviados = _fake_upload(app, monkeypatch)
    _guardar_bytes_da_galeria(monkeypatch, enviados)
    ids = _seed(app)
    laudante = _as(app, ids['laudante_id'])
    resposta = laudante.post(
        f"/exames-imagem/{ids['exame_id']}/imagens",
        data={'imagens': [(io.BytesIO(_png()), 'a.png'), (io.BytesIO(_png((90, 90, 90))), 'b.png')]},
        content_type='multipart/form-data',
    )
    assert resposta.status_code == 302
    with app.app_context():
        arquivos = ExameImagemArquivo.query.filter_by(exame_imagem_id=ids['exame_id']).order_by(ExameImagemArquivo.ordem).all()
        assert [a.ordem for a in arquivos] == [1, 2]
        assert {a.origem for a in arquivos} == {'upload'}
        assert all('laudos_exames/imagens' in a.url for a in arquivos)
        arquivo_id = arquivos[0].id

    pagina = laudante.get(f"/resultados/laudo/{ids['exame_id']}").get_data(as_text=True)
    assert 'imagens-exame' in pagina and f"/resultados/laudo/{ids['exame_id']}/imagem/{arquivo_id}" in pagina

    clinica = _as(app, ids['membro_id'])
    assert 'imagens-exame' in clinica.get(f"/resultados/laudo/{ids['exame_id']}").get_data(as_text=True)
    imagem = clinica.get(f"/resultados/laudo/{ids['exame_id']}/imagem/{arquivo_id}")
    assert imagem.status_code == 302 and 'laudos_exames/imagens' in imagem.headers['Location']
    assert _as(app, ids['membro_outra_id']).get(f"/resultados/laudo/{ids['exame_id']}/imagem/{arquivo_id}").status_code in (403, 404)

    codigo = _codigo(app, ids['exame_id'])
    publica = _as(app, ids['tutor_id']).get(f"/resultados/{ids['exame_id']}/{codigo}")
    assert f"/resultados/{ids['exame_id']}/{codigo}/imagem/{arquivo_id}" in publica.get_data(as_text=True)
    assert _as(app, ids['tutor_id']).get(f"/resultados/{ids['exame_id']}/{codigo}/imagem/{arquivo_id}").status_code == 302
    assert _as(app, ids['tutor_id']).get(f"/resultados/{ids['exame_id']}/ERRADO23/imagem/{arquivo_id}").status_code == 404
    assert clinica.get(f"/resultados/laudo/{ids['exame_id']}/imagem/999999").status_code == 404

    # Refazer o PDF sem mandar as imagens de novo reaproveita as guardadas.
    with app.app_context():
        token = _mcp_token(ids['laudante_id'], 'profile exams:write exams:read')
    enviados.clear()
    monkeypatch.setattr('services.exame_imagem_galeria.ler', lambda arquivo: _png())
    resultado = _mcp_call(app.test_client(), token, 'montar_laudo_pdf_exame_imagem', {
        'exame_id': ids['exame_id'], 'confirmar_gravacao': 'sim',
    }).get_json()['result']['structuredContent']
    assert resultado['pdf_montado'] is True and resultado['imagens_incluidas'] == 2
    pdf = next(conteudo for nome, conteudo in enviados.items() if nome.endswith('.pdf'))
    assert _paginas(pdf) == 2  # texto + página com as 2 imagens
    with app.app_context():
        assert ExameImagemArquivo.query.filter_by(exame_imagem_id=ids['exame_id']).count() == 2


class _RespostaGoogle:
    def __init__(self, status=200, dados=None, texto=None):
        import json

        self.status_code = status
        self._dados = dados or {}
        self.text = texto if texto is not None else json.dumps(self._dados)
        self.content = self.text.encode()

    def json(self):
        return self._dados


class _GoogleFalso:
    """Imita o Google (tokens e Drive) e registra cada chamada."""

    def __init__(self, *, api_desativada=False):
        import requests as requests_real

        self.RequestException = requests_real.RequestException
        self.api_desativada = api_desativada
        self.chamadas = []
        self.criados = 0

    def post(self, url, params=None, data=None, headers=None, timeout=None):
        from services import google_drive

        self.chamadas.append(('POST', url, params or {}, data))
        if url == google_drive.google_login.TOKEN_ENDPOINT:
            if data.get('grant_type') == 'authorization_code':
                return _RespostaGoogle(200, {
                    'refresh_token': 'refresh-secreto',
                    'access_token': 'acesso-1',
                    'scope': 'openid email https://www.googleapis.com/auth/drive.file',
                    'id_token': 'id-token',
                })
            return _RespostaGoogle(200, {'access_token': 'acesso-2'})
        if url == google_drive.REVOKE_ENDPOINT:
            return _RespostaGoogle(200)
        if self.api_desativada:
            return _RespostaGoogle(403, texto='{"error": {"errors": [{"reason": "accessNotConfigured"}]}}')
        self.criados += 1
        return _RespostaGoogle(200, {'id': f'drive-{self.criados}'})

    def get(self, url, params=None, headers=None, timeout=None):
        self.chamadas.append(('GET', url, params or {}, None))
        return _RespostaGoogle(200, {'id': url.rsplit('/', 1)[-1], 'trashed': False})

    def patch(self, url, params=None, data=None, headers=None, timeout=None):
        self.chamadas.append(('PATCH', url, params or {}, None))
        return _RespostaGoogle(200, {'id': url.rsplit('/', 1)[-1]})

    def envios(self, metodo='POST'):
        return [c for c in self.chamadas if c[0] == metodo and 'upload/drive' in c[1]]


def _ligar_drive(app, monkeypatch, google):
    from services import google_drive, google_login

    monkeypatch.setitem(app.config, 'GOOGLE_OAUTH_CLIENT_ID', 'cliente-teste')
    monkeypatch.setitem(app.config, 'GOOGLE_OAUTH_CLIENT_SECRET', 'segredo-teste')
    monkeypatch.setitem(app.config, 'GOOGLE_DRIVE_ENABLED', '1')
    monkeypatch.setenv('FISCAL_MASTER_KEY', 'test-master-key')
    monkeypatch.setattr(google_drive, 'requests', google)
    monkeypatch.setattr(google_login, 'verify_id_token', lambda token: {'email': 'robson-drive@gmail.com'})


def _conectar_drive(app, cliente):
    from services import google_drive

    ida = cliente.post('/resultados/google-drive/conectar')
    assert ida.status_code == 302
    destino = ida.headers['Location']
    assert destino.startswith('https://accounts.google.com/')
    assert 'drive.file' in destino and 'access_type=offline' in destino
    assert '%2Fauth%2Fgoogle%2Fcallback' in destino
    with cliente.session_transaction() as sess:
        state = sess[google_drive.STATE_SESSION_KEY]
    volta = cliente.get(f'/auth/google/callback?state={state}&code=codigo-google')
    assert volta.status_code == 302 and '/resultados/google-drive' in volta.headers['Location']
    return volta


def test_laudante_conecta_drive_e_laudo_vai_para_a_pasta(app, monkeypatch):
    from models import ExameImagemDrive, GoogleDriveConexao

    enviados = _fake_upload(app, monkeypatch)
    _guardar_bytes_da_galeria(monkeypatch, enviados)
    google = _GoogleFalso()
    _ligar_drive(app, monkeypatch, google)
    ids = _seed(app)
    assert _as(app, ids['tutor_id']).get('/resultados/google-drive').status_code in (403, 404)
    # A equipe da clínica vê só o cartão do Drive da clínica, não o do laudante.
    pagina_clinica = _as(app, ids['membro_id']).get('/resultados/google-drive').get_data(as_text=True)
    assert 'id="botao-conectar-drive-clinica-' in pagina_clinica and 'id="botao-conectar-drive"' not in pagina_clinica
    laudante = _as(app, ids['laudante_id'])

    pagina = laudante.get('/resultados/google-drive')
    assert pagina.status_code == 200 and 'botao-conectar-drive' in pagina.get_data(as_text=True)

    _conectar_drive(app, laudante)
    with app.app_context():
        conexao = GoogleDriveConexao.query.filter_by(user_id=ids['laudante_id']).one()
        assert conexao.ativo and conexao.google_email == 'robson-drive@gmail.com'
        assert conexao.refresh_token and 'refresh-secreto' not in conexao.refresh_token
        assert conexao.pasta_raiz_id  # a pasta raiz já nasce ao conectar
    assert 'Conectado' in laudante.get('/resultados/google-drive').get_data(as_text=True)

    resposta = laudante.post(
        f"/exames-imagem/{ids['exame_id']}/imagens",
        data={'imagens': [(io.BytesIO(_png()), 'a.png'), (io.BytesIO(_png((90, 90, 90))), 'b.png')]},
        content_type='multipart/form-data',
    )
    assert resposta.status_code == 302
    nomes_pastas = [c[3] for c in google.chamadas if c[0] == 'POST' and c[1] == 'https://www.googleapis.com/drive/v3/files']
    assert len(nomes_pastas) == 2  # pasta raiz (criada ao conectar) + pasta do exame
    assert 'Laudos' in nomes_pastas[0]
    assert len(google.envios()) == 1  # só o PDF: as imagens não vão ao Drive
    assert all(b'Content-Type: application/pdf' in c[3] for c in google.envios())
    with app.app_context():
        registro = ExameImagemDrive.query.filter_by(exame_imagem_id=ids['exame_id']).one()
        assert registro.status == 'enviado' and registro.pasta_id and registro.pdf_id
        assert registro.imagens_enviadas == 0
        conexao = GoogleDriveConexao.query.filter_by(user_id=ids['laudante_id']).one()
        assert conexao.pasta_raiz_id and conexao.ultimo_envio_em

    pagina = laudante.get(f"/resultados/laudo/{ids['exame_id']}").get_data(as_text=True)
    assert 'Abrir pasta do exame' in pagina and 'drive.google.com/drive/folders/' in pagina

    # Pelo Claude com imagens do próprio Drive: só o PDF é atualizado lá.
    import security.url_safe as url_safe

    monkeypatch.setattr(url_safe, 'safe_fetch_url', lambda url, **kwargs: url_safe.SafeURLResponse(200, {'Content-Type': 'image/jpeg'}, _png()))
    with app.app_context():
        token = _mcp_token(ids['laudante_id'], 'profile exams:write exams:read')
    antes = len(google.envios())
    resultado = _mcp_call(app.test_client(), token, 'montar_laudo_pdf_exame_imagem', {
        'exame_id': ids['exame_id'],
        'imagens': ['https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0/view'],
        'confirmar_gravacao': 'sim',
    }).get_json()['result']['structuredContent']
    assert resultado['pdf_montado'] is True
    assert len(google.envios()) == antes  # nada novo criado: só o PDF, substituído
    assert len(google.envios('PATCH')) == 1  # PDF substituído no mesmo arquivo

    # Desconectar revoga a autorização e para os envios.
    assert laudante.post('/resultados/google-drive/desconectar').status_code == 302
    assert any(c[1].endswith('/revoke') for c in google.chamadas)
    with app.app_context():
        conexao = GoogleDriveConexao.query.filter_by(user_id=ids['laudante_id']).one()
        assert conexao.ativo is False and conexao.refresh_token is None


def test_falha_no_drive_nao_impede_o_laudo(app, monkeypatch):
    from models import ExameImagemDrive, GoogleDriveConexao

    _fake_upload(app, monkeypatch)
    google = _GoogleFalso(api_desativada=True)
    _ligar_drive(app, monkeypatch, google)
    ids = _seed(app)
    laudante = _as(app, ids['laudante_id'])
    _conectar_drive(app, laudante)
    # O teste feito ao conectar já avisa que a API não está ativa.
    assert 'API do Google Drive' in laudante.get('/resultados/google-drive').get_data(as_text=True)

    resposta = laudante.post(
        f"/exames-imagem/{ids['exame_id']}/imagens",
        data={'imagens': [(io.BytesIO(_png()), 'a.png')]},
        content_type='multipart/form-data',
    )
    assert resposta.status_code == 302
    with app.app_context():
        exame = db.session.get(ExameImagem, ids['exame_id'])
        assert exame.arquivo_pdf_url and exame.liberado_para_clinica is True
        registro = ExameImagemDrive.query.filter_by(exame_imagem_id=ids['exame_id']).one()
        assert registro.status == 'erro' and 'API do Google Drive' in registro.erro
        assert 'API do Google Drive' in GoogleDriveConexao.query.filter_by(user_id=ids['laudante_id']).one().ultimo_erro
    assert 'Não foi possível salvar no Google Drive' in laudante.get(f"/resultados/laudo/{ids['exame_id']}").get_data(as_text=True)


def test_conectar_drive_fica_oculto_sem_liberacao(app, monkeypatch):
    from services import google_drive

    monkeypatch.setitem(app.config, 'GOOGLE_OAUTH_CLIENT_ID', 'cliente-teste')
    monkeypatch.setitem(app.config, 'GOOGLE_OAUTH_CLIENT_SECRET', 'segredo-teste')
    monkeypatch.setitem(app.config, 'GOOGLE_DRIVE_ENABLED', None)
    monkeypatch.delenv('GOOGLE_DRIVE_ENABLED', raising=False)
    ids = _seed(app)
    laudante = _as(app, ids['laudante_id'])
    pagina = laudante.get('/resultados/google-drive').get_data(as_text=True)
    assert 'botao-conectar-drive' not in pagina and 'sendo liberada' in pagina
    assert 'google.com' not in laudante.post('/resultados/google-drive/conectar').headers['Location']
    with laudante.session_transaction() as sess:
        assert google_drive.STATE_SESSION_KEY not in sess


def test_callback_do_google_continua_fazendo_login(app, client, monkeypatch):
    """O retorno do Drive não interfere no login com Google (state diferente)."""
    from services import google_drive, google_login

    monkeypatch.setitem(app.config, 'GOOGLE_OAUTH_CLIENT_ID', 'cliente-teste')
    monkeypatch.setitem(app.config, 'GOOGLE_OAUTH_CLIENT_SECRET', 'segredo-teste')
    with client.session_transaction() as sess:
        sess[google_drive.STATE_SESSION_KEY] = 'estado-drive'
        sess[google_login.STATE_SESSION_KEY] = 'estado-login'
    monkeypatch.setattr(google_login, 'exchange_code', lambda code, redirect_uri: 'id-token')
    monkeypatch.setattr(google_login, 'verify_id_token', lambda token: {'email': 'novo-google@example.com', 'email_verified': True, 'name': 'Novo Google'})
    resposta = client.get('/auth/google/callback?state=estado-login&code=abc')
    assert resposta.status_code == 302
    assert '/resultados/google-drive' not in resposta.headers['Location']
    with client.session_transaction() as sess:
        assert sess.get(google_drive.STATE_SESSION_KEY) == 'estado-drive'


# ---------------------------------------------------------------------------
# Clínica pelo nome curto (Claude/MCP) e convite com WhatsApp sem laudo
# ---------------------------------------------------------------------------

_PARCEIRAS = [
    'UBS Vet - Clínica Veterinária 24h',
    'Hospital Veterinário Pet Center',
    'Betim Pet Clínica Veterinária',
    'Centro Médico Veterinário Una Linha Verde',
    'Centro Médico Veterinário Una Liberdade',
    'Solares Clínica Veterinária',
    'Hospital Veterinário Angrisano - Céu Azul',
]


def _parceiras_convidadas(app, ids):
    with app.app_context():
        por_nome = {}
        for nome in _PARCEIRAS:
            clinica = Clinica(nome=nome, telefone='3132362371')
            db.session.add(clinica)
            db.session.flush()
            db.session.add(ExternalOnboardingInvite(
                token=f'tok-{clinica.id}', invite_type='clinic', clinica_id=clinica.id,
                created_by_id=ids['laudante_id'], expires_at=utcnow() + timedelta(days=30),
            ))
            por_nome[nome] = clinica.id
        db.session.commit()
        return por_nome


def test_clinica_atendida_e_achada_pelo_nome_curto(app):
    from app import _integration_find_or_create_external_clinic
    from services.portal_resultados import localizar_clinica_atendida

    ids = _seed(app)
    parceiras = _parceiras_convidadas(app, ids)
    esperado = {
        'UBS Pet': 'UBS Vet - Clínica Veterinária 24h',
        'Clinica veterinaria ubs pet': 'UBS Vet - Clínica Veterinária 24h',
        'Pet Center': 'Hospital Veterinário Pet Center',
        'Petcenter': 'Hospital Veterinário Pet Center',
        'Angrisano Céu Azul': 'Hospital Veterinário Angrisano - Céu Azul',
        'clinica angrisano': 'Hospital Veterinário Angrisano - Céu Azul',
        'Una Linha Verde': 'Centro Médico Veterinário Una Linha Verde',
        'Clinica veterinaria Solaris (barreiro)': 'Solares Clínica Veterinária',
        'Betim Pet': 'Betim Pet Clínica Veterinária',
        'Clínica Solicitante': 'Clínica Solicitante',
    }
    with app.app_context():
        laudante = db.session.get(User, ids['laudante_id'])
        for consulta, nome in esperado.items():
            clinica, candidatas = localizar_clinica_atendida(laudante, consulta)
            assert clinica is not None and clinica.nome == nome, (consulta, candidatas)
        clinica, candidatas = localizar_clinica_atendida(laudante, 'Una')
        assert clinica is None and len(candidatas) == 2
        assert localizar_clinica_atendida(laudante, 'Clínica Amigo Fiel') == (None, [])
        # Outro usuário não "acha" as clínicas do laudante.
        outro = db.session.get(User, ids['membro_outra_id'])
        assert localizar_clinica_atendida(outro, 'UBS Pet') == (None, [])

        total = Clinica.query.count()
        clinica, criada = _integration_find_or_create_external_clinic(laudante, {'nome': 'UBS Pet'}, aproximado=True)
        assert clinica.id == parceiras['UBS Vet - Clínica Veterinária 24h'] and criada is False
        try:
            _integration_find_or_create_external_clinic(laudante, {'nome': 'Una'}, aproximado=True)
        except ValueError as exc:
            assert 'Una Liberdade' in str(exc) and 'clinica_id' in str(exc)
        else:
            raise AssertionError('nome ambíguo deveria pedir escolha')
        nova, criada = _integration_find_or_create_external_clinic(laudante, {'nome': 'Una Centro', 'criar_nova': True}, aproximado=True)
        assert criada is True and Clinica.query.count() == total + 1
        # Sem aproximação (página web), o comportamento antigo continua.
        exata, criada = _integration_find_or_create_external_clinic(laudante, {'nome': 'UBS Pet'})
        assert criada is True and exata.id != parceiras['UBS Vet - Clínica Veterinária 24h']
        db.session.rollback()


def _clinica_alfa_atendida(app, ids, **dados):
    with app.app_context():
        alfa = Clinica(nome='Clínica Teste Portal Alfa', telefone='31900000001', **dados)
        db.session.add(alfa)
        db.session.flush()
        db.session.add(ExternalOnboardingInvite(
            token=f'tok-alfa-{alfa.id}', invite_type='clinic', clinica_id=alfa.id,
            created_by_id=ids['laudante_id'], expires_at=utcnow() + timedelta(days=30),
        ))
        db.session.commit()
        return alfa.id


def test_nome_que_diverge_nao_leva_o_laudo_para_outra_clinica(app):
    """"Teste Portal Beta" é outra clínica: nunca cai na "Teste Portal Alfa"."""
    from app import _integration_find_or_create_external_clinic
    from services.portal_resultados import localizar_clinica_atendida

    ids = _seed(app)
    parceiras = _parceiras_convidadas(app, ids)
    alfa_id = _clinica_alfa_atendida(app, ids)
    with app.app_context():
        alfa = db.session.get(Clinica, alfa_id)
        laudante = db.session.get(User, ids['laudante_id'])

        # Na tela de cadastro aparece como parecida, para conferir; nunca é escolhida sozinha.
        assert localizar_clinica_atendida(laudante, 'Clínica Teste Portal Beta') == (None, [alfa])
        assert localizar_clinica_atendida(laudante, 'Clínica Teste Portal Beta', incluir_divergentes=False) == (None, [])
        assert localizar_clinica_atendida(laudante, 'Teste Portal Alfa') == (alfa, [])
        # Os nomes curtos das parceiras continuam sendo achados.
        assert localizar_clinica_atendida(laudante, 'UBS Pet')[0].id == parceiras['UBS Vet - Clínica Veterinária 24h']
        assert localizar_clinica_atendida(laudante, 'Clinica veterinaria Solaris (barreiro)')[0].id == parceiras['Solares Clínica Veterinária']

        # Pelo MCP, sem perguntar nada ao laudante: cadastra a clínica nova.
        total = Clinica.query.count()
        beta, criada = _integration_find_or_create_external_clinic(
            laudante, {'nome': 'Clínica Teste Portal Beta'}, aproximado=True,
        )
        assert criada is True and beta.id != alfa_id and Clinica.query.count() == total + 1
        db.session.rollback()


def test_mcp_laudo_de_nome_parecido_vai_so_para_a_propria_clinica(app, client, monkeypatch):
    from services.portal_resultados import exames_recebidos

    _fake_upload(app, monkeypatch)
    ids = _seed(app)
    alfa_id = _clinica_alfa_atendida(app, ids, email='alfa@clinica-teste.com.br')
    with app.app_context():
        equipe_alfa = User(name='Equipe Alfa', email='equipe-alfa@example.com', role='adotante', worker='colaborador', clinica_id=alfa_id)
        equipe_alfa.set_password('secret123')
        db.session.add(equipe_alfa)
        db.session.commit()
        equipe_alfa_id = equipe_alfa.id
        token = _mcp_token(ids['laudante_id'], 'profile exams:write exams:read tutors:write pets:write')
    resposta = _mcp_call(client, token, 'registrar_laudo_imagem', {
        'tipo_exame': 'Ultrassonografia abdominal', 'data_exame': '2026-12-05',
        'nome_clinica': 'Clínica Teste Portal Beta', 'email_clinica': 'beta@clinica-teste.com.br',
        'nome_animal': 'Mel', 'nome_tutor': 'Carla', 'laudo_texto': 'Baço aumentado.', 'confirmar_gravacao': 'sim',
    }).get_json()
    dados = resposta['result']['structuredContent']
    beta_id = dados['clinica']['id']
    assert beta_id != alfa_id and dados['clinica']['nome'] == 'Clínica Teste Portal Beta'
    assert dados['portal_resultado']['publicado'] is True
    with app.app_context():
        assert db.session.get(Clinica, alfa_id).owner_id is None
        assert ExameImagem.query.filter_by(clinica_requisitante_id=alfa_id).count() == 0
        exame = db.session.get(ExameImagem, dados['exame']['id'])
        assert exame.clinica_requisitante_id == beta_id and exame.liberado_para_clinica is True
        # A equipe da Alfa não recebe o laudo da Beta.
        assert exames_recebidos(db.session.get(User, equipe_alfa_id)) == []
        dono_beta = db.session.get(User, db.session.get(Clinica, beta_id).owner_id)
        assert dono_beta.email == 'beta@clinica-teste.com.br'
    client_alfa = _as(app, equipe_alfa_id)
    assert client_alfa.get(f"/resultados/laudo/{dados['exame']['id']}").status_code in (403, 404)


def test_email_informado_no_laudo_nao_vira_dono_de_clinica_alheia(app):
    """Só o e-mail da própria clínica cria o responsável; conta de fora nunca vira dona."""
    from app import _integration_ensure_clinic_admin_user

    ids = _seed(app)
    with app.app_context():
        com_email = Clinica(nome='Clínica Com E-mail', email='contato@com-email.com.br')
        sem_dono = Clinica(nome='Clínica Sem Dono')
        db.session.add_all([com_email, sem_dono])
        db.session.flush()

        dono, criado = _integration_ensure_clinic_admin_user(com_email, email='outra-pessoa@example.com')
        assert criado is True and dono.email == 'contato@com-email.com.br'
        assert User.query.filter_by(email='outra-pessoa@example.com').count() == 0

        # Conta existente de outra clínica (ou de ninguém) não ganha a clínica.
        membro_outra = db.session.get(User, ids['membro_outra_id'])
        dono, criado = _integration_ensure_clinic_admin_user(sem_dono, email=membro_outra.email)
        assert dono is None and criado is False and sem_dono.owner_id is None
        tutor = db.session.get(User, ids['tutor_id'])
        tutor.clinica_id = None
        dono, criado = _integration_ensure_clinic_admin_user(sem_dono, email=tutor.email)
        assert dono is None and sem_dono.owner_id is None
        db.session.rollback()


def test_mcp_laudo_final_vai_direto_para_a_clinica(app, client, monkeypatch):
    """Sem passo extra: laudo dado como pronto aparece para a clínica solicitante."""
    _fake_upload(app, monkeypatch)
    ids = _seed(app)
    with app.app_context():
        token = _mcp_token(ids['laudante_id'], 'profile exams:write exams:read tutors:write pets:write')
    base = {
        'tipo_exame': 'Ultrassonografia abdominal', 'data_exame': '2026-12-10',
        'nome_clinica': 'Clínica Solicitante', 'nome_tutor': 'Rosa Tutora', 'nome_animal': 'Sid',
        'descricao': 'Fígado sem alterações.', 'impressao_diagnostica': 'Sem alterações.', 'confirmar_gravacao': 'sim',
    }
    pronto = _mcp_call(client, token, 'criar_exame_imagem', {**base, 'status': 'finalizado'}).get_json()
    pronto_id = json.loads(pronto['result']['content'][0]['text'])['exame']['id']
    rascunho = _mcp_call(client, token, 'criar_exame_imagem', base).get_json()
    rascunho_id = json.loads(rascunho['result']['content'][0]['text'])['exame']['id']
    with app.app_context():
        assert db.session.get(ExameImagem, pronto_id).liberado_para_clinica is True
        # Rascunho continua privado até o laudante dar como pronto.
        assert not db.session.get(ExameImagem, rascunho_id).liberado_para_clinica

    # Enviar o PDF pelo link do MCP é dar o laudo como pronto.
    laudante = _as(app, ids['laudante_id'])
    response = laudante.post(
        f'/exames-imagem/{rascunho_id}/anexar-pdf',
        data={'arquivo_pdf': (io.BytesIO(b'%PDF-1.4\nus'), 'US_Sid.pdf')},
        content_type='multipart/form-data',
    )
    assert response.status_code == 302
    with app.app_context():
        exame = db.session.get(ExameImagem, rascunho_id)
        assert exame.liberado_para_clinica is True and exame.status == 'liberado_para_clinica'
        clinica_id = exame.clinica_requisitante_id
    membro = _as(app, ids['membro_id'])
    assert membro.get(f'/resultados/laudo/{rascunho_id}').status_code == 200
    outra = _as(app, ids['membro_outra_id'])
    assert outra.get(f'/resultados/laudo/{rascunho_id}').status_code in (403, 404)
    with app.app_context():
        assert db.session.get(Clinica, clinica_id).nome == 'Clínica Solicitante'


def test_mcp_registra_laudo_para_clinica_pelo_nome_curto(app, client, monkeypatch):
    _fake_upload(app, monkeypatch)
    ids = _seed(app)
    parceiras = _parceiras_convidadas(app, ids)
    with app.app_context():
        token = _mcp_token(ids['laudante_id'], 'profile exams:write exams:read tutors:write pets:write')
        total = Clinica.query.count()
    resposta = _mcp_call(client, token, 'registrar_laudo_imagem', {
        'tipo_exame': 'Ultrassonografia abdominal', 'data_exame': '2026-12-10',
        'nome_clinica': 'Clinica veterinaria ubs pet', 'nome_animal': 'Gueto', 'nome_tutor': 'Ana Paula',
        'especie': 'Canina', 'laudo_texto': 'Fígado sem alterações.', 'confirmar_gravacao': 'sim',
    }).get_json()
    assert 'result' in resposta, resposta
    dados = resposta['result']['structuredContent']
    assert dados['clinica']['id'] == parceiras['UBS Vet - Clínica Veterinária 24h']
    ambiguo = _mcp_call(client, token, 'registrar_laudo_imagem', {
        'tipo_exame': 'Ultrassonografia abdominal', 'data_exame': '2026-12-10',
        'nome_clinica': 'Una', 'nome_animal': 'Bidu', 'nome_tutor': 'Carlos',
        'laudo_texto': 'Sem alterações.', 'confirmar_gravacao': 'sim',
    }).get_json()
    assert 'error' in ambiguo and 'clinica_id' in ambiguo['error']['message']
    escolhido = _mcp_call(client, token, 'registrar_laudo_imagem', {
        'tipo_exame': 'Ultrassonografia abdominal', 'data_exame': '2026-12-10',
        'nome_clinica': 'Una', 'clinica_id': parceiras['Centro Médico Veterinário Una Liberdade'],
        'nome_animal': 'Bidu', 'nome_tutor': 'Carlos', 'laudo_texto': 'Sem alterações.', 'confirmar_gravacao': 'sim',
    }).get_json()
    assert escolhido['result']['structuredContent']['clinica']['id'] == parceiras['Centro Médico Veterinário Una Liberdade']
    with app.app_context():
        assert Clinica.query.count() == total


def test_mcp_convite_de_clinica_atendida_sem_laudo_traz_whatsapp(app, client):
    ids = _seed(app)
    parceiras = _parceiras_convidadas(app, ids)
    with app.app_context():
        token = _mcp_token(ids['laudante_id'], 'profile exams:write exams:read')
        estranha = Clinica(nome='Clínica Desconhecida', telefone='3130000000')
        db.session.add(estranha)
        db.session.commit()
        estranha_id = estranha.id
    resposta = _mcp_call(client, token, 'gerar_convite_primeiro_acesso_clinica', {
        'nome_clinica': 'Solaris', 'confirmar_gravacao': 'sim',
    }).get_json()
    convite = resposta['result']['structuredContent']['convite']
    assert convite['clinica_id'] == parceiras['Solares Clínica Veterinária']
    assert '/resultados/acesso-clinica/' in convite['acesso_url']
    assert convite['whatsapp_url'].startswith('https://wa.me/553132362371?text=')
    assert 'Solares' in convite['mensagem_whatsapp']

    negado = _mcp_call(client, token, 'gerar_convite_primeiro_acesso_clinica', {
        'clinica_id': estranha_id, 'confirmar_gravacao': 'sim',
    }).get_json()
    assert 'error' in negado

    # Com exame continua como antes e também traz o WhatsApp.
    com_exame = _mcp_call(client, token, 'gerar_convite_primeiro_acesso_clinica', {
        'nome_clinica': 'Clínica Solicitante', 'exame_id': ids['exame_id'], 'confirmar_gravacao': 'sim',
    }).get_json()['result']['structuredContent']['convite']
    assert com_exame['exame_id'] == ids['exame_id'] and com_exame['whatsapp_url']


def test_clinica_conecta_o_proprio_drive_e_recebe_os_laudos_liberados(app, monkeypatch):
    from models import Clinica, ExameImagemArquivo, ExameImagemDriveClinica, GoogleDriveConexao, GoogleDriveConexaoClinica
    import services.exame_imagem_galeria as galeria

    enviados = _fake_upload(app, monkeypatch)
    monkeypatch.setattr(galeria, 'ler', lambda arquivo: _png())
    monkeypatch.setattr(galeria, 'ler_url', lambda url, **kwargs: b'%PDF-1.4 laudo ' + url.encode())
    google = _GoogleFalso()
    _ligar_drive(app, monkeypatch, google)
    ids = _seed(app, pdf_url='/static/uploads/laudos_exames/primeiro.pdf')
    with app.app_context():
        clinica_id = db.session.get(ExameImagem, ids['exame_id']).clinica_requisitante_id
        outra_id = Clinica.query.filter_by(nome='Outra Clínica').one().id

    # Quem não é da equipe não conecta o Drive da clínica.
    assert _as(app, ids['membro_outra_id']).post('/resultados/google-drive/conectar', data={'clinica_id': clinica_id}).status_code in (403, 404)

    membro = _as(app, ids['membro_id'])
    assert 'Receber uma cópia de cada laudo no Google Drive' in membro.get('/resultados').get_data(as_text=True)
    ida = membro.post('/resultados/google-drive/conectar', data={'clinica_id': clinica_id})
    assert ida.status_code == 302 and 'drive.file' in ida.headers['Location']
    with membro.session_transaction() as sess:
        state = sess['google_drive_oauth_state']
    volta = membro.get(f'/auth/google/callback?state={state}&code=codigo-clinica')
    assert volta.status_code == 302

    with app.app_context():
        conexao = GoogleDriveConexaoClinica.query.filter_by(clinica_id=clinica_id).one()
        assert conexao.ativo and conexao.user_id == ids['membro_id'] and conexao.pasta_raiz_id
        assert 'refresh-secreto' not in conexao.refresh_token
        # O Drive da clínica não vira o Drive pessoal de ninguém.
        assert GoogleDriveConexao.query.count() == 0
        # O laudo que já estava liberado foi copiado ao conectar.
        registro = ExameImagemDriveClinica.query.filter_by(exame_imagem_id=ids['exame_id'], clinica_id=clinica_id).one()
        assert registro.status == 'enviado' and registro.pdf_id
        assert registro.pdf_url == '/static/uploads/laudos_exames/primeiro.pdf'
    pastas = [c[3] for c in google.chamadas if c[0] == 'POST' and c[1] == 'https://www.googleapis.com/drive/v3/files']
    assert 'Laudos recebidos' in pastas[0] and 'Robson Laudante' in pastas[1]
    assert len(google.envios()) == 1  # só o PDF: o exame não tinha imagens

    # Nada mudou: nova visita ao portal não reenvia nada.
    membro.get('/resultados')
    assert len(google.envios()) == 1

    # O laudante monta o PDF com imagens: a clínica recebe só o PDF novo.
    laudante = _as(app, ids['laudante_id'])
    resposta = laudante.post(
        f"/exames-imagem/{ids['exame_id']}/imagens",
        data={'imagens': [(io.BytesIO(_png()), 'a.png'), (io.BytesIO(_png((90, 90, 90))), 'b.png')]},
        content_type='multipart/form-data',
    )
    assert resposta.status_code == 302
    assert len(google.envios()) == 1  # nenhuma imagem enviada
    assert len(google.envios('PATCH')) == 1  # PDF substituído no mesmo arquivo
    with app.app_context():
        registro = ExameImagemDriveClinica.query.filter_by(exame_imagem_id=ids['exame_id'], clinica_id=clinica_id).one()
        assert registro.imagens_enviadas == 0
        assert registro.pdf_url == db.session.get(ExameImagem, ids['exame_id']).arquivo_pdf_url
        assert GoogleDriveConexaoClinica.query.filter_by(clinica_id=outra_id).first() is None

    # A clínica desconecta: revoga e para os envios.
    membro = _as(app, ids['membro_id'])
    assert membro.post('/resultados/google-drive/desconectar', data={'clinica_id': clinica_id}).status_code == 302
    with app.app_context():
        conexao = GoogleDriveConexaoClinica.query.filter_by(clinica_id=clinica_id).one()
        assert conexao.ativo is False and conexao.refresh_token is None


def test_falha_no_drive_da_clinica_nao_bloqueia_e_retoma_depois(app, monkeypatch):
    from models import ExameImagemDriveClinica, GoogleDriveConexaoClinica
    from services import google_drive
    import services.exame_imagem_galeria as galeria

    _fake_upload(app, monkeypatch)
    monkeypatch.setattr(galeria, 'ler_url', lambda url, **kwargs: b'%PDF-1.4 laudo')
    google = _GoogleFalso()
    _ligar_drive(app, monkeypatch, google)
    ids = _seed(app, liberado_clinica=False, pdf_url='/static/uploads/laudos_exames/l.pdf')
    with app.app_context():
        clinica_id = db.session.get(ExameImagem, ids['exame_id']).clinica_requisitante_id
    membro = _as(app, ids['membro_id'])
    membro.post('/resultados/google-drive/conectar', data={'clinica_id': clinica_id})
    with membro.session_transaction() as sess:
        state = sess['google_drive_oauth_state']
    membro.get(f'/auth/google/callback?state={state}&code=codigo-clinica')

    # A API cai: liberar o laudo continua funcionando.
    google.api_desativada = True
    with app.app_context():
        token = _mcp_token(ids['laudante_id'], 'profile exams:write exams:read')
    liberado = _mcp_call(app.test_client(), token, 'liberar_exame_para_clinica', {
        'exame_id': ids['exame_id'], 'confirmar_gravacao': 'sim',
    }).get_json()
    assert 'result' in liberado, liberado
    with app.app_context():
        assert db.session.get(ExameImagem, ids['exame_id']).liberado_para_clinica is True
        registro = ExameImagemDriveClinica.query.filter_by(exame_imagem_id=ids['exame_id']).one()
        assert registro.status == 'erro' and 'API do Google Drive' in registro.erro
        assert 'API do Google Drive' in GoogleDriveConexaoClinica.query.one().ultimo_erro

    # A API volta: a próxima rodada completa o que faltou.
    google.api_desativada = False
    with app.app_context():
        assert google_drive.sincronizar_clinica(clinica_id) == 1
        registro = ExameImagemDriveClinica.query.filter_by(exame_imagem_id=ids['exame_id']).one()
        assert registro.status == 'enviado' and registro.erro is None
        assert google_drive.sincronizar_clinica(clinica_id) == 0


# ---------------------------------------------------------------------------
# Laudante cadastra as clínicas que atende e envia o link de acesso
# ---------------------------------------------------------------------------

def _anonimo(app):
    from flask import g

    g.pop('_login_user', None)
    return app.test_client()


def _emails_enviados(monkeypatch):
    from extensions import mail

    enviados = []
    monkeypatch.setattr(mail, 'send', lambda mensagem: enviados.append(mensagem))
    return enviados


def test_laudante_cadastra_clinica_nova_e_recebe_link_pronto(app, monkeypatch):
    ids = _seed(app)
    enviados = _emails_enviados(monkeypatch)
    laudante = _as(app, ids['laudante_id'])

    portal = laudante.get('/resultados').get_data(as_text=True)
    assert '/resultados/clinicas/nova' in portal
    assert laudante.get('/resultados/clinicas/nova').status_code == 200

    resposta = laudante.post('/resultados/clinicas/nova', data={
        'nome': '  Hospital   Veterinário Bom Pastor ', 'telefone': '(31) 98888-7777',
        'email': 'Contato@BomPastor.vet.br', 'endereco': 'Contagem - MG', 'enviar_email': '1',
    })
    assert resposta.status_code == 302
    with app.app_context():
        clinica = Clinica.query.filter_by(nome='Hospital Veterinário Bom Pastor').one()
        assert clinica.email == 'contato@bompastor.vet.br'
        assert clinica.endereco == 'Contagem - MG'
        assert clinica.owner_id is None
        convite = ExternalOnboardingInvite.query.filter_by(clinica_id=clinica.id, invite_type='clinic').one()
        assert convite.created_by_id == ids['laudante_id']
        clinica_id, token = clinica.id, convite.token
    assert resposta.headers['Location'].endswith(f'/resultados/clinicas/{clinica_id}/convite?nova=1')

    # O link segue também por e-mail, com a concordância certa ("o Hospital").
    assert len(enviados) == 1
    assert enviados[0].recipients == ['contato@bompastor.vet.br']
    assert token in enviados[0].body
    assert 'para o Hospital Veterinário Bom Pastor' in enviados[0].body

    pagina = laudante.get(f'/resultados/clinicas/{clinica_id}/convite?nova=1').get_data(as_text=True)
    assert 'Passo 2 de 2' in pagina
    assert f'/resultados/acesso-clinica/{token}' in pagina
    assert 'wa.me/5531988887777' in pagina
    assert 'da Hospital' not in pagina

    # A clínica passa a aparecer na lista do laudante e na liberação dos laudos.
    portal = laudante.get('/resultados').get_data(as_text=True)
    assert 'Hospital Veterinário Bom Pastor' in portal
    with app.app_context():
        from services import portal_resultados as portal_svc

        laudante_user = db.session.get(User, ids['laudante_id'])
        assert clinica_id in {c.id for c in portal_svc.clinicas_destino(laudante_user)}


def test_cadastro_de_clinica_confirma_nome_parecido_e_nao_duplica(app, monkeypatch):
    ids = _seed(app)
    _emails_enviados(monkeypatch)
    laudante = _as(app, ids['laudante_id'])

    parecida = laudante.post('/resultados/clinicas/nova', data={'nome': 'Solicitante', 'telefone': '31977776666'})
    assert parecida.status_code == 200
    html = parecida.get_data(as_text=True)
    assert 'nome parecido' in html and 'Clínica Solicitante' in html
    with app.app_context():
        assert Clinica.query.filter(Clinica.nome.ilike('%solicitante%')).count() == 1

    nova = laudante.post('/resultados/clinicas/nova', data={
        'nome': 'Solicitante', 'telefone': '31977776666', 'criar_nova': '1',
    })
    assert nova.status_code == 302
    with app.app_context():
        assert Clinica.query.filter_by(nome='Solicitante').count() == 1

    # Mesmo nome de uma clínica já cadastrada: reaproveita sem trocar os dados dela.
    exata = laudante.post('/resultados/clinicas/nova', data={
        'nome': 'outra clínica', 'telefone': '31955554444', 'criar_nova': '1',
    })
    assert exata.status_code == 302
    with app.app_context():
        outras = Clinica.query.filter(db.func.lower(Clinica.nome) == 'outra clínica').all()
        assert len(outras) == 1
        assert outras[0].telefone == '31955554444'  # estava vazio: preenchido
    laudante.post('/resultados/clinicas/nova', data={
        'nome': 'Outra Clínica', 'telefone': '31911112222', 'criar_nova': '1',
    })
    with app.app_context():
        assert Clinica.query.filter_by(nome='Outra Clínica').one().telefone == '31955554444'


def test_cadastro_de_clinica_valida_dados_e_exige_laudante(app):
    ids = _seed(app)
    laudante = _as(app, ids['laudante_id'])
    with app.app_context():
        total = Clinica.query.count()

    sem_contato = laudante.post('/resultados/clinicas/nova', data={'nome': 'Clínica Sem Contato'})
    assert sem_contato.status_code == 400
    assert 'WhatsApp ou o e-mail' in sem_contato.get_data(as_text=True)
    telefone_ruim = laudante.post('/resultados/clinicas/nova', data={'nome': 'Clínica X', 'telefone': '123'})
    assert telefone_ruim.status_code == 400
    with app.app_context():
        assert Clinica.query.count() == total

    for user_id in (ids['membro_id'], ids['tutor_id']):
        cliente = _as(app, user_id)
        assert cliente.get('/resultados/clinicas/nova').status_code in (403, 404)
        assert cliente.post('/resultados/clinicas/nova', data={'nome': 'Invasora', 'telefone': '31988887777'}).status_code in (403, 404)
    with app.app_context():
        assert Clinica.query.filter_by(nome='Invasora').first() is None


def test_laudante_corrige_contato_e_envia_link_por_email(app, monkeypatch):
    ids = _seed(app)
    enviados = _emails_enviados(monkeypatch)
    clinica_id, token = _clinica_nova_com_convite(app, ids)
    laudante = _as(app, ids['laudante_id'])
    url = f'/resultados/clinicas/{clinica_id}/convite'

    sem_email = laudante.post(url, data={'acao': 'email'})
    assert sem_email.status_code == 302 and not enviados

    laudante.post(url, data={'acao': 'dados', 'telefone': '(31) 97777-6666', 'email': 'nova@clinica.com.br'})
    with app.app_context():
        clinica = db.session.get(Clinica, clinica_id)
        assert clinica.email == 'nova@clinica.com.br'
        assert clinica.telefone and clinica.telefone.endswith('977776666')
    assert 'wa.me/5531977776666' in laudante.get(url).get_data(as_text=True)

    laudante.post(url, data={'acao': 'email'})
    assert len(enviados) == 1 and token in enviados[0].body

    # Depois que a clínica tem conta, o contato é dela.
    with app.app_context():
        db.session.get(Clinica, clinica_id).owner_id = ids['dono_rs_id']
        db.session.commit()
    laudante.post(url, data={'acao': 'dados', 'telefone': '31911112222', 'email': ''})
    with app.app_context():
        assert db.session.get(Clinica, clinica_id).email == 'nova@clinica.com.br'

    # Quem não atende a clínica não mexe no contato.
    intruso = _as(app, ids['membro_outra_id']).post(url, data={'acao': 'dados', 'telefone': '31900000000'})
    assert intruso.status_code in (403, 404)


def test_laudante_abre_o_proprio_link_so_em_previa(app):
    ids = _seed(app)
    clinica_id, token = _clinica_nova_com_convite(app, ids)
    laudante = _as(app, ids['laudante_id'])
    url = f'/resultados/acesso-clinica/{token}'

    pagina = laudante.get(url)
    html = pagina.get_data(as_text=True)
    assert pagina.status_code == 200
    assert 'Prévia do link' in html
    assert 'Vincular a conta' not in html

    tentativa = laudante.post(url, data={'acao': 'vincular', 'telefone': '16988887777'})
    assert tentativa.status_code == 400
    with app.app_context():
        assert db.session.get(Clinica, clinica_id).owner_id is None
        assert db.session.get(User, ids['laudante_id']).clinica_id != clinica_id


def test_clinica_ativa_sem_repetir_senha_e_cai_nos_laudos(app):
    ids = _seed(app)
    clinica_id, token = _clinica_nova_com_convite(app, ids)
    url = f'/resultados/acesso-clinica/{token}'
    anonimo = _anonimo(app)

    pagina = anonimo.get(url).get_data(as_text=True)
    assert 'Robson Laudante' in pagina
    assert 'Gratuito para a clínica' in pagina
    assert 'termina em 7777' in pagina
    assert 'data-password-toggle' in pagina
    assert 'confirmar_senha' not in pagina

    # WhatsApp diferente do cadastrado: explica qual número usar.
    errado = anonimo.post(url, data={
        'acao': 'ativar', 'nome': 'Dra. Bia', 'email': 'bia@clinicanova.com',
        'telefone': '16911112222', 'senha': 'segredo1',
    })
    assert errado.status_code == 400
    assert 'termina em 7777' in errado.get_data(as_text=True)

    ok = anonimo.post(url, data={
        'acao': 'ativar', 'nome': 'Dra. Bia', 'email': 'bia@clinicanova.com',
        'telefone': '16988887777', 'senha': 'segredo1',
    })
    assert ok.status_code == 302
    assert ok.headers['Location'].endswith('/resultados?bem_vindo=1')
    with app.app_context():
        usuario = User.query.filter_by(email='bia@clinicanova.com').one()
        assert usuario.check_password('segredo1')
        assert db.session.get(Clinica, clinica_id).owner_id == usuario.id
        usuario_id = usuario.id

    cliente = _as(app, usuario_id)
    boas_vindas = cliente.get('/resultados?bem_vindo=1').get_data(as_text=True)
    assert 'Tudo pronto' in boas_vindas
    assert 'Robson Laudante' in boas_vindas
    assert 'activation-bar' not in boas_vindas  # sem "definir horários" para quem só recebe laudos

    # Repetição da senha diferente continua barrada para quem a enviar.
    outro_id, outro_token = _clinica_nova_com_convite(app, ids, telefone='(16) 97777-0000')
    with app.app_context():
        db.session.get(Clinica, outro_id).nome = 'Clínica Outra Nova'
        db.session.commit()
    diferente = _anonimo(app).post(f'/resultados/acesso-clinica/{outro_token}', data={
        'acao': 'ativar', 'nome': 'Caio', 'email': 'caio@outranova.com',
        'telefone': '16977770000', 'senha': 'segredo1', 'confirmar_senha': 'segredo2',
    })
    assert diferente.status_code == 400
    assert 'não conferem' in diferente.get_data(as_text=True)


def test_login_da_clinica_que_so_recebe_laudos_vai_ao_portal(app):
    ids = _seed(app)
    with app.app_context():
        clinica = Clinica.query.filter_by(nome='Clínica Solicitante').one()
        clinica.owner_id = ids['membro_id']
        db.session.commit()

    entrada = _anonimo(app).post('/login', data={
        'login': 'recepcao-sol@example.com', 'password': 'secret123', 'next': '/',
    })
    assert entrada.status_code == 302
    assert entrada.headers['Location'].endswith('/resultados')

    # Pedido explícito de outra página é respeitado.
    explicito = _anonimo(app).post('/login', data={
        'login': 'recepcao-sol@example.com', 'password': 'secret123', 'next': '/minha-clinica',
    })
    assert explicito.headers['Location'].endswith('/minha-clinica')

    # Laudante (veterinário) continua indo para a página inicial.
    laudante = _anonimo(app).post('/login', data={
        'login': 'robson-portal@example.com', 'password': 'secret123', 'next': '/',
    })
    assert not laudante.headers['Location'].endswith('/resultados')


def test_clinica_com_veterinario_nao_e_tratada_como_so_laudos(app):
    ids = _seed(app)
    from services import portal_resultados as portal_svc

    with app.app_context():
        solicitante = Clinica.query.filter_by(nome='Clínica Solicitante').one()
        assert portal_svc.clinica_so_recebe_laudos(solicitante) is True
        rs = Clinica.query.filter_by(nome='RS Serviços Veterinários').one()
        assert portal_svc.clinica_so_recebe_laudos(rs) is False
        assert portal_svc.clinica_so_recebe_laudos(Clinica.query.filter_by(nome='Outra Clínica').one()) is False


def test_concordancia_do_nome_da_clinica():
    from template_filters import clinica_com_artigo

    assert clinica_com_artigo('Hospital Veterinário Pet Center', 'de') == 'do Hospital Veterinário Pet Center'
    assert clinica_com_artigo('Clínica Veterinária Bom Pastor', 'para') == 'para a Clínica Veterinária Bom Pastor'
    assert clinica_com_artigo('Solares Clínica Veterinária') == 'a Solares Clínica Veterinária'
    assert clinica_com_artigo('Pet Center', 'por') == 'pela clínica Pet Center'
    assert clinica_com_artigo('', 'de') == 'da sua clínica'


def _segundo_exame_da_clinica(app, ids, nome_animal='Pipoca', nome_tutor='Joana Tutora'):
    with app.app_context():
        primeiro = db.session.get(ExameImagem, ids['exame_id'])
        tutor = User(name=nome_tutor, email=f'{nome_animal.lower()}-busca@example.com', role='adotante')
        tutor.set_password('secret123')
        db.session.add(tutor)
        db.session.flush()
        animal = Animal(name=nome_animal, user_id=tutor.id, clinica_id=primeiro.clinica_requisitante_id)
        db.session.add(animal)
        db.session.flush()
        exame = ExameImagem(
            animal_id=animal.id,
            tutor_id=tutor.id,
            clinica_requisitante_id=primeiro.clinica_requisitante_id,
            profissional_id=ids['laudante_id'],
            tipo_exame='Ultrassonografia abdominal',
            titulo='Ultrassonografia abdominal',
            data_exame=date(2026, 12, 11),
            descricao='Sem alterações.',
            status='liberado_para_clinica',
            liberado_para_clinica=True,
        )
        db.session.add(exame)
        db.session.commit()
        return exame.id


def test_clinica_logada_ve_busca_no_topo_sem_quadro_de_protocolo(app, client):
    ids = _seed(app)

    html = _as(app, ids['membro_id']).get('/resultados').get_data(as_text=True)

    assert 'Buscar por animal ou tutor' in html
    assert 'name="busca"' in html
    assert 'Acessar com protocolo e código' not in html
    assert f"/resultados/laudo/{ids['exame_id']}" in html

    # Laudante também usa a busca, sem o quadro de protocolo.
    html = _as(app, ids['laudante_id']).get('/resultados').get_data(as_text=True)
    assert 'Buscar por animal ou tutor' in html
    assert 'Acessar com protocolo e código' not in html


def test_visitante_mantem_acesso_por_codigo_e_tutor_usa_a_conta(app, client):
    ids = _seed(app)

    html = client.get('/resultados').get_data(as_text=True)
    assert 'Acessar com protocolo e código' in html
    assert 'name="busca"' not in html

    # Tutor logado vê os exames pela própria conta, sem quadro de protocolo
    # nem a lista da clínica.
    html = _as(app, ids['tutor_id']).get('/resultados').get_data(as_text=True)
    assert 'Acessar com protocolo e código' not in html
    assert 'Resultados recebidos pela clínica' not in html
    assert 'Exames dos meus pets' in html
    assert 'Nenhum exame liberado para os seus pets ainda.' in html


def test_busca_filtra_por_animal_tutor_e_protocolo_sem_vazar_outras_clinicas(app, client):
    ids = _seed(app)
    pipoca_id = _segundo_exame_da_clinica(app, ids)
    membro = _as(app, ids['membro_id'])

    html = membro.get('/resultados?busca=pipo').get_data(as_text=True)
    assert f'/resultados/laudo/{pipoca_id}' in html
    assert f"/resultados/laudo/{ids['exame_id']}" not in html
    assert 'Limpar' in html

    html = membro.get('/resultados?busca=ROSA').get_data(as_text=True)
    assert f"/resultados/laudo/{ids['exame_id']}" in html
    assert f'/resultados/laudo/{pipoca_id}' not in html

    html = membro.get(f'/resultados?busca={pipoca_id}').get_data(as_text=True)
    assert f'/resultados/laudo/{pipoca_id}' in html

    html = membro.get('/resultados?busca=inexistente').get_data(as_text=True)
    assert 'Nenhum resultado da clínica para “inexistente”' in html

    # Curinga do LIKE é tratado como texto, não como "qualquer coisa".
    html = membro.get('/resultados?busca=%25').get_data(as_text=True)
    assert f'/resultados/laudo/{pipoca_id}' not in html

    # A busca de outra clínica nunca traz laudos desta.
    html = _as(app, ids['membro_outra_id']).get('/resultados?busca=Sid').get_data(as_text=True)
    assert f"/resultados/laudo/{ids['exame_id']}" not in html


def test_editor_mcp_privado_conflito_e_publicacao(app, monkeypatch):
    enviados = _fake_upload(app, monkeypatch)
    ids = _seed(app, pdf_url='/static/antigo.pdf')
    eid = ids['exame_id']
    url = f'/exames-imagem/{eid}/editor'
    with app.app_context():
        token = _mcp_token(ids['laudante_id'], 'profile exams:write exams:read')
    vet = _as(app, ids['laudante_id'])
    assert vet.get(url).status_code == 200
    assert vet.get('/resultados/central').status_code == 200
    args = {'exame_id': eid}
    consulta = _mcp_call(vet, token, 'consultar_rascunho_laudo', args).get_json()
    assert consulta['result']['structuredContent']['revisao'] == 0
    args.update(descricao='Texto privado MCP', revisao=0)
    assert 'error' in _mcp_call(vet, token, 'salvar_rascunho_laudo', args).get_json()
    args['confirmar_gravacao'] = True
    r = _mcp_call(vet, token, 'salvar_rascunho_laudo', args).get_json()
    assert r['result']['structuredContent']['revisao'] == 1
    assert 'error' in _mcp_call(vet, token, 'salvar_rascunho_laudo', args).get_json()
    for uid in ['membro_id', 'tutor_id', 'membro_outra_id']:
        pessoa = _as(app, ids[uid])
        assert pessoa.get(url).status_code in (403, 404)
        assert pessoa.post(url+'?acao=salvar', json={}).status_code in (403, 404)
        assert b'Texto privado MCP' not in pessoa.get(f'/resultados/laudo/{eid}').data
    vet = _as(app, ids['laudante_id'])
    assert b'Texto privado MCP' in vet.get(url).data
    dados = {'titulo': 'Radiografia', 'descricao': 'Texto corrigido', 'impressao_diagnostica': 'Revisado'}
    body = dict(revisao=0, dados=dados)
    assert vet.post(url+'?acao=salvar', json=body).status_code == 409
    body['revisao'] = 1
    assert vet.post(url+'?acao=salvar', json=body).json['revisao'] == 2
    body['revisao'] = 2
    assert vet.post(url+'?acao=pdf', json=body).data.startswith(b'%PDF')
    assert vet.post(url+'?acao=word', json=body).data.startswith(b'PK')
    assert vet.post(url+'?acao=finalizar', json=body).status_code == 400
    assert not enviados
    body['conferido'] = True
    final = vet.post(url+'?acao=finalizar', json=body)
    assert final.status_code == 200, final.data
    assert len(enviados) == 1
    with app.app_context():
        from models.consulta import LaudoVersao
        assert LaudoVersao.query.count() == 2
        assert ExameImagem.query.get(eid).descricao == 'Texto corrigido'
        assert not ExameImagem.query.get(eid).liberado_para_tutor
    assert _as(app, ids['membro_id']).get(url.replace('/editor', '/versao/1')).status_code in (403, 404)


def test_solicitacao_e_correcao_na_central(app):
    ids = _seed(app)
    with app.app_context():
        eid = ids['exame_id']
        animal = db.session.get(ExameImagem, eid).animal_id
    url = '/resultados/central'
    clinica = _as(app, ids['membro_id'])
    assert clinica.get(url).status_code == 200
    pedido = dict(acao='solicitar', animal=animal, vet=ids['laudante_id'], tipo='Eco',
                  data='2026-12-12', prazo='2026-12-13', urgente='on')
    assert clinica.post(url, data=pedido).status_code == 302
    assert clinica.post(url, data=dict(id=eid, revisao=0, motivo='Conferir medida')).status_code == 302
    vet = _as(app, ids['laudante_id'])
    tela = vet.get(url)
    assert b'Conferir medida' in tela.data and b'Solicitado' in tela.data
    assert vet.post(url, data=dict(id=eid, revisao=1, valor='180', recebido='60')).status_code == 302
    assert b'120,00' in vet.get(url+'?mes=2026-12').data
    assert b'180,00' not in _as(app, ids['membro_id']).get(url).data
    assert _as(app, ids['membro_outra_id']).post(url, data=pedido).status_code == 404
    assert _as(app, ids['tutor_id']).get(url).status_code in (403, 404)


def test_editor_fotos_modelos_e_falha_de_upload(app, monkeypatch):
    from models.consulta import LaudoTrabalho, LaudoVersao
    ids = _seed(app, pdf_url='/static/original.pdf')
    vet = _as(app, ids['laudante_id'])
    eid = ids['exame_id']
    url = f'/exames-imagem/{eid}/editor?acao='
    modelo = vet.post(url+'modelo', data={'nome': 'Abdome', 'logo': (io.BytesIO(_png()), 'logo.png')}).json
    fotos = vet.post(url+'fotos', data={'fotos': (io.BytesIO(_png()), 'us.png')}).json['fotos']
    fotos[0].update(tamanho=75, legenda='Imagem • medida')
    body = dict(revisao=0, dados=dict(titulo='US', descricao='Exame privado', impressao_diagnostica='Conclusão',
                                     modelo=modelo['id'], marca='Personalizada', fotos=fotos))
    assert vet.post(url+'revisar', json=body).status_code == 200
    assert vet.post(url+'word', json=body).data.startswith(b'PK')
    assert _paginas(vet.post(url+'pdf', json=body).data) == 2
    monkeypatch.setattr(sys.modules[app.import_name], 'upload_to_s3', lambda *a, **kw: None)
    resposta = vet.post(url+'finalizar', json=dict(body, revisao=1, conferido=True))
    assert resposta.status_code == 400
    with app.app_context():
        assert db.session.get(ExameImagem, eid).arquivo_pdf_url == '/static/original.pdf'
        assert db.session.get(LaudoTrabalho, eid).revisao == 1
        assert LaudoVersao.query.count() == 0
    clinica = _as(app, ids['membro_id'])
    assert clinica.get(f"/exames-imagem/{eid}/editor/foto/{fotos[0]['ref']}").status_code in (403, 404)


def test_word_do_exame_apenas_com_pdf(app, monkeypatch):
    from docx import Document
    from services import exame_imagem_galeria as galeria
    from services.laudo_imagem_pdf import gerar_pdf_laudo_imagem
    ids = _seed(app, pdf_url='/static/documento.pdf')
    with app.app_context():
        exame = db.session.get(ExameImagem, ids['exame_id'])
        pdf = gerar_pdf_laudo_imagem(exame)
        exame.descricao = exame.impressao_diagnostica = None
        db.session.commit()
    monkeypatch.setattr(galeria, 'ler_url', lambda *a, **kw: pdf)
    vet = _as(app, ids['laudante_id'])
    resposta = vet.get(f"/exames-imagem/{ids['exame_id']}/word")
    assert resposta.status_code == 200
    assert 'preservadas' in Document(io.BytesIO(resposta.data)).paragraphs[0].text


def test_editor_sem_profissional_vinculado_preserva_autoria_e_revisao(app):
    ids = _seed(app)
    eid = ids['exame_id']
    url = f'/exames-imagem/{eid}/editor'
    with app.app_context():
        db.session.get(User, ids['dono_rs_id']).role = 'admin'
        exame = db.session.get(ExameImagem, eid)
        exame.profissional_id = None
        db.session.commit()

    assert _as(app, ids['membro_id']).get(url).status_code in (403, 404)
    admin = _as(app, ids['dono_rs_id'])
    resposta = admin.get(url)
    assert resposta.status_code == 200
    html = resposta.get_data(as_text=True)
    assert 'Robson Laudante · CRMV-SP 12345' in html
    assert 'Sem profissional vinculado' in html
    assert 'id="conferido" disabled' in html

    corpo = dict(revisao=0, dados=dict(titulo='Radiografia', descricao='Texto revisado',
                                     impressao_diagnostica='Conclusão revisada'))
    revisao = admin.post(url+'?acao=revisar', json=corpo)
    assert revisao.status_code == 200
    corpo['revisao'] = revisao.json['revisao']
    assert admin.post(url+'?acao=word', json=corpo).data.startswith(b'PK')
    assert admin.post(url+'?acao=pdf', json=corpo).data.startswith(b'%PDF')
    assert admin.post(url+'?acao=finalizar', json=dict(corpo, conferido=True)).status_code == 400
    with app.app_context():
        exame = db.session.get(ExameImagem, eid)
        assert exame.profissional_id is None
        assert exame.profissional_nome == 'Robson Laudante'
        assert exame.descricao == 'Fígado com dimensões preservadas.'
        exame.profissional_nome = exame.profissional_crmv = None
        db.session.commit()
    assert 'Profissional não informado · CRMV não informado' in admin.get(url).get_data(as_text=True)


# ---------------------------------------------------------------------------
# Clínica que recebe laudos começa com os dias grátis do PetOrlândia
# ---------------------------------------------------------------------------

def test_clinica_que_ativa_com_crmv_comeca_avaliacao_gratuita(app):
    from helpers import is_veterinarian
    from models import VeterinarianMembership

    ids = _seed(app)
    clinica_id, token = _clinica_nova_com_convite(app, ids)
    url = f'/resultados/acesso-clinica/{token}'
    anonimo = _anonimo(app)

    pagina = anonimo.get(url).get_data(as_text=True)
    assert 'name="crmv"' in pagina
    assert '30 dias grátis' in pagina

    ok = anonimo.post(url, data={
        'acao': 'ativar', 'nome': 'Dra. Aurora', 'email': 'aurora@example.com',
        'telefone': '16988887777', 'senha': 'segredo1',
        'crmv': ' 12 345 ', 'crmv_estado': 'mg',
    })
    assert ok.status_code == 302
    with app.app_context():
        usuario = User.query.filter_by(email='aurora@example.com').one()
        assert usuario.worker == 'veterinario'
        assert usuario.veterinario.crmv == '12345'
        assert usuario.veterinario.crmv_estado == 'MG'
        assert usuario.veterinario.clinica_id == clinica_id
        assert db.session.get(Clinica, clinica_id).owner_id == usuario.id
        membership = VeterinarianMembership.query.filter_by(veterinario_id=usuario.veterinario.id).one()
        assert membership.is_trial_active()
        assert 29 <= membership.remaining_trial_days() <= 30
        assert is_veterinarian(usuario)
        usuario_id = usuario.id

    # Continua vendo só os laudos da própria clínica.
    cliente = _as(app, usuario_id)
    portal = cliente.get('/resultados?bem_vindo=1').get_data(as_text=True)
    assert 'Mel' in portal
    assert 'Sid' not in portal
    assert 'Avaliação gratuita ativa' in portal
    assert 'id="avaliacao-gratis"' not in portal


def test_ativacao_sem_crmv_continua_funcionando_e_crmv_repetido_nao_ativa(app):
    ids = _seed(app)
    clinica_id, token = _clinica_nova_com_convite(app, ids)
    url = f'/resultados/acesso-clinica/{token}'

    # CRMV de outra conta: não cria conta nem toma o CRMV.
    with app.app_context():
        dono = db.session.get(User, ids['laudante_id'])
        dono.veterinario.crmv = '777'
        dono.veterinario.crmv_estado = 'SP'
        db.session.commit()
    repetido = _anonimo(app).post(url, data={
        'acao': 'ativar', 'nome': 'Dra. X', 'email': 'x@example.com',
        'telefone': '16988887777', 'senha': 'segredo1', 'crmv': '777', 'crmv_estado': 'SP',
    })
    assert repetido.status_code == 400
    assert 'já está ligado a outra conta' in repetido.get_data(as_text=True)
    sem_uf = _anonimo(app).post(url, data={
        'acao': 'ativar', 'nome': 'Dra. X', 'email': 'x@example.com',
        'telefone': '16988887777', 'senha': 'segredo1', 'crmv': '888',
    })
    assert sem_uf.status_code == 400
    with app.app_context():
        assert User.query.filter_by(email='x@example.com').first() is None
        assert db.session.get(Clinica, clinica_id).owner_id is None

    # Sem CRMV (recepção, por exemplo) o acesso aos laudos segue igual.
    ok = _anonimo(app).post(url, data={
        'acao': 'ativar', 'nome': 'Recepção', 'email': 'recepcao-nova@example.com',
        'telefone': '16988887777', 'senha': 'segredo1',
    })
    assert ok.status_code == 302
    with app.app_context():
        usuario = User.query.filter_by(email='recepcao-nova@example.com').one()
        assert usuario.veterinario is None
        assert usuario.worker == 'colaborador'
        usuario_id = usuario.id

    # O portal oferece os dias grátis ao responsável e libera com o CRMV.
    cliente = _as(app, usuario_id)
    portal = cliente.get('/resultados').get_data(as_text=True)
    assert 'id="avaliacao-gratis"' in portal
    assert 'Mel' in portal
    liberado = cliente.post('/resultados/avaliacao-gratis', data={'crmv': '4321', 'crmv_estado': 'RJ'})
    assert liberado.status_code == 302
    assert f'/clinica/{clinica_id}' in liberado.headers['Location']
    with app.app_context():
        usuario = db.session.get(User, usuario_id)
        assert usuario.veterinario.crmv == '4321'
        assert usuario.veterinario.clinica_id == clinica_id
        assert usuario.veterinario.membership.is_trial_active()
    assert 'id="avaliacao-gratis"' not in _as(app, usuario_id).get('/resultados').get_data(as_text=True)


def test_avaliacao_gratis_so_para_dono_de_clinica(app):
    ids = _seed(app)
    # Recepção (não é dona) e laudante (já é veterinário) não usam a rota.
    for user_id in (ids['membro_id'], ids['laudante_id'], ids['tutor_id']):
        cliente = _as(app, user_id)
        assert 'id="avaliacao-gratis"' not in cliente.get('/resultados').get_data(as_text=True)
        resposta = cliente.post('/resultados/avaliacao-gratis', data={'crmv': '9999', 'crmv_estado': 'SP'})
        assert resposta.status_code == 302
    with app.app_context():
        assert Veterinario.query.filter_by(crmv='9999').first() is None
    anonimo = _anonimo(app).post('/resultados/avaliacao-gratis', data={'crmv': '9999', 'crmv_estado': 'SP'})
    assert anonimo.status_code in (302, 401)

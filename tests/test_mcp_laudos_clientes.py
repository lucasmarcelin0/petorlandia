"""Contrato dos conectores por HTTP, com OAuth e pacientes fictícios."""
import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest

from extensions import db
from models import ExameImagem
from models.consulta import EntregaLaudo, LaudoVersao
from tests.test_portal_resultados import _as, _fake_upload, _seed

URL = '/mcp/laudos'
RESOURCE = 'https://www.petorlandia.com.br' + URL
CLAUDE = 'https://claude.ai/api/mcp/auth_callback'
CHATGPT = 'https://chatgpt.com/connector/oauth/teste'


def oauth(app, uid, callback, *, leitura=False, metodo='none'):
    browser = _as(app, uid)
    reg = browser.post('/oauth/register', json={
        'client_name': 'Conector de teste', 'redirect_uris': [callback],
        'grant_types': ['authorization_code', 'refresh_token'], 'token_endpoint_auth_method': metodo,
        'scope': 'exams:read exams:write',
    })
    assert reg.status_code == 201
    cid = reg.json['client_id']
    verifier = 's' * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    pedido = dict(response_type='code', client_id=cid, redirect_uri=callback, code_challenge=challenge,
                  code_challenge_method='S256', state='estado', resource=RESOURCE, scope='exams:read exams:write')
    tela = browser.get('/oauth/authorize', query_string=pedido)
    assert tela.status_code == 200 and b'Autorizar somente leitura' in tela.data
    assert 'https://' + urlparse(callback).netloc in tela.headers['Content-Security-Policy'].split('form-action ')[1]
    auth = browser.post('/oauth/authorize', data=dict(pedido, consent_action='read' if leitura else 'approve',
                                                      consent_scopes=pedido['scope'].split()))
    assert auth.status_code == 302 and auth.location.startswith(callback + '?')
    params = parse_qs(urlparse(auth.location).query)
    assert params['state'] == ['estado']
    creds = dict(client_id=cid, resource=RESOURCE)
    headers = {}
    if metodo == 'client_secret_basic':
        par = (cid + ':' + reg.json['client_secret']).encode()
        headers['Authorization'] = 'Basic ' + base64.b64encode(par).decode()
        del creds['client_id']
    if metodo == 'client_secret_post':
        creds['client_secret'] = reg.json['client_secret']
    res = browser.post('/oauth/token', headers=headers, data=dict(creds, grant_type='authorization_code',
                       code=params['code'][0], redirect_uri=callback, code_verifier=verifier))
    assert res.status_code == 200 and 'id_token' not in res.json
    renovado = browser.post('/oauth/token', headers=headers, data=dict(creds, grant_type='refresh_token',
                             refresh_token=res.json['refresh_token']))
    assert renovado.status_code == 200
    assert set(renovado.json['scope'].split()) == ({'exams:read'} if leitura else set(pedido['scope'].split()))
    return renovado.json['access_token']


def rpc(client, token, method, **params):
    return client.post(URL, headers={'Authorization': 'Bearer ' + token},
                       json=dict(jsonrpc='2.0', id=1, method=method, params=params)).json


def call(client, token, name, **args):
    resposta = rpc(client, token, 'tools/call', name=name, arguments=args)
    assert 'result' in resposta, resposta
    return resposta['result']


@pytest.mark.parametrize('callback,metodo,versao', [
    (CLAUDE, 'none', '2025-03-26'),
    (CHATGPT, 'client_secret_post', '2025-06-18'),
    ('https://chatgpt.com/connector_platform_oauth_redirect', 'client_secret_basic', '2025-11-25'),
    ('https://conector.example/callback', 'none', '2025-11-25'),
])
def test_conector_descoberta_pkce_renovacao_e_permissoes(app, client, callback, metodo, versao):
    ids = _seed(app)
    unauth = client.post(URL, json={'method': 'initialize'})
    assert unauth.status_code == 401
    assert '/.well-known/oauth-protected-resource/mcp/laudos' in unauth.headers['WWW-Authenticate']
    meta = client.get('/.well-known/oauth-protected-resource' + URL).json
    assert meta['resource'] == RESOURCE and meta['scopes_supported'] == ['exams:read', 'exams:write']
    token = oauth(app, ids['laudante_id'], callback, leitura=True, metodo=metodo)
    headers = {'Authorization': 'Bearer ' + token, 'MCP-Protocol-Version': versao}
    assert rpc(client, token, 'initialize', protocolVersion=versao)['result']['protocolVersion'] == versao
    assert client.post(URL, headers=headers, json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}).status_code == 202
    assert rpc(client, token, 'ping')['result'] == {}
    assert client.get('/oauth/userinfo', headers=headers).status_code == 403
    assert client.get('/api/integrations/me', headers=headers).status_code == 401
    assert client.post('/mcp', headers=headers, json={'method': 'ping', 'id': 1}).status_code == 401
    assert client.get(URL, headers={**headers, 'Accept': 'text/event-stream'}).status_code == 405
    tools = rpc(client, token, 'tools/list')['result']['tools']
    assert {t['name'] for t in tools} == {'listar_laudos_imagem', 'consultar_rascunho_laudo', 'verificar_conexao_laudos'}
    assert all(t['annotations']['readOnlyHint'] for t in tools)
    assert 'error' in rpc(client, token, 'tools/call', name='registrar_laudo_imagem', arguments={})
    assert call(client, token, 'salvar_rascunho_laudo')['isError']
    diag = call(client, token, 'verificar_conexao_laudos')
    assert json.loads(diag['content'][0]['text']) == diag['structuredContent']
    assert diag['structuredContent']['consultar'] and not diag['structuredContent']['publicar']
    assert 'Sid' not in str(diag)
    lista = call(client, token, 'listar_laudos_imagem', nome_animal='sid', nome_clinica='Solicitante')
    assert lista['structuredContent']['laudos'][0]['exame_id'] == ids['exame_id']
    assert 'codigo_acesso' not in str(lista) and 'envio_pdf_url' not in str(lista)


def test_publicacao_mcp_mesmo_protocolo_e_pdf_no_portal(app, client, monkeypatch):
    ids = _seed(app, liberado_clinica=False)
    enviados = _fake_upload(app, monkeypatch)
    token = oauth(app, ids['laudante_id'], CLAUDE)
    tools = rpc(client, token, 'tools/list')['result']['tools']
    assert len(tools) == 5
    assert call(client, token, 'verificar_conexao_laudos')['structuredContent']['publicar']
    args = dict(exame_id=ids['exame_id'])
    r = call(client, token, 'consultar_rascunho_laudo', **args)['structuredContent']
    assert r['paciente'] == 'Sid' and r['clinica_id']
    save = dict(args, confirmar_gravacao=True, descricao='Observação de teste', impressao_diagnostica='Conclusão teste')
    primeiro = call(client, token, 'salvar_rascunho_laudo', **save, revisao=r['revisao'], pendencias=['Conferir'])
    rev = primeiro['structuredContent']['revisao']
    publicar = dict(args, confirmar_publicacao=True, clinica_id=r['clinica_id'], revisao=rev)
    assert call(client, token, 'publicar_laudo_revisado', **publicar)['isError']
    novo = call(client, token, 'salvar_rascunho_laudo', **save, revisao=rev, pendencias=[])
    assert novo['structuredContent']['rascunho_privado']
    assert call(client, token, 'publicar_laudo_revisado', **publicar)['isError']
    publicar['revisao'] = novo['structuredContent']['revisao']
    for erro in [dict(confirmar_publicacao=False), dict(clinica_id=123456), dict(liberar_para_tutor=True)]:
        assert call(client, token, 'publicar_laudo_revisado', **{**publicar, **erro})['isError']
    assert not enviados
    with app.app_context():
        assert not db.session.get(ExameImagem, ids['exame_id']).liberado_para_clinica
    entregue = call(client, token, 'publicar_laudo_revisado', **publicar)
    assert not entregue.get('isError'), entregue
    assert entregue['structuredContent']['pdf_disponivel']
    assert call(client, token, 'publicar_laudo_revisado', **publicar)['structuredContent']['ja_publicado']
    assert len(enviados) == 1 and next(iter(enviados.values())).startswith(b'%PDF')
    destino = urlparse(entregue['structuredContent']['laudo']).path
    assert 'Observação de teste' in _as(app, ids['membro_id']).get(destino).get_data(as_text=True)
    assert _as(app, ids['tutor_id']).get(destino).status_code in (403, 404)
    with app.app_context():
        assert ExameImagem.query.count() == LaudoVersao.query.count() == EntregaLaudo.query.count() == 1

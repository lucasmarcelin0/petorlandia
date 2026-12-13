"""Confere descoberta pública e desafio OAuth do MCP de laudos sem credenciais."""
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ORIGIN = 'https://www.petorlandia.com.br'
SERVER = ORIGIN + '/mcp/laudos'
METADATA = ORIGIN + '/.well-known/oauth-protected-resource/mcp/laudos'


def verificar(condicao, descricao):
    if not condicao:
        raise RuntimeError(descricao)
    print('OK', descricao)


def consultar(url):
    with urlopen(Request(url, headers={'Accept': 'application/json'}), timeout=20) as r:
        verificar(r.status == 200 and r.url == url, url)
        return json.load(r)


def main():
    servidor = consultar(SERVER)
    verificar(servidor.get('authorization_required') and servidor.get('resource') == SERVER, 'Servidor MCP')
    meta = consultar(METADATA)
    verificar(meta.get('resource') == SERVER and meta.get('authorization_servers') == [ORIGIN], 'Recurso protegido')
    verificar(set(meta.get('scopes_supported', [])) == {'exams:read', 'exams:write'}, 'Permissões de exames')
    auth = consultar(ORIGIN + '/.well-known/oauth-authorization-server')
    verificar(auth.get('issuer') == ORIGIN and 'S256' in auth['code_challenge_methods_supported'], 'OAuth e PKCE')
    verificar(auth.get('registration_endpoint') == ORIGIN + '/oauth/register', 'Registro dinâmico')
    verificar('refresh_token' in auth['grant_types_supported'], 'Renovação')
    body = dict(jsonrpc='2.0', id=1, method='initialize', params=dict(
        protocolVersion='2025-11-25', capabilities={}, clientInfo=dict(name='PetOrlandiaCheck', version='1.0')))
    req = Request(SERVER, data=json.dumps(body).encode(),
                  headers={'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'})
    try:
        with urlopen(req, timeout=20):
            raise RuntimeError('Inicialização sem autenticação não foi recusada.')
    except HTTPError as exc:
        verificar(exc.code == 401 and f'resource_metadata="{METADATA}"' in exc.headers.get('WWW-Authenticate', ''),
                  f'Desafio OAuth antes da inicialização (HTTP {exc.code})')


if __name__ == '__main__':
    main()

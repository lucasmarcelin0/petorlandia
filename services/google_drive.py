"""Google Drive do laudante: guarda as imagens e o PDF de cada laudo.

O laudante conecta o Drive uma vez (OAuth com o escopo ``drive.file``, que só
dá acesso ao que o próprio PetOrlândia criar). Depois, sempre que o PDF de um
laudo de imagem é montado, o PetOrlândia envia em segundo plano, para
``PetOrlândia – Laudos/<data> – <animal> (<clínica>)``:

* as imagens novas (as que vieram de um link do próprio Drive ficam de fora,
  porque já estão lá);
* o PDF do laudo, substituído a cada nova montagem.

Uma falha no Drive nunca impede montar ou liberar o laudo: fica registrada na
conexão (``ultimo_erro``) e no exame (``ExameImagemDrive.erro``).

Reaproveita as credenciais e o endereço de retorno do "Entrar com Google"
(``/auth/google/callback``); o ``state`` próprio separa os dois fluxos.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
from urllib.parse import urlencode

import requests
from flask import current_app

from extensions import db
from services import google_login

SCOPES = 'openid email https://www.googleapis.com/auth/drive.file'
STATE_SESSION_KEY = 'google_drive_oauth_state'
#: Clínica cujo Drive está sendo conectado (vazio = Drive do próprio laudante).
CLINICA_SESSION_KEY = 'google_drive_oauth_clinica'
REVOKE_ENDPOINT = 'https://oauth2.googleapis.com/revoke'
FILES_ENDPOINT = 'https://www.googleapis.com/drive/v3/files'
UPLOAD_ENDPOINT = 'https://www.googleapis.com/upload/drive/v3/files'
PASTA_MIME = 'application/vnd.google-apps.folder'
PASTA_RAIZ_NOME = 'PetOrlândia – Laudos'
PASTA_RAIZ_CLINICA_NOME = 'PetOrlândia – Laudos recebidos'
#: Quantos laudos já liberados vão para o Drive da clínica por rodada.
LIMITE_POR_RODADA_CLINICA = 30
TIMEOUT = 30


class GoogleDriveError(Exception):
    """Falha ao falar com o Google Drive (mensagem segura para mostrar)."""


class _NaoEncontrado(GoogleDriveError):
    pass


def _verdadeiro(valor) -> bool:
    return str(valor or '').strip().lower() in {'1', 'true', 'sim', 'yes', 'on'}


def is_enabled() -> bool:
    """Botão "Conectar Google Drive" liberado para os laudantes."""
    if not google_login.is_enabled():
        return False
    flag = current_app.config.get('GOOGLE_DRIVE_ENABLED')
    if flag is None:
        flag = os.environ.get('GOOGLE_DRIVE_ENABLED')
    return _verdadeiro(flag)


def disponivel_para(user) -> bool:
    """Laudante (perfil veterinário) ou admin; admin pode testar antes da liberação."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    from helpers import has_veterinarian_profile

    papel = (getattr(user, 'role', '') or '').lower()
    if papel == 'admin':
        return google_login.is_enabled()
    return is_enabled() and bool(has_veterinarian_profile(user))


def build_authorization_url(redirect_uri: str, state: str, login_hint: str | None = None) -> str:
    params = {
        'client_id': google_login.client_id(),
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': SCOPES,
        'state': state,
        # Refresh token: o envio acontece depois, sem o laudante na tela.
        'access_type': 'offline',
        'prompt': 'consent',
        'include_granted_scopes': 'true',
    }
    if login_hint:
        params['login_hint'] = login_hint
    return f'{google_login.AUTHORIZATION_ENDPOINT}?{urlencode(params)}'


def new_state() -> str:
    return secrets.token_urlsafe(32)


# --------------------------------------------------------------------------- #
# Conexão
# --------------------------------------------------------------------------- #

def conexao_do_usuario(user_or_id, *, so_ativa: bool = True):
    from models import GoogleDriveConexao

    user_id = getattr(user_or_id, 'id', user_or_id)
    if not user_id:
        return None
    try:
        conexao = GoogleDriveConexao.query.filter_by(user_id=user_id).first()
    except Exception:  # noqa: BLE001 - tabela ainda não criada não derruba a página
        db.session.rollback()
        return None
    if conexao and so_ativa and not (conexao.ativo and conexao.refresh_token):
        return None
    return conexao


def conexao_da_clinica(clinica_or_id, *, so_ativa: bool = True):
    from models import GoogleDriveConexaoClinica

    clinica_id = getattr(clinica_or_id, 'id', clinica_or_id)
    if not clinica_id:
        return None
    try:
        conexao = GoogleDriveConexaoClinica.query.filter_by(clinica_id=clinica_id).first()
    except Exception:  # noqa: BLE001 - tabela ainda não criada não derruba a página
        db.session.rollback()
        return None
    if conexao and so_ativa and not (conexao.ativo and conexao.refresh_token):
        return None
    return conexao


def clinicas_da_equipe(user) -> list:
    """Clínicas solicitantes das quais o usuário é equipe (podem conectar o Drive)."""
    from models import Clinica
    from services.portal_resultados import clinicas_solicitantes_do_usuario

    try:
        ids = clinicas_solicitantes_do_usuario(user)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        return []
    if not ids:
        return []
    return Clinica.query.filter(Clinica.id.in_(sorted(ids))).order_by(Clinica.nome).all()


def disponivel_para_clinica(user, clinica) -> bool:
    """Equipe da clínica (ou admin) pode ligar o Drive da clínica."""
    if not user or not clinica or not getattr(user, 'is_authenticated', False):
        return False
    papel = (getattr(user, 'role', '') or '').lower()
    if papel == 'admin':
        return google_login.is_enabled()
    if not is_enabled():
        return False
    return clinica.id in {c.id for c in clinicas_da_equipe(user)}


def _trocar_code(code: str, redirect_uri: str) -> tuple[str, str | None]:
    """Troca o code pelo refresh token; devolve (refresh_token, e-mail da conta)."""
    try:
        resposta = requests.post(
            google_login.TOKEN_ENDPOINT,
            data={
                'code': code,
                'client_id': google_login.client_id(),
                'client_secret': google_login.client_secret(),
                'redirect_uri': redirect_uri,
                'grant_type': 'authorization_code',
            },
            timeout=15,
        )
    except requests.RequestException as exc:
        raise GoogleDriveError('Não foi possível falar com o Google.') from exc
    if resposta.status_code != 200:
        current_app.logger.warning('Conexão do Google Drive recusada (HTTP %s)', resposta.status_code)
        raise GoogleDriveError('O Google recusou a conexão com o Drive.')
    dados = resposta.json() or {}
    escopos = set((dados.get('scope') or '').split())
    if 'https://www.googleapis.com/auth/drive.file' not in escopos:
        raise GoogleDriveError(
            'A permissão para salvar no Google Drive não foi concedida. '
            'Tente de novo e marque a opção do Drive.'
        )
    refresh_token = dados.get('refresh_token')
    if not refresh_token:
        raise GoogleDriveError('O Google não devolveu a autorização permanente. Tente conectar de novo.')
    email = None
    if dados.get('id_token'):
        try:
            email = (google_login.verify_id_token(dados['id_token']) or {}).get('email')
        except google_login.GoogleLoginError:
            email = None
    return refresh_token, email


def concluir_conexao(user, code: str, redirect_uri: str, *, clinica=None):
    """Troca o code pelos tokens e guarda o refresh token cifrado.

    Sem ``clinica``, conecta o Drive do próprio laudante; com ``clinica``, o
    Drive que recebe os laudos liberados para ela.
    """
    from models import GoogleDriveConexao, GoogleDriveConexaoClinica
    from security.crypto import encrypt_text
    from time_utils import utcnow

    refresh_token, email = _trocar_code(code, redirect_uri)
    if clinica is not None:
        conexao = GoogleDriveConexaoClinica.query.filter_by(clinica_id=clinica.id).first()
        if conexao is None:
            conexao = GoogleDriveConexaoClinica(clinica_id=clinica.id)
        conexao.user_id = user.id
    else:
        conexao = GoogleDriveConexao.query.filter_by(user_id=user.id).first()
        if conexao is None:
            conexao = GoogleDriveConexao(user_id=user.id)
    if conexao.google_email and email and conexao.google_email.lower() != email.lower():
        # Outra conta do Google: a pasta antiga pertence à conta anterior.
        conexao.pasta_raiz_id = None
    try:
        conexao.refresh_token = encrypt_text(refresh_token)
    except Exception as exc:  # noqa: BLE001 - sem chave mestra não guarda token em claro
        current_app.logger.error('Chave de criptografia indisponível para guardar o token do Drive: %s', type(exc).__name__)
        raise GoogleDriveError('Não foi possível guardar a autorização com segurança. Avise o suporte.') from exc
    conexao.google_email = (email or conexao.google_email or '')[:255] or None
    conexao.ativo = True
    conexao.ultimo_erro = None
    conexao.atualizado_em = utcnow()
    db.session.add(conexao)
    db.session.commit()
    return conexao


def _desligar(conexao) -> bool:
    if not conexao:
        return False
    token = _refresh_token(conexao)
    if token:
        try:
            requests.post(REVOKE_ENDPOINT, params={'token': token}, timeout=10)
        except requests.RequestException:
            pass  # desconecta aqui mesmo que o Google não responda
    conexao.ativo = False
    conexao.refresh_token = None
    db.session.add(conexao)
    db.session.commit()
    return True


def desconectar(user) -> bool:
    return _desligar(conexao_do_usuario(user, so_ativa=False))


def desconectar_clinica(clinica) -> bool:
    return _desligar(conexao_da_clinica(clinica, so_ativa=False))


def _refresh_token(conexao) -> str | None:
    from security.crypto import decrypt_text, looks_encrypted_text

    valor = getattr(conexao, 'refresh_token', None)
    if not valor:
        return None
    return decrypt_text(valor) if looks_encrypted_text(valor) else valor


def _access_token(conexao) -> str:
    token = _refresh_token(conexao)
    if not token:
        raise GoogleDriveError('Google Drive não conectado.')
    try:
        resposta = requests.post(
            google_login.TOKEN_ENDPOINT,
            data={
                'client_id': google_login.client_id(),
                'client_secret': google_login.client_secret(),
                'refresh_token': token,
                'grant_type': 'refresh_token',
            },
            timeout=15,
        )
    except requests.RequestException as exc:
        raise GoogleDriveError('Não foi possível falar com o Google.') from exc
    if resposta.status_code in (400, 401):
        raise GoogleDriveError('A autorização do Google Drive expirou ou foi revogada. Conecte de novo.')
    if resposta.status_code != 200:
        raise GoogleDriveError(f'O Google não renovou o acesso ao Drive (HTTP {resposta.status_code}).')
    access = (resposta.json() or {}).get('access_token')
    if not access:
        raise GoogleDriveError('O Google não devolveu o acesso ao Drive.')
    return access


# --------------------------------------------------------------------------- #
# Drive REST
# --------------------------------------------------------------------------- #

def _checar(resposta, acao: str):
    if resposta.status_code == 404:
        raise _NaoEncontrado(f'{acao}: item não encontrado no Drive.')
    if resposta.status_code == 403:
        texto = (resposta.text or '')[:400]
        if 'accessNotConfigured' in texto or 'has not been used' in texto or 'disabled' in texto:
            raise GoogleDriveError('A API do Google Drive não está ativada no projeto do Google.')
        if 'storageQuotaExceeded' in texto:
            raise GoogleDriveError('O Google Drive do laudante está sem espaço.')
        raise GoogleDriveError(f'{acao}: o Google Drive recusou (HTTP 403).')
    if resposta.status_code >= 400:
        raise GoogleDriveError(f'{acao}: o Google Drive respondeu HTTP {resposta.status_code}.')
    return resposta.json() if resposta.content else {}


def _pasta_existe(access: str, pasta_id: str) -> bool:
    resposta = requests.get(
        f'{FILES_ENDPOINT}/{pasta_id}',
        params={'fields': 'id,trashed'},
        headers={'Authorization': f'Bearer {access}'},
        timeout=TIMEOUT,
    )
    try:
        dados = _checar(resposta, 'Conferir pasta')
    except _NaoEncontrado:
        return False
    return not dados.get('trashed')


def criar_pasta(access: str, nome: str, pai: str | None = None) -> str:
    corpo = {'name': nome, 'mimeType': PASTA_MIME}
    if pai:
        corpo['parents'] = [pai]
    resposta = requests.post(
        FILES_ENDPOINT,
        params={'fields': 'id'},
        headers={'Authorization': f'Bearer {access}', 'Content-Type': 'application/json'},
        data=json.dumps(corpo),
        timeout=TIMEOUT,
    )
    return _checar(resposta, 'Criar pasta')['id']


def enviar_arquivo(access: str, nome: str, dados: bytes, mime: str, pasta_id: str) -> str:
    fronteira = f'petorlandia{secrets.token_hex(8)}'
    metadados = json.dumps({'name': nome, 'parents': [pasta_id]}).encode('utf-8')
    corpo = b''.join([
        f'--{fronteira}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'.encode(),
        metadados,
        f'\r\n--{fronteira}\r\nContent-Type: {mime}\r\n\r\n'.encode(),
        dados,
        f'\r\n--{fronteira}--\r\n'.encode(),
    ])
    resposta = requests.post(
        UPLOAD_ENDPOINT,
        params={'uploadType': 'multipart', 'fields': 'id'},
        headers={
            'Authorization': f'Bearer {access}',
            'Content-Type': f'multipart/related; boundary={fronteira}',
        },
        data=corpo,
        timeout=TIMEOUT * 2,
    )
    return _checar(resposta, 'Enviar arquivo')['id']


def substituir_arquivo(access: str, arquivo_id: str, dados: bytes, mime: str) -> str:
    resposta = requests.patch(
        f'{UPLOAD_ENDPOINT}/{arquivo_id}',
        params={'uploadType': 'media', 'fields': 'id'},
        headers={'Authorization': f'Bearer {access}', 'Content-Type': mime},
        data=dados,
        timeout=TIMEOUT * 2,
    )
    return _checar(resposta, 'Atualizar PDF')['id']


def url_pasta(pasta_id: str | None) -> str | None:
    return f'https://drive.google.com/drive/folders/{pasta_id}' if pasta_id else None


# --------------------------------------------------------------------------- #
# Envio de um exame
# --------------------------------------------------------------------------- #

def _limpar(texto, limite: int = 60) -> str:
    texto = re.sub(r'[\\/:*?"<>|\n\r\t]+', ' ', str(texto or '')).strip()
    return re.sub(r'\s+', ' ', texto)[:limite].strip()


def nome_pasta_exame(exame, *, para_clinica: bool = False) -> str:
    data = exame.data_exame.strftime('%Y-%m-%d') if getattr(exame, 'data_exame', None) else 'sem data'
    animal = _limpar(getattr(getattr(exame, 'animal', None), 'name', None)) or 'Paciente'
    if para_clinica:
        # Na clínica, o que identifica a origem é o laudante.
        clinica = _limpar(getattr(exame, 'profissional_nome', None), 50)
    else:
        clinica = _limpar(getattr(getattr(exame, 'clinica_requisitante', None), 'nome', None), 50)
    tipo = _limpar(getattr(exame, 'tipo_exame', None), 40)
    partes = f'{data} – {animal}'
    if tipo:
        partes += f' – {tipo}'
    if clinica:
        partes += f' ({clinica})'
    return f'{partes} #{exame.id}'


def _nome_pasta_raiz(conexao) -> str:
    return PASTA_RAIZ_CLINICA_NOME if hasattr(conexao, 'clinica_id') else PASTA_RAIZ_NOME


def _garantir_pasta_raiz(access: str, conexao) -> str:
    if conexao.pasta_raiz_id and _pasta_existe(access, conexao.pasta_raiz_id):
        return conexao.pasta_raiz_id
    conexao.pasta_raiz_id = criar_pasta(access, _nome_pasta_raiz(conexao))
    db.session.add(conexao)
    db.session.commit()
    return conexao.pasta_raiz_id


def testar_conexao(conexao) -> str | None:
    """Cria (ou confere) a pasta raiz logo após conectar; devolve o erro, se houver.

    Confirma na hora que a API do Drive está ativa no projeto do Google, em
    vez de o laudante só descobrir no primeiro laudo.
    """
    try:
        _garantir_pasta_raiz(_access_token(conexao), conexao)
        conexao.ultimo_erro = None
        erro = None
    except Exception as exc:  # noqa: BLE001
        erro = str(exc) if isinstance(exc, GoogleDriveError) else 'Falha inesperada ao acessar o Google Drive.'
        current_app.logger.warning('Teste da conexão do Google Drive falhou: %s', exc)
        conexao.ultimo_erro = erro[:255]
    db.session.add(conexao)
    db.session.commit()
    return erro


def _registro_exame(exame_id: int, user_id: int):
    from models import ExameImagemDrive

    registro = ExameImagemDrive.query.filter_by(exame_imagem_id=exame_id).first()
    if registro is None:
        registro = ExameImagemDrive(exame_imagem_id=exame_id, user_id=user_id, imagens_enviadas=0)
    return registro


def sincronizar_exame(exame_id: int, user_id: int, imagens: list[tuple[str, bytes]], pdf: bytes | None, pdf_nome: str | None):
    """Envia imagens e PDF do exame ao Drive. Devolve o registro ``ExameImagemDrive``."""
    from models import ExameImagem
    from time_utils import utcnow

    conexao = conexao_do_usuario(user_id)
    exame = db.session.get(ExameImagem, exame_id)
    if not conexao or not exame:
        return None
    registro = _registro_exame(exame_id, user_id)
    try:
        access = _access_token(conexao)
        pasta = registro.pasta_id if registro.pasta_id and _pasta_existe(access, registro.pasta_id) else None
        if not pasta:
            pasta = criar_pasta(access, nome_pasta_exame(exame), _garantir_pasta_raiz(access, conexao))
            registro.pasta_id = pasta
            registro.pdf_id = None
        enviados = 0
        for nome, dados in imagens or []:
            enviar_arquivo(access, nome, dados, 'image/jpeg', pasta)
            enviados += 1
        if pdf:
            nome_pdf = pdf_nome or f'laudo-{exame_id}.pdf'
            if registro.pdf_id:
                try:
                    substituir_arquivo(access, registro.pdf_id, pdf, 'application/pdf')
                except _NaoEncontrado:
                    registro.pdf_id = None
            if not registro.pdf_id:
                registro.pdf_id = enviar_arquivo(access, nome_pdf, pdf, 'application/pdf', pasta)
        registro.imagens_enviadas = (registro.imagens_enviadas or 0) + enviados
        registro.status = 'enviado'
        registro.erro = None
        registro.enviado_em = utcnow()
        conexao.ultimo_envio_em = registro.enviado_em
        conexao.ultimo_erro = None
    except Exception as exc:  # noqa: BLE001 - registra e segue; o laudo não depende do Drive
        mensagem = str(exc) if isinstance(exc, GoogleDriveError) else 'Falha inesperada ao enviar ao Google Drive.'
        current_app.logger.warning('Envio do exame %s ao Google Drive falhou: %s', exame_id, exc)
        registro.status = 'erro'
        registro.erro = mensagem[:255]
        conexao.ultimo_erro = mensagem[:255]
    db.session.add(registro)
    db.session.add(conexao)
    db.session.commit()
    return registro


def _executar(app, *args):
    with app.app_context():
        try:
            sincronizar_exame(*args)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            app.logger.exception('Envio ao Google Drive falhou para o exame %s', args[0] if args else None)
        finally:
            db.session.remove()


def agendar_envio(user, exame, imagens: list[tuple[str, bytes]] | None, pdf: bytes | None, pdf_nome: str | None) -> bool:
    """Dispara o envio se o laudante conectou o Drive. Nunca levanta exceção."""
    try:
        if not user or not exame or not conexao_do_usuario(user):
            return False
        args = (exame.id, user.id, list(imagens or []), pdf, pdf_nome)
        app = current_app._get_current_object()
        if app.config.get('TESTING') or _verdadeiro(app.config.get('GOOGLE_DRIVE_SYNC_INLINE')):
            sincronizar_exame(*args)
            return True
        threading.Thread(target=_executar, args=(app, *args), name=f'google-drive-exame-{exame.id}', daemon=True).start()
        return True
    except Exception:  # noqa: BLE001
        current_app.logger.exception('Não foi possível agendar o envio ao Google Drive')
        return False


def situacao_exame(exame) -> dict | None:
    """Resumo para a página do laudo e para o MCP."""
    from models import ExameImagemDrive

    try:
        registro = ExameImagemDrive.query.filter_by(exame_imagem_id=exame.id).first()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        return None
    if not registro:
        return None
    return {
        'status': registro.status,
        'pasta_url': url_pasta(registro.pasta_id),
        'imagens_enviadas': registro.imagens_enviadas or 0,
        'erro': registro.erro,
    }


# --------------------------------------------------------------------------- #
# Drive da clínica solicitante: cópia dos laudos liberados
# --------------------------------------------------------------------------- #

_clinicas_em_envio: set[int] = set()
_trava_clinicas = threading.Lock()


def _pendentes_da_clinica(clinica_id: int, limite: int):
    """Laudos liberados para a clínica que faltam (ou mudaram) no Drive dela."""
    from sqlalchemy import func

    from models import ExameImagem, ExameImagemArquivo, ExameImagemDriveClinica

    exames = (
        ExameImagem.query.filter(
            ExameImagem.clinica_requisitante_id == clinica_id,
            ExameImagem.liberado_para_clinica.is_(True),
            ExameImagem.arquivo_pdf_url.isnot(None),
        )
        .order_by(ExameImagem.data_liberacao_clinica.desc().nullslast(), ExameImagem.id.desc())
        .limit(200)
        .all()
    )
    if not exames:
        return []
    ids = [exame.id for exame in exames]
    registros = {
        registro.exame_imagem_id: registro
        for registro in ExameImagemDriveClinica.query.filter(
            ExameImagemDriveClinica.clinica_id == clinica_id,
            ExameImagemDriveClinica.exame_imagem_id.in_(ids),
        ).all()
    }
    ultimas_imagens = dict(
        db.session.query(ExameImagemArquivo.exame_imagem_id, func.max(ExameImagemArquivo.id))
        .filter(ExameImagemArquivo.exame_imagem_id.in_(ids))
        .group_by(ExameImagemArquivo.exame_imagem_id)
        .all()
    )
    pendentes = []
    for exame in exames:
        registro = registros.get(exame.id)
        if (
            registro is None
            or registro.status != 'enviado'
            or registro.pdf_url != exame.arquivo_pdf_url
            or (ultimas_imagens.get(exame.id) or 0) > (registro.ultima_imagem_id or 0)
        ):
            pendentes.append((exame, registro))
        if len(pendentes) >= limite:
            break
    return pendentes


def _enviar_exame_para_clinica(access: str, conexao, exame, registro, raiz: str) -> int:
    from services import exame_imagem_galeria as galeria

    if not registro.pasta_id or not _pasta_existe(access, registro.pasta_id):
        registro.pasta_id = criar_pasta(access, nome_pasta_exame(exame, para_clinica=True), raiz)
        registro.pdf_id = None
        registro.ultima_imagem_id = 0
    enviados = 0
    for arquivo in galeria.arquivos(exame):
        if arquivo.id <= (registro.ultima_imagem_id or 0):
            continue
        enviar_arquivo(access, arquivo.filename or f'imagem-{arquivo.ordem:02d}.jpg', galeria.ler(arquivo), 'image/jpeg', registro.pasta_id)
        registro.ultima_imagem_id = arquivo.id
        enviados += 1
    if registro.pdf_url != exame.arquivo_pdf_url or not registro.pdf_id:
        pdf = galeria.ler_url(exame.arquivo_pdf_url, max_bytes=40 * 1024 * 1024)
        if registro.pdf_id:
            try:
                substituir_arquivo(access, registro.pdf_id, pdf, 'application/pdf')
            except _NaoEncontrado:
                registro.pdf_id = None
        if not registro.pdf_id:
            nome = exame.arquivo_pdf_filename or f'laudo-{exame.id}.pdf'
            registro.pdf_id = enviar_arquivo(access, nome, pdf, 'application/pdf', registro.pasta_id)
        registro.pdf_url = exame.arquivo_pdf_url
    return enviados


def sincronizar_clinica(clinica_id: int, *, limite: int = LIMITE_POR_RODADA_CLINICA) -> int:
    """Envia ao Drive da clínica os laudos liberados que ainda não estão lá.

    Idempotente: refaz só o que falta ou mudou (PDF novo, imagens novas, envio
    que falhou). Devolve quantos laudos foram enviados nesta rodada.
    """
    from models import ExameImagemDriveClinica
    from time_utils import utcnow

    conexao = conexao_da_clinica(clinica_id)
    if not conexao:
        return 0
    pendentes = _pendentes_da_clinica(clinica_id, limite)
    if not pendentes:
        return 0
    try:
        access = _access_token(conexao)
        raiz = _garantir_pasta_raiz(access, conexao)
    except Exception as exc:  # noqa: BLE001
        conexao.ultimo_erro = (str(exc) if isinstance(exc, GoogleDriveError) else 'Falha inesperada ao acessar o Google Drive.')[:255]
        db.session.add(conexao)
        db.session.commit()
        return 0
    enviados = 0
    for exame, registro in pendentes:
        if registro is None:
            registro = ExameImagemDriveClinica(exame_imagem_id=exame.id, clinica_id=clinica_id, imagens_enviadas=0, ultima_imagem_id=0)
        try:
            registro.imagens_enviadas = (registro.imagens_enviadas or 0) + _enviar_exame_para_clinica(access, conexao, exame, registro, raiz)
            registro.status = 'enviado'
            registro.erro = None
            registro.enviado_em = utcnow()
            conexao.ultimo_envio_em = registro.enviado_em
            conexao.ultimo_erro = None
            enviados += 1
            parar = False
        except Exception as exc:  # noqa: BLE001 - registra e segue; o portal não depende do Drive
            mensagem = str(exc) if isinstance(exc, GoogleDriveError) else 'Falha ao copiar o laudo para o Google Drive.'
            current_app.logger.warning('Cópia do exame %s para o Drive da clínica %s falhou: %s', exame.id, clinica_id, exc)
            registro.status = 'erro'
            registro.erro = mensagem[:255]
            conexao.ultimo_erro = mensagem[:255]
            # Problema da conta (API, espaço, autorização) vale para todos: para a rodada.
            parar = isinstance(exc, GoogleDriveError) and not isinstance(exc, _NaoEncontrado)
        db.session.add(registro)
        db.session.add(conexao)
        db.session.commit()
        if parar:
            break
    return enviados


def _executar_clinica(app, clinica_id: int):
    with app.app_context():
        try:
            sincronizar_clinica(clinica_id)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            app.logger.exception('Cópia para o Drive da clínica %s falhou', clinica_id)
        finally:
            db.session.remove()
            with _trava_clinicas:
                _clinicas_em_envio.discard(clinica_id)


def agendar_clinica(clinica_or_id) -> bool:
    """Dispara a cópia dos laudos liberados para o Drive da clínica, se conectado.

    Nunca levanta exceção e não sobrepõe duas rodadas da mesma clínica.
    """
    clinica_id = getattr(clinica_or_id, 'id', clinica_or_id)
    try:
        if not clinica_id or not conexao_da_clinica(clinica_id):
            return False
        app = current_app._get_current_object()
        if app.config.get('TESTING') or _verdadeiro(app.config.get('GOOGLE_DRIVE_SYNC_INLINE')):
            sincronizar_clinica(clinica_id)
            return True
        with _trava_clinicas:
            if clinica_id in _clinicas_em_envio:
                return False
            _clinicas_em_envio.add(clinica_id)
        threading.Thread(
            target=_executar_clinica, args=(app, clinica_id),
            name=f'google-drive-clinica-{clinica_id}', daemon=True,
        ).start()
        return True
    except Exception:  # noqa: BLE001
        current_app.logger.exception('Não foi possível agendar a cópia para o Drive da clínica')
        with _trava_clinicas:
            _clinicas_em_envio.discard(clinica_id)
        return False


def situacao_exame_clinica(exame) -> dict | None:
    """Situação da cópia do laudo no Drive da clínica solicitante."""
    from models import ExameImagemDriveClinica

    if not getattr(exame, 'clinica_requisitante_id', None):
        return None
    try:
        registro = ExameImagemDriveClinica.query.filter_by(
            exame_imagem_id=exame.id, clinica_id=exame.clinica_requisitante_id,
        ).first()
    except Exception:  # noqa: BLE001
        db.session.rollback()
        return None
    if not registro:
        return None
    return {'status': registro.status, 'pasta_url': url_pasta(registro.pasta_id), 'erro': registro.erro}

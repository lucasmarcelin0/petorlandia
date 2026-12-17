"""Hooks de request (request-id, cache de estáticos) e error handlers globais.

Extraído de app.py durante a modularização. Registrar com:

    from request_hooks import register_request_hooks
    register_request_hooks(app)
"""
from __future__ import annotations

import re
import uuid
from urllib.parse import urlsplit, urlunsplit

from flask import (
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user
from flask_wtf.csrf import CSRFError, generate_csrf
from werkzeug.exceptions import HTTPException, NotFound

from extensions import db
from helpers import ensure_veterinarian_membership, has_veterinarian_profile
from security.form_body import FormBodyAwareRequest, IncompleteFormBody
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError


def _attach_request_id():
    g.request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())


def _set_request_id_header(response):
    response.headers["X-Request-ID"] = getattr(g, "request_id", "")
    if current_app.config.get("SECURITY_HEADERS_ENABLED", True):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        # A Prefeitura integrada abre dentro do Casa a Casa (janela por cima do
        # mapa), então aceita moldura só do próprio site; o resto segue negando.
        moldura_propria = request.path.startswith("/limpeza-urbana/")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN" if moldura_propria else "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.path == "/surpresa/sala-a-dois.html":
            response.headers.setdefault(
                "Permissions-Policy",
                "camera=(self), microphone=(self), display-capture=(self), geolocation=(self)",
            )
        elif request.path == "/surpresa/karaoke.html":
            response.headers.setdefault(
                "Permissions-Policy",
                "camera=(), microphone=(self), midi=(), geolocation=()",
            )
        elif request.path in {"/surpresa/musica.html", "/surpresa/estudio.html"}:
            # Somente as páginas de prática podem pedir acesso ao instrumento.
            response.headers.setdefault(
                "Permissions-Policy",
                "camera=(), microphone=(self), midi=(self), geolocation=(self)",
            )
        elif request.path.rstrip("/") == "/vacina-pmo":
            # A tela do vacinador abre a camera dentro da pagina quando o
            # aparelho nao tem camera nativa de arquivo (notebook). Com
            # `camera=()` o getUserMedia era bloqueado pelo proprio servidor e
            # liberar a permissao no navegador nao adiantava: quem trabalhava
            # no computador nunca conseguia tirar a foto. So a camera, e so
            # nesta rota.
            response.headers.setdefault(
                "Permissions-Policy", "camera=(self), microphone=(), geolocation=(self)"
            )
        elif request.path.startswith("/limpeza-urbana/") or request.path.rstrip("/") == "/sfa/entomologia/casa-a-casa":
            # Comunicação e comprovação de limpeza: "Tirar foto agora" abre a
            # câmera dentro da página no computador (no celular é a câmera do
            # próprio aparelho). Mesmo motivo da rota do PMO acima. O Casa a
            # Casa abre a comunicação numa janela embutida, que herda a regra.
            response.headers.setdefault(
                "Permissions-Policy", "camera=(self), microphone=(), geolocation=(self)"
            )
        else:
            response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(self)")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'self'; "
            + ("frame-ancestors 'self'; " if moldura_propria else "frame-ancestors 'none'; ") +
            # jsdelivr precisa estar em font-src: o CSS do bootstrap-icons vem
            # de la e referencia a fonte no mesmo host. Sem isso a fonte era
            # bloqueada e todo icone `bi-*` virava um retangulo vazio.
            # blob: e obrigatorio: a foto recem-tirada no PMO so existe como
            # object URL ate o upload terminar, e o video do dia e montado em
            # canvas e exibido/baixado como blob. Sem isso o Chrome rejeita a
            # midia com "Media load rejected by URL safety check".
            "img-src 'self' data: blob: https:; "
            "media-src 'self' data: blob:; "
            "frame-src 'self' https://www.youtube.com https://www.youtube-nocookie.com; "
            "font-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://fonts.gstatic.com data:; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://fonts.googleapis.com; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://www.googletagmanager.com; "
            "connect-src 'self' https://www.petorlandia.com.br https://chatgpt.com https://chat.openai.com "
            "https://www.google-analytics.com https://region1.google-analytics.com; "
            # O consentimento OAuth responde ao "Autorizar acesso" com um
            # redirecionamento para o cliente; o navegador aplica form-action a
            # esse destino. Sem o Claude aqui o clique não fazia nada.
            # "Conectar Google Drive" é um POST que redireciona para o
            # consentimento do Google: sem accounts.google.com o botão parava.
            "form-action 'self' https://chatgpt.com https://chat.openai.com "
            "https://claude.ai https://claude.com https://accounts.google.com "
            "https://www.mercadopago.com.br"
            + (" " + g.laudos_callback_origin if getattr(g, "laudos_callback_origin", None) else ""),
        )
        if request.is_secure or request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip() == "https":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.path == "/service-worker.js":
        # Um worker antigo continua controlando todas as páginas autenticadas;
        # nunca permita que autenticação ou defaults de estáticos reintroduzam
        # cache prolongado nessa resposta.
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    elif request.endpoint == "static":
        if request.args.get("v"):
            max_age = int(current_app.config.get("SEND_FILE_VERSIONED_MAX_AGE", 31536000))
            response.headers["Cache-Control"] = f"public, max-age={max_age}, immutable"
        else:
            max_age = int(current_app.config.get("SEND_FILE_MAX_AGE_DEFAULT", 3600))
            response.headers["Cache-Control"] = f"public, max-age={max_age}"
    elif response.status_code >= 400:
        response.headers["Cache-Control"] = "no-store"
    elif current_user.is_authenticated:
        # Páginas autenticadas podem conter dados pessoais e clínicos.
        #
        # Exceção estreita: uma view pode declarar `private` + `max-age` para
        # dizer "isto é do próprio usuário e não muda" — é o caso da foto do
        # animal servida pelo proxy do PMO. Antes esta linha sobrescrevia esse
        # cabeçalho e o navegador rebaixava a mesma imagem a cada render, com
        # o dyno buscando tudo de novo no S3. Quem não declara nada continua
        # em `no-store`.
        cache_declarado = response.headers.get("Cache-Control", "")
        if "max-age" not in cache_declarado or "private" not in cache_declarado:
            response.headers["Cache-Control"] = "private, no-store"
    return response


def _redirect_insecure_request():
    if current_app.config.get("TESTING") or not current_app.config.get("FORCE_HTTPS", True):
        return None
    host = request.host.split(":", 1)[0].lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        return None

    # Redirecionamento canônico de apex domain (petorlandia.com.br -> www.petorlandia.com.br).
    # Garante que qualquer requisição que atinja o servidor sem www seja redirecionada
    # diretamente para https://www.petorlandia.com.br com status 301, sem passar por
    # downgrade HTTP inseguro intermediário.
    if host == "petorlandia.com.br":
        parts = urlsplit(request.url)
        canonical_url = urlunsplit(("https", "www.petorlandia.com.br", parts.path, parts.query, parts.fragment))
        return redirect(canonical_url, code=301)

    forwarded = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
    if request.is_secure or forwarded == "https":
        return None
    parts = urlsplit(request.url)
    secure_url = urlunsplit(("https", parts.netloc, parts.path, parts.query, parts.fragment))
    return redirect(secure_url, code=308)


# O que a conta de uma unidade de saúde ainda usa fora da área SINAN: sair, trocar a
# própria senha e o que as páginas dela carregam (CEP da ficha, token CSRF, worker).
_LIVRES_CONTA_UNIDADE = frozenset({
    "logout", "change_password", "login_view", "api_cep_lookup", "fresh_csrf_token",
    "service_worker", "favicon_ico", "health_live", "health_ready", "ver_como_sair",
})


def _ver_como_somente_leitura():
    """No "Ver como" (services.ver_como) o administrador só lê: envios que gravam são recusados.

    "Sair" da conta vista devolve o administrador à própria conta, sem deslogar.
    """
    from services.ver_como import CHAVE_SESSAO, MENSAGEM_SOMENTE_LEITURA, METODOS_DE_LEITURA, ativo

    if CHAVE_SESSAO not in session:
        return None
    current_user.is_authenticated  # carrega a conta e, com ela, o modo
    if not ativo():
        return None
    nome = (request.endpoint or "").rsplit(".", 1)[-1]
    if nome == "logout":
        return redirect(url_for("ver_como_sair"))
    if nome == "ver_como_sair" or request.method in METODOS_DE_LEITURA:
        return None
    if request.accept_mimetypes["application/json"] >= request.accept_mimetypes["text/html"]:
        return jsonify(success=False, error="Forbidden", message=MENSAGEM_SOMENTE_LEITURA,
                       category="warning"), 403
    flash(MENSAGEM_SOMENTE_LEITURA, "warning")
    return redirect(_back_to_form_target(), code=303)


_BODY = re.compile(r"<body\b[^>]*>", re.IGNORECASE)


def _faixa_ver_como(response):
    """Faixa fixa em toda página HTML enquanto o administrador vê o site como outra conta."""
    from services.ver_como import ativo

    dados = ativo()
    if (not dados or response.direct_passthrough or response.is_streamed or response.mimetype != "text/html"
            or response.headers.get("Content-Encoding")):
        return response
    corpo = response.get_data(as_text=True)
    marca = _BODY.search(corpo)
    if marca is None:
        return response
    faixa = render_template("partials/ver_como_faixa.html", ver_como=dados)
    response.set_data(corpo[:marca.end()] + faixa + corpo[marca.end():])
    return response


def _manter_conta_de_unidade_na_notificacao():
    """Conta com o perfil "Unidade de saúde (somente Notificação SINAN)" ou "Master da
    Notificação SINAN" fica dentro da área SINAN.

    As rotas da área já conferem a unidade de cada ficha; aqui só se fecha o
    resto do site. Demais contas não são afetadas.
    """
    endpoint = request.endpoint or ""
    if not endpoint or endpoint == "static" or endpoint.endswith(".static"):
        return None
    from services.sfa_notificacao import conta_so_notificacao, pode_acessar

    if not conta_so_notificacao(current_user):
        return None
    nome = endpoint.rsplit(".", 1)[-1]
    if nome in _LIVRES_CONTA_UNIDADE:
        return None
    if not pode_acessar(current_user):
        return render_template("sfa/notificacao_sem_unidade.html"), 403
    if nome.startswith("notificacao_"):
        return None
    pede_json = request.accept_mimetypes["application/json"] > request.accept_mimetypes["text/html"]
    if request.method == "GET" and not pede_json:
        return redirect(url_for("sfa_routes.notificacao_fichas"))
    raise NotFound()


def _health_response(ready: bool):
    if not ready:
        return jsonify(status="ok"), 200
    try:
        db.session.execute(text("SELECT 1"))
        return jsonify(status="ready"), 200
    except Exception:  # noqa: BLE001 - no internal details in readiness output
        current_app.logger.exception("readiness_check_failed")
        return jsonify(status="not_ready"), 503


def handle_http_exception(err):
    current_app.logger.warning(
        "http_exception",
        extra={
            "path": request.path,
            "status_code": err.code,
            "request_id": getattr(g, "request_id", None),
        },
    )
    wants_json = (
        request.accept_mimetypes["application/json"]
        >= request.accept_mimetypes["text/html"]
    )

    is_route_miss_404 = isinstance(err, NotFound) and getattr(request, "routing_exception", None) is not None
    if (
        is_route_miss_404
        and request.accept_mimetypes["text/html"] >= request.accept_mimetypes["application/json"]
        and request.method == 'GET'
        and not request.path.startswith('/static/')
        and current_user.is_authenticated
        and has_veterinarian_profile(current_user)
    ):
        membership = ensure_veterinarian_membership(getattr(current_user, 'veterinario', None))
        if membership and not membership.is_active():
            flash('Sua assinatura de veterinário expirou. Renove para continuar acessando as funcionalidades.', 'warning')
            return redirect(url_for('veterinarian_membership'))

    if wants_json:
        # Defense in depth: avoid leaking cross-tenant resource existence in JSON APIs.
        sanitized_message = err.description
        sanitized_error = err.name
        if err.code in (403, 404):
            sanitized_error = "Not Found"
            sanitized_message = "Resource not found."
        payload = {
            "error": sanitized_error,
            "message": sanitized_message,
            "request_id": getattr(g, "request_id", None),
        }
        status_code = 404 if err.code in (403, 404) else err.code
        return jsonify(payload), status_code
    db.session.rollback()
    return render_template("errors/http.html", error=err), err.code


def handle_csrf_error(err):
    current_app.logger.warning(
        "csrf_error",
        extra={
            "path": request.path,
            "status_code": 400,
            "request_id": getattr(g, "request_id", None),
        },
    )
    wants_json = (
        request.accept_mimetypes["application/json"]
        >= request.accept_mimetypes["text/html"]
    )
    if wants_json:
        payload = {
            "error": "CSRF token missing or invalid",
            "message": "Falha de validação. Recarregue a página e tente novamente.",
            "errors": {"csrf_token": ["Falha de validação. Recarregue a página e tente novamente."]},
            "request_id": getattr(g, "request_id", None),
        }
        return jsonify(payload), 400
    db.session.rollback()
    flash(
        "Sua sessão foi atualizada. Confira os dados e envie o formulário novamente.",
        "warning",
    )

    # Uma falha de CSRF pode acontecer após muito tempo com o formulário
    # aberto ou durante uma troca de sessão. Para HTML, devolvemos a pessoa ao
    # próprio formulário em vez de expor uma página técnica "400 Bad Request".
    return redirect(_back_to_form_target(), code=303)


def handle_incomplete_form_body(err):
    """Envio cortado no meio: a rota não roda e quem enviou sabe o que houve.

    Ver ``security/form_body.py``: sem isto o formulário chegava vazio e a
    rota gravava campos em branco (animais com nome "None").
    """
    current_app.logger.warning(
        "incomplete_form_body",
        extra={
            "path": request.path,
            "status_code": 400,
            "content_length": request.content_length,
            "request_id": getattr(g, "request_id", None),
        },
    )
    db.session.rollback()
    message = err.description
    wants_json = (
        request.accept_mimetypes["application/json"]
        >= request.accept_mimetypes["text/html"]
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
    )
    if wants_json:
        return jsonify(
            success=False,
            error="incomplete_body",
            message=message,
            category="danger",
            request_id=getattr(g, "request_id", None),
        ), 400
    flash(message, "danger")
    return redirect(_back_to_form_target(), code=303)


def _back_to_form_target():
    """Endereço do formulário de onde o envio partiu (mesma origem), ou "/"."""
    redirect_target = None
    if request.referrer:
        parsed_referrer = urlsplit(request.referrer)
        if (
            parsed_referrer.scheme in {"http", "https"}
            and parsed_referrer.netloc == request.host
        ):
            redirect_target = urlunsplit(
                ("", "", parsed_referrer.path or request.path, parsed_referrer.query, "")
            )

    if redirect_target is None:
        # Sem referrer utilizável, cair em request.path só funciona se a rota
        # atender GET. Em rotas POST-only (ex.: /animal/<id>/deletar) o 303
        # levava a um GET que devolvia "405 Method Not Allowed" — troca uma
        # página técnica por outra, escondendo o aviso de sessão atualizada.
        rule_methods = getattr(request.url_rule, "methods", None) or set()
        redirect_target = request.path if "GET" in rule_methods else "/"

    return redirect_target


def _fresh_csrf_token_response():
    """Entrega um token novo sem obrigar a pessoa a recarregar a tela.

    Telas operacionais ficam abertas durante horas. O token assinado do HTML
    vence antes da sessao do usuario; este endpoint permite que o wrapper de
    ``fetch`` renove somente o token e repita a acao original uma vez.
    """
    response = jsonify(
        {
            "success": True,
            "csrf_token": generate_csrf(),
            "authenticated": bool(current_user.is_authenticated),
        }
    )
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    return response


# Dados que o banco exige únicos e que a pessoa digita num formulário. O nome
# vem do Postgres ("user_email_key"); a segunda forma é a do SQLite dos testes.
_DADO_DUPLICADO = (
    (("user_email_key", "user.email"), "Este e-mail já está em uso por outro cadastro."),
    (("user_cpf_key", "user.cpf"), "Este CPF já está em uso por outro cadastro."),
)


def _mensagem_de_dado_duplicado(err):
    if not isinstance(err, IntegrityError):
        return None
    detalhe = str(getattr(err, "orig", None) or err).lower()
    if "unique" not in detalhe and "duplicate" not in detalhe:
        return None
    for marcas, mensagem in _DADO_DUPLICADO:
        if any(marca in detalhe for marca in marcas):
            return mensagem
    return None


def handle_unhandled_exception(err):
    # E-mail ou CPF repetido não é falha do sistema: é um dado que a pessoa
    # precisa corrigir. As rotas devem conferir antes de gravar; esta é a rede
    # para a que esquecer, no lugar de um 500 "erro inesperado" sem pista.
    duplicado = _mensagem_de_dado_duplicado(err)
    if duplicado:
        db.session.rollback()
        current_app.logger.warning(
            "duplicate_record",
            extra={"path": request.path, "request_id": getattr(g, "request_id", None)},
        )
        if (
            request.accept_mimetypes["application/json"]
            >= request.accept_mimetypes["text/html"]
        ):
            payload = {
                "success": False,
                "error": "Conflict",
                "message": duplicado,
                "category": "warning",
                "request_id": getattr(g, "request_id", None),
            }
            return jsonify(payload), 409
        flash(duplicado, "warning")
        return redirect(_back_to_form_target(), code=303)

    current_app.logger.exception(
        "unhandled_error",
        extra={"path": request.path, "request_id": getattr(g, "request_id", None)},
    )

    # A sessão pode estar suja depois da exceção; desfaz antes de qualquer
    # outra coisa para o alerta não esbarrar nela.
    db.session.rollback()

    from services.error_alerts import alert_unhandled_error

    alert_unhandled_error(
        err,
        path=request.path,
        request_id=getattr(g, "request_id", None),
        method=request.method,
    )

    wants_json = (
        request.accept_mimetypes["application/json"]
        >= request.accept_mimetypes["text/html"]
    )
    if wants_json:
        payload = {
            "error": "Internal Server Error",
            "message": "Erro inesperado. Tente de novo; se continuar, avise o suporte.",
            "request_id": getattr(g, "request_id", None),
        }
        return jsonify(payload), 500
    return render_template("errors/500.html"), 500


def register_request_hooks(app):
    # Corpo de formulário cortado vira 400 em vez de formulário vazio.
    app.request_class = FormBodyAwareRequest
    app.before_request(_redirect_insecure_request)
    app.before_request(_attach_request_id)
    app.before_request(_ver_como_somente_leitura)
    app.before_request(_manter_conta_de_unidade_na_notificacao)
    app.after_request(_set_request_id_header)
    app.after_request(_faixa_ver_como)
    app.add_url_rule("/live", endpoint="health_live", view_func=lambda: _health_response(False), methods=["GET"])
    app.add_url_rule("/ready", endpoint="health_ready", view_func=lambda: _health_response(True), methods=["GET"])
    app.add_url_rule(
        "/csrf-token",
        endpoint="fresh_csrf_token",
        view_func=_fresh_csrf_token_response,
        methods=["GET"],
    )
    app.register_error_handler(HTTPException, handle_http_exception)
    app.register_error_handler(CSRFError, handle_csrf_error)
    app.register_error_handler(IncompleteFormBody, handle_incomplete_form_body)
    app.register_error_handler(Exception, handle_unhandled_exception)

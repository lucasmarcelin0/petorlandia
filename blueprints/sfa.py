"""
blueprints/sfa.py
=================
Blueprint Flask para o módulo SFA — Síndromes Febris Agudas de Orlândia.

Rotas:
  GET  /sfa/                    → Dashboard operacional
  GET  /sfa/pacientes           → Lista de pacientes com filtros
  GET  /sfa/paciente/<id>       → Detalhe do paciente
  POST /sfa/paciente/<id>/whatsapp → Marca status WhatsApp
  GET  /sfa/p/<token>           → Redirect para formulário T0 (substitui doGet do GAS)
  POST /sfa/webhook/t0          → Compatibilidade legada desativada (410)
  POST /sfa/webhook/t7         → Compatibilidade legada desativada (410)
  POST /sfa/webhook/t30         → Compatibilidade legada desativada (410)
  POST /sfa/sync                → Dispara sincronização SINAN manualmente
  POST /sfa/rotina              → Roda todas as rotinas (verificar_seguimento etc.)
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import hmac
import hashlib
import io
import json
import os
import re
from functools import wraps

from extensions import csrf
from flask import (
    Blueprint,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
    current_app,
)
from flask_login import current_user
from template_filters import data_br

bp = Blueprint("sfa_routes", __name__, url_prefix="/sfa",
               template_folder="../templates/sfa")

# Os testes do SFA montam um Flask cru só com este blueprint, sem a factory:
# filtro usado em template do SFA precisa estar registrado aqui também.
bp.add_app_template_filter(data_br, "data_br")


def get_blueprint():
    return bp


def _sfa_source_sheet_url() -> str:
    source = os.getenv(
        "SFA_SHEET_ID_SINAN",
        "15UdUxNhuL3VUNpJr_iEiiWTVM-rlKtVcGPeY9jSFJ_E",
    ).strip()
    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", source)
    spreadsheet_id = match.group(1) if match else source
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", spreadsheet_id):
        return ""
    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    gid = os.getenv("SFA_SHEET_GID_SINAN", "").strip()
    if gid.isdigit():
        url += f"#gid={gid}"
    return url


@bp.context_processor
def _inject_sfa_source_sheet_url():
    return {"sfa_source_sheet_url": _sfa_source_sheet_url()}


# ---------------------------------------------------------------------------
# Helpers de segurança
# ---------------------------------------------------------------------------

def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _usuario_admin_autenticado() -> bool:
    return bool(
        current_user.is_authenticated
        and (getattr(current_user, "role", "") or "").lower() == "admin"
    )


def _token_admin_informado() -> str:
    return (request.headers.get("X-SFA-Token") or request.args.get("token", "")).strip()


def _acesso_interno_sfa_liberado() -> bool:
    """
    Libera acesso às rotas internas do SFA para:
      - usuário admin autenticado; ou
      - token administrativo válido.

    Em produção, o módulo fica fechado por padrão. Para desenvolvimento local,
    o comportamento antigo pode ser reabilitado com SFA_ALLOW_OPEN_ACCESS=1.
    """
    if current_app.testing:
        return True
    if _usuario_admin_autenticado():
        return True
    token_esperado = os.getenv("SFA_ADMIN_TOKEN", "").strip()
    token_recebido = _token_admin_informado()
    if token_esperado and token_recebido:
        return hmac.compare_digest(token_recebido, token_esperado)
    return _env_flag("SFA_ALLOW_OPEN_ACCESS", default=False)


def _bloquear_acesso_interno():
    if current_user.is_authenticated:
        abort(403)
    login_endpoint = "login_view"
    if login_endpoint in current_app.view_functions:
        return redirect(url_for(login_endpoint, next=request.url))
    abort(401)


def require_sfa_internal_access(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if _acesso_interno_sfa_liberado():
            return view(*args, **kwargs)
        return _bloquear_acesso_interno()

    return wrapper


def require_entomologia_access(view):
    """Território e vigilância: acesso interno do SFA ou papel "Combate à dengue".

    O papel dá acesso somente a esta área; pacientes e demais telas do SFA
    continuam restritos a ``require_sfa_internal_access``.
    """
    @wraps(view)
    def wrapper(*args, **kwargs):
        from services.entomologia_acesso import membro_equipe
        if _acesso_interno_sfa_liberado() or membro_equipe(current_user):
            return view(*args, **kwargs)
        return _bloquear_acesso_interno()

    return wrapper


def _acesso_area_dia_liberado() -> bool:
    from services.sfa_estagiaria_acesso import eh_estagiaria
    return _acesso_interno_sfa_liberado() or eh_estagiaria(current_user)


def require_sfa_area_dia_access(view):
    """Contatos de hoje: acesso interno do SFA ou papel "Estagiária SFA".

    O papel abre somente essa tela; fichas, exportações e supervisão continuam
    restritas a ``require_sfa_internal_access``.
    """
    @wraps(view)
    def wrapper(*args, **kwargs):
        if _acesso_area_dia_liberado():
            return view(*args, **kwargs)
        return _bloquear_acesso_interno()

    return wrapper


def require_cadastro_admin(view):
    """Cadastro pessoal: somente uma sessão autenticada com papel admin."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not _usuario_admin_autenticado():
            response = jsonify({'error': 'Consulta restrita ao administrador.'})
            response.status_code = 403 if current_user.is_authenticated else 401
        else:
            response = current_app.make_response(view(*args, **kwargs))
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.vary.add('Cookie')
        return response

    return wrapper


def _acesso_territorio_liberado() -> bool:
    from services.entomologia_acesso import membro_equipe
    return _acesso_interno_sfa_liberado() or membro_equipe(current_user)


@bp.context_processor
def _inject_sfa_acesso_completo():
    # A barra lateral mostra só as áreas da conta: a equipe de combate à dengue vê o território;
    # quem responde por uma unidade de saúde vê a notificação SINAN (blueprints.sfa_notificacao_routes).
    return {"sfa_acesso_completo": _acesso_interno_sfa_liberado,
            "sfa_acesso_territorio": _acesso_territorio_liberado,
            "sfa_acesso_area_dia": _acesso_area_dia_liberado}


# ---------------------------------------------------------------------------
# Autenticação simples por token de admin
# ---------------------------------------------------------------------------

def _verificar_token_admin() -> bool:
    """Verifica se a requisição tem o token de admin do SFA."""
    return _acesso_interno_sfa_liberado()


def _verificar_webhook_secret() -> bool:
    """Verifica o segredo compartilhado nos webhooks do Google Apps Script."""
    if current_app.testing:
        return True
    secret_esperado = os.getenv("SFA_WEBHOOK_SECRET", "").strip()
    if not secret_esperado:
        current_app.logger.warning(
            "SFA webhook rejeitado porque SFA_WEBHOOK_SECRET não está configurado."
        )
        return False
    secret = request.headers.get("X-SFA-Secret") or request.args.get("secret", "")
    return hmac.compare_digest(secret, secret_esperado)


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

@bp.route("/entomologia")
@require_entomologia_access
def entomologia():
    from blueprints.entomologia_routes import acoes_territoriais, publicacao_vigente, usuario_pode_alterar
    from services.entomologia_service import dataset_atual, load_reference_maps

    dataset = dict(dataset_atual())
    dataset['reference_maps'] = [
        dict(item, url=url_for('sfa_routes.entomologia_mapa', filename=item['file'],
                               token=_token_admin_informado() or None))
        for item in load_reference_maps()
    ]
    dataset['territory_url'] = url_for('sfa_routes.entomologia_territorio',
                                       token=_token_admin_informado() or None)
    acesso_completo = _acesso_interno_sfa_liberado()
    if not current_app.testing:
        try:
            # Se os dados mudaram desde a última versão gravada, já começa a montar a nova (a anterior serve enquanto isso).
            from services import entomologia_atlas_artefatos as _atlas_artefatos
            # Fora do Heroku (testes, máquina local) não há pré-montagem: uma thread montando as camadas em paralelo
            # disputava a conexão do banco com a própria requisição. Lá, o índice é montado no primeiro pedido.
            if _atlas_artefatos.ativo():
                _versao = _atlas_artefatos.versao_atual()
                if _versao and not _atlas_artefatos.existe(_versao):
                    _atlas_artefatos.atualizar_em_segundo_plano(current_app._get_current_object())
        except Exception:                      # só acelera a busca; a tela abre mesmo sem isso
            current_app.logger.warning('Pré-montagem do índice do atlas não iniciou.', exc_info=True)
    dataset['atlas_urls'] = {
        'catalog': url_for('sfa_routes.entomologia_atlas_catalogo', token=_token_admin_informado() or None),
        'layer': url_for('sfa_routes.entomologia_atlas_camada', layer='LAYER', token=_token_admin_informado() or None),
        'sinan': url_for('sfa_routes.entomologia_atlas_sinan', token=_token_admin_informado() or None),
        'addresses':url_for('sfa_routes.atlas_cnefe_layers',token=_token_admin_informado() or None),
        'dengue_auto': url_for('sfa_routes.atlas_dengue_auto_sync'),
        'dengue_auto_report': url_for('sfa_routes.atlas_dengue_auto_report', token=_token_admin_informado() or None),
        'clinical_allowed': acesso_completo,
    }
    dataset['editor_urls'] = {
        'catalog':url_for('sfa_routes.atlas_editor_catalog',token=_token_admin_informado() or None),
        'layer':url_for('sfa_routes.atlas_editor_layer',key='KEY',token=_token_admin_informado() or None),
        'history':url_for('sfa_routes.atlas_editor_history',key='KEY',token=_token_admin_informado() or None),
        'search':url_for('sfa_routes.atlas_place_search',token=_token_admin_informado() or None),
        'search_index':url_for('sfa_routes.atlas_search_index',token=_token_admin_informado() or None),
        'search_place':url_for('sfa_routes.atlas_search_place',token=_token_admin_informado() or None),
        'street_network':url_for('sfa_routes.atlas_street_network',token=_token_admin_informado() or None),
        'cadastre':url_for('sfa_routes.atlas_cadastre_drawing',code='CODE',token=_token_admin_informado() or None),
        'documents':url_for('sfa_routes.atlas_documents',token=_token_admin_informado() or None),
    }
    dataset['actions'] = acoes_territoriais(completo=acesso_completo)
    publicacao = publicacao_vigente()
    dataset['publication'] = ({'id': publicacao.id, 'inicio': publicacao.inicio.isoformat(),
                               'fim': publicacao.fim.isoformat()} if publicacao else None)
    cadastral_admin_enabled = _usuario_admin_autenticado()
    if cadastral_admin_enabled:
        dataset['cadastre_search_url'] = url_for('sfa_routes.entomologia_cadastro_imoveis')
        dataset['cadastre_detail_base_url'] = url_for('sfa_routes.entomologia_cadastro_imovel', property_code='CODE')

    response = current_app.make_response(render_template(
        "sfa/entomologia.html", dataset=dataset, token=_token_admin_informado() or None,
        acesso_completo=acesso_completo, pode_alterar=usuario_pode_alterar(),
        cadastral_admin_enabled=cadastral_admin_enabled,
    ))
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@bp.get('/entomologia/cadastro/imoveis')
@require_cadastro_admin
def entomologia_cadastro_imoveis():
    from services.entomologia_cadastro import search_cadastro

    return jsonify(search_cadastro(request.args.get('q', ''), request.args.get('limit', 20)))


@bp.get('/entomologia/cadastro/imoveis/<property_code>')
@require_cadastro_admin
def entomologia_cadastro_imovel(property_code):
    from services.entomologia_cadastro import get_cadastro_property

    if len(property_code) > 100:
        return jsonify({'error': 'Imóvel não encontrado.'}), 404
    result = get_cadastro_property(property_code)
    if result is None:
        return jsonify({'error': 'Imóvel não encontrado.'}), 404
    return jsonify(result)


@bp.route('/entomologia/atlas/camadas')
@require_entomologia_access
def entomologia_atlas_catalogo():
    from services import entomologia_atlas_artefatos as artefatos
    from services.entomologia_atlas import layer_id
    # Pronto no banco quando a versão atual já foi montada; senão, monta na hora como antes.
    pronto = artefatos.catalogo()
    if pronto is None:
        from services.entomologia_atlas import active_earth
        from services.entomologia_atlas_editor import catalog
        from services.entomologia_cadastre import active as active_cadastre
        from services.entomologia_cnefe import active as active_cnefe
        pronto = {'source': active_earth()['source'], 'cnefe_source': active_cnefe()['source'],
                  'cadastre_source': active_cadastre()['source'], 'items': catalog(True)}
    response = jsonify({'source': pronto['source'], 'cnefe_source':pronto['cnefe_source'], 'cadastre_source':pronto['cadastre_source'], 'layers':[
        ({**item,'allowed':True} if not item['clinical'] or _acesso_interno_sfa_liberado() else
         {'id':item['id'],'title':'Casos Dengue' if item['id']=='earth-'+layer_id('Casos Dengue') else 'Camada de saúde restrita',
          'clinical':True,'allowed':False,'count':None,'color':item['color']})
        for item in pronto['items']
    ]})
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@bp.route('/entomologia/atlas/camadas/<layer>')
@require_entomologia_access
def entomologia_atlas_camada(layer):
    from services import entomologia_atlas_artefatos as artefatos
    pronta = artefatos.camada(layer)
    if pronta is not None:
        item, clinica = pronta
        if clinica and not _acesso_interno_sfa_liberado():
            abort(404)
        response = artefatos.resposta(item)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response
    from services.entomologia_atlas_editor import layers
    available=layers(_acesso_interno_sfa_liberado())
    data=available.get(layer) or available.get('earth-'+layer)
    if not data:
        abort(404)
    response = jsonify({'type':'FeatureCollection','features':data['features'],'source':data['origin']})
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@bp.route('/entomologia/atlas/sinan')
@require_sfa_internal_access
def entomologia_atlas_sinan():
    from services.entomologia_atlas import active_earth, live_sheet
    try:
        data = live_sheet(active_earth(), force=request.args.get('refresh') == '1')
    except Exception as exc:
        current_app.logger.warning('Atlas: fonte Sheets indisponível (%s)', type(exc).__name__)
        response = jsonify({'error': 'Não foi possível consultar a planilha. Tente atualizar a fonte.'})
        response.status_code = 503
    else:
        try:
            # Registros sem SINAN marcado no Earth recebem a posição automática pelo endereço.
            from services.entomologia_dengue_auto import apply_positions
            data = apply_positions(data)
        except Exception:                      # a consulta da planilha não depende da camada automática
            current_app.logger.warning('Atlas: posições automáticas indisponíveis na consulta da planilha.', exc_info=True)
        response = jsonify(data)
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@bp.route('/entomologia/territorio.json')
@require_entomologia_access
def entomologia_territorio():
    from services.entomologia_service import load_field_territory
    response = jsonify(load_field_territory())
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@bp.route("/entomologia/mapas/<filename>")
@require_entomologia_access
def entomologia_mapa(filename):
    from services.entomologia_service import DATA_DIR, load_reference_maps

    if filename not in {item['file'] for item in load_reference_maps()}:
        abort(404)
    response = send_file(DATA_DIR / 'maps' / filename)
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@bp.route("/")
@require_sfa_internal_access
def dashboard():
    from services.sfa_service import (
        stats_painel, link_whatsapp, normalizar_telefone, diagnostico_configuracao, resumo_dados_teste_sfa
    )
    from services.sfa_service import (
        msg_convite_t0, msg_lembrete_t7, msg_lembrete_t30, ACOES_QUE_GERAM_CONTATO
    )

    mes_selecionado = request.args.get("mes", "").strip()
    mes_valido = _parse_month_filter(mes_selecionado)
    if mes_selecionado and not mes_valido:
        mes_selecionado = ""
    mes_label = ""
    if mes_valido:
        year, month = mes_valido
        mes_label = f"{month:02d}/{year}"

    from blueprints.sfa_passos import listar_passos
    passos_pesquisa = listar_passos()
    stats = stats_painel(mes_inicio_sintomas=mes_selecionado)
    diagnostico = diagnostico_configuracao()
    resumo_testes = resumo_dados_teste_sfa()
    filtros_mes_pacientes = {"mes_inicio_sintomas": mes_selecionado} if mes_selecionado else {}

    # Enriquece a fila com links WhatsApp prontos
    for p in stats["fila"]:
        tel = normalizar_telefone(p.telefone or "")
        acao = p.proxima_acao or ""
        p._link_whatsapp = ""
        if tel and acao in ACOES_QUE_GERAM_CONTATO:
            try:
                if acao == "Convidar T0":
                    msg = msg_convite_t0(p.nome, p.id_estudo, p.token_acesso or "")
                elif "T7" in acao:
                    msg = msg_lembrete_t7(p.nome, p.id_estudo, p.token_acesso or "")
                elif "T30" in acao:
                    msg = msg_lembrete_t30(p.nome, p.id_estudo, p.token_acesso or "")
                else:
                    msg = ""
                if msg:
                    p._link_whatsapp = link_whatsapp(tel, msg)
            except Exception:
                pass

    return render_template(
        "sfa/dashboard.html",
        passos_pesquisa=passos_pesquisa,
        stats=stats,
        diagnostico=diagnostico,
        resumo_testes=resumo_testes,
        mes_selecionado=mes_selecionado,
        mes_label=mes_label,
        filtros_mes_pacientes=filtros_mes_pacientes,
    )


# ---------------------------------------------------------------------------
# Lista de pacientes
# ---------------------------------------------------------------------------

def _coletar_filtros_pacientes() -> dict[str, str]:
    return {
        "visao": request.args.get("visao", "reais").strip() or "reais",
        "grupo": request.args.get("grupo", ""),
        "status": request.args.get("status", ""),
        "q": request.args.get("q", "").strip(),
        "mes_inicio_sintomas": request.args.get("mes_inicio_sintomas", "").strip(),
        "data_inicio_sintomas": request.args.get("data_inicio_sintomas", "").strip(),
        "data_inicio_sintomas_de": request.args.get("data_inicio_sintomas_de", "").strip(),
        "data_inicio_sintomas_ate": request.args.get("data_inicio_sintomas_ate", "").strip(),
        "data_notificacao_de": request.args.get("data_notificacao_de", "").strip(),
        "data_notificacao_ate": request.args.get("data_notificacao_ate", "").strip(),
        "respondido_t0_de": request.args.get("respondido_t0_de", "").strip(),
        "respondido_t0_ate": request.args.get("respondido_t0_ate", "").strip(),
        "respondido_t7_de": request.args.get("respondido_t7_de", "").strip(),
        "respondido_t7_ate": request.args.get("respondido_t7_ate", "").strip(),
        "respondido_t30_de": request.args.get("respondido_t30_de", "").strip(),
        "respondido_t30_ate": request.args.get("respondido_t30_ate", "").strip(),
        "proxima_acao_ate": request.args.get("proxima_acao_ate", "").strip(),
        "situacao_data": request.args.get("situacao_data", "").strip(),
        "dados_sinan": request.args.get("dados_sinan", "").strip(),
    }


def _filtros_pacientes_vazios(visao: str = "reais") -> dict[str, str]:
    return {
        "visao": visao,
        "grupo": "",
        "status": "",
        "q": "",
        "mes_inicio_sintomas": "",
        "data_inicio_sintomas": "",
        "data_inicio_sintomas_de": "",
        "data_inicio_sintomas_ate": "",
        "data_notificacao_de": "",
        "data_notificacao_ate": "",
        "respondido_t0_de": "",
        "respondido_t0_ate": "",
        "respondido_t7_de": "",
        "respondido_t7_ate": "",
        "respondido_t30_de": "",
        "respondido_t30_ate": "",
        "proxima_acao_ate": "",
        "situacao_data": "",
        "dados_sinan": "",
    }


def _parse_month_filter(value: str) -> tuple[int, int] | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.strptime(text, "%Y-%m")
    except ValueError:
        return None
    return parsed.year, parsed.month


def _date_field_to_iso_expr(field):
    from sqlalchemy import func

    return (
        func.substr(field, 7, 4)
        + "-"
        + func.substr(field, 4, 2)
        + "-"
        + func.substr(field, 1, 2)
    )


def _parse_date_filter(value: str):
    from services.sfa_service import parse_data

    return parse_data(value)


def _apply_string_date_range(query, field, start_value: str, end_value: str):
    parsed_start = _parse_date_filter(start_value)
    parsed_end = _parse_date_filter(end_value)
    iso_expr = _date_field_to_iso_expr(field)

    if parsed_start:
        query = query.filter(iso_expr >= parsed_start.isoformat())
    if parsed_end:
        query = query.filter(iso_expr <= parsed_end.isoformat())
    return query


def _apply_timestamp_range(query, field, start_value: str, end_value: str):
    parsed_start = _parse_date_filter(start_value)
    parsed_end = _parse_date_filter(end_value)

    if parsed_start:
        query = query.filter(field >= datetime.combine(parsed_start, time.min))
    if parsed_end:
        query = query.filter(field < datetime.combine(parsed_end + timedelta(days=1), time.min))
    return query


def _string_date_conditions(field, start_value: str, end_value: str):
    parsed_start = _parse_date_filter(start_value)
    parsed_end = _parse_date_filter(end_value)
    iso_expr = _date_field_to_iso_expr(field)
    conditions = []

    if parsed_start:
        conditions.append(iso_expr >= parsed_start.isoformat())
    if parsed_end:
        conditions.append(iso_expr <= parsed_end.isoformat())
    return conditions


def _timestamp_conditions(field, start_value: str, end_value: str):
    parsed_start = _parse_date_filter(start_value)
    parsed_end = _parse_date_filter(end_value)
    conditions = []

    if parsed_start:
        conditions.append(field >= datetime.combine(parsed_start, time.min))
    if parsed_end:
        conditions.append(field < datetime.combine(parsed_end + timedelta(days=1), time.min))
    return conditions


def _consulta_pacientes_filtrada(filtros: dict[str, str] | None = None):
    from models.sfa import SfaPaciente, SfaRespostaT0, SfaRespostaT7, SfaRespostaT30, SfaSinanLog
    from services.sfa_service import SFA_TEST_MARKER, SFA_TEST_NAME_PREFIX, formatar_data, parse_data
    from extensions import db
    from sqlalchemy import exists, func
    from sqlalchemy.orm import joinedload

    filtros = filtros or _coletar_filtros_pacientes()
    visao = filtros.get("visao", "reais").strip().lower() or "reais"
    grupo = filtros.get("grupo", "")
    status = filtros.get("status", "")
    busca = filtros.get("q", "").strip()
    mes_inicio_sintomas = filtros.get("mes_inicio_sintomas", "").strip()
    data_inicio_sintomas = filtros.get("data_inicio_sintomas", "").strip()
    data_inicio_sintomas_de = filtros.get("data_inicio_sintomas_de", "").strip()
    data_inicio_sintomas_ate = filtros.get("data_inicio_sintomas_ate", "").strip()
    data_notificacao_de = filtros.get("data_notificacao_de", "").strip()
    data_notificacao_ate = filtros.get("data_notificacao_ate", "").strip()
    respondido_t0_de = filtros.get("respondido_t0_de", "").strip()
    respondido_t0_ate = filtros.get("respondido_t0_ate", "").strip()
    respondido_t7_de = filtros.get("respondido_t7_de", "").strip()
    respondido_t7_ate = filtros.get("respondido_t7_ate", "").strip()
    respondido_t30_de = filtros.get("respondido_t30_de", "").strip()
    respondido_t30_ate = filtros.get("respondido_t30_ate", "").strip()
    proxima_acao_ate = filtros.get("proxima_acao_ate", "").strip()
    situacao_data = filtros.get("situacao_data", "").strip()
    dados_sinan = filtros.get("dados_sinan", "").strip().lower()

    q = SfaPaciente.query.options(joinedload(SfaPaciente.resposta_t0))

    teste_expr = (
        SfaPaciente.observacao_operacional.ilike(f"%{SFA_TEST_MARKER}%")
        | SfaPaciente.nome.ilike(f"{SFA_TEST_NAME_PREFIX}%")
        | SfaPaciente.ficha_sinan.ilike("TESTE-%")
        | SfaPaciente.token_acesso.ilike("teste-%")
    )
    if visao == "testes":
        q = q.filter(teste_expr)
    elif visao != "todos":
        q = q.filter((SfaPaciente.observacao_operacional.is_(None)) | (~teste_expr))

    if grupo:
        q = q.filter(SfaPaciente.grupo == grupo)
    if status:
        q = q.filter(SfaPaciente.status_geral == status)
    if busca:
        like = f"%{busca}%"
        q = q.filter(
            SfaPaciente.nome.ilike(like)
            | SfaPaciente.id_estudo.ilike(like)
            | SfaPaciente.bairro.ilike(like)
            | SfaPaciente.ficha_sinan.ilike(like)
        )
    filtros_t0 = []
    if mes_inicio_sintomas:
        parsed_month = _parse_month_filter(mes_inicio_sintomas)
        if parsed_month:
            year, month = parsed_month
            q = q.filter(
                exists()
                .where(SfaRespostaT0.id_estudo == SfaPaciente.id_estudo)
                .where(SfaRespostaT0.data_inicio_sintomas.like(f"__/{month:02d}/{year:04d}"))
                | exists()
                .where(SfaSinanLog.id_estudo_vinculado == SfaPaciente.id_estudo)
                .where(SfaSinanLog.data_inicio_sintomas.like(f"__/{month:02d}/{year:04d}"))
            )
    if data_inicio_sintomas:
        parsed_date = parse_data(data_inicio_sintomas)
        if parsed_date:
            filtros_t0.append(SfaRespostaT0.data_inicio_sintomas == formatar_data(parsed_date))
    if data_inicio_sintomas_de or data_inicio_sintomas_ate:
        filtros_t0.extend(_string_date_conditions(SfaRespostaT0.data_inicio_sintomas, data_inicio_sintomas_de, data_inicio_sintomas_ate))
    if respondido_t0_de or respondido_t0_ate:
        filtros_t0.extend(_timestamp_conditions(SfaRespostaT0.timestamp, respondido_t0_de, respondido_t0_ate))
    if filtros_t0:
        q = q.filter(
            exists()
            .where(SfaRespostaT0.id_estudo == SfaPaciente.id_estudo)
            .where(*filtros_t0)
        )

    if data_notificacao_de or data_notificacao_ate:
        filtros_sinan = _string_date_conditions(SfaSinanLog.data_notificacao, data_notificacao_de, data_notificacao_ate)
        if filtros_sinan:
            q = q.filter(
                exists()
                .where(SfaSinanLog.id_estudo_vinculado == SfaPaciente.id_estudo)
                .where(*filtros_sinan)
            )

    if dados_sinan == "transcrito":
        q = q.filter(
            exists()
            .where(SfaSinanLog.id_estudo_vinculado == SfaPaciente.id_estudo)
            .where(SfaSinanLog.revisao_status == "TRANSCRITO")
        )
    elif dados_sinan == "revisar":
        q = q.filter(
            exists()
            .where(SfaSinanLog.id_estudo_vinculado == SfaPaciente.id_estudo)
            .where(SfaSinanLog.revisao_status == "REVISAR")
        )
    elif dados_sinan == "estruturado":
        q = q.filter(
            exists()
            .where(SfaSinanLog.id_estudo_vinculado == SfaPaciente.id_estudo)
            .where(SfaSinanLog.revisao_status.in_(["TRANSCRITO", "REVISAR"]))
        )
    elif dados_sinan == "ausente":
        q = q.filter(
            ~exists()
            .where(SfaSinanLog.id_estudo_vinculado == SfaPaciente.id_estudo)
            .where(SfaSinanLog.revisao_status.in_(["TRANSCRITO", "REVISAR"]))
        )

    if respondido_t7_de or respondido_t7_ate:
        filtros_t7 = _timestamp_conditions(SfaRespostaT7.timestamp, respondido_t7_de, respondido_t7_ate)
        if filtros_t7:
            q = q.filter(
                exists()
                .where(SfaRespostaT7.id_estudo == SfaPaciente.id_estudo)
                .where(*filtros_t7)
            )

    if respondido_t30_de or respondido_t30_ate:
        filtros_t30 = _timestamp_conditions(SfaRespostaT30.timestamp, respondido_t30_de, respondido_t30_ate)
        if filtros_t30:
            q = q.filter(
                exists()
                .where(SfaRespostaT30.id_estudo == SfaPaciente.id_estudo)
                .where(*filtros_t30)
            )
    if proxima_acao_ate:
        q = _apply_string_date_range(q, SfaPaciente.data_proxima_acao, "", proxima_acao_ate)
        q = q.filter((SfaPaciente.proxima_acao.isnot(None)) & (SfaPaciente.proxima_acao != "") & (SfaPaciente.proxima_acao != "Sem acao"))
    if situacao_data:
        hoje = date.today()
        if situacao_data == "atrasados":
            q = _apply_string_date_range(q, SfaPaciente.data_proxima_acao, "", hoje.isoformat())
            q = q.filter((SfaPaciente.proxima_acao.isnot(None)) & (SfaPaciente.proxima_acao != "") & (SfaPaciente.proxima_acao != "Sem acao"))
        elif situacao_data == "vence_7_dias":
            q = _apply_string_date_range(
                q,
                SfaPaciente.data_proxima_acao,
                hoje.isoformat(),
                (hoje + timedelta(days=7)).isoformat(),
            )
            q = q.filter((SfaPaciente.proxima_acao.isnot(None)) & (SfaPaciente.proxima_acao != "") & (SfaPaciente.proxima_acao != "Sem acao"))

    data_notificacao_order_sq = (
        db.session.query(
            SfaSinanLog.id_estudo_vinculado.label("id_estudo"),
            func.max(_date_field_to_iso_expr(SfaSinanLog.data_notificacao)).label("data_notificacao_iso"),
        )
        .group_by(SfaSinanLog.id_estudo_vinculado)
        .subquery()
    )
    q = q.outerjoin(
        data_notificacao_order_sq,
        data_notificacao_order_sq.c.id_estudo == SfaPaciente.id_estudo,
    )

    return q.order_by(
        data_notificacao_order_sq.c.data_notificacao_iso.desc().nullslast(),
        SfaPaciente.timestamp_cadastro.desc(),
    )


def _anexar_datas_notificacao_sinan(pacientes) -> None:
    from services.sfa_service import anexar_dados_sinan_pacientes

    anexar_dados_sinan_pacientes(pacientes)


def _resposta_recente(respostas):
    itens = list(respostas or [])
    if not itens:
        return None
    return sorted(itens, key=lambda item: getattr(item, "timestamp", None) or datetime.min)[-1]


def _dashboard_distribution(title: str, data: dict[str, int]) -> dict[str, object]:
    total = sum(data.values())
    items = []
    for label, count in sorted(data.items(), key=lambda item: (-item[1], item[0])):
        pct = round((count / total) * 100, 1) if total else 0
        items.append({"label": label, "count": count, "pct": pct})
    return {"title": title, "total": total, "items": items}


def _dashboard_grouped_distribution(
    title: str,
    data: dict[str, dict[str, int]],
    denominators: dict[str, int] | None = None,
    limit: int | None = None,
    ordered_labels: list[str] | None = None,
) -> dict[str, object]:
    denominators = denominators or {}
    total_denominator = denominators.get("total") or sum(data.get("total", {}).values())
    a_denominator = denominators.get("A") or sum(data.get("A", {}).values())
    b_denominator = denominators.get("B") or sum(data.get("B", {}).values())
    ordered_labels = ordered_labels or []
    ordered_index = {label: index for index, label in enumerate(ordered_labels)}
    labels = set(ordered_labels) | set(data.get("total", {})) | set(data.get("A", {})) | set(data.get("B", {}))
    items = []

    for label in labels:
        total_count = data.get("total", {}).get(label, 0)
        a_count = data.get("A", {}).get(label, 0)
        b_count = data.get("B", {}).get(label, 0)
        a_pct = _safe_ratio(a_count, a_denominator)
        b_pct = _safe_ratio(b_count, b_denominator)
        gap = round(abs(a_pct - b_pct), 1)
        if a_pct > b_pct:
            leader = "A"
        elif b_pct > a_pct:
            leader = "B"
        else:
            leader = "Empate"
        items.append(
            {
                "label": label,
                "count": total_count,
                "pct": _safe_ratio(total_count, total_denominator),
                "a_count": a_count,
                "a_pct": a_pct,
                "b_count": b_count,
                "b_pct": b_pct,
                "leader": leader,
                "gap": gap,
            }
        )

    items.sort(
        key=lambda item: (
            0 if item["label"] in ordered_index else 1,
            ordered_index.get(item["label"], 0),
            -item["count"],
            -item["gap"],
            item["label"],
        )
    )
    if limit:
        items = items[:limit]
    return {
        "title": title,
        "total": total_denominator,
        "a_total": a_denominator,
        "b_total": b_denominator,
        "items": items,
    }


def _faixa_etaria_sfa(data_nascimento: str, referencia: date) -> str:
    from services.sfa_service import calcular_idade, parse_data

    nascimento = parse_data(data_nascimento)
    idade = calcular_idade(nascimento, referencia) if nascimento else None
    if idade is None:
        return "Nao informado"
    if idade < 18:
        return "<18"
    if idade < 30:
        return "18-29"
    if idade < 45:
        return "30-44"
    if idade < 60:
        return "45-59"
    return "60+"


def _safe_ratio(numerator: int, denominator: int) -> float:
    if not denominator:
        return 0.0
    return round((numerator / denominator) * 100, 1)


def _recuperacao_alta_sfa(estado) -> bool:
    estado_texto = str(estado or "")
    return estado_texto.startswith(
        (
            "Totalmente recuperado",
            "Quase recuperado",
            "100% recuperado",
            "90-99% recuperado",
        )
    )


def _retorno_atividades_rapido_sfa(retorno) -> bool:
    retorno_texto = str(retorno or "")
    return retorno_texto.startswith(
        (
            "No mesmo dia",
            "Em 2 a 3 dias",
            "Em 4 a 7 dias",
        )
    )


def _retorno_atividades_lento_sfa(retorno) -> bool:
    retorno_texto = str(retorno or "")
    return retorno_texto.startswith(
        (
            "Em 15 a 30 dias",
            "Depois de 30 dias",
            "Voltei parcialmente",
            "Ainda nao voltei",
        )
    )


def _retorno_atividades_temporal_sfa(retorno) -> str:
    retorno_texto = str(retorno or "")
    opcoes_temporais = {
        "No mesmo dia ou em 1 dia",
        "Em 2 a 3 dias",
        "Em 4 a 7 dias",
        "Em 8 a 14 dias",
        "Em 15 a 30 dias",
        "Depois de 30 dias",
        "Voltei parcialmente, mas ainda nao totalmente",
        "Ainda nao voltei",
    }
    return retorno_texto if retorno_texto in opcoes_temporais else ""


def _montar_dashboard_testes_sfa(pacientes) -> dict[str, object]:
    from services.sfa_service import (
        normalizar_itens_exposicao_t0,
        normalizar_nome_chave,
        normalizar_payload_t0_exposicoes,
        opcoes_exposicao_t0,
        parse_data,
    )

    pacientes = list(pacientes or [])
    total = len(pacientes)
    if not total:
        return {
            "cards": [],
            "distributions": [],
            "cost_breakdown": [],
            "timeline_cards": [],
            "research_cards": [],
            "group_comparison": [],
            "symptom_prevalence": [],
            "demographic_distributions": [],
            "research_alerts": [],
            "symptom_group_matrix": [],
            "recovery_segments": [],
            "return_cost_segments": [],
            "hypothesis_cards": [],
            "cluster_summary": [],
            "top_differentiators": [],
        }

    def _avg(values):
        nums = [float(value) for value in values if value is not None]
        return round(sum(nums) / len(nums), 1) if nums else 0.0

    def _days_between(start_value, end_value):
        start = parse_data(start_value)
        end = parse_data(end_value)
        if not start or not end:
            return None
        return max((end - start).days, 0)

    def _new_grouped_counts():
        return {"total": {}, "A": {}, "B": {}}

    def _increment_grouped(store, label, grupo):
        label = label or "Nao informado"
        store["total"][label] = store["total"].get(label, 0) + 1
        if grupo in ("A", "B"):
            store[grupo][label] = store[grupo].get(label, 0) + 1

    def _payload_list(value):
        if value in (None, "", []):
            return []
        if isinstance(value, list):
            return [str(item or "").strip() for item in value if str(item or "").strip()]
        text = str(value or "").strip()
        if not text:
            return []
        if " | " in text:
            return [item.strip() for item in text.split("|") if item.strip()]
        if ";" in text:
            return [item.strip() for item in text.split(";") if item.strip()]
        if "\n" in text:
            return [item.strip() for item in text.splitlines() if item.strip()]
        return [text]

    def _sem_risco_exposicao(label):
        normalized = normalizar_nome_chave(label)
        return (
            not normalized
            or normalized.startswith("nenhum")
            or normalized.startswith("nenhuma")
            or normalized == "nao informado"
        )

    def _filtrar_exposicoes(values):
        filtered = []
        seen = set()
        for value in values:
            label = str(value or "").strip()
            key = normalizar_nome_chave(label)
            if _sem_risco_exposicao(label) or key in seen:
                continue
            filtered.append(label)
            seen.add(key)
        return filtered

    def _resposta_sim(value):
        return normalizar_nome_chave(value).startswith("sim")

    def _top_label(store):
        values = store.get("total", {})
        return max(values, key=values.get) if values else "N/D"

    grupo_a = sum(1 for paciente in pacientes if getattr(paciente, "grupo", "") == "A")
    grupo_b = sum(1 for paciente in pacientes if getattr(paciente, "grupo", "") == "B")
    t0s = [getattr(paciente, "resposta_t0", None) for paciente in pacientes if getattr(paciente, "resposta_t0", None)]
    t7s = [_resposta_recente(getattr(paciente, "respostas_t7", [])) for paciente in pacientes]
    t7s = [resposta for resposta in t7s if resposta]
    t30s = [_resposta_recente(getattr(paciente, "respostas_t30", [])) for paciente in pacientes]
    t30s = [resposta for resposta in t30s if resposta]

    total_custos_t30 = [
        float(
            (getattr(resposta, "custo_remedios", 0) or 0)
            + (getattr(resposta, "custo_consultas", 0) or 0)
            + (getattr(resposta, "custo_transporte", 0) or 0)
            + (getattr(resposta, "custo_outros", 0) or 0)
        )
        for resposta in t30s
    ]
    recuperacao_alta = 0
    for resposta in t30s:
        payload = json.loads(getattr(resposta, "dados_json", "{}") or "{}")
        estado = str(payload.get("estado_saude_final") or "")
        if _recuperacao_alta_sfa(estado):
            recuperacao_alta += 1

    cards = [
        {"label": "Pacientes avaliados", "value": total, "tone": "var(--sfa-teal)"},
        {"label": "Grupo A", "value": f"{grupo_a} ({round((grupo_a / total) * 100) if total else 0}%)", "tone": "#dc3545"},
        {"label": "Grupo B", "value": f"{grupo_b} ({round((grupo_b / total) * 100) if total else 0}%)", "tone": "#6c757d"},
        {"label": "Dias incapacitantes T0", "value": _avg([getattr(resposta, "dias_incap", None) for resposta in t0s]), "tone": "#fd7e14"},
        {"label": "Dias incapacitantes T30", "value": _avg([getattr(resposta, "dias_incap_novos", None) for resposta in t30s]), "tone": "#198754"},
        {"label": "Custo médio final", "value": f"R$ {_avg(total_custos_t30):.1f}", "tone": "#0d6efd"},
        {"label": "Recuperação alta no T30", "value": f"{recuperacao_alta}/{len(t30s) or total}", "tone": "#20c997"},
    ]

    melhorias = {}
    retornos = {}
    estados_finais = {}
    residencias = {}
    bairros = {}
    sexo_dist = {}
    ocupacao_dist = {}
    faixa_etaria_dist = {}
    sintomas_dist = {}
    symptom_group_matrix = {}
    animais_grouped = _new_grouped_counts()
    ambientais_grouped = _new_grouped_counts()
    alimentares_grouped = _new_grouped_counts()
    dominios_exposicao_grouped = _new_grouped_counts()
    melhorias_grouped = _new_grouped_counts()
    estados_finais_grouped = _new_grouped_counts()
    retornos_grouped = _new_grouped_counts()
    residencias_grouped = _new_grouped_counts()
    bairros_grouped = _new_grouped_counts()
    sexo_grouped = _new_grouped_counts()
    ocupacao_grouped = _new_grouped_counts()
    faixa_etaria_grouped = _new_grouped_counts()
    sintomas_grouped = _new_grouped_counts()
    return_cost_buckets = {
        "No mesmo dia ou em 1 dia": [],
        "Em 2 a 3 dias": [],
        "Em 4 a 7 dias": [],
        "Em 8 a 14 dias": [],
        "Em 15 a 30 dias": [],
        "Depois de 30 dias": [],
        "Voltei parcialmente, mas ainda nao totalmente": [],
        "Ainda nao voltei": [],
    }
    recovery_segments = {
        "Masculino": {"total": 0, "alta": 0},
        "Feminino": {"total": 0, "alta": 0},
        "<18": {"total": 0, "alta": 0},
        "18-29": {"total": 0, "alta": 0},
        "30-44": {"total": 0, "alta": 0},
        "45-59": {"total": 0, "alta": 0},
        "60+": {"total": 0, "alta": 0},
    }
    grupo_metrics = {
        "A": {"pacientes": 0, "custos": [], "dias_t30": [], "recuperacao_alta": 0},
        "B": {"pacientes": 0, "custos": [], "dias_t30": [], "recuperacao_alta": 0},
    }
    for paciente in pacientes:
        grupo = getattr(paciente, "grupo", "") or "Nao informado"
        if grupo in grupo_metrics:
            grupo_metrics[grupo]["pacientes"] += 1
        bairro = paciente.bairro or "Nao informado"
        bairros[bairro] = bairros.get(bairro, 0) + 1
        _increment_grouped(bairros_grouped, bairro, grupo)
        faixa = _faixa_etaria_sfa(getattr(paciente, "data_nascimento", ""), date.today())
        faixa_etaria_dist[faixa] = faixa_etaria_dist.get(faixa, 0) + 1
        _increment_grouped(faixa_etaria_grouped, faixa, grupo)
        if paciente.resposta_t0:
            payload_t0 = json.loads(getattr(paciente.resposta_t0, "dados_json", "{}") or "{}")
            payload_t0 = normalizar_payload_t0_exposicoes(payload_t0)
            residencia = payload_t0.get("tipo_residencia") or getattr(paciente.resposta_t0, "tipo_residencia", "") or "Nao informado"
            residencias[residencia] = residencias.get(residencia, 0) + 1
            _increment_grouped(residencias_grouped, residencia, grupo)
            sexo = payload_t0.get("sexo_biologico") or "Nao informado"
            ocupacao = payload_t0.get("ocupacao_principal") or "Nao informado"
            sexo_dist[sexo] = sexo_dist.get(sexo, 0) + 1
            ocupacao_dist[ocupacao] = ocupacao_dist.get(ocupacao, 0) + 1
            _increment_grouped(sexo_grouped, sexo, grupo)
            _increment_grouped(ocupacao_grouped, ocupacao, grupo)
            for sintoma in payload_t0.get("sintomas_principais") or []:
                sintomas_dist[sintoma] = sintomas_dist.get(sintoma, 0) + 1
                _increment_grouped(sintomas_grouped, sintoma, grupo)
                symptom_group_matrix.setdefault(sintoma, {"A": 0, "B": 0, "total": 0})
                if grupo in ("A", "B"):
                    symptom_group_matrix[sintoma][grupo] += 1
                symptom_group_matrix[sintoma]["total"] += 1
            animais_respostas = normalizar_itens_exposicao_t0("exposicao_animal", payload_t0.get("exposicao_animal"))
            animais = _filtrar_exposicoes(animais_respostas)
            alimentares_respostas = normalizar_itens_exposicao_t0(
                "exposicao_alimentar",
                payload_t0.get("exposicao_alimentar"),
            )
            alimentares = _filtrar_exposicoes(alimentares_respostas)
            ambientais_base = normalizar_itens_exposicao_t0("exposicao_ambiental", payload_t0.get("exposicao_ambiental"))
            if _resposta_sim(payload_t0.get("contato_agua_suja")):
                ambientais_base.append("Agua suja/lama/enchente")
            if _resposta_sim(payload_t0.get("contato_carrapato_mata")):
                ambientais_base.append("Mata/trilha/camping")
            ambientais_base.extend(_payload_list(payload_t0.get("atividades_recentes")))
            if normalizar_nome_chave(residencia) == "casa rural":
                ambientais_base.append("Moradia rural")
            if "agricultura" in normalizar_nome_chave(ocupacao):
                ambientais_base.append("Ocupacao agropecuaria")
            ambientais = _filtrar_exposicoes(
                normalizar_itens_exposicao_t0("exposicao_ambiental", ambientais_base)
            )

            for animal in animais_respostas:
                _increment_grouped(animais_grouped, animal, grupo)
            for ambiental in ambientais:
                _increment_grouped(ambientais_grouped, ambiental, grupo)
            for alimentar in alimentares_respostas:
                _increment_grouped(alimentares_grouped, alimentar, grupo)
            if animais:
                _increment_grouped(dominios_exposicao_grouped, "Animal", grupo)
            if ambientais:
                _increment_grouped(dominios_exposicao_grouped, "Ambiental", grupo)
            if alimentares:
                _increment_grouped(dominios_exposicao_grouped, "Alimentar", grupo)
        resposta_t7 = _resposta_recente(getattr(paciente, "respostas_t7", []))
        if resposta_t7:
            payload_t7 = json.loads(getattr(resposta_t7, "dados_json", "{}") or "{}")
            melhora = payload_t7.get("classificacao_melhora") or "Nao informado"
            melhorias[melhora] = melhorias.get(melhora, 0) + 1
            _increment_grouped(melhorias_grouped, melhora, grupo)
        resposta_t30 = _resposta_recente(getattr(paciente, "respostas_t30", []))
        if resposta_t30:
            payload_t30 = json.loads(getattr(resposta_t30, "dados_json", "{}") or "{}")
            estado = payload_t30.get("estado_saude_final") or "Nao informado"
            retorno = payload_t30.get("retorno_atividades_normais") or "Nao informado"
            retorno_temporal = _retorno_atividades_temporal_sfa(retorno)
            estados_finais[estado] = estados_finais.get(estado, 0) + 1
            _increment_grouped(estados_finais_grouped, estado, grupo)
            if retorno_temporal:
                retornos[retorno_temporal] = retornos.get(retorno_temporal, 0) + 1
                _increment_grouped(retornos_grouped, retorno_temporal, grupo)
            custo_total = float(
                (getattr(resposta_t30, "custo_remedios", 0) or 0)
                + (getattr(resposta_t30, "custo_consultas", 0) or 0)
                + (getattr(resposta_t30, "custo_transporte", 0) or 0)
                + (getattr(resposta_t30, "custo_outros", 0) or 0)
            )
            if grupo in grupo_metrics:
                grupo_metrics[grupo]["custos"].append(custo_total)
                grupo_metrics[grupo]["dias_t30"].append(getattr(resposta_t30, "dias_incap_novos", 0) or 0)
                if _recuperacao_alta_sfa(estado):
                    grupo_metrics[grupo]["recuperacao_alta"] += 1
            if retorno_temporal in return_cost_buckets:
                return_cost_buckets[retorno_temporal].append(custo_total)
            if sexo in recovery_segments:
                recovery_segments[sexo]["total"] += 1
            if faixa in recovery_segments:
                recovery_segments[faixa]["total"] += 1
            alta = _recuperacao_alta_sfa(estado)
            if alta:
                if sexo in recovery_segments:
                    recovery_segments[sexo]["alta"] += 1
                if faixa in recovery_segments:
                    recovery_segments[faixa]["alta"] += 1

    exposure_denominators = {
        "total": total,
        "A": grupo_metrics["A"]["pacientes"],
        "B": grupo_metrics["B"]["pacientes"],
    }
    distributions = [
        _dashboard_grouped_distribution("Evolução percebida no T7", melhorias_grouped),
        _dashboard_grouped_distribution("Estado final no T30", estados_finais_grouped),
        _dashboard_grouped_distribution("Retorno às atividades", retornos_grouped),
        _dashboard_grouped_distribution("Tipo de residência", residencias_grouped),
        _dashboard_grouped_distribution(
            "Contato com animais",
            animais_grouped,
            denominators=exposure_denominators,
            ordered_labels=opcoes_exposicao_t0("exposicao_animal"),
        ),
        _dashboard_grouped_distribution(
            "Riscos ambientais",
            ambientais_grouped,
            denominators=exposure_denominators,
            ordered_labels=opcoes_exposicao_t0("exposicao_ambiental"),
        ),
        _dashboard_grouped_distribution(
            "Riscos alimentares",
            alimentares_grouped,
            denominators=exposure_denominators,
            ordered_labels=opcoes_exposicao_t0("exposicao_alimentar"),
        ),
        _dashboard_grouped_distribution(
            "Dominios de exposicao",
            dominios_exposicao_grouped,
            denominators=exposure_denominators,
        ),
        _dashboard_grouped_distribution("Bairros do lote", bairros_grouped),
    ]

    cost_labels = [
        ("Medicamentos", "custo_remedios"),
        ("Consultas/exames", "custo_consultas"),
        ("Transporte", "custo_transporte"),
        ("Outros", "custo_outros"),
    ]
    cost_breakdown = []
    max_cost = 0.0
    for label, attr in cost_labels:
        avg_value = _avg([getattr(resposta, attr, None) for resposta in t30s])
        max_cost = max(max_cost, avg_value)
        cost_breakdown.append({"label": label, "value": avg_value})
    for item in cost_breakdown:
        item["pct"] = round((item["value"] / max_cost) * 100, 1) if max_cost else 0

    dias_t0 = []
    dias_t7 = []
    dias_t30 = []
    for paciente in pacientes:
        inicio = parse_data(getattr(getattr(paciente, "resposta_t0", None), "data_inicio_sintomas", ""))
        if not inicio:
            continue
        if paciente.data_t0 and parse_data(paciente.data_t0):
            dias_t0.append((parse_data(paciente.data_t0) - inicio).days)
        if paciente.data_t7 and parse_data(paciente.data_t7):
            dias_t7.append((parse_data(paciente.data_t7) - inicio).days)
        if paciente.data_t30 and parse_data(paciente.data_t30):
            dias_t30.append((parse_data(paciente.data_t30) - inicio).days)

    timeline_cards = [
        {"label": "Dias médios até T0", "value": _avg(dias_t0)},
        {"label": "Dias médios até T7", "value": _avg(dias_t7)},
        {"label": "Dias médios até T30", "value": _avg(dias_t30)},
    ]

    research_cards = [
        {"label": "Sexo mais frequente", "value": max(sexo_dist, key=sexo_dist.get) if sexo_dist else "N/D"},
        {"label": "Faixa etária mais frequente", "value": max(faixa_etaria_dist, key=faixa_etaria_dist.get) if faixa_etaria_dist else "N/D"},
        {"label": "Ocupação mais frequente", "value": max(ocupacao_dist, key=ocupacao_dist.get) if ocupacao_dist else "N/D"},
        {"label": "Sintoma mais frequente", "value": max(sintomas_dist, key=sintomas_dist.get) if sintomas_dist else "N/D"},
        {"label": "Contato animal mais frequente", "value": _top_label(animais_grouped)},
        {"label": "Risco ambiental mais frequente", "value": _top_label(ambientais_grouped)},
        {"label": "Risco alimentar mais frequente", "value": _top_label(alimentares_grouped)},
    ]

    group_comparison = [
        {
            "metric": "Pacientes",
            "a": grupo_metrics["A"]["pacientes"],
            "b": grupo_metrics["B"]["pacientes"],
        },
        {
            "metric": "Custo final médio",
            "a": f"R$ {_avg(grupo_metrics['A']['custos']):.1f}",
            "b": f"R$ {_avg(grupo_metrics['B']['custos']):.1f}",
        },
        {
            "metric": "Dias incapacitantes T30",
            "a": _avg(grupo_metrics["A"]["dias_t30"]),
            "b": _avg(grupo_metrics["B"]["dias_t30"]),
        },
        {
            "metric": "Recuperação alta",
            "a": f"{grupo_metrics['A']['recuperacao_alta']}/{grupo_metrics['A']['pacientes'] or 0}",
            "b": f"{grupo_metrics['B']['recuperacao_alta']}/{grupo_metrics['B']['pacientes'] or 0}",
        },
    ]

    symptom_prevalence = _dashboard_grouped_distribution(
        "Sintomas principais no T0",
        sintomas_grouped,
        {"total": total, "A": grupo_metrics["A"]["pacientes"], "B": grupo_metrics["B"]["pacientes"]},
        limit=8,
    )["items"]
    demographic_distributions = [
        _dashboard_grouped_distribution("Sexo biológico", sexo_grouped),
        _dashboard_grouped_distribution("Faixa etária", faixa_etaria_grouped),
        _dashboard_grouped_distribution("Ocupação principal", ocupacao_grouped),
    ]

    symptom_group_rows = []
    for sintoma, values in sorted(symptom_group_matrix.items(), key=lambda item: (-item[1]["total"], item[0])):
        symptom_group_rows.append(
            {
                "symptom": sintoma,
                "a": values["A"],
                "b": values["B"],
                "a_pct": _safe_ratio(values["A"], grupo_metrics["A"]["pacientes"]),
                "b_pct": _safe_ratio(values["B"], grupo_metrics["B"]["pacientes"]),
            }
        )

    recovery_segment_rows = []
    for label, values in recovery_segments.items():
        if not values["total"]:
            continue
        recovery_segment_rows.append(
            {
                "segment": label,
                "alta": values["alta"],
                "total": values["total"],
                "pct": _safe_ratio(values["alta"], values["total"]),
            }
        )
    recovery_segment_rows.sort(key=lambda item: (-item["pct"], item["segment"]))

    return_cost_rows = []
    for label, values in return_cost_buckets.items():
        if not values:
            continue
        return_cost_rows.append(
            {
                "segment": label,
                "avg_cost": _avg(values),
                "count": len(values),
            }
        )
    return_cost_rows.sort(key=lambda item: -item["avg_cost"])

    top_differentiators = []
    for row in symptom_group_rows:
        gap = round(abs(row["a_pct"] - row["b_pct"]), 1)
        top_differentiators.append(
            {
                "label": row["symptom"],
                "group": "A" if row["a_pct"] >= row["b_pct"] else "B",
                "gap": gap,
                "a_pct": row["a_pct"],
                "b_pct": row["b_pct"],
            }
        )
    top_differentiators.sort(key=lambda item: (-item["gap"], item["label"]))

    clusters = {
        "Recuperação rápida e baixo custo": {"count": 0, "days": []},
        "Recuperação clínica com custo alto": {"count": 0, "days": []},
        "Recuperação lenta com limitação funcional": {"count": 0, "days": []},
        "Persistência de impacto": {"count": 0, "days": []},
    }
    for paciente in pacientes:
        resposta_t0 = getattr(paciente, "resposta_t0", None)
        resposta_t7 = _resposta_recente(getattr(paciente, "respostas_t7", []))
        resposta_t30 = _resposta_recente(getattr(paciente, "respostas_t30", []))
        if not resposta_t30:
            continue

        payload_t0 = json.loads(getattr(resposta_t0, "dados_json", "{}") or "{}") if resposta_t0 else {}
        payload_t7 = json.loads(getattr(resposta_t7, "dados_json", "{}") or "{}") if resposta_t7 else {}
        payload_t30 = json.loads(getattr(resposta_t30, "dados_json", "{}") or "{}")
        inicio_sintomas = payload_t0.get("data_inicio_sintomas") or getattr(resposta_t0, "data_inicio_sintomas", "")
        estado = str(payload_t30.get("estado_saude_final") or "")
        retorno = _retorno_atividades_temporal_sfa(payload_t30.get("retorno_atividades_normais"))
        if not retorno:
            continue
        melhora_t7 = str(payload_t7.get("classificacao_melhora") or "").startswith("Melhorando")
        dias_ate_t7 = _days_between(inicio_sintomas, getattr(paciente, "data_t7", ""))
        dias_ate_t30 = _days_between(inicio_sintomas, getattr(paciente, "data_t30", ""))
        dias_ate_melhora = dias_ate_t7 if melhora_t7 and dias_ate_t7 is not None else dias_ate_t30
        custo_total = float(
            (getattr(resposta_t30, "custo_remedios", 0) or 0)
            + (getattr(resposta_t30, "custo_consultas", 0) or 0)
            + (getattr(resposta_t30, "custo_transporte", 0) or 0)
            + (getattr(resposta_t30, "custo_outros", 0) or 0)
        )
        if (
            _recuperacao_alta_sfa(estado)
            and _retorno_atividades_rapido_sfa(retorno)
            and custo_total <= 30
            and (dias_ate_melhora is None or dias_ate_melhora <= 14)
        ):
            cluster_label = "Recuperação rápida e baixo custo"
        elif _recuperacao_alta_sfa(estado):
            cluster_label = "Recuperação clínica com custo alto"
        elif _retorno_atividades_lento_sfa(retorno) or (dias_ate_melhora is not None and dias_ate_melhora > 21):
            cluster_label = "Recuperação lenta com limitação funcional"
        else:
            cluster_label = "Persistência de impacto"

        clusters[cluster_label]["count"] += 1
        if dias_ate_melhora is not None:
            clusters[cluster_label]["days"].append(dias_ate_melhora)

    cluster_summary = [
        {
            "label": label,
            "count": values["count"],
            "pct": _safe_ratio(values["count"], len(t30s)),
            "avg_days": _avg(values["days"]),
            "time_label": "dias desde início dos sintomas até melhora/fechamento",
        }
        for label, values in clusters.items()
        if values["count"]
    ]
    cluster_summary.sort(key=lambda item: (-item["count"], item["label"]))

    research_alerts = []
    if grupo_metrics["A"]["custos"] and grupo_metrics["B"]["custos"]:
        avg_a = _avg(grupo_metrics["A"]["custos"])
        avg_b = _avg(grupo_metrics["B"]["custos"])
        if avg_a > avg_b:
            research_alerts.append(f"Grupo A com custo final médio maior: R$ {avg_a:.1f} vs R$ {avg_b:.1f}.")
        elif avg_b > avg_a:
            research_alerts.append(f"Grupo B com custo final médio maior: R$ {avg_b:.1f} vs R$ {avg_a:.1f}.")
    if recovery_segment_rows:
        top_segment = recovery_segment_rows[0]
        research_alerts.append(
            f"Melhor recuperação alta no segmento {top_segment['segment']}: {top_segment['pct']}%."
        )
    if symptom_group_rows:
        top_symptom = symptom_group_rows[0]
        if top_symptom["a_pct"] != top_symptom["b_pct"]:
            grupo_lider = "A" if top_symptom["a_pct"] > top_symptom["b_pct"] else "B"
            lider_pct = top_symptom["a_pct"] if grupo_lider == "A" else top_symptom["b_pct"]
            research_alerts.append(
                f"Sintoma '{top_symptom['symptom']}' mais concentrado no grupo {grupo_lider}: {lider_pct}%."
            )
    if return_cost_rows:
        top_return = return_cost_rows[0]
        research_alerts.append(
            f"Maior custo médio aparece em '{top_return['segment']}': R$ {top_return['avg_cost']:.1f}."
        )

    lowest_recovery = recovery_segment_rows[-1] if recovery_segment_rows else None
    strongest_diff = top_differentiators[0] if top_differentiators else None
    highest_cost_return = return_cost_rows[0] if return_cost_rows else None
    hypothesis_cards = []
    if strongest_diff:
        hypothesis_cards.append(
            {
                "title": "Sintoma discriminante",
                "body": f"{strongest_diff['label']} diferencia mais os grupos, favorecendo o grupo {strongest_diff['group']} ({strongest_diff['gap']} p.p.).",
            }
        )
    if highest_cost_return:
        hypothesis_cards.append(
            {
                "title": "Custo e funcionalidade",
                "body": f"O maior custo médio aparece em '{highest_cost_return['segment']}'.",
            }
        )
    if lowest_recovery:
        hypothesis_cards.append(
            {
                "title": "Recuperação mais lenta",
                "body": f"O segmento {lowest_recovery['segment']} teve a menor taxa de recuperação alta ({lowest_recovery['pct']}%).",
            }
        )
    if cluster_summary:
        hypothesis_cards.append(
            {
                "title": "Cluster predominante",
                "body": f"O cluster mais frequente foi '{cluster_summary[0]['label']}' com {cluster_summary[0]['count']} caso(s).",
            }
        )

    return {
        "cards": cards,
        "distributions": distributions,
        "cost_breakdown": cost_breakdown,
        "timeline_cards": timeline_cards,
        "research_cards": research_cards,
        "group_comparison": group_comparison,
        "symptom_prevalence": symptom_prevalence,
        "demographic_distributions": demographic_distributions,
        "research_alerts": research_alerts,
        "symptom_group_matrix": symptom_group_rows[:8],
        "recovery_segments": recovery_segment_rows[:8],
        "return_cost_segments": return_cost_rows[:6],
        "hypothesis_cards": hypothesis_cards,
        "cluster_summary": cluster_summary[:6],
        "top_differentiators": top_differentiators[:6],
    }


def _formularios_impressao_sfa() -> list[dict[str, object]]:
    from services.sfa_service import (
        carregar_t0_form_schema,
        carregar_t7_form_schema,
        carregar_t30_form_schema,
        iterar_campos_form,
    )

    formularios = [
        ("T0", carregar_t0_form_schema()),
        ("T7", carregar_t7_form_schema()),
        ("T30", carregar_t30_form_schema()),
    ]
    itens = []
    for stage, schema in formularios:
        itens.append(
            {
                "stage": stage,
                "schema": schema,
                "field_count": sum(1 for _ in iterar_campos_form(schema)),
                "section_count": len(schema.get("sections", [])),
            }
        )
    return itens


REVIEW_KIND_LABELS = {
    "t0": "Formulario T0",
    "t7": "Formulario T7",
    "t30": "Formulario T30",
    "graficos": "Resultados possiveis — 100 respostas sinteticas",
}


def _review_schema_loader(kind: str):
    from services.sfa_service import carregar_t0_form_schema, carregar_t7_form_schema, carregar_t30_form_schema

    loaders = {
        "t0": carregar_t0_form_schema,
        "t7": carregar_t7_form_schema,
        "t30": carregar_t30_form_schema,
    }
    return loaders.get(kind)


def _review_kind_or_404(kind: str) -> str:
    normalized = str(kind or "").strip().lower()
    if normalized not in REVIEW_KIND_LABELS:
        abort(404)
    return normalized


def _client_ip() -> str:
    forwarded_for = str(request.headers.get("X-Forwarded-For") or "").strip()
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return str(request.remote_addr or "").strip()


def _field_answer_mode(field: dict) -> str:
    field_type = str(field.get("type") or "text").strip()
    if field_type == "checkboxes":
        return "Pode marcar mais de uma opcao."
    if field_type in {"radio", "select"}:
        return "Marcar ou escolher somente uma opcao."
    if field_type == "textarea":
        return "Resposta aberta longa."
    if field_type == "date":
        return "Informar uma data."
    if field_type == "number":
        return "Informar um numero."
    return "Resposta aberta curta."


def _collect_reviewer_identity() -> dict[str, str]:
    return {
        "name": str(request.form.get("reviewer_name") or "").strip(),
        "email": str(request.form.get("reviewer_email") or "").strip(),
        "profile": str(request.form.get("reviewer_profile") or "").strip(),
        "overall_comment": str(request.form.get("overall_comment") or "").strip(),
    }


def _save_instrument_review(kind: str, payload: dict):
    from extensions import db
    from models.sfa import SfaInstrumentReview

    identity = payload.get("reviewer") or {}
    review = SfaInstrumentReview(
        kind=kind,
        reviewer_name=identity.get("name"),
        reviewer_email=identity.get("email"),
        reviewer_profile=identity.get("profile"),
        payload_json=json.dumps(payload, ensure_ascii=False),
        ip_address=_client_ip(),
        user_agent=str(request.headers.get("User-Agent") or "").strip(),
    )
    db.session.add(review)
    db.session.commit()
    return review


def _collect_question_review_payload(kind: str, schema: dict) -> dict:
    from services.sfa_service import iterar_campos_form

    questions = []
    for field in iterar_campos_form(schema):
        key = str(field.get("key") or "").strip()
        if not key:
            continue
        sample_value = request.form.getlist(f"answer__{key}") if field.get("type") == "checkboxes" else str(request.form.get(f"answer__{key}") or "").strip()
        questions.append(
            {
                "key": key,
                "label": str(field.get("label") or "").strip(),
                "required": bool(field.get("required")),
                "type": str(field.get("type") or "text").strip(),
                "answer_mode": _field_answer_mode(field),
                "sample_answer": sample_value,
                "necessity": str(request.form.get(f"necessity__{key}") or "").strip(),
                "redundancy": str(request.form.get(f"redundancy__{key}") or "").strip(),
                "clarity": str(request.form.get(f"clarity__{key}") or "").strip(),
                "comment": str(request.form.get(f"comment__{key}") or "").strip(),
            }
        )
    return {
        "kind": kind,
        "label": REVIEW_KIND_LABELS[kind],
        "reviewer": _collect_reviewer_identity(),
        "questions": questions,
    }


def _review_form_field_index() -> dict[str, dict[str, object]]:
    from services.sfa_service import (
        carregar_t0_form_schema,
        carregar_t7_form_schema,
        carregar_t30_form_schema,
        iterar_campos_form,
    )

    index = {}
    for stage, schema in [
        ("T0", carregar_t0_form_schema()),
        ("T7", carregar_t7_form_schema()),
        ("T30", carregar_t30_form_schema()),
    ]:
        for field in iterar_campos_form(schema):
            key = str(field.get("key") or "").strip()
            if not key:
                continue
            index[f"{stage.lower()}:{key}"] = {
                "stage": stage,
                "label": str(field.get("label") or key).strip(),
                "required": "Obrigatoria" if field.get("required") else "Opcional",
                "mode": _field_answer_mode(field),
                "help_text": str(field.get("help_text") or "").strip(),
                "options": [
                    str(option or "").strip()
                    for option in field.get("options", [])
                    if str(option or "").strip()
                ],
            }
    cadastro_fields = {
        "grupo": "Classificacao operacional: Grupo A, Grupo B ou pendente",
        "bairro": "Bairro do cadastro/SINAN",
        "data_nascimento": "Data de nascimento",
        "data_t0": "Data em que T0 foi registrado",
        "data_t7": "Data em que T7 foi registrado",
        "data_t30": "Data em que T30 foi registrado",
        "status_t0": "Status operacional do T0",
        "status_t7": "Status operacional do T7",
        "status_t30": "Status operacional do T30",
    }
    for key, label in cadastro_fields.items():
        index[f"cadastro:{key}"] = {
            "stage": "Cadastro/SINAN",
            "label": label,
            "required": "Dado operacional",
            "mode": "Dado ja existente no cadastro ou no acompanhamento.",
            "help_text": "",
            "options": [],
        }
    return index


def _review_question_refs(*refs: tuple[str, str, str]) -> list[dict[str, object]]:
    index = _review_form_field_index()
    questions = []
    seen = set()
    for stage, key, use in refs:
        lookup_key = f"{stage.lower()}:{key}"
        if lookup_key in seen:
            continue
        seen.add(lookup_key)
        field = index.get(
            lookup_key,
            {
                "stage": stage.upper(),
                "label": key,
                "required": "",
                "mode": "",
                "help_text": "",
                "options": [],
            },
        )
        questions.append(
            {
                **field,
                "key": key,
                "review_id": f"{stage.lower()}__{key}",
                "use": use,
            }
        )
    return questions


def _chart_review_sections(dashboard_testes: dict) -> list[dict[str, object]]:
    return [
        {
            "key": "vinculos_coletivos",
            "title": "Vinculos coletivos e novas pistas",
            "description": "Mostra quantas pessoas acrescentaram informacao que nao esta no SINAN e quantos sinais podem ser verificados.",
            "review_prompt": "Este bloco permite reconhecer rapidamente uma exposicao coletiva potencialmente acionavel?",
            "items": [
                "Outros doentes na mesma epoca",
                "Novos casos no T7/T30",
                "Nova pista ou informacao sobre a fonte",
            ],
            "questions": _review_question_refs(
                ("t0", "outras_pessoas_com_sintomas", "abre a investigacao de coadoecimento"),
                ("t0", "vinculo_compartilhado", "descreve o que o grupo compartilhou"),
                ("t0", "atividade_comum", "atividade, evento ou refeicao em comum"),
                ("t0", "inicio_outros_relativo", "sequencia temporal entre os casos"),
                ("t7", "novos_casos_semelhantes", "atualiza novos casos"),
                ("t7", "novos_casos_relacao", "relacao com os novos casos"),
                ("t7", "nova_pista_exposicao", "registra pista surgida depois do T0"),
                ("t7", "nova_pista_tipo", "tipo da nova pista"),
                ("t30", "novos_casos_semelhantes", "verifica novos casos no fechamento"),
            ),
        },
        {
            "key": "acionabilidade",
            "title": "Permanencia da fonte e possibilidade de acao",
            "description": "Prioriza sinais nos quais a fonte ainda existe ou outras pessoas continuam expostas.",
            "review_prompt": "As respostas distinguem bem uma pista interessante de uma situacao que merece verificacao da Vigilancia?",
            "items": ["Fonte ainda ativa", "Pessoas ainda expostas", "Orientacao ou acao percebida"],
            "questions": _review_question_refs(
                ("t0", "fonte_ainda_ativa", "prioriza a verificacao inicial"),
                ("t0", "outras_pessoas_ainda_expostas", "indica risco atual para terceiros"),
                ("t7", "fonte_ainda_ativa", "reavalia a permanencia da fonte"),
                ("t7", "outras_pessoas_ainda_expostas", "reavalia pessoas em risco"),
                ("t30", "fonte_ainda_ativa", "encerra ou mantem o alerta"),
                ("t30", "outras_pessoas_ainda_expostas", "verifica exposicao residual"),
                ("t30", "orientacao_ou_acao_percebida", "confere a percepcao do participante, sem contar como decisao administrativa"),
                ("t30", "novos_casos_apos_acao", "descreve casos posteriores sem inferir causalidade"),
            ),
        },
        {
            "key": "one_health",
            "title": "Exposicoes One Health",
            "description": "Organiza ambiente, animais, alimentos, agua e produtos sem repetir dados clinicos do SINAN.",
            "review_prompt": "Os tres portais capturam o minimo necessario para reconhecer fonte, lugar e periodo?",
            "items": ["Ambiental", "Animal", "Alimentar, hidrica ou produto"],
            "questions": _review_question_refs(
                ("t0", "exposicao_ambiental", "porta ambiental"),
                ("t0", "contato_animal", "porta animal"),
                ("t0", "exposicao_animal", "espécies com contato"),
                ("t0", "exposicao_animal_detalhe", "especie, evento, local e periodo"),
                ("t0", "exposicao_animal_doentes", "animal doente ou morto"),
                ("t0", "exposicao_alimentar", "porta alimentar, hidrica ou produto"),
                ("t0", "exposicao_alimentar_item", "identifica o item"),
            ),
        },
        {
            "key": "diagnostico_comunicado",
            "title": "Informacao diagnostica comunicada",
            "description": "Compara o que a pessoa entendeu com os resultados e sistemas disponiveis, sem produzir diagnostico por IA.",
            "review_prompt": "Este bloco identifica divergencia, pendencia e falha de comunicacao de forma clara?",
            "items": ["Informado", "Pendente", "Nao compreendido", "Suspeita ou confirmacao"],
            "questions": _review_question_refs(
                ("t0", "diagnostico_medico", "linha de base do que foi comunicado"),
                ("t0", "diagnostico_medico_qual", "diagnostico ou suspeita entendida"),
                ("t0", "diagnostico_medico_status", "suspeita ou confirmacao"),
                ("t7", "diagnostico_medico", "mudanca desde o T0"),
                ("t7", "diagnostico_medico_qual", "nova informacao entendida"),
                ("t30", "diagnostico_medico", "mudanca final"),
                ("t30", "diagnostico_medico_qual", "informacao final entendida"),
            ),
        },
        {
            "key": "carga_complementar",
            "title": "Impacto funcional",
            "description": "Desde sfa-2026-11-16 o foco e so a saude: dias sem atividade e internacao, sem gastos, renda ou cuidador.",
            "review_prompt": "Essas medidas acrescentam valor sem desviar o foco da prevencao coletiva?",
            "items": ["Dias sem atividade", "Internacao"],
            "questions": _review_question_refs(
                ("t7", "dias_incap_novos", "dias sem atividade desde o D0"),
                ("t30", "dias_incap_novos", "dias sem atividade desde o T7"),
                ("t30", "internacao_desde_ultima", "internacao no fechamento"),
            ),
        },
        {
            "key": "seguimento",
            "title": "Seguimento e seguranca",
            "description": "Acompanha mudancas essenciais e sinais que orientam nova avaliacao, sem repetir a ficha clinica.",
            "review_prompt": "O seguimento esta curto e seguro para o participante?",
            "items": ["Evolucao T7", "Retorno funcional T30", "Sinais de seguranca"],
            "questions": _review_question_refs(
                ("t0", "sinais_alerta_atuais", "orienta procura de atendimento"),
                ("t7", "classificacao_melhora", "evolucao intermediaria"),
                ("t7", "sinais_alerta_atuais", "seguranca no seguimento"),
                ("t7", "retornou_servico_saude", "captura atendimento fora da rede visivel"),
                ("t7", "internacao_desde_ultima", "internacao ate o T7"),
                ("t30", "situacao_participante", "separa obitos do denominador"),
                ("t30", "sintoma_novo_agravado", "desfecho primario: sintoma novo ou agravado"),
                ("t30", "sintomas_persistentes", "quais sintomas persistem"),
                ("t30", "estado_saude_final", "estado complementar no fechamento"),
                ("t30", "retorno_atividades_normais", "retorno funcional"),
                ("t30", "sinais_alerta_atuais", "seguranca no fechamento"),
            ),
        },
    ]


def _collect_chart_review_payload(sections: list[dict[str, object]]) -> dict:
    reviews = []
    for section in sections:
        key = str(section.get("key") or "").strip()
        question_reviews = []
        for question in section.get("questions", []):
            review_id = str(question.get("review_id") or "").strip()
            if not review_id:
                continue
            question_reviews.append(
                {
                    "key": question.get("key"),
                    "stage": question.get("stage"),
                    "label": question.get("label"),
                    "graph_need": str(request.form.get(f"question_need__{key}__{review_id}") or "").strip(),
                    "graph_reuse": str(request.form.get(f"question_reuse__{key}__{review_id}") or "").strip(),
                    "comment": str(request.form.get(f"question_comment__{key}__{review_id}") or "").strip(),
                }
            )
        reviews.append(
            {
                "key": key,
                "title": section.get("title"),
                "usefulness": str(request.form.get(f"usefulness__{key}") or "").strip(),
                "clarity": str(request.form.get(f"chart_clarity__{key}") or "").strip(),
                "redundancy": str(request.form.get(f"chart_redundancy__{key}") or "").strip(),
                "comment": str(request.form.get(f"chart_comment__{key}") or "").strip(),
                "questions": question_reviews,
            }
        )
    return {
        "kind": "graficos",
        "label": REVIEW_KIND_LABELS["graficos"],
        "reviewer": _collect_reviewer_identity(),
        "charts": reviews,
    }


def _parse_review_payload(review) -> dict:
    try:
        payload = json.loads(review.payload_json or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        payload = {}
    return payload if isinstance(payload, dict) else {}


def _review_created_at_label(value) -> str:
    if not value:
        return ""
    try:
        return value.strftime("%d/%m/%Y %H:%M")
    except AttributeError:
        return str(value)


def _build_review_summary(reviews) -> dict:
    by_kind = {}
    entries = []
    for review in reviews:
        payload = _parse_review_payload(review)
        kind = review.kind
        item = {
            "id": review.id,
            "kind": kind,
            "kind_label": REVIEW_KIND_LABELS.get(kind, kind.upper()),
            "created_at": _review_created_at_label(review.created_at),
            "reviewer_name": review.reviewer_name or "Nao informado",
            "reviewer_email": review.reviewer_email or "",
            "reviewer_profile": review.reviewer_profile or "",
            "overall_comment": (payload.get("reviewer") or {}).get("overall_comment", ""),
            "payload": payload,
        }
        entries.append(item)
        bucket = by_kind.setdefault(
            kind,
            {
                "kind": kind,
                "label": REVIEW_KIND_LABELS.get(kind, kind.upper()),
                "total": 0,
                "low_necessity": [],
                "redundant": [],
                "unclear": [],
                "comments": [],
            },
        )
        bucket["total"] += 1
        for question in payload.get("questions", []):
            label = question.get("label") or question.get("key")
            necessity = str(question.get("necessity") or "")
            redundancy = str(question.get("redundancy") or "")
            clarity = str(question.get("clarity") or "")
            comment = str(question.get("comment") or "").strip()
            if necessity in {"Pouco necessaria", "Nao acrescenta"}:
                bucket["low_necessity"].append(label)
            if redundancy in {"Talvez redundante", "Redundante"}:
                bucket["redundant"].append(label)
            if clarity in {"Confusa", "Precisa melhorar"}:
                bucket["unclear"].append(label)
            if comment:
                bucket["comments"].append(
                    {
                        "label": label,
                        "comment": comment,
                        "reviewer": item["reviewer_name"],
                        "created_at": item["created_at"],
                    }
                )
        for chart in payload.get("charts", []):
            label = chart.get("title") or chart.get("key")
            redundancy = str(chart.get("redundancy") or "")
            clarity = str(chart.get("clarity") or "")
            comment = str(chart.get("comment") or "").strip()
            if redundancy in {"Talvez redundante", "Redundante"}:
                bucket["redundant"].append(label)
            if clarity in {"Confuso", "Precisa melhorar"}:
                bucket["unclear"].append(label)
            if comment:
                bucket["comments"].append(
                    {
                        "label": label,
                        "comment": comment,
                        "reviewer": item["reviewer_name"],
                        "created_at": item["created_at"],
                    }
                )
    return {"total": len(entries), "by_kind": list(by_kind.values()), "entries": entries}

@bp.route("/pacientes")
@require_sfa_internal_access
def pacientes():
    filtros = _coletar_filtros_pacientes()
    page = request.args.get("page", 1, type=int)

    q = _consulta_pacientes_filtrada(filtros)
    dashboard_testes = None
    if filtros.get("visao") == "testes":
        dashboard_testes = _montar_dashboard_testes_sfa(q.all())
    paginacao = q.paginate(page=page, per_page=50, error_out=False)
    _anexar_datas_notificacao_sinan(paginacao.items)

    return render_template("sfa/pacientes.html",
                           pacientes=paginacao.items,
                           paginacao=paginacao,
                           filtros=filtros,
                           dashboard_testes=dashboard_testes)


@bp.route("/pacientes/impressao/testes")
@require_sfa_internal_access
def pacientes_print_testes():
    filtros = _coletar_filtros_pacientes()
    filtros["visao"] = "testes"
    dashboard_testes = _montar_dashboard_testes_sfa(_consulta_pacientes_filtrada(filtros).all())
    return render_template(
        "sfa/print_dashboard_testes.html",
        dashboard_testes=dashboard_testes,
        filtros=filtros,
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@bp.route("/formularios/impressao")
@require_sfa_internal_access
def formularios_print():
    return render_template(
        "sfa/print_form_questions.html",
        formularios=_formularios_impressao_sfa(),
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@bp.route("/formularios/anexos")
@require_sfa_internal_access
def formularios_anexos():
    from services.sfa_anexos import montar_anexos_protocolo

    return render_template("sfa/anexos_protocolo.html", **montar_anexos_protocolo())


@bp.get("/instrumentos/historico")
@require_sfa_internal_access
def historico_instrumentos():
    from services.sfa_service import (
        carregar_schema_historico_instrumento,
        listar_historico_instrumentos,
    )

    versions = listar_historico_instrumentos()
    if not versions:
        return render_template(
            "sfa/instrument_history.html",
            versions=[],
            selected_version=None,
            selected_stage="t0",
            schema=None,
        )

    version_id = str(request.args.get("versao") or versions[0]["id"]).strip()
    selected_version = next(
        (version for version in versions if version["id"] == version_id),
        None,
    )
    if selected_version is None:
        abort(404)

    selected_stage = str(request.args.get("etapa") or "t0").strip().lower()
    if selected_stage not in selected_version["stages"]:
        abort(404)

    try:
        schema = carregar_schema_historico_instrumento(version_id, selected_stage)
    except (FileNotFoundError, json.JSONDecodeError, ValueError):
        current_app.logger.exception(
            "Falha ao carregar instrumento historico %s/%s",
            version_id,
            selected_stage,
        )
        abort(500)

    return render_template(
        "sfa/instrument_history.html",
        versions=versions,
        selected_version=selected_version,
        selected_stage=selected_stage,
        schema=schema,
    )


@bp.route("/revisao/links")
@require_sfa_internal_access
def revisao_links():
    links = []
    for kind, label in REVIEW_KIND_LABELS.items():
        endpoint = "sfa_routes.revisao_graficos" if kind == "graficos" else "sfa_routes.revisao_formulario"
        params = {} if kind == "graficos" else {"kind": kind}
        links.append(
            {
                "kind": kind,
                "label": label,
                "url": url_for(endpoint, _external=True, **params),
                "qr_url": url_for("sfa_routes.revisao_qrcode", kind=kind),
                "summary_url": url_for("sfa_routes.revisao_resumo", kind=kind),
            }
        )
    return render_template(
        "sfa/review_links.html",
        links=links,
        pre_t0_url=url_for("sfa_routes.pre_t0_ficha", _external=True),
        pre_t0_qr_url=url_for("sfa_routes.pre_t0_qrcode"),
    )


@bp.route("/pre-t0", methods=["GET", "POST"])
@require_sfa_internal_access
def pre_t0_ficha():
    """Ficha SINAN compartilhável, preenchida antes do questionário T0."""
    from services.sfa_pre_t0 import (
        carregar_esquema_pre_t0,
        coletar_respostas_pre_t0,
        salvar_ficha_pre_t0,
    )

    schema = carregar_esquema_pre_t0()
    error = ""
    error_field = ""

    def page_response(template_name: str, **context):
        response = current_app.make_response(render_template(template_name, **context))
        response.headers["Cache-Control"] = "no-store, private"
        # O formulário envia para esta mesma rota: o CSRF em HTTPS exige o Referer do próprio site.
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    if request.method == "POST":
        if request.content_length and request.content_length > 131072:
            abort(413)
        # Campo armadilha para descartar envios automatizados sem guardar dados.
        if str(request.form.get("website") or "").strip():
            return page_response("sfa/pre_t0_submitted.html")
        try:
            answers = coletar_respostas_pre_t0(request.form, schema)
            saved = salvar_ficha_pre_t0(answers)
            return page_response(
                "sfa/pre_t0_submitted.html",
                print_url=url_for("sfa_routes.paciente_pre_t0_imprimir", id_estudo=saved["id_estudo"]),
            )
        except ValueError as exc:
            error = str(exc)
            error_field = getattr(exc, "campo", "")
        except RuntimeError as exc:
            error = str(exc)

    return page_response(
        "sfa/pre_t0_form.html",
        schema=schema,
        error=error,
        error_field=error_field,
        submitted=request.form,
        form_action=url_for("sfa_routes.pre_t0_ficha"),
    )


@bp.route("/pre-t0/qrcode.png")
@require_sfa_internal_access
def pre_t0_qrcode():
    import qrcode

    target_url = url_for("sfa_routes.pre_t0_ficha", _external=True)
    image = qrcode.make(target_url)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return send_file(buffer, mimetype="image/png", download_name="sfa_ficha_pre_t0.png")


@bp.route("/revisao/resumo")
@require_sfa_internal_access
def revisao_resumo():
    from models.sfa import SfaInstrumentReview

    kind = str(request.args.get("kind") or "").strip().lower()
    if kind and kind not in REVIEW_KIND_LABELS:
        abort(404)
    query = SfaInstrumentReview.query
    if kind:
        query = query.filter(SfaInstrumentReview.kind == kind)
    reviews = query.order_by(SfaInstrumentReview.created_at.desc(), SfaInstrumentReview.id.desc()).all()
    return render_template(
        "sfa/review_summary.html",
        summary=_build_review_summary(reviews),
        current_kind=kind,
        current_kind_label=REVIEW_KIND_LABELS.get(kind, ""),
        kind_labels=REVIEW_KIND_LABELS,
    )


@bp.route("/revisao/qrcode/<kind>.png")
@require_sfa_internal_access
def revisao_qrcode(kind: str):
    kind = _review_kind_or_404(kind)
    import qrcode

    if kind == "graficos":
        target_url = url_for("sfa_routes.revisao_graficos", _external=True)
    else:
        target_url = url_for("sfa_routes.revisao_formulario", kind=kind, _external=True)
    image = qrcode.make(target_url)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return send_file(buffer, mimetype="image/png", download_name=f"sfa_revisao_{kind}.png")


@bp.route("/revisao/<kind>", methods=["GET", "POST"])
@csrf.exempt
def revisao_formulario(kind: str):
    kind = _review_kind_or_404(kind)
    if kind == "graficos":
        return redirect(url_for("sfa_routes.revisao_graficos"))
    loader = _review_schema_loader(kind)
    if not loader:
        abort(404)
    schema = loader()
    if request.method == "POST":
        payload = _collect_question_review_payload(kind, schema)
        _save_instrument_review(kind, payload)
        return render_template(
            "sfa/review_submitted.html",
            title=REVIEW_KIND_LABELS[kind],
            links_url=url_for("sfa_routes.revisao_formulario", kind=kind),
        )
    return render_template(
        "sfa/review_form.html",
        kind=kind,
        title=REVIEW_KIND_LABELS[kind],
        schema=schema,
        answer_mode=_field_answer_mode,
    )


@bp.route("/revisao/graficos", methods=["GET", "POST"])
@csrf.exempt
def revisao_graficos():
    sections = _chart_review_sections({})
    if request.method == "POST":
        payload = _collect_chart_review_payload(sections)
        _save_instrument_review("graficos", payload)
        return render_template(
            "sfa/review_submitted.html",
            title=REVIEW_KIND_LABELS["graficos"],
            links_url=url_for("sfa_routes.revisao_graficos"),
        )
    return render_template(
        "sfa/review_charts.html",
        title=REVIEW_KIND_LABELS["graficos"],
        sections=sections,
        lab_initial_view="cohort",
    )


@bp.route("/analise-respostas")
@require_sfa_internal_access
def analise_respostas():
    from services.sfa_service import filtrar_pacientes_reais_sfa, montar_analise_respostas

    filtros = _coletar_filtros_pacientes()
    filtros["visao"] = "reais"
    pacientes = filtrar_pacientes_reais_sfa(_consulta_pacientes_filtrada(filtros).all())
    _anexar_datas_notificacao_sinan(pacientes)
    analise = montar_analise_respostas(pacientes)

    return render_template(
        "sfa/analise_respostas.html",
        analise=analise,
        filtros=filtros,
    )


def _csv_download_response(csv_text: str, filename: str):
    response = current_app.response_class(
        "\ufeff" + csv_text,
        mimetype="text/csv; charset=utf-8",
    )
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@bp.route("/export/cadastro.csv")
@require_sfa_internal_access
def export_cadastro_csv():
    from services.sfa_service import gerar_csv_exportacao_cadastro

    filtros = _coletar_filtros_pacientes()
    pacientes = _consulta_pacientes_filtrada(filtros).all()
    csv_text = gerar_csv_exportacao_cadastro(pacientes)
    return _csv_download_response(csv_text, f"sfa_cadastro_{date.today().isoformat()}.csv")


@bp.route("/export/analitico.csv")
@require_sfa_internal_access
def export_analitico_csv():
    from services.sfa_service import gerar_csv_exportacao_analitica

    filtros = _coletar_filtros_pacientes()
    pacientes = _consulta_pacientes_filtrada(filtros).all()
    _anexar_datas_notificacao_sinan(pacientes)
    csv_text = gerar_csv_exportacao_analitica(pacientes)
    return _csv_download_response(csv_text, f"sfa_analitico_{date.today().isoformat()}.csv")


@bp.route("/tcle/assinaturas")
@require_sfa_internal_access
def tcle_signatures():
    from services.sfa_service import listar_assinaturas_tcle

    assinaturas = listar_assinaturas_tcle()
    return render_template(
        "sfa/tcle_signatures.html",
        assinaturas=assinaturas,
        total_assinaturas=len(assinaturas),
    )


@bp.route("/tcle/assinaturas.csv")
@require_sfa_internal_access
def export_tcle_signatures_csv():
    from services.sfa_service import gerar_csv_assinaturas_tcle, listar_assinaturas_tcle

    assinaturas = listar_assinaturas_tcle()
    csv_text = gerar_csv_assinaturas_tcle(assinaturas)
    return _csv_download_response(csv_text, f"sfa_tcle_assinaturas_{date.today().isoformat()}.csv")


# ---------------------------------------------------------------------------
# Detalhe do paciente
# ---------------------------------------------------------------------------

@bp.route("/paciente/<id_estudo>")
@require_sfa_internal_access
def paciente_detail(id_estudo: str):
    from models.sfa import SfaPaciente, SfaAuditoria
    from services.sfa_service import (
        link_whatsapp, normalizar_telefone,
        msg_convite_t0, msg_lembrete_t7, msg_lembrete_t30,
        gerar_url_t0, gerar_url_t7, gerar_url_t30,
        montar_visao_resposta_formulario, obter_resposta_formulario,
    )
    from services.sfa_pre_t0 import obter_ficha_pre_t0
    from services.sfa_workflow import INTERVIEW_VERSIONS

    def _format_currency(value) -> str:
        if value in (None, ""):
            return "Nao informado"
        try:
            return f"R$ {float(str(value).replace(',', '.')):.2f}"
        except (TypeError, ValueError):
            return "Nao informado"

    def _summary_currency(stage, instrument_version, payload, resposta) -> str:
        if stage == "t0":
            candidates = [payload.get("custo_total"), getattr(resposta, "custo_total", "")]
        elif instrument_version in INTERVIEW_VERSIONS:
            if payload.get("custo_outros") not in (None, ""):
                return _format_currency(payload.get("custo_outros"))
            # Desde sfa-2026-11-09b o gasto e so Sim/Nao, sem valor.
            if stage == "t30":
                impactos = payload.get("impacto_periodo") or []
                return "Sim" if "Minha família ou eu tivemos gastos" in impactos else "Nao informado"
            return str(payload.get("houve_novos_gastos") or "Nao informado")
        elif instrument_version in {"collective-v2", "collective-v3-disease-clock"}:
            # No instrumento essencial, custo_outros representa o gasto total
            # incremental. A propriedade do modelo permanece como fallback
            # para respostas persistidas antes desta leitura versionada.
            candidates = [payload.get("custo_outros"), getattr(resposta, "custo_total", "")]
        else:
            # Instrumentos arquivados tinham custos separados; o modelo soma
            # essas categorias na propriedade custo_total.
            candidates = [getattr(resposta, "custo_total", ""), payload.get("custo_outros")]

        for value in candidates:
            formatted = _format_currency(value)
            if formatted != "Nao informado":
                return formatted
        return "Nao informado"

    def _compact_summary(items):
        return [
            {"label": label, "value": value}
            for label, value in items
            if value not in (None, "", "Nao informado")
        ]

    p = SfaPaciente.query.filter_by(id_estudo=id_estudo).first_or_404()
    pre_t0_ficha = obter_ficha_pre_t0(id_estudo)
    _anexar_datas_notificacao_sinan([p])
    auditoria = (SfaAuditoria.query
                 .filter_by(id_estudo=id_estudo)
                 .order_by(SfaAuditoria.timestamp.desc())
                 .limit(20).all())

    tel = normalizar_telefone(p.telefone or "")
    links_whatsapp = {}
    if tel:
        links_whatsapp["T0"] = link_whatsapp(tel, msg_convite_t0(p.nome, p.id_estudo, p.token_acesso or ""))
        links_whatsapp["T7"] = link_whatsapp(tel, msg_lembrete_t7(p.nome, p.id_estudo, p.token_acesso or ""))
        links_whatsapp["T30"] = link_whatsapp(tel, msg_lembrete_t30(p.nome, p.id_estudo, p.token_acesso or ""))

    url_t0 = gerar_url_t0(p.id_estudo, p.token_acesso or "")
    url_t0_debug = gerar_url_t0(p.id_estudo, p.token_acesso or "", debug=True)
    url_t7 = gerar_url_t7(p.id_estudo, p.token_acesso or "")
    url_t7_debug = gerar_url_t7(p.id_estudo, p.token_acesso or "", debug=True)
    url_t30 = gerar_url_t30(p.id_estudo, p.token_acesso or "")
    url_t30_debug = gerar_url_t30(p.id_estudo, p.token_acesso or "", debug=True)

    response_views = []

    for stage, stage_label, icon, badge_class in [
        ("t0", "T0", "fas fa-clipboard-list", "success"),
        ("t7", "T7", "fas fa-clipboard-check", "warning"),
        ("t10", "T10 histórico", "fas fa-history", "secondary"),
        ("t30", "T30", "fas fa-flag-checkered", "primary"),
    ]:
        resposta = obter_resposta_formulario(p, stage)
        if not resposta:
            continue

        view = montar_visao_resposta_formulario(stage, resposta)
        payload = view["payload"]
        instrument_version = str(view.get("instrument_version") or "")
        summary_cost = _summary_currency(stage, instrument_version, payload, resposta)

        if stage == "t0":
            summary = _compact_summary(
                [
                    ("Outros doentes", payload.get("outras_pessoas_com_sintomas")),
                    ("Fonte ainda ativa", payload.get("fonte_ainda_ativa")),
                    ("Dias sem atividades", payload.get("dias_incap") or getattr(resposta, "dias_incap", "")),
                    ("Gasto total", summary_cost),
                ]
            )
        elif stage in {"t7", "t10"}:
            summary = _compact_summary(
                [
                    ("Evolucao", payload.get("classificacao_melhora")),
                    ("Novos casos semelhantes", payload.get("novos_casos_semelhantes")),
                    ("Fonte ainda ativa", payload.get("fonte_ainda_ativa")),
                    ("Dias adicionais sem atividades", payload.get("dias_incap_novos") or getattr(resposta, "dias_incap_novos", "")),
                    ("Gasto adicional", summary_cost),
                ]
            )
        else:
            summary = _compact_summary(
                [
                    ("Estado final", payload.get("estado_saude_final")),
                    ("Novos casos semelhantes", payload.get("novos_casos_semelhantes")),
                    ("Fonte ainda ativa", payload.get("fonte_ainda_ativa")),
                    ("Orientacao ou acao percebida", payload.get("orientacao_ou_acao_percebida")),
                    ("Internacao desde a ultima entrevista", payload.get("internacao_desde_ultima")),
                    ("Dias adicionais sem atividades", payload.get("dias_incap_novos") or getattr(resposta, "dias_incap_novos", "")),
                    ("Gasto adicional", summary_cost),
                ]
            )

        response_views.append(
            {
                **view,
                "stage_label": stage_label,
                "icon": icon,
                "badge_class": badge_class,
                "summary": summary,
            }
        )

    return render_template("sfa/paciente_detail.html",
                           p=p,
                           auditoria=auditoria,
                           links_whatsapp=links_whatsapp,
                           response_views=response_views,
                           pre_t0_ficha_url=(
                               url_for("sfa_routes.paciente_pre_t0_ficha", id_estudo=id_estudo)
                               if pre_t0_ficha else ""
                           ),
                           url_t0=url_t0,
                           url_t0_debug=url_t0_debug,
                           url_t7=url_t7,
                           url_t7_debug=url_t7_debug,
                           url_t30=url_t30,
                           url_t30_debug=url_t30_debug)


@bp.route("/paciente/<id_estudo>/ficha-pre-t0")
@require_sfa_internal_access
def paciente_pre_t0_ficha(id_estudo: str):
    from models.sfa import SfaPaciente
    from services.sfa_pre_t0 import obter_ficha_pre_t0

    paciente = SfaPaciente.query.filter_by(id_estudo=id_estudo).first_or_404()
    ficha = obter_ficha_pre_t0(id_estudo)
    if ficha is None:
        abort(404)
    response = current_app.make_response(render_template(
        "sfa/pre_t0_detail.html",
        p=paciente,
        ficha=ficha,
    ))
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.route("/paciente/<id_estudo>/ficha-pre-t0/imprimir")
@require_sfa_internal_access
def paciente_pre_t0_imprimir(id_estudo: str):
    """Ficha digital na disposição da folha oficial do SINAN, pronta para imprimir."""
    from models.sfa import SfaPaciente
    from services.sfa_pre_t0 import montar_folha_pre_t0, obter_ficha_pre_t0

    SfaPaciente.query.filter_by(id_estudo=id_estudo).first_or_404()
    ficha = obter_ficha_pre_t0(id_estudo)
    if ficha is None:
        abort(404)
    response = current_app.make_response(render_template(
        "sfa/pre_t0_print.html",
        folha=montar_folha_pre_t0(ficha["respostas"]),
        recebida_em=ficha["submitted_at"],
        voltar_url=url_for("sfa_routes.paciente_pre_t0_ficha", id_estudo=id_estudo),
        voltar_rotulo="Voltar à ficha",
        simulacao=None,
        oculto="",
    ))
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.get("/paciente/<id_estudo>/qrcode/<stage>.png")
@require_sfa_internal_access
def paciente_form_qrcode(id_estudo: str, stage: str):
    import qrcode

    from models.sfa import SfaPaciente
    from services.sfa_service import gerar_url_t0, gerar_url_t7, gerar_url_t30

    stage_key = str(stage or "").strip().lower()
    url_builders = {
        "t0": gerar_url_t0,
        "t7": gerar_url_t7,
        "t30": gerar_url_t30,
    }
    url_builder = url_builders.get(stage_key)
    if url_builder is None:
        abort(404)

    paciente = SfaPaciente.query.filter_by(id_estudo=id_estudo).first_or_404()
    target_url = url_builder(
        paciente.id_estudo,
        paciente.token_acesso or "",
    )
    if not target_url:
        abort(404)

    image = qrcode.make(target_url)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    response = send_file(
        buffer,
        mimetype="image/png",
        download_name=f"sfa_{stage_key}_{paciente.id}.png",
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


# ---------------------------------------------------------------------------
# Marcar status WhatsApp
# ---------------------------------------------------------------------------

@bp.route("/paciente/<id_estudo>/whatsapp", methods=["POST"])
@require_sfa_internal_access
def marcar_whatsapp(id_estudo: str):
    from extensions import db
    from models.sfa import SfaPaciente
    from services.sfa_service import formatar_data
    from datetime import date

    p = SfaPaciente.query.filter_by(id_estudo=id_estudo).first_or_404()
    novo_status = request.form.get("status", "ENVIADO")
    if novo_status not in ("ENVIADO", "RESPONDIDO", "SEM_WHATSAPP"):
        abort(400)

    p.status_whatsapp = novo_status
    p.data_ultimo_whatsapp = formatar_data(date.today())
    if novo_status == "RESPONDIDO":
        p.retorno_contato = "ACEITOU"
    db.session.commit()
    flash(f"WhatsApp marcado como {novo_status}.", "success")
    return redirect(url_for("sfa_routes.paciente_detail", id_estudo=id_estudo))


@bp.route("/paciente/manual", methods=["POST"])
@require_sfa_internal_access
def criar_paciente_manual():
    from services.sfa_service import criar_paciente_manual as criar_manual_service

    ok, resultado, paciente = criar_manual_service(request.form)
    if not ok:
        flash(resultado, "warning")
        if paciente is not None:
            return redirect(url_for("sfa_routes.paciente_detail", id_estudo=paciente.id_estudo))
        return redirect(url_for("sfa_routes.dashboard"))

    flash(f"Participante {resultado} criado com sucesso.", "success")
    return redirect(url_for("sfa_routes.paciente_detail", id_estudo=resultado))


@bp.route("/teste-dados/gerar", methods=["GET", "POST"])
@require_sfa_internal_access
def gerar_teste_dados():
    from services.sfa_service import gerar_lote_pacientes_teste_sfa

    if request.method == "GET":
        flash("Use o botao do painel para gerar ou renovar o lote de validacao.", "info")
        return redirect(url_for("sfa_routes.dashboard"))

    quantidade = request.form.get("quantidade", 10, type=int) or 10
    resumo = gerar_lote_pacientes_teste_sfa(quantidade)
    flash(
        f"Lote de teste {resumo['batch_id']} criado com {resumo['total']} pacientes. "
        "Os registros ficam ocultos do fluxo real por padrão.",
        "success",
    )
    return redirect(url_for("sfa_routes.pacientes", visao="testes"))


@bp.route("/teste-dados/apagar", methods=["POST"])
@require_sfa_internal_access
def apagar_teste_dados():
    from services.sfa_service import apagar_lote_pacientes_teste_sfa

    resumo = apagar_lote_pacientes_teste_sfa()
    flash(f"{resumo['removidos']} paciente(s) de teste removido(s).", "success")
    return redirect(url_for("sfa_routes.dashboard"))


# ---------------------------------------------------------------------------
# Redirect T0 — substitui o doGet() do Web App GAS
# ---------------------------------------------------------------------------

def _buscar_paciente_publico_t0(token: str):
    from models.sfa import SfaPaciente

    return (
        SfaPaciente.query.filter_by(token_acesso=token).first()
        or SfaPaciente.query.filter_by(id_estudo=token).first()
    )


def _resposta_publica_existente(paciente, form_stage: str) -> bool:
    stage = str(form_stage or "").strip().lower()
    if stage == "t0":
        return bool(getattr(paciente, "resposta_t0", None))
    if stage == "t7":
        return bool(getattr(paciente, "respostas_t7", []))
    if stage == "t30":
        return bool(getattr(paciente, "respostas_t30", []))
    return False


def _render_public_native_form(
    token: str,
    form_stage: str,
    form_name: str,
    schema_loader,
    initial_builder,
    collector,
    submitter,
):
    from services.sfa_service import (
        adaptar_schema_link_morador,
        filtrar_form_schema_condicional,
        iterar_campos_form,
        registrar_auditoria,
    )

    debug = request.args.get("debug") == "1"
    paciente = _buscar_paciente_publico_t0(token)

    if not paciente:
        registrar_auditoria(
            "WARN",
            "PACIENTE_NAO_ENCONTRADO",
            f"redirect_{form_stage}",
            f"Token/id nao encontrado: {token}",
        )
        return render_template(
            "sfa/erro.html",
            mensagem=(
                "Participante nao encontrado. Verifique o link ou entre em contato "
                "com o pesquisador."
            ),
        ), 404

    from services.sfa_workflow import impedimento_etapa
    if not _resposta_publica_existente(paciente, form_stage):
        impedimento = impedimento_etapa(paciente, form_stage)
        if impedimento:
            return render_template("sfa/erro.html", mensagem=impedimento), 409

    # O link vai para o participante, que responde sozinho.
    schema = adaptar_schema_link_morador(
        filtrar_form_schema_condicional(schema_loader(), paciente, form_stage)
    )
    values = initial_builder(paciente, schema)
    errors: dict[str, str] = {}

    if request.method == "POST":
        if _resposta_publica_existente(paciente, form_stage):
            return render_template(
                "sfa/t0_submitted.html",
                paciente=paciente,
                already_submitted=True,
                form_name=form_name,
                form_stage=form_stage,
            )

        for field in iterar_campos_form(schema):
            key = field["key"]
            if field.get("type") == "checkboxes":
                values[key] = request.form.getlist(key)
            else:
                values[key] = str(request.form.get(key) or "").strip()

        dados, errors = collector(schema, request.form, paciente)
        if not errors:
            if form_stage == "t0":
                forwarded_for = str(request.headers.get("X-Forwarded-For") or "").strip()
                dados["consentimento_ip"] = (
                    forwarded_for.split(",")[0].strip()
                    if forwarded_for
                    else str(request.remote_addr or "").strip()
                )
                dados["consentimento_user_agent"] = str(
                    request.headers.get("User-Agent") or ""
                ).strip()
            resultado = submitter(dados)
            if resultado.get("ok"):
                return render_template(
                    "sfa/t0_submitted.html",
                    paciente=paciente,
                    already_submitted=False,
                    form_name=form_name,
                    form_stage=form_stage,
                )
            errors["__all__"] = (
                resultado.get("erro")
                or "Nao foi possivel registrar sua resposta agora. Tente novamente em alguns minutos."
            )

    if debug:
        return render_template(
            "sfa/t0_debug.html",
            paciente=paciente,
            schema=schema,
            values=values,
            field_count=sum(1 for _ in iterar_campos_form(schema)),
            form_name=form_name,
            form_stage=form_stage,
        )

    if request.method == "GET" and _resposta_publica_existente(paciente, form_stage):
        return render_template(
            "sfa/t0_submitted.html",
            paciente=paciente,
            already_submitted=True,
            form_name=form_name,
            form_stage=form_stage,
        )

    return render_template(
        "sfa/t0_form.html",
        paciente=paciente,
        schema=schema,
        values=values,
        errors=errors,
        form_name=form_name,
        form_stage=form_stage,
    )


def _render_form_config(form_name: str, form_stage: str, schema_loader, schema_saver):
    from services.sfa_service import (
        iterar_campos_form,
        serializar_t0_form_schema,
        validar_t0_form_schema,
    )

    schema = schema_loader()
    schema_text = serializar_t0_form_schema(schema)
    errors: list[str] = []

    if request.method == "POST":
        schema_text = request.form.get("schema_json", "").strip()
        try:
            schema_enviado = json.loads(schema_text or "{}")
            errors = validar_t0_form_schema(schema_enviado)
            if errors:
                flash(
                    f"Nao foi possivel salvar o {form_name.lower()}. Revise os erros abaixo.",
                    "error",
                )
            else:
                schema_saver(schema_enviado)
                flash(f"{form_name} atualizado com sucesso.", "success")
                return redirect(url_for(f"sfa_routes.{form_stage}_form_config"))
        except json.JSONDecodeError as exc:
            errors = [f"JSON invalido na linha {exc.lineno}, coluna {exc.colno}."]
            flash(
                f"Nao foi possivel salvar o {form_name.lower()}. O JSON esta invalido.",
                "error",
            )

    return render_template(
        "sfa/t0_form_config.html",
        schema=schema,
        schema_text=schema_text,
        errors=errors,
        field_count=sum(1 for _ in iterar_campos_form(schema)),
        form_name=form_name,
        form_stage=form_stage,
    )


@bp.route("/p/<token>", methods=["GET", "POST"])
@csrf.exempt
def redirect_t0(token: str):
    from services.sfa_service import (
        carregar_t0_form_schema,
        coletar_resposta_t0_nativa,
        construir_valores_iniciais_t0,
        on_submit_t0,
    )
    return _render_public_native_form(
        token=token,
        form_stage="t0",
        form_name="Formulario T0",
        schema_loader=carregar_t0_form_schema,
        initial_builder=construir_valores_iniciais_t0,
        collector=coletar_resposta_t0_nativa,
        submitter=on_submit_t0,
    )


@bp.route("/p/<token>/t7", methods=["GET", "POST"])
@csrf.exempt
def redirect_t7(token: str):
    from services.sfa_service import (
        carregar_t7_form_schema,
        coletar_resposta_t7_nativa,
        construir_valores_iniciais_t7,
        on_submit_t7,
    )
    return _render_public_native_form(
        token=token,
        form_stage="t7",
        form_name="Formulario T7",
        schema_loader=carregar_t7_form_schema,
        initial_builder=construir_valores_iniciais_t7,
        collector=coletar_resposta_t7_nativa,
        submitter=on_submit_t7,
    )


@bp.route("/p/<token>/t30", methods=["GET", "POST"])
@csrf.exempt
def redirect_t30(token: str):
    from services.sfa_service import (
        carregar_t30_form_schema,
        coletar_resposta_t30_nativa,
        construir_valores_iniciais_t30,
        on_submit_t30,
    )
    return _render_public_native_form(
        token=token,
        form_stage="t30",
        form_name="Formulario T30",
        schema_loader=carregar_t30_form_schema,
        initial_builder=construir_valores_iniciais_t30,
        collector=coletar_resposta_t30_nativa,
        submitter=on_submit_t30,
    )


@bp.route("/config/t0", methods=["GET", "POST"])
@require_sfa_internal_access
def t0_form_config():
    from services.sfa_service import carregar_t0_form_schema, salvar_t0_form_schema

    return _render_form_config(
        form_name="Formulario T0",
        form_stage="t0",
        schema_loader=carregar_t0_form_schema,
        schema_saver=salvar_t0_form_schema,
    )


@bp.route("/config/t7", methods=["GET", "POST"])
@require_sfa_internal_access
def t7_form_config():
    from services.sfa_service import carregar_t7_form_schema, salvar_t7_form_schema

    return _render_form_config(
        form_name="Formulario T7",
        form_stage="t7",
        schema_loader=carregar_t7_form_schema,
        schema_saver=salvar_t7_form_schema,
    )


@bp.route("/config/t30", methods=["GET", "POST"])
@require_sfa_internal_access
def t30_form_config():
    from services.sfa_service import carregar_t30_form_schema, salvar_t30_form_schema

    return _render_form_config(
        form_name="Formulario T30",
        form_stage="t30",
        schema_loader=carregar_t30_form_schema,
        schema_saver=salvar_t30_form_schema,
    )


# ---------------------------------------------------------------------------
# Webhooks do Google Forms (via Google Apps Script onSubmit)
# ---------------------------------------------------------------------------

@bp.route("/webhook/t0", methods=["POST"])
@csrf.exempt
def webhook_t0():
    if not _verificar_webhook_secret():
        abort(403)
    return jsonify({
        "ok": False,
        "error": "legacy_form_disabled",
        "stage": "t0",
        "message": "O formulario legado foi desativado. Use o formulario essencial do participante.",
    }), 410


@bp.route("/webhook/t7", methods=["POST"])
@csrf.exempt
def webhook_t7():
    if not _verificar_webhook_secret():
        abort(403)
    return jsonify({
        "ok": False,
        "error": "legacy_form_disabled",
        "stage": "t7",
        "message": "O formulario legado foi desativado. Use o formulario essencial do participante.",
    }), 410


@bp.route("/webhook/t30", methods=["POST"])
@csrf.exempt
def webhook_t30():
    if not _verificar_webhook_secret():
        abort(403)
    return jsonify({
        "ok": False,
        "error": "legacy_form_disabled",
        "stage": "t30",
        "message": "O formulario legado foi desativado. Use o formulario essencial do participante.",
    }), 410


# ---------------------------------------------------------------------------
# Ações manuais (disparadas pelo pesquisador via dashboard)
# ---------------------------------------------------------------------------

@bp.route("/sync", methods=["POST"])
@require_sfa_internal_access
def sync_sinan():
    """Dispara sincronização SINAN manualmente."""
    if not _verificar_token_admin():
        abort(403)
    from services.sfa_service import sincronizar_sinan
    resultado = sincronizar_sinan()
    flash(
        f"SINAN sync: {resultado['novos']} novo(s), {resultado.get('atualizados', 0)} atualizado(s), {resultado['erros']} erro(s).",
        "info",
    )
    if resultado.get("mensagem"):
        flash(resultado["mensagem"], "warning")
    return redirect(url_for("sfa_routes.dashboard"))


@bp.route("/rotina", methods=["POST"])
@require_sfa_internal_access
def rodar_rotina():
    """Roda verificação de seguimento e atualiza operacional."""
    if not _verificar_token_admin():
        abort(403)
    from services.sfa_service import verificar_seguimento
    from models.sfa import SfaPaciente
    from extensions import db
    from services.sfa_service import atualizar_operacional_paciente

    resultado = verificar_seguimento()
    # Atualiza campos operacionais de todos os pacientes
    for p in SfaPaciente.query.all():
        atualizar_operacional_paciente(p)
    db.session.commit()

    flash(
        f"Rotina concluída: {len(resultado['atrasados_t7'])} T7 atrasados, "
        f"{len(resultado['atrasados_t30'])} T30 atrasados.",
        "info"
    )
    return redirect(url_for("sfa_routes.dashboard"))


from blueprints.sfa_workflow_routes import register as _register_workflow_routes
_register_workflow_routes(bp, require_sfa_internal_access)

from blueprints.entomologia_routes import register as _register_entomologia_routes
_register_entomologia_routes(bp, require_entomologia_access)

from blueprints.sfa_notificacao_routes import register as _register_notificacao_routes
_register_notificacao_routes(bp)

from blueprints.entomologia_fieldwork_routes import register as _register_fieldwork_routes
_register_fieldwork_routes(bp, require_entomologia_access)


@bp.route('/p/<token>/t10', methods=['GET', 'POST'])
def redirect_t10_legacy(token):
    if request.method == 'POST':
        return render_template('sfa/erro.html', mensagem='O instrumento T10 foi arquivado. Use o link atual da equipe.'), 410
    return redirect(url_for('sfa_routes.redirect_t7', token=token), code=302)


@bp.route('/webhook/t10', methods=['POST'])
@csrf.exempt
def webhook_t10_legacy():
    return jsonify(ok=False, erro='T10 histórico: integração desativada.'), 410


@bp.route('/config/t10')
@require_sfa_internal_access
def t10_config_legacy():
    return redirect(url_for('sfa_routes.historico_instrumentos', versao='collective-v2', etapa='t10'))

from blueprints.sfa_pilot import register as _register_pilot_routes
_register_pilot_routes(bp, require_sfa_internal_access, _review_schema_loader)

from blueprints.sfa_passos import register as _register_passos_routes
_register_passos_routes(bp, require_sfa_internal_access)

from blueprints.sfa_area_dia_routes import register as _register_area_dia_routes
_register_area_dia_routes(bp, require_sfa_internal_access, require_sfa_area_dia_access,
                          _acesso_interno_sfa_liberado, _usuario_admin_autenticado)

from blueprints.sfa_simulacao import register as _register_simulacao_routes
_register_simulacao_routes(bp, require_sfa_internal_access)

from blueprints.entomologia_atlas_editor_routes import register as _register_atlas_editor
_register_atlas_editor(bp, require_entomologia_access, _acesso_interno_sfa_liberado)

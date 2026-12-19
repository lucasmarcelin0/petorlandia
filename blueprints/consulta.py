"""Views do domínio consulta_routes (migrado do app.py)."""
from security.redact import redact_sensitive_text

from flask import Blueprint
import json, os, re, unicodedata, uuid
from authz import can_manage_budget, can_view_budget, can_view_clinic, _is_global_admin
from context_processors import _invalidate_cached_context
from datetime import date, datetime, timedelta
from dateutil.relativedelta import relativedelta
from decimal import Decimal
from extensions import db, csrf
from flask import abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user
from forms import AnimalForm, AppointmentForm, EditProfileForm
from helpers import group_appointments_by_day
from models import (
    AdminActionNotification,
    AdministracaoRegistro,
    Animal,
    Appointment,
    ApresentacaoMedicamento,
    BlocoExames,
    BlocoOrcamento,
    BlocoPrescricao,
    ClinicNotification,
    Clinica,
    Consulta,
    DoseMedicamento,
    ExameModelo,
    ExameSolicitado,
    FiscalDocument,
    FiscalDocumentType,
    FotoTratamento,
    ItemTratamento,
    Medicamento,
    Message,
    Notification,
    Orcamento,
    OrcamentoItem,
    Prescricao,
    ProtocoloClinico,
    PropostaProtocoloClinico,
    ServicoClinica,
    ProfessionalService,
    Veterinario,
    User,
)
from services import coverage_badge, coverage_label
from services.appointments import ReturnAppointmentDTO, finalize_consulta_flow, schedule_return_appointment
from services.billing.close_appointment import close_appointment
from services.clinical_suggestions import build_followup_prefill, log_suggestion_event, recommend_protocols
from services.payments import PaymentItemDTO, PaymentPreferenceDTO, apply_payment_to_bloco, apply_payment_to_orcamento, create_payment_preference
from sqlalchemy import Text, and_, cast, func, or_, text
from sqlalchemy.orm import load_only, selectinload
from template_filters import PAYER_TYPE_LABELS, default_payer_type_for_consulta, payer_type_label
from time_utils import BR_TZ, coerce_to_brazil_tz, now_in_brazil, utcnow
from urllib.parse import quote_plus
from werkzeug.utils import secure_filename
from security.redact import redact_sensitive_text

# Helpers ainda hospedados no app.py (realocação em fases futuras).
from app import (  # noqa: E402
    _sanitize_login_next_url,
    ORCAMENTO_PAYMENT_STATUS_LABELS,
    ORCAMENTO_PAYMENT_STATUS_STYLES,
    ORCAMENTO_STATUS_LABELS,
    ORCAMENTO_STATUS_STYLES,
    PaymentPreferenceError,
    _append_consulta_text,
    _apply_protocol_payload,
    _build_clinical_suggestion_context,
    _build_protocol_from_payload,
    _clear_medication_search_cache,
    _clinic_orcamento_blocks,
    _clinic_prescricao_blocks,
    _clinical_suspicion_catalog,
    _clinical_suspicion_options,
    _coerce_int,
    _current_user_owns_animal,
    _ensure_clinic_notifications_table,
    _find_protocol_item,
    _first_access_token_for_user,
    _first_access_url_for_user,
    _first_access_user_from_signed_token,
    _get_medication_search_cache,
    _mercadopago_notification_url,
    _mp_auto_return_enabled,
    _normalizar_instrucoes_prescricao,
    _protocol_preferred_dose_mode,
    _protocol_prefers_weight_based_dose,
    _render_prescricao_history,
    _serialize_clinical_protocol,
    _set_medication_search_cache,
    _tratamento_acompanhamento_or_404,
    _web_whatsapp_url,
    current_user_clinic_id,
    formatar_telefone,
    get_animal_or_404,
    get_consulta_or_404,
    list_breeds,
    list_rations,
    list_species,
)

bp = Blueprint("consulta_routes", __name__)

_RE_NORM_NEOMICINA = re.compile(r"\bneom?c?icina\b|\bneonicina\b|\bneomicicina\b")
_RE_TOKENS_BUSCA = re.compile(r"[a-z0-9]{3,}")

_RE_SUFFIX_XILINA = re.compile(r"([a-z]+)xilina\b", re.I)
_RE_SUFFIX_NASOL = re.compile(r"([a-z]+)nasol\b", re.I)
_RE_SUFFIX_TAZONA = re.compile(r"([a-z]+)tazona\b", re.I)
_RE_SUFFIX_MICINE = re.compile(r"([a-z]+)micine\b", re.I)

_PHARMA_TYPO_RULES = [
    # Penicilinas e Betalactâmicos
    (re.compile(r"\bamoxi[l|ll]ina\b", re.I), "amoxicilina"),
    (re.compile(r"\bamoxil\b", re.I), "amoxicilina"),
    (re.compile(r"\bampici[l|ll]ina\b", re.I), "ampicilina"),
    (re.compile(r"\bcefa[l|ll]exia\b", re.I), "cefalexina"),
    (re.compile(r"\bcefa[l|ll]otina\b", re.I), "cefalotina"),
    (re.compile(r"\bceftriaxona\b", re.I), "ceftriaxona"),
    # Tetraciclinas / Fluoroquinolonas / Aminoglicosídeos
    (re.compile(r"\bdoxi[l|ll]ina\b", re.I), "doxiciclina"),
    (re.compile(r"\bneom?c?icina\b|\bneonicina\b|\bneomicicina\b", re.I), "neomicina"),
    (re.compile(r"\bgentamicine\b", re.I), "gentamicina"),
    (re.compile(r"\bclindamicine\b", re.I), "clindamicina"),
    (re.compile(r"\bazitromicine\b", re.I), "azitromicina"),
    (re.compile(r"\benrofloxacina\b", re.I), "enrofloxacino"),
    (re.compile(r"\bmarbofloxacina\b", re.I), "marbofloxacino"),
    (re.compile(r"\bciprofloxacina\b", re.I), "ciprofloxacino"),
    (re.compile(r"\bmetronida[s|z]ol\b", re.I), "metronidazol"),
    # Anti-inflamatórios e Corticoides
    (re.compile(r"\bmeloxican\b", re.I), "meloxicam"),
    (re.compile(r"\bcarprofen\b", re.I), "carprofeno"),
    (re.compile(r"\bketoprofeno\b", re.I), "cetoprofeno"),
    (re.compile(r"\bfirocoxibe\b", re.I), "firocoxib"),
    (re.compile(r"\bpred[s|i]?ni[s|z]ona\b", re.I), "prednisona"),
    (re.compile(r"\bpred[s|i]?ni[s|z]olona\b", re.I), "prednisolona"),
    (re.compile(r"\bdexameta[s|z]ona\b", re.I), "dexametasona"),
    (re.compile(r"\bhidrocorti[s|z]ona\b", re.I), "hidrocortisona"),
    # Analgésicos / Sedativos
    (re.compile(r"\bdipiron\b", re.I), "dipirona"),
    (re.compile(r"\btramal\b", re.I), "tramadol"),
    (re.compile(r"\bgabapentine\b", re.I), "gabapentina"),
    (re.compile(r"\bpregabalina\b", re.I), "pregabalina"),
    # Gastro / Antieméticos
    (re.compile(r"\bmaropitant[eo]?\b", re.I), "maropitant"),
    (re.compile(r"\bondansetron\b", re.I), "ondansetrona"),
    (re.compile(r"\bomepra[s|z]ol\b", re.I), "omeprazol"),
    (re.compile(r"\branitidina\b", re.I), "ranitidina"),
    (re.compile(r"\bfamotidina\b", re.I), "famotidina"),
    # Antifúngicos
    (re.compile(r"\bcetocona[s|z]ol\b", re.I), "cetoconazol"),
    (re.compile(r"\bitracona[s|z]ol\b", re.I), "itraconazol"),
    (re.compile(r"\bflucona[s|z]ol\b", re.I), "fluconazol"),
    # Antiparasitários / Alergia
    (re.compile(r"\bapocuel\b", re.I), "apoquel"),
    (re.compile(r"\bivermectine\b", re.I), "ivermectina"),
    (re.compile(r"\bbravecto\b", re.I), "bravecto"),
    (re.compile(r"\bsimparic\b", re.I), "simparic"),
    (re.compile(r"\bnexgard\b", re.I), "nexgard"),
]


def _normalizar_termo_farmaceutico(valor: str) -> str:
    texto = str(valor or "").lower().strip()
    if not texto.isascii():
        texto = unicodedata.normalize("NFKD", texto)
        texto = "".join([c for c in texto if not unicodedata.combining(c)])
    if "neo" in texto:
        texto = _RE_NORM_NEOMICINA.sub("neomicina", texto)
    texto = _RE_SUFFIX_XILINA.sub(r"\1xicilina", texto)
    texto = _RE_SUFFIX_NASOL.sub(r"\1nazol", texto)
    texto = _RE_SUFFIX_TAZONA.sub(r"\1tasona", texto)
    texto = _RE_SUFFIX_MICINE.sub(r"\1micina", texto)
    for pat, rep in _PHARMA_TYPO_RULES:
        texto = pat.sub(rep, texto)
    return texto

_RE_CONCENTRACAO_RATIO = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(mg|mcg|g)\s*/\s*(\d+(?:[.,]\d+)?)\s*(ml|l)", re.I
)
_RE_CONCENTRACAO_COMPOUND = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(mg/ml|mcg/ml|ug/ml|g/ml|ui/ml|mg/g|%)", re.I
)
_RE_CONCENTRACAO_SINGLE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(mg|mcg|ug|g|ui|ml|l)\b", re.I
)
_RE_CONCENTRACAO_NUMERIC = re.compile(r"^(\d+(?:[.,]\d+)?)$")

PROTOCOL_PROPOSAL_CATEGORIES = {
    'doenca': 'Doença ou diagnóstico',
    'sintoma': 'Sintoma ou sinal clínico',
    'conduta': 'Conduta clínica',
    'exame': 'Exames',
    'medicamento': 'Medicamentos',
    'outro': 'Outro tema',
}
PROTOCOL_PROPOSAL_SPECIES = {'', 'cao', 'gato', 'outra'}
PROTOCOL_PROPOSAL_STATUS_LABELS = {
    'pending_review': 'Aguardando revisão',
    'in_review': 'Em revisão',
    'converted': 'Transformada em protocolo',
    'archived': 'Arquivada',
}


def get_blueprint():
    return bp


def _criar_preferencia_pagamento(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app._criar_preferencia_pagamento.
    import app as app_module
    return app_module._criar_preferencia_pagamento(*args, **kwargs)


def _render_orcamento_history(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app._render_orcamento_history.
    import app as app_module
    return app_module._render_orcamento_history(*args, **kwargs)


def _sync_orcamento_payment_classification(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app._sync_orcamento_payment_classification.
    import app as app_module
    return app_module._sync_orcamento_payment_classification(*args, **kwargs)


def ensure_clinic_access(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.ensure_clinic_access.
    import app as app_module
    return app_module.ensure_clinic_access(*args, **kwargs)


def is_veterinarian(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.is_veterinarian.
    import app as app_module
    return app_module.is_veterinarian(*args, **kwargs)


def can_act_as_veterinarian(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.can_act_as_veterinarian.
    import app as app_module
    return app_module.can_act_as_veterinarian(*args, **kwargs)


def pessoa_no_documento(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.pessoa_no_documento.
    import app as app_module
    return app_module.pessoa_no_documento(*args, **kwargs)


def veterinarian_denial_message(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.veterinarian_denial_message.
    import app as app_module
    return app_module.veterinarian_denial_message(*args, **kwargs)


def can_edit_animal_record(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.can_edit_animal_record.
    import app as app_module
    return app_module.can_edit_animal_record(*args, **kwargs)


def is_supervised_intern(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.is_supervised_intern.
    import app as app_module
    return app_module.is_supervised_intern(*args, **kwargs)


def acting_clinic_id(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.acting_clinic_id.
    import app as app_module
    return app_module.acting_clinic_id(*args, **kwargs)

def can_start_consulta(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.can_start_consulta.
    import app as app_module
    return app_module.can_start_consulta(*args, **kwargs)


def is_active_intern(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.is_active_intern.
    import app as app_module
    return app_module.is_active_intern(*args, **kwargs)


def get_responsible_veterinarian(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.get_responsible_veterinarian.
    import app as app_module
    return app_module.get_responsible_veterinarian(*args, **kwargs)


def mp_sdk(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.mp_sdk.
    import app as app_module
    return app_module.mp_sdk(*args, **kwargs)


def _serialize_protocol_proposal(proposal, actor_user_id=None):
    return {
        'id': proposal.id,
        'titulo': proposal.titulo,
        'categoria': proposal.categoria,
        'categoria_label': PROTOCOL_PROPOSAL_CATEGORIES.get(
            proposal.categoria,
            PROTOCOL_PROPOSAL_CATEGORIES['outro'],
        ),
        'especie': proposal.especie or '',
        'conteudo_livre': proposal.conteudo_livre,
        'referencias': proposal.referencias or '',
        'status': proposal.status,
        'status_label': PROTOCOL_PROPOSAL_STATUS_LABELS.get(
            proposal.status,
            proposal.status,
        ),
        'autor': getattr(proposal.autor, 'name', None) or 'Usuário removido',
        'created_at': proposal.created_at.isoformat() if proposal.created_at else None,
        'updated_at': proposal.updated_at.isoformat() if proposal.updated_at else None,
        'protocolo_id': proposal.protocolo_id,
        'can_manage': bool(
            actor_user_id
            and proposal.created_by == actor_user_id
            and proposal.status == 'pending_review'
        ),
    }


def _protocol_proposal_payload(payload):
    titulo = str(payload.get('titulo') or '').strip()
    categoria = str(payload.get('categoria') or 'doenca').strip().lower()
    especie = str(payload.get('especie') or '').strip().lower()
    conteudo_livre = str(payload.get('conteudo_livre') or '').strip()
    referencias = str(payload.get('referencias') or '').strip()

    if len(titulo) < 3:
        raise ValueError('Informe um título com pelo menos 3 caracteres.')
    if len(titulo) > 160:
        raise ValueError('O título deve ter no máximo 160 caracteres.')
    if categoria not in PROTOCOL_PROPOSAL_CATEGORIES:
        raise ValueError('Selecione uma categoria válida para a proposta.')
    if especie not in PROTOCOL_PROPOSAL_SPECIES:
        raise ValueError('Selecione uma espécie válida para a proposta.')
    if len(conteudo_livre) < 5:
        raise ValueError('Descreva a sugestão com pelo menos 5 caracteres.')
    if len(conteudo_livre) > 12000:
        raise ValueError('A sugestão deve ter no máximo 12.000 caracteres.')
    if len(referencias) > 4000:
        raise ValueError('As referências devem ter no máximo 4.000 caracteres.')

    return {
        'titulo': titulo,
        'categoria': categoria,
        'especie': especie or None,
        'conteudo_livre': conteudo_livre,
        'referencias': referencias or None,
    }


def upload_to_s3(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.upload_to_s3.
    import app as app_module
    return app_module.upload_to_s3(*args, **kwargs)



@bp.route('/animal/<int:animal_id>/historico_consultas', methods=['GET'])
@login_required
def historico_consultas_partial(animal_id):
    animal = get_animal_or_404(animal_id)
    clinic_id = request.args.get('clinica_id', type=int) or getattr(animal, 'clinica_id', None) or current_user_clinic_id()

    if clinic_id:
        ensure_clinic_access(clinic_id)

    # Only show history if we have a valid clinic_id to prevent data leakage
    if clinic_id:
        historico = (
            Consulta.query
            .filter_by(animal_id=animal.id, status='finalizada', clinica_id=clinic_id)
            .order_by(Consulta.created_at.desc())
            .all()
        )
    else:
        historico = []

    historico_html = render_template(
        'partials/historico_consultas.html',
        animal=animal,
        historico_consultas=historico,
    )
    return jsonify({'success': True, 'html': historico_html})


@bp.route('/consulta/<int:consulta_id>/sugestoes_clinicas', methods=['POST'])
@login_required
def obter_sugestoes_clinicas(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem solicitar sugestões clínicas.')}), 403

    payload = request.get_json(silent=True) or {}
    context = _build_clinical_suggestion_context(consulta, payload)
    suggestions = recommend_protocols(context, clinic_id=consulta.clinica_id)

    for suggestion in suggestions:
        log_suggestion_event(
            consulta_id=consulta.id,
            protocolo_id=suggestion['id'],
            actor_user_id=current_user.id,
            tipo_item='protocolo',
            acao='shown',
            titulo_item=suggestion['nome'],
            justificativa=' | '.join(suggestion.get('motivos') or []),
            payload={
                'suspeita_clinica': context.get('suspeita_clinica'),
                'score': suggestion.get('score'),
            },
        )
    db.session.commit()

    return jsonify({
        'success': True,
        'suggestions': suggestions,
        'context': context,
        'message': 'Sugestões carregadas com sucesso.' if suggestions else 'Nenhum protocolo compatível encontrado ainda.',
    })


@bp.route('/consulta/<int:consulta_id>/sugestoes_clinicas/feedback', methods=['POST'])
@login_required
def registrar_feedback_sugestao_clinica(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem registrar feedback clínico.')}), 403

    payload = request.get_json(silent=True) or {}
    protocol_id = payload.get('protocol_id')
    action = (payload.get('action') or '').strip().lower()
    item_type = (payload.get('item_type') or 'protocolo').strip().lower()
    title = (payload.get('title') or '').strip() or None

    if action not in {'dismissed', 'shown', 'accepted', 'scheduled'}:
        return jsonify({'success': False, 'message': 'Ação de feedback inválida.'}), 400

    log_suggestion_event(
        consulta_id=consulta.id,
        protocolo_id=protocol_id,
        actor_user_id=current_user.id,
        tipo_item=item_type,
        acao=action,
        titulo_item=title,
        justificativa=payload.get('justificativa'),
        payload=payload.get('payload') or None,
    )
    db.session.commit()
    return jsonify({'success': True})


@bp.route('/consulta/<int:consulta_id>/sugestoes_clinicas/plano', methods=['POST'])
@login_required
def calcular_plano_sugestao_clinica(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem calcular planos clínicos.')}), 403

    payload = request.get_json(silent=True) or {}
    try:
        protocol_id = int(payload.get('protocol_id')) if payload.get('protocol_id') is not None else None
    except (TypeError, ValueError):
        protocol_id = None
    if not protocol_id:
        return jsonify({'success': False, 'message': 'Informe o protocolo clínico para calcular o plano.'}), 400

    protocol = (
        ProtocoloClinico.query
        .options(
            selectinload(ProtocoloClinico.exames_sugeridos),
            selectinload(ProtocoloClinico.medicamentos_sugeridos),
            selectinload(ProtocoloClinico.retornos_sugeridos),
        )
        .get_or_404(protocol_id)
    )
    if protocol.clinica_id and protocol.clinica_id != consulta.clinica_id:
        return jsonify({'success': False, 'message': 'Protocolo clínico indisponível para esta clínica.'}), 403

    from services.clinical_plan import build_clinical_plan
    plan = build_clinical_plan(consulta, protocol, session=db.session)
    return jsonify({
        'success': True,
        'plan': plan,
        'message': 'Plano clínico calculado com sucesso.',
    })


@bp.route('/consulta/<int:consulta_id>/sugestoes_clinicas/aplicar', methods=['POST'])
@login_required
def aplicar_sugestao_clinica(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem aplicar sugestões clínicas.')}), 403

    payload = request.get_json(silent=True) or {}
    try:
        protocol_id = int(payload.get('protocol_id')) if payload.get('protocol_id') is not None else None
    except (TypeError, ValueError):
        protocol_id = None
    try:
        item_id = int(payload.get('item_id')) if payload.get('item_id') is not None else None
    except (TypeError, ValueError):
        item_id = None
    item_type = (payload.get('item_type') or '').strip().lower()
    if not protocol_id or item_type not in {'exame', 'medicamento', 'conduta', 'retorno'}:
        return jsonify({'success': False, 'message': 'Parâmetros inválidos para aplicar sugestão.'}), 400

    protocol = (
        ProtocoloClinico.query
        .options(
            selectinload(ProtocoloClinico.exames_sugeridos),
            selectinload(ProtocoloClinico.medicamentos_sugeridos),
            selectinload(ProtocoloClinico.retornos_sugeridos),
        )
        .get_or_404(protocol_id)
    )
    item = _find_protocol_item(protocol, item_type, item_id)
    if not item:
        return jsonify({'success': False, 'message': 'Sugestão não encontrada no protocolo selecionado.'}), 404

    clinic_id = (
        consulta.clinica_id
        or current_user_clinic_id()
        or getattr(consulta.animal, 'clinica_id', None)
    )
    if item_type == 'exame':
        bloco = BlocoExames(
            animal_id=consulta.animal_id,
            observacoes_gerais=f"Sugestão aprovada do protocolo {protocol.nome}.",
        )
        db.session.add(bloco)
        db.session.flush()
        db.session.add(
            ExameSolicitado(
                bloco_id=bloco.id,
                nome=item.nome,
                justificativa=item.justificativa,
                status='pendente',
            )
        )
        response_payload = {'message': 'Exame sugerido adicionado ao histórico.'}
        title = item.nome
    elif item_type == 'medicamento':
        resolved_medicamento_id = item.medicamento_id
        if not resolved_medicamento_id and item.nome_exibicao:
            from services.prescricao_alias import resolver_e_persistir
            resolved_medicamento_id = resolver_e_persistir(item.nome_exibicao, db.session, db)
        response_payload = {
            'message': 'Sugestão aceita. Prescrição preparada como rascunho na aba de medicamentos.',
            'draft_prescription': {
                'medicamento_id': resolved_medicamento_id,
                'medicamento': item.nome_exibicao,
                'dosagem': item.dosagem_texto or '',
                'frequencia': item.frequencia_texto or '',
                'duracao': item.duracao_texto or '',
                'observacoes': item.observacoes or '',
                'texto': item.observacoes or '',
                'indicacao': item.indicacao or '',
                'use_weight_based_dose': bool(
                    resolved_medicamento_id and _protocol_prefers_weight_based_dose(item)
                ),
                'preferred_dose_mode': _protocol_preferred_dose_mode(item),
                'compact_practical_dose': (item.nome_exibicao or '').strip().lower() == 'simparic',
            },
            'draft_instructions': (protocol.orientacoes_tutor or '').strip() or '',
        }
        title = item.nome_exibicao
    elif item_type == 'conduta':
        consulta.conduta = _append_consulta_text(consulta.conduta, protocol.conduta_sugerida)
        response_payload = {
            'conduta': consulta.conduta,
            'message': 'Conduta sugerida adicionada ao rascunho da consulta.',
        }
        title = protocol.nome
    else:
        prefill = build_followup_prefill(item, reference_date=date.today())
        response_payload = {
            'prefill': prefill,
            'message': 'Sugestão de retorno preparada para revisão antes do agendamento.',
        }
        title = prefill['label']

    log_suggestion_event(
        consulta_id=consulta.id,
        protocolo_id=protocol.id,
        actor_user_id=current_user.id,
        tipo_item=item_type,
        acao='accepted',
        titulo_item=title,
        justificativa=getattr(item, 'justificativa', None) or getattr(protocol, 'conduta_sugerida', None),
        payload={'item_id': item_id, 'protocol_name': protocol.nome},
    )
    db.session.commit()
    if item_type == 'exame':
        animal_atualizado = Animal.query.get(consulta.animal_id)
        response_payload['html'] = render_template('partials/historico_exames.html', animal=animal_atualizado)
    return jsonify({'success': True, **response_payload})


@bp.route('/consulta/<int:consulta_id>/sugestoes_clinicas/aplicar_lote', methods=['POST'])
@login_required
def aplicar_lote_sugestao_clinica(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem aplicar sugestões clínicas.')}), 403

    payload = request.get_json(silent=True) or {}
    try:
        protocol_id = int(payload.get('protocol_id')) if payload.get('protocol_id') is not None else None
    except (TypeError, ValueError):
        protocol_id = None

    if not protocol_id:
        return jsonify({'success': False, 'message': 'Informe o protocolo clínico a ser aplicado.'}), 400

    protocol = (
        ProtocoloClinico.query
        .options(
            selectinload(ProtocoloClinico.exames_sugeridos),
            selectinload(ProtocoloClinico.medicamentos_sugeridos),
            selectinload(ProtocoloClinico.retornos_sugeridos),
        )
        .get_or_404(protocol_id)
    )
    if protocol.clinica_id and protocol.clinica_id != consulta.clinica_id:
        return jsonify({'success': False, 'message': 'Protocolo clínico indisponível para esta clínica.'}), 403

    include_conduta = payload.get('include_conduta', True)
    include_exames = payload.get('include_exames', True)
    include_meds = payload.get('include_medicamentos', True)
    include_retorno = payload.get('include_retorno', True)

    from services.clinical_plan import build_clinical_plan
    plan = build_clinical_plan(consulta, protocol, session=db.session)

    # 1. Conduta
    conduta_text = None
    if include_conduta and protocol.conduta_sugerida:
        consulta.conduta = _append_consulta_text(consulta.conduta, protocol.conduta_sugerida)
        conduta_text = consulta.conduta

    # 2. Exames
    exames_html = None
    if include_exames and protocol.exames_sugeridos:
        bloco = BlocoExames(
            animal_id=consulta.animal_id,
            observacoes_gerais=f"Sugestões do protocolo {protocol.nome}.",
        )
        db.session.add(bloco)
        db.session.flush()
        for exame in protocol.exames_sugeridos:
            db.session.add(
                ExameSolicitado(
                    bloco_id=bloco.id,
                    nome=exame.nome,
                    justificativa=exame.justificativa,
                    status='pendente',
                )
            )
        db.session.flush()
        animal_atualizado = Animal.query.get(consulta.animal_id)
        exames_html = render_template('partials/historico_exames.html', animal=animal_atualizado)

    # 3. Medicamentos (drafts)
    draft_prescriptions = []
    if include_meds and protocol.medicamentos_sugeridos:
        for med_plan in (plan.get('medications') or []):
            draft = med_plan.get('draft_prescription')
            if draft:
                draft_prescriptions.append({
                    'draft': draft,
                    'instructions': plan.get('instructions') or protocol.orientacoes_tutor or '',
                })

    # 4. Retorno
    prefill = None
    if include_retorno and protocol.retornos_sugeridos:
        primeiro_retorno = protocol.retornos_sugeridos[0]
        prefill = build_followup_prefill(primeiro_retorno, reference_date=date.today())

    log_suggestion_event(
        consulta_id=consulta.id,
        protocolo_id=protocol.id,
        actor_user_id=current_user.id,
        tipo_item='protocolo_completo',
        acao='accepted',
        titulo_item=protocol.nome,
        justificativa=protocol.suspeita_principal,
        payload={'protocol_id': protocol.id, 'lote': True},
    )
    db.session.commit()

    return jsonify({
        'success': True,
        'message': f'Protocolo "{protocol.nome}" aplicado com sucesso!',
        'conduta': conduta_text,
        'exames_html': exames_html,
        'draft_prescriptions': draft_prescriptions,
        'draft_instructions': plan.get('instructions') or protocol.orientacoes_tutor or '',
        'prefill': prefill,
    })



@bp.route('/consulta/<int:consulta_id>/sugestoes_clinicas/protocolos', methods=['POST'])
@login_required
def criar_protocolo_clinico_inline(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem criar protocolos clínicos.')}), 403

    payload = request.get_json(silent=True) or {}
    try:
        protocolo = _build_protocol_from_payload(payload, consulta)
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400

    db.session.add(protocolo)
    db.session.flush()

    log_suggestion_event(
        consulta_id=consulta.id,
        protocolo_id=protocolo.id,
        actor_user_id=current_user.id,
        tipo_item='protocolo',
        acao='created',
        titulo_item=protocolo.nome,
        justificativa=protocolo.suspeita_principal,
        payload={'origem': 'consulta_inline'},
    )
    db.session.commit()

    return jsonify({
        'success': True,
        'message': 'Novo protocolo criado com sucesso.',
        'protocol': _serialize_clinical_protocol(protocolo),
        'clinical_suspicion_options': _clinical_suspicion_options(consulta.clinica_id),
        'clinical_suspicion_catalog': _clinical_suspicion_catalog(consulta.clinica_id),
    })


@bp.route('/consulta/<int:consulta_id>/sugestoes_clinicas/propostas', methods=['GET'])
@login_required
def listar_propostas_protocolo_clinico(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({
            'success': False,
            'message': veterinarian_denial_message('Apenas veterinários podem consultar propostas de protocolos.'),
        }), 403

    proposals = (
        PropostaProtocoloClinico.query
        .filter(
            PropostaProtocoloClinico.clinica_id == consulta.clinica_id,
            PropostaProtocoloClinico.status != 'archived',
        )
        .order_by(PropostaProtocoloClinico.created_at.desc())
        .limit(50)
        .all()
    )
    return jsonify({
        'success': True,
        'proposals': [
            _serialize_protocol_proposal(item, actor_user_id=current_user.id)
            for item in proposals
        ],
    })


@bp.route('/consulta/<int:consulta_id>/sugestoes_clinicas/propostas', methods=['POST'])
@login_required
def criar_proposta_protocolo_clinico(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({
            'success': False,
            'message': veterinarian_denial_message('Apenas veterinários podem sugerir protocolos clínicos.'),
        }), 403

    try:
        values = _protocol_proposal_payload(request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400

    proposal = PropostaProtocoloClinico(
        clinica_id=consulta.clinica_id,
        consulta_id=consulta.id,
        created_by=current_user.id,
        status='pending_review',
        **values,
    )
    db.session.add(proposal)
    db.session.flush()

    log_suggestion_event(
        consulta_id=consulta.id,
        protocolo_id=None,
        actor_user_id=current_user.id,
        tipo_item='protocol_proposal',
        acao='created',
        titulo_item=proposal.titulo,
        justificativa=proposal.conteudo_livre[:500],
        payload={
            'proposal_id': proposal.id,
            'categoria': proposal.categoria,
            'especie': proposal.especie,
        },
    )
    from services.notifications import queue_admin_action_notification

    queue_admin_action_notification(
        title=f'Nova sugestão clínica: {proposal.titulo}',
        body=(
            f'Clínica: {getattr(proposal.clinica, "nome", None) or proposal.clinica_id}\n'
            f'Autor: {getattr(current_user, "name", None) or current_user.id}\n'
            f'Categoria: {PROTOCOL_PROPOSAL_CATEGORIES.get(proposal.categoria, "Outro tema")}'
        ),
        event_type='clinical_protocol_proposal',
        url=url_for('admin_protocol_proposals', _anchor=f'proposal-{proposal.id}'),
        priority='normal',
        entity_type='protocol_proposal',
        entity_id=proposal.id,
    )
    db.session.commit()

    return jsonify({
        'success': True,
        'message': 'Sugestão enviada para revisão. Ela ainda não interfere nas recomendações clínicas.',
        'proposal': _serialize_protocol_proposal(proposal, actor_user_id=current_user.id),
    })


@bp.route(
    '/consulta/<int:consulta_id>/sugestoes_clinicas/propostas/<int:proposal_id>',
    methods=['PUT'],
)
@login_required
def atualizar_proposta_protocolo_clinico(consulta_id, proposal_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem editar sugestões.')}), 403

    proposal = PropostaProtocoloClinico.query.filter_by(
        id=proposal_id,
        clinica_id=consulta.clinica_id,
    ).first_or_404()
    if proposal.created_by != current_user.id:
        return jsonify({'success': False, 'message': 'Somente o autor pode editar esta sugestão.'}), 403
    if proposal.status != 'pending_review':
        return jsonify({
            'success': False,
            'message': 'Esta sugestão já entrou em revisão e não pode mais ser editada.',
        }), 409

    try:
        values = _protocol_proposal_payload(request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400

    for field, value in values.items():
        setattr(proposal, field, value)
    from models import AdminActionNotification

    AdminActionNotification.query.filter(
        AdminActionNotification.entity_type == 'protocol_proposal',
        AdminActionNotification.entity_id == proposal.id,
        AdminActionNotification.status.in_(['unread', 'read']),
    ).update({
        AdminActionNotification.title: f'Nova sugestão clínica: {proposal.titulo}',
        AdminActionNotification.body: (
            f'Clínica: {getattr(proposal.clinica, "nome", None) or proposal.clinica_id}\n'
            f'Autor: {getattr(current_user, "name", None) or current_user.id}\n'
            f'Categoria: {PROTOCOL_PROPOSAL_CATEGORIES.get(proposal.categoria, "Outro tema")}'
        ),
    }, synchronize_session=False)
    log_suggestion_event(
        consulta_id=consulta.id,
        protocolo_id=None,
        actor_user_id=current_user.id,
        tipo_item='protocol_proposal',
        acao='updated',
        titulo_item=proposal.titulo,
        justificativa=proposal.conteudo_livre[:500],
        payload={'proposal_id': proposal.id},
    )
    db.session.commit()
    return jsonify({
        'success': True,
        'message': 'Sugestão atualizada. Ela continua aguardando revisão.',
        'proposal': _serialize_protocol_proposal(proposal, actor_user_id=current_user.id),
    })


@bp.route(
    '/consulta/<int:consulta_id>/sugestoes_clinicas/propostas/<int:proposal_id>',
    methods=['DELETE'],
)
@login_required
def arquivar_proposta_protocolo_clinico(consulta_id, proposal_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem retirar sugestões.')}), 403

    proposal = PropostaProtocoloClinico.query.filter_by(
        id=proposal_id,
        clinica_id=consulta.clinica_id,
    ).first_or_404()
    if proposal.created_by != current_user.id:
        return jsonify({'success': False, 'message': 'Somente o autor pode retirar esta sugestão.'}), 403
    if proposal.status != 'pending_review':
        return jsonify({
            'success': False,
            'message': 'Esta sugestão já entrou em revisão e não pode mais ser retirada.',
        }), 409

    proposal.status = 'archived'
    proposal.review_notes = 'Arquivada pelo autor antes da revisão.'
    log_suggestion_event(
        consulta_id=consulta.id,
        protocolo_id=None,
        actor_user_id=current_user.id,
        tipo_item='protocol_proposal',
        acao='archived',
        titulo_item=proposal.titulo,
        justificativa='Arquivada pelo autor antes da revisão.',
        payload={'proposal_id': proposal.id},
    )

    now = now_in_brazil()
    AdminActionNotification.query.filter(
        AdminActionNotification.entity_type == 'protocol_proposal',
        AdminActionNotification.entity_id == proposal.id,
        AdminActionNotification.status.in_(['unread', 'read']),
    ).update({
        AdminActionNotification.status: 'resolved',
        AdminActionNotification.resolved_at: now,
        AdminActionNotification.resolved_by_id: current_user.id,
    }, synchronize_session=False)
    db.session.commit()
    return jsonify({
        'success': True,
        'message': 'Sugestão retirada da fila. O registro foi preservado para auditoria.',
    })


@bp.route('/consulta/<int:consulta_id>/sugestoes_clinicas/protocolos/<int:protocol_id>', methods=['GET'])
@login_required
def obter_protocolo_clinico_inline(consulta_id, protocol_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem visualizar protocolos clínicos.')}), 403

    protocolo = (
        ProtocoloClinico.query
        .options(
            selectinload(ProtocoloClinico.exames_sugeridos),
            selectinload(ProtocoloClinico.medicamentos_sugeridos),
            selectinload(ProtocoloClinico.retornos_sugeridos),
        )
        .get_or_404(protocol_id)
    )
    if protocolo.clinica_id and protocolo.clinica_id != consulta.clinica_id:
        return jsonify({'success': False, 'message': 'Este protocolo pertence a outra clínica.'}), 403

    edit_mode = 'update' if protocolo.clinica_id == consulta.clinica_id else 'clone'

    return jsonify({
        'success': True,
        'protocol': _serialize_clinical_protocol(protocolo),
        'edit_mode': edit_mode,
    })


@bp.route('/consulta/<int:consulta_id>/sugestoes_clinicas/protocolos/<int:protocol_id>', methods=['PUT'])
@login_required
def atualizar_protocolo_clinico_inline(consulta_id, protocol_id):
    consulta = get_consulta_or_404(consulta_id)
    ensure_clinic_access(consulta.clinica_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem editar protocolos clínicos.')}), 403

    protocolo = (
        ProtocoloClinico.query
        .options(
            selectinload(ProtocoloClinico.exames_sugeridos),
            selectinload(ProtocoloClinico.medicamentos_sugeridos),
            selectinload(ProtocoloClinico.retornos_sugeridos),
        )
        .get_or_404(protocol_id)
    )
    if not protocolo.clinica_id or protocolo.clinica_id != consulta.clinica_id:
        return jsonify({'success': False, 'message': 'Apenas protocolos da clínica podem ser editados por esta aba.'}), 403

    payload = request.get_json(silent=True) or {}
    try:
        protocolo = _apply_protocol_payload(protocolo, payload, consulta)
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400

    log_suggestion_event(
        consulta_id=consulta.id,
        protocolo_id=protocolo.id,
        actor_user_id=current_user.id,
        tipo_item='protocolo',
        acao='updated',
        titulo_item=protocolo.nome,
        justificativa=protocolo.suspeita_principal,
        payload={'origem': 'consulta_inline'},
    )
    db.session.commit()

    return jsonify({
        'success': True,
        'message': 'Protocolo atualizado com sucesso.',
        'protocol': _serialize_clinical_protocol(protocolo),
        'clinical_suspicion_options': _clinical_suspicion_options(consulta.clinica_id),
        'clinical_suspicion_catalog': _clinical_suspicion_catalog(consulta.clinica_id),
    })


# Janela em que um atendimento iniciado "à mão" ainda é considerado o
# cumprimento de um agendamento existente. Generosa no passado porque atrasos
# são a regra, curta no futuro para não sequestrar o próximo paciente.
AUTO_LINK_PAST_WINDOW = timedelta(hours=4)
AUTO_LINK_FUTURE_WINDOW = timedelta(hours=2)


def find_linkable_appointment(animal_id, *, clinica_id=None, veterinario_id=None):
    """Encontra o agendamento que este atendimento provavelmente cumpre.

    Sem isso, iniciar a consulta pela ficha do animal criava um atendimento
    órfão e o agendamento ficava pendurado em ``accepted`` — o mesmo paciente
    aparecia duas vezes na agenda do dia.
    """

    now = utcnow()
    query = (
        Appointment.query
        .filter(Appointment.animal_id == animal_id)
        .filter(Appointment.consulta_id.is_(None))
        .filter(Appointment.status.in_(['scheduled', 'accepted', 'in_progress']))
        .filter(Appointment.scheduled_at >= now - AUTO_LINK_PAST_WINDOW)
        .filter(Appointment.scheduled_at <= now + AUTO_LINK_FUTURE_WINDOW)
    )
    if clinica_id:
        query = query.filter(
            or_(Appointment.clinica_id == clinica_id, Appointment.clinica_id.is_(None))
        )
    candidates = query.order_by(Appointment.scheduled_at).all()
    if not candidates:
        return None
    if veterinario_id:
        # O agendamento do próprio profissional tem precedência sobre o de um
        # colega marcado para o mesmo paciente na mesma janela.
        own = [a for a in candidates if a.veterinario_id == veterinario_id]
        if own:
            candidates = own

    def _distance(appointment):
        scheduled = appointment.scheduled_at
        if scheduled is None:
            return timedelta.max
        reference = now
        if (scheduled.tzinfo is None) != (reference.tzinfo is None):
            scheduled = scheduled.replace(tzinfo=None) if scheduled.tzinfo else scheduled
            reference = reference.replace(tzinfo=None) if reference.tzinfo else reference
        return abs(scheduled - reference)

    return min(candidates, key=_distance)


@bp.route('/consulta/<int:animal_id>')
@login_required
def consulta_direct(animal_id):
    if not can_start_consulta(current_user):
        # Assinatura vencida ou estágio sem supervisor: explica o motivo em
        # vez de uma página de acesso negado. Os demais perfis seguem com 403.
        motivo = veterinarian_denial_message('')
        if motivo:
            flash(motivo, 'warning')
            destino = 'veterinarian_membership' if motivo.startswith('Sua assinatura') else 'index'
            return redirect(url_for(destino))
        abort(403)

    animal = get_animal_or_404(animal_id)
    tutor = animal.owner
    clinica_id = current_user_clinic_id()

    appointment_id = request.args.get('appointment_id', type=int)
    appointment = None
    if appointment_id:
        appointment = Appointment.query.get_or_404(appointment_id)
        if appointment.animal_id != animal.id:
            abort(404)
        appointment_clinic_id = appointment.clinica_id or (
            appointment.veterinario.clinica_id if appointment.veterinario else None
        )
        if not appointment_clinic_id and getattr(appointment, 'animal', None):
            appointment_clinic_id = appointment.animal.clinica_id
        if appointment_clinic_id:
            ensure_clinic_access(appointment_clinic_id)
            if clinica_id and appointment_clinic_id != clinica_id:
                abort(404)
            if not clinica_id:
                clinica_id = appointment_clinic_id

    edit_id = request.args.get('c', type=int)
    edit_mode = False

    consulta = None
    # Estagiario registra o atendimento como rascunho clinico: quem assina
    # continua sendo o supervisor (ver ``Veterinario.assinatura``), entao abrir
    # a consulta aqui nao cria ato veterinario em nome dele.
    pode_registrar = can_act_as_veterinarian(current_user) or is_active_intern(current_user)
    if pode_registrar:
        consulta_created = False
        appointment_updated = False

        if edit_id:
            consulta = get_consulta_or_404(edit_id)
            edit_mode = True
        else:
            if appointment and appointment.consulta_id:
                consulta_vinculada = get_consulta_or_404(appointment.consulta_id)
                if consulta_vinculada.status != 'finalizada':
                    consulta = consulta_vinculada

            if not consulta:
                # Only search for existing consulta if we have a valid clinic_id
                if clinica_id:
                    consulta = (
                        Consulta.query
                        .filter_by(animal_id=animal.id, status='in_progress', clinica_id=clinica_id)
                        .first()
                    )

            if not consulta:
                # Require clinic_id to create new consultas
                if not clinica_id:
                    flash('Não foi possível determinar a clínica. Verifique seu vínculo com a clínica.', 'danger')
                    return redirect(url_for('index'))
                consulta = Consulta(
                    animal_id=animal.id,
                    created_by=current_user.id,
                    clinica_id=clinica_id,
                    status='in_progress'
                )
                db.session.add(consulta)
                consulta_created = True

        vet_profile = getattr(current_user, 'veterinario', None)

        if not appointment and consulta and not edit_mode:
            # Atendimento aberto pela ficha do animal: reaproveita o
            # agendamento do horário em vez de criar um evento paralelo.
            appointment = find_linkable_appointment(
                animal.id,
                clinica_id=clinica_id,
                veterinario_id=getattr(vet_profile, 'id', None),
            )

        if appointment and consulta:
            if appointment.consulta_id != consulta.id:
                appointment.consulta = consulta
                appointment_updated = True

            if (
                vet_profile
                and appointment.veterinario_id == getattr(vet_profile, 'id', None)
                and appointment.status not in {'completed', 'canceled', 'no_show'}
            ):
                # Enquanto a consulta está aberta o agendamento fica "em
                # atendimento"; ``finalizar_consulta`` promove para completed.
                target_status = (
                    'completed' if consulta.status == 'finalizada' else 'in_progress'
                )
                if appointment.status != target_status:
                    appointment.status = target_status
                    appointment_updated = True

        if consulta_created or appointment_updated:
            db.session.commit()
            if appointment_updated:
                _invalidate_cached_context(current_user.id, 'pending_appointment_count')
    else:
        consulta = None

    historico = []
    if pode_registrar and clinica_id:
        historico = (
            Consulta.query
            .filter_by(animal_id=animal.id, status='finalizada', clinica_id=clinica_id)
            .order_by(Consulta.created_at.desc())
            .limit(10)
            .all()
        )

    clinic_scope_id = clinica_id
    blocos_orcamento = _clinic_orcamento_blocks(animal, clinic_scope_id)
    blocos_prescricao = _clinic_prescricao_blocks(animal, clinic_scope_id)

    tipos_racao = list_rations()
    marcas_existentes = sorted(set([t.marca for t in tipos_racao if t.marca]))
    linhas_existentes = sorted(set([t.linha for t in tipos_racao if t.linha]))

    # 🆕 Carregar listas de espécies e raças para o formulário
    species_list = list_species()
    breed_list = list_breeds()

    form = AnimalForm(obj=animal)
    tutor_form = EditProfileForm(obj=tutor)

    appointment_form = None
    if consulta:
        from models import Veterinario

        appointment_form = AppointmentForm(clinic_ids=clinica_id, tutor=tutor)
        appointment_form.populate_animals(
            [animal],
            restrict_tutors=True,
            selected_tutor_id=getattr(animal, 'user_id', None),
            allow_all_option=False,
        )
        appointment_form.animal_id.data = animal.id
        vet_obj = None
        if consulta.veterinario and getattr(consulta.veterinario, "veterinario", None):
            vet_obj = consulta.veterinario.veterinario
        if vet_obj:
            vets = (
                Veterinario.query.filter_by(
                    clinica_id=current_user_clinic_id()
                ).all()
            )
            appointment_form.veterinario_id.choices = [
                (v.id, v.user.name) for v in vets
            ]
            appointment_form.veterinario_id.data = vet_obj.id

    # Idade e unidade (anos/meses)
    idade = ''
    idade_unidade = ''
    if animal.date_of_birth:
        delta = relativedelta(date.today(), animal.date_of_birth)
        if delta.years > 0:
            idade = delta.years
            idade_unidade = 'ano' if delta.years == 1 else 'anos'
        else:
            idade = delta.months
            idade_unidade = 'mês' if delta.months == 1 else 'meses'
    elif animal.age:
        partes = str(animal.age).split()
        try:
            idade = int(partes[0])
        except (ValueError, IndexError):
            idade = ''
        if len(partes) > 1:
            idade_unidade = partes[1]

    servicos = []
    if clinica_id:
        servicos = (
            ServicoClinica.query
            .filter_by(clinica_id=clinica_id)
            .order_by(ServicoClinica.descricao)
            .all()
        )

    worker_role = 'veterinario' if can_act_as_veterinarian(current_user) else current_user.worker
    clinical_suspicion_options = _clinical_suspicion_options(clinica_id)
    clinical_suspicion_catalog = _clinical_suspicion_catalog(clinica_id)

    return render_template(
        'consulta_qr.html',
        animal=animal,
        tutor=tutor,
        consulta=consulta,
        historico_consultas=historico,
        edit_mode=edit_mode,
        worker=worker_role,
        tipos_racao=tipos_racao,
        marcas_existentes=marcas_existentes,
        linhas_existentes=linhas_existentes,
        species_list=species_list,
        breed_list=breed_list,
        form=form,
        tutor_form=tutor_form,
        animal_idade=idade,
        animal_idade_unidade=idade_unidade,
        servicos=servicos,
        appointment_form=appointment_form,
        blocos_orcamento=blocos_orcamento,
        blocos_prescricao=blocos_prescricao,
        clinic_scope_id=clinic_scope_id,
        clinical_suspicion_options=clinical_suspicion_options,
        clinical_suspicion_catalog=clinical_suspicion_catalog,
    )


@bp.route('/finalizar_consulta/<int:consulta_id>', methods=['POST'])
@login_required
def finalizar_consulta(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    if not can_act_as_veterinarian(current_user):
        flash(veterinarian_denial_message('Apenas veterinários podem finalizar consultas.'), 'danger')
        return redirect(url_for('index'))

    outcome = finalize_consulta_flow(
        consulta=consulta,
        actor_id=current_user.id,
        actor_vet_id=getattr(getattr(current_user, "veterinario", None), "id", None),
        clinic_id=current_user_clinic_id(),
    )
    if outcome.status == "blocked":
        flash(outcome.message, outcome.category)
        return redirect(url_for('consulta_direct', animal_id=consulta.animal_id, c=consulta.id))
    if consulta.status != "finalizada":
        consulta.status = "finalizada"
        consulta.finalizada_em = utcnow()
        if consulta.appointment and consulta.appointment.status != "completed":
            consulta.appointment.status = "completed"
        db.session.commit()
    if outcome.status == "completed":
        flash(outcome.message, outcome.category)
        return redirect(url_for('consulta_direct', animal_id=consulta.animal_id))

    flash(outcome.message, outcome.category)
    return render_template(
        'agendamentos/confirmar_retorno.html',
        consulta=consulta,
        form=outcome.form,
    )


@bp.route('/finalizar_consulta/<int:consulta_id>/fechar', methods=['POST'])
@login_required
def finalizar_consulta_e_fechar(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    if not can_act_as_veterinarian(current_user):
        flash(veterinarian_denial_message('Apenas veterinários podem finalizar consultas.'), 'danger')
        return redirect(url_for('index'))

    outcome = finalize_consulta_flow(
        consulta=consulta,
        actor_id=current_user.id,
        actor_vet_id=getattr(getattr(current_user, "veterinario", None), "id", None),
        clinic_id=current_user_clinic_id(),
    )
    if outcome.status == "blocked":
        flash(outcome.message, outcome.category)
        return redirect(url_for('consulta_direct', animal_id=consulta.animal_id, c=consulta.id))
    if consulta.status != "finalizada":
        consulta.status = "finalizada"
        consulta.finalizada_em = utcnow()
        if consulta.appointment and consulta.appointment.status != "completed":
            consulta.appointment.status = "completed"
        db.session.commit()
    if outcome.status == "completed":
        flash(outcome.message, outcome.category)
        if consulta.appointment:
            return redirect(url_for('appointment_close', appointment_id=consulta.appointment.id))
        return redirect(url_for('consulta_direct', animal_id=consulta.animal_id))

    flash(outcome.message, outcome.category)
    return render_template(
        'agendamentos/confirmar_retorno.html',
        consulta=consulta,
        form=outcome.form,
    )


@bp.route('/agendar_retorno/<int:consulta_id>', methods=['POST'])
@login_required
def agendar_retorno(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    if not can_act_as_veterinarian(current_user):
        abort(403)
    from models import Veterinario

    # O animal é o da consulta (já autorizada acima); animal sem clínica no
    # cadastro recebia "Selecione um animal válido para esta clínica".
    form = AppointmentForm(
        clinic_ids=consulta.clinica_id,
        tutor=consulta.animal.owner,
        fixed_animal=consulta.animal,
    )
    form.populate_animals(
        [consulta.animal],
        restrict_tutors=True,
        selected_tutor_id=getattr(consulta.animal, 'user_id', None),
        allow_all_option=False,
    )
    vets = (
        Veterinario.query.filter_by(
            clinica_id=current_user_clinic_id()
        ).all()
    )
    form.veterinario_id.choices = [(v.id, v.user.name) for v in vets]
    wants_json = (
        request.is_json
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('Accept', '')
    )
    if form.validate_on_submit():
        payload = ReturnAppointmentDTO(
            date=form.date.data,
            time=form.time.data,
            veterinarian_id=form.veterinario_id.data,
            reason=form.reason.data,
        )
        result = schedule_return_appointment(
            consulta=consulta,
            actor_id=current_user.id,
            actor_vet_id=getattr(getattr(current_user, "veterinario", None), "id", None),
            payload=payload,
        )
        if result.success:
            protocol_id = request.form.get('suggested_protocol_id', type=int)
            return_id = request.form.get('suggested_return_id', type=int)
            if protocol_id or return_id:
                log_suggestion_event(
                    consulta_id=consulta.id,
                    protocolo_id=protocol_id,
                    actor_user_id=current_user.id,
                    tipo_item='retorno',
                    acao='scheduled',
                    titulo_item='Retorno sugerido agendado',
                    justificativa=form.reason.data,
                    payload={
                        'return_id': return_id,
                        'date': form.date.data.isoformat() if form.date.data else None,
                        'time': form.time.data.isoformat() if form.time.data else None,
                    },
                )
                db.session.commit()
            if wants_json:
                return jsonify({
                    'success': True,
                    'message': result.message,
                    'category': result.category,
                    'appointment_id': getattr(result, 'appointment_id', None) or (consulta.appointment.id if consulta.appointment else None),
                }), 200
            flash(result.message, result.category)
        else:
            if wants_json:
                return jsonify({
                    'success': False,
                    'message': result.message,
                    'category': result.category or 'danger',
                }), 400
            flash(result.message, result.category)
    else:
        err_msg = 'Erro ao agendar retorno.'
        if form.errors:
            err_details = [f"{field}: {', '.join(errs)}" for field, errs in form.errors.items()]
            err_msg += f" {'; '.join(err_details)}"
        if wants_json:
            return jsonify({
                'success': False,
                'message': err_msg,
                'category': 'danger',
                'errors': form.errors,
            }), 400
        flash(err_msg, 'danger')
    return redirect(url_for('consulta_direct', animal_id=consulta.animal_id, c=consulta.id))


@bp.route('/retorno/<int:appointment_id>/start', methods=['POST'])
@login_required
def iniciar_retorno(appointment_id):
    appt = Appointment.query.get_or_404(appointment_id)
    if not can_act_as_veterinarian(current_user):
        abort(403)
    consulta = Consulta(
        animal_id=appt.animal_id,
        created_by=current_user.id,
        clinica_id=appt.clinica_id or current_user_clinic_id(),
        status='in_progress',
        retorno_de_id=appt.consulta_id,
    )
    db.session.add(consulta)
    appt.status = 'completed'
    db.session.commit()
    return redirect(url_for('consulta_direct', animal_id=consulta.animal_id))


@bp.route('/consulta/<int:consulta_id>/deletar', methods=['POST'])
@login_required
def deletar_consulta(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    animal_id = consulta.animal_id
    if not can_act_as_veterinarian(current_user):
        if request.accept_mimetypes.accept_json:
            return jsonify(success=False,
                           message=veterinarian_denial_message('Apenas veterinários podem excluir consultas.')), 403
        flash(veterinarian_denial_message('Apenas veterinários podem excluir consultas.'), 'danger')
        return redirect(url_for('index'))

    db.session.delete(consulta)
    db.session.commit()

    if request.accept_mimetypes.accept_json:
        animal = get_animal_or_404(animal_id)
        historico_html = render_template(
            'partials/historico_consultas.html',
            animal=animal,
            historico_consultas=animal.consultas
        )
        return jsonify(success=True, html=historico_html)

    flash('Consulta excluída!', 'info')
    return redirect(url_for('consulta_direct', animal_id=animal_id))


@bp.route('/imprimir_consulta/<int:consulta_id>')
@login_required
def imprimir_consulta(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    animal = consulta.animal
    owner_access = _current_user_owns_animal(animal)
    tutor = animal.owner
    veterinario = get_responsible_veterinarian(
        consulta.veterinario,
        fallback=pessoa_no_documento(current_user) if can_act_as_veterinarian(current_user) else None,
    )
    clinica = consulta.clinica or (
        veterinario.veterinario.clinica if veterinario and getattr(veterinario, "veterinario", None) else None
    )

    if request.args.get('pdf') in ('inline', 'download'):
        from services.consulta_pdf import gerar_pdf_consulta

        pdf = gerar_pdf_consulta(
            consulta=consulta, animal=animal, tutor=tutor, clinica=clinica,
            veterinario=veterinario, printing_user=pessoa_no_documento(current_user),
            printed_at=datetime.now(BR_TZ),
        )
        response = current_app.response_class(pdf, mimetype='application/pdf')
        disposition = 'inline' if request.args['pdf'] == 'inline' else 'attachment'
        response.headers['Content-Disposition'] = f'{disposition}; filename="consulta-{consulta.id}.pdf"'
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    return render_template(
        'orcamentos/imprimir_consulta.html',
        consulta=consulta,
        animal=animal,
        tutor=tutor,
        clinica=clinica,
        veterinario=veterinario,
        printing_user=pessoa_no_documento(current_user),
        printed_at=datetime.now(BR_TZ),
        return_url=url_for('ficha_animal', animal_id=animal.id) if owner_access else url_for('consulta_direct', animal_id=animal.id),
    )


@bp.route('/update_consulta/<int:consulta_id>', methods=['POST'])
@login_required
def update_consulta(consulta_id):
    consulta = get_consulta_or_404(consulta_id)

    wants_json = 'application/json' in request.headers.get('Accept', '')

    if not can_act_as_veterinarian(current_user):
        message = veterinarian_denial_message('Apenas veterinários podem editar a consulta.')
        flash(message, 'danger')
        if wants_json:
            return jsonify(success=False, message=message, category='danger'), 403
        return redirect(url_for('index'))

    # Ensure consulta has a clinic_id for proper isolation
    if not consulta.clinica_id:
        clinic_id = current_user_clinic_id()
        if clinic_id:
            consulta.clinica_id = clinic_id
        else:
            message = 'Consulta sem clínica associada. Verifique seu cadastro.'
            flash(message, 'danger')
            if wants_json:
                return jsonify(success=False, message=message, category='danger'), 400
            return redirect(url_for('index'))

    # Atualiza os campos
    consulta.queixa_principal = request.form.get('queixa_principal')
    consulta.historico_clinico = request.form.get('historico_clinico')
    consulta.exame_fisico = request.form.get('exame_fisico')
    consulta.suspeita_clinica = request.form.get('suspeita_clinica')
    consulta.conduta = request.form.get('conduta')

    # Se estiver editando uma consulta antiga
    if request.args.get('edit') == '1':
        db.session.commit()
        message = 'Consulta atualizada com sucesso!'
        flash(message, 'success')

    else:
        # Salva, finaliza e cria nova automaticamente
        consulta.status = 'finalizada'
        consulta.finalizada_em = utcnow()
        appointment = consulta.appointment
        if appointment and appointment.status != 'completed':
            appointment.status = 'completed'
        db.session.commit()

        nova = Consulta(
            animal_id=consulta.animal_id,
            created_by=current_user.id,
            clinica_id=consulta.clinica_id,
            status='in_progress'
        )
        db.session.add(nova)
        db.session.commit()

        message = 'Consulta salva e movida para o histórico!'
        flash(message, 'success')

    if wants_json:
        historico = (
            Consulta.query
            .filter_by(
                animal_id=consulta.animal_id,
                status='finalizada',
                clinica_id=consulta.clinica_id,
            )
            .order_by(Consulta.created_at.desc())
            .all()
        )
        html = render_template(
            'partials/historico_consultas.html',
            animal=consulta.animal,
            historico_consultas=historico,
        )
        appointments_html = None
        if consulta.appointment and consulta.clinica_id:
            clinic_appointments = (
                Appointment.query
                .filter_by(clinica_id=consulta.clinica_id)
                .order_by(Appointment.scheduled_at)
                .all()
            )
            appointments_grouped = group_appointments_by_day(clinic_appointments)
            appointments_html = render_template(
                'partials/appointments_table.html',
                appointments_grouped=appointments_grouped,
            )
        return jsonify(
            success=True,
            message=message,
            category='success',
            html=html,
            appointments_html=appointments_html,
        )

    return redirect(url_for('consulta_direct', animal_id=consulta.animal_id))


@bp.route('/consulta/<int:consulta_id>/prescricao', methods=['POST'])
@login_required
def criar_prescricao(consulta_id):
    consulta = get_consulta_or_404(consulta_id)

    if not can_act_as_veterinarian(current_user):
        flash(veterinarian_denial_message('Apenas veterinários podem adicionar prescrições.'), 'danger')
        return redirect(_sanitize_login_next_url(request.referrer, fallback=url_for('index')))

    medicamento = request.form.get('medicamento')
    dosagem = request.form.get('dosagem')
    frequencia = request.form.get('frequencia')
    duracao = request.form.get('duracao')
    observacoes = request.form.get('observacoes')

    # Se houver campos estruturados (dose, frequência ou duração),
    # ignoramos o campo de texto livre para evitar salvar ambos
    if dosagem or frequencia or duracao:
        observacoes = None
    # Caso contrário, se apenas o texto livre foi preenchido, os
    # campos estruturados não devem ser persistidos
    elif observacoes:
        dosagem = frequencia = duracao = None

    if not medicamento:
        flash('É necessário informar o nome do medicamento.', 'warning')
        return redirect(_sanitize_login_next_url(request.referrer, fallback=url_for('consulta_direct', animal_id=consulta.animal_id)))

    # Rota antiga (sem tela que a use): grava no mesmo formato da prescrição
    # atual, em bloco, em vez de usar um campo ``consulta_id`` que não existe.
    clinic_id = (
        consulta.clinica_id
        or current_user_clinic_id()
        or getattr(consulta.animal, 'clinica_id', None)
    )
    if not clinic_id:
        flash('Consulta sem clínica definida.', 'warning')
        return redirect(_sanitize_login_next_url(request.referrer, fallback=url_for('consulta_direct', animal_id=consulta.animal_id)))
    ensure_clinic_access(clinic_id)
    bloco = BlocoPrescricao(animal_id=consulta.animal_id, clinica_id=clinic_id)
    bloco.saved_by = current_user
    bloco.saved_by_id = current_user.id
    db.session.add(bloco)
    db.session.flush()
    nova_prescricao = Prescricao(
        animal_id=consulta.animal_id,
        bloco_id=bloco.id,
        medicamento=medicamento,
        dosagem=dosagem,
        frequencia=frequencia,
        duracao=duracao,
        observacoes=observacoes
    )

    db.session.add(nova_prescricao)
    db.session.commit()

    flash('Prescrição adicionada com sucesso!', 'success')
    # criar_prescricao
    return redirect(url_for('consulta_qr', animal_id=Consulta.query.get(consulta_id).animal_id))


@bp.route('/prescricao/<int:prescricao_id>/deletar', methods=['POST'])
@login_required
def deletar_prescricao(prescricao_id):
    prescricao = Prescricao.query.get_or_404(prescricao_id)
    clinic_id = None
    if getattr(prescricao, 'bloco', None):
        clinic_id = prescricao.bloco.clinica_id
    if not clinic_id and prescricao.animal:
        clinic_id = prescricao.animal.clinica_id
    ensure_clinic_access(clinic_id)
    animal_id = prescricao.animal_id

    if not can_act_as_veterinarian(current_user):
        flash(veterinarian_denial_message('Apenas veterinários podem excluir prescrições.'), 'danger')
        return redirect(_sanitize_login_next_url(request.referrer, fallback=url_for('index')))

    db.session.delete(prescricao)
    db.session.commit()
    flash('Prescrição removida com sucesso!', 'info')
    return redirect(url_for('consulta_qr', animal_id=animal_id))


@bp.route("/medicamento", methods=["POST"])
@login_required
def criar_medicamento():
    data = request.get_json(silent=True) or {}
    nome = (data.get("nome") or "").strip()

    if not nome:
        return jsonify({"success": False, "message": "Nome é obrigatório"}), 400

    try:
        novo = Medicamento(
            nome=nome,
            principio_ativo=(data.get("principio_ativo") or "").strip() or None,
            classificacao=(data.get("classificacao") or "").strip() or None,
            via_administracao=(data.get("via_administracao") or "").strip() or None,
            dosagem_recomendada=(data.get("dosagem_recomendada") or "").strip() or None,
            frequencia=(data.get("frequencia") or "").strip() or None,
            duracao_tratamento=(data.get("duracao_tratamento") or "").strip() or None,
            observacoes=(data.get("observacoes") or "").strip() or None,
            bula=(data.get("bula") or "").strip() or None,
            created_by=current_user.id,
        )
        db.session.add(novo)
        db.session.commit()
        _clear_medication_search_cache()
        return jsonify({
            "success": True,
            "id": novo.id,
            "nome": novo.nome,
            "classificacao": novo.classificacao,
            "principio_ativo": novo.principio_ativo,
            "via_administracao": novo.via_administracao,
            "dosagem_recomendada": novo.dosagem_recomendada,
            "frequencia": novo.frequencia,
            "duracao_tratamento": novo.duracao_tratamento,
            "observacoes": novo.observacoes,
            "bula": novo.bula,
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({"success": False, "message": str(e)}), 500


@bp.route("/medicamento/<int:med_id>", methods=["PUT", "DELETE"])
@login_required
def alterar_medicamento(med_id):
    medicamento = Medicamento.query.get_or_404(med_id)
    if medicamento.created_by != current_user.id and getattr(current_user, 'role', '') != 'admin':
        return jsonify({"success": False, "message": "Permissão negada"}), 403

    if request.method == "DELETE":
        db.session.delete(medicamento)
        db.session.commit()
        _clear_medication_search_cache()
        return jsonify({"success": True})

    data = request.get_json(silent=True) or {}
    campos = {
        "nome": "nome",
        "principio_ativo": "principio_ativo",
        "classificacao": "classificacao",
        "via_administracao": "via_administracao",
        "dosagem_recomendada": "dosagem_recomendada",
        "frequencia": "frequencia",
        "duracao_tratamento": "duracao_tratamento",
        "observacoes": "observacoes",
        "bula": "bula",
    }
    for key, attr in campos.items():
        if key in data:
            val = (data.get(key) or "").strip()
            setattr(medicamento, attr, val or None)

    db.session.commit()
    _clear_medication_search_cache()
    return jsonify({"success": True})


def _parse_concentracao_string(concentracao_str: str):
    if not concentracao_str:
        return None, None
    texto = concentracao_str.strip()

    # Pre-compiled regexes avoid parsing pattern strings on every invocation (~33% speedup)
    # Ex: 250 mg / 5 mL or 250 mg/5ml -> 50 mg/ml
    m = _RE_CONCENTRACAO_RATIO.search(texto)
    if m:
        num_m = float(m.group(1).replace(',', '.'))
        un_m = m.group(2).lower()
        vol_m = float(m.group(3).replace(',', '.')) or 1.0
        val = num_m / vol_m
        return round(val, 4), f"{un_m}/ml"

    # Ex: 50 mg/mL, 100 mcg/ml, 5 %
    m = _RE_CONCENTRACAO_COMPOUND.search(texto)
    if m:
        val = float(m.group(1).replace(',', '.'))
        return val, m.group(2).lower()

    # Ex: 500 mg, 10 mg, 0.5 g, 200 mcg, 5000 UI
    m = _RE_CONCENTRACAO_SINGLE.search(texto)
    if m:
        val = float(m.group(1).replace(',', '.'))
        return val, m.group(2).lower()

    # Just number
    m = _RE_CONCENTRACAO_NUMERIC.search(texto)
    if m:
        return float(m.group(1).replace(',', '.')), 'mg'

    return None, None


@bp.route("/apresentacao_medicamento", methods=["POST"])
@login_required
def criar_apresentacao_medicamento():
    data = request.get_json(silent=True) or {}
    medicamento_id = data.get("medicamento_id")
    forma = (data.get("forma") or "").strip()
    concentracao = (data.get("concentracao") or "").strip()

    if not medicamento_id or not forma or not concentracao:
        return jsonify({"success": False, "message": "Forma e concentração são obrigatórias"}), 400

    try:
        med_id = int(medicamento_id)
        med = Medicamento.query.get_or_404(med_id)

        fabricante = (data.get("fabricante") or "").strip() or None
        nome_comercial = (data.get("nome_comercial") or "").strip() or None
        nome_variante = (data.get("nome_variante") or "").strip() or None

        concentracao_valor = data.get("concentracao_valor")
        concentracao_unidade = data.get("concentracao_unidade")

        if concentracao_valor is not None and str(concentracao_valor).strip():
            try:
                concentracao_valor = float(concentracao_valor)
            except (ValueError, TypeError):
                concentracao_valor = None
        else:
            concentracao_valor = None

        if not concentracao_valor:
            parsed_val, parsed_un = _parse_concentracao_string(concentracao)
            if parsed_val is not None:
                concentracao_valor = parsed_val
                concentracao_unidade = concentracao_unidade or parsed_un

        volume_valor = data.get("volume_valor")
        if volume_valor is not None and str(volume_valor).strip():
            try:
                volume_valor = float(volume_valor)
            except (ValueError, TypeError):
                volume_valor = None
        else:
            volume_valor = None

        volume_unidade = (data.get("volume_unidade") or "").strip() or None

        apresentacao = ApresentacaoMedicamento(
            medicamento_id=med.id,
            forma=forma,
            concentracao=concentracao,
            fabricante=fabricante,
            nome_comercial=nome_comercial,
            nome_variante=nome_variante,
            concentracao_valor=concentracao_valor,
            concentracao_unidade=concentracao_unidade,
            volume_valor=volume_valor,
            volume_unidade=volume_unidade,
        )
        db.session.add(apresentacao)
        db.session.commit()
        _clear_medication_search_cache()

        from services.bulario import listar_apresentacoes_medicamento
        # Cadastrada a partir de um produto comercial, a apresentação fica
        # presa a ele (nome_comercial) e a lista devolvida é a do produto.
        apresentacoes_atualizadas = listar_apresentacoes_medicamento(
            med,
            nome_comercial_filtro=nome_comercial,
        )

        return jsonify({
            "success": True,
            "id": apresentacao.id,
            "forma": apresentacao.forma,
            "concentracao": apresentacao.concentracao,
            "fabricante": apresentacao.fabricante,
            "apresentacoes": apresentacoes_atualizadas,
            "message": f"Apresentação {apresentacao.forma} ({apresentacao.concentracao}) adicionada com sucesso!",
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({"success": False, "message": str(e)}), 500


@bp.route("/medicamento/<int:med_id>/detalhe")
def detalhe_medicamento_busca(med_id):
    med = (
        Medicamento.query
        .options(
            selectinload(Medicamento.doses),
            selectinload(Medicamento.apresentacoes),
        )
        .get_or_404(med_id)
    )
    nome_exibicao = (request.args.get("nome_exibicao") or "").strip() or None
    nome_comercial_filtro = (request.args.get("nome_comercial_filtro") or "").strip() or None

    from services.bulario import serializar_medicamento_busca

    return jsonify(
        serializar_medicamento_busca(
            med,
            nome_exibicao=nome_exibicao,
            nome_comercial_filtro=nome_comercial_filtro,
        )
    )


@bp.route("/buscar_medicamentos")
def buscar_medicamentos():
    q = (request.args.get("q") or "").strip()
    limit = request.args.get("limit", 25, type=int) or 25
    limit = min(max(limit, 1), 35)

    if len(q) < 2:
        return jsonify([])

    q_lower = q.lower()
    if q_lower.isascii():
        q_raw_norm = q_lower
    else:
        q_raw_norm = unicodedata.normalize("NFKD", q_lower)
        q_raw_norm = "".join([c for c in q_raw_norm if not unicodedata.combining(c)])

    q_corrigido = _normalizar_termo_farmaceutico(q_raw_norm)
    q_norm = q_raw_norm

    termos_busca = [q_norm]
    if q_corrigido != q_norm:
        termos_busca.append(q_corrigido)

    tokens_raw = [
        token
        for token in _RE_TOKENS_BUSCA.findall(q_norm)
        if token not in {"com", "para", "por", "uso", "mg", "ml"}
    ]
    tokens_corrigidos = [
        token
        for token in _RE_TOKENS_BUSCA.findall(q_corrigido)
        if token not in {"com", "para", "por", "uso", "mg", "ml"}
    ]
    tokens_busca = list(dict.fromkeys(tokens_corrigidos or tokens_raw))

    from services.species_ranking import (
        resolver_species_scope_do_animal,
        ordenar_por_species_scope,
    )
    scope_alvo = resolver_species_scope_do_animal(request.args.get("animal_id"))
    cache_key = (q_norm, q_corrigido, tuple(tokens_busca), scope_alvo or "", limit)
    cached = _get_medication_search_cache(cache_key)
    if cached is not None:
        return jsonify(cached)

    # 1. Fast Path indexado (0.2ms no PostgreSQL): busca direta por nome e princípio ativo
    filtros_fast = []
    for termo in termos_busca:
        like = f"%{termo}%"
        filtros_fast.extend([
            Medicamento.nome.ilike(like),
            Medicamento.principio_ativo.ilike(like),
        ])
    # Combinar as palavras antes do limite evita perder o medicamento entre
    # dezenas de resultados que correspondem apenas a "shampoo", por exemplo.
    if tokens_busca:
        filtros_fast.append(and_(*[
            or_(
                Medicamento.nome.ilike(f"%{token}%"),
                Medicamento.principio_ativo.ilike(f"%{token}%"),
            )
            for token in tokens_busca
        ]))

    med_options = (
        load_only(
            Medicamento.id,
            Medicamento.nome,
            Medicamento.principio_ativo,
            Medicamento.classificacao,
            Medicamento.via_administracao,
            Medicamento.dosagem_recomendada,
            Medicamento.frequencia,
            Medicamento.duracao_tratamento,
            Medicamento.conteudo_estruturado,
            Medicamento.species_scope,
        ),
        selectinload(Medicamento.doses).load_only(
            DoseMedicamento.id,
            DoseMedicamento.medicamento_id,
        ),
        selectinload(Medicamento.apresentacoes).load_only(
            ApresentacaoMedicamento.id,
            ApresentacaoMedicamento.medicamento_id,
        ),
    )

    resultados = (
        Medicamento.query
        .options(*med_options)
        .filter(or_(*filtros_fast))
        .order_by(Medicamento.nome)
        .limit(60)
        .all()
    )

    # 2. Consultas compostas também verificam marcas estruturadas, mesmo quando
    # já há vários registros diretos; o shampoo pode existir só como produto.
    # A aproximação pg_trgm continua disponível quando não houver resultado.
    if len(resultados) < 15 or len(tokens_busca) > 1:
        ids_vistos = {m.id for m in resultados}
        filtros_extra = []
        for termo in termos_busca:
            filtros_extra.append(cast(Medicamento.conteudo_estruturado, Text).ilike(f"%{termo}%"))
        if tokens_busca:
            filtros_extra.append(and_(*[
                or_(
                    Medicamento.nome.ilike(f"%{token}%"),
                    Medicamento.principio_ativo.ilike(f"%{token}%"),
                    cast(Medicamento.conteudo_estruturado, Text).ilike(f"%{token}%"),
                )
                for token in tokens_busca
            ]))

        try:
            bind = db.session.get_bind() if hasattr(db.session, "get_bind") else db.session.bind
            is_pg = bool(bind and bind.dialect.name == "postgresql")
        except Exception:
            is_pg = False

        if is_pg and not resultados:
            for termo in termos_busca:
                if len(termo) >= 3:
                    filtros_extra.extend([
                        Medicamento.nome.op("%")(termo),
                        Medicamento.principio_ativo.op("%")(termo),
                    ])

        if filtros_extra:
            q_extra = Medicamento.query.options(*med_options).filter(or_(*filtros_extra))
            if ids_vistos:
                q_extra = q_extra.filter(Medicamento.id.notin_(ids_vistos))
            extras = q_extra.order_by(Medicamento.nome).limit(40).all()
            resultados.extend(extras)

    # Filtrar entradas "orphan": sem principio_ativo E sem doses, quando já existe
    # uma entrada canônica melhor no pool de resultados.
    principios_com_doses = {
        m.principio_ativo.lower()
        for m in resultados
        if m.principio_ativo and m.doses
    }
    filtrados_base = []
    for m in resultados:
        if not m.principio_ativo and not m.doses and principios_com_doses:
            if any(pa in m.nome.lower() for pa in principios_com_doses):
                continue
        filtrados_base.append(m)

    from services.bulario import serializar_medicamento_autocomplete

    # Desempacotar tanto os registros canônicos quanto os produtos comerciais do VetSmart
    candidatos = []
    nomes_vistos = set()

    for m in filtrados_base:
        m_nome_norm = _normalizar_termo_farmaceutico(m.nome)
        m_pa_norm = _normalizar_termo_farmaceutico(m.principio_ativo or "")

        match_canonico = (
            any(t in m_nome_norm for t in termos_busca)
            or any(t in m_pa_norm for t in termos_busca)
            or bool(tokens_busca and all(t in f"{m_nome_norm} {m_pa_norm}" for t in tokens_busca))
        )

        # 1. Registro canônico / princípio ativo
        if match_canonico or not m.conteudo_estruturado:
            canonico_item = serializar_medicamento_autocomplete(
                m,
                tipo_item="principio_ativo",
            )
            key = (m.id, canonico_item["nome_exibicao_busca"].strip().lower())
            if key not in nomes_vistos:
                nomes_vistos.add(key)
                candidatos.append((canonico_item, "canonico", match_canonico))

        # 2. Produtos comerciais estruturados do VetSmart
        conteudo = getattr(m, "conteudo_estruturado", None) or {}
        produtos_vetsmart = conteudo.get("produtos_vetsmart") if isinstance(conteudo, dict) else []
        if isinstance(produtos_vetsmart, list):
            for prod in produtos_vetsmart:
                if not isinstance(prod, dict):
                    continue
                prod_nome = (prod.get("nome") or "").strip()
                if not prod_nome:
                    continue

                prod_fab = (prod.get("fabricante") or "").strip() or None
                prod_class = (prod.get("classificacao") or "").strip() or m.classificacao
                prod_pa = (prod.get("principio_ativo") or "").strip() or m.principio_ativo or m.nome
                prod_esp = prod.get("especies") or m.species_scope

                p_nome_norm = _normalizar_termo_farmaceutico(prod_nome)
                p_fab_norm = _normalizar_termo_farmaceutico(prod_fab or "")
                p_pa_norm = _normalizar_termo_farmaceutico(prod_pa or "")

                # Se for exatamente o mesmo nome do medicamento e sem fabricante específico, evita duplicar o canônico
                if p_nome_norm == m_nome_norm and not prod_fab:
                    continue

                prod_direto_match = (
                    any(t in p_nome_norm for t in termos_busca)
                    or (prod_fab and any(t in p_fab_norm for t in termos_busca))
                    or bool(tokens_busca and all(t in f"{p_nome_norm} {p_fab_norm} {p_pa_norm}" for t in tokens_busca))
                )

                if match_canonico or prod_direto_match:
                    prod_apresentacoes = prod.get("apresentacoes") or []
                    prod_doses = prod.get("doses") or []
                    prod_item = {
                        "id": m.id,
                        "nome": m.nome,
                        "nome_exibicao_busca": prod_nome,
                        "nome_comercial_filtro": prod_nome,
                        "tipo_item": "comercial",
                        "produto_match_nome": prod_nome,
                        "produto_match_fabricante": prod_fab,
                        "produto_match_vetsmart_id": prod.get("vetsmart_produto_id"),
                        "classificacao": prod_class,
                        "principio_ativo": prod_pa,
                        "fabricante": prod_fab,
                        "especies": prod_esp,
                        "via_administracao": prod.get("via_administracao") or m.via_administracao,
                        "dosagem_recomendada": prod.get("dosagem_recomendada") or m.dosagem_recomendada,
                        "frequencia": prod.get("frequencia") or m.frequencia,
                        "duracao_tratamento": prod.get("duracao_tratamento") or m.duracao_tratamento,
                        "tem_doses": bool(prod_doses or m.doses),
                        "tem_apresentacoes": bool(prod_apresentacoes or m.apresentacoes),
                        "apresentacoes_count": len(prod_apresentacoes) if prod_apresentacoes else len(m.apresentacoes or []),
                    }
                    key = (m.id, prod_nome.lower())
                    if key not in nomes_vistos:
                        nomes_vistos.add(key)
                        candidatos.append((prod_item, "comercial", prod_direto_match))

    def _score_candidato(entry):
        item, origem, direto_match = entry
        nome_visivel = _normalizar_termo_farmaceutico(item.get("nome_exibicao_busca") or item.get("nome") or "")
        pa_item = _normalizar_termo_farmaceutico(item.get("principio_ativo") or "")
        fab_item = _normalizar_termo_farmaceutico(item.get("fabricante") or item.get("produto_match_fabricante") or "")
        is_comercial = (origem == "comercial")

        score = 0

        # Match no nome visível
        if any(nome_visivel == t for t in termos_busca):
            score += 1200
        elif any(nome_visivel.startswith(t) for t in termos_busca):
            score += 700
        elif any(t in nome_visivel for t in termos_busca):
            score += 350

        # Match no princípio ativo
        if any(pa_item == t for t in termos_busca):
            score += 500
        elif any(pa_item.startswith(t) for t in termos_busca):
            score += 300
        elif any(t in pa_item for t in termos_busca):
            score += 150

        # Match em tokens
        if tokens_busca:
            tokens_em_nome = sum(1 for t in tokens_busca if t in nome_visivel)
            tokens_em_pa = sum(1 for t in tokens_busca if t in pa_item)
            score += (tokens_em_nome * 100) + (tokens_em_pa * 40)
            if all(t in nome_visivel for t in tokens_busca):
                score += 250

        # Match em fabricante
        if fab_item and any(t in fab_item for t in termos_busca):
            score += 400

        # Quando a busca é pelo princípio ativo (ex: 'amoxicilina' ou 'sulfadiazina'):
        # O registro canônico cadastrado tem prioridade (+200) sobre os produtos comerciais derivados,
        # para que o usuário veja o princípio ativo base no topo e logo abaixo as marcas comerciais.
        if not is_comercial and any(nome_visivel.startswith(t) or pa_item.startswith(t) for t in termos_busca):
            score += 200
        elif not is_comercial and any(t in nome_visivel or t in pa_item for t in termos_busca):
            score += 100

        # Se for produto comercial e teve match específico no nome do produto ou laboratório
        if is_comercial and any(t in nome_visivel or (fab_item and t in fab_item) for t in termos_busca):
            # Se o match no produto comercial é de algo que NÃO está no nome canônico (ex: marca específica)
            m_nome_base = _normalizar_termo_farmaceutico(item.get("nome") or "")
            if any(t in nome_visivel and t not in m_nome_base for t in termos_busca) or (fab_item and any(t in fab_item for t in termos_busca)):
                score += 300

        # Doses estruturadas e apresentações
        if item.get("tem_doses"):
            score += 30
        if item.get("tem_apresentacoes"):
            score += 20

        # Compatibilidade com espécie do animal sob consulta
        if scope_alvo:
            esp = str(item.get("especies") or "").lower()
            if scope_alvo in esp or (scope_alvo == "caes" and "cão" in esp) or (scope_alvo == "gatos" and "gato" in esp):
                score += 60

        return score

    # "Vermivet Filhote, frasco (20 mL), com seringa dosadora" é um cadastro
    # solto, criado do texto de uma receita antiga: sem princípio ativo, sem
    # dose e sem apresentação. Quando o produto de verdade ("Vermivet
    # Filhote") está na lista, o eco só confunde — escolhê-lo dá uma
    # prescrição sem nada do bulário.
    nomes_de_produto = {
        _normalizar_termo_farmaceutico(item.get("nome_exibicao_busca") or "")
        for item, origem, _direto in candidatos
        if origem == "comercial"
    }
    nomes_de_produto.discard("")

    def _eh_eco_de_produto(item, origem):
        if origem != "canonico":
            return False
        if item.get("principio_ativo") or item.get("tem_doses") or item.get("tem_apresentacoes"):
            return False
        nome = _normalizar_termo_farmaceutico(item.get("nome") or "")
        return any(
            nome.startswith(produto)
            and len(nome) > len(produto)
            and not nome[len(produto)].isalnum()
            for produto in nomes_de_produto
        )

    candidatos = [entry for entry in candidatos if not _eh_eco_de_produto(entry[0], entry[1])]

    # Cada opção deve corresponder à consulta inteira. Um produto dentro de um
    # catálogo misto não herda palavras presentes apenas em outros produtos.
    if len(tokens_busca) > 1:
        candidatos = [
            entry for entry in candidatos
            if all(
                token in _normalizar_termo_farmaceutico(" ".join([
                    entry[0].get("nome_exibicao_busca") or entry[0].get("nome") or "",
                    entry[0].get("principio_ativo") or "",
                    entry[0].get("fabricante") or entry[0].get("produto_match_fabricante") or "",
                ]))
                for token in tokens_busca
            )
        ]

    candidatos.sort(key=_score_candidato, reverse=True)

    saida = [item for (item, origem, direto_match) in candidatos[:limit]]
    return jsonify(_set_medication_search_cache(cache_key, saida))


@bp.route("/buscar_apresentacoes")
def buscar_apresentacoes():
    try:
        medicamento_id = request.args.get("medicamento_id")
        q = (request.args.get("q") or "").strip()

        if not medicamento_id or not medicamento_id.isdigit():
            return jsonify([])

        # Log for debugging
        print(f"Searching for presentations of medicamento_id={medicamento_id}, query='{q}'")

        apresentacoes = (
            ApresentacaoMedicamento.query
            .filter(
                ApresentacaoMedicamento.medicamento_id == int(medicamento_id),
                (ApresentacaoMedicamento.forma.ilike(f"%{q}%")) |
                (ApresentacaoMedicamento.concentracao.ilike(f"%{q}%"))
            )
            .all()
        )

        return jsonify([
            {"forma": a.forma, "concentracao": a.concentracao}
            for a in apresentacoes
        ])

    except Exception as e:
        print(f"[ERROR] /buscar_apresentacoes: {str(e)}")
        return jsonify({"error": str(e)}), 500


@bp.route("/medicamentos_favoritos", methods=["GET"])
@login_required
def listar_medicamentos_favoritos():
    """Retorna os medicamentos favoritados pelo veterinário logado."""
    from models.base import MedicamentoFavorito
    favs = (
        MedicamentoFavorito.query
        .filter_by(user_id=current_user.id)
        .order_by(MedicamentoFavorito.criado_em.desc())
        .all()
    )
    med_ids = [f.medicamento_id for f in favs]
    meds = {}
    if med_ids:
        meds = {
            med.id: med
            for med in (
                Medicamento.query
                .options(
                    selectinload(Medicamento.doses).load_only(
                        DoseMedicamento.id,
                        DoseMedicamento.medicamento_id,
                    ),
                    selectinload(Medicamento.apresentacoes).load_only(
                        ApresentacaoMedicamento.id,
                        ApresentacaoMedicamento.medicamento_id,
                    ),
                )
                .filter(Medicamento.id.in_(med_ids))
                .all()
            )
        }
    from services.bulario import serializar_medicamento_autocomplete
    resultado = []
    for f in favs:
        med = meds.get(f.medicamento_id)
        if med:
            entry = serializar_medicamento_autocomplete(med)
            entry["favorito"] = True
            resultado.append(entry)
    return jsonify(resultado)


@bp.route("/medicamentos_favoritos/<int:med_id>", methods=["POST", "DELETE"])
@login_required
def toggle_medicamento_favorito(med_id):
    """Adiciona (POST) ou remove (DELETE) um medicamento dos favoritos."""
    from models.base import MedicamentoFavorito
    from sqlalchemy.exc import IntegrityError

    med = Medicamento.query.get_or_404(med_id)

    if request.method == "POST":
        try:
            fav = MedicamentoFavorito(user_id=current_user.id, medicamento_id=med_id)
            db.session.add(fav)
            db.session.commit()
            return jsonify({"favorito": True, "id": med_id})
        except IntegrityError:
            db.session.rollback()
            return jsonify({"favorito": True, "id": med_id})  # já era favorito
    else:  # DELETE
        MedicamentoFavorito.query.filter_by(
            user_id=current_user.id, medicamento_id=med_id
        ).delete()
        db.session.commit()
        return jsonify({"favorito": False, "id": med_id})


@bp.route("/medicamentos_frequentes")
@login_required
def medicamentos_frequentes():
    """Retorna os medicamentos mais prescritos pelo veterinário logado.

    Usa prescricao_alias_medicamento como cache. Nomes não resolvidos passam por
    5 estratégias de matching (exato → normalizado → prefixo → variante → substring)
    e o resultado é persistido para requisições futuras.
    """
    try:
        from sqlalchemy import text as sql_text
        from services.prescricao_alias import resolver_e_persistir
        from services.bulario import serializar_medicamento_autocomplete

        rows = db.session.execute(sql_text("""
            SELECT p.medicamento, COUNT(*) AS total
            FROM prescricao p
            JOIN bloco_prescricao bp ON bp.id = p.bloco_id
            WHERE bp.saved_by_id = :uid
            GROUP BY p.medicamento
            ORDER BY total DESC
            LIMIT 40
        """), {"uid": current_user.id}).fetchall()

        saida = []
        ids_incluidos = set()
        nomes_vistos = set()

        for nome_prescrito, total in rows:
            nome_key = nome_prescrito.strip().lower()
            if nome_key in nomes_vistos:
                continue

            med_id = resolver_e_persistir(nome_prescrito, db.session, db)

            if med_id:
                if med_id in ids_incluidos:
                    nomes_vistos.add(nome_key)
                    continue
                med = (
                    Medicamento.query
                    .options(
                        selectinload(Medicamento.doses).load_only(
                            DoseMedicamento.id,
                            DoseMedicamento.medicamento_id,
                        ),
                        selectinload(Medicamento.apresentacoes).load_only(
                            ApresentacaoMedicamento.id,
                            ApresentacaoMedicamento.medicamento_id,
                        ),
                    )
                    .get(med_id)
                )
                if med:
                    entry = serializar_medicamento_autocomplete(med)
                    entry["total_prescricoes"] = total
                    entry["nome_prescrito_original"] = nome_prescrito
                    saida.append(entry)
                    ids_incluidos.add(med_id)
            else:
                saida.append({"id": None, "nome": nome_prescrito, "total_prescricoes": total})

            nomes_vistos.add(nome_key)
            if len(saida) >= 12:
                break

        return jsonify(saida)
    except Exception as e:
        print(f"[ERROR] /medicamentos_frequentes: {e}")
        import traceback; traceback.print_exc()
        return jsonify([])


@bp.route('/consulta/<int:consulta_id>/historico_prescricoes', methods=['GET'])
@login_required
def historico_prescricoes_partial(consulta_id):
    consulta = get_consulta_or_404(consulta_id)

    clinic_id = (
        consulta.clinica_id
        or current_user_clinic_id()
        or getattr(consulta.animal, 'clinica_id', None)
    )

    if not clinic_id:
        return jsonify({'success': False, 'message': 'Consulta sem clínica definida.'}), 400

    ensure_clinic_access(clinic_id)

    historico_html = _render_prescricao_history(consulta.animal, clinic_id)
    return jsonify({'success': True, 'html': historico_html})


@bp.route('/animal/<int:animal_id>/historico_exames', methods=['GET'])
@login_required
def historico_exames_partial(animal_id):
    animal = get_animal_or_404(animal_id)
    clinic_id = request.args.get('clinica_id', type=int) or getattr(animal, 'clinica_id', None) or current_user_clinic_id()

    if clinic_id:
        ensure_clinic_access(clinic_id)

    historico_html = render_template(
        'partials/historico_exames.html',
        animal=animal,
        clinic_scope_id=clinic_id,
    )
    return jsonify({'success': True, 'html': historico_html})


@bp.route('/animal/<int:animal_id>/historico_prescricoes', methods=['GET'])
@login_required
def recarregar_historico_prescricoes_ajax(animal_id):
    """Load prescription history for an animal by animal_id and clinic_id."""
    animal = get_animal_or_404(animal_id)
    clinic_id = request.args.get('clinic_id', type=int) or getattr(animal, 'clinica_id', None) or current_user_clinic_id()

    if clinic_id:
        ensure_clinic_access(clinic_id)

    historico_html = _render_prescricao_history(animal, clinic_id)
    return jsonify({'success': True, 'html': historico_html})


@bp.route('/consulta/<int:consulta_id>/prescricao/lote', methods=['POST'])
@login_required
def salvar_prescricoes_lote(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    data = request.get_json(silent=True) or {}
    novas_prescricoes = data.get('prescricoes', [])

    for item in novas_prescricoes:
        nova = Prescricao(
            animal_id=consulta.animal_id,
            medicamento=item.get('nome'),
            dosagem=item.get('dosagem'),
            frequencia=item.get('frequencia'),
            duracao=item.get('duracao'),
            observacoes=item.get('observacoes')
        )
        db.session.add(nova)

    db.session.commit()

    historico_html = _render_prescricao_history(consulta.animal, consulta.clinica_id)
    return jsonify({'status': 'ok', 'historico_html': historico_html})


def _campos_item_prescricao(item):
    """Campos de um medicamento do bloco: estruturado OU texto livre, nunca os dois."""
    dosagem = item.get('dosagem')
    frequencia = item.get('frequencia')
    duracao = item.get('duracao')
    observacoes = item.get('observacoes')

    # Se qualquer campo estruturado estiver presente, descartamos o texto livre
    if dosagem or frequencia or duracao:
        observacoes = None
    # Caso contrário, usamos apenas o texto livre e ignoramos os outros
    elif observacoes:
        dosagem = frequencia = duracao = None

    return {
        'medicamento': item.get('medicamento'),
        'dosagem': dosagem,
        'frequencia': frequencia,
        'duracao': duracao,
        'observacoes': observacoes,
    }


@bp.route('/consulta/<int:consulta_id>/bloco_prescricao', methods=['POST'])
@login_required
def salvar_bloco_prescricao(consulta_id):
    consulta = get_consulta_or_404(consulta_id)

    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem prescrever.')}), 403

    dados = request.get_json(silent=True) or {}
    lista_prescricoes = dados.get('prescricoes') or []
    instrucoes = _normalizar_instrucoes_prescricao(dados.get('instrucoes_gerais'))
    instrucoes_texto = instrucoes

    if not lista_prescricoes and not instrucoes_texto.strip():
        return jsonify({'success': False, 'message': 'Informe ao menos uma prescrição ou instruções gerais.'}), 400

    clinic_id = (
        consulta.clinica_id
        or current_user_clinic_id()
        or getattr(consulta.animal, 'clinica_id', None)
    )
    if not clinic_id:
        return jsonify({'success': False, 'message': 'Consulta sem clínica definida.'}), 400

    ensure_clinic_access(clinic_id)
    if consulta.clinica_id and consulta.clinica_id != clinic_id:
        return jsonify({'success': False, 'message': 'Consulta pertence a outra clínica.'}), 400
    if not consulta.clinica_id:
        consulta.clinica_id = clinic_id

    # ⬇️ Aqui é onde a instrução geral precisa ser usada
    bloco = BlocoPrescricao(
        animal_id=consulta.animal_id,
        instrucoes_gerais=instrucoes,
        clinica_id=clinic_id,
    )
    bloco.saved_by = current_user
    bloco.saved_by_id = current_user.id
    db.session.add(bloco)
    db.session.flush()  # Garante o ID do bloco

    for item in lista_prescricoes:
        nova = Prescricao(
            animal_id=consulta.animal_id,
            bloco_id=bloco.id,
            **_campos_item_prescricao(item),
        )
        db.session.add(nova)

    db.session.commit()

    # Recarrega o animal para garantir que as prescrições recém-criadas
    # apareçam no histórico renderizado logo após o commit.
    animal_atualizado = Animal.query.get(consulta.animal_id)
    historico_html = _render_prescricao_history(animal_atualizado, clinic_id)
    return jsonify({
        'success': True,
        'message': 'Prescrições salvas com sucesso!',
        'html': historico_html
    })


@bp.route('/bloco_prescricao/<int:bloco_id>/deletar', methods=['POST'])
@login_required
def deletar_bloco_prescricao(bloco_id):
    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    ensure_clinic_access(bloco.clinica_id)
    if not can_act_as_veterinarian(current_user):
        if request.accept_mimetypes.accept_json:
            return jsonify(success=False,
                           message=veterinarian_denial_message('Apenas veterinários podem excluir prescrições.')), 403
        flash(veterinarian_denial_message('Apenas veterinários podem excluir prescrições.'), 'danger')
        return redirect(_sanitize_login_next_url(request.referrer, fallback=url_for('index')))

    animal_id = bloco.animal_id
    clinic_id = bloco.clinica_id
    db.session.delete(bloco)
    db.session.commit()

    if request.accept_mimetypes.accept_json:
        animal = get_animal_or_404(animal_id)
        historico_html = _render_prescricao_history(animal, clinic_id)
        return jsonify(success=True, html=historico_html)

    flash('Bloco de prescrição excluído com sucesso!', 'info')
    return redirect(url_for('consulta_direct', animal_id=animal_id))


@bp.route('/bloco_prescricao/<int:bloco_id>/editar', methods=['GET'])
@login_required
def editar_bloco_prescricao(bloco_id):
    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    ensure_clinic_access(bloco.clinica_id)

    if not can_act_as_veterinarian(current_user):
        flash(veterinarian_denial_message('Apenas veterinários podem editar prescrições.'), 'danger')
        return redirect(url_for('index'))

    return render_template('orcamentos/editar_bloco.html', bloco=bloco)


@bp.route('/bloco_prescricao/<int:bloco_id>/atualizar', methods=['POST'])
@login_required
def atualizar_bloco_prescricao(bloco_id):
    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    ensure_clinic_access(bloco.clinica_id)

    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem editar.')}), 403

    data = request.get_json(silent=True) or {}
    novos_medicamentos = data.get('medicamentos', [])
    instrucoes = _normalizar_instrucoes_prescricao(data.get('instrucoes_gerais'))

    # Limpa os medicamentos atuais do bloco
    for p in bloco.prescricoes:
        db.session.delete(p)

    # Adiciona os novos medicamentos ao bloco
    for item in novos_medicamentos:
        nova = Prescricao(
            animal_id=bloco.animal_id,
            bloco_id=bloco.id,
            **_campos_item_prescricao(item),
        )
        db.session.add(nova)

    bloco.instrucoes_gerais = instrucoes
    bloco.saved_by = current_user
    bloco.saved_by_id = current_user.id
    db.session.commit()
    return jsonify({'success': True})


# Reemitir = continuar o tratamento com uma receita NOVA (data de hoje,
# assinada por quem reemite). A receita original fica intacta no histórico:
# ela já pode ter sido impressa, enviada ao tutor ou usada na farmácia.
@bp.route('/bloco_prescricao/<int:bloco_id>/reemitir', methods=['GET'])
@login_required
def reemitir_bloco_prescricao(bloco_id):
    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    ensure_clinic_access(bloco.clinica_id)

    if not can_act_as_veterinarian(current_user):
        flash(veterinarian_denial_message('Apenas veterinários podem reemitir prescrições.'), 'danger')
        return redirect(url_for('index'))

    return render_template('orcamentos/editar_bloco.html', bloco=bloco, modo_reemissao=True)


@bp.route('/bloco_prescricao/<int:bloco_id>/reemitir', methods=['POST'])
@login_required
def salvar_reemissao_bloco_prescricao(bloco_id):
    original = BlocoPrescricao.query.get_or_404(bloco_id)
    ensure_clinic_access(original.clinica_id)

    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem reemitir prescrições.')}), 403

    data = request.get_json(silent=True) or {}
    if 'medicamentos' in data:
        itens = data.get('medicamentos') or []
        instrucoes = _normalizar_instrucoes_prescricao(data.get('instrucoes_gerais'))
    else:
        # Sem ajustes enviados: reemite exatamente o que estava na receita.
        itens = [
            {
                'medicamento': p.medicamento,
                'dosagem': p.dosagem,
                'frequencia': p.frequencia,
                'duracao': p.duracao,
                'observacoes': p.observacoes,
            }
            for p in original.prescricoes
        ]
        instrucoes = original.instrucoes_gerais or ''

    if any(not (item.get('medicamento') or '').strip() for item in itens):
        return jsonify({'success': False, 'message': 'Informe o nome de todos os medicamentos.'}), 400
    if not itens and not instrucoes.strip():
        return jsonify({'success': False, 'message': 'Informe ao menos uma prescrição ou instruções gerais.'}), 400

    nova_receita = BlocoPrescricao(
        animal_id=original.animal_id,
        clinica_id=original.clinica_id,
        instrucoes_gerais=instrucoes,
    )
    nova_receita.saved_by = current_user
    nova_receita.saved_by_id = current_user.id
    db.session.add(nova_receita)
    db.session.flush()  # Garante o ID da nova receita

    for item in itens:
        db.session.add(Prescricao(
            animal_id=original.animal_id,
            bloco_id=nova_receita.id,
            **_campos_item_prescricao(item),
        ))

    db.session.commit()
    return jsonify({
        'success': True,
        'message': 'Receita reemitida com sucesso!',
        'bloco_id': nova_receita.id,
        'redirect_url': url_for('consulta_routes.imprimir_bloco_prescricao', bloco_id=nova_receita.id),
    })


# Os links curtos são só um atalho de URL: quem decide quem pode ver é a
# página de destino. Eles NUNCA autenticam ninguém por conta própria — logar
# como o tutor a partir de um id numérico na URL entregaria a conta dele a
# qualquer visitante que chutasse o número. O token assinado viaja adiante,
# porque é ele que identifica quem recebeu o link.
@bp.route('/r/<int:bloco_id>')
def short_prescription_url(bloco_id):
    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    token = (request.args.get('token') or '').strip()
    kwargs = {'bloco_id': bloco.id}
    if token:
        kwargs['token'] = token
    return redirect(url_for('consulta_routes.imprimir_bloco_prescricao', **kwargs))


@bp.route('/t/<int:tratamento_id>')
def short_treatment_url(tratamento_id):
    from models.consulta import TratamentoAcompanhamento
    acompanhamento = TratamentoAcompanhamento.query.get_or_404(tratamento_id)
    token = (request.args.get('token') or '').strip()
    kwargs = {'tratamento_id': acompanhamento.id}
    if token:
        kwargs['token'] = token
    return redirect(url_for('consulta_routes.acompanhamento_tratamento', **kwargs))


def _redirect_visitante_sem_chave(token, token_user, next_path=None):
    """Para onde vai quem abre receita/tratamento sem estar logado e sem chave.

    Quase sempre é o tutor com um link antigo (sem token) ou expirado. Em vez
    do login genérico — que pede uma senha que ele nunca criou —, vai para o
    primeiro acesso já no contexto da receita: confirmar o celular, entrar com
    senha ou pedir à clínica um link novo. Nada disso autentica sozinho.
    """
    kwargs = {'next': next_path or request.path}
    # Token que não abriu nada (expirado/inválido) segue junto só para a tela
    # avisar que o link expirou; um token válido de outra pessoa não segue.
    if token and token_user is None:
        kwargs['token'] = token
    return redirect(url_for('first_access', **kwargs))


def _acesso_receita(bloco):
    """Quem pode abrir a receita — vale para a tela de impressão e para o PDF.

    Devolve ``(resposta, papeis)``. Quando ``resposta`` não é ``None`` é o
    redirect que a rota deve devolver; ``papeis`` traz ``owner_access``,
    ``is_vet`` e ``is_admin`` já apurados.
    """
    animal = bloco.animal
    tutor = animal.owner if animal else None

    # Quem chega pelo link enviado ao tutor traz o token assinado — é ele, e só
    # ele, que autentica automaticamente. Sem token, o visitante anônimo vai
    # para o login: entrar como o tutor a partir do id da URL entregaria a
    # conta dele (e o prontuário do animal) a qualquer um.
    token = request.args.get('token')
    token_user = _first_access_user_from_signed_token(token) if token else None
    has_token_access = bool(token_user and tutor and token_user.id == tutor.id)

    if has_token_access and not current_user.is_authenticated:
        login_user(token_user, remember=True)

    if not current_user.is_authenticated and not has_token_access:
        # O PDF também leva à tela da receita: é lá que a pessoa baixa.
        return _redirect_visitante_sem_chave(
            token,
            token_user,
            next_path=url_for('consulta_routes.imprimir_bloco_prescricao', bloco_id=bloco.id),
        ), None

    owner_access = _current_user_owns_animal(animal) or has_token_access
    is_vet = current_user.is_authenticated and can_act_as_veterinarian(current_user)
    is_admin = current_user.is_authenticated and _is_global_admin(current_user)
    clinic_access = current_user.is_authenticated and can_view_clinic(current_user, bloco.clinica_id)

    if not owner_access and not is_admin and not clinic_access:
        abort(404)

    if not owner_access and not is_admin and not is_vet:
        flash(veterinarian_denial_message('Apenas veterinários podem imprimir prescrições.'), 'danger')
        return redirect(url_for('index')), None

    return None, {'owner_access': owner_access, 'is_vet': is_vet, 'is_admin': is_admin}


def _responsaveis_receita(bloco, is_vet):
    """Consulta, veterinário responsável, clínica e quem salvou a receita."""
    animal = bloco.animal
    consulta = animal.consultas[-1] if animal and animal.consultas else None
    veterinario = get_responsible_veterinarian(
        bloco.saved_by,
        consulta.veterinario if consulta else None,
        fallback=pessoa_no_documento(current_user) if is_vet else None,
    )
    clinica = bloco.clinica or (consulta.clinica if consulta else None) or (
        veterinario.veterinario.clinica if veterinario and getattr(veterinario, "veterinario", None) else None
    )
    salvo_por = pessoa_no_documento(bloco.saved_by) if bloco.saved_by else veterinario
    return consulta, veterinario, clinica, salvo_por


@bp.route('/bloco_prescricao/<int:bloco_id>/imprimir')
def imprimir_bloco_prescricao(bloco_id):
    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    animal = bloco.animal
    tutor = animal.owner if animal else None

    resposta, papeis = _acesso_receita(bloco)
    if resposta is not None:
        return resposta
    owner_access = papeis['owner_access']
    is_vet = papeis['is_vet']
    is_admin = papeis['is_admin']

    consulta, veterinario, clinica, salvo_por = _responsaveis_receita(bloco, is_vet)
    prescription_next_url = url_for('consulta_routes.imprimir_bloco_prescricao', bloco_id=bloco.id)
    prescription_public_url = url_for('consulta_routes.imprimir_bloco_prescricao', bloco_id=bloco.id, _external=True)
    first_access_url = url_for('first_access', next=prescription_next_url, _external=True)
    if tutor:
        first_access_url = _first_access_url_for_user(
            tutor,
            next_url=prescription_next_url,
            _external=True,
        )

    acompanhamento = bloco.acompanhamento
    pode_ativar_acompanhamento = acompanhamento is None and (is_vet or is_admin)
    pode_enviar_assinatura = is_vet or is_admin
    tratamento_first_access_url = None
    if acompanhamento:
        tratamento_next_url = url_for('consulta_routes.acompanhamento_tratamento', tratamento_id=acompanhamento.id)
        tratamento_first_access_url = url_for('first_access', next=tratamento_next_url, _external=True)
        if tutor:
            tratamento_first_access_url = _first_access_url_for_user(
                tutor,
                next_url=tratamento_next_url,
                _external=True,
            )

    # Cruzamento receita × loja: é aqui que o tutor está com a maior intenção
    # de compra do site. Só aparece quando a loja tem catálogo real.
    from services.offer_availability import store_is_live
    from services.prescription_store import (
        build_prescription_offers,
        bulk_buyable_products,
    )

    ofertas_receita = []
    compra_em_lote = []
    if store_is_live():
        ofertas_receita = build_prescription_offers(bloco.prescricoes)
        compra_em_lote = bulk_buyable_products(ofertas_receita)

    # Os links curtos vão no WhatsApp do tutor, então levam o token assinado
    # dele: sem o token, o tutor que nunca criou senha (cadastrado pela
    # clínica, muitas vezes sem e-mail) caía no login e não tinha como ver a
    # receita nem comprar. O token só autentica o próprio tutor do animal
    # (``_acesso_receita`` confere) — o id na URL continua sem abrir nada.
    tutor_token = _first_access_token_for_user(tutor) if tutor else None
    short_prescription_url = url_for(
        'consulta_routes.short_prescription_url',
        bloco_id=bloco.id,
        token=tutor_token,
        _external=True,
    )
    short_treatment_url = (
        url_for(
            'consulta_routes.short_treatment_url',
            tratamento_id=acompanhamento.id,
            token=tutor_token,
            _external=True,
        )
        if acompanhamento else None
    )

    return render_template(
        'orcamentos/imprimir_bloco.html',
        bloco=bloco,
        consulta=consulta,
        animal=animal,
        tutor=tutor,
        ofertas_receita=ofertas_receita,
        compra_em_lote=compra_em_lote,
        clinica=clinica,
        veterinario=veterinario,
        salvo_por=salvo_por,
        printing_user=pessoa_no_documento(current_user),
        printed_at=datetime.now(BR_TZ),
        first_access_url=first_access_url,
        prescription_public_url=prescription_public_url,
        short_prescription_url=short_prescription_url,
        short_treatment_url=short_treatment_url,
        acompanhamento=acompanhamento,
        pode_ativar_acompanhamento=pode_ativar_acompanhamento,
        pode_enviar_assinatura=pode_enviar_assinatura,
        tratamento_first_access_url=tratamento_first_access_url,
        print_pdf_url=url_for(
            'consulta_routes.baixar_pdf_bloco_prescricao',
            bloco_id=bloco.id,
            token=request.args.get('token') or None,
            inline=1,
        ),
        pdf_url=url_for(
            'consulta_routes.baixar_pdf_bloco_prescricao',
            bloco_id=bloco.id,
            token=request.args.get('token') or None,
        ),
        docx_url=(
            url_for('consulta_routes.baixar_docx_bloco_prescricao', bloco_id=bloco.id)
            if is_vet or is_admin else None
        ),
        return_url=url_for('ficha_animal', animal_id=animal.id) if owner_access else url_for('consulta_direct', animal_id=animal.id),
    )


# PDF pronto do servidor: o "Salvar como PDF" de alguns celulares grava um
# arquivo vazio (0 B), que não abre nem é aceito pelo assinador do gov.br.
@bp.route('/bloco_prescricao/<int:bloco_id>/pdf')
def baixar_pdf_bloco_prescricao(bloco_id):
    from services.receita_pdf import gerar_pdf_receita, nome_arquivo_receita

    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    resposta, papeis = _acesso_receita(bloco)
    if resposta is not None:
        return resposta

    _consulta, veterinario, clinica, salvo_por = _responsaveis_receita(bloco, papeis['is_vet'])
    pdf = gerar_pdf_receita(
        bloco=bloco,
        clinica=clinica,
        veterinario=veterinario,
        salvo_por=salvo_por,
        printing_user=pessoa_no_documento(current_user),
        printed_at=datetime.now(BR_TZ),
    )
    response = current_app.response_class(pdf, mimetype='application/pdf')
    disposition = 'inline' if request.args.get('inline') == '1' else 'attachment'
    response.headers['Content-Disposition'] = f'{disposition}; filename="{nome_arquivo_receita(bloco)}"'
    response.headers['Content-Length'] = str(len(pdf))
    # Documento clínico: não fica em cache compartilhado.
    response.headers['Cache-Control'] = 'private, no-store'
    return response


# Word editável, pedido pelos veterinários para ajustar a receita antes de
# imprimir. Só para quem emite receita (veterinário ou admin): o tutor recebe
# o PDF, que não se altera com facilidade.
@bp.route('/bloco_prescricao/<int:bloco_id>/docx')
def baixar_docx_bloco_prescricao(bloco_id):
    from services.receita_docx import MIMETYPE_DOCX, gerar_docx_receita, nome_arquivo_receita_docx

    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    resposta, papeis = _acesso_receita(bloco)
    if resposta is not None:
        return resposta
    if not (papeis['is_vet'] or papeis['is_admin']):
        flash('O arquivo Word da receita é só para o veterinário. Baixe o PDF.', 'info')
        return redirect(url_for(
            'consulta_routes.imprimir_bloco_prescricao',
            bloco_id=bloco.id,
            token=request.args.get('token') or None,
        ))

    _consulta, veterinario, clinica, salvo_por = _responsaveis_receita(bloco, papeis['is_vet'])
    arquivo = gerar_docx_receita(
        bloco=bloco,
        clinica=clinica,
        veterinario=veterinario,
        salvo_por=salvo_por,
        printing_user=pessoa_no_documento(current_user),
        printed_at=datetime.now(BR_TZ),
    )
    response = current_app.response_class(arquivo, mimetype=MIMETYPE_DOCX)
    response.headers['Content-Disposition'] = f'attachment; filename="{nome_arquivo_receita_docx(bloco)}"'
    response.headers['Content-Length'] = str(len(arquivo))
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.route('/bloco_prescricao/<int:bloco_id>/assinatura', methods=['POST'])
@login_required
def enviar_assinatura_bloco_prescricao(bloco_id):
    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    if not _current_user_owns_animal(bloco.animal):
        ensure_clinic_access(bloco.clinica_id)
    if not can_act_as_veterinarian(current_user):
        flash(veterinarian_denial_message('Apenas veterinários podem enviar a receita assinada.'), 'danger')
        return redirect(url_for('imprimir_bloco_prescricao', bloco_id=bloco.id))

    arquivo = request.files.get('documento')
    if not arquivo or not arquivo.filename:
        flash('Selecione o arquivo da receita assinada.', 'warning')
        return redirect(url_for('imprimir_bloco_prescricao', bloco_id=bloco.id))

    # Arquivo de 0 B é o PDF quebrado que o "Salvar como PDF" de alguns
    # celulares grava: guardá-lo como receita assinada só repassaria o erro.
    stream = arquivo.stream
    if hasattr(stream, 'seek') and hasattr(stream, 'tell'):
        stream.seek(0, os.SEEK_END)
        vazio = stream.tell() == 0
        stream.seek(0)
        if vazio:
            flash(
                'O arquivo selecionado está vazio (0 B). Baixe a receita em "Baixar PDF", '
                'assine no gov.br e envie o arquivo assinado.',
                'warning',
            )
            return redirect(url_for('imprimir_bloco_prescricao', bloco_id=bloco.id))

    original_name = secure_filename(arquivo.filename) or 'receita_assinada.pdf'
    stored_url = upload_to_s3(arquivo, f"{uuid.uuid4().hex}_{original_name}", folder='receitas_assinadas')
    if not stored_url:
        flash('Não foi possível enviar o arquivo. Tente novamente.', 'danger')
        return redirect(url_for('imprimir_bloco_prescricao', bloco_id=bloco.id))

    bloco.assinatura_arquivo_url = stored_url
    bloco.assinatura_enviada_em = now_in_brazil()
    bloco.assinatura_enviada_por_id = current_user.id
    db.session.commit()

    flash('Receita assinada enviada! Agora é só compartilhar pelo WhatsApp.', 'success')
    return redirect(url_for('imprimir_bloco_prescricao', bloco_id=bloco.id))


@bp.route('/bloco_prescricao/<int:bloco_id>/acompanhamento', methods=['POST'])
@login_required
def ativar_acompanhamento_tratamento(bloco_id):
    from services.tratamento import criar_acompanhamento

    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    if not _current_user_owns_animal(bloco.animal):
        ensure_clinic_access(bloco.clinica_id)
    if not can_act_as_veterinarian(current_user):
        flash(veterinarian_denial_message('Apenas veterinários podem ativar o acompanhamento.'), 'danger')
        return redirect(_sanitize_login_next_url(request.referrer, fallback=url_for('index')))

    acompanhamento = bloco.acompanhamento
    if acompanhamento is None:
        from services.notifications import notify_user

        acompanhamento = criar_acompanhamento(bloco, current_user, now_in_brazil())
        db.session.commit()
        animal = bloco.animal
        tutor = animal.owner if animal else None
        if tutor:
            link_tutor = _first_access_url_for_user(
                tutor,
                next_url=url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id),
                _external=True,
            )
            notify_user(
                tutor,
                f'Acompanhe o tratamento de {animal.name} — PetOrlândia',
                (
                    f'Olá {tutor.name}! O tratamento de {animal.name} agora tem uma '
                    'página de acompanhamento: marque os medicamentos comprados, as '
                    'doses dadas e envie fotos da evolução.\n\n'
                    f'Acesse: {link_tutor}'
                ),
                kind='treatment',
            )
        flash('Acompanhamento ativado! Compartilhe o link com o tutor pelo WhatsApp.', 'success')
    return redirect(url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id))


@bp.route('/tratamento/<int:tratamento_id>')
def acompanhamento_tratamento(tratamento_id):
    from services.tratamento import resumo_progresso
    from models.consulta import TratamentoAcompanhamento

    acompanhamento = TratamentoAcompanhamento.query.get_or_404(tratamento_id)
    animal = acompanhamento.animal
    tutor = animal.owner if animal else None

    # Mesma regra da receita: só o token assinado do link autentica sozinho.
    token = request.args.get('token')
    token_user = _first_access_user_from_signed_token(token) if token else None
    has_token_access = bool(token_user and tutor and token_user.id == tutor.id)

    if has_token_access and not current_user.is_authenticated:
        login_user(token_user, remember=True)

    if not current_user.is_authenticated and not has_token_access:
        return _redirect_visitante_sem_chave(token, token_user)

    is_owner = _current_user_owns_animal(animal) or has_token_access
    is_admin = current_user.is_authenticated and _is_global_admin(current_user)
    clinic_id = acompanhamento.bloco.clinica_id if acompanhamento.bloco else None
    clinic_access = current_user.is_authenticated and bool(
        clinic_id and can_view_clinic(current_user, clinic_id)
    )

    if not is_owner and not is_admin and not clinic_access:
        abort(404)

    animal = acompanhamento.animal
    bloco = acompanhamento.bloco
    agora = now_in_brazil()
    hoje = agora.date()

    doses_hoje = []
    doses_atrasadas = []
    itens_view = []
    for item in acompanhamento.itens:
        previstas = 0
        feitas = 0
        proxima = None
        ultima_aplicacao = None
        for registro in item.registros:
            if registro.prevista_para is not None:
                previstas += 1
            if registro.status == 'feita':
                feitas += 1
                realizada = coerce_to_brazil_tz(registro.realizada_em) if registro.realizada_em else None
                if realizada and (ultima_aplicacao is None or realizada > ultima_aplicacao):
                    ultima_aplicacao = realizada
            elif registro.status == 'pendente' and registro.prevista_para is not None:
                prevista = coerce_to_brazil_tz(registro.prevista_para)
                if prevista.date() < hoje:
                    doses_atrasadas.append({'item': item, 'registro': registro, 'prevista': prevista})
                elif prevista.date() == hoje:
                    doses_hoje.append({'item': item, 'registro': registro, 'prevista': prevista})
                if proxima is None:
                    proxima = prevista
        itens_view.append({
            'item': item,
            'prescricao': item.prescricao,
            'previstas': previstas,
            'feitas': feitas,
            'percentual': round(100 * feitas / previstas) if previstas else None,
            'proxima': proxima,
            'ultima_aplicacao': ultima_aplicacao,
        })

    doses_hoje.sort(key=lambda d: d['prevista'])
    doses_atrasadas.sort(key=lambda d: d['prevista'])
    fotos = sorted(
        acompanhamento.fotos,
        key=lambda f: f.enviada_em or acompanhamento.data_inicio or agora,
        reverse=True,
    )

    historico = []
    dias_com_cuidado = set()
    for item in acompanhamento.itens:
        for registro in item.registros:
            if registro.status not in ('feita', 'pulada'):
                continue
            momento = registro.realizada_em or registro.prevista_para
            momento = coerce_to_brazil_tz(momento) if momento else None
            if registro.status == 'feita' and momento:
                dias_com_cuidado.add(momento.date())
            historico.append({
                'item': item,
                'registro': registro,
                'momento': momento,
            })
    historico.sort(key=lambda evento: evento['momento'] or agora, reverse=True)

    sequencia = 0
    cursor = hoje if hoje in dias_com_cuidado else hoje - timedelta(days=1)
    while cursor in dias_com_cuidado:
        sequencia += 1
        cursor -= timedelta(days=1)

    total_cuidados = len(itens_view)
    compras_concluidas = sum(1 for i in itens_view if i['item'].comprado_em)
    total_aplicacoes = sum(i['feitas'] for i in itens_view)
    progresso = resumo_progresso(acompanhamento)
    # Tratamentos compostos apenas por cuidados de registro livre não têm
    # doses previstas. O serviço representa esse caso com ``None``; para a
    # interface, porém, o início da jornada é sempre 0%, nunca um valor
    # incomparável que derrube a renderização das conquistas.
    progresso['percentual'] = progresso.get('percentual') or 0
    percentual_geral = progresso['percentual']
    if percentual_geral >= 100:
        mensagem_progresso = 'Missão cumprida! Você completou todas as doses previstas.'
    elif percentual_geral >= 75:
        mensagem_progresso = 'Reta final! Seu cuidado consistente está fazendo diferença.'
    elif percentual_geral >= 40:
        mensagem_progresso = 'Ótimo ritmo! Cada cuidado registrado aproxima da recuperação.'
    elif total_aplicacoes:
        mensagem_progresso = 'Bom começo! Continue registrando para acompanhar a evolução.'
    else:
        mensagem_progresso = 'Vamos começar? O primeiro cuidado já conta muito.'

    tutor = animal.owner if animal else None
    is_vet_viewer = can_act_as_veterinarian(current_user)
    tutor_whatsapp_url = None
    if is_vet_viewer and tutor:
        tratamento_next_url = url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id)
        link_tutor = _first_access_url_for_user(tutor, next_url=tratamento_next_url, _external=True)
        mensagem = (
            f'Olá {tutor.name}! Acompanhe o tratamento de {animal.name} pelo PetOrlandia: '
            'marque as doses dadas e envie fotos da evolução.\n\n'
            f'Acesse: {link_tutor}'
        )
        tutor_whatsapp_url = _web_whatsapp_url(tutor.phone, mensagem)

    return render_template(
        'tratamento/acompanhamento.html',
        acompanhamento=acompanhamento,
        animal=animal,
        bloco=bloco,
        itens=itens_view,
        doses_hoje=doses_hoje,
        doses_atrasadas=doses_atrasadas,
        fotos=fotos,
        progresso=progresso,
        total_cuidados=total_cuidados,
        compras_concluidas=compras_concluidas,
        total_aplicacoes=total_aplicacoes,
        sequencia=sequencia,
        historico=historico[:30],
        mensagem_progresso=mensagem_progresso,
        is_owner=is_owner,
        is_vet_viewer=is_vet_viewer,
        tutor_whatsapp_url=tutor_whatsapp_url,
        hoje=hoje,
    )


@bp.route('/tratamento/item/<int:item_id>/comprado', methods=['POST'])
@login_required
def marcar_item_tratamento_comprado(item_id):
    item = ItemTratamento.query.get_or_404(item_id)
    acompanhamento, _ = _tratamento_acompanhamento_or_404(item.acompanhamento_id)
    if item.comprado_em:
        item.comprado_em = None
        item.comprado_por_id = None
    else:
        item.comprado_em = now_in_brazil()
        item.comprado_por_id = current_user.id
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify(ok=True, item_id=item.id, comprado=bool(item.comprado_em))
    return redirect(url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id) + '#compras')


@bp.route('/tratamento/registro/<int:registro_id>/marcar', methods=['POST'])
@login_required
def marcar_administracao_tratamento(registro_id):
    registro = AdministracaoRegistro.query.get_or_404(registro_id)
    item = registro.item
    acompanhamento, _ = _tratamento_acompanhamento_or_404(item.acompanhamento_id)

    status = (request.form.get('status') or '').strip()
    if status not in ('feita', 'pulada', 'pendente'):
        abort(400)

    registro.status = status
    if status == 'feita':
        registro.realizada_em = now_in_brazil()
        registro.realizada_por_id = current_user.id
    elif status == 'pulada':
        registro.realizada_em = None
        registro.realizada_por_id = current_user.id
    else:
        registro.realizada_em = None
        registro.realizada_por_id = None

    observacao = (request.form.get('observacao') or '').strip()
    if observacao:
        registro.observacao = observacao
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        from services.tratamento import resumo_progresso
        previstas = sum(1 for r in item.registros if r.prevista_para is not None)
        feitas = sum(1 for r in item.registros if r.status == 'feita' and r.prevista_para is not None)
        return jsonify(
            ok=True,
            registro_id=registro.id,
            status=registro.status,
            item_id=item.id,
            item_feitas=feitas,
            item_previstas=previstas,
            item_percentual=round(100 * feitas / previstas) if previstas else None,
            progresso=resumo_progresso(acompanhamento),
        )
    return redirect(url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id))


@bp.route('/tratamento/item/<int:item_id>/registrar', methods=['POST'])
@login_required
def registrar_aplicacao_tratamento(item_id):
    item = ItemTratamento.query.get_or_404(item_id)
    acompanhamento, _ = _tratamento_acompanhamento_or_404(item.acompanhamento_id)
    observacao = (request.form.get('observacao') or '').strip() or None
    registro = AdministracaoRegistro(
        item_id=item.id,
        status='feita',
        realizada_em=now_in_brazil(),
        realizada_por_id=current_user.id,
        observacao=observacao,
    )
    db.session.add(registro)
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify(
            ok=True,
            item_id=item.id,
            registro_id=registro.id,
            realizada_em=registro.realizada_em.isoformat() if registro.realizada_em else None,
            mensagem='Cuidado registrado! Você está fazendo a diferença.',
        )
    flash('Aplicação registrada!', 'success')
    return redirect(url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id))


@bp.route('/tratamento/<int:tratamento_id>/foto', methods=['POST'])
@login_required
def enviar_foto_tratamento(tratamento_id):
    acompanhamento, _ = _tratamento_acompanhamento_or_404(tratamento_id)
    arquivo = request.files.get('foto')
    if not arquivo or not arquivo.filename:
        flash('Selecione uma foto para enviar.', 'warning')
        return redirect(url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id) + '#fotos')

    carimbo = now_in_brazil().strftime('%Y%m%d%H%M%S')
    filename = f'tratamento_{acompanhamento.id}_{carimbo}_{secure_filename(arquivo.filename)}'
    url = upload_to_s3(arquivo, filename, folder='tratamentos')
    if not url:
        flash('Não foi possível enviar a foto. Tente novamente.', 'danger')
        return redirect(url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id) + '#fotos')

    foto = FotoTratamento(
        acompanhamento_id=acompanhamento.id,
        url=url,
        observacao=(request.form.get('observacao') or '').strip() or None,
        enviada_por_id=current_user.id,
    )
    db.session.add(foto)
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify(
            ok=True,
            foto={
                'url': foto.url,
                'observacao': foto.observacao,
                'enviada_em': foto.enviada_em.isoformat() if foto.enviada_em else None,
            },
            mensagem='Foto adicionada à evolução!',
        )
    flash('Foto enviada! Ela ajuda o veterinário a avaliar a evolução.', 'success')
    return redirect(url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id) + '#fotos')


@bp.route('/tratamento/<int:tratamento_id>/status', methods=['POST'])
@login_required
def alterar_status_tratamento(tratamento_id):
    acompanhamento, _ = _tratamento_acompanhamento_or_404(tratamento_id)
    if not can_act_as_veterinarian(current_user):
        flash(veterinarian_denial_message('Apenas veterinários podem alterar o status do tratamento.'), 'danger')
        return redirect(url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id))
    novo_status = (request.form.get('status') or '').strip()
    if novo_status not in ('ativo', 'concluido', 'interrompido'):
        abort(400)
    acompanhamento.status = novo_status
    db.session.commit()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify(ok=True, status=acompanhamento.status)
    flash('Status do tratamento atualizado.', 'success')
    return redirect(url_for('acompanhamento_tratamento', tratamento_id=acompanhamento.id))


@bp.route('/animal/<int:animal_id>/bloco_exames', methods=['POST'])
@login_required
def salvar_bloco_exames(animal_id):
    data = request.get_json(silent=True) or {}
    exames_data = data.get('exames', [])
    observacoes_gerais = data.get('observacoes_gerais', '')

    bloco = BlocoExames(animal_id=animal_id, observacoes_gerais=observacoes_gerais)
    db.session.add(bloco)
    db.session.flush()  # Garante que bloco.id esteja disponível

    for exame in exames_data:
        exame_modelo = ExameSolicitado(
            bloco_id=bloco.id,
            nome=exame.get('nome'),
            justificativa=exame.get('justificativa'),
            status=exame.get('status', 'pendente'),
            resultado=exame.get('resultado'),
            performed_at=datetime.fromisoformat(exame['performed_at']) if exame.get('performed_at') else None,
        )
        db.session.add(exame_modelo)

    db.session.commit()
    animal = get_animal_or_404(animal_id)
    historico_html = render_template(
        'partials/historico_exames.html',
        animal=animal
    )
    return jsonify({'success': True, 'html': historico_html})


@bp.route('/buscar_exames')
@login_required
def buscar_exames():
    q = (request.args.get('q') or '').strip().lower()
    clinic_id = request.args.get('clinica_id', type=int) or current_user_clinic_id()
    animal_id = request.args.get('animal_id', type=int)
    if not clinic_id and animal_id:
        animal = Animal.query.get(animal_id)
        if animal:
            clinic_id = getattr(animal, 'clinica_id', None)

    query = ExameModelo.query
    if q:
        query = query.filter(ExameModelo.nome.ilike(f'%{q}%'))

    if clinic_id:
        query = query.filter(
            or_(
                ExameModelo.clinica_id.is_(None),
                ExameModelo.clinica_id == clinic_id,
            )
        )
    else:
        query = query.filter(ExameModelo.clinica_id.is_(None))

    exames = (
        query
        .order_by(ExameModelo.nome)
        .limit(40)
        .all()
    )

    from services.species_ranking import (
        resolver_species_scope_do_animal,
        ordenar_por_species_scope,
    )
    scope_alvo = resolver_species_scope_do_animal(request.args.get('animal_id'))
    if scope_alvo:
        exames = ordenar_por_species_scope(exames, scope_alvo)

    return jsonify([
        {
            'id': e.id,
            'nome': e.nome,
            'justificativa': e.justificativa,
            'species_scope': e.species_scope,
            'clinica_id': e.clinica_id,
        }
        for e in exames[:15]
    ])


@bp.route('/exames_frequentes')
@login_required
def exames_frequentes():
    """Retorna os exames mais solicitados e atalhos da clínica ativa."""
    clinic_id = request.args.get('clinica_id', type=int) or current_user_clinic_id()
    animal_id = request.args.get('animal_id', type=int)
    if not clinic_id and animal_id:
        animal = Animal.query.get(animal_id)
        if animal:
            clinic_id = getattr(animal, 'clinica_id', None)

    itens = []
    nomes_vistos = set()

    # 1. Modelos específicos cadastrados para esta clínica (prioridade máxima nos atalhos)
    if clinic_id:
        try:
            modelos_clinica = (
                ExameModelo.query
                .filter_by(clinica_id=clinic_id)
                .order_by(ExameModelo.id.asc())
                .all()
            )
            for m in modelos_clinica:
                nome_norm = m.nome.strip().lower()
                if nome_norm not in nomes_vistos:
                    nomes_vistos.add(nome_norm)
                    itens.append({
                        'id': m.id,
                        'nome': m.nome,
                        'justificativa': m.justificativa or 'Exame solicitado para avaliação geral do estado de saúde e suporte ao diagnóstico clínico.',
                        'clinica_id': m.clinica_id,
                        'is_clinic_exclusive': True,
                    })
        except Exception:
            current_app.logger.exception('Erro ao carregar modelos da clínica para exames frequentes')

    # 2. Exames mais frequentes do histórico
    try:
        from sqlalchemy import text as sql_text
        rows = db.session.execute(sql_text("""
            SELECT es.nome, es.justificativa, COUNT(*) AS total
            FROM exame_solicitado es
            JOIN bloco_exames be ON be.id = es.bloco_id
            WHERE es.nome IS NOT NULL AND TRIM(es.nome) != ''
            GROUP BY es.nome, es.justificativa
            ORDER BY total DESC
            LIMIT 25
        """)).fetchall()

        for nome, just, total in rows:
            nome_limpo = (nome or '').strip()
            nome_norm = nome_limpo.lower()
            if not nome_limpo or nome_norm in nomes_vistos:
                continue

            # Se for o combinado da Maisse mas a clínica ativa NÃO for PetOrlandia (1), NÃO inclui
            if 'combinado' in nome_norm and ('hemograma' in nome_norm or 'alt' in nome_norm):
                if clinic_id != 1:
                    continue

            # Ignora repetições de caracteres (ex: 'bbbbbbbbbbbbbbbbb')
            if len(set(nome_norm.replace(' ', ''))) <= 2 and len(nome_norm) > 4:
                continue

            nomes_vistos.add(nome_norm)
            itens.append({
                'id': None,
                'nome': nome_limpo,
                'justificativa': just or 'Exame solicitado para suporte ao diagnóstico clínico.',
                'total_solicitacoes': total,
                'is_clinic_exclusive': False,
            })

            if len(itens) >= 8:
                break
    except Exception:
        current_app.logger.exception('Erro ao carregar histórico de exames frequentes')

    # 3. Garantir que para a PetOrlandia (ID 1), o Combinado esteja presente como primeiro item
    if clinic_id == 1 and not any('combinado' in item['nome'].lower() for item in itens):
        itens.insert(0, {
            'id': 1,
            'nome': 'Combinado - Hemograma, ALT, FA, ureia, creatinina',
            'justificativa': 'Exame solicitado para avaliação geral do estado de saúde e suporte ao diagnóstico clínico.',
            'clinica_id': 1,
            'is_clinic_exclusive': True,
        })

    return jsonify(itens[:8])


@bp.route('/exame_modelo', methods=['POST'])
@login_required
def criar_exame_modelo():
    data = request.get_json(silent=True) or {}
    nome = (data.get('nome') or '').strip()
    justificativa = (data.get('justificativa') or '').strip() or None
    clinica_id = data.get('clinica_id') or current_user_clinic_id()
    if not nome:
        return jsonify({'error': 'Nome é obrigatório'}), 400
    exame = ExameModelo(
        nome=nome,
        justificativa=justificativa,
        created_by=current_user.id,
        clinica_id=clinica_id,
    )
    db.session.add(exame)
    db.session.commit()
    return jsonify({
        'id': exame.id,
        'nome': exame.nome,
        'justificativa': exame.justificativa,
        'clinica_id': exame.clinica_id,
    })


@bp.route('/exame_modelo/<int:exame_id>', methods=['PUT', 'DELETE'])
@login_required
def alterar_exame_modelo(exame_id):
    exame = ExameModelo.query.get_or_404(exame_id)
    if exame.created_by != current_user.id:
        return jsonify({'success': False, 'message': 'Permissão negada'}), 403

    if request.method == 'DELETE':
        db.session.delete(exame)
        db.session.commit()
        return jsonify({'success': True})

    data = request.get_json(silent=True) or {}
    nome = (data.get('nome') or exame.nome).strip()
    justificativa = data.get('justificativa', exame.justificativa)
    exame.nome = nome
    exame.justificativa = justificativa
    db.session.commit()
    return jsonify({'success': True})


def _build_exame_offers(bloco, clinica=None):
    from decimal import Decimal
    clinic_id = getattr(clinica, 'id', None) or getattr(getattr(bloco, 'animal', None), 'clinica_id', None)
    offers = []

    for exame in (bloco.exames or []):
        nome_limpo = (exame.nome or '').strip()
        nome_norm = nome_limpo.lower()
        matched = False

        # 1. Combinado de exames laboratoriais da PetOrlandia
        if 'combinado' in nome_norm and ('hemograma' in nome_norm or 'alt' in nome_norm):
            if not clinic_id or clinic_id == 1:
                nome_prestador = clinica.nome if clinica else 'PetOrlândia'
                is_paid = (
                    getattr(exame, 'payment_status', None) in ('paid', 'approved', 'completed')
                    or getattr(bloco, 'payment_status', None) in ('paid', 'approved', 'completed')
                )

                offers.append({
                    'exame_id': exame.id,
                    'exame_nome': exame.nome,
                    'service_id': 'combinado-laboratorio',
                    'title': 'Combinado - Hemograma, ALT, FA, ureia, creatinina',
                    'provider_name': nome_prestador,
                    'provider_role': 'Laboratório Parceiro Credenciado',
                    'price': Decimal('110.00'),
                    'price_display': 'R$ 110,00',
                    'description': 'Hemograma completo com contagem plaquetária e bioquímicos: ALT (TGP), Fosfatase Alcalina (FA), Ureia e Creatinina.',
                    'payment_status': getattr(exame, 'payment_status', None) or getattr(bloco, 'payment_status', 'pendente'),
                    'is_paid': is_paid,
                })
                matched = True

        # 2. ServicoClinica da clínica ativa
        if not matched and clinic_id:
            serv = ServicoClinica.query.filter(
                ServicoClinica.clinica_id == clinic_id,
                func.lower(ServicoClinica.descricao) == nome_norm,
            ).first()
            if not serv and nome_limpo:
                serv = ServicoClinica.query.filter(
                    ServicoClinica.clinica_id == clinic_id,
                    ServicoClinica.descricao.ilike(f'%{nome_limpo}%'),
                ).first()

            if serv and serv.valor:
                is_paid = (
                    getattr(exame, 'payment_status', None) in ('paid', 'approved', 'completed')
                    or getattr(bloco, 'payment_status', None) in ('paid', 'approved', 'completed')
                )
                offers.append({
                    'exame_id': exame.id,
                    'exame_nome': exame.nome,
                    'service_id': f'servico-{serv.id}',
                    'title': serv.descricao,
                    'provider_name': clinica.nome if clinica else 'Laboratório da Clínica',
                    'provider_role': 'Exame Complementar Laboratorial',
                    'price': Decimal(str(serv.valor)),
                    'price_display': f'R$ {float(serv.valor):.2f}'.replace('.', ','),
                    'description': getattr(exame, 'justificativa', None) or 'Procedimento e análise laboratorial solicitada.',
                    'payment_status': getattr(exame, 'payment_status', None) or getattr(bloco, 'payment_status', 'pendente'),
                    'is_paid': is_paid,
                })
                matched = True

        # 3. ProfessionalService ativo
        if not matched and nome_limpo:
            ps = ProfessionalService.query.filter(
                func.lower(ProfessionalService.title).like(f'%{nome_norm}%'),
                ProfessionalService.active.is_(True),
            ).first()
            if ps and (ps.tutor_price or ps.clinic_business_price):
                preco = ps.tutor_price or ps.clinic_business_price
                vet_name = ps.veterinario.user.name if ps.veterinario and ps.veterinario.user else 'Profissional Parceiro'
                is_paid = (
                    getattr(exame, 'payment_status', None) in ('paid', 'approved', 'completed')
                    or getattr(bloco, 'payment_status', None) in ('paid', 'approved', 'completed')
                )
                offers.append({
                    'exame_id': exame.id,
                    'exame_nome': exame.nome,
                    'service_id': f'ps-{ps.id}',
                    'title': ps.title,
                    'provider_name': vet_name,
                    'provider_role': 'Especialista Parceiro',
                    'price': Decimal(str(preco)),
                    'price_display': f'R$ {float(preco):.2f}'.replace('.', ','),
                    'description': ps.description or 'Exame diagnóstico complementar.',
                    'payment_status': getattr(exame, 'payment_status', None) or getattr(bloco, 'payment_status', 'pendente'),
                    'is_paid': is_paid,
                })

    return offers


@bp.route('/imprimir_bloco_exames/<int:bloco_id>')
def imprimir_bloco_exames(bloco_id):
    bloco = BlocoExames.query.get_or_404(bloco_id)
    animal = bloco.animal
    tutor = animal.owner if animal else None

    token = request.args.get('token')
    token_user = _first_access_user_from_signed_token(token) if token else None
    has_token_access = bool(token_user and tutor and token_user.id == tutor.id)

    if has_token_access and not current_user.is_authenticated:
        login_user(token_user, remember=True)

    if not current_user.is_authenticated and not has_token_access:
        return redirect(url_for('login_view', next=request.full_path or request.path))

    consulta = animal.consultas[-1] if animal and animal.consultas else None
    veterinario = get_responsible_veterinarian(
        getattr(bloco, 'saved_by', None),
        consulta.veterinario if consulta else None,
        fallback=pessoa_no_documento(current_user) if can_act_as_veterinarian(current_user) else None,
    )
    clinica = consulta.clinica if consulta and consulta.clinica else None
    if not clinica and veterinario and getattr(veterinario, 'veterinario', None):
        vet = veterinario.veterinario
        if vet.clinica:
            clinica = vet.clinica
    if not clinica:
        clinica = getattr(animal, 'clinica', None)
    clinica_vinculada = bool(clinica)
    if not clinica:
        clinica_id = request.args.get('clinica_id', type=int)
        if clinica_id:
            clinica = Clinica.query.get_or_404(clinica_id)
    if not clinica:
        abort(400, description="É necessário informar uma clínica.")

    if request.args.get('format') == 'pdf':
        if not (has_token_access or _current_user_owns_animal(animal)
                or (clinica_vinculada and can_view_clinic(current_user, clinica.id))
                or _is_global_admin(current_user)):
            abort(403)
        from services.exames_pdf import gerar_pdf_exames
        pdf = gerar_pdf_exames(bloco, animal, tutor, clinica, veterinario)
        response = current_app.response_class(pdf, mimetype='application/pdf')
        disposition = 'inline' if request.args.get('inline') == '1' else 'attachment'
        response.headers['Content-Disposition'] = f'{disposition}; filename="exames-{bloco.id}.pdf"'
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    ofertas_exames = _build_exame_offers(bloco, clinica)
    total_contratavel = sum(o['price'] for o in ofertas_exames if not o['is_paid'])
    total_contratavel_display = f'R$ {float(total_contratavel):.2f}'.replace('.', ',')
    bloco_pago = bool(
        getattr(bloco, 'payment_status', None) in ('paid', 'approved', 'completed')
        or (ofertas_exames and all(o['is_paid'] for o in ofertas_exames))
    )

    return render_template(
        'orcamentos/imprimir_exames.html',
        bloco=bloco,
        animal=animal,
        tutor=tutor,
        clinica=clinica,
        veterinario=veterinario,
        ofertas_exames=ofertas_exames,
        total_contratavel=total_contratavel,
        total_contratavel_display=total_contratavel_display,
        bloco_pago=bloco_pago,
    )


@bp.route('/bloco_exames/<int:bloco_id>/contratar', methods=['GET', 'POST'])
@csrf.exempt
def contratar_bloco_exames(bloco_id):
    bloco = BlocoExames.query.get_or_404(bloco_id)
    animal = bloco.animal
    tutor = animal.owner if animal else None

    # Suporte a acesso por link assinado (ex: enviado por WhatsApp para o tutor)
    token = request.args.get('token')
    if token and not current_user.is_authenticated:
        token_user = _first_access_user_from_signed_token(token) if token else None
        if token_user and tutor and token_user.id == tutor.id:
            login_user(token_user, remember=True)

    if not current_user.is_authenticated:
        if request.accept_mimetypes.accept_json or request.is_json:
            return jsonify({'success': False, 'message': 'Autenticação necessária.'}), 401
        return redirect(url_for('login_view', next=request.full_path or request.path))

    # Resolução robusta da clínica equivalente a imprimir_bloco_exames
    consulta = animal.consultas[-1] if animal and animal.consultas else None
    veterinario = consulta.veterinario if consulta else None
    if not veterinario and current_user.is_authenticated and getattr(current_user, 'worker', None) == 'veterinario':
        veterinario = current_user
    clinica = consulta.clinica if consulta and consulta.clinica else None
    if not clinica and veterinario and getattr(veterinario, 'veterinario', None):
        vet = veterinario.veterinario
        if vet and vet.clinica:
            clinica = vet.clinica
    if not clinica:
        clinica = getattr(animal, 'clinica', None)
    if not clinica:
        clinica_id = request.args.get('clinica_id', type=int)
        if clinica_id:
            clinica = Clinica.query.get(clinica_id)
    if not clinica:
        clinica = Clinica.query.get(1)

    owner_access = _current_user_owns_animal(animal)
    clinic_access = bool(clinica and can_view_clinic(current_user, clinica.id))
    is_admin = _is_global_admin(current_user)

    if not owner_access and not clinic_access and not is_admin:
        abort(403)

    ofertas = _build_exame_offers(bloco, clinica)
    exame_id = request.args.get('exame_id', type=int)
    if not exame_id and (request.is_json or request.accept_mimetypes.accept_json):
        data = request.get_json(silent=True) or {}
        exame_id = data.get('exame_id')

    if exame_id:
        try:
            exame_id = int(exame_id)
            filtered = [o for o in ofertas if o['exame_id'] == exame_id]
            if filtered:
                ofertas = filtered
        except (ValueError, TypeError):
            pass

    ofertas_a_pagar = [o for o in ofertas if not o['is_paid']]
    if not ofertas_a_pagar:
        msg = 'Todos os exames disponíveis já foram contratados ou pagos.' if ofertas else 'Nenhum exame contratável disponível neste bloco.'
        if request.accept_mimetypes.accept_json or request.is_json:
            return jsonify({'success': False, 'message': msg}), 400
        flash(msg, 'info')
        return redirect(url_for('consulta_routes.imprimir_bloco_exames', bloco_id=bloco.id))

    items = [
        PaymentItemDTO(
            item_id=str(o['service_id']),
            title=str(o['title'])[:60],
            quantity=1,
            unit_price=float(o['price']),
        )
        for o in ofertas_a_pagar
    ]

    back_url = url_for(
        'consulta_routes.imprimir_bloco_exames',
        bloco_id=bloco.id,
        _external=True,
    )

    try:
        preference = create_payment_preference(
            PaymentPreferenceDTO(
                items=items,
                external_reference=f'bloco_exames-{bloco.id}',
                back_url=back_url,
            ),
            _criar_preferencia_pagamento,
        )
    except PaymentPreferenceError as exc:
        if request.accept_mimetypes.accept_json or request.is_json:
            return jsonify({'success': False, 'message': str(exc)}), exc.status_code
        flash(str(exc), 'danger')
        return redirect(url_for('consulta_routes.imprimir_bloco_exames', bloco_id=bloco.id))

    bloco.payment_link = preference.payment_url
    bloco.payment_reference = preference.payment_reference
    bloco.payment_status = 'pending'
    db.session.commit()

    if request.accept_mimetypes.accept_json or request.is_json:
        return jsonify({
            'success': True,
            'payment_url': preference.payment_url,
            'payment_reference': preference.payment_reference,
            'message': 'Link de pagamento gerado com sucesso.',
        })

    return redirect(preference.payment_url)


@bp.route('/bloco_exames/<int:bloco_id>/deletar', methods=['POST'])
@login_required
def deletar_bloco_exames(bloco_id):
    bloco = BlocoExames.query.get_or_404(bloco_id)
    if not can_act_as_veterinarian(current_user):
        if request.accept_mimetypes.accept_json:
            return jsonify(success=False,
                           message=veterinarian_denial_message('Apenas veterinários podem excluir blocos de exames.')), 403
        flash(veterinarian_denial_message('Apenas veterinários podem excluir blocos de exames.'), 'danger')
        return redirect(_sanitize_login_next_url(request.referrer, fallback=url_for('index')))

    animal_id = bloco.animal_id
    db.session.delete(bloco)
    db.session.commit()

    if request.accept_mimetypes.accept_json:
        animal = get_animal_or_404(animal_id)
        historico_html = render_template('partials/historico_exames.html',
                                         animal=animal)
        return jsonify(success=True, html=historico_html)

    flash('Bloco de exames excluído com sucesso!', 'info')
    return redirect(url_for('consulta_direct', animal_id=animal_id))


@bp.route('/bloco_exames/<int:bloco_id>/editar', methods=['GET'])
@login_required
def editar_bloco_exames(bloco_id):
    bloco = BlocoExames.query.get_or_404(bloco_id)
    ensure_clinic_access(getattr(bloco.animal, 'clinica_id', None))
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem editar exames.')}), 403
    return render_template('orcamentos/editar_bloco_exames.html', bloco=bloco)


@bp.route('/exame/<int:exame_id>', methods=['PUT', 'DELETE'])
@login_required
def alterar_exame(exame_id):
    exame = ExameSolicitado.query.get_or_404(exame_id)
    ensure_clinic_access(getattr(exame.bloco.animal, 'clinica_id', None))

    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'error': veterinarian_denial_message('Permissão negada.')}), 403

    if request.method == 'DELETE':
        try:
            db.session.delete(exame)
            db.session.commit()
            return jsonify({'success': True})
        except Exception as e:
            db.session.rollback()
            print('Erro ao excluir exame:', e)
            return jsonify({'success': False, 'error': 'Erro ao excluir exame.'}), 500

    data = request.get_json(silent=True) or {}
    exame.nome = data.get('nome', exame.nome)
    exame.justificativa = data.get('justificativa', exame.justificativa)
    exame.status = data.get('status', exame.status)
    exame.resultado = data.get('resultado', exame.resultado)
    performed_at = data.get('performed_at')
    if performed_at:
        try:
            exame.performed_at = datetime.fromisoformat(performed_at)
        except ValueError:
            pass

    try:
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        print('Erro ao editar exame:', e)
        return jsonify({'success': False, 'error': 'Erro ao editar exame.'}), 500


@bp.route('/bloco_exames/<int:bloco_id>/atualizar', methods=['POST'])
@login_required
def atualizar_bloco_exames(bloco_id):
    bloco = BlocoExames.query.get_or_404(bloco_id)
    ensure_clinic_access(getattr(bloco.animal, 'clinica_id', None))
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinarios podem editar a solicitacao de exames.')}), 403

    dados = request.get_json(silent=True) or {}

    bloco.observacoes_gerais = dados.get('observacoes_gerais', '')

    # ---------- mapeia exames já existentes ----------
    existentes = {e.id: e for e in bloco.exames}
    enviados_ids = set()

    for ex_json in dados.get('exames', []):
        ex_id = ex_json.get('id')
        nome  = ex_json.get('nome', '').strip()
        just  = ex_json.get('justificativa', '').strip()

        if not nome:                 # pulamos entradas vazias
            continue

        if ex_id and ex_id in existentes:
            # --- atualizar exame já salvo ---
            exame = existentes[ex_id]
            exame.nome = nome
            exame.justificativa = just
            enviados_ids.add(ex_id)
        else:
            # --- criar exame novo ---
            novo = ExameSolicitado(
                bloco=bloco,
                nome=nome,
                justificativa=just,
                status='pendente',
            )
            db.session.add(novo)

    # ---------- remover os que ficaram de fora ----------
    for ex in bloco.exames:
        if ex.id not in enviados_ids and ex.id in existentes:
            db.session.delete(ex)

    db.session.commit()

    historico_html = render_template(
        'partials/historico_exames.html',
        animal=bloco.animal
    )
    return jsonify(success=True, html=historico_html)


@bp.route('/bloco_exames/<int:bloco_id>/realizacao', methods=['POST'])
@login_required
def atualizar_realizacao_exames(bloco_id):
    bloco = BlocoExames.query.get_or_404(bloco_id)
    ensure_clinic_access(getattr(bloco.animal, 'clinica_id', None))

    worker = (getattr(current_user, 'worker', None) or '').lower()
    if not (can_act_as_veterinarian(current_user) or worker == 'colaborador' or current_user.role == 'admin'):
        return jsonify({'success': False, 'message': 'Apenas profissionais da clinica podem registrar realizacao de exames.'}), 403

    if request.form or request.files:
        dados = json.loads(request.form.get('payload') or '{}')
    else:
        dados = request.get_json(silent=True) or {}

    existentes = {
        e.id: e
        for e in ExameSolicitado.query.filter_by(bloco_id=bloco.id).all()
    }
    exames_relacionados = {e.id: e for e in bloco.exames}
    allowed_statuses = {'pendente', 'concluido', 'cancelado'}
    notificacao_solicitada = bool(dados.get('notificar_solicitante'))
    mensagem_laudo = (dados.get('mensagem_laudo') or '').strip()
    exames_concluidos = []
    updates_exames = []

    for ex_json in dados.get('exames', []):
        try:
            ex_id = int(ex_json.get('id'))
        except (TypeError, ValueError):
            continue
        exame = existentes.get(ex_id)
        if not exame:
            exame = ExameSolicitado.query.filter_by(id=ex_id, bloco_id=bloco.id).first()
        if not exame:
            continue
        exames_para_atualizar = [exame]
        exame_relacionado = exames_relacionados.get(ex_id)
        if exame_relacionado is not None and exame_relacionado is not exame:
            exames_para_atualizar.append(exame_relacionado)

        status = (ex_json.get('status') or 'pendente').strip().lower()
        if status not in allowed_statuses:
            status = 'pendente'
        resultado = (ex_json.get('resultado') or '').strip() or None
        for exame_alvo in exames_para_atualizar:
            exame_alvo.status = status
            exame_alvo.resultado = resultado
            if mensagem_laudo:
                exame_alvo.laudo_message = mensagem_laudo

        performed_at_str = (ex_json.get('performed_at') or '').strip()
        if performed_at_str:
            try:
                performed_at = datetime.fromisoformat(performed_at_str)
            except ValueError:
                return jsonify({'success': False, 'message': 'Data de realizacao invalida.'}), 400
        else:
            performed_at = None
        for exame_alvo in exames_para_atualizar:
            exame_alvo.performed_at = performed_at

        arquivo_laudo = request.files.get(f'laudo_{ex_id}')
        if arquivo_laudo and arquivo_laudo.filename:
            original_filename = secure_filename(arquivo_laudo.filename)
            _, ext = os.path.splitext(original_filename)
            filename = f"{uuid.uuid4().hex}{ext.lower()}"
            laudo_url = upload_to_s3(arquivo_laudo, filename, folder='laudos_exames')
            if not laudo_url:
                return jsonify({'success': False, 'message': 'Nao foi possivel enviar o arquivo do laudo.'}), 500
            exame.laudo_url = laudo_url
            exame.laudo_filename = original_filename
            exame.laudo_uploaded_at = datetime.now(BR_TZ)
            for exame_alvo in exames_para_atualizar:
                exame_alvo.laudo_url = laudo_url
                exame_alvo.laudo_filename = original_filename
                exame_alvo.laudo_uploaded_at = exame.laudo_uploaded_at

        updates_exames.append({
            'status': exame.status,
            'resultado': exame.resultado,
            'performed_at': exame.performed_at,
            'laudo_url': exame.laudo_url,
            'laudo_filename': exame.laudo_filename,
            'laudo_uploaded_at': exame.laudo_uploaded_at,
            'laudo_message': exame.laudo_message,
            'exame_id': ex_id,
            'bloco_id': bloco.id,
        })

        if exame.status == 'concluido' and (exame.resultado or exame.laudo_url):
            exames_concluidos.append(exame)

    if notificacao_solicitada and exames_concluidos:
        clinica = getattr(bloco.animal, 'clinica', None)
        clinic_id = getattr(bloco.animal, 'clinica_id', None)
        animal_nome = getattr(bloco.animal, 'name', 'paciente') or 'paciente'
        exames_nomes = ', '.join(ex.nome for ex in exames_concluidos[:3])
        if len(exames_concluidos) > 3:
            exames_nomes = f"{exames_nomes} e mais {len(exames_concluidos) - 3}"
        texto_base = mensagem_laudo or 'O laudo do exame ja esta disponivel no historico de exames.'
        aviso = f"{texto_base} Paciente: {animal_nome}. Exame(s): {exames_nomes}."

        if clinic_id and _ensure_clinic_notifications_table():
            db.session.add(
                ClinicNotification(
                    clinic_id=clinic_id,
                    title='Laudo de exame disponivel',
                    message=aviso,
                    type='info',
                    month=datetime.now(BR_TZ).date().replace(day=1),
                )
            )

        clinic_owner_id = getattr(clinica, 'owner_id', None)
        if clinic_owner_id:
            db.session.add(
                Notification(
                    user_id=clinic_owner_id,
                    message=aviso,
                    channel='app',
                    kind='exam_report',
                )
            )

    db.session.flush()
    historico_html = render_template(
        'partials/historico_exames.html',
        animal=bloco.animal
    )
    for update_params in updates_exames:
        db.session.execute(
            text(
                """
                UPDATE exame_solicitado
                   SET status = :status,
                       resultado = :resultado,
                       performed_at = :performed_at,
                       laudo_url = :laudo_url,
                       laudo_filename = :laudo_filename,
                       laudo_uploaded_at = :laudo_uploaded_at,
                       laudo_message = :laudo_message
                 WHERE id = :exame_id AND bloco_id = :bloco_id
                """
            ),
            update_params,
        )
    db.session.commit()
    return jsonify(success=True, html=historico_html)


LAUDO_BLOCO_EXTENSOES = {'.pdf', '.jpg', '.jpeg', '.png', '.webp'}


def _pode_anexar_laudo_exames(user):
    worker = (getattr(user, 'worker', None) or '').lower()
    return bool(can_act_as_veterinarian(user) or worker == 'colaborador' or user.role == 'admin')


def _ler_data_realizacao_laudo(valor):
    valor = (valor or '').strip()
    if not valor:
        return datetime.now(BR_TZ)
    return datetime.fromisoformat(valor)


def _armazenar_laudo_bloco(arquivo):
    """Valida e guarda o arquivo integral do laudo. Retorna (url, nome) ou erro."""
    if not arquivo or not arquivo.filename:
        return None, None, 'Selecione o arquivo do laudo.'
    original_filename = secure_filename(arquivo.filename) or 'laudo.pdf'
    _, ext = os.path.splitext(original_filename)
    ext = ext.lower()
    if ext not in LAUDO_BLOCO_EXTENSOES:
        return None, None, 'Envie o laudo em PDF ou imagem (JPG, PNG ou WEBP).'
    laudo_url = upload_to_s3(arquivo, f"{uuid.uuid4().hex}{ext}", folder='laudos_exames')
    if not laudo_url:
        return None, None, 'Nao foi possivel enviar o arquivo do laudo.'
    return laudo_url, original_filename, None


def _aplicar_laudo_aos_exames(exames, laudo_url, laudo_filename, performed_at):
    enviado_em = datetime.now(BR_TZ)
    for exame in exames:
        exame.laudo_url = laudo_url
        exame.laudo_filename = laudo_filename
        exame.laudo_uploaded_at = enviado_em
        if (exame.status or 'pendente') == 'pendente':
            exame.status = 'concluido'
        if not exame.performed_at:
            exame.performed_at = performed_at


@bp.route('/bloco_exames/<int:bloco_id>/laudo', methods=['POST'])
@login_required
def anexar_laudo_bloco_exames(bloco_id):
    """Anexa o laudo completo (um unico arquivo) a todos os exames do bloco."""
    bloco = BlocoExames.query.get_or_404(bloco_id)
    ensure_clinic_access(getattr(bloco.animal, 'clinica_id', None))
    if not _pode_anexar_laudo_exames(current_user):
        return jsonify({'success': False, 'message': 'Apenas profissionais da clinica podem anexar laudos de exames.'}), 403
    if not bloco.exames:
        return jsonify({'success': False, 'message': 'Este bloco nao tem exames para receber o laudo.'}), 400
    try:
        performed_at = _ler_data_realizacao_laudo(request.form.get('data_realizacao'))
    except ValueError:
        return jsonify({'success': False, 'message': 'Data de realizacao invalida.'}), 400

    laudo_url, laudo_filename, erro = _armazenar_laudo_bloco(request.files.get('laudo'))
    if erro:
        return jsonify({'success': False, 'message': erro}), 400

    _aplicar_laudo_aos_exames(bloco.exames, laudo_url, laudo_filename, performed_at)
    db.session.commit()
    historico_html = render_template('partials/historico_exames.html', animal=bloco.animal)
    return jsonify(success=True, html=historico_html, bloco_id=bloco.id)


@bp.route('/animal/<int:animal_id>/bloco_exames/laudo', methods=['POST'])
@login_required
def registrar_exame_com_laudo(animal_id):
    """Registra um exame recebido apenas com o arquivo integral do laudo."""
    animal = get_animal_or_404(animal_id)
    if not _pode_anexar_laudo_exames(current_user):
        return jsonify({'success': False, 'message': 'Apenas profissionais da clinica podem anexar laudos de exames.'}), 403
    try:
        performed_at = _ler_data_realizacao_laudo(request.form.get('data_realizacao'))
    except ValueError:
        return jsonify({'success': False, 'message': 'Data de realizacao invalida.'}), 400

    nomes = [
        nome.strip()[:120]
        for nome in re.split(r'[,;\n]+', request.form.get('nomes') or '')
        if nome.strip()
    ] or ['Laudo de exame']

    laudo_url, laudo_filename, erro = _armazenar_laudo_bloco(request.files.get('laudo'))
    if erro:
        return jsonify({'success': False, 'message': erro}), 400

    observacoes = (request.form.get('observacoes') or '').strip() or None
    bloco = BlocoExames(animal_id=animal.id, observacoes_gerais=observacoes)
    db.session.add(bloco)
    exames = [ExameSolicitado(bloco=bloco, nome=nome, status='pendente') for nome in nomes]
    db.session.add_all(exames)
    _aplicar_laudo_aos_exames(exames, laudo_url, laudo_filename, performed_at)
    db.session.commit()
    historico_html = render_template('partials/historico_exames.html', animal=animal)
    return jsonify(success=True, html=historico_html, bloco_id=bloco.id)


@bp.route('/novo_atendimento')
@login_required
def novo_atendimento():
    if not can_act_as_veterinarian(current_user):
        flash(veterinarian_denial_message('Apenas veterinários podem acessar esta página.'), 'danger')
        return redirect(url_for('index'))

    tutor_form = EditProfileForm()
    return render_template('agendamentos/novo_atendimento.html', tutor_form=tutor_form)


@bp.route("/appointments/<int:appointment_id>/close", methods=["GET", "POST"])
@login_required
def appointment_close(appointment_id: int):
    appointment = Appointment.query.get_or_404(appointment_id)
    if not appointment.clinica_id:
        abort(403)

    clinic_id = current_user_clinic_id()
    if clinic_id and appointment.clinica_id != clinic_id and (current_user.role or "").lower() != "admin":
        abort(403)

    consulta = appointment.consulta
    items = list(consulta.orcamento_items) if consulta and consulta.orcamento_items else []
    service_items = [item for item in items if item.servico_id]
    product_items = [item for item in items if not item.servico_id]

    nfse_document = (
        FiscalDocument.query.filter_by(
            related_type="appointment",
            related_id=appointment.id,
            doc_type=FiscalDocumentType.NFSE,
        )
        .order_by(FiscalDocument.created_at.desc())
        .first()
    )
    nfe_document = (
        FiscalDocument.query.filter_by(
            related_type="appointment",
            related_id=appointment.id,
            doc_type=FiscalDocumentType.NFE,
        )
        .order_by(FiscalDocument.created_at.desc())
        .first()
    )

    if request.method == "POST":
        if not appointment.clinica or not appointment.clinica.fiscal_emitter:
            flash("Clínica sem emissor fiscal configurado.", "warning")
        else:
            result = close_appointment(appointment)
            nfse_document = result.nfse_document
            nfe_document = result.nfe_document
            if not service_items and not product_items:
                flash("Nenhum item fiscal para emissão.", "warning")
            else:
                flash("Fechamento fiscal enfileirado.", "success")

    return render_template(
        "appointment_close.html",
        appointment=appointment,
        consulta=consulta,
        service_items=service_items,
        product_items=product_items,
        nfse_document=nfse_document,
        nfe_document=nfe_document,
    )


@bp.route('/servico', methods=['POST'])
@login_required
def criar_servico_clinica():
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem adicionar itens.')}), 403
    data = request.get_json(silent=True) or {}
    descricao = data.get('descricao')
    valor = data.get('valor')
    procedure_code = (data.get('procedure_code') or '').strip() or None
    if not descricao or valor is None:
        return jsonify({'success': False, 'message': 'Dados incompletos.'}), 400
    clinica_id = acting_clinic_id(current_user)
    servico = ServicoClinica(
        descricao=descricao,
        valor=valor,
        clinica_id=clinica_id,
        procedure_code=procedure_code,
    )
    db.session.add(servico)
    db.session.commit()
    return jsonify({
        'id': servico.id,
        'descricao': servico.descricao,
        'valor': float(servico.valor),
        'procedure_code': servico.procedure_code,
    }), 201


@bp.route('/imprimir_orcamento/<int:consulta_id>')
@login_required
def imprimir_orcamento(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    animal = consulta.animal
    tutor = animal.owner
    veterinario = consulta.veterinario
    clinica = consulta.clinica or (
        veterinario.veterinario.clinica if veterinario and veterinario.veterinario else None
    )
    if request.args.get('pdf') in ('inline', 'download'):
        from services.orcamento_pdf import gerar_pdf_orcamento
        pdf = gerar_pdf_orcamento(itens=consulta.orcamento_items, total=consulta.total_orcamento, clinica=clinica,
                                  veterinario=veterinario, printing_user=pessoa_no_documento(current_user),
                                  printed_at=datetime.now(BR_TZ), animal=animal, tutor=tutor)
        response = current_app.response_class(pdf, mimetype='application/pdf')
        disposition = 'inline' if request.args['pdf'] == 'inline' else 'attachment'
        response.headers['Content-Disposition'] = f'{disposition}; filename="orcamento.pdf"'
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    return render_template(
        'orcamentos/imprimir_orcamento.html',
        itens=consulta.orcamento_items,
        total=consulta.total_orcamento,
        animal=animal,
        tutor=tutor,
        clinica=clinica,
        veterinario=veterinario,
        printing_user=pessoa_no_documento(current_user),
        printed_at=datetime.now(BR_TZ),
    )


@bp.route('/imprimir_bloco_orcamento/<int:bloco_id>')
@login_required
def imprimir_bloco_orcamento(bloco_id):
    bloco = BlocoOrcamento.query.get_or_404(bloco_id)
    animal = bloco.animal
    owner_access = _current_user_owns_animal(animal)
    if not owner_access:
        ensure_clinic_access(bloco.clinica_id)
    tutor = animal.owner
    consulta = animal.consultas[-1] if animal.consultas else None
    veterinario = get_responsible_veterinarian(
        getattr(bloco, 'saved_by', None),
        consulta.veterinario if consulta else None,
        fallback=pessoa_no_documento(current_user) if can_act_as_veterinarian(current_user) else None,
    )
    clinica = consulta.clinica if consulta and consulta.clinica else bloco.clinica
    if request.args.get('pdf') in ('inline', 'download'):
        from services.orcamento_pdf import gerar_pdf_orcamento
        pdf = gerar_pdf_orcamento(itens=bloco.itens, total=bloco.total, clinica=clinica,
                                  veterinario=veterinario, printing_user=pessoa_no_documento(current_user),
                                  printed_at=datetime.now(BR_TZ), animal=animal, tutor=tutor)
        response = current_app.response_class(pdf, mimetype='application/pdf')
        disposition = 'inline' if request.args['pdf'] == 'inline' else 'attachment'
        response.headers['Content-Disposition'] = f'{disposition}; filename="orcamento.pdf"'
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    return render_template(
        'orcamentos/imprimir_orcamento.html',
        itens=bloco.itens,
        total=bloco.total,
        animal=animal,
        tutor=tutor,
        clinica=clinica,
        veterinario=veterinario,
        printing_user=pessoa_no_documento(current_user),
        printed_at=datetime.now(BR_TZ),
        return_url=url_for('ficha_animal', animal_id=animal.id) if owner_access else url_for('consulta_direct', animal_id=animal.id),
    )


@bp.route('/orcamento/<int:orcamento_id>/imprimir')
@login_required
def imprimir_orcamento_padrao(orcamento_id):
    orcamento = Orcamento.query.get_or_404(orcamento_id)
    if not can_view_budget(current_user, orcamento.clinica_id, orcamento.consulta_id):
        abort(404)
    if request.args.get('pdf') in ('inline', 'download'):
        from services.orcamento_pdf import gerar_pdf_orcamento
        pdf = gerar_pdf_orcamento(itens=orcamento.items, total=orcamento.total, clinica=orcamento.clinica,
                                  veterinario=current_user, printing_user=pessoa_no_documento(current_user),
                                  printed_at=datetime.now(BR_TZ), padrao=True)
        response = current_app.response_class(pdf, mimetype='application/pdf')
        disposition = 'inline' if request.args['pdf'] == 'inline' else 'attachment'
        response.headers['Content-Disposition'] = f'{disposition}; filename="orcamento.pdf"'
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    return render_template(
        'orcamentos/imprimir_orcamento_padrao.html',
        itens=orcamento.items,
        total=orcamento.total,
        clinica=orcamento.clinica,
        orcamento=orcamento,
        veterinario=current_user,
        printing_user=pessoa_no_documento(current_user),
        printed_at=datetime.now(BR_TZ),
    )


@bp.route('/pagar_orcamento/<int:bloco_id>', methods=['GET', 'POST'])
@login_required
def pagar_orcamento(bloco_id):
    bloco = BlocoOrcamento.query.get_or_404(bloco_id)
    animal = bloco.animal
    owner_access = _current_user_owns_animal(animal)
    if not owner_access:
        ensure_clinic_access(bloco.clinica_id)
    if not bloco.itens:
        if owner_access and not request.accept_mimetypes.accept_json:
            flash('Nenhum item no orçamento.', 'warning')
            return redirect(url_for('imprimir_bloco_orcamento', bloco_id=bloco.id))
        if request.accept_mimetypes.accept_json:
            return jsonify({'success': False, 'message': 'Nenhum item no orçamento.'}), 400
        flash('Nenhum item no orçamento.', 'warning')
        return redirect(url_for('consulta_direct', animal_id=bloco.animal_id))

    items = [
        PaymentItemDTO(
            item_id=str(it.id),
            title=it.descricao,
            quantity=1,
            unit_price=float(it.valor),
        )
        for it in bloco.itens
    ]

    try:
        back_url = url_for(
            'imprimir_bloco_orcamento',
            bloco_id=bloco.id,
            _external=True,
        ) if owner_access else url_for(
            'consulta_direct',
            animal_id=bloco.animal_id,
            _external=True,
        )
        preference = create_payment_preference(
            PaymentPreferenceDTO(
                items=items,
                external_reference=f'bloco_orcamento-{bloco.id}',
                back_url=back_url,
            ),
            _criar_preferencia_pagamento,
        )
    except PaymentPreferenceError as exc:
        if request.accept_mimetypes.accept_json:
            return jsonify({'success': False, 'message': str(exc)}), exc.status_code
        flash(str(exc), 'danger')
        if owner_access:
            return redirect(url_for('imprimir_bloco_orcamento', bloco_id=bloco.id))
        return redirect(url_for('consulta_direct', animal_id=bloco.animal_id))

    apply_payment_to_bloco(
        bloco=bloco,
        preference=preference,
        sync_payment_classification=_sync_orcamento_payment_classification,
    )

    tutor = getattr(animal, 'owner', None)
    tutor_user_id = getattr(animal, 'user_id', None)
    tutor_phone = getattr(tutor, 'phone', None) if tutor else None
    tutor_name = getattr(tutor, 'name', 'tutor') if tutor else 'tutor'
    animal_name = getattr(animal, 'name', 'pet')
    app_message_sent = False
    whatsapp_url = None
    message_content = (
        f'Olá, {tutor_name}.\n\n'
        f'O orçamento de {animal_name} foi finalizado e o link de pagamento está disponível:\n'
        f'{preference.payment_url}\n\n'
        'Para concluir, acesse o link acima e siga as instruções de pagamento.'
    )

    if tutor_phone:
        whatsapp_url = (
            f'https://api.whatsapp.com/send?phone={formatar_telefone(tutor_phone)}'
            f'&text={quote_plus(message_content)}'
        )

    if tutor_user_id:
        try:
            db.session.add(
                Message(
                    sender_id=current_user.id,
                    receiver_id=tutor_user_id,
                    animal_id=animal.id,
                    clinica_id=bloco.clinica_id,
                    content=message_content,
                    lida=False,
                )
            )
            db.session.commit()
            app_message_sent = True
        except Exception:  # pragma: no cover - avoid breaking payment flow on chat failure
            db.session.rollback()
            current_app.logger.exception(
                'Falha ao registrar mensagem interna de pagamento para bloco %s',
                bloco.id,
            )

    if request.accept_mimetypes.accept_json:
        historico_html = _render_orcamento_history(bloco.animal, bloco.clinica_id)
        return jsonify({
            'success': True,
            'whatsapp_url': whatsapp_url,
            'app_message_sent': app_message_sent,
            'payment_status': preference.payment_status,
            'html': historico_html,
            'message': 'Link de pagamento gerado com sucesso.'
        })
    return redirect(preference.payment_url)


@bp.route('/orcamento/<int:orcamento_id>/pagar', methods=['POST'])
@login_required
def gerar_link_pagamento_orcamento(orcamento_id):
    orcamento = Orcamento.query.get_or_404(orcamento_id)
    if not can_manage_budget(current_user, orcamento.clinica_id, orcamento.consulta_id):
        abort(404)
    if not orcamento.items:
        return jsonify({'success': False, 'message': 'Nenhum item no orçamento.'}), 400

    items = [
        PaymentItemDTO(
            item_id=str(item.id),
            title=item.descricao,
            quantity=1,
            unit_price=float(item.valor),
        )
        for item in orcamento.items
    ]

    try:
        preference = create_payment_preference(
            PaymentPreferenceDTO(
                items=items,
                external_reference=f'orcamento-{orcamento.id}',
                back_url=url_for(
                    'clinic_detail',
                    clinica_id=orcamento.clinica_id,
                    _external=True,
                ),
            ),
            _criar_preferencia_pagamento,
        )
    except PaymentPreferenceError as exc:
        return jsonify({'success': False, 'message': str(exc)}), exc.status_code

    apply_payment_to_orcamento(
        orcamento=orcamento,
        preference=preference,
        sync_payment_classification=_sync_orcamento_payment_classification,
    )

    payment_status_label = ORCAMENTO_PAYMENT_STATUS_LABELS.get(
        orcamento.payment_status, orcamento.payment_status
    )
    payment_status_style = ORCAMENTO_PAYMENT_STATUS_STYLES.get(
        orcamento.payment_status, 'secondary'
    )

    return jsonify({
        'success': True,
        'payment_link': preference.payment_url,
        'payment_status': preference.payment_status,
        'payment_status_label': payment_status_label,
        'payment_status_style': payment_status_style,
        'status': orcamento.status,
        'status_label': ORCAMENTO_STATUS_LABELS.get(orcamento.status, orcamento.status),
        'status_style': ORCAMENTO_STATUS_STYLES.get(orcamento.status, 'secondary'),
        'updated_at': orcamento.updated_at.isoformat() if orcamento.updated_at else None,
        'message': 'Link de pagamento gerado com sucesso.',
    })


@bp.route('/consulta/<int:consulta_id>/pagar_orcamento')
@login_required
def pagar_consulta_orcamento(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    if not consulta.orcamento_items:
        flash('Nenhum item no orçamento.', 'warning')
        return redirect(url_for('consulta_direct', animal_id=consulta.animal_id))

    items = [
        {
            'id': str(it.id),
            'title': it.descricao,
            'quantity': 1,
            'unit_price': float(it.valor),
        }
        for it in consulta.orcamento_items
    ]

    back_urls = {
        s: url_for('consulta_direct', animal_id=consulta.animal_id, _external=True)
        for s in ('success', 'failure', 'pending')
    }
    preference_data = {
        'items': items,
        'external_reference': f'consulta-{consulta.id}',
        'notification_url': _mercadopago_notification_url(),
        'statement_descriptor': current_app.config.get('MERCADOPAGO_STATEMENT_DESCRIPTOR'),
        'back_urls': back_urls,
    }
    if _mp_auto_return_enabled(back_urls):
        preference_data['auto_return'] = 'approved'

    try:
        resp = mp_sdk().preference().create(preference_data)
    except Exception:
        current_app.logger.exception('Erro de conexão com Mercado Pago')
        flash('Falha ao conectar com Mercado Pago.', 'danger')
        return redirect(url_for('consulta_direct', animal_id=consulta.animal_id))

    if resp.get('status') != 201:
        current_app.logger.error('MP error (HTTP %s): %s', resp.get('status'), redact_sensitive_text(str(resp)))
        flash('Erro ao iniciar pagamento.', 'danger')
        return redirect(url_for('consulta_direct', animal_id=consulta.animal_id))

    pref = resp['response']
    return redirect(pref['init_point'])


@bp.route('/consulta/<int:consulta_id>/orcamento_item', methods=['POST'])
@login_required
def adicionar_orcamento_item(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem adicionar itens.')}), 403
    data = request.get_json(silent=True) or {}
    clinic_id = _coerce_int(data.get('clinica_id'))
    if clinic_id is None:
        return jsonify({'success': False, 'message': 'Clínica obrigatória.'}), 400
    if not can_manage_budget(current_user, clinic_id, consulta.id):
        abort(404)
    if consulta.clinica_id and consulta.clinica_id != clinic_id:
        return jsonify({'success': False, 'message': 'Consulta pertence a outra clínica.'}), 400
    if not consulta.clinica_id:
        consulta.clinica_id = clinic_id
    servico_id = data.get('servico_id')
    descricao = data.get('descricao')
    valor = data.get('valor')
    procedure_code = (data.get('procedure_code') or '').strip() or None
    payer_type = data.get('payer_type') or default_payer_type_for_consulta(consulta)
    if payer_type not in PAYER_TYPE_LABELS:
        return jsonify({'success': False, 'message': 'Tipo de pagador inválido.'}), 400

    servico = None
    if servico_id:
        servico = ServicoClinica.query.get(servico_id)
        if not servico:
            return jsonify({'success': False, 'message': 'Item não encontrado.'}), 404
        if servico.clinica_id and servico.clinica_id != clinic_id:
            return jsonify({'success': False, 'message': 'Item indisponível para esta clínica.'}), 403
        descricao = servico.descricao
        if valor is None:
            valor = servico.valor
        if not procedure_code:
            procedure_code = servico.procedure_code

    if not descricao or valor is None:
        return jsonify({'success': False, 'message': 'Dados incompletos.'}), 400
    orcamento = None
    orcamento = consulta.orcamento
    if not orcamento:
        desc = f"Orçamento da consulta {consulta.id} - {consulta.animal.name}"
        orcamento = Orcamento(
            clinica_id=clinic_id,
            consulta_id=consulta.id,
            descricao=desc,
        )
        db.session.add(orcamento)
        db.session.flush()

    item = OrcamentoItem(
        consulta_id=consulta.id,
        orcamento_id=orcamento.id if orcamento else None,
        descricao=descricao,
        valor=valor,
        servico_id=servico.id if servico else None,
        clinica_id=clinic_id,
        procedure_code=procedure_code,
        payer_type=payer_type,
    )
    db.session.add(item)
    db.session.commit()
    return jsonify({
        'id': item.id,
        'descricao': item.descricao,
        'valor': float(item.valor),
        'total': float(consulta.total_orcamento),
        'payer_type': item.payer_type,
        'payer_label': payer_type_label(item.payer_type),
        'coverage_status': item.coverage_status,
        'coverage_label': coverage_label(item.coverage_status),
        'coverage_badge': coverage_badge(item.coverage_status),
        'coverage_message': item.coverage_message,
    }), 201


@bp.route('/consulta/orcamento_item/<int:item_id>', methods=['DELETE'])
@login_required
def deletar_orcamento_item(item_id):
    item = OrcamentoItem.query.get_or_404(item_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem remover itens.')}), 403
    consulta = item.consulta
    if not can_manage_budget(current_user, consulta.clinica_id, consulta.id):
        abort(404)
    db.session.delete(item)
    db.session.commit()
    return jsonify({'total': float(consulta.total_orcamento)}), 200


@bp.route('/consulta/<int:consulta_id>/bloco_orcamento', methods=['POST'])
@login_required
def salvar_bloco_orcamento(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem salvar orçamento.')}), 403
    if not consulta.orcamento_items:
        return jsonify({'success': False, 'message': 'Nenhum item no orçamento.'}), 400
    data = request.get_json(silent=True) or {}
    clinic_id = _coerce_int(data.get('clinica_id'))
    if clinic_id is None:
        return jsonify({'success': False, 'message': 'Clínica obrigatória.'}), 400
    if not can_manage_budget(current_user, clinic_id, consulta.id):
        abort(404)
    if consulta.clinica_id and consulta.clinica_id != clinic_id:
        return jsonify({'success': False, 'message': 'Consulta pertence a outra clínica.'}), 400
    if not consulta.clinica_id:
        consulta.clinica_id = clinic_id
    discount_percent = data.get('discount_percent')
    discount_value = data.get('discount_value')
    tutor_notes = (data.get('tutor_notes') or '').strip() or None
    bloco = BlocoOrcamento(
        animal_id=consulta.animal_id,
        clinica_id=clinic_id,
        tutor_notes=tutor_notes,
        payment_status='draft'
    )
    db.session.add(bloco)
    db.session.flush()
    for item in list(consulta.orcamento_items):
        item.bloco_id = bloco.id
        item.consulta_id = None
        db.session.add(item)
    total_bruto = sum((item.valor for item in bloco.itens), Decimal('0.00'))
    total_particular = sum(
        (item.valor for item in bloco.itens if (item.payer_type or 'particular') == 'particular'),
        Decimal('0.00')
    )
    desconto_decimal = Decimal('0.00')
    try:
        if discount_value is not None:
            desconto_decimal = Decimal(str(discount_value))
        elif discount_percent is not None:
            percentual = Decimal(str(discount_percent))
            desconto_decimal = (total_particular * percentual) / Decimal('100')
    except Exception:
        desconto_decimal = Decimal('0.00')

    if desconto_decimal < 0:
        desconto_decimal = Decimal('0.00')
    if desconto_decimal > total_particular:
        desconto_decimal = total_particular

    bloco.discount_percent = None
    if discount_percent is not None:
        try:
            bloco.discount_percent = Decimal(str(discount_percent))
        except Exception:
            bloco.discount_percent = None
    bloco.discount_value = desconto_decimal if desconto_decimal else None
    bloco.net_total = total_bruto - desconto_decimal if total_bruto is not None else None
    if bloco.net_total is not None and bloco.net_total < 0:
        bloco.net_total = Decimal('0.00')
    db.session.commit()
    historico_html = _render_orcamento_history(consulta.animal, consulta.clinica_id)
    return jsonify({'success': True, 'html': historico_html})


@bp.route('/consulta/<int:consulta_id>/historico_orcamentos', methods=['GET'])
@login_required
def historico_orcamentos_partial(consulta_id):
    consulta = get_consulta_or_404(consulta_id)
    clinic_id = consulta.clinica_id or current_user_clinic_id() or getattr(consulta.animal, 'clinica_id', None)

    if clinic_id and not can_view_budget(current_user, clinic_id, consulta.id):
        abort(404)

    historico_html = _render_orcamento_history(consulta.animal, clinic_id)
    return jsonify({'success': True, 'html': historico_html})


@bp.route('/bloco_orcamento/<int:bloco_id>/deletar', methods=['POST'])
@login_required
def deletar_bloco_orcamento(bloco_id):
    bloco = BlocoOrcamento.query.get_or_404(bloco_id)
    if not can_manage_budget(current_user, bloco.clinica_id):
        abort(404)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem excluir.')}), 403
    animal_id = bloco.animal_id
    clinic_id = bloco.clinica_id
    db.session.delete(bloco)
    db.session.commit()
    if request.accept_mimetypes.accept_json:
        animal = Animal.query.get(animal_id)
        historico_html = _render_orcamento_history(
            animal,
            clinic_id or getattr(animal, 'clinica_id', None)
        )
        return jsonify({'success': True, 'html': historico_html})
    return redirect(url_for('consulta_direct', animal_id=animal_id))


@bp.route('/bloco_orcamento/<int:bloco_id>/editar', methods=['GET'])
@login_required
def editar_bloco_orcamento(bloco_id):
    bloco = BlocoOrcamento.query.get_or_404(bloco_id)
    if not can_manage_budget(current_user, bloco.clinica_id):
        abort(404)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem editar.')}), 403
    return render_template('orcamentos/editar_bloco_orcamento.html', bloco=bloco)


@bp.route('/bloco_orcamento/<int:bloco_id>/atualizar', methods=['POST'])
@login_required
def atualizar_bloco_orcamento(bloco_id):
    bloco = BlocoOrcamento.query.get_or_404(bloco_id)
    if not can_manage_budget(current_user, bloco.clinica_id):
        abort(404)
    if not can_act_as_veterinarian(current_user):
        return jsonify({'success': False, 'message': veterinarian_denial_message('Apenas veterinários podem editar.')}), 403

    data = request.get_json(silent=True) or {}
    clinic_id = _coerce_int(data.get('clinica_id'))
    if clinic_id is None:
        return jsonify({'success': False, 'message': 'Clínica obrigatória.'}), 400
    if not can_manage_budget(current_user, clinic_id):
        abort(404)
    if clinic_id != bloco.clinica_id:
        abort(404)
    itens = data.get('itens', [])

    for item in list(bloco.itens):
        db.session.delete(item)

    for it in itens:
        descricao = (it.get('descricao') or '').strip()
        valor = it.get('valor')
        if not descricao or valor is None:
            continue
        try:
            valor_decimal = Decimal(str(valor))
        except Exception:
            continue
        bloco.itens.append(
            OrcamentoItem(
                descricao=descricao,
                valor=valor_decimal,
                clinica_id=bloco.clinica_id,
            )
        )

    db.session.flush()
    _sync_orcamento_payment_classification(bloco)
    db.session.commit()

    historico_html = _render_orcamento_history(bloco.animal, bloco.clinica_id)
    return jsonify(success=True, html=historico_html)

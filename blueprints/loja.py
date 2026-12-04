"""Loja, carrinho, pagamentos (Mercado Pago) e entregas — views do domínio.

``mp_sdk``, ``upload_to_s3``, ``verify_mp_signature``, ``CheckoutForm``,
``_run_whatsapp_batch_selenium`` e ``_is_admin`` são late-bound via módulo app
(testes fazem monkeypatch desses nomes — contrato do antigo lazy_view).
"""
from security.redact import redact_sensitive_text

import json
import logging
import re
import subprocess
import sys
from helpers import user_has_worker
from datetime import datetime, timedelta
from decimal import Decimal
from security.redact import redact_sensitive_text

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required
from flask_wtf.csrf import CSRFError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload, selectinload
from werkzeug.utils import secure_filename

from extensions import csrf, db, mail
from flask_mail import Message as MailMessage
from forms import (
    AddToCartForm,
    CartAddressForm,
    DeliveryRequestForm,
    EditAddressForm,
    OrderItemForm,
    ProductPhotoForm,
    ProductUpdateForm,
)
from models import (
    BlocoOrcamento,
    CasaDeRacao,
    Clinica,
    ClinicInventoryItem,
    ClinicInventoryMovement,
    DataShareAccess,
    DataShareLog,
    DeliveryRequest,
    Endereco,
    Orcamento,
    Order,
    OrderItem,
    Payment,
    PaymentMethod,
    PaymentStatus,
    PendingWebhook,
    PickupLocation,
    Product,
    ProductPhoto,
    SavedAddress,
    TipoRacao,
    User,
    get_active_product_categories,
)
from security.crypto import MissingMasterKeyError
from services.payment_state import advance_payment_status
from services.product_analytics import track_event
from services.veterinarian_billing import (
    MercadoPagoBillingError,
    MercadoPagoSubscriptionClient,
    sync_authorized_payment_payload,
    sync_membership_payment_payload,
    sync_preapproval_payload,
)
from template_filters import digits_only, format_datetime_brazil
from time_utils import now_in_brazil, utcnow

from app import (
    _build_delivery_research_contact_map,
    _build_delivery_research_contacts,
    _build_loja_query,
    _build_missing_tutor_geocodes,
    _build_tutor_map_data,
    _commit_delivery_research_contact_changes,
    _concluir_entrega_efeitos,
    _connected_mercadopago_account_for_order,
    _delivery_context_for_current_user,
    _delivery_error_response,
    _delivery_research_contact_table_available,
    _delivery_research_food_label_for_type,
    _delivery_sections_payload,
    _export_data_share_logs_csv,
    _export_data_share_logs_pdf,
    _get_catalog_categories,
    _get_or_create_delivery_research_contact,
    _get_vendedores_ativos,
    _mp_auto_return_enabled,
    _normalize_external_payment_status,
    _order_checkout_total,
    _order_vendor_shipping,
    _parse_mp_datetime,
    _reprice_order_items,
    _resolve_health_onboarding,
    _setup_checkout_form,
    _shipping_items_for_preference,
    _sync_delivery_research_answers_to_racoes,
    _sync_health_subscription_from_onboarding,
    _sync_orcamento_payment_classification,
    _sync_veterinarian_membership_payment,
    _wants_json_response,
    address_geocode_queue,
    avisar_admin_nova_solicitacao,
    formatar_telefone,
    list_rations,
    registrar_feedback_solicitacao,
)

bp = Blueprint("loja_routes", __name__)


def get_blueprint():
    return bp


def _is_admin():
    import app as app_module

    return app_module._is_admin()


def _checkout_max_installments() -> int:
    """Máximo de parcelas oferecido no Checkout Pro da loja.

    Configurável por ambiente para o caso de o adquirente mudar as regras de
    antecipação. O piso é 1: um valor inválido nunca deve impedir a compra.
    """
    try:
        configured = int(current_app.config.get('MERCADOPAGO_MAX_INSTALLMENTS', 6))
    except (TypeError, ValueError):
        configured = 6
    return max(1, min(configured, 12))


def _money_label(value) -> str:
    amount = Decimal(str(value or 0)).quantize(Decimal('0.01'))
    return f'R$ {amount:.2f}'.replace('.', ',')


def _order_customer_totals(order):
    """Return only customer-facing snapshots; never use the seller payout."""
    products_total = Decimal(str(order.total_value() or 0)).quantize(Decimal('0.01'))
    payment_amount = getattr(getattr(order, 'payment', None), 'amount', None)
    total_paid = Decimal(str(payment_amount)).quantize(Decimal('0.01')) if payment_amount is not None else products_total
    shipping_total = max(Decimal('0.00'), total_paid - products_total)
    return products_total, shipping_total, total_paid


def _baixar_apresentacao_venda_online(prod, order_item, order) -> None:
    """Baixa também a apresentação vendida e registra no histórico da loja.

    ``product.stock`` continua sendo baixado como antes; o caixa da loja lê o
    saldo da apresentação, então ela precisa refletir a venda online.
    """
    from models import EstoqueMovimento
    from services.loja_caixa import estoque as estoque_loja

    quantidade = int(order_item.quantity or 0)
    variant = order_item.variant
    if variant is not None and variant.product_id == prod.id:
        saldo_apos = max(Decimal('0'), estoque_loja.saldo(prod, variant) - quantidade)
        variant.stock = max(0, int(variant.stock or 0) - quantidade)
    else:
        variant = None
        saldo_apos = estoque_loja.saldo(prod, None)  # product.stock já baixado
    db.session.add(EstoqueMovimento(
        casa_de_racao_id=prod.casa_de_racao_id,
        product_id=prod.id,
        variant_id=variant.id if variant is not None else None,
        tipo='venda_online',
        quantidade=-quantidade,
        saldo_apos=saldo_apos,
        referencia_tipo='pedido',
        referencia_id=order.id,
        observacao=f'Pedido {getattr(order, "public_reference", None) or order.id}'[:255],
    ))


def _order_paid_admin_body(order, payment) -> str:
    """Operational purchase summary for admins, including private financial data."""
    buyer = order.user
    products_total, shipping_total, total_paid = _order_customer_totals(order)
    seller_total = sum(
        (
            Decimal(str(item.seller_unit_amount)) * int(item.quantity or 0)
            if item.seller_unit_amount is not None
            else Decimal(str(getattr(item.product, 'price', 0) or 0)) * int(item.quantity or 0)
        )
        for item in order.items
    ).quantize(Decimal('0.01'))
    platform_products = max(Decimal('0.00'), products_total - seller_total)

    method = getattr(payment, 'method', None)
    method_label = getattr(method, 'value', None) or getattr(method, 'name', None) or 'Não informado'
    created_at = format_datetime_brazil(order.created_at, '%d/%m/%Y %H:%M') if order.created_at else 'Não informado'
    address = (order.shipping_address or '').strip() or 'Não informado'

    item_lines = []
    for item in order.items:
        unit_price = Decimal(str(
            item.unit_price
            if item.unit_price is not None
            else (item.product.preco_publico if item.product else 0)
        )).quantize(Decimal('0.01'))
        line_total = (unit_price * int(item.quantity or 0)).quantize(Decimal('0.01'))
        item_lines.append(
            f'- {item.item_name}: {item.quantity} x {_money_label(unit_price)} = {_money_label(line_total)}'
        )

    shipping = _order_vendor_shipping(order)
    delivery_lines = [
        (
            f'- {store["name"]}: {_money_label(store["freight"])} · '
            f'Entrega {"própria" if store["modo_entrega"] == "propria" else "pela plataforma"}'
        )
        for store in shipping['stores']
    ] or ['- Vendedor não identificado no cadastro do produto']

    return '\n'.join([
        f'Pedido interno: #{order.id}',
        f'Referência do cliente: {order.public_reference}',
        f'Compra confirmada em: {created_at}',
        '',
        f'Cliente: {buyer.name if buyer else "Não informado"}',
        f'E-mail: {buyer.email if buyer and buyer.email else "Não informado"}',
        f'Telefone: {buyer.phone if buyer and buyer.phone else "Não informado"}',
        f'Endereço de entrega: {address}',
        '',
        f'Pagamento: {method_label}',
        f'Produtos cobrados: {_money_label(products_total)}',
        f'Frete cobrado: {_money_label(shipping_total)}',
        f'Total pago: {_money_label(total_paid)}',
        f'Repasse dos produtos: {_money_label(seller_total)}',
        f'Margem da plataforma nos produtos: {_money_label(platform_products)}',
        '',
        'Itens:',
        *item_lines,
        '',
        'Entrega por vendedor:',
        *delivery_lines,
    ])


def mp_sdk(*args, **kwargs):
    import app as app_module

    return app_module.mp_sdk(*args, **kwargs)


def upload_to_s3(*args, **kwargs):
    import app as app_module

    return app_module.upload_to_s3(*args, **kwargs)


def verify_mp_signature(*args, **kwargs):
    import app as app_module

    return app_module.verify_mp_signature(*args, **kwargs)


def _get_current_order(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app._get_current_order.
    import app as app_module
    return app_module._get_current_order(*args, **kwargs)


def _mercadopago_notification_url(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app._mercadopago_notification_url.
    import app as app_module
    return app_module._mercadopago_notification_url(*args, **kwargs)


def CheckoutForm(*args, **kwargs):
    import app as app_module

    return app_module.CheckoutForm(*args, **kwargs)


def _run_whatsapp_batch_selenium(*args, **kwargs):
    import app as app_module

    return app_module._run_whatsapp_batch_selenium(*args, **kwargs)


@bp.route("/relatorio/racoes/pesquisa", methods=["GET"])
@login_required
def pesquisa_racoes_tutores():
    if not _is_admin():
        abort(403)

    contatos = _build_delivery_research_contacts()
    racao_options = [
        {
            "id": tipo.id,
            "label": _delivery_research_food_label_for_type(tipo),
        }
        for tipo in list_rations()
        if _delivery_research_food_label_for_type(tipo)
    ]
    status_disponivel = contatos[0]["status_disponivel"] if contatos else _delivery_research_contact_table_available()
    stage_counts = {
        "pending": 0,
        "sent": 0,
        "replied": 0,
        "recorded": 0,
        "do_not_send": 0,
    }
    for item in contatos:
        stage_counts[item["stage"]] += 1
    if not status_disponivel:
        flash(
            "A pesquisa foi carregada, mas o controle de envio ainda depende da nova migração do banco.",
            "warning",
        )

    return render_template(
        "loja/pesquisa_racoes_tutores.html",
        contatos=contatos,
        racao_options=racao_options,
        status_disponivel=status_disponivel,
        stage_counts=stage_counts,
    )


@bp.route("/relatorio/racoes/pesquisa/<int:tutor_id>/toggle", methods=["POST"])
@login_required
def toggle_pesquisa_racoes_tutor(tutor_id):
    if not _is_admin():
        abort(403)

    if not _delivery_research_contact_table_available():
        flash(
            "O controle de envio ainda não está disponível porque a migração do banco não foi aplicada.",
            "warning",
        )
        return redirect(url_for("pesquisa_racoes_tutores"))

    tutor = User.query.get_or_404(tutor_id)
    status = _get_or_create_delivery_research_contact(tutor.id)

    if status.sent:
        status.sent = False
        status.sent_at = None
        status.sent_by_id = None
        status.do_not_send = False
        status.do_not_send_at = None
        status.do_not_send_by_id = None
        status.replied = False
        status.replied_at = None
        status.replied_by_id = None
        status.recorded = False
        status.recorded_at = None
        status.recorded_by_id = None
        flash(f"Envio para {tutor.name} desmarcado.", "info")
    else:
        status.do_not_send = False
        status.do_not_send_at = None
        status.do_not_send_by_id = None
        status.sent = True
        status.sent_at = utcnow()
        status.sent_by_id = current_user.id
        flash(f"Envio para {tutor.name} marcado como realizado.", "success")

    _commit_delivery_research_contact_changes(tutor.id)
    return redirect(url_for("pesquisa_racoes_tutores"))


@bp.route("/relatorio/racoes/pesquisa/<int:tutor_id>/status/<status_key>", methods=["POST"])
@login_required
def update_pesquisa_racoes_tutor_status(tutor_id, status_key):
    if not _is_admin():
        abort(403)

    if status_key not in {"sent", "replied", "recorded", "do_not_send"}:
        abort(400)

    if not _delivery_research_contact_table_available():
        flash(
            "O controle de status ainda não está disponível porque a migração do banco não foi aplicada.",
            "warning",
        )
        return redirect(url_for("pesquisa_racoes_tutores"))

    tutor = User.query.get_or_404(tutor_id)
    status = _get_or_create_delivery_research_contact(tutor.id)

    now = utcnow()

    if status_key == "do_not_send":
        if status.do_not_send:
            status.do_not_send = False
            status.do_not_send_at = None
            status.do_not_send_by_id = None
            flash(f"{tutor.name} voltou para a fila normal da pesquisa.", "info")
        else:
            status.do_not_send = True
            status.do_not_send_at = now
            status.do_not_send_by_id = current_user.id
            flash(f"{tutor.name} foi separado na lista de nao enviar agora.", "success")

    elif status_key == "sent":
        if status.sent:
            status.sent = False
            status.sent_at = None
            status.sent_by_id = None
            status.do_not_send = False
            status.do_not_send_at = None
            status.do_not_send_by_id = None
            status.replied = False
            status.replied_at = None
            status.replied_by_id = None
            status.recorded = False
            status.recorded_at = None
            status.recorded_by_id = None
            flash(f"Status de envio removido para {tutor.name}.", "info")
        else:
            status.do_not_send = False
            status.do_not_send_at = None
            status.do_not_send_by_id = None
            status.sent = True
            status.sent_at = now
            status.sent_by_id = current_user.id
            flash(f"{tutor.name} movido para a fila de enviados.", "success")

    elif status_key == "replied":
        if status.replied:
            status.replied = False
            status.replied_at = None
            status.replied_by_id = None
            status.recorded = False
            status.recorded_at = None
            status.recorded_by_id = None
            flash(f"Resposta de {tutor.name} desmarcada.", "info")
        else:
            status.do_not_send = False
            status.do_not_send_at = None
            status.do_not_send_by_id = None
            if not status.sent:
                status.sent = True
                status.sent_at = status.sent_at or now
                status.sent_by_id = status.sent_by_id or current_user.id
            status.replied = True
            status.replied_at = now
            status.replied_by_id = current_user.id
            flash(f"{tutor.name} movido para a fila de respostas recebidas.", "success")

    elif status_key == "recorded":
        if status.recorded:
            status.recorded = False
            status.recorded_at = None
            status.recorded_by_id = None
            flash(f"Cadastro das respostas de {tutor.name} desmarcado.", "info")
        else:
            status.do_not_send = False
            status.do_not_send_at = None
            status.do_not_send_by_id = None
            if not status.sent:
                status.sent = True
                status.sent_at = status.sent_at or now
                status.sent_by_id = status.sent_by_id or current_user.id
            if not status.replied:
                status.replied = True
                status.replied_at = status.replied_at or now
                status.replied_by_id = status.replied_by_id or current_user.id
            status.recorded = True
            status.recorded_at = now
            status.recorded_by_id = current_user.id
            flash(f"{tutor.name} movido para a fila de respostas cadastradas.", "success")

    _commit_delivery_research_contact_changes(tutor.id)
    return redirect(url_for("pesquisa_racoes_tutores"))


@bp.route("/relatorio/racoes/pesquisa/<int:tutor_id>/answers", methods=["POST"])
@login_required
def save_pesquisa_racoes_tutor_answers(tutor_id):
    if not _is_admin():
        abort(403)

    if not _delivery_research_contact_table_available():
        flash(
            "O registro estruturado ainda nao esta disponivel porque a migracao do banco nao foi aplicada.",
            "warning",
        )
        return redirect(url_for("pesquisa_racoes_tutores"))

    tutor = User.query.get_or_404(tutor_id)
    status = _get_or_create_delivery_research_contact(tutor.id)

    now = utcnow()
    selected_tipo_racao_id = request.form.get("current_food_tipo_racao_id")
    selected_tipo_racao = None
    if str(selected_tipo_racao_id or "").isdigit():
        selected_tipo_racao = TipoRacao.query.get(int(selected_tipo_racao_id))

    manual_current_food = (request.form.get("current_food") or "").strip()
    resolved_current_food = manual_current_food or None
    if selected_tipo_racao is not None:
        resolved_current_food = _delivery_research_food_label_for_type(selected_tipo_racao)

    status.response_collected_at = now
    status.do_not_send = False
    status.do_not_send_at = None
    status.do_not_send_by_id = None
    status.interest_answer = (request.form.get("interest_answer") or "").strip() or None
    status.current_food = resolved_current_food
    status.bag_size = (request.form.get("bag_size") or "").strip() or None
    status.price_paid = (request.form.get("price_paid") or "").strip() or None
    status.purchase_channel = (request.form.get("purchase_channel") or "").strip() or None
    status.duration_estimate = (request.form.get("duration_estimate") or "").strip() or None
    status.response_notes = (request.form.get("response_notes") or "").strip() or None

    if not status.sent:
        status.sent = True
        status.sent_at = status.sent_at or now
        status.sent_by_id = status.sent_by_id or current_user.id
    if not status.replied:
        status.replied = True
        status.replied_at = status.replied_at or now
        status.replied_by_id = status.replied_by_id or current_user.id
    if not status.recorded:
        status.recorded = True
        status.recorded_at = now
        status.recorded_by_id = current_user.id
    else:
        status.recorded_at = now
        status.recorded_by_id = current_user.id

    synced_count = _sync_delivery_research_answers_to_racoes(
        tutor,
        status,
        request.form.getlist("sync_animal_ids"),
    )

    db.session.commit()
    flash(
        f"Respostas estruturadas de {tutor.name} salvas com sucesso. {synced_count} pet(s) sincronizado(s) com o historico de racoes.",
        "success",
    )
    return redirect(url_for("pesquisa_racoes_tutores"))


@bp.route("/relatorio/racoes/pesquisa/send-selected", methods=["POST"])
@login_required
def send_selected_pesquisa_racoes_tutores():
    if not _is_admin():
        abort(403)

    selected_ids = []
    for raw in request.form.getlist("selected_tutor_ids"):
        if str(raw).isdigit():
            selected_ids.append(int(raw))

    if not selected_ids:
        flash("Selecione ao menos um tutor para envio em lote.", "warning")
        return redirect(url_for("pesquisa_racoes_tutores"))

    contact_map = _build_delivery_research_contact_map()
    batch_items = []
    skipped = 0
    excluded = 0
    for tutor_id in selected_ids:
        item = contact_map.get(tutor_id)
        if not item or not item.get("whatsapp_url"):
            skipped += 1
            continue
        status_envio = item.get("status_envio")
        if status_envio and getattr(status_envio, "do_not_send", False):
            excluded += 1
            continue

        tutor = item["tutor"]
        batch_items.append(
            {
                "tutor_id": tutor.id,
                "tutor_name": tutor.name,
                "phone": digits_only(formatar_telefone(tutor.phone or "")),
                "message": item["mensagem"],
            }
        )

    if not batch_items:
        if excluded and not skipped:
            flash("Os tutores selecionados estao marcados como nao enviar agora.", "warning")
        else:
            flash("Nenhum dos tutores selecionados possui WhatsApp valido para envio.", "warning")
        return redirect(url_for("pesquisa_racoes_tutores"))

    whatsapp_runner = getattr(sys.modules.get("app", sys.modules[__name__]), "_run_whatsapp_batch_selenium", _run_whatsapp_batch_selenium)

    try:
        result_payload = whatsapp_runner(batch_items)
    except subprocess.TimeoutExpired:
        flash("O envio em lote demorou mais que o esperado e foi interrompido.", "danger")
        return redirect(url_for("pesquisa_racoes_tutores"))
    except Exception as exc:
        current_app.logger.exception("Erro ao executar envio em lote via Selenium")
        message = str(exc)
        if "DevToolsActivePort" in message or "session not created" in message.lower():
            message = (
                "Nao foi possivel abrir o navegador da automacao. "
                "Feche janelas abertas do Chrome e do Edge que possam estar usando o perfil do WhatsApp "
                "e tente novamente."
            )
        flash(f"Falha ao executar envio em lote: {message}", "danger")
        return redirect(url_for("pesquisa_racoes_tutores"))

    success_count = 0
    failed_count = 0
    failed_examples = []
    for result in result_payload.get("results", []):
        tutor_id = result.get("tutor_id")
        if not tutor_id:
            continue
        if result.get("status") == "sent" and _delivery_research_contact_table_available():
            status = _get_or_create_delivery_research_contact(tutor_id)
            status.sent = True
            status.sent_at = utcnow()
            status.sent_by_id = current_user.id
            success_count += 1
        else:
            failed_count += 1
            if len(failed_examples) < 3:
                failed_examples.append(
                    {
                        "name": result.get("tutor_name") or f"Tutor {tutor_id}",
                        "error": (result.get("error") or "Falha nao detalhada.")[:180],
                    }
                )

    if success_count:
        db.session.commit()

    summary = f"Envio em lote concluido: {success_count} enviado(s)"
    if failed_count:
        summary += f", {failed_count} com falha"
    if skipped:
        summary += f", {skipped} sem WhatsApp valido"
    if excluded:
        summary += f", {excluded} em nao enviar agora"
    flash(summary + ".", "success" if success_count else "warning")

    for failure in failed_examples:
        flash(f"Falha em {failure['name']}: {failure['error']}", "warning")

    process_error = result_payload.get("process_error")
    if process_error:
        flash(
            "O lote foi interrompido no meio do processo, mas os envios ja confirmados foram preservados. "
            "Revise os que faltaram antes de reenviar.",
            "warning",
        )
    return redirect(url_for("pesquisa_racoes_tutores"))


@bp.route("/relatorio/racoes/pesquisa/warmup-whatsapp", methods=["POST"])
@login_required
def warmup_pesquisa_racoes_whatsapp():
    if not _is_admin():
        abort(403)

    try:
        result_payload = _run_whatsapp_batch_selenium([], warmup_only=True)
    except subprocess.TimeoutExpired:
        flash("O aquecimento do WhatsApp demorou mais que o esperado e foi interrompido.", "danger")
        return redirect(url_for("pesquisa_racoes_tutores"))
    except Exception as exc:
        current_app.logger.exception("Erro ao aquecer WhatsApp Web via Selenium")
        flash(f"Falha ao aquecer WhatsApp Web: {exc}", "danger")
        return redirect(url_for("pesquisa_racoes_tutores"))

    browser_used = result_payload.get("browser") or "navegador"
    flash(
        f"WhatsApp Web aquecido com sucesso no {browser_used}. Se a sessao pedir QR Code, conecte agora antes do envio em lote.",
        "success",
    )
    return redirect(url_for("pesquisa_racoes_tutores"))


@bp.route("/orders/new", methods=["GET", "POST"])
@login_required
def create_order():
    if not user_has_worker(current_user, 'delivery'):
        abort(403)

    order_id = session.get('current_order')
    if order_id:
        order = Order.query.get_or_404(order_id)
    else:
        order = Order(user_id=current_user.id)
        db.session.add(order)
        db.session.commit()
        session['current_order'] = order.id

    form = OrderItemForm()
    delivery_form = DeliveryRequestForm()

    if form.validate_on_submit():
        item = OrderItem(order_id=order.id,
                         item_name=form.item_name.data,
                         quantity=form.quantity.data)
        db.session.add(item)
        db.session.commit()
        flash('Item adicionado ao pedido.', 'success')
        return redirect(url_for('create_order'))

    total_quantity = sum(i.quantity for i in order.items)
    return render_template(
        'loja/create_order.html',
        form=form,
        delivery_form=delivery_form,
        order=order,
        total_quantity=total_quantity,
    )


@bp.route("/orders/<int:order_id>/request_delivery", methods=["POST"])
@login_required
def request_delivery(order_id):
    if not user_has_worker(current_user, 'delivery'):      # só entregadores podem solicitar
        abort(403)

    order = Order.query.get_or_404(order_id)

    # ─── 1. escolher um ponto de retirada ────────────────────────────────
    # Hoje: pega o primeiro ponto ATIVO
    pickup = (
        PickupLocation.query
        .filter_by(ativo=True)
        .first()
    )

    if pickup is None:
        default_addr = current_app.config.get("DEFAULT_PICKUP_ADDRESS")
        if default_addr:
            flash(f'Usando endereço de retirada padrão: {default_addr}', 'info')
        else:
            flash('Nenhum ponto de retirada cadastrado/ativo.', 'danger')
            return redirect(url_for('list_delivery_requests'))

    # ─── 2. criar a DeliveryRequest já com o pickup_id ───────────────────
    req = DeliveryRequest(
        order_id        = order.id,
        requested_by_id = current_user.id,
        status          = 'pendente',
        pickup          = pickup         # 🔑 chave aqui!
    )

    db.session.add(req)
    db.session.commit()

    session.pop('current_order', None)
    flash('Solicitação de entrega gerada.', 'success')
    if 'application/json' in request.headers.get('Accept', ''):
        return jsonify(message='Solicitação de entrega gerada.', category='success')
    return redirect(url_for('list_delivery_requests'))


@bp.route("/delivery_requests", methods=["GET"])
@login_required
def list_delivery_requests():
    """
    •  Entregador → até 3 pendentes (mais antigas primeiro) + as dele
    •  Cliente    → só pedidos que ele criou
    """
    context, counts = _delivery_context_for_current_user()

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        html, counts, _ = _delivery_sections_payload()
        return jsonify(html=html, counts=counts)

    return render_template("entregas/delivery_requests.html", **context)


@bp.route("/admin/delivery/<int:req_id>", methods=["GET"])
@login_required
def admin_delivery_detail(req_id):
    # se quiser, mantenha restrição de admin aqui
    if not _is_admin():
        abort(403)
    return redirect(url_for("delivery_detail", req_id=req_id))


@bp.route("/worker/delivery/<int:req_id>", methods=["GET"])
@login_required
def worker_delivery_detail(req_id):
    # garante que o usuário é entregador e dono da entrega
    if not user_has_worker(current_user, 'delivery'):
        abort(403)
    req = DeliveryRequest.query.get_or_404(req_id)
    if req.worker_id and req.worker_id != current_user.id:
        abort(403)
    return redirect(url_for("delivery_detail", req_id=req_id))


@bp.route("/delivery_requests/<int:req_id>/accept", methods=["POST"])
@login_required
def accept_delivery(req_id):
    try:
        if not user_has_worker(current_user, 'delivery') and not _is_admin():
            return _delivery_error_response('Apenas entregadores podem realizar esta ação.', 'danger', 403)
        req = (
            DeliveryRequest.query
            .filter_by(id=req_id)
            .with_for_update()
            .first()
        )
        if not req:
            abort(404)
        if req.status != 'pendente':
            return _delivery_error_response('Solicitação não disponível.', 'warning', 400)
        if req.worker_id and req.worker_id != current_user.id:
            return _delivery_error_response('Entrega já aceita por outro entregador.', 'warning', 409)
        req.status = 'em_andamento'
        req.worker_id = current_user.id
        req.accepted_at = utcnow()
        db.session.commit()
        flash('Entrega aceita.', 'success')
        if _wants_json_response():
            html, counts, _ = _delivery_sections_payload()
            response_data = {
                'message': 'Entrega aceita.',
                'category': 'success',
                'redirect': url_for(
                    'admin_delivery_detail' if _is_admin() else 'worker_delivery_detail',
                    req_id=req.id,
                ),
                'html': html,
                'counts': counts,
            }
            return jsonify(**response_data)
        # ⬇️ redireciona direto ao detalhe unificado
        return redirect(url_for('delivery_detail', req_id=req.id))
    except CSRFError:
        db.session.rollback()
        return _delivery_error_response('Falha de validação. Recarregue a página e tente novamente.', 'warning', 400)
    except Exception as exc:  # pragma: no cover - segurança extra
        db.session.rollback()
        current_app.logger.exception('Erro ao aceitar entrega', exc_info=exc)
        return _delivery_error_response('Erro interno ao processar a entrega.', 'danger', 500)


@bp.route("/delivery_requests/<int:req_id>/complete", methods=["POST"])
@login_required
def complete_delivery(req_id):
    try:
        if not user_has_worker(current_user, 'delivery') and not _is_admin():
            return _delivery_error_response('Apenas entregadores podem realizar esta ação.', 'danger', 403)
        req = DeliveryRequest.query.get_or_404(req_id)
        if req.worker_id != current_user.id:
            return _delivery_error_response('Você não pode concluir esta entrega.', 'danger', 403)
        if req.status != 'em_andamento':
            return _delivery_error_response('Esta entrega não está em andamento. Atualize a lista.', 'warning', 409)
        req.status = 'concluida'
        req.completed_at = utcnow()
        _concluir_entrega_efeitos(req)
        db.session.commit()
        flash('Entrega concluída.', 'success')
        if _wants_json_response():
            html, counts, _ = _delivery_sections_payload()
            response_data = {'message': 'Entrega concluída.', 'category': 'success', 'redirect': None, 'html': html, 'counts': counts}
            return jsonify(**response_data)
        return redirect(url_for('list_delivery_requests'))
    except CSRFError:
        db.session.rollback()
        return _delivery_error_response('Falha de validação. Recarregue a página e tente novamente.', 'warning', 400)
    except Exception as exc:  # pragma: no cover - segurança extra
        db.session.rollback()
        current_app.logger.exception('Erro ao concluir entrega', exc_info=exc)
        return _delivery_error_response('Erro interno ao processar a entrega.', 'danger', 500)


@bp.route("/delivery_requests/<int:req_id>/cancel", methods=["POST"])
@login_required
def cancel_delivery(req_id):
    try:
        if not user_has_worker(current_user, 'delivery') and not _is_admin():
            return _delivery_error_response('Apenas entregadores podem realizar esta ação.', 'danger', 403)
        req = DeliveryRequest.query.get_or_404(req_id)
        if req.worker_id != current_user.id:
            return _delivery_error_response('Você não pode cancelar esta entrega.', 'danger', 403)
        if req.status != 'em_andamento':
            return _delivery_error_response('Esta entrega não está em andamento. Atualize a lista.', 'warning', 409)
        req.status = 'cancelada'
        req.canceled_at = utcnow()
        req.canceled_by_id = current_user.id
        db.session.commit()
        flash('Entrega cancelada.', 'info')
        if _wants_json_response():
            html, counts, _ = _delivery_sections_payload()
            response_data = {'message': 'Entrega cancelada.', 'category': 'info', 'redirect': None, 'html': html, 'counts': counts}
            return jsonify(**response_data)
        return redirect(url_for('list_delivery_requests'))
    except CSRFError:
        db.session.rollback()
        return _delivery_error_response('Falha de validação. Recarregue a página e tente novamente.', 'warning', 400)
    except Exception as exc:  # pragma: no cover - segurança extra
        db.session.rollback()
        current_app.logger.exception('Erro ao cancelar entrega', exc_info=exc)
        return _delivery_error_response('Erro interno ao processar a entrega.', 'danger', 500)


@bp.route("/delivery_requests/<int:req_id>/buyer_cancel", methods=["POST"])
@login_required
def buyer_cancel_delivery(req_id):
    try:
        req = DeliveryRequest.query.get_or_404(req_id)
        if req.requested_by_id != current_user.id:
            return _delivery_error_response('Você não pode cancelar esta entrega.', 'danger', 403)
        if req.status in ['concluida', 'cancelada']:
            return _delivery_error_response('Não é possível cancelar.', 'warning', 400)
        req.status = 'cancelada'
        req.canceled_at = utcnow()
        req.canceled_by_id = current_user.id
        db.session.commit()
        flash('Solicitação cancelada.', 'info')
        if _wants_json_response():
            html, counts, _ = _delivery_sections_payload()
            return jsonify(message='Solicitação cancelada.', category='info', redirect=None, html=html, counts=counts)
        return redirect(url_for('loja'))
    except CSRFError:
        db.session.rollback()
        return _delivery_error_response('Falha de validação. Recarregue a página e tente novamente.', 'warning', 400)
    except Exception as exc:  # pragma: no cover - segurança extra
        db.session.rollback()
        current_app.logger.exception('Erro ao cancelar entrega pelo comprador', exc_info=exc)
        return _delivery_error_response('Erro interno ao processar a entrega.', 'danger', 500)


@bp.route("/delivery/<int:req_id>", methods=["GET"])
@login_required
def delivery_detail(req_id):
    """Detalhe da entrega para admin, entregador ou comprador."""
    req = (
        DeliveryRequest.query
        .options(
            joinedload(DeliveryRequest.pickup).joinedload(PickupLocation.endereco),
            joinedload(DeliveryRequest.order).joinedload(Order.user),
            joinedload(DeliveryRequest.worker),
        )
        .get_or_404(req_id)
    )

    order = req.order
    buyer = order.user
    items = order.items
    products_total, shipping_total, total = _order_customer_totals(order)

    if _is_admin():
        role = "admin"
    elif user_has_worker(current_user, 'delivery'):
        if req.worker_id and req.worker_id != current_user.id:
            abort(403)
        role = "worker"
    elif current_user.id == buyer.id:
        role = "buyer"
    else:
        abort(403)

    wants_json = 'application/json' in request.headers.get('Accept', '')

    def _status_label_and_class(status):
        mapping = {
            'pendente': ('Pendente', 'bg-warning text-dark'),
            'em_andamento': ('Em andamento', 'bg-info'),
            'concluida': ('Concluída', 'bg-success'),
            'cancelada': ('Cancelada', 'bg-danger'),
        }
        return mapping.get(status, (status.capitalize(), 'bg-secondary'))

    if wants_json:
        label, badge_class = _status_label_and_class(req.status or '')
        timeline = []
        if req.requested_at:
            timeline.append({
                'key': 'requested_at',
                'label': 'Solicitado',
                'timestamp': format_datetime_brazil(req.requested_at),
            })
        if req.accepted_at:
            timeline.append({
                'key': 'accepted_at',
                'label': 'Aceito',
                'timestamp': format_datetime_brazil(req.accepted_at),
            })
        if req.completed_at:
            timeline.append({
                'key': 'completed_at',
                'label': 'Concluído',
                'timestamp': format_datetime_brazil(req.completed_at),
            })
        if req.canceled_at:
            timeline.append({
                'key': 'canceled_at',
                'label': 'Cancelado',
                'timestamp': format_datetime_brazil(req.canceled_at),
                'is_cancel': True,
            })
        worker_data = None
        if req.worker:
            worker_data = {
                'name': req.worker.name,
                'email': req.worker.email,
            }
            if role == 'admin':
                worker_data['id'] = req.worker.id
        return jsonify({
            'success': True,
            'status': req.status,
            'status_label': label,
            'badge_class': badge_class,
            'timeline': timeline,
            'worker': worker_data,
        })

    label, badge_class = _status_label_and_class(req.status or '')

    return render_template(
        "entregas/delivery_detail.html",
        req=req,
        order=order,
        items=items,
        buyer=buyer,
        delivery_worker=req.worker,
        total=total,
        products_total=products_total,
        shipping_total=shipping_total,
        role=role,
        status_label=label,
        status_badge_class=badge_class,
    )


@bp.route("/admin/mapa_tutores", methods=["GET"])
@login_required
def admin_tutor_map():
    if not _is_admin():
        abort(403)

    map_data = _build_tutor_map_data()

    return render_template('admin/tutor_map.html', **map_data)


@bp.route("/admin/api/tutor_markers", methods=["GET"])
@login_required
def admin_tutor_markers_api():
    if not _is_admin():
        abort(403)

    return jsonify(_build_tutor_map_data())


@bp.route("/admin/api/geocode_addresses", methods=["POST"])
@login_required
def admin_geocode_addresses():
    if not _is_admin():
        abort(403)

    started = address_geocode_queue.start()
    status = address_geocode_queue.status()
    status['missing_tutors'] = _build_missing_tutor_geocodes()
    return jsonify({'started': started, 'status': status}), (202 if started else 200)


@bp.route("/admin/api/geocode_addresses/status", methods=["GET"])
@login_required
def admin_geocode_status():
    if not _is_admin():
        abort(403)

    status = address_geocode_queue.status()
    status['missing_tutors'] = _build_missing_tutor_geocodes()

    return jsonify(status)


@bp.route("/admin/delivery_overview", methods=["GET"])
@login_required
def delivery_overview():
    if not _is_admin():
        abort(403)

    # eager‑loading: DeliveryRequest ➜ Order ➜ User + Items + Product
    base_q = (
        DeliveryRequest.query.filter_by(archived=False)
        .options(
            joinedload(DeliveryRequest.order)
                .joinedload(Order.user),                       # comprador
            joinedload(DeliveryRequest.order)
                .joinedload(Order.items)
                .joinedload(OrderItem.product)                 # itens + produtos
        )
        .order_by(DeliveryRequest.id.desc())
    )

    per_page = 10
    open_page = request.args.get('open_page', 1, type=int)
    progress_page = request.args.get('progress_page', 1, type=int)
    completed_page = request.args.get('completed_page', 1, type=int)
    canceled_page = request.args.get('canceled_page', 1, type=int)

    open_pagination = (
        base_q.filter_by(status="pendente")
              .paginate(page=open_page, per_page=per_page, error_out=False)
    )
    progress_pagination = (
        base_q.filter_by(status="em_andamento")
              .paginate(page=progress_page, per_page=per_page, error_out=False)
    )
    completed_pagination = (
        base_q.filter_by(status="concluida")
              .paginate(page=completed_page, per_page=per_page, error_out=False)
    )
    canceled_pagination = (
        base_q.filter_by(status="cancelada")
              .paginate(page=canceled_page, per_page=per_page, error_out=False)
    )

    open_requests = open_pagination.items
    in_progress   = progress_pagination.items
    completed     = completed_pagination.items
    canceled      = canceled_pagination.items

    # produtos para o bloco de estoque
    products = Product.query.order_by(Product.name).all()

    return render_template(
        "admin/delivery_overview.html",
        products      = products,
        open_requests = open_requests,
        in_progress   = in_progress,
        completed     = completed,
        canceled      = canceled,
        open_pagination = open_pagination,
        progress_pagination = progress_pagination,
        completed_pagination = completed_pagination,
        canceled_pagination = canceled_pagination,
        open_page = open_page,
        progress_page = progress_page,
        completed_page = completed_page,
        canceled_page = canceled_page,
    )


@bp.route("/admin/delivery_requests/<int:req_id>/status/<status>", methods=["POST"])
@login_required
def admin_set_delivery_status(req_id, status):
    if not _is_admin():
        abort(403)

    allowed = ['pendente', 'em_andamento', 'concluida', 'cancelada']
    if status not in allowed:
        abort(400)

    req = DeliveryRequest.query.get_or_404(req_id)
    now = utcnow()
    req.status = status

    if status == 'pendente':
        req.worker_id = None
        req.accepted_at = None
        req.canceled_at = None
        req.canceled_by_id = None
        req.completed_at = None
    elif status == 'em_andamento':
        if not req.accepted_at:
            req.accepted_at = now

        req.canceled_at = None
        req.canceled_by_id = None
        req.completed_at = None
    elif status == 'concluida':
        if not req.completed_at:
            req.completed_at = now
        if not req.accepted_at:
            req.accepted_at = now
        req.canceled_at = None
        req.canceled_by_id = None
        _concluir_entrega_efeitos(req)

    elif status == 'cancelada':
        req.canceled_at = now
        req.canceled_by_id = current_user.id
        req.completed_at = None

    db.session.commit()
    flash('Status atualizado.', 'success')
    if 'application/json' in request.headers.get('Accept', ''):
        return jsonify(message='Status atualizado.', category='success', status=status)
    return redirect(url_for('delivery_overview'))


@bp.route("/admin/delivery_requests/<int:req_id>/delete", methods=["POST"])
@login_required
def admin_delete_delivery(req_id):
    if not _is_admin():
        abort(403)

    req = DeliveryRequest.query.get_or_404(req_id)
    db.session.delete(req)
    db.session.commit()
    flash('Entrega excluída.', 'info')
    if 'application/json' in request.headers.get('Accept', ''):
        return jsonify(message='Entrega excluída.', category='info', deleted=True)
    return redirect(url_for('delivery_overview'))


@bp.route("/admin/delivery_requests/<int:req_id>/archive", methods=["POST"])
@login_required
def admin_archive_delivery(req_id):
    if not _is_admin():
        abort(403)
    req = DeliveryRequest.query.get_or_404(req_id)
    req.archived = True
    db.session.commit()
    flash('Entrega arquivada.', 'success')
    if 'application/json' in request.headers.get('Accept', ''):
        return jsonify(message='Entrega arquivada.', category='success', archived=True)
    return redirect(url_for('delivery_overview'))


@bp.route("/admin/delivery_requests/<int:req_id>/unarchive", methods=["POST"])
@login_required
def admin_unarchive_delivery(req_id):
    if not _is_admin():
        abort(403)
    req = DeliveryRequest.query.get_or_404(req_id)
    req.archived = False
    db.session.commit()
    flash('Entrega desarquivada.', 'success')
    if 'application/json' in request.headers.get('Accept', ''):
        return jsonify(message='Entrega desarquivada.', category='success', archived=False)
    return redirect(url_for('delivery_archive'))


@bp.route("/admin/delivery_archive", methods=["GET"])
@login_required
def delivery_archive():
    if not _is_admin():
        abort(403)

    reqs = (
        DeliveryRequest.query.filter_by(archived=True)
        .options(
            joinedload(DeliveryRequest.order)
                .joinedload(Order.user),
            joinedload(DeliveryRequest.order)
                .joinedload(Order.items)
                .joinedload(OrderItem.product)
        )
        .order_by(DeliveryRequest.id.desc())
        .all()
    )

    return render_template('admin/delivery_archive_admin.html', requests=reqs)


@bp.route("/admin/data-share-logs", methods=["GET"])
@login_required
def admin_data_share_logs():
    if not _is_admin():
        abort(403)

    query = (
        DataShareLog.query.options(
            joinedload(DataShareLog.access).joinedload(DataShareAccess.user),
            joinedload(DataShareLog.access).joinedload(DataShareAccess.source_clinic),
            joinedload(DataShareLog.actor),
        )
        .join(DataShareAccess)
    )

    clinic_id = request.args.get('clinic_id', type=int)
    tutor_id = request.args.get('tutor_id', type=int)
    actor_id = request.args.get('actor_id', type=int)
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')

    if clinic_id:
        query = query.filter(DataShareAccess.source_clinic_id == clinic_id)
    if tutor_id:
        query = query.filter(DataShareAccess.user_id == tutor_id)
    if actor_id:
        query = query.filter(DataShareLog.actor_id == actor_id)

    if start_date:
        try:
            start_dt = datetime.strptime(start_date, '%Y-%m-%d')
            query = query.filter(DataShareLog.occurred_at >= start_dt)
        except ValueError:
            start_dt = None
    if end_date:
        try:
            end_dt = datetime.strptime(end_date, '%Y-%m-%d') + timedelta(days=1)
            query = query.filter(DataShareLog.occurred_at < end_dt)
        except ValueError:
            end_dt = None

    filters = {
        'clinic_id': clinic_id or '',
        'tutor_id': tutor_id or '',
        'actor_id': actor_id or '',
        'start_date': start_date or '',
        'end_date': end_date or '',
    }
    query_args = {k: v for k, v in filters.items() if v not in ('', None)}
    csv_args = dict(query_args, format='csv')
    pdf_args = dict(query_args, format='pdf')

    export_format = request.args.get('format')
    total = query.count()
    ordered = query.order_by(DataShareLog.occurred_at.desc())

    if export_format in {'csv', 'pdf'}:
        logs = ordered.all()
        if export_format == 'csv':
            return _export_data_share_logs_csv(logs)
        return _export_data_share_logs_pdf(logs)

    logs = ordered.limit(500).all()
    return render_template(
        'admin/data_share_logs.html',
        logs=logs,
        total=total,
        filters=filters,
        query_args=query_args,
        csv_args=csv_args,
        pdf_args=pdf_args,
    )


@bp.route("/delivery_archive", methods=["GET"])
@login_required
def delivery_archive_user():
    base = (
        DeliveryRequest.query.filter_by(archived=True)
        .options(
            joinedload(DeliveryRequest.order).joinedload(Order.user)
        )
        .order_by(DeliveryRequest.id.desc())
    )
    if user_has_worker(current_user, 'delivery'):
        reqs = base.filter_by(worker_id=current_user.id).all()
    else:
        reqs = base.filter_by(requested_by_id=current_user.id).all()
    return render_template('entregas/delivery_archive.html', requests=reqs)


@bp.route("/loja", methods=["GET"])
def loja():
    track_event('catalog_viewed', category=request.args.get('category'))
    pagamento_pendente = None
    payment_id = session.get("last_pending_payment")
    if payment_id:
        payment = Payment.query.get(payment_id)
        if payment and payment.status.name == "PENDING":
            pagamento_pendente = payment

    search_term = request.args.get("q", "").strip()
    filtro = request.args.get("filter", "all")
    vendedor = request.args.get("vendedor", "").strip()
    categoria = request.args.get("category", "").strip()
    page = request.args.get("page", 1, type=int)
    per_page = 12

    # O admin enxerga também os produtos de demonstração — é quem mantém o
    # cadastro e precisa alcançá-los. O público vê só catálogo real.
    include_demo = _is_admin()
    query = _build_loja_query(
        search_term, filtro, vendedor, categoria, include_demo=include_demo
    )
    pagination = query.paginate(page=page, per_page=per_page, error_out=False)
    produtos = pagination.items
    form = AddToCartForm()

    has_orders = (
        current_user.is_authenticated
        and Order.query.filter_by(user_id=current_user.id).first() is not None
    )
    minha_clinica = (
        Clinica.query.filter_by(owner_id=current_user.id).first()
        if current_user.is_authenticated
        else None
    )
    vendedores = _get_vendedores_ativos(include_demo=include_demo)
    categories = _get_catalog_categories(
        vendedor=vendedor,
        include_demo=include_demo,
    )
    catalog_total = (
        _build_loja_query('', 'all', include_demo=include_demo)
        .order_by(None)
        .count()
    )

    return render_template(
        "loja/loja.html",
        products=produtos,
        pagination=pagination,
        pagamento_pendente=pagamento_pendente,
        form=form,
        has_orders=has_orders,
        selected_filter=filtro,
        search_term=search_term,
        minha_clinica=minha_clinica,
        vendedores=vendedores,
        selected_vendedor=vendedor,
        categories=categories,
        selected_category=categoria,
        catalog_total=catalog_total,
    )


@bp.route("/loja/data", methods=["GET"])
def loja_data():
    """Fragmento do catálogo usado pela busca e pela paginação da loja.

    Público pelo mesmo motivo que ``/loja`` é: sem isso, o visitante anônimo
    via a primeira página e qualquer filtro ou próxima página o expulsava para
    a tela de login.
    """
    search_term = request.args.get("q", "").strip()
    filtro = request.args.get("filter", "all")
    vendedor = request.args.get("vendedor", "").strip()
    categoria = request.args.get("category", "").strip()
    page = request.args.get("page", 1, type=int)
    per_page = 12

    query = _build_loja_query(
        search_term, filtro, vendedor, categoria, include_demo=_is_admin()
    )
    pagination = query.paginate(page=page, per_page=per_page, error_out=False)
    produtos = pagination.items
    form = AddToCartForm()

    if request.args.get("format") == "json":
        products_data = [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "price": p.price,
                "image_url": p.image_url,
            }
            for p in produtos
        ]
        return jsonify(
            products=products_data,
            page=pagination.page,
            total_pages=pagination.pages,
            has_next=pagination.has_next,
            has_prev=pagination.has_prev,
        )

    html = render_template(
        "partials/_product_grid.html",
        products=produtos,
        pagination=pagination,
        form=form,
        selected_filter=filtro,
        search_term=search_term,
        selected_vendedor=vendedor,
    )
    return html


@bp.route("/produto/<int:product_id>", methods=["GET", "POST"])
def produto_detail(product_id):
    """Exibe detalhes do produto e permite edições para administradores.

    A ficha é pública: exigir conta para ver preço e descrição empurrava para
    um cadastro quem ainda estava decidindo, e mantinha o catálogo fora do
    alcance da busca. A conta continua obrigatória para comprar.
    """
    product = Product.query.options(db.joinedload(Product.extra_photos)).get_or_404(product_id)

    # Produto de demonstração não é vitrine: só quem administra o catálogo
    # chega nele por link direto.
    if product.is_demo and not _is_admin():
        abort(404)
    if not _is_admin() and (product.status != 'active' or (product.casa_de_racao and product.casa_de_racao.status != 'ativa')):
        abort(404)

    if request.method == "POST" and not _is_admin():
        abort(403)

    update_form = ProductUpdateForm(obj=product, prefix='upd')
    photo_form = ProductPhotoForm(prefix='photo')
    form = AddToCartForm()

    # Qual formulário foi enviado é decidido pela PRESENÇA da chave, não pelo
    # valor dela. ``SubmitField`` herda de ``BooleanField`` e lê string vazia
    # como False — e um <button name="x"> sem ``value`` envia exatamente isso.
    # Amarrar a gravação a esse booleano fazia o Salvar passar pela validação
    # e não gravar nada, em silêncio.
    enviou_edicao = 'upd-submit' in request.form
    enviou_foto = 'photo-submit' in request.form

    if _is_admin():
        if enviou_edicao and update_form.validate_on_submit():
            product.name = update_form.name.data
            product.description = update_form.description.data
            product.price = float(update_form.price.data or 0)
            product.stock = update_form.stock.data
            product.category = update_form.category.data or None
            product.mp_category_id = (update_form.mp_category_id.data or "others").strip()
            product.ncm = (update_form.ncm.data or "").strip() or None
            product.cfop = (update_form.cfop.data or "").strip() or None
            product.cst = (update_form.cst.data or "").strip() or None
            product.csosn = (update_form.csosn.data or "").strip() or None
            product.origem = (update_form.origem.data or "").strip() or None
            product.unidade = (update_form.unidade.data or "").strip() or None
            product.aliquota_icms = update_form.aliquota_icms.data
            product.aliquota_pis = update_form.aliquota_pis.data
            product.aliquota_cofins = update_form.aliquota_cofins.data
            product.subscription_enabled = bool(update_form.subscription_enabled.data)
            product.subscription_discount_percent = update_form.subscription_discount_percent.data or Decimal('0')
            product.subscription_shipping_fee = update_form.subscription_shipping_fee.data or Decimal('0')
            if update_form.image_upload.data:
                file = update_form.image_upload.data
                filename = secure_filename(file.filename)
                image_url = upload_to_s3(file, filename, folder='products')
                if image_url:
                    product.image_url = image_url
            db.session.commit()
            if product.subscription_enabled:
                flash(
                    'Produto atualizado. A assinatura recorrente já aparece '
                    'na página do produto.',
                    'success',
                )
            else:
                flash('Produto atualizado.', 'success')
            return redirect(url_for('produto_detail', product_id=product.id))

        # Sem este aviso, um Salvar recusado pela validação apenas re-renderiza
        # a página: a pessoa sai achando que gravou, e a alteração some.
        if enviou_edicao and update_form.errors:
            rotulos = ', '.join(
                getattr(update_form, campo).label.text
                for campo in update_form.errors
                if hasattr(update_form, campo)
            )
            flash(
                f'O produto não foi salvo. Revise: {rotulos}.'
                if rotulos
                else 'O produto não foi salvo. Revise os campos destacados.',
                'warning',
            )

        if enviou_foto and photo_form.validate_on_submit():
            file = photo_form.image.data
            filename = secure_filename(file.filename)
            image_url = upload_to_s3(file, filename, folder='products')
            if image_url:
                if not product.image_url:
                    # A primeira foto vira a imagem principal. Sem isso o slot
                    # do topo fica em "Imagem indisponível" mesmo com fotos
                    # enviadas, e a pessoa reenvia achando que o upload falhou
                    # — foi assim que apareceram miniaturas duplicadas.
                    product.image_url = image_url
                    ProductPhoto.query.filter_by(
                        product_id=product.id, image_url=image_url
                    ).delete(synchronize_session=False)
                    db.session.add(product)
                    db.session.commit()
                    flash('Foto adicionada.', 'success')
                elif image_url == product.image_url or ProductPhoto.query.filter_by(
                    product_id=product.id, image_url=image_url
                ).first():
                    flash('Essa foto já está no produto.', 'info')
                else:
                    db.session.add(
                        ProductPhoto(product_id=product.id, image_url=image_url)
                    )
                    db.session.commit()
                    flash('Foto adicionada.', 'success')
            return redirect(url_for('produto_detail', product_id=product.id))

    related_products = (
        Product.query.filter(
            Product.id != product.id,
            Product.status == 'active',
            Product.is_demo.is_(False),
            Product.stock > 0,
        )
        .order_by(
            db.case((Product.category == product.category, 0), else_=1),
            Product.id.desc(),
        )
        .limit(4)
        .all()
    )

    return render_template(
        'loja/product_detail.html',
        product=product,
        update_form=update_form,
        photo_form=photo_form,
        form=form,
        is_admin=_is_admin(),
        related_products=related_products,
    )


@bp.route("/produto/<int:product_id>/toggle-status", methods=["POST"])
@login_required
def produto_toggle_status(product_id):
    """Alterna a visibilidade de um produto para administradores."""
    if not _is_admin():
        abort(403)
    product = Product.query.get_or_404(product_id)
    product.status = 'inactive' if product.status == 'active' else 'active'
    db.session.commit()
    state = 'ativado' if product.status == 'active' else 'inativado'
    flash(f'Produto {state} na loja.', 'success')
    return redirect(url_for('produto_detail', product_id=product.id))


def _ensure_current_order():
    """Carrinho aberto do usuário, criando um se ainda não houver."""
    order = _get_current_order()
    if not order:
        order = Order(user_id=current_user.id)
        db.session.add(order)
        db.session.commit()
        session["current_order"] = order.id
    return order


def _upsert_cart_item(order, product, qty: int):
    """Soma ``qty`` de ``product`` ao carrinho, congelando os valores do split.

    Um só lugar calcula preço público, repasse ao lojista e taxa da
    plataforma. Duplicar essa conta em cada porta de entrada do carrinho é
    como as divergências de repasse nascem.
    """
    public_price = product.preco_publico or Decimal("0")
    seller_amount = product.price or Decimal("0")
    platform_fee = max(
        Decimal("0"),
        Decimal(str(public_price)) - Decimal(str(seller_amount)),
    )
    seller_type = (
        'casa_de_racao' if product.casa_de_racao_id
        else 'clinica' if product.clinica_id
        else None
    )

    item = OrderItem.query.filter_by(order_id=order.id, product_id=product.id).first()
    if item:
        item.quantity += qty
        item.unit_price = public_price
        item.seller_unit_amount = seller_amount
        item.platform_fee_amount = platform_fee
        item.seller_type = seller_type
        item.seller_id = product.casa_de_racao_id or product.clinica_id
    else:
        item = OrderItem(
            order_id=order.id,
            product_id=product.id,
            item_name=product.name,
            # Preço público (taxa embutida) — é o que o comprador paga.
            unit_price=public_price,
            seller_unit_amount=seller_amount,
            platform_fee_amount=platform_fee,
            seller_type=seller_type,
            seller_id=product.casa_de_racao_id or product.clinica_id,
            quantity=qty,
        )
        db.session.add(item)
    return item


@bp.route("/bloco_prescricao/<int:bloco_id>/comprar", methods=["POST"])
@login_required
def comprar_prescricao(bloco_id):
    """Coloca no carrinho os medicamentos da receita que a loja tem hoje.

    Os produtos são resolvidos no servidor a partir do bloco — a página não
    envia ids. Assim o botão não pode ser usado para inserir no carrinho um
    item que não foi prescrito, e a regra vale de verdade, não só na tela.

    Item a item, vale qualquer produto sugerido que tenha estoque: quem clica
    está vendo o aviso de apresentação ao lado do botão. Em lote, só entram os
    de apresentação compatível — um botão que adiciona vários de uma vez não
    pode incluir em silêncio uma concentração diferente da prescrita.
    """
    from models import BlocoPrescricao
    from services.prescription_store import (
        build_prescription_offers,
        bulk_buyable_products,
    )

    bloco = BlocoPrescricao.query.get_or_404(bloco_id)
    if not _pode_ver_prescricao(bloco):
        abort(403)

    wants_json = (
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('Accept', '')
    )
    linhas = build_prescription_offers(bloco.prescricoes)

    def responder_erro(mensagem, info=False):
        """``info`` marca o que não é falha — "já está no carrinho", por ex."""
        if wants_json:
            return jsonify(success=False, info=info, message=mensagem), 400
        flash(mensagem, 'info' if info else 'warning')
        return redirect(url_for('imprimir_bloco_prescricao', bloco_id=bloco.id))

    escolhido = request.form.get('product_id', type=int)
    if escolhido:
        disponiveis = {
            match.product.id: match.product
            for linha in linhas
            for match in linha.matches
            if match.in_stock
        }
        produto = disponiveis.get(escolhido)
        if produto is None:
            return responder_erro('Este medicamento não está disponível na loja agora.')
        produtos = [produto]
        order = _ensure_current_order()
    else:
        produtos = bulk_buyable_products(linhas)
        if not produtos:
            return responder_erro(
                'Nenhum medicamento desta receita está disponível na loja no momento.'
            )
        order = _ensure_current_order()
        # "Adicionar todos" garante presença, não soma outra unidade: quem já
        # tinha clicado item a item não pode acabar com duas caixas do mesmo
        # medicamento sem perceber.
        ja_no_carrinho = {
            item.product_id for item in order.items if item.product_id
        }
        produtos = [p for p in produtos if p.id not in ja_no_carrinho]
        if not produtos:
            return responder_erro(
                'Os medicamentos disponíveis desta receita já estão no seu carrinho.',
                info=True,
            )

    for produto in produtos:
        _upsert_cart_item(order, produto, 1)
    db.session.commit()

    total = sum(float(p.preco_publico or 0) for p in produtos)
    track_event(
        'add_to_cart',
        source_path=f'/bloco_prescricao/{bloco.id}/imprimir',
        feature='receita',
        amount=total,
        items=len(produtos),
    )
    plural = 's' if len(produtos) > 1 else ''
    mensagem = (
        f'{len(produtos)} medicamento{plural} da receita '
        f'adicionado{plural} ao carrinho.'
    )

    if wants_json:
        # O tutor continua na receita: a resposta traz o que o rodapé precisa
        # para se atualizar sem recarregar a página.
        return jsonify(
            success=True,
            message=mensagem,
            added=[produto.id for produto in produtos],
            cart_quantity=sum(int(item.quantity or 0) for item in order.items),
            cart_total_formatted=f'R$ {_order_checkout_total(order):.2f}'.replace('.', ','),
            cart_url=url_for('ver_carrinho'),
        )

    flash(mensagem, 'success')
    return redirect(url_for('ver_carrinho'))


def _pode_ver_prescricao(bloco) -> bool:
    """Tutor do animal, equipe da clínica que emitiu ou admin."""
    if _is_admin():
        return True
    animal = getattr(bloco, 'animal', None)
    if animal is not None and animal.user_id == getattr(current_user, 'id', None):
        return True
    try:
        from access_control import can_view_clinic

        return bool(can_view_clinic(current_user, bloco.clinica_id))
    except Exception:  # noqa: BLE001 — sem resposta confiável, nega
        return False


@bp.route("/carrinho/adicionar/<int:product_id>", methods=["POST"])
@login_required
def adicionar_carrinho(product_id):
    product = Product.query.get(product_id)
    form = AddToCartForm()
    is_ajax = (request.headers.get('X-Requested-With') == 'XMLHttpRequest' or
               'application/json' in request.headers.get('Accept', ''))

    if not product:
        if is_ajax:
            return jsonify(success=False, error='product not found'), 404
        flash("Produto não encontrado.", "warning")
        return redirect(url_for("loja"))

    if product.status != 'active' or product.is_demo or (product.casa_de_racao and product.casa_de_racao.status != 'ativa'):
        if is_ajax:
            return jsonify(success=False, message='Este produto não está disponível para compra.', category='warning'), 409
        flash('Este produto não está disponível para compra.', 'warning')
        return redirect(url_for('loja'))

    qty = 1

    if not form.validate_on_submit():
        # Tenta identificar erros comuns do formulário e responder de forma útil
        if form.csrf_token.errors:
            message = "Sua sessão expirou. Recarregue a página e tente novamente."
            if is_ajax:
                return jsonify(success=False, error='invalid csrf', message=message, category="warning"), 400
            flash(message, "warning")
            return redirect(url_for("loja"))

        # Falha apenas na quantidade? Usa fallback seguro ao invés de retornar 400
        try:
            qty = max(1, int(request.form.get("quantity", 1)))
        except (TypeError, ValueError):
            qty = 1
    else:
        qty = form.quantity.data or 1

    order = _ensure_current_order()
    item = _upsert_cart_item(order, product, qty)
    db.session.commit()
    track_event(
        'add_to_cart',
        category=product.category,
        amount=float(product.preco_publico or 0) * qty,
        items=qty,
    )
    flash("Produto adicionado ao carrinho.", "success")

    if is_ajax:
        total_value = _order_checkout_total(order)
        total_qty = sum(i.quantity for i in order.items)
        return jsonify(
            success=True,
            message="Produto adicionado ao carrinho.",
            category="success",
            item_id=item.id,
            item_quantity=item.quantity,
            order_total=total_value,
            order_total_formatted=f"R$ {total_value:.2f}",
            order_quantity=total_qty,
        )
    return redirect(url_for("loja"))


@bp.route("/carrinho/increase/<int:item_id>", methods=["POST"])
@login_required
def aumentar_item_carrinho(item_id):
    """Incrementa a quantidade de um item no carrinho."""
    order = _get_current_order()
    item = OrderItem.query.get_or_404(item_id)
    if not order or item.order_id != order.id:
        abort(404)
    item.quantity += 1
    db.session.commit()
    
    wants_json = request.accept_mimetypes.accept_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if wants_json:
        total_value = _order_checkout_total(order)
        total_qty = sum(i.quantity for i in order.items)
        return jsonify(
            message="Quantidade atualizada",
            category="success",
            item_id=item.id,
            item_quantity=item.quantity,
            order_total=total_value,
            order_total_formatted=f"R$ {total_value:.2f}",
            order_quantity=total_qty,
        )
    
    flash("Quantidade atualizada", "success")
    return redirect(url_for("ver_carrinho"))


@bp.route("/carrinho/decrease/<int:item_id>", methods=["POST"])
@login_required
def diminuir_item_carrinho(item_id):
    """Diminui a quantidade de um item; remove se chegar a zero."""
    order = _get_current_order()
    item = OrderItem.query.get_or_404(item_id)
    if not order or item.order_id != order.id:
        abort(404)
    item.quantity -= 1
    if item.quantity <= 0:
        db.session.delete(item)
        db.session.commit()
        message = "Produto removido"
        category = "info"
        item_qty = 0
    else:
        db.session.commit()
        message = "Quantidade atualizada"
        category = "success"
        item_qty = item.quantity
    
    wants_json = request.accept_mimetypes.accept_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if wants_json:
        total_value = _order_checkout_total(order)
        total_qty = sum(i.quantity for i in order.items)
        payload = {
            "message": message,
            "category": category,
            "item_id": item.id,
            "item_quantity": item_qty,
            "order_total": total_value,
            "order_total_formatted": f"R$ {total_value:.2f}",
            "order_quantity": total_qty,
        }
        if total_qty == 0:
            payload["redirect"] = url_for("ver_carrinho")
        return jsonify(**payload)
    
    flash(message, category)
    return redirect(url_for("ver_carrinho"))


@bp.route("/carrinho", methods=["GET", "POST"])
@login_required
def ver_carrinho():
    # 1) Cria o form
    form = CheckoutForm()
    addr_form = CartAddressForm()
    default_address = _setup_checkout_form(form)

    # 2) Verifica se há um pagamento pendente
    pagamento_pendente = None
    payment_id = session.get('last_pending_payment')
    if payment_id:
        pagamento = Payment.query.get(payment_id)
        if pagamento and pagamento.status == PaymentStatus.PENDING:
            pagamento_pendente = pagamento

    # 3) Busca o pedido atual e garante preços vigentes (reprecifica
    #    carrinhos abertos antes de mudanças de precificação)
    order = _get_current_order()
    _reprice_order_items(order)

    # 4) Renderiza o carrinho passando o form
    return render_template(
        'loja/carrinho.html',
        form=form,
        order=order,
        shipping=_order_vendor_shipping(order),
        pagamento_pendente=pagamento_pendente,
        default_address=default_address,
        saved_addresses=current_user.saved_addresses,
        addr_form=addr_form
    )


@bp.route("/carrinho/retomar/<int:order_id>", methods=["GET"])
@login_required
def retomar_carrinho_chatgpt(order_id):
    """Retoma um pedido criado pelo ChatGPT/MCP na sessão web do comprador."""
    order = Order.query.get_or_404(order_id)
    if order.user_id != current_user.id:
        abort(403)
    if order.payment and order.payment.status == PaymentStatus.COMPLETED:
        flash("Este pedido já foi pago.", "info")
        return redirect(url_for("pedido_detail", order_id=order.id))
    session["current_order"] = order.id
    flash("Pedido carregado no carrinho. Revise entrega e pagamento.", "success")
    return redirect(url_for("ver_carrinho"))


@bp.route("/carrinho/salvar_endereco", methods=["POST"])
@login_required
def carrinho_salvar_endereco():
    """Salva um novo endereço informado no carrinho."""
    form = CartAddressForm()
    if not form.validate_on_submit():
        flash('Preencha os campos obrigatórios do endereço.', 'warning')
        return redirect(url_for('ver_carrinho'))

    tmp_addr = Endereco(
        cep=form.cep.data,
        rua=form.rua.data,
        numero=form.numero.data,
        complemento=form.complemento.data,
        bairro=form.bairro.data,
        cidade=form.cidade.data,
        estado=form.estado.data,
    )
    address_text = tmp_addr.full
    sa = SavedAddress(user_id=current_user.id, address=address_text)
    db.session.add(sa)
    db.session.commit()
    session['last_address_id'] = sa.id
    flash('Endereço salvo com sucesso.', 'success')

    return redirect(url_for('ver_carrinho'))


@bp.route("/checkout/confirm", methods=["POST"])
@login_required
def checkout_confirm():
    """Mostra um resumo antes de redirecionar ao pagamento externo."""
    form = CheckoutForm()
    _setup_checkout_form(form, preserve_selected=True)
    if not form.validate_on_submit():
        return redirect(url_for("ver_carrinho"))

    order = _get_current_order()
    if not order or not order.items:
        flash("Seu carrinho está vazio.", "warning")
        return redirect(url_for("ver_carrinho"))
    _reprice_order_items(order)

    # Determine the address text based on the chosen option
    selected_address = None
    if form.address_id.data is not None and form.address_id.data >= 0:
        if form.address_id.data == 0 and current_user.endereco and current_user.endereco.full:
            selected_address = current_user.endereco.full
        else:
            sa = SavedAddress.query.filter_by(
                id=form.address_id.data,
                user_id=current_user.id
            ).first()
            if sa:
                selected_address = sa.address

    if not selected_address and form.shipping_address.data:
        selected_address = form.shipping_address.data

    if not selected_address and current_user.endereco and current_user.endereco.full:
        selected_address = current_user.endereco.full

    return render_template(
        "loja/checkout_confirm.html",
        form=form,
        order=order,
        shipping=_order_vendor_shipping(order),
        selected_address=selected_address,
    )


@bp.route("/checkout", methods=["POST"])
@login_required
def checkout():
    current_app.logger.setLevel(logging.DEBUG)

    form = CheckoutForm()
    _setup_checkout_form(form, preserve_selected=True)
    prefers_json = (
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or (
            request.accept_mimetypes['application/json'] > 0
            and request.accept_mimetypes['application/json'] >=
            request.accept_mimetypes['text/html']
        )
    )

    def respond_error(message, category="danger", status=400, errors=None):
        if prefers_json:
            payload = {"success": False, "message": message, "category": category}
            if errors:
                payload["errors"] = errors
            return jsonify(payload), status
        flash(message, category)
        return redirect(url_for("ver_carrinho"))

    if not form.validate_on_submit():
        return respond_error(
            "Preencha os campos obrigatórios.",
            "warning",
            errors=form.errors,
        )

    # 1️⃣ pedido atual do carrinho
    order = _get_current_order()
    if not order or not order.items:
        return respond_error("Seu carrinho está vazio.", "warning")
    # Nunca cobrar preço defasado: reprecifica com o preço público vigente.
    _reprice_order_items(order)
    seller_keys = {
        (item.product.clinica_id, item.product.casa_de_racao_id)
        for item in order.items
        if item.product and (item.product.clinica_id or item.product.casa_de_racao_id)
    }
    if len(seller_keys) > 1:
        return respond_error(
            "Finalize os produtos de cada loja em pedidos separados. "
            "Assim cada vendedor recebe diretamente e o repasse fica protegido.",
            "warning",
        )
    if seller_keys and not _connected_mercadopago_account_for_order(order):
        return respond_error(
            "Esta loja ainda não concluiu a configuração de recebimento. "
            "Nenhuma cobrança foi feita; tente novamente mais tarde.",
            "warning",
        )

    address_text = None
    if form.address_id.data is not None and form.address_id.data >= 0:
        if form.address_id.data == 0 and current_user.endereco and current_user.endereco.full:
            address_text = current_user.endereco.full
        else:
            sa = SavedAddress.query.filter_by(id=form.address_id.data, user_id=current_user.id).first()
            if sa:
                address_text = sa.address
        session["last_address_id"] = form.address_id.data
    elif form.address_id.data == -1:
        cep = request.form.get('cep')
        rua = request.form.get('rua')
        numero = request.form.get('numero')
        complemento = request.form.get('complemento')
        bairro = request.form.get('bairro')
        cidade = request.form.get('cidade')
        estado = request.form.get('estado')
        required_address_labels = {
            'cep': 'CEP',
            'rua': 'Rua',
            'cidade': 'Cidade',
            'estado': 'Estado',
        }

        missing_required = [
            label for key, label in required_address_labels.items()
            if not ((request.form.get(key) or '').strip())
        ]

        if missing_required:
            message = 'Preencha os campos obrigatórios do endereço: ' + ', '.join(missing_required) + '.'
            return respond_error(message, 'warning', errors={"shipping_address": [message]})

        tmp_addr = Endereco(
            cep=cep,
            rua=rua,
            numero=numero,
            complemento=complemento,
            bairro=bairro,
            cidade=cidade,
            estado=estado
        )
        address_text = tmp_addr.full
        sa = SavedAddress(user_id=current_user.id, address=address_text)
        db.session.add(sa)
        db.session.flush()
        session["last_address_id"] = sa.id
    if not address_text and form.shipping_address.data:
        address_text = form.shipping_address.data
        sa = SavedAddress(user_id=current_user.id, address=address_text)
        db.session.add(sa)
        db.session.flush()
        session["last_address_id"] = sa.id
    if not address_text and current_user.endereco and current_user.endereco.full:
        address_text = current_user.endereco.full
        session["last_address_id"] = 0 if address_text else None

    order.shipping_address = address_text
    db.session.add(order)
    db.session.commit()

    # 2️⃣ grava Payment PENDING
    payment = Payment(
        user_id=current_user.id,
        order_id=order.id,
        method=PaymentMethod.PIX,          # ou outro enum que prefira
        status=PaymentStatus.PENDING,
    )
    shipping = _order_vendor_shipping(order)
    payment.amount = shipping["grand_total"]
    db.session.add(payment)
    db.session.flush()                     # gera payment.id sem fechar a transação
    payment.external_reference = str(payment.id)
    db.session.commit()

    # 3️⃣ itens do Preference
    # O Mercado Pago recomenda enviar um código no campo
    # ``items.id`` para agilizar a verificação antifraude.

    items = [
        {
            "id":          str(it.product.id),
            "title":       it.product.name,
            "description": it.product.description or it.product.name,
            "category_id": it.product.mp_category_id or "others",
            "quantity":    int(it.quantity),
            # Preço público congelado no carrinho (taxa embutida).
            "unit_price":  float(
                it.unit_price if it.unit_price is not None
                else (it.product.preco_publico or 0)
            ),
        }
        for it in order.items
    ]
    items.extend(_shipping_items_for_preference(order))


    # 4️⃣ payload Preference

    # Separa o nome em partes para extrair primeiro e último nome
    name = (current_user.name or "").strip()
    parts = name.split()
    if parts:
        first_name = parts[0]
        last_name = " ".join(parts[1:]) if len(parts) > 1 else first_name
    else:
        # Quando o usuário não tem um nome salvo, usa o prefixo do e‑mail
        first_name = current_user.email.split("@")[0]
        last_name = first_name
    payer_info = {
        "first_name": first_name,
        "last_name": last_name,

        "email": current_user.email,
    }
    if current_user.phone:
        digits = re.sub(r"\D", "", current_user.phone)
        if digits.startswith("55") and len(digits) > 11:
            digits = digits[2:]
        if len(digits) >= 10:
            payer_info["phone"] = {
                "area_code": digits[:2],
                "number": digits[2:],
            }
        else:
            payer_info["phone"] = {"number": digits}
    if current_user.cpf:
        payer_info["identification"] = {
            "type": "CPF",
            "number": re.sub(r"\D", "", current_user.cpf),
        }
    if order.shipping_address:
        payer_info["address"] = {"street_name": order.shipping_address}
        m = re.search(r"CEP\s*(\d{5}-?\d{3})", order.shipping_address)
        if m:
            payer_info["address"]["zip_code"] = m.group(1)

    back_urls = {
        s: url_for("payment_status", payment_id=payment.id, _external=True)
        for s in ("success", "failure", "pending")
    }
    preference_data = {
        "items": items,
        "external_reference": payment.external_reference,
        "notification_url":   _mercadopago_notification_url(),
        # Ração e medicamento caem na faixa em que o comprador brasileiro
        # decide pela parcela. Travar em 1x tirava do funil quem compraria
        # parcelado — e não muda o repasse ao lojista, que sai do split.
        "payment_methods":    {"installments": _checkout_max_installments()},
        "statement_descriptor": current_app.config.get("MERCADOPAGO_STATEMENT_DESCRIPTOR"),
        "binary_mode": current_app.config.get("MERCADOPAGO_BINARY_MODE", False),
        "back_urls": back_urls,
        "payer": payer_info,
    }
    if _mp_auto_return_enabled(back_urls):
        preference_data["auto_return"] = "approved"
    seller_payment_account = _connected_mercadopago_account_for_order(order)
    sdk_access_token = None
    if seller_payment_account:
        try:
            sdk_access_token = seller_payment_account.access_token
        except MissingMasterKeyError:
            current_app.logger.exception(
                "Chave mestra ausente ao descriptografar token Mercado Pago da casa %s",
                seller_payment_account.casa_de_racao_id,
            )
            return respond_error("Pagamento da loja indisponivel no momento.")
        # Retenção da plataforma no split (invisível ao comprador, que vê
        # um preço único com a taxa embutida):
        #   1. margem dos produtos = preço público − preço do lojista;
        #   2. frete de entregas por parceiro PetOrlândia (retido para
        #      repasse ao entregador); frete de entrega própria ('propria')
        #      fica com o lojista.
        fee_produtos = max(
            Decimal("0.00"),
            shipping["products_total"] - shipping["seller_products_total"],
        )
        marketplace_fee = float(
            (fee_produtos + shipping["platform_freight_total"]).quantize(Decimal("0.01"))
        )
        if marketplace_fee > 0:
            preference_data["marketplace_fee"] = marketplace_fee
    current_app.logger.debug("MP Preference Payload:\n%s",
                             redact_sensitive_text(json.dumps(preference_data, indent=2, ensure_ascii=False)))

    # 5️⃣ cria Preference no Mercado Pago
    try:
        sdk = mp_sdk(sdk_access_token) if sdk_access_token else mp_sdk()
        resp = sdk.preference().create(preference_data)
    except Exception:
        current_app.logger.exception("Erro de conexão com Mercado Pago")
        return respond_error("Falha ao conectar com Mercado Pago.")

    if resp.get("status") != 201:
        current_app.logger.error("MP error (HTTP %s): %s", resp["status"], redact_sensitive_text(str(resp)))
        return respond_error("Erro ao iniciar pagamento.")

    pref = resp["response"]
    payment.transaction_id = str(pref["id"])       # preference_id
    payment.init_point     = pref["init_point"]
    db.session.commit()

    session["last_pending_payment"] = payment.id
    # Marca a saída do site rumo ao Mercado Pago. Cruzado com
    # purchase_completed, é o que dá a taxa de abandono do checkout.
    track_event(
        'checkout_started',
        amount=float(payment.amount or 0),
        items=sum(int(it.quantity or 0) for it in order.items),
    )
    if prefers_json:
        return jsonify(success=True, redirect=pref["init_point"])
    return redirect(pref["init_point"])


@bp.route("/notificacoes", methods=["POST", "GET"])
@csrf.exempt
def notificacoes_mercado_pago():
    if request.method == "GET":
        return jsonify(status="pong"), 200

    secret = current_app.config.get("MERCADOPAGO_WEBHOOK_SECRET", "")
    if not verify_mp_signature(request, secret):
        return jsonify(error="invalid signature"), 400

    # Check notification type
    notification_type = request.args.get("type") or request.args.get("topic")
    data = request.get_json(silent=True) or {}
    mp_id = (data.get("data", {}).get("id") or  # v1
             data.get("resource", "").split("/")[-1])  # v2

    if not mp_id:
        return jsonify(status="ignored"), 200

    if notification_type in {"subscription_preapproval", "subscription_authorized_payment"}:
        try:
            provider = MercadoPagoSubscriptionClient(
                current_app.config.get("MERCADOPAGO_ACCESS_TOKEN", "")
            )
            if notification_type == "subscription_preapproval":
                billing_record = sync_preapproval_payload(
                    provider.get_preapproval(str(mp_id))
                )
            else:
                billing_record = sync_authorized_payment_payload(
                    provider.get_authorized_payment(str(mp_id))
                )
            if not billing_record:
                db.session.rollback()
                return jsonify(status="ignored"), 200
            db.session.commit()
            current_app.logger.info(
                "Mercado Pago membership webhook synchronized type=%s resource_id=%s",
                notification_type,
                mp_id,
            )
            return jsonify(status="ok"), 200
        except LookupError:
            db.session.rollback()
            return jsonify(status="not_found"), 404
        except (MercadoPagoBillingError, SQLAlchemyError):
            db.session.rollback()
            current_app.logger.exception(
                "Falha ao processar webhook de assinatura Mercado Pago type=%s id=%s",
                notification_type,
                mp_id,
            )
            return jsonify(error="billing sync failed"), 500

    if notification_type != "payment":
        current_app.logger.info("Ignoring non-payment notification: %s", notification_type)
        return jsonify(status="ignored"), 200

    # Query payment
    resp = mp_sdk().payment().get(mp_id)
    if resp.get("status") == 404:
        with db.session.begin():
            p = PendingWebhook.query.filter_by(mp_id=mp_id).first()
            if not p:
                db.session.add(PendingWebhook(mp_id=mp_id))
        return jsonify(status="retry_later"), 202
    if resp.get("status") != 200:
        return jsonify(error="api error"), 500

    # Process payment info
    info = resp["response"]
    status = info["status"]
    extref = info.get("external_reference")
    if not extref:
        return jsonify(status="ignored"), 200

    if extref.startswith("vet-membership-"):
        try:
            charge = sync_membership_payment_payload(info)
            if not charge:
                db.session.rollback()
                current_app.logger.warning(
                    "Veterinarian membership not found for payment %s reference %s",
                    mp_id,
                    extref,
                )
                return jsonify(error="membership not found"), 404
            db.session.commit()
            current_app.logger.info(
                "Mercado Pago membership charge synchronized payment_id=%s charge_id=%s status=%s applied=%s",
                mp_id,
                charge.id,
                charge.status,
                bool(charge.access_applied_at),
            )
            return jsonify(status="ok"), 200
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception(
                "Falha ao persistir cobrança de assinatura payment_id=%s",
                mp_id,
            )
            return jsonify(error="billing persistence failed"), 500

    # Update database
    status_map = {
        "approved": PaymentStatus.COMPLETED,
        "authorized": PaymentStatus.COMPLETED,
        "pending": PaymentStatus.PENDING,
        "in_process": PaymentStatus.PENDING,
        "in_mediation": PaymentStatus.PENDING,
        "rejected": PaymentStatus.FAILED,
        "cancelled": PaymentStatus.FAILED,
        "refunded": PaymentStatus.FAILED,
        "expired": PaymentStatus.FAILED,
    }

    bloco_id = None
    if extref and extref.startswith('bloco_orcamento-'):
        try:
            bloco_id = int(extref.split('-', 1)[1])
        except (ValueError, TypeError):
            bloco_id = None

    bloco_exames_id = None
    if extref and extref.startswith('bloco_exames-'):
        try:
            bloco_exames_id = int(extref.split('-', 1)[1])
        except (ValueError, TypeError):
            bloco_exames_id = None

    orcamento_id = None
    if extref and extref.startswith('orcamento-'):
        try:
            orcamento_id = int(extref.split('-', 1)[1])
        except (ValueError, TypeError):
            orcamento_id = None

    onboarding = _resolve_health_onboarding(extref) if extref else None
    payment_status = status_map.get(status, PaymentStatus.PENDING)

    grooming_sub = None
    if extref and extref.startswith('grooming-'):
        try:
            from models import GroomingSubscription
            grooming_sub = GroomingSubscription.query.get(int(extref.split('-', 1)[1]))
        except (ValueError, TypeError):
            pass

    racao_sub = None
    if extref and extref.startswith('racao-assinatura-'):
        try:
            from models import RacaoAssinatura
            racao_sub = RacaoAssinatura.query.get(int(extref.rsplit('-', 1)[1]))
        except (ValueError, TypeError):
            pass

    # O funil de receita se fecha aqui: é o webhook que sabe se o pagamento
    # entrou. O evento é montado dentro da transação mas só disparado depois
    # dela — track_event commita, e um commit no meio do bloco publicaria
    # estado parcial.
    revenue_event: tuple[str, dict] | None = None

    try:
        with db.session.begin():
            pay = Payment.query.filter_by(external_reference=extref).first()
            bloco = BlocoOrcamento.query.get(bloco_id) if bloco_id else None
            orcamento = Orcamento.query.get(orcamento_id) if orcamento_id else None
            bloco_exames = None
            if bloco_exames_id:
                from models import BlocoExames
                bloco_exames = BlocoExames.query.get(bloco_exames_id)

            if not pay and not bloco and not orcamento and not onboarding and not grooming_sub and not racao_sub and not bloco_exames:
                current_app.logger.warning("Payment %s not found for external_reference %s", mp_id, extref)
                return jsonify(error="payment not found"), 404

            if pay:
                previous_status = pay.status
                payment_status = advance_payment_status(
                    pay.status,
                    payment_status,
                    provider_status=status,
                )
                pay.status = payment_status

                # Só a primeira transição vira evento: o Mercado Pago reenvia
                # a mesma notificação e uma compra não pode ser contada duas
                # vezes.
                if previous_status != payment_status:
                    if payment_status == PaymentStatus.COMPLETED:
                        revenue_event = ('purchase_completed', {
                            'amount': float(pay.amount or 0),
                            'method': str(status or ''),
                            'user_id': pay.user_id,
                        })
                    elif payment_status == PaymentStatus.FAILED:
                        revenue_event = ('payment_failed', {
                            'amount': float(pay.amount or 0),
                            'reason': str(status or ''),
                            'user_id': pay.user_id,
                        })
                pay.mercado_pago_id = mp_id

                if pay.external_reference and pay.external_reference.startswith('vet-membership-'):
                    _sync_veterinarian_membership_payment(pay)

                if (
                    pay.status == PaymentStatus.COMPLETED
                    and pay.external_reference
                    and pay.external_reference.startswith('vacserv-')
                ):
                    from models import VaccineServiceRequest
                    from services.notifications import queue_admin_action_notification
                    from services.vaccine_service_paid import mark_request_paid
                    try:
                        vacserv_id = int(pay.external_reference.split('-', 1)[1])
                    except (ValueError, TypeError):
                        vacserv_id = None
                    if vacserv_id:
                        vacserv_req = VaccineServiceRequest.query.get(vacserv_id)
                        if vacserv_req:
                            mark_request_paid(vacserv_req)
                            tutor = vacserv_req.user
                            queue_admin_action_notification(
                                title=f'Pedido de vacina pago #{vacserv_req.id}',
                                body=(
                                    f'Tutor: {tutor.name if tutor else "?"}\n'
                                    f'Pet: {vacserv_req.animal.name if vacserv_req.animal else "?"}\n'
                                    f'Vacina(s): {vacserv_req.item_nome}\n'
                                    f'Valor: R$ {float(vacserv_req.valor or 0):.2f}'
                                ),
                                event_type='vaccine_service.paid',
                                entity_type='vaccine_service_request',
                                entity_id=vacserv_req.id,
                                priority='high',
                                url=url_for('servicos_vacinas_admin', _external=True),
                                idempotency_key=f'vacserv-paid:{vacserv_req.id}',
                            )

                if (
                    pay.status == PaymentStatus.COMPLETED
                    and pay.external_reference
                    and pay.external_reference.startswith('petsitter-')
                ):
                    from models import PetsitterRequest
                    from services.notifications import queue_admin_action_notification
                    try:
                        petsitter_id = int(pay.external_reference.split('-', 1)[1])
                    except (ValueError, TypeError):
                        petsitter_id = None
                    if petsitter_id:
                        petsitter_req = PetsitterRequest.query.get(petsitter_id)
                        if petsitter_req:
                            tutor = petsitter_req.tutor
                            queue_admin_action_notification(
                                title=f'Pagamento de petsitter confirmado #{petsitter_req.id}',
                                body=(
                                    f'Tutor: {tutor.name if tutor else "?"}\n'
                                    f'Periodo: {petsitter_req.data_inicio.strftime("%d/%m/%Y")} a '
                                    f'{petsitter_req.data_fim.strftime("%d/%m/%Y")}\n'
                                    f'Valor: R$ {float(petsitter_req.preco_total or 0):.2f}'
                                ),
                                event_type='petsitter_request.paid',
                                entity_type='petsitter_request',
                                entity_id=petsitter_req.id,
                                priority='high',
                                url=url_for('petsitter_routes.petsitter_admin', _external=True),
                                idempotency_key=f'petsitter-paid:{petsitter_req.id}',
                            )

                if pay.status == PaymentStatus.COMPLETED and pay.order_id:
                    order = Order.query.get(pay.order_id)
                    if order and not DeliveryRequest.query.filter_by(order_id=pay.order_id).first():
                        # Agrupa itens por vendedor (clinica_id, casa_de_racao_id)
                        seller_items: dict = {}
                        for oi in order.items:
                            prod = oi.product
                            if not prod:
                                continue
                            key = (prod.clinica_id, prod.casa_de_racao_id)
                            seller_items.setdefault(key, []).append(oi)

                        for (clinica_id, casa_id), _ in seller_items.items():
                            dedupe_key = f"order:{pay.order_id}:clinic:{clinica_id or 0}:store:{casa_id or 0}"
                            existing_delivery = DeliveryRequest.query.filter_by(dedupe_key=dedupe_key).first()
                            if existing_delivery is None:
                                existing_delivery = DeliveryRequest.query.filter_by(
                                    order_id=pay.order_id,
                                    clinica_id=clinica_id,
                                    casa_de_racao_id=casa_id,
                                ).first()
                                if existing_delivery is not None and not existing_delivery.dedupe_key:
                                    existing_delivery.dedupe_key = dedupe_key
                            if existing_delivery is not None:
                                continue
                            tipo = 'plataforma'
                            if casa_id:
                                casa = CasaDeRacao.query.get(casa_id)
                                if casa and casa.modo_entrega == 'propria':
                                    tipo = 'propria'
                            elif clinica_id:
                                clinica = Clinica.query.get(clinica_id)
                                if clinica and clinica.modo_entrega == 'propria':
                                    tipo = 'propria'
                            db.session.add(DeliveryRequest(
                                order_id=pay.order_id,
                                requested_by_id=pay.user_id,
                                dedupe_key=dedupe_key,
                                status="pendente",
                                clinica_id=clinica_id,
                                casa_de_racao_id=casa_id,
                                tipo_entrega=tipo,
                            ))

                        # Feedback do pedido pago: confirma ao comprador e
                        # avisa o admin. Roda só na 1ª notificação (o guard de
                        # DeliveryRequest acima evita duplicar em retries).
                        comprador = order.user
                        _products_total, _shipping_total, paid_total = _order_customer_totals(order)
                        if comprador:
                            registrar_feedback_solicitacao(
                                comprador,
                                (
                                    f"Pagamento confirmado! Sua compra {order.public_reference}, "
                                    f"no total de {_money_label(paid_total)}, já está em preparação "
                                    f"e você será avisado sobre a entrega."
                                ),
                                kind='order_paid',
                            )
                        admin_body = _order_paid_admin_body(order, pay)
                        avisar_admin_nova_solicitacao(
                            f'Compra {order.public_reference} confirmada (pedido interno #{order.id})',
                            admin_body,
                        )

                    # Decrementa estoque das clínicas para produtos vinculados
                    if order:
                        from services.notifications import queue_admin_action_notification

                        comprador = order.user
                        queue_admin_action_notification(
                            title=f'Compra confirmada · {order.public_reference}',
                            body=_order_paid_admin_body(order, pay),
                            event_type='order.paid',
                            entity_type='order',
                            entity_id=order.id,
                            priority='high',
                            url=url_for('pedido_detail', order_id=order.id, _external=True),
                            idempotency_key=f'order-paid:{order.id}',
                        )
                        for oi in order.items:
                            prod = oi.product
                            if prod and prod.clinic_inventory_item_id:
                                inv = ClinicInventoryItem.query.get(prod.clinic_inventory_item_id)
                                if inv:
                                    qty_sold = oi.quantity
                                    before = inv.quantity
                                    inv.quantity = max(0, before - qty_sold)
                                    prod.stock = inv.quantity
                                    db.session.add(ClinicInventoryMovement(
                                        clinica_id=inv.clinica_id,
                                        item=inv,
                                        quantity_change=-qty_sold,
                                        quantity_before=before,
                                        quantity_after=inv.quantity,
                                        tipo='saida',
                                        motivo=f'Venda — Pedido #{order.id}',
                                    ))
                            # Decrementa estoque simples de casas de ração
                            if prod and prod.casa_de_racao_id:
                                prod.stock = max(0, prod.stock - oi.quantity)
                                _baixar_apresentacao_venda_online(prod, oi, order)

            normalized_status = _normalize_external_payment_status(status)

            if bloco:
                bloco.payment_status = normalized_status
                _sync_orcamento_payment_classification(bloco)

            if orcamento:
                new_payment_status = normalized_status
                orcamento.payment_status = new_payment_status
                if new_payment_status == 'paid':
                    paid_at = _parse_mp_datetime(info.get('date_approved')) or utcnow()
                    orcamento.paid_at = paid_at
                else:
                    orcamento.paid_at = None
                if status in {'pending', 'in_process', 'in_mediation'} and orcamento.status == 'draft':
                    orcamento.status = 'sent'
                elif status in {'approved', 'authorized'}:
                    orcamento.status = 'approved'
                elif status == 'rejected':
                    orcamento.status = 'rejected'
                elif status in {'cancelled', 'refunded', 'expired'}:
                    orcamento.status = 'canceled'
                _sync_orcamento_payment_classification(orcamento)

            if onboarding:
                _sync_health_subscription_from_onboarding(onboarding, payment_status, pay)

            if grooming_sub and payment_status == PaymentStatus.COMPLETED and not grooming_sub.active:
                grooming_sub.active = True
                grooming_sub.start_date = utcnow()
                if mp_id and not grooming_sub.mp_preapproval_id:
                    grooming_sub.mp_preapproval_id = mp_id

            if racao_sub and payment_status == PaymentStatus.COMPLETED:
                _process_racao_assinatura_ciclo(racao_sub, mp_id)

            if bloco_exames:
                bloco_exames.payment_status = normalized_status
                if normalized_status in ('paid', 'approved', 'completed'):
                    bloco_exames.paid_at = _parse_mp_datetime(info.get('date_approved')) or utcnow()
                    for ex in (bloco_exames.exames or []):
                        ex.payment_status = 'paid'
                        if ex.status == 'pendente':
                            ex.status = 'em_andamento'
                    try:
                        from services.notifications import queue_admin_action_notification
                        animal = bloco_exames.animal
                        tutor = getattr(animal, 'owner', None)
                        nomes_exames = ', '.join(e.nome for e in (bloco_exames.exames or []))
                        queue_admin_action_notification(
                            title=f'Exame contratado e pago #{bloco_exames.id}',
                            body=(
                                f'Tutor: {tutor.name if tutor else "Tutor"}\n'
                                f'Pet: {animal.name if animal else "Pet"}\n'
                                f'Exames: {nomes_exames}\n'
                                f'Status: Pago via Mercado Pago'
                            ),
                            event_type='exam.paid',
                            entity_type='bloco_exames',
                            entity_id=bloco_exames.id,
                            priority='high',
                            url=url_for('consulta_routes.imprimir_bloco_exames', bloco_id=bloco_exames.id, _external=True),
                            idempotency_key=f'bloco-exames-paid:{bloco_exames.id}',
                        )
                    except Exception:
                        current_app.logger.exception('Falha ao notificar contratacao de exame')

    except SQLAlchemyError as e:
        current_app.logger.exception("DB error: %s", e)
        return jsonify(error="db failure"), 500

    if revenue_event:
        event_name, payload = revenue_event
        track_event(event_name, source_path='/notificacoes', **payload)

    # Se o pagamento acima foi a primeira mensalidade de uma clínica, fecha a
    # conversão agora em vez de esperar a próxima reconciliação.
    from services.membership_conversion import process_pending_conversions

    try:
        process_pending_conversions()
    except Exception:  # noqa: BLE001 — a notificação já foi aplicada
        db.session.rollback()
        current_app.logger.exception('Falha ao processar conversões após webhook')

    return jsonify(status="updated"), 200


@bp.route("/pagamento/<status>", methods=["GET"])
def legacy_pagamento(status):
    extref = request.args.get("external_reference")
    payment = None

    if extref and extref.isdigit():
        payment = Payment.query.get(int(extref))

    if not payment:
        mp_id = (request.args.get("collection_id") or
                 request.args.get("payment_id"))
        if mp_id:
            payment = Payment.query.filter(
                (Payment.mercado_pago_id == mp_id) |
                (Payment.transaction_id == mp_id)
            ).first()

    if not payment:
        pref_id = request.args.get("preference_id")
        if pref_id:
            payment = Payment.query.filter_by(transaction_id=pref_id).first()

    mp_status = (request.args.get("status") or
                 request.args.get("collection_status") or
                 status)

    if not payment:
        if mp_status in {"success", "completed", "approved", "sucesso"}:
            return render_template("auth/sucesso.html")
        abort(404)

    return redirect(url_for("payment_status", payment_id=payment.id, status=mp_status))


@bp.route("/order/<int:order_id>/edit_address", methods=["GET", "POST"])
@login_required
def edit_order_address(order_id):
    order = Order.query.get_or_404(order_id)
    if order.user_id != current_user.id:
        abort(403)

    form = EditAddressForm(obj=order)
    if form.validate_on_submit():
        order.shipping_address = form.shipping_address.data
        db.session.commit()
        flash("Endereço atualizado.", "success")
        if order.payment:
            return redirect(url_for("payment_status", payment_id=order.payment.id))
        return redirect(url_for("loja"))

    payment_id = order.payment.id if order.payment else None
    return render_template("loja/edit_address.html", form=form, payment_id=payment_id)


@bp.route("/payment_status/<int:payment_id>", methods=["GET"])
@login_required
def payment_status(payment_id):
    payment = Payment.query.get_or_404(payment_id)

    if payment.user_id != current_user.id and not _is_admin():
        abort(403)

    result  = request.args.get("status") or payment.status.name.lower()

    form = CheckoutForm()

    delivery_req = (DeliveryRequest.query
                    .filter_by(order_id=payment.order_id)
                    .first())

    # endpoint a usar
    endpoint = "delivery_detail"  # agora é um só

    # Limpa o pedido da sessão quando o pagamento foi concluído
    if result in {"success", "completed", "approved"}:
        session.pop("current_order", None)

    order = payment.order if (
        current_user.is_authenticated and payment.user_id == current_user.id
    ) else None

    delivery_estimate = None
    if order and order.created_at:
        delivery_estimate = order.created_at + timedelta(days=5)

    cancel_url = (
        url_for('buyer_cancel_delivery', req_id=delivery_req.id)
        if delivery_req and delivery_req.status not in ['cancelada', 'concluida']
        else None
    )
    edit_address_url = url_for('edit_order_address', order_id=payment.order_id) if order else None

    related_products = []
    if order and result in {"success", "completed", "approved"}:
        purchased_ids = [item.product_id for item in order.items]
        related_products = Product.query.filter(
            Product.id.notin_(purchased_ids),
            Product.status == 'active',
            Product.is_demo.is_(False),
            Product.stock > 0,
        ).order_by(Product.id.desc()).limit(3).all()

    return render_template(
        "loja/payment_status.html",
        payment          = payment,
        result           = result,
        req_id           = delivery_req.id if delivery_req else None,
        req_endpoint     = endpoint,
        order            = order,
        form             = form,
        delivery_estimate= delivery_estimate,
        cancel_url       = cancel_url,
        edit_address_url = edit_address_url,
        related_products = related_products,
    )


@bp.route("/minhas-compras", methods=["GET"])
@login_required
def minhas_compras():
    page = request.args.get("page", 1, type=int)
    per_page = 20

    pagination = (Order.query
                  .join(Order.payment)
                  .options(joinedload(Order.payment), selectinload(Order.items).joinedload(OrderItem.product))
                  .filter(Order.user_id == current_user.id,
                          Payment.status == PaymentStatus.COMPLETED)
                  .order_by(Order.created_at.desc())
                  .paginate(page=page, per_page=per_page, error_out=False))

    return render_template(
        "loja/minhas_compras.html",
        orders=pagination.items,
        pagination=pagination,
        PaymentStatus=PaymentStatus,
    )


@bp.route('/pedidos/<int:order_id>/comprar-novamente', methods=['GET'])
@login_required
def comprar_novamente(order_id):
    order = Order.query.filter_by(id=order_id, user_id=current_user.id).first_or_404()
    if not order.payment or order.payment.status != PaymentStatus.COMPLETED:
        abort(404)
    product_ids = {item.product_id for item in order.items}
    products = (_build_loja_query('', 'all').filter(Product.id.in_(product_ids)).all()
                if product_ids else [])
    # The buyer reviews today's price and presentation before changing the cart.
    return render_template('loja/comprar_novamente.html', order=order, products=products)


@bp.route("/pedidos/<int:order_id>/confirmar-recebimento", methods=["POST"])
@login_required
def confirmar_recebimento_pedido(order_id):
    """Tutor confirma que o pedido chegou — base para liberar repasses."""
    order = Order.query.get_or_404(order_id)
    if order.user_id != current_user.id:
        abort(403)
    if order.received_at is None:
        order.received_at = now_in_brazil()
        db.session.commit()
        flash('Recebimento confirmado. Obrigado!', 'success')
    else:
        flash('Este pedido já estava confirmado como recebido.', 'info')
    return redirect(url_for('minhas_compras'))


@bp.route("/pedido/<int:order_id>", methods=["GET"])
@login_required
def pedido_detail(order_id):
    order = (Order.query
             .options(
                 joinedload(Order.items).joinedload(OrderItem.product),
                 joinedload(Order.user),
                 joinedload(Order.payment),
                 joinedload(Order.delivery_requests).joinedload(DeliveryRequest.pickup).joinedload(PickupLocation.endereco),
                 joinedload(Order.delivery_requests).joinedload(DeliveryRequest.worker)
             )
             .get_or_404(order_id))

    req = order.delivery_requests[0] if order.delivery_requests else None
    is_admin_user = bool(
        current_user.is_authenticated
        and getattr(current_user, "role", None) == "admin"
    )
    is_buyer = order.user_id == current_user.id
    is_assigned_delivery = bool(
        getattr(current_user, "worker", None) == "delivery"
        and req
        and req.worker_id == current_user.id
    )
    if not (is_admin_user or is_buyer or is_assigned_delivery):
        abort(403)

    items = order.items
    buyer = order.user
    delivery_worker = req.worker if req else None
    products_total, shipping_total, total = _order_customer_totals(order)

    if is_admin_user:
        role = "admin"
    elif is_assigned_delivery:
        role = "worker"
    elif buyer and current_user.id == buyer.id:
        role = "buyer"
    else:
        abort(403)

    status_label, status_badge_class = {
        'pendente': ('Pendente', 'bg-warning text-dark'),
        'em_andamento': ('Em andamento', 'bg-info text-dark'),
        'concluida': ('Concluída', 'bg-success'),
        'cancelada': ('Cancelada', 'bg-danger'),
    }.get(getattr(req, 'status', ''), ('Aguardando entrega', 'bg-secondary'))

    form = CheckoutForm()
    edit_address_url = url_for("edit_order_address", order_id=order.id)
    cancel_url = (
        url_for("buyer_cancel_delivery", req_id=req.id)
        if req and req.status not in ['cancelada', 'concluida']
        else None
    )

    return render_template(
        "loja/pedido_cliente.html" if role == 'buyer' else "entregas/delivery_detail.html",
        req=req,
        order=order,
        items=items,
        buyer=buyer,
        delivery_worker=delivery_worker,
        total=total,
        products_total=products_total,
        shipping_total=shipping_total,
        role=role,
        form=form,
        edit_address_url=edit_address_url,
        cancel_url=cancel_url,
        status_label=status_label,
        status_badge_class=status_badge_class,
    )



# ---------------------------------------------------------------------------
# Assinatura de ração (recorrência via preapproval Mercado Pago)
# ---------------------------------------------------------------------------

# frequência em dias -> (frequency, frequency_type) do preapproval
RACAO_ASSINATURA_FREQUENCIAS = {
    15: (15, 'days'),
    30: (1, 'months'),
    60: (2, 'months'),
    90: (3, 'months'),
}


def _process_racao_assinatura_ciclo(racao_sub, mp_id=None):
    """Materializa exatamente um pedido para cada pagamento recorrente."""
    from models import RacaoAssinaturaCiclo

    provider_payment_id = str(mp_id or '').strip()
    if not provider_payment_id:
        current_app.logger.error(
            'Ciclo da assinatura %s sem payment id; ignorado por segurança',
            racao_sub.id,
        )
        return None
    existing = RacaoAssinaturaCiclo.query.filter_by(
        provider_payment_id=provider_payment_id,
    ).first()
    if existing:
        return existing

    primeira_vez = racao_sub.status != 'active'
    if primeira_vez:
        racao_sub.status = 'active'
        racao_sub.activated_at = utcnow()
    racao_sub.ciclos_pagos = (racao_sub.ciclos_pagos or 0) + 1
    racao_sub.ultimo_ciclo_em = utcnow()

    produto = racao_sub.product
    nome_produto = racao_sub.variant.name if racao_sub.variant else (produto.name if produto else 'Assinatura')
    quantidade = racao_sub.quantidade or 1
    unit_price = Decimal(str(racao_sub.preco_unitario or 0))
    if unit_price <= 0:
        subtotal = Decimal(str(racao_sub.preco_ciclo or 0)) - Decimal(str(racao_sub.frete_ciclo or 0))
        unit_price = (subtotal / Decimal(quantidade)).quantize(Decimal('0.01'))

    order = Order(user_id=racao_sub.user_id, shipping_address=racao_sub.endereco_entrega)
    db.session.add(order)
    db.session.flush()

    base_price = Decimal(str(
        racao_sub.variant.price if racao_sub.variant else (produto.price if produto else 0)
    ))
    discount = produto.subscription_discount if produto else Decimal('0')
    seller_unit = (base_price * (Decimal('1') - discount / Decimal('100'))).quantize(Decimal('0.01'))
    db.session.add(OrderItem(
        order_id=order.id,
        product_id=racao_sub.product_id,
        variant_id=racao_sub.variant_id,
        item_name=nome_produto,
        quantity=quantidade,
        unit_price=unit_price,
        seller_unit_amount=seller_unit,
        platform_fee_amount=max(Decimal('0'), unit_price - seller_unit),
        seller_type=('casa_de_racao' if produto and produto.casa_de_racao_id else 'clinica' if produto and produto.clinica_id else None),
        seller_id=(produto.casa_de_racao_id if produto and produto.casa_de_racao_id else produto.clinica_id if produto else None),
    ))

    casa = produto.casa_de_racao if produto else None
    clinica = produto.clinica if produto else None
    tipo_entrega = 'propria' if (
        (casa and casa.modo_entrega == 'propria') or
        (clinica and clinica.modo_entrega == 'propria')
    ) else 'plataforma'
    db.session.add(DeliveryRequest(
        order_id=order.id,
        requested_by_id=racao_sub.user_id,
        dedupe_key=f'racao-subscription:{racao_sub.id}:payment:{provider_payment_id}',
        status='pendente',
        clinica_id=produto.clinica_id if produto else None,
        casa_de_racao_id=produto.casa_de_racao_id if produto else None,
        tipo_entrega=tipo_entrega,
        frete_valor=racao_sub.frete_ciclo or Decimal('0'),
    ))

    stock_attention = False
    if racao_sub.variant:
        before = racao_sub.variant.stock or 0
        stock_attention = before < quantidade
        racao_sub.variant.stock = max(0, before - quantidade)
    if produto and produto.clinic_inventory_item_id:
        inv = ClinicInventoryItem.query.get(produto.clinic_inventory_item_id)
        if inv:
            before = inv.quantity or 0
            stock_attention = stock_attention or before < quantidade
            inv.quantity = max(0, before - quantidade)
            produto.stock = inv.quantity
            db.session.add(ClinicInventoryMovement(
                clinica_id=inv.clinica_id,
                item=inv,
                quantity_change=-min(before, quantidade),
                quantity_before=before,
                quantity_after=inv.quantity,
                tipo='saida',
                motivo=f'Assinatura — Pedido #{order.id}',
            ))
    elif produto:
        before = produto.stock or 0
        stock_attention = stock_attention or before < quantidade
        produto.stock = max(0, before - quantidade)

    cycle = RacaoAssinaturaCiclo(
        assinatura_id=racao_sub.id,
        provider_payment_id=provider_payment_id,
        order_id=order.id,
        valor=racao_sub.preco_ciclo,
        status='stock_attention' if stock_attention else 'paid',
        processed_at=utcnow(),
    )
    db.session.add(cycle)

    # Tutor: confirmação do ciclo
    try:
        from services.push import push_to_user
        push_to_user(
            racao_sub.user_id,
            'Assinatura confirmada 🐾' if primeira_vez else 'Ração a caminho 🐾',
            f'Pagamento confirmado: {nome_produto}. A entrega será preparada.',
            url='/minhas-assinaturas-racao',
            tag='racao-assinatura',
        )
    except Exception:  # noqa: BLE001
        current_app.logger.debug('push tutor assinatura falhou', exc_info=True)

    # Lojista: preparar entrega
    if casa and casa.owner_id:
        endereco = racao_sub.endereco_entrega or 'endereço cadastrado do cliente'
        cliente = racao_sub.user.name if racao_sub.user else 'cliente'
        texto = (
            f'Assinatura #{racao_sub.id}: preparar entrega de {racao_sub.quantidade}x '
            f'{nome_produto} para {cliente} ({endereco}).'
        )
        try:
            from services.push import push_to_user
            push_to_user(casa.owner_id, 'Nova entrega de assinatura 📦', texto,
                         url=f'/casa-de-racao/{casa.id}/entregas', tag='racao-assinatura')
        except Exception:  # noqa: BLE001
            current_app.logger.debug('push lojista assinatura falhou', exc_info=True)
        owner = getattr(casa, 'owner', None)
        email = getattr(owner, 'email', None)
        if email:
            try:
                mail.send(MailMessage(
                    subject='PetOrlândia — nova entrega de assinatura',
                    recipients=[email],
                    body=texto,
                ))
            except Exception:  # noqa: BLE001
                current_app.logger.warning('Falha ao avisar lojista por e-mail (assinatura %s)', racao_sub.id)
    if stock_attention:
        avisar_admin_nova_solicitacao(
            f'Estoque insuficiente na assinatura #{racao_sub.id}',
            f'O pedido #{order.id} foi cobrado e precisa de reposição urgente: {quantidade}x {nome_produto}.',
        )
    return cycle


@bp.route('/produto/<int:product_id>/assinar', methods=['GET', 'POST'])
@login_required
def racao_assinar(product_id):
    """Cria uma assinatura recorrente do produto (ração e afins)."""
    from models import Animal, ProductVariant, RacaoAssinatura

    product = Product.query.get_or_404(product_id)
    if product.status != 'active' or not product.subscription_enabled:
        abort(404)

    variantes = [v for v in (product.variants or []) if v.status == 'active']
    animais = (
        Animal.query
        .filter_by(user_id=current_user.id)
        .filter(Animal.removido_em.is_(None))
        .all()
    )

    if request.method == 'POST':
        freq = request.form.get('frequencia_dias', type=int) or 30
        if freq not in RACAO_ASSINATURA_FREQUENCIAS:
            flash('Escolha uma frequência válida para a assinatura.', 'danger')
            return redirect(url_for('racao_assinar', product_id=product.id))
        quantidade = max(1, min(request.form.get('quantidade', type=int) or 1, 10))
        variant = None
        variant_id = request.form.get('variant_id', type=int)
        if variantes:
            variant = ProductVariant.query.filter_by(
                id=variant_id,
                product_id=product.id,
                status='active',
            ).first()
            if not variant:
                flash('Escolha uma apresentação válida.', 'danger')
                return redirect(url_for('racao_assinar', product_id=product.id))
        animal_id = request.form.get('animal_id', type=int) or None
        if animal_id and not any(a.id == animal_id for a in animais):
            animal_id = None
        endereco = (request.form.get('endereco_entrega') or '').strip()[:255]
        if not endereco:
            flash('Informe o endereço completo de cada entrega.', 'danger')
            return redirect(url_for('racao_assinar', product_id=product.id))
        if request.form.get('subscription_consent') != 'yes':
            flash('Confirme que entendeu e autoriza a cobrança recorrente.', 'danger')
            return redirect(url_for('racao_assinar', product_id=product.id))

        preco_unit = variant.preco_publico if variant else product.preco_publico
        preco_unit = product.subscription_price_from_public(preco_unit)
        frete_ciclo = Decimal(str(product.subscription_shipping_fee or 0)).quantize(Decimal('0.01'))
        preco_ciclo = (preco_unit * quantidade + frete_ciclo).quantize(Decimal('0.01'))
        if preco_ciclo <= 0:
            flash('Produto sem preço válido para assinatura.', 'danger')
            return redirect(url_for('produto_detail', product_id=product.id))

        variant_filter = (
            RacaoAssinatura.variant_id.is_(None)
            if variant is None else RacaoAssinatura.variant_id == variant.id
        )
        animal_filter = (
            RacaoAssinatura.animal_id.is_(None)
            if animal_id is None else RacaoAssinatura.animal_id == animal_id
        )
        duplicate = RacaoAssinatura.query.filter(
            RacaoAssinatura.user_id == current_user.id,
            RacaoAssinatura.product_id == product.id,
            variant_filter,
            animal_filter,
            RacaoAssinatura.quantidade == quantidade,
            RacaoAssinatura.frequencia_dias == freq,
            RacaoAssinatura.status.in_(['creating', 'pending', 'active', 'cancel_pending']),
        ).order_by(RacaoAssinatura.created_at.desc()).first()
        if duplicate:
            if duplicate.status == 'active':
                flash('Você já possui esta assinatura ativa. Gerencie-a abaixo.', 'info')
                return redirect(url_for('racao_minhas_assinaturas'))
            if duplicate.init_point:
                flash('Retomamos a configuração de pagamento que já estava em andamento.', 'info')
                return redirect(duplicate.init_point)
            duplicate.status = 'failed'
            duplicate.last_error = 'Configuração anterior sem URL de checkout; substituída com segurança.'

        sub = RacaoAssinatura(
            user_id=current_user.id,
            product_id=product.id,
            variant_id=variant.id if variant else None,
            animal_id=animal_id,
            quantidade=quantidade,
            frequencia_dias=freq,
            preco_unitario=preco_unit,
            frete_ciclo=frete_ciclo,
            preco_ciclo=preco_ciclo,
            endereco_entrega=endereco,
            status='creating',
            consent_at=utcnow(),
            consent_ip=(request.access_route[0] if request.access_route else request.remote_addr),
            consent_user_agent=(request.user_agent.string or '')[:255],
            terms_version='store-subscription-2026-08-01',
        )
        db.session.add(sub)
        db.session.commit()

        frequency, frequency_type = RACAO_ASSINATURA_FREQUENCIAS[freq]
        nome_item = variant.name if variant else product.name
        preapproval_data = {
            'reason': f'Assinatura {nome_item} — PetOrlândia',
            'back_url': url_for('racao_minhas_assinaturas', _external=True),
            'payer_email': current_user.email,
            'auto_recurring': {
                'frequency': frequency,
                'frequency_type': frequency_type,
                'transaction_amount': float(preco_ciclo),
                'currency_id': 'BRL',
            },
            'external_reference': f'racao-assinatura-{sub.id}',
        }
        try:
            resp = mp_sdk().preapproval().create(preapproval_data)
        except Exception as exc:
            current_app.logger.exception('Erro ao criar preapproval de assinatura de ração')
            sub.status = 'failed'
            sub.last_error = str(exc)[:500]
            db.session.commit()
            flash('Falha ao conectar com o Mercado Pago. Tente novamente.', 'danger')
            return redirect(url_for('produto_detail', product_id=product.id))

        if resp.get('status') not in {200, 201}:
            current_app.logger.warning('Preapproval de ração rejeitado: %s', redact_sensitive_text(str(resp)))
            sub.status = 'failed'
            sub.last_error = str(resp.get('response') or resp)[:500]
            db.session.commit()
            flash('Erro ao iniciar a assinatura. Tente novamente.', 'danger')
            return redirect(url_for('produto_detail', product_id=product.id))

        body = resp.get('response', {}) or {}
        mp_id = body.get('id')
        init_point = body.get('init_point') or body.get('sandbox_init_point')
        if not init_point or not mp_id:
            sub.status = 'failed'
            sub.last_error = 'Mercado Pago não retornou a identificação e a URL do checkout.'
            db.session.commit()
            flash('Erro ao iniciar a assinatura.', 'danger')
            return redirect(url_for('produto_detail', product_id=product.id))
        sub.mp_preapproval_id = str(mp_id) if mp_id else None
        sub.init_point = init_point
        sub.status = 'pending'
        sub.last_error = None
        db.session.commit()
        track_event(
            'subscription_started',
            plan='racao',
            amount=float(preco_ciclo or 0),
            category=product.category,
        )
        return redirect(init_point)

    return render_template(
        'loja/assinar_racao.html',
        product=product,
        variantes=variantes,
        animais=animais,
        frequencias=RACAO_ASSINATURA_FREQUENCIAS,
    )


@bp.route('/minhas-assinaturas-racao')
@login_required
def racao_minhas_assinaturas():
    from models import RacaoAssinatura

    assinaturas = (
        RacaoAssinatura.query
        .filter_by(user_id=current_user.id)
        .order_by(RacaoAssinatura.created_at.desc())
        .all()
    )
    return render_template('loja/minhas_assinaturas_racao.html', assinaturas=assinaturas)


@bp.route('/assinatura-racao/<int:sub_id>/cancelar', methods=['POST'])
@login_required
def racao_assinatura_cancelar(sub_id):
    from models import RacaoAssinatura

    sub = RacaoAssinatura.query.get_or_404(sub_id)
    if sub.user_id != current_user.id and not _is_admin():
        abort(403)
    if sub.status in {'canceled', 'cancelled'}:
        flash('Esta assinatura já está cancelada.', 'info')
        return redirect(url_for('racao_minhas_assinaturas'))
    if sub.mp_preapproval_id:
        try:
            response = mp_sdk().preapproval().update(sub.mp_preapproval_id, {'status': 'canceled'})
            body = response.get('response', {}) or {}
            if response.get('status') not in {200, 201} or body.get('status') not in {None, 'canceled'}:
                raise RuntimeError(str(body or response))
        except Exception as exc:
            current_app.logger.exception('Falha ao cancelar preapproval %s', sub.mp_preapproval_id)
            sub.last_error = f'Falha ao cancelar no Mercado Pago: {exc}'[:500]
            db.session.commit()
            flash(
                'Não foi possível confirmar o cancelamento no Mercado Pago. '
                'A assinatura continua ativa; tente novamente ou fale com o suporte.',
                'danger',
            )
            return redirect(url_for('racao_minhas_assinaturas'))
    sub.status = 'canceled'
    sub.cancelled_at = utcnow()
    sub.last_error = None
    db.session.commit()
    flash('Assinatura cancelada. Nenhuma nova cobrança será feita.', 'info')
    return redirect(url_for('racao_minhas_assinaturas'))

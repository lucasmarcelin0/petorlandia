"""Views do domínio auth_routes (migrado do app.py)."""
from flask import Blueprint
import hashlib, os, re, uuid
from urllib.parse import quote
from datetime import datetime
from extensions import csrf, db, limiter, mail
from services.product_analytics import queue_ga_event, track_event
from flask import abort, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from flask_mail import Message as MailMessage
from forms import ChangePasswordForm, DeleteAccountForm, EditProfileForm, FirstAccessPasswordForm, FirstAccessPhoneForm, LoginForm, RegistrationForm, ResetPasswordForm, ResetPasswordRequestForm
from models import Endereco, Transaction, User
from models.usuarios import is_placeholder_email
from sqlalchemy import func
from template_filters import normalize_email, normalize_phone
from time_utils import BR_TZ
from urllib.parse import urlparse
from werkzeug.utils import secure_filename

# Helpers ainda hospedados no app.py (realocação em fases futuras).
from app import (  # noqa: E402
    _first_access_invite_from_token,
    _first_access_next_url,
    _first_access_user_allowed,
    _first_access_user_from_signed_token,
    _geocode_endereco,
    _is_provisional_first_access_user,
    _sanitize_login_next_url,
    _update_coordinates_from_request,
    brazilian_mobile_variants,
    find_user_by_login_identifier,
    find_users_by_phone,
    s,
)

bp = Blueprint("auth_routes", __name__)


def _auth_audience():
    """Return a known acquisition audience without trusting arbitrary input."""

    audience = (request.values.get("audience") or "").strip().lower()
    return audience if audience in {"student"} else None


def _login_identifier_hash():
    identifier = (
        request.form.get('login')
        or request.form.get('email')
        or ''
    ).strip().lower()
    return hashlib.sha256(identifier.encode('utf-8')).hexdigest()[:20]


def _login_rate_limit_key():
    """Limita tentativas por rede e identificador, sem guardar o e-mail no cache."""

    return f"{request.remote_addr or 'unknown'}:{_login_identifier_hash()}"


def _login_identifier_rate_limit_key():
    """Limite por identificador, somando todos os IPs.

    O limite por IP+identificador é contornável trocando de IP, e a conta PMO é
    justamente a mais exposta: o identificador é o celular e a senha da
    carteirinha é curta. Este segundo limite fecha o ataque distribuído sobre um
    único telefone.
    """

    return f"identifier:{_login_identifier_hash()}"


def get_blueprint():
    return bp


def upload_to_s3(*args, **kwargs):
    # Late-binding: testes fazem monkeypatch de app.upload_to_s3.
    import app as app_module
    return app_module.upload_to_s3(*args, **kwargs)



def pode_receber_link_de_senha(user) -> bool:
    return bool(
        user
        and not getattr(user, 'email_is_placeholder', False)
        and not is_placeholder_email(user.email)
    )


def enviar_link_redefinicao_senha(user) -> bool:
    """Envia ao e-mail da própria conta o link de definir/redefinir senha.

    Devolve ``False`` se o envio falhar (SMTP ausente ou fora do ar).
    """
    token = s.dumps(user.email, salt='password-reset-salt')
    base_url = os.environ.get('FRONTEND_URL', 'http://127.0.0.1:5000')
    link = f"{base_url}{url_for('reset_password', token=token)}"

    msg = MailMessage(
        subject='Redefinir sua senha - PetOrlândia',
        sender=current_app.config['MAIL_DEFAULT_SENDER'],
        recipients=[user.email],
        body=f'Clique no link para redefinir sua senha: {link}',
        html=f""" 
            <!DOCTYPE html>
            <html lang="pt-BR">
            <head><meta charset="UTF-8"><title>Redefinição de Senha</title></head>
            <body style="font-family: Arial; padding: 20px;">
                <h2>🐾 PetOrlândia</h2>
                <p>Recebemos uma solicitação para redefinir sua senha.</p>
                <p><a href="{link}" style="background:#0d6efd;color:white;padding:10px 20px;text-decoration:none;border-radius:5px;">Redefinir Senha</a></p>
                <p>Se você não solicitou, ignore este e-mail.</p>
                <hr><small>PetOrlândia • Cuidando com amor dos seus melhores amigos</small>
            </body>
            </html>
        """
    )
    try:
        mail.send(msg)
    except Exception as exc:  # noqa: BLE001 - evita erro 500 quando SMTP não está configurado
        current_app.logger.warning(
            "Falha ao enviar e-mail de redefinição de senha para %s: %s",
            user.email,
            exc,
        )
        return False
    return True


@bp.route("/reset_password_request", methods=['GET', 'POST'])
@limiter.limit("5 per minute", methods=["POST"])
def reset_password_request():
    form = ResetPasswordRequestForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data).first()
        if pode_receber_link_de_senha(user):
            if not enviar_link_redefinicao_senha(user):
                message = (
                    "Não foi possível enviar o e-mail de redefinição agora. "
                    "Verifique a configuração de e-mail e tente novamente."
                )
                if request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']:
                    return jsonify({
                        'success': False,
                        'errors': {'email': [message]},
                        'message': message,
                    }), 503
                flash(message, 'warning')
                return render_template('auth/reset_password_request.html', form=form), 200
            if request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']:
                return jsonify({'success': True, 'redirect': url_for('login_view')})
            flash('Um e-mail foi enviado com instruções para redefinir sua senha.', 'info')
            return redirect(url_for('login_view'))
        if request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']:
            return jsonify({'success': False, 'errors': {'email': ['E-mail não encontrado.']}}), 400
        flash('E-mail não encontrado.', 'danger')
    elif request.method == 'POST' and request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']:
        errors = {field: messages for field, messages in form.errors.items()}
        return jsonify({'success': False, 'errors': errors}), 400
    return render_template('auth/reset_password_request.html', form=form)


@bp.route("/reset_password/<token>", methods=['GET', 'POST'])
def reset_password(token):
    try:
        email = s.loads(token, salt='password-reset-salt', max_age=3600)  # 1 hour
    except:
        flash('O link de redefinição expirou ou é inválido.', 'danger')
        return redirect(url_for('reset_password_request'))

    form = ResetPasswordForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=email).first()
        if user:
            user.set_password(form.password.data)  # Your User model must have set_password method
            db.session.commit()
            flash('Sua senha foi redefinida. Você já pode entrar!', 'success')
            return redirect(url_for('login_view'))
    return render_template('auth/reset_password.html', form=form)


def _first_access_welcome(invite, token_user=None, user=None):
    """Contexto humano da tela de primeiro acesso.

    Quem chega aqui veio de um link de consulta, receita, tratamento ou
    carteirinha — nunca do zero. Nomear a pessoa, o pet e a clinica que
    enviou transforma um formulario anonimo em continuacao de uma conversa
    que ja comecou. Todo campo e opcional: sem contexto, a tela apenas
    perde os detalhes, nunca quebra.
    """

    def _clean(value):
        return (value or '').strip() or None

    def _first_name(full_name):
        name = _clean(full_name)
        return name.split()[0] if name else None

    tutor = getattr(invite, 'tutor', None) or token_user or user
    animal = getattr(invite, 'animal', None)
    clinica = getattr(invite, 'clinica', None)

    return {
        'tutor_name': _first_name(getattr(tutor, 'name', None)),
        'pet_name': _clean(getattr(animal, 'name', None)),
        'clinic_name': _clean(getattr(clinica, 'nome', None)),
        'message': _clean(getattr(invite, 'message', None)),
    }


_RECEITA_NEXT_RE = re.compile(r'^/bloco_prescricao/(\d+)/imprimir/?$')
_TRATAMENTO_NEXT_RE = re.compile(r'^/tratamento/(\d+)/?$')


def _contexto_receita(next_url):
    """Clínica da receita/tratamento para onde a pessoa está indo.

    Só devolve dados públicos da clínica (nome, telefone) e o número da
    receita — nada do tutor nem do pet, porque quem chega aqui ainda não
    provou quem é. Serve para a saída que sempre funciona: pedir à clínica,
    pelo WhatsApp, que reenvie o link de acesso.
    """
    path = urlparse(next_url or '').path
    receita = _RECEITA_NEXT_RE.match(path)
    tratamento = _TRATAMENTO_NEXT_RE.match(path)
    if not receita and not tratamento:
        return None

    from models import BlocoPrescricao
    from models.consulta import TratamentoAcompanhamento

    clinica = None
    if receita:
        tipo, codigo = 'receita', int(receita.group(1))
        bloco = db.session.get(BlocoPrescricao, codigo)
        if bloco is None:
            return None
        clinica = bloco.clinica
    else:
        tipo, codigo = 'tratamento', int(tratamento.group(1))
        acompanhamento = db.session.get(TratamentoAcompanhamento, codigo)
        if acompanhamento is None:
            return None
        clinica = acompanhamento.bloco.clinica if acompanhamento.bloco else None

    clinic_name = ((getattr(clinica, 'nome', None) or '').strip()) or None
    clinic_phone = normalize_phone(getattr(clinica, 'telefone', None))
    clinic_ddd = None
    whatsapp_url = None
    if clinic_phone and clinic_phone.startswith('+55') and len(clinic_phone) >= 13:
        clinic_ddd = clinic_phone[3:5]
        do_tipo = 'da receita' if tipo == 'receita' else 'do tratamento'
        texto = (
            f'Olá! Recebi o link {do_tipo} nº {codigo} do PetOrlândia, mas não consegui abrir. '
            'Pode me reenviar o link de acesso?'
        )
        whatsapp_url = f'https://wa.me/{clinic_phone.lstrip("+")}?text={quote(texto)}'

    return {
        'tipo': tipo,
        'label': 'a receita' if tipo == 'receita' else 'o acompanhamento do tratamento',
        'codigo': codigo,
        'clinic_name': clinic_name,
        'clinic_ddd': clinic_ddd,
        'clinic_whatsapp_url': whatsapp_url,
    }


def _phone_with_default_ddd(raw_phone, ddd):
    """Celular digitado sem DDD ganha o DDD da clínica (mesma cidade)."""
    digits = ''.join(ch for ch in (raw_phone or '') if ch.isdigit())
    if ddd and len(digits) in (8, 9):
        return ddd + digits
    return raw_phone


def _phone_missing_ddd(raw_phone):
    digits = ''.join(ch for ch in (raw_phone or '') if ch.isdigit())
    return len(digits) in (8, 9)


@bp.route("/primeiro-acesso", methods=['GET', 'POST'])
@csrf.exempt
@limiter.limit("10 per minute", methods=["POST"])
def first_access():
    if current_user.is_authenticated:
        return redirect(_sanitize_login_next_url(request.args.get('next')))

    form = FirstAccessPhoneForm()
    token = (request.values.get('token') or '').strip()
    invite = _first_access_invite_from_token(token)
    token_user = None if invite else _first_access_user_from_signed_token(token)
    if request.method == 'GET' and token_user and token_user.phone:
        form.phone.data = token_user.phone
    if token and not invite and not token_user:
        flash('Este link de acesso expirou ou é inválido. Peça à clínica para reenviar, ou confirme seu celular abaixo.', 'warning')

    raw_next = request.values.get('next')
    next_url = _sanitize_login_next_url(raw_next) if raw_next else ''
    receita = _contexto_receita(next_url)

    def _render(failed=False):
        return render_template(
            'auth/first_access_phone.html',
            form=form,
            invite=invite,
            token=token,
            next_url=next_url,
            welcome=_first_access_welcome(invite, token_user),
            receita=receita,
            first_access_failed=failed,
        )

    if form.validate_on_submit():
        typed_phone = _phone_with_default_ddd(form.phone.data, receita and receita['clinic_ddd'])
        if _phone_missing_ddd(typed_phone):
            # Erro de formato, não de cadastro: dá para dizer exatamente o que falta.
            form.phone.errors.append('Faltou o DDD. Digite o celular com DDD, por exemplo (16) 99123-4567.')
            return _render()
        matches = find_users_by_phone(typed_phone, tolerant=True)
        # O link assinado da carteirinha já diz qual conta é a dessa pessoa. Sem
        # isso, quem divide o celular com outra família (comum na campanha PMO)
        # travava aqui e não tinha e-mail real para usar como alternativa.
        if token_user and normalize_phone(token_user.phone) in brazilian_mobile_variants(normalize_phone(typed_phone)):
            matches = [token_user]
        if len(matches) > 1:
            flash('Há mais de uma conta com este celular. Entre com seu e-mail ou fale com a clínica.', 'warning')
            return _render(failed=True)
        user = matches[0] if matches else None
        if not user or not _first_access_user_allowed(user, invite, token_user):
            # A mesma mensagem para "celular sem conta" e "conta que não pode
            # usar o primeiro acesso": respostas diferentes deixariam qualquer
            # um descobrir quais celulares têm conta. Ela lista todas as
            # saídas, para a pessoa nunca ficar num beco sem saída.
            flash(
                'Não foi possível liberar o primeiro acesso para este celular. Confira o número (com DDD). '
                'Se você já criou uma senha, entre pela tela de login ou use "Esqueceu sua senha?". '
                'Se ainda não, abra o link que a clínica enviou pelo WhatsApp ou peça à clínica para conferir seu cadastro.',
                'warning',
            )
            return _render(failed=True)

        session['first_access_user_id'] = user.id
        session['first_access_invite_token'] = token if invite else ''
        if token_user:
            session['first_access_token_user_id'] = token_user.id
        else:
            session.pop('first_access_token_user_id', None)
        session['first_access_next'] = _first_access_next_url(invite)
        return redirect(url_for('first_access_password'))

    return _render()


@bp.route("/primeiro-acesso/senha", methods=['GET', 'POST'])
@csrf.exempt
def first_access_password():
    user_id = session.get('first_access_user_id')
    if not user_id:
        flash('Informe seu celular para começar o primeiro acesso.', 'info')
        return redirect(url_for('first_access'))

    user = db.session.get(User, int(user_id))
    invite = _first_access_invite_from_token(session.get('first_access_invite_token'))
    token_user_id = session.get('first_access_token_user_id')
    token_user = db.session.get(User, int(token_user_id)) if token_user_id else None
    if not _first_access_user_allowed(user, invite, token_user):
        session.pop('first_access_user_id', None)
        session.pop('first_access_invite_token', None)
        session.pop('first_access_token_user_id', None)
        session.pop('first_access_next', None)
        flash('Não encontramos um primeiro acesso ativo para este celular.', 'danger')
        return redirect(url_for('first_access'))

    form = FirstAccessPasswordForm()
    if request.method == 'GET':
        email = normalize_email(getattr(user, 'email', None))
        if email and not _is_provisional_first_access_user(user):
            form.email.data = email

    if form.validate_on_submit():
        normalized_email = normalize_email(form.email.data)
        if normalized_email:
            existing = User.query.filter(
                func.lower(User.email) == normalized_email,
                User.id != user.id,
            ).first()
            if existing:
                form.email.errors.append('Este e-mail já pertence a outra conta.')
                return render_template('auth/first_access_password.html', form=form, user=user, invite=invite, welcome=_first_access_welcome(invite, token_user, user))
            user.email = normalized_email

        user.set_password(form.password.data)
        if invite and not invite.used_at:
            invite.used_at = datetime.now(BR_TZ)
        db.session.commit()

        next_url = _sanitize_login_next_url(session.pop('first_access_next', None))
        session.pop('first_access_user_id', None)
        session.pop('first_access_invite_token', None)
        session.pop('first_access_token_user_id', None)
        login_user(user, remember=True)
        session.permanent = True
        flash('Senha cadastrada com sucesso. Você já está conectado.', 'success')
        return redirect(next_url)

    return render_template('auth/first_access_password.html', form=form, user=user, invite=invite, welcome=_first_access_welcome(invite, token_user, user))


@bp.route("/register", methods=['GET', 'POST'])
@limiter.limit("5 per minute", methods=["POST"])
def register():
    form = RegistrationForm()
    is_json_request = request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']
    audience = _auth_audience()
    requested_plan = (request.args.get('plan') or '').strip().lower()
    if requested_plan in {'mensal', 'anual'}:
        # Mantém a intenção escolhida na página de preços até o checkout, mesmo
        # quando o visitante passa por cadastro, Google OAuth e onboarding.
        session['preferred_membership_plan'] = requested_plan
    requested_next = request.values.get('next')
    next_url = (
        _sanitize_login_next_url(requested_next)
        if requested_next
        else url_for('student_hub') if audience == 'student'
        else url_for('onboarding')
    )

    # Programa de indicação: guarda o código vindo de ?ref= para creditar após o cadastro.
    ref_code = (request.args.get('ref') or '').strip()
    if ref_code:
        session['referral_code'] = ref_code[:16]

    if form.validate_on_submit():
        normalized_email = normalize_email(form.email.data)
        normalized_phone = normalize_phone(form.phone.data)

        # Verifica se o e-mail já está em uso
        existing_user = User.query.filter(func.lower(User.email) == normalized_email).first()
        if existing_user:
            if is_json_request:
                return jsonify({'success': False, 'errors': {'email': ['Email já está em uso.']}, 'message': 'Email já está em uso.'}), 400
            flash('Email já está em uso.', 'danger')
            return render_template('auth/register.html', form=form, endereco=None, next_url=next_url, audience=audience)

        if normalized_phone and find_users_by_phone(normalized_phone):
            if is_json_request:
                return jsonify({'success': False, 'errors': {'phone': ['Celular já está em uso.']}, 'message': 'Celular já está em uso.'}), 400
            flash('Celular já está em uso.', 'danger')
            return render_template('auth/register.html', form=form, endereco=None, next_url=next_url, audience=audience)

        # Address is progressive: only validate it when the user starts filling
        # the section. A tutor can create an account before choosing delivery.
        address_started = any(
            (request.form.get(key) or '').strip()
            for key in ('cep', 'rua', 'numero', 'complemento', 'bairro', 'cidade', 'estado')
        )
        required_address_labels = {
            'rua': 'Rua',
            'cidade': 'Cidade',
            'estado': 'Estado',
        } if address_started else {}

        required_missing = [
            label for key, label in required_address_labels.items()
            if not (request.form.get(key) or '').strip()
        ]

        if required_missing:
            message = 'Preencha os campos obrigatórios do endereço: ' + ', '.join(required_missing) + '.'
            if is_json_request:
                return jsonify({'success': False, 'errors': {'endereco': [message]}, 'message': message}), 400
            flash(message, 'warning')
            return render_template('auth/register.html', form=form, endereco=None, next_url=next_url, audience=audience)

        # Cria o endereço
        endereco = Endereco(
            cep=request.form.get('cep'),
            rua=request.form.get('rua'),
            numero=request.form.get('numero'),
            complemento=request.form.get('complemento'),
            bairro=request.form.get('bairro'),
            cidade=request.form.get('cidade'),
            estado=request.form.get('estado')
        )
        if not address_started:
            endereco = None
        if endereco is not None and not _update_coordinates_from_request(endereco):
            # Sem geocodificação síncrona aqui: as chamadas externas (Nominatim)
            # podem levar dezenas de segundos e estourar o timeout do Heroku,
            # derrubando o cadastro. As coordenadas ficam nulas e podem ser
            # calculadas depois, quando forem necessárias.
            endereco.latitude = None
            endereco.longitude = None

        # Upload da foto de perfil para o S3 — nunca pode impedir a criação da conta
        photo_url = None
        if form.profile_photo.data and getattr(form.profile_photo.data, 'filename', ''):
            try:
                file = form.profile_photo.data
                filename = secure_filename(file.filename)
                photo_url = upload_to_s3(file, filename, folder="users")
            except Exception:
                current_app.logger.exception('Falha ao enviar foto de perfil no cadastro; conta criada sem foto')
                photo_url = None


        # Cria o usuário com a URL da imagem no S3
        user = User(
            name=form.name.data,
            email=normalized_email,
            phone=normalized_phone,
            profile_photo=photo_url,
            endereco=endereco,
            # Mantém a porta de entrada educacional disponível depois do
            # primeiro acesso. Ao se tornar profissional, o onboarding de
            # clínica substitui este marcador pelo papel correspondente.
            worker='estudante' if audience == 'student' else None,
        )
        user.set_password(form.password.data)

        # Salva no banco com tratamento de erros
        try:
            if endereco is not None:
                db.session.add(endereco)
            db.session.add(user)
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            error_message = str(e).lower()
            if 'phone' in error_message or 'telefone' in error_message or 'celular' in error_message:
                if is_json_request:
                    return jsonify({'success': False, 'errors': {'phone': ['Celular já está em uso.']}, 'message': 'Celular já está em uso.'}), 400
                flash('Celular já está em uso.', 'danger')
            elif 'unique' in error_message or 'duplicate' in error_message or 'email' in error_message:
                if is_json_request:
                    return jsonify({'success': False, 'errors': {'email': ['Email já está em uso.']}, 'message': 'Email já está em uso.'}), 400
                flash('Email já está em uso.', 'danger')
            else:
                if is_json_request:
                    return jsonify({'success': False, 'errors': {'form': ['Erro ao criar conta. Tente novamente.']}, 'message': 'Erro ao criar conta.'}), 500
                flash('Erro ao criar conta. Tente novamente.', 'danger')
            return render_template('auth/register.html', form=form, endereco=None, next_url=next_url, audience=audience)

        # Programa de indicação: credita quem indicou (não bloqueia o cadastro em caso de erro).
        try:
            referral_code_value = session.pop('referral_code', None)
            if referral_code_value:
                from models import ReferralCode, ReferralSignup
                referral = ReferralCode.query.filter_by(code=referral_code_value).first()
                if referral and referral.user_id != user.id:
                    db.session.add(ReferralSignup(code_id=referral.id, referred_user_id=user.id))
                    db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception('Falha ao registrar indicação no cadastro')

        # Faz login automático do usuário recém-criado
        login_user(user)
        track_event(
            'signup_completed',
            role=getattr(user, 'role', None),
            channel=audience,
        )
        queue_ga_event('sign_up', method='email')

        # Cai no onboarding, não no sistema vazio: é ali que a pessoa dá o
        # primeiro passo em vez de olhar uma tela sem nada dela.
        if is_json_request:
            return jsonify({'success': True, 'redirect': next_url})
        flash('Conta criada com sucesso!', 'success')
        return redirect(next_url)

    if request.method == 'POST' and is_json_request:
        errors = dict(form.errors) if form.errors else {}
        if 'csrf_token' in errors:
            message = 'Sua sessão expirou. Recarregue a página e tente novamente.'
        elif errors:
            message = 'Confira os campos destacados e tente novamente.'
        else:
            errors = {'form': ['Não foi possível validar o formulário. Recarregue a página e tente novamente.']}
            message = 'Não foi possível criar a conta. Recarregue a página e tente novamente.'
        return jsonify({'success': False, 'errors': errors, 'message': message}), 400

    return render_template(
        'auth/register.html',
        form=form,
        endereco=None,
        next_url=next_url,
        audience=audience,
    )


@bp.route("/login", methods=['GET', 'POST'])
@limiter.limit("10 per minute", methods=["POST"], key_func=_login_rate_limit_key)
@limiter.limit("20 per hour", methods=["POST"], key_func=_login_identifier_rate_limit_key)
def login_view():
    form = LoginForm()
    audience = _auth_audience()
    next_url = (
        request.values.get('next')
        or (url_for('student_hub') if audience == 'student' else url_for('index'))
    )
    next_url = _sanitize_login_next_url(next_url)
    oauth_login_flow = urlparse(next_url).path == '/oauth/authorize'
    if request.method == 'POST' and not form.login.data and request.form.get('email'):
        form.login.data = request.form.get('email')
    is_json_request = request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']

    if form.validate_on_submit():
        user, login_error = find_user_by_login_identifier(form.login.data, form.password.data)
        if login_error:
            if is_json_request:
                return jsonify({'success': False, 'errors': {'login': [login_error]}, 'message': login_error}), 400
            flash(login_error, 'warning')
            return render_template(
                'auth/login.html',
                form=form,
                next_url=next_url,
                oauth_login_flow=oauth_login_flow,
                audience=audience,
            )

        if user and user.check_password(form.password.data):
            if audience == 'student' and not user.worker:
                # Contas antigas também ganham a entrada educacional quando a
                # pessoa escolhe explicitamente "entrar como estudante".
                user.worker = 'estudante'
                db.session.commit()
            login_user(user, remember=form.remember.data)
            track_event(
                'login_succeeded',
                role=getattr(user, 'role', None),
                channel=audience,
            )
            queue_ga_event('login', method='email')
            if form.remember.data:
                session.permanent = True
            if audience != 'student' and urlparse(next_url).path in ('', '/', url_for('index')):
                # Clínica que só recebe laudos de imagem entra direto nos laudos.
                try:
                    from services.portal_resultados import usuario_so_recebe_laudos

                    if usuario_so_recebe_laudos(user):
                        next_url = url_for('portal_resultados')
                except Exception:  # noqa: BLE001 - o login nunca falha por este atalho
                    db.session.rollback()
            if is_json_request:
                return jsonify({'success': True, 'redirect': next_url})
            flash('Login realizado com sucesso!', 'success')
            return redirect(next_url)
        else:
            if is_json_request:
                return jsonify({'success': False, 'errors': {'login': ['E-mail, celular ou senha inválidos.']}, 'message': 'E-mail, celular ou senha inválidos.'}), 400
            flash('E-mail, celular ou senha inválidos.', 'danger')
    elif request.method == 'POST' and is_json_request:
        # Captura erros de validação do formulário (incluindo CSRF)
        errors = {}
        if form.errors:
            errors = {field: messages for field, messages in form.errors.items()}
        # Se não houver erros específicos, pode ser um erro de CSRF
        if not errors:
            errors = {'form': ['Erro na validação do formulário. Por favor, recarregue a página e tente novamente.']}
        return jsonify({'success': False, 'errors': errors, 'message': 'Não foi possível processar o login.'}), 400

    return render_template(
        'auth/login.html',
        form=form,
        next_url=next_url,
        oauth_login_flow=oauth_login_flow,
        audience=audience,
    )


@bp.route('/auth/google')
def google_login():
    """Inicia o login com Google."""
    from services import google_login as google

    if not google.is_enabled():
        flash('Login com Google não está disponível no momento.', 'warning')
        return redirect(url_for('login_view'))

    if current_user.is_authenticated:
        return redirect(url_for('index'))

    state = google.new_state()
    session[google.STATE_SESSION_KEY] = state
    session[google.NEXT_SESSION_KEY] = _sanitize_login_next_url(
        request.args.get('next') or url_for('index')
    )

    track_event('login_google_started')
    return redirect(
        google.build_authorization_url(
            redirect_uri=url_for('google_callback', _external=True),
            state=state,
        )
    )


def _google_drive_callback():
    """Conclui a conexão do Google Drive iniciada em /resultados/google-drive."""
    from services import google_drive

    session.pop(google_drive.STATE_SESSION_KEY, None)
    clinica_id = session.pop(google_drive.CLINICA_SESSION_KEY, None)
    destino = url_for('google_drive_conexao')
    if not current_user.is_authenticated:
        flash('Entre na sua conta para conectar o Google Drive.', 'warning')
        return redirect(url_for('login_view', next=destino))
    if request.args.get('error'):
        flash('Conexão com o Google Drive cancelada.', 'info')
        return redirect(destino)
    code = request.args.get('code')
    if not code:
        flash('O Google não devolveu a autorização do Drive.', 'danger')
        return redirect(destino)
    clinica = None
    if clinica_id:
        from models import Clinica

        clinica = db.session.get(Clinica, clinica_id)
        # Confere de novo: a pessoa precisa seguir na equipe da clínica.
        if not clinica or not google_drive.disponivel_para_clinica(current_user, clinica):
            flash('Você não pode conectar o Google Drive desta clínica.', 'danger')
            return redirect(destino)
    try:
        conexao = google_drive.concluir_conexao(
            current_user, code, redirect_uri=url_for('google_callback', _external=True), clinica=clinica,
        )
    except google_drive.GoogleDriveError as exc:
        flash(str(exc), 'danger')
        return redirect(destino)
    track_event('google_drive_conectado' if clinica is None else 'google_drive_clinica_conectado')
    erro = google_drive.testar_conexao(conexao)
    if erro:
        flash(f'Google Drive conectado, mas o teste falhou: {erro}', 'warning')
    elif clinica is not None:
        google_drive.agendar_clinica(clinica.id)
        flash(
            f'Google Drive da {clinica.nome} conectado. A pasta "{google_drive.PASTA_RAIZ_CLINICA_NOME}" '
            'recebe uma cópia de cada laudo liberado para a clínica, inclusive os que já estão no portal.',
            'success',
        )
    else:
        flash(
            f'Google Drive conectado. A pasta "{google_drive.PASTA_RAIZ_NOME}" já está no seu Drive '
            'e os próximos laudos montados vão para ela.',
            'success',
        )
    return redirect(destino)


@bp.route('/auth/google/callback')
def google_callback():
    """Recebe o retorno do Google, valida e entra na conta."""
    from services import google_login as google

    # Sem credenciais configuradas o fluxo não existe. Antes isso devolvia um
    # 404 cru — quem clicasse no link achava que o site estava quebrado.
    if not google.is_enabled():
        flash(
            'Login com Google ainda não está ativo. Entre com e-mail e senha, '
            'ou crie sua conta em menos de um minuto.',
            'info',
        )
        return redirect(url_for('login_view'))

    # Mesmo endereço de retorno serve para conectar o Google Drive do laudante:
    # o state próprio desse fluxo separa os dois sem mexer no login.
    from services import google_drive

    drive_state = session.get(google_drive.STATE_SESSION_KEY)
    if drive_state and request.args.get('state') == drive_state:
        return _google_drive_callback()

    next_url = session.pop(google.NEXT_SESSION_KEY, None) or url_for('index')
    expected_state = session.pop(google.STATE_SESSION_KEY, None)
    received_state = request.args.get('state')

    # O state amarra o callback à sessão que começou o fluxo. Sem essa
    # conferência, um terceiro poderia induzir login numa conta que não é a
    # do usuário (CSRF de login).
    if not expected_state or expected_state != received_state:
        flash('A sessão de login expirou. Tente novamente.', 'warning')
        return redirect(url_for('login_view'))

    if request.args.get('error'):
        flash('Login com Google cancelado.', 'info')
        return redirect(url_for('login_view'))

    code = request.args.get('code')
    if not code:
        flash('O Google não devolveu o código de autenticação.', 'danger')
        return redirect(url_for('login_view'))

    try:
        raw_token = google.exchange_code(
            code, redirect_uri=url_for('google_callback', _external=True)
        )
        claims = google.verify_id_token(raw_token)
    except google.GoogleLoginError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('login_view'))

    email = normalize_email(claims.get('email'))
    sanitized_next = _sanitize_login_next_url(next_url)
    is_student_flow = urlparse(sanitized_next).path.startswith(url_for('student_hub'))
    user = User.query.filter(func.lower(User.email) == email).first()
    created = False

    if user is None:
        user = User(
            name=(claims.get('name') or '').strip() or email.split('@')[0],
            email=email,
            profile_photo=claims.get('picture') or None,
            worker='estudante' if is_student_flow else None,
        )
        # Conta sem senha utilizável: quem entrou pelo Google continua entrando
        # pelo Google, ou define uma senha depois em "esqueci minha senha".
        user.set_password(uuid.uuid4().hex)
        try:
            db.session.add(user)
            db.session.commit()
            created = True
        except Exception:  # noqa: BLE001
            db.session.rollback()
            current_app.logger.exception('Falha ao criar conta via Google')
            flash('Não conseguimos criar sua conta agora. Tente novamente.', 'danger')
            return redirect(url_for('login_view'))
    elif is_student_flow and not user.worker:
        user.worker = 'estudante'
        db.session.commit()

    login_user(user, remember=True)
    session.permanent = True

    if created:
        # O código de indicação vive na sessão, portanto também atravessa o
        # OAuth. Sem este bloco, cadastros por Google eram atribuídos como
        # orgânicos mesmo quando vieram de um link de indicação.
        try:
            referral_code_value = session.pop('referral_code', None)
            if referral_code_value:
                from models import ReferralCode, ReferralSignup
                referral = ReferralCode.query.filter_by(code=referral_code_value).first()
                if referral and referral.user_id != user.id:
                    exists = ReferralSignup.query.filter_by(
                        code_id=referral.id,
                        referred_user_id=user.id,
                    ).first()
                    if not exists:
                        db.session.add(ReferralSignup(
                            code_id=referral.id,
                            referred_user_id=user.id,
                        ))
                        db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception('Falha ao registrar indicação no cadastro Google')

        channel = 'student_google' if is_student_flow else 'google'
        track_event('signup_completed', role=getattr(user, 'role', None), channel=channel)
        queue_ga_event('sign_up', method='google')
        flash('Conta criada com o Google. Bem-vindo!', 'success')
        if urlparse(sanitized_next).path == url_for('index'):
            sanitized_next = url_for('onboarding')
        return redirect(sanitized_next)

    channel = 'student_google' if is_student_flow else 'google'
    track_event('login_succeeded', role=getattr(user, 'role', None), channel=channel)
    queue_ga_event('login', method='google')
    flash('Login realizado com sucesso!', 'success')
    return redirect(sanitized_next)


@bp.route("/logout", methods=['GET'])
@login_required
def logout():
    logout_user()
    flash('Você saiu com sucesso!', 'success')
    return redirect(url_for('index'))


@bp.route("/ver-como/<int:user_id>", methods=['GET', 'POST'])
@login_required
def ver_como_iniciar(user_id):
    """O administrador confirma e passa a ver o site como a conta escolhida, só lendo (services.ver_como)."""
    from services import ver_como

    alvo = ver_como.ensure_conta_para_ver_como(current_user, user_id)
    motivo = ver_como.motivo_para_nao_ver(current_user, alvo)
    voltar = url_for('user.index_view') if 'user.index_view' in current_app.view_functions else url_for('index')
    if request.method == 'POST' and not motivo:
        ver_como.iniciar(current_user, alvo, voltar)
        db.session.commit()
        return redirect(url_for('index'))
    return render_template('auth/ver_como_confirmar.html', alvo=alvo, motivo=motivo, voltar=voltar,
                           minutos=int(ver_como.DURACAO.total_seconds() // 60))


@bp.route("/ver-como/sair", methods=['GET'])
@login_required
def ver_como_sair():
    """Volta à conta do administrador. Sem o modo ativo, só leva à página inicial."""
    from services import ver_como

    dados = ver_como.encerrar()
    if dados is None:
        return redirect(url_for('index'))
    db.session.commit()
    flash('Você voltou à sua conta.', 'info')
    return redirect(dados.get('voltar') or url_for('index'))


@bp.route("/profile", methods=['GET', 'POST'])
@login_required
def profile():
    form = EditProfileForm(obj=current_user)
    delete_form = DeleteAccountForm()
    is_json_request = request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']

    if form.validate_on_submit():
        normalized_email = normalize_email(form.email.data)
        normalized_phone = normalize_phone(form.phone.data)

        required_address_labels = {
            'cep': 'CEP',
            'rua': 'Rua',
            'cidade': 'Cidade',
            'estado': 'Estado',
        }

        missing_required = [
            label for key, label in required_address_labels.items()
            if not (request.form.get(key) or '').strip()
        ]

        if missing_required:
            message = 'Preencha os campos obrigatórios do endereço: ' + ', '.join(missing_required) + '.'
            if is_json_request:
                return jsonify({'success': False, 'errors': {'endereco': [message]}}), 400
            flash(message, 'warning')
            return redirect(url_for('profile'))

        email_conflict = User.query.filter(
            func.lower(User.email) == normalized_email,
            User.id != current_user.id,
        ).first()
        if email_conflict:
            if is_json_request:
                return jsonify({'success': False, 'errors': {'email': ['Email já está em uso.']}}), 400
            flash('Email já está em uso.', 'danger')
            return redirect(url_for('profile'))

        if normalized_phone and find_users_by_phone(normalized_phone, exclude_user_id=current_user.id):
            if is_json_request:
                return jsonify({'success': False, 'errors': {'phone': ['Celular já está em uso.']}}), 400
            flash('Celular já está em uso.', 'danger')
            return redirect(url_for('profile'))

        current_user.name = form.name.data
        current_user.email = normalized_email
        current_user.phone = normalized_phone
        current_user.is_private = form.is_private.data
        current_user.photo_rotation = form.photo_rotation.data
        current_user.photo_zoom = form.photo_zoom.data
        current_user.photo_offset_x = form.photo_offset_x.data
        current_user.photo_offset_y = form.photo_offset_y.data

        # Atualiza ou cria endereço somente depois de validar os campos obrigatórios.
        endereco = current_user.endereco or Endereco()
        current_user.endereco = endereco
        endereco.cep = request.form.get("cep")
        endereco.rua = request.form.get("rua")
        endereco.numero = request.form.get("numero")
        endereco.complemento = request.form.get("complemento")
        endereco.bairro = request.form.get("bairro")
        endereco.cidade = request.form.get("cidade")
        endereco.estado = request.form.get("estado")

        if not _update_coordinates_from_request(endereco):
            _geocode_endereco(endereco)
        db.session.add(endereco)

        # Upload de imagem para S3 (se houver nova)
        if (
            form.profile_photo.data and
            hasattr(form.profile_photo.data, 'filename') and
            form.profile_photo.data.filename != ''
        ):
            file = form.profile_photo.data
            filename = f"{uuid.uuid4().hex}_{secure_filename(file.filename)}"
            current_user.profile_photo = upload_to_s3(file, filename, folder="profile_photos")

        db.session.commit()
        flash('Perfil atualizado com sucesso!', 'success')
        return redirect(url_for('profile'))

    # Transações recentes
    transactions = Transaction.query.filter(
        (Transaction.from_user_id == current_user.id) | (Transaction.to_user_id == current_user.id)
    ).order_by(Transaction.date.desc()).limit(10).all()

    return render_template(
        'auth/profile.html',
        user=current_user,
        form=form,
        delete_form=delete_form,
        transactions=transactions
    )


@bp.route("/change_password", methods=['GET', 'POST'])
@login_required
def change_password():
    form = ChangePasswordForm()
    if form.validate_on_submit():
        if not current_user.check_password(form.current_password.data):
            if request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']:
                return jsonify({'success': False, 'errors': {'current_password': ['Senha atual incorreta.']}}), 400
            flash('Senha atual incorreta.', 'danger')
        else:
            current_user.set_password(form.new_password.data)
            db.session.commit()
            if request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']:
                return jsonify({'success': True, 'redirect': url_for('profile')})
            flash('Senha atualizada com sucesso!', 'success')
            return redirect(url_for('profile'))
    elif request.method == 'POST' and request.accept_mimetypes['application/json'] > request.accept_mimetypes['text/html']:
        errors = {field: messages for field, messages in form.errors.items()}
        return jsonify({'success': False, 'errors': errors}), 400
    return render_template('auth/change_password.html', form=form)


@bp.route("/delete_account", methods=['POST'])
@login_required
def delete_account():
    form = DeleteAccountForm()
    if form.validate_on_submit():
        # Capture the actual user object before logging out because
        # `current_user` becomes `AnonymousUserMixin` after logout.
        user = current_user._get_current_object()

        # Remove mensagens associadas ao usuário antes de excluí-lo
        for msg in list(user.sent_messages) + list(user.received_messages):
            db.session.delete(msg)

        # Remove pagamentos vinculados ao usuário antes de excluí-lo
        for payment in list(user.payments):
            # Desassocia assinaturas que usam este pagamento
            for sub in list(payment.subscriptions):
                sub.payment = None
            db.session.delete(payment)

        logout_user()
        db.session.delete(user)
        db.session.commit()
        flash('Sua conta foi excluída.', 'success')
        return redirect(url_for('index'))
    flash('Operação inválida.', 'danger')
    return redirect(url_for('profile'))

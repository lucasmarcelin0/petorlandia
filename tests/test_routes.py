import os
os.environ["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pytest
import base64
import app as app_module
from app import app as flask_app, mp_sdk, db
from io import BytesIO
from models import (
    User,
    Payment,
    PaymentStatus,
    DeliveryRequest,
    PaymentMethod,
    Order,
    Product,
    OrderItem,
    Animal,
    DeliveryResearchContact,
    Racao,
    TipoRacao,
    Message,
    Endereco,
    SavedAddress,
    AnimalDocumento,
    PmoVaccinationAnimal,
    PmoVaccinationVisit,
    Vacina,
    Veterinario,
    VeterinarianMembership,
    Clinica,
    Orcamento,
)
from flask import abort, g, render_template_string, url_for
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import quote, parse_qs, urlparse


def _test_inroute_abort_404_view():
    abort(404)


if "test_abort404_for_expired_membership" not in flask_app.view_functions:
    flask_app.add_url_rule(
        "/__test_abort_404_expired_vet__",
        "test_abort404_for_expired_membership",
        _test_inroute_abort_404_view,
    )

@pytest.fixture
def app():
    flask_app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
        SESSION_COOKIE_SECURE=False,
    )
    with flask_app.app_context():
        db.create_all()
    yield flask_app


def login(client, user_id):
    with client.session_transaction() as sess:
        sess.clear()
        sess['_user_id'] = str(user_id)
        sess['_fresh'] = True
    from flask import has_app_context
    if has_app_context():
        g.pop('_login_user', None)

def test_login_page(app):
    client = app.test_client()
    response = client.get('/login')
    assert response.status_code == 200

def test_login_invalid_credentials(monkeypatch, app):
    client = app.test_client()

    class FakeQuery:
        def filter_by(self, **kw):
            return self
        def filter(self, *args, **kw):
            return self
        def first(self):
            return None

    with app.app_context():
        monkeypatch.setattr(User, 'query', FakeQuery())

    response = client.post('/login', data={'login': 'foo@bar.com', 'password': 'x'}, follow_redirects=True)
    assert 'E-mail, celular ou senha inválidos.'.encode() in response.data

def test_add_animal_requires_login(app):
    client = app.test_client()
    response = client.get('/add-animal')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']

def test_loja_catalog_is_public(app):
    client = app.test_client()
    response = client.get('/loja')
    assert response.status_code == 200
    assert b'PetOrl' in response.data


def test_services_catalog_is_public(app):
    client = app.test_client()
    response = client.get('/servicos')
    assert response.status_code == 200
    assert b'serv' in response.data.lower()


def test_mp_token_in_config(app):
    assert 'MERCADOPAGO_ACCESS_TOKEN' in app.config


def test_mp_webhook_secret_in_config(app):
    assert 'MERCADOPAGO_WEBHOOK_SECRET' in app.config


def test_mp_statement_descriptor_in_config(app):
    assert 'MERCADOPAGO_STATEMENT_DESCRIPTOR' in app.config


def test_mp_binary_mode_in_config(app):
    assert 'MERCADOPAGO_BINARY_MODE' in app.config
from models import Animal


def test_index_page(app):
    client = app.test_client()
    response = client.get('/')
    assert response.status_code == 200


def test_public_privacy_page(app):
    client = app.test_client()
    response = client.get('/privacy')
    assert response.status_code == 200
    assert b'Politica de privacidade' in response.data


def test_public_support_page(app):
    app.config['SUPPORT_EMAIL'] = 'support@example.com'
    client = app.test_client()
    response = client.get('/support')
    assert response.status_code == 200
    assert b'support@example.com' in response.data


def test_public_terms_page(app):
    client = app.test_client()
    response = client.get('/terms')
    assert response.status_code == 200
    assert b'Termos de uso' in response.data


def test_openai_apps_challenge_uses_configured_token(app):
    app.config['OPENAI_APPS_CHALLENGE_TOKEN'] = 'challenge-token'
    client = app.test_client()
    response = client.get('/.well-known/openai-apps-challenge')
    assert response.status_code == 200
    assert response.text == 'challenge-token'
    assert response.mimetype == 'text/plain'


def test_openai_apps_challenge_404_when_unconfigured(app):
    app.config['OPENAI_APPS_CHALLENGE_TOKEN'] = ''
    client = app.test_client()
    response = client.get('/.well-known/openai-apps-challenge')
    assert response.status_code == 404


def test_oauth_authorization_server_metadata_includes_dynamic_registration(app):
    client = app.test_client()
    response = client.get('/.well-known/oauth-authorization-server')

    assert response.status_code == 200
    payload = response.get_json()
    assert payload is not None
    assert payload['registration_endpoint'].endswith('/oauth/register')
    assert 'client_secret_basic' in payload['token_endpoint_auth_methods_supported']


def test_protected_resource_metadata_advertises_clinical_scopes(app):
    """MCP clients (ChatGPT/Claude) read scopes_supported from the protected
    resource metadata to decide which scopes to request. Without the clinical
    scopes here, only openid/profile/email are ever granted."""
    client = app.test_client()
    response = client.get('/.well-known/oauth-protected-resource')

    assert response.status_code == 200
    payload = response.get_json()
    assert payload is not None
    assert payload['resource'].endswith('/mcp')
    scopes = payload.get('scopes_supported')
    assert isinstance(scopes, list)
    for required in ('openid', 'pets:read', 'exams:write', 'appointments:read'):
        assert required in scopes


def test_path_based_protected_resource_metadata_is_available_for_mcp(app):
    client = app.test_client()
    response = client.get('/.well-known/oauth-protected-resource/mcp')

    assert response.status_code == 200
    assert response.get_json()['resource'].endswith('/mcp')




def test_dynamic_registration_supports_client_secret_basic(app):
    client = app.test_client()

    registration = client.post(
        '/oauth/register',
        json={
            'client_name': 'Basic client',
            'redirect_uris': ['https://client.example/callback'],
            'token_endpoint_auth_method': 'client_secret_basic',
            'grant_types': ['authorization_code', 'refresh_token'],
            'response_types': ['code'],
            'scope': 'openid profile email',
        },
    )

    assert registration.status_code == 201
    payload = registration.get_json()
    assert payload['token_endpoint_auth_method'] == 'client_secret_basic'

    with app.app_context():
        user = User(name='Basic User', email='basic-user@test', role='adotante')
        user.set_password('test')
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    login(client, user_id)

    authorize_response = client.post(
        '/oauth/authorize',
        data={
            'response_type': 'code',
            'client_id': payload['client_id'],
            'redirect_uri': 'https://client.example/callback',
            'scope': 'openid profile email',
            'state': 'state-basic',
            'code_challenge': 'iMnq5o6zALKXGivsnlom_0F5_WYda32GHkxlV7mq7hQ',
            'code_challenge_method': 'S256',
            'consent_action': 'approve',
            'consent_scopes': ['openid', 'profile', 'email'],
        },
        follow_redirects=False,
    )

    code = parse_qs(urlparse(authorize_response.headers['Location']).query)['code'][0]
    credentials = base64.b64encode(f"{payload['client_id']}:{payload['client_secret']}".encode('utf-8')).decode('utf-8')

    token_response = client.post(
        '/oauth/token',
        data={
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': 'https://client.example/callback',
            'code_verifier': 'verifier',
        },
        headers={'Authorization': f'Basic {credentials}'},
    )

    assert token_response.status_code == 200
    assert token_response.get_json()['token_type'] == 'Bearer'


def test_dynamic_registration_without_scope_defaults_to_allowed_app_scopes(app):
    client = app.test_client()

    registration = client.post(
        '/oauth/register',
        json={
            'client_name': 'ChatGPT',
            'redirect_uris': ['https://chatgpt.com/connector/oauth/test'],
            'token_endpoint_auth_method': 'none',
            'grant_types': ['authorization_code', 'refresh_token'],
            'response_types': ['code'],
        },
    )

    assert registration.status_code == 201
    payload = registration.get_json()
    scope_set = set(payload['scope'].split())
    assert {'openid', 'profile', 'email'}.issubset(scope_set)
    assert {'pets:read', 'appointments:read', 'consultations:write', 'tutor_guidance:generate'}.issubset(scope_set)


def test_chatgpt_dynamic_registration_with_oidc_scope_expands_to_clinical_scopes(app):
    client = app.test_client()

    registration = client.post(
        '/oauth/register',
        json={
            'client_name': 'ChatGPT PetOrlandia MCP',
            'redirect_uris': ['https://chatgpt.com/aip/petorlandia/oauth/callback'],
            'token_endpoint_auth_method': 'none',
            'grant_types': ['authorization_code', 'refresh_token'],
            'response_types': ['code'],
            'scope': 'openid profile email',
        },
    )

    assert registration.status_code == 201
    payload = registration.get_json()
    scope_set = set(payload['scope'].split())
    assert {'openid', 'profile', 'email'}.issubset(scope_set)
    assert {'pets:read', 'exams:read', 'exams:write', 'clinical_summary:read'}.issubset(scope_set)


def test_index_hides_professional_area_when_membership_inactive(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(id=1, name='Vet', email='vet@test', worker='veterinario')
        user.set_password('test')
        vet_profile = Veterinario(id=1, user=user, crmv='CRMV123')
        db.session.add_all([user, vet_profile])
        db.session.commit()
        # O after_insert de Veterinario cria a membership automaticamente;
        # ajustamos as datas do registro auto-criado.
        membership = vet_profile.membership
        membership.started_at = datetime.utcnow() - timedelta(days=60)
        membership.trial_ends_at = datetime.utcnow() - timedelta(days=30)
        membership.paid_until = None
        db.session.commit()

        import flask_login.utils as login_utils

        user_id = user.id
        monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(user_id))
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = (
                    lambda: {'unread_messages': 0}
                )

        response = client.get('/')
        html = response.get_data(as_text=True)

        assert 'Área profissional' not in html


def test_index_shows_professional_area_for_active_vet_without_worker_flag(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(id=1, name='Vet', email='vet@test', worker=None)
        user.set_password('test')
        vet_profile = Veterinario(id=1, user=user, crmv='CRMV123')
        db.session.add_all([user, vet_profile])
        db.session.commit()
        # O after_insert de Veterinario cria a membership automaticamente;
        # ajustamos as datas do registro auto-criado.
        membership = vet_profile.membership
        membership.started_at = datetime.utcnow() - timedelta(days=5)
        membership.trial_ends_at = datetime.utcnow() + timedelta(days=25)
        membership.paid_until = None
        db.session.commit()

        import flask_login.utils as login_utils

        user_id = user.id
        monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(user_id))
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = (
                    lambda: {'unread_messages': 0}
                )

        response = client.get('/')
        html = response.get_data(as_text=True)

        assert 'Área profissional' in html


def test_veterinarian_request_new_trial_requires_admin_for_activation(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin@test', role='admin')
        admin.set_password('secret')
        vet_user = User(
            id=2,
            name='Vet',
            email='vet@test',
            role='veterinario',
            worker='veterinario',
        )
        vet_user.set_password('test')
        vet_profile = Veterinario(id=1, user=vet_user, crmv='CRMV123')
        expired_started_at = datetime(2024, 1, 1, 12, 0, 0)
        expired_trial_ends = datetime(2024, 1, 15, 12, 0, 0)
        db.session.add_all([admin, vet_user, vet_profile])
        db.session.commit()
        # O after_insert de Veterinario cria a membership automaticamente;
        # ajustamos as datas do registro auto-criado.
        membership = vet_profile.membership
        membership.started_at = expired_started_at
        membership.trial_ends_at = expired_trial_ends
        membership.paid_until = None
        db.session.commit()
        membership_id = membership.id
        admin_id = admin.id
        vet_user_id = vet_user.id

        import flask_login.utils as login_utils

        monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(vet_user_id))

    response = client.post(
        f'/veterinario/assinatura/{membership_id}/nova_avaliacao',
        data={'submit': '1'},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers['Location'].endswith('/conversa_admin')

    with app.app_context():
        unchanged_membership = VeterinarianMembership.query.get(membership_id)
        # Colunas timezone=True voltam tz-aware do banco; compara sem tz.
        assert unchanged_membership.started_at.replace(tzinfo=None) == expired_started_at
        assert unchanged_membership.trial_ends_at.replace(tzinfo=None) == expired_trial_ends

        admin = User.query.get(admin_id)
        messages = Message.query.filter_by(
            sender_id=vet_user_id,
            receiver_id=admin_id,
        ).all()
        assert messages
        assert any('reativa' in msg.content for msg in messages)

        import flask_login.utils as login_utils

        monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(admin_id))

    response = client.post(
        f'/veterinario/assinatura/{membership_id}/nova_avaliacao',
        data={'submit': '1'},
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers['Location'].endswith(f'/conversa_admin/{vet_user_id}')

    with app.app_context():
        refreshed_membership = VeterinarianMembership.query.get(membership_id)
        assert refreshed_membership.started_at.replace(tzinfo=None) > expired_started_at
        assert refreshed_membership.trial_ends_at.replace(tzinfo=None) > expired_trial_ends


def test_veterinarian_membership_route_allows_admin(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin@test', role='admin')
        admin.set_password('secret')

        db.session.add(admin)
        db.session.commit()

        import flask_login.utils as login_utils

        admin_id = admin.id

        monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(admin_id))

    response = client.get('/veterinario/assinatura')

    assert response.status_code == 200


def test_expired_veterinarian_membership_redirects_on_404(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        vet_user = User(
            id=1,
            name='Vet Expirado',
            email='vet.expirado@test',
            role='veterinario',
            worker='veterinario',
        )
        vet_user.set_password('test')
        vet_profile = Veterinario(user=vet_user, crmv='CRMV999')
        db.session.add_all([vet_user, vet_profile])
        db.session.commit()
        # O after_insert de Veterinario cria a membership automaticamente;
        # ajustamos as datas do registro auto-criado.
        membership = vet_profile.membership
        membership.started_at = datetime(2024, 1, 1, 12, 0, 0)
        membership.trial_ends_at = datetime(2024, 1, 2, 12, 0, 0)
        membership.paid_until = None
        db.session.commit()

        import flask_login.utils as login_utils

        vet_user_id = vet_user.id
        monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(vet_user_id))

    response = client.get('/rota-que-nao-existe', follow_redirects=False)

    assert response.status_code == 302
    assert response.headers['Location'].endswith('/veterinario/assinatura')



def test_expired_veterinarian_membership_keeps_inroute_404(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        vet_user = User(
            id=1,
            name='Vet Expirado',
            email='vet.expirado@test',
            role='veterinario',
            worker='veterinario',
        )
        vet_user.set_password('test')
        vet_profile = Veterinario(user=vet_user, crmv='CRMV998')
        db.session.add_all([vet_user, vet_profile])
        db.session.commit()
        # O after_insert de Veterinario cria a membership automaticamente;
        # ajustamos as datas do registro auto-criado.
        membership = vet_profile.membership
        membership.started_at = datetime(2024, 1, 1, 12, 0, 0)
        membership.trial_ends_at = datetime(2024, 1, 2, 12, 0, 0)
        membership.paid_until = None
        db.session.commit()

        import flask_login.utils as login_utils

        vet_user_id = vet_user.id
        monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(vet_user_id))

    response = client.get('/__test_abort_404_expired_vet__', follow_redirects=False)

    assert response.status_code == 404


def test_404_keeps_not_found_for_non_veterinarian(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(id=1, name='Tutor', email='tutor@test', role='tutor')
        user.set_password('test')
        db.session.add(user)
        db.session.commit()

        import flask_login.utils as login_utils

        user_id = user.id
        monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(user_id))
    response = client.get('/rota-que-nao-existe', follow_redirects=False)

    assert response.status_code == 404


def test_register_page(app):
    client = app.test_client()
    response = client.get('/register')
    assert response.status_code == 200


def test_reset_password_request_page(app):
    client = app.test_client()
    response = client.get('/reset_password_request')
    assert response.status_code == 200


def test_first_access_for_prescription_uses_tutor_social_preview(app):
    client = app.test_client()

    response = client.get(
        '/primeiro-acesso?next=/bloco_prescricao/123/imprimir'
    )

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Sua receita veterinária está disponível | PetOrlândia' in html
    assert 'og-receita-tutor.png' in html
    assert 'content="1731"' in html
    assert 'content="909"' in html
    assert 'Sua clínica veterinária inteira em um lugar só' not in html


def test_first_access_without_prescription_keeps_default_social_preview(app):
    client = app.test_client()

    response = client.get('/primeiro-acesso')

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Primeiro acesso | PetOrlândia' in html
    assert 'og-petorlandia.png' in html
    assert 'og-receita-tutor.png' not in html


def test_first_access_by_phone_sets_password_and_logs_user_in(app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(
            name='Tutor Primeiro Acesso',
            email='tutor-demo@cadastro.petorlandia.local',
            phone='+5516999990000',
        )
        user.set_password('temporaria')
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    response = client.post(
        '/primeiro-acesso',
        data={'phone': '(16) 99999-0000'},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert '/primeiro-acesso/senha' in response.headers['Location']

    response = client.post(
        '/primeiro-acesso/senha',
        data={
            'email': '',
            'password': 'nova-senha',
            'confirm_password': 'nova-senha',
        },
        follow_redirects=False,
    )
    assert response.status_code == 302

    with client.session_transaction() as sess:
        assert sess.get('_user_id') == str(user_id)

    with app.app_context():
        updated = db.session.get(User, user_id)
        assert updated.check_password('nova-senha')


def test_first_access_signed_link_allows_existing_user(app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(
            name='Tutor Comum',
            email='tutor-comum@example.com',
            phone='+5516999991111',
        )
        user.set_password('senha-antiga')
        db.session.add(user)
        db.session.commit()
        user_id = user.id
        token = app_module._first_access_token_for_user(user)

    response = client.post(
        f'/primeiro-acesso?token={token}',
        data={'phone': '(16) 99999-1111'},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert '/primeiro-acesso/senha' in response.headers['Location']

    response = client.post(
        '/primeiro-acesso/senha',
        data={
            'email': 'tutor-comum@example.com',
            'password': 'senha-nova',
            'confirm_password': 'senha-nova',
        },
        follow_redirects=False,
    )
    assert response.status_code == 302

    with client.session_transaction() as sess:
        assert sess.get('_user_id') == str(user_id)

    with app.app_context():
        updated = db.session.get(User, user_id)
        assert updated.check_password('senha-nova')


def test_first_access_signed_link_works_when_phone_has_two_accounts(app):
    """Carteirinha PMO: o link assinado sabe qual conta é a da tutora.

    Duas famílias na campanha podem dividir o mesmo celular (e a mesma tutora
    ganha conta nova quando a planilha muda a grafia do nome). Antes o primeiro
    acesso parava em "Há mais de uma conta com este celular", e o e-mail
    sugerido como alternativa era provisório, que a pessoa não conhece.
    """
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        outra = User(
            name='Outra Familia',
            email='pmo-5516999992222@petorlandia.local',
            phone='+5516999992222',
        )
        outra.set_password('PMOA2222')
        tutora = User(
            name='Ana Marcia da Costa Pinheiro',
            email='pmo-5516999992222-9@petorlandia.local',
            phone='+5516999992222',
        )
        tutora.set_password('PMOY2222')
        db.session.add_all([outra, tutora])
        db.session.commit()
        tutora_id = tutora.id
        token = app_module._first_access_token_for_user(tutora)

    response = client.post(
        f'/primeiro-acesso?token={token}',
        data={'phone': '(16) 99999-2222'},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert '/primeiro-acesso/senha' in response.headers['Location']

    response = client.post(
        '/primeiro-acesso/senha',
        data={
            'email': '',
            'password': 'senha-da-ana',
            'confirm_password': 'senha-da-ana',
        },
        follow_redirects=False,
    )
    assert response.status_code == 302

    with client.session_transaction() as sess:
        assert sess.get('_user_id') == str(tutora_id)


def test_first_access_without_token_still_refuses_ambiguous_phone(app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        for index in (1, 2):
            user = User(
                name=f'Familia {index}',
                email=f'pmo-5516999993333-{index}@petorlandia.local',
                phone='+5516999993333',
            )
            user.set_password('PMOA3333')
            db.session.add(user)
        db.session.commit()

    response = client.post(
        '/primeiro-acesso',
        data={'phone': '(16) 99999-3333'},
        follow_redirects=True,
    )
    assert 'Há mais de uma conta com este celular'.encode() in response.data


def test_login_by_phone_uses_password_to_pick_between_accounts(app):
    """Sem isto, quem divide o celular não entra: o e-mail é provisório."""
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        vizinho = User(
            name='Vizinho Homonimo',
            email='pmo-5516999994444@petorlandia.local',
            phone='+5516999994444',
        )
        vizinho.set_password('senha-do-vizinho')
        tutora = User(
            name='Ana Marcia da Costa Pinheiro',
            email='pmo-5516999994444-7@petorlandia.local',
            phone='+5516999994444',
        )
        tutora.set_password('senha-da-tutora')
        db.session.add_all([vizinho, tutora])
        db.session.commit()
        tutora_id = tutora.id

    response = client.post(
        '/login',
        data={'login': '(16) 99999-4444', 'password': 'senha-da-tutora'},
        follow_redirects=False,
    )
    assert response.status_code == 302

    with client.session_transaction() as sess:
        assert sess.get('_user_id') == str(tutora_id)


def test_login_by_phone_still_warns_when_password_matches_no_account(app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        for index in (1, 2):
            user = User(
                name=f'Familia {index}',
                email=f'pmo-5516999995555-{index}@petorlandia.local',
                phone='+5516999995555',
            )
            user.set_password(f'senha-{index}')
            db.session.add(user)
        db.session.commit()

    response = client.post(
        '/login',
        data={'login': '(16) 99999-5555', 'password': 'senha-errada'},
        follow_redirects=True,
    )
    assert 'Há mais de uma conta com este celular'.encode() in response.data


def test_logout_requires_login(app):
    client = app.test_client()
    response = client.get('/logout')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']


def test_painel_requires_admin_role(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(id=1, name='User', email='user@test')
        user.set_password('secret')
        db.session.add(user)
        db.session.commit()

        import flask_login.utils as login_utils

        monkeypatch.setattr(login_utils, '_get_user', lambda: user)

        # HTML: 403 direto; em JSON o app converte 403->404 para não vazar
        # a existência do recurso (defense in depth do error handler).
        response = client.get('/painel', headers={'Accept': 'text/html'})
        assert response.status_code == 403


def test_painel_allows_admin(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin@test', role='admin')
        admin.set_password('secret')
        db.session.add(admin)
        db.session.commit()

        import flask_login.utils as login_utils

        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)

        # /painel redireciona para o dashboard do Flask-Admin
        response = client.get('/painel', follow_redirects=True)
        assert response.status_code == 200


def test_profile_requires_login(app):
    client = app.test_client()
    response = client.get('/profile')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']


def test_animals_page(monkeypatch, app):
    client = app.test_client()

    class FakePagination:
        def __init__(self):
            self.items = []
            self.pages = 0

    class FakeQuery:
        def filter(self, *args, **kwargs):
            return self
        def filter_by(self, **kwargs):
            return self
        def options(self, *args, **kwargs):
            return self
        def order_by(self, *args, **kwargs):
            return self
        def paginate(self, page=None, per_page=None, error_out=True):
            return FakePagination()

    with app.app_context():
        monkeypatch.setattr(Animal, 'query', FakeQuery())

    response = client.get('/animals')
    assert response.status_code == 200


def test_imported_whatsapp_macro_can_access_url_helper(app):
    with app.app_context():
        rendered = render_template_string(
            "{% from 'components/whatsapp.html' import phone_with_whatsapp %}"
            "{{ phone_with_whatsapp('(31) 99999-0000') }}"
        )

    assert 'https://wa.me/5531999990000' in rendered


def test_admin_toggle_all_animals(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin@test', role='admin')
        admin.set_password('x')
        tutor = User(id=2, name='Tutor', email='tutor@test')
        tutor.set_password('x')
        adopted = Animal(id=1, name='Adopted', modo='adotado', user_id=tutor.id)
        available = Animal(id=2, name='Available', modo='doação', user_id=tutor.id)
        db.session.add_all([admin, tutor, adopted, available])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        # Admins veem todos os animais por padrão (sem filtro de modo).
        resp1 = client.get('/animals')
        assert resp1.status_code == 200
        assert b'Adopted' in resp1.data
        assert b'Available' in resp1.data

        resp2 = client.get('/animals?show_all=1')
        assert resp2.status_code == 200
        assert b'Adopted' in resp2.data


def test_animals_page_filters_by_tutor_name(app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        maria = User(name='Maria Tutora', email='maria-tutora@test')
        maria.set_password('x')
        joao = User(name='Joao Tutor', email='joao-tutor@test')
        joao.set_password('x')
        db.session.add_all([maria, joao])
        db.session.flush()
        rex = Animal(name='Rex', modo='doa\u00e7\u00e3o', user_id=maria.id)
        nina = Animal(name='Nina', modo='doa\u00e7\u00e3o', user_id=joao.id)
        db.session.add_all([rex, nina])
        db.session.commit()

        response = client.get('/animals?tutor_name=Maria')

        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert 'Rex' in body
        assert 'Nina' not in body


def test_admin_animals_page_searches_tutor_by_unmasked_cpf(app, monkeypatch):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(name='Admin', email='admin-cpf-search@test', role='admin')
        admin.set_password('x')
        matching_tutor = User(
            name='Maria CPF', email='maria-cpf-search@test', cpf='123.456.789-00'
        )
        matching_tutor.set_password('x')
        other_tutor = User(
            name='Joao CPF', email='joao-cpf-search@test', cpf='987.654.321-00'
        )
        other_tutor.set_password('x')
        db.session.add_all([admin, matching_tutor, other_tutor])
        db.session.flush()
        db.session.add_all([
            Animal(name='Rex CPF', modo='doação', user_id=matching_tutor.id),
            Animal(name='Nina CPF', modo='doação', user_id=other_tutor.id),
        ])
        db.session.commit()

        import flask_login.utils as login_utils
        import blueprints.pacientes as pacientes_module
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        # O patch precisa ser no namespace de blueprints.pacientes: a view fez
        # `from app import _is_admin`, entao ja tem a referencia propria e nao
        # enxerga um patch aplicado em app._is_admin.
        monkeypatch.setattr(pacientes_module, '_is_admin', lambda: True)

        response = client.get('/animals?tutor_search=12345678900')

        assert response.status_code == 200
        # O template aplica title-case nos nomes ("Rex CPF" sai como "Rex Cpf").
        body = response.get_data(as_text=True).lower()
        assert 'rex cpf' in body
        assert 'nina cpf' not in body


def test_animals_page_shows_pmo_request_and_vaccination_dates(app, monkeypatch):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        tutor = User(name='Ana PMO', email='ana-pmo@test')
        tutor.set_password('x')
        db.session.add(tutor)
        db.session.flush()

        animal = Animal(name='Lilica', modo='adotado', user_id=tutor.id)
        db.session.add(animal)
        db.session.flush()

        visit = PmoVaccinationVisit(
            spreadsheet_id='sheet-pmo',
            sheet_gid='123',
            sheet_title='29/05/2026',
            source_row=189,
            tutor_name='Ana PMO',
            address='Rua 1',
            dogs=1,
            cats=0,
            requested_date=date(2026, 5, 25),
            vaccine_date=date(2026, 5, 29),
            password='PMOA0000',
        )
        db.session.add(visit)
        db.session.flush()

        db.session.add(
            Vacina(
                animal_id=animal.id,
                nome='Vacina Antirrabica',
                tipo='Campanha PMO',
                aplicada=True,
                aplicada_em=date(2026, 5, 29),
            )
        )
        db.session.flush()
        vaccine = Vacina.query.filter_by(animal_id=animal.id).first()

        db.session.add(
            PmoVaccinationAnimal(
                visit_id=visit.id,
                animal_id=animal.id,
                vaccine_id=vaccine.id,
                name='Lilica',
                species='cao',
                position=1,
                status='vacinado',
            )
        )
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: tutor)

        response = client.get('/animals?modo=adotado&tutor_name=Ana')

        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert 'Lilica' in body
        assert 'Vacina solicitada em 25/05/2026' in body
        assert 'Vacinado em 29/05/2026' in body


def test_vacina_pmo_dashboard_prefers_today_sheet(app, monkeypatch):
    client = app.test_client()

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            current = cls(2026, 6, 17, 9, 30)
            return current.replace(tzinfo=tz) if tz else current

    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(name='PMO Admin', email='pmo-admin@test', role='admin')
        admin.set_password('x')
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    login(client, admin_id)
    monkeypatch.setattr(app_module, 'datetime', FixedDateTime)

    response = client.get('/vacina-pmo')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'data-today="2026-06-17"' in body
    assert 'Abrir planilha de origem' in body
    assert 'href="https://docs.google.com/spreadsheets/d/' in body
    assert 'const todaySheet = sortedSheets.find((sheet) => sheet.date === today);' in body
    assert "const toSelect = todaySheet?.gid ||" in body


def test_vacina_pmo_dashboard_exposes_print_menu(app):
    """O botão de imprimir fica no cabeçalho da lista e segue a aba selecionada."""
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(name='PMO Admin', email='pmo-days@test', role='admin')
        admin.set_password('x')
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    login(client, admin_id)

    response = client.get('/vacina-pmo')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'id="pmo-print-menu"' in body
    assert '/vacina-pmo/imprimir/__DATE__/manha' in body
    assert '/vacina-pmo/imprimir/__DATE__/tarde' in body
    # O botão fica entre o filtro de Status e o "Próximo".
    assert body.index('id="pmo-status-filter"') < body.index('id="pmo-print-menu"')
    assert body.index('id="pmo-print-menu"') < body.index('id="pmo-open-next-route"')
    # A parede de cards saiu.
    assert 'pmo-print-card' not in body


def test_vacina_pmo_dashboard_offers_camera_and_gallery_photo_sources(app):
    """O botao de foto abre a escolha entre tirar na hora ou usar a galeria."""
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(name='PMO Admin', email='pmo-photo-ui@test', role='admin')
        admin.set_password('x')
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    login(client, admin_id)

    response = client.get('/vacina-pmo')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    # Folha de escolha da origem da foto.
    assert 'id="pmo-photo-sheet"' in body
    assert 'data-action="photo-source-camera"' in body
    assert 'data-action="photo-source-gallery"' in body
    # Um input dedicado por origem: camera nativa e galeria/arquivos.
    assert 'data-photo-source="camera"' in body
    assert 'data-photo-source="gallery"' in body
    # Camera embutida para aparelhos sem app de camera (desktop).
    assert 'id="pmo-camera-modal"' in body
    assert 'id="pmo-camera-shutter"' in body
    # O modal de visualizacao permite trocar por foto nova ou da galeria.
    assert 'id="pmo-photo-retake"' in body
    assert 'id="pmo-photo-pick"' in body


def _pmo_add_visit(title, row, tutor, phone, animais, gid='g', note=None, dogs=0, cats=0):
    visit = PmoVaccinationVisit(
        spreadsheet_id='s', sheet_gid=gid, sheet_title=title, shift='Manha',
        source_row=row, tutor_name=tutor, address='Rua 14 centro, 394, Centro',
        phone1=phone, dogs=dogs, cats=cats, password='PMO%04d' % row, note=note,
    )
    db.session.add(visit)
    db.session.flush()
    for position, (nome, especie, status) in enumerate(animais, 1):
        db.session.add(PmoVaccinationAnimal(
            visit_id=visit.id, position=position, name=nome,
            species=especie, status=status,
        ))
    return visit


def test_vacina_pmo_imprimir_mostra_pendentes_e_historico_do_encaixe(app):
    """O encaixe volta so com o animal que faltou; a folha recupera o resto."""
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(name='PMO Admin', email='pmo-print-status@test', role='admin')
        admin.set_password('x')
        db.session.add(admin)

        _pmo_add_visit(
            '11/06/2026', 1, 'Maria de Jesus', '5516988078555',
            [('Fred', 'gato', 'vacinado'), ('Lili', 'gato', 'vacinado'),
             ('Oliver', 'gato', 'remarcar')],
            gid='junho',
        )
        _pmo_add_visit(
            '11/08/2026', 1, 'Maria de Jesus -> Remarcar a partir de 22/07/2026',
            '5516988078555', [('Oliver', 'gato', 'pendente')], cats=1,
            note='17:17 - Fred: vacinado. | 15:40 - Um gatinho morreu',
        )
        db.session.commit()
        admin_id = admin.id

    login(client, admin_id)

    response = client.get('/vacina-pmo/imprimir/11-08-2026/manha')

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    # Só falta um animal, mesmo que a visita antiga tivesse três.
    assert 'A vacinar: <strong>1</strong>' in body
    # Os já vacinados voltam a aparecer, com a data de origem.
    assert 'Fred' in body and 'Lili' in body
    assert 'em 11/06/2026' in body
    # O log automático de status sai; a observação escrita fica.
    assert 'Fred: vacinado' not in body
    assert 'Um gatinho morreu' in body
    # O nome do tutor perde a instrução colada pela planilha.
    assert 'Remarcar a partir de 22/07/2026</span>' in body
    # Novo cabeçalho com Brasão e PMO
    assert 'brasao_orlandia.png' in body
    assert 'PMO' in body
    assert 'Prefeitura Municipal de Orlândia' in body
    # Assinatura direta sem o checkbox à esquerda
    assert 'Assinatura / Nome do morador' in body
    assert 'class="c-ok"' not in body


def test_vacina_pmo_imprimir_marca_linha_duplicada(app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(name='PMO Admin', email='pmo-print-dup@test', role='admin')
        admin.set_password('x')
        db.session.add(admin)
        for row in (1, 2):
            _pmo_add_visit(
                '11/08/2026', row, 'Maria de Jesus', '5516988078555',
                [('Oliver', 'gato', 'pendente')], cats=1,
            )
        db.session.commit()
        admin_id = admin.id

    login(client, admin_id)

    response = client.get('/vacina-pmo/imprimir/11-08-2026/manha')

    assert response.status_code == 200
    assert 'repete o nº 1' in response.get_data(as_text=True)


def test_payment_status_updates_from_api(monkeypatch, app):
    client = app.test_client()

    class FakePayment:
        id = 1
        status = PaymentStatus.PENDING
        transaction_id = "abc123"
        order_id = 1
        user_id = 1
        method = PaymentMethod.PIX
        order = type('O', (), {
            'items': [],
            'total_value': lambda self: 0,
            'created_at': datetime.utcnow()
        })()

    class FakePaymentQuery:
        def get_or_404(self, _):
            return FakePayment()

    class FakeDRQuery:
        def filter_by(self, **kw):
            class R:
                def first(self_inner):
                    return None
            return R()

    with app.app_context():
        monkeypatch.setattr(Payment, 'query', FakePaymentQuery())
        monkeypatch.setattr(DeliveryRequest, 'query', FakeDRQuery())
        monkeypatch.setattr(db.session, 'add', lambda *a, **k: None)
        monkeypatch.setattr(db.session, 'commit', lambda *a, **k: None)
        # Substitui o context processor que consulta o banco
        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        # Finge que o usuário está logado
        import flask_login.utils as login_utils
        class FakeUser:
            is_authenticated = True
            id = 1
            name = "Tester"
            email = "u@x.com"
        monkeypatch.setattr(login_utils, '_get_user', lambda: FakeUser())
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        class FakeOrder:
            id = 1
            created_at = datetime.utcnow()
            user_id = 1
            payment = type('P', (), {'status': PaymentStatus.COMPLETED})()
            items = []
            def total_value(self):
                return 10.0

        class FakeOrderPagination:
            items = [FakeOrder()]
            pages = 1
            page = 1

        class FakeOrderQuery:
            def join(self, *a, **k):
                return self
            def options(self, *a, **k):
                return self
            def filter(self, *a, **k):
                return self
            def order_by(self, *a, **k):
                return self
            def paginate(self, page=1, per_page=20, error_out=False):
                return FakeOrderPagination()
            def get_or_404(self, _):
                return FakeOrder()

        monkeypatch.setattr(Order, 'query', FakeOrderQuery())

        class FakePaymentAPI:
            def get(self, _):
                return {"status": 200, "response": {"status": "approved"}}

        monkeypatch.setattr(app_module, 'mp_sdk', lambda: type('O', (), {'payment': lambda: FakePaymentAPI()})())

        response = client.get('/payment_status/1?status=success', follow_redirects=False)
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert 'Produtos do pedido' in html
        assert 'Previsão de entrega' in html


def test_api_minhas_compras_filters_by_user(monkeypatch, app):
    client = app.test_client()

    class FakeOrder:
        id = 1
        created_at = datetime.utcnow()
        user_id = 1
        payment = type('P', (), {'status': PaymentStatus.COMPLETED})
        items = []
        def total_value(self):
            return 10.0

    class FakeQuery:
        def options(self, *a, **k):
            return self
        def filter_by(self, **kw):
            assert kw.get('user_id') == 1
            return self
        def order_by(self, *a, **k):
            return self
        def all(self):
            return [FakeOrder()]

    with app.app_context():
        monkeypatch.setattr(Order, 'query', FakeQuery())
        import flask_login.utils as login_utils
        class FakeUser:
            is_authenticated = True
            id = 1
            email = 'x'
        monkeypatch.setattr(login_utils, '_get_user', lambda: FakeUser())
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        response = client.get('/api/minhas-compras')
        assert response.status_code == 200
        data = response.get_json()
        assert data[0]['id'] == 1


def test_pedido_detail_forbidden(monkeypatch, app):
    client = app.test_client()

    class FakeOrderObj:
        id = 2
        user_id = 2
        created_at = datetime.utcnow()
        items = []
        payment = None
        delivery_requests = []
        def total_value(self):
            return 0

    class FakeQuery:
        def options(self, *a, **k):
            return self
        def get_or_404(self, _):
            return FakeOrderObj()

    with app.app_context():
        monkeypatch.setattr(Order, 'query', FakeQuery())
        import flask_login.utils as login_utils
        class FakeUser:
            is_authenticated = True
            id = 1
            email = 'x'
            role = 'user'
            worker = None
            name = 'Fake'
        monkeypatch.setattr(login_utils, '_get_user', lambda: FakeUser())
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        # Browsers mandam Accept: text/html e recebem 403; sem o header o
        # error handler sanitiza para 404 JSON (nao vazar existencia).
        response = client.get('/pedido/2', headers={'Accept': 'text/html'})
        assert response.status_code == 403


def test_pedido_detail_buttons_for_buyer(monkeypatch, app):
    client = app.test_client()

    class FakeProduct:
        price = 10.0
        preco_publico = 10.0
        name = 'P'
        image_url = None

    class FakeItem:
        product = FakeProduct()
        quantity = 1
        unit_price = None

    class FakeReq:
        id = 5
        status = 'pendente'
        requested_at = datetime.utcnow()
        accepted_at = None
        completed_at = None
        canceled_at = None
        worker = None

    class FakeBuyer:
        id = 1
        name = 'Buyer'
        email = 'b@example.com'

    class FakeOrderObj:
        id = 1
        user_id = 1
        created_at = datetime.utcnow()
        items = [FakeItem()]
        payment = None
        delivery_requests = [FakeReq()]
        user = FakeBuyer()
        shipping_address = 'Rua'
        def total_value(self):
            return 10.0

    class FakeQuery:
        def options(self, *a, **k):
            return self
        def get_or_404(self, _):
            return FakeOrderObj()

    with app.app_context():
        monkeypatch.setattr(Order, 'query', FakeQuery())
        class FakeMsgQuery:
            def filter_by(self, **kwargs):
                return self
            def count(self):
                return 0
        monkeypatch.setattr(Message, 'query', FakeMsgQuery())
        import flask_login.utils as login_utils
        class FakeUser:
            is_authenticated = True
            id = 1
            worker = None
            name = 'Buyer'
            role = 'buyer'
        monkeypatch.setattr(login_utils, '_get_user', lambda: FakeUser())
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        response = client.get('/pedido/1')
        html = response.get_data(as_text=True)
        assert 'Cancelar pedido' in html


def test_pedido_detail_hides_cancel_button_when_canceled(monkeypatch, app):
    client = app.test_client()

    class FakeReq:
        id = 5
        status = 'cancelada'
        requested_at = datetime.utcnow()
        accepted_at = None
        completed_at = None
        canceled_at = datetime.utcnow()
        worker = None

    class FakeOrderObj:
        id = 1
        user_id = 1
        created_at = datetime.utcnow()
        items = []
        payment = None
        delivery_requests = [FakeReq()]
        user = type('FakeBuyer', (), {'id': 1, 'name': 'Buyer', 'email': 'b@example.com'})()
        shipping_address = 'Rua'
        def total_value(self):
            return 10.0

    class FakeQuery:
        def options(self, *a, **k):
            return self
        def get_or_404(self, _):
            return FakeOrderObj()

    with app.app_context():
        monkeypatch.setattr(Order, 'query', FakeQuery())
        class FakeMsgQuery:
            def filter_by(self, **kwargs):
                return self
            def count(self):
                return 0
        monkeypatch.setattr(Message, 'query', FakeMsgQuery())
        import flask_login.utils as login_utils
        class FakeUser:
            is_authenticated = True
            id = 1
            worker = None
            name = 'Buyer'
            role = 'buyer'
        monkeypatch.setattr(login_utils, '_get_user', lambda: FakeUser())
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        response = client.get('/pedido/1')
        html = response.get_data(as_text=True)
        assert 'Cancelar pedido' not in html


def test_delivery_requests_show_canceled_status(monkeypatch, app):
    client = app.test_client()

    class FakeReq:
        id = 1
        status = 'cancelada'
        order_id = 1
        order = type('Order', (), {'user': type('U', (), {'name': 'Buyer'})(), 'payment': None, 'total_value': lambda self: 10.0})()
        canceled_at = datetime.utcnow()
        requested_at = datetime.utcnow()
        accepted_at = None
        completed_at = None

    fake_req = FakeReq()

    class FakeQuery:
        def order_by(self, *a, **k):
            return self
        def options(self, *a, **k):
            return self
        def filter_by(self, **kwargs):
            self._status = kwargs.get('status')
            return self
        def all(self):
            if getattr(self, '_status', None) == 'cancelada':
                return [fake_req]
            return []

    with app.app_context():
        monkeypatch.setattr(DeliveryRequest, 'query', FakeQuery())
        import flask_login.utils as login_utils
        class FakeUser:
            is_authenticated = True
            id = 1
            worker = None
            name = 'Buyer'
            role = 'buyer'
        monkeypatch.setattr(login_utils, '_get_user', lambda: FakeUser())
        class FakeMsgQuery:
            def filter_by(self, **kwargs):
                return self
            def count(self):
                return 0
        monkeypatch.setattr(Message, 'query', FakeMsgQuery())

        response = client.get('/delivery_requests')
        html = response.get_data(as_text=True)
        assert 'Cancelado' in html


def test_cart_quantity_updates(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        product = Product(id=1, name='Prod', price=10.0)
        db.session.add_all([user, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        client.post('/carrinho/adicionar/1', data={'quantity': 1})
        item = OrderItem.query.first()
        assert item.quantity == 1

        client.post(f'/carrinho/increase/{item.id}')
        assert OrderItem.query.get(item.id).quantity == 2

        client.post(f'/carrinho/decrease/{item.id}')
        assert OrderItem.query.get(item.id).quantity == 1

        client.post(f'/carrinho/decrease/{item.id}')
        assert OrderItem.query.get(item.id) is None


def test_cart_decrease_last_item_redirects(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        product = Product(id=1, name='Prod', price=10.0)
        db.session.add_all([user, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        client.post('/carrinho/adicionar/1', data={'quantity': 1})
        item = OrderItem.query.first()

        resp = client.post(
            f'/carrinho/decrease/{item.id}',
            headers={'Accept': 'application/json'}
        )
        assert resp.status_code == 200
        data = resp.get_json()
        with flask_app.test_request_context():
            expected_url = url_for('ver_carrinho')
        assert data['redirect'] == expected_url
        assert OrderItem.query.get(item.id) is None


def test_cart_merges_duplicates(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        product = Product(id=1, name='Prod', price=10.0)
        db.session.add_all([user, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        client.post('/carrinho/adicionar/1', data={'quantity': 1})
        client.post('/carrinho/adicionar/1', data={'quantity': 1})

        assert OrderItem.query.count() == 1
        item = OrderItem.query.first()
        assert item.quantity == 2


def test_cart_add_missing_product_redirects(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        db.session.add(user)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        resp = client.post('/carrinho/adicionar/999', data={'quantity': 1})

        with flask_app.test_request_context():
            expected_url = url_for('loja')

        assert resp.status_code == 302
        assert resp.headers['Location'].endswith(expected_url)


def test_cart_add_missing_product_json(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        db.session.add(user)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        resp = client.post(
            '/carrinho/adicionar/999',
            data={'quantity': 1},
            headers={'Accept': 'application/json'}
        )

        assert resp.status_code == 404
        assert resp.get_json() == {'success': False, 'error': 'product not found'}


def test_product_detail_is_public_for_visitors(app):
    """A ficha do produto é pública: quem ainda decide não precisa de conta.

    Sem produto cadastrado a resposta é 404 — o que importa é que não há mais
    redirecionamento para o login antes de mostrar preço e descrição.
    """
    client = app.test_client()
    response = client.get('/produto/1')
    assert response.status_code == 404


def test_product_detail_page(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        product = Product(id=1, name='Prod', price=10.0)
        db.session.add_all([user, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.get('/produto/1')
        assert response.status_code == 200


def test_admin_messages_requires_login(app):
    client = app.test_client()
    response = client.get('/mensagens_admin')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']


def test_admin_messages_display(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin@test', role='admin')
        admin.set_password('x')
        user = User(id=2, name='Tester', email='user@test')
        user.set_password('x')
        animal = Animal(id=1, name='Dog', user_id=user.id)
        db.session.add_all([admin, user, animal])
        db.session.commit()

        msg1 = Message(sender_id=user.id, receiver_id=admin.id, animal_id=animal.id, content='Hi')
        msg2 = Message(sender_id=admin.id, receiver_id=user.id, content='Update')
        db.session.add_all([msg1, msg2])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.get('/mensagens_admin')
        assert response.status_code == 200
        assert b'Tester' in response.data


def test_admin_messages_show_only_user_initiated_conversations(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin@test', role='admin')
        admin.set_password('x')
        user1 = User(id=2, name='User1', email='u1@test')
        user1.set_password('x')
        user2 = User(id=3, name='User2', email='u2@test')
        user2.set_password('x')
        db.session.add_all([admin, user1, user2])
        db.session.commit()

        # user1 enviou mensagem ao admin
        m1 = Message(sender_id=user1.id, receiver_id=admin.id, content='oi')
        # admin enviou mensagem para user2 sem resposta
        m2 = Message(sender_id=admin.id, receiver_id=user2.id, content='hello')
        db.session.add_all([m1, m2])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.get('/mensagens_admin')
        assert response.status_code == 200
        data = response.get_data(as_text=True)
        assert 'User1' in data
        assert 'User2' not in data


def test_admin_messages_include_messages_to_any_admin(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin1 = User(id=1, name='Admin1', email='a1@test', role='admin')
        admin1.set_password('x')
        admin2 = User(id=2, name='Admin2', email='a2@test', role='admin')
        admin2.set_password('x')
        user = User(id=3, name='User', email='u@test')
        user.set_password('x')
        db.session.add_all([admin1, admin2, user])
        db.session.commit()

        msg = Message(sender_id=user.id, receiver_id=admin1.id, content='hello')
        db.session.add(msg)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin2)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.get('/mensagens_admin')
        assert response.status_code == 200
        data = response.get_data(as_text=True)
        assert 'User' in data


def test_conversa_admin_shows_message_for_any_admin(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin1 = User(id=1, name='Admin1', email='a1@test', role='admin')
        admin1.set_password('x')
        admin2 = User(id=2, name='Admin2', email='a2@test', role='admin')
        admin2.set_password('x')
        user = User(id=3, name='User', email='u@test')
        user.set_password('x')
        db.session.add_all([admin1, admin2, user])
        db.session.commit()

        msg = Message(sender_id=user.id, receiver_id=admin1.id, content='hello')
        db.session.add(msg)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin2)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.get('/conversa_admin/3')
        assert response.status_code == 200
        assert b'hello' in response.data


def test_conversa_allows_current_user_as_url_participant(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        owner = User(id=1, name='Owner', email='owner@test')
        owner.set_password('x')
        interested = User(id=2, name='Interested', email='user@test')
        interested.set_password('x')
        animal = Animal(id=1, name='Dog', user_id=owner.id)

        db.session.add_all([owner, interested, animal])
        db.session.commit()

        message = Message(
            sender_id=owner.id,
            receiver_id=interested.id,
            animal_id=animal.id,
            content='Hello!',
        )
        db.session.add(message)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: interested)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.get('/conversa/1/2')
        assert response.status_code == 200
        data = response.get_data(as_text=True)
        assert 'Hello!' in data


def test_chat_api_get_post(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user1 = User(id=1, name='User1', email='u1@test')
        user1.set_password('x')
        user2 = User(id=2, name='User2', email='u2@test')
        user2.set_password('x')
        animal = Animal(id=1, name='Dog', user_id=user2.id)
        db.session.add_all([user1, user2, animal])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user1)

        resp = client.get('/chat/1')
        assert resp.status_code == 200
        assert resp.get_json() == []

        resp = client.post('/chat/1', json={
            'sender_id': 1,
            'receiver_id': 2,
            'content': 'hello'
        })
        assert resp.status_code == 201

        resp = client.get('/chat/1')
        assert len(resp.get_json()) == 1


def test_change_password_requires_login(app):
    client = app.test_client()
    response = client.get('/change_password')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']


def test_delete_account_requires_login(app):
    client = app.test_client()
    response = client.post('/delete_account')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']


def test_change_password_updates_user(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x@test')
        user.set_password('old')
        db.session.add(user)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.post('/change_password', data={
            'current_password': 'old',
            'new_password': 'newpass',
            'confirm_password': 'newpass'
        }, follow_redirects=True)
        assert b'Senha atualizada com sucesso' in response.data
        assert user.check_password('newpass')


def test_delete_account_removes_user(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x@test')
        user.set_password('x')
        db.session.add(user)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.post('/delete_account', data={'submit': True}, follow_redirects=True)
        assert 'Sua conta foi excluída'.encode() in response.data
        assert User.query.get(user.id) is None


def test_delete_account_removes_payments(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(id=1, name='Tester', email='x@test')
        user.set_password('x')
        product = Product(id=1, name='Prod', price=10.0)
        order = Order(id=1, user=user)
        payment = Payment(id=1, order=order, method=PaymentMethod.PIX, user=user)
        db.session.add_all([user, product, order, payment])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.post('/delete_account', data={'submit': True}, follow_redirects=True)
        assert 'Sua conta foi excluída'.encode() in response.data
        assert User.query.get(user.id) is None
        assert Payment.query.first() is None


def test_delete_account_removes_referral_code_and_signups(monkeypatch, app):
    """Erro de produção 06/11: excluir conta com código de indicação dava
    NotNullViolation porque o ORM tentava anular referral_code.user_id."""
    from models.petsitter import ReferralCode, ReferralSignup

    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(id=1, name='Indicador', email='x@test')
        user.set_password('x')
        indicado = User(id=2, name='Indicado', email='y@test')
        indicado.set_password('y')
        db.session.add_all([user, indicado])
        db.session.commit()
        code = ReferralCode(user_id=1, code='Z0TKA3IJ')
        db.session.add(code)
        db.session.commit()
        db.session.add(ReferralSignup(code_id=code.id, referred_user_id=2))
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.post('/delete_account', data={'submit': True}, follow_redirects=True)
        assert 'Sua conta foi excluída'.encode() in response.data
        assert User.query.get(1) is None
        assert ReferralCode.query.count() == 0
        assert ReferralSignup.query.count() == 0
        # A conta de quem foi indicado continua intacta.
        assert User.query.get(2) is not None


def test_delete_account_removes_saved_addresses(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(id=1, name='Tester', email='x@test')
        user.set_password('x')
        addr1 = SavedAddress(user_id=1, address='Rua 1 – Cidade/SP – CEP 00000-000')
        addr2 = SavedAddress(user_id=1, address='Rua 2 – Cidade/SP – CEP 11111-111')
        db.session.add_all([user, addr1, addr2])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.post('/delete_account', data={'submit': True}, follow_redirects=True)
        assert 'Sua conta foi excluída'.encode() in response.data
        assert User.query.get(user.id) is None
        assert SavedAddress.query.count() == 0


def test_delete_account_removes_messages(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(id=1, name='Tester', email='x@test')
        user.set_password('x')
        other = User(id=2, name='Other', email='o@test')
        other.set_password('x')
        msg1 = Message(sender=user, receiver=other, content='hi')
        msg2 = Message(sender=other, receiver=user, content='hi2')
        db.session.add_all([user, other, msg1, msg2])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        response = client.post('/delete_account', data={'submit': True}, follow_redirects=True)
        assert 'Sua conta foi excluída'.encode() in response.data
        assert User.query.get(user.id) is None
        assert Message.query.count() == 0


def test_salvar_endereco(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x@test')
        user.set_password('x')
        db.session.add(user)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        resp = client.post('/carrinho/salvar_endereco', data={
            'cep': '12345-678',
            'rua': 'Rua Teste',
            'numero': '10',
            'bairro': 'Centro',
            'cidade': 'Cidade',
            'estado': 'SP'
        })
        assert resp.status_code == 302
        assert SavedAddress.query.count() == 1


def test_salvar_endereco_invalid(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x@test')
        user.set_password('x')
        db.session.add(user)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        # CEP é opcional no CartAddressForm: com rua/cidade/estado o endereço salva.
        resp = client.post('/carrinho/salvar_endereco', data={
            'cep': '',
            'rua': 'Rua Teste',
            'cidade': 'Cidade',
            'estado': 'SP'
        })
        assert resp.status_code == 302
        assert SavedAddress.query.count() == 1

        # Sem campo obrigatório (rua) o formulário é rejeitado.
        resp = client.post('/carrinho/salvar_endereco', data={
            'cep': '',
            'rua': '',
            'cidade': 'Cidade',
            'estado': 'SP'
        })
        assert resp.status_code == 302
        assert SavedAddress.query.count() == 1


def test_cart_shows_saved_address_below_default(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        addr = Endereco(cep='11111-000', rua='Rua Tutor', cidade='Cidade', estado='SP')
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        user.endereco = addr
        product = Product(id=1, name='Prod', price=10.0)
        saved = SavedAddress(user_id=1, address='Rua Salva – Cidade/SP – CEP 22222-222')
        db.session.add_all([addr, user, product, saved])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        client.post('/carrinho/adicionar/1', data={'quantity': 1})

        resp = client.get('/carrinho')
        html = resp.get_data(as_text=True)
        assert 'Rua Tutor' in html
        assert 'Rua Salva' in html
        assert html.index('Rua Salva') > html.index('Rua Tutor')


def test_checkout_uses_selected_address(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        addr = Endereco(cep='11111-000', rua='Rua Tutor', cidade='Cidade', estado='SP')
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        user.endereco = addr
        product = Product(id=1, name='Prod', price=10.0)
        db.session.add_all([addr, user, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        client.post('/carrinho/adicionar/1', data={'quantity': 1})

        class FakePrefService:
            def create(self, data):
                return {'status': 201, 'response': {'id': '123', 'init_point': 'http://mp'}}

        class FakeSDK:
            def preference(self):
                return FakePrefService()

        monkeypatch.setattr(app_module, 'mp_sdk', lambda: FakeSDK())
        class TestCheckoutForm(app_module.CheckoutForm):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self.address_id.choices = [(0, 'addr')]

        monkeypatch.setattr(app_module, 'CheckoutForm', TestCheckoutForm)

        resp = client.post('/checkout', data={'address_id': 0})

        order = Order.query.first()
        assert order.shipping_address == user.endereco.full
        payment = Payment.query.first()
        assert payment is not None
        assert resp.status_code == 302
        assert resp.headers['Location'] == 'http://mp'


def test_checkout_sends_external_reference(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        addr = Endereco(cep='11111-000', rua='Rua Tutor', cidade='Cidade', estado='SP')
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        user.endereco = addr
        product = Product(id=1, name='Prod', price=10.0, description='Prod desc')
        db.session.add_all([addr, user, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        client.post('/carrinho/adicionar/1', data={'quantity': 1})

        captured = {}
        class FakePrefService:
            def create(self, data):
                captured['payload'] = data
                return {'status': 201, 'response': {'id': '123', 'init_point': 'http://mp'}}

        class FakeSDK:
            def preference(self):
                return FakePrefService()

        monkeypatch.setattr(app_module, 'mp_sdk', lambda: FakeSDK())
        class TestCheckoutForm(app_module.CheckoutForm):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self.address_id.choices = [(0, 'addr')]

        monkeypatch.setattr(app_module, 'CheckoutForm', TestCheckoutForm)

        resp = client.post('/checkout', data={'address_id': 0})
        payment = Payment.query.first()
        payload = captured['payload']
        assert payload['external_reference'] == str(payment.id)
        assert payload['payer']['first_name'] == 'Tester'

        assert payload['payer']['last_name'] == 'Tester'

        assert payload['payer']['address']['street_name'] == user.endereco.full
        assert payload['items'][0]['id'] == '1'
        assert payload['items'][0]['description'] == 'Prod desc'
        assert payload['items'][0]['category_id'] == 'others'


def test_checkout_falls_back_to_email_when_name_missing(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        addr = Endereco(cep='11111-000', rua='Rua Tutor', cidade='Cidade', estado='SP')
        user = User(id=1, name='', email='buyer@example.com')
        user.set_password('x')
        user.endereco = addr
        product = Product(id=1, name='Prod', price=10.0)
        db.session.add_all([addr, user, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        client.post('/carrinho/adicionar/1', data={'quantity': 1})

        captured = {}
        class FakePrefService:
            def create(self, data):
                captured['payload'] = data
                return {'status': 201, 'response': {'id': '123', 'init_point': 'http://mp'}}

        class FakeSDK:
            def preference(self):
                return FakePrefService()

        monkeypatch.setattr(app_module, 'mp_sdk', lambda: FakeSDK())
        class TestCheckoutForm(app_module.CheckoutForm):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self.address_id.choices = [(0, 'addr')]

        monkeypatch.setattr(app_module, 'CheckoutForm', TestCheckoutForm)

        client.post('/checkout', data={'address_id': 0})
        payload = captured['payload']
        assert payload['payer']['first_name'] == 'buyer'
        assert payload['payer']['last_name'] == 'buyer'


def test_checkout_uses_full_last_name(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        addr = Endereco(cep='11111-000', rua='Rua Tutor', cidade='Cidade', estado='SP')
        user = User(id=1, name='Maria da Silva Souza', email='x')
        user.set_password('x')
        user.endereco = addr
        product = Product(id=1, name='Prod', price=10.0, description='Prod desc')
        db.session.add_all([addr, user, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        client.post('/carrinho/adicionar/1', data={'quantity': 1})

        captured = {}
        class FakePrefService:
            def create(self, data):
                captured['payload'] = data
                return {'status': 201, 'response': {'id': '123', 'init_point': 'http://mp'}}

        class FakeSDK:
            def preference(self):
                return FakePrefService()

        monkeypatch.setattr(app_module, 'mp_sdk', lambda: FakeSDK())
        class TestCheckoutForm(app_module.CheckoutForm):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self.address_id.choices = [(0, 'addr')]

        monkeypatch.setattr(app_module, 'CheckoutForm', TestCheckoutForm)

        client.post('/checkout', data={'address_id': 0})
        payload = captured['payload']
        assert payload['payer']['first_name'] == 'Maria'
        assert payload['payer']['last_name'] == 'da Silva Souza'


def test_checkout_includes_phone_and_cpf(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        addr = Endereco(cep='11111-000', rua='Rua Tutor', cidade='Cidade', estado='SP')
        user = User(
            id=1,
            name='Tester',
            email='u@test',
            phone='11 91234-5678',
            cpf='123.456.789-09',
        )
        user.set_password('x')
        user.endereco = addr
        product = Product(id=1, name='Prod', price=10.0)
        db.session.add_all([addr, user, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        client.post('/carrinho/adicionar/1', data={'quantity': 1})

        captured = {}
        class FakePrefService:
            def create(self, data):
                captured['payload'] = data
                return {'status': 201, 'response': {'id': '123', 'init_point': 'http://mp'}}

        class FakeSDK:
            def preference(self):
                return FakePrefService()

        monkeypatch.setattr(app_module, 'mp_sdk', lambda: FakeSDK())
        class TestCheckoutForm(app_module.CheckoutForm):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self.address_id.choices = [(0, 'addr')]

        monkeypatch.setattr(app_module, 'CheckoutForm', TestCheckoutForm)

        client.post('/checkout', data={'address_id': 0})
        payload = captured['payload']
        assert payload['payer']['phone']['area_code'] == '11'
        assert payload['payer']['phone']['number'] == '912345678'
        assert payload['payer']['identification']['number'] == '12345678909'

def test_checkout_confirm_renders(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        product = Product(id=1, name='Prod', price=10.0)
        db.session.add_all([user, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        client.post('/carrinho/adicionar/1', data={'quantity': 1})

        class TestCheckoutForm(app_module.CheckoutForm):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self.address_id.choices = [(0, 'addr')]

        monkeypatch.setattr(app_module, 'CheckoutForm', TestCheckoutForm)

        resp = client.post('/checkout/confirm', data={'address_id': 0})
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert 'Confirmar Compra' in html
        assert 'Prod' in html
        assert 'addr' in html
    assert 'name="address_id"' in html


def test_checkout_confirm_uses_posted_address(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        addr1 = Endereco(cep='11111-000', rua='Rua1', cidade='Cidade', estado='SP')
        addr2 = Endereco(cep='22222-000', rua='Rua2', cidade='Cidade', estado='SP')
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        user.endereco = addr1
        saved = SavedAddress(id=42, user_id=1, address=addr2.full)
        product = Product(id=1, name='Prod', price=10.0)
        db.session.add_all([addr1, addr2, user, saved, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        with client.session_transaction() as sess:
            sess['last_address_id'] = str(saved.id)

        client.post('/carrinho/adicionar/1', data={'quantity': 1})

        class TestCheckoutForm(app_module.CheckoutForm):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self.address_id.choices = [(0, addr1.full), (saved.id, saved.address)]

        monkeypatch.setattr(app_module, 'CheckoutForm', TestCheckoutForm)

        resp = client.post('/checkout/confirm', data={'address_id': 0})
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert addr1.full in html
        assert 'name="address_id" value="0"' in html


def test_cart_uses_session_string_address_id(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()
        addr = Endereco(cep='11111-000', rua='Rua Tutor', cidade='Cidade', estado='SP')
        user = User(id=1, name='Tester', email='x')
        user.set_password('x')
        user.endereco = addr
        saved = SavedAddress(id=42, user_id=1, address='Rua Salva – Cidade/SP – CEP 22222-222')
        product = Product(id=1, name='Prod', price=10.0)
        db.session.add_all([addr, user, saved, product])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        with client.session_transaction() as sess:
            sess['last_address_id'] = str(saved.id)

        client.post('/carrinho/adicionar/1', data={'quantity': 1})

        resp = client.get('/carrinho')
        html = resp.get_data(as_text=True)
        assert f'value="{saved.id}" selected' in html
        assert 'value="0" selected' not in html


def test_accept_delivery_redirects(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        worker = User(id=1, name='Worker', email='w@x.com', worker='delivery')
        worker.set_password('x')
        buyer = User(id=2, name='Buyer', email='b@x.com')
        buyer.set_password('x')
        order = Order(id=1, user_id=2)
        req = DeliveryRequest(id=1, order_id=1, requested_by_id=2)
        db.session.add_all([worker, buyer, order, req])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: worker)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        resp = client.post(
            f'/delivery_requests/{req.id}/accept',
            headers={'Accept': 'application/json'}
        )
        assert resp.status_code == 200
        db_req = DeliveryRequest.query.get(req.id)
        assert db_req.worker_id == worker.id


def test_accept_delivery_without_location(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        worker = User(id=1, name='Worker', email='w@x.com', worker='delivery')
        worker.set_password('x')
        buyer = User(id=2, name='Buyer', email='b@x.com')
        buyer.set_password('x')
        order = Order(id=1, user_id=2)
        req = DeliveryRequest(id=1, order_id=1, requested_by_id=2)
        db.session.add_all([worker, buyer, order, req])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: worker)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        resp = client.post(
            f'/delivery_requests/{req.id}/accept',
            headers={'Accept': 'application/json'}
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data['category'] == 'success'


def test_accept_delivery_json_payload(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        worker = User(id=1, name='Worker', email='w@x.com', worker='delivery')
        worker.set_password('x')
        buyer = User(id=2, name='Buyer', email='b@x.com')
        buyer.set_password('x')
        order = Order(id=1, user_id=2)
        req = DeliveryRequest(id=1, order_id=1, requested_by_id=2)
        db.session.add_all([worker, buyer, order, req])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: worker)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        resp = client.post(
            f'/delivery_requests/{req.id}/accept',
            headers={'Accept': 'application/json'}
        )

        assert resp.status_code == 200
        payload = resp.get_json()
        assert payload['message'] == 'Entrega aceita.'
        assert payload['category'] == 'success'
        with flask_app.test_request_context():
            assert payload['redirect'] == url_for('worker_delivery_detail', req_id=req.id)


def test_accept_delivery_denied_json(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(id=1, name='Tutor', email='t@x.com')
        user.set_password('x')
        db.session.add(user)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        resp = client.post(
            '/delivery_requests/99/accept',
            headers={'Accept': 'application/json'}
        )

        assert resp.status_code == 403
        payload = resp.get_json()
        assert payload['message'] == 'Apenas entregadores podem realizar esta ação.'
        assert payload['category'] == 'danger'
        assert payload['redirect'] is None


def test_accept_delivery_invalid_status_json(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        worker = User(id=1, name='Worker', email='w@x.com', worker='delivery')
        worker.set_password('x')
        buyer = User(id=2, name='Buyer', email='b@x.com')
        buyer.set_password('x')
        order = Order(id=1, user_id=2)
        req = DeliveryRequest(id=1, order_id=1, requested_by_id=2, status='em_andamento')
        db.session.add_all([worker, buyer, order, req])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: worker)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        resp = client.post(
            f'/delivery_requests/{req.id}/accept',
            headers={'Accept': 'application/json'}
        )

        assert resp.status_code == 400
        payload = resp.get_json()
        assert payload['message'] == 'Solicitação não disponível.'
        assert payload['category'] == 'warning'


def test_complete_delivery_csrf_error_returns_json(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        worker = User(id=1, name='Worker', email='w@x.com', worker='delivery')
        worker.set_password('x')
        buyer = User(id=2, name='Buyer', email='b@x.com')
        buyer.set_password('x')
        order = Order(id=1, user_id=2)
        req = DeliveryRequest(id=1, order_id=1, requested_by_id=2, worker_id=1)
        db.session.add_all([worker, buyer, order, req])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: worker)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        monkeypatch.setattr(
            DeliveryRequest.query.__class__,
            'get_or_404',
            lambda *a, **k: (_ for _ in ()).throw(app_module.CSRFError('csrf')),
        )

        resp = client.post(
            f'/delivery_requests/{req.id}/complete',
            headers={'Accept': 'application/json'}
        )

        assert resp.status_code == 400
        payload = resp.get_json()
        assert payload['message'] == 'Falha de validação. Recarregue a página e tente novamente.'
        assert payload['category'] == 'warning'
        assert payload['redirect'] is None


def test_update_tutor_duplicate_cpf(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        vet = User(id=10, name='Vet', email='vet@test', worker='veterinario')
        vet.set_password('x')
        vet_profile = Veterinario(user=vet, crmv='CRMV-CPF')
        tutor1 = User(id=1, name='Tutor1', email='t1@test', cpf='11111111111', added_by_id=10)
        tutor1.set_password('x')
        tutor2 = User(id=2, name='Tutor2', email='t2@test', cpf='22222222222', added_by_id=10)
        tutor2.set_password('x')
        db.session.add_all([vet, vet_profile, tutor1, tutor2])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: vet)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        resp = client.post(f'/update_tutor/{tutor1.id}', data={'cpf': '22222222222'}, follow_redirects=True)
        assert b'CPF j\xc3\xa1 cadastrado' in resp.data
        assert User.query.get(tutor1.id).cpf == '11111111111'


def test_update_tutor_profile_photo(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        vet = User(id=10, name='Vet', email='vet@test', worker='veterinario')
        vet.set_password('x')
        vet_profile = Veterinario(user=vet, crmv='CRMV-FOTO')
        tutor = User(id=1, name='Tutor', email='t@test', added_by_id=10)
        tutor.set_password('x')
        db.session.add_all([vet, vet_profile, tutor])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: vet)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        monkeypatch.setattr(app_module, 'upload_to_s3', lambda *a, **k: 'http://img')

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        resp = client.post(
            f'/update_tutor/{tutor.id}',
            data={
                'name': 'Tutor',
                'profile_photo': (BytesIO(b'img'), 'photo.jpg')
            },
            content_type='multipart/form-data',
            follow_redirects=True
        )
        assert resp.status_code == 200
        assert User.query.get(tutor.id).profile_photo == 'http://img'


def test_archive_and_unarchive_delivery(monkeypatch, app):
    client = app.test_client()
    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(id=1, name='Admin', email='a@a', password_hash='x', role='admin')
        db.session.add(admin)
        order = Order(id=1, user_id=1, created_at=datetime.utcnow())
        db.session.add(order)
        req = DeliveryRequest(id=1, order_id=1, requested_by_id=1)
        db.session.add(req)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        client.post('/admin/delivery_requests/1/archive')
        assert DeliveryRequest.query.get(1).archived is True

        resp = client.get('/admin/delivery_overview')
        assert b'Pedido #1' not in resp.data

        resp = client.get('/admin/delivery_archive')
        assert b'Pedido #1' in resp.data
        assert b'Voltar' in resp.data
        assert b'href="/admin/delivery_overview"' in resp.data

        client.post('/admin/delivery_requests/1/unarchive')
        assert DeliveryRequest.query.get(1).archived is False


def test_delivery_overview_shows_relatorio_racoes_link(monkeypatch, app):
    client = app.test_client()
    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(id=1, name='Admin', email='a@a', password_hash='x', role='admin')
        db.session.add(admin)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        resp = client.get('/admin/delivery_overview')
        assert b'href="/relatorio/racoes"' in resp.data


def test_delivery_overview_shows_pesquisa_racoes_link(monkeypatch, app):
    client = app.test_client()
    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(id=1, name='Admin', email='a@a', password_hash='x', role='admin')
        db.session.add(admin)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        resp = client.get('/admin/delivery_overview')
        assert b'href="/relatorio/racoes/pesquisa"' in resp.data


def test_relatorio_racoes_includes_navbar(app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(id=1, name='User', email='user@test.com')
        user.set_password('secret')
        db.session.add(user)
        db.session.commit()

    login_resp = client.post(
        '/login',
        data={'email': 'user@test.com', 'password': 'secret'},
        follow_redirects=True,
    )
    assert login_resp.status_code == 200

    response = client.get('/relatorio/racoes')
    assert response.status_code == 200

    html = response.get_data(as_text=True)
    assert '<li class="nav-item dropdown"' in html or 'js/navbar-dropdown.js' in html


def test_pesquisa_racoes_tutores_includes_whatsapp_link(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(
            id=1,
            name='Lucas',
            email='lucas@test.com',
            password_hash='x',
            role='admin',
            phone='16999998888',
        )
        animal = Animal(id=1, name='Rex', user_id=1)
        animal2 = Animal(id=2, name='Luna', user_id=1)
        tipo = TipoRacao(id=1, marca='Golden', linha='Senior', created_by=1)
        racao = Racao(id=1, animal_id=1, tipo_racao_id=1)
        racao2 = Racao(id=2, animal_id=2, tipo_racao_id=1)
        db.session.add_all([admin, animal, animal2, tipo, racao, racao2])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        response = client.get('/relatorio/racoes/pesquisa')
        assert response.status_code == 200

        html = response.get_data(as_text=True)
        assert 'Pesquisa com Tutores' in html
        assert 'Lucas' in html
        assert 'Rex' in html
        assert 'Luna' in html
        assert 'api.whatsapp.com/send?phone=5516999998888' in html
        assert 'Oi%2C+Lucas%21+Tudo+bem%3F' in html
        assert html.count('api.whatsapp.com/send?phone=5516999998888') == 1


def test_toggle_pesquisa_racoes_tutor_marks_sent(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin@test.com', password_hash='x', role='admin')
        tutor = User(id=2, name='Maria', email='maria@test.com', password_hash='x', phone='16999990000')
        animal = Animal(id=1, name='Thor', user_id=2)
        db.session.add_all([admin, tutor, animal])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        response = client.post('/relatorio/racoes/pesquisa/2/toggle', follow_redirects=True)
        assert response.status_code == 200

        status = DeliveryResearchContact.query.filter_by(tutor_id=2).first()
        assert status is not None
        assert status.sent is True
        assert status.sent_by_id == 1
        assert status.sent_at is not None


def test_update_pesquisa_racoes_tutor_status_marks_replied_and_recorded(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin2@test.com', password_hash='x', role='admin')
        tutor = User(id=2, name='Paula', email='paula@test.com', password_hash='x', phone='16999991111')
        animal = Animal(id=1, name='Nina', user_id=2)
        db.session.add_all([admin, tutor, animal])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        response = client.post('/relatorio/racoes/pesquisa/2/status/replied', follow_redirects=True)
        assert response.status_code == 200

        status = DeliveryResearchContact.query.filter_by(tutor_id=2).first()
        assert status is not None
        assert status.sent is True
        assert status.replied is True
        assert status.recorded is False

        response = client.post('/relatorio/racoes/pesquisa/2/status/recorded', follow_redirects=True)
        assert response.status_code == 200

        status = DeliveryResearchContact.query.filter_by(tutor_id=2).first()
        assert status.recorded is True


def test_update_pesquisa_racoes_tutor_status_marks_do_not_send(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin_skip@test.com', password_hash='x', role='admin')
        tutor = User(id=2, name='Clara', email='clara@test.com', password_hash='x', phone='16999995555')
        animal = Animal(id=1, name='Pingo', user_id=2)
        db.session.add_all([admin, tutor, animal])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        response = client.post('/relatorio/racoes/pesquisa/2/status/do_not_send', follow_redirects=True)
        assert response.status_code == 200

        status = DeliveryResearchContact.query.filter_by(tutor_id=2).first()
        assert status is not None
        assert status.do_not_send is True
        assert status.do_not_send_by_id == 1
        assert status.do_not_send_at is not None


def test_save_pesquisa_racoes_tutor_answers_persists_structured_fields(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin3@test.com', password_hash='x', role='admin')
        tutor = User(id=2, name='Adriana', email='adriana@test.com', password_hash='x', phone='16999992222')
        animal = Animal(id=1, name='Caramelo', user_id=2)
        db.session.add_all([admin, tutor, animal])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        response = client.post(
            '/relatorio/racoes/pesquisa/2/answers',
            data={
                'interest_answer': '1',
                'current_food': 'Robust',
                'bag_size': '15kg',
                'price_paid': '110',
                'purchase_channel': 'Pet shop',
                'duration_estimate': '2 semanas',
                'response_notes': 'Primeira resposta recebida.',
                'sync_animal_ids': ['1'],
            },
            follow_redirects=True,
        )
        assert response.status_code == 200

        status = DeliveryResearchContact.query.filter_by(tutor_id=2).first()
        assert status is not None
        assert status.sent is True
        assert status.replied is True
        assert status.recorded is True
        assert status.interest_answer == '1'
        assert status.current_food == 'Robust'
        assert status.bag_size == '15kg'
        assert status.price_paid == '110'
        assert status.purchase_channel == 'Pet shop'
        assert status.duration_estimate == '2 semanas'
        assert status.response_notes == 'Primeira resposta recebida.'
        assert status.response_collected_at is not None

        racao = Racao.query.filter_by(animal_id=1).order_by(Racao.id.desc()).first()
        assert racao is not None
        assert racao.tamanho_embalagem == '15kg'
        assert racao.preco_pago == 110.0
        assert racao.tipo_racao is not None
        assert racao.tipo_racao.marca == 'Robust'
        assert 'Pesquisa de tutores' in (racao.observacoes_racao or '')


def test_save_pesquisa_racoes_tutor_answers_uses_existing_ration_selection(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin5@test.com', password_hash='x', role='admin')
        tutor = User(id=2, name='Bianca', email='bianca@test.com', password_hash='x', phone='16999994444')
        animal = Animal(id=1, name='Mel', user_id=2)
        tipo = TipoRacao(id=1, marca='Premier', linha='Ambientes Internos', created_by=1)
        db.session.add_all([admin, tutor, animal, tipo])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        response = client.post(
            '/relatorio/racoes/pesquisa/2/answers',
            data={
                'interest_answer': '2',
                'current_food_tipo_racao_id': '1',
                'current_food': '',
                'bag_size': '10kg',
                'price_paid': '189,90',
                'purchase_channel': 'Internet',
                'duration_estimate': '30 dias',
                'response_notes': 'Preferiu escolher da lista.',
                'sync_animal_ids': ['1'],
            },
            follow_redirects=True,
        )
        assert response.status_code == 200

        status = DeliveryResearchContact.query.filter_by(tutor_id=2).first()
        assert status is not None
        assert status.current_food == 'Premier - Ambientes Internos'

        racao = Racao.query.filter_by(animal_id=1).order_by(Racao.id.desc()).first()
        assert racao is not None
        assert racao.tipo_racao_id == 1
        assert racao.tipo_racao is not None
        assert racao.tipo_racao.marca == 'Premier'
        assert racao.tipo_racao.linha == 'Ambientes Internos'
        assert racao.preco_pago == 189.9


def test_send_selected_pesquisa_racoes_tutores_marks_successful_sends(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin4@test.com', password_hash='x', role='admin')
        tutor = User(id=2, name='Lucia', email='lucia@test.com', password_hash='x', phone='16999993333')
        animal = Animal(id=1, name='Bidu', user_id=2)
        db.session.add_all([admin, tutor, animal])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)
        monkeypatch.setattr(
            app_module,
            '_run_whatsapp_batch_selenium',
            lambda items: {'results': [{'tutor_id': 2, 'status': 'sent'}]},
        )

        response = client.post(
            '/relatorio/racoes/pesquisa/send-selected',
            data={'selected_tutor_ids': ['2']},
            follow_redirects=True,
        )
        assert response.status_code == 200

        status = DeliveryResearchContact.query.filter_by(tutor_id=2).first()
        assert status is not None
        assert status.sent is True
        assert status.sent_by_id == 1


def test_send_selected_pesquisa_racoes_tutores_preserves_partial_progress(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin6@test.com', password_hash='x', role='admin')
        tutor1 = User(id=2, name='Lucia', email='lucia2@test.com', password_hash='x', phone='16999993333')
        tutor2 = User(id=3, name='Paulo', email='paulo@test.com', password_hash='x', phone='16999994444')
        animal1 = Animal(id=1, name='Bidu', user_id=2)
        animal2 = Animal(id=2, name='Nina', user_id=3)
        db.session.add_all([admin, tutor1, tutor2, animal1, animal2])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)
        monkeypatch.setattr(
            app_module,
            '_run_whatsapp_batch_selenium',
            lambda items: {
                'results': [
                    {'tutor_id': 2, 'status': 'sent'},
                    {'tutor_id': 3, 'status': 'failed', 'error': 'Numero sem WhatsApp'},
                ],
                'process_error': 'Lote interrompido depois do primeiro envio.',
            },
        )

        response = client.post(
            '/relatorio/racoes/pesquisa/send-selected',
            data={'selected_tutor_ids': ['2', '3']},
            follow_redirects=True,
        )
        assert response.status_code == 200

        status1 = DeliveryResearchContact.query.filter_by(tutor_id=2).first()
        status2 = DeliveryResearchContact.query.filter_by(tutor_id=3).first()
        assert status1 is not None
        assert status1.sent is True
        assert status2 is None


def test_send_selected_pesquisa_racoes_tutores_skips_do_not_send(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin7@test.com', password_hash='x', role='admin')
        tutor1 = User(id=2, name='Lucia', email='lucia3@test.com', password_hash='x', phone='16999993333')
        tutor2 = User(id=3, name='Paulo', email='paulo2@test.com', password_hash='x', phone='16999994444')
        animal1 = Animal(id=1, name='Bidu', user_id=2)
        animal2 = Animal(id=2, name='Nina', user_id=3)
        blocked = DeliveryResearchContact(tutor_id=3, do_not_send=True)
        db.session.add_all([admin, tutor1, tutor2, animal1, animal2, blocked])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)

        captured = {}

        def fake_runner(items):
            captured['items'] = items
            return {'results': [{'tutor_id': 2, 'status': 'sent'}]}

        monkeypatch.setattr(app_module, '_run_whatsapp_batch_selenium', fake_runner)

        response = client.post(
            '/relatorio/racoes/pesquisa/send-selected',
            data={'selected_tutor_ids': ['2', '3']},
            follow_redirects=True,
        )
        assert response.status_code == 200
        assert [item['tutor_id'] for item in captured['items']] == [2]


def test_warmup_pesquisa_racoes_whatsapp(monkeypatch, app):
    client = app.test_client()

    with app.app_context():
        db.drop_all()
        db.create_all()

        admin = User(id=1, name='Admin', email='admin8@test.com', password_hash='x', role='admin')
        db.session.add(admin)
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: admin)
        monkeypatch.setattr(app_module, '_is_admin', lambda: True)
        monkeypatch.setattr(
            app_module,
            '_run_whatsapp_batch_selenium',
            lambda items, warmup_only=False: {'browser': 'chrome', 'results': []},
        )

        response = client.post('/relatorio/racoes/pesquisa/warmup-whatsapp', follow_redirects=True)
        assert response.status_code == 200


def test_delivery_requests_hide_archived(monkeypatch, app):
    client = app.test_client()
    with app.app_context():
        db.drop_all()
        db.create_all()
        user = User(id=1, name='Buyer', email='b@b')
        user.set_password('x')
        order1 = Order(id=1, user_id=1, created_at=datetime.utcnow())
        order2 = Order(id=2, user_id=1, created_at=datetime.utcnow())
        db.session.add_all([user, order1, order2])
        dr1 = DeliveryRequest(id=1, order_id=1, requested_by_id=1, status='em_andamento')
        dr2 = DeliveryRequest(id=2, order_id=2, requested_by_id=1, status='em_andamento', archived=True)
        db.session.add_all([dr1, dr2])
        db.session.commit()

        import flask_login.utils as login_utils
        monkeypatch.setattr(login_utils, '_get_user', lambda: user)
        monkeypatch.setattr(app_module, '_is_admin', lambda: False)

        for idx, fn in enumerate(flask_app.template_context_processors[None]):
            if fn.__name__ == 'inject_unread_count':
                flask_app.template_context_processors[None][idx] = lambda: {'unread_messages': 0}

        resp = client.get('/delivery_requests')
        html = resp.get_data(as_text=True)
        assert order1.public_reference in html
        assert order2.public_reference not in html

        resp = client.get('/delivery_archive')
        html = resp.get_data(as_text=True)
        assert order2.public_reference in html
        assert order1.public_reference not in html



def test_upload_document(monkeypatch, app):
    client = app.test_client()
    with app.app_context():
        db.drop_all()
        db.create_all()
        tutor = User(id=1, name='Tutor', email='t@t')
        tutor.set_password('x')
        vet = User(id=2, name='Vet', email='v@v', worker='veterinario')
        vet.set_password('x')
        animal = Animal(id=1, name='Dog', user_id=tutor.id, added_by_id=vet.id)
        db.session.add_all([tutor, vet, animal])
        db.session.commit()
        animal_id = animal.id
        vet_id = vet.id

    import flask_login.utils as login_utils
    monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(vet_id))
    monkeypatch.setattr(app_module, 'is_veterinarian', lambda *args, **kwargs: True)
    monkeypatch.setattr(app_module, 'upload_to_s3', lambda *a, **k: 'http://doc')

    resp = client.post(
        f'/animal/{animal_id}/documentos',
        data={'documento': (BytesIO(b'data'), 'resultado.pdf')},
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert resp.status_code == 200
    with app.app_context():
        assert AnimalDocumento.query.filter_by(animal_id=animal_id).count() == 1


def test_upload_multiple_documents(monkeypatch, app):
    client = app.test_client()
    with app.app_context():
        db.drop_all()
        db.create_all()
        tutor = User(id=1, name='Tutor', email='t@t')
        tutor.set_password('x')
        vet = User(id=2, name='Vet', email='v@v', worker='veterinario')
        vet.set_password('x')
        animal = Animal(id=1, name='Dog', user_id=tutor.id, added_by_id=vet.id)
        db.session.add_all([tutor, vet, animal])
        db.session.commit()
        animal_id = animal.id
        vet_id = vet.id

    import flask_login.utils as login_utils
    monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(vet_id))
    monkeypatch.setattr(app_module, 'is_veterinarian', lambda *args, **kwargs: True)
    monkeypatch.setattr(app_module, 'upload_to_s3', lambda *a, **k: 'http://doc')

    resp = client.post(
        f'/animal/{animal_id}/documentos',
        data={
            'documento': [
                (BytesIO(b'img1'), 'imagem-1.jpg'),
                (BytesIO(b'img2'), 'imagem-2.jpg'),
            ],
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert resp.status_code == 200
    with app.app_context():
        assert AnimalDocumento.query.filter_by(animal_id=animal_id).count() == 2


def test_upload_documents_limits_to_five(monkeypatch, app):
    client = app.test_client()
    with app.app_context():
        db.drop_all()
        db.create_all()
        tutor = User(id=1, name='Tutor', email='t@t')
        tutor.set_password('x')
        vet = User(id=2, name='Vet', email='v@v', worker='veterinario')
        vet.set_password('x')
        animal = Animal(id=1, name='Dog', user_id=tutor.id, added_by_id=vet.id)
        db.session.add_all([tutor, vet, animal])
        db.session.commit()
        animal_id = animal.id
        vet_id = vet.id

    import flask_login.utils as login_utils
    monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(vet_id))
    monkeypatch.setattr(app_module, 'is_veterinarian', lambda *args, **kwargs: True)
    monkeypatch.setattr(app_module, 'upload_to_s3', lambda *a, **k: 'http://doc')

    resp = client.post(
        f'/animal/{animal_id}/documentos',
        data={
            'documento': [
                (BytesIO(f'img{i}'.encode()), f'imagem-{i}.jpg')
                for i in range(6)
            ],
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert resp.status_code == 200
    with app.app_context():
        assert AnimalDocumento.query.filter_by(animal_id=animal_id).count() == 0


def _setup_vet_animal_for_upload(app, monkeypatch):
    with app.app_context():
        db.drop_all()
        db.create_all()
        tutor = User(id=1, name='Tutor', email='t@t')
        tutor.set_password('x')
        vet = User(id=2, name='Vet', email='v@v', worker='veterinario')
        vet.set_password('x')
        animal = Animal(id=1, name='Dog', user_id=tutor.id, added_by_id=vet.id)
        db.session.add_all([tutor, vet, animal])
        db.session.commit()
        animal_id = animal.id
        vet_id = vet.id

    import flask_login.utils as login_utils
    monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(vet_id))
    monkeypatch.setattr(app_module, 'is_veterinarian', lambda *args, **kwargs: True)
    monkeypatch.setattr(app_module, 'upload_to_s3', lambda *a, **k: 'http://doc')
    return animal_id


def test_upload_document_xhr_returns_json_with_new_ids(app, monkeypatch):
    animal_id = _setup_vet_animal_for_upload(app, monkeypatch)
    client = app.test_client()
    resp = client.post(
        f'/animal/{animal_id}/documentos',
        data={'documento': [(BytesIO(b'a'), 'foto-1.jpg'), (BytesIO(b'b'), 'foto-2.jpg')]},
        content_type='multipart/form-data',
        headers={'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
    )
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload['ok'] is True
    assert payload['message'] == '2 documentos enviados com sucesso!'
    with app.app_context():
        ids = sorted(d.id for d in AnimalDocumento.query.filter_by(animal_id=animal_id))
    assert sorted(payload['doc_ids']) == ids
    # A página troca só a lista: o HTML já vem com os novos cartões.
    assert payload['count'] == 2
    for doc_id in ids:
        assert f'data-doc-id="{doc_id}"' in payload['html']
    # Sem recarregar, não sobra flash para aparecer na próxima tela.
    with client.session_transaction() as sess:
        assert not sess.get('_flashes')


def test_delete_document_xhr_returns_updated_list(app, monkeypatch):
    animal_id = _setup_vet_animal_for_upload(app, monkeypatch)
    with app.app_context():
        docs = [
            AnimalDocumento(animal_id=animal_id, veterinario_id=2, filename=f'doc{i}.pdf', file_url=f'http://doc{i}')
            for i in range(2)
        ]
        db.session.add_all(docs)
        db.session.commit()
        keep_id, drop_id = docs[0].id, docs[1].id
    client = app.test_client()
    resp = client.post(
        f'/animal/{animal_id}/documentos/{drop_id}/delete',
        headers={'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
    )
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload['ok'] is True
    assert payload['count'] == 1
    assert f'data-doc-id="{keep_id}"' in payload['html']
    assert f'data-doc-id="{drop_id}"' not in payload['html']
    with app.app_context():
        assert db.session.get(AnimalDocumento, drop_id) is None
    with client.session_transaction() as sess:
        assert not sess.get('_flashes')

    # Toque repetido no mesmo documento: 404 em JSON, com a lista atual.
    again = client.post(
        f'/animal/{animal_id}/documentos/{drop_id}/delete',
        headers={'Accept': 'application/json'},
    )
    assert again.status_code == 404
    assert again.get_json()['ok'] is False
    assert f'data-doc-id="{keep_id}"' in again.get_json()['html']


def test_delete_document_xhr_vet_of_other_clinic_gets_no_list(app, monkeypatch):
    """Veterinário de outra clínica: documento inexistente não devolve a lista."""
    with app.app_context():
        db.drop_all()
        db.create_all()
        dono = User(id=1, name='Dono', email='d@d')
        dono.set_password('x')
        tutor = User(id=2, name='Tutor', email='t@t', clinica_id=1)
        tutor.set_password('x')
        vet_fora = User(id=3, name='Vet Fora', email='f@f', worker='veterinario')
        vet_fora.set_password('x')
        clinica = Clinica(id=1, nome='Clinica A', owner_id=1)
        animal = Animal(id=1, name='Dog', user_id=2, clinica_id=1, added_by_id=1)
        doc = AnimalDocumento(id=1, animal_id=1, veterinario_id=1, filename='laudo.pdf', file_url='http://segredo')
        db.session.add_all([dono, tutor, vet_fora, clinica, animal, doc])
        db.session.commit()

    import flask_login.utils as login_utils
    monkeypatch.setattr(login_utils, '_get_user', lambda: db.session.get(User, 3))
    monkeypatch.setattr(app_module, 'is_veterinarian', lambda *args, **kwargs: True)
    client = app.test_client()
    for doc_id, status in ((999, 404), (1, 403)):
        resp = client.post(
            f'/animal/1/documentos/{doc_id}/delete',
            headers={'Accept': 'application/json'},
        )
        assert resp.status_code == status
        payload = resp.get_json()
        assert 'html' not in payload
        assert 'segredo' not in resp.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(AnimalDocumento, 1) is not None


def test_delete_document_xhr_denied_does_not_leak_list(app, monkeypatch):
    with app.app_context():
        db.drop_all()
        db.create_all()
        tutor = User(id=1, name='Tutor', email='t@t')
        tutor.set_password('x')
        vet = User(id=2, name='Vet', email='v@v', worker='veterinario')
        vet.set_password('x')
        intruso = User(id=3, name='Outro', email='o@o')
        intruso.set_password('x')
        animal = Animal(id=1, name='Dog', user_id=tutor.id, added_by_id=vet.id)
        doc = AnimalDocumento(id=1, animal_id=1, veterinario_id=2, filename='laudo.pdf', file_url='http://doc')
        db.session.add_all([tutor, vet, intruso, animal, doc])
        db.session.commit()

    import flask_login.utils as login_utils
    monkeypatch.setattr(login_utils, '_get_user', lambda: db.session.get(User, 3))
    monkeypatch.setattr(app_module, 'is_veterinarian', lambda *args, **kwargs: False)
    client = app.test_client()
    for doc_id, status in ((1, 403), (999, 404)):
        resp = client.post(
            f'/animal/1/documentos/{doc_id}/delete',
            headers={'Accept': 'application/json'},
        )
        assert resp.status_code == status
        payload = resp.get_json()
        assert payload['ok'] is False
        assert 'html' not in payload
    with app.app_context():
        assert db.session.get(AnimalDocumento, 1) is not None


def test_upload_document_xhr_rejects_more_than_five_with_json(app, monkeypatch):
    animal_id = _setup_vet_animal_for_upload(app, monkeypatch)
    client = app.test_client()
    resp = client.post(
        f'/animal/{animal_id}/documentos',
        data={'documento': [(BytesIO(b'x'), f'f{i}.jpg') for i in range(6)]},
        content_type='multipart/form-data',
        headers={'Accept': 'application/json'},
    )
    assert resp.status_code == 400
    assert resp.get_json()['ok'] is False
    with app.app_context():
        assert AnimalDocumento.query.filter_by(animal_id=animal_id).count() == 0


def test_upload_document_xhr_reports_storage_failure(app, monkeypatch):
    animal_id = _setup_vet_animal_for_upload(app, monkeypatch)
    monkeypatch.setattr(app_module, 'upload_to_s3', lambda *a, **k: None)
    client = app.test_client()
    resp = client.post(
        f'/animal/{animal_id}/documentos',
        data={'documento': (BytesIO(b'x'), 'f.jpg')},
        content_type='multipart/form-data',
        headers={'Accept': 'application/json'},
    )
    assert resp.status_code == 502
    assert resp.get_json() == {
        'ok': False, 'message': 'Falha ao enviar arquivo.', 'category': 'danger', 'doc_ids': [],
    }


def test_documentos_partial_shows_image_thumbnail_and_upload_preview(app):
    with app.app_context():
        with flask_app.test_request_context():
            template = flask_app.jinja_env.get_template('partials/documentos.html')
            tutor = SimpleNamespace(name='Fulano', phone='')
            foto = SimpleNamespace(id=7, veterinario_id=1, filename='a' * 32 + '_20261130_121500.jpg',
                                   file_url='https://bucket.s3.amazonaws.com/documentos/foto.jpg')
            pdf = SimpleNamespace(id=8, veterinario_id=1, filename='laudo.pdf', file_url='http://example.com/laudo.pdf')
            animal = SimpleNamespace(id=1, documentos=[foto, pdf])
            current_user = SimpleNamespace(role='admin', worker='veterinario', id=1)
            rendered = template.render(animal=animal, tutor=tutor, current_user=current_user)
    assert 'data-doc-id="7"' in rendered
    assert '<img src="https://bucket.s3.amazonaws.com/documentos/foto.jpg"' in rendered
    assert rendered.count('data-doc-thumb') == 1  # PDF continua com ícone
    assert 'js/documentos_upload.js' in rendered
    assert 'data-doc-list-container' in rendered
    assert 'data-doc-delete' in rendered
    with open('templates/partials/documentos.html', encoding='utf-8') as fh:
        source = fh.read()
    assert 'data-doc-upload-preview' in source
    assert 'data-doc-upload-progress' in source


def test_upload_document_redirects_to_referrer(app, monkeypatch):
    client = app.test_client()
    with app.app_context():
        db.drop_all()
        db.create_all()
        tutor = User(id=1, name='Tutor', email='t@t')
        tutor.set_password('x')
        vet = User(id=2, name='Vet', email='v@v', worker='veterinario')
        vet.set_password('x')
        animal = Animal(id=1, name='Dog', user_id=tutor.id, added_by_id=vet.id)
        db.session.add_all([tutor, vet, animal])
        db.session.commit()
        animal_id = animal.id
        vet_id = vet.id

    import flask_login.utils as login_utils
    monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(vet_id))
    monkeypatch.setattr(app_module, 'is_veterinarian', lambda *args, **kwargs: True)
    monkeypatch.setattr(app_module, 'upload_to_s3', lambda *a, **k: 'http://doc')

    resp = client.post(
        f'/animal/{animal_id}/documentos',
        data={'documento': (BytesIO(b'data'), 'resultado.pdf')},
        content_type='multipart/form-data',
        headers={'Referer': f'/consulta/{animal_id}'},
    )
    assert resp.status_code == 302
    assert resp.headers['Location'].endswith(f'/consulta/{animal_id}')


def test_consulta_page_shows_documentos_tab(app, monkeypatch):
    client = app.test_client()
    with app.app_context():
        db.drop_all()
        db.create_all()
        tutor = User(id=1, name='Tutor', email='t@t')
        tutor.set_password('x')
        vet = User(id=2, name='Vet', email='v@v', worker='veterinario')
        vet.set_password('x')
        clinica = Clinica(id=1, nome='Clinica Doc')
        vet_profile = Veterinario(user=vet, crmv='CRMV-DOC', clinica_id=1)
        # added_by vincula o animal ao vet para as regras de visibilidade.
        animal = Animal(id=1, name='Dog', user_id=tutor.id, added_by_id=2)
        db.session.add_all([tutor, vet, clinica, vet_profile, animal])
        db.session.commit()
        animal_id = animal.id
        vet_id = vet.id

    import flask_login.utils as login_utils
    monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(vet_id))

    resp = client.get(f'/consulta/{animal_id}')
    assert resp.status_code == 200
    assert 'Documentos' in resp.get_data(as_text=True)


def test_delete_document_by_veterinarian(app, monkeypatch):
    with app.app_context():
        db.drop_all()
        db.create_all()
        tutor = User(id=1, name='Tutor', email='t@t')
        tutor.set_password('x')
        vet = User(id=2, name='Vet', email='v@v', worker='veterinario')
        vet.set_password('x')
        vet_profile = Veterinario(user=vet, crmv='CRMV-DEL')
        animal = Animal(id=1, name='Dog', user_id=tutor.id, added_by_id=2)
        doc = AnimalDocumento(id=1, animal_id=animal.id, veterinario_id=vet.id, filename='res.pdf', file_url='http://doc')
        db.session.add_all([tutor, vet, vet_profile, animal, doc])
        db.session.commit()
        animal_id = animal.id
        doc_id = doc.id
        vet_id = vet.id

    import flask_login.utils as login_utils
    monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(vet_id))

    class DummyS3:
        def delete_object(self, *a, **k):
            pass

    monkeypatch.setattr(app_module, '_s3', lambda: DummyS3())

    client = app.test_client()
    resp = client.post(
        f'/animal/{animal_id}/documentos/{doc_id}/delete',
        follow_redirects=True,
    )
    assert resp.status_code == 200
    with app.app_context():
        assert AnimalDocumento.query.get(doc_id) is None


def test_documentos_whatsapp_button_rendered(app):
    with app.app_context():
        with flask_app.test_request_context():
            template = flask_app.jinja_env.get_template('partials/documentos.html')
            tutor = SimpleNamespace(name='Fulano', phone='+55 (11) 98765-4321')
            doc = SimpleNamespace(id=1, veterinario_id=1, filename='doc.pdf', file_url='http://example.com/doc.pdf')
            animal = SimpleNamespace(id=1, documentos=[doc])
            current_user = SimpleNamespace(role='admin', worker='veterinario', id=1)
            rendered = template.render(animal=animal, tutor=tutor, current_user=current_user)
            phone_digits = ''.join(filter(str.isdigit, tutor.phone))
            expected_text = quote(f'Olá {tutor.name}! Segue o documento: {doc.file_url}', safe='/')
            expected_url = f'https://api.whatsapp.com/send?phone={phone_digits}&text={expected_text}'
            assert expected_url in rendered


def test_delete_document_by_admin(app, monkeypatch):
    with app.app_context():
        db.drop_all()
        db.create_all()
        tutor = User(id=1, name='Tutor', email='t@t')
        tutor.set_password('x')
        vet = User(id=2, name='Vet', email='v@v', worker='veterinario')
        vet.set_password('x')
        admin = User(id=3, name='Admin', email='a@a', role='admin')
        admin.set_password('x')
        animal = Animal(id=1, name='Dog', user_id=tutor.id)
        doc = AnimalDocumento(id=1, animal_id=animal.id, veterinario_id=vet.id, filename='res.pdf', file_url='http://doc')
        db.session.add_all([tutor, vet, admin, animal, doc])
        db.session.commit()
        animal_id = animal.id
        doc_id = doc.id
        admin_id = admin.id

    import flask_login.utils as login_utils
    monkeypatch.setattr(login_utils, '_get_user', lambda: User.query.get(admin_id))

    class DummyS3:
        def delete_object(self, *a, **k):
            pass

    monkeypatch.setattr(app_module, '_s3', lambda: DummyS3())

    client = app.test_client()
    resp = client.post(
        f'/animal/{animal_id}/documentos/{doc_id}/delete',
    )
    # Exclui e redireciona; não seguimos o redirect porque a ficha do animal
    # tem regras próprias de visibilidade multi-tenant (fora do alvo do teste).
    assert resp.status_code == 302
    with app.app_context():
        assert AnimalDocumento.query.get(doc_id) is None


def _create_orcamento_fixture():
    db.drop_all()
    db.create_all()
    owner = User(id=1, name='Owner', email='owner@test', worker='veterinario')
    owner.set_password('secret')
    clinic = Clinica(id=1, nome='Clinica Teste', owner_id=owner.id)
    owner.clinica_id = clinic.id
    budget = Orcamento(id=1, clinica_id=clinic.id, descricao='Orçamento Teste', status='draft')
    db.session.add_all([owner, clinic, budget])
    db.session.commit()
    return SimpleNamespace(owner_id=owner.id, clinic_id=clinic.id, orcamento_id=budget.id)


def test_atualizar_status_orcamento_sucesso(app):
    with app.app_context():
        data = _create_orcamento_fixture()
        orcamento_id = data.orcamento_id
        owner_id = data.owner_id

    client = app.test_client()
    login(client, owner_id)
    resp = client.patch(
        f'/orcamento/{orcamento_id}/status',
        json={'status': 'approved'},
        headers={'Accept': 'application/json'},
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['status'] == 'approved'

    with app.app_context():
        updated = Orcamento.query.get(orcamento_id)
        assert updated.status == 'approved'


def test_atualizar_status_orcamento_invalido(app):
    with app.app_context():
        data = _create_orcamento_fixture()
        orcamento_id = data.orcamento_id
        owner_id = data.owner_id

    client = app.test_client()
    login(client, owner_id)
    resp = client.patch(
        f'/orcamento/{orcamento_id}/status',
        json={'status': 'unknown'},
        headers={'Accept': 'application/json'},
    )
    assert resp.status_code == 400


def test_atualizar_status_orcamento_sem_acesso_retorna_403(app):
    with app.app_context():
        data = _create_orcamento_fixture()
        orcamento_id = data.orcamento_id
        other_clinic_owner = User(id=2, name='Outro', email='other@test', worker='veterinario')
        other_clinic_owner.set_password('secret')
        other_clinic = Clinica(id=2, nome='Outra Clinica', owner_id=other_clinic_owner.id)
        other_clinic_owner.clinica_id = other_clinic.id
        db.session.add_all([other_clinic_owner, other_clinic])
        db.session.commit()
        other_id = other_clinic_owner.id

    client = app.test_client()
    login(client, other_id)
    resp = client.patch(
        f'/orcamento/{orcamento_id}/status',
        json={'status': 'approved'},
        headers={'Accept': 'application/json'},
    )
    # Em respostas JSON o error handler sanitiza 403 -> 404 para não vazar a
    # existência de recursos de outra clínica (defense in depth).
    assert resp.status_code == 404

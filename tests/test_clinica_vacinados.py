"""Área "Vacinados" da clínica: lista, cadastro de tutor/animais/vacina e acesso."""

from datetime import date, timedelta

import pytest

from extensions import db
from models import Animal, Clinica, ClinicStaff, User, Vacina
from services import clinica_vacinados as cv
from time_utils import now_in_brazil


def _login(client, user_id):
    with client.session_transaction() as session:
        session.clear()
        session['_user_id'] = str(user_id)
        session['_fresh'] = True


def _user(name, phone='(31) 99491-1955', **extra):
    user = User(
        name=name,
        email=f'{name.lower().replace(" ", ".")}@example.test',
        password_hash='x',
        role='adotante',
        phone=phone,
        **extra,
    )
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture()
def cenario(app):
    robson = _user('Robson Santos')
    clinica = Clinica(nome='Clínica RS Serviços', owner_id=robson.id)
    db.session.add(clinica)
    db.session.commit()
    tutora = _user('Maria Souza', phone='(31) 98888-7777')
    rex = Animal(name='Rex', user_id=tutora.id, clinica_id=clinica.id)
    db.session.add(rex)
    db.session.commit()
    return {'robson': robson, 'clinica': clinica, 'tutora': tutora, 'rex': rex}


def _form_cadastro(**extra):
    hoje = now_in_brazil().date().isoformat()
    form = {
        'tutor_nome': 'João Pereira',
        'tutor_telefone': '(31) 97777-1234',
        'tutor_endereco': 'Rua A, 10',
        'animais-0-nome': 'Thor',
        'animais-0-especie': 'cao',
        'animais-0-sexo': 'Macho',
        'animais-0-vacina': 'V10',
        'animais-0-aplicada_em': hoje,
        'animais-0-lote': 'L123',
        'animais-0-reforco': '365',
        'animais-1-nome': 'Mimi',
        'animais-1-especie': 'gato',
        'animais-1-vacina': '',
    }
    form.update(extra)
    return form


def test_pagina_mostra_animais_vacinados_da_clinica(client, cenario):
    db.session.add(Vacina(animal_id=cenario['rex'].id, nome='Antirrábica', aplicada=True,
                          aplicada_em=date.today() - timedelta(days=3), intervalo_dias=365))
    outra = Clinica(nome='Outra', owner_id=cenario['tutora'].id)
    db.session.add(outra)
    db.session.commit()
    fora = Animal(name='Bidu', user_id=cenario['tutora'].id, clinica_id=outra.id)
    db.session.add(fora)
    db.session.commit()
    db.session.add(Vacina(animal_id=fora.id, nome='V8', aplicada=True, aplicada_em=date.today()))
    db.session.commit()

    _login(client, cenario['robson'].id)
    resp = client.get(f"/clinica/{cenario['clinica'].id}/vacinados")
    body = resp.get_data(as_text=True)

    assert resp.status_code == 200
    assert 'Rex' in body and 'Antirrábica' in body
    assert 'Bidu' not in body
    assert 'Adicionar tutor e animais' in body


def test_cadastra_tutor_animais_e_vacina(client, cenario):
    _login(client, cenario['robson'].id)
    resp = client.post(f"/clinica/{cenario['clinica'].id}/vacinados/cadastrar", data=_form_cadastro())
    assert resp.status_code == 302

    tutor = User.query.filter_by(name='João Pereira').one()
    assert tutor.clinica_id == cenario['clinica'].id
    assert tutor.email.endswith('@cadastro.petorlandia.local')
    animais = {a.name: a for a in Animal.query.filter_by(user_id=tutor.id).all()}
    assert set(animais) == {'Thor', 'Mimi'}
    assert all(a.clinica_id == cenario['clinica'].id for a in animais.values())
    assert animais['Thor'].species.name == 'Cachorro'
    vacinas = Vacina.query.filter_by(animal_id=animais['Thor'].id).all()
    assert len(vacinas) == 1
    assert vacinas[0].aplicada and vacinas[0].lote == 'L123' and vacinas[0].intervalo_dias == 365
    assert vacinas[0].aplicada_por == cenario['robson'].id
    assert Vacina.query.filter_by(animal_id=animais['Mimi'].id).count() == 0


def test_reenvio_nao_duplica_tutor_animal_nem_dose(client, cenario):
    _login(client, cenario['robson'].id)
    url = f"/clinica/{cenario['clinica'].id}/vacinados/cadastrar"
    client.post(url, data=_form_cadastro())
    client.post(url, data=_form_cadastro())

    assert User.query.filter_by(name='João Pereira').count() == 1
    tutor = User.query.filter_by(name='João Pereira').one()
    assert Animal.query.filter_by(user_id=tutor.id).count() == 2
    thor = Animal.query.filter_by(user_id=tutor.id, name='Thor').one()
    assert Vacina.query.filter_by(animal_id=thor.id).count() == 1


def test_adiciona_animal_a_tutor_existente(client, cenario):
    _login(client, cenario['robson'].id)
    resp = client.post(
        f"/clinica/{cenario['clinica'].id}/vacinados/cadastrar",
        data={'tutor_id': str(cenario['tutora'].id), 'animais-0-nome': 'Luna',
              'animais-0-especie': 'gato', 'animais-0-vacina': 'V4 felina'},
    )
    assert resp.status_code == 302
    luna = Animal.query.filter_by(name='Luna').one()
    assert luna.user_id == cenario['tutora'].id
    assert luna.clinica_id == cenario['clinica'].id
    assert Vacina.query.filter_by(animal_id=luna.id).count() == 1


def test_tutor_de_outra_clinica_nao_pode_ser_usado(client, cenario):
    estranho = _user('Tutor Alheio')
    _login(client, cenario['robson'].id)
    client.post(
        f"/clinica/{cenario['clinica'].id}/vacinados/cadastrar",
        data={'tutor_id': str(estranho.id), 'animais-0-nome': 'Fred'},
    )
    assert Animal.query.filter_by(name='Fred').count() == 0


def test_sem_animal_nao_cria_tutor(client, cenario):
    _login(client, cenario['robson'].id)
    client.post(
        f"/clinica/{cenario['clinica'].id}/vacinados/cadastrar",
        data={'tutor_nome': 'Sem Pet', 'animais-0-nome': ''},
    )
    assert User.query.filter_by(name='Sem Pet').count() == 0


def test_registra_vacina_em_animal_existente(client, cenario):
    _login(client, cenario['robson'].id)
    resp = client.post(
        f"/clinica/{cenario['clinica'].id}/vacinados/animal/{cenario['rex'].id}/vacina",
        data={'vacina': 'Antirrábica', 'reforco': '365'},
    )
    assert resp.status_code == 302
    vacina = Vacina.query.filter_by(animal_id=cenario['rex'].id).one()
    assert vacina.aplicada_em == now_in_brazil().date()


def test_data_futura_recusada():
    with pytest.raises(ValueError):
        cv.registrar_vacina(
            Animal(id=1), {'vacina': 'V10', 'aplicada_em': '2999-01-01'}, User(id=1),
            hoje=date(2026, 12, 10),
        )


def test_busca_de_tutores_restrita_a_clinica(client, cenario):
    _user('Maria Alheia')
    _login(client, cenario['robson'].id)
    data = client.get(f"/clinica/{cenario['clinica'].id}/vacinados/tutores?q=maria").get_json()
    nomes = [t['nome'] for t in data['tutores']]
    assert nomes == ['Maria Souza']


def test_quem_nao_e_da_clinica_recebe_404(client, cenario):
    estranho = _user('Estranho')
    _login(client, estranho.id)
    base = f"/clinica/{cenario['clinica'].id}/vacinados"
    assert client.get(base).status_code == 404
    assert client.post(f'{base}/cadastrar', data=_form_cadastro()).status_code == 404
    assert User.query.filter_by(name='João Pereira').count() == 0


def test_colaborador_da_clinica_tambem_cadastra(client, cenario):
    colaborador = _user('Ana Recepção')
    db.session.add(ClinicStaff(clinic_id=cenario['clinica'].id, user_id=colaborador.id))
    db.session.commit()
    _login(client, colaborador.id)
    assert client.get(f"/clinica/{cenario['clinica'].id}/vacinados").status_code == 200


def test_tutor_vinculado_a_clinica_nao_acessa_nem_grava(client, cenario):
    cliente = _user('Cliente Vinculado', clinica_id=cenario['clinica'].id)
    _login(client, cliente.id)
    base = f"/clinica/{cenario['clinica'].id}/vacinados"
    assert client.get(base).status_code == 404
    assert client.get(f'{base}/tutores?q=maria').status_code == 404
    resp = client.post(f"{base}/animal/{cenario['rex'].id}/vacina", data={'vacina': 'V10'})
    assert resp.status_code == 404
    assert Vacina.query.filter_by(animal_id=cenario['rex'].id).count() == 0


def test_cpf_de_tutor_de_outra_clinica_reaproveita_cadastro(client, cenario):
    outra = Clinica(nome='Outra', owner_id=cenario['tutora'].id)
    db.session.add(outra)
    db.session.commit()
    existente = _user('Carlos Lima', cpf='123.456.789-00', clinica_id=outra.id)
    _login(client, cenario['robson'].id)
    client.post(
        f"/clinica/{cenario['clinica'].id}/vacinados/cadastrar",
        data={'tutor_nome': 'Carlos L.', 'tutor_cpf': '123.456.789-00', 'animais-0-nome': 'Pipoca'},
    )
    assert User.query.filter_by(cpf='123.456.789-00').count() == 1
    pipoca = Animal.query.filter_by(name='Pipoca').one()
    assert pipoca.user_id == existente.id and pipoca.clinica_id == cenario['clinica'].id


def test_animal_de_outra_clinica_nao_recebe_dose_por_engano(client, cenario):
    outra = Clinica(nome='Outra', owner_id=cenario['tutora'].id)
    db.session.add(outra)
    db.session.commit()
    toby = Animal(name='Toby', user_id=cenario['tutora'].id, clinica_id=outra.id)
    db.session.add(toby)
    db.session.commit()
    _login(client, cenario['robson'].id)
    client.post(
        f"/clinica/{cenario['clinica'].id}/vacinados/cadastrar",
        data={'tutor_id': str(cenario['tutora'].id), 'animais-0-nome': 'Toby', 'animais-0-vacina': 'V10'},
    )
    assert Vacina.query.filter_by(animal_id=toby.id).count() == 0
    assert db.session.get(Animal, toby.id).clinica_id == outra.id


def test_tutor_que_entrou_como_estudante_nao_ganha_acesso(client, cenario):
    cliente = _user('Cliente Estudante', clinica_id=cenario['clinica'].id, worker='estudante')
    _login(client, cliente.id)
    base = f"/clinica/{cenario['clinica'].id}/vacinados"
    assert client.get(base).status_code == 404
    assert client.get(f"/clinica/{cenario['clinica'].id}/vacinas-atrasadas").status_code == 404

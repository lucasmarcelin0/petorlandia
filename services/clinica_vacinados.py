"""Área "Vacinados" de uma clínica: lista de animais e vacinas aplicadas,
com cadastro rápido de tutor, animal e dose na mesma tela.

Pensada para clínicas/serviços que vacinam em domicílio (ex.: RS Serviços
Veterinários): a equipe registra tudo direto aqui, sem passar pela consulta.

Regras de escopo, iguais às do painel de vacinas atrasadas:
- só entram animais com ``Animal.clinica_id`` da clínica, não removidos;
- tutor existente é reaproveitado (e-mail, CPF ou nome+telefone), nunca
  duplicado; tutor novo nasce privado da clínica, com e-mail provisório
  quando não houver e-mail, e senha aleatória (o acesso vem pelo convite).
"""

from __future__ import annotations

import re
import secrets
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload

from extensions import db
from time_utils import now_in_brazil

POR_PAGINA = 50

#: Opções de reforço do formulário (dias). 0 = sem reforço.
REFORCOS = (
    (365, 'Reforço anual'),
    (21, 'Em 21 dias'),
    (30, 'Em 30 dias'),
    (180, 'Em 6 meses'),
    (0, 'Sem reforço'),
)

VACINAS_SUGERIDAS = (
    'V10', 'V8', 'Antirrábica', 'Gripe canina', 'Giárdia', 'Leishmaniose',
    'V5 felina', 'V4 felina', 'V3 felina', 'FeLV',
)

FILTROS = ('vacinados', 'sem_vacina', 'todos')

#: ``User.worker`` que só a equipe recebe (nunca o próprio tutor).
WORKERS_DE_EQUIPE = frozenset({'colaborador', 'veterinario', 'staff', 'assistente'})


def _sem_acento(texto: str) -> str:
    texto = (texto or '').strip().casefold()
    return ''.join(c for c in unicodedata.normalize('NFD', texto) if unicodedata.category(c) != 'Mn')


def _so_digitos(texto: str) -> str:
    return re.sub(r'\D', '', texto or '')


def parse_data(raw) -> date | None:
    raw = (raw or '').strip()
    if not raw:
        return None
    for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


# ------------------------------------------------------------------ leitura


@dataclass
class LinhaVacinado:
    animal: object
    vacinas: list
    ultima: object | None

    @property
    def tutor(self):
        return getattr(self.animal, 'owner', None)


def _animais_da_clinica(clinica_id: int):
    from models import Animal

    return (
        Animal.query
        .options(joinedload(Animal.owner), joinedload(Animal.species), joinedload(Animal.breed))
        .filter(Animal.clinica_id == clinica_id, Animal.removido_em.is_(None))
    )


def listar(clinica_id: int, *, q: str = '', filtro: str = 'vacinados', pagina: int = 1,
           por_pagina: int = POR_PAGINA) -> dict:
    """Animais da clínica com as vacinas aplicadas, mais recentes primeiro."""
    from models import Animal, User, Vacina

    filtro = filtro if filtro in FILTROS else 'vacinados'
    pagina = max(1, int(pagina or 1))

    aplicadas = (
        db.session.query(
            Vacina.animal_id.label('animal_id'),
            func.max(Vacina.aplicada_em).label('ultima_em'),
        )
        .filter(Vacina.aplicada.is_(True))
        .group_by(Vacina.animal_id)
        .subquery()
    )

    query = (
        _animais_da_clinica(clinica_id)
        .outerjoin(aplicadas, aplicadas.c.animal_id == Animal.id)
        .outerjoin(User, User.id == Animal.user_id)
    )
    if filtro == 'vacinados':
        query = query.filter(aplicadas.c.animal_id.isnot(None))
    elif filtro == 'sem_vacina':
        query = query.filter(aplicadas.c.animal_id.is_(None))

    termo = (q or '').strip()
    if termo:
        like = f'%{termo.lower()}%'
        condicoes = [
            func.lower(Animal.name).like(like),
            func.lower(User.name).like(like),
            func.lower(func.coalesce(User.address, '')).like(like),
        ]
        digitos = _so_digitos(termo)
        if len(digitos) >= 4:
            condicoes.append(func.coalesce(User.phone, '').like(f'%{digitos[-8:]}%'))
            condicoes.append(func.coalesce(User.phone, '').like(f'%{termo}%'))
        query = query.filter(or_(*condicoes))

    total = query.count()
    animais = (
        query
        .order_by(
            aplicadas.c.ultima_em.is_(None),
            aplicadas.c.ultima_em.desc(),
            Animal.date_added.desc(),
            Animal.id.desc(),
        )
        .offset((pagina - 1) * por_pagina)
        .limit(por_pagina)
        .all()
    )

    vacinas_por_animal: dict[int, list] = {a.id: [] for a in animais}
    if animais:
        for vacina in (
            Vacina.query
            .filter(Vacina.animal_id.in_(list(vacinas_por_animal)), Vacina.aplicada.is_(True))
            .order_by(Vacina.aplicada_em.desc(), Vacina.id.desc())
            .all()
        ):
            vacinas_por_animal[vacina.animal_id].append(vacina)

    linhas = [
        LinhaVacinado(animal=a, vacinas=vacinas_por_animal[a.id],
                      ultima=(vacinas_por_animal[a.id] or [None])[0])
        for a in animais
    ]
    return {
        'linhas': linhas,
        'total': total,
        'pagina': pagina,
        'tem_mais': pagina * por_pagina < total,
        'filtro': filtro,
        'q': termo,
    }


def resumo(clinica_id: int, hoje: date | None = None) -> dict:
    from models import Animal, Vacina

    hoje = hoje or now_in_brazil().date()
    base = (
        db.session.query(Vacina)
        .join(Animal, Animal.id == Vacina.animal_id)
        .filter(Animal.clinica_id == clinica_id, Animal.removido_em.is_(None), Vacina.aplicada.is_(True))
    )
    inicio_mes = hoje.replace(day=1)
    return {
        'doses_total': base.count(),
        'doses_mes_atual': base.filter(Vacina.aplicada_em >= inicio_mes, Vacina.aplicada_em <= hoje).count(),
        'animais_vacinados': base.with_entities(func.count(func.distinct(Vacina.animal_id))).scalar() or 0,
        'tutores': (
            _animais_da_clinica(clinica_id)
            .with_entities(func.count(func.distinct(Animal.user_id)))
            .scalar() or 0
        ),
    }


def e_equipe_da_clinica(user, clinica) -> bool:
    """Equipe de verdade: dono, colaborador, veterinário da clínica ou admin.

    ``User.clinica_id`` sozinho não basta: tutores cadastrados pela clínica
    também recebem esse campo e não podem ver nem alterar outros clientes.
    """
    from models import ClinicStaff

    if not getattr(user, 'is_authenticated', False):
        return False
    if (getattr(user, 'role', '') or '').lower() == 'admin':
        return True
    if clinica.owner_id == user.id:
        return True
    if getattr(getattr(user, 'veterinario', None), 'clinica_id', None) == clinica.id:
        return True
    if ClinicStaff.query.filter_by(clinic_id=clinica.id, user_id=user.id).first():
        return True
    if getattr(user, 'clinica_id', None) != clinica.id:
        return False
    # Colaborador cadastrado pela equipe tem ``worker`` de equipe. Valores
    # como 'estudante' ou 'tutor' o próprio usuário consegue obter (login de
    # estudante), então não contam.
    worker = (getattr(user, 'worker', '') or '').strip().lower()
    if worker in WORKERS_DE_EQUIPE:
        return True
    return (getattr(user, 'role', '') or '').lower() not in ('adotante', '')


def tutor_da_clinica(clinica_id: int, tutor_id) -> object | None:
    """Tutor que pertence à clínica (cadastro dela ou com animal nela)."""
    from models import Animal, User

    try:
        tutor_id = int(tutor_id)
    except (TypeError, ValueError):
        return None
    tutor = db.session.get(User, tutor_id)
    if tutor is None:
        return None
    if tutor.clinica_id == clinica_id:
        return tutor
    tem_animal = (
        Animal.query
        .filter(Animal.user_id == tutor.id, Animal.clinica_id == clinica_id, Animal.removido_em.is_(None))
        .first()
    )
    return tutor if tem_animal else None


def buscar_tutores(clinica_id: int, q: str, limite: int = 8) -> list:
    from models import Animal, User

    termo = (q or '').strip()
    if len(termo) < 2:
        return []
    ids_com_animal = (
        db.session.query(Animal.user_id)
        .filter(Animal.clinica_id == clinica_id, Animal.removido_em.is_(None))
    )
    like = f'%{termo.lower()}%'
    condicoes = [func.lower(User.name).like(like)]
    digitos = _so_digitos(termo)
    if len(digitos) >= 4:
        condicoes.append(func.coalesce(User.phone, '').like(f'%{digitos[-8:]}%'))
    return (
        User.query
        .filter(or_(User.clinica_id == clinica_id, User.id.in_(ids_com_animal)))
        .filter(or_(*condicoes))
        .order_by(User.name)
        .limit(limite)
        .all()
    )


# ------------------------------------------------------------------ escrita


def _email_provisorio(nome: str) -> str:
    from models import User

    token = re.sub(r'[^a-z0-9]+', '.', _sem_acento(nome)).strip('.')[:40] or 'tutor'
    candidato = f'{token}@cadastro.petorlandia.local'
    sufixo = 2
    while User.query.filter_by(email=candidato).first():
        candidato = f'{token}.{sufixo}@cadastro.petorlandia.local'
        sufixo += 1
    return candidato


def _achar_tutor_existente(clinica_id: int, dados: dict):
    from models import User

    escopo = or_(User.clinica_id == clinica_id, User.clinica_id.is_(None))
    email = (dados.get('email') or '').strip().lower()
    if email:
        achado = User.query.filter(func.lower(User.email) == email).first()
        if achado:
            return achado
    cpf = (dados.get('cpf') or '').strip()
    if cpf:
        # CPF é único no banco inteiro: procurar só no escopo da clínica
        # levaria a um INSERT que obrigatoriamente conflita.
        achado = User.query.filter(User.cpf == cpf).first()
        if achado:
            return achado
    nome = (dados.get('nome') or '').strip()
    telefone = (dados.get('telefone') or '').strip()
    if nome and telefone:
        achado = (
            User.query
            .filter(escopo, func.lower(User.name) == nome.lower(), User.phone == telefone)
            .first()
        )
        if achado:
            return achado
    return None


def obter_ou_criar_tutor(clinica, dados: dict, autor) -> tuple[object, bool]:
    """Devolve ``(tutor, criado)``. Exige ao menos o nome para criar."""
    from models import User

    tutor = _achar_tutor_existente(clinica.id, dados)
    if tutor is not None:
        mudou = False
        for chave, attr in (('telefone', 'phone'), ('endereco', 'address')):
            valor = (dados.get(chave) or '').strip()
            if valor and not getattr(tutor, attr):
                setattr(tutor, attr, valor)
                mudou = True
        if mudou:
            db.session.add(tutor)
        return tutor, False

    nome = (dados.get('nome') or '').strip()
    if not nome:
        raise ValueError('Informe o nome do tutor.')
    email = (dados.get('email') or '').strip().lower() or _email_provisorio(nome)
    tutor = User(
        name=nome,
        email=email,
        phone=(dados.get('telefone') or '').strip() or None,
        address=(dados.get('endereco') or '').strip() or None,
        cpf=(dados.get('cpf') or '').strip() or None,
        role='adotante',
        clinica_id=clinica.id,
        added_by=autor,
        is_private=True,
    )
    tutor.set_password(secrets.token_urlsafe(32))
    db.session.add(tutor)
    db.session.flush()
    return tutor, True


def _especie(nome: str | None):
    from models import Species

    token = _sem_acento(nome or '')
    if not token:
        return None
    grupos = {
        'cao': ({'cao', 'cachorro', 'canino', 'cadela'}, 'Cachorro'),
        'gato': ({'gato', 'gata', 'felino'}, 'Gato'),
    }
    for especie in Species.query.all():
        token_especie = _sem_acento(especie.name)
        if token_especie == token:
            return especie
        for aliases, _ in grupos.values():
            if token in aliases and token_especie in aliases:
                return especie
    for aliases, canonico in grupos.values():
        if token in aliases:
            especie = Species(name=canonico)
            db.session.add(especie)
            db.session.flush()
            return especie
    return None


def _raca(especie, nome: str | None):
    from models import Breed

    token = _sem_acento(nome or '')
    if not especie or not token:
        return None
    for raca in Breed.query.filter_by(species_id=especie.id).all():
        if _sem_acento(raca.name) == token:
            return raca
    return None


def obter_ou_criar_animal(clinica, tutor, dados: dict, autor) -> tuple[object, bool]:
    from models import Animal

    nome = (dados.get('nome') or '').strip()
    if not nome:
        raise ValueError('Informe o nome do animal.')
    existente = (
        Animal.query
        .filter(Animal.user_id == tutor.id, Animal.removido_em.is_(None),
                func.lower(Animal.name) == nome.lower())
        .first()
    )
    if existente is not None:
        if existente.clinica_id not in (None, clinica.id):
            raise ValueError(
                f'{existente.name} já está cadastrado em outra clínica. '
                'Use outro nome ou peça ao administrador para transferir o animal.'
            )
        if existente.clinica_id is None:
            existente.clinica_id = clinica.id
        return existente, False

    especie = _especie(dados.get('especie'))
    sexo = (dados.get('sexo') or '').strip() or None
    animal = Animal(
        name=nome,
        species_id=especie.id if especie else None,
        breed_id=getattr(_raca(especie, dados.get('raca')), 'id', None),
        sex=sexo,
        age=(dados.get('idade') or '').strip() or None,
        date_of_birth=parse_data(dados.get('nascimento')),
        user_id=tutor.id,
        added_by_id=autor.id,
        clinica_id=clinica.id,
        status='disponível',
        is_alive=True,
        modo='adotado',
    )
    db.session.add(animal)
    db.session.flush()
    return animal, True


def registrar_vacina(animal, dados: dict, autor, hoje: date | None = None):
    """Registra uma dose aplicada. Devolve ``(vacina, criada)``.

    Mesma dose (nome + data + lote) não é duplicada.
    """
    from models import Vacina

    nome = (dados.get('vacina') or dados.get('nome') or '').strip()
    if not nome:
        raise ValueError('Informe o nome da vacina.')
    hoje = hoje or now_in_brazil().date()
    aplicada_em = parse_data(dados.get('aplicada_em')) or hoje
    if aplicada_em > hoje:
        raise ValueError('A data de aplicação não pode ser no futuro.')
    lote = (dados.get('lote') or '').strip() or None

    existente = Vacina.query.filter_by(
        animal_id=animal.id, nome=nome, aplicada_em=aplicada_em, lote=lote, aplicada=True,
    ).first()
    if existente is not None:
        return existente, False

    intervalo = None
    proxima = parse_data(dados.get('proxima_dose'))
    if proxima and proxima > aplicada_em:
        intervalo = (proxima - aplicada_em).days
    else:
        try:
            intervalo = int(dados.get('reforco') or 0) or None
        except (TypeError, ValueError):
            intervalo = None

    vacina = Vacina(
        animal_id=animal.id,
        nome=nome[:100],
        tipo='Reforço' if intervalo else 'Aplicação',
        fabricante=(dados.get('fabricante') or '').strip()[:100] or None,
        lote=lote,
        aplicada=True,
        aplicada_em=aplicada_em,
        aplicada_por=autor.id,
        intervalo_dias=intervalo,
        frequencia='anual' if intervalo and 330 <= intervalo <= 400 else None,
        observacoes=(dados.get('observacoes') or '').strip() or None,
        created_by=autor.id,
    )
    db.session.add(vacina)
    db.session.flush()
    return vacina, True


def cadastrar(clinica, autor, tutor_dados: dict, animais_dados: list[dict], *,
              tutor_id=None, hoje: date | None = None) -> dict:
    """Tutor (novo ou existente) + animais + vacina opcional de cada um.

    Não faz commit: quem chama decide.
    """
    if tutor_id:
        tutor = tutor_da_clinica(clinica.id, tutor_id)
        if tutor is None:
            raise ValueError('Tutor não encontrado nesta clínica.')
        tutor_criado = False
    else:
        tutor, tutor_criado = obter_ou_criar_tutor(clinica, tutor_dados, autor)

    animais_validos = [a for a in animais_dados if (a.get('nome') or '').strip()]
    if not animais_validos:
        raise ValueError('Informe ao menos um animal.')

    resultado = {'tutor': tutor, 'tutor_criado': tutor_criado, 'animais': [], 'vacinas': 0}
    for dados in animais_validos:
        animal, criado = obter_ou_criar_animal(clinica, tutor, dados, autor)
        vacina = None
        if (dados.get('vacina') or '').strip():
            vacina, nova = registrar_vacina(animal, dados, autor, hoje=hoje)
            if nova:
                resultado['vacinas'] += 1
        resultado['animais'].append({'animal': animal, 'criado': criado, 'vacina': vacina})
    return resultado


def animais_do_form(form) -> list[dict]:
    """Lê os blocos repetidos ``animais-N-campo`` do formulário."""
    blocos: dict[int, dict] = {}
    for chave in form.keys():
        m = re.fullmatch(r'animais-(\d+)-([a-z_]+)', chave)
        if not m:
            continue
        blocos.setdefault(int(m.group(1)), {})[m.group(2)] = form.get(chave)
    return [blocos[i] for i in sorted(blocos)]

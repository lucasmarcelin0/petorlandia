"""Cadastra as clínicas atendidas pelo Robson (ultrassom volante) no PetOrlândia.

Cada clínica fica com nome, telefone/WhatsApp, endereço, CNPJ (quando
público) e logotipo, e ganha um link de acesso ao Portal de Resultados criado
em nome do laudante. Esse link é o vínculo "o laudante atende esta clínica":
a clínica passa a aparecer para ele em /resultados (Clínicas que pedem exames)
e na liberação dos laudos, mesmo antes do primeiro exame.

Regras para não perder dados:
- clínica existente é encontrada pelo CNPJ ou pelo nome entre as clínicas que
  já pediram exames de imagem ou já receberam convite do laudante; nenhuma
  outra clínica da base é tocada;
- só preenche campos vazios: nome, telefone, e-mail, endereço e logotipo já
  gravados ficam como estão;
- convite só é criado se o laudante ainda não tiver um para a clínica.

Sem ``--aplicar`` apenas mostra o que faria (nada é gravado).

Uso no Heroku, depois do deploy:

    heroku run --app petorlandia -- python scripts/cadastrar_clinicas_parceiras.py
    heroku run --app petorlandia -- python scripts/cadastrar_clinicas_parceiras.py --aplicar
"""

from __future__ import annotations

import argparse
import os
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULT_LAUDANTE_EMAIL = "robson.rs64@gmail.com"
LOGO_DIR = "/static/clinicas_parceiras"

# Dados públicos (sites oficiais, Instagram e cadastros de CNPJ) levantados em
# 11/12/2026; logotipos dos sites ou enviados pelo Lucas. Telefone é o que
# recebe WhatsApp quando a clínica divulga um.
CLINICAS = [
    {
        "nome": "Hospital Veterinário Pet Center",
        "apelidos": ["Pet Center", "Petcenter", "Clínica Pet Center", "Clinica Petcenter", "Hospital Pet Center"],
        "cnpj": "26.605.895/0001-81",
        "telefone": "3125650102",
        "endereco": "Rua Marte, 830 - Jardim Riacho das Pedras, Contagem - MG",
        "logo": "pet-center.png",
    },
    {
        "nome": "Hospital Veterinário Angrisano - Céu Azul",
        "apelidos": ["Angrisano", "Angrisano Céu Azul", "Clínica Angrisano", "Hospital Veterinário Angrisano"],
        "cnpj": "48.496.099/0001-90",
        "telefone": "31983081913",
        "email": "contato@angrisanovet.com.br",
        "endereco": "Rua João Gualberto dos Santos, 74 - Céu Azul, Belo Horizonte - MG, 31580-500",
        "logo": "angrisano.png",
    },
    {
        "nome": "Clínica Veterinária Padre Eustáquio",
        "apelidos": ["Padre Eustáquio", "Clínica Padre Eustáquio", "Vet Padre Eustáquio"],
        "telefone": "31995494676",
        "endereco": "Rua Rio Pomba, 691 - Carlos Prates, Belo Horizonte - MG",
        "logo": "padre-eustaquio.png",
    },
    {
        "nome": "UBS Vet - Clínica Veterinária 24h",
        "apelidos": ["UBS Vet", "UBS Pet", "UBS Clínica Veterinária", "Clínica Veterinária UBS Pet", "UBS Vet Popular"],
        "telefone": "3132052515",
        "endereco": "Rua Cel. João Camargos, 277 - Centro, Contagem - MG",
        "logo": "ubs-vet.png",
    },
    {
        "nome": "Solares Clínica Veterinária",
        "apelidos": ["Solares", "Solaris", "Clínica Solares", "Clínica Veterinária Solaris"],
        "cnpj": "43.925.587/0001-52",
        "telefone": "31998122004",
        "endereco": "Rua Lucas de Carvalho Santos, 860 - Pongelupe (Barreiro), Belo Horizonte - MG",
        "logo": "solares.png",
    },
    {
        "nome": "Centro Médico Veterinário Una Linha Verde",
        "apelidos": ["Una Linha Verde", "Clínica Veterinária Una Linha Verde", "Hospital Veterinário Una Linha Verde"],
        # Número como o WhatsApp comercial mostra (sem o nono dígito).
        "telefone": "3171306615",
        "endereco": "Av. Cristiano Machado, 11.157 - Vila Suzana, Belo Horizonte - MG",
        "logo": "una-linha-verde.png",
    },
    {
        "nome": "Centro Médico Veterinário Una Liberdade",
        "apelidos": ["Una Liberdade", "Clínica Veterinária Una Liberdade"],
        "telefone": "3132362371",
        "endereco": "Rua da Bahia, 1764 - Centro, Belo Horizonte - MG",
        "logo": "una-liberdade.png",
    },
    {
        "nome": "Betim Pet Clínica Veterinária",
        "apelidos": ["Betim Pet", "Clínica Veterinária Betim Pet"],
        "cnpj": "55.228.627/0001-96",
        "telefone": "3139651368",
        "endereco": "Rua Manoel Lopes Ferreira, 55 - Filadélfia, Betim - MG, 32670-246",
        "logo": "betim-pet.png",
    },
]


def normalizar_nome(valor) -> str:
    texto = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode("ascii")
    texto = "".join(ch if ch.isalnum() else " " for ch in texto.lower())
    return " ".join(texto.split())


def digitos(valor) -> str:
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


def clinicas_candidatas(laudante):
    """Clínicas que já pediram exames de imagem ou que o laudante já convidou."""
    from extensions import db
    from models import Clinica, ExameImagem, ExternalOnboardingInvite

    ids = {
        row[0]
        for row in db.session.query(ExameImagem.clinica_requisitante_id)
        .filter(ExameImagem.clinica_requisitante_id.isnot(None))
        .distinct()
        .all()
    }
    ids |= {
        row[0]
        for row in db.session.query(ExternalOnboardingInvite.clinica_id)
        .filter(
            ExternalOnboardingInvite.invite_type == "clinic",
            ExternalOnboardingInvite.created_by_id == laudante.id,
            ExternalOnboardingInvite.clinica_id.isnot(None),
        )
        .distinct()
        .all()
    }
    if not ids:
        return []
    return Clinica.query.filter(Clinica.id.in_(sorted(ids))).all()


def encontrar_clinica(dados, candidatas):
    from models import Clinica

    cnpj = digitos(dados.get("cnpj"))
    if cnpj:
        for clinica in Clinica.query.filter(Clinica.cnpj.isnot(None)).all():
            if digitos(clinica.cnpj) == cnpj:
                return clinica, "CNPJ"
    nomes = {normalizar_nome(dados["nome"])} | {normalizar_nome(apelido) for apelido in dados.get("apelidos", [])}
    for clinica in candidatas:
        if normalizar_nome(clinica.nome) in nomes:
            return clinica, "nome"
    return None, None


def preencher_vazios(clinica, dados) -> list[str]:
    """Preenche só o que está vazio; devolve os campos alterados."""
    from models import Clinica

    alterados = []
    cnpj = dados.get("cnpj")
    if cnpj and not (clinica.cnpj or "").strip():
        em_uso = [
            outra for outra in Clinica.query.filter(Clinica.cnpj.isnot(None)).all()
            if outra.id != clinica.id and digitos(outra.cnpj) == digitos(cnpj)
        ]
        if not em_uso:
            clinica.cnpj = cnpj
            alterados.append("cnpj")
    for campo in ("telefone", "email", "endereco"):
        valor = dados.get(campo)
        if valor and not (getattr(clinica, campo) or "").strip():
            setattr(clinica, campo, valor)
            alterados.append(campo)
    if dados.get("logo") and not (clinica.logotipo or "").strip():
        clinica.logotipo = f"{LOGO_DIR}/{dados['logo']}"
        alterados.append("logotipo")
    return alterados


def convite_do_laudante(clinica, laudante):
    from models import ExternalOnboardingInvite

    return (
        ExternalOnboardingInvite.query
        .filter_by(invite_type="clinic", clinica_id=clinica.id, created_by_id=laudante.id)
        .first()
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--laudante-email", default=DEFAULT_LAUDANTE_EMAIL)
    parser.add_argument("--aplicar", action="store_true", help="Grava no banco (sem isto, só mostra o plano).")
    args = parser.parse_args(argv)

    from app import _create_external_onboarding_invite, _ensure_external_onboarding_invite_table, app
    from extensions import db
    from models import Clinica, User

    with app.app_context():
        laudante = User.query.filter(db.func.lower(User.email) == args.laudante_email.strip().lower()).first()
        if laudante is None:
            print(f"Laudante com e-mail {args.laudante_email!r} não encontrado.")
            return 1
        if not _ensure_external_onboarding_invite_table():
            print("Tabela de convites indisponível.")
            return 1

        static_dir = app.static_folder
        candidatas = clinicas_candidatas(laudante)
        print(f"Laudante: {laudante.name} (id {laudante.id}). Modo: {'APLICAR' if args.aplicar else 'simulação'}.")
        for dados in CLINICAS:
            logo_arquivo = os.path.join(static_dir, "clinicas_parceiras", dados["logo"])
            if not os.path.isfile(logo_arquivo):
                print(f"! Logotipo ausente para {dados['nome']}: {dados['logo']} (segue sem logo)")
                dados = {**dados, "logo": None}

            clinica, criterio = encontrar_clinica(dados, candidatas)
            if clinica is None:
                clinica = Clinica(nome=dados["nome"], registered_by_id=laudante.id)
                alterados = preencher_vazios(clinica, dados)
                db.session.add(clinica)
                db.session.flush()
                candidatas.append(clinica)
                acao = f"+ CRIADA       #{clinica.id} {clinica.nome}"
            else:
                alterados = preencher_vazios(clinica, dados)
                db.session.add(clinica)
                acao = f"= EXISTENTE    #{clinica.id} {clinica.nome} (por {criterio})"
            if convite_do_laudante(clinica, laudante) is None:
                if args.aplicar:
                    # Na simulação não cria: a função garante a tabela e,
                    # em alguns bancos, isso confirmaria a transação.
                    _create_external_onboarding_invite(
                        "clinic",
                        laudante,
                        clinic=clinica,
                        message=f"Acesso ao Portal de Resultados para {clinica.nome}.",
                    )
                alterados.append("convite do laudante")
            print(f"{acao} -> {', '.join(alterados) if alterados else 'nada a mudar'}")

        if args.aplicar:
            db.session.commit()
            print("Gravado.")
        else:
            db.session.rollback()
            print("Simulação: nada foi gravado. Rode com --aplicar para gravar.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

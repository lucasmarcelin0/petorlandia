"""Ilha dos Reinos: disputa de territórios numa ilha, online via Socket.IO.

Regras da primeira versão, a partir dos esboços:

- o tabuleiro é uma ilha de territórios hexagonais cercada por poucas zonas
  de mar; cada jogador começa num território sorteado;
- o anfitrião escolhe, antes de começar, com quantos guerreiros cada reino
  começa;
- cada território produz um recurso por turno: ouro (o dinheiro, que compra
  guerreiros) ou guerreiros. Território de guerreiros rende o número do
  turno: 1 no 1º, 2 no 2º, 3 no 3º... O Castelo da Coroa, no centro, é o
  melhor território: rende ouro e guerreiros e guarda uma medalha;
- o território sorteado de cada reino é a base dele. Quem perde a base está
  fora da partida, então cada um tem que defender a sua;
- alguns territórios guardam uma medalha. Quem domina 2 medalhas recruta o
  dobro de guerreiros por turno, e quem domina 3 ou mais, o triplo;
- a partir do 3º turno, vikings saem de territórios sem dono e atacam um
  território de cada reino. O ataque é anunciado no começo do turno, com o
  número de vikings, para dar tempo de reforçar a defesa;
- o exército cresce com 1 recruta por turno, mais o que os territórios
  produzem e o que o ouro compra, e diminui nas batalhas. A cada turno o
  jogador distribui o exército: quantos defendem cada território seu e
  quantos atacam cada alvo, podendo atacar vários lugares no mesmo turno;
- para tomar um território é preciso mais guerreiros que a defesa: empate
  fica com quem defende. Quem conquista fica com a diferença (4 contra 3
  deixa 1 guardando) e a defesa inteira cai; quem ataca e perde cai numa
  emboscada e perde todos os guerreiros que mandou. Quem domina uma zona de mar pode atacar qualquer
  costa banhada por ela;
- todo ataque marcado acontece e aparece no relatório com o motivo do
  resultado (venceu, defesa maior, empate, alvo disputado...);
- todos decidem ao mesmo tempo, sem ver a decisão dos outros. A exceção é o
  pergaminho do espião: há um só na ilha, num território neutro sorteado.
  Quem conquista esse território ganha o pergaminho e pode usá-lo uma vez
  para ver a ordem de um jogador assim que ele a confirmar, antes de
  confirmar a sua. Usado, ele some do jogo. (No estado, o pergaminho na mão
  de um reino continua contado em ``recursos["saber"]``.)

Namespace próprio (``/ilha``), separado do Nim, do palitinho e da Sala a
Dois, para que um jogo nunca interfira no outro. As ordens ficam só no
servidor; cada jogador recebe um estado próprio.
"""

from __future__ import annotations

import math
import random
import secrets
import threading
import time
from typing import Dict

from flask import request
from flask_socketio import emit, join_room, leave_room

ILHA_NAMESPACE = "/ilha"
TAMANHO_MAXIMO_NOME = 24
MAXIMO_JOGADORES = 6
SALA_ABANDONADA_SEGUNDOS = 2 * 60 * 60

FASE_LOBBY = "lobby"
FASE_ORDENS = "ordens"
FASE_FIM = "fim"

RECURSOS = ("ouro", "saber", "soldados")
# "saber" é o pergaminho do espião na mão do reino: ninguém começa com ele.
RECURSOS_INICIAIS = {"ouro": 3, "saber": 0, "soldados": 3}
# Guerreiros iniciais que o anfitrião pode escolher no lobby.
SOLDADOS_INICIAIS_MIN = 1
SOLDADOS_INICIAIS_MAX = 30
TURNOS_MAXIMOS = 20
# Medalhas dominadas -> multiplicador dos recrutas do turno.
def multiplicador_de_medalhas(medalhas: int) -> int:
    if medalhas >= 3:
        return 3
    if medalhas >= 2:
        return 2
    return 1


VIKINGS_A_PARTIR_DO_TURNO = 3
VIKINGS_INICIAIS = 2
VIKINGS_CRESCEM_A_CADA = 3  # +1 viking a cada 3 turnos
RECRUTAMENTO_POR_TURNO = 1
MAXIMO_ATAQUES = 30
CUSTO_ESPIAR = 1
# Preço em ouro de cada compra. O pergaminho não se compra: há um só na ilha.
PRECOS = {"soldados": 2}
MAXIMO_COMPRA = 50
CORES = ("#ef4444", "#3b82f6", "#22c55e", "#eab308", "#a855f7", "#f97316")

# ------------------------------------------------------------------ mapa

_DIRECOES = ((1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1))
_NOMES_TERRA = (
    "Castelo da Coroa",
    "Vale do Trigo", "Forte da Ponte", "Fonte Clara", "Mina Velha", "Mosteiro", "Quartel do Rei",
    "Porto do Norte", "Bosque Alto", "Pedreira", "Ermida", "Vila do Moinho", "Torre do Vigia",
    "Baía Funda", "Colinas", "Pântano", "Abadia", "Charneca", "Penhasco",
)
# "medalha" marca os territórios que guardam uma medalha (não produzem recurso).
# Os antigos territórios de saber viraram ouro: o pergaminho agora é único.
_ANEL_1 = ("ouro", "soldados", "medalha", "ouro", "ouro", "soldados")
_ANEL_2 = ("ouro", "medalha", "soldados", "ouro")
# Os mares também são numerados (20 a 23), seguindo os 19 de terra.
MARES = (
    ("20", "Mar do Norte"),
    ("21", "Mar do Leste"),
    ("22", "Mar do Sul"),
    ("23", "Mar do Oeste"),
)
_MAR_DO_QUADRANTE = {"N": "20", "L": "21", "S": "22", "O": "23"}


def _anel(q: int, r: int) -> int:
    return max(abs(q), abs(r), abs(q + r))


def _gerar_mapa() -> dict:
    hexes = [
        (q, r)
        for r in range(-2, 3)
        for q in range(-2, 3)
        if _anel(q, r) <= 2
    ]
    # Centro primeiro, depois o anel 1 e o anel 2, cada anel em volta.
    def ordem(pos):
        q, r = pos
        x = math.sqrt(3) * (q + r / 2)
        y = 1.5 * r
        return (_anel(q, r), (math.degrees(math.atan2(y, x)) + 90) % 360)

    hexes.sort(key=ordem)
    mapa: dict = {}
    por_pos = {}
    cont = {1: 0, 2: 0}
    for numero, (q, r) in enumerate(hexes, start=1):
        tid = str(numero)
        anel = _anel(q, r)
        if anel == 0:
            producao = {"ouro": 3, "soldados": 1}
            medalha = True
            defesa = 6
        elif anel == 1:
            tipo = _ANEL_1[cont[1] % len(_ANEL_1)]
            medalha = tipo == "medalha"
            producao = {} if medalha else {tipo: 2}
            defesa = 3
        else:
            tipo = _ANEL_2[cont[2] % len(_ANEL_2)]
            medalha = tipo == "medalha"
            producao = {} if medalha else {tipo: 1}
            defesa = 1
        if anel:
            cont[anel] += 1
        mapa[tid] = {
            "id": tid,
            "nome": _NOMES_TERRA[numero - 1],
            "tipo": "terra",
            "q": q,
            "r": r,
            "producao": producao,
            "medalha": medalha,
            "defesa": defesa,
            "vizinhos": [],
            "mar": None,
        }
        por_pos[(q, r)] = tid

    for (q, r), tid in por_pos.items():
        for dq, dr in _DIRECOES:
            viz = por_pos.get((q + dq, r + dr))
            if viz:
                mapa[tid]["vizinhos"].append(viz)

    for mid, nome in MARES:
        mapa[mid] = {
            "id": mid, "nome": nome, "tipo": "mar", "producao": {"ouro": 1},
            "medalha": False, "defesa": 2, "vizinhos": [], "mar": None,
        }
    # Cada costa (anel 2) é banhada pelo mar do seu quadrante.
    for tid, t in list(mapa.items()):
        if t["tipo"] != "terra" or _anel(t["q"], t["r"]) != 2:
            continue
        x = math.sqrt(3) * (t["q"] + t["r"] / 2)
        y = 1.5 * t["r"]
        angulo = math.degrees(math.atan2(y, x))  # y para baixo na tela
        if -135 < angulo <= -45:
            mid = "N"
        elif -45 < angulo <= 45:
            mid = "L"
        elif 45 < angulo <= 135:
            mid = "S"
        else:
            mid = "O"
        mid = _MAR_DO_QUADRANTE[mid]
        t["mar"] = mid
        t["vizinhos"].append(mid)
        mapa[mid]["vizinhos"].append(tid)
    # Os mares se ligam em volta da ilha.
    for a, b in (("20", "21"), ("21", "22"), ("22", "23"), ("23", "20")):
        mapa[a]["vizinhos"].append(b)
        mapa[b]["vizinhos"].append(a)
    return mapa


MAPA = _gerar_mapa()
COROA = "1"


def producao_de_soldados(tid: str, turno: int) -> int:
    """Guerreiros que um território rende no fim do turno.

    Território de guerreiros rende o número do turno (1, 2, 3...); os outros
    não rendem guerreiros. O valor em ``MAPA[tid]["producao"]["soldados"]``
    só marca que o território é de guerreiros.
    """
    if not MAPA[tid]["producao"].get("soldados"):
        return 0
    return max(1, int(turno or 1))

# ---------------------------------------------------------------- estado

_trava = threading.RLock()
ilha_salas: Dict[str, dict] = {}
ilha_sessoes: Dict[str, tuple[str, str]] = {}


def _nova_sala(codigo: str) -> dict:
    return {
        "codigo": codigo,
        "fase": FASE_LOBBY,
        "jogadores": {},
        "proximo_id": 1,
        "proximo_bot": 1,
        "na_partida": [],
        "turno": 0,
        "dono": {},
        "defesa_neutra": {},
        # guerreiros parados em cada território (do dono atual)
        "guarnicao": {},
        # ataques vikings anunciados para o turno atual
        "vikings": [],
        "ordens": {},
        "espioes": {},
        "relatorio": None,
        "vencedor": None,
        "placar": None,
        "aviso": None,
        "rng": random.Random(),
        "atualizado_em": time.time(),
        # regras que o anfitrião escolhe no lobby
        "config": {"soldados_iniciais": RECURSOS_INICIAIS["soldados"]},
        # território-base de cada reino: perdeu, está fora
        "bases": {},
        # território neutro onde está o único pergaminho do espião (ou None)
        "pergaminho": None,
    }


def _sanitizar_sala(valor) -> str:
    texto = str(valor or "").strip()
    limpo = "".join(ch for ch in texto if ch.isalnum() or ch in {"_", "-"})
    return limpo[:32].upper() or "ILHA"


def _sanitizar_token(valor) -> str:
    texto = str(valor or "").strip()
    limpo = "".join(ch for ch in texto if ch.isalnum() or ch in {"_", "-"})
    return limpo[:64]


def _sanitizar_nome(valor, padrao: str) -> str:
    nome = " ".join(str(valor or "").split())[:TAMANHO_MAXIMO_NOME]
    return nome or padrao


def _inteiro(valor) -> int | None:
    if isinstance(valor, bool):
        return None
    try:
        numero = int(valor)
    except (TypeError, ValueError):
        return None
    if isinstance(valor, float) and valor != numero:
        return None
    return numero


def _online(jogador: dict) -> bool:
    return jogador.get("bot") or bool(jogador["sids"])


def _anfitriao(sala: dict) -> str | None:
    for token, jogador in sala["jogadores"].items():
        if not jogador.get("bot") and jogador["sids"]:
            return token
    return None


def _vivos(sala: dict) -> list[str]:
    return [t for t in sala["na_partida"] if sala["jogadores"][t]["vivo"]]


def _territorios_de(sala: dict, token: str) -> list[str]:
    return [tid for tid, dono in sala["dono"].items() if dono == token]


def alvos_possiveis(sala: dict, token: str) -> list[str]:
    """Territórios que o jogador pode atacar a partir do que domina hoje."""
    meus = set(_territorios_de(sala, token))
    alvos = set()
    for tid in meus:
        t = MAPA[tid]
        for viz in t["vizinhos"]:
            alvos.add(viz)
        if t["tipo"] == "mar":
            # Do mar dá para desembarcar em qualquer costa banhada por ele.
            alvos.update(v for v in t["vizinhos"] if MAPA[v]["tipo"] == "terra")
    return sorted(alvos - meus, key=int)


def _defesa_de(sala: dict, tid: str) -> int:
    dono = sala["dono"].get(tid)
    if dono is None:
        return sala["defesa_neutra"].get(tid, MAPA[tid]["defesa"])
    return sala["guarnicao"].get(tid, 0)


def reserva_de(sala: dict, token: str) -> int:
    """Guerreiros do exército que não estão parados em nenhum território."""
    total = sala["jogadores"][token]["recursos"]["soldados"]
    return total - sum(sala["guarnicao"].get(tid, 0) for tid in _territorios_de(sala, token))


def base_de(sala: dict, token: str) -> str | None:
    return sala.get("bases", {}).get(token)


def medalhas_de(sala: dict, token: str) -> int:
    return sum(1 for tid in _territorios_de(sala, token) if MAPA[tid]["medalha"])


def forca_viking(turno: int) -> int:
    return VIKINGS_INICIAIS + max(0, turno - VIKINGS_A_PARTIR_DO_TURNO) // VIKINGS_CRESCEM_A_CADA


def preparar_vikings(sala: dict) -> None:
    """Anuncia os ataques vikings do turno: um por reino, vindos de um
    território sem dono vizinho a ele. Fica visível para todos desde já."""
    sala["vikings"] = []
    if sala["turno"] < VIKINGS_A_PARTIR_DO_TURNO:
        return
    rng = sala["rng"]
    forca = forca_viking(sala["turno"])
    for t in _vivos(sala):
        opcoes = []
        for tid in _territorios_de(sala, t):
            for viz in MAPA[tid]["vizinhos"]:
                if sala["dono"].get(viz) is None:
                    opcoes.append((viz, tid))
        if not opcoes:
            continue
        origem, alvo = rng.choice(sorted(opcoes, key=lambda o: (int(o[0]), int(o[1]))))
        sala["vikings"].append({"token": t, "origem": origem, "alvo": alvo, "vikings": forca})


def _sortear_inicios(sala: dict, quantidade: int) -> list[str]:
    rng = sala["rng"]
    candidatos = [tid for tid, t in MAPA.items() if t["tipo"] == "terra" and tid != COROA]
    melhor = None
    for _ in range(200):
        escolha = rng.sample(candidatos, quantidade)
        encostados = sum(
            1
            for i, a in enumerate(escolha)
            for b in escolha[i + 1:]
            if b in MAPA[a]["vizinhos"]
        )
        if melhor is None or encostados < melhor[0]:
            melhor = (encostados, escolha)
        if encostados == 0:
            break
    return melhor[1]


def _sortear_pergaminho(sala: dict, inicios: list[str]) -> str | None:
    """Esconde o único pergaminho num território de terra neutro, longe das bases."""
    ocupados = set(inicios)
    perto = {v for tid in inicios for v in MAPA[tid]["vizinhos"]}
    candidatos = sorted(
        (tid for tid, t in MAPA.items() if t["tipo"] == "terra" and tid != COROA and tid not in ocupados),
        key=int,
    )
    longe = [tid for tid in candidatos if tid not in perto]
    opcoes = longe or candidatos
    return sala["rng"].choice(opcoes) if opcoes else None


# ---------------------------------------------------------------- ordens


def validar_ordem(sala: dict, token: str, dados) -> tuple[dict | None, str | None]:
    """Confere compras, onde cada guerreiro fica e quais ataques saem.

    Formato: {"compras": {...}, "defesa": {territorio: n}, "ataques": [{"alvo", "soldados"}]}.
    """
    if not isinstance(dados, dict):
        return None, "Ordem inválida."
    jogador = sala["jogadores"][token]
    recursos = jogador["recursos"]
    compras_brutas = dados.get("compras") or {}
    if not isinstance(compras_brutas, dict):
        return None, "Compras inválidas."
    compras = {}
    custo = 0
    for item in PRECOS:
        qtd = _inteiro(compras_brutas.get(item, 0))
        if qtd is None or qtd < 0 or qtd > MAXIMO_COMPRA:
            return None, "Quantidade de compra inválida."
        if qtd:
            compras[item] = qtd
            custo += qtd * PRECOS[item]
    if custo > recursos["ouro"]:
        return None, f"Ouro insuficiente: as compras custam {custo} e você tem {recursos['ouro']}."

    meus = set(_territorios_de(sala, token))
    defesa_bruta = dados.get("defesa") or {}
    if not isinstance(defesa_bruta, dict):
        return None, "Defesa inválida."
    defesa = {}
    for tid, n in defesa_bruta.items():
        tid = str(tid)
        n = _inteiro(n)
        if tid not in meus:
            return None, f"O território {tid} não é seu para defender."
        if n is None or n < 0:
            return None, f"Número de guerreiros inválido no território {tid}."
        if n:
            defesa[tid] = n

    ataques_brutos = dados.get("ataques") or []
    if not isinstance(ataques_brutos, list) or len(ataques_brutos) > MAXIMO_ATAQUES:
        return None, "Lista de ataques inválida."
    alvos = set(alvos_possiveis(sala, token))
    ataques = []
    vistos = set()
    for item in ataques_brutos:
        if not isinstance(item, dict):
            return None, "Ataque inválido."
        alvo = str(item.get("alvo") or "")
        n = _inteiro(item.get("soldados"))
        if alvo not in MAPA:
            return None, "Território de ataque inválido."
        if alvo not in alvos:
            return None, f"O {alvo} ({MAPA[alvo]['nome']}) não faz fronteira com nenhum território seu."
        if alvo in vistos:
            return None, f"O {alvo} aparece em dois ataques; junte os guerreiros num só."
        if n is None or n < 1:
            return None, f"Ataque ao {alvo} precisa de pelo menos 1 guerreiro."
        vistos.add(alvo)
        ataques.append({"alvo": alvo, "soldados": n})

    exercito = recursos["soldados"] + compras.get("soldados", 0)
    usados = sum(defesa.values()) + sum(a["soldados"] for a in ataques)
    if usados > exercito:
        return None, f"Você alocou {usados} guerreiros, mas seu exército tem {exercito}."
    return {"compras": compras, "defesa": defesa, "ataques": ataques}, None


def ordem_do_robo(sala: dict, token: str) -> dict:
    jogador = sala["jogadores"][token]
    ouro = jogador["recursos"]["ouro"]
    compras = {}
    if ouro >= PRECOS["soldados"]:
        compras["soldados"] = ouro // PRECOS["soldados"]
    livres = jogador["recursos"]["soldados"] + compras.get("soldados", 0)
    meus = _territorios_de(sala, token)
    defesa = {}
    # Primeiro, a base: perder a base tira o reino da partida. Guarda o
    # bastante para o maior exército inimigo que alcança a base, contando os
    # guerreiros que ele ainda pode comprar neste turno (empate fica com quem
    # defende).
    base = base_de(sala, token)
    if base in meus:
        ameaca = 1
        for outro in _vivos(sala):
            if outro != token and base in alvos_possiveis(sala, outro):
                rec = sala["jogadores"][outro]["recursos"]
                compraveis = min(MAXIMO_COMPRA, rec.get("ouro", 0) // PRECOS["soldados"])
                ameaca = max(ameaca, rec["soldados"] + compraveis)
        n = min(livres, ameaca)
        if n:
            defesa[base] = n
            livres -= n
    # Depois, segura os vikings anunciados.
    for raid in sala["vikings"]:
        if raid["token"] == token and raid["alvo"] in meus:
            n = min(livres, max(0, raid["vikings"] - defesa.get(raid["alvo"], 0)))
            if n:
                defesa[raid["alvo"]] = defesa.get(raid["alvo"], 0) + n
                livres -= n
    # Depois, um guerreiro em cada território que faz fronteira com inimigo.
    for tid in meus:
        ameacado = any(sala["dono"].get(v) not in (None, token) for v in MAPA[tid]["vizinhos"])
        if ameacado and livres > 0 and not defesa.get(tid):
            defesa[tid] = 1
            livres -= 1
    opcoes = []
    for alvo in alvos_possiveis(sala, token):
        defesa_alvo = _defesa_de(sala, alvo)
        valor = sum(q for r, q in MAPA[alvo]["producao"].items() if r != "soldados")
        valor += producao_de_soldados(alvo, sala["turno"]) + (2 if alvo == sala.get("pergaminho") else 0)
        opcoes.append((defesa_alvo - valor, alvo, defesa_alvo))
    opcoes.sort()
    ataques = []
    for _, alvo, defesa_alvo in opcoes:
        precisa = defesa_alvo + 1
        if livres >= precisa:
            ataques.append({"alvo": alvo, "soldados": precisa})
            livres -= precisa
    # O resto reforça os territórios, um de cada vez.
    i = 0
    while livres > 0 and meus:
        tid = meus[i % len(meus)]
        defesa[tid] = defesa.get(tid, 0) + 1
        livres -= 1
        i += 1
    return {"compras": compras, "defesa": defesa, "ataques": ataques}


# -------------------------------------------------------------- resolução


def _eliminar(sala: dict, token: str, motivo: str, eventos: list) -> None:
    jogador = sala["jogadores"][token]
    if not jogador["vivo"]:
        return
    jogador["vivo"] = False
    for tid in _territorios_de(sala, token):
        sala["dono"][tid] = None
        sala["defesa_neutra"][tid] = 1
        sala["guarnicao"].pop(tid, None)
    eventos.append(f"☠️ {jogador['nome']} {motivo}.")


def _pontos(sala: dict, token: str) -> int:
    jogador = sala["jogadores"][token]
    terrs = _territorios_de(sala, token)
    return len(terrs) * 3 + (5 if COROA in terrs else 0) + 2 * medalhas_de(sala, token)


def _origem_do_ataque(sala: dict, token: str, alvo: str) -> str | None:
    """De onde os guerreiros saem (só para a animação no tabuleiro)."""
    candidatos = []
    for tid in _territorios_de(sala, token):
        t = MAPA[tid]
        if alvo in t["vizinhos"]:
            candidatos.append(tid)
    if not candidatos:
        return None
    return max(candidatos, key=lambda tid: (sala["guarnicao"].get(tid, 0), MAPA[tid]["tipo"] == "terra"))


def _caidos(n: int) -> str:
    return "o atacante caiu" if n == 1 else f"os {n} atacantes caíram"


def _rotulo(tid: str) -> str:
    return f"{tid} ({MAPA[tid]['nome']})"


def resolver_turno(sala: dict) -> None:
    jogadores = sala["jogadores"]
    vivos = _vivos(sala)
    eventos: list[str] = []
    batalhas: list[dict] = []
    turno = sala["turno"]
    ordens = {t: sala["ordens"].get(t) or {"compras": {}, "defesa": {}, "ataques": []} for t in vivos}

    # 1. Compras.
    for t in vivos:
        rec = jogadores[t]["recursos"]
        for item, qtd in ordens[t]["compras"].items():
            rec["ouro"] -= qtd * PRECOS[item]
            rec[item] += qtd

    # 2. Cada reino posiciona a defesa; a origem de cada ataque é anotada
    #    antes de qualquer território mudar de dono.
    for t in vivos:
        for tid in _territorios_de(sala, t):
            sala["guarnicao"][tid] = ordens[t]["defesa"].get(tid, 0)
    por_alvo: dict[str, list[dict]] = {}
    for t in vivos:
        for a in ordens[t]["ataques"]:
            por_alvo.setdefault(a["alvo"], []).append({
                "token": t, "n": a["soldados"], "origem": _origem_do_ataque(sala, t, a["alvo"]),
            })

    # 3. Batalhas, todas ao mesmo tempo: a defesa de cada alvo é a que foi
    #    posicionada neste turno. Quem vence fica com a diferença; quem
    #    perde o ataque perde os guerreiros que mandou.
    def ordem_alvo(tid):
        return int(tid)

    for alvo in sorted(por_alvo, key=ordem_alvo):
        ataques = sorted(por_alvo[alvo], key=lambda a: -a["n"])
        dono = sala["dono"].get(alvo)
        defesa = sala["guarnicao"].get(alvo, 0) if dono else sala["defesa_neutra"].get(alvo, MAPA[alvo]["defesa"])
        nome_def = jogadores[dono]["nome"] if dono else "neutros"
        maior = ataques[0]
        empate_entre_atacantes = len(ataques) > 1 and ataques[1]["n"] == maior["n"]
        for a in ataques:
            atacante = jogadores[a["token"]]
            if a is maior and not empate_entre_atacantes and a["n"] > defesa:
                resultado = "conquistou"
                motivo = f"{a['n']} contra {defesa} de defesa, sobraram {a['n'] - defesa}"
                eventos.append(f"⚔️ {atacante['nome']} conquistou o {_rotulo(alvo)} de {nome_def}: {motivo}.")
            elif a is maior and not empate_entre_atacantes:
                resultado = "falhou"
                motivo = (
                    f"empate em {a['n']}: no empate, quem defende vence; {_caidos(a['n'])}"
                    if a["n"] == defesa else f"emboscada, {a['n']} contra {defesa} de defesa; {_caidos(a['n'])}"
                )
                eventos.append(f"🛡️ O {_rotulo(alvo)} resistiu a {atacante['nome']}: {motivo}.")
            elif empate_entre_atacantes and a["n"] == maior["n"]:
                resultado = "falhou"
                motivo = f"outro reino atacou com o mesmo número ({a['n']}); os dois lados caíram e ninguém entrou"
                eventos.append(f"🤝 {atacante['nome']} não tomou o {_rotulo(alvo)}: {motivo}.")
            else:
                resultado = "falhou"
                motivo = f"outro reino atacou o mesmo alvo com mais guerreiros ({maior['n']} contra {a['n']}); {_caidos(a['n'])}"
                eventos.append(f"↩️ {atacante['nome']} não tomou o {_rotulo(alvo)}: {motivo}.")
            if resultado == "conquistou":
                perdidos = defesa
            else:
                perdidos = a["n"]
            atacante["recursos"]["soldados"] -= perdidos
            batalhas.append({
                "atacante": atacante["id"], "defensor": jogadores[dono]["id"] if dono else None,
                "alvo": alvo, "origem": a["origem"], "enviados": a["n"], "defesa": defesa,
                "resultado": resultado, "motivo": motivo, "perdidos": perdidos,
            })
        if not empate_entre_atacantes and maior["n"] > defesa:
            if dono:
                # A defesa inteira cai com o território.
                jogadores[dono]["recursos"]["soldados"] -= defesa
            sala["dono"][alvo] = maior["token"]
            # Os sobreviventes ficam guardando o território conquistado.
            sala["guarnicao"][alvo] = maior["n"] - defesa
            if sala.get("pergaminho") == alvo:
                # O único pergaminho do espião passa para a mão de quem conquistou.
                sala["pergaminho"] = None
                jogadores[maior["token"]]["recursos"]["saber"] = jogadores[maior["token"]]["recursos"].get("saber", 0) + 1
                eventos.append(
                    f"📜 {jogadores[maior['token']]['nome']} achou o pergaminho do espião no {_rotulo(alvo)}: "
                    "pode espiar um reino uma vez."
                )

    # 4. Vikings anunciados: atacam depois das batalhas entre reinos, contra a
    #    defesa que ficou no território (de quem for o dono agora).
    for raid in sala["vikings"]:
        alvo, n = raid["alvo"], raid["vikings"]
        dono = sala["dono"].get(alvo)
        if dono is None:
            motivo = "o território já estava sem dono e os vikings foram embora"
            eventos.append(f"🪓 Os {n} vikings chegaram ao {_rotulo(alvo)}, mas {motivo}.")
            batalhas.append({"viking": True, "atacante": None, "defensor": None, "alvo": alvo, "origem": raid["origem"],
                             "enviados": n, "defesa": 0, "resultado": "sumiu", "motivo": motivo, "perdidos": 0})
            continue
        defensor = jogadores[dono]
        defesa = sala["guarnicao"].get(alvo, 0)
        if n > defesa:
            defensor["recursos"]["soldados"] = max(0, defensor["recursos"]["soldados"] - defesa)
            sala["dono"][alvo] = None
            sala["guarnicao"].pop(alvo, None)
            # Os vikings que sobram ficam lá como defesa neutra.
            sala["defesa_neutra"][alvo] = max(1, n - defesa)
            resultado = "conquistou"
            motivo = f"{n} vikings contra {defesa} de defesa; o território ficou sem dono"
            eventos.append(f"🪓 Vikings saquearam o {_rotulo(alvo)} de {defensor['nome']}: {motivo}.")
        else:
            resultado = "falhou"
            motivo = (f"empate em {n}: quem defende vence" if n == defesa else f"{n} vikings contra {defesa} de defesa")
            eventos.append(f"🛡️ {defensor['nome']} expulsou os vikings do {_rotulo(alvo)}: {motivo}.")
        batalhas.append({"viking": True, "atacante": None, "defensor": defensor["id"], "alvo": alvo,
                         "origem": raid["origem"], "enviados": n, "defesa": defesa, "resultado": resultado,
                         "motivo": motivo, "perdidos": 0})

    # Quem perdeu a base está fora, mesmo que ainda tenha outros territórios.
    for t in vivos:
        base = base_de(sala, t)
        if base and sala["dono"].get(base) != t:
            quem = sala["dono"].get(base)
            por = f"para {jogadores[quem]['nome']}" if quem else "para os vikings"
            _eliminar(sala, t, f"perdeu a base, o {_rotulo(base)}, {por}", eventos)
    for t in vivos:
        if not _territorios_de(sala, t):
            _eliminar(sala, t, "perdeu todos os territórios", eventos)

    for t in vivos:
        jogadores[t]["recursos"]["soldados"] = max(0, jogadores[t]["recursos"]["soldados"])

    # 5. Produção e recrutamento: território de guerreiros rende o número do
    #    turno, e as medalhas multiplicam os recrutas.
    for tid, dono in sala["dono"].items():
        if dono and jogadores[dono]["vivo"]:
            for rec, qtd in MAPA[tid]["producao"].items():
                if rec != "soldados":
                    jogadores[dono]["recursos"][rec] += qtd
    for t in _vivos(sala):
        base = RECRUTAMENTO_POR_TURNO + sum(
            producao_de_soldados(tid, turno) for tid in _territorios_de(sala, t)
        )
        mult = multiplicador_de_medalhas(medalhas_de(sala, t))
        jogadores[t]["recursos"]["soldados"] += base * mult
        if mult > 1:
            eventos.append(f"🏅 {jogadores[t]['nome']} tem {medalhas_de(sala, t)} medalhas: recrutou {base * mult} guerreiros (×{mult}).")

    sala["relatorio"] = {"turno": turno, "eventos": eventos, "batalhas": batalhas}
    sala["ordens"] = {}
    sala["espioes"] = {}

    vivos = _vivos(sala)
    if len(vivos) <= 1 or turno >= TURNOS_MAXIMOS:
        _encerrar(sala, vivos)
        return
    sala["turno"] += 1
    preparar_vikings(sala)
    _ordens_dos_robos(sala)


def _encerrar(sala: dict, vivos: list[str]) -> None:
    jogadores = sala["jogadores"]
    sala["fase"] = FASE_FIM
    placar = sorted(
        (
            {"id": jogadores[t]["id"], "nome": jogadores[t]["nome"], "pontos": _pontos(sala, t) if jogadores[t]["vivo"] else 0,
             "territorios": len(_territorios_de(sala, t)), "medalhas": medalhas_de(sala, t), "vivo": jogadores[t]["vivo"]}
            for t in sala["na_partida"]
        ),
        key=lambda p: (-p["pontos"], -p["territorios"]),
    )
    sala["placar"] = placar
    sala["vencedor"] = placar[0]["id"] if placar and placar[0]["vivo"] else None


def _ordens_dos_robos(sala: dict) -> None:
    for t in _vivos(sala):
        if sala["jogadores"][t].get("bot") and t not in sala["ordens"]:
            sala["ordens"][t] = ordem_do_robo(sala, t)
    _resolver_se_pronto(sala)


def _resolver_se_pronto(sala: dict) -> None:
    if sala["fase"] == FASE_ORDENS and all(t in sala["ordens"] for t in _vivos(sala)):
        resolver_turno(sala)


def soldados_iniciais_validos(valor) -> int | None:
    n = _inteiro(valor)
    if n is None or not SOLDADOS_INICIAIS_MIN <= n <= SOLDADOS_INICIAIS_MAX:
        return None
    return n


def iniciar_partida(sala: dict, participantes: list[str], soldados_iniciais: int | None = None) -> None:
    jogadores = sala["jogadores"]
    config = sala.setdefault("config", {"soldados_iniciais": RECURSOS_INICIAIS["soldados"]})
    if soldados_iniciais is None:
        soldados_iniciais = config.get("soldados_iniciais", RECURSOS_INICIAIS["soldados"])
    soldados_iniciais = soldados_iniciais_validos(soldados_iniciais) or RECURSOS_INICIAIS["soldados"]
    sala["na_partida"] = list(participantes)
    sala["dono"] = {tid: None for tid in MAPA}
    sala["defesa_neutra"] = {tid: t["defesa"] for tid, t in MAPA.items()}
    sala["guarnicao"] = {}
    sala["bases"] = {}
    for i, t in enumerate(participantes):
        j = jogadores[t]
        j["recursos"] = dict(RECURSOS_INICIAIS, soldados=soldados_iniciais)
        j["vivo"] = True
        j["cor"] = CORES[i % len(CORES)]
    inicios = _sortear_inicios(sala, len(participantes))
    for t, tid in zip(participantes, inicios):
        sala["dono"][tid] = t
        # O exército inicial começa guardando o território sorteado, que é a base.
        sala["guarnicao"][tid] = jogadores[t]["recursos"]["soldados"]
        jogadores[t]["inicio"] = tid
        sala["bases"][t] = tid
    sala["pergaminho"] = _sortear_pergaminho(sala, inicios)
    sala["fase"] = FASE_ORDENS
    sala["turno"] = 1
    sala["ordens"] = {}
    sala["espioes"] = {}
    sala["relatorio"] = None
    sala["vencedor"] = None
    sala["placar"] = None
    sala["aviso"] = None
    preparar_vikings(sala)
    _ordens_dos_robos(sala)


def _tirar_da_partida(sala: dict, token: str) -> None:
    if token not in sala["na_partida"]:
        return
    eventos: list[str] = []
    _eliminar(sala, token, "saiu da partida", eventos)
    sala["ordens"].pop(token, None)
    if sala["fase"] == FASE_ORDENS:
        vivos = _vivos(sala)
        humanos = [t for t in vivos if not sala["jogadores"][t].get("bot")]
        if len(vivos) <= 1 or not humanos:
            _encerrar(sala, vivos)
            return
        _resolver_se_pronto(sala)


# ------------------------------------------------------------ transmissão


def _ordem_publica(sala: dict, ordem: dict | None) -> dict | None:
    if not ordem:
        return None
    return {
        "compras": ordem["compras"],
        "defesa": ordem["defesa"],
        "ataques": [
            {"alvo": a["alvo"], "nome_alvo": MAPA[a["alvo"]]["nome"], "soldados": a["soldados"]}
            for a in ordem["ataques"]
        ],
    }


def _estado_para(sala: dict, token: str) -> dict:
    jogadores = sala["jogadores"]
    eu = jogadores.get(token)
    anfitriao = _anfitriao(sala)
    ids = {t: j["id"] for t, j in jogadores.items()}
    em_jogo = sala["fase"] != FASE_LOBBY
    # Base só conta enquanto o dono está vivo.
    bases_vivas = {
        tid: ids[t] for t, tid in sala.get("bases", {}).items()
        if t in jogadores and jogadores[t].get("vivo") and t in sala["na_partida"]
    } if em_jogo else {}
    lista = []
    for t, j in jogadores.items():
        na_partida = t in sala["na_partida"] and em_jogo
        lista.append({
            "id": j["id"],
            "nome": j["nome"],
            "bot": bool(j.get("bot")),
            "online": _online(j),
            "anfitriao": t == anfitriao,
            "na_partida": na_partida,
            "cor": j.get("cor") if na_partida else None,
            "vivo": j.get("vivo") if na_partida else None,
            "medalhas": medalhas_de(sala, t) if na_partida else 0,
            "multiplicador": multiplicador_de_medalhas(medalhas_de(sala, t)) if na_partida else 1,
            "recursos": j.get("recursos") if na_partida else None,
            "territorios": len(_territorios_de(sala, t)) if na_partida else 0,
            "base": base_de(sala, t) if na_partida else None,
            "pronto": t in sala["ordens"],
        })
    mapa = []
    if em_jogo:
        for tid, t in MAPA.items():
            dono = sala["dono"].get(tid)
            mapa.append({
                "id": tid,
                "dono": ids.get(dono) if dono else None,
                "defesa": sala["defesa_neutra"].get(tid, t["defesa"]) if dono is None else None,
                "guarnicao": sala["guarnicao"].get(tid, 0) if dono else None,
                "base": bases_vivas.get(tid),
                "pergaminho": tid == sala.get("pergaminho"),
            })
    espionados = []
    for alvo in sorted(sala["espioes"].get(token, ()), key=lambda x: ids.get(x, 0)):
        if alvo in jogadores:
            espionados.append({
                "id": ids[alvo],
                "nome": jogadores[alvo]["nome"],
                "ordem": _ordem_publica(sala, sala["ordens"].get(alvo)),
            })
    no_jogo = token in sala["na_partida"] and em_jogo and bool(eu and eu.get("vivo"))
    return {
        "sala": sala["codigo"],
        "fase": sala["fase"],
        "turno": sala["turno"],
        "turnos_maximos": TURNOS_MAXIMOS,
        "vikings": [
            {"dono": ids.get(r["token"]), "origem": r["origem"], "alvo": r["alvo"], "vikings": r["vikings"]}
            for r in sala["vikings"]
        ] if sala["fase"] == FASE_ORDENS else [],
        "vikings_a_partir_do_turno": VIKINGS_A_PARTIR_DO_TURNO,
        "meu_id": eu["id"] if eu else None,
        "sou_anfitriao": token == anfitriao,
        "no_jogo": no_jogo,
        "minha_ordem": _ordem_publica(sala, sala["ordens"].get(token)),
        "meus_alvos": alvos_possiveis(sala, token) if no_jogo else [],
        "minha_reserva": reserva_de(sala, token) if no_jogo else 0,
        "espionados": espionados,
        "jogadores": lista,
        "mapa": mapa,
        "relatorio": sala["relatorio"],
        "vencedor": sala["vencedor"],
        "placar": sala["placar"],
        "aviso": sala["aviso"],
        "maximo_jogadores": MAXIMO_JOGADORES,
        "config": dict(sala.get("config") or {"soldados_iniciais": RECURSOS_INICIAIS["soldados"]}),
        "soldados_iniciais_min": SOLDADOS_INICIAIS_MIN,
        "soldados_iniciais_max": SOLDADOS_INICIAIS_MAX,
        "pergaminho": sala.get("pergaminho") if em_jogo else None,
        # guerreiros que cada território de guerreiros rende no fim deste turno
        "producao_soldados": max(1, sala["turno"]) if em_jogo else None,
        "precos": dict(PRECOS),
    }


def mapa_publico() -> list[dict]:
    return [
        {k: t[k] for k in ("id", "nome", "tipo", "producao", "medalha", "defesa", "vizinhos", "mar")}
        | ({"q": t["q"], "r": t["r"]} if t["tipo"] == "terra" else {})
        for t in MAPA.values()
    ]


def _transmitir(codigo: str) -> None:
    sala = ilha_salas.get(codigo)
    if not sala:
        return
    sala["atualizado_em"] = time.time()
    for token, jogador in sala["jogadores"].items():
        if jogador.get("bot"):
            continue
        estado = _estado_para(sala, token)
        for sid in list(jogador["sids"]):
            emit("estado", estado, to=sid, namespace=ILHA_NAMESPACE)


def _erro(mensagem: str) -> None:
    emit("erro", {"mensagem": mensagem})


def _limpar_salas_abandonadas(agora: float) -> None:
    for codigo, sala in list(ilha_salas.items()):
        vazia = not any(j["sids"] for j in sala["jogadores"].values())
        if vazia and agora - sala["atualizado_em"] > SALA_ABANDONADA_SEGUNDOS:
            ilha_salas.pop(codigo, None)


def _sessao_atual():
    sessao = ilha_sessoes.get(request.sid)
    if not sessao:
        return None
    codigo, token = sessao
    sala = ilha_salas.get(codigo)
    if not sala or token not in sala["jogadores"]:
        return None
    return sala, token, sala["jogadores"][token]


# ---------------------------------------------------------------- handlers


def ilha_connect():
    codigo = _sanitizar_sala(request.args.get("sala"))
    token = _sanitizar_token(request.args.get("jogador")) or secrets.token_hex(12)
    with _trava:
        _limpar_salas_abandonadas(time.time())
        sala = ilha_salas.get(codigo)
        if sala is None:
            sala = ilha_salas[codigo] = _nova_sala(codigo)
        jogador = sala["jogadores"].get(token)
        if jogador is None:
            numero = sala["proximo_id"]
            sala["proximo_id"] += 1
            jogador = sala["jogadores"][token] = {
                "id": numero,
                "nome": _sanitizar_nome(request.args.get("nome"), f"Reino {numero}"),
                "sids": set(),
                "vivo": False,
            }
        jogador["sids"].add(request.sid)
        ilha_sessoes[request.sid] = (codigo, token)
        join_room(codigo)
        emit("mapa", {"territorios": mapa_publico()})
        _transmitir(codigo)


def ilha_disconnect():
    with _trava:
        sessao = ilha_sessoes.pop(request.sid, None)
        if not sessao:
            return
        codigo, token = sessao
        leave_room(codigo)
        sala = ilha_salas.get(codigo)
        if not sala or token not in sala["jogadores"]:
            return
        jogador = sala["jogadores"][token]
        jogador["sids"].discard(request.sid)
        if not jogador["sids"] and token not in sala["na_partida"]:
            sala["jogadores"].pop(token, None)
        if not any(j["sids"] for j in sala["jogadores"].values()):
            # Sem humanos conectados, os robôs não ficam ocupando a sala.
            for t in [t for t, j in sala["jogadores"].items() if j.get("bot") and t not in sala["na_partida"]]:
                sala["jogadores"].pop(t, None)
        _transmitir(codigo)


def ilha_nome(data):
    with _trava:
        atual = _sessao_atual()
        if not atual or not isinstance(data, dict):
            return
        sala, _token, jogador = atual
        jogador["nome"] = _sanitizar_nome(data.get("nome"), jogador["nome"])
        _transmitir(sala["codigo"])


def ilha_robo(data=None):
    """O anfitrião põe ou tira um robô da sala (para testar ou completar a mesa)."""
    with _trava:
        atual = _sessao_atual()
        if not atual:
            return
        sala, token, _jogador = atual
        if token != _anfitriao(sala):
            return _erro("Só o anfitrião mexe nos robôs.")
        if sala["fase"] == FASE_ORDENS:
            return _erro("Espere a partida acabar para mexer nos robôs.")
        acao = (data or {}).get("acao") if isinstance(data, dict) else None
        if acao == "tirar":
            robos = [t for t, j in sala["jogadores"].items() if j.get("bot")]
            if robos:
                sala["jogadores"].pop(robos[-1], None)
                if robos[-1] in sala["na_partida"]:
                    sala["na_partida"].remove(robos[-1])
        else:
            if len(sala["jogadores"]) >= MAXIMO_JOGADORES:
                return _erro(f"A ilha comporta no máximo {MAXIMO_JOGADORES} reinos.")
            n = sala["proximo_bot"]
            sala["proximo_bot"] += 1
            numero = sala["proximo_id"]
            sala["proximo_id"] += 1
            sala["jogadores"][f"bot-{n}"] = {
                "id": numero, "nome": f"Robô {n}", "sids": set(), "bot": True, "vivo": False,
            }
        _transmitir(sala["codigo"])


def ilha_config(data):
    """O anfitrião ajusta as regras da próxima partida (guerreiros iniciais)."""
    with _trava:
        atual = _sessao_atual()
        if not atual or not isinstance(data, dict):
            return
        sala, token, _jogador = atual
        if token != _anfitriao(sala):
            return _erro("Só o anfitrião muda as regras da partida.")
        if sala["fase"] == FASE_ORDENS:
            return _erro("Espere a partida acabar para mudar as regras.")
        n = soldados_iniciais_validos(data.get("soldados_iniciais"))
        if n is None:
            return _erro(f"Escolha de {SOLDADOS_INICIAIS_MIN} a {SOLDADOS_INICIAIS_MAX} guerreiros iniciais.")
        sala.setdefault("config", {})["soldados_iniciais"] = n
        _transmitir(sala["codigo"])


def ilha_iniciar(data=None):
    with _trava:
        atual = _sessao_atual()
        if not atual:
            return
        sala, token, _jogador = atual
        if sala["fase"] == FASE_ORDENS:
            return _erro("Já há uma partida em andamento.")
        if token != _anfitriao(sala):
            return _erro("Só o anfitrião começa a partida.")
        if isinstance(data, dict) and "soldados_iniciais" in data:
            n = soldados_iniciais_validos(data.get("soldados_iniciais"))
            if n is None:
                return _erro(f"Escolha de {SOLDADOS_INICIAIS_MIN} a {SOLDADOS_INICIAIS_MAX} guerreiros iniciais.")
            sala.setdefault("config", {})["soldados_iniciais"] = n
        for t, j in list(sala["jogadores"].items()):
            if not _online(j):
                sala["jogadores"].pop(t, None)
        participantes = list(sala["jogadores"].keys())[:MAXIMO_JOGADORES]
        if len(participantes) < 2:
            return _erro("São necessários pelo menos dois reinos (chame alguém ou ponha um robô).")
        iniciar_partida(sala, participantes)
        _transmitir(sala["codigo"])


def ilha_ordem(data):
    with _trava:
        atual = _sessao_atual()
        if not atual:
            return
        sala, token, jogador = atual
        if sala["fase"] != FASE_ORDENS or token not in _vivos(sala):
            return _erro("Agora não é hora de dar ordens.")
        if token in sala["ordens"]:
            return _erro("Sua ordem deste turno já foi confirmada.")
        ordem, erro = validar_ordem(sala, token, data)
        if erro:
            return _erro(erro)
        sala["ordens"][token] = ordem
        _resolver_se_pronto(sala)
        _transmitir(sala["codigo"])


def ilha_espiar(data):
    with _trava:
        atual = _sessao_atual()
        if not atual or not isinstance(data, dict):
            return
        sala, token, jogador = atual
        if sala["fase"] != FASE_ORDENS or token not in _vivos(sala):
            return _erro("Agora não é hora de espiar.")
        if token in sala["ordens"]:
            return _erro("Você já confirmou sua ordem; espiar não adianta mais.")
        alvo_id = _inteiro(data.get("alvo"))
        alvo = next((t for t in _vivos(sala) if sala["jogadores"][t]["id"] == alvo_id), None)
        if alvo is None or alvo == token:
            return _erro("Escolha outro reino para espiar.")
        espiados = sala["espioes"].setdefault(token, set())
        if alvo in espiados:
            return _erro("Você já está espiando esse reino.")
        if jogador["recursos"].get("saber", 0) < CUSTO_ESPIAR:
            return _erro("Você precisa do pergaminho do espião para espiar. Há um só na ilha: conquiste o território 📜.")
        jogador["recursos"]["saber"] -= CUSTO_ESPIAR
        espiados.add(alvo)
        _transmitir(sala["codigo"])


def ilha_remover_ausentes(_data=None):
    with _trava:
        atual = _sessao_atual()
        if not atual:
            return
        sala, token, _jogador = atual
        if token != _anfitriao(sala):
            return _erro("Só o anfitrião pode tirar reinos ausentes.")
        ausentes = [t for t in sala["na_partida"] if not _online(sala["jogadores"][t])]
        for t in ausentes:
            _tirar_da_partida(sala, t)
            sala["jogadores"].pop(t, None)
            sala["na_partida"].remove(t)
        _transmitir(sala["codigo"])


def ilha_sair(_data=None):
    with _trava:
        atual = _sessao_atual()
        if not atual:
            return
        sala, token, _jogador = atual
        _tirar_da_partida(sala, token)
        _transmitir(sala["codigo"])


def registrar_handlers_ilha(socketio) -> None:
    ns = ILHA_NAMESPACE
    socketio.on("connect", namespace=ns)(ilha_connect)
    socketio.on("disconnect", namespace=ns)(ilha_disconnect)
    socketio.on("nome", namespace=ns)(ilha_nome)
    socketio.on("robo", namespace=ns)(ilha_robo)
    socketio.on("config", namespace=ns)(ilha_config)
    socketio.on("iniciar", namespace=ns)(ilha_iniciar)
    socketio.on("ordem", namespace=ns)(ilha_ordem)
    socketio.on("espiar", namespace=ns)(ilha_espiar)
    socketio.on("remover_ausentes", namespace=ns)(ilha_remover_ausentes)
    socketio.on("sair", namespace=ns)(ilha_sair)

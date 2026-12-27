"""Desafio dos Palitos 2 (palitinho / porrinha) online, via Socket.IO.

Regras pedidas:

- quantos jogadores quiserem na mesma sala; cada um começa com 2 palitos
  (com 5 as partidas ficavam longas demais e quase nunca terminavam);
- a cada rodada, cada jogador esconde de 0 até 2 palitos na mão (nunca mais
  do que ainda tem: com 1 palito, esconde 0 ou 1) e depois dá um palpite
  para a soma de todas as mãos;
- os palpites saem em vez, um de cada vez, e não podem se repetir (regra
  clássica: sem isso todo mundo copiaria o palpite do anterior);
- quem acerta a soma perde um palito; o primeiro a chegar a 0 vence.

Este módulo usa um namespace próprio (``/palitinho``), separado do Desafio de
Palitos (Nim, namespace padrão) e da Sala a Dois (``/chamada``), para que um
jogo nunca interfira no outro.

As mãos escondidas ficam só no servidor: cada jogador recebe um estado próprio
em que aparece apenas a sua mão, até a revelação no fim da rodada.

Cada navegador manda um identificador próprio (``jogador``) guardado no
aparelho. Assim, quem perde a conexão (tela do celular apagou, troca de rede)
volta para o mesmo lugar na partida, com os mesmos palitos.
"""

from __future__ import annotations

import secrets
import threading
import time
from typing import Dict

from flask import request
from flask_socketio import emit, join_room, leave_room

PALITINHO_NAMESPACE = "/palitinho"
PALITOS_INICIAIS = 2
MAXIMO_NA_MAO = 2
TAMANHO_MAXIMO_NOME = 24
# Salas sem ninguém conectado são descartadas depois deste tempo.
SALA_ABANDONADA_SEGUNDOS = 2 * 60 * 60

FASE_LOBBY = "lobby"
FASE_ESCONDER = "esconder"
FASE_PALPITES = "palpites"
FASE_FIM = "fim"

# gthread roda vários handlers ao mesmo tempo; todo acesso ao estado passa
# por esta trava.
_trava = threading.RLock()

palitinho_salas: Dict[str, dict] = {}
# sid -> (sala, token do jogador)
palitinho_sessoes: Dict[str, tuple[str, str]] = {}


def _nova_sala(codigo: str) -> dict:
    return {
        "codigo": codigo,
        "fase": FASE_LOBBY,
        # token -> dados do jogador; a ordem de inserção é a ordem da mesa.
        "jogadores": {},
        "proximo_id": 1,
        # tokens de quem está na partida em andamento, na ordem da mesa
        "na_partida": [],
        "rodada": 0,
        "quem_comeca": 0,
        "maos": {},
        "palpites": {},
        "ordem_palpites": [],
        "ultima_rodada": None,
        "vencedor": None,
        "aviso": None,
        "atualizado_em": time.time(),
    }


def _sanitizar_sala(valor) -> str:
    texto = str(valor or "").strip()
    limpo = "".join(ch for ch in texto if ch.isalnum() or ch in {"_", "-"})
    return limpo[:32].upper() or "PALITINHO"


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
    return bool(jogador["sids"])


def _anfitriao(sala: dict) -> str | None:
    """O primeiro jogador conectado na ordem da mesa conduz a sala."""
    for token, jogador in sala["jogadores"].items():
        if _online(jogador):
            return token
    return None


def _total_em_jogo(sala: dict) -> int:
    return sum(sala["jogadores"][t]["palitos"] for t in sala["na_partida"])


def _proximo_palpite(sala: dict) -> str | None:
    if sala["fase"] != FASE_PALPITES:
        return None
    for token in sala["ordem_palpites"]:
        if token not in sala["palpites"]:
            return token
    return None


def _iniciar_rodada(sala: dict) -> None:
    sala["rodada"] += 1
    sala["fase"] = FASE_ESCONDER
    sala["maos"] = {}
    sala["palpites"] = {}
    participantes = sala["na_partida"]
    inicio = sala["quem_comeca"] % len(participantes)
    sala["quem_comeca"] = inicio
    sala["ordem_palpites"] = participantes[inicio:] + participantes[:inicio]


def _resolver_rodada(sala: dict) -> None:
    jogadores = sala["jogadores"]
    soma = sum(sala["maos"].get(t, 0) for t in sala["na_partida"])
    acertou = next(
        (t for t in sala["ordem_palpites"] if sala["palpites"].get(t) == soma),
        None,
    )
    if acertou:
        jogadores[acertou]["palitos"] -= 1

    sala["ultima_rodada"] = {
        "rodada": sala["rodada"],
        "soma": soma,
        "acertou": jogadores[acertou]["id"] if acertou else None,
        "jogadas": [
            {
                "id": jogadores[t]["id"],
                "nome": jogadores[t]["nome"],
                "mao": sala["maos"].get(t, 0),
                "palpite": sala["palpites"].get(t),
            }
            for t in sala["ordem_palpites"]
        ],
    }

    if acertou and jogadores[acertou]["palitos"] <= 0:
        sala["fase"] = FASE_FIM
        sala["vencedor"] = jogadores[acertou]["id"]
        sala["maos"] = {}
        sala["palpites"] = {}
        sala["ordem_palpites"] = []
        return

    # Quem começa os palpites gira a cada rodada.
    sala["quem_comeca"] = (sala["quem_comeca"] + 1) % len(sala["na_partida"])
    _iniciar_rodada(sala)


def _avancar_se_pronto(sala: dict) -> None:
    if sala["fase"] == FASE_ESCONDER and all(t in sala["maos"] for t in sala["na_partida"]):
        sala["fase"] = FASE_PALPITES
    if sala["fase"] == FASE_PALPITES and _proximo_palpite(sala) is None:
        _resolver_rodada(sala)


def _tirar_da_partida(sala: dict, token: str) -> None:
    if token not in sala["na_partida"]:
        return
    posicao = sala["na_partida"].index(token)
    sala["na_partida"].remove(token)
    sala["maos"].pop(token, None)
    sala["palpites"].pop(token, None)
    if token in sala["ordem_palpites"]:
        sala["ordem_palpites"].remove(token)
    if posicao < sala["quem_comeca"]:
        sala["quem_comeca"] -= 1

    if sala["fase"] in {FASE_ESCONDER, FASE_PALPITES} and len(sala["na_partida"]) < 2:
        sala["fase"] = FASE_LOBBY
        sala["na_partida"] = []
        sala["maos"] = {}
        sala["palpites"] = {}
        sala["ordem_palpites"] = []
        sala["aviso"] = "A partida foi encerrada: ficaram menos de dois jogadores."
        return
    if sala["na_partida"]:
        sala["quem_comeca"] %= len(sala["na_partida"])
    # Quem saiu podia ser o último que faltava esconder ou dar palpite.
    _avancar_se_pronto(sala)


def _estado_para(sala: dict, token: str) -> dict:
    jogadores = sala["jogadores"]
    eu = jogadores.get(token)
    anfitriao = _anfitriao(sala)
    da_vez = _proximo_palpite(sala)
    ids = {t: j["id"] for t, j in jogadores.items()}
    lista = []
    for t, j in jogadores.items():
        na_partida = t in sala["na_partida"]
        lista.append(
            {
                "id": j["id"],
                "nome": j["nome"],
                "palitos": j["palitos"] if na_partida or sala["fase"] == FASE_FIM else None,
                "online": _online(j),
                "na_partida": na_partida,
                "escondeu": t in sala["maos"],
                "palpite": sala["palpites"].get(t),
                "anfitriao": t == anfitriao,
            }
        )
    return {
        "sala": sala["codigo"],
        "fase": sala["fase"],
        "rodada": sala["rodada"],
        "meu_id": eu["id"] if eu else None,
        "sou_anfitriao": token == anfitriao,
        "na_partida": token in sala["na_partida"],
        "minha_mao": sala["maos"].get(token),
        "meus_palitos": eu["palitos"] if eu and token in sala["na_partida"] else None,
        "maximo_na_mao": min(MAXIMO_NA_MAO, eu["palitos"]) if eu and token in sala["na_partida"] else 0,
        "total_em_jogo": _total_em_jogo(sala),
        "da_vez": ids.get(da_vez) if da_vez else None,
        "ordem_palpites": [ids[t] for t in sala["ordem_palpites"]],
        "jogadores": lista,
        "ultima_rodada": sala["ultima_rodada"],
        "vencedor": sala["vencedor"],
        "aviso": sala["aviso"],
        "palitos_iniciais": PALITOS_INICIAIS,
    }


def _transmitir(codigo: str) -> None:
    """Manda a cada conexão da sala o seu próprio estado (com a própria mão)."""
    sala = palitinho_salas.get(codigo)
    if not sala:
        return
    sala["atualizado_em"] = time.time()
    # O emit pode detectar um ping vencido e chamar disconnect na mesma
    # thread, mesmo com o RLock. Percorra uma cópia e use o estado atual
    # a cada envio para não sobrescrever a atualização da desconexão.
    for token, jogador in list(sala["jogadores"].items()):
        for sid in list(jogador["sids"]):
            emit("estado", _estado_para(sala, token), to=sid, namespace=PALITINHO_NAMESPACE)


def _erro(mensagem: str) -> None:
    emit("erro", {"mensagem": mensagem})


def _limpar_salas_abandonadas(agora: float) -> None:
    for codigo, sala in list(palitinho_salas.items()):
        vazia = not any(_online(j) for j in sala["jogadores"].values())
        if vazia and agora - sala["atualizado_em"] > SALA_ABANDONADA_SEGUNDOS:
            palitinho_salas.pop(codigo, None)


def _sessao_atual() -> tuple[dict, str, dict] | None:
    sessao = palitinho_sessoes.get(request.sid)
    if not sessao:
        return None
    codigo, token = sessao
    sala = palitinho_salas.get(codigo)
    if not sala or token not in sala["jogadores"]:
        return None
    return sala, token, sala["jogadores"][token]


# ---------------------------------------------------------------- handlers


def palitinho_connect():
    codigo = _sanitizar_sala(request.args.get("sala"))
    token = _sanitizar_token(request.args.get("jogador")) or secrets.token_hex(12)
    with _trava:
        agora = time.time()
        _limpar_salas_abandonadas(agora)
        sala = palitinho_salas.get(codigo)
        if sala is None:
            sala = palitinho_salas[codigo] = _nova_sala(codigo)
        jogador = sala["jogadores"].get(token)
        if jogador is None:
            numero = sala["proximo_id"]
            sala["proximo_id"] += 1
            jogador = sala["jogadores"][token] = {
                "id": numero,
                "nome": _sanitizar_nome(request.args.get("nome"), f"Jogador {numero}"),
                "palitos": PALITOS_INICIAIS,
                "sids": set(),
            }
        jogador["sids"].add(request.sid)
        palitinho_sessoes[request.sid] = (codigo, token)
        join_room(codigo)
        _transmitir(codigo)


def palitinho_disconnect(_motivo=None):
    with _trava:
        sessao = palitinho_sessoes.pop(request.sid, None)
        if not sessao:
            return
        codigo, token = sessao
        leave_room(codigo)
        sala = palitinho_salas.get(codigo)
        if not sala or token not in sala["jogadores"]:
            return
        jogador = sala["jogadores"][token]
        jogador["sids"].discard(request.sid)
        # Fora de uma partida não há lugar a guardar. Na partida, o lugar fica
        # reservado para a pessoa voltar; o anfitrião pode tirar ausentes.
        if not jogador["sids"] and token not in sala["na_partida"]:
            sala["jogadores"].pop(token, None)
        _transmitir(codigo)


def palitinho_nome(data):
    with _trava:
        atual = _sessao_atual()
        if not atual or not isinstance(data, dict):
            return
        sala, _token, jogador = atual
        jogador["nome"] = _sanitizar_nome(data.get("nome"), jogador["nome"])
        if sala["ultima_rodada"]:
            for jogada in sala["ultima_rodada"]["jogadas"]:
                if jogada["id"] == jogador["id"]:
                    jogada["nome"] = jogador["nome"]
        _transmitir(sala["codigo"])


def palitinho_iniciar(_data=None):
    with _trava:
        atual = _sessao_atual()
        if not atual:
            return
        sala, token, _jogador = atual
        if sala["fase"] not in {FASE_LOBBY, FASE_FIM}:
            return _erro("Já há uma partida em andamento.")
        if token != _anfitriao(sala):
            return _erro("Só o anfitrião da sala começa a partida.")
        # Quem saiu enquanto a partida anterior acontecia não volta à mesa.
        for t, j in list(sala["jogadores"].items()):
            if not _online(j):
                sala["jogadores"].pop(t, None)
        participantes = list(sala["jogadores"].keys())
        if len(participantes) < 2:
            return _erro("São necessários pelo menos dois jogadores.")
        for t in participantes:
            sala["jogadores"][t]["palitos"] = PALITOS_INICIAIS
        sala["na_partida"] = participantes
        sala["rodada"] = 0
        sala["quem_comeca"] = 0
        sala["ultima_rodada"] = None
        sala["vencedor"] = None
        sala["aviso"] = None
        _iniciar_rodada(sala)
        _transmitir(sala["codigo"])


def palitinho_esconder(data):
    with _trava:
        atual = _sessao_atual()
        if not atual or not isinstance(data, dict):
            return
        sala, token, jogador = atual
        if sala["fase"] != FASE_ESCONDER or token not in sala["na_partida"]:
            return _erro("Agora não é hora de esconder palitos.")
        if token in sala["maos"]:
            return _erro("Você já escondeu seus palitos nesta rodada.")
        quantidade = _inteiro(data.get("quantidade"))
        maximo = min(MAXIMO_NA_MAO, jogador["palitos"])
        if quantidade is None or not 0 <= quantidade <= maximo:
            return _erro(f"Escolha de 0 a {maximo} palitos.")
        sala["maos"][token] = quantidade
        _avancar_se_pronto(sala)
        _transmitir(sala["codigo"])


def palitinho_palpite(data):
    with _trava:
        atual = _sessao_atual()
        if not atual or not isinstance(data, dict):
            return
        sala, token, _jogador = atual
        if sala["fase"] != FASE_PALPITES or token not in sala["na_partida"]:
            return _erro("Agora não é hora de palpites.")
        if _proximo_palpite(sala) != token:
            return _erro("Espere a sua vez de dar o palpite.")
        palpite = _inteiro(data.get("palpite"))
        total = _total_em_jogo(sala)
        if palpite is None or not 0 <= palpite <= total:
            return _erro(f"O palpite vai de 0 a {total}.")
        if palpite in sala["palpites"].values():
            return _erro(f"Alguém já disse {palpite}. Escolha outro número.")
        sala["palpites"][token] = palpite
        _avancar_se_pronto(sala)
        _transmitir(sala["codigo"])


def palitinho_remover_ausentes(_data=None):
    with _trava:
        atual = _sessao_atual()
        if not atual:
            return
        sala, token, _jogador = atual
        if token != _anfitriao(sala):
            return _erro("Só o anfitrião pode tirar jogadores ausentes.")
        ausentes = [t for t in sala["na_partida"] if not _online(sala["jogadores"][t])]
        for t in ausentes:
            _tirar_da_partida(sala, t)
            sala["jogadores"].pop(t, None)
        _transmitir(sala["codigo"])


def palitinho_sair(_data=None):
    """Desiste da partida em andamento e fica assistindo."""
    with _trava:
        atual = _sessao_atual()
        if not atual:
            return
        sala, token, _jogador = atual
        _tirar_da_partida(sala, token)
        _transmitir(sala["codigo"])


def registrar_handlers_palitinho(socketio) -> None:
    ns = PALITINHO_NAMESPACE
    socketio.on("connect", namespace=ns)(palitinho_connect)
    socketio.on("disconnect", namespace=ns)(palitinho_disconnect)
    socketio.on("nome", namespace=ns)(palitinho_nome)
    socketio.on("iniciar", namespace=ns)(palitinho_iniciar)
    socketio.on("esconder", namespace=ns)(palitinho_esconder)
    socketio.on("palpite", namespace=ns)(palitinho_palpite)
    socketio.on("remover_ausentes", namespace=ns)(palitinho_remover_ausentes)
    socketio.on("sair", namespace=ns)(palitinho_sair)

"""Desafio dos Palitos 2 (palitinho online, jogadores ilimitados).

Trava as regras pedidas: 5 palitos por jogador, mão de 0 a 5 (até os palitos
que restam), palpite para a soma, quem acerta perde um palito e o primeiro a
zerar vence. Trava também que a mão de um jogador nunca vaza para os outros
antes da revelação e que o jogo não interfere no Nim (namespace próprio).
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import (  # noqa: E402
    PALITINHO_NAMESPACE,
    app as flask_app,
    palitinho_salas,
    palitinho_sessoes,
    socketio,
)

NS = PALITINHO_NAMESPACE


@pytest.fixture
def app():
    flask_app.config.update(TESTING=True)
    palitinho_salas.clear()
    palitinho_sessoes.clear()
    yield flask_app
    palitinho_salas.clear()
    palitinho_sessoes.clear()


def _entrar(app, sala, token, nome=None):
    query = f"sala={sala}&jogador={token}"
    if nome:
        query += f"&nome={nome}"
    cliente = socketio.test_client(app, namespace=NS, query_string=query)
    assert cliente.is_connected(NS)
    return cliente


def _ultimo(cliente, nome="estado"):
    eventos = [e for e in cliente.get_received(NS) if e["name"] == nome]
    return eventos[-1]["args"][0] if eventos else None


def _mesa(app, n, sala="MESA"):
    clientes = [_entrar(app, sala, f"tok{i}", f"J{i}") for i in range(n)]
    for c in clientes:
        c.get_received(NS)
    return clientes


def _rodada(clientes, maos, palpites):
    """Todos escondem; depois cada um palpita na ordem da rodada."""
    for c, m in zip(clientes, maos):
        c.emit("esconder", {"quantidade": m}, namespace=NS)
    estado = _ultimo(clientes[0])
    por_id = {i + 1: c for i, c in enumerate(clientes)}
    for jid in estado["ordem_palpites"]:
        por_id[jid].emit("palpite", {"palpite": palpites[jid - 1]}, namespace=NS)
    return _ultimo(clientes[0])


def test_arcade_mostra_o_desafio_dos_palitos_2(app):
    client = app.test_client()
    arcade = client.get("/surpresa").get_data(as_text=True)
    assert 'href="/surpresa/palitinho.html"' in arcade
    assert "Desafio dos Palitos 2" in arcade
    # O primeiro desafio continua lá.
    assert 'href="/surpresa/desafio.html"' in arcade

    pagina = client.get("/surpresa/palitinho.html")
    script = client.get("/surpresa/palitinho.js")
    assert pagina.status_code == 200 and script.status_code == 200
    assert pagina.headers["Cache-Control"] == "no-cache, no-store, must-revalidate"
    assert 'src="/surpresa/socket.io.min.js"' in pagina.get_data(as_text=True)
    assert '"/palitinho"' in script.get_data(as_text=True)


def test_muitos_jogadores_e_partida_com_5_palitos(app):
    clientes = _mesa(app, 7)
    try:
        clientes[0].emit("iniciar", namespace=NS)
        estado = _ultimo(clientes[3])
        assert estado["fase"] == "esconder"
        assert len([p for p in estado["jogadores"] if p["na_partida"]]) == 7
        assert all(p["palitos"] == 5 for p in estado["jogadores"])
        assert estado["total_em_jogo"] == 35
        assert estado["maximo_na_mao"] == 5
    finally:
        for c in clientes:
            c.disconnect(NS)


def test_so_anfitriao_inicia_e_precisa_de_dois(app):
    sozinho = _entrar(app, "SOLO", "a")
    try:
        sozinho.get_received(NS)
        sozinho.emit("iniciar", namespace=NS)
        assert "dois jogadores" in _ultimo(sozinho, "erro")["mensagem"]

        outro = _entrar(app, "SOLO", "b")
        outro.get_received(NS)
        outro.emit("iniciar", namespace=NS)
        assert "anfitrião" in _ultimo(outro, "erro")["mensagem"]
        assert palitinho_salas["SOLO"]["fase"] == "lobby"
        outro.disconnect(NS)
    finally:
        sozinho.disconnect(NS)


def test_mao_escondida_nao_vaza_e_limites(app):
    a, b, c = _mesa(app, 3)
    try:
        a.emit("iniciar", namespace=NS)
        a.emit("esconder", {"quantidade": 6}, namespace=NS)
        assert "0 a 5" in _ultimo(a, "erro")["mensagem"]
        a.emit("esconder", {"quantidade": 4}, namespace=NS)
        visto_por_b = _ultimo(b)
        assert visto_por_b["minha_mao"] is None
        assert 4 not in [p.get("mao") for p in visto_por_b["jogadores"]]
        assert "maos" not in visto_por_b
        jogador_a = next(p for p in visto_por_b["jogadores"] if p["id"] == 1)
        assert jogador_a["escondeu"] is True
        assert _ultimo(a)["minha_mao"] == 4
        # Não dá para trocar a mão depois de esconder.
        a.emit("esconder", {"quantidade": 1}, namespace=NS)
        assert palitinho_salas["MESA"]["maos"]["tok0"] == 4
    finally:
        for cl in (a, b, c):
            cl.disconnect(NS)


def test_palpites_em_vez_sem_repetir_e_acerto_perde_palito(app):
    a, b, c = _mesa(app, 3)
    try:
        a.emit("iniciar", namespace=NS)
        for cl, m in zip((a, b, c), (2, 3, 0)):
            cl.emit("esconder", {"quantidade": m}, namespace=NS)
        estado = _ultimo(a)
        assert estado["fase"] == "palpites"
        assert estado["ordem_palpites"] == [1, 2, 3]
        assert estado["da_vez"] == 1

        # Fora da vez não vale.
        b.emit("palpite", {"palpite": 5}, namespace=NS)
        assert "sua vez" in _ultimo(b, "erro")["mensagem"]

        a.emit("palpite", {"palpite": 7}, namespace=NS)
        # Repetir palpite não vale; acima do total também não.
        b.emit("palpite", {"palpite": 7}, namespace=NS)
        assert "já disse 7" in _ultimo(b, "erro")["mensagem"]
        b.emit("palpite", {"palpite": 16}, namespace=NS)
        assert "0 a 15" in _ultimo(b, "erro")["mensagem"]
        b.emit("palpite", {"palpite": 5}, namespace=NS)
        c.emit("palpite", {"palpite": 4}, namespace=NS)

        estado = _ultimo(c)
        ult = estado["ultima_rodada"]
        assert ult["soma"] == 5
        assert ult["acertou"] == 2
        assert [j["mao"] for j in ult["jogadas"]] == [2, 3, 0]
        palitos = {p["id"]: p["palitos"] for p in estado["jogadores"]}
        assert palitos == {1: 5, 2: 4, 3: 5}
        # Nova rodada, e quem começa os palpites gira.
        assert estado["fase"] == "esconder"
        assert estado["rodada"] == 2
        assert estado["ordem_palpites"] == [2, 3, 1]
        assert estado["total_em_jogo"] == 14
    finally:
        for cl in (a, b, c):
            cl.disconnect(NS)


def test_mao_limitada_aos_palitos_restantes_e_primeiro_a_zerar_vence(app):
    a, b = _mesa(app, 2)
    try:
        a.emit("iniciar", namespace=NS)
        # A sempre acerta: esconde 0, B esconde 0 e A diz 0 quando começa;
        # quando B começa, B diz 1 e A diz 0.
        for rodada in range(5):
            estado = _ultimo(a)
            assert estado["fase"] == "esconder"
            assert estado["maximo_na_mao"] == 5 - rodada
            a.emit("esconder", {"quantidade": 0}, namespace=NS)
            b.emit("esconder", {"quantidade": 0}, namespace=NS)
            ordem = _ultimo(a)["ordem_palpites"]
            for jid in ordem:
                (a if jid == 1 else b).emit("palpite", {"palpite": 0 if jid == 1 else 1}, namespace=NS)
        estado = _ultimo(b)
        assert estado["fase"] == "fim"
        assert estado["vencedor"] == 1
        assert {p["id"]: p["palitos"] for p in estado["jogadores"]} == {1: 0, 2: 5}

        # O anfitrião começa uma nova partida com todos de volta a 5.
        a.emit("iniciar", namespace=NS)
        estado = _ultimo(b)
        assert estado["fase"] == "esconder" and estado["vencedor"] is None
        assert all(p["palitos"] == 5 for p in estado["jogadores"])
    finally:
        a.disconnect(NS)
        b.disconnect(NS)


def test_quem_cai_volta_ao_mesmo_lugar_e_quem_chega_assiste(app):
    a, b = _mesa(app, 2)
    try:
        a.emit("iniciar", namespace=NS)
        _rodada([a, b], [1, 1], [2, 0])  # A acerta (soma 2)
        b.disconnect(NS)
        b = _entrar(app, "MESA", "tok1")
        estado = _ultimo(b)
        assert estado["meu_id"] == 2 and estado["na_partida"] is True
        assert estado["meus_palitos"] == 5

        novato = _entrar(app, "MESA", "tok9", "Novo")
        estado = _ultimo(novato)
        assert estado["na_partida"] is False
        assert estado["fase"] == "esconder"
        novato.emit("esconder", {"quantidade": 1}, namespace=NS)
        assert "não é hora" in _ultimo(novato, "erro")["mensagem"]
        novato.disconnect(NS)
    finally:
        a.disconnect(NS)
        b.disconnect(NS)


def test_anfitriao_tira_ausentes_e_rodada_segue(app):
    a, b, c = _mesa(app, 3)
    try:
        a.emit("iniciar", namespace=NS)
        a.emit("esconder", {"quantidade": 1}, namespace=NS)
        b.emit("esconder", {"quantidade": 2}, namespace=NS)
        c.disconnect(NS)
        b.emit("remover_ausentes", namespace=NS)
        assert "anfitrião" in _ultimo(b, "erro")["mensagem"]
        a.emit("remover_ausentes", namespace=NS)
        estado = _ultimo(a)
        # C saiu e era o único que faltava esconder: a rodada anda.
        assert estado["fase"] == "palpites"
        assert [p["id"] for p in estado["jogadores"]] == [1, 2]
        assert estado["total_em_jogo"] == 10

        b.emit("sair", namespace=NS)
        estado = _ultimo(a)
        assert estado["fase"] == "lobby"
        assert "menos de dois" in estado["aviso"]
    finally:
        a.disconnect(NS)
        b.disconnect(NS)


def test_palitinho_nao_mexe_nas_salas_do_nim(app):
    from app import nim_rooms

    antes = dict(nim_rooms)
    a, b = _mesa(app, 2, sala="NIMX")
    try:
        a.emit("iniciar", namespace=NS)
        assert dict(nim_rooms) == antes
        assert "NIMX" in palitinho_salas
    finally:
        a.disconnect(NS)
        b.disconnect(NS)


def test_cada_um_ve_a_propria_mao_durante_os_palpites(app):
    """Pedido: quem vai dar o palpite precisa lembrar quantos escondeu."""
    a, b = _mesa(app, 2)
    try:
        a.emit("iniciar", namespace=NS)
        a.emit("esconder", {"quantidade": 3}, namespace=NS)
        b.emit("esconder", {"quantidade": 1}, namespace=NS)
        visto_por_a = _ultimo(a)
        visto_por_b = _ultimo(b)
        assert visto_por_a["fase"] == "palpites"
        assert visto_por_a["minha_mao"] == 3
        assert visto_por_b["minha_mao"] == 1
        # Depois de um palpite a mão continua visível para quem espera a vez.
        a.emit("palpite", {"palpite": 2}, namespace=NS)
        assert _ultimo(a)["minha_mao"] == 3
        assert _ultimo(b)["minha_mao"] == 1
    finally:
        a.disconnect(NS)
        b.disconnect(NS)

    client = app.test_client()
    pagina = client.get("/surpresa/palitinho.html").get_data(as_text=True)
    script = client.get("/surpresa/palitinho.js").get_data(as_text=True)
    assert 'id="myHand"' in pagina and "Sua mão" in pagina
    assert "el.myHand" in script and 'e.fase === "palpites"' in script

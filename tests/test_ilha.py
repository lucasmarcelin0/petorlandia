"""Ilha dos Reinos: territórios na ilha, recursos e ordens simultâneas.

Trava as regras da primeira versão: início sorteado, produção por
território, perda de vida com saúde e hospital, conquista com soldados,
ataque pelo mar, espionagem com saber e que a ordem de um reino não vaza
para quem não espiou. Também trava que o jogo entra no arcade sem tirar os
outros desafios.
"""

import os
import random
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import (  # noqa: E402
    ILHA_NAMESPACE,
    app as flask_app,
    ilha_salas,
    ilha_sessoes,
    socketio,
)
import ilha_game as g  # noqa: E402

NS = ILHA_NAMESPACE


@pytest.fixture
def app():
    flask_app.config.update(TESTING=True)
    ilha_salas.clear()
    ilha_sessoes.clear()
    yield flask_app
    ilha_salas.clear()
    ilha_sessoes.clear()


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


def _sala_pronta(n=2):
    """Sala montada direto no estado, com início controlado."""
    sala = g._nova_sala("T")
    sala["rng"] = random.Random(1)
    tokens = []
    for i in range(n):
        t = f"p{i}"
        sala["jogadores"][t] = {"id": i + 1, "nome": f"R{i}", "sids": {"x"}, "vivo": False}
        tokens.append(t)
    g.iniciar_partida(sala, tokens)
    return sala, tokens


def _colocar(sala, token, tid):
    for k, v in list(sala["dono"].items()):
        if v == token:
            sala["dono"][k] = None
    sala["dono"][tid] = token


def test_arcade_mostra_a_ilha_e_mantem_os_outros_desafios(app):
    client = app.test_client()
    arcade = client.get("/surpresa").get_data(as_text=True)
    assert 'href="/surpresa/ilha.html"' in arcade
    assert "Ilha dos Reinos" in arcade
    # Os desafios anteriores continuam lá, e a ilha vem depois do Palitos 2.
    assert 'href="/surpresa/desafio.html"' in arcade
    assert 'href="/surpresa/palitinho.html"' in arcade
    assert arcade.index("/surpresa/palitinho.html") < arcade.index("/surpresa/ilha.html")
    pagina = client.get("/surpresa/ilha.html")
    script = client.get("/surpresa/ilha.js")
    assert pagina.status_code == 200 and script.status_code == 200
    assert pagina.headers["Cache-Control"] == "no-cache, no-store, must-revalidate"


def test_mapa_tem_menos_mares_que_terras_e_coroa_no_centro():
    terras = [t for t in g.MAPA.values() if t["tipo"] == "terra"]
    mares = [t for t in g.MAPA.values() if t["tipo"] == "mar"]
    assert len(mares) < len(terras)
    assert len(g.MAPA[g.COROA]["producao"]) == 4
    # Cada mar banha algumas costas e a vizinhança é sempre de mão dupla.
    for m in mares:
        assert any(g.MAPA[v]["tipo"] == "terra" for v in m["vizinhos"])
    for tid, t in g.MAPA.items():
        for v in t["vizinhos"]:
            assert tid in g.MAPA[v]["vizinhos"]


def test_inicio_sorteado_fora_da_coroa_um_territorio_por_reino():
    sala, tokens = _sala_pronta(4)
    inicios = [sala["jogadores"][t]["inicio"] for t in tokens]
    assert len(set(inicios)) == 4
    assert g.COROA not in inicios
    for t in tokens:
        assert g._territorios_de(sala, t) == [sala["jogadores"][t]["inicio"]]


def test_compra_com_ouro_producao_e_perda_de_vida():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "8")   # produz 1 ouro
    _colocar(sala, b, "9")   # produz 1 saúde
    ja, jb = sala["jogadores"][a], sala["jogadores"][b]
    sala["ordens"][a], erro = g.validar_ordem(sala, a, {"compras": {"soldados": 1}})
    assert erro is None
    sala["ordens"][b] = {"compras": {}, "ataque": None}
    g.resolver_turno(sala)
    # 3 de ouro - 2 do soldado + 1 produzido; a saúde guardada evita perder vida.
    assert ja["recursos"]["ouro"] == 2 and ja["recursos"]["soldados"] == 4
    assert ja["recursos"]["saude"] == 1 and ja["vida"] == g.VIDA_INICIAL
    assert jb["recursos"]["saude"] == 2  # +1 produzido, -1 gasto


def test_sem_saude_perde_vida_e_peste_com_hospital_perde_menos():
    sala, (a, b) = _sala_pronta()
    ja, jb = sala["jogadores"][a], sala["jogadores"][b]
    for j in (ja, jb):
        j["recursos"]["saude"] = 0
    _colocar(sala, a, "8")
    _colocar(sala, b, "19")
    g.resolver_turno(sala)
    assert ja["vida"] == g.VIDA_INICIAL - g.PERDA_POR_TURNO
    sala["turno"] = g.PESTE_A_CADA
    jb["hospital"] = True
    g.resolver_turno(sala)
    assert ja["vida"] == g.VIDA_INICIAL - g.PERDA_POR_TURNO - g.PERDA_NA_PESTE
    assert jb["vida"] == g.VIDA_INICIAL - g.PERDA_POR_TURNO - (g.PERDA_NA_PESTE - g.HOSPITAL_PROTEGE)


def test_ouro_nao_compra_alem_do_que_tem():
    sala, (a, _b) = _sala_pronta()
    _ordem, erro = g.validar_ordem(sala, a, {"compras": {"saber": 2}})
    assert "Ouro insuficiente" in erro


def test_conquista_neutro_so_com_mais_soldados_que_a_defesa():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "8")
    _colocar(sala, b, "15")
    assert "2" in g.alvos_possiveis(sala, a)  # vizinho do anel 1, defesa 3
    sala["ordens"][a], erro = g.validar_ordem(sala, a, {"ataque": {"alvo": "2", "soldados": 3}})
    assert erro is None
    sala["ordens"][b] = {"compras": {}, "ataque": None}
    g.resolver_turno(sala)
    assert sala["dono"]["2"] is None
    assert sala["jogadores"][a]["recursos"]["soldados"] == 0

    sala["jogadores"][a]["recursos"]["soldados"] = 5
    sala["ordens"][a], _ = g.validar_ordem(sala, a, {"ataque": {"alvo": "2", "soldados": 5}})
    sala["ordens"][b] = {"compras": {}, "ataque": None}
    g.resolver_turno(sala)
    assert sala["dono"]["2"] == a
    # Sobreviventes voltam: 5 - 3, mais 0 produzidos (8 e 2 produzem ouro).
    assert sala["jogadores"][a]["recursos"]["soldados"] == 2


def test_ataque_a_outro_reino_enfrenta_os_soldados_que_ficaram_em_casa():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "8")
    _colocar(sala, b, "9")
    sala["jogadores"][a]["recursos"]["soldados"] = 6
    sala["jogadores"][b]["recursos"]["soldados"] = 4
    # B manda 3 para longe; em casa ficam 1 + muralha = 2.
    sala["dono"]["10"] = b
    sala["ordens"][b], erro = g.validar_ordem(sala, b, {"ataque": {"alvo": "11", "soldados": 3}})
    assert erro is None
    sala["ordens"][a], erro = g.validar_ordem(sala, a, {"ataque": {"alvo": "9", "soldados": 3}})
    assert erro is None
    g.resolver_turno(sala)
    assert sala["dono"]["9"] == a


def test_quem_domina_o_mar_desembarca_em_qualquer_costa_dele():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "L")
    _colocar(sala, b, "15")
    alvos = g.alvos_possiveis(sala, a)
    costas = [v for v in g.MAPA["L"]["vizinhos"] if g.MAPA[v]["tipo"] == "terra"]
    assert set(costas) <= set(alvos)
    # E daqui não chega ao interior sem passar por uma costa.
    assert g.COROA not in alvos


def test_reino_sem_vida_sai_e_o_ultimo_vence():
    sala, (a, b) = _sala_pronta()
    sala["jogadores"][b]["vida"] = 1
    sala["jogadores"][b]["recursos"]["saude"] = 0
    _colocar(sala, b, "15")
    _colocar(sala, a, "8")
    g.resolver_turno(sala)
    assert sala["fase"] == g.FASE_FIM
    assert sala["vencedor"] == sala["jogadores"][a]["id"]
    assert sala["dono"]["15"] is None


def test_robo_da_ordem_sozinho_e_a_partida_anda(app):
    host = _entrar(app, "ROBO", "h1", "Rei")
    host.emit("robo", {"acao": "por"}, namespace=NS)
    host.emit("iniciar", namespace=NS)
    estado = _ultimo(host)
    assert estado["fase"] == "ordens" and estado["turno"] == 1
    robo = next(j for j in estado["jogadores"] if j["bot"])
    assert robo["pronto"]
    host.emit("ordem", {"compras": {}, "ataque": None}, namespace=NS)
    estado = _ultimo(host)
    assert estado["turno"] == 2
    assert estado["relatorio"]["turno"] == 1


def test_ordem_fica_secreta_e_o_espiao_ve_antes_de_decidir(app):
    a = _entrar(app, "SPY", "ta", "A")
    b = _entrar(app, "SPY", "tb", "B")
    c = _entrar(app, "SPY", "tc", "C")
    a.emit("iniciar", namespace=NS)
    for cli in (a, b, c):
        cli.get_received(NS)
    sala = ilha_salas["SPY"]
    alvo_b = g.alvos_possiveis(sala, "tb")[0]
    b.emit("ordem", {"compras": {"soldados": 1}, "ataque": {"alvo": alvo_b, "soldados": 2}}, namespace=NS)
    # C não espiou: vê só que B está pronto, nunca a ordem.
    estado_c = _ultimo(c)
    assert estado_c["espionados"] == []
    assert "ataque" not in str(estado_c)
    assert next(j for j in estado_c["jogadores"] if j["id"] == 2)["pronto"]
    # A gasta 1 de saber e passa a ver a ordem de B antes de confirmar a sua.
    a.get_received(NS)
    a.emit("espiar", {"alvo": 2}, namespace=NS)
    estado_a = _ultimo(a)
    assert estado_a["espionados"][0]["ordem"]["ataque"]["alvo"] == alvo_b
    eu = next(j for j in estado_a["jogadores"] if j["id"] == estado_a["meu_id"])
    assert eu["recursos"]["saber"] == g.RECURSOS_INICIAIS["saber"] - g.CUSTO_ESPIAR
    # Sem saber, não espia de novo.
    a.emit("espiar", {"alvo": 3}, namespace=NS)
    assert "saber" in _ultimo(a, "erro")["mensagem"]


def test_nao_interfere_no_palitinho(app):
    from app import palitinho_salas
    _entrar(app, "MESMA", "x1")
    assert "MESMA" in ilha_salas
    assert "MESMA" not in palitinho_salas

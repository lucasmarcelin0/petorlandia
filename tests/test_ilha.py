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
    sala["ordens"][a], erro = g.validar_ordem(sala, a, {"compras": {"soldados": 1}, "defesa": {"8": 4}})
    assert erro is None
    sala["ordens"][b] = {"compras": {}, "defesa": {}, "ataques": []}
    g.resolver_turno(sala)
    # 3 de ouro - 2 do soldado + 1 produzido; a saúde guardada evita perder vida.
    assert ja["recursos"]["ouro"] == 2 and ja["recursos"]["soldados"] == 4 + g.RECRUTAMENTO_POR_TURNO
    assert sala["guarnicao"]["8"] == 4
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


def _ordem(sala, token, **dados):
    ordem, erro = g.validar_ordem(sala, token, dados)
    assert erro is None, erro
    sala["ordens"][token] = ordem


def test_conquista_fica_com_a_diferenca_e_emboscada_mata_quem_ataca():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "8")
    _colocar(sala, b, "15")
    ja = sala["jogadores"][a]
    ja["recursos"]["soldados"] = 6
    assert "2" in g.alvos_possiveis(sala, a)  # anel 1, defesa 3
    # 3 contra 3: empate fica com quem defende e os 3 atacantes caem.
    _ordem(sala, a, defesa={"8": 3}, ataques=[{"alvo": "2", "soldados": 3}])
    _ordem(sala, b, defesa={"15": 3})
    g.resolver_turno(sala)
    assert sala["dono"]["2"] is None
    assert ja["recursos"]["soldados"] == 6 - 3 + g.RECRUTAMENTO_POR_TURNO
    rel = sala["relatorio"]["batalhas"][0]
    assert rel["resultado"] == "falhou" and "empate" in rel["motivo"]

    # 4 contra 3: conquista e fica 1 guardando o território.
    ja["recursos"]["soldados"] = 4
    _ordem(sala, a, ataques=[{"alvo": "2", "soldados": 4}])
    _ordem(sala, b, defesa={"15": 3})
    g.resolver_turno(sala)
    assert sala["dono"]["2"] == a
    assert sala["guarnicao"]["2"] == 1
    assert ja["recursos"]["soldados"] == 1 + g.RECRUTAMENTO_POR_TURNO


def test_varios_ataques_no_mesmo_turno_e_todos_aparecem_no_relatorio():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "3")
    _colocar(sala, b, "15")
    sala["jogadores"][a]["recursos"]["soldados"] = 10
    _ordem(sala, a, defesa={"3": 1}, ataques=[
        {"alvo": "11", "soldados": 2}, {"alvo": "10", "soldados": 2}, {"alvo": "4", "soldados": 2},
    ])
    _ordem(sala, b, defesa={"15": 3})
    g.resolver_turno(sala)
    assert sala["dono"]["11"] == a and sala["dono"]["10"] == a
    assert sala["dono"]["4"] is None  # defesa 3 contra 2
    batalhas = sala["relatorio"]["batalhas"]
    assert {x["alvo"] for x in batalhas} == {"11", "10", "4"}
    assert all(x["motivo"] for x in batalhas)


def test_defesa_e_a_guarnicao_do_territorio_atacado():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "8")
    _colocar(sala, b, "9")
    sala["dono"]["10"] = b
    sala["jogadores"][a]["recursos"]["soldados"] = 5
    sala["jogadores"][b]["recursos"]["soldados"] = 6
    # B põe 5 no 10 e só 1 no 9: o ataque de 3 ao 9 entra, sobram 2.
    _ordem(sala, b, defesa={"9": 1, "10": 5})
    _ordem(sala, a, defesa={"8": 2}, ataques=[{"alvo": "9", "soldados": 3}])
    g.resolver_turno(sala)
    assert sala["dono"]["9"] == a
    assert sala["guarnicao"]["9"] == 2
    assert sala["jogadores"][b]["recursos"]["soldados"] == 6 - 1 + g.RECRUTAMENTO_POR_TURNO + 1  # +1 do 10 (soldados)


def test_nao_aloca_mais_guerreiros_do_que_tem():
    sala, (a, _b) = _sala_pronta()
    meu = g._territorios_de(sala, a)[0]
    alvo = g.alvos_possiveis(sala, a)[0]
    _ordem_ok, erro = g.validar_ordem(sala, a, {"defesa": {meu: 2}, "ataques": [{"alvo": alvo, "soldados": 2}]})
    assert "seu exército tem 3" in erro
    # Comprar guerreiros libera mais no mesmo turno.
    ordem, erro = g.validar_ordem(sala, a, {"compras": {"soldados": 1}, "defesa": {meu: 2}, "ataques": [{"alvo": alvo, "soldados": 2}]})
    assert erro is None


def test_ataque_a_territorio_sem_fronteira_e_recusado_com_motivo():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "8")
    _colocar(sala, b, "15")
    _o, erro = g.validar_ordem(sala, a, {"ataques": [{"alvo": "13", "soldados": 1}]})
    assert "não faz fronteira" in erro


def test_quem_domina_o_mar_desembarca_em_qualquer_costa_dele():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "21")
    _colocar(sala, b, "15")
    alvos = g.alvos_possiveis(sala, a)
    costas = [v for v in g.MAPA["21"]["vizinhos"] if g.MAPA[v]["tipo"] == "terra"]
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
    host.emit("ordem", {"compras": {}, "defesa": {}, "ataques": []}, namespace=NS)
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
    b.emit("ordem", {"compras": {"soldados": 1}, "defesa": {}, "ataques": [{"alvo": alvo_b, "soldados": 2}]}, namespace=NS)
    # C não espiou: vê só que B está pronto, nunca a ordem.
    estado_c = _ultimo(c)
    assert estado_c["espionados"] == []
    assert "nome_alvo" not in str(estado_c)
    assert next(j for j in estado_c["jogadores"] if j["id"] == 2)["pronto"]
    # A gasta 1 de saber e passa a ver a ordem de B antes de confirmar a sua.
    a.get_received(NS)
    a.emit("espiar", {"alvo": 2}, namespace=NS)
    estado_a = _ultimo(a)
    assert estado_a["espionados"][0]["ordem"]["ataques"][0]["alvo"] == alvo_b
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

"""Ilha dos Reinos: territórios na ilha, recursos e ordens simultâneas.

Trava as regras: início sorteado (a base de cada reino), guerreiros
iniciais escolhidos pelo anfitrião, produção por território (guerreiros
rendem o número do turno), conquista com soldados, ataque pelo mar, perda
da base tirando o reino, um único pergaminho do espião e que a ordem de um
reino não vaza para quem não espiou. Também trava que o jogo entra no
arcade sem tirar os outros desafios.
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
    """Põe o reino só nesse território, que passa a ser a base dele."""
    for k, v in list(sala["dono"].items()):
        if v == token:
            sala["dono"][k] = None
    sala["dono"][tid] = token
    sala["bases"][token] = tid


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
    assert set(g.MAPA[g.COROA]["producao"]) == {"ouro", "soldados"} and g.MAPA[g.COROA]["medalha"]
    # O pergaminho do espião não é produzido em nenhum lugar: há um só na ilha.
    assert not any("saber" in t["producao"] for t in g.MAPA.values())
    assert sum(1 for t in terras if t["medalha"]) == 5
    assert all(t["id"] in {"20", "21", "22", "23"} for t in mares)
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


def test_compra_com_ouro_e_producao():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "8")   # produz 1 ouro
    _colocar(sala, b, "19")  # produz 1 ouro
    ja, jb = sala["jogadores"][a], sala["jogadores"][b]
    sala["ordens"][a], erro = g.validar_ordem(sala, a, {"compras": {"soldados": 1}, "defesa": {"8": 4}})
    assert erro is None
    sala["ordens"][b] = {"compras": {}, "defesa": {}, "ataques": []}
    g.resolver_turno(sala)
    # 3 de ouro - 2 do guerreiro + 1 produzido.
    assert ja["recursos"]["ouro"] == 2 and ja["recursos"]["soldados"] == 4 + g.RECRUTAMENTO_POR_TURNO
    assert sala["guarnicao"]["8"] == 4
    assert jb["recursos"]["ouro"] == 3 + 1
    assert jb["recursos"]["saber"] == 0
    assert "saude" not in ja["recursos"] and "vida" not in ja


def test_vida_e_saude_sairam_do_jogo():
    assert "saude" not in g.RECURSOS and "hospital" not in g.PRECOS
    sala, (a, _b) = _sala_pronta()
    _o, erro = g.validar_ordem(sala, a, {"compras": {"saude": 1}})
    assert erro is None and _o["compras"] == {}


def test_medalhas_multiplicam_os_recrutas():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, b, "15")
    ja = sala["jogadores"][a]
    for medalhas, mult in ((["9"], 1), (["9", "13"], 2), (["9", "13", "17"], 3)):
        _colocar(sala, a, "8")
        for tid in medalhas:
            sala["dono"][tid] = a
        antes = ja["recursos"]["soldados"]
        sala["turno"] = 1  # sem vikings
        sala["vikings"] = []
        g.resolver_turno(sala)
        assert ja["recursos"]["soldados"] == antes + g.RECRUTAMENTO_POR_TURNO * mult
    assert g.multiplicador_de_medalhas(5) == 3


def test_ouro_nao_compra_alem_do_que_tem():
    sala, (a, _b) = _sala_pronta()
    _ordem, erro = g.validar_ordem(sala, a, {"compras": {"soldados": 2}})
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
    _colocar(sala, b, "10")  # base de B
    sala["dono"]["9"] = b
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


def test_ataque_pelo_mar_conquista_o_mar_e_depois_a_costa_do_outro_lado():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "8")    # costa do mar 20
    _colocar(sala, b, "15")
    sala["jogadores"][a]["recursos"]["soldados"] = 10
    assert "20" in g.alvos_possiveis(sala, a)
    _ordem(sala, a, ataques=[{"alvo": "20", "soldados": 3}])
    _ordem(sala, b, defesa={"15": 3})
    g.resolver_turno(sala)
    assert sala["dono"]["20"] == a and sala["guarnicao"]["20"] == 1
    # Do mar 20 chega ao 21 e, do 21, às costas do leste.
    assert "21" in g.alvos_possiveis(sala, a)
    assert "9" in g.alvos_possiveis(sala, a) and "19" in g.alvos_possiveis(sala, a)


def test_reino_sem_territorios_sai_e_o_ultimo_vence():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, b, "9")
    _colocar(sala, a, "8")
    sala["jogadores"][a]["recursos"]["soldados"] = 5
    _ordem(sala, a, ataques=[{"alvo": "9", "soldados": 5}])
    _ordem(sala, b, defesa={"9": 2})
    g.resolver_turno(sala)
    assert sala["fase"] == g.FASE_FIM
    assert sala["vencedor"] == sala["jogadores"][a]["id"]


def test_vikings_sao_anunciados_a_partir_do_3o_turno_e_atacam():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "8")
    _colocar(sala, b, "15")
    sala["turno"] = 2
    g.preparar_vikings(sala)
    assert sala["vikings"] == []
    sala["turno"] = 3
    g.preparar_vikings(sala)
    assert {r["token"] for r in sala["vikings"]} == {a, b}
    raid_a = next(r for r in sala["vikings"] if r["token"] == a)
    assert raid_a["alvo"] == "8" and sala["dono"][raid_a["origem"]] is None
    n = raid_a["vikings"]
    assert n == g.VIKINGS_INICIAIS
    # O número já aparece no estado de todos antes do ataque.
    estado = g._estado_para(sala, b)
    assert any(v["alvo"] == "8" and v["vikings"] == n for v in estado["vikings"])
    # A segura com o mesmo número (empate fica com quem defende); B não defende e perde.
    sala["jogadores"][a]["recursos"]["soldados"] = n
    sala["jogadores"][b]["recursos"]["soldados"] = 0
    _ordem(sala, a, defesa={"8": n})
    _ordem(sala, b)
    g.resolver_turno(sala)
    assert sala["dono"]["8"] == a
    assert sala["dono"]["15"] is None
    assert sala["defesa_neutra"]["15"] == n
    # O 15 era a base de B: os vikings tomaram e B está fora.
    assert not sala["jogadores"][b]["vivo"]
    vikings = [x for x in sala["relatorio"]["batalhas"] if x.get("viking")]
    assert len(vikings) == 2 and all(x["motivo"] for x in vikings)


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
    # Sem o pergaminho, A não espia.
    a.get_received(NS)
    a.emit("espiar", {"alvo": 2}, namespace=NS)
    assert "pergaminho" in _ultimo(a, "erro")["mensagem"]
    # Com o pergaminho na mão, A vê a ordem de B antes de confirmar a sua.
    sala["jogadores"]["ta"]["recursos"]["saber"] = 1
    a.emit("espiar", {"alvo": 2}, namespace=NS)
    estado_a = _ultimo(a)
    assert estado_a["espionados"][0]["ordem"]["ataques"][0]["alvo"] == alvo_b
    eu = next(j for j in estado_a["jogadores"] if j["id"] == estado_a["meu_id"])
    assert eu["recursos"]["saber"] == 0
    # Usado, o pergaminho some: não espia de novo.
    a.emit("espiar", {"alvo": 3}, namespace=NS)
    assert "pergaminho" in _ultimo(a, "erro")["mensagem"]


def test_nao_interfere_no_palitinho(app):
    from app import palitinho_salas
    _entrar(app, "MESMA", "x1")
    assert "MESMA" in ilha_salas
    assert "MESMA" not in palitinho_salas


# ------------------------------------------------- regras novas (dez/2026)


def test_anfitriao_escolhe_os_guerreiros_iniciais(app):
    host = _entrar(app, "CFG", "h1", "Rei")
    outro = _entrar(app, "CFG", "h2", "Vassalo")
    assert _ultimo(host)["config"]["soldados_iniciais"] == g.RECURSOS_INICIAIS["soldados"]
    # Só o anfitrião muda, e só dentro dos limites.
    outro.emit("config", {"soldados_iniciais": 9}, namespace=NS)
    assert "anfitrião" in _ultimo(outro, "erro")["mensagem"]
    host.emit("config", {"soldados_iniciais": g.SOLDADOS_INICIAIS_MAX + 1}, namespace=NS)
    assert "guerreiros iniciais" in _ultimo(host, "erro")["mensagem"]
    host.emit("config", {"soldados_iniciais": 10}, namespace=NS)
    assert _ultimo(outro)["config"]["soldados_iniciais"] == 10
    host.emit("iniciar", namespace=NS)
    estado = _ultimo(host)
    assert estado["fase"] == "ordens"
    sala = ilha_salas["CFG"]
    for t in ("h1", "h2"):
        assert sala["jogadores"][t]["recursos"]["soldados"] == 10
        assert sala["guarnicao"][sala["bases"][t]] == 10
    # Durante a partida a regra não muda.
    host.emit("config", {"soldados_iniciais": 4}, namespace=NS)
    assert "acabar" in _ultimo(host, "erro")["mensagem"]


def test_iniciar_partida_sem_escolha_mantem_o_padrao():
    sala, (a, _b) = _sala_pronta()
    assert sala["jogadores"][a]["recursos"]["soldados"] == g.RECURSOS_INICIAIS["soldados"] == 3


def test_territorio_de_guerreiros_rende_o_numero_do_turno():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "10")  # Pedreira: território de guerreiros
    sala["dono"]["3"] = a    # Forte da Ponte: também de guerreiros
    _colocar(sala, b, "16")
    ja = sala["jogadores"][a]
    for turno in (1, 2, 3, 7):
        sala["turno"] = turno
        sala["vikings"] = []
        antes = ja["recursos"]["soldados"]
        _ordem(sala, a, defesa={"10": antes})
        _ordem(sala, b)
        g.resolver_turno(sala)
        assert ja["recursos"]["soldados"] == antes + g.RECRUTAMENTO_POR_TURNO + 2 * turno
    assert g.producao_de_soldados("8", 5) == 0  # ouro não rende guerreiros
    assert g.producao_de_soldados(g.COROA, 4) == 4


def test_perder_a_base_tira_o_reino_mesmo_com_outros_territorios():
    sala, (a, b) = _sala_pronta()
    _colocar(sala, a, "8")
    _colocar(sala, b, "9")   # base de B
    sala["dono"]["10"] = b
    sala["jogadores"][a]["recursos"]["soldados"] = 5
    sala["jogadores"][b]["recursos"]["soldados"] = 6
    # B guarda o 10 e esquece a base.
    _ordem(sala, b, defesa={"9": 1, "10": 5})
    _ordem(sala, a, defesa={"8": 2}, ataques=[{"alvo": "9", "soldados": 3}])
    g.resolver_turno(sala)
    assert not sala["jogadores"][b]["vivo"]
    assert sala["dono"]["10"] is None
    assert any("perdeu a base" in e for e in sala["relatorio"]["eventos"])
    assert sala["fase"] == g.FASE_FIM and sala["vencedor"] == sala["jogadores"][a]["id"]


def test_base_aparece_no_estado_de_todos():
    sala, (a, b) = _sala_pronta()
    estado = g._estado_para(sala, b)
    base_a = sala["bases"][a]
    assert base_a == sala["jogadores"][a]["inicio"]
    assert next(m for m in estado["mapa"] if m["id"] == base_a)["base"] == sala["jogadores"][a]["id"]
    assert next(j for j in estado["jogadores"] if j["id"] == 1)["base"] == base_a


def test_um_unico_pergaminho_escondido_num_neutro_e_quem_conquista_leva():
    sala, (a, b, c) = _sala_pronta(3)
    perg = sala["pergaminho"]
    assert perg and g.MAPA[perg]["tipo"] == "terra" and perg != g.COROA
    assert sala["dono"][perg] is None
    assert all(sala["jogadores"][t]["recursos"]["saber"] == 0 for t in sala["na_partida"])
    assert "saber" not in g.PRECOS
    ordem, erro = g.validar_ordem(sala, a, {"compras": {"saber": 1}})
    assert erro is None and ordem["compras"] == {}  # não se compra
    assert sum(1 for m in g._estado_para(sala, b)["mapa"] if m["pergaminho"]) == 1

    # A conquista o território do pergaminho e fica com ele.
    _colocar(sala, a, "8")
    _colocar(sala, b, "15")
    _colocar(sala, c, "17")
    sala["pergaminho"] = "9"
    sala["jogadores"][a]["recursos"]["soldados"] = 5
    _ordem(sala, a, defesa={"8": 3}, ataques=[{"alvo": "9", "soldados": 2}])
    _ordem(sala, b)
    _ordem(sala, c)
    g.resolver_turno(sala)
    assert sala["dono"]["9"] == a
    assert sala["jogadores"][a]["recursos"]["saber"] == 1
    assert sala["pergaminho"] is None
    assert any("pergaminho" in e for e in sala["relatorio"]["eventos"])
    estado = g._estado_para(sala, b)
    assert estado["pergaminho"] is None and not any(m["pergaminho"] for m in estado["mapa"])
    # Ninguém ganha outro com o passar dos turnos.
    for _ in range(3):
        sala["vikings"] = []
        _ordem(sala, a, defesa={"8": sala["jogadores"][a]["recursos"]["soldados"]})
        _ordem(sala, b, defesa={"15": sala["jogadores"][b]["recursos"]["soldados"]})
        _ordem(sala, c, defesa={"17": sala["jogadores"][c]["recursos"]["soldados"]})
        g.resolver_turno(sala)
    total = sum(sala["jogadores"][t]["recursos"]["saber"] for t in sala["na_partida"])
    assert total == 1


def test_robo_defende_a_base_contra_o_maior_exercito_que_alcanca():
    sala, (a, b) = _sala_pronta()
    sala["jogadores"][b]["bot"] = True
    _colocar(sala, a, "8")
    _colocar(sala, b, "9")  # vizinho do 8
    sala["vikings"] = []
    sala["jogadores"][a]["recursos"]["soldados"] = 5
    sala["jogadores"][b]["recursos"]["soldados"] = 8
    ordem = g.ordem_do_robo(sala, b)
    assert ordem["defesa"].get("9", 0) >= 5
    _o, erro = g.validar_ordem(sala, b, ordem)
    assert erro is None


def test_robo_conta_os_guerreiros_que_o_inimigo_pode_comprar():
    # Humano no 8 com 3 guerreiros e 6 de ouro (compra mais 3); robô na base 9 com 10.
    sala, (a, b) = _sala_pronta()
    sala["jogadores"][b]["bot"] = True
    _colocar(sala, a, "8")
    _colocar(sala, b, "9")
    sala["vikings"] = []
    sala["jogadores"][a]["recursos"].update(soldados=3, ouro=6)
    sala["jogadores"][b]["recursos"]["soldados"] = 10
    ordem = g.ordem_do_robo(sala, b)
    assert ordem["defesa"].get("9", 0) >= 6
    # O humano compra tudo e ataca a base com 6: o robô segura.
    _ordem(sala, a, compras={"soldados": 3}, ataques=[{"alvo": "9", "soldados": 6}])
    sala["ordens"][b] = ordem
    g.resolver_turno(sala)
    assert sala["jogadores"][b]["vivo"] and sala["dono"]["9"] == b

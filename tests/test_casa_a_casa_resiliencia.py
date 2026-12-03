"""Casa a Casa no navegador: sinal que vai e volta, virada do dia sem internet e aparelho compartilhado.

Complementa ``test_casa_a_casa_confiabilidade``: aqui ficam os casos de rua que não perdem a anotação, mas
podem gravá-la errada (data de ontem, conta de outra pessoa) ou deixar o aparelho trabalhando à toa (consultas
repetidas ao servidor que gastam bateria e dados).

Roda a tela de verdade num Chromium (mesmo esquema de ``test_casa_a_casa_navegador``). Sem Playwright/Chromium
o arquivo é pulado.
"""
from __future__ import annotations

import importlib.util
import json
from datetime import timedelta
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "_casa_a_casa_confiabilidade_resiliencia", Path(__file__).resolve().parent / "test_casa_a_casa_confiabilidade.py")
_conf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_conf)
_tela, _casa = _conf._tela, _conf._casa
base = _conf.base            # fixtures reaproveitadas
navegador = _conf.navegador
FILA = _conf.FILA


def test_sinal_que_vai_e_volta_nao_multiplica_as_consultas_ao_servidor(navegador, client, base):
    """Cada volta do sinal (evento "online"), cada retorno à tela e cada "Enviar agora" chamava a rotina de
    envio. Chamada no meio de outra, cada uma deixava o seu próprio relógio: depois de um dia de sinal fraco o
    celular consultava o servidor várias vezes a cada 8 segundos, gastando bateria e dados."""
    contexto = _conf._abrir(navegador, client)
    try:
        aba, erros = _conf._pagina(contexto)
        aba.wait_for_function("() => window.CasaACasa.estado.aoVivo")
        aba.wait_for_timeout(600)
        consultas: list[str] = []
        aba.on("request", lambda pedido: consultas.append(pedido.url) if "/casa-a-casa/estado" in pedido.url else None)
        aba.evaluate("() => { for (let i = 0; i < 6; i += 1) window.dispatchEvent(new Event('online')); }")
        aba.wait_for_timeout(1500)
        consultas.clear()
        aba.wait_for_timeout(17500)   # um relógio só: duas consultas (a cada 8 s)
        assert len(consultas) <= 3, len(consultas)
        assert not erros, erros
    finally:
        contexto.close()


def test_primeira_abertura_sem_internet_abre_sozinha_quando_o_sinal_volta(navegador, client, base):
    """Primeira vez no aparelho e sem sinal: a tela pede internet e recarrega sozinha. Antes, o sinal voltar
    (evento "online") cancelava essa recarga e a tela ficava parada na mensagem."""
    _casa.entrar(client, _casa.agente())
    contexto = navegador.new_context(service_workers="block", **_tela.COMPUTADOR)
    tratar = _tela._tratar(client)
    sem_sinal = {"base": True}

    def rota(route):
        if sem_sinal["base"] and "/casa-a-casa/base.json" in route.request.url:
            return route.abort("internetdisconnected")
        return tratar(route)
    contexto.route("**/*", rota)
    try:
        aba = contexto.new_page()
        erros: list[str] = []
        aba.on("pageerror", lambda e: erros.append(str(e)))
        aba.goto(_tela.ORIGEM + _tela.TELA)
        aba.get_by_text("é preciso internet").wait_for()
        sem_sinal["base"] = False
        aba.evaluate("() => window.dispatchEvent(new Event('online'))")
        aba.wait_for_function("() => window.CasaACasa && window.CasaACasa.estado.blocos.length > 0", timeout=8000)
        assert not erros, erros
    finally:
        contexto.close()


def test_virada_do_dia_sem_internet_grava_a_visita_no_dia_certo(navegador, client, base, monkeypatch):
    """A tela fica aberta de um dia para o outro (celular bloqueado na bolsa) e de manhã não há sinal. Antes a
    visita era gravada com a data de ontem, e o quarteirão de hoje aparecia como se fosse o de ontem."""
    from models.entomologia import EntomologiaVisitaDomiciliar as V
    import services.sfa_workflow as fluxo

    hoje = fluxo.hoje_local()
    ontem = hoje - timedelta(days=1)
    monkeypatch.setattr(fluxo, "hoje_local", lambda: ontem)
    contexto = _conf._abrir(navegador, client)
    try:
        aba = contexto.new_page()
        erros: list[str] = []
        aba.on("pageerror", lambda e: erros.append(str(e)))
        # O relógio do aparelho mostra ontem à noite, como o servidor.
        aba.clock.install(time=f"{ontem.isoformat()}T22:30:00-03:00")
        aba.goto(_tela.ORIGEM + _tela.TELA)
        aba.wait_for_function("() => window.CasaACasa && window.CasaACasa.estado.blocos.length > 0")
        aba.wait_for_function(f"() => window.CasaACasa.estado.hoje === '{ontem.isoformat()}'")
        _tela._caixa(aba.locator(".cac-casa span", has_text="10").first)

        # Noite inteira com o celular bloqueado; de manhã, sem sinal.
        contexto.set_offline(True)
        aba.evaluate("() => window.dispatchEvent(new Event('offline'))")
        aba.clock.pause_at(f"{hoje.isoformat()}T08:05:00-03:00")
        aba.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        aba.clock.resume()
        aba.wait_for_function(f"() => window.CasaACasa.estado.hoje === '{hoje.isoformat()}'")

        _conf._registrar(aba, "10")
        fila = aba.evaluate(FILA)
        assert [v["data"] for v in fila] == [hoje.isoformat()], fila

        monkeypatch.setattr(fluxo, "hoje_local", lambda: hoje)
        contexto.set_offline(False)
        aba.evaluate("() => window.dispatchEvent(new Event('online'))")
        _tela._fila_vazia(aba)
        assert [v.data_visita for v in V.query.all()] == [hoje]
        assert not erros, erros
    finally:
        contexto.close()


def test_aparelho_compartilhado_nao_envia_o_que_outra_pessoa_anotou(navegador, client, base):
    """O mesmo celular da Prefeitura passa de um agente para outro. O que o primeiro deixou guardado sem
    internet subia com a conta de quem entrou depois, e as visitas ficavam no nome errado."""
    from models.entomologia import EntomologiaVisitaDomiciliar as V

    hoje = _casa.hoje_local().isoformat()
    da_colega = {"uuid": "visita-da-colega-1", "bloco": base["a"], "imovel": "1001", "data": hoje, "situacao": "FECHADO",
                 "logradouro": "Rua Um", "numero": "10", "horario": hoje + "T12:00:00Z", "por": 987654}
    antiga = {"uuid": "visita-antiga-sem-dono", "bloco": base["a"], "imovel": "1002", "data": hoje, "situacao": "FECHADO",
              "logradouro": "Rua Um", "numero": "12", "horario": hoje + "T12:00:00Z"}
    contexto = _conf._abrir(navegador, client, "if (!sessionStorage.getItem('semeado')) { sessionStorage.setItem('semeado', '1'); "
                            "localStorage.setItem('cac:fila:v1', %s); }" % json.dumps(json.dumps([da_colega, antiga])))
    try:
        aba, erros = _conf._pagina(contexto)
        aba.wait_for_function("() => JSON.parse(localStorage.getItem('cac:fila:v1') || '[]').length === 1")
        # A de antes desta versão (sem dono anotado) sobe como sempre; a da colega espera a conta dela.
        assert [v.uuid_local for v in V.query.all()] == ["visita-antiga-sem-dono"]
        assert [v["uuid"] for v in aba.evaluate(FILA)] == ["visita-da-colega-1"]
        assert "outra conta" in aba.locator("#cac-faixa").inner_text()

        # Visita nova leva o dono e sobe normalmente.
        _conf._registrar(aba, "5·F", escolha="Fundos")
        aba.wait_for_function("() => JSON.parse(localStorage.getItem('cac:fila:v1') || '[]').length === 1")
        visitas = V.query.all()
        assert len(visitas) == 2 and "visita-da-colega-1" not in {v.uuid_local for v in visitas}
        # Limpar o aparelho continua bloqueado enquanto houver o que é da colega.
        aba.locator("#cac-menu-abrir").click()
        assert aba.get_by_role("menuitem", name="Limpar o que está guardado neste aparelho").is_disabled()
        assert not erros, erros
    finally:
        contexto.close()


def _plano_de(bloco_id, dia, usuario):
    from extensions import db
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q
    from services import entomologia_casa_a_casa as servico

    bloco = servico.indice()["blocos"][bloco_id]
    linha = Q(bloco=bloco_id, setor=bloco["s"], quarteirao=bloco["n"], data=dia, responsavel_id=usuario.id,
              responsavel=usuario.name, criado_por=usuario.name, parte="")
    db.session.add(linha)
    db.session.commit()
    return linha


def test_conclusao_guardada_ontem_fecha_o_plano_de_ontem_e_nao_o_de_hoje(client, base):
    """Conclusão feita sem sinal no fim do dia e enviada na manhã seguinte: o servidor fechava o plano mais
    recente (o de hoje, ainda por fazer) com a data de hoje, e o de ontem ficava "atrasado"."""
    from datetime import datetime, timezone
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q
    from services.entomologia_casa_a_casa import FUSO

    ana = _casa.agente()
    _casa.entrar(client, ana)
    hoje = _casa.hoje_local()
    ontem = hoje - timedelta(days=1)
    de_ontem, de_hoje = _plano_de(base["a"], ontem, ana), _plano_de(base["a"], hoje, ana)
    quando = datetime(ontem.year, ontem.month, ontem.day, 17, 40, tzinfo=FUSO)

    resposta = _casa.planejar(client, "concluir", [base["a"]], data=ontem.isoformat(), em=quando.isoformat())
    assert resposta.status_code == 200, resposta.json
    assert resposta.json["feitos"] == 1
    de_ontem, de_hoje = Q.query.get(de_ontem.id), Q.query.get(de_hoje.id)
    assert de_hoje.concluido_em is None
    assert de_ontem.concluido_em is not None
    momento = de_ontem.concluido_em
    momento = momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)   # SQLite guarda sem fuso
    assert momento.astimezone(FUSO).date() == ontem

    # Reenviada (resposta perdida no caminho): não fecha mais nada.
    assert _casa.planejar(client, "concluir", [base["a"]], data=ontem.isoformat(), em=quando.isoformat()).json["feitos"] == 0
    assert Q.query.get(de_hoje.id).concluido_em is None


def test_conclusao_com_data_estranha_vale_como_hoje(client, base):
    """Aparelho com relógio adiantado ou pedido antigo sem data: vale como antes, a conclusão de hoje."""
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q

    ana = _casa.agente()
    _casa.entrar(client, ana)
    hoje = _casa.hoje_local()
    plano = _plano_de(base["a"], hoje, ana)
    futuro = (hoje + timedelta(days=3)).isoformat()
    resposta = _casa.planejar(client, "concluir", [base["a"]], data=futuro, em=futuro + "T10:00:00-03:00")
    assert resposta.status_code == 200 and resposta.json["feitos"] == 1
    assert Q.query.get(plano.id).concluido_em is not None


def test_conclusao_sem_data_de_aparelho_antigo_continua_valendo_hoje(client, base):
    """Celular ainda com a versão anterior da tela (sem dia nem hora na conclusão): nada muda."""
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q

    ana = _casa.agente()
    _casa.entrar(client, ana)
    plano = _plano_de(base["a"], _casa.hoje_local(), ana)
    resposta = _casa.planejar(client, "concluir", [base["a"]])
    assert resposta.status_code == 200 and resposta.json["feitos"] == 1
    assert Q.query.get(plano.id).concluido_em is not None


def test_estado_completo_traz_a_visita_mais_recente_de_cada_imovel(client, base):
    """A consulta completa (abrir a tela, virar o dia, excluir registros de teste) escolhe no banco a última
    visita de cada imóvel; o resultado é o mesmo de antes: a de maior id, sem as excluídas nem as antigas."""
    import random
    from extensions import db
    from models.entomologia import EntomologiaVisitaDomiciliar as V
    from services import entomologia_casa_a_casa as servico

    ana = _casa.agente()
    _casa.entrar(client, ana)
    hoje = _casa.hoje_local()
    sorteio = random.Random(7)
    visitas = []
    for n in range(60):
        visitas.append(_casa.visita(base["a"], imovel=f"imovel-{sorteio.randint(1, 12)}", uuid=f"visita-sorteada-{n:03d}",
                                    situacao=sorteio.choice(["TRABALHADO", "FECHADO", "RECUSA"]),
                                    data=(hoje - timedelta(days=sorteio.randint(0, 3))).isoformat()))
    assert _casa.enviar(client, *visitas).status_code == 200
    todas = V.query.order_by(V.id).all()
    for visita in sorteio.sample(todas, 8):
        visita.excluido_em = servico.datetime.now(servico.FUSO)
    antiga = sorteio.choice([v for v in todas if v.excluido_em is None])
    antiga.data_visita = hoje - timedelta(days=servico.JANELA_DIAS + 3)
    db.session.commit()

    esperado = {}
    for visita in V.query.order_by(V.id).all():
        if visita.excluido_em is None and visita.data_visita >= hoje - timedelta(days=servico.JANELA_DIAS):
            esperado[visita.imovel] = visita.id
    recebido = servico.estado(hoje)["visitas"]
    assert [v["i"] for v in recebido] == sorted(esperado.values())
    assert {v["m"]: v["i"] for v in recebido} == esperado


def test_celular_com_data_errada_avisa_e_nao_muda_o_dia_das_visitas(navegador, client, base):
    """Celular que ficou sem bateria e voltou com o relógio adiantado: a tela avisa para acertar a hora e, sem
    internet, continua anotando no dia que o servidor informou (e não no dia errado do aparelho)."""
    hoje = _casa.hoje_local()
    contexto = _conf._abrir(navegador, client)
    try:
        aba = contexto.new_page()
        erros: list[str] = []
        aba.on("pageerror", lambda e: erros.append(str(e)))
        aba.clock.install(time=f"{(hoje + timedelta(days=3)).isoformat()}T09:00:00-03:00")
        aba.goto(_tela.ORIGEM + _tela.TELA)
        aba.wait_for_function("() => window.CasaACasa && window.CasaACasa.estado.aoVivo")
        assert "relógio" in aba.locator("#cac-faixa").inner_text()
        _tela._caixa(aba.locator(".cac-casa span", has_text="10").first)

        contexto.set_offline(True)
        aba.evaluate("() => window.dispatchEvent(new Event('offline'))")
        aba.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        aba.wait_for_timeout(300)
        assert aba.evaluate("() => window.CasaACasa.estado.hoje") == hoje.isoformat()
        _conf._registrar(aba, "10")
        assert [v["data"] for v in aba.evaluate(FILA)] == [hoje.isoformat()]
        assert not erros, erros
    finally:
        contexto.close()

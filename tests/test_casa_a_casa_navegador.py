"""Casa a Casa no navegador: o 📍 mostra e acompanha onde a pessoa está.

Roda a tela de verdade (HTML do Flask + static/js) num Chromium com GPS simulado. As chamadas da página
são respondidas pelo cliente de teste do Flask, com a base fictícia de ``test_entomologia_casa_a_casa``.

Regra protegida: tocar no 📍 liga o ponto azul com o círculo da precisão, o ponto acompanha a pessoa
enquanto ela anda e tocar de novo (com o ponto à vista) desliga e apaga o ponto.

Sem Playwright/Chromium o arquivo é pulado.
"""
from __future__ import annotations

import importlib.util
import mimetypes
import os
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
ORIGEM = "https://petorlandia.test"
TELA = "/sfa/entomologia/casa-a-casa"

_spec = importlib.util.spec_from_file_location(
    "_casa_a_casa_base_gps", Path(__file__).resolve().parent / "test_entomologia_casa_a_casa.py")
_casa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_casa)
base = _casa.base  # fixture reaproveitada


@pytest.fixture(scope="module")
def navegador():
    pytest.importorskip("playwright", reason="playwright não instalado")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        caminho = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
        try:
            chromium = p.chromium.launch(executable_path=caminho) if caminho else p.chromium.launch()
        except Exception as erro:  # navegador não baixado neste ambiente
            pytest.skip(f"Chromium do Playwright indisponível: {erro}")
        yield chromium
        chromium.close()


def _tratar(client):
    def tratar(route):
        pedido = route.request
        caminho = pedido.url.split(ORIGEM, 1)[-1]
        if not pedido.url.startswith(ORIGEM):
            return route.fulfill(status=204, body="")  # mapas de fundo e afins: fora do teste
        sem_query = caminho.split("?", 1)[0]
        if sem_query.startswith("/static/"):
            arquivo = RAIZ / sem_query.lstrip("/")
            if arquivo.is_file():
                tipo = mimetypes.guess_type(arquivo.name)[0] or "application/octet-stream"
                return route.fulfill(status=200, body=arquivo.read_bytes(), content_type=tipo)
            return route.fulfill(status=404, body="")
        resposta = client.open(caminho, method=pedido.method, data=pedido.post_data_buffer,
                               headers={k: v for k, v in pedido.headers.items() if k.lower() in ("content-type", "accept", "x-csrftoken")},
                               base_url="https://localhost")
        return route.fulfill(status=resposta.status_code, body=resposta.get_data(),
                             content_type=resposta.headers.get("Content-Type", "text/plain"))
    return tratar


def test_botao_gps_liga_acompanha_e_desliga(navegador, client, base):
    _casa.entrar(client, _casa.agente())
    contexto = navegador.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                     geolocation={"latitude": -20.7205, "longitude": -47.8750, "accuracy": 12},
                                     permissions=["geolocation"], service_workers="block")
    contexto.route("**/*", _tratar(client))
    aba = contexto.new_page()
    erros: list[str] = []
    aba.on("pageerror", lambda e: erros.append(str(e)))
    try:
        aba.goto(ORIGEM + TELA)
        botao = aba.locator("#cac-onde")
        botao.wait_for()
        assert botao.get_attribute("aria-pressed") == "false"

        ponto, precisao = aba.locator("path.cac-eu"), aba.locator("path.cac-eu-precisao")
        assert ponto.count() == 0

        botao.click()
        ponto.wait_for()
        assert precisao.count() == 1 and botao.get_attribute("aria-pressed") == "true"
        # Centraliza no primeiro sinal: o ponto aparece no meio do mapa.
        mapa, caixa = aba.locator("#cac-mapa").bounding_box(), ponto.bounding_box()
        meio_x, meio_y = caixa["x"] + caixa["width"] / 2, caixa["y"] + caixa["height"] / 2
        assert abs(meio_x - (mapa["x"] + mapa["width"] / 2)) < 30
        assert abs(meio_y - (mapa["y"] + mapa["height"] / 2)) < 30

        # A pessoa anda: o ponto vai junto, sem precisar tocar de novo.
        antes = ponto.get_attribute("d")
        contexto.set_geolocation({"latitude": -20.7207, "longitude": -47.8748, "accuracy": 10})
        aba.wait_for_function("antes => document.querySelector('path.cac-eu').getAttribute('d') !== antes", arg=antes)

        botao.click()  # ponto à vista: desliga e apaga
        aba.wait_for_function("() => !document.querySelector('path.cac-eu, path.cac-eu-precisao')")
        assert botao.get_attribute("aria-pressed") == "false"
        assert not erros, erros
    finally:
        contexto.close()


# ---------------------------------------------------------------------------
# Toque no número da casa
# ---------------------------------------------------------------------------
# Regra protegida: no celular, o toque no número abre a ficha daquela casa sempre — com o dedo um pouco
# ao lado, com o dedo tremendo, com o mapa se atualizando durante o toque e no ponto pequeno do zoom
# intermediário. Errar por pouco não pode cair no quarteirão (que reenquadra o mapa no modo Rua).

def _abrir_no_quarteirao(navegador, client, zoom):
    from services.entomologia_service import load_field_territory

    cx, cy = load_field_territory()["features"][0]["properties"]["label"]
    _casa.entrar(client, _casa.agente())
    contexto = navegador.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                     service_workers="block")
    contexto.add_init_script(
        "localStorage.setItem('cac:prefs:v1', JSON.stringify({modo: 'rua', painel: false, vista: [%r, %r, %r]}))"
        % (cy, cx, zoom))
    contexto.route("**/*", _tratar(client))
    aba = contexto.new_page()
    erros: list[str] = []
    aba.on("pageerror", lambda e: erros.append(str(e)))
    aba.goto(ORIGEM + TELA)
    return contexto, aba, erros


def _caixa(locator, tentativas=20):
    """Caixa do número na tela. O mapa redesenha os números quando chegam dados novos; espera o novo."""
    for _ in range(tentativas):
        locator.wait_for()
        caixa = locator.bounding_box()
        if caixa:
            return caixa
        locator.page.wait_for_timeout(100)
    raise AssertionError("número da casa não ficou estável na tela")


def _toque(aba, x, y, tremor=0):
    """Dedo de verdade (eventos de toque do Chromium): encosta, treme ``tremor`` px e solta."""
    cdp = aba.context.new_cdp_session(aba)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    for passo in range(1, 4) if tremor else ():
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x + tremor * passo / 3, "y": y + tremor * passo / 3}]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    cdp.detach()


def _ficha_aberta(aba):
    aba.locator("#cac-ficha:not([hidden])").wait_for(timeout=4000)
    return aba.locator("#cac-ficha-titulo").inner_text()


def test_toque_no_numero_abre_a_casa_mesmo_com_dedo_ao_lado_ou_tremendo(navegador, client, base):
    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5)
    try:
        numero = aba.locator(".cac-casa span", has_text="10").first
        caixa = _caixa(numero)
        meio_x, meio_y = caixa["x"] + caixa["width"] / 2, caixa["y"] + caixa["height"] / 2

        # Dedo trêmulo (8 px): o Leaflet já trata como arrasto; o toque precisa continuar valendo.
        _toque(aba, meio_x, meio_y, tremor=8)
        assert _ficha_aberta(aba) == "Rua Um, 10"
        aba.locator("#cac-ficha-fechar").click()
        aba.locator("#cac-ficha").wait_for(state="hidden")

        # Arrasto de verdade continua sendo arrasto: não abre casa nenhuma.
        _toque(aba, meio_x, meio_y + 120, tremor=60)
        aba.wait_for_timeout(500)
        assert aba.locator("#cac-ficha").is_hidden()
        assert not erros, erros
    finally:
        contexto.close()


def test_toque_perto_do_ponto_abre_a_casa_no_zoom_intermediario(navegador, client, base):
    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 17)
    try:
        aba.wait_for_function("() => document.getElementById('cac-dica').textContent.includes('ponto da casa')")
        mapa = aba.locator("#cac-mapa").bounding_box()
        # As casas fictícias ficam a poucos metros do centro do quarteirão, que está no meio do mapa.
        # Tocar 12 px ao lado do meio: antes caía no quarteirão, que no modo Rua reenquadra o mapa e muda os
        # números de lugar (o "às vezes não funciona" do campo); agora abre a casa mais próxima.
        _toque(aba, mapa["x"] + mapa["width"] / 2 + 12, mapa["y"] + mapa["height"] / 2)
        assert _ficha_aberta(aba).startswith("Rua ")
        assert not erros, erros
    finally:
        contexto.close()


def test_toque_no_numero_sobrevive_a_atualizacao_da_equipe_no_meio_do_toque(navegador, client, base):
    """Outro agente registra e a página busca a novidade com o dedo encostado: o toque ainda vale e o mapa
    só é redesenhado depois que o dedo sai (os números não trocam de lugar debaixo dele)."""
    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5)
    try:
        numero = aba.locator(".cac-casa span", has_text="10").first
        caixa = _caixa(numero)
        x, y = caixa["x"] + caixa["width"] / 2, caixa["y"] + caixa["height"] / 2
        cdp = aba.context.new_cdp_session(aba)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        # Enquanto o dedo está na tela, chega a visita de outra casa e a página busca a novidade.
        assert _casa.enviar(client, _casa.visita(base["a"], imovel="1002", uuid="visita-equipe-1")).status_code == 200
        aba.evaluate("() => window.dispatchEvent(new Event('online'))")
        aba.wait_for_timeout(700)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        cdp.detach()
        assert _ficha_aberta(aba) == "Rua Um, 10"
        # Solto o dedo, o mapa mostra a casa que a equipe registrou.
        aba.wait_for_function("() => document.querySelectorAll('.cac-casa').length >= 4")
        assert not erros, erros
    finally:
        contexto.close()


# ---------------------------------------------------------------------------
# Relatório casa por casa
# ---------------------------------------------------------------------------
# Regra protegida: no escritório, o quarteirão do relatório abre uma linha por casa, e a impressão
# sai com a mesma lista (com ou sem as casas sem visita, conforme a caixa marcada).

def test_relatorio_do_quarteirao_abre_e_imprime_casa_por_casa(navegador, client, base):
    _casa.entrar(client, _casa.agente())
    _casa.enviar(client, _casa.visita(base["a"], "1001", uuid="visita-tela-1", recipientes=[{"t": 1, "e": 2}]),
                 _casa.visita(base["a"], "1002", "RECUSA", "visita-tela-2"))
    contexto = navegador.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
    contexto.add_init_script("localStorage.setItem('cac:prefs:v1', JSON.stringify({modo: 'escritorio', painel: true}));"
                             "window.impressoes = 0; window.print = () => { window.impressoes += 1; };")
    contexto.route("**/*", _tratar(client))
    aba = contexto.new_page()
    erros: list[str] = []
    aba.on("pageerror", lambda e: erros.append(str(e)))
    try:
        aba.goto(ORIGEM + TELA)
        aba.get_by_text("📊 Relatório").click()
        aba.locator(".cac-dia", has_text="Hoje").click()
        aba.locator(".cac-ver-casas").click()
        linhas = aba.locator(".cac-casas-abertas tbody tr:not(.total)")
        linhas.first.wait_for()
        assert linhas.count() == 4 and aba.locator(".cac-casas-abertas tr.sem-visita").count() == 2
        assert "2 com visita · 2 sem visita" in aba.locator(".cac-casas-abertas tr.total").inner_text()

        impressas = aba.locator("#cac-impressao .cac-print-casas tbody tr:not(.total)")
        aba.get_by_text("Imprimir este quarteirão").click()
        aba.wait_for_function("() => window.impressoes === 1")
        assert impressas.count() == 4

        aba.locator(".cac-sem-visita input").uncheck()
        assert linhas.count() == 2
        aba.get_by_text("Imprimir casa por casa").click()
        aba.wait_for_function("() => window.impressoes === 2")
        assert impressas.count() == 2
        assert "não estão listadas" in aba.locator("#cac-impressao footer").text_content()
        assert not erros, erros
    finally:
        contexto.close()


def test_impressao_dos_totais_cabe_no_a4_com_a_coluna_concluido(navegador, client, base):
    """No A4 em pé (190 mm úteis) nenhuma coluna passa da margem, nem com nomes longos e quarteirão em L."""
    from services.sfa_workflow import hoje_local

    ana = _casa.agente(name="Maria Aparecida Nascimento Albuquerque")
    bia = _casa.agente("bia@example.test", "Wellington Vasconcellos Figueiredo")
    _casa.entrar(client, ana)
    _casa.planejar(client, "planejar", [base["a"]], responsavel_id=ana.id, atividade="CC_PENDENCIA")
    _casa.planejar(client, "dividir", [base["a"]], data=hoje_local().isoformat(),
                   divisao=[{"parte": "NE", "responsavel_id": ana.id}, {"parte": "SO", "responsavel_id": bia.id}])
    tipos = [{"t": t, "e": 120, "a": 110, "l": 100, "c": "F", "p": p}
             for t, p in ((1, "NATULAR"), (3, "VECTOBAC"), (5, ""), (18, ""), (28, ""), (30, ""), (38, ""))]
    _casa.enviar(client, _casa.visita(base["a"], "1001", uuid="visita-a4-1", recipientes=tipos, tubitos=120))
    _casa.planejar(client, "concluir", [base["a"]])
    contexto = navegador.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
    contexto.add_init_script("localStorage.setItem('cac:prefs:v1', JSON.stringify({modo: 'escritorio', painel: true}));"
                             "window.impressoes = 0; window.print = () => { window.impressoes += 1; };")
    contexto.route("**/*", _tratar(client))
    aba = contexto.new_page()
    try:
        aba.goto(ORIGEM + TELA)
        aba.get_by_text("📊 Relatório").click()
        aba.locator(".cac-dia", has_text="Hoje").click()
        aba.locator(".cac-ver-casas").wait_for()
        aba.get_by_text("Imprimir relatório").click()
        aba.wait_for_function("() => window.impressoes === 1")
        aba.emulate_media(media="print")
        aba.set_viewport_size({"width": 718, "height": 1047})  # 190 x 277 mm a 96 dpi
        medidas = aba.evaluate("""() => {
            const caixa = document.querySelector('#cac-impressao .cac-tabela-rolagem');
            const celulas = [...caixa.querySelectorAll('th, td')];
            return {
                sobra: caixa.scrollWidth - caixa.clientWidth,
                ultima: caixa.querySelector('thead th:last-child').textContent,
                direita: caixa.querySelector('thead th:last-child').getBoundingClientRect().right,
                limite: caixa.getBoundingClientRect().right,
                cortadas: celulas.filter(c => c.scrollWidth > c.clientWidth + 1).map(c => c.textContent),
            };
        }""")
        assert medidas["ultima"] == "Concluído" and medidas["limite"] <= 718.5
        assert medidas["sobra"] <= 0 and medidas["direita"] <= medidas["limite"] + 0.5
        assert medidas["cortadas"] == []
    finally:
        contexto.close()


# Regra protegida: a aba Relatório abre no histórico; o relatório de um dia passado sai com um toque,
# sem digitar data, e dá para ir ao dia vizinho e voltar à lista.

def test_relatorio_de_ontem_abre_pelo_historico(navegador, client, base):
    from datetime import timedelta

    from extensions import db
    from services.sfa_workflow import hoje_local

    hoje = hoje_local()
    ontem, antigo = hoje - timedelta(days=1), hoje - timedelta(days=100)
    _casa.entrar(client, _casa.agente())
    _casa.enviar(client, _casa.visita(base["a"], "1001", uuid="visita-hist-1", recipientes=[{"t": 1, "e": 2, "l": 1}]),
                 _casa.visita(base["a"], "1002", uuid="visita-hist-2"))
    for uuid, dia in (("visita-hist-1", ontem), ("visita-hist-2", antigo)):
        _casa.Visita.query.filter_by(uuid_local=uuid).one().data_visita = dia
    _casa.Plano.query.delete()  # o registro abre o plano de hoje sozinho
    db.session.commit()

    contexto = navegador.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
    contexto.add_init_script("localStorage.setItem('cac:prefs:v1', JSON.stringify({modo: 'escritorio', painel: true}));")
    contexto.route("**/*", _tratar(client))
    aba = contexto.new_page()
    erros: list[str] = []
    aba.on("pageerror", lambda e: erros.append(str(e)))
    try:
        aba.goto(ORIGEM + TELA)
        aba.get_by_text("📊 Relatório").click()
        dias = aba.locator(".cac-dia")
        dias.first.wait_for()
        assert aba.locator("#cac-conteudo input[type=date]").count() == 0
        assert "Hoje" in dias.first.inner_text() and "Nada planejado" in dias.first.inner_text()
        linha = aba.locator(f'[data-dia="{ontem}"]')
        assert "Ontem" in linha.inner_text() and ontem.strftime("%d/%m") in linha.inner_text()
        assert "1 imóvel visitado" in linha.inner_text() and "1 imóvel com larva" in linha.inner_text()

        # Mês antigo vem fechado e continua aberto depois que a pessoa abre.
        mes = aba.locator(".cac-mes h3 button").last
        assert mes.get_attribute("aria-expanded") == "false"
        mes.click()
        aba.locator(f'[data-dia="{antigo}"]').wait_for()

        linha.click()
        titulo = aba.locator("#cac-conteudo h2")
        assert titulo.inner_text().startswith("Ontem") and ontem.strftime("%d/%m/%Y") in titulo.inner_text()
        aba.locator(".cac-ver-casas").wait_for()
        assert aba.get_by_text("Imprimir relatório").is_enabled()

        # O dia anterior pula os dias sem relatório.
        aba.get_by_label("Dia anterior").click()
        aba.wait_for_function("data => document.querySelector('#cac-conteudo h2').textContent.includes(data)",
                              arg=antigo.strftime("%d/%m/%Y"))
        assert aba.get_by_label("Dia anterior").count() == 0 and aba.get_by_label("Dia seguinte").count() == 1

        aba.get_by_text("← Todos os dias").click()
        linha.wait_for()
        assert aba.locator(f'[data-dia="{antigo}"]').is_visible()
        assert not erros, erros
    finally:
        contexto.close()


# ---------------------------------------------------------------------------
# Números empilhados e "outra casa neste número"
# ---------------------------------------------------------------------------
# Regra protegida (boletim de 30/11, quarteirão 523): imóveis no mesmo ponto (casa, fundos, lado) não
# podem abrir um ao acaso — o toque pergunta qual. E a unidade que falta (fundos 2, ".1", salão) se
# acrescenta a partir da própria casa, com rua e número já preenchidos, no ponto dela e sem duplicar
# endereço que já está na lista.

def test_numeros_empilhados_perguntam_qual_e_outra_casa_entra_pelo_numero(navegador, client, base):
    from models.entomologia import EntomologiaVisitaDomiciliar as V

    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5)
    try:
        fundos = aba.locator(".cac-casa span", has_text="5·F").first
        _caixa(fundos)
        assert aba.locator(".cac-casa span", has_text="5·Fr").count() == 1  # rótulo com a sigla do complemento
        caixa = _caixa(fundos)
        _toque(aba, caixa["x"] + caixa["width"] / 2, caixa["y"] + caixa["height"] / 2)
        assert _ficha_aberta(aba) == "Qual imóvel?"
        opcoes = aba.locator(".cac-escolha .cac-linha-casa")
        assert opcoes.count() == 2
        opcoes.filter(has_text="Fundos").click()
        aba.wait_for_function("() => document.getElementById('cac-ficha-titulo').textContent === 'Rua Dois, 5'")
        assert "Fundos" in aba.locator("#cac-ficha-sub").inner_text()

        aba.locator(".cac-outra-casa").click()
        aba.wait_for_function("() => document.getElementById('cac-ficha-titulo').textContent === 'Outra casa no nº 5 · Rua Dois'")
        assert aba.locator("#cac-nova-rua").input_value() == "Rua Dois"
        assert aba.locator("#cac-nova-numero").input_value() == "5"
        assert aba.locator("#cac-nova-complemento").input_value() == "Fundos 2"
        # Endereço que já existe: avisa e não cria outro igual.
        aba.locator("#cac-nova-complemento").fill("Frente")
        assert "já está na lista" in aba.locator(".cac-parecidas").inner_text()
        aba.locator(".cac-situacoes button[data-id='FECHADO']").click()
        aba.once("dialog", lambda dialogo: dialogo.dismiss())
        aba.locator(".cac-ficha-acoes button", has_text="Salvar e próxima").click()
        assert aba.locator("#cac-ficha-titulo").inner_text().startswith("Outra casa")
        # Um toque no atalho e a casa nova entra logo depois do número, no ponto dele.
        aba.locator(".cac-atalhos button", has_text="Fundos 2").click()
        aba.locator(".cac-ficha-acoes button", has_text="Salvar e próxima").click()
        aba.wait_for_function("() => !document.getElementById('cac-ficha-titulo').textContent.startsWith('Outra casa')")
        assert aba.locator("#cac-ficha:not([hidden])").count() == 1  # a próxima casa já abriu
        aba.wait_for_function("() => JSON.parse(localStorage.getItem('cac:fila:v1') || '[]').length === 0", timeout=8000)
        nova = V.query.filter_by(complemento="Fundos 2").one()
        assert (nova.logradouro, nova.numero, nova.situacao) == ("Rua Dois", "5", "FECHADO")
        assert nova.imovel.startswith("novo-")
        from services.entomologia_service import load_field_territory
        cx, cy = load_field_territory()["features"][0]["properties"]["label"]
        assert abs(nova.longitude - (cx + 0.00001)) < 1e-6 and abs(nova.latitude - (cy - 0.00003)) < 1e-6
        assert not erros, erros
    finally:
        contexto.close()

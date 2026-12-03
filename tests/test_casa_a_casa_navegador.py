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

def _abrir_no_quarteirao(navegador, client, zoom, **opcoes):
    from services.entomologia_service import load_field_territory

    cx, cy = load_field_territory()["features"][0]["properties"]["label"]
    _casa.entrar(client, _casa.agente())
    opcoes = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True, **opcoes}
    contexto = navegador.new_context(service_workers="block", **opcoes)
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
# sai com a mesma lista (com ou sem as casas sem visita, conforme a caixa marcada; por padrão, sem).

def test_relatorio_do_quarteirao_abre_e_imprime_casa_por_casa(navegador, client, base):
    _casa.entrar(client, _casa.agente())
    _casa.enviar(client, _casa.visita(base["a"], "1001", uuid="visita-tela-1", recipientes=[{"t": 1, "e": 2}],
                                      moradores=[{"u": "morador-tela-1", "nome": "Bon Jovi", "telefone": "16999991234"}]),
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
        # Padrão: a caixa das casas sem visita começa desmarcada, só as visitadas aparecem.
        caixa = aba.locator(".cac-sem-visita input")
        assert not caixa.is_checked()
        assert linhas.count() == 2 and aba.locator(".cac-casas-abertas tr.sem-visita").count() == 0
        caixa.check()
        assert linhas.count() == 4 and aba.locator(".cac-casas-abertas tr.sem-visita").count() == 2
        assert "2 com visita · 2 sem visita" in aba.locator(".cac-casas-abertas tr.total").inner_text()
        # O relatório na tela mostra o morador cadastrado embaixo do endereço (sem o telefone).
        assert "Bon Jovi" in linhas.filter(has_text="Rua Um, 10").inner_text() and "9999" not in aba.locator(".cac-casas-abertas").inner_text()

        # Padrão: a folha oficial do boletim, sempre com as 27 linhas do papel.
        preenchidas = aba.locator("#cac-impressao .cac-print-boletim tbody tr:not(.bol-vazia)")
        aba.get_by_text("Boletim deste quarteirão").click()
        aba.wait_for_function("() => window.impressoes === 1")
        assert preenchidas.count() == 4
        assert aba.locator("#cac-impressao .cac-print-boletim tbody tr").count() == 27
        total = aba.locator("#cac-impressao .bol-total td").all_text_contents()
        assert total[:6] == ["1", "0", "0", "0", "0", "1"]  # TRAB. e F D T P R: um trabalhado, uma recusa
        assert aba.locator("#cac-impressao .bol-folha-n").inner_text().replace(" ", "") == "FOLHA:1/1"
        # No fim, a Folha de Assinatura: só a casa inspecionada (a recusa não tem acompanhante).
        assinatura = aba.locator("#cac-impressao .cac-print-assinatura")
        assert assinatura.count() == 1 and assinatura.locator("tbody tr").count() == 30
        enderecos = assinatura.locator("tbody tr:not(.ass-vazia)")
        assert enderecos.count() == 1
        # O nome vem do cadastro de moradores da casa (sem telefone); a assinatura fica em branco.
        assert enderecos.locator("td").nth(2).inner_text() == "Bon Jovi" and enderecos.locator("td").nth(3).inner_text() == ""
        assert "9999" not in assinatura.inner_text()

        aba.locator(".cac-sem-visita input").uncheck()
        assert linhas.count() == 2
        aba.locator(".cac-imp-principal").click()
        aba.wait_for_function("() => window.impressoes === 2")
        assert preenchidas.count() == 2

        # O relatório detalhado continua disponível, com hora, agente e observação.
        impressas = aba.locator("#cac-impressao .cac-print-casas tbody tr:not(.total)")
        aba.get_by_text("Casa por casa detalhado").click()
        aba.wait_for_function("() => window.impressoes === 3")
        assert impressas.count() == 2 and "Bon Jovi" in impressas.filter(has_text="Rua Um, 10").inner_text()
        assert "não estão listadas" in aba.locator("#cac-impressao footer").text_content()
        assert not erros, erros
    finally:
        contexto.close()


def test_boletim_oficial_sai_uma_folha_por_pagina_a4_deitada(navegador, client, base):
    """Cada folha do boletim (27 linhas, total e rodapé) cabe inteira numa página A4 deitada.

    O TOTAL é acumulado (a última folha fecha o quarteirão) e a Folha de Assinatura sai por último, em pé.
    """
    _casa.entrar(client, _casa.agente())
    tipos = [{"t": t, "e": 2, "a": 1, "l": 1, "c": "F", "p": "NATULAR"} for t in (1, 5, 21)]
    _casa.enviar(client, *[_casa.visita(base["a"], "1001" if i == 0 else f"9{i:03d}", uuid=f"visita-bol-{i}",
                                        recipientes=tipos, numero=str(100 + i)) for i in range(12)])
    contexto = navegador.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
    contexto.add_init_script("localStorage.setItem('cac:prefs:v1', JSON.stringify({modo: 'escritorio', painel: true}));"
                             "window.impressoes = 0; window.print = () => { window.impressoes += 1; };")
    contexto.route("**/*", _tratar(client))
    aba = contexto.new_page()
    try:
        aba.goto(ORIGEM + TELA)
        aba.get_by_text("📊 Relatório").click()
        aba.locator(".cac-dia", has_text="Hoje").click()
        aba.locator(".cac-imp-principal").click()
        aba.wait_for_function("() => window.impressoes === 1")
        folhas = aba.locator("#cac-impressao .cac-print-boletim")
        assert folhas.count() >= 2  # 12 casas com 3 tipos cada não cabem em 27 linhas
        aba.wait_for_function("() => [...document.querySelectorAll('#cac-impressao img.bol-brasao')]"
                              ".every(i => i.complete && i.naturalWidth > 0)")
        # As linhas de uma casa (um tipo por linha) nunca ficam divididas entre duas folhas.
        primeira = aba.locator("#cac-impressao .cac-print-boletim").first.locator("tbody tr:not(.bol-vazia)")
        assert primeira.count() % 3 == 0
        # Total acumulado: a primeira folha soma só as casas dela; a última, as 12 casas do quarteirão.
        trab = [int(f.locator(".bol-total td").first.inner_text()) for f in folhas.all()]
        so_da_primeira = folhas.first.locator("tbody td.bol-c-trab", has_text="X").count()
        assert trab[0] == so_da_primeira and trab[-1] == 12 and trab == sorted(trab) and len(set(trab)) == len(trab)
        existentes = folhas.last.locator(".bol-total td.bol-c-exist").inner_text()
        assert existentes == str(12 * 3 * 2)
        # Folha de Assinatura no fim: os 12 endereços inspecionados.
        assinatura = aba.locator("#cac-impressao .cac-print-assinatura")
        assert assinatura.count() == 1
        assert aba.locator("#cac-impressao > *").last.evaluate("f => f.classList.contains('cac-print-assinatura')")
        assert assinatura.locator("tbody tr:not(.ass-vazia)").count() == 12
        aba.wait_for_function("() => [...document.querySelectorAll('#cac-impressao img.ass-brasao')]"
                              ".every(i => i.complete && i.naturalWidth > 0)")
        aba.emulate_media(media="print")
        pdf = aba.pdf(prefer_css_page_size=True, print_background=True)
        paginas = pdf.count(b"/Type /Page") - pdf.count(b"/Type /Pages")
        assert paginas == folhas.count() + assinatura.count()
        assert b"/MediaBox [0 0 841" in pdf  # A4 deitado (841,9 x 595,3 pt)
        assert b"/MediaBox [0 0 594.9" in pdf  # A4 em pé, na Folha de Assinatura
        # Nada passa da moldura (senão o Chrome encolhe a folha inteira para caber).
        assert assinatura.evaluate("f => f.scrollWidth <= f.clientWidth + 1")
    finally:
        contexto.close()


# Regra protegida (pedido de 02/12): no relatório do dia o boletim oficial sai de todos os quarteirões juntos
# ou só dos escolhidos, e cada linha da tabela imprime o seu. Cada quarteirão sempre nas suas folhas.
def test_boletim_imprime_todos_juntos_ou_so_os_quarteiroes_escolhidos(navegador, client, base):
    _casa.entrar(client, _casa.agente())
    _casa.enviar(client, _casa.visita(base["a"], "1001", uuid="visita-imp-a"),
                 _casa.visita(base["b"], "9001", uuid="visita-imp-b", numero="77"))
    contexto = navegador.new_context(viewport={"width": 1280, "height": 900}, service_workers="block")
    contexto.add_init_script("localStorage.setItem('cac:prefs:v1', JSON.stringify({modo: 'escritorio', painel: true}));"
                             "window.impressoes = 0; window.print = () => { window.impressoes += 1; };")
    contexto.route("**/*", _tratar(client))
    aba = contexto.new_page()
    erros: list[str] = []
    aba.on("pageerror", lambda e: erros.append(str(e)))
    impressos = lambda: sorted({f.get_attribute("data-quarteirao") for f in aba.locator("#cac-impressao .cac-print-boletim").all()})
    try:
        aba.goto(ORIGEM + TELA)
        aba.get_by_text("📊 Relatório").click()
        aba.locator(".cac-dia", has_text="Hoje").click()
        principal = aba.locator(".cac-imp-principal")
        principal.wait_for()
        assert "2 quarteirões" in principal.inner_text()

        # Todos juntos (padrão): os dois quarteirões, cada um com o seu boletim e a sua Folha de Assinatura.
        principal.click()
        aba.wait_for_function("() => window.impressoes === 1")
        todos = impressos()
        assert len(todos) == 2 and aba.locator("#cac-impressao .cac-print-assinatura").count() == 2

        # Escolher quarteirões: limpar e marcar só um.
        aba.get_by_role("radio", name="Escolher quarteirões").click()
        aba.locator(".cac-imp-atalhos").get_by_role("button", name="Limpar").click()
        assert principal.is_disabled() and "Marque ao menos um" in principal.inner_text()
        aba.locator(".cac-imp-q", has_text=f"Q {todos[1]}").locator("input").check()
        assert "1 quarteirão" in principal.inner_text() and aba.locator(".cac-imp-q.marcado").count() == 1
        principal.click()
        aba.wait_for_function("() => window.impressoes === 2")
        assert impressos() == [todos[1]]

        # Na tabela, o 🖨️ da linha imprime só aquele quarteirão.
        aba.get_by_role("button", name=f"Imprimir o boletim do quarteirão {todos[0]}").click()
        aba.wait_for_function("() => window.impressoes === 3")
        assert impressos() == [todos[0]]

        # Voltar para "Todos juntos" imprime de novo os dois.
        aba.get_by_role("radio", name="Todos juntos").click()
        principal.click()
        aba.wait_for_function("() => window.impressoes === 4")
        assert impressos() == todos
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
    # Os dois meses mais novos da lista abrem sozinhos. Um dia de 40 dias atrás garante que o mês do
    # dia antigo seja o terceiro ou mais velho, qualquer que seja a data de hoje.
    ontem, meio, antigo = hoje - timedelta(days=1), hoje - timedelta(days=40), hoje - timedelta(days=100)
    _casa.entrar(client, _casa.agente())
    _casa.enviar(client, _casa.visita(base["a"], "1001", uuid="visita-hist-1", recipientes=[{"t": 1, "e": 2, "l": 1}]),
                 _casa.visita(base["a"], "1002", uuid="visita-hist-2"), _casa.visita(base["a"], "1003", uuid="visita-hist-3"))
    for uuid, dia in (("visita-hist-1", ontem), ("visita-hist-2", antigo), ("visita-hist-3", meio)):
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
                              arg=meio.strftime("%d/%m/%Y"))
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


# ---------------------------------------------------------------------------
# Imóvel novo: escolher o lugar dele no mapa
# ---------------------------------------------------------------------------
# Regra protegida (01/12): o imóvel acrescentado nasce no quarteirão (nunca no GPS de outro lugar) e, ao
# salvar, já aparece para arrastar. Atualização da equipe no meio do arrasto não o desfaz, e a visita só
# sobe depois de o local ser escolhido. Números empilhados não escondem o ajuste do acrescentado.

COMPUTADOR = {"viewport": {"width": 1280, "height": 900}, "is_mobile": False, "has_touch": False}


def _centro_do_quarteirao():
    from services.entomologia_service import load_field_territory
    cx, cy = load_field_territory()["features"][0]["properties"]["label"]
    return cy, cx


def _acrescentar(aba, numero, botao="Salvar"):
    """Abre o quarteirão pelo mapa e acrescenta um imóvel que não está na lista."""
    mapa = aba.locator("#cac-mapa").bounding_box()
    _caixa(aba.locator(".cac-casa span", has_text="10").first)
    aba.mouse.click(mapa["x"] + mapa["width"] / 2, mapa["y"] + mapa["height"] / 2 + 110)
    aba.locator("button", has_text="Imóvel que não está na lista").first.click()
    aba.locator("#cac-nova-numero").fill(numero)
    aba.locator(".cac-situacoes button[data-id='FECHADO']").click()
    aba.locator(".cac-ficha-acoes").get_by_role("button", name=botao, exact=botao == "Salvar").click()


def _meio(locator):
    caixa = _caixa(locator)
    return caixa["x"] + caixa["width"] / 2, caixa["y"] + caixa["height"] / 2


def _arrastar(aba, celular, dx, dy, no_meio=lambda: None):
    """Arrasta o número em ajuste; ``no_meio`` roda com o dedo (ou o botão) ainda apertado."""
    aba.wait_for_timeout(700)  # o mapa termina de se ajeitar depois que o painel recolhe
    x, y = _meio(aba.locator(".cac-casa.movendo span"))
    passos = [(x + dx * i / 10, y + dy * i / 10) for i in range(1, 11)]
    if celular:
        cdp = aba.context.new_cdp_session(aba)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        for i, (px, py) in enumerate(passos):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": px, "y": py}]})
            aba.wait_for_timeout(20)
            if i == 5:
                no_meio()
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        cdp.detach()
    else:
        aba.mouse.move(x, y)
        aba.mouse.down()
        for i, (px, py) in enumerate(passos):
            aba.mouse.move(px, py)
            aba.wait_for_timeout(20)
            if i == 5:
                no_meio()
        aba.mouse.up()
    aba.wait_for_timeout(300)
    fim = _meio(aba.locator(".cac-casa.movendo span"))
    return fim[0] - x, fim[1] - y


def _equipe_registra(aba, client, base, uuid):
    """Outro agente registra uma visita e esta tela busca a novidade, o que redesenha o mapa."""
    def agir():
        with aba.expect_response(lambda r: "/casa-a-casa/estado" in r.url):
            assert _casa.enviar(client, _casa.visita(base["a"], imovel="1002", uuid=uuid)).status_code == 200
            aba.evaluate("() => window.dispatchEvent(new Event('online'))")
        aba.wait_for_timeout(500)
    return agir


def _fila_vazia(aba):
    aba.wait_for_function("() => JSON.parse(localStorage.getItem('cac:fila:v1') || '[]').length === 0", timeout=8000)


# Regra protegida (Marcelo, 02/12, quarteirão 575): quem digita os totais e só depois anota o tipo de
# recipiente não perde "com água" e "com larva". Antes, o tipo nascia com 1/0/0, os totais viravam a soma
# dos tipos e a casa era gravada com larva marcada, mas nenhum recipiente com larva; ao reabrir, vinha zerada.
def test_tipo_anotado_depois_dos_totais_herda_agua_e_larva(navegador, client, base):
    import json
    from models.entomologia import EntomologiaVisitaDomiciliar as V

    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5, **COMPUTADOR)
    try:
        x, y = _meio(aba.locator(".cac-casa span", has_text="10").first)
        aba.mouse.click(x, y)
        _ficha_aberta(aba)
        aba.locator(".cac-situacoes button[data-id='TRABALHADO']").click()
        totais = "#cac-ficha-corpo .cac-contador:not(.cac-tipo .cac-contador) input[aria-label='{}']"
        for rotulo in ("Existentes", "Com água", "Com larva"):
            aba.locator(totais.format(rotulo)).fill("1")
        aba.locator(".cac-tipo-escolha").select_option("37")
        tipo = aba.locator("#cac-ficha-corpo .cac-tipo input")
        assert [tipo.nth(i).input_value() for i in range(3)] == ["1", "1", "1"]
        assert aba.locator("#cac-larvas").is_checked()
        aba.locator(".cac-ficha-acoes").get_by_role("button", name="Salvar", exact=True).click()
        _fila_vazia(aba)
        visita = V.query.one()
        assert (visita.larvas_encontradas, visita.recipientes_agua, visita.recipientes_larva) == (True, 1, 1)
        assert json.loads(visita.recipientes_json) == [{"t": 37, "e": 1, "a": 1, "l": 1}]

        # Ao reabrir para conferir, a ficha mostra o que foi gravado.
        x, y = _meio(aba.locator(".cac-casa span", has_text="10").first)
        aba.mouse.click(x, y)
        _ficha_aberta(aba)
        assert [tipo.nth(i).input_value() for i in range(3)] == ["1", "1", "1"]
        assert not erros, erros
    finally:
        contexto.close()


@pytest.mark.parametrize("celular", [True, False], ids=["celular", "computador"])
def test_imovel_novo_nasce_no_quarteirao_e_o_arrasto_sobrevive_a_atualizacao(navegador, client, base, celular):
    from models.entomologia import (EntomologiaImovelCampo as C, EntomologiaImovelCampoEvento as E,
                                    EntomologiaVisitaDomiciliar as V)

    cy, cx = _centro_do_quarteirao()
    contexto, aba, erros = _abrir_no_quarteirao(
        navegador, client, 19.5, **({} if celular else COMPUTADOR), permissions=["geolocation"],
        geolocation={"latitude": cy - 517 / 110_540, "longitude": cx, "accuracy": 20})  # GPS em outro lugar
    try:
        # Liga o 📍 sem deixar o mapa ir até o GPS: como quem volta ao quarteirão com o 📍 ainda ligado.
        _caixa(aba.locator(".cac-casa span", has_text="10").first)
        aba.evaluate("""() => { const original = L.Map.prototype.setView;
            L.Map.prototype.setView = function () { L.Map.prototype.setView = original; return this; }; }""")
        aba.locator("#cac-onde").click()
        aba.wait_for_function("() => document.querySelector('path.cac-eu')")

        _acrescentar(aba, "77", "Salvar e próxima")
        # Sem tocar em mais nada: o número está na tela, pronto para arrastar, e a próxima casa espera.
        barra = aba.locator("#cac-mover")
        barra.wait_for()
        assert "Rua Um, 77 registrado" in barra.inner_text() and "Deixar aqui" in barra.inner_text()
        assert aba.locator("#cac-ficha").is_hidden()
        assert barra.locator("button", has_text="Salvar local").is_disabled()
        aba.wait_for_timeout(700)
        x, y = _meio(aba.locator(".cac-casa.movendo span"))
        topo = aba.evaluate("([x, y]) => document.elementFromPoint(x, y).closest('.cac-casa.movendo') !== null", [x, y])
        assert topo, "o número novo precisa ficar visível, sem painel por cima"

        dx, dy = _arrastar(aba, celular, 60, 50, _equipe_registra(aba, client, base, "visita-meio-arrasto"))
        assert dx > 40 and dy > 30, "a atualização da equipe desfez o arrasto"
        assert "Novo local de Rua Um, 77" in barra.inner_text()
        # A visita da equipe chegou, mas a do imóvel novo ainda espera o local.
        assert V.query.filter_by(numero="77").count() == 0 and C.query.count() == 0

        barra.locator("button", has_text="Desfazer").click()
        assert barra.locator("button", has_text="Salvar local").is_disabled()
        _arrastar(aba, celular, 60, 50)
        barra.locator("button", has_text="Salvar local").click()
        aba.locator("#cac-ficha:not([hidden])").wait_for(timeout=4000)  # agora sim, a próxima casa
        assert barra.count() == 0
        _fila_vazia(aba)
        novo = C.query.one()
        assert 0 < (cy - novo.latitude) * 110_540 < 60 and 0 < (novo.longitude - cx) * 104_000 < 60
        visita = V.query.filter_by(numero="77").one()
        assert (visita.latitude, visita.longitude) == pytest.approx((novo.latitude, novo.longitude), abs=1e-6)
        assert E.query.count() == 0  # já subiu no lugar certo, sem precisar de ajuste depois
        assert not erros, erros
    finally:
        contexto.close()


def test_deixar_aqui_envia_a_visita_e_so_depois_a_conclusao(navegador, client, base):
    from models.entomologia import EntomologiaImovelCampo as C, EntomologiaVisitaDomiciliar as V

    cy, cx = _centro_do_quarteirao()
    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5, **COMPUTADOR)
    pedidos: list[str] = []
    aba.on("request", lambda r: pedidos.append(r.url.rsplit("/", 1)[-1]) if r.method == "POST" else None)
    aba.on("dialog", lambda dialogo: dialogo.accept())
    try:
        _acrescentar(aba, "77")
        barra = aba.locator("#cac-mover")
        barra.wait_for()
        # No computador o painel continua aberto: concluir agora não pode passar na frente da visita.
        aba.locator("button", has_text="Concluir quarteirão").click()
        aba.wait_for_timeout(1000)
        assert pedidos == [] and V.query.count() == 0

        barra.locator("button", has_text="Deixar aqui").click()
        _fila_vazia(aba)
        aba.wait_for_function("() => JSON.parse(localStorage.getItem('cac:acoes:v1') || '[]').length === 0", timeout=8000)
        assert barra.count() == 0 and pedidos[:2] == ["visitas", "plano"]
        novo = C.query.one()
        assert (novo.latitude, novo.longitude) == pytest.approx((cy, cx), abs=1e-6)
        assert not erros, erros
    finally:
        contexto.close()


def test_unidade_em_cima_da_casa_oficial_pode_ser_ajustada(navegador, client, base):
    from models.entomologia import EntomologiaImovelCampo as C, EntomologiaImovelCampoEvento as E

    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5, **COMPUTADOR)
    try:
        mapa = aba.locator("#cac-mapa").bounding_box()
        _caixa(aba.locator(".cac-casa span", has_text="10").first)
        aba.mouse.click(mapa["x"] + mapa["width"] / 2, mapa["y"] + mapa["height"] / 2 + 110)
        aba.locator(".cac-linha-casa", has_text="12").first.click()
        aba.locator(".cac-outra-casa").click()
        aba.locator(".cac-situacoes button[data-id='FECHADO']").click()
        aba.locator(".cac-ficha-acoes").get_by_role("button", name="Salvar", exact=True).click()
        _fila_vazia(aba)
        assert aba.locator("#cac-mover").count() == 0  # unidade do mesmo número: fica no ponto da casa
        aba.wait_for_timeout(1000)

        # Segurar (no computador, botão direito) no ponto dos dois números: as duas podem ser arrastadas,
        # então pergunta qual; escolhida a unidade acrescentada, o número dela cresce para ajustar.
        x, y = _meio(aba.locator(".cac-casa span", has_text="12·F").first)
        aba.mouse.click(x, y, button="right")
        assert aba.locator("#cac-ficha-titulo").inner_text() == "Arrastar qual imóvel?"
        aba.locator(".cac-escolha .cac-linha-casa", has_text="Fundos").click()
        barra = aba.locator("#cac-mover")
        barra.wait_for(timeout=4000)
        assert "12·F" in barra.inner_text() and "Cancelar" in barra.inner_text()
        dx, dy = _arrastar(aba, False, 60, 50, _equipe_registra(aba, client, base, "visita-meio-ajuste"))
        assert dx > 40 and dy > 30
        barra.locator("button", has_text="Salvar local").click()
        barra.wait_for(state="detached")
        assert E.query.one().acao == "MOVIDO" and C.query.one().complemento == "Fundos"
        assert not erros, erros
    finally:
        contexto.close()


def test_segurar_no_celular_mostra_o_numero_para_ajustar_com_o_dedo_na_tela(navegador, client, base):
    _casa.entrar(client, _casa.agente("outra@example.test", "Outra Agente"))
    cy, cx = _centro_do_quarteirao()
    _casa.enviar(client, _casa.visita(base["a"], "novo-segurar00001", "FECHADO", "visita-segurar", numero="88",
                                      lat=cy + 30 / 110_540, lng=cx))
    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5)
    try:
        x, y = _meio(aba.locator(".cac-casa span", has_text="88").first)
        cdp = aba.context.new_cdp_session(aba)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        # O Android manda contextmenu no toque longo; o Chromium sem tela não, então vai simulado.
        aba.evaluate("""([x, y]) => document.elementFromPoint(x, y).dispatchEvent(
            new PointerEvent('contextmenu', {bubbles: true, cancelable: true, clientX: x, clientY: y}))""", [x, y])
        aba.locator(".cac-casa.movendo").wait_for(timeout=2000, state="attached")  # cresce antes de soltar
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        cdp.detach()
        dx, dy = _arrastar(aba, True, 50, 40)
        assert dx > 30 and dy > 20
        assert aba.locator("#cac-mover button", has_text="Salvar local").is_enabled()
        assert not erros, erros
    finally:
        contexto.close()


# Regra protegida (02/12): segurar qualquer casa (também as da base oficial), com o dedo ou o mouse,
# faz o número crescer para arrastar, sem depender do menu do navegador (o iPhone não manda contextmenu).
def test_segurar_casa_da_base_arrasta_e_grava_o_ajuste(navegador, client, base):
    from models.entomologia import EntomologiaImovelCampoEvento as Evento

    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5, **COMPUTADOR)
    try:
        x, y = _meio(aba.locator(".cac-casa span", has_text="10").first)
        aba.mouse.move(x, y)
        aba.mouse.down()
        aba.locator(".cac-casa.movendo").wait_for(timeout=2500, state="attached")
        aba.mouse.up()
        assert aba.locator("#cac-ficha:not([hidden])").count() == 0  # segurar não abre a ficha
        assert "Arraste o número" in aba.locator("#cac-mover").inner_text()
        dx, dy = _arrastar(aba, False, 30, 25)
        assert dx > 15 and dy > 10
        salvar = aba.locator("#cac-mover button.forte")
        assert salvar.is_enabled()
        salvar.click()
        aba.locator("#cac-mover").wait_for(state="detached", timeout=5000)
        evento = Evento.query.one()
        assert (evento.imovel, evento.acao) == ("1001", "MOVIDO")
        assert not erros, erros
    finally:
        contexto.close()


def test_segurar_no_android_cresce_no_toque_longo_do_sistema(navegador, client, base):
    """Android: o toque longo (~0,5 s) chega como contextmenu, ou o gesto é cancelado (pointercancel) quando
    o navegador o toma para si. Nos dois casos a casa da base cresce na hora, sem esperar o relógio de 1 s."""
    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5)
    try:
        x, y = _meio(aba.locator(".cac-casa span", has_text="10").first)
        assert aba.evaluate("() => getComputedStyle(document.querySelector('.cac-casa span')).userSelect") == "none"
        cdp = aba.context.new_cdp_session(aba)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        aba.evaluate("""([x, y]) => document.elementFromPoint(x, y).dispatchEvent(
            new PointerEvent('contextmenu', {bubbles: true, cancelable: true, clientX: x, clientY: y}))""", [x, y])
        aba.locator(".cac-casa.movendo").wait_for(timeout=600, state="attached")
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        aba.locator("#cac-mover button", has_text="Cancelar").click()
        aba.locator("#cac-mover").wait_for(state="detached")

        # Gesto cancelado pelo navegador depois de meio segundo parado em cima da casa.
        aba.wait_for_timeout(800)
        x, y = _meio(aba.locator(".cac-casa span", has_text="10").first)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        aba.wait_for_timeout(550)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchCancel", "touchPoints": []})
        cdp.detach()
        aba.locator(".cac-casa.movendo").wait_for(timeout=600, state="attached")
        assert not erros, erros
    finally:
        contexto.close()


def test_segurar_com_o_dedo_sem_menu_do_navegador_tambem_arrasta(navegador, client, base):
    """iPhone: o toque longo não manda contextmenu. Segurar ~1 s a casa da base faz o número crescer, e
    soltar não abre a ficha; um toque comum (mesmo demorado) continua abrindo."""
    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5)
    try:
        x, y = _meio(aba.locator(".cac-casa span", has_text="10").first)
        cdp = aba.context.new_cdp_session(aba)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        aba.locator(".cac-casa.movendo").wait_for(timeout=2500, state="attached")
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        cdp.detach()
        aba.wait_for_timeout(400)
        assert aba.locator("#cac-ficha:not([hidden])").count() == 0
        assert "Arraste o número" in aba.locator("#cac-mover").inner_text()
        assert not erros, erros
    finally:
        contexto.close()


def test_solicitacao_de_animal_sinantropico_tem_grupo_proprio_e_foto_opcional(navegador, client, base):
    """Escorpião, carrapato, morcego e rato aparecem num grupo próprio; escolhido um deles, a ficha avisa que
    é do nosso setor e já sugere o próprio setor em "Encaminhar para". A foto é opcional para qualquer tipo."""
    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5, **COMPUTADOR)
    try:
        x, y = _meio(aba.locator(".cac-casa span", has_text="10").first)
        aba.mouse.click(x, y)
        _ficha_aberta(aba)
        aba.locator("summary", has_text="Solicitação para outro setor").click()
        tipo = aba.get_by_label("Tipo do problema")
        grupo = tipo.locator("optgroup[label^='Animais sinantrópicos']")
        assert grupo.locator("option").all_inner_texts() == ["Carrapato", "Escorpião", "Morcego", "Rato"]
        nota = aba.locator(".cac-nota-animal")
        assert nota.is_hidden()
        tipo.select_option("RATO")
        assert nota.is_visible() and "nosso setor" in nota.inner_text()
        assert "Com ou sem foto" in aba.locator(".cac-solicitacao-form").inner_text()
        assert aba.get_by_label("Encaminhar para").input_value() == "Vigilância Sanitária"
        tipo.select_option("lixo")
        assert nota.is_hidden()
        tipo.select_option("RATO")
        if os.environ.get("CAC_FOTO"):
            aba.locator(".cac-solicitacao-form").screenshot(path=os.environ["CAC_FOTO"])
        assert not erros, erros
    finally:
        contexto.close()


def test_endereco_gravado_longe_volta_para_o_quarteirao_ao_ajustar(navegador, client, base):
    """Os de 01/12, a mais de 500 m: ajustar já começa no centro do quarteirão, pronto para salvar."""
    from extensions import db
    from models.entomologia import EntomologiaImovelCampo as C

    _casa.entrar(client, _casa.agente("outra@example.test", "Outra Agente"))
    cy, cx = _centro_do_quarteirao()
    _casa.enviar(client, _casa.visita(base["a"], "novo-distante0001", "FECHADO", "visita-distante", numero="99"))
    C.query.one().latitude = cy - 517 / 110_540
    db.session.commit()
    _casa.servico.esquecer_base()
    contexto, aba, erros = _abrir_no_quarteirao(navegador, client, 19.5, **COMPUTADOR)
    try:
        mapa = aba.locator("#cac-mapa").bounding_box()
        _caixa(aba.locator(".cac-casa span", has_text="10").first)
        aba.mouse.click(mapa["x"] + mapa["width"] / 2, mapa["y"] + mapa["height"] / 2 + 110)
        aba.locator(".cac-linha-casa", has_text="99").first.click()
        aba.locator("button", has_text="Ajustar local no mapa").click()
        barra = aba.locator("#cac-mover")
        barra.wait_for()
        assert "estava longe e veio para o centro" in barra.inner_text()
        dx, dy = _arrastar(aba, False, 60, 50)
        assert dx > 40 and dy > 30
        barra.locator("button", has_text="Salvar local").click()
        barra.wait_for(state="detached")
        db.session.expire_all()
        assert abs(C.query.one().latitude - cy) * 110_540 < 60
        assert not erros, erros
    finally:
        contexto.close()


# ---------------------------------------------------------------------------
# Agenda: o que aconteceu, o que é de agora e o que está por vir
# ---------------------------------------------------------------------------
# Regra protegida (01/12): nove planos vencidos não apareciam em lista nenhuma e não havia como mudá-los.
# A agenda separa Feitos, Atrasados, Hoje e Por vir; criar e mudar usam a mesma janela, que mostra como
# está e como vai ficar; e nada é salvo sem escolher o trabalhador e tocar em salvar.

def _abrir_agenda(navegador, client, celular=False):
    cy, cx = _centro_do_quarteirao()
    opcoes = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True} if celular else COMPUTADOR
    contexto = navegador.new_context(service_workers="block", **opcoes)
    contexto.add_init_script(
        "localStorage.getItem('cac:prefs:v1') || localStorage.setItem('cac:prefs:v1', "
        "JSON.stringify({modo: 'escritorio', painel: true, vista: [%r, %r, 17]}))" % (cy, cx))
    contexto.route("**/*", _tratar(client))
    aba = contexto.new_page()
    erros: list[str] = []
    aba.on("pageerror", lambda e: erros.append(str(e)))
    aba.goto(ORIGEM + TELA)
    aba.locator(".cac-ag-momentos").wait_for()
    return contexto, aba, erros


def _momento(aba, nome):
    botao = aba.locator(f".cac-ag-momentos button[data-momento='{nome}']")
    botao.click()
    return int(botao.locator("strong").inner_text())


def _quantos(aba):
    return {nome: int(aba.locator(f".cac-ag-momentos button[data-momento='{nome}'] strong").inner_text())
            for nome in ("feitos", "atrasados", "hoje", "porvir")}


def _escolher(aba, texto):
    aba.locator("#cac-agendar").get_by_role("radio").filter(has_text=texto).first.click()


def _salvar_agenda(aba):
    aba.locator("#cac-agendar footer .cac-botao.forte").click()
    aba.locator("#cac-agendar").wait_for(state="detached", timeout=6000)


def test_agenda_separa_os_momentos_e_o_atrasado_muda_para_outro_dia(navegador, client, base):
    from extensions import db
    from time_utils import utcnow

    ana, bia = _casa.agente(), _casa.agente("bia@example.test", "Bia Souza")
    _casa.entrar(client, ana)
    _casa.agendamento(base["a"], -33, bia)
    _casa.agendamento(base["b"], -20, ana, concluido_em=utcnow(), concluido_por=ana.name, concluido_por_id=ana.id)
    contexto, aba, erros = _abrir_agenda(navegador, client)
    try:
        assert _quantos(aba) == {"feitos": 1, "atrasados": 1, "hoje": 0, "porvir": 0}
        # Sem nada para hoje, abre no que precisa de decisão; no mapa, a situação vai escrita no quarteirão.
        atrasado = aba.locator(".cac-ag[data-situacao='atrasado']")
        assert "Atrasado há 33 dias" in atrasado.inner_text() and "Bia Souza" in atrasado.inner_text()
        assert aba.locator(".cac-rotulo-atrasado i").first.inner_text().startswith("⚠")

        atrasado.locator(".cac-ag-mudar").click()
        janela = aba.locator("#cac-agendar")
        janela.wait_for()
        assert "Está:" in janela.inner_text() and "Vai ficar:" in janela.inner_text()
        _escolher(aba, "Amanhã")
        _escolher(aba, ana.name)
        assert "(amanhã) · " + ana.name in janela.locator(".cac-agendar-depois").inner_text()
        _salvar_agenda(aba)

        # A agenda vai sozinha para onde o agendamento ficou.
        assert _quantos(aba) == {"feitos": 1, "atrasados": 0, "hoje": 0, "porvir": 1}
        assert aba.locator(".cac-ag-momentos button[data-momento='porvir']").get_attribute("aria-pressed") == "true"
        assert "É amanhã" in aba.locator(".cac-ag").inner_text()
        assert aba.locator(".cac-rotulo-agendado i").first.inner_text().startswith("📅")
        db.session.expire_all()
        plano = _casa.Plano.query.filter_by(bloco=base["a"]).one()
        assert (plano.data.isoformat(), plano.responsavel) == (_casa.em(1), ana.name)

        _momento(aba, "feitos")
        assert "Concluído em" in aba.locator(".cac-ag").inner_text() and aba.locator(".cac-ag-mudar").count() == 0
        assert not erros, erros
    finally:
        contexto.close()


@pytest.mark.parametrize("celular", [True, False], ids=["celular", "computador"])
def test_novo_agendamento_pelo_mapa(navegador, client, base, celular):
    ana = _casa.agente()
    _casa.entrar(client, ana)
    contexto, aba, erros = _abrir_agenda(navegador, client, celular)
    try:
        aba.locator(".cac-ag-novo").click()
        barra = aba.locator("#cac-escolha")
        barra.wait_for()
        aba.wait_for_timeout(700)  # no celular, o painel recolhe para o mapa aparecer
        assert barra.locator("button", has_text="Continuar").is_disabled()
        mapa = aba.locator("#cac-mapa").bounding_box()
        meio = (mapa["x"] + mapa["width"] / 2, mapa["y"] + mapa["height"] / 2)
        tocar = aba.touchscreen.tap if celular else aba.mouse.click
        tocar(*meio)
        aba.wait_for_function("() => document.getElementById('cac-escolha').textContent.includes('1 quarteirão escolhido')")
        assert _casa.Plano.query.count() == 0  # escolher não salva nada
        barra.locator("button", has_text="Continuar").click()

        # O trabalhador é sempre uma escolha: antes vinha marcado quem estava usando o aparelho.
        salvar = aba.locator("#cac-agendar footer .cac-botao.forte")
        assert salvar.is_disabled() and salvar.inner_text() == "Escolha o trabalhador"
        _escolher(aba, "Amanhã")
        _escolher(aba, ana.name)
        assert salvar.inner_text() == "Agendar para amanhã"
        caixa, janela = salvar.bounding_box(), aba.viewport_size
        assert caixa["x"] >= 0 and caixa["y"] + caixa["height"] <= janela["height"]  # sempre à vista
        _salvar_agenda(aba)
        assert barra.count() == 0 and _quantos(aba)["porvir"] == 1
        plano = _casa.Plano.query.one()
        assert (plano.bloco, plano.data.isoformat(), plano.responsavel_id, plano.atividade) == (base["a"], _casa.em(1), ana.id, "VI_ROTINA")

        # Cancelar a escolha volta para a agenda sem mudar nada.
        aba.locator(".cac-ag-novo").click()
        aba.locator("#cac-escolha button", has_text="Cancelar").click()
        assert aba.locator(".cac-ag-momentos").is_visible() and _casa.Plano.query.count() == 1
        assert not erros, erros
    finally:
        contexto.close()


def test_no_quarteirao_agendar_de_novo_pergunta_se_troca_ou_acrescenta(navegador, client, base):
    ana = _casa.agente()
    _casa.entrar(client, ana)
    _casa.agendamento(base["a"], 2, ana)
    contexto, aba, erros = _abrir_agenda(navegador, client)
    try:
        # Na agenda, tocar no quarteirão (mesmo em cima das casas) abre a linha do tempo dele, não um imóvel.
        mapa = aba.locator("#cac-mapa").bounding_box()
        aba.locator(".cac-rotulo-agendado").first.wait_for(state="attached")
        aba.mouse.click(mapa["x"] + mapa["width"] / 2, mapa["y"] + mapa["height"] / 2)
        bloco = aba.locator(".cac-ag-bloco")
        bloco.wait_for()
        assert aba.locator("#cac-ficha").is_hidden() and "Faltam 2 dias" in bloco.inner_text()

        def agendar_para_amanha(opcao):
            aba.locator(".cac-ag-bloco button", has_text="Agendar outra data").click()
            aba.locator(".cac-agendar-aviso").wait_for()
            _escolher(aba, "Amanhã")
            _escolher(aba, opcao)
            _escolher(aba, ana.name)
            _salvar_agenda(aba)

        agendar_para_amanha("Trocar por")
        assert {p.data.isoformat() for p in _casa.Plano.query.all()} == {_casa.em(1)}
        aba.locator(".cac-ag-bloco button", has_text="Agendar outra data").click()
        aba.locator("#cac-agendar input[type=date]").fill(_casa.em(9))
        _escolher(aba, "Manter e acrescentar")
        _escolher(aba, ana.name)
        _salvar_agenda(aba)
        assert {p.data.isoformat() for p in _casa.Plano.query.all()} == {_casa.em(1), _casa.em(9)}
        assert aba.locator(".cac-ag-bloco .cac-ag").count() == 2
        assert not erros, erros
    finally:
        contexto.close()


def test_mudar_varios_atrasados_juntos_mantem_o_trabalhador_de_cada_um(navegador, client, base):
    ana, bia = _casa.agente(), _casa.agente("bia@example.test", "Bia Souza")
    _casa.entrar(client, ana)
    _casa.agendamento(base["a"], -33, ana)
    _casa.agendamento(base["b"], -12, bia)
    contexto, aba, erros = _abrir_agenda(navegador, client)
    try:
        aba.locator("button", has_text="Marcar todos (2)").click()
        aba.locator("button", has_text="Mudar marcados").click()
        assert "Mudar 2 agendamentos" in aba.locator("#cac-agendar-titulo").inner_text()
        _escolher(aba, "Amanhã")
        _salvar_agenda(aba)
        assert {(p.bloco, p.data.isoformat(), p.responsavel) for p in _casa.Plano.query.all()} == {
            (base["a"], _casa.em(1), ana.name), (base["b"], _casa.em(1), bia.name)}
        assert aba.locator("button", has_text="Mudar marcados").count() == 0
        assert not erros, erros
    finally:
        contexto.close()


def test_quem_comecou_so_troca_de_trabalhador_e_conflito_aparece_na_janela(navegador, client, base):
    from extensions import db

    ana, bia = _casa.agente(), _casa.agente("bia@example.test", "Bia Souza")
    _casa.entrar(client, ana)
    _casa.agendamento(base["a"], -10, ana)
    _casa.enviar(client, _casa.visita(base["a"]))
    contexto, aba, erros = _abrir_agenda(navegador, client)
    try:
        cartao = aba.locator(".cac-ag[data-situacao='andamento']")
        assert "Começou e não terminou" in cartao.inner_text()
        assert cartao.locator("input[type=checkbox]").count() == 0 and cartao.locator("button", has_text="Retirar").count() == 0
        cartao.locator(".cac-ag-mudar", has_text="Trocar trabalhador").click()
        janela = aba.locator("#cac-agendar")
        assert janela.locator(".cac-dias").count() == 0 and "Continua em" in janela.inner_text()
        assert janela.locator("footer .cac-botao.forte").inner_text() == "Nada mudou"
        _escolher(aba, bia.name)
        # Outro aparelho mexe antes de salvar: o erro aparece na janela e nada se perde.
        plano = _casa.Plano.query.one()
        plano.responsavel_id, plano.responsavel = None, None
        db.session.commit()
        janela.locator("footer .cac-botao.forte").click()
        aba.wait_for_function("() => document.querySelector('#cac-agendar [role=alert]').textContent.includes('mudou em outro aparelho')")
        db.session.expire_all()
        assert _casa.Plano.query.one().responsavel_id is None
        # Conferido de novo com a agenda atualizada, salva.
        _salvar_agenda(aba)
        db.session.expire_all()
        plano = _casa.Plano.query.one()
        assert (plano.responsavel, plano.data.isoformat()) == (bia.name, _casa.em(-10))
        assert not erros, erros
    finally:
        contexto.close()


def test_plano_aberto_por_teste_excluido_avisa_e_pode_ser_retirado(navegador, client, base):
    """O caso do 321: aparecia salvo para quem testou, sem dizer por quê e sem dar para tirar."""
    _casa.entrar(client, _casa.agente())
    _casa.enviar(client, _casa.visita(base["a"], "novo-teste000001", "FECHADO", "visita-teste", numero="Teste"))
    client.post(_casa.RAIZ + "/imoveis-campo/excluir", json={"imovel": "novo-teste000001"}, **_casa.HTTPS)
    contexto, aba, erros = _abrir_agenda(navegador, client)
    aba.on("dialog", lambda dialogo: dialogo.accept())
    try:
        cartao = aba.locator(".cac-ag")
        assert "Ninguém agendou" in cartao.inner_text()
        cartao.locator(".destructive-actions summary").click()
        cartao.locator("button", has_text="Retirar").click()
        aba.wait_for_function("() => !document.querySelector('.cac-ag')")
        assert _quantos(aba)["hoje"] == 0
        assert _casa.Plano.query.count() == 0 and _casa.Visita.query.count() == 1
        assert not erros, erros
    finally:
        contexto.close()


def test_na_rua_a_missao_separa_hoje_atrasados_e_por_vir(navegador, client, base):
    ana = _casa.agente()
    _casa.entrar(client, ana)
    _casa.agendamento(base["a"], -3, ana)
    _casa.agendamento(base["b"], 2, ana)
    contexto, aba, erros = _abrir_agenda(navegador, client, celular=True)
    try:
        aba.locator("button[data-modo='rua']").click()
        painel = aba.locator("#cac-conteudo")
        aba.locator(".cac-ag-proximos").wait_for()
        titulos = painel.locator("h3").all_inner_texts()
        assert "Atrasados" in titulos and "Por vir" in titulos and "Para hoje" not in titulos
        # No quarteirão, a linha do tempo fica recolhida para as casas virem primeiro.
        aba.locator(".cac-linha-bloco").first.click()
        resumo = aba.locator(".cac-ag-rua summary").first
        assert resumo.inner_text().endswith("Agendamentos (1)") and not aba.locator(".cac-ag-rua .cac-ag").is_visible()
        resumo.click()
        assert "Atrasado há 3 dias" in aba.locator(".cac-ag-rua .cac-ag").inner_text()
        assert not erros, erros
    finally:
        contexto.close()


def test_na_janela_da_para_trocar_so_a_parte_que_falta(navegador, client, base):
    """O caso do 530: uma parte concluída em outubro e a outra ainda em aberto."""
    from datetime import datetime, timedelta, timezone

    from extensions import db

    ana, bia = _casa.agente(), _casa.agente("bia@example.test", "Bia Souza")
    _casa.entrar(client, ana)
    antes = datetime.now(timezone.utc) - timedelta(days=47)
    _casa.agendamento(base["a"], -47, ana, parte="NE")
    _casa.agendamento(base["a"], -47, ana, parte="SO", concluido_em=antes, concluido_por=ana.name, concluido_por_id=ana.id)
    contexto, aba, erros = _abrir_agenda(navegador, client)
    try:
        cartao = aba.locator(".cac-ag")
        assert "Uma parte concluída, falta a outra" in cartao.inner_text()
        assert cartao.locator("button", has_text="Ajustar divisão").count() == 0
        cartao.locator(".cac-ag-mudar").click()
        assert "parte que falta" in aba.locator("#cac-agendar").inner_text()
        _escolher(aba, bia.name)
        _salvar_agenda(aba)
        db.session.expire_all()
        assert {p.parte: p.responsavel for p in _casa.Plano.query.all()} == {"NE": bia.name, "SO": ana.name}
        assert not erros, erros
    finally:
        contexto.close()


def test_com_a_cidade_na_tela_o_numero_dos_agendados_aparece(navegador, client, base):
    """O limite de números na tela era gasto com quarteirões livres e deixava os agendados sem número."""
    ana = _casa.agente()
    _casa.entrar(client, ana)
    blocos = list(_casa.servico.indice()["blocos"].values())
    for posicao in (0, 300, 600, len(blocos) - 1):
        _casa.agendamento(blocos[posicao]["id"], -3, ana)
    contexto, aba, erros = _abrir_agenda(navegador, client)
    try:
        aba.set_viewport_size({"width": 1900, "height": 1200})
        aba.locator("#cac-cidade").click()
        aba.wait_for_function("() => document.querySelectorAll('.cac-rotulo-atrasado').length === 4")
        assert not erros, erros
    finally:
        contexto.close()


def test_numeros_dos_quarteiroes_permanecem_visiveis_sem_os_pontos_das_casas(navegador, client, base):
    _casa.entrar(client, _casa.agente())
    contexto, aba, erros = _abrir_agenda(navegador, client)
    try:
        aba.set_viewport_size({"width": 1900, "height": 1200})
        aba.wait_for_function("() => CasaACasa.estado.alvosCasas.length > 0")
        aba.evaluate("""() => {
            const mapa = CasaACasa.estado.mapa;
            mapa.setZoom(15.5, {animate: false});
        }""")
        aba.wait_for_function("() => CasaACasa.estado.alvosCasas.length === 0")
        assert aba.locator(".cac-rotulo-livre.compacto b").count() > 100
        assert not erros, erros
    finally:
        contexto.close()


def test_admin_exclui_dados_de_teste_pelo_cartao_da_agenda(navegador, client, base):
    _casa.entrar(client, _casa.agente())
    assert _casa.enviar(client, _casa.visita(base["a"], data=_casa.em(-1))).json["novas"] == 1
    _casa.entrar(client, _casa.conta("admin-exclusao-ui@example.test", role="admin"))
    contexto, aba, erros = _abrir_agenda(navegador, client, celular=True)
    try:
        cartao = aba.locator(".cac-ag")
        aba.wait_for_function("() => CasaACasa.estado.planos.length === 1", timeout=5000)
        assert _momento(aba, "atrasados") == 1
        assert not erros, erros
        botao = cartao.get_by_role("button", name="Excluir dados de teste")
        botao.click(timeout=5000)
        janela = aba.get_by_role("dialog", name="Excluir dados de teste")
        janela.get_by_text("1 visita · 1 registro de agenda", exact=False).wait_for()
        assert janela.get_by_label("Data dos registros").input_value() == _casa.em(-1)
        janela.get_by_role("button", name="Cancelar").click()
        assert _casa.Plano.query.count() == 1

        botao.click(timeout=5000)
        janela.get_by_role("button", name="Confirmar exclusão").click()
        aba.get_by_text("Dados de teste excluídos.", exact=True).wait_for()
        assert janela.count() == cartao.count() == _casa.Plano.query.count() == 0
        assert _casa.Visita.query.one().excluido_em is not None
        assert not erros, erros
    finally:
        contexto.close()


# ---------------------------------------------------------------------------
# Deslizar o dedo no painel troca de aba
# ---------------------------------------------------------------------------

_DESLIZAR = """([dx, dy, seletor]) => {
  const alvo = document.querySelector(seletor), caixa = alvo.getBoundingClientRect();
  const x = caixa.left + caixa.width / 2, y = caixa.top + Math.min(caixa.height / 2, 80);
  const toque = (cx, cy) => new Touch({ identifier: 1, target: alvo, clientX: cx, clientY: cy });
  const evento = (tipo, t, lista) => alvo.dispatchEvent(new TouchEvent(tipo, { bubbles: true, cancelable: true,
    touches: lista ? [t] : [], targetTouches: lista ? [t] : [], changedTouches: [t] }));
  evento('touchstart', toque(x, y), true);
  evento('touchmove', toque(x + dx / 2, y + dy / 2), true);
  evento('touchend', toque(x + dx, y + dy), false);
}"""


def _aba_escolhida(aba):
    return aba.locator("#cac-abas [aria-selected='true']").inner_text()


def test_deslizar_no_painel_troca_de_aba_sem_atrapalhar_a_rolagem(navegador, client, base):
    _casa.entrar(client, _casa.agente())
    contexto = navegador.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                     service_workers="block")
    contexto.add_init_script("localStorage.setItem('cac:prefs:v1', JSON.stringify({modo: 'rua', painel: true}))")
    contexto.route("**/*", _tratar(client))
    aba = contexto.new_page()
    erros: list[str] = []
    aba.on("pageerror", lambda e: erros.append(str(e)))
    try:
        aba.goto(ORIGEM + TELA)
        aba.wait_for_function("() => window.CasaACasa && window.CasaACasa.estado.blocos.length > 0")
        assert "Missão" in _aba_escolhida(aba)

        aba.evaluate(_DESLIZAR, [-160, 10, "#cac-conteudo"])        # para a esquerda: a aba seguinte
        assert "Quarteirão" in _aba_escolhida(aba)
        aba.evaluate(_DESLIZAR, [-160, -8, "#cac-conteudo"])
        assert "Equipe" in _aba_escolhida(aba)
        aba.evaluate(_DESLIZAR, [-160, 0, "#cac-conteudo"])         # na última: fica (não dá a volta)
        assert "Equipe" in _aba_escolhida(aba)
        aba.evaluate(_DESLIZAR, [160, 0, "#cac-conteudo"])          # para a direita: volta
        assert "Quarteirão" in _aba_escolhida(aba)

        # Rolar a lista (gesto mais vertical) e um toque curto não trocam de aba.
        aba.evaluate(_DESLIZAR, [-90, 200, "#cac-conteudo"])
        aba.evaluate(_DESLIZAR, [-20, 0, "#cac-conteudo"])
        assert "Quarteirão" in _aba_escolhida(aba)

        # Teclado: setas nas abas.
        aba.locator("#cac-abas [aria-selected='true']").focus()
        aba.keyboard.press("ArrowLeft")
        assert "Missão" in _aba_escolhida(aba)
        assert aba.evaluate("() => document.activeElement.getAttribute('aria-selected')") == "true"
        assert not erros, erros
    finally:
        contexto.close()

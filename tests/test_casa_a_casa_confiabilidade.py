"""Casa a Casa no navegador: nada do que o agente anotou na rua pode se perder.

O aplicativo substitui a ficha de papel. Estes testes simulam o que acontece com o celular na rua:
duas abas abertas, sem internet, página recarregada pelo sistema, registro recusado pelo servidor e outro
agente registrando a mesma casa com a ficha aberta. Em nenhum caso a anotação pode sumir sem a pessoa ver.

Roda a tela de verdade num Chromium (mesmo esquema de ``test_casa_a_casa_navegador``). Sem Playwright/Chromium
o arquivo é pulado.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "_casa_a_casa_navegador_confiabilidade", Path(__file__).resolve().parent / "test_casa_a_casa_navegador.py")
_tela = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_tela)
_casa = _tela._casa
base = _tela.base            # fixtures reaproveitadas
navegador = _tela.navegador

FILA = "() => JSON.parse(localStorage.getItem('cac:fila:v1') || '[]')"


def _abrir(navegador, client, init=None):
    """Tela no computador, no modo Rua, perto das casas fictícias do primeiro quarteirão."""
    cy, cx = _tela._centro_do_quarteirao()
    _casa.entrar(client, _casa.agente())
    contexto = navegador.new_context(service_workers="block", **_tela.COMPUTADOR)
    contexto.add_init_script(
        "if (!localStorage.getItem('cac:prefs:v1')) localStorage.setItem('cac:prefs:v1', "
        "JSON.stringify({modo: 'rua', painel: false, vista: [%r, %r, 19.5]}));" % (cy, cx) + (init or ""))
    contexto.route("**/*", _tela._tratar(client))
    return contexto


def _pagina(contexto):
    aba = contexto.new_page()
    erros: list[str] = []
    aba.on("pageerror", lambda e: erros.append(str(e)))
    aba.goto(_tela.ORIGEM + _tela.TELA)
    aba.wait_for_function("() => window.CasaACasa && window.CasaACasa.estado.blocos.length > 0")
    return aba, erros


def _abrir_casa(aba, numero):
    x, y = _tela._meio(aba.locator(".cac-casa span", has_text=numero).first)
    aba.mouse.click(x, y)
    return _tela._ficha_aberta(aba)


def _registrar(aba, numero, situacao="FECHADO", observacao=None, escolha=None):
    if _abrir_casa(aba, numero) == "Qual imóvel?":  # números empilhados no mesmo ponto
        aba.locator(".cac-escolha .cac-linha-casa").filter(has_text=escolha).click()
        aba.wait_for_function("() => document.getElementById('cac-ficha-titulo').textContent !== 'Qual imóvel?'")
    aba.locator(f".cac-situacoes button[data-id='{situacao}']").click()
    if observacao is not None:
        aba.locator("#cac-ficha textarea[aria-label='Observação']").fill(observacao)
    aba.locator(".cac-ficha-acoes").get_by_role("button", name="Salvar", exact=True).click()
    aba.locator("#cac-ficha").wait_for(state="hidden")


def test_duas_abas_sem_internet_nao_apagam_as_visitas_uma_da_outra(navegador, client, base):
    """O agente abre o Casa a Casa de novo pelo atalho e fica com duas abas. Antes, cada aba regravava a fila
    inteira que tinha na memória e apagava a visita que a outra tinha acabado de guardar."""
    from models.entomologia import EntomologiaVisitaDomiciliar as V

    contexto = _abrir(navegador, client)
    try:
        primeira, erros1 = _pagina(contexto)
        segunda, erros2 = _pagina(contexto)
        _tela._caixa(primeira.locator(".cac-casa span", has_text="10").first)
        _tela._caixa(segunda.locator(".cac-casa span", has_text="12").first)
        contexto.set_offline(True)
        for aba in (primeira, segunda):
            aba.evaluate("() => window.dispatchEvent(new Event('offline'))")

        _registrar(primeira, "10")
        _registrar(segunda, "12")
        _registrar(primeira, "5·F", escolha="Fundos")  # a primeira aba grava de novo depois da segunda
        imoveis = sorted(v["imovel"] for v in primeira.evaluate(FILA))
        assert imoveis == ["1001", "1002", "1003-fundos"], imoveis
        # A outra aba também passa a mostrar o que foi anotado na primeira.
        segunda.wait_for_function("() => window.CasaACasa.estado.fila.length === 3")

        contexto.set_offline(False)
        segunda.close()  # o sistema fecha uma das abas: o que ela guardou sobe pela outra
        primeira.evaluate("() => window.dispatchEvent(new Event('online'))")
        _tela._fila_vazia(primeira)
        assert sorted(v.imovel for v in V.query.all()) == ["1001", "1002", "1003-fundos"]
        assert not erros1 and not erros2, erros1 + erros2
    finally:
        contexto.close()


def test_registro_recusado_fica_guardado_ate_a_pessoa_decidir(navegador, client, base):
    """Recusado pelo servidor (quarteirão que saiu da malha, por exemplo): antes um toque em "Entendi" apagava
    a visita para sempre. Agora a faixa mostra qual é, permite tentar de novo e só descarta com confirmação."""
    from models.entomologia import EntomologiaVisitaDomiciliar as V

    ruim = {"uuid": "visita-recusada-1", "bloco": "quarteirao-que-saiu", "imovel": "1001", "data": "2026-01-01",
            "situacao": "FECHADO", "logradouro": "Rua Um", "numero": "10", "horario": "2026-01-01T12:00:00Z"}
    contexto = _abrir(navegador, client, "if (!sessionStorage.getItem('semeado')) { sessionStorage.setItem('semeado', '1'); "
                      "localStorage.setItem('cac:fila:v1', JSON.stringify([%s])); }" % json.dumps(ruim))
    try:
        aba, erros = _pagina(contexto)
        faixa = aba.locator("#cac-faixa")
        faixa.wait_for()
        texto = faixa.inner_text()
        assert "Rua Um, 10" in texto and "Quarteirão desconhecido" in texto, texto
        assert aba.evaluate(FILA) == []

        # Cancelar a confirmação não apaga nada.
        aba.once("dialog", lambda dialogo: dialogo.dismiss())
        faixa.get_by_role("button", name="Descartar").click()
        assert len(aba.evaluate("() => JSON.parse(localStorage.getItem('cac:recusadas:v1'))")) == 1

        # Tentar de novo devolve para a fila (e o servidor recusa outra vez, sem perder).
        faixa.get_by_role("button", name="Tentar de novo").click()
        aba.wait_for_function("() => JSON.parse(localStorage.getItem('cac:recusadas:v1') || '[]').length === 1"
                              " && JSON.parse(localStorage.getItem('cac:fila:v1') || '[]').length === 0")
        assert V.query.count() == 0

        aba.once("dialog", lambda dialogo: dialogo.accept())
        faixa.get_by_role("button", name="Descartar").click()
        aba.wait_for_function("() => JSON.parse(localStorage.getItem('cac:recusadas:v1') || '[]').length === 0")
        assert faixa.is_hidden()
        assert not erros, erros
    finally:
        contexto.close()


def test_conclusao_recusada_nao_trava_o_resto_da_fila(navegador, client, base):
    """Uma conclusão que o servidor recusa ficava sendo reenviada para sempre e segurava tudo o que vinha
    depois (outras conclusões, tipos de problema e solicitações com foto)."""
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q

    acoes = [{"acao": "concluir", "blocos": ["quarteirao-que-saiu"]}, {"acao": "concluir", "blocos": [base["a"]]}]
    contexto = _abrir(navegador, client, "if (!sessionStorage.getItem('semeado')) { sessionStorage.setItem('semeado', '1'); "
                      "localStorage.setItem('cac:acoes:v1', %s); }" % json.dumps(json.dumps(acoes)))
    try:
        aba, erros = _pagina(contexto)
        aba.wait_for_function("() => JSON.parse(localStorage.getItem('cac:acoes:v1') || '[]').length === 0", timeout=8000)
        assert Q.query.filter(Q.bloco == base["a"], Q.concluido_em.isnot(None)).count() == 1
        recusadas = aba.evaluate("() => JSON.parse(localStorage.getItem('cac:recusadas:v1') || '[]')")
        assert len(recusadas) == 1 and recusadas[0]["acao"]["blocos"] == ["quarteirao-que-saiu"]
        assert "Conclusão" in aba.locator("#cac-faixa").inner_text()
        assert not erros, erros
    finally:
        contexto.close()


def test_ficha_preenchida_volta_depois_que_a_pagina_recarrega(navegador, client, base):
    """No celular, trocar de aplicativo (WhatsApp, câmera) pode fazer o navegador descartar a aba. A ficha que
    estava sendo preenchida volta como estava, em vez de sumir como uma folha de papel arrancada."""
    from models.entomologia import EntomologiaVisitaDomiciliar as V

    contexto = _abrir(navegador, client)
    try:
        aba, erros = _pagina(contexto)
        assert _abrir_casa(aba, "10") == "Rua Um, 10"
        aba.locator(".cac-situacoes button[data-id='TRABALHADO']").click()
        aba.get_by_role("button", name="Mais em Existentes").click()
        aba.get_by_role("button", name="Mais em Existentes").click()
        aba.locator("#cac-ficha textarea[aria-label='Observação']").fill("caixa d'água sem tampa")

        aba.reload()
        assert _tela._ficha_aberta(aba) == "Rua Um, 10"
        assert aba.locator(".cac-situacoes button[data-id='TRABALHADO']").get_attribute("aria-checked") == "true"
        assert aba.locator("input[aria-label='Existentes']").input_value() == "2"
        assert aba.locator("#cac-ficha textarea[aria-label='Observação']").input_value() == "caixa d'água sem tampa"
        assert "recuperada" in aba.locator("#cac-avisos").inner_text().lower()

        aba.locator(".cac-ficha-acoes").get_by_role("button", name="Salvar", exact=True).click()
        _tela._fila_vazia(aba)
        visita = V.query.one()
        assert (visita.situacao, visita.recipientes_existentes, visita.observacao) == ("TRABALHADO", 2, "caixa d'água sem tampa")
        # Salvo, o rascunho some: recarregar não reabre a ficha.
        aba.reload()
        aba.wait_for_function("() => window.CasaACasa && window.CasaACasa.estado.blocos.length > 0")
        aba.wait_for_timeout(500)
        assert aba.locator("#cac-ficha").is_hidden()
        assert not erros, erros
    finally:
        contexto.close()


def test_imovel_fora_da_lista_meio_preenchido_tambem_volta(navegador, client, base):
    contexto = _abrir(navegador, client)
    try:
        aba, erros = _pagina(contexto)
        mapa = aba.locator("#cac-mapa").bounding_box()
        _tela._caixa(aba.locator(".cac-casa span", has_text="10").first)
        aba.mouse.click(mapa["x"] + mapa["width"] / 2, mapa["y"] + mapa["height"] / 2 + 110)
        aba.locator("button", has_text="Imóvel que não está na lista").first.click()
        aba.locator("#cac-nova-numero").fill("99")
        aba.locator("#cac-nova-complemento").fill("Fundos")
        aba.locator(".cac-situacoes button[data-id='RECUSADO'], .cac-situacoes button[data-id='FECHADO']").first.click()

        aba.reload()
        assert _tela._ficha_aberta(aba) == "Imóvel que não está na lista"
        assert aba.locator("#cac-nova-numero").input_value() == "99"
        assert aba.locator("#cac-nova-complemento").input_value() == "Fundos"
        assert aba.locator(".cac-situacoes button[aria-checked='true']").count() == 1
        assert not erros, erros
    finally:
        contexto.close()


def test_ficha_descartada_nao_volta_ao_recarregar(navegador, client, base):
    contexto = _abrir(navegador, client)
    try:
        aba, erros = _pagina(contexto)
        _abrir_casa(aba, "10")
        aba.locator(".cac-situacoes button[data-id='FECHADO']").click()
        aba.once("dialog", lambda dialogo: dialogo.accept())  # "Sair sem salvar?"
        aba.locator("#cac-ficha-fechar").click()
        aba.locator("#cac-ficha").wait_for(state="hidden")
        aba.reload()
        aba.wait_for_function("() => window.CasaACasa && window.CasaACasa.estado.blocos.length > 0")
        aba.wait_for_timeout(500)
        assert aba.locator("#cac-ficha").is_hidden()
        assert not erros, erros
    finally:
        contexto.close()


def test_visita_de_outro_agente_com_a_ficha_aberta_nao_obriga_a_refazer(navegador, client, base):
    """Outro agente registra a mesma casa enquanto a ficha está aberta. Antes o Salvar só dizia para reabrir a
    ficha, e tudo o que tinha sido marcado precisava ser feito de novo."""
    from models.entomologia import EntomologiaVisitaDomiciliar as V

    contexto = _abrir(navegador, client)
    try:
        aba, erros = _pagina(contexto)
        _abrir_casa(aba, "10")
        aba.locator(".cac-situacoes button[data-id='TRABALHADO']").click()
        aba.locator("#cac-ficha textarea[aria-label='Observação']").fill("minha anotação")
        with aba.expect_response(lambda r: "/casa-a-casa/estado" in r.url):
            assert _casa.enviar(client, _casa.visita(base["a"], imovel="1001", uuid="visita-do-colega",
                                                     situacao="FECHADO")).status_code == 200
            aba.evaluate("() => window.dispatchEvent(new Event('online'))")
        aba.wait_for_timeout(300)
        mensagens: list[str] = []

        def aceitar(dialogo):
            mensagens.append(dialogo.message)
            dialogo.accept()
        aba.once("dialog", aceitar)
        aba.locator(".cac-ficha-acoes").get_by_role("button", name="Salvar", exact=True).click()
        aba.locator("#cac-ficha").wait_for(state="hidden")
        assert mensagens and "outro registro" in mensagens[0].lower()
        _tela._fila_vazia(aba)
        assert V.query.filter_by(observacao="minha anotação").count() == 1
        assert not erros, erros
    finally:
        contexto.close()


def test_telefone_incompleto_nao_derruba_a_visita_e_fica_marcado_para_corrigir(navegador, client, base):
    """Telefone do morador anotado pela metade: antes o botão Incluir recusava e, se chegasse assim ao servidor,
    a visita inteira era recusada. Agora tudo é guardado como foi anotado e fica marcado para corrigir."""
    from models.entomologia import EntomologiaImovelMorador as Morador, EntomologiaVisitaDomiciliar as V

    contexto = _abrir(navegador, client)
    try:
        aba, erros = _pagina(contexto)
        _abrir_casa(aba, "10")
        aba.locator(".cac-moradores summary").click()
        aba.locator("input[aria-label='Nome do morador']").fill("Maria")
        aba.locator("input[aria-label='Telefone do morador']").fill("9999")
        aba.locator(".cac-morador-novo button").click()
        assert "Maria" in aba.locator(".cac-moradores-lista").inner_text()
        aba.locator(".cac-situacoes button[data-id='FECHADO']").click()
        aba.locator(".cac-ficha-acoes").get_by_role("button", name="Salvar", exact=True).click()
        _tela._fila_vazia(aba)
        assert V.query.count() == 1
        morador = Morador.query.one()
        assert (morador.nome, morador.telefone) == ("Maria", "9999")
        assert "Para conferir" in aba.locator("#cac-faixa").inner_text()

        # Na ficha, o telefone aparece para conferir; corrigir mantém o mesmo morador.
        _abrir_casa(aba, "10")
        aba.locator(".cac-moradores summary").click()
        item = aba.locator(".cac-moradores-lista li.conferir")
        item.wait_for()
        assert "telefone incompleto" in item.inner_text()
        item.get_by_role("button", name="Corrigir").click()
        aba.locator("input[aria-label='Telefone do morador']").fill("(16) 99999-1234")
        aba.locator(".cac-morador-novo button", has_text="Salvar correção").click()
        assert aba.locator(".cac-moradores-lista li.conferir").count() == 0
        aba.locator(".cac-situacoes button[data-id='TRABALHADO']").click()
        aba.locator(".cac-ficha-acoes").get_by_role("button", name="Salvar", exact=True).click()
        _tela._fila_vazia(aba)
        from extensions import db
        db.session.expire_all()
        assert [(m.uuid_local, m.telefone) for m in Morador.query.all()] == [(morador.uuid_local, "16999991234")]

        aba.locator("#cac-faixa").get_by_role("button", name="Entendi").click()
        assert aba.locator("#cac-faixa").is_hidden()
        assert not erros, erros
    finally:
        contexto.close()

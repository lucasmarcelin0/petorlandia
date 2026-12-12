"""Laudo de imagem em Word (.docx), editável, no mesmo modelo do PDF.

Espelha ``services/laudo_imagem_pdf.py``: logotipo da clínica laudante no
canto, título do exame e quadro do paciente repetidos em todas as páginas
(no cabeçalho do Word), achados por órgão, impressão diagnóstica, assinatura
com CRMV, aviso de interpretação no rodapé e páginas de imagens em grade
2 x 3. O texto e os dados do paciente vêm das mesmas funções do PDF para os
dois arquivos nunca divergirem.
"""
from __future__ import annotations

from io import BytesIO

from services.laudo_imagem_pdf import (
    AVISO_PADRAO,
    MAX_IMAGENS,
    _ROTULO,
    _clinica_laudante,
    _nome,
    dados_paciente,
    nome_arquivo,
)
from services.receita_docx import (
    MIMETYPE_DOCX,
    _borda,
    _campo_pagina,
    _largura_celulas,
    _limpo,
    _paragrafo,
    _run,
    _tabela_sem_bordas,
)
from services.receita_pdf import _carregar_logo

__all__ = ['MIMETYPE_DOCX', 'gerar_docx_laudo_imagem', 'nome_arquivo_docx']

_TEXTO = '#1f2328'
_SUAVE = '#5f6670'
_LINHA = '#3a3f45'

# Mesma página do PDF: A4, margens laterais de 1,8 cm, corpo entre 6,3 cm
# (cabeçalho com o quadro do paciente) e 3,0 cm (aviso e numeração).
_MARGEM_X_CM = 1.8
_TOPO_CM = 6.3
_BASE_CM = 3.0
_LARGURA_CM = 21 - 2 * _MARGEM_X_CM
_ESPACO_IMAGEM_CM = 0.35


def nome_arquivo_docx(exame) -> str:
    nome = nome_arquivo(exame)
    return (nome[:-len('.pdf')] if nome.lower().endswith('.pdf') else nome) + '.docx'


def _crmv(exame):
    crmv = getattr(exame, 'profissional_crmv', None)
    if crmv and not crmv.upper().startswith('CRMV'):
        crmv = f'CRMV {crmv}'
    return crmv


def _cabecalho(secao, *, clinica, logo, titulo, campos):
    """Logotipo, título e quadro do paciente: o Word repete em toda página."""
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
    from docx.shared import Cm, Pt

    # Alturas fixas: o cabeçalho cabe na margem de 6,3 cm, como no PDF, e
    # o corpo começa na mesma altura (a grade de imagens depende disso).
    cabecalho = secao.header
    cabecalho.is_linked_to_previous = False
    largura = Cm(_LARGURA_CM)

    topo = cabecalho.paragraphs[0]
    topo.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    topo.paragraph_format.space_after = Pt(0)
    if logo:
        dados_logo, largura_px, altura_px = logo
        escala = 2.4 / max(largura_px, altura_px, 1)
        topo.add_run().add_picture(
            BytesIO(dados_logo), width=Cm(largura_px * escala), height=Cm(altura_px * escala),
        )
        espaco_titulo = Cm(max(0.15, 2.5 - 2.4 * altura_px / max(largura_px, altura_px, 1)))
    else:
        if clinica is not None and clinica.nome:
            _run(topo, clinica.nome, tamanho=9, negrito=True, cor=_SUAVE)
        espaco_titulo = Cm(2.0)

    titulo_p = _paragrafo(cabecalho, titulo, tamanho=13, negrito=True, cor=_TEXTO, depois=2)
    titulo_p.paragraph_format.space_before = espaco_titulo
    titulo_p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    titulo_p.paragraph_format.line_spacing = Pt(16)
    _borda(titulo_p._p.get_or_add_pPr(), ['bottom'], cor=_LINHA, espessura=6)

    linhas = (
        ('Paciente', 'Espécie', 'Idade'),
        ('Raça', 'Sexo', None),
        ('Tutor', 'Data', None),
        ('Clínica Veterinária requisitante', None, None),
    )
    quadro = cabecalho.add_table(rows=len(linhas), cols=3, width=largura)
    _tabela_sem_bordas(quadro)
    _sem_margem_lateral(quadro)
    quadro.autofit = False
    _largura_celulas(quadro, [Cm(_LARGURA_CM * 0.48), Cm(_LARGURA_CM * 0.30), Cm(_LARGURA_CM * 0.22)])
    for linha, rotulos in zip(quadro.rows, linhas):
        linha.height = Cm(0.45)
        linha.height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
        celulas = linha.cells
        if rotulos[1] is None and rotulos[2] is None:
            # A clínica requisitante ocupa a linha inteira, como no PDF.
            celulas = [celulas[0].merge(celulas[2])]
        for celula, rotulo in zip(celulas, rotulos):
            celula.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            paragrafo = celula.paragraphs[0]
            paragrafo.paragraph_format.space_after = Pt(0)
            paragrafo.paragraph_format.line_spacing = 1.0
            if not rotulo:
                continue
            _run(paragrafo, f'{rotulo}: ', tamanho=9.5, cor=_TEXTO)
            _run(paragrafo, _limpo(campos.get(rotulo)) or '-', tamanho=9.5, negrito=True, cor=_TEXTO)

    fecho = _paragrafo(cabecalho, depois=0)
    fecho.paragraph_format.space_before = Pt(0)
    fecho.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    fecho.paragraph_format.line_spacing = Pt(2)
    _borda(fecho._p.get_or_add_pPr(), ['top'], cor=_LINHA, espessura=6)


def _sem_margem_lateral(tabela):
    """Texto da tabela alinhado à margem, como o título acima dela."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    margens = OxmlElement('w:tblCellMar')
    for lado in ('top', 'left', 'bottom', 'right'):
        item = OxmlElement(f'w:{lado}')
        item.set(qn('w:w'), '0')
        item.set(qn('w:type'), 'dxa')
        margens.append(item)
    tabela._tbl.tblPr.append(margens)


def _rodape(secao, *, aviso, protocolo):
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
    from docx.shared import Cm, Pt

    rodape = secao.footer
    rodape.is_linked_to_previous = False
    texto_aviso = rodape.paragraphs[0]
    texto_aviso.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    texto_aviso.paragraph_format.space_after = Pt(4)
    texto_aviso.paragraph_format.line_spacing = 1.0
    _run(texto_aviso, _limpo(aviso), tamanho=7.5, cor=_SUAVE)

    linha = rodape.add_paragraph()
    linha.paragraph_format.space_after = Pt(0)
    linha.paragraph_format.tab_stops.add_tab_stop(Cm(_LARGURA_CM), WD_TAB_ALIGNMENT.RIGHT)
    _run(linha, 'Laudo disponível no Portal de Resultados do PetOrlândia', tamanho=7, cor=_SUAVE)
    _run(linha, f'\tProtocolo {protocolo} · pág. ' if protocolo else '\tpág. ', tamanho=7, cor=_SUAVE)
    _campo_pagina(linha, 7, cor=_SUAVE)


def _texto_do_laudo(documento, exame, profissional_nome, crmv):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    for linha in _limpo(getattr(exame, 'descricao', None)).splitlines():
        linha = linha.strip()
        if not linha:
            continue
        if linha.startswith('*'):
            paragrafo = _paragrafo(documento, depois=3)
            paragrafo.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            run = _run(paragrafo, linha, tamanho=8, cor=_SUAVE)
            run.italic = True
            continue
        paragrafo = _paragrafo(documento, depois=3)
        paragrafo.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        casado = _ROTULO.match(linha)
        if casado and casado.group(2):
            _run(paragrafo, f'{casado.group(1)}: ', tamanho=9, negrito=True, cor=_TEXTO)
            _run(paragrafo, casado.group(2), tamanho=9, cor=_TEXTO)
        else:
            _run(paragrafo, linha, tamanho=9, cor=_TEXTO)

    impressao = [
        linha.strip()
        for linha in _limpo(getattr(exame, 'impressao_diagnostica', None)).splitlines()
        if linha.strip()
    ]
    if impressao:
        _paragrafo(documento, 'Impressão diagnóstica:', tamanho=10, negrito=True, cor=_TEXTO,
                   antes=6, depois=3, junto_do_proximo=True)
        for indice, linha in enumerate(impressao):
            item = _paragrafo(documento, linha, tamanho=9, cor=_TEXTO, depois=1,
                              junto_do_proximo=indice < len(impressao) - 1)
            item.paragraph_format.left_indent = Pt(8)

    # Assinatura: o bloco não se separa entre páginas.
    assinatura = [
        (profissional_nome, True),
        ('Médico veterinário', False),
        (crmv, False),
    ]
    assinatura = [(texto, negrito) for texto, negrito in assinatura if texto]
    espaco = _paragrafo(documento, depois=0, junto_do_proximo=True)
    espaco.paragraph_format.space_before = Cm(0.9)
    for indice, (texto, negrito) in enumerate(assinatura):
        _paragrafo(documento, texto, tamanho=9, negrito=negrito, cor=_TEXTO,
                   alinhamento=WD_ALIGN_PARAGRAPH.CENTER, depois=0,
                   junto_do_proximo=indice < len(assinatura) - 1)


def _grade_imagens(documento, imagens: list[bytes]):
    """Páginas com até 6 imagens (2 colunas x 3 linhas), como no PDF."""
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
    from docx.oxml import OxmlElement
    from docx.shared import Cm, Pt
    from PIL import Image as PILImage

    altura_util = 29.7 - _TOPO_CM - _BASE_CM - 0.6
    largura_celula = _LARGURA_CM / 2 - _ESPACO_IMAGEM_CM
    altura_celula = altura_util / 3 - _ESPACO_IMAGEM_CM
    for inicio in range(0, len(imagens), 6):
        # A quebra fica num parágrafo de 1 pt: a página nova é toda da grade.
        quebra = documento.add_paragraph()
        quebra.paragraph_format.space_before = Pt(0)
        quebra.paragraph_format.space_after = Pt(0)
        quebra.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        quebra.paragraph_format.line_spacing = Pt(1)
        run = quebra.add_run()
        run.font.size = Pt(1)
        run.add_break(WD_BREAK.PAGE)
        grupo = imagens[inicio:inicio + 6]
        tabela = documento.add_table(rows=(len(grupo) + 1) // 2, cols=2)
        _tabela_sem_bordas(tabela)
        _sem_margem_lateral(tabela)
        tabela.alignment = WD_TABLE_ALIGNMENT.CENTER
        tabela.autofit = False
        _largura_celulas(tabela, [Cm(largura_celula + _ESPACO_IMAGEM_CM)] * 2)
        for linha in tabela.rows:
            linha.height = Cm(altura_celula + _ESPACO_IMAGEM_CM)
            linha.height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
            # Uma linha da grade nunca é partida entre páginas.
            tr_pr = linha._tr.get_or_add_trPr()
            tr_pr.append(OxmlElement('w:cantSplit'))
        for posicao, dados in enumerate(grupo):
            with PILImage.open(BytesIO(dados)) as img:
                largura_px, altura_px = img.size
            escala = min(largura_celula / largura_px, altura_celula / altura_px)
            celula = tabela.cell(posicao // 2, posicao % 2)
            celula.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            paragrafo = celula.paragraphs[0]
            paragrafo.alignment = WD_ALIGN_PARAGRAPH.CENTER
            paragrafo.paragraph_format.space_after = Pt(0)
            paragrafo.paragraph_format.line_spacing = 1.0
            paragrafo.add_run().add_picture(
                BytesIO(dados), width=Cm(largura_px * escala), height=Cm(altura_px * escala),
            )


def gerar_docx_laudo_imagem(exame, imagens: list[bytes] | None = None, *, aviso: str | None = None) -> bytes:
    """Bytes do Word do laudo. ``imagens`` já passadas por ``preparar_imagem``."""
    from docx import Document
    from docx.shared import Cm, Pt

    from services.receita_docx import _cor

    imagens = list(imagens or [])[:MAX_IMAGENS]
    clinica = _clinica_laudante(exame)
    logo = _carregar_logo(clinica) if clinica else None
    titulo = (getattr(exame, 'titulo', None) or getattr(exame, 'tipo_exame', None) or 'Laudo de imagem').strip()
    campos = dict(dados_paciente(exame, clinica))
    profissional_nome = getattr(exame, 'profissional_nome', None) or _nome(exame, 'profissional')

    documento = Document()
    secao = documento.sections[0]
    secao.page_width, secao.page_height = Cm(21), Cm(29.7)
    secao.left_margin = secao.right_margin = Cm(_MARGEM_X_CM)
    secao.top_margin = Cm(_TOPO_CM)
    secao.bottom_margin = Cm(_BASE_CM)
    secao.header_distance = Cm(1.2)
    secao.footer_distance = Cm(0.5)

    normal = documento.styles['Normal']
    normal.font.name = 'Arial'
    normal.font.size = Pt(9)
    normal.font.color.rgb = _cor(_TEXTO)
    normal.paragraph_format.space_after = Pt(3)
    normal.paragraph_format.line_spacing = 1.15

    _cabecalho(secao, clinica=clinica, logo=logo, titulo=titulo, campos=campos)
    _rodape(secao, aviso=aviso or AVISO_PADRAO, protocolo=getattr(exame, 'id', None))

    _texto_do_laudo(documento, exame, profissional_nome, _crmv(exame))
    if imagens:
        _grade_imagens(documento, imagens)

    propriedades = documento.core_properties
    propriedades.title = _limpo(titulo)
    propriedades.author = _limpo(profissional_nome or getattr(clinica, 'nome', None) or 'PetOrlândia')
    propriedades.subject = _limpo(getattr(exame, 'tipo_exame', None) or 'Laudo de imagem')
    propriedades.comments = 'Gerado pelo PetOrlândia'

    saida = BytesIO()
    documento.save(saida)
    return saida.getvalue()

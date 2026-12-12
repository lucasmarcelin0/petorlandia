"""Laudo de imagem em Word (.docx), editável, no modelo dos laudos do laudante.

Segue o modelo do PDF do laudo da RS Serviços Veterinários (medidas tiradas
do próprio PDF): logotipo no canto direito, título e quadro do paciente em
Calibri, separados por linhas de sublinhado, repetidos no cabeçalho de toda
página; achados em Arial 9 justificado com o órgão em negrito; impressão
diagnóstica em negrito; assinatura (imagem) com nome e CRMV; aviso de
interpretação no rodapé e páginas de imagens em grade 2 x 3.

Quando o exame tem um PDF anexado, o logotipo, a assinatura e as imagens
saem dele (:func:`elementos_do_pdf`): é o que deixa o Word igual ao PDF que
o laudante já envia. O texto vem do exame, como no PDF.
"""
from __future__ import annotations

import logging
from io import BytesIO

from services.laudo_imagem_pdf import (
    AVISO_PADRAO,
    MAX_IMAGENS,
    _ROTULO,
    _clinica_laudante,
    _nome,
    dados_paciente,
    nome_arquivo,
    preparar_imagem,
)
from services.receita_docx import MIMETYPE_DOCX, _limpo, _tabela_sem_bordas
from services.receita_pdf import _carregar_logo

__all__ = ['LIMITE_PDF_WORD', 'MIMETYPE_DOCX', 'elementos_do_pdf', 'gerar_docx_laudo_imagem', 'nome_arquivo_docx']

logger = logging.getLogger(__name__)

# Medidas do modelo, em pontos (A4 = 595 x 842 pt).
_MARGEM_ESQ = 64
_MARGEM_DIR = 56
_LARGURA = 595.28 - _MARGEM_ESQ - _MARGEM_DIR
_RECUO_CABECALHO = 21  # título, quadro e aviso começam 21 pt para dentro
_TOPO = 227  # primeira linha do texto do laudo
_BASE = 120
_DISTANCIA_CABECALHO = 47
_DISTANCIA_RODAPE = 48
_LOGO = 71
_COLUNAS_QUADRO = (301 - _MARGEM_ESQ, 397 - _MARGEM_ESQ)  # "Espécie", "Idade"
_SUBLINHADO = '_' * 77
_IMAGEM_L, _IMAGEM_A = 200, 150
_GRADE_RECUO = 97 - _MARGEM_ESQ
_GRADE_COLUNA = 201
_GRADE_LINHA = 155
_ASSINATURA_L = 82

_CALIBRI = 'Calibri'
_ARIAL = 'Arial'

LIMITE_PDF_WORD = 40 * 1024 * 1024


def nome_arquivo_docx(exame) -> str:
    nome = nome_arquivo(exame)
    return (nome[:-len('.pdf')] if nome.lower().endswith('.pdf') else nome) + '.docx'


# ---------------------------------------------------------------------------
# Logotipo, assinatura e imagens do PDF anexado
# ---------------------------------------------------------------------------

def _multiplicar(a, b):
    return (
        a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
        a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
        a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5],
    )


def _percorrer(leitor, conteudo, recursos, ctm, saida, pagina, profundidade=0):
    """Imagens desenhadas na página, com posição e tamanho em pontos."""
    from pypdf.generic import ContentStream, IndirectObject

    xobjetos = recursos.get('/XObject') if recursos else None
    xobjetos = xobjetos.get_object() if xobjetos is not None else {}
    pilha = []
    for operandos, operador in ContentStream(conteudo, leitor).operations:
        if operador == b'q':
            pilha.append(ctm)
        elif operador == b'Q':
            ctm = pilha.pop() if pilha else ctm
        elif operador == b'cm' and len(operandos) == 6:
            ctm = _multiplicar(tuple(float(v) for v in operandos), ctm)
        elif operador == b'Do' and operandos:
            referencia = xobjetos.get(operandos[0])
            if referencia is None:
                continue
            objeto = referencia.get_object()
            subtipo = objeto.get('/Subtype')
            if subtipo == '/Image':
                xs = (ctm[4], ctm[4] + ctm[0], ctm[4] + ctm[2], ctm[4] + ctm[0] + ctm[2])
                ys = (ctm[5], ctm[5] + ctm[1], ctm[5] + ctm[3], ctm[5] + ctm[1] + ctm[3])
                saida.append({
                    'pagina': pagina,
                    'id': referencia.idnum if isinstance(referencia, IndirectObject) else id(objeto),
                    'x': min(xs), 'y': min(ys),
                    'l': max(xs) - min(xs), 'a': max(ys) - min(ys),
                    'objeto': objeto,
                })
            elif subtipo == '/Form' and profundidade < 6:
                matriz = tuple(float(v) for v in objeto.get('/Matrix', (1, 0, 0, 1, 0, 0)))
                _percorrer(leitor, objeto, objeto.get('/Resources') or recursos,
                           _multiplicar(matriz, ctm), saida, pagina, profundidade + 1)


def _jpeg(objeto) -> bytes | None:
    try:
        imagem = objeto.decode_as_image()
        buffer = BytesIO()
        imagem.save(buffer, format='PNG')
        return preparar_imagem(buffer.getvalue())
    except Exception as exc:  # noqa: BLE001 - imagem que não abre fica de fora
        logger.warning('Imagem do PDF do laudo ignorada: %s', exc)
        return None


def elementos_do_pdf(dados: bytes | None) -> dict:
    """Logotipo, assinatura e imagens do exame contidos no PDF do laudo.

    - logotipo: imagem pequena no topo da página (repetida no cabeçalho);
    - assinatura: imagem baixa e larga, fora do topo;
    - imagens: as demais imagens grandes, na ordem de leitura.

    Nunca levanta: um PDF que não dá para ler devolve tudo vazio.
    """
    vazio = {'logo': None, 'assinatura': None, 'imagens': []}
    if not dados:
        return vazio
    try:
        from pypdf import PdfReader

        leitor = PdfReader(BytesIO(dados))
        achados = []
        alturas = {}
        for numero, pagina in enumerate(leitor.pages):
            alturas[numero] = float(pagina.mediabox.height)
            conteudo = pagina.get_contents()
            if conteudo is None:
                continue
            _percorrer(leitor, conteudo, pagina.get('/Resources'), (1, 0, 0, 1, 0, 0), achados, numero)
    except Exception as exc:  # noqa: BLE001 - PDF ilegível não impede o Word
        logger.warning('PDF do laudo ilegível para o Word: %s', exc)
        return vazio

    paginas_por_id = {}
    for item in achados:
        paginas_por_id.setdefault(item['id'], set()).add(item['pagina'])

    def no_topo(item):
        return item['y'] + item['a'] > alturas.get(item['pagina'], 842) * 0.8

    logo = None
    candidatos = [i for i in achados if no_topo(i) and i['l'] <= 160 and i['a'] <= 160]
    if candidatos:
        escolhido = max(candidatos, key=lambda i: len(paginas_por_id[i['id']]))
        logo = escolhido

    assinatura = None
    imagens = []
    vistos = {logo['id']} if logo else set()
    for item in sorted(achados, key=lambda i: (i['pagina'], -(i['y'] + i['a']), i['x'])):
        if item['id'] in vistos:
            continue
        largura, altura = item['l'], item['a']
        if (assinatura is None and not no_topo(item) and altura <= 72 and largura <= 300
                and largura >= 2 * altura and len(paginas_por_id[item['id']]) == 1):
            assinatura = item
            vistos.add(item['id'])
        elif largura >= 100 and altura >= 70 and len(imagens) < MAX_IMAGENS:
            imagens.append(item)
            vistos.add(item['id'])

    resultado = {
        'logo': _jpeg(logo['objeto']) if logo else None,
        'assinatura': _jpeg(assinatura['objeto']) if assinatura else None,
        'imagens': [dados_imagem for dados_imagem in (_jpeg(i['objeto']) for i in imagens) if dados_imagem],
    }
    return resultado


# ---------------------------------------------------------------------------
# Auxiliares do Word
# ---------------------------------------------------------------------------

def _tamanho(dados: bytes):
    from PIL import Image as PILImage

    with PILImage.open(BytesIO(dados)) as imagem:
        return imagem.size


def _run(paragrafo, texto, *, fonte=_ARIAL, tamanho=9, negrito=False, italico=False):
    from docx.oxml.ns import qn
    from docx.shared import Pt

    run = paragrafo.add_run(_limpo(texto, aparar=False))
    run.bold = negrito
    run.italic = italico
    run.font.size = Pt(tamanho)
    run.font.name = fonte
    # Sem isto o Word usa a fonte do tema em parte do texto (acentos etc.).
    r_fonts = run._r.get_or_add_rPr().get_or_add_rFonts()
    for atributo in ('w:ascii', 'w:hAnsi', 'w:cs', 'w:eastAsia'):
        r_fonts.set(qn(atributo), fonte)
    return run


def _formato(paragrafo, *, linha=None, antes=0, depois=0, recuo=0, recuo_dir=0, alinhamento=None,
             junto=False):
    from docx.enum.text import WD_LINE_SPACING
    from docx.shared import Pt

    formato = paragrafo.paragraph_format
    formato.space_before = Pt(antes)
    formato.space_after = Pt(depois)
    formato.left_indent = Pt(recuo)
    formato.right_indent = Pt(recuo_dir)
    formato.keep_with_next = junto
    formato.widow_control = True
    if linha is not None:
        formato.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        formato.line_spacing = Pt(linha)
    if alinhamento is not None:
        paragrafo.alignment = alinhamento
    return paragrafo


def _tabela_sem_margens(tabela, recuo_pt=0):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = tabela._tbl.tblPr
    margens = OxmlElement('w:tblCellMar')
    for lado in ('top', 'left', 'bottom', 'right'):
        item = OxmlElement(f'w:{lado}')
        item.set(qn('w:w'), '0')
        item.set(qn('w:type'), 'dxa')
        margens.append(item)
    tbl_pr.append(margens)
    if recuo_pt:
        recuo = OxmlElement('w:tblInd')
        recuo.set(qn('w:w'), str(int(recuo_pt * 20)))
        recuo.set(qn('w:type'), 'dxa')
        tbl_pr.append(recuo)
    layout = OxmlElement('w:tblLayout')
    layout.set(qn('w:type'), 'fixed')
    tbl_pr.append(layout)


def _larguras(tabela, larguras_pt):
    from docx.oxml.ns import qn
    from docx.shared import Pt

    for coluna, largura in zip(tabela._tbl.tblGrid.findall(qn('w:gridCol')), larguras_pt):
        coluna.set(qn('w:w'), str(int(largura * 20)))
    for linha in tabela.rows:
        for celula, largura in zip(linha.cells, larguras_pt):
            celula.width = Pt(largura)


# ---------------------------------------------------------------------------
# Partes do documento
# ---------------------------------------------------------------------------

def _cabecalho(secao, *, logo, titulo, campos):
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
    from docx.shared import Pt

    cabecalho = secao.header
    cabecalho.is_linked_to_previous = False

    # Logotipo com a borda direita a 508,5 pt da esquerda da página.
    topo = _formato(cabecalho.paragraphs[0], alinhamento=WD_ALIGN_PARAGRAPH.RIGHT,
                    recuo_dir=_MARGEM_ESQ + _LARGURA - 508.5)
    if logo:
        largura_px, altura_px = _tamanho(logo)
        escala = _LOGO / max(largura_px, altura_px, 1)
        topo.add_run().add_picture(BytesIO(logo), width=Pt(largura_px * escala), height=Pt(altura_px * escala))
    else:
        # Sem logotipo, o título fica na mesma altura do modelo.
        _formato(topo, linha=_LOGO)

    titulo_p = _formato(cabecalho.add_paragraph(), linha=16.8, antes=4, recuo=_RECUO_CABECALHO)
    _run(titulo_p, titulo, fonte=_CALIBRI, tamanho=14, negrito=True)

    def linha_de_campos(texto=None, pares=()):
        paragrafo = _formato(cabecalho.add_paragraph(), linha=13.7, recuo=_RECUO_CABECALHO)
        for posicao in _COLUNAS_QUADRO:
            paragrafo.paragraph_format.tab_stops.add_tab_stop(Pt(posicao), WD_TAB_ALIGNMENT.LEFT)
        if texto is not None:
            _run(paragrafo, texto, fonte=_CALIBRI, tamanho=11)
        for indice, (rotulo, coluna) in enumerate(pares):
            if indice:
                _run(paragrafo, '\t' * coluna, fonte=_CALIBRI, tamanho=11)
            _run(paragrafo, f'{rotulo}: {_limpo(campos.get(rotulo)) or "-"}', fonte=_CALIBRI, tamanho=11)

    linha_de_campos(_SUBLINHADO)
    linha_de_campos(pares=(('Paciente', 0), ('Espécie', 1), ('Idade', 1)))
    linha_de_campos(pares=(('Raça', 0), ('Sexo', 1)))
    linha_de_campos(pares=(('Tutor', 0), ('Data', 1)))
    linha_de_campos(pares=(('Clínica Veterinária requisitante', 0),))
    linha_de_campos(_SUBLINHADO)


def _rodape(secao, aviso):
    footer = secao.footer
    footer.is_linked_to_previous = False
    paragrafo = _formato(footer.paragraphs[0], linha=13.3, recuo=_RECUO_CABECALHO,
                         recuo_dir=_MARGEM_ESQ + _LARGURA - 507)
    _run(paragrafo, aviso, fonte=_CALIBRI, tamanho=11)


def _texto_do_laudo(documento, exame):
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    for linha in _limpo(getattr(exame, 'descricao', None)).splitlines():
        linha = linha.strip()
        if not linha:
            continue
        if linha.startswith(('- ', '– ', '− ')):
            paragrafo = _formato(documento.add_paragraph(), linha=12, depois=8, recuo=18,
                                 alinhamento=WD_ALIGN_PARAGRAPH.LEFT)
            _run(paragrafo, '− ' + linha[2:].strip())
            continue
        paragrafo = _formato(documento.add_paragraph(), linha=12, depois=8, alinhamento=WD_ALIGN_PARAGRAPH.JUSTIFY)
        italico = linha.startswith('*')
        casado = _ROTULO.match(linha.lstrip('*'))
        if casado and casado.group(2):
            prefixo = '*' * (len(linha) - len(linha.lstrip('*')))
            _run(paragrafo, f'{prefixo}{casado.group(1)}:', negrito=True, italico=italico)
            _run(paragrafo, f' {casado.group(2)}', italico=italico)
        else:
            _run(paragrafo, linha, italico=italico)

    impressao = [
        linha.strip()
        for linha in _limpo(getattr(exame, 'impressao_diagnostica', None)).splitlines()
        if linha.strip()
    ]
    if impressao:
        cabeca = _formato(documento.add_paragraph(), linha=12, antes=12, depois=11, recuo=_RECUO_CABECALHO,
                          junto=True)
        _run(cabeca, 'Impressão diagnóstica:', negrito=True)
        for indice, linha in enumerate(impressao):
            item = _formato(documento.add_paragraph(), linha=12, depois=11, recuo=_RECUO_CABECALHO,
                            junto=indice < len(impressao) - 1)
            _run(item, linha, negrito=True)


def _assinatura(documento, *, imagem, nome, crmv):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    centro = WD_ALIGN_PARAGRAPH.CENTER
    # O bloco não se separa entre páginas.
    _formato(documento.add_paragraph(), linha=12, antes=64, junto=True)
    if imagem:
        largura_px, altura_px = _tamanho(imagem)
        figura = _formato(documento.add_paragraph(), alinhamento=centro, depois=6, junto=True)
        figura.add_run().add_picture(
            BytesIO(imagem), width=Pt(_ASSINATURA_L), height=Pt(_ASSINATURA_L * altura_px / max(largura_px, 1)),
        )
    linhas = [texto for texto in (nome, 'Médico veterinário', crmv) if texto]
    for indice, texto in enumerate(linhas):
        paragrafo = _formato(documento.add_paragraph(), linha=11.5, alinhamento=centro,
                             junto=indice < len(linhas) - 1)
        _run(paragrafo, texto, fonte=_CALIBRI, tamanho=9)


def _grade_imagens(documento, imagens):
    """Páginas com até 6 imagens (2 colunas x 3 linhas) de 200 x 150 pt."""
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.shared import Pt

    for inicio in range(0, len(imagens), 6):
        grupo = imagens[inicio:inicio + 6]
        # Página nova com 18 pt de respiro entre o cabeçalho e a grade.
        respiro = _formato(documento.add_paragraph(), linha=18)
        respiro.paragraph_format.page_break_before = True

        tabela = documento.add_table(rows=(len(grupo) + 1) // 2, cols=2)
        _tabela_sem_bordas(tabela)
        _tabela_sem_margens(tabela, _GRADE_RECUO)
        tabela.autofit = False
        _larguras(tabela, [_GRADE_COLUNA, _GRADE_COLUNA])
        for linha in tabela.rows:
            linha.height = Pt(_GRADE_LINHA)
            linha.height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
            linha._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
        for posicao, dados in enumerate(grupo):
            largura_px, altura_px = _tamanho(dados)
            escala = min(_IMAGEM_L / largura_px, _IMAGEM_A / altura_px)
            celula = tabela.cell(posicao // 2, posicao % 2)
            celula.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
            paragrafo = _formato(celula.paragraphs[0], alinhamento=WD_ALIGN_PARAGRAPH.LEFT)
            paragrafo.paragraph_format.line_spacing = 1.0
            paragrafo.add_run().add_picture(
                BytesIO(dados), width=Pt(largura_px * escala), height=Pt(altura_px * escala),
            )


# ---------------------------------------------------------------------------
# Documento
# ---------------------------------------------------------------------------

def gerar_docx_laudo_imagem(exame, imagens: list[bytes] | None = None, *, aviso: str | None = None,
                            pdf_anexado: bytes | None = None) -> bytes:
    """Bytes do Word do laudo.

    ``imagens``: já passadas por ``preparar_imagem`` (galeria do exame).
    ``pdf_anexado``: o PDF do laudo; dele saem o logotipo, a assinatura e,
    se a galeria estiver vazia, as imagens.
    """
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Pt

    elementos = elementos_do_pdf(pdf_anexado) if pdf_anexado else {'logo': None, 'assinatura': None, 'imagens': []}
    imagens = list(imagens or []) or elementos['imagens']
    imagens = imagens[:MAX_IMAGENS]

    clinica = _clinica_laudante(exame)
    logo = exame.logo_personalizado[0] if getattr(exame, 'logo_personalizado', None) else elementos['logo']
    if logo is None and clinica is not None:
        carregado = _carregar_logo(clinica)
        logo = carregado[0] if carregado else None

    titulo = (getattr(exame, 'titulo', None) or getattr(exame, 'tipo_exame', None) or 'Laudo de imagem').strip()
    campos = dict(dados_paciente(exame, clinica))
    profissional_nome = getattr(exame, 'profissional_nome', None) or _nome(exame, 'profissional')
    crmv = getattr(exame, 'profissional_crmv', None)
    if crmv and not crmv.upper().startswith('CRMV'):
        crmv = f'CRMV {crmv}'

    documento = Document()
    secao = documento.sections[0]
    secao.page_width, secao.page_height = Pt(595.28), Pt(841.89)
    secao.left_margin, secao.right_margin = Pt(_MARGEM_ESQ), Pt(_MARGEM_DIR)
    secao.top_margin, secao.bottom_margin = Pt(_TOPO), Pt(_BASE)
    secao.header_distance, secao.footer_distance = Pt(_DISTANCIA_CABECALHO), Pt(_DISTANCIA_RODAPE)

    normal = documento.styles['Normal']
    normal.font.name = _ARIAL
    normal.font.size = Pt(9)
    normal.element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), _ARIAL)
    normal.paragraph_format.space_after = Pt(0)
    normal.paragraph_format.space_before = Pt(0)

    _cabecalho(secao, logo=logo, titulo=titulo, campos=campos)
    _rodape(secao, _limpo(aviso or AVISO_PADRAO))
    _texto_do_laudo(documento, exame)
    _assinatura(documento, imagem=elementos['assinatura'], nome=_limpo(profissional_nome), crmv=_limpo(crmv))
    if imagens:
        _grade_imagens(documento, imagens)

    propriedades = documento.core_properties
    animal_nome = getattr(getattr(exame, 'animal', None), 'name', None)
    propriedades.title = _limpo(f'{titulo} - {animal_nome}' if animal_nome else titulo)
    autoria = ' - '.join(p for p in (profissional_nome, getattr(clinica, 'nome', None)) if p)
    propriedades.author = _limpo(autoria or 'PetOrlândia')
    propriedades.subject = _limpo(getattr(exame, 'tipo_exame', None) or 'Laudo de imagem')
    propriedades.comments = 'Gerado pelo PetOrlândia'

    saida = BytesIO()
    documento.save(saida)
    return saida.getvalue()


def word_de_pdf(dados):
    """Cópia editável para revisão. Mantém o original assinado separado."""
    from docx import Document
    from pypdf import PdfReader

    if not dados or len(dados) > LIMITE_PDF_WORD:
        raise ValueError('PDF indisponível ou muito grande para conversão.')
    leitor = PdfReader(BytesIO(dados))
    if leitor.is_encrypted or len(leitor.pages) > 50:
        raise ValueError('Este PDF está protegido ou ultrapassa 50 páginas.')
    documento = Document()
    documento.sections[0].header.paragraphs[0].text = 'Cópia editável • confira o texto com o PDF original'
    total = 0
    for i, pagina in enumerate(leitor.pages):
        trecho = pagina.extract_text() or ''
        total += len(trecho.strip())
        if total > 200000:
            raise ValueError('Texto muito longo para conversão.')
        if i:
            documento.add_page_break()
        documento.add_paragraph(trecho.strip() or '[Página sem texto selecionável. Consulte o PDF.]')
    if not total:
        raise ValueError('PDF sem texto selecionável. Abra o original ou transcreva no editor.')
    saida = BytesIO()
    documento.save(saida)
    return saida.getvalue()

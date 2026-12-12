"""Receita em Word (.docx), editável, com o mesmo conteúdo do PDF.

Espelha ``services/receita_pdf.py`` (e, por ele, a tela
``templates/orcamentos/imprimir_bloco.html``): o que mudar lá deve mudar aqui.
Os auxiliares de CRMV, assinatura e logotipo vêm do módulo do PDF para os
dois arquivos nunca divergirem.
"""
from __future__ import annotations

import re
import unicodedata
from io import BytesIO

from document_utils import format_cnpj
from services.receita_pdf import (
    COR_BORDA,
    COR_DESTAQUE,
    COR_FUNDO_NOTA,
    COR_PRIMARIA,
    COR_SECUNDARIA,
    COR_SUAVE,
    COR_TEXTO,
    _assinatura,
    _carregar_logo,
    _membership_ativa,
    _valor_crmv,
    nome_arquivo_receita,
)
from template_filters import format_datetime_brazil

MIMETYPE_DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

# Caracteres de controle que o XML do Word não aceita (o python-docx recusa).
_CONTROLE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


def nome_arquivo_receita_docx(bloco) -> str:
    return nome_arquivo_receita(bloco)[:-len('.pdf')] + '.docx'


def _limpo(valor, *, aparar: bool = True) -> str:
    if valor is None:
        return ''
    texto = unicodedata.normalize('NFC', str(valor)).replace('\r\n', '\n').replace('\r', '\n')
    texto = _CONTROLE.sub('', texto)
    return texto.strip() if aparar else texto


def _cor(hexa: str):
    from docx.shared import RGBColor

    return RGBColor.from_string(hexa.lstrip('#').upper())


def _run(paragrafo, texto, *, tamanho=None, negrito=False, cor=None):
    """Acrescenta texto respeitando as quebras de linha digitadas."""
    from docx.shared import Pt

    linhas = _limpo(texto, aparar=False).split('\n')
    run = None
    for indice, linha in enumerate(linhas):
        run = paragrafo.add_run(linha)
        if indice < len(linhas) - 1:
            run.add_break()
        run.bold = negrito
        if tamanho:
            run.font.size = Pt(tamanho)
        if cor:
            run.font.color.rgb = _cor(cor)
    return run


def _paragrafo(destino, texto='', *, tamanho=10, negrito=False, cor=COR_TEXTO, alinhamento=None,
               antes=0, depois=2, junto_do_proximo=False):
    from docx.shared import Pt

    paragrafo = destino.add_paragraph()
    formato = paragrafo.paragraph_format
    formato.space_before = Pt(antes)
    formato.space_after = Pt(depois)
    formato.keep_with_next = junto_do_proximo
    if alinhamento is not None:
        paragrafo.alignment = alinhamento
    texto = _limpo(texto)
    if texto:
        _run(paragrafo, texto, tamanho=tamanho, negrito=negrito, cor=cor)
    return paragrafo


def _borda(elemento_pr, lados, *, cor=COR_BORDA, espessura=6, tag='w:pBdr'):
    """Bordas de parágrafo (``w:pBdr``) ou de célula (``w:tcBorders``)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    bordas = OxmlElement(tag)
    for lado in lados:
        item = OxmlElement(f'w:{lado}')
        item.set(qn('w:val'), 'single')
        item.set(qn('w:sz'), str(espessura))
        item.set(qn('w:space'), '4' if tag == 'w:pBdr' else '0')
        item.set(qn('w:color'), cor.lstrip('#').upper())
        bordas.append(item)
    elemento_pr.append(bordas)


def _sombra(elemento_pr, cor):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    sombra = OxmlElement('w:shd')
    sombra.set(qn('w:val'), 'clear')
    sombra.set(qn('w:color'), 'auto')
    sombra.set(qn('w:fill'), cor.lstrip('#').upper())
    elemento_pr.append(sombra)


def _tabela_sem_bordas(tabela):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = tabela._tbl.tblPr
    bordas = OxmlElement('w:tblBorders')
    for lado in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        item = OxmlElement(f'w:{lado}')
        item.set(qn('w:val'), 'nil')
        bordas.append(item)
    tbl_pr.append(bordas)


def _largura_celulas(tabela, larguras):
    """Larguras na célula e na grade: Word e LibreOffice leem a grade."""
    from docx.oxml.ns import qn

    for coluna, largura in zip(tabela._tbl.tblGrid.findall(qn('w:gridCol')), larguras):
        coluna.set(qn('w:w'), str(int(largura.twips)))
    for linha in tabela.rows:
        for celula, largura in zip(linha.cells, larguras):
            celula.width = largura


def _campo_pagina(paragrafo, tamanho, cor=COR_SUAVE):
    """Número da página (campo PAGE), atualizado pelo próprio Word."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    for tipo, texto in (('begin', None), (None, ' PAGE '), ('separate', None), (None, '1'), ('end', None)):
        run = paragrafo.add_run()
        run.font.size = Pt(tamanho)
        run.font.color.rgb = _cor(cor)
        if tipo:
            campo = OxmlElement('w:fldChar')
            campo.set(qn('w:fldCharType'), tipo)
            run._r.append(campo)
        elif texto == ' PAGE ':
            instrucao = OxmlElement('w:instrText')
            instrucao.set(qn('xml:space'), 'preserve')
            instrucao.text = texto
            run._r.append(instrucao)
        else:
            run.text = texto


def gerar_docx_receita(*, bloco, clinica, veterinario, salvo_por, printing_user, printed_at) -> bytes:
    """Monta o Word (A4) da receita e devolve os bytes."""
    from docx import Document
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
    from docx.shared import Cm, Emu, Pt

    animal = bloco.animal
    tutor = animal.owner if animal else None

    documento = Document()
    secao = documento.sections[0]
    secao.page_width, secao.page_height = Cm(21), Cm(29.7)
    secao.left_margin = secao.right_margin = Cm(1.6)
    secao.top_margin = Cm(1.4)
    secao.bottom_margin = Cm(1.8)
    secao.footer_distance = Cm(0.7)
    largura_util = Cm(21 - 3.2)

    normal = documento.styles['Normal']
    normal.font.name = 'Arial'
    normal.font.size = Pt(10)
    normal.font.color.rgb = _cor(COR_TEXTO)
    normal.paragraph_format.space_after = Pt(2)
    normal.paragraph_format.line_spacing = 1.1

    # Cabeçalho da clínica, com o logotipo dos dois lados como no PDF.
    if clinica:
        contatos = [
            clinica.endereco,
            f"Tel.: {clinica.telefone}" if clinica.telefone else None,
            clinica.email,
            f"CNPJ {format_cnpj(clinica.cnpj)}" if clinica.cnpj else None,
        ]
        contato_linha = ' · '.join(_limpo(c) for c in contatos if c)
        logo = _carregar_logo(clinica)
        if logo is not None:
            dados_logo, largura_px, altura_px = logo
            lado = 1.9
            proporcao = largura_px / float(altura_px or 1)
            largura_logo = Cm(lado) if proporcao >= 1 else Cm(lado * proporcao)
            coluna_logo = Cm(lado + 0.4)
            tabela = documento.add_table(rows=1, cols=3)
            larguras = [coluna_logo, Emu(largura_util - 2 * coluna_logo), coluna_logo]
            celula_texto = tabela.rows[0].cells[1]
            for celula, alinhamento in ((tabela.rows[0].cells[0], WD_ALIGN_PARAGRAPH.LEFT),
                                        (tabela.rows[0].cells[2], WD_ALIGN_PARAGRAPH.RIGHT)):
                paragrafo = celula.paragraphs[0]
                paragrafo.alignment = alinhamento
                paragrafo.add_run().add_picture(BytesIO(dados_logo), width=largura_logo)
        else:
            tabela = documento.add_table(rows=1, cols=1)
            larguras = [largura_util]
            celula_texto = tabela.rows[0].cells[0]
        _tabela_sem_bordas(tabela)
        tabela.alignment = WD_TABLE_ALIGNMENT.CENTER
        tabela.autofit = False
        _largura_celulas(tabela, larguras)
        for celula in tabela.rows[0].cells:
            celula.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        nome = celula_texto.paragraphs[0]
        nome.paragraph_format.space_after = Pt(1)
        _run(nome, clinica.nome, tamanho=14, negrito=True, cor=COR_PRIMARIA)
        if contato_linha:
            _paragrafo(celula_texto, contato_linha, tamanho=8.5, cor=COR_SUAVE, depois=0)
        linha = _paragrafo(documento, depois=6)
        _borda(linha._p.get_or_add_pPr(), ['bottom'], espessura=8)

    titulo = documento.add_table(rows=1, cols=2)
    _tabela_sem_bordas(titulo)
    titulo.autofit = False
    _largura_celulas(titulo, [Emu(int(largura_util * 0.7)), Emu(int(largura_util * 0.3))])
    for celula in titulo.rows[0].cells:
        celula.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    _run(titulo.rows[0].cells[0].paragraphs[0], 'Receita Médico-Veterinária', tamanho=15, negrito=True, cor=COR_PRIMARIA)
    tag = titulo.rows[0].cells[1].paragraphs[0]
    tag.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _run(tag, 'CONTROLE ESPECIAL', tamanho=8.5, negrito=True, cor=COR_DESTAQUE)

    signature_user = veterinario or printing_user
    membership_ativa = _membership_ativa(signature_user)

    meta = []
    if bloco.data_criacao:
        meta.append(f"Emitido em {format_datetime_brazil(bloco.data_criacao, '%d/%m/%Y %H:%M')}")
    meta.append(f"Identificador da prescrição: #{bloco.id}")
    if salvo_por:
        meta.append(f"Salvo por {salvo_por.name}")
    _paragrafo(documento, ' · '.join(_limpo(m) for m in meta), tamanho=8.5, cor=COR_SECUNDARIA, antes=4, depois=1)

    impresso_por = _limpo(printing_user.name if printing_user else '—')
    if (membership_ativa and printing_user and signature_user
            and printing_user.id == signature_user.id):
        impresso_por += f" · {_limpo(_valor_crmv(signature_user, vazio='sem CRMV'))}"
    data_hora = format_datetime_brazil(printed_at, '%d/%m/%Y %H:%M') if printed_at else ''
    impresso = _paragrafo(documento, depois=8)
    _run(impresso, 'Impresso por: ', tamanho=8.5, negrito=True, cor=COR_SECUNDARIA)
    _run(impresso, f'{impresso_por} · ', tamanho=8.5, cor=COR_SECUNDARIA)
    _run(impresso, 'Data/Hora: ', tamanho=8.5, negrito=True, cor=COR_SECUNDARIA)
    _run(impresso, data_hora, tamanho=8.5, cor=COR_SECUNDARIA)

    # Fichas: profissional, paciente e responsável legal.
    fichas_dados = [
        ('Profissional Responsável', [
            ('Nome', veterinario.name if veterinario else '—'),
            ('CRMV', _valor_crmv(veterinario)),
        ]),
        ('Paciente', [
            ('Nome', animal.name if animal else None),
            ('Espécie', animal.species if animal else None),
            ('Raça', animal.breed if animal else None),
            ('Sexo', animal.sex if animal else None),
            ('Idade', animal.age_display if animal else None),
            ('Microchip', animal.microchip_number if animal else None),
        ]),
        ('Responsável Legal', [
            ('Nome', tutor.name if tutor else None),
            ('CPF', tutor.cpf if tutor else None),
            ('Endereço', tutor.address if tutor else None),
            ('Contato', tutor.phone if tutor else None),
        ]),
    ]
    fichas = documento.add_table(rows=1, cols=3)
    fichas.autofit = False
    _largura_celulas(fichas, [Emu(int(largura_util / 3))] * 3)
    for celula, (titulo_ficha, linhas) in zip(fichas.rows[0].cells, fichas_dados):
        tc_pr = celula._tc.get_or_add_tcPr()
        _borda(tc_pr, ['top', 'left', 'bottom', 'right'], tag='w:tcBorders')
        celula.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
        cabeca = celula.paragraphs[0]
        cabeca.paragraph_format.space_before = Pt(3)
        cabeca.paragraph_format.space_after = Pt(3)
        _run(cabeca, titulo_ficha.upper(), tamanho=8.5, negrito=True, cor=COR_PRIMARIA)
        for rotulo, valor in linhas:
            if valor in (None, ''):
                continue
            _paragrafo(celula, rotulo, tamanho=7.5, cor=COR_SUAVE, depois=0)
            _paragrafo(celula, valor, tamanho=9, depois=3)

    secao_titulo = _paragrafo(documento, 'Prescrição Médico-Veterinária', tamanho=10.5, negrito=True,
                              cor=COR_PRIMARIA, antes=12, depois=6, junto_do_proximo=True)
    _borda(secao_titulo._p.get_or_add_pPr(), ['bottom'])

    for item in bloco.prescricoes:
        posologia = [
            (rotulo, valor)
            for rotulo, valor in (
                ('Dosagem', item.dosagem),
                ('Frequência', item.frequencia),
                ('Duração', item.duracao),
            )
            if valor
        ]
        tem_detalhe = bool(posologia or item.observacoes)
        _paragrafo(documento, item.medicamento, tamanho=10.5, negrito=True, depois=1, junto_do_proximo=True)
        if posologia:
            linha = _paragrafo(documento, depois=1, junto_do_proximo=bool(item.observacoes))
            for indice, (rotulo, valor) in enumerate(posologia):
                if indice:
                    _run(linha, '     ', tamanho=9.5)
                _run(linha, f'{rotulo}: ', tamanho=9.5, negrito=True, cor=COR_SECUNDARIA)
                _run(linha, valor, tamanho=9.5, cor=COR_SECUNDARIA)
        if item.observacoes:
            _paragrafo(documento, item.observacoes, tamanho=9.5, depois=1)
        elif not tem_detalhe:
            _paragrafo(documento, 'Posologia informada em consulta.', tamanho=9.5, cor=COR_SUAVE, depois=1)
        _paragrafo(documento, depois=4)

    if bloco.instrucoes_gerais:
        _paragrafo(documento, 'Orientações e Cuidados', tamanho=10.5, negrito=True, cor=COR_PRIMARIA,
                   antes=10, depois=6, junto_do_proximo=True)
        nota = _paragrafo(documento, bloco.instrucoes_gerais, tamanho=9.5, depois=6)
        nota.paragraph_format.left_indent = Cm(0.3)
        nota.paragraph_format.right_indent = Cm(0.3)
        p_pr = nota._p.get_or_add_pPr()
        _borda(p_pr, ['top', 'left', 'bottom', 'right'], cor=COR_FUNDO_NOTA, espessura=24)
        _sombra(p_pr, COR_FUNDO_NOTA)

    # Assinatura: espaço acima da linha para assinar à mão ou para o carimbo
    # do assinador do gov.br; o bloco não se separa entre páginas.
    _paragrafo(documento, depois=0, antes=0, junto_do_proximo=True).paragraph_format.space_before = Cm(1.4)
    recuo = Cm((21 - 3.2) * 0.275)
    linha_assinatura = _paragrafo(documento, signature_user.name if signature_user else '—', tamanho=9.5,
                                  alinhamento=WD_ALIGN_PARAGRAPH.CENTER, depois=0, junto_do_proximo=True)
    linha_assinatura.paragraph_format.left_indent = recuo
    linha_assinatura.paragraph_format.right_indent = recuo
    _borda(linha_assinatura._p.get_or_add_pPr(), ['top'], cor=COR_TEXTO)
    complementos = []
    if membership_ativa:
        a = _assinatura(signature_user)
        if a and a.crmv_formatado:
            complementos.append((a.crmv_formatado, 9.5, COR_TEXTO))
            if not a.pode_assinar:
                complementos.append((
                    f"Documento sob responsabilidade técnica de {a.responsavel_tecnico}", 8, COR_SUAVE,
                ))
        else:
            complementos.append(('_____________________________', 9.5, COR_TEXTO))
    else:
        complementos.append(('—', 9.5, COR_TEXTO))
    for indice, (texto, tamanho, cor) in enumerate(complementos):
        _paragrafo(documento, texto, tamanho=tamanho, cor=cor, alinhamento=WD_ALIGN_PARAGRAPH.CENTER,
                   depois=0, junto_do_proximo=indice < len(complementos) - 1)

    # Rodapé: dados da clínica à esquerda, "Receita #id · pág. N" à direita.
    rodape_partes = []
    if clinica:
        rodape_partes = [
            clinica.nome,
            clinica.endereco,
            f"Tel.: {clinica.telefone}" if clinica.telefone else None,
            clinica.email,
            f"CNPJ {format_cnpj(clinica.cnpj)}" if clinica.cnpj else None,
        ]
    rodape = secao.footer.paragraphs[0]
    rodape.paragraph_format.tab_stops.add_tab_stop(largura_util, WD_TAB_ALIGNMENT.RIGHT)
    _borda(rodape._p.get_or_add_pPr(), ['top'])
    texto_rodape = ' · '.join(_limpo(p) for p in rodape_partes if p)
    if len(texto_rodape) > 110:
        texto_rodape = texto_rodape[:109].rstrip() + '…'
    _run(rodape, texto_rodape, tamanho=7.5, cor=COR_SUAVE)
    _run(rodape, f'\tReceita #{bloco.id} · pág. ', tamanho=7.5, cor=COR_SUAVE)
    _campo_pagina(rodape, 7.5)

    propriedades = documento.core_properties
    propriedades.title = f"Receita de {animal.name}" if animal and animal.name else 'Receita'
    propriedades.author = clinica.nome if clinica and clinica.nome else 'PetOrlândia'
    propriedades.subject = 'Receita Médico-Veterinária'
    propriedades.comments = 'Gerado pelo PetOrlândia'

    saida = BytesIO()
    documento.save(saida)
    return saida.getvalue()

"""Laudo de imagem em Word (.docx), editável, para o laudante.

A clínica solicitante e o tutor continuam recebendo só o PDF.
"""
from io import BytesIO
from types import SimpleNamespace

from docx import Document

from extensions import db
from models import ExameImagem
from services.laudo_imagem_docx import MIMETYPE_DOCX, nome_arquivo_docx
from tests.test_portal_resultados import _as, _png, _seed


def _texto_do_docx(dados: bytes) -> str:
    documento = Document(BytesIO(dados))
    partes = [p.text for p in documento.paragraphs]
    for secao in documento.sections:
        partes.extend(p.text for p in secao.header.paragraphs)
        for tabela in secao.header.tables:
            for linha in tabela.rows:
                partes.extend(celula.text for celula in linha.cells)
        partes.extend(p.text for p in secao.footer.paragraphs)
    return '\n'.join(partes)


def test_laudante_baixa_o_laudo_em_word(app):
    ids = _seed(app, descricao='Fígado: dimensões preservadas.\nRins: simétricos.\n* Paciente em jejum.')
    client = _as(app, ids['laudante_id'])

    resposta = client.get(f"/exames-imagem/{ids['exame_id']}/word")

    assert resposta.status_code == 200
    assert resposta.mimetype == MIMETYPE_DOCX
    disposicao = resposta.headers['Content-Disposition']
    assert disposicao.startswith('attachment;')
    assert '.docx' in disposicao
    assert 'no-store' in resposta.headers['Cache-Control']
    dados = resposta.get_data()
    assert dados.startswith(b'PK')
    assert int(resposta.headers['Content-Length']) == len(dados)

    texto = _texto_do_docx(dados)
    assert 'Radiografia de tórax' in texto
    assert 'Fígado: dimensões preservadas.' in texto
    assert 'Rins: simétricos.' in texto
    assert '* Paciente em jejum.' in texto
    assert 'Impressão diagnóstica:' in texto
    assert 'Sem alterações radiográficas significativas.' in texto
    assert 'Robson Laudante' in texto
    assert 'CRMV-SP 12345' in texto
    # Quadro do paciente no cabeçalho (repete em todas as páginas).
    assert 'Sid' in texto
    assert 'Rosa Tutora' in texto
    assert 'Clínica Solicitante' in texto
    assert '10/12/2026' in texto
    assert 'A impressão diagnóstica em exames de imagem não é absoluta' in texto

    # Modelo do laudante: Calibri no cabeçalho, Arial 9 no texto do laudo.
    documento = Document(BytesIO(dados))
    cabecalho = documento.sections[0].header.paragraphs
    assert any(run.font.name == 'Calibri' and run.bold for p in cabecalho for run in p.runs
               if 'Radiografia de tórax' in run.text)
    rotulo = next(run for p in documento.paragraphs for run in p.runs if run.text == 'Fígado:')
    assert rotulo.bold and rotulo.font.name == 'Arial' and rotulo.font.size.pt == 9

    documento = Document(BytesIO(dados))
    secao = documento.sections[0]
    assert abs(secao.page_width.cm - 21.0) < 0.1
    assert abs(secao.page_height.cm - 29.7) < 0.1
    assert len(documento.inline_shapes) == 0

    # O exame não muda: o Word é só um arquivo a mais.
    with app.app_context():
        exame = db.session.get(ExameImagem, ids['exame_id'])
        assert exame.status == 'liberado_para_clinica'
        assert exame.arquivo_pdf_url is None


def test_word_do_laudo_leva_as_imagens_da_galeria(app, monkeypatch):
    from services import exame_imagem_galeria
    from services.laudo_imagem_pdf import preparar_imagem

    imagens = [preparar_imagem(_png()) for _ in range(7)]
    monkeypatch.setattr(exame_imagem_galeria, 'carregar', lambda exame: imagens)
    ids = _seed(app)

    resposta = _as(app, ids['laudante_id']).get(f"/exames-imagem/{ids['exame_id']}/word")

    assert resposta.status_code == 200
    documento = Document(BytesIO(resposta.get_data()))
    assert len(documento.inline_shapes) == 7
    # Grade 2 x 3 por página, como no PDF: 6 imagens e depois 1.
    assert [len(tabela.rows) for tabela in documento.tables] == [3, 1]


def test_so_o_laudante_recebe_o_word(app):
    ids = _seed(app)
    url = f"/exames-imagem/{ids['exame_id']}/word"

    assert app.test_client().get(url).status_code == 302  # login
    for quem in ('membro_id', 'tutor_id', 'dono_rs_id', 'membro_outra_id'):
        resposta = _as(app, ids[quem]).get(url)
        assert resposta.status_code in (403, 404), quem
        assert not resposta.get_data().startswith(b'PK')


def test_botao_baixar_em_word_aparece_so_para_o_laudante(app):
    ids = _seed(app)
    pagina = f"/resultados/laudo/{ids['exame_id']}"

    html = _as(app, ids['laudante_id']).get(pagina).get_data(as_text=True)
    assert 'Baixar em Word' in html
    assert f"/exames-imagem/{ids['exame_id']}/word" in html
    assert 'Imprimir' in html

    html_clinica = _as(app, ids['membro_id']).get(pagina).get_data(as_text=True)
    assert 'Fígado com dimensões preservadas.' in html_clinica
    assert 'Baixar em Word' not in html_clinica
    assert '/word' not in html_clinica


def test_exame_sem_texto_nem_imagens_nao_gera_word(app):
    ids = _seed(app, descricao=None)
    with app.app_context():
        exame = db.session.get(ExameImagem, ids['exame_id'])
        exame.impressao_diagnostica = None
        db.session.commit()
    client = _as(app, ids['laudante_id'])

    html = client.get(f"/resultados/laudo/{ids['exame_id']}").get_data(as_text=True)
    assert 'Baixar em Word' not in html

    resposta = client.get(f"/exames-imagem/{ids['exame_id']}/word")
    assert resposta.status_code == 302
    assert f"/resultados/laudo/{ids['exame_id']}" in resposta.headers['Location']


def test_nome_arquivo_docx_do_laudo():
    from datetime import date

    exame = SimpleNamespace(id=9, animal=SimpleNamespace(name='Mãezinha'), tipo_exame='Ultrassonografia abdominal',
                            data_exame=date(2026, 12, 10))
    assert nome_arquivo_docx(exame) == 'Ultrassonografia_Maezinha_10-12-2026.docx'


def _pdf_do_laudante(imagens: int = 7) -> bytes:
    """PDF como o que o laudante anexa: logotipo no topo de toda página,
    assinatura no fim do texto e imagens em grade nas páginas seguintes."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    logo = ImageReader(BytesIO(_png((200, 220, 200), (500, 500))))
    assinatura = ImageReader(BytesIO(_png((120, 120, 120), (1600, 355))))
    saida = BytesIO()
    folha = canvas.Canvas(saida, pagesize=A4)
    folha.drawImage(logo, 437.5, 723.9, 71, 71)
    folha.drawString(64, 600, 'Fígado: dimensões preservadas.')
    folha.drawImage(assinatura, 260.5, 396.9, 82, 18)
    for inicio in range(0, imagens, 6):
        folha.showPage()
        folha.drawImage(logo, 437.5, 723.9, 71, 71)
        for posicao in range(min(6, imagens - inicio)):
            cor = (10 + 20 * (inicio + posicao), 30, 30)
            x = 97 if posicao % 2 == 0 else 298
            y = 446.9 - 155 * (posicao // 2)
            folha.drawImage(ImageReader(BytesIO(_png(cor, (1200, 900)))), x, y, 200, 150)
    folha.save()
    return saida.getvalue()


def test_elementos_do_pdf_separa_logo_assinatura_e_imagens():
    from services.laudo_imagem_docx import elementos_do_pdf

    elementos = elementos_do_pdf(_pdf_do_laudante(7))
    assert elementos['logo'] is not None
    assert elementos['assinatura'] is not None
    assert len(elementos['imagens']) == 7
    assert elementos_do_pdf(b'isto nao e um pdf') == {'logo': None, 'assinatura': None, 'imagens': []}
    assert elementos_do_pdf(None) == {'logo': None, 'assinatura': None, 'imagens': []}


def test_word_segue_o_pdf_anexado_com_logo_assinatura_e_imagens(app, monkeypatch):
    from services import exame_imagem_galeria

    pdf = _pdf_do_laudante(7)
    lidos = []
    monkeypatch.setattr(exame_imagem_galeria, 'carregar', lambda exame: [])
    monkeypatch.setattr(exame_imagem_galeria, 'ler_url', lambda url, **kw: lidos.append(url) or pdf)
    ids = _seed(app, pdf_url='https://bucket.exemplo/laudos_exames/laudo.pdf')

    resposta = _as(app, ids['laudante_id']).get(f"/exames-imagem/{ids['exame_id']}/word")

    assert resposta.status_code == 200
    assert lidos == ['https://bucket.exemplo/laudos_exames/laudo.pdf']
    documento = Document(BytesIO(resposta.get_data()))
    # Assinatura + 7 imagens no corpo; o logotipo vai no cabeçalho.
    assert len(documento.inline_shapes) == 8
    assert [len(tabela.rows) for tabela in documento.tables] == [3, 1]
    cabecalho = documento.sections[0].header
    assert cabecalho._element.xpath('.//pic:pic')


def test_word_sai_mesmo_sem_conseguir_ler_o_pdf_anexado(app, monkeypatch):
    from services import exame_imagem_galeria

    def falha(url, **kwargs):
        raise ValueError('sem rede')

    monkeypatch.setattr(exame_imagem_galeria, 'carregar', lambda exame: [])
    monkeypatch.setattr(exame_imagem_galeria, 'ler_url', falha)
    ids = _seed(app, pdf_url='https://bucket.exemplo/laudos_exames/laudo.pdf')

    resposta = _as(app, ids['laudante_id']).get(f"/exames-imagem/{ids['exame_id']}/word")

    assert resposta.status_code == 200
    assert 'Sem alterações radiográficas significativas.' in _texto_do_docx(resposta.get_data())
    assert len(Document(BytesIO(resposta.get_data())).inline_shapes) == 0

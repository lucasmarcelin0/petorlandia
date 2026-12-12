"""Receita em Word (.docx), pedida pelos veterinários para editar a receita.

O arquivo editável é só de quem emite a receita; o tutor continua com o PDF.
"""
from io import BytesIO
from types import SimpleNamespace

from docx import Document

from app import db
from models import BlocoPrescricao, User
from services.receita_docx import MIMETYPE_DOCX, gerar_docx_receita, nome_arquivo_receita_docx
from tests.test_receita_pdf import _criar_receita, _login, app  # noqa: F401 - fixture


def _texto_do_docx(dados: bytes) -> str:
    documento = Document(BytesIO(dados))
    partes = [p.text for p in documento.paragraphs]
    for tabela in documento.tables:
        for linha in tabela.rows:
            for celula in linha.cells:
                partes.extend(p.text for p in celula.paragraphs)
    for secao in documento.sections:
        partes.extend(p.text for p in secao.footer.paragraphs)
    return '\n'.join(partes)


def test_veterinario_baixa_word_valido_da_receita(app):
    with app.app_context():
        bloco_id = _criar_receita()

    client = app.test_client()
    with client:
        _login(client, 'vet@example.com', 'pw-vet')
        resp = client.get(f'/bloco_prescricao/{bloco_id}/docx')

    assert resp.status_code == 200
    assert resp.mimetype == MIMETYPE_DOCX
    disposicao = resp.headers['Content-Disposition']
    assert disposicao.startswith('attachment;')
    assert f'receita-{bloco_id}-maezinha.docx' in disposicao
    assert 'no-store' in resp.headers['Cache-Control']

    dados = resp.get_data()
    assert dados.startswith(b'PK')
    assert int(resp.headers['Content-Length']) == len(dados)

    texto = _texto_do_docx(dados)
    assert 'Receita Médico-Veterinária' in texto
    assert 'Amoxicilina 250mg' in texto
    assert '12/12h' in texto
    assert '7 dias' in texto
    assert 'Paulo Antonio' in texto
    assert 'Mãezinha' in texto
    assert 'SP-123' in texto
    assert 'Clinica Prescricao' in texto
    assert 'Repouso por 7 dias.' in texto
    # O texto livre sai como texto, sem virar marcação nem ser cortado.
    assert 'Dar com alimento & agua <depois> do almoco' in texto
    assert f'Receita #{bloco_id}' in texto

    # A4, para imprimir igual ao PDF.
    secao = Document(BytesIO(dados)).sections[0]
    assert abs(secao.page_width.cm - 21.0) < 0.1
    assert abs(secao.page_height.cm - 29.7) < 0.1


def test_tela_da_receita_mostra_baixar_word_ao_veterinario(app):
    with app.app_context():
        bloco_id = _criar_receita()

    client = app.test_client()
    with client:
        _login(client, 'vet@example.com', 'pw-vet')
        html = client.get(f'/bloco_prescricao/{bloco_id}/imprimir').get_data(as_text=True)

    assert 'Baixar Word' in html
    assert f'/bloco_prescricao/{bloco_id}/docx' in html
    # Os botões que já existiam continuam lá.
    assert 'Baixar PDF' in html
    assert 'Imprimir PDF' in html


def test_tutor_pelo_link_nao_ve_nem_baixa_o_word(app):
    with app.app_context():
        bloco_id = _criar_receita()
        from app import _first_access_token_for_user

        tutor = User.query.filter_by(email='tutor@example.com').one()
        token = _first_access_token_for_user(tutor)

    client = app.test_client()
    html = client.get(f'/bloco_prescricao/{bloco_id}/imprimir?token={token}').get_data(as_text=True)
    assert 'Baixar PDF' in html
    assert 'Baixar Word' not in html
    assert '/docx' not in html

    resp = client.get(f'/bloco_prescricao/{bloco_id}/docx?token={token}')
    assert resp.status_code == 302
    assert f'/bloco_prescricao/{bloco_id}/imprimir' in resp.headers['Location']
    assert not resp.get_data().startswith(b'PK')

    # O PDF segue disponível para o tutor.
    pdf = client.get(f'/bloco_prescricao/{bloco_id}/pdf?token={token}')
    assert pdf.status_code == 200
    assert pdf.get_data().startswith(b'%PDF-')


def test_visitante_sem_token_nao_recebe_o_word(app):
    with app.app_context():
        bloco_id = _criar_receita()

    resp = app.test_client().get(f'/bloco_prescricao/{bloco_id}/docx')
    assert resp.status_code == 302
    assert '/primeiro-acesso' in resp.headers['Location']
    assert not resp.get_data().startswith(b'PK')


def test_usuario_de_outra_clinica_nao_recebe_o_word(app):
    with app.app_context():
        bloco_id = _criar_receita()
        outro = User(name='Curioso', email='curioso@example.com')
        outro.set_password('pw-curioso')
        db.session.add(outro)
        db.session.commit()

    client = app.test_client()
    with client:
        _login(client, 'curioso@example.com', 'pw-curioso')
        resp = client.get(f'/bloco_prescricao/{bloco_id}/docx')
    assert resp.status_code == 404


def test_word_com_logotipo_da_clinica(app, monkeypatch, tmp_path):
    from PIL import Image as PILImage

    pasta = tmp_path / 'uploads' / 'clinicas'
    pasta.mkdir(parents=True)
    PILImage.new('RGBA', (300, 120), (31, 58, 86, 255)).save(pasta / 'logo.png')
    monkeypatch.setattr(app, 'static_folder', str(tmp_path))

    with app.app_context():
        bloco_id = _criar_receita()
        clinica = db.session.get(BlocoPrescricao, bloco_id).clinica
        clinica.logotipo = 'logo.png'
        db.session.commit()

    client = app.test_client()
    with client:
        _login(client, 'vet@example.com', 'pw-vet')
        resp = client.get(f'/bloco_prescricao/{bloco_id}/docx')

    assert resp.status_code == 200
    documento = Document(BytesIO(resp.get_data()))
    # O logotipo aparece nos dois lados do cabeçalho, como no PDF.
    assert len(documento.inline_shapes) == 2


def test_word_sai_mesmo_sem_conseguir_baixar_o_logotipo(app, monkeypatch):
    import requests

    def falha(*args, **kwargs):
        raise requests.ConnectionError('sem rede')

    monkeypatch.setattr(requests, 'get', falha)
    with app.app_context():
        bloco_id = _criar_receita()
        clinica = db.session.get(BlocoPrescricao, bloco_id).clinica
        clinica.logotipo = 'https://bucket.exemplo/logo.png'
        db.session.commit()

    client = app.test_client()
    with client:
        _login(client, 'vet@example.com', 'pw-vet')
        resp = client.get(f'/bloco_prescricao/{bloco_id}/docx')

    assert resp.status_code == 200
    assert len(Document(BytesIO(resp.get_data())).inline_shapes) == 0


def test_word_aceita_caracteres_que_o_pdf_troca(app):
    """Emoji, "≥" e caracteres de controle colados de outro sistema."""
    with app.app_context():
        bloco_id = _criar_receita(observacoes='Peso ≥ 10kg 🐶 ½ comp.\x0b\x01 fim')
        bloco = db.session.get(BlocoPrescricao, bloco_id)
        bloco.animal.name = None
        db.session.commit()

    client = app.test_client()
    with client:
        _login(client, 'vet@example.com', 'pw-vet')
        resp = client.get(f'/bloco_prescricao/{bloco_id}/docx')

    assert resp.status_code == 200
    assert f'receita-{bloco_id}.docx' in resp.headers['Content-Disposition']
    texto = _texto_do_docx(resp.get_data())
    assert 'Peso ≥ 10kg 🐶 ½ comp.' in texto
    assert 'None' not in texto


def test_nome_arquivo_receita_docx_sem_acentos():
    bloco = SimpleNamespace(id=7, animal=SimpleNamespace(name='Mãezinha | Prefeitura'))
    assert nome_arquivo_receita_docx(bloco) == 'receita-7-maezinha-prefeitura.docx'
    assert nome_arquivo_receita_docx(SimpleNamespace(id=8, animal=None)) == 'receita-8.docx'

"""Laudo de imagem (ultrassom, raio-X) em PDF, montado pelo PetOrlândia.

Segue o modelo dos laudos da RS Serviços Veterinários: logotipo da clínica
laudante no canto, título do exame, quadro do paciente repetido em todas as
páginas, achados por órgão, impressão diagnóstica, assinatura com CRMV,
aviso de interpretação no rodapé e páginas de imagens em grade 2 x 3.

Assim o laudante não precisa montar o documento no Word: o texto chega pelo
Claude/ChatGPT (ou pela página de laudos) e as imagens pelo navegador.
"""
from __future__ import annotations

import re
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from services.receita_pdf import _carregar_logo, _compativel, _texto

AVISO_PADRAO = (
    'A impressão diagnóstica em exames de imagem não é absoluta, devendo ser confrontada com dados '
    'clínicos e laboratoriais, além de outros exames de imagem prévios e/ou subsequentes. Existem '
    'limitações inerentes ao método e as avaliações nem sempre podem ser consideradas conclusivas. '
    'Somente seu médico veterinário tem condições de interpretar corretamente o conjunto de todas '
    'estas informações.'
)

MAX_IMAGENS = 30
MAX_BYTES_IMAGEM = 15 * 1024 * 1024
LADO_MAX_PX = 1600

_MARGEM_X = 1.8 * cm
_TOPO = 6.3 * cm  # cabeçalho desenhado em todas as páginas
_BASE = 3.0 * cm  # aviso + numeração
_LARGURA = A4[0] - 2 * _MARGEM_X
_TEXTO = colors.HexColor('#1f2328')
_SUAVE = colors.HexColor('#5f6670')

CORPO = ParagraphStyle('laudo-corpo', fontName='Helvetica', fontSize=9, leading=12,
                       textColor=_TEXTO, spaceAfter=3, alignment=4)
OBS = ParagraphStyle('laudo-obs', parent=CORPO, fontName='Helvetica-Oblique', fontSize=8, leading=10.5,
                     textColor=_SUAVE)
SECAO = ParagraphStyle('laudo-secao', parent=CORPO, fontName='Helvetica-Bold', fontSize=10, leading=13,
                       spaceBefore=6, spaceAfter=3, alignment=0)
ITEM = ParagraphStyle('laudo-item', parent=CORPO, leftIndent=8, alignment=0, spaceAfter=1)
ASSINATURA = ParagraphStyle('laudo-assinatura', parent=CORPO, alignment=1, spaceAfter=0, leading=12.5)
AVISO = ParagraphStyle('laudo-aviso', fontName='Helvetica', fontSize=7.5, leading=9.5, textColor=_SUAVE)

_ROTULO = re.compile(r'^([A-Za-zÀ-ÿ0-9 /().\-]{2,45}):\s*(.*)$')


# ---------------------------------------------------------------------------
# Imagens
# ---------------------------------------------------------------------------

def preparar_imagem(dados: bytes) -> bytes:
    """JPEG RGB, orientado e reduzido (até 1600 px), pronto para o PDF.

    Aceita JPEG, PNG, WEBP e HEIC/HEIF (fotos de iPhone). Levanta ``ValueError``
    para o que não for imagem.
    """
    from PIL import Image as PILImage, ImageOps, UnidentifiedImageError

    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except Exception:  # noqa: BLE001 - HEIC é opcional
        pass
    if not dados:
        raise ValueError('Arquivo de imagem vazio.')
    if len(dados) > MAX_BYTES_IMAGEM:
        raise ValueError('Cada imagem pode ter até 15 MB.')
    try:
        with PILImage.open(BytesIO(dados)) as img:
            img = ImageOps.exif_transpose(img)
            img.load()
            if img.mode in ('RGBA', 'LA', 'P'):
                img = img.convert('RGBA')
                fundo = PILImage.new('RGB', img.size, (255, 255, 255))
                fundo.paste(img, mask=img.split()[-1])
                img = fundo
            else:
                img = img.convert('RGB')
            img.thumbnail((LADO_MAX_PX, LADO_MAX_PX))
            saida = BytesIO()
            img.save(saida, format='JPEG', quality=85, optimize=True)
            return saida.getvalue()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError('Um dos arquivos não é uma imagem válida (use JPG, PNG ou HEIC).') from exc


# ---------------------------------------------------------------------------
# Dados do cabeçalho
# ---------------------------------------------------------------------------

def _clinica_laudante(exame):
    if getattr(exame, 'marca', '') == 'Clínica':
        return exame.clinica_requisitante
    profissional = getattr(exame, 'profissional', None)
    veterinario = getattr(profissional, 'veterinario', None) if profissional else None
    clinica = getattr(veterinario, 'clinica', None) if veterinario else None
    if clinica is None and profissional is not None and getattr(profissional, 'clinica_id', None):
        from extensions import db
        from models import Clinica

        clinica = db.session.get(Clinica, profissional.clinica_id)
    return clinica


def _nome(obj, attr='name'):
    valor = getattr(obj, attr, None) if obj is not None else None
    if valor is None:
        return None
    return getattr(valor, 'name', valor)


def dados_paciente(exame, clinica_laudante=None) -> list[tuple[str, str]]:
    animal = getattr(exame, 'animal', None)
    sexo = getattr(animal, 'sex', None) if animal else None
    if sexo and getattr(animal, 'neutered', False):
        sexo = f"{sexo} ({'castrada' if sexo.lower().startswith('f') else 'castrado'})"
    requisitante = getattr(exame, 'clinica_requisitante', None)
    if requisitante is not None and clinica_laudante is not None and requisitante.id == clinica_laudante.id:
        requisitante = None  # exame feito direto com o laudante: o modelo usa "-"
    data = getattr(exame, 'data_exame', None)
    return [
        ('Paciente', getattr(animal, 'name', None) or '-'),
        ('Espécie', _nome(animal, 'species') or '-'),
        ('Idade', getattr(animal, 'age', None) or '-'),
        ('Raça', _nome(animal, 'breed') or '-'),
        ('Sexo', sexo or '-'),
        ('Tutor', _nome(exame, 'tutor') or '-'),
        ('Data', data.strftime('%d/%m/%Y') if data else '-'),
        ('Clínica Veterinária requisitante', getattr(requisitante, 'nome', None) or '-'),
    ]


# ---------------------------------------------------------------------------
# Texto do laudo
# ---------------------------------------------------------------------------

def _paragrafo_achado(linha: str):
    linha = linha.strip()
    if not linha:
        return None
    if linha.startswith('*'):
        return Paragraph(_texto(linha), OBS)
    casado = _ROTULO.match(linha)
    if casado and casado.group(2):
        return Paragraph(f'<b>{_texto(casado.group(1))}:</b> {_texto(casado.group(2))}', CORPO)
    return Paragraph(_texto(linha), CORPO)


def _historia_texto(exame, profissional_nome, crmv):
    historia = []
    for linha in (getattr(exame, 'descricao', None) or '').splitlines():
        paragrafo = _paragrafo_achado(linha)
        if paragrafo is not None:
            historia.append(paragrafo)
    impressao = [linha.strip() for linha in (getattr(exame, 'impressao_diagnostica', None) or '').splitlines() if linha.strip()]
    if impressao:
        bloco = [Paragraph('Impressão diagnóstica:', SECAO)]
        bloco.extend(Paragraph(_texto(linha), ITEM) for linha in impressao)
        historia.append(KeepTogether(bloco))
    assinatura = [Spacer(1, 0.9 * cm)]
    if profissional_nome:
        assinatura.append(Paragraph(f'<b>{_texto(profissional_nome)}</b>', ASSINATURA))
    assinatura.append(Paragraph('Médico veterinário', ASSINATURA))
    if crmv:
        assinatura.append(Paragraph(_texto(crmv), ASSINATURA))
    historia.append(KeepTogether(assinatura))
    return historia


def _grade_imagens(imagens: list[bytes]):
    """Páginas com até 6 imagens (2 colunas x 3 linhas), como no modelo."""
    from PIL import Image as PILImage

    historia = []
    espaco = 0.35 * cm
    # O quadro do SimpleDocTemplate tem 6 pt de respiro em cada borda; a grade
    # precisa caber inteira nele, senão a tabela é partida entre páginas.
    largura_util = _LARGURA - 12 - 1
    altura_util = A4[1] - _TOPO - _BASE - 12 - 0.2 * cm
    largura_celula = largura_util / 2 - espaco
    altura_celula = altura_util / 3 - espaco
    for inicio in range(0, len(imagens), 6):
        historia.append(PageBreak())
        celulas = []
        for dados in imagens[inicio:inicio + 6]:
            with PILImage.open(BytesIO(dados)) as img:
                largura_px, altura_px = img.size
            escala = min(largura_celula / largura_px, altura_celula / altura_px)
            celulas.append(Image(BytesIO(dados), width=largura_px * escala, height=altura_px * escala))
        while len(celulas) % 2:
            celulas.append('')
        linhas = [celulas[i:i + 2] for i in range(0, len(celulas), 2)]
        tabela = Table(linhas, colWidths=[largura_celula + espaco] * 2,
                       rowHeights=[altura_celula + espaco] * len(linhas))
        tabela.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        historia.append(tabela)
    return historia


# ---------------------------------------------------------------------------
# Documento
# ---------------------------------------------------------------------------

def gerar_pdf_laudo_imagem(exame, imagens: list[bytes] | None = None, *, aviso: str | None = None) -> bytes:
    """Bytes do PDF do laudo. ``imagens`` já passadas por :func:`preparar_imagem`."""
    imagens = list(imagens or [])[:MAX_IMAGENS]
    clinica = _clinica_laudante(exame)
    logo = getattr(exame, 'logo_personalizado', None) or (_carregar_logo(clinica) if clinica else None)
    titulo = (getattr(exame, 'titulo', None) or getattr(exame, 'tipo_exame', None) or 'Laudo de imagem').strip()
    campos = dict(dados_paciente(exame, clinica))
    profissional_nome = getattr(exame, 'profissional_nome', None) or _nome(exame, 'profissional')
    crmv = getattr(exame, 'profissional_crmv', None)
    if crmv and not crmv.upper().startswith('CRMV'):
        crmv = f'CRMV {crmv}'
    aviso_paragrafo = Paragraph(_texto(aviso or AVISO_PADRAO), AVISO)
    protocolo = getattr(exame, 'id', None)

    def desenhar(canvas, doc):
        canvas.saveState()
        topo = A4[1] - 1.2 * cm
        esquerda, direita = _MARGEM_X, A4[0] - _MARGEM_X
        if logo:
            dados_logo, largura_px, altura_px = logo
            lado = 2.4 * cm
            escala = lado / max(largura_px, altura_px)
            largura, altura = largura_px * escala, altura_px * escala
            canvas.drawImage(_leitor(dados_logo), direita - largura, topo - altura, width=largura, height=altura)
        elif clinica is not None:
            canvas.setFont('Helvetica-Bold', 9)
            canvas.setFillColor(_SUAVE)
            canvas.drawRightString(direita, topo - 0.4 * cm, _compativel(clinica.nome or ''))
        y = topo - 2.75 * cm
        canvas.setFillColor(_TEXTO)
        titulo_pdf = _compativel(titulo)
        largura_titulo = canvas.stringWidth(titulo_pdf, 'Helvetica-Bold', 13)
        canvas.setFont('Helvetica-Bold', min(13, 13 * _LARGURA / max(largura_titulo, 1)))
        canvas.drawString(esquerda, y, titulo_pdf)
        y -= 0.3 * cm
        canvas.setStrokeColor(colors.HexColor('#3a3f45'))
        canvas.setLineWidth(0.6)
        canvas.line(esquerda, y, direita, y)

        def campo(rotulo, x, yy):
            valor = _compativel(str(campos.get(rotulo) or '-'))
            canvas.setFont('Helvetica', 9.5)
            texto = f'{rotulo}: '
            canvas.drawString(x, yy, texto)
            canvas.setFont('Helvetica-Bold', 9.5)
            canvas.drawString(x + canvas.stringWidth(texto, 'Helvetica', 9.5), yy, valor)

        y -= 0.5 * cm
        colunas = (esquerda, esquerda + _LARGURA * 0.48, esquerda + _LARGURA * 0.78)
        campo('Paciente', colunas[0], y)
        campo('Espécie', colunas[1], y)
        campo('Idade', colunas[2], y)
        y -= 0.45 * cm
        campo('Raça', colunas[0], y)
        campo('Sexo', colunas[1], y)
        y -= 0.45 * cm
        campo('Tutor', colunas[0], y)
        campo('Data', colunas[1], y)
        y -= 0.45 * cm
        campo('Clínica Veterinária requisitante', colunas[0], y)
        y -= 0.3 * cm
        canvas.line(esquerda, y, direita, y)

        _, altura_aviso = aviso_paragrafo.wrap(_LARGURA, _BASE)
        aviso_paragrafo.drawOn(canvas, esquerda, 1.05 * cm)
        canvas.setFont('Helvetica', 7)
        canvas.setFillColor(_SUAVE)
        rodape = f'Protocolo {protocolo} · pág. {doc.page}' if protocolo else f'pág. {doc.page}'
        canvas.drawRightString(direita, 0.6 * cm, rodape)
        canvas.drawString(esquerda, 0.6 * cm, 'Documento gerado no PetOrlândia')
        canvas.restoreState()

    historia = _historia_texto(exame, profissional_nome, crmv)
    if imagens:
        historia.extend(_grade_imagens(imagens))
    saida = BytesIO()
    doc = SimpleDocTemplate(
        saida, pagesize=A4, leftMargin=_MARGEM_X, rightMargin=_MARGEM_X,
        topMargin=_TOPO, bottomMargin=_BASE, title=_compativel(titulo),
        author=_compativel(profissional_nome or getattr(clinica, 'nome', None) or 'PetOrlândia'),
        creator='PetOrlândia',
    )
    doc.build(historia, onFirstPage=desenhar, onLaterPages=desenhar)
    return saida.getvalue()


def _leitor(dados: bytes):
    from reportlab.lib.utils import ImageReader

    return ImageReader(BytesIO(dados))


def nome_arquivo(exame) -> str:
    from werkzeug.utils import secure_filename

    animal = getattr(getattr(exame, 'animal', None), 'name', None) or 'paciente'
    tipo = (getattr(exame, 'tipo_exame', None) or 'laudo').split()[0]
    data = getattr(exame, 'data_exame', None)
    sufixo = data.strftime('%d-%m-%Y') if data else str(getattr(exame, 'id', ''))
    return secure_filename(f'{tipo}_{animal}_{sufixo}.pdf') or 'laudo.pdf'


# ---------------------------------------------------------------------------
# Imagens vindas do Google Drive ou de links HTTPS (MCP no Claude/ChatGPT)
# ---------------------------------------------------------------------------

_DRIVE_ID = re.compile(r'^[A-Za-z0-9_-]{20,}$')
_DRIVE_PADROES = (
    re.compile(r'/file/d/([A-Za-z0-9_-]{20,})'),
    re.compile(r'/d/([A-Za-z0-9_-]{20,})'),
    re.compile(r'[?&]id=([A-Za-z0-9_-]{20,})'),
)


def id_drive(referencia: str) -> str | None:
    """ID do arquivo no Google Drive a partir do link ou do próprio ID."""
    texto = (referencia or '').strip()
    if _DRIVE_ID.match(texto):
        return texto
    if 'google.com' not in texto:
        return None
    for padrao in _DRIVE_PADROES:
        casado = padrao.search(texto)
        if casado:
            return casado.group(1)
    return None


def url_download(referencia: str) -> str:
    """URL HTTPS que entrega o arquivo direto (o link do Drive redireciona)."""
    drive = id_drive(referencia)
    if drive:
        return f'https://drive.usercontent.google.com/download?id={drive}&export=download'
    texto = (referencia or '').strip()
    if not texto.lower().startswith('https://'):
        raise ValueError('Envie links do Google Drive ou endereços HTTPS das imagens.')
    return texto


def baixar_imagens(referencias) -> list[bytes]:
    """Baixa e prepara as imagens. Arquivos do Drive precisam estar com
    "Qualquer pessoa com o link" (o PetOrlândia não entra na conta do laudante)."""
    return [dados for dados, _origem in baixar_imagens_com_origem(referencias)]


def baixar_imagens_com_origem(referencias) -> list[tuple[bytes, str]]:
    """Como ``baixar_imagens``, dizendo de onde veio cada uma: ``drive`` ou ``link``."""
    from security.url_safe import ExternalFetchError, ExternalResponseTooLarge, UnsafeExternalURL, safe_fetch_url

    if isinstance(referencias, str):
        referencias = [parte for parte in re.split(r'[\s,;]+', referencias) if parte]
    referencias = [str(ref).strip() for ref in (referencias or []) if str(ref).strip()]
    if len(referencias) > MAX_IMAGENS:
        raise ValueError(f'Envie no máximo {MAX_IMAGENS} imagens por laudo.')
    imagens = []
    for posicao, referencia in enumerate(referencias, start=1):
        try:
            resposta = safe_fetch_url(url_download(referencia), timeout=20, max_bytes=MAX_BYTES_IMAGEM)
        except ExternalResponseTooLarge as exc:
            raise ValueError(f'A imagem {posicao} passa de 15 MB.') from exc
        except (UnsafeExternalURL, ExternalFetchError) as exc:
            raise ValueError(_erro_download(referencia, posicao)) from exc
        tipo = (resposta.headers.get('Content-Type') or resposta.headers.get('content-type') or '').lower()
        if 'text/html' in tipo:
            raise ValueError(_erro_download(referencia, posicao))
        try:
            imagens.append((preparar_imagem(resposta.content), 'drive' if id_drive(referencia) else 'link'))
        except ValueError as exc:
            raise ValueError(f'A imagem {posicao} não é uma imagem válida (JPG, PNG ou HEIC).') from exc
    return imagens


def _erro_download(referencia: str, posicao: int) -> str:
    if id_drive(referencia):
        return (
            f'Não consegui baixar a imagem {posicao} do Google Drive. Compartilhe a pasta das imagens '
            'como "Qualquer pessoa com o link pode ver" e tente de novo.'
        )
    return f'Não consegui baixar a imagem {posicao} pelo link informado.'

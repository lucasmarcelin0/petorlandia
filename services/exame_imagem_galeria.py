"""Galeria das imagens de um exame de imagem, guardadas no PetOrlândia.

As imagens que entram no PDF do laudo (enviadas pelo celular ou por link do
Drive) ficam também como arquivos do exame: a página do laudo mostra a
galeria para o laudante e para a clínica, e o PDF pode ser refeito depois sem
mandar as imagens de novo.
"""

from __future__ import annotations

import os
import uuid
from io import BytesIO

from flask import current_app

from extensions import db

PASTA_S3 = 'laudos_exames/imagens'


def arquivos(exame) -> list:
    from models import ExameImagemArquivo

    if not exame or not getattr(exame, 'id', None):
        return []
    try:
        return (
            ExameImagemArquivo.query.filter_by(exame_imagem_id=exame.id)
            .order_by(ExameImagemArquivo.ordem, ExameImagemArquivo.id)
            .all()
        )
    except Exception:  # noqa: BLE001 - tabela ainda não criada não derruba a página
        db.session.rollback()
        return []


def salvar(exame, imagens: list[bytes], origens: list[str] | None = None, *, commit=True) -> int:
    """Troca a galeria do exame pelas imagens novas (já preparadas em JPEG).

    Os arquivos antigos continuam no armazenamento; só deixam a galeria.
    Devolve quantas imagens ficaram guardadas.
    """
    from werkzeug.datastructures import FileStorage

    from app import upload_to_s3
    from models import ExameImagemArquivo

    if not exame or not imagens:
        return 0
    origens = list(origens or [])
    novas = []
    for posicao, dados in enumerate(imagens, start=1):
        nome = f'exame{exame.id}_{posicao:02d}_{uuid.uuid4().hex[:10]}.jpg'
        arquivo = FileStorage(stream=BytesIO(dados), filename=nome, content_type='image/jpeg')
        url = upload_to_s3(arquivo, nome, folder=PASTA_S3)
        if not url:
            raise ValueError('Não foi possível guardar as imagens do exame.')
        origem = origens[posicao - 1] if posicao - 1 < len(origens) else 'upload'
        novas.append(ExameImagemArquivo(
            exame_imagem_id=exame.id,
            ordem=posicao,
            url=url,
            filename=f'imagem-{posicao:02d}.jpg',
            content_type='image/jpeg',
            tamanho=len(dados),
            origem=(origem or 'upload')[:20],
        ))
    ExameImagemArquivo.query.filter_by(exame_imagem_id=exame.id).delete(synchronize_session=False)
    db.session.add_all(novas)
    if commit:
        db.session.commit()
    return len(novas)


def ler(arquivo) -> bytes:
    """Bytes de uma imagem da galeria (S3 público ou ``/static`` local)."""
    return ler_url(getattr(arquivo, 'url', '') or '')


def ler_url(url: str, *, max_bytes: int | None = None) -> bytes:
    """Bytes de um arquivo guardado pelo PetOrlândia (S3 público ou ``/static`` local)."""
    url = url or ''
    if url.startswith('/static/'):
        caminho = os.path.realpath(os.path.join(current_app.root_path, url.lstrip('/')))
        raiz = os.path.realpath(os.path.join(current_app.root_path, 'static'))
        if not caminho.startswith(raiz + os.sep):
            raise ValueError('Imagem fora da pasta de arquivos.')
        with open(caminho, 'rb') as handle:
            return handle.read()
    from security.url_safe import safe_fetch_url
    from services.laudo_imagem_pdf import MAX_BYTES_IMAGEM

    return safe_fetch_url(url, timeout=30, max_bytes=max_bytes or MAX_BYTES_IMAGEM).content


def carregar(exame) -> list[bytes]:
    """Imagens guardadas, prontas para o PDF; as que falharem ficam de fora."""
    from services.laudo_imagem_pdf import preparar_imagem

    imagens = []
    for arquivo in arquivos(exame):
        try:
            imagens.append(preparar_imagem(ler(arquivo)))
        except Exception as exc:  # noqa: BLE001
            current_app.logger.warning('Imagem %s do exame %s indisponível: %s', arquivo.id, exame.id, exc)
    return imagens

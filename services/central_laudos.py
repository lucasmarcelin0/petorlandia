"""Edição privada compartilhada entre o editor e clientes MCP."""
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

from flask import current_app, url_for
from werkzeug.datastructures import FileStorage
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from extensions import db
from helpers import has_veterinarian_profile
from models import ExameImagem, ExameImagemArquivo
from models.consulta import LaudoFoto, LaudoModelo, LaudoTrabalho, LaudoVersao
from services import exame_imagem_galeria as galeria
from services.laudo_imagem_pdf import MAX_IMAGENS, preparar_imagem, gerar_pdf_laudo_imagem, nome_arquivo
from time_utils import now_in_brazil, utcnow

CAMPOS = {'titulo': 150, 'descricao': 40000, 'impressao_diagnostica': 10000}
MARCAS = ('Profissional', 'Clínica', 'Compartilhada', 'Personalizada')


class Conflito(ValueError):
    pass


def texto(valor, limite):
    if not isinstance(valor, str) or len(valor) > limite or any(
        ord(c) < 32 and c not in '\r\n\t' for c in valor
    ):
        raise ValueError(f'Texto inválido ou acima de {limite} caracteres.')
    return valor.strip()


def autorizado(user, exame):
    return exame and (user.role == 'admin' or (
        exame.profissional_id == user.id and has_veterinarian_profile(user)))


def obter(exame):
    return db.session.get(LaudoTrabalho, exame.id) or LaudoTrabalho(
        exame_id=exame.id, revisao=0, dados={}, agenda={}, origem='Web',
        etapa='Finalizado' if exame.arquivo_pdf_url or exame.liberado_para_clinica else 'Em elaboração')


def editar(exame, revisao):
    trabalho = obter(exame)
    if type(revisao) is not int or revisao != trabalho.revisao:
        raise Conflito('Outra sessão alterou este laudo. Copie seu texto e recarregue a página.')
    trabalho.atualizado = utcnow()
    db.session.add(trabalho)
    return trabalho


def gravar():
    try:
        db.session.commit()
    except (StaleDataError, IntegrityError) as exc:
        db.session.rollback()
        raise Conflito('O laudo mudou em outra sessão. Recarregue antes de editar.') from exc


def dados_atuais(exame, trabalho):
    dados = {campo: getattr(exame, campo) or '' for campo in CAMPOS}
    dados.update(marca='Profissional', modelo=None)
    dados.update(trabalho.dados)
    if 'fotos' not in dados:
        dados['fotos'] = [dict(ref=f'g{a.id}', legenda='', tamanho=100) for a in galeria.arquivos(exame)]
    return dados


def modelos(user, exame):
    return LaudoModelo.query.filter(
        LaudoModelo.autor_id == user.id,
        db.or_(LaudoModelo.clinica_id.is_(None), LaudoModelo.clinica_id == exame.clinica_requisitante_id)
    ).order_by(LaudoModelo.id.desc()).all()


def validar(exame, user, dados):
    if not isinstance(dados, dict):
        raise ValueError('Preencha o laudo.')
    resultado = {k: texto(dados.get(k, ''), limite) for k, limite in CAMPOS.items()}
    resultado['titulo'] = resultado['titulo'] or exame.tipo_exame
    marca = dados.get('marca', 'Profissional')
    modelo = dados.get('modelo')
    if marca not in MARCAS or (modelo is not None and modelo not in [m.id for m in modelos(user, exame)]):
        raise ValueError('Escolha um modelo disponível.')
    fotos = dados.get('fotos', [])
    if not isinstance(fotos, list) or len(fotos) > MAX_IMAGENS:
        raise ValueError(f'Use até {MAX_IMAGENS} imagens.')
    refs = {f'g{a.id}' for a in galeria.arquivos(exame)}
    refs.update(f'p{f.id}' for f in LaudoFoto.query.filter_by(exame_id=exame.id))
    itens = []
    for foto in fotos:
        if not isinstance(foto, dict) or not isinstance(foto.get('ref'), str) or foto['ref'] not in refs:
            raise ValueError('A galeria mudou. Recarregue a página.')
        refs.remove(foto['ref'])
        if foto.get('tamanho') not in (50, 75, 100):
            raise ValueError('Escolha um tamanho válido.')
        itens.append(dict(ref=foto['ref'], tamanho=foto['tamanho'], legenda=texto(foto.get('legenda', ''), 70)))
    return dict(resultado, marca=marca, modelo=modelo, fotos=itens)


def foto_bytes(exame, ref):
    if ref.startswith('p') and ref[1:].isdigit():
        foto = LaudoFoto.query.filter_by(exame_id=exame.id, id=int(ref[1:])).first()
        if foto:
            return foto.imagem
    for item in galeria.arquivos(exame):
        if ref == f'g{item.id}':
            return preparar_imagem(galeria.ler(item))
    raise ValueError('Imagem indisponível.')


def imagem_formatada(dados, foto):
    from PIL import Image, ImageDraw, ImageFont

    if foto['tamanho'] == 100 and not foto['legenda']:
        return dados
    with Image.open(BytesIO(dados)) as original:
        w, h = original.size
        largura = max(w, 1200)
        altura = round(h * largura / w)
        if largura * altura > 8000000:
            raise ValueError('Confira a proporção da imagem.')
        moldura = Image.new('RGB', (largura, altura + (60 if foto['legenda'] else 0)), 'white')
        original = original.resize((max(1, largura * foto['tamanho'] // 100),
                                    max(1, altura * foto['tamanho'] // 100)), Image.Resampling.LANCZOS)
        moldura.paste(original, ((largura-original.width)//2, (altura-original.height)//2))
        if foto['legenda']:
            desenho = ImageDraw.Draw(moldura)
            fonte = ImageFont.load_default(size=28)
            tamanho = min(28, int(28 * (largura-20) / max(1, desenho.textlength(foto['legenda'], font=fonte))))
            desenho.text((10, altura+8), foto['legenda'], font=ImageFont.load_default(size=tamanho), fill='black')
        saida = BytesIO()
        moldura.save(saida, format='JPEG', quality=95)
        return saida.getvalue()


def documento(exame, dados, user):
    from PIL import Image

    doc = SimpleNamespace(**{k: getattr(exame, k) for k in (
        'id', 'tipo_exame', 'animal', 'tutor', 'clinica_requisitante', 'profissional',
        'data_exame', 'profissional_nome', 'profissional_crmv')})
    for campo in CAMPOS:
        setattr(doc, campo, dados[campo])
    if user.id == exame.profissional_id:
        doc.profissional_nome = user.name
        doc.profissional_crmv = getattr(user.veterinario, 'crmv_exibicao', None)
    doc.marca = dados['marca']
    if doc.marca == 'Compartilhada' and doc.clinica_requisitante:
        doc.titulo = f'{doc.titulo} • {doc.clinica_requisitante.nome}'
    if dados.get('modelo') and doc.marca in ('Personalizada', 'Compartilhada'):
        modelo = next((m for m in modelos(user, exame) if m.id == dados['modelo']), None)
        if modelo and modelo.logo:
            with Image.open(BytesIO(modelo.logo)) as logo:
                doc.logo_personalizado = (modelo.logo, *logo.size)
    imagens = [imagem_formatada(foto_bytes(exame, f['ref']), f) for f in dados['fotos']]
    return doc, imagens


def arquivar(exame, autor=None, pdf=None, origem=None):
    if not exame.arquivo_pdf_url:
        return
    if LaudoVersao.query.filter_by(exame_id=exame.id, url=exame.arquivo_pdf_url).first():
        return
    dados = {k: getattr(exame, k) for k in CAMPOS}
    dados.update(origem=origem, profissional=exame.profissional_nome, crmv=exame.profissional_crmv)
    db.session.add(LaudoVersao(exame_id=exame.id, url=exame.arquivo_pdf_url,
                                autor_id=autor, resumo=sha256(pdf).hexdigest() if pdf else None, dados=dados))


def finalizar(user, exame, trabalho, dados, doc, imagens, destino):
    from app import _integration_store_exame_pdf_upload
    from services import google_drive, fluxo_laudos as fluxo
    if (user.id != exame.profissional_id or not doc.profissional_crmv
            or not user.veterinario.pode_assinar):
        raise ValueError('O responsável deve entrar com seu perfil e informar o CRMV.')
    if dados['marca'] == 'Personalizada' and not getattr(doc, 'logo_personalizado', None):
        raise ValueError('Selecione um modelo com logotipo personalizado.')
    if not dados['descricao'] or not dados['impressao_diagnostica']:
        raise ValueError('Confira os achados e a impressão diagnóstica antes de finalizar.')
    if destino is not None:
        if not exame.clinica_requisitante or destino != exame.clinica_requisitante_id:
            raise ValueError('Confira a clínica de destino e recarregue o editor.')
    arquivar(exame)
    pdf = gerar_pdf_laudo_imagem(doc, imagens)
    nome = nome_arquivo(doc)
    for campo in (*CAMPOS, 'profissional_nome', 'profissional_crmv'):
        setattr(exame, campo, getattr(doc, campo))
    if imagens:
        galeria.salvar(exame, imagens, commit=False)
    else:
        ExameImagemArquivo.query.filter_by(exame_imagem_id=exame.id).delete()
    LaudoFoto.query.filter_by(exame_id=exame.id).delete()
    anterior = exame.status
    arquivo = FileStorage(stream=BytesIO(pdf), filename=nome, content_type='application/pdf')
    _integration_store_exame_pdf_upload(user, exame, arquivo, commit=False)
    if anterior.startswith('liberado'):
        exame.status = anterior
    arquivar(exame, user.id, pdf, trabalho.origem)
    trabalho.dados = {k: dados[k] for k in ('marca', 'modelo')}
    trabalho.etapa = 'Finalizado'
    trabalho.correcao = None
    if trabalho.pedido:
        trabalho.pedido = dict(trabalho.pedido, pendencias=[])
    fluxo.lancar(exame, trabalho)
    if destino is not None and not exame.liberado_para_clinica:
        exame.liberado_para_clinica = True
        exame.data_liberacao_clinica = now_in_brazil()
        exame.usuario_que_liberou_id = user.id
        exame.status = 'liberado_para_clinica'
    fluxo.recibo(exame, trabalho)
    gravar()
    try:
        google_drive.agendar_envio(user, exame, pdf, nome)
        if exame.liberado_para_clinica:
            google_drive.agendar_clinica(exame.clinica_requisitante_id)
    except Exception:
        current_app.logger.exception('Falha de sincronização do exame %s', exame.id)
        return False
    return True


def _contexto_mcp(exame, trabalho):
    from services.oauth_provider import _oauth_issuer
    return dict(exame_id=exame.id, revisao=trabalho.revisao, etapa=trabalho.etapa,
                clinica_id=exame.clinica_requisitante_id,
                clinica=getattr(exame.clinica_requisitante, 'nome', None),
                paciente=getattr(exame.animal, 'name', None),
                data_exame=exame.data_exame.isoformat() if exame.data_exame else None,
                tipo_exame=exame.tipo_exame, acesso_tutor=bool(exame.liberado_para_tutor),
                editor=_oauth_issuer() + url_for('editor_laudo', exame_id=exame.id))


def publicar_mcp(user, args):
    """Emite a revisão que já está no servidor, sem receber texto ou destinatários novos."""
    from services.oauth_provider import _oauth_issuer

    campos = {'exame_id', 'revisao', 'clinica_id'}
    if (set(args) != campos | {'confirmar_publicacao'} or args.get('confirmar_publicacao') is not True
            or any(type(args.get(k)) is not int for k in campos)):
        raise ValueError('Confirme a publicação da revisão e a clínica solicitante.')
    exame = ExameImagem.query.filter_by(id=args['exame_id'], profissional_id=user.id).with_for_update().first()
    if not exame or not has_veterinarian_profile(user) or not user.veterinario.pode_assinar:
        raise PermissionError('Somente o responsável do exame com CRMV pode publicar.')
    if exame.clinica_requisitante_id != args['clinica_id'] or exame.liberado_para_tutor:
        raise ValueError('Confira o destino e os acessos no editor antes de publicar.')
    trabalho = obter(exame)
    pedido = trabalho.pedido or {}
    repetido = (trabalho.etapa == 'Finalizado' and pedido.get('revisao_publicada_mcp') == args['revisao']
                and exame.liberado_para_clinica and exame.arquivo_pdf_url)
    if not repetido:
        if trabalho.etapa != 'Em revisão' or trabalho.origem != 'MCP' or pedido.get('pendencias'):
            raise ValueError('Confira as pendências e salve o rascunho MCP para revisão antes de publicar.')
        trabalho = editar(exame, args['revisao'])
        dados = validar(exame, user, dados_atuais(exame, trabalho))
        trabalho.pedido = dict(pedido, revisao_publicada_mcp=args['revisao'])
        drive = finalizar(user, exame, trabalho, dados, *documento(exame, dados, user), destino=args['clinica_id'])
    resposta = _contexto_mcp(exame, trabalho)
    resposta.update(entregue_para_clinica=True, ja_publicado=bool(repetido),
                    revisao_aprovada=args['revisao'], pdf_disponivel=True,
                    laudo=_oauth_issuer() + url_for('portal_resultado_logado', exame_id=exame.id))
    if not repetido and not drive:
        resposta['aviso'] = 'Laudo disponível no site. Verifique a sincronização do Drive.'
    return resposta


def mcp(user, args, escrita):
    if type(args.get('exame_id')) is not int:
        raise ValueError('Informe o protocolo numérico do exame.')
    exame = db.session.get(ExameImagem, args['exame_id'])
    if not exame or exame.profissional_id != user.id or not has_veterinarian_profile(user):
        raise PermissionError('Apenas o laudante responsável pode acessar o rascunho.')
    trabalho = obter(exame)
    dados = dados_atuais(exame, trabalho)
    if escrita:
        if args.get('confirmar_gravacao') is not True:
            raise ValueError('Confirme o salvamento do rascunho.')
        if set(args) - (set(CAMPOS) | {'exame_id', 'revisao', 'confirmar_gravacao', 'pendencias'}):
            raise ValueError('O rascunho aceita apenas texto, sem assinatura ou liberação.')
        novos = {k: texto(args[k], CAMPOS[k]) for k in CAMPOS if k in args}
        if not novos.get('descricao'):
            raise ValueError('Informe os achados confirmados.')
        trabalho = editar(exame, args.get('revisao'))
        pendencias = args.get('pendencias', [])
        if not isinstance(pendencias, list) or len(pendencias) > 20:
            raise ValueError('Informe até 20 pendências para revisão.')
        trabalho.pedido = dict(trabalho.pedido or {}, pendencias=[texto(p, 300) for p in pendencias])
        trabalho.dados = {**dados, **novos}
        trabalho.origem = 'MCP'
        trabalho.etapa = 'Em revisão'
        gravar()
    resposta = _contexto_mcp(exame, trabalho)
    resposta.update(imagens=len(dados['fotos']), pendencias=(trabalho.pedido or {}).get('pendencias', []),
                    rascunho_privado=trabalho.etapa != 'Finalizado',
                    clinica_tem_acesso_a_versao_final=bool(exame.liberado_para_clinica))
    if not escrita:
        biblioteca = modelos(user, exame)
        escolhido = next((m for m in biblioteca if m.id == dados.get('modelo')), None)
        pedido = trabalho.pedido or {}
        resposta.update({k: dados[k] for k in CAMPOS},
                        motivo=pedido.get('motivo'), suspeita_clinica=pedido.get('suspeita'),
                        correcao=trabalho.correcao,
                        modelo_sugerido=dict(nome=escolhido.nome, **escolhido.dados) if escolhido else None,
                        modelos=[dict(nome=m.nome, **m.dados) for m in biblioteca[:10]])
    return resposta


def listar_mcp(user, args):
    """Busca da conexão restrita. Não expõe links de escrita ou códigos de acesso."""
    from datetime import date
    from sqlalchemy.orm import joinedload
    from models import Animal, Clinica
    from services.fluxo_laudos import etapa

    query = db.session.query(ExameImagem, LaudoTrabalho).outerjoin(LaudoTrabalho).filter(
        ExameImagem.profissional_id == user.id).options(
            joinedload(ExameImagem.animal), joinedload(ExameImagem.clinica_requisitante))
    if args.get('nome_clinica'):
        query = query.filter(ExameImagem.clinica_requisitante.has(
            Clinica.nome.icontains(texto(args['nome_clinica'], 160), autoescape=True)))
    if args.get('nome_animal'):
        query = query.filter(ExameImagem.animal.has(
            Animal.name.icontains(texto(args['nome_animal'], 160), autoescape=True)))
    if args.get('desde'):
        query = query.filter(ExameImagem.data_exame >= date.fromisoformat(texto(args['desde'], 10)))
    limite = args.get('limite', 10)
    if type(limite) is not int or limite < 1:
        raise ValueError('Informe um limite positivo.')
    itens = []
    for e, t in query.order_by(ExameImagem.data_exame.desc().nullslast(), ExameImagem.id.desc()).limit(min(limite, 30)):
        itens.append(dict(exame_id=e.id, paciente=e.animal.name, tipo_exame=e.tipo_exame,
                          data_exame=e.data_exame.isoformat() if e.data_exame else None,
                          clinica=getattr(e.clinica_requisitante, 'nome', None),
                          etapa=etapa(e, t), pdf_disponivel=bool(e.arquivo_pdf_url)))
    return dict(laudos=itens, total=len(itens))

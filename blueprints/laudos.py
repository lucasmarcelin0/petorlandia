"""Central de laudos de imagem, registrada no domínio de pacientes."""
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO

from flask import abort, current_app, flash, jsonify, make_response, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm.exc import StaleDataError
from werkzeug.datastructures import FileStorage

from blueprints.pacientes import bp, _portal_registrar_acesso
from extensions import db
from helpers import has_veterinarian_profile
from models import Animal, Clinica, ExameImagem, ExameImagemArquivo, Notification, User, Veterinario
from models.consulta import LaudoFoto, LaudoModelo, LaudoTrabalho, LaudoVersao
from services import central_laudos as central, exame_imagem_galeria as galeria, portal_resultados as portal
from services.laudo_imagem_docx import gerar_docx_laudo_imagem, MIMETYPE_DOCX, nome_arquivo_docx
from services.laudo_imagem_pdf import gerar_pdf_laudo_imagem, nome_arquivo, preparar_imagem, MAX_IMAGENS, MAX_BYTES_IMAGEM
from time_utils import now_in_brazil


def _privado(response):
    resposta = make_response(response)
    resposta.headers['Cache-Control'] = 'private, no-store'
    return resposta


def authorize_exame(exame_id):
    exame = db.get_or_404(ExameImagem, exame_id)
    if not central.autorizado(current_user, exame):
        abort(403)
    return exame


def _avisar(uid, mensagem):
    if uid:
        db.session.add(Notification(user_id=uid, message=mensagem, channel='app', kind='laudo'))


@bp.get('/exames-imagem/<int:exame_id>/editor/foto/<ref>')
@login_required
def foto_laudo(exame_id, ref):
    exame = authorize_exame(exame_id)
    try:
        dados = central.foto_bytes(exame, ref)
    except ValueError:
        abort(404)
    return _privado(send_file(BytesIO(dados), mimetype='image/jpeg'))


@bp.get('/exames-imagem/<int:exame_id>/versao/<int:versao_id>')
@login_required
def versao_laudo(exame_id, versao_id):
    from app import _integration_absolute_public_url
    exame = authorize_exame(exame_id)
    versao = LaudoVersao.query.filter_by(exame_id=exame.id, id=versao_id).first_or_404()
    _portal_registrar_acesso(exame, 'versao_pdf')
    return _privado(redirect(_integration_absolute_public_url(versao.url)))


def _modelo(exame):
    form = request.form
    nome = central.texto(form.get('nome'), 100)
    if not nome:
        raise ValueError('Dê um nome ao modelo.')
    modelo = LaudoModelo(autor_id=current_user.id, nome=nome,
                         clinica_id=exame.clinica_requisitante_id if form.get('local') else None,
                         dados={k: central.texto(form.get(k, ''), 8000) for k in ('estrutura', 'frases')})
    if request.files.get('logo'):
        modelo.logo = preparar_imagem(request.files['logo'].read(MAX_BYTES_IMAGEM+1))
    db.session.add(modelo)
    central.gravar()
    return jsonify(id=modelo.id, nome=nome, **modelo.dados)


def _finalizar(exame, trabalho, dados, doc, imagens):
    from app import _integration_store_exame_pdf_upload
    from services import google_drive
    if (current_user.id != exame.profissional_id or not doc.profissional_crmv
            or not current_user.veterinario.pode_assinar):
        raise ValueError('O responsável deve entrar com seu perfil e informar o CRMV.')
    if dados['marca'] == 'Personalizada' and not getattr(doc, 'logo_personalizado', None):
        raise ValueError('Selecione um modelo com logotipo personalizado.')
    if not dados['descricao'] or not dados['impressao_diagnostica']:
        raise ValueError('Confira os achados e a impressão diagnóstica antes de finalizar.')
    central.arquivar(exame)
    pdf = gerar_pdf_laudo_imagem(doc, imagens)
    nome = nome_arquivo(doc)
    for campo in (*central.CAMPOS, 'profissional_nome', 'profissional_crmv'):
        setattr(exame, campo, getattr(doc, campo))
    if imagens:
        galeria.salvar(exame, imagens, commit=False)
    else:
        ExameImagemArquivo.query.filter_by(exame_imagem_id=exame.id).delete()
    LaudoFoto.query.filter_by(exame_id=exame.id).delete()
    anterior = exame.status
    arquivo = FileStorage(stream=BytesIO(pdf), filename=nome, content_type='application/pdf')
    _integration_store_exame_pdf_upload(current_user, exame, arquivo, commit=False)
    if anterior.startswith('liberado'):
        exame.status = anterior
    central.arquivar(exame, current_user.id, pdf, trabalho.origem)
    trabalho.dados = {k: dados[k] for k in ('marca', 'modelo')}
    trabalho.etapa = 'Finalizado'
    trabalho.correcao = None
    if exame.liberado_para_clinica:
        _avisar(trabalho.solicitante_id, f'Nova versão do laudo #{exame.id} disponível em Resultados.')
    central.gravar()
    try:
        google_drive.agendar_envio(current_user, exame, pdf, nome)
        if exame.liberado_para_clinica:
            google_drive.agendar_clinica(exame.clinica_requisitante_id)
    except Exception:
        current_app.logger.exception('Falha de sincronização do exame %s', exame.id)
        flash('Laudo salvo. Verifique a sincronização com o Drive.', 'warning')
    return jsonify(url=url_for('portal_resultado_logado', exame_id=exame.id))


@bp.route('/exames-imagem/<int:exame_id>/editor', methods=['GET', 'POST'])
@login_required
def editor_laudo(exame_id):
    exame = authorize_exame(exame_id)
    trabalho = central.obter(exame)
    if request.method == 'GET':
        dados = central.dados_atuais(exame, trabalho)
        modelos = [dict(id=m.id, nome=m.nome, local=bool(m.clinica_id), **m.dados)
                   for m in central.modelos(current_user, exame)]
        versoes = LaudoVersao.query.filter_by(exame_id=exame.id).order_by(LaudoVersao.id.desc()).all()
        return _privado(render_template('resultados/editor.html', exame=exame, dados=dados,
                                         trabalho=trabalho, modelos=modelos, marcas=central.MARCAS, versoes=versoes))
    try:
        acao = request.args.get('acao')
        if acao == 'modelo':
            return _modelo(exame)
        if acao == 'fotos':
            arquivos = request.files.getlist('fotos')
            if not arquivos or len(arquivos) + LaudoFoto.query.filter_by(exame_id=exame.id).count() > MAX_IMAGENS:
                raise ValueError(f'Limite de {MAX_IMAGENS} imagens privadas por exame.')
            novas = [LaudoFoto(exame_id=exame.id, imagem=preparar_imagem(f.read(MAX_BYTES_IMAGEM+1))) for f in arquivos]
            db.session.add_all(novas)
            central.gravar()
            return jsonify(fotos=[dict(ref=f'p{f.id}', legenda='', tamanho=100) for f in novas])
        corpo = request.get_json()
        if not isinstance(corpo, dict):
            raise ValueError('Envio inválido.')
        dados = central.validar(exame, current_user, corpo.get('dados'))
        if acao in ('pdf', 'word'):
            doc, imagens = central.documento(exame, dados, current_user)
            aviso = 'RASCUNHO • Pendente de revisão profissional. Não utilizar como laudo final.'
            word = acao == 'word'
            conteudo = (gerar_docx_laudo_imagem if word else gerar_pdf_laudo_imagem)(doc, imagens, aviso=aviso)
            return _privado(send_file(BytesIO(conteudo), mimetype=MIMETYPE_DOCX if word else 'application/pdf',
                                      as_attachment=word, download_name=nome_arquivo_docx(doc) if word else nome_arquivo(doc)))
        if acao not in ('salvar', 'revisar', 'finalizar'):
            return jsonify(erro='Ação inválida.'), 400
        trabalho = central.editar(exame, corpo.get('revisao'))
        if acao == 'finalizar':
            if corpo.get('conferido') is not True or dados != central.dados_atuais(exame, trabalho):
                raise ValueError('Salve e confira a versão atual antes de finalizar.')
            return _finalizar(exame, trabalho, dados, *central.documento(exame, dados, current_user))
        anteriores = {f['ref'] for f in trabalho.dados.get('fotos', [])}
        removidas = anteriores - {f['ref'] for f in dados['fotos']}
        ids = [int(ref[1:]) for ref in removidas if ref.startswith('p')]
        if ids:
            LaudoFoto.query.filter(LaudoFoto.exame_id == exame.id, LaudoFoto.id.in_(ids)).delete()
        trabalho.dados = dados
        trabalho.etapa = 'Em revisão' if acao == 'revisar' else 'Em elaboração'
        central.gravar()
        return jsonify(revisao=trabalho.revisao, etapa=trabalho.etapa)
    except (central.Conflito, StaleDataError):
        db.session.rollback()
        return jsonify(erro='Alterado em outra sessão. Copie suas alterações e recarregue antes de continuar.'), 409
    except ValueError as exc:
        db.session.rollback()
        return jsonify(erro=str(exc)), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Erro no editor do exame %s', exame_id)
        return jsonify(erro='Não foi possível concluir. Confira as imagens e tente novamente.'), 500


def _parceiros(clinica_id):
    anteriores = db.select(ExameImagem.profissional_id).where(
        ExameImagem.clinica_requisitante_id == clinica_id, ExameImagem.liberado_para_clinica.is_(True))
    return User.query.join(Veterinario, Veterinario.user_id == User.id).filter(
        db.or_(User.id.in_(anteriores), Veterinario.clinica_id == clinica_id)).order_by(User.name)


def _solicitar(clinica_id):
    form = request.form
    animal = Animal.query.filter_by(clinica_id=clinica_id, id=form.get('animal', type=int)).first_or_404()
    vet = _parceiros(clinica_id).filter(User.id == form.get('vet', type=int)).first_or_404()
    tipo = central.texto(form.get('tipo'), 150)
    data = date.fromisoformat(form.get('data', ''))
    prazo = date.fromisoformat(form.get('prazo', ''))
    if not animal.user_id or not tipo or prazo < data or not has_veterinarian_profile(vet) or not vet.veterinario.pode_assinar:
        raise ValueError('Confira paciente, profissional, exame e prazo.')
    exame = ExameImagem(animal_id=animal.id, tutor_id=animal.user_id, profissional_id=vet.id,
                        clinica_requisitante_id=clinica_id, tipo_exame=tipo, titulo=tipo, data_exame=data,
                        profissional_nome=vet.name, profissional_crmv=vet.veterinario.crmv)
    db.session.add(exame)
    db.session.flush()
    db.session.add(LaudoTrabalho(exame_id=exame.id, etapa='Solicitado', prazo=prazo,
                                urgente=bool(form.get('urgente')), solicitante_id=current_user.id))
    _avisar(vet.id, f'Solicitação de exame #{exame.id} na central de laudos. Prazo {prazo:%d/%m/%Y}.')
    central.gravar()


def _agenda(exame):
    form = request.form
    trabalho = central.editar(exame, form.get('revisao', type=int))
    valores = {}
    for chave in ('valor', 'repasse', 'km', 'recebido'):
        valor = Decimal(form.get(chave) or '0')
        if not valor.is_finite() or not 0 <= valor <= 999999:
            raise ValueError('Valor fora dos limites.')
        valores[chave] = str(valor.quantize(Decimal('0.01')))
    if Decimal(valores['recebido']) > Decimal(valores['valor']):
        raise ValueError('Recebido maior que o valor do exame.')
    trabalho.agenda = dict(valores, hora=central.texto(form.get('hora', ''), 5))
    trabalho.prazo = date.fromisoformat(form['prazo']) if form.get('prazo') else None
    trabalho.urgente = bool(form.get('urgente'))
    central.gravar()


def authorize_central():
    clinicas = Clinica.query.filter(Clinica.id.in_(portal.clinicas_solicitantes_do_usuario(current_user))).all()
    profissional = has_veterinarian_profile(current_user)
    equipe = request.args.get('visao') == 'clinica' or not profissional
    cid = request.args.get('clinica', type=int) or (clinicas[0].id if equipe and clinicas else None)
    if equipe and cid not in {c.id for c in clinicas}:
        abort(403)
    return clinicas, profissional, equipe, cid


@bp.route('/resultados/central', methods=['GET', 'POST'])
@login_required
def central_laudos():
    clinicas, profissional, equipe, cid = authorize_central()
    if request.method == 'POST':
        try:
            if equipe and request.form.get('acao') == 'solicitar':
                _solicitar(cid)
            elif equipe:
                exame = ExameImagem.query.filter_by(id=request.form.get('id', type=int),
                    clinica_requisitante_id=cid, liberado_para_clinica=True).first_or_404()
                motivo = central.texto(request.form.get('motivo'), 1500)
                if not motivo:
                    raise ValueError('Descreva o ajuste solicitado.')
                trabalho = central.editar(exame, request.form.get('revisao', type=int))
                trabalho.correcao = motivo
                trabalho.etapa = 'Correção solicitada'
                _avisar(exame.profissional_id, f'Correção solicitada no laudo #{exame.id}. Consulte a central.')
                central.gravar()
            else:
                exame = ExameImagem.query.filter_by(id=request.form.get('id', type=int),
                                                    profissional_id=current_user.id).first_or_404()
                _agenda(exame)
            flash('Alterações salvas.', 'success')
        except (ValueError, InvalidOperation, StaleDataError):
            db.session.rollback()
            flash('Não foi possível salvar. Confira datas e valores e verifique se houve outra edição.', 'warning')
        return redirect(url_for('central_laudos', visao='clinica' if equipe else 'profissional',
                                clinica=cid, mes=request.args.get('mes')))
    hoje = now_in_brazil().date()
    mes = request.args.get('mes', '')
    query = db.session.query(ExameImagem, LaudoTrabalho).outerjoin(LaudoTrabalho)
    if equipe:
        query = query.filter(ExameImagem.clinica_requisitante_id == cid, db.or_(
            ExameImagem.liberado_para_clinica.is_(True), LaudoTrabalho.solicitante_id.isnot(None)))
    else:
        query = query.filter(ExameImagem.profissional_id == current_user.id)
    if mes:
        try:
            inicio = date.fromisoformat(mes+'-01')
        except ValueError:
            abort(400)
        from calendar import monthrange
        query = query.filter(ExameImagem.data_exame.between(inicio, inicio.replace(day=monthrange(inicio.year, inicio.month)[1])))
    linhas, totais = [], {}
    for exame, trabalho in query.order_by(LaudoTrabalho.urgente.desc().nullslast(),
        LaudoTrabalho.prazo.asc().nullslast(), ExameImagem.data_exame.desc()).all():
        etapa = trabalho.etapa if trabalho else ('Finalizado' if exame.arquivo_pdf_url else 'Em elaboração')
        if etapa == 'Finalizado' and (exame.liberado_para_clinica or exame.liberado_para_tutor):
            etapa = 'Entregue'
        linhas.append((exame, trabalho, etapa))
        if not equipe:
            chave = exame.clinica_requisitante_id
            total = totais.setdefault(chave, dict(nome=getattr(exame.clinica_requisitante, 'nome', 'Direto'),
                exames=0, finalizados=0, valor=0, repasse=0, km=0, recebido=0))
            total['exames'] += 1
            total['finalizados'] += int(etapa in ('Entregue', 'Finalizado'))
            for campo in ('valor', 'repasse', 'km', 'recebido'):
                total[campo] += Decimal((trabalho.agenda if trabalho else {}).get(campo, '0'))
    return _privado(render_template('resultados/central.html', equipe=equipe, profissional=profissional,
        clinicas=clinicas, cid=cid, linhas=linhas, totais=totais, hoje=hoje, mes=mes,
        parceiros=_parceiros(cid).all() if equipe else [],
        animais=Animal.query.filter_by(clinica_id=cid).order_by(Animal.name).all() if equipe else []))

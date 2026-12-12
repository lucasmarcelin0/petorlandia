"""Central de laudos de imagem, registrada no domínio de pacientes."""
import csv
import secrets
from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO, StringIO

from flask import abort, current_app, flash, jsonify, make_response, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.exc import StaleDataError
from werkzeug.datastructures import FileStorage

from blueprints.pacientes import bp, _portal_registrar_acesso
from extensions import db
from helpers import has_veterinarian_profile
from models import Animal, Clinica, ExameImagem, ExameImagemArquivo, Notification, User, Veterinario
from models.consulta import EntregaLaudo, LaudoFoto, LaudoModelo, LaudoTrabalho, LaudoVersao, ParceriaLaudo
from services import fluxo_laudos as fluxo
from services import central_laudos as central, exame_imagem_galeria as galeria, portal_resultados as portal
from services.laudo_imagem_docx import gerar_docx_laudo_imagem, MIMETYPE_DOCX, nome_arquivo_docx
from services.laudo_imagem_pdf import gerar_pdf_laudo_imagem, nome_arquivo, preparar_imagem, MAX_IMAGENS, MAX_BYTES_IMAGEM
from time_utils import now_in_brazil


@bp.app_template_global()
def pode_pedir_laudo(cid):
    return cid in portal.clinicas_solicitantes_do_usuario(current_user)


def _privado(response):
    resposta = make_response(response)
    resposta.headers['Cache-Control'] = 'private, no-store'
    return resposta


def authorize_exame(exame_id):
    exame = db.get_or_404(ExameImagem, exame_id)
    if not central.autorizado(current_user, exame):
        abort(403)
    return exame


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


def _finalizar(exame, trabalho, dados, doc, imagens, destino):
    from app import _integration_store_exame_pdf_upload
    from services import google_drive
    if (current_user.id != exame.profissional_id or not doc.profissional_crmv
            or not current_user.veterinario.pode_assinar):
        raise ValueError('O responsável deve entrar com seu perfil e informar o CRMV.')
    if dados['marca'] == 'Personalizada' and not getattr(doc, 'logo_personalizado', None):
        raise ValueError('Selecione um modelo com logotipo personalizado.')
    if not dados['descricao'] or not dados['impressao_diagnostica']:
        raise ValueError('Confira os achados e a impressão diagnóstica antes de finalizar.')
    if destino is not None:
        if not exame.clinica_requisitante or destino != exame.clinica_requisitante_id:
            raise ValueError('Confira a clínica de destino e recarregue o editor.')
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
    if trabalho.pedido:
        trabalho.pedido = dict(trabalho.pedido, pendencias=[])
    fluxo.lancar(exame, trabalho)
    if destino is not None and not exame.liberado_para_clinica:
        exame.liberado_para_clinica = True
        exame.data_liberacao_clinica = now_in_brazil()
        exame.usuario_que_liberou_id = current_user.id
        exame.status = 'liberado_para_clinica'
    fluxo.recibo(exame, trabalho)
    central.gravar()
    try:
        google_drive.agendar_envio(current_user, exame, pdf, nome)
        if exame.liberado_para_clinica:
            google_drive.agendar_clinica(exame.clinica_requisitante_id)
    except Exception:
        current_app.logger.exception('Falha de sincronização do exame %s', exame.id)
        flash('Laudo salvo. Verifique a sincronização com o Drive.', 'warning')
    if destino is not None:
        seguinte = fluxo.proximo(current_user.id, exame.id)
        flash(f'Laudo #{exame.id} disponível para {exame.clinica_requisitante.nome}.', 'success')
        return jsonify(url=url_for('editor_laudo', exame_id=seguinte) if seguinte else url_for('central_laudos'))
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
            return _finalizar(exame, trabalho, dados, *central.documento(exame, dados, current_user),
                              destino=corpo.get('entregar_clinica_id'))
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


def _solicitar(clinica_id):
    form = request.form
    animal = Animal.query.filter_by(clinica_id=clinica_id, id=form.get('animal', type=int)).with_for_update().first_or_404()
    vet = fluxo.parceiros(clinica_id).filter(User.id == form.get('vet', type=int)).first_or_404()
    tipo = central.texto(form.get('tipo'), 150)
    data = date.fromisoformat(form.get('data', ''))
    if not animal.user_id or not tipo or not has_veterinarian_profile(vet) or not vet.veterinario.pode_assinar:
        raise ValueError('Confira paciente, profissional e exame.')
    token = form.get('envio')
    chave = sha256(f'{clinica_id}/{current_user.id}/{token}'.encode()).hexdigest() if token else None
    if chave:
        anterior = LaudoTrabalho.query.filter_by(protocolo_envio=chave).first()
        if anterior:
            return f'Solicitação #{anterior.exame_id} já recebida. Nenhum pedido duplicado.'
    similares = ExameImagem.query.filter_by(animal_id=animal.id, clinica_requisitante_id=clinica_id,
                                           profissional_id=vet.id, data_exame=data).all()
    for item in similares:
        if item.tipo_exame.strip().casefold() == tipo.casefold() and not form.get('repetir'):
            return f'Já existe o exame #{item.id} com esses dados. Marque “Segundo exame” para solicitar outro.'
    exame = ExameImagem(animal_id=animal.id, tutor_id=animal.user_id, profissional_id=vet.id,
                        clinica_requisitante_id=clinica_id, tipo_exame=tipo, titulo=tipo, data_exame=data,
                        profissional_nome=vet.name, profissional_crmv=vet.veterinario.crmv)
    trabalho = LaudoTrabalho(etapa='Solicitado', urgente=bool(form.get('urgente')),
        solicitante_id=current_user.id, protocolo_envio=chave, pedido=dict(
            motivo=central.texto(form.get('motivo', ''), 1500),
            suspeita=central.texto(form.get('suspeita', ''), 1500)))
    fluxo.sugerir(exame, trabalho)
    trabalho.prazo = (date.fromisoformat(form['prazo']) if form.get('prazo')
                       else trabalho.prazo or data + timedelta(days=1))
    if trabalho.prazo < data:
        raise ValueError('O prazo precisa ser igual ou posterior à data do exame.')
    db.session.add(exame)
    db.session.flush()
    trabalho.exame_id = exame.id
    db.session.add(trabalho)
    fluxo.avisar(vet.id, f'Solicitação #{exame.id} · Prazo {trabalho.prazo:%d/%m/%Y} · /resultados/central')
    central.gravar()
    return f'Solicitação #{exame.id} enviada a {vet.name}.'


def _valores(form, campos):
    valores = {}
    for chave in campos:
        valor = Decimal((form.get(chave) or '0').replace(',', '.'))
        if not valor.is_finite() or not 0 <= valor <= 999999:
            raise ValueError('Valor fora dos limites.')
        valores[chave] = str(valor.quantize(Decimal('0.01')))
    if Decimal(valores.get('recebido', 0)) > Decimal(valores['valor']):
        raise ValueError('Recebido maior que o valor do exame.')
    if Decimal(valores['repasse']) > Decimal(valores['valor']):
        raise ValueError('O repasse não pode superar o valor do exame.')
    return valores


def _agenda(exame, trabalho):
    form = request.form
    valores = _valores(form, ('valor', 'repasse', 'km', 'recebido'))
    agenda = dict(trabalho.agenda or {})
    if form.get('hora'):
        time.fromisoformat(form['hora'])
    if not form.get('valor') and 'valor' not in agenda:
        valores.pop('valor')
    if form.get('vencimento'):
        agenda['vencimento'] = date.fromisoformat(form['vencimento']).isoformat()
    if valores['recebido'] != agenda.get('recebido') and Decimal(valores['recebido']):
        agenda['pagamento'] = now_in_brazil().date().isoformat()
    visita = central.texto(form.get('visita', ''), 40) or '1'
    if Decimal(valores['km']):
        outras = LaudoTrabalho.query.join(ExameImagem).filter(
            ExameImagem.profissional_id == current_user.id,
            ExameImagem.clinica_requisitante_id == exame.clinica_requisitante_id,
            ExameImagem.data_exame == exame.data_exame, ExameImagem.id != exame.id).all()
        for outra in outras:
            if outra.agenda.get('visita', '1') == visita and Decimal(outra.agenda.get('km', 0)):
                raise ValueError(f'Quilometragem já registrada no exame #{outra.exame_id}. Para outra visita, altere o número.')
    trabalho.agenda = dict(agenda, **valores, visita=visita, hora=central.texto(form.get('hora', ''), 5))
    trabalho.prazo = date.fromisoformat(form['prazo']) if form.get('prazo') else trabalho.prazo
    trabalho.urgente = bool(form.get('urgente'))


def authorize_central():
    clinicas = Clinica.query.filter(Clinica.id.in_(portal.clinicas_solicitantes_do_usuario(current_user))).all()
    profissional = has_veterinarian_profile(current_user)
    equipe = request.args.get('visao') == 'clinica' or not profissional
    cid = request.args.get('clinica', type=int) or (clinicas[0].id if equipe and clinicas else None)
    if equipe and cid not in {c.id for c in clinicas}:
        abort(403)
    return clinicas, profissional, equipe, cid


def _parceria(acao, equipe, cid):
    form = request.form
    if acao == 'convidar' and equipe:
        email = central.texto(form.get('email'), 254).lower()
        vet = User.query.join(Veterinario, Veterinario.user_id == User.id).filter(
            db.func.lower(User.email) == email).first()
        if not vet or not vet.veterinario.pode_assinar or not has_veterinarian_profile(vet):
            raise ValueError('Confira o e-mail de uma conta veterinária com CRMV ativo.')
        vinculo = ParceriaLaudo.query.filter_by(profissional_id=vet.id, clinica_id=cid).first()
        if vinculo and vinculo.estado != 'encerrada':
            return 'Já existe uma parceria ou convite para esta conta.'
        if not vinculo:
            vinculo = ParceriaLaudo(profissional_id=vet.id, clinica_id=cid)
            db.session.add(vinculo)
        vinculo.estado = 'pendente'
        fluxo.avisar(vet.id, 'Convite de parceria na central de laudos · /resultados/central#parcerias')
        central.gravar()
        return 'Convite disponível no aplicativo. Compartilhe o link se desejar.'
    if acao == 'configurar' and not equipe:
        destino = form.get('destino', type=int)
        if destino not in {c.id for c in fluxo.carteiras(current_user.id)}:
            abort(403)
        vinculo = ParceriaLaudo.query.filter_by(profissional_id=current_user.id, clinica_id=destino).with_for_update().first()
        if not vinculo:
            vinculo = ParceriaLaudo(profissional_id=current_user.id, clinica_id=destino, estado='ativa', regras={})
            db.session.add(vinculo)
        if vinculo.estado != 'ativa':
            raise ValueError('Aceite a parceria antes de configurar.')
        tipo = central.texto(form.get('tipo'), 150)
        marca = form.get('marca')
        modelo_id = form.get('modelo', type=int)
        if modelo_id:
            modelo = LaudoModelo.query.filter_by(autor_id=current_user.id, id=modelo_id).first_or_404()
            if modelo.clinica_id and modelo.clinica_id != destino:
                abort(403)
        if marca == 'Personalizada' and (not modelo_id or not modelo.logo):
            raise ValueError('Selecione um modelo com logotipo.')
        config = _valores(form, ('valor', 'repasse'))
        for campo, limite in [('prazo', 365), ('dias_pagamento', 365), ('horas_leitura', 720)]:
            numero = form.get(campo, type=int)
            if numero is None or not 0 <= numero <= limite:
                raise ValueError('Confira os prazos da parceria.')
            config[campo] = numero
        if not tipo or marca not in central.MARCAS:
            raise ValueError('Preencha tipo e identidade.')
        vinculo.regras = {**vinculo.regras, tipo.casefold(): dict(config, tipo=tipo, marca=marca, modelo=modelo_id)}
        central.gravar()
        return 'Configuração salva para os próximos exames.'
    vinculo = ParceriaLaudo.query.filter_by(id=form.get('parceria', type=int)).with_for_update().first_or_404()
    if (equipe and vinculo.clinica_id != cid) or (not equipe and vinculo.profissional_id != current_user.id):
        abort(403)
    if acao == 'aceitar_parceria' and not equipe and vinculo.estado == 'pendente' and current_user.veterinario.pode_assinar:
        vinculo.estado = 'ativa'
        for membro in portal.membros_da_equipe(vinculo.clinica):
            fluxo.avisar(membro.id, 'Parceria de laudos aceita · /resultados/central?visao=clinica')
    elif acao == 'encerrar':
        vinculo.estado = 'encerrada'
        vinculo.regras = {}
    else:
        abort(403)
    central.gravar()
    return 'Parceria atualizada.'


def _alterar(equipe, cid):
    form = request.form
    acao = form.get('acao')
    if acao in ('convidar', 'aceitar_parceria', 'configurar', 'encerrar'):
        return _parceria(acao, equipe, cid)
    if equipe and acao == 'solicitar':
        return _solicitar(cid)
    query = ExameImagem.query.filter_by(id=form.get('id', type=int))
    if equipe:
        exame = query.filter_by(clinica_requisitante_id=cid, liberado_para_clinica=True).first_or_404()
    else:
        exame = query.filter_by(profissional_id=current_user.id).first_or_404()
    trabalho = central.editar(exame, form.get('revisao', type=int))
    if equipe:
        motivo = central.texto(form.get('motivo'), 1500)
        if not motivo or not exame.profissional_id:
            raise ValueError('A correção exige um motivo e um profissional vinculado.')
        with db.session.no_autoflush:
            versao = LaudoVersao.query.filter_by(exame_id=exame.id, url=exame.arquivo_pdf_url).first()
        pedido = dict(trabalho.pedido or {})
        pedido['correcoes'] = [*pedido.get('correcoes', []), dict(
            motivo=motivo, revisao=trabalho.revisao, versao=versao.id if versao else None,
            solicitante=current_user.id, em=now_in_brazil().isoformat())]
        trabalho.pedido = pedido
        trabalho.correcao = motivo
        trabalho.etapa = 'Correção solicitada'
        fluxo.avisar(exame.profissional_id, f'Correção solicitada no laudo #{exame.id} · /exames-imagem/{exame.id}/editor')
    elif acao == 'aceitar':
        if trabalho.etapa != 'Solicitado':
            raise ValueError('Solicitação já processada.')
        trabalho.etapa = 'Aceito'
        trabalho.pedido = dict(trabalho.pedido or {}, aceito=True)
        fluxo.avisar(trabalho.solicitante_id, f'Exame #{exame.id} aceito · /resultados/central?visao=clinica')
    else:
        with db.session.no_autoflush:
            _agenda(exame, trabalho)
    central.gravar()
    return 'Alterações salvas.'


def _csv(linhas):
    arquivo = StringIO()
    writer = csv.writer(arquivo, delimiter=';')
    writer.writerow(['Clínica', 'Protocolo', 'Data', 'Valor', 'Repasse', 'Km', 'Recebido', 'Saldo', 'Vencimento', 'Situação'])
    for e, t, _ in linhas:
        if not fluxo.faturavel(e, t):
            continue
        nome = getattr(e.clinica_requisitante, 'nome', 'Direto') or ''
        if nome.lstrip().startswith(('=', '+', '-', '@')):
            nome = "'"+nome
        a = t.agenda if t else {}
        saldo = Decimal(a.get('valor', 0))-Decimal(a.get('recebido', 0))
        writer.writerow([nome, e.id, e.data_exame, *[str(a.get(k,'0')).replace('.', ',')
            for k in ('valor','repasse','km','recebido')], str(saldo).replace('.', ','), a.get('vencimento'),
            'A definir' if 'valor' not in a else ('Pago' if not saldo else 'Em aberto')])
    return _privado(send_file(BytesIO(arquivo.getvalue().encode('utf-8-sig')), mimetype='text/csv',
                              as_attachment=True, download_name='fechamento-laudos.csv'))


@bp.route('/resultados/central', methods=['GET', 'POST'])
@login_required
def central_laudos():
    clinicas, profissional, equipe, cid = authorize_central()
    if request.method == 'POST':
        try:
            msg = _alterar(equipe, cid)
            flash(msg, 'warning' if msg.startswith('Já existe') else 'success')
        except (ValueError, InvalidOperation, OverflowError, StaleDataError) as exc:
            db.session.rollback()
            flash(str(exc) if isinstance(exc, ValueError) else 'Confira os valores e atualize a página.', 'warning')
        return redirect(url_for('central_laudos', visao='clinica' if equipe else 'profissional',
                                clinica=cid, mes=request.args.get('mes')))
    hoje = now_in_brazil().date()
    mes = request.args.get('mes', '')
    query = db.session.query(ExameImagem, LaudoTrabalho).outerjoin(LaudoTrabalho).options(
        joinedload(ExameImagem.animal), joinedload(ExameImagem.clinica_requisitante))
    if equipe:
        query = query.filter(ExameImagem.clinica_requisitante_id == cid, db.or_(
            ExameImagem.liberado_para_clinica.is_(True), LaudoTrabalho.solicitante_id.isnot(None)))
        vinculos = ParceriaLaudo.query.filter_by(clinica_id=cid)
    else:
        query = query.filter(ExameImagem.profissional_id == current_user.id)
        if cid:
            query = query.filter(ExameImagem.clinica_requisitante_id == cid)
        vinculos = ParceriaLaudo.query.filter_by(profissional_id=current_user.id)
    if mes:
        try:
            inicio = date.fromisoformat(mes+'-01')
        except ValueError:
            abort(400)
        from calendar import monthrange
        query = query.filter(ExameImagem.data_exame.between(inicio, inicio.replace(day=monthrange(inicio.year, inicio.month)[1])))
    linhas = sorted([(e,t,fluxo.etapa(e,t)) for e,t in query.all()], key=fluxo.ordem)
    if request.args.get('csv') and not equipe:
        return _csv(linhas)
    recibos = {r.exame_id:r for r in EntregaLaudo.query.filter(EntregaLaudo.exame_id.in_([e.id for e,_,_ in linhas]))}
    totais = {}
    if not equipe:
        for exame, trabalho, etapa in linhas:
            chave = exame.clinica_requisitante_id
            total = totais.setdefault(chave, dict(nome=getattr(exame.clinica_requisitante, 'nome', 'Direto'),
                exames=0, finalizados=0, valor=0, repasse=0, km=0, recebido=0, saldo=0, faltam=0))
            total['exames'] += 1
            agenda = trabalho.agenda if trabalho else {}
            if fluxo.faturavel(exame, trabalho):
                total['finalizados'] += 1
                total['faltam'] += int('valor' not in agenda)
                total['saldo'] += Decimal(agenda.get('valor',0))-Decimal(agenda.get('recebido',0))
                for campo in ('valor', 'repasse', 'km', 'recebido'):
                    total[campo] += Decimal(agenda.get(campo, '0'))
            if chave and total['saldo'] > 0:
                total['cobrar'] = portal.whatsapp_url(getattr(exame.clinica_requisitante, 'telefone', None),
                    f"Olá! Segue o saldo de exames de {mes or 'todo o período'} para {total['nome']}: R$ {total['saldo']:.2f}. Podemos conferir o fechamento?")
    vinculos = vinculos.filter(ParceriaLaudo.estado != 'encerrada').all()
    regras = {p.profissional_id:[dict(tipo=r['tipo'],prazo=r['prazo']) for r in p.regras.values()]
              for p in vinculos if p.estado == 'ativa'} if equipe else {}
    return _privado(render_template('resultados/central.html', equipe=equipe, profissional=profissional,
        clinicas=clinicas, cid=cid, linhas=linhas, totais=totais, hoje=hoje, mes=mes, regras=regras,
        recibos=recibos, resumo=fluxo.indicadores(linhas, hoje), envio=secrets.token_hex(16),
        avisos=Notification.query.filter_by(user_id=current_user.id, kind='laudo').order_by(Notification.id.desc()).limit(6).all(),
        vinculos=vinculos, carteiras=fluxo.carteiras(current_user.id) if not equipe else [],
        modelos=LaudoModelo.query.filter_by(autor_id=current_user.id).all() if not equipe else [],
        marcas=central.MARCAS, parceiros=[v for v in fluxo.parceiros(cid) if v.veterinario.pode_assinar] if equipe else [],
        animais=Animal.query.filter_by(clinica_id=cid).order_by(Animal.name).all() if equipe else []))

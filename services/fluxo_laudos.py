"""Parcerias, produção e entrega. Operações participam da transação do chamador."""
from datetime import timedelta
from decimal import Decimal
from sqlalchemy import or_
from extensions import db
from models import Clinica, ExameImagem, Notification, User, Veterinario
from models.consulta import EntregaLaudo, LaudoTrabalho, ParceriaLaudo
from services import portal_resultados as portal
from time_utils import now_in_brazil, utcnow


def avisar(uid, mensagem):
    if uid:
        db.session.add(Notification(user_id=uid, message=mensagem, channel='app', kind='laudo'))


def parceiros(cid):
    anteriores = db.select(ExameImagem.profissional_id).where(
        ExameImagem.clinica_requisitante_id == cid, ExameImagem.liberado_para_clinica.is_(True))
    ativos = db.select(ParceriaLaudo.profissional_id).where(
        ParceriaLaudo.clinica_id == cid, ParceriaLaudo.estado == 'ativa')
    inativos = db.select(ParceriaLaudo.profissional_id).where(
        ParceriaLaudo.clinica_id == cid, ParceriaLaudo.estado == 'encerrada')
    return User.query.join(Veterinario, Veterinario.user_id == User.id).filter(
        or_(User.id.in_(anteriores), Veterinario.clinica_id == cid, User.id.in_(ativos)),
        ~User.id.in_(inativos)).order_by(User.name)


def carteiras(uid):
    anteriores = db.select(ExameImagem.clinica_requisitante_id).where(ExameImagem.profissional_id == uid)
    aceitas = db.select(ParceriaLaudo.clinica_id).where(
        ParceriaLaudo.profissional_id == uid, ParceriaLaudo.estado == 'ativa')
    return Clinica.query.filter(or_(Clinica.id.in_(anteriores), Clinica.id.in_(aceitas))).order_by(Clinica.nome).all()


def regra(exame):
    parceria = ParceriaLaudo.query.filter_by(clinica_id=exame.clinica_requisitante_id,
        profissional_id=exame.profissional_id, estado='ativa').first()
    return parceria.regras.get(exame.tipo_exame.strip().casefold(), {}) if parceria else {}


def sugerir(exame, trabalho):
    config = regra(exame)
    if config:
        if exame.data_exame:
            trabalho.prazo = exame.data_exame + timedelta(days=config['prazo'])
        trabalho.dados = dict(trabalho.dados or {}, marca=config['marca'], modelo=config.get('modelo'))
        trabalho.agenda = {k: config[k] for k in ('valor', 'repasse', 'dias_pagamento', 'horas_leitura')}
    return config


def lancar(exame, trabalho):
    """Um lançamento por exame. Uma correção não modifica acordos ou quitações."""
    agenda = dict(trabalho.agenda or {})
    if agenda.get('emitido'):
        return
    config = regra(exame)
    hoje = now_in_brazil().date()
    for campo in ('valor', 'repasse', 'dias_pagamento', 'horas_leitura'):
        if campo in config:
            agenda.setdefault(campo, config[campo])
    agenda.setdefault('recebido', '0.00')
    agenda['emitido'] = hoje.isoformat()
    agenda.setdefault('vencimento', (hoje + timedelta(days=agenda.get('dias_pagamento', 0))).isoformat())
    trabalho.agenda = agenda


def notificar_equipe(exame, texto):
    if not exame.clinica_requisitante:
        return
    for membro in portal.membros_da_equipe(exame.clinica_requisitante):
        if membro.id != exame.profissional_id:
            avisar(membro.id, f'{texto} #{exame.id} · /resultados/laudo/{exame.id}')


def recibo(exame, trabalho):
    if not exame.liberado_para_clinica or not exame.clinica_requisitante_id:
        return
    atual = db.session.get(EntregaLaudo, exame.id)
    if not atual:
        atual = EntregaLaudo(exame_id=exame.id)
        db.session.add(atual)
    agora = utcnow()
    atual.entregue = agora
    atual.lido = None
    horas = (trabalho.agenda or {}).get('horas_leitura', 24) if trabalho else 24
    atual.lembrar_em = agora + timedelta(hours=horas) if horas else None
    notificar_equipe(exame, 'Laudo disponível')


def registrar_leitura(exame, user):
    if not exame.liberado_para_clinica or user.id == exame.profissional_id:
        return
    if exame.clinica_requisitante_id not in portal.clinicas_solicitantes_do_usuario(user):
        return
    EntregaLaudo.query.filter_by(exame_id=exame.id, lido=None).update(
        {'lido': utcnow(), 'lembrar_em': None}, synchronize_session=False)


def lembrar_nao_lidos():
    agora = utcnow()
    pendentes = EntregaLaudo.query.filter(EntregaLaudo.lembrar_em <= agora,
        EntregaLaudo.lido.is_(None)).with_for_update(skip_locked=True).limit(100).all()
    for item in pendentes:
        if item.exame.liberado_para_clinica:
            notificar_equipe(item.exame, 'Lembrete de laudo ainda não aberto')
        item.lembrar_em = None
    db.session.commit()
    return len(pendentes)


def etapa(exame, trabalho):
    if trabalho and trabalho.correcao:
        return 'Correção solicitada'
    if trabalho and trabalho.etapa != 'Finalizado':
        return trabalho.etapa
    if exame.liberado_para_clinica and portal.tem_conteudo(exame):
        return 'Entregue'
    if exame.arquivo_pdf_url or exame.status == 'finalizado':
        return 'Finalizado'
    return 'Em elaboração'


def faturavel(exame, trabalho):
    # Mantém laudos antigos e entregas em correção no mesmo fechamento do CSV.
    return bool(exame.arquivo_pdf_url or exame.status == 'finalizado'
                or (exame.liberado_para_clinica and portal.tem_conteudo(exame))
                or (trabalho and trabalho.agenda.get('emitido')))


def ordem(linha):
    e, t, status = linha
    return (status == 'Entregue', not (t and t.urgente),
            status != 'Correção solicitada', str(t.prazo if t and t.prazo else '9999-12-31'),
            str(e.data_exame or ''), (t.agenda.get('hora') or '24:00') if t else '24:00', -e.id)


def proximo(uid, atual):
    fila = db.session.query(ExameImagem, LaudoTrabalho).outerjoin(LaudoTrabalho).filter(
        ExameImagem.profissional_id == uid, ExameImagem.id != atual,
        or_(LaudoTrabalho.etapa != 'Finalizado', ExameImagem.status == 'rascunho')).all()
    itens = [(e, t, etapa(e, t)) for e, t in fila]
    pendentes = [linha for linha in itens if linha[2] not in ('Finalizado', 'Entregue')]
    return min(pendentes, key=ordem)[0].id if pendentes else None


def indicadores(linhas, hoje):
    resumo = dict(hoje=0, pendentes=0, revisao=0, entregues=0, previsto=Decimal(0))
    for e, t, status in linhas:
        if e.data_exame == hoje:
            resumo['hoje'] += 1
            resumo['previsto'] += Decimal(t.agenda.get('valor', '0')) if t else 0
            resumo['entregues'] += status == 'Entregue'
        if status == 'Em revisão':
            resumo['revisao'] += 1
        elif status not in ('Entregue', 'Finalizado'):
            resumo['pendentes'] += 1
    return resumo


def registrar_pdf_externo(exame):
    trabalho = db.session.get(LaudoTrabalho, exame.id)
    if not trabalho:
        trabalho = LaudoTrabalho(exame_id=exame.id, etapa='Finalizado', agenda={})
        db.session.add(trabalho)
    elif not trabalho.dados.get('descricao') and not trabalho.dados.get('impressao_diagnostica'):
        trabalho.etapa = 'Finalizado'
        trabalho.correcao = None
    lancar(exame, trabalho)
    recibo(exame, trabalho)

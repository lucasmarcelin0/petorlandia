from datetime import date, timedelta

from extensions import db
from models import Animal, ExameImagem, Notification, User
from models.consulta import EntregaLaudo, LaudoModelo, LaudoTrabalho, ParceriaLaudo
from services.fluxo_laudos import lembrar_nao_lidos
from tests.test_portal_resultados import _as, _fake_upload, _mcp_call, _mcp_token, _seed
from time_utils import utcnow

URL = '/resultados/central'


def preparar(app):
    ids = _seed(app)
    with app.app_context():
        e = db.session.get(ExameImagem, ids['exame_id'])
        ids.update(cid=e.clinica_requisitante_id, animal=e.animal_id)
    return ids


def solicitar(app, ids, **args):
    clinica = _as(app, ids['membro_id'])
    dados = dict(acao='solicitar', animal=ids['animal'], vet=ids['laudante_id'], tipo='Ultrassom',
                 data='2026-12-12', motivo='Reavaliação', suspeita='Hipótese clínica', urgente='1')
    assert clinica.post(URL, data={**dados, **args}).status_code == 302
    with app.app_context():
        return ExameImagem.query.order_by(ExameImagem.id.desc()).first().id


def test_convite_pedido_prazo_modelo_mcp_e_privacidade(app):
    ids = preparar(app)
    membro = _as(app, ids['membro_outra_id'])
    assert b'Robson Laudante' not in membro.get(URL).data
    assert membro.post(URL, data=dict(acao='convidar', email='robson-portal@example.com')).status_code == 302
    with app.app_context():
        p = ParceriaLaudo.query.one()
        cid, pid = p.clinica_id, p.id
        paciente = Animal(name='Luna', user_id=ids['tutor_id'], clinica_id=cid)
        modelo = LaudoModelo(autor_id=ids['laudante_id'], clinica_id=cid, nome='Estrutura',
                             dados={'estrutura':'Órgãos', 'frases':''})
        db.session.add_all([paciente, modelo])
        db.session.commit()
        mid, aid = modelo.id, paciente.id
    aceite = dict(acao='aceitar_parceria', parceria=pid)
    assert membro.post(URL, data=aceite).status_code in (403,404)
    assert membro.post(URL, data=dict(acao='solicitar', animal=aid, vet=ids['laudante_id'])).status_code == 404
    vet = _as(app, ids['laudante_id'])
    assert vet.post(URL, data=aceite).status_code == 302
    regra = dict(acao='configurar', destino=cid, modelo=mid, tipo='Ultrassom', marca='Clínica',
                 prazo=2, valor='238.50', repasse='28', dias_pagamento=7, horas_leitura=2)
    assert vet.post(URL, data=regra).status_code == 302
    ids.update(membro_id=ids['membro_outra_id'],animal=aid)
    eid = solicitar(app,ids)
    with app.app_context():
        t = db.session.get(LaudoTrabalho,eid)
        assert t.prazo == date(2026,12,14)
        assert t.dados == dict(marca='Clínica', modelo=mid)
        assert t.agenda['valor'] == '238.50'
        token = _mcp_token(ids['laudante_id'],'exams:read exams:write')
    vet = _as(app,ids['laudante_id'])
    assert b'Luna' in vet.get(URL+f'?clinica={cid}').data
    assert b'Luna' not in vet.get(URL+f'?clinica={ids["cid"]}').data
    r = _mcp_call(vet,token,'consultar_rascunho_laudo',dict(exame_id=eid)).json['result']['structuredContent']
    assert r['modelo_sugerido']['estrutura'] == 'Órgãos'
    assert r['suspeita_clinica'] == 'Hipótese clínica'
    assert '238.50' not in str(r)
    resposta = _mcp_call(vet,token,'salvar_rascunho_laudo',dict(exame_id=eid, revisao=r['revisao'],
        descricao='Texto privado', pendencias=['Conferir medida'], confirmar_gravacao=True))
    assert resposta.json['result']['structuredContent']['etapa'] == 'Em revisão'
    assert b'Conferir medida' in vet.get(f'/exames-imagem/{eid}/editor').data
    tela = _as(app,ids['membro_id']).get(URL).data
    assert b'238.50' not in tela and b'Texto privado' not in tela and b'Conferir medida' not in tela


def test_reenvio_e_segundo_exame_intencional(app):
    ids = preparar(app)
    eid = solicitar(app, ids, envio='primeiro')
    assert solicitar(app, ids, envio='primeiro', repetir='1') == eid
    assert solicitar(app, ids, envio='outro') == eid
    with app.app_context():
        assert Notification.query.filter_by(kind='laudo').count() == 1
    assert solicitar(app, ids, envio='novo', repetir='1') != eid


def test_entrega_financeiro_leitura_e_reenvio(app, monkeypatch):
    ids = preparar(app)
    _fake_upload(app,monkeypatch)
    eid = solicitar(app,ids)
    outro = solicitar(app,ids,tipo='Raio X',urgente='')
    vet = _as(app,ids['laudante_id'])
    assert vet.post(URL,data=dict(acao='aceitar',id=eid,revisao=1)).status_code == 302
    assert vet.post(URL,data=dict(id=eid,revisao=2,valor='230',repasse='30',km=19,recebido=125)).status_code == 302
    url = f'/exames-imagem/{eid}/editor?acao='
    dados = dict(titulo='Ultrassom',descricao='Observação',impressao_diagnostica='Conclusão')
    resposta = vet.post(url+'salvar',json=dict(revisao=3,dados=dados))
    body = dict(revisao=resposta.json['revisao'], dados=dados, conferido=True)
    assert vet.post(url+'finalizar',json=dict(body,entregar_clinica_id=9999)).status_code == 400
    resultado = vet.post(url+'finalizar',json=dict(body,entregar_clinica_id=ids['cid']))
    assert resultado.json['url'].endswith(f'/{outro}/editor')
    assert vet.post(url+'finalizar',json=body).status_code == 409
    exportado = vet.get(URL+'?csv=1&mes=2026-12').data
    assert b'105,00' in exportado and b'230,00' in exportado
    with app.app_context():
        e = db.session.get(ExameImagem,eid)
        assert e.liberado_para_clinica and not e.liberado_para_tutor
        t = db.session.get(LaudoTrabalho,eid)
        assert t.etapa == 'Finalizado' and t.agenda['emitido']
        revisao = t.revisao
        recibo = db.session.get(EntregaLaudo,eid)
        recibo.lembrar_em = utcnow()-timedelta(minutes=1)
        db.session.commit()
        assert lembrar_nao_lidos() == 1
        assert lembrar_nao_lidos() == 0
    assert vet.get(f'/resultados/laudo/{eid}').status_code == 200
    with app.app_context():
        assert db.session.get(EntregaLaudo,eid).lido is None
    clinica = _as(app,ids['membro_id'])
    assert b'Novo' in clinica.get(URL).data
    assert b'105,00' not in clinica.get(URL+'?csv=1').data
    assert 'Solicitar correção' in clinica.get(f'/resultados/laudo/{eid}').get_data(as_text=True)
    with app.app_context():
        assert db.session.get(EntregaLaudo,eid).lido
        assert db.session.get(LaudoTrabalho,eid).revisao == revisao
    clinica.post(URL,data=dict(id=eid,revisao=revisao,motivo='Ajustar'))
    vet = _as(app,ids['laudante_id'])
    dados['descricao']='Texto ajustado'
    r=vet.post(url+'salvar',json=dict(revisao=revisao+1,dados=dados))
    assert vet.post(url+'finalizar',json=dict(body,revisao=r.json['revisao'])).status_code == 200
    with app.app_context():
        assert db.session.get(EntregaLaudo,eid).lido is None
        t = db.session.get(LaudoTrabalho,eid)
        assert t.agenda['recebido']=='125.00'
        assert t.pedido['correcoes'][0]['versao']
        assert t.pedido['correcoes'][0]['motivo'] == 'Ajustar'
    assert vet.get(URL+'?csv=1').data.count(b'230,00')==1

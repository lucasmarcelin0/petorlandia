"""Casa a casa: app de campo, plano dos quarteirões e visitas imóvel a imóvel.

Registradas no blueprint do SFA com o acesso da área de território. Ler o mapa
vale também para o token interno; planejar e registrar visita exigem conta
(administrador ou equipe "Combate à dengue"), para cada marcação ter autor.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from flask import abort, current_app, jsonify, make_response, render_template, request, url_for
from flask_login import current_user, login_required


def _sem_cache(response):
    response = current_app.make_response(response)
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return response


def _token():
    return request.args.get('token') or None


def _enviar_foto(*args, **kwargs):
    # Resolve app.upload_to_s3 na hora: é o que os testes trocam (sem falar com a AWS).
    import app as app_module
    return app_module.upload_to_s3(*args, **kwargs)


def _erro(mensagem, codigo=400):
    return _sem_cache(jsonify({'ok': False, 'erro': mensagem})), codigo


def register(bp, require_access):
    """Registra as rotas de campo no blueprint do SFA."""
    from blueprints.entomologia_routes import ensure_entomologia_admin, ensure_entomologia_editor, usuario_pode_alterar
    from services.entomologia_acesso import eh_admin

    def _auditar(funcao, mensagem, detalhes):
        from extensions import db
        from models.sfa import SfaAuditoria
        db.session.add(SfaAuditoria(nivel='INFO', categoria='ENTOMOLOGIA', funcao=funcao, mensagem=mensagem,
                                    detalhes_json=json.dumps({'ator_autenticado': str(current_user.get_id()),
                                                              **detalhes}, ensure_ascii=False, default=str)))

    def _periodo():
        from services.entomologia_casa_a_casa import _data
        from services.sfa_workflow import hoje_local
        hoje = hoje_local()
        try:
            fim = _data(request.args.get('fim'), hoje)
            inicio = _data(request.args.get('inicio'), fim)
        except ValueError:
            abort(400)
        if inicio > fim or (fim - inicio).days > 370:
            abort(400)
        return inicio, fim

    def _planilha(texto, nome):
        response = make_response('﻿' + texto)
        response.headers['Content-Type'] = 'text/csv; charset=utf-8'
        response.headers['Content-Disposition'] = f'attachment; filename={nome}'
        return _sem_cache(response)

    def _urls_prefeitura():
        """Atalhos da Prefeitura integrada no mapa; vazios para quem não pode (o botão e a camada nem aparecem)."""
        vazio = {'prefeitura': '', 'prefeitura_mapa': '', 'prefeitura_item': ''}
        if 'limpeza_urbana.comunicar' not in current_app.view_functions:
            return vazio
        try:
            from services.limpeza_urbana import pode_comunicar, pode_ver_mapa
            ve_mapa = pode_ver_mapa(current_user)
            return {
                'prefeitura': url_for('limpeza_urbana.comunicar') if pode_comunicar(current_user) else '',
                'prefeitura_mapa': url_for('limpeza_urbana.mapa_dados') if ve_mapa else '',
                # O número da comunicação entra no lugar do zero.
                'prefeitura_item': url_for('limpeza_urbana.solicitacao', solicitacao_id=0) if ve_mapa else '',
            }
        except Exception:  # os atalhos nunca podem impedir o Casa a Casa de abrir
            current_app.logger.exception('Casa a Casa: atalhos da Prefeitura integrada indisponíveis')
            return vazio

    @bp.route('/entomologia/casa-a-casa')
    @require_access
    def casa_a_casa():
        from flask_wtf.csrf import generate_csrf
        from services import entomologia_casa_a_casa as servico

        registra = usuario_pode_alterar()
        config = {
            'urls': {
                'base': url_for('sfa_routes.casa_a_casa_base', token=_token()),
                'estado': url_for('sfa_routes.casa_a_casa_estado', token=_token()),
                'plano': url_for('sfa_routes.casa_a_casa_plano'),
                'visitas': url_for('sfa_routes.casa_a_casa_visitas'),
                'historico': url_for('sfa_routes.casa_a_casa_historico', token=_token()),
                'moradores': url_for('sfa_routes.casa_a_casa_moradores') if registra else '',
                'moradores_nomes': url_for('sfa_routes.casa_a_casa_moradores_nomes') if registra else '',
                'solicitacao': url_for('sfa_routes.casa_a_casa_solicitacao_nova') if registra else '',
                'solicitacoes': url_for('sfa_routes.casa_a_casa_solicitacoes', token=_token()),
                'categorias': url_for('sfa_routes.casa_a_casa_categoria_nova') if registra else '',
                'solicitacoes_do_imovel': url_for('sfa_routes.casa_a_casa_solicitacoes_do_imovel') if registra else '',
                'mover_imovel': url_for('sfa_routes.casa_a_casa_imovel_mover') if registra else '',
                'excluir_imovel': url_for('sfa_routes.casa_a_casa_imovel_excluir') if registra else '',
                'historico_imoveis': url_for('sfa_routes.casa_a_casa_imoveis_historico')
                if registra and eh_admin(current_user) else '',
                'excluir_testes': url_for('sfa_routes.casa_a_casa_excluir_testes') if eh_admin(current_user) else '',
                'categoria_editar': url_for('sfa_routes.casa_a_casa_categoria_editar') if registra else '',
                'visitas_csv': url_for('sfa_routes.casa_a_casa_visitas_csv', token=_token()),
                'boletim_csv': url_for('sfa_routes.casa_a_casa_boletim_csv', token=_token()),
                'brasao_boletim': url_for('static', filename='img/brasao_sp_boletim.png'),
                'brasao_orlandia': url_for('static', filename='img/brasao_orlandia@2x.png'),
                'recipientes_csv': url_for('sfa_routes.casa_a_casa_recipientes_csv', token=_token()),
                'relatorio': url_for('sfa_routes.casa_a_casa_relatorio', token=_token()),
                'relatorio_dias': url_for('sfa_routes.casa_a_casa_relatorio_dias', token=_token()),
                'relatorio_csv': url_for('sfa_routes.casa_a_casa_relatorio_csv', token=_token()),
                'relatorio_casas_csv': url_for('sfa_routes.casa_a_casa_relatorio_casas_csv', token=_token()),
                'equipe': url_for('sfa_routes.casa_a_casa_equipe'),
                'painel': url_for('sfa_routes.entomologia', token=_token()),
                **_urls_prefeitura(),
                'entrar': url_for('login_view', next=url_for('sfa_routes.casa_a_casa'))
                if 'login_view' in current_app.view_functions else '',
                # Mesmo endereço que templates/layout.html registra: outro endereço reinstalaria o worker.
                'sw': url_for('service_worker', v='20260812-pmo-video')
                if 'service_worker' in current_app.view_functions else '',
            },
            'usuario': ({'id': current_user.id, 'nome': servico.nome_da_conta(current_user)}
                        if registra else None),
            'registra': registra,
            'situacoes': servico.SITUACOES,
            'recipientes': servico.grupos_recipiente(),
            'atividades': servico.ATIVIDADES,
            'partes': servico.NOME_PARTE,
            'produtos_focal': servico.PRODUTOS_FOCAL,
            'categorias_solicitacao': servico.categorias_para_escolher(current_user if registra else None,
                                                                      registra and eh_admin(current_user)),
            'destinos_solicitacao': list(servico.DESTINOS_SOLICITACAO),
            'equipe': servico.equipe(current_user if registra else None),
            'admin': eh_admin(current_user),
            'csrf': generate_csrf(),
        }
        return _sem_cache(render_template('sfa/casa_a_casa.html', config=config))

    @bp.route('/entomologia/casa-a-casa/base.json')
    @require_access
    def casa_a_casa_base():
        from services.entomologia_casa_a_casa import base
        dados = base()
        etag = '"cac-' + dados['versao'] + '"'
        if request.headers.get('If-None-Match') == etag:
            response = make_response('', 304)
        else:
            response = jsonify(dados)
        response.headers['ETag'] = etag
        # Revalida a cada pedido: só baixa de novo quando a malha ou os endereços mudam.
        response.headers['Cache-Control'] = 'private, no-cache'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    @bp.route('/entomologia/casa-a-casa/estado')
    @require_access
    def casa_a_casa_estado():
        from flask_wtf.csrf import generate_csrf
        from services import entomologia_casa_a_casa as servico
        from services.sfa_workflow import hoje_local

        dados = servico.estado(hoje_local(), max(0, request.args.get('desde', 0, type=int) or 0),
                               request.args.get('revisao', type=int))
        dados.update(versao_base=servico.base()['versao'], registra=usuario_pode_alterar(), csrf=generate_csrf())
        return _sem_cache(jsonify(dados))

    @bp.route('/entomologia/casa-a-casa/excluir-testes', methods=['GET', 'POST'])
    @require_access
    @login_required
    def casa_a_casa_excluir_testes():
        ensure_entomologia_admin()
        from extensions import db
        from services import entomologia_casa_a_casa as servico
        from services.sfa_workflow import hoje_local

        try:
            if request.method == 'GET':
                registros = servico.registros_para_exclusao(request.args.get('bloco', ''))
                dias = [servico.resumo_para_exclusao(dia, *registros[dia]) for dia in sorted(registros, reverse=True)]
                return _sem_cache(jsonify({'dias': dias}))

            pedido = request.get_json(silent=True)
            if not isinstance(pedido, dict) or not all(
                isinstance(pedido.get(campo), str) for campo in ('bloco', 'data', 'conferencia')
            ):
                raise ValueError('Informe o quarteirão e confirme os registros da data.')
            try:
                dia = date.fromisoformat(pedido['data'])
            except ValueError:
                raise ValueError('Data inválida.') from None
            resumo = servico.excluir_registros_de_teste(pedido['bloco'], dia, pedido['conferencia'])
        except servico.ConflitoPlano as exc:
            db.session.rollback()
            return _erro(str(exc), 409)
        except ValueError as exc:
            db.session.rollback()
            return _erro(str(exc))

        _auditar('casa_a_casa_excluir_testes', 'Casa a Casa: registros de teste excluídos',
                 {'bloco': pedido['bloco'], 'data': dia, 'planos': resumo['planos'], 'visitas': resumo['visitas']})
        db.session.commit()
        return _sem_cache(jsonify({'ok': True, 'excluidos': resumo, **servico.estado(hoje_local())}))

    @bp.route('/entomologia/casa-a-casa/plano', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_plano():
        """Agenda: criar, mudar, dividir em L, retirar, concluir ou reabrir quarteirões."""
        ensure_entomologia_editor()
        from extensions import db
        from models import User
        from services import entomologia_casa_a_casa as servico
        from services.sfa_workflow import hoje_local

        pedido = request.get_json(silent=True) or {}
        acao, blocos, hoje = str(pedido.get('acao') or ''), pedido.get('blocos'), hoje_local()
        try:
            dia = servico._data(pedido.get('data'), hoje)
            origem = servico._data(pedido.get('origem'), hoje)
            if 'esperado' in pedido and acao in ('planejar', 'remover', 'reagendar', 'dividir', 'unir'):
                servico.conferir_plano(blocos, origem if acao == 'reagendar' else dia, pedido['esperado'])

            def pessoa(responsavel_id):
                if not responsavel_id:
                    return None
                if responsavel_id not in {p['id'] for p in servico.equipe(current_user)}:
                    raise ValueError('Essa pessoa não faz parte da equipe.')
                return db.session.get(User, responsavel_id)

            if acao == 'agendar':
                # Criar e mudar agendamentos num lote só: cada item diz de que data sai (ou que é novo).
                itens = pedido.get('itens')
                servico.conferir_agendamento(itens, dia, hoje, pedido.get('conferencia'))
                feitos = servico.agendar(itens, dia, hoje, pessoa(pedido.get('responsavel_id')),
                                         servico.nome_da_conta(current_user), pedido.get('atividade'),
                                         pedido.get('manter_responsavel') is True)
                blocos = [item.get('b') for item in itens]
                mudou_de = [f"{item.get('b')}: {item['de']}" for item in itens if item.get('de')][:60]
            elif acao in ('planejar', 'reagendar'):
                responsavel = pessoa(pedido.get('responsavel_id'))
                if acao == 'reagendar':
                    feitos = servico.reagendar(blocos, origem, dia, hoje, responsavel)
                else:
                    feitos = servico.planejar(blocos, dia, hoje, responsavel, servico.nome_da_conta(current_user),
                                              pedido.get('atividade'))
            elif acao in ('dividir', 'unir'):
                if not isinstance(blocos, list) or len(blocos) != 1:
                    raise ValueError('Divida um quarteirão por vez.')
                if acao == 'dividir':
                    divisao = pedido.get('divisao')
                    if not isinstance(divisao, list) or any(not isinstance(p, dict) for p in divisao):
                        raise ValueError('Divisão inválida.')
                    feitos = servico.dividir(blocos[0], dia, hoje,
                                             [(str(p.get('parte') or '').upper(), pessoa(p.get('responsavel_id')))
                                              for p in divisao], servico.nome_da_conta(current_user), pedido.get('atividade'))
                else:
                    feitos = servico.unir(blocos[0], dia, pessoa(pedido.get('responsavel_id')))
            elif acao == 'remover':
                feitos = servico.desplanejar(blocos, dia)
            elif acao == 'concluir':
                # Conclusão guardada sem internet leva o dia e a hora em que foi feita (aparelhos antigos não
                # mandam: vale hoje, como antes).
                feitos = servico.concluir(blocos, hoje, current_user, dia=pedido.get('data'), momento=pedido.get('em'))
            elif acao == 'reabrir':
                feitos = servico.reabrir(blocos, hoje)
            else:
                raise ValueError('Ação desconhecida.')
        except servico.ConflitoPlano as exc:
            db.session.rollback()
            return _erro(str(exc), 409)
        except ValueError as exc:
            db.session.rollback()
            return _erro(str(exc))
        if feitos:
            from sqlalchemy.exc import IntegrityError
            try:
                _auditar('casa_a_casa_' + acao, f'Casa a casa: {acao} em {feitos} quarteirão(ões)',
                         {'data': dia, 'origem': origem if acao == 'reagendar' else mudou_de if acao == 'agendar' else None,
                          'blocos': [str(b) for b in (blocos or [])][:60]})
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                return _erro('O plano mudou em outro aparelho. Confira a agenda atualizada e aplique novamente.', 409)
        return _sem_cache(jsonify({'ok': True, 'feitos': feitos, **servico.estado(hoje)}))

    @bp.route('/entomologia/casa-a-casa/visitas', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_visitas():
        """Rua: recebe as visitas do aparelho (na hora ou guardadas enquanto faltou internet)."""
        ensure_entomologia_editor()
        from extensions import db
        from services import entomologia_casa_a_casa as servico
        from services.sfa_workflow import hoje_local

        if request.content_length and request.content_length > 600_000:
            abort(413)
        pedido = request.get_json(silent=True) or {}
        try:
            resultado = servico.registrar_visitas(pedido.get('visitas'), current_user, hoje_local())
        except ValueError as exc:
            db.session.rollback()
            return _erro(str(exc))
        db.session.commit()
        if resultado.pop('imoveis_novos', 0):
            # Imóvel acrescentado em campo entra na base: os aparelhos baixam a nova versão.
            servico.esquecer_base()
        return _sem_cache(jsonify({'ok': True, **resultado}))

    @bp.route('/entomologia/casa-a-casa/historico')
    @require_access
    def casa_a_casa_historico():
        from services.entomologia_casa_a_casa import historico
        imovel = (request.args.get('imovel') or '').strip()
        if not imovel or len(imovel) > 80:
            abort(400)
        return _sem_cache(jsonify(historico(imovel)))

    @bp.route('/entomologia/casa-a-casa/moradores')
    @require_access
    @login_required
    def casa_a_casa_moradores():
        """Moradores e telefones do imóvel: dado pessoal, só para a equipe logada."""
        ensure_entomologia_editor()
        from services.entomologia_casa_a_casa import moradores
        imovel = (request.args.get('imovel') or '').strip()
        if not imovel or len(imovel) > 80:
            abort(400)
        return _sem_cache(jsonify({'imovel': imovel, 'moradores': moradores(imovel)}))

    @bp.route('/entomologia/casa-a-casa/moradores/nomes', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_moradores_nomes():
        """Nomes dos moradores (sem telefone) para a Folha de Assinatura: só para a equipe logada."""
        ensure_entomologia_editor()
        from services.entomologia_casa_a_casa import nomes_dos_moradores
        dados = request.get_json(silent=True) or {}
        try:
            return _sem_cache(jsonify({'nomes': nomes_dos_moradores(dados.get('imoveis'))}))
        except ValueError as exc:
            return _erro(str(exc))

    def _foto_da_requisicao():
        """Foto enviada junto (opcional): normaliza e guarda no S3. Devolve (url, resposta de erro)."""
        import uuid as uuid_mod

        from werkzeug.utils import secure_filename

        arquivo = request.files.get('foto')
        if arquivo is None:
            return None, None
        from services.photo_intake import PhotoIntakeError, normalize_photo_upload, normalized_filename
        from services.photo_storage import PhotoStorageError, store_photo
        conteudo = arquivo.stream.read()
        if not conteudo:
            return None, _erro('A foto chegou vazia. Tire a foto de novo.')
        if len(conteudo) > 8 * 1024 * 1024:
            return None, _erro('A foto é muito grande. Use uma imagem de até 8 MB.', 413)
        try:
            foto = normalize_photo_upload(conteudo)
        except PhotoIntakeError as exc:
            return None, _erro(exc.user_message, exc.status_code)
        nome = f"{uuid_mod.uuid4().hex}_{secure_filename(normalized_filename(arquivo.filename or 'foto', foto))}"
        try:
            return store_photo(foto.stream, nome, folder='entomologia/solicitacoes', uploader=_enviar_foto), None
        except PhotoStorageError as exc:
            current_app.logger.error('Foto da solicitação não guardada (code=%s): %s', exc.code,
                                     exc.detail or exc.user_message)
            # 502: o aparelho mantém a solicitação e a foto e tenta de novo depois.
            return None, (_sem_cache(jsonify({'ok': False, 'erro': exc.user_message, 'repetir': True})), 502)

    @bp.route('/entomologia/casa-a-casa/solicitacoes', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_solicitacao_nova():
        """Rua: solicitação com foto, data e coordenadas (na hora ou guardada sem internet)."""
        ensure_entomologia_editor()
        from extensions import db
        from services import entomologia_casa_a_casa as servico

        if request.content_length and request.content_length > 9 * 1024 * 1024:
            return _erro('A foto é muito grande. Use uma imagem de até 8 MB.', 413)
        try:
            item = json.loads(request.form.get('dados') or '{}')
        except ValueError:
            return _erro('Solicitação em formato inválido.')
        existente = servico.solicitacao_existente(item.get('uuid') if isinstance(item, dict) else '')
        if existente is not None:
            # Reenvio do aparelho: já está gravada, não sobe a foto de novo.
            return _sem_cache(jsonify({'ok': True, 'nova': False, 'solicitacao': servico.solicitacao_dict(existente)}))
        try:
            dados = servico.validar_solicitacao(item, servico.indice()['blocos'])
        except ValueError as exc:
            return _erro(str(exc))

        foto_url, falha = _foto_da_requisicao()
        if falha is not None:
            return falha

        solicitacao, nova = servico.registrar_solicitacao(dados, foto_url, current_user)
        db.session.commit()
        return _sem_cache(jsonify({'ok': True, 'nova': nova, 'solicitacao': servico.solicitacao_dict(solicitacao)}))

    @bp.route('/entomologia/casa-a-casa/solicitacoes')
    @require_access
    def casa_a_casa_solicitacoes():
        """Escritório: solicitações vindas do campo, com foto, mapa e o ofício para imprimir."""
        from flask_wtf.csrf import generate_csrf
        from services import entomologia_casa_a_casa as servico

        status = (request.args.get('status') or '').upper()
        edita = usuario_pode_alterar()
        return _sem_cache(render_template(
            'sfa/casa_a_casa_solicitacoes.html', solicitacoes=servico.solicitacoes(status or None),
            url_tipos_prefeitura=url_for('limpeza_urbana.acessos') + '#tipos',
            proprias=servico.categorias_da_equipe(current_user if edita else None, edita and eh_admin(current_user)),
            aviso=request.args.get('aviso') or '',
            status=status, nomes_status=servico.STATUS_SOLICITACAO, destinos=servico.DESTINOS_SOLICITACAO,
            edita=edita, csrf=generate_csrf(), token=_token(), eu=current_user.get_id() if edita else None,
            admin=edita and eh_admin(current_user),
            categorias=servico.categorias_para_escolher() if edita else [],
            voltar=url_for('sfa_routes.casa_a_casa', token=_token())))

    @bp.route('/entomologia/casa-a-casa/solicitacoes/<int:solicitacao_id>', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_solicitacao_atualizar(solicitacao_id):
        """Corrige a solicitação (app: JSON ou multipart com foto nova) ou muda o andamento (escritório)."""
        ensure_entomologia_editor()
        from flask import redirect
        from extensions import db
        from services import entomologia_casa_a_casa as servico

        do_app = request.is_json or 'dados' in request.form
        if 'dados' in request.form:
            try:
                dados = json.loads(request.form.get('dados') or '{}')
            except ValueError:
                return _erro('Correção em formato inválido.')
        else:
            dados = (request.get_json(silent=True) if request.is_json else request.form) or {}
        if not isinstance(dados, dict):
            return _erro('Correção em formato inválido.')
        try:
            servico._solicitacao(solicitacao_id)
        except LookupError:
            abort(404)
        foto_url, falha = _foto_da_requisicao()
        if falha is not None:
            return falha
        try:
            resultado = servico.atualizar_solicitacao(solicitacao_id, dados, current_user, foto_url=foto_url)
        except ValueError as exc:
            db.session.rollback()
            if do_app:
                return _erro(str(exc))
            return redirect(url_for('sfa_routes.casa_a_casa_solicitacoes', aviso=str(exc))
                            + f'#solicitacao-{solicitacao_id}')
        db.session.commit()
        if do_app:
            return _sem_cache(jsonify({'ok': True, 'solicitacao': resultado}))
        return redirect(url_for('sfa_routes.casa_a_casa_solicitacoes', status=request.args.get('status') or None)
                        + f'#solicitacao-{solicitacao_id}')

    @bp.route('/entomologia/casa-a-casa/solicitacoes/<int:solicitacao_id>/excluir', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_solicitacao_excluir(solicitacao_id):
        """Exclui (ou restaura) a solicitação: some das listas mas fica guardada, com o histórico."""
        ensure_entomologia_editor()
        from flask import redirect
        from extensions import db
        from services import entomologia_casa_a_casa as servico

        dados = (request.get_json(silent=True) if request.is_json else request.form) or {}
        restaurar = str(dados.get('restaurar') or '').lower() in ('1', 'true', 'sim')
        try:
            resultado = servico.excluir_solicitacao(solicitacao_id, current_user, eh_admin(current_user), restaurar)
        except LookupError:
            abort(404)
        except PermissionError as exc:
            if request.is_json:
                return _erro(str(exc), 403)
            return redirect(url_for('sfa_routes.casa_a_casa_solicitacoes', aviso=str(exc)))
        db.session.commit()
        if request.is_json:
            return _sem_cache(jsonify({'ok': True, 'solicitacao': resultado}))
        return redirect(url_for('sfa_routes.casa_a_casa_solicitacoes',
                                status='EXCLUIDAS' if not restaurar else None))

    @bp.route('/entomologia/casa-a-casa/solicitacoes/do-imovel')
    @require_access
    @login_required
    def casa_a_casa_solicitacoes_do_imovel():
        """Histórico de solicitações de um imóvel, para a ficha de quem está em campo."""
        ensure_entomologia_editor()
        from services import entomologia_casa_a_casa as servico
        imovel = (request.args.get('imovel') or '').strip()
        if not imovel or len(imovel) > 80:
            abort(400)
        return _sem_cache(jsonify({'imovel': imovel, 'solicitacoes': servico.solicitacoes(imovel=imovel, limite=50)}))

    def _resposta_de_categoria(resultado=None, erro=None, codigo=400):
        """JSON para o app de campo; no formulário do escritório, volta para a lista com o aviso."""
        from flask import redirect
        if request.is_json:
            if erro:
                return _erro(erro, codigo)
            return _sem_cache(jsonify({'ok': True, 'categoria': resultado}))
        return redirect(url_for('sfa_routes.casa_a_casa_solicitacoes', aviso=erro or None) + '#tipos')

    @bp.route('/entomologia/casa-a-casa/categorias', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_categoria_nova():
        """Novo tipo de problema para as solicitações, criado por alguém da equipe."""
        ensure_entomologia_editor()
        from extensions import db
        from services import entomologia_casa_a_casa as servico

        dados = (request.get_json(silent=True) if request.is_json else request.form) or {}
        try:
            resultado = servico.criar_categoria(dados.get('nome'), current_user, chave=dados.get('chave'))
        except ValueError as exc:
            db.session.rollback()
            return _resposta_de_categoria(erro=str(exc))
        db.session.commit()
        return _resposta_de_categoria(resultado)

    @bp.route('/entomologia/casa-a-casa/categorias/editar', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_categoria_editar():
        """Renomeia ou tira da lista um tipo criado pela equipe (quem criou ou administrador)."""
        ensure_entomologia_editor()
        from extensions import db
        from services import entomologia_casa_a_casa as servico

        dados = (request.get_json(silent=True) if request.is_json else request.form) or {}
        try:
            resultado = servico.editar_categoria(dados.get('chave'), dados, current_user, eh_admin(current_user))
        except LookupError as exc:
            return _resposta_de_categoria(erro=str(exc), codigo=404)
        except PermissionError as exc:
            return _resposta_de_categoria(erro=str(exc), codigo=403)
        except ValueError as exc:
            db.session.rollback()
            return _resposta_de_categoria(erro=str(exc))
        db.session.commit()
        return _resposta_de_categoria(resultado)

    @bp.route('/entomologia/casa-a-casa/solicitacoes/<int:solicitacao_id>/oficio')
    @require_access
    def casa_a_casa_solicitacao_oficio(solicitacao_id):
        """Ofício pronto para imprimir: texto editável na tela, foto, endereço e coordenadas."""
        from extensions import db
        from models.entomologia import EntomologiaSolicitacao
        from services import entomologia_casa_a_casa as servico
        from services.sfa_workflow import hoje_local

        solicitacao = db.session.get(EntomologiaSolicitacao, solicitacao_id)
        if solicitacao is None:
            abort(404)
        hoje = hoje_local()
        return _sem_cache(render_template('sfa/casa_a_casa_oficio.html', s=servico.solicitacao_dict(solicitacao),
                                          hoje=hoje, data_extenso=servico.data_por_extenso(hoje), voltar=url_for('sfa_routes.casa_a_casa_solicitacoes',
                                                                            token=_token())))

    def _mudar_imovel_campo(funcao, *args):
        """Aplica a mudança no imóvel acrescentado, grava e faz os aparelhos baixarem a base nova."""
        from extensions import db
        from services import entomologia_casa_a_casa as servico
        try:
            resultado = funcao(*args)
        except LookupError as exc:
            return _erro(str(exc), 404)
        except ValueError as exc:
            db.session.rollback()
            return _erro(str(exc))
        db.session.commit()
        servico.esquecer_base()
        return _sem_cache(jsonify({'ok': True, **resultado, 'versao_base': servico.base()['versao']}))

    @bp.route('/entomologia/casa-a-casa/imoveis-campo/mover', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_imovel_mover():
        """Rua: arrasta qualquer imóvel para o lugar (e o quarteirão) certo; fica no histórico."""
        ensure_entomologia_editor()
        from services import entomologia_casa_a_casa as servico
        dados = request.get_json(silent=True) or {}
        return _mudar_imovel_campo(servico.mover_imovel, dados.get('imovel'), dados.get('lat'), dados.get('lng'),
                                   current_user)

    @bp.route('/entomologia/casa-a-casa/imoveis-campo/desfazer', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_imovel_desfazer():
        """Administrador: desfaz o ajuste de local/quarteirão de um imóvel (volta ao de antes)."""
        ensure_entomologia_admin()
        from flask import redirect
        from services import entomologia_casa_a_casa as servico
        dados = (request.get_json(silent=True) if request.is_json else request.form) or {}
        resposta = _mudar_imovel_campo(servico.desfazer_ajuste, dados.get('evento'), current_user)
        if request.is_json:
            return resposta
        return redirect(url_for('sfa_routes.casa_a_casa_imoveis_historico'))

    @bp.route('/entomologia/casa-a-casa/imoveis-campo/excluir', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_imovel_excluir():
        """Rua: tira do mapa um imóvel acrescentado com defeito (o administrador pode restaurar)."""
        ensure_entomologia_editor()
        from services import entomologia_casa_a_casa as servico
        dados = request.get_json(silent=True) or {}
        return _mudar_imovel_campo(servico.excluir_imovel_campo, dados.get('imovel'), current_user, dados.get('motivo'))

    @bp.route('/entomologia/casa-a-casa/imoveis-campo/restaurar', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_imovel_restaurar():
        """Administrador: devolve ao mapa um imóvel acrescentado que foi excluído."""
        ensure_entomologia_admin()
        from flask import redirect
        from services import entomologia_casa_a_casa as servico
        dados = (request.get_json(silent=True) if request.is_json else request.form) or {}
        resposta = _mudar_imovel_campo(servico.restaurar_imovel_campo, dados.get('imovel'), current_user)
        if request.is_json:
            return resposta
        return redirect(url_for('sfa_routes.casa_a_casa_imoveis_historico'))

    @bp.route('/entomologia/casa-a-casa/imoveis-campo/historico')
    @require_access
    @login_required
    def casa_a_casa_imoveis_historico():
        """Administrador: quem acrescentou, ajustou local ou quarteirão, excluiu ou restaurou cada endereço."""
        ensure_entomologia_admin()
        from flask_wtf.csrf import generate_csrf
        from services import entomologia_casa_a_casa as servico
        return _sem_cache(render_template('sfa/casa_a_casa_imoveis_historico.html',
                                          eventos=servico.historico_imoveis_campo(), csrf=generate_csrf(),
                                          voltar=url_for('sfa_routes.casa_a_casa')))

    @bp.route('/entomologia/casa-a-casa/visitas.csv')
    @require_access
    def casa_a_casa_visitas_csv():
        from services.entomologia_casa_a_casa import visitas_csv
        inicio, fim = _periodo()
        return _planilha(visitas_csv(inicio, fim), f'casa_a_casa_visitas_{inicio}_{fim}.csv')

    @bp.route('/entomologia/casa-a-casa/boletim.csv')
    @require_access
    def casa_a_casa_boletim_csv():
        from services.entomologia_casa_a_casa import boletim_csv
        inicio, fim = _periodo()
        return _planilha(boletim_csv(inicio, fim), f'casa_a_casa_boletim_{inicio}_{fim}.csv')

    @bp.route('/entomologia/casa-a-casa/recipientes.csv')
    @require_access
    def casa_a_casa_recipientes_csv():
        from services.entomologia_casa_a_casa import recipientes_csv
        inicio, fim = _periodo()
        return _planilha(recipientes_csv(inicio, fim), f'casa_a_casa_recipientes_{inicio}_{fim}.csv')

    @bp.route('/entomologia/casa-a-casa/relatorio.json')
    @require_access
    def casa_a_casa_relatorio():
        from services.entomologia_casa_a_casa import relatorio
        inicio, fim = _periodo()
        if (fim - inicio).days > 62:
            abort(400)
        return _sem_cache(jsonify(relatorio(inicio, fim, request.args.get('casas') == '1',
                                            request.args.get('bloco') or None)))

    @bp.route('/entomologia/casa-a-casa/relatorio-dias.json')
    @require_access
    def casa_a_casa_relatorio_dias():
        """Histórico: os dias que têm relatório, para a pessoa escolher na lista."""
        from services.entomologia_casa_a_casa import relatorio_dias
        from services.sfa_workflow import hoje_local
        return _sem_cache(jsonify({'dias': relatorio_dias(hoje_local())}))

    @bp.route('/entomologia/casa-a-casa/relatorio.csv')
    @require_access
    def casa_a_casa_relatorio_csv():
        from services.entomologia_casa_a_casa import relatorio_csv
        inicio, fim = _periodo()
        return _planilha(relatorio_csv(inicio, fim), f'casa_a_casa_relatorio_{inicio}_{fim}.csv')

    @bp.route('/entomologia/casa-a-casa/relatorio-casas.csv')
    @require_access
    def casa_a_casa_relatorio_casas_csv():
        from services.entomologia_casa_a_casa import relatorio_casas_csv
        inicio, fim = _periodo()
        return _planilha(relatorio_casas_csv(inicio, fim, request.args.get('bloco') or None),
                         f'casa_a_casa_relatorio_casas_{inicio}_{fim}.csv')

    @bp.route('/entomologia/casa-a-casa/equipe', methods=['POST'])
    @require_access
    @login_required
    def casa_a_casa_equipe():
        """Escritório: o administrador inclui um novo trabalhador pelo e-mail da conta."""
        ensure_entomologia_admin()
        from extensions import db
        from services import entomologia_acesso as acesso
        from services import entomologia_casa_a_casa as servico

        pedido = request.get_json(silent=True) or {}
        try:
            user = acesso.buscar_conta(pedido.get('email'))
        except ValueError as exc:
            return _erro(str(exc))
        _vinculo, criado = acesso.conceder(user, servico.nome_da_conta(current_user) or str(current_user.get_id()))
        if criado:
            _auditar('casa_a_casa_trabalhador', 'Casa a casa: trabalhador incluído na equipe',
                     {'user_id': user.id})
        db.session.commit()
        return _sem_cache(jsonify({'ok': True, 'criado': criado, 'id': user.id,
                                   'equipe': servico.equipe(current_user)}))

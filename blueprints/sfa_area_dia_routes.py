"""Área do dia da estagiária e área de supervisão do SFA (registradas no blueprint existente)."""
import json

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user


def _ator():
    if current_user.is_authenticated:
        return getattr(current_user, "name", None) or str(current_user.get_id())
    return "acesso interno por token/configuração"


def register(bp, require_access, require_area_dia_access, acesso_completo, admin_autenticado):
    def _modo_demonstracao():
        # Casos antigos e de teste só aparecem para quem já vê o SFA inteiro.
        return request.args.get("ver") == "todos" and acesso_completo()

    @bp.route("/hoje")
    @require_area_dia_access
    def area_do_dia():
        from services.sfa_area_dia import carregar_pacientes, montar_area_do_dia
        from services.sfa_workflow import hoje_local
        demo = _modo_demonstracao()
        area = montar_area_do_dia(carregar_pacientes(), hoje_local(), incluir_fora_da_pesquisa=demo)
        return render_template("sfa/area_do_dia.html", area=area, demo=demo,
                               token=request.args.get("token", ""), acesso_completo=acesso_completo(),
                               nome_usuario=_ator() if current_user.is_authenticated else "")

    @bp.route("/hoje/registrar", methods=["POST"])
    @require_area_dia_access
    def area_do_dia_registrar():
        from extensions import db
        from services.sfa_area_dia import registrar_acao_dia
        try:
            aviso = registrar_acao_dia(request.form, _ator(), somente_pesquisa=not acesso_completo())
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        else:
            flash(aviso, "success")
        return redirect(url_for("sfa_routes.area_do_dia", token=request.args.get("token") or None))

    @bp.route("/supervisao")
    @require_access
    def supervisao():
        from services.sfa_area_dia import carregar_pacientes, montar_supervisao
        from services.sfa_workflow import hoje_local
        demo = _modo_demonstracao()
        resumo = montar_supervisao(carregar_pacientes(), hoje_local(), incluir_fora_da_pesquisa=demo)
        equipe = None
        if admin_autenticado():
            from services.sfa_estagiaria_acesso import ativas, buscar_contas
            busca = request.args.get("busca", "").strip()[:80]
            ativas_lista = ativas()
            equipe = {"ativas": ativas_lista, "busca": busca,
                      "ids_ativos": {item["vinculo"].user_id for item in ativas_lista},
                      "resultados": buscar_contas(busca) if busca else []}
        return render_template("sfa/supervisao.html", s=resumo, demo=demo, equipe=equipe,
                               token=request.args.get("token", ""))

    def _voltar_equipe():
        return redirect(url_for("sfa_routes.supervisao", token=request.args.get("token") or None) + "#estagiarias")

    def _auditar(funcao, mensagem, detalhes):
        from extensions import db
        from models.sfa import SfaAuditoria
        db.session.add(SfaAuditoria(nivel="INFO", categoria="ACESSO_ESTAGIARIA", funcao=funcao,
                                    mensagem=mensagem, detalhes_json=json.dumps(detalhes, ensure_ascii=False)))

    @bp.route("/supervisao/estagiarias", methods=["POST"])
    @require_access
    def supervisao_estagiaria_conceder():
        if not admin_autenticado():
            abort(403)
        from extensions import db
        from models import User
        from services.sfa_estagiaria_acesso import ROTULO_PAPEL, conceder
        user_id = request.form.get("user_id", "")
        conta = db.session.get(User, int(user_id)) if user_id.isdigit() else None
        if not conta:
            flash("Conta não encontrada.", "danger")
            return _voltar_equipe()
        _, criado = conceder(conta, _ator())
        if criado:
            _auditar("conceder", f"Papel {ROTULO_PAPEL} concedido à conta #{conta.id}",
                     {"user_id": conta.id, "concedido_por": _ator()})
            db.session.commit()
            flash(f"{conta.name or conta.email} já pode usar Contatos de hoje.", "success")
        else:
            flash("Essa conta já tinha acesso.", "info")
        return _voltar_equipe()

    @bp.route("/supervisao/estagiarias/<int:user_id>/revogar", methods=["POST"])
    @require_access
    def supervisao_estagiaria_revogar(user_id):
        if not admin_autenticado():
            abort(403)
        from extensions import db
        from services.sfa_estagiaria_acesso import ROTULO_PAPEL, revogar
        if revogar(user_id, _ator()):
            _auditar("revogar", f"Papel {ROTULO_PAPEL} retirado da conta #{user_id}",
                     {"user_id": user_id, "revogado_por": _ator()})
            db.session.commit()
            flash("Acesso retirado.", "success")
        else:
            flash("Essa conta não tinha acesso.", "info")
        return _voltar_equipe()

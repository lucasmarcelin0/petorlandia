"""Área do dia da estagiária e área de supervisão do SFA (registradas no blueprint existente)."""
from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user


def _ator():
    if current_user.is_authenticated:
        return getattr(current_user, "name", None) or str(current_user.get_id())
    return "acesso interno por token/configuração"


def _modo_demonstracao():
    return request.args.get("ver") == "todos"


def register(bp, require_access):
    @bp.route("/hoje")
    @require_access
    def area_do_dia():
        from services.sfa_area_dia import carregar_pacientes, montar_area_do_dia
        from services.sfa_workflow import hoje_local
        demo = _modo_demonstracao()
        area = montar_area_do_dia(carregar_pacientes(), hoje_local(), incluir_fora_da_pesquisa=demo)
        return render_template("sfa/area_do_dia.html", area=area, demo=demo,
                               token=request.args.get("token", ""), nome_usuario=_ator()
                               if current_user.is_authenticated else "")

    @bp.route("/hoje/registrar", methods=["POST"])
    @require_access
    def area_do_dia_registrar():
        from extensions import db
        from services.sfa_area_dia import registrar_acao_dia
        try:
            aviso = registrar_acao_dia(request.form, _ator())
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
        return render_template("sfa/supervisao.html", s=resumo, demo=demo,
                               token=request.args.get("token", ""))

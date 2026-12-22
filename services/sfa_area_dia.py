"""Área do dia (estagiária) e supervisão do SFA.

Monta, a partir dos dados que o SFA já guarda, a lista de quem precisa de
contato hoje (T0, T7 ou T30), com a mensagem de WhatsApp pronta, e o resumo
para o supervisor. Só lê o calendário já usado pelos formulários
(``services.sfa_workflow``): não muda prazos, formulários nem mensagens.

Só entram casos da pesquisa: fora os marcados como teste e os que entraram
antes do início da coleta (``SFA_INICIO_PESQUISA``, padrão 01/01/2027).
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta

ETAPAS = ("T0", "T7", "T30")
RESULTADO_ENVIADO = "MENSAGEM_ENVIADA"
RESULTADO_SEM_WHATSAPP = "SEM_WHATSAPP"
DIAS_PROXIMOS = 3
DIAS_ATRASO_SUPERVISAO = 3

NOMES_ETAPA = {
    "T0": "Entrevista inicial (T0)",
    "T7": "Acompanhamento de 7 dias (T7)",
    "T30": "Acompanhamento de 30 dias (T30)",
}

ROTULOS_RESULTADO = {
    RESULTADO_ENVIADO: "Mensagem enviada",
    RESULTADO_SEM_WHATSAPP: "Número sem WhatsApp",
    "REAGENDADO": "Pediu para falar outro dia",
    "RECUSOU": "Não quer participar",
    "ACEITOU": "Aceitou",
    "SEM_RETORNO": "Sem retorno",
    "NAO_LOCALIZADO": "Não localizado",
    "PERDA_CONFIRMADA": "Perda confirmada",
}


def _agora():
    from time_utils import utcnow
    return utcnow()


def inicio_pesquisa() -> date:
    valor = os.getenv("SFA_INICIO_PESQUISA", "2027-01-01").strip()
    try:
        return datetime.fromisoformat(valor).date()
    except ValueError:
        return date(2027, 1, 1)


def _dias_lembrete() -> int:
    from services.sfa_service import DIAS_LEMBRETE
    return max(1, int(DIAS_LEMBRETE))


def data_entrada(paciente):
    """Data em que o caso entrou: notificação SINAN, início dos sintomas ou cadastro."""
    from services.sfa_service import parse_data
    for valor in (getattr(paciente, "_data_notificacao_sinan", ""),
                  getattr(paciente, "_data_inicio_sintomas", "")):
        dia = parse_data(valor)
        if dia:
            return dia
    ts = getattr(paciente, "timestamp_cadastro", None)
    if isinstance(ts, datetime):
        return ts.date()
    return ts if isinstance(ts, date) else None


def caso_da_pesquisa(paciente) -> bool:
    from services.sfa_service import paciente_eh_teste_sfa
    if paciente_eh_teste_sfa(paciente):
        return False
    entrada = data_entrada(paciente)
    return bool(entrada and entrada >= inicio_pesquisa())


def carregar_pacientes():
    from sqlalchemy.orm import selectinload
    from models.sfa import SfaPaciente
    from services.sfa_service import anexar_dados_sinan_pacientes
    pacientes = (SfaPaciente.query
                 .options(selectinload(SfaPaciente.resposta_t0),
                          selectinload(SfaPaciente.respostas_t7),
                          selectinload(SfaPaciente.respostas_t10),
                          selectinload(SfaPaciente.respostas_t30),
                          selectinload(SfaPaciente.contatos),
                          selectinload(SfaPaciente.contexto))
                 .order_by(SfaPaciente.id_estudo).all())
    anexar_dados_sinan_pacientes(pacientes)
    return pacientes


def _momento_contato(contato):
    """Instante do contato sempre com fuso (o SQLite devolve sem fuso)."""
    from datetime import timezone
    ts = contato.ocorrido_em
    if not ts:
        return None
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts


def _data_contato(contato):
    from zoneinfo import ZoneInfo
    ts = _momento_contato(contato)
    return ts.astimezone(ZoneInfo("America/Sao_Paulo")).date() if ts else None


def _contatos_etapa(paciente, etapa):
    return [c for c in (getattr(paciente, "contatos", None) or []) if (c.etapa or "") == etapa]


def _abertura(paciente, etapa_lower, alvo, calendario):
    if calendario["base"] == "entrevista_t0":
        return alvo - timedelta(days=2 if etapa_lower == "t7" else 3)
    return alvo


def situacao_paciente(paciente, hoje):
    """Etapa pendente de um caso e o que fazer. ``None`` quando nada falta."""
    from services.sfa_workflow import impedimento_etapa, resumo_calendario

    st_geral = paciente.status_geral or ""
    if paciente.retorno_contato == "RECUSOU":
        return {"estado": "recusou"}
    if "COMPLETO" in st_geral:
        return {"estado": "completo"}
    if "PERDA" in st_geral:
        return {"estado": "perda"}

    t0_feito = bool(getattr(paciente, "resposta_t0", None)) or paciente.status_t0 == "T0_Completo"
    t7_feito = bool(getattr(paciente, "respostas_t7", None)) or bool(getattr(paciente, "respostas_t10", None))
    t30_feito = bool(getattr(paciente, "respostas_t30", None))
    t7_perdido = False

    if not t0_feito:
        etapa = "T0"
        alvo = data_entrada(paciente) or hoje
        abertura = alvo
        aberto = True
    elif not t30_feito:
        calendario = resumo_calendario(paciente)
        if not calendario["t30"]:
            return {"estado": "revisar_data", "etapa": "T7" if not t7_feito else "T30",
                    "motivo": calendario["fonte"] or "Falta confirmar a data de referência"}
        t30_aberto = impedimento_etapa(paciente, "t30") is None
        if not t7_feito and not t30_aberto:
            etapa = "T7"
        else:
            etapa = "T30"
            t7_perdido = not t7_feito
        alvo = calendario[etapa.lower()]
        abertura = _abertura(paciente, etapa.lower(), alvo, calendario)
        aberto = impedimento_etapa(paciente, etapa.lower()) is None
    else:
        return {"estado": "completo"}

    contatos = _contatos_etapa(paciente, etapa)
    enviados = [c for c in contatos if c.resultado == RESULTADO_ENVIADO]
    ultimo_envio = _data_contato(enviados[-1]) if enviados else None
    ultimo = contatos[-1] if contatos else None
    sem_whatsapp = bool(ultimo and ultimo.resultado == RESULTADO_SEM_WHATSAPP)
    combinado = ultimo.proximo_contato if (ultimo and ultimo.resultado == "REAGENDADO") else None

    return {
        "estado": "pendente",
        "etapa": etapa,
        "alvo": alvo,
        "abertura": abertura,
        "aberto": aberto,
        "dias_atraso": (hoje - alvo).days,
        "ultimo_envio": ultimo_envio,
        "envios": len(enviados),
        "sem_whatsapp": sem_whatsapp,
        "combinado": combinado,
        "t7_perdido": t7_perdido,
    }


def _texto_tarefa(item):
    etapa = item["etapa"]
    if etapa == "T0":
        if item["envios"]:
            return (f"Mandar de novo o convite do T0. A pessoa ainda não respondeu "
                    f"(último envio em {item['ultimo_envio']:%d/%m}).")
        return "Mandar o convite para a entrevista inicial (T0)."
    nome = "do T7" if etapa == "T7" else "do T30"
    if item["envios"]:
        return (f"Lembrar a pessoa de responder o acompanhamento {nome} "
                f"(último envio em {item['ultimo_envio']:%d/%m}).")
    return f"Mandar o link do acompanhamento {nome}."


def _prazo(item):
    """Rótulo e cor do prazo, do jeito que a estagiária lê de relance."""
    dias = item["dias_atraso"]
    if item["etapa"] == "T0":
        from services.sfa_service import DIAS_SEM_T0_ALERTA
        if dias <= 0:
            return "Notificado hoje", "success"
        rotulo = f"Notificado há {dias} dia{'s' if dias != 1 else ''}"
        return rotulo, ("danger" if dias >= DIAS_SEM_T0_ALERTA else "warning")
    if dias > 0:
        return f"Atrasado {dias} dia{'s' if dias != 1 else ''}", "danger"
    if dias == 0:
        return "Vence hoje", "warning"
    return f"No prazo, até {item['alvo']:%d/%m}", "success"


def _mensagem(paciente, etapa):
    from services.sfa_service import msg_convite_t0, msg_lembrete_t7, msg_lembrete_t30
    funcao = {"T0": msg_convite_t0, "T7": msg_lembrete_t7, "T30": msg_lembrete_t30}[etapa]
    try:
        return funcao(paciente.nome or "", paciente.id_estudo, paciente.token_acesso or "")
    except Exception:
        return ""


def _cartao(paciente, sit, hoje, com_mensagem=True):
    from services.sfa_service import link_whatsapp, normalizar_telefone
    item = dict(sit)
    item["paciente"] = paciente
    item["nome_etapa"] = NOMES_ETAPA[sit["etapa"]]
    item["tarefa"] = _texto_tarefa(sit)
    item["prazo_rotulo"], item["prazo_cor"] = _prazo(sit)
    item["telefone"] = normalizar_telefone(paciente.telefone or "")
    item["telefone_exibicao"] = paciente.telefone or ""
    item["mensagem"] = _mensagem(paciente, sit["etapa"]) if com_mensagem else ""
    item["link_whatsapp"] = (link_whatsapp(item["telefone"], item["mensagem"])
                             if item["telefone"] and item["mensagem"] else "")
    return item


def montar_area_do_dia(pacientes, hoje, incluir_fora_da_pesquisa=False):
    """Divide os casos pendentes em: fazer hoje, aguardando resposta e próximos dias."""
    lembrete = _dias_lembrete()
    fazer, aguardando, proximos = [], [], []
    fora = 0
    for p in pacientes:
        if not incluir_fora_da_pesquisa and not caso_da_pesquisa(p):
            fora += 1
            continue
        sit = situacao_paciente(p, hoje)
        if sit.get("estado") != "pendente" or sit["sem_whatsapp"]:
            continue
        if sit["combinado"] and sit["combinado"] > hoje:
            if (sit["combinado"] - hoje).days <= DIAS_PROXIMOS:
                item = _cartao(p, sit, hoje, com_mensagem=False)
                item["quando"] = sit["combinado"]
                item["motivo_espera"] = f"A pessoa pediu para falar em {sit['combinado']:%d/%m}."
                proximos.append(item)
            continue
        if not sit["aberto"]:
            if 0 < (sit["abertura"] - hoje).days <= DIAS_PROXIMOS:
                item = _cartao(p, sit, hoje, com_mensagem=False)
                item["quando"] = sit["abertura"]
                item["motivo_espera"] = f"O link do {sit['etapa']} abre em {sit['abertura']:%d/%m}."
                proximos.append(item)
            continue
        envio = sit["ultimo_envio"]
        combinado_hoje = bool(sit["combinado"] and sit["combinado"] <= hoje
                              and (not envio or envio < sit["combinado"]))
        if envio and not combinado_hoje and (hoje - envio).days < lembrete:
            item = _cartao(p, sit, hoje)
            item["lembrar_em"] = envio + timedelta(days=lembrete)
            item["enviado_hoje"] = envio == hoje
            aguardando.append(item)
            continue
        fazer.append(_cartao(p, sit, hoje))

    fazer.sort(key=lambda i: (-i["dias_atraso"], ETAPAS.index(i["etapa"]), i["paciente"].id_estudo))
    aguardando.sort(key=lambda i: (i["lembrar_em"], i["paciente"].id_estudo))
    proximos.sort(key=lambda i: (i["quando"], i["paciente"].id_estudo))
    return {
        "hoje": hoje,
        "fazer": fazer,
        "aguardando": aguardando,
        "proximos": proximos,
        "atrasados": sum(1 for i in fazer if i["prazo_cor"] == "danger"),
        "enviados_hoje": sum(1 for i in aguardando if i.get("enviado_hoje")),
        "fora_da_pesquisa": fora,
        "inicio_pesquisa": inicio_pesquisa(),
        "dias_lembrete": lembrete,
    }


def _respostas_recentes(pacientes, desde):
    linhas = []
    for p in pacientes:
        candidatos = []
        if getattr(p, "resposta_t0", None):
            candidatos.append(("T0", p.resposta_t0))
        candidatos += [("T7", r) for r in (p.respostas_t7 or [])]
        candidatos += [("T30", r) for r in (p.respostas_t30 or [])]
        for etapa, r in candidatos:
            ts = r.timestamp
            dia = ts.date() if isinstance(ts, datetime) else ts
            if dia and dia >= desde:
                linhas.append({"paciente": p, "etapa": etapa, "dia": dia})
    return sorted(linhas, key=lambda l: (l["dia"], l["paciente"].id_estudo), reverse=True)


def montar_supervisao(pacientes, hoje, incluir_fora_da_pesquisa=False):
    """Resumo para o supervisor: o que precisa dele, o que foi feito e o andamento."""
    from services.sfa_service import DIAS_SEM_T0_ALERTA, normalizar_telefone
    estudo = [p for p in pacientes if incluir_fora_da_pesquisa or caso_da_pesquisa(p)]
    area = montar_area_do_dia(estudo, hoje, incluir_fora_da_pesquisa=True)
    area["fora_da_pesquisa"] = len(pacientes) - len(estudo)

    precisa = []
    andamento = {"casos": len(estudo), "t0": 0, "t7": 0, "t30": 0, "completos": 0,
                 "recusas": 0, "perdas": 0, "t7_perdidos": 0}
    for p in estudo:
        if getattr(p, "resposta_t0", None) or p.status_t0 == "T0_Completo":
            andamento["t0"] += 1
        if p.respostas_t7 or p.respostas_t10:
            andamento["t7"] += 1
        if p.respostas_t30:
            andamento["t30"] += 1
        sit = situacao_paciente(p, hoje)
        estado = sit.get("estado")
        if estado == "completo":
            andamento["completos"] += 1
            continue
        if estado == "recusou":
            andamento["recusas"] += 1
            continue
        if estado == "perda":
            andamento["perdas"] += 1
            continue
        if estado == "revisar_data":
            precisa.append({"paciente": p, "etapa": sit["etapa"],
                            "motivo": f"Conferir a data de início/entrevista: {sit['motivo']}.",
                            "acao": "Abrir a ficha e corrigir a data"})
            continue
        if sit["t7_perdido"]:
            andamento["t7_perdidos"] += 1
        if sit["sem_whatsapp"]:
            precisa.append({"paciente": p, "etapa": sit["etapa"],
                            "motivo": "A estagiária marcou que o número não tem WhatsApp.",
                            "acao": "Ligar ou buscar outro telefone"})
        elif not normalizar_telefone(p.telefone or "") and sit["aberto"]:
            precisa.append({"paciente": p, "etapa": sit["etapa"],
                            "motivo": "Caso sem telefone no cadastro.",
                            "acao": "Buscar telefone na ficha SINAN ou na unidade"})
        elif sit["etapa"] == "T0" and sit["envios"] and sit["dias_atraso"] >= DIAS_SEM_T0_ALERTA:
            precisa.append({"paciente": p, "etapa": "T0",
                            "motivo": (f"Notificado há {sit['dias_atraso']} dias e ainda sem T0, "
                                       f"com {sit['envios']} mensagem(ns) enviada(s)."),
                            "acao": "Decidir: ligar, visitar ou encerrar"})
        elif sit["etapa"] != "T0" and sit["aberto"] and sit["dias_atraso"] >= DIAS_ATRASO_SUPERVISAO:
            precisa.append({"paciente": p, "etapa": sit["etapa"],
                            "motivo": f"{sit['etapa']} atrasado {sit['dias_atraso']} dias.",
                            "acao": "Ligar para a pessoa"})

    desde = hoje - timedelta(days=6)
    feitos = []
    for p in estudo:
        for c in (p.contatos or []):
            dia = _data_contato(c)
            if dia and dia >= desde:
                feitos.append({"paciente": p, "contato": c, "dia": dia,
                               "rotulo": ROTULOS_RESULTADO.get(c.resultado, c.resultado)})
    feitos.sort(key=lambda f: _momento_contato(f["contato"]), reverse=True)

    return {
        "hoje": hoje,
        "area": area,
        "precisa": precisa,
        "feitos": feitos,
        "feitos_hoje": sum(1 for f in feitos if f["dia"] == hoje),
        "respostas": _respostas_recentes(estudo, desde),
        "andamento": andamento,
        "inicio_pesquisa": inicio_pesquisa(),
    }


def registrar_acao_dia(form, ator, somente_pesquisa=False):
    """Registra o que a estagiária fez num caso. Erros viram ``ValueError``.

    ``somente_pesquisa`` (conta sem acesso completo ao SFA): só aceita casos que
    aparecem na lista dela, isto é, da pesquisa e fora os de teste.
    """
    from extensions import db
    from models.sfa import SfaAuditoria, SfaContato, SfaPaciente
    from services.sfa_service import formatar_data
    from services.sfa_workflow import hoje_local
    from services.sfa_workflow_ops import registrar_operacao

    id_estudo = str(form.get("id_estudo") or "").strip()
    etapa = str(form.get("etapa") or "").strip().upper()
    acao = str(form.get("acao") or "").strip()
    responsavel = str(form.get("responsavel") or "").strip()[:160] or ator
    if etapa not in ETAPAS:
        raise ValueError("Etapa inválida.")
    paciente = SfaPaciente.query.filter_by(id_estudo=id_estudo).first() if id_estudo else None
    if not paciente:
        raise ValueError("Participante não encontrado.")
    if somente_pesquisa:
        from services.sfa_service import anexar_dados_sinan_pacientes
        anexar_dados_sinan_pacientes([paciente])
        if not caso_da_pesquisa(paciente):
            raise ValueError("Participante não encontrado.")

    if acao in ("reagendar", "recusou"):
        dados = {"operacao": "contato", "id_estudo": id_estudo, "etapa": etapa, "canal": "WHATSAPP",
                 "resultado": "REAGENDADO" if acao == "reagendar" else "RECUSOU",
                 "motivo": form.get("motivo") or "", "proximo_contato": form.get("proximo_contato") or "",
                 "responsavel": responsavel}
        if acao == "reagendar" and not dados["motivo"].strip():
            dados["motivo"] = "Pessoa pediu para falar outro dia."
        registrar_operacao(dados, ator)
        return "Combinado registrado." if acao == "reagendar" else "Recusa registrada. O caso sai da lista."

    hoje = hoje_local()
    if acao == "desfazer":
        enviados = [c for c in _contatos_etapa(paciente, etapa) if c.resultado == RESULTADO_ENVIADO]
        ultimo = enviados[-1] if enviados else None
        if not ultimo or _data_contato(ultimo) != hoje:
            raise ValueError("Só dá para desfazer um envio marcado hoje.")
        antes = {"id": ultimo.id, "responsavel": ultimo.responsavel}
        paciente.contatos.remove(ultimo)
        db.session.delete(ultimo)
        if not [c for c in paciente.contatos if c.resultado == RESULTADO_ENVIADO and c.id != antes["id"]]:
            paciente.status_whatsapp = "NAO_ENVIADO"
        db.session.add(SfaAuditoria(nivel="INFO", categoria="AREA_DO_DIA", funcao="desfazer_envio",
                                    id_estudo=id_estudo, mensagem=f"Envio do {etapa} desfeito por {responsavel}",
                                    detalhes_json=json.dumps({"ator_autenticado": ator, "antes": antes},
                                                             ensure_ascii=False)))
        db.session.commit()
        return "Envio desfeito. O caso voltou para a lista de hoje."

    resultados = {"enviado": (RESULTADO_ENVIADO, "ENVIADO", "Envio registrado."),
                  "sem_whatsapp": (RESULTADO_SEM_WHATSAPP, "SEM_WHATSAPP",
                                   "Registrado: número sem WhatsApp. O caso foi para o supervisor.")}
    if acao not in resultados:
        raise ValueError("Ação inválida.")
    resultado, status_whatsapp, aviso = resultados[acao]
    contato = SfaContato(id_estudo=id_estudo, etapa=etapa, canal="WHATSAPP", resultado=resultado,
                         responsavel=responsavel, ocorrido_em=_agora())
    paciente.contatos.append(contato)
    paciente.status_whatsapp = status_whatsapp
    paciente.data_ultimo_whatsapp = formatar_data(hoje)
    db.session.add(contato)
    db.session.flush()
    db.session.add(SfaAuditoria(nivel="INFO", categoria="AREA_DO_DIA", funcao=acao, id_estudo=id_estudo,
                                mensagem=f"{ROTULOS_RESULTADO[resultado]} ({etapa}) por {responsavel}",
                                detalhes_json=json.dumps({"ator_autenticado": ator, "contato_id": contato.id,
                                                         "etapa": etapa}, ensure_ascii=False)))
    db.session.commit()
    return aviso

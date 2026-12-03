"""Casa a casa: quarteirões e imóveis para o mapa em branco, plano do dia e visitas.

Três peças, todas sem dado de pessoa:

- ``base``: quarteirões da malha de campo e imóveis numerados do atlas, numa
  forma compacta que o aparelho guarda para trabalhar sem internet;
- o **plano**: quais quarteirões serão trabalhados em cada dia e por quem;
- as **visitas**: o resultado de cada imóvel, com os campos do boletim oficial
  "Visita a Imóvel" (os mesmos que ``scripts/import_entomologia.METRICS`` lê).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

# Depois deste prazo a visita deixa de colorir o imóvel: é hora de passar de novo.
JANELA_DIAS = 60
# Ficha do imóvel: visitas listadas no histórico (as mais recentes).
HISTORICO_LIMITE = 200
# Planos concluídos há até este prazo seguem para o aparelho ("trabalhado por último").
RECENTE_DIAS = 30
LIMITE_LOTE = 300
FUSO = ZoneInfo("America/Sao_Paulo")

# Situação do imóvel, na ordem e com os nomes do boletim oficial.
SITUACOES = {
    "TRABALHADO": "Trabalhado",
    "FECHADO": "Fechado",
    "DESOCUPADO": "Desocupado",
    "TEMPORADA": "Temporada",
    "PARCIAL": "Parcial",
    "RECUSA": "Recusa",
}
INSPECIONADO = {"TRABALHADO", "PARCIAL"}
PENDENCIA = {"FECHADO", "RECUSA", "TEMPORADA"}
# Coluna do arquivo oficial para cada situação.
COLUNA_SITUACAO = {"TRABALHADO": "IM TRAB", "FECHADO": "IM FECH", "DESOCUPADO": "IM DESOC",
                   "TEMPORADA": "IM TEMP", "PARCIAL": "IM PARC", "RECUSA": "IM RECUSA"}

# Quarteirão dividido entre duas pessoas: cada uma faz um L, os dois lados em torno de um canto.
# Os Ls de uma divisão são sempre opostos (NE + SO ou NO + SE).
PARTES = {"NE": "SO", "SO": "NE", "NO": "SE", "SE": "NO"}
NOME_PARTE = {"NE": "L Nordeste", "NO": "L Noroeste", "SE": "L Sudeste", "SO": "L Sudoeste"}
# O que a equipe faz no quarteirão, escolhido no escritório ao planejar.
ATIVIDADES = {
    "ADL": "Avaliação de densidade larvária",
    "VI_ROTINA": "Visita a imóveis · rotina",
    "VI_PENDENCIA": "Visita a imóveis · pendência",
    "CC_ROTINA": "Controle de criadouro · rotina",
    "CC_PENDENCIA": "Controle de criadouro · pendência",
}
# Controle feito em cada recipiente e larvicida do tratamento focal.
CONTROLES = {"M": "Mecânico", "A": "Alternativo", "F": "Focal"}
PRODUTOS_FOCAL = {"NATULAR": "Natular", "VECTOBAC": "Vectobac"}

# Tipo de recipiente, com os grupos e a numeração da ficha de campo do SISAWEB (1 a 40).
GRUPOS_RECIPIENTE = (
    ("A", "Depósito elevado", ((1, "Ligado à rede"), (2, "Não ligado à rede"))),
    ("B", "Depósito não elevado", ((3, "Ligado à rede"), (4, "Não ligado à rede"))),
    ("C", "Móveis", ((5, "Vaso de planta na água"), (6, "Vasos de planta (diversos)"), (7, "Prato / pingadeira"),
                     (8, "Consumo animal"), (9, "Depósito p/ construção"), (10, "Depósito p/ horticultura"),
                     (11, "Piscina desmontável"), (12, "Lata, frasco, plástico utilizáveis"),
                     (13, "Garrafas retornáveis"), (14, "Balde / regador"), (15, "Bandeja geladeira / ar cond."),
                     (16, "Material de construção"), (17, "Outros"))),
    ("D", "Fixos", ((18, "Ralo interno"), (19, "Ralo externo"), (20, "Laje"), (21, "Calha"),
                    (22, "Vaso sanitário / cx. descarga"), (23, "Piscina"), (24, "Depósito p/ construção"),
                    (25, "Depósito p/ horticultura"), (26, "Consumo animal"), (27, "Outros"))),
    ("E", "Pneus", ((28, "Pneu"), (29, "Outros correlatos"))),
    ("F", "Passíveis remoção / alteração", ((30, "Lata, frasco, plástico"), (31, "Garrafa descartável"),
                                            (32, "Lona, encerado, plástico"), (33, "Entulho de construção"),
                                            (34, "Peças / sucatas"), (35, "Masseira"), (36, "Barco"),
                                            (37, "Outros"))),
    ("G", "Naturais", ((38, "Oco de árvore e bambu"), (39, "Bromélias"), (40, "Outros"))),
)
TIPOS_RECIPIENTE = {numero: (grupo, nome) for grupo, _titulo, tipos in GRUPOS_RECIPIENTE for numero, nome in tipos}


# Solicitação: problema achado em campo que outro setor precisa resolver (vira ofício).
CATEGORIAS_SOLICITACAO = {
    "LIXO_ENTULHO": "Lixo ou entulho acumulado",
    "TERRENO": "Terreno baldio sem limpeza",
    "IMOVEL_ABANDONADO": "Imóvel abandonado",
    "PISCINA": "Piscina ou caixa d'água sem cuidado",
    "PONTO_ESTRATEGICO": "Pneus, ferro-velho ou sucata",
    "AGUA_PARADA": "Água parada em via pública, bueiro ou calha",
    "VAZAMENTO": "Vazamento de água ou esgoto",
    # Animais sinantrópicos: reclamações atendidas pelo próprio setor; a foto ajuda, mas não é obrigatória.
    "ESCORPIAO": "Escorpião",
    "CARRAPATO": "Carrapato",
    "MORCEGO": "Morcego",
    "RATO": "Rato",
    "OUTRO": "Outro problema",
}
SINANTROPICOS = frozenset({"ESCORPIAO", "CARRAPATO", "MORCEGO", "RATO"})
# Sugestões para "encaminhar para"; o campo aceita qualquer setor.
DESTINOS_SOLICITACAO = ("Obras", "Meio Ambiente", "Limpeza Urbana", "Fiscalização de Posturas",
                        "Vigilância Sanitária", "Água e Esgoto", "Defesa Civil")
STATUS_SOLICITACAO = {"ABERTA": "Aberta", "ENCAMINHADA": "Encaminhada", "RESOLVIDA": "Resolvida"}


def grupos_recipiente() -> list[dict]:
    """Os tipos de recipiente no formato da tela (vai na página, então vale sem internet)."""
    return [{"g": grupo, "nome": titulo, "tipos": [[numero, nome] for numero, nome in tipos]}
            for grupo, titulo, tipos in GRUPOS_RECIPIENTE]

_UUID = re.compile(r"[A-Za-z0-9-]{8,64}")
_IMOVEL = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
_CELULA = 0.003          # ~300 m: grade para achar o quarteirão de um ponto sem testar os 946
_PASSO_NOME_M = 70.0     # um ponto para o nome da rua a cada tanto, ao longo do eixo
_PASSO_RODOVIA_M = 240.0  # rodovia é comprida e vista de longe: basta um nome a cada quadra grande
# Vias principais primeiro: quando os nomes disputam espaço na tela, elas ganham.
_ORDEM_DAS_VIAS = ("motorway", "trunk", "primary", "secondary", "tertiary")
LIMITE_NOMES_MORADORES = 5000  # imóveis por pedido de nomes (período inteiro impresso de uma vez)
_TOLERANCIA_M = 30.0     # ponto na calçada, logo fora do polígono, ainda é do quarteirão ao lado

_lock = threading.Lock()
_memo: dict = {}
_VALIDADE_S = 600
_CONFERIR_S = 30         # de quanto em quanto tempo olhar se o atlas mudou


# ---------------------------------------------------------------------------
# Base: quarteirões e imóveis
# ---------------------------------------------------------------------------

def _enderecos() -> list:
    """Endereços com número do atlas (CNEFE com as correções da equipe). Sem banco, lista vazia."""
    from services.entomologia_service import consultar_sem_interromper

    def consulta():
        from services import entomologia_atlas_editor as editor
        return [feature for layer in editor.layers(False).values()
                if layer.get("origin", {}).get("type") == "cnefe" for feature in layer["features"]]

    return consultar_sem_interromper(consulta, []) or []


def _assinatura():
    try:
        from services import entomologia_atlas_artefatos as artefatos
        return artefatos.versao_atual()
    except Exception:  # noqa: BLE001 - sem artefatos, a base vale por tempo
        return None


def _assinatura_campo():
    """Muda quando um imóvel é acrescentado (ou retirado) em campo: a base é refeita."""
    from services.entomologia_service import consultar_sem_interromper

    def consulta():
        from sqlalchemy import func
        from extensions import db
        from models.entomologia import EntomologiaImovelCampo as C, EntomologiaImovelCampoEvento as E
        total, maior, retirados = db.session.query(func.count(C.id), func.max(C.id),
                                                   func.count(C.removido_em)).one()
        # Local ajustado, exclusão e restauração também refazem a base.
        eventos = db.session.query(func.max(E.id)).scalar()
        return f"{total}-{maior or 0}-{retirados}-{eventos or 0}"

    return consultar_sem_interromper(consulta, "")


def _imoveis_campo() -> list:
    from services.entomologia_service import consultar_sem_interromper

    def consulta():
        from models.entomologia import EntomologiaImovelCampo as C
        return [(c.imovel, c.bloco, c.logradouro, c.numero, c.complemento or "", c.longitude, c.latitude)
                for c in C.query.filter(C.removido_em.is_(None)).order_by(C.id).all()]

    return consultar_sem_interromper(consulta, []) or []


def _imoveis_campo_removidos() -> list:
    from services.entomologia_service import consultar_sem_interromper

    def consulta():
        from models.entomologia import EntomologiaImovelCampo as C
        return [imovel for (imovel,) in C.query.with_entities(C.imovel).filter(C.removido_em.isnot(None)).all()]

    return consultar_sem_interromper(consulta, []) or []


def esquecer_base() -> None:
    with _lock:
        _memo.clear()


def base() -> dict:
    """Quarteirões e imóveis prontos para o aparelho; refeita quando o atlas muda."""
    agora = time.monotonic()
    with _lock:
        pronto = _memo.get("base")
        if pronto and agora - pronto["conferido"] < _CONFERIR_S:
            return pronto["dados"]
    atlas = _assinatura()
    chave = (atlas, _assinatura_campo())
    with _lock:
        pronto = _memo.get("base")
        if pronto and pronto["chave"] == chave and (atlas is not None or agora - pronto["em"] < _VALIDADE_S):
            pronto["conferido"] = agora
            return pronto["dados"]
    dados = _montar_base()
    with _lock:
        _memo["base"] = {"chave": chave, "em": agora, "conferido": agora, "dados": dados}
        _memo.pop("indice", None)
    return dados


def indice() -> dict:
    """Consulta rápida do servidor: quarteirão por id e quantos imóveis cada um tem."""
    dados = base()
    with _lock:
        pronto = _memo.get("indice")
        if pronto and pronto["versao"] == dados["versao"]:
            return pronto
    casas = Counter(imovel[6] for imovel in dados["imoveis"])
    pronto = {"versao": dados["versao"],
              "blocos": {bloco["id"]: bloco for bloco in dados["blocos"]},
              "casas": {bloco["id"]: casas.get(posicao, 0) for posicao, bloco in enumerate(dados["blocos"])}}
    with _lock:
        _memo["indice"] = pronto
    return pronto


def _complemento(propriedades: dict) -> str:
    # "Rua Um, 10 · Apartamento 2 · Centro": o meio é o complemento.
    partes = str(propriedades.get("address") or "").split(" · ")
    return " · ".join(partes[1:-1]).strip()[:60] if len(partes) > 2 else ""


def _distancia_m(x: float, y: float, anel: list) -> float:
    """Menor distância, em metros, do ponto às arestas do anel."""
    escala_x = 111_320.0 * math.cos(math.radians(y))
    menor = float("inf")
    for (ax, ay), (bx, by) in zip(anel, anel[1:]):
        px, py = (x - ax) * escala_x, (y - ay) * 110_540.0
        dx, dy = (bx - ax) * escala_x, (by - ay) * 110_540.0
        comprimento = dx * dx + dy * dy
        t = 0.0 if not comprimento else max(0.0, min(1.0, (px * dx + py * dy) / comprimento))
        menor = min(menor, math.hypot(px - t * dx, py - t * dy))
    return menor


def nome_de_rua(nome: object) -> str:
    """O nome como aparece na lista de casas: "Rua Vinte e Seis" vira "Rua 26"."""
    from services.entomologia_cnefe import street_number

    nome = " ".join(str(nome or "").split())
    tipo, _, resto = nome.partition(" ")
    if resto:
        numero = street_number(resto)
        if numero != resto:
            return f"{tipo} {numero}"
    return nome


def _vias() -> dict:
    """Onde escrever o nome de cada rua no mapa em branco.

    Sai dos eixos de rua do atlas (OpenStreetMap, ``atlas-referencias/lugares.json``),
    que fazem parte do projeto: vale também sem internet. Cada ponto leva o
    ângulo do trecho, já pronto para girar o texto na tela e sempre legível
    (nunca de cabeça para baixo).
    """
    from services import entomologia_atlas_editor as editor
    from services.entomologia_atlas_malha import NOT_BUILT

    nomes, pontos, linhas = {}, [], []
    ruas = []
    for feature in editor.references().get("features", []):
        p, g = feature.get("properties") or {}, feature.get("geometry") or {}
        categoria = str(p.get("category") or "").lower()
        nome = nome_de_rua(p.get("name") or p.get("label"))
        if g.get("type") != "LineString" or not nome or categoria in NOT_BUILT:
            continue
        ordem = _ORDEM_DAS_VIAS.index(categoria) if categoria in _ORDEM_DAS_VIAS else len(_ORDEM_DAS_VIAS)
        ruas.append((ordem, nome, g["coordinates"]))
    for ordem, nome, linha in sorted(ruas, key=lambda rua: rua[0]):
        indice_nome = nomes.setdefault(nome, len(nomes))
        # Os eixos completos permitem identificar também uma lateral sem casas.
        linhas.append([indice_nome, [[round(x, 6), round(y, 6)] for x, y in linha]])
        passo = _PASSO_RODOVIA_M if ordem < 3 else _PASSO_NOME_M
        trechos, total = [], 0.0
        for (ax, ay), (bx, by) in zip(linha, linha[1:]):
            dx = (bx - ax) * 111_320.0 * math.cos(math.radians((ay + by) / 2))
            dy = (by - ay) * 110_540.0
            comprimento = math.hypot(dx, dy)
            if comprimento:
                trechos.append((total, comprimento, ax, ay, bx, by, dx, dy))
                total += comprimento
        if total < 25:
            continue
        alvo = min(passo / 2, total / 2)
        for inicio, comprimento, ax, ay, bx, by, dx, dy in trechos:
            while alvo <= inicio + comprimento:
                t = (alvo - inicio) / comprimento
                # Na tela o eixo y cresce para baixo: o giro em CSS é o ângulo do trecho com o sinal trocado.
                giro = -math.degrees(math.atan2(dy, dx))
                giro = giro - 180 if giro > 90 else (giro + 180 if giro < -90 else giro)
                pontos.append([round(ax + (bx - ax) * t, 6), round(ay + (by - ay) * t, 6), round(giro),
                               indice_nome])
                alvo += passo
    return {"nomes": list(nomes), "pontos": pontos, "linhas": linhas}


def _chave_natural(texto: str) -> list:
    """"Fundos 2" antes de "Fundos 10": números comparados como números."""
    return [(0, int(parte), "") if parte.isdigit() else (1, 0, parte)
            for parte in re.findall(r"\d+|\D+", str(texto or "").casefold().strip())]


def _ordem_da_volta(casas: list, cx: float, cy: float) -> list:
    """Imóveis de um quarteirão na ordem em que o agente anota o boletim.

    ``casas`` são linhas ``[id, x, y, rua, numero, complemento, posicao]``. A volta em torno do centro
    dá a sequência das ruas; dentro de cada rua os números seguem crescendo ou decrescendo conforme o
    sentido da caminhada, e frente, fundos e unidades ficam logo depois do número principal. A casa de
    esquina, que pela volta cairia no meio da outra rua, fica com a sua rua.
    """
    escala = math.cos(math.radians(cy))

    def angulo(casa):
        return math.atan2(casa[2] - cy, (casa[1] - cx) * escala)

    def numero(casa):
        achado = re.match(r"\s*(\d+)", str(casa[4] or ""))
        return int(achado.group(1)) if achado else None

    volta = sorted(casas, key=lambda casa: (-angulo(casa), casa[4], casa[0]))
    por_rua: dict = {}
    for casa in volta:
        por_rua.setdefault(casa[3], []).append(casa)
    grupos = []
    for lista in por_rua.values():
        sx, sy = sum(math.cos(angulo(c)) for c in lista), sum(math.sin(angulo(c)) for c in lista)
        media = math.atan2(sy, sx) if abs(sx) + abs(sy) > 1e-9 else angulo(lista[0])
        # Passo da caminhada em torno da média da rua, sem a quebra de ±π.
        passo = sorted(lista, key=lambda c: -math.remainder(angulo(c) - media, math.tau))
        numeros = [numero(c) for c in passo if numero(c) is not None]
        sentido = sum((b > a) - (b < a) for a, b in zip(numeros, numeros[1:]))
        desce = sentido < 0
        ordenadas = sorted(lista, key=lambda c: (
            numero(c) is None, -(numero(c) or 0) if desce else (numero(c) or 0),
            _chave_natural(c[4]), _chave_natural(c[5]), c[0]))
        grupos.append((-media, ordenadas))
    grupos.sort(key=lambda grupo: grupo[0])
    return [casa for _media, ordenadas in grupos for casa in ordenadas]


def _montar_base() -> dict:
    from services.entomologia_cnefe import inside
    from services.entomologia_service import load_field_territory

    blocos, grade = [], defaultdict(list)
    for feature in load_field_territory()["features"]:
        p, g = feature["properties"], feature["geometry"]
        poligonos = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        poligonos = [[[[round(x, 6), round(y, 6)] for x, y in anel] for anel in poligono] for poligono in poligonos]
        xs = [x for poligono in poligonos for x, _y in poligono[0]]
        ys = [y for poligono in poligonos for _x, y in poligono[0]]
        if not xs:
            continue
        rotulo = p.get("label") or [sum(xs) / len(xs), sum(ys) / len(ys)]
        posicao = len(blocos)
        blocos.append({"id": str(p["source_id"]), "n": str(p["block"]), "s": str(p["sector"]),
                       "d": str(p.get("district") or ""), "c": [round(rotulo[0], 6), round(rotulo[1], 6)],
                       "g": poligonos})
        margem = _CELULA / 8
        for cx in range(int((min(xs) - margem) // _CELULA), int((max(xs) + margem) // _CELULA) + 1):
            for cy in range(int((min(ys) - margem) // _CELULA), int((max(ys) + margem) // _CELULA) + 1):
                grade[(cx, cy)].append(posicao)

    def bloco_do_ponto(x: float, y: float):
        candidatos = grade.get((int(x // _CELULA), int(y // _CELULA)), ())
        for posicao in candidatos:
            if inside([x, y], {"type": "MultiPolygon", "coordinates": blocos[posicao]["g"]}):
                return posicao
        perto = [(min(_distancia_m(x, y, poligono[0]) for poligono in blocos[posicao]["g"]), posicao)
                 for posicao in candidatos]
        distancia, posicao = min(perto, default=(float("inf"), None))
        return posicao if distancia <= _TOLERANCIA_M else None

    utilizaveis = []
    for feature in _enderecos():
        g, p = feature.get("geometry"), feature.get("properties") or {}
        numero = str(p.get("house_number") or "").strip()
        if not g or g.get("type") != "Point" or not numero:
            continue
        utilizaveis.append((feature, p, numero, float(g["coordinates"][0]), float(g["coordinates"][1])))
    repetidos = Counter(str(p.get("cnefe_id") or "") for _f, p, _n, _x, _y in utilizaveis)

    posicao_do_bloco = {bloco["id"]: posicao for posicao, bloco in enumerate(blocos)}
    # Casa da base que a equipe arrastou para o lugar (e o quarteirão) certo: vale o ajuste de campo.
    ajustes = _ajustes_oficiais()
    ruas, por_bloco, vistos, usados, fora = {}, defaultdict(list), set(), set(), 0
    for feature, p, numero, x, y in utilizaveis:
        rua = " ".join(str(p.get("street") or "").split()) or "Logradouro não informado"
        complemento = _complemento(p)
        chave = (rua, numero, complemento, round(x, 6), round(y, 6))
        if chave in vistos:
            continue
        vistos.add(chave)
        # O id precisa ser o mesmo a cada montagem: as visitas apontam para ele.
        cnefe = str(p.get("cnefe_id") or "")
        identificador = cnefe if cnefe and repetidos[cnefe] == 1 else str(feature.get("id") or "").removeprefix("cnefe-")
        if not identificador or not _IMOVEL.fullmatch(identificador):
            identificador = hashlib.sha1(repr(chave).encode()).hexdigest()[:16]
        if identificador in usados:
            identificador = identificador[:60] + "." + hashlib.sha1(repr(chave).encode()).hexdigest()[:8]
        ajuste = ajustes.get(identificador)
        if ajuste and ajuste[2] in posicao_do_bloco:
            y, x, posicao = ajuste[0], ajuste[1], posicao_do_bloco[ajuste[2]]
        else:
            posicao = bloco_do_ponto(x, y)
        if posicao is None:
            fora += 1
            continue
        usados.add(identificador)
        por_bloco[posicao].append([identificador, round(x, 6), round(y, 6),
                                   ruas.setdefault(rua, len(ruas)), numero[:20], complemento, posicao])

    # Imóveis que faltavam na base oficial e a equipe acrescentou em campo: fazem parte do mapa daí em diante.
    for identificador, bloco_id, rua, numero, complemento, x, y in _imoveis_campo():
        posicao = posicao_do_bloco.get(bloco_id)
        if posicao is None or identificador in usados:
            continue
        usados.add(identificador)
        por_bloco[posicao].append([identificador, round(x, 6), round(y, 6), ruas.setdefault(rua, len(ruas)),
                                   str(numero)[:20], complemento[:60], posicao])

    # Na ordem da volta no quarteirão, como no boletim de papel: rua por rua, números na sequência da caminhada.
    imoveis = []
    for posicao in sorted(por_bloco):
        imoveis.extend(_ordem_da_volta(por_bloco[posicao], *blocos[posicao]["c"]))

    dados = {"blocos": blocos, "ruas": list(ruas), "imoveis": imoveis, "sem_quarteirao": fora,
             "janela_dias": JANELA_DIAS, "vias": _vias(),
             # Imóveis acrescentados e depois excluídos: as visitas antigas não os trazem de volta ao mapa.
             "removidos": sorted(_imoveis_campo_removidos())}
    dados["versao"] = hashlib.sha1(json.dumps(dados, ensure_ascii=False, sort_keys=True,
                                              separators=(",", ":")).encode()).hexdigest()[:16]
    return dados


# ---------------------------------------------------------------------------
# Estado: plano e visitas, para o mapa ao vivo
# ---------------------------------------------------------------------------

def _inicio_do_dia(dia: date) -> datetime:
    return datetime(dia.year, dia.month, dia.day, tzinfo=FUSO)


def _iso(momento) -> str | None:
    if momento is None:
        return None
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=ZoneInfo("UTC"))
    return momento.astimezone(FUSO).isoformat(timespec="seconds")


def plano_dict(plano) -> dict:
    return {"id": plano.id, "b": plano.bloco, "d": plano.data.isoformat(), "ri": plano.responsavel_id,
            "r": plano.responsavel or "", "c": _iso(plano.concluido_em), "cp": plano.concluido_por or "",
            "v": _iso(plano.atualizado_em), "pt": plano.parte or "", "at": plano.atividade or "",
            "cr": plano.criado_por or "", "ce": _iso(plano.criado_em)}


def visita_dict(visita) -> dict:
    return {
        "i": visita.id, "u": visita.uuid_local, "b": visita.bloco, "m": visita.imovel, "s": visita.situacao,
        "l": int(bool(visita.larvas_encontradas)), "d": visita.data_visita.isoformat(),
        "h": _iso(visita.horario_visita or visita.recebido_em), "ai": visita.agente_id, "a": visita.agente or "",
        "re": visita.recipientes_existentes or 0, "ra": visita.recipientes_agua or 0,
        "rl": visita.recipientes_larva or 0, "t": visita.tubitos or 0,
        "cm": int(bool(visita.controle_mecanico)), "ca": int(bool(visita.controle_alternativo)),
        "tf": int(bool(visita.tratamento_focal)), "rc": int(bool(visita.recuperacao)),
        "o": visita.observacao or "", "lg": visita.logradouro or "", "n": visita.numero or "",
        "cp": visita.complemento or "", "la": visita.latitude, "lo": visita.longitude,
        "rt": recipientes_da_visita(visita), "fp": visita.focal_produto or "", "at": visita.atividade or "",
    }


def recipientes_da_visita(visita) -> list[dict]:
    try:
        lista = json.loads(getattr(visita, "recipientes_json", None) or "[]")
    except ValueError:
        return []
    return lista if isinstance(lista, list) else []


def estado(hoje: date, desde: int = 0, revisao: int | None = None) -> dict:
    """Plano em aberto ou recente e as visitas da janela.

    Sem ``desde``, vai a visita mais recente de cada imóvel (o que colore o
    mapa). Com ``desde``, só o que chegou depois: é o que mantém as telas ao vivo.
    """
    from sqlalchemy import and_, case, func, or_
    from extensions import db
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q, EntomologiaVisitaDomiciliar as V

    # O cursor de inserções não detecta exclusões. A contagem só aumenta, mesmo
    # quando duas exclusões em quarteirões diferentes são confirmadas em paralelo.
    atual, cursor = db.session.query(func.count(V.excluido_em), func.max(V.id)).one()
    if revisao is not None and revisao != atual:
        desde = 0
    inicio = hoje - timedelta(days=JANELA_DIAS)
    recente = hoje - timedelta(days=RECENTE_DIAS)
    # O atrasado concluído nesta semana também vai: vale quando foi concluído, não só a data em que estava.
    planos = (Q.query.filter(or_(and_(Q.concluido_em.is_(None), _nao_superado()),
                                 and_(Q.concluido_em.isnot(None),
                                      or_(Q.data >= recente, Q.concluido_em >= _inicio_do_dia(recente)))))
              .order_by(Q.data, Q.id).all())
    # Dividido com uma parte em aberto: a outra vai junto, por mais antiga que seja a conclusão dela.
    # Sem ela, a tela não sabia que falta só uma parte e a conferência ao salvar nunca batia.
    metades = {(p.bloco, p.data) for p in planos if p.concluido_em is None and p.parte}
    if metades:
        mostrados = {p.id for p in planos}
        planos += [p for p in Q.query.filter(Q.bloco.in_({bloco for bloco, _dia in metades}),
                                             Q.concluido_em.isnot(None), Q.parte != "").all()
                   if (p.bloco, p.data) in metades and p.id not in mostrados]
        planos.sort(key=lambda p: (p.data, p.id))
    andamento = _andamento_dos_planos({p.bloco for p in planos if p.concluido_em is None})
    na_janela = V.query.filter(V.excluido_em.is_(None), V.data_visita >= inicio)
    if desde:
        visitas = na_janela.filter(V.id > desde).order_by(V.id).limit(5000).all()
    else:
        # A última visita de cada imóvel é escolhida no banco: carregar todas as da janela (60 dias) a cada
        # abertura da tela pesaria na memória do servidor e no prazo de 30 s do Heroku com o volume crescendo.
        ultimas = (db.session.query(func.max(V.id))
                   .filter(V.excluido_em.is_(None), V.data_visita >= inicio).group_by(V.imovel))
        visitas = V.query.filter(V.id.in_(ultimas.scalar_subquery())).order_by(V.id).all()
    hoje_sim = case((V.data_visita == hoje, 1), else_=0)
    agentes = {}
    for agente_id, nome, total, do_dia, recuperadas, ultima in (
            db.session.query(V.agente_id, func.max(V.agente), func.count(V.id), func.sum(hoje_sim),
                             func.sum(case((V.recuperacao.is_(True), 1), else_=0)), func.max(V.horario_visita))
            .filter(V.excluido_em.is_(None)).group_by(V.agente_id).all()):
        agentes[agente_id] = {"id": agente_id, "nome": nome or "", "visitas": int(total or 0),
                              "hoje": int(do_dia or 0), "recuperadas": int(recuperadas or 0),
                              "ultima": _iso(ultima), "quarteiroes": 0, "quarteiroes_hoje": 0}
    concluido_hoje = case((Q.concluido_em >= _inicio_do_dia(hoje), 1), else_=0)
    for agente_id, nome, total, do_dia in (
            db.session.query(Q.concluido_por_id, func.max(Q.concluido_por), func.count(Q.id), func.sum(concluido_hoje))
            .filter(Q.concluido_em.isnot(None)).group_by(Q.concluido_por_id).all()):
        linha = agentes.setdefault(agente_id, {"id": agente_id, "nome": nome or "", "visitas": 0, "hoje": 0,
                                               "recuperadas": 0, "ultima": None})
        linha["quarteiroes"], linha["quarteiroes_hoje"] = int(total or 0), int(do_dia or 0)
    return {"hoje": hoje.isoformat(), "agora": _iso(datetime.now(FUSO)), "cursor": int(cursor or 0), "revisao": atual,
            "parcial": bool(desde), "planos": [{**plano_dict(p), **_situacao_do_plano(p, andamento)} for p in planos],
            "visitas": [visita_dict(v) for v in visitas],
            "agentes": sorted(agentes.values(), key=lambda a: (-a["hoje"], -a["visitas"], a["nome"]))}


def historico(imovel: str, limite: int = HISTORICO_LIMITE) -> dict:
    """Todas as visitas de um imóvel, da mais recente para a mais antiga, sem a janela do mapa."""
    from models.entomologia import EntomologiaVisitaDomiciliar as V

    visitas = (V.query.filter(V.imovel == imovel, V.excluido_em.is_(None))
               .order_by(V.data_visita.desc(), V.id.desc())
               .limit(limite + 1).all())
    return {"imovel": imovel, "visitas": [visita_dict(v) for v in visitas[:limite]], "mais": len(visitas) > limite}


def registros_para_exclusao(bloco_id: str, dia: date | None = None):
    """Reúne visitas e linhas de agenda por data do registro, inclusive as antigas."""
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q, EntomologiaVisitaDomiciliar as V

    if bloco_id not in indice()["blocos"]:
        raise ValueError("Quarteirão inválido.")
    planos = Q.query.filter(Q.bloco == bloco_id).order_by(Q.id)
    visitas = V.query.filter(V.bloco == bloco_id, V.excluido_em.is_(None)).order_by(V.id)
    if dia is not None:
        planos = planos.filter(Q.data == dia).with_for_update()
        visitas = visitas.filter(V.data_visita == dia).with_for_update()

    por_dia = defaultdict(lambda: ([], []))
    for plano in planos.all():
        por_dia[plano.data][0].append(plano)
    for visita in visitas.all():
        por_dia[visita.data_visita][1].append(visita)
    return por_dia


def resumo_para_exclusao(dia: date, planos: list, visitas: list) -> dict:
    assinatura = json.dumps({
        "planos": [(plano.id, _iso(plano.atualizado_em)) for plano in planos],
        "visitas": [visita.uuid_local for visita in visitas],
    })
    return {
        "data": dia.isoformat(), "planos": len(planos), "visitas": len(visitas),
        "equipe": sorted({nome for nome in (
            [v.agente for v in visitas] + [p.responsavel for p in planos]
        ) if nome}),
        "conferencia": hashlib.sha256(assinatura.encode()).hexdigest(),
    }


def excluir_registros_de_teste(bloco_id: str, dia: date, conferencia: str) -> dict:
    from extensions import db

    planos, visitas = registros_para_exclusao(bloco_id, dia)[dia]
    resumo = resumo_para_exclusao(dia, planos, visitas)
    if not (planos or visitas) or resumo["conferencia"] != conferencia:
        raise ConflitoPlano("Os registros mudaram. Abra novamente a lista e confira a data.")
    for plano in planos:
        db.session.delete(plano)
    momento = datetime.now(FUSO)
    for visita in visitas:
        visita.excluido_em = momento
    return resumo


def equipe(usuario=None) -> list[dict]:
    """Quem pode receber quarteirões: a equipe "Combate à dengue" e quem está planejando."""
    from services.entomologia_acesso import membros_ativos
    from services.entomologia_service import consultar_sem_interromper

    pessoas = {}
    for membro in consultar_sem_interromper(membros_ativos, []) or []:
        pessoas[membro.user_id] = nome_da_conta(membro.user)
    if getattr(usuario, "is_authenticated", False):
        pessoas.setdefault(usuario.id, nome_da_conta(usuario))
    return sorted(({"id": chave, "nome": nome} for chave, nome in pessoas.items()), key=lambda p: p["nome"].lower())


def nome_da_conta(user) -> str:
    return str(getattr(user, "name", "") or getattr(user, "email", "") or "").strip()[:160]


# ---------------------------------------------------------------------------
# Plano do dia (escritório)
# ---------------------------------------------------------------------------

def _data(valor, hoje: date) -> date:
    try:
        return date.fromisoformat(str(valor)[:10]) if valor else hoje
    except ValueError as exc:
        raise ValueError("Data inválida.") from exc


def _blocos_validos(blocos) -> list[dict]:
    conhecidos = indice()["blocos"]
    if not isinstance(blocos, list) or not blocos:
        raise ValueError("Informe ao menos um quarteirão.")
    if len(blocos) > 400:
        raise ValueError("Quarteirões demais de uma vez.")
    validos = [conhecidos[str(bloco)] for bloco in dict.fromkeys(blocos) if str(bloco) in conhecidos]
    if not validos:
        raise ValueError("Quarteirão desconhecido.")
    return validos


class ConflitoPlano(ValueError):
    pass


def _linhas_do_dia(bloco_id: str, dia: date, travar: bool = False) -> list:
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q
    consulta = Q.query.filter_by(bloco=bloco_id, data=dia).order_by(Q.id)
    return (consulta.with_for_update() if travar else consulta).all()


def _atividade(valor):
    """Atividade escolhida no escritório; vazio ou desconhecido vira ``None``."""
    valor = str(valor or "").strip().upper()
    return valor if valor in ATIVIDADES else None


def conferir_plano(blocos, dia, esperado):
    """Valida a fotografia apresentada na tela antes de alterar o lote inteiro.

    A fotografia traz uma entrada por linha do plano (duas quando o quarteirão está
    dividido em L) e uma entrada só com ``b`` para quarteirão livre no dia.
    """
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q
    ids = {b['id'] for b in _blocos_validos(blocos)}
    if not isinstance(esperado, list) or any(not isinstance(p, dict) or not isinstance(p.get('b'), str) for p in esperado):
        raise ValueError('Conferência do plano inválida.')
    if {p.get('b') for p in esperado} != ids:
        raise ValueError('Conferência incompleta do plano.')
    atuais = defaultdict(set)
    for linha in Q.query.filter(Q.bloco.in_(ids), Q.data == dia).with_for_update().all():
        p = plano_dict(linha)
        atuais[linha.bloco].add((p['pt'], p['id'], p['ri'], p['c'], p['v']))
    vistos = defaultdict(set)
    for previa in esperado:
        if previa.get('id') is not None:
            vistos[previa['b']].add((previa.get('pt') or '', previa.get('id'), previa.get('ri'), previa.get('c'),
                                     previa.get('v')))
    if any(vistos.get(b, set()) != atuais.get(b, set()) for b in ids):
        raise ConflitoPlano('O plano mudou em outro aparelho. Confira a agenda atualizada e aplique novamente.')


def _nao_superado():
    """Filtro: em aberto que ninguém vai mais fazer, porque o quarteirão já foi concluído numa data posterior.

    Sem isto, concluir a data mais nova fazia a antiga, esquecida, reaparecer como se faltasse trabalhar.
    """
    from sqlalchemy.orm import aliased
    from extensions import db
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q

    posterior = aliased(Q)
    return ~db.session.query(posterior.id).filter(
        posterior.bloco == Q.bloco, posterior.concluido_em.isnot(None), posterior.data > Q.data).exists()


def _andamento_dos_planos(blocos) -> dict:
    """O que já foi feito em cada agendamento: ``{(bloco, data): {"visitas": n, "quem": {ids}}}``.

    Cada visita conta para a data de plano mais recente até ela, sem vazar para a data seguinte. Visita
    em endereço acrescentado e depois excluído não conta como trabalho começado (senão um teste apagado
    prende o quarteirão na agenda), mas entra em ``quem``, que diz se foi o registro que abriu o plano.
    """
    from sqlalchemy import func
    from extensions import db
    from models.entomologia import (EntomologiaImovelCampo as C, EntomologiaQuarteiraoTrabalho as Q,
                                    EntomologiaVisitaDomiciliar as V)

    blocos = set(blocos)
    if not blocos:
        return {}
    datas = defaultdict(list)
    for bloco, data in db.session.query(Q.bloco, Q.data).filter(Q.bloco.in_(blocos)).distinct().order_by(Q.data):
        datas[bloco].append(data)
    excluidos = {imovel for (imovel,) in db.session.query(C.imovel).filter(C.bloco.in_(blocos),
                                                                           C.removido_em.isnot(None))}
    feito = {(bloco, data): {"visitas": 0, "quem": set()} for bloco, lista in datas.items() for data in lista}
    primeira = min(lista[0] for lista in datas.values()) if datas else None
    if primeira is None:
        return feito
    for bloco, dia, imovel, agente, total in (
            db.session.query(V.bloco, V.data_visita, V.imovel, V.agente_id, func.count(V.id))
            .filter(V.excluido_em.is_(None), V.bloco.in_(blocos), V.data_visita >= primeira)
            .group_by(V.bloco, V.data_visita, V.imovel, V.agente_id)):
        plano = max((data for data in datas[bloco] if data <= dia), default=None)
        if plano is None:
            continue
        conta = feito[(bloco, plano)]
        if imovel not in excluidos:
            conta["visitas"] += total
        if dia == plano:
            conta["quem"].add(agente)
    return feito


def _situacao_do_plano(plano, andamento: dict) -> dict:
    """``nv``: visitas que valem; ``au``: ninguém agendou, foi um registro em campo que abriu o plano."""
    feito = andamento.get((plano.bloco, plano.data), {"visitas": 0, "quem": set()})
    em_campo = (not plano.atividade and plano.responsavel_id is not None and plano.criado_por == plano.responsavel
                and plano.responsavel_id in feito["quem"])
    return {"nv": feito["visitas"], "au": int(em_campo)}


def _comecou(bloco_id: str, dia: date) -> bool:
    return bool(_andamento_dos_planos({bloco_id}).get((bloco_id, dia), {}).get("visitas"))


def conferir_agendamento(itens, dia: date, hoje: date, conferencia) -> None:
    """Confere, dia a dia, tudo o que o lote vai ler ou mudar (a data de origem e a de destino de cada um)."""
    if not isinstance(itens, list) or any(not isinstance(item, dict) for item in itens):
        raise ValueError("Agendamento inválido.")
    if not isinstance(conferencia, list) or any(
            not isinstance(c, dict) or not c.get("dia") or not isinstance(c.get("linhas"), list)
            or any(not isinstance(p, dict) or not isinstance(p.get("b"), str) for p in c["linhas"])
            for c in conferencia):
        raise ValueError("Conferência do plano inválida.")
    conferidos = set()
    for c in conferencia:
        do_dia = _data(c["dia"], hoje)
        conferir_plano([p["b"] for p in c["linhas"]], do_dia, c["linhas"])
        conferidos.update((p["b"], do_dia) for p in c["linhas"])
    for item in itens:
        precisa = {(str(item.get("b")), dia)}
        if item.get("de"):
            precisa.add((str(item.get("b")), _data(item["de"], hoje)))
        if not precisa <= conferidos:
            raise ValueError("Conferência incompleta do plano.")


def agendar(itens, dia: date, hoje: date, responsavel, por: str, atividade=None, manter_responsavel=False) -> int:
    """Cria e muda agendamentos de uma vez: ou o lote inteiro vale, ou nada muda.

    ``itens``: ``[{"b": quarteirão, "de": data atual}]``; sem ``de``, é um agendamento novo. Com ``de``
    igual a ``dia``, muda só o trabalhador e a atividade, o que vale também para o atrasado e para o que
    já começou. A data de quem já começou não muda, para não perder a contagem do que foi feito. O
    quarteirão dividido em L muda de data e de atividade com as duas metades e os mesmos trabalhadores.
    Com uma das partes concluída, dá para trocar o trabalhador e a atividade só da que falta.
    """
    from extensions import db
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q

    if not isinstance(itens, list) or not itens or any(not isinstance(item, dict) for item in itens):
        raise ValueError("Informe ao menos um quarteirão.")
    ids = [str(item.get("b")) for item in itens]
    if len(set(ids)) != len(ids):
        raise ValueError("Cada quarteirão só pode aparecer uma vez por agendamento.")
    blocos = {bloco["id"]: bloco for bloco in _blocos_validos(ids)}
    if len(blocos) != len(ids):
        raise ValueError("Quarteirão desconhecido.")
    atividade = _atividade(atividade)
    mudancas = []
    for item, bloco_id in zip(itens, ids):
        bloco = blocos[bloco_id]
        nome = f"O quarteirão {bloco['n']}"
        de = _data(item["de"], hoje) if item.get("de") else None
        destino = _linhas_do_dia(bloco_id, dia, travar=True)
        origem = destino if de == dia else (_linhas_do_dia(bloco_id, de, travar=True) if de else [])
        if de and not origem:
            raise ConflitoPlano("A agenda mudou em outro aparelho. Confira e salve de novo.")
        abertas = [linha for linha in origem if linha.concluido_em is None]
        so_a_que_falta = de == dia and len(origem) > 1 and len(abertas) == 1
        if not so_a_que_falta and any(linha.concluido_em is not None for linha in origem + destino):
            raise ValueError(f"{nome} já foi concluído nessa data, no todo ou em parte.")
        if de != dia:
            if not hoje <= dia <= hoje + timedelta(days=60):
                raise ValueError("Escolha uma data entre hoje e 60 dias à frente.")
            if de and _comecou(bloco_id, de):
                raise ValueError(f"{nome} já começou: a data não muda, para não perder o que foi feito.")
            if de and destino:
                raise ConflitoPlano(f"{nome} já tem outro agendamento nessa data. Confira a agenda.")
        mudancas.append((bloco, abertas if so_a_que_falta else origem or destino, so_a_que_falta))
    for bloco, linhas, so_a_que_falta in mudancas:
        novo = not linhas
        if novo:
            linhas = [Q(bloco=bloco["id"], setor=bloco["s"], quarteirao=bloco["n"], data=dia, criado_por=por, parte="")]
            db.session.add(linhas[0])
        for linha in linhas:
            linha.data = dia
            if atividade:
                linha.atividade = atividade
        inteiro = len(linhas) == 1 and not linhas[0].parte
        if (inteiro or so_a_que_falta) and (novo or not manter_responsavel):
            linhas[0].responsavel_id = getattr(responsavel, "id", None)
            linhas[0].responsavel = nome_da_conta(responsavel) or None
    return len(mudancas)


def reagendar(blocos, origem, destino, hoje, responsavel):
    """Move o lote sem apagar serviço realizado nem sobrescrever o destino.

    Quarteirão dividido em L muda de dia com as duas metades e os mesmos responsáveis.
    """
    if destino < hoje or destino > hoje + timedelta(days=60) or origem == destino:
        raise ValueError('Escolha uma nova data entre hoje e 60 dias à frente.')
    grupos = []
    for bloco in _blocos_validos(blocos):
        linhas = _linhas_do_dia(bloco['id'], origem, travar=True)
        if (not linhas or any(linha.concluido_em for linha in linhas)
                or _comecou(bloco['id'], origem)):
            raise ValueError('Só é possível reagendar quarteirões que ainda não começaram.')
        if _linhas_do_dia(bloco['id'], destino):
            raise ConflitoPlano('Já existe um plano para esse quarteirão na data de destino. Confira a agenda.')
        grupos.append(linhas)
    for linhas in grupos:
        for linha in linhas:
            linha.data = destino
            if len(linhas) == 1:
                linha.responsavel_id = getattr(responsavel, 'id', None)
                linha.responsavel = nome_da_conta(responsavel) or None
    return len(grupos)


def planejar(blocos, dia: date, hoje: date, responsavel, por: str, atividade=None) -> int:
    """Põe os quarteirões no plano do dia (ou troca o responsável dos que já estão).

    Quarteirão dividido em L volta a ser inteiro, do responsável escolhido.
    """
    from extensions import db
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q

    if dia < hoje or dia > hoje + timedelta(days=60):
        raise ValueError("O plano vale de hoje até 60 dias à frente.")
    atividade = _atividade(atividade)
    feitos = 0
    for bloco in _blocos_validos(blocos):
        linhas = _linhas_do_dia(bloco["id"], dia)
        if any(linha.concluido_em is not None for linha in linhas):
            continue
        if not linhas:
            linha = Q(bloco=bloco["id"], setor=bloco["s"], quarteirao=bloco["n"], data=dia, criado_por=por, parte="")
            db.session.add(linha)
        else:
            linha = linhas[0]
            for sobra in linhas[1:]:
                db.session.delete(sobra)
            linha.parte = ""
        linha.responsavel_id = getattr(responsavel, "id", None)
        linha.responsavel = nome_da_conta(responsavel) or None
        if atividade:
            linha.atividade = atividade
        feitos += 1
    return feitos


def dividir(bloco_id, dia: date, hoje: date, divisao, por: str, atividade=None) -> int:
    """Divide o quarteirão do dia em dois Ls opostos, um para cada pessoa.

    ``divisao``: ``[(parte, responsavel), (parte_oposta, responsavel)]``. Reaproveita
    as linhas que já existem (a atividade escolhida continua) e não mexe em parte concluída.
    Na divisão direta de um quarteirão livre, usa a atividade recebida do planejamento.
    """
    from extensions import db
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q

    if dia < hoje or dia > hoje + timedelta(days=60):
        raise ValueError("O plano vale de hoje até 60 dias à frente.")
    if (not isinstance(divisao, list) or len(divisao) != 2
            or divisao[0][0] not in PARTES or PARTES[divisao[0][0]] != divisao[1][0]):
        raise ValueError("Divida o quarteirão em dois Ls opostos (NE e SO, ou NO e SE).")
    (bloco,) = _blocos_validos([bloco_id])
    linhas = _linhas_do_dia(bloco["id"], dia)
    if any(linha.concluido_em is not None for linha in linhas):
        raise ValueError("Parte deste quarteirão já foi concluída. Reabra antes de dividir de novo.")
    atividade = next((linha.atividade for linha in linhas if linha.atividade), None) or _atividade(atividade)
    por_parte = {linha.parte: linha for linha in linhas}
    livres = [linha for linha in linhas if linha.parte not in {parte for parte, _r in divisao}]
    for parte, responsavel in divisao:
        linha = por_parte.get(parte) or (livres.pop(0) if livres else None)
        if linha is None:
            linha = Q(bloco=bloco["id"], setor=bloco["s"], quarteirao=bloco["n"], data=dia, criado_por=por,
                      atividade=atividade)
            db.session.add(linha)
        linha.parte = parte
        linha.responsavel_id = getattr(responsavel, "id", None)
        linha.responsavel = nome_da_conta(responsavel) or None
    for sobra in livres:
        db.session.delete(sobra)
    return 1


def unir(bloco_id, dia: date, responsavel) -> int:
    """Desfaz a divisão em L: o quarteirão volta a ser inteiro, do responsável escolhido."""
    from extensions import db

    (bloco,) = _blocos_validos([bloco_id])
    linhas = _linhas_do_dia(bloco["id"], dia)
    if len(linhas) < 2 and not any(linha.parte for linha in linhas):
        return 0
    if any(linha.concluido_em is not None for linha in linhas):
        raise ValueError("Parte deste quarteirão já foi concluída. Reabra antes de juntar as partes.")
    escolhida = next((linha for linha in linhas if linha.responsavel_id == getattr(responsavel, "id", None)), linhas[0])
    for sobra in linhas:
        if sobra is not escolhida:
            db.session.delete(sobra)
    escolhida.parte = ""
    escolhida.responsavel_id = getattr(responsavel, "id", None)
    escolhida.responsavel = nome_da_conta(responsavel) or None
    return 1


def desplanejar(blocos, dia: date) -> int:
    """Tira do plano o que ainda não começou; quarteirão com visita que vale fica."""
    from extensions import db

    feitos = 0
    for bloco in _blocos_validos(blocos):
        linhas = _linhas_do_dia(bloco["id"], dia)
        if not linhas or any(linha.concluido_em is not None for linha in linhas):
            continue
        if _comecou(bloco["id"], dia):
            continue
        for linha in linhas:
            db.session.delete(linha)
        feitos += 1
    return feitos


def _concluido_desde(bloco_id: str, dia: date) -> bool:
    """Se alguma linha do quarteirão foi concluída nesse dia ou depois, seja qual for a data planejada."""
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q
    return Q.query.filter(Q.bloco == bloco_id, Q.concluido_em >= _inicio_do_dia(dia)).first() is not None


def _abertos(bloco_id: str, ate: date) -> list:
    """Linhas em aberto do plano mais recente do quarteirão (duas quando dividido em L)."""
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q
    linhas = (Q.query.filter(Q.bloco == bloco_id, Q.concluido_em.is_(None), Q.data <= ate, _nao_superado())
              .order_by(Q.data.desc(), Q.id).all())
    return [linha for linha in linhas if linha.data == linhas[0].data] if linhas else []


def _plano_aberto(bloco_id: str, ate: date, usuario_id=None):
    abertos = _abertos(bloco_id, ate)
    return next((linha for linha in abertos if usuario_id and linha.responsavel_id == usuario_id),
                abertos[0] if abertos else None)


def _dia_da_conclusao(valor, hoje: date) -> date:
    """Dia em que a conclusão foi feita no aparelho. Sem data (aparelho desatualizado), com data inválida, no
    futuro ou fora da janela: vale hoje, como antes."""
    try:
        dia = date.fromisoformat(str(valor)[:10]) if valor else hoje
    except ValueError:
        return hoje
    return dia if hoje - timedelta(days=JANELA_DIAS) <= dia <= hoje else hoje


def _momento_da_conclusao(dia: date, hoje: date, momento) -> datetime:
    """Quando a conclusão foi feita. A guardada sem internet traz o instante do aparelho: vale se for do mesmo
    dia e não estiver no futuro; senão, agora (hoje) ou o fim daquele dia (conclusão de um dia anterior)."""
    from datetime import timezone
    from time_utils import utcnow

    agora = utcnow()
    try:
        quando = datetime.fromisoformat(str(momento or "").replace("Z", "+00:00"))
        if quando.tzinfo is None:
            quando = quando.replace(tzinfo=FUSO)
    except ValueError:
        quando = None
    if quando is not None and quando <= agora + timedelta(minutes=5) and quando.astimezone(FUSO).date() == dia:
        return min(quando, agora).astimezone(timezone.utc)
    if dia >= hoje:
        return agora
    return datetime(dia.year, dia.month, dia.day, 23, 59, tzinfo=FUSO).astimezone(timezone.utc)


def concluir(blocos, hoje: date, usuario, dia=None, momento=None) -> int:
    """Conclui o quarteirão; dividido em L, quem tem um L conclui só o seu.

    ``dia`` e ``momento`` vêm da conclusão guardada no aparelho sem internet e enviada depois: ela fecha o plano
    daquele dia, não um agendado para depois. Sem eles (ou fora da janela), vale hoje, como antes.
    """
    from extensions import db
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q

    dia = _dia_da_conclusao(dia, hoje)
    quando = _momento_da_conclusao(dia, hoje, momento)
    feitos, nome = 0, nome_da_conta(usuario)
    for bloco in _blocos_validos(blocos):
        abertos = _abertos(bloco["id"], dia)
        if not abertos:
            if _linhas_do_dia(bloco["id"], dia) or _concluido_desde(bloco["id"], dia):
                continue            # já concluído nesse dia (ou reenvio da mesma conclusão)
            linha = Q(bloco=bloco["id"], setor=bloco["s"], quarteirao=bloco["n"], data=dia, criado_por=nome,
                      responsavel_id=usuario.id, responsavel=nome, parte="")
            db.session.add(linha)
            abertos = [linha]
        meus = [linha for linha in abertos if linha.responsavel_id == usuario.id]
        for linha in (meus if meus and len(abertos) > 1 else abertos):
            linha.concluido_em, linha.concluido_por, linha.concluido_por_id = quando, nome, usuario.id
        feitos += 1
    return feitos


def reabrir(blocos, hoje: date) -> int:
    from sqlalchemy import or_
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q

    feitos, recente = 0, hoje - timedelta(days=RECENTE_DIAS)
    for bloco in _blocos_validos(blocos):
        ultima = (Q.query.filter(Q.bloco == bloco["id"], Q.concluido_em.isnot(None),
                                 or_(Q.data >= recente, Q.concluido_em >= _inicio_do_dia(recente)))
                  .order_by(Q.data.desc(), Q.id.desc()).first())
        if ultima is None or _abertos(bloco["id"], hoje):
            continue
        for linha in _linhas_do_dia(bloco["id"], ultima.data):
            linha.concluido_em = linha.concluido_por = linha.concluido_por_id = None
        feitos += 1
    return feitos


# ---------------------------------------------------------------------------
# Visitas (rua)
# ---------------------------------------------------------------------------

def _inteiro(valor, campo: str) -> int:
    try:
        numero = int(valor or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Número inválido em {campo}.") from exc
    if not 0 <= numero <= 999:
        raise ValueError(f"{campo}: use um número de 0 a 999.")
    return numero


def _coordenada(valor, minimo: float, maximo: float):
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    return numero if math.isfinite(numero) and minimo <= numero <= maximo else None


def _produtos(valor) -> list[str]:
    """Larvicidas do focal informados (lista ou texto separado por vírgula), sem repetição."""
    itens = valor if isinstance(valor, list) else str(valor or "").split(",")
    produtos = set()
    for item in itens:
        produto = str(item or "").strip().upper()
        if not produto:
            continue
        if produto not in PRODUTOS_FOCAL:
            raise ValueError("Produto do tratamento focal inválido.")
        produtos.add(produto)
    return sorted(produtos)


def _recipientes_por_tipo(valor) -> list[dict]:
    """Recipientes anotados linha a linha: ``[{"t": 12, "e": 3, "a": 2, "l": 1, "c": "F", "p": "NATULAR"}]``.

    Cada linha tem um tipo (1 a 40) e, opcionalmente, o controle feito nela (``c``:
    M, A ou F) e, no focal, o larvicida (``p``). Linhas iguais em tipo e controle somam.
    """
    if valor in (None, ""):
        return []
    if not isinstance(valor, list) or len(valor) > 3 * len(TIPOS_RECIPIENTE):
        raise ValueError("Lista de tipos de recipiente inválida.")
    por_linha: dict = {}
    for linha in valor:
        if not isinstance(linha, dict):
            raise ValueError("Lista de tipos de recipiente inválida.")
        try:
            tipo = int(linha.get("t"))
        except (TypeError, ValueError) as exc:
            raise ValueError("Tipo de recipiente inválido.") from exc
        if tipo not in TIPOS_RECIPIENTE:
            raise ValueError("Tipo de recipiente inválido.")
        controle = str(linha.get("c") or "").strip().upper()
        if controle and controle not in CONTROLES:
            raise ValueError("Controle do recipiente inválido.")
        produto = str(linha.get("p") or "").strip().upper() if controle == "F" else ""
        if produto and produto not in PRODUTOS_FOCAL:
            raise ValueError("Produto do tratamento focal inválido.")
        larva = _inteiro(linha.get("l"), "recipientes com larva")
        agua = max(_inteiro(linha.get("a"), "recipientes com água"), larva)
        existentes = max(_inteiro(linha.get("e"), "recipientes existentes"), agua)
        soma = por_linha.setdefault((tipo, controle, produto), {"t": tipo, "e": 0, "a": 0, "l": 0})
        if controle:
            soma["c"] = controle
        if produto:
            soma["p"] = produto
        soma["e"], soma["a"], soma["l"] = (min(999, soma["e"] + existentes), min(999, soma["a"] + agua),
                                           min(999, soma["l"] + larva))
    return [por_linha[chave] for chave in sorted(por_linha) if por_linha[chave]["e"]]


def validar_visita(item, blocos: dict, hoje: date) -> dict:
    """Campos de uma visita prontos para gravar; ``ValueError`` diz o que recusar."""
    if not isinstance(item, dict):
        raise ValueError("Visita em formato inválido.")
    uuid_local = str(item.get("uuid") or "")
    if not _UUID.fullmatch(uuid_local):
        raise ValueError("Identificador da visita inválido.")
    bloco = blocos.get(str(item.get("bloco") or ""))
    if bloco is None:
        raise ValueError("Quarteirão desconhecido.")
    imovel = str(item.get("imovel") or "")
    if not _IMOVEL.fullmatch(imovel):
        raise ValueError("Imóvel inválido.")
    situacao = str(item.get("situacao") or "").upper()
    if situacao not in SITUACOES:
        raise ValueError("Situação do imóvel inválida.")
    dia = _data(item.get("data"), hoje)
    if dia > hoje + timedelta(days=1) or dia < hoje - timedelta(days=JANELA_DIAS):
        raise ValueError("Data da visita fora do período aceito.")
    horario = None
    try:
        horario = datetime.fromisoformat(str(item.get("horario") or "").replace("Z", "+00:00"))
        if horario.tzinfo is None:
            horario = horario.replace(tzinfo=FUSO)
    except ValueError:
        horario = None

    inspecionado = situacao in INSPECIONADO
    por_tipo = _recipientes_por_tipo(item.get("recipientes")) if inspecionado else []
    # O controle anotado em cada recipiente vale também para o imóvel.
    controles = {linha.get("c") for linha in por_tipo}
    mecanico = inspecionado and (bool(item.get("controle_mecanico")) or "M" in controles)
    alternativo = inspecionado and (bool(item.get("controle_alternativo")) or "A" in controles)
    focal = inspecionado and (bool(item.get("tratamento_focal")) or "F" in controles)
    produtos = sorted(set(_produtos(item.get("focal_produto")) if focal else [])
                      | {linha["p"] for linha in por_tipo if linha.get("p")})
    existentes = _inteiro(item.get("recipientes_existentes"), "recipientes existentes") if inspecionado else 0
    com_agua = _inteiro(item.get("recipientes_agua"), "recipientes com água") if inspecionado else 0
    com_larva = _inteiro(item.get("recipientes_larva"), "recipientes com larva") if inspecionado else 0
    if por_tipo:
        # Anotados por tipo, os totais do boletim são a soma dos tipos.
        existentes = min(999, sum(linha["e"] for linha in por_tipo))
        com_agua = min(999, sum(linha["a"] for linha in por_tipo))
        com_larva = min(999, sum(linha["l"] for linha in por_tipo))
    # No boletim, existentes >= com água >= com larva.
    com_agua = max(com_agua, com_larva)
    existentes = max(existentes, com_agua)
    return {
        "uuid_local": uuid_local, "bloco": bloco["id"], "setor": bloco["s"], "quarteirao": bloco["n"],
        "imovel": imovel, "situacao": situacao, "data_visita": dia, "horario_visita": horario,
        "logradouro": " ".join(str(item.get("logradouro") or "").split())[:200] or None,
        "numero": str(item.get("numero") or "").strip()[:50] or None,
        "complemento": str(item.get("complemento") or "").strip()[:80] or None,
        "latitude": _coordenada(item.get("lat"), -90, 90), "longitude": _coordenada(item.get("lng"), -180, 180),
        "recipientes_existentes": existentes, "recipientes_agua": com_agua, "recipientes_larva": com_larva,
        "recipientes_json": json.dumps(por_tipo, separators=(",", ":")) if por_tipo else None,
        "larvas_encontradas": inspecionado and (bool(item.get("larvas")) or com_larva > 0),
        "tubitos": _inteiro(item.get("tubitos"), "tubitos") if inspecionado else 0,
        "controle_mecanico": mecanico, "controle_alternativo": alternativo, "tratamento_focal": focal,
        "focal_produto": ",".join(produtos) if focal and produtos else None,
        "atividade": _atividade(item.get("atividade")),
        "observacao": str(item.get("observacao") or "").strip()[:1000] or None,
    }


def _telefone(valor) -> tuple[str, bool]:
    """Só os dígitos, sem o 55 do país, e se parece completo: 8 ou 9 (local) ou 10 e 11 (com DDD).

    O que não parece completo é guardado como foi anotado (até 20 dígitos), para a equipe conferir.
    """
    digitos = re.sub(r"\D", "", str(valor or ""))
    if len(digitos) in (12, 13) and digitos.startswith("55"):
        digitos = digitos[2:]
    return digitos[:20], not digitos or 8 <= len(digitos) <= 11


def moradores_da_visita(item) -> tuple[list[dict], list[str], list[str]]:
    """Moradores anotados na ficha: ``moradores`` (novos ou corrigidos), ``moradores_removidos`` (uuids) e avisos.

    Nunca recusa a visita: o morador é um dado a mais da ficha. O que veio estranho é guardado como foi
    anotado e vira aviso para a equipe corrigir; só fica de fora o que não traz nada (nem nome, nem telefone).
    """
    lista, removidos, avisos = item.get("moradores") or [], item.get("moradores_removidos") or [], []
    if not isinstance(lista, list):
        lista = []
        avisos.append("A lista de moradores chegou em formato inválido; anote os moradores de novo na ficha do imóvel.")
    if not isinstance(removidos, list):
        removidos = []
    moradores = []
    for posicao, morador in enumerate(lista):
        if not isinstance(morador, dict):
            continue
        nome = " ".join(str(morador.get("nome") or "").split())[:120]
        telefone, completo = _telefone(morador.get("telefone"))
        if not nome and not telefone:
            continue
        uuid = str(morador.get("u") or "")
        if not _UUID.fullmatch(uuid):
            # Identificador estragado: um derivado da visita mantém o reenvio sem duplicar.
            uuid = (str(item.get("uuid") or "")[:56] + f"-m{posicao}")
        if not completo:
            avisos.append(f"Telefone de {nome or 'morador sem nome'} ({telefone}) parece incompleto. "
                          "Ficou guardado como foi anotado: confira e corrija na ficha do imóvel.")
        moradores.append({"u": uuid, "nome": nome, "telefone": telefone})
    saem = [str(uuid) for uuid in removidos if _UUID.fullmatch(str(uuid or ""))]
    return moradores, saem, avisos


def _guardar_moradores(imovel: str, moradores: list[dict], removidos: list[str], usuario, nome: str) -> None:
    """Inclui, corrige e remove moradores. Removido não volta com um reenvio antigo do aparelho."""
    from extensions import db
    from models.entomologia import EntomologiaImovelMorador as Mo

    uuids = [m["u"] for m in moradores] + removidos
    if not uuids:
        return
    linhas = {linha.uuid_local: linha for linha in Mo.query.filter(Mo.uuid_local.in_(uuids)).all()}
    for morador in moradores:
        linha = linhas.get(morador["u"])
        if linha is None:
            linhas[morador["u"]] = linha = Mo(uuid_local=morador["u"], imovel=imovel, criado_por_id=usuario.id,
                                              criado_por=nome)
            db.session.add(linha)
        elif linha.imovel != imovel or linha.removido_em is not None:
            continue
        linha.nome, linha.telefone = morador["nome"] or None, morador["telefone"] or None
    for uuid in removidos:
        linha = linhas.get(uuid)
        if linha is None:
            linhas[uuid] = linha = Mo(uuid_local=uuid, imovel=imovel, criado_por_id=usuario.id, criado_por=nome)
            db.session.add(linha)
        if linha.imovel == imovel and linha.removido_em is None:
            # Dado pessoal: ao remover, apaga nome e telefone; fica só a marca.
            linha.nome = linha.telefone = None
            linha.removido_em, linha.removido_por = datetime.now(FUSO), nome


def moradores(imovel: str) -> list[dict]:
    """Moradores atuais do imóvel, do mais antigo para o mais novo. Só para a equipe logada."""
    from models.entomologia import EntomologiaImovelMorador as Mo

    linhas = (Mo.query.filter(Mo.imovel == imovel, Mo.removido_em.is_(None))
              .order_by(Mo.criado_em, Mo.id).limit(100).all())
    return [{"u": linha.uuid_local, "nome": linha.nome or "", "telefone": linha.telefone or "",
             "por": linha.criado_por or "", "em": _iso(linha.atualizado_em or linha.criado_em)} for linha in linhas]


def nomes_dos_moradores(imoveis) -> dict[str, list[str]]:
    """Nomes (sem telefone) dos moradores atuais de cada imóvel, para a Folha de Assinatura impressa.

    Dado pessoal: só para a equipe logada, como ``moradores``.
    """
    from models.entomologia import EntomologiaImovelMorador as Mo

    if not isinstance(imoveis, list) or len(imoveis) > LIMITE_NOMES_MORADORES:
        raise ValueError("Lista de imóveis inválida.")
    pedidos = sorted({str(imovel) for imovel in imoveis if isinstance(imovel, str) and 0 < len(imovel) <= 80})
    nomes: dict[str, list[str]] = {}
    for inicio in range(0, len(pedidos), 500):
        linhas = (Mo.query.filter(Mo.imovel.in_(pedidos[inicio:inicio + 500]), Mo.removido_em.is_(None))
                  .order_by(Mo.criado_em, Mo.id).all())
        for linha in linhas:
            nome = " ".join(str(linha.nome or "").split())
            if nome and nome not in nomes.setdefault(linha.imovel, []):
                nomes[linha.imovel].append(nome)
    return nomes


def registrar_visitas(itens, usuario, hoje: date) -> dict:
    """Grava o lote vindo do aparelho. Reenviar a mesma visita não duplica."""
    from extensions import db
    from models.entomologia import (EntomologiaImovelCampo as C, EntomologiaQuarteiraoTrabalho as Q,
                                    EntomologiaVisitaDomiciliar as V)

    if not isinstance(itens, list) or not itens:
        raise ValueError("Nenhuma visita informada.")
    if len(itens) > LIMITE_LOTE:
        raise ValueError(f"Envie até {LIMITE_LOTE} visitas por vez.")
    blocos = indice()["blocos"]
    nome = nome_da_conta(usuario)
    enviados = [str(item.get("uuid") or "") for item in itens if isinstance(item, dict)]
    existentes = dict(V.query.with_entities(V.uuid_local, V.excluido_em).filter(V.uuid_local.in_(enviados)).all())
    aceitas, recusadas, avisos, novas, imoveis_novos = [], [], [], 0, 0
    for item in itens:
        try:
            dados = validar_visita(item, blocos, hoje)
        except ValueError as exc:
            recusadas.append({"uuid": str(item.get("uuid") or "") if isinstance(item, dict) else "",
                              "motivo": str(exc)})
            continue
        aceitas.append(dados["uuid_local"])
        if existentes.get(dados["uuid_local"]) is not None:
            continue
        novos_moradores, moradores_removidos, avisos_moradores = moradores_da_visita(item)
        endereco = ", ".join(filter(None, (dados["logradouro"], dados["numero"]))) or "Imóvel"
        avisos.extend({"uuid": dados["uuid_local"], "motivo": f"{endereco}: {texto}"} for texto in avisos_moradores)
        # Moradores valem pelo imóvel, não pela visita; reenviar não duplica (uuid de cada um).
        _guardar_moradores(dados["imovel"], novos_moradores, moradores_removidos, usuario, nome)
        if dados["uuid_local"] in existentes:
            continue
        existentes[dados["uuid_local"]] = None
        anterior = (V.query.filter(V.excluido_em.is_(None), V.imovel == dados["imovel"], V.bloco == dados["bloco"],
                                   V.data_visita >= hoje - timedelta(days=JANELA_DIAS))
                    .order_by(V.id.desc()).first())
        recuperacao = bool(anterior and anterior.situacao in PENDENCIA and dados["situacao"] in INSPECIONADO)
        if not dados["atividade"]:
            plano = _plano_aberto(dados["bloco"], dados["data_visita"], usuario.id)
            dados["atividade"] = plano.atividade if plano else None
        imovel_novo = (dados["imovel"].startswith("novo-") and dados["logradouro"] and dados["numero"]
                       and C.query.filter_by(imovel=dados["imovel"]).first() is None)
        bloco = blocos[dados["bloco"]]
        if imovel_novo and _longe_do_bloco(bloco, dados["latitude"], dados["longitude"]):
            # Posição de outro lugar (GPS do escritório, por exemplo): a visita vale e o imóvel fica no quarteirão.
            dados["latitude"], dados["longitude"] = bloco["c"][1], bloco["c"][0]
        db.session.add(V(**dados, recuperacao=recuperacao, agente_id=usuario.id, agente=nome))
        novas += 1
        # Imóvel que faltava na base: entra no mapa da equipe a partir de agora.
        if imovel_novo:
            db.session.add(C(imovel=dados["imovel"], bloco=dados["bloco"], setor=dados["setor"],
                             quarteirao=dados["quarteirao"], logradouro=dados["logradouro"],
                             numero=dados["numero"], complemento=dados["complemento"],
                             latitude=dados["latitude"] if dados["latitude"] is not None else bloco["c"][1],
                             longitude=dados["longitude"] if dados["longitude"] is not None else bloco["c"][0],
                             criado_por_id=usuario.id, criado_por=nome))
            imoveis_novos += 1
        # Todo quarteirão trabalhado tem a sua linha no plano, mesmo quando não foi planejado.
        # A que chega depois de concluído o atrasado é dele: não abre outro plano sozinha.
        if (_plano_aberto(dados["bloco"], dados["data_visita"]) is None
                and Q.query.filter_by(bloco=dados["bloco"], data=dados["data_visita"]).first() is None
                and not _concluido_desde(dados["bloco"], dados["data_visita"])):
            db.session.add(Q(bloco=dados["bloco"], setor=dados["setor"], quarteirao=dados["quarteirao"],
                             data=dados["data_visita"], responsavel_id=usuario.id, responsavel=nome,
                             criado_por=nome))
            db.session.flush()
    resultado = {"aceitas": aceitas, "recusadas": recusadas, "novas": novas, "imoveis_novos": imoveis_novos}
    if avisos:
        resultado["avisos"] = avisos   # aceitas, mas com algo para a equipe conferir
    return resultado


# ---------------------------------------------------------------------------
# Imóveis acrescentados em campo: ajuste do local, exclusão e histórico
# ---------------------------------------------------------------------------

# O local precisa ficar perto do quarteirão do imóvel, ao acrescentar e ao ajustar (evita cair em outra
# quadra): até 400 m do centro. Dentro do quarteirão ou junto da borda sempre vale, porque há quarteirões
# com mais de 500 m do centro à ponta. Mesma regra de longeDoBloco em static/js/casa_a_casa_model.js.
MOVER_ATE_M = 400
BORDA_M = 40
ACOES_IMOVEL_CAMPO = {"ADICIONADO": "Adicionado", "MOVIDO": "Local ajustado", "EXCLUIDO": "Excluído",
                      "RESTAURADO": "Restaurado", "DESFEITO": "Ajuste desfeito"}
# Casa solta no mapa: vale o quarteirão em que ela caiu ou, na rua, o mais próximo até 15 m (meia rua).
# Mesma regra de blocoNoPonto em static/js/casa_a_casa_model.js.
SOLTAR_M = 15.0


def _longe_do_bloco(bloco: dict, lat, lng) -> bool:
    if lat is None or lng is None:
        return False
    from services.entomologia_cnefe import inside

    cx, cy = bloco["c"]
    if math.hypot((lng - cx) * 111_320 * math.cos(math.radians(cy)), (lat - cy) * 110_540) <= MOVER_ATE_M:
        return False
    return (not inside((lng, lat), {"type": "MultiPolygon", "coordinates": bloco["g"]})
            and min(_distancia_m(lng, lat, poligono[0]) for poligono in bloco["g"]) > BORDA_M)


def _imovel_campo(imovel):
    from models.entomologia import EntomologiaImovelCampo as C

    linha = C.query.filter_by(imovel=str(imovel or "")).first()
    if linha is None:
        raise LookupError("Endereço acrescentado não encontrado. Os endereços da base oficial não mudam por aqui.")
    return linha


def _evento_do_imovel(imovel: str, acao: str, usuario, detalhes: dict | None = None, motivo: str | None = None):
    from extensions import db
    from models.entomologia import EntomologiaImovelCampoEvento as E

    db.session.add(E(imovel=imovel, acao=acao, por_id=getattr(usuario, "id", None), por=nome_da_conta(usuario),
                     detalhes_json=json.dumps(detalhes, separators=(",", ":")) if detalhes else None,
                     motivo=motivo or None))


def bloco_no_ponto(lat: float, lng: float) -> dict | None:
    """Quarteirão em que o ponto cai; na rua, o mais próximo até ``SOLTAR_M``. Fora disso, nenhum."""
    from services.entomologia_cnefe import inside

    margem = 0.0004  # ~40 m: só testa os quarteirões em volta do ponto
    perto = []
    for bloco in base()["blocos"]:
        aneis = [poligono[0] for poligono in bloco["g"]]
        xs = [x for anel in aneis for x, _y in anel]
        ys = [y for anel in aneis for _x, y in anel]
        if not (min(xs) - margem <= lng <= max(xs) + margem and min(ys) - margem <= lat <= max(ys) + margem):
            continue
        if inside([lng, lat], {"type": "MultiPolygon", "coordinates": bloco["g"]}):
            return bloco
        perto.append((min(_distancia_m(lng, lat, anel) for anel in aneis), bloco["id"], bloco))
    distancia, _id, bloco = min(perto, key=lambda item: item[:2], default=(float("inf"), "", None))
    return bloco if distancia <= SOLTAR_M else None


def _imovel_oficial(imovel: str):
    """Linha da base (endereço do atlas) do imóvel: ``(lat, lng, bloco)`` como está no mapa agora."""
    dados = base()
    for identificador, x, y, _rua, _numero, _cp, posicao in dados["imoveis"]:
        if identificador == imovel:
            return y, x, dados["blocos"][posicao]
    return None


def _ajustes_oficiais() -> dict:
    """Local e quarteirão corrigidos em campo dos imóveis da base oficial: o último ajuste (ou desfazer) vale."""
    from services.entomologia_service import consultar_sem_interromper

    def consulta():
        from models.entomologia import EntomologiaImovelCampoEvento as E
        ajustes = {}
        for evento in (E.query.filter(E.acao.in_(("MOVIDO", "DESFEITO")), ~E.imovel.like("novo-%"))
                       .order_by(E.id).all()):
            try:
                detalhes = json.loads(evento.detalhes_json or "{}")
            except ValueError:
                continue
            para, bloco = detalhes.get("para"), detalhes.get("bloco_para")
            if isinstance(para, list) and len(para) == 2 and None not in para and bloco:
                ajustes[evento.imovel] = (float(para[0]), float(para[1]), str(bloco))
        return ajustes

    return consultar_sem_interromper(consulta, {}) or {}


def mover_imovel(imovel, lat, lng, usuario) -> dict:
    """Arrasta no mapa qualquer imóvel (acrescentado em campo ou da base oficial) para o lugar certo.

    O quarteirão passa a ser aquele em que a casa foi solta: corrige casa que a base pôs na quadra vizinha.
    Fica no histórico (de onde, para onde, quarteirão antes e depois, quem e quando) e o administrador
    pode desfazer. As visitas já feitas continuam no quarteirão em que foram registradas.
    """
    from models.entomologia import EntomologiaImovelCampo as C

    imovel = str(imovel or "")
    lat, lng = _coordenada(lat, -90, 90), _coordenada(lng, -180, 180)
    if lat is None or lng is None:
        raise ValueError("Local inválido.")
    linha = C.query.filter_by(imovel=imovel).first() if imovel else None
    if linha is not None:
        if linha.removido_em is not None:
            raise ValueError("Endereço excluído: restaure antes de ajustar o local.")
        de, bloco_de = [linha.latitude, linha.longitude], indice()["blocos"].get(linha.bloco)
    else:
        oficial = _imovel_oficial(imovel) if imovel else None
        if oficial is None:
            raise LookupError("Imóvel não encontrado no mapa.")
        de, bloco_de = [oficial[0], oficial[1]], oficial[2]
    destino = bloco_no_ponto(lat, lng)
    if destino is None:
        raise ValueError("Solte a casa dentro de um quarteirão.")
    para = [round(lat, 7), round(lng, 7)]
    detalhes = {"de": de, "para": para, "bloco_de": bloco_de["id"] if bloco_de else None, "bloco_para": destino["id"],
                "q_de": bloco_de["n"] if bloco_de else None, "q_para": destino["n"]}
    if linha is not None:
        linha.latitude, linha.longitude = para
        if destino["id"] != linha.bloco:
            linha.bloco, linha.setor, linha.quarteirao = destino["id"], destino["s"], destino["n"]
    _evento_do_imovel(imovel, "MOVIDO", usuario, detalhes)
    return {"imovel": imovel, "lat": para[0], "lng": para[1], "bloco": destino["id"], "quarteirao": destino["n"],
            "mudou_quarteirao": bool(bloco_de) and destino["id"] != bloco_de["id"]}


mover_imovel_campo = mover_imovel  # nome antigo


def desfazer_ajuste(evento_id, usuario) -> dict:
    """Administrador: volta o imóvel ao local e ao quarteirão de antes do ajuste (vira outro item do histórico)."""
    from models.entomologia import EntomologiaImovelCampo as C, EntomologiaImovelCampoEvento as E

    try:
        evento = E.query.get(int(evento_id))
    except (TypeError, ValueError):
        evento = None
    if evento is None or evento.acao != "MOVIDO":
        raise LookupError("Ajuste não encontrado.")
    ultimo = (E.query.filter(E.imovel == evento.imovel, E.acao.in_(("MOVIDO", "DESFEITO")))
              .order_by(E.id.desc()).first())
    if ultimo.id != evento.id:
        raise ValueError("Este imóvel foi ajustado de novo depois: desfaça primeiro o ajuste mais recente.")
    detalhes = json.loads(evento.detalhes_json or "{}")
    de, bloco_de = detalhes.get("de"), detalhes.get("bloco_de")
    if not (isinstance(de, list) and len(de) == 2 and None not in de and bloco_de):
        raise ValueError("Este ajuste não guardou o local anterior.")
    linha = C.query.filter_by(imovel=evento.imovel).first()
    if linha is not None:
        bloco = indice()["blocos"].get(bloco_de)
        linha.latitude, linha.longitude = de
        if bloco:
            linha.bloco, linha.setor, linha.quarteirao = bloco["id"], bloco["s"], bloco["n"]
    volta = {"de": detalhes.get("para"), "para": de, "bloco_de": detalhes.get("bloco_para"), "bloco_para": bloco_de,
             "q_de": detalhes.get("q_para"), "q_para": detalhes.get("q_de"), "desfaz": evento.id}
    _evento_do_imovel(evento.imovel, "DESFEITO", usuario, volta)
    return {"imovel": evento.imovel, "desfeito": evento.id}


def excluir_imovel_campo(imovel, usuario, motivo=None) -> dict:
    """Tira do mapa um imóvel acrescentado com defeito. As visitas dele ficam guardadas; o admin pode restaurar."""
    linha = _imovel_campo(imovel)
    if linha.removido_em is None:
        linha.removido_em, linha.removido_por = datetime.now(FUSO), nome_da_conta(usuario)
        _evento_do_imovel(linha.imovel, "EXCLUIDO", usuario, motivo=_texto(motivo, 300))
    return {"imovel": linha.imovel, "excluido": True}


def restaurar_imovel_campo(imovel, usuario) -> dict:
    linha = _imovel_campo(imovel)
    if linha.removido_em is not None:
        linha.removido_em = linha.removido_por = None
        _evento_do_imovel(linha.imovel, "RESTAURADO", usuario)
    return {"imovel": linha.imovel, "excluido": False}


def historico_imoveis_campo(limite: int = 500) -> list[dict]:
    """Adições, ajustes de local, exclusões e restaurações, da mais recente para a mais antiga, com quem fez."""
    from models.entomologia import EntomologiaImovelCampo as C, EntomologiaImovelCampoEvento as E

    imoveis = {c.imovel: c for c in C.query.all()}
    blocos = indice()["blocos"]
    dados = base()
    # Casas da base oficial ajustadas em campo: endereço e quarteirão como estão no mapa agora.
    oficiais = {linha[0]: linha for linha in dados["imoveis"]}
    linhas = [("ADICIONADO", c.imovel, c.criado_em, c.criado_por, None, None, None) for c in imoveis.values()]
    eventos = E.query.order_by(E.id.desc()).limit(limite).all()
    linhas += [(e.acao, e.imovel, e.em, e.por, e.detalhes_json, e.motivo, e.id) for e in eventos]
    # Só o ajuste mais recente de cada imóvel pode ser desfeito (desfazer um antigo apagaria o que veio depois).
    ultimo_ajuste = {}
    for e in eventos:
        if e.acao in ("MOVIDO", "DESFEITO") and e.imovel not in ultimo_ajuste:
            ultimo_ajuste[e.imovel] = e.id

    def momento(linha):
        quando = linha[2]
        if quando is not None and quando.tzinfo is None:
            quando = quando.replace(tzinfo=ZoneInfo("UTC"))
        return quando or datetime.min.replace(tzinfo=ZoneInfo("UTC"))

    saida = []
    for acao, imovel, quando, por, detalhes_json, motivo, evento_id in sorted(linhas, key=momento, reverse=True)[:limite]:
        c = imoveis.get(imovel)
        oficial = oficiais.get(imovel) if c is None else None
        bloco = blocos.get(c.bloco) if c else (dados["blocos"][oficial[6]] if oficial else None)
        try:
            detalhes = json.loads(detalhes_json) if detalhes_json else {}
        except ValueError:
            detalhes = {}
        mapa = lambda ponto: (f"https://www.google.com/maps?q={ponto[0]:.6f},{ponto[1]:.6f}"
                              if ponto and None not in ponto else "")
        if c:
            endereco = f"{c.logradouro}, {c.numero}" + (f" · {c.complemento}" if c.complemento else "")
        elif oficial:
            endereco = f"{dados['ruas'][oficial[3]]}, {oficial[4]}" + (f" · {oficial[5]}" if oficial[5] else "")
        else:
            endereco = imovel
        q_de, q_para = detalhes.get("q_de"), detalhes.get("q_para")
        saida.append({
            "acao": acao, "acao_nome": ACOES_IMOVEL_CAMPO.get(acao, acao), "imovel": imovel, "evento": evento_id,
            "endereco": endereco, "oficial": c is None,
            "quarteirao": bloco["n"] if bloco else (c.quarteirao if c else ""),
            "setor": c.setor if c else (bloco["s"] if bloco else ""),
            "por": por or "", "quando": _data_hora_br(quando), "motivo": motivo or "",
            "de": mapa(detalhes.get("de")), "para": mapa(detalhes.get("para")),
            "troca": f"{q_de} → {q_para}" if q_de and q_para and q_de != q_para else "",
            "local": mapa([c.latitude, c.longitude]) if c else "",
            "excluido_agora": bool(c and c.removido_em is not None),
            "pode_desfazer": acao == "MOVIDO" and ultimo_ajuste.get(imovel) == evento_id,
        })
    return saida


# ---------------------------------------------------------------------------
# Solicitações para outros setores (ofícios)
# ---------------------------------------------------------------------------

def _texto(valor, limite: int) -> str:
    return " ".join(str(valor or "").split())[:limite]


# Tipo criado pela equipe: "U-" e letras/números (a chave pode nascer no aparelho, sem internet).
_CHAVE_PROPRIA = re.compile(r"U-[A-Z0-9]{6,26}")


def _categorias_proprias(so_ativas: bool = False) -> list:
    from models.entomologia import EntomologiaSolicitacaoCategoria as Ca
    consulta = Ca.query.filter(Ca.ativo.is_(True)) if so_ativas else Ca.query
    return consulta.order_by(Ca.nome, Ca.id).all()


def nomes_das_categorias() -> dict:
    """Nome de cada tipo, inclusive dos tirados da lista: continuam valendo nas solicitações antigas.

    A lista vale para o Casa a Casa e a Prefeitura integrada (``limpeza_tipo``); os nomes antigos
    do Casa a Casa ficam só para nomear o que já foi registrado com eles.
    """
    from services import limpeza_urbana as limpeza

    nomes = dict(CATEGORIAS_SOLICITACAO)
    nomes.update({c.chave: c.nome for c in _categorias_proprias()})
    nomes.update(limpeza.catalogo(incluir_inativos=True))
    return nomes


def _tipos_da_lista(so_ativos: bool) -> list:
    """Tipos da lista única (a mesma da Prefeitura integrada), na ordem da tela: A-Z e "Outro" por último."""
    from models.limpeza import LimpezaTipo
    from services import limpeza_urbana as limpeza

    limpeza._semear_tipos()
    tipos = LimpezaTipo.query.all()
    if so_ativos:
        tipos = [t for t in tipos if t.ativo]
    ordem = list(limpeza.em_ordem_alfabetica({t.chave: t.rotulo for t in tipos}))
    return sorted(tipos, key=lambda t: ordem.index(t.chave))


_NOMES_SINANTROPICOS = frozenset({"escorpiao", "carrapato", "morcego", "rato"})


def _sem_acento_simples(texto) -> str:
    import unicodedata
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return " ".join(texto.casefold().split())


def _pode_editar_tipo(tipo, usuario, admin: bool) -> bool:
    from services import limpeza_urbana as limpeza

    if tipo.chave == limpeza.CHAVE_OUTRO:
        return False
    eu = getattr(usuario, "id", None)
    return bool(admin or (eu is not None and tipo.criado_por_id == eu))


def categorias_para_escolher(usuario=None, admin: bool = False) -> list[dict]:
    """Tipos ativos da lista única, em ordem alfabética, com "Outro" por último."""
    from services import limpeza_urbana as limpeza

    lista = []
    for t in _tipos_da_lista(so_ativos=True):
        lista.append({"chave": t.chave, "nome": t.rotulo,
                      "propria": t.chave not in limpeza.CATEGORIAS, "por": t.criado_por or "",
                      "pode_editar": _pode_editar_tipo(t, usuario, admin),
                      "outro": t.chave == limpeza.CHAVE_OUTRO,
                      "sinantropico": t.chave in SINANTROPICOS or _sem_acento_simples(t.rotulo) in _NOMES_SINANTROPICOS})
    return lista


def categorias_da_equipe(usuario=None, admin: bool = False) -> list[dict]:
    """Todos os tipos da lista única, inclusive os tirados da lista (para o escritório)."""
    return [{"chave": t.chave, "nome": t.rotulo, "ativo": bool(t.ativo), "por": t.criado_por or "",
             "pode_editar": _pode_editar_tipo(t, usuario, admin)}
            for t in _tipos_da_lista(so_ativos=False)]


def _nome_de_categoria(valor) -> str:
    nome = _texto(valor, 80)
    if len(nome) < 3:
        raise ValueError("Dê um nome ao tipo de problema (3 letras ou mais).")
    return nome[:1].upper() + nome[1:]


def _mesmo_nome(nome: str, ignorar: str | None = None):
    """Tipo ativo da lista única com o mesmo nome, sem diferenciar maiúsculas nem acentos."""
    from services import limpeza_urbana as limpeza

    tipo = limpeza.tipo_com_mesmo_nome(nome, ignorar=ignorar)
    if tipo is not None and tipo.ativo:
        return tipo.chave, tipo.rotulo
    return None


def criar_categoria(nome, usuario, chave: str | None = None) -> dict:
    """Novo tipo de problema na lista única (aparece também na Prefeitura integrada).

    Nome repetido devolve o tipo que já existe (reativando-o, se estava fora da lista); a mesma
    chave não duplica.
    """
    import uuid as uuid_mod
    from models.limpeza import LimpezaTipo
    from services import limpeza_urbana as limpeza

    nome = _nome_de_categoria(nome)
    chave = str(chave or "").upper() or "U-" + uuid_mod.uuid4().hex[:12].upper()
    if not _CHAVE_PROPRIA.fullmatch(chave):
        raise ValueError("Tipo de problema inválido.")
    existente = LimpezaTipo.query.filter_by(chave=chave).first()
    if existente is not None:
        return {"chave": existente.chave, "nome": existente.rotulo, "nova": False}
    repetido = limpeza.tipo_com_mesmo_nome(nome)
    if repetido is not None:
        if not repetido.ativo:
            limpeza.ativar_tipo(repetido.id, True, nome_da_conta(usuario))
        return {"chave": repetido.chave, "nome": repetido.rotulo, "nova": False}
    tipo = limpeza.criar_tipo(nome, f"{nome_da_conta(usuario)} (Casa a Casa)", chave=chave,
                              criado_por_id=getattr(usuario, "id", None))
    return {"chave": tipo.chave, "nome": tipo.rotulo, "nova": True}


def editar_categoria(chave, dados, usuario, admin: bool = False) -> dict:
    """Renomeia ou tira da lista um tipo. Só quem criou ou um administrador; vale também na Prefeitura."""
    from models.limpeza import LimpezaTipo
    from services import limpeza_urbana as limpeza

    chave = str(chave or "")
    tipo = (LimpezaTipo.query.filter_by(chave=chave).first()
            or LimpezaTipo.query.filter_by(chave=chave.upper()).first())
    if tipo is None:
        raise LookupError("Tipo de problema não encontrado.")
    if not _pode_editar_tipo(tipo, usuario, admin):
        raise PermissionError("Só quem criou este tipo, ou um administrador, pode mudá-lo.")
    por = nome_da_conta(usuario)
    if dados.get("nome") not in (None, ""):
        nome = _nome_de_categoria(dados.get("nome"))
        if _mesmo_nome(nome, ignorar=tipo.chave):
            raise ValueError("Já existe um tipo de problema com esse nome.")
        limpeza.renomear_tipo(tipo.id, nome, por)
    if "ativo" in dados:
        ativo = str(dados.get("ativo")).strip().lower() not in ("0", "false", "nao", "não", "")
        limpeza.ativar_tipo(tipo.id, ativo, por)
    return {"chave": tipo.chave, "nome": tipo.rotulo, "ativo": bool(tipo.ativo)}


def _categoria_da_solicitacao(item) -> tuple[str, str | None]:
    """Chave do tipo escolhido e, se for um tipo criado no aparelho sem internet, o nome para criá-lo."""
    bruta = str(item.get("categoria") or "").strip()
    nomes = nomes_das_categorias()
    if bruta and bruta in nomes:  # tipo da lista única ("lixo", "MORCEGO"…) ou antigo do Casa a Casa
        return bruta, None
    categoria = bruta.upper()
    if categoria in CATEGORIAS_SOLICITACAO:
        return categoria, None
    if not _CHAVE_PROPRIA.fullmatch(categoria):
        raise ValueError("Escolha o tipo do problema.")
    if categoria in nomes:
        return categoria, None
    return categoria, _nome_de_categoria(item.get("categoria_nome"))


def validar_solicitacao(item, blocos: dict) -> dict:
    """Campos de uma solicitação prontos para gravar; ``ValueError`` diz o que recusar."""
    if not isinstance(item, dict):
        raise ValueError("Solicitação em formato inválido.")
    uuid_local = str(item.get("uuid") or "")
    if not _UUID.fullmatch(uuid_local):
        raise ValueError("Identificador da solicitação inválido.")
    categoria, categoria_nova = _categoria_da_solicitacao(item)
    descricao = str(item.get("descricao") or "").strip()[:2000]
    if len(descricao) < 3:
        raise ValueError("Descreva o problema encontrado.")
    bloco = None
    if item.get("bloco"):
        bloco = blocos.get(str(item.get("bloco")))
        if bloco is None:
            raise ValueError("Quarteirão desconhecido.")
    imovel = str(item.get("imovel") or "")
    if imovel and not _IMOVEL.fullmatch(imovel):
        raise ValueError("Imóvel inválido.")
    try:
        registrado = datetime.fromisoformat(str(item.get("horario") or "").replace("Z", "+00:00"))
        if registrado.tzinfo is None:
            registrado = registrado.replace(tzinfo=FUSO)
    except ValueError:
        registrado = None
    precisao = _coordenada(item.get("precisao"), 0, 100000)
    return {
        "uuid_local": uuid_local, "imovel": imovel or None, "bloco": bloco["id"] if bloco else None,
        "setor": bloco["s"] if bloco else None, "quarteirao": bloco["n"] if bloco else None,
        "logradouro": _texto(item.get("logradouro"), 200) or None,
        "numero": _texto(item.get("numero"), 50) or None, "complemento": _texto(item.get("complemento"), 80) or None,
        "latitude": _coordenada(item.get("lat"), -90, 90), "longitude": _coordenada(item.get("lng"), -180, 180),
        "precisao_m": round(precisao, 1) if precisao is not None else None,
        "categoria": categoria, "destino": _texto(item.get("destino"), 120) or None,
        "descricao": descricao, "registrado_em": registrado, "categoria_nova": categoria_nova,
    }


def solicitacao_existente(uuid_local: str):
    from models.entomologia import EntomologiaSolicitacao as So
    return So.query.filter_by(uuid_local=str(uuid_local or "")).first()


def registrar_solicitacao(dados: dict, foto_url: str | None, usuario):
    """Grava a solicitação já validada. Reenviar a mesma (uuid) devolve a que já existe."""
    from extensions import db
    from models.entomologia import EntomologiaSolicitacao as So

    existente = solicitacao_existente(dados["uuid_local"])
    if existente is not None:
        return existente, False
    dados = dict(dados)
    nome_novo = dados.pop("categoria_nova", None)
    if nome_novo:
        # Nome igual a um tipo que já existe aproveita o existente.
        dados["categoria"] = criar_categoria(nome_novo, usuario, chave=dados["categoria"])["chave"]
    solicitacao = So(**dados, foto_url=foto_url, status="ABERTA", agente_id=usuario.id, agente=nome_da_conta(usuario))
    db.session.add(solicitacao)
    db.session.flush()
    _integrar_com_prefeitura(lambda integracao: integracao.enviar(solicitacao, usuario))
    return solicitacao, True


def _integrar_com_prefeitura(acao) -> None:
    """Executa ``acao(integracao)`` sem deixar uma falha da Prefeitura integrada perder o registro de campo."""
    import logging

    from extensions import db
    from services import integracao_casa_a_casa_prefeitura as integracao

    try:
        with db.session.begin_nested():
            acao(integracao)
    except Exception:  # noqa: BLE001 - a solicitação do Casa a Casa vale mesmo se a outra ponta falhar
        logging.getLogger(__name__).exception("Casa a Casa → Prefeitura integrada: vínculo não gravado")


def _data_hora_br(momento) -> str:
    if momento is None:
        return ""
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=ZoneInfo("UTC"))
    return momento.astimezone(FUSO).strftime("%d/%m/%Y %H:%M")


MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
         "novembro", "dezembro")


def data_por_extenso(dia: date) -> str:
    return f"{dia.day} de {MESES[dia.month - 1]} de {dia.year}"


def solicitacao_dict(s, nomes: dict | None = None, prefeitura: dict | None = None) -> dict:
    """``prefeitura``: {id: resumo} já consultado para a lista; sem ele, consulta só esta."""
    nomes = nomes if nomes is not None else nomes_das_categorias()
    if prefeitura is None:
        from services import integracao_casa_a_casa_prefeitura as integracao
        prefeitura = integracao.vinculos([s.id])
    endereco = ", ".join(parte for parte in (s.logradouro, s.numero) if parte) + (f" · {s.complemento}" if s.complemento else "")
    mapa = (f"https://www.google.com/maps?q={s.latitude:.6f},{s.longitude:.6f}"
            if s.latitude is not None and s.longitude is not None else "")
    return {
        "id": s.id, "u": s.uuid_local, "m": s.imovel, "b": s.bloco, "setor": s.setor or "", "quarteirao": s.quarteirao or "",
        "endereco": endereco or "Endereço não informado", "lat": s.latitude, "lng": s.longitude, "precisao": s.precisao_m,
        "mapa": mapa, "categoria": s.categoria, "categoria_nome": nomes.get(s.categoria, s.categoria),
        "destino": s.destino or "", "descricao": s.descricao, "foto": s.foto_url or "",
        "status": s.status, "status_nome": STATUS_SOLICITACAO.get(s.status, s.status), "oficio": s.oficio or "",
        "agente": s.agente or "", "registrado": _iso(s.registrado_em or s.recebido_em),
        "quando": _data_hora_br(s.registrado_em or s.recebido_em),
        "atualizado_por": s.atualizado_por or "", "agente_id": s.agente_id,
        "excluida": s.excluida_em is not None, "excluida_por": s.excluida_por or "",
        "historico": historico_da_solicitacao(s, nomes),
        "prefeitura": prefeitura.get(s.id),
    }


ACOES_SOLICITACAO = {"corrigida": "Corrigida", "andamento": "Andamento", "excluida": "Excluída",
                     "restaurada": "Restaurada"}
_CAMPOS_HISTORICO = {"categoria": "tipo", "descricao": "descrição", "destino": "para", "foto_url": "foto",
                     "status": "andamento", "oficio": "ofício", "prefeitura": "Prefeitura integrada"}


def historico_da_solicitacao(s, nomes: dict | None = None) -> list[dict]:
    """Mudanças da solicitação, da mais recente para a mais antiga, prontas para a tela."""
    try:
        eventos = json.loads(s.historico_json or "[]")
    except ValueError:
        eventos = []
    nomes = nomes or {}
    saida = []
    for evento in reversed(eventos if isinstance(eventos, list) else []):
        mudou = []
        for campo, (antes, depois) in (evento.get("mudou") or {}).items():
            if campo == "categoria":
                antes, depois = nomes.get(antes, antes), nomes.get(depois, depois)
            elif campo == "status":
                antes, depois = STATUS_SOLICITACAO.get(antes, antes), STATUS_SOLICITACAO.get(depois, depois)
            elif campo == "foto_url":
                antes, depois = ("com foto" if antes else "sem foto"), ("foto nova" if depois else "sem foto")
            mudou.append({"campo": _CAMPOS_HISTORICO.get(campo, campo), "antes": antes or "—", "depois": depois or "—"})
        momento = None
        try:
            momento = datetime.fromisoformat(evento.get("em") or "")
        except (TypeError, ValueError):
            pass
        saida.append({"acao": ACOES_SOLICITACAO.get(evento.get("acao"), evento.get("acao") or ""),
                      "por": evento.get("por") or "", "quando": _data_hora_br(momento), "mudou": mudou})
    return saida


def _anotar(solicitacao, usuario, acao: str, mudou: dict | None = None) -> None:
    try:
        eventos = json.loads(solicitacao.historico_json or "[]")
    except ValueError:
        eventos = []
    eventos.append({"em": datetime.now(FUSO).isoformat(timespec="seconds"), "por": nome_da_conta(usuario),
                    "acao": acao, "mudou": mudou or {}})
    solicitacao.historico_json = json.dumps(eventos[-100:], ensure_ascii=False, separators=(",", ":"))
    solicitacao.atualizado_por = nome_da_conta(usuario)


def solicitacoes(status: str | None = None, limite: int = 300, imovel: str | None = None) -> list[dict]:
    """Lista do escritório (ou de um imóvel). Excluídas só aparecem no filtro "EXCLUIDAS"."""
    from models.entomologia import EntomologiaSolicitacao as So

    consulta = So.query
    if status == "EXCLUIDAS":
        consulta = consulta.filter(So.excluida_em.isnot(None))
    else:
        consulta = consulta.filter(So.excluida_em.is_(None))
        if status in STATUS_SOLICITACAO:
            consulta = consulta.filter(So.status == status)
    if imovel:
        consulta = consulta.filter(So.imovel == imovel)
    from services import integracao_casa_a_casa_prefeitura as integracao

    nomes = nomes_das_categorias()
    linhas = consulta.order_by(So.id.desc()).limit(limite).all()
    prefeitura = integracao.vinculos([s.id for s in linhas])
    return [solicitacao_dict(s, nomes, prefeitura) for s in linhas]


def _solicitacao(solicitacao_id: int):
    from extensions import db
    from models.entomologia import EntomologiaSolicitacao as So

    solicitacao = db.session.get(So, solicitacao_id)
    if solicitacao is None:
        raise LookupError("Solicitação não encontrada.")
    return solicitacao


def atualizar_solicitacao(solicitacao_id: int, dados, usuario, foto_url: str | None = None) -> dict:
    """Corrige tipo, descrição, setor e foto, e muda andamento e ofício. Tudo fica no histórico."""
    solicitacao = _solicitacao(solicitacao_id)
    if solicitacao.excluida_em is not None:
        raise ValueError("Solicitação excluída: restaure antes de corrigir.")
    novos = {}
    if "status" in dados:
        status = str(dados.get("status") or "").upper()
        if status not in STATUS_SOLICITACAO:
            raise ValueError("Andamento inválido.")
        novos["status"] = status
    if "oficio" in dados:
        novos["oficio"] = _texto(dados.get("oficio"), 60) or None
    if "destino" in dados:
        novos["destino"] = _texto(dados.get("destino"), 120) or None
    if "descricao" in dados:
        descricao = str(dados.get("descricao") or "").strip()[:2000]
        if len(descricao) < 3:
            raise ValueError("Descreva o problema encontrado.")
        novos["descricao"] = descricao
    if dados.get("categoria"):
        categoria, nome_novo = _categoria_da_solicitacao(dados)
        novos["categoria"] = criar_categoria(nome_novo, usuario, chave=categoria)["chave"] if nome_novo else categoria
    if foto_url:
        novos["foto_url"] = foto_url
    mudou = {campo: [getattr(solicitacao, campo), valor] for campo, valor in novos.items()
             if getattr(solicitacao, campo) != valor}
    if mudou:
        for campo, (_antes, depois) in mudou.items():
            setattr(solicitacao, campo, depois)
        conteudo = set(mudou) & {"categoria", "descricao", "destino", "foto_url"}
        _anotar(solicitacao, usuario, "corrigida" if conteudo else "andamento", mudou)
        if conteudo:
            # A comunicação na Prefeitura integrada acompanha a correção (tipo, texto, setor e foto);
            # se ainda não existia (sem local na época, por exemplo), é aberta agora.
            _integrar_com_prefeitura(lambda integracao: integracao.enviar(solicitacao, usuario))
    return solicitacao_dict(solicitacao)


def excluir_solicitacao(solicitacao_id: int, usuario, admin: bool = False, restaurar: bool = False) -> dict:
    """Exclusão lógica (some das listas, fica no banco). Só quem registrou ou um administrador."""
    solicitacao = _solicitacao(solicitacao_id)
    if not admin and solicitacao.agente_id != getattr(usuario, "id", None):
        raise PermissionError("Só quem registrou a solicitação, ou um administrador, pode excluí-la.")
    if restaurar and solicitacao.excluida_em is not None:
        solicitacao.excluida_em = solicitacao.excluida_por = None
        _anotar(solicitacao, usuario, "restaurada")
        _integrar_com_prefeitura(lambda integracao: integracao.apos_exclusao_no_casa_a_casa(solicitacao, usuario, True))
    elif not restaurar and solicitacao.excluida_em is None:
        solicitacao.excluida_em, solicitacao.excluida_por = datetime.now(FUSO), nome_da_conta(usuario)
        _anotar(solicitacao, usuario, "excluida")
        _integrar_com_prefeitura(lambda integracao: integracao.apos_exclusao_no_casa_a_casa(solicitacao, usuario, False))
    return solicitacao_dict(solicitacao)


# ---------------------------------------------------------------------------
# Exportação
# ---------------------------------------------------------------------------

def _visitas_do_periodo(inicio: date, fim: date):
    from models.entomologia import EntomologiaVisitaDomiciliar as V
    return (V.query.filter(V.excluido_em.is_(None), V.data_visita >= inicio, V.data_visita <= fim)
            .order_by(V.data_visita, V.setor, V.quarteirao, V.id).all())


def _csv(cabecalho: list[str], linhas) -> str:
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";", lineterminator="\r\n")
    escritor.writerow(cabecalho)
    escritor.writerows(linhas)
    return saida.getvalue()


def _texto_de_planilha(valor) -> str:
    texto = " ".join(str(valor or "").split())
    return "'" + texto if texto[:1] in ("=", "+", "-", "@") else texto


def _tipos_em_texto(visita) -> str:
    """"12 (3 exist., 2 água, 1 larva) | 30 (1 exist.)": os tipos anotados, legíveis na planilha."""
    partes = []
    for linha in recipientes_da_visita(visita):
        conta = [f'{linha.get("e", 0)} exist.']
        if linha.get("a"):
            conta.append(f'{linha["a"]} água')
        if linha.get("l"):
            conta.append(f'{linha["l"]} larva')
        if linha.get("c"):
            controle = CONTROLES.get(linha["c"], linha["c"]).lower()
            conta.append(controle + (" " + PRODUTOS_FOCAL.get(linha.get("p"), "") if linha.get("p") else ""))
        partes.append(f'{TIPOS_RECIPIENTE.get(linha.get("t"), ("?",))[0]}{linha.get("t")} ({", ".join(conta)})')
    return " | ".join(partes)


def _nomes_produtos(valor) -> str:
    return " + ".join(PRODUTOS_FOCAL.get(p, p) for p in str(valor or "").split(",") if p)


def visitas_csv(inicio: date, fim: date) -> str:
    """Uma linha por visita, com todos os campos registrados na rua."""
    sim = lambda valor: "SIM" if valor else "NAO"
    return _csv(
        ["DATA", "HORA", "SETOR", "QUARTEIRAO", "LOGRADOURO", "NUMERO", "COMPLEMENTO", "SITUACAO",
         "REC. EXIST.", "REC. AGUA", "REC. LARVA", "IM. LARVA", "TUBITOS", "IM MECANICO", "IM ALTERNATIVO",
         "IM FOCAL", "RECUPERACAO", "AGENTE", "OBSERVACAO", "PRODUTO FOCAL", "ATIVIDADE", "TIPOS DE RECIPIENTE"],
        ([v.data_visita.isoformat(), (_iso(v.horario_visita) or "")[11:16], v.setor, v.quarteirao,
          _texto_de_planilha(v.logradouro), v.numero or "", _texto_de_planilha(v.complemento),
          SITUACOES.get(v.situacao, v.situacao),
          v.recipientes_existentes, v.recipientes_agua, v.recipientes_larva, sim(v.larvas_encontradas), v.tubitos,
          sim(v.controle_mecanico), sim(v.controle_alternativo), sim(v.tratamento_focal), sim(v.recuperacao),
          _texto_de_planilha(v.agente), _texto_de_planilha(v.observacao), _nomes_produtos(v.focal_produto),
          ATIVIDADES.get(v.atividade or "", ""), _tipos_em_texto(v)]
         for v in _visitas_do_periodo(inicio, fim)))


def recipientes_csv(inicio: date, fim: date) -> str:
    """Recipientes por tipo, somados por dia e quarteirão (vale a última visita do imóvel no dia)."""
    ultimas = {}
    for visita in _visitas_do_periodo(inicio, fim):
        ultimas[(visita.data_visita, visita.bloco, visita.imovel)] = visita
    somas: dict = {}
    for (dia, bloco, _imovel), v in ultimas.items():
        for linha in recipientes_da_visita(v):
            tipo = linha.get("t")
            if tipo not in TIPOS_RECIPIENTE:
                continue
            conta = somas.setdefault((dia, v.setor, v.quarteirao, bloco, tipo),
                                     {"imoveis": set(), "e": 0, "a": 0, "l": 0, "M": 0, "A": 0, "NATULAR": 0, "VECTOBAC": 0})
            conta["imoveis"].add(v.imovel)
            for chave in ("e", "a", "l"):
                conta[chave] += linha.get(chave, 0)
            # Recipientes (existentes) por controle feito na linha; focal pelo larvicida usado.
            controle = linha.get("p") if linha.get("c") == "F" else linha.get("c")
            if controle in conta:
                conta[controle] += linha.get("e", 0)
    colunas = ("e", "a", "l", "M", "A", "NATULAR", "VECTOBAC")
    return _csv(
        ["DATA", "SETOR", "QUARTEIRAO", "GRUPO", "TIPO", "RECIPIENTE", "IMOVEIS", "REC. EXIST.", "REC. AGUA",
         "REC. LARVA", "MECANICO", "ALTERNATIVO", "FOCAL NATULAR", "FOCAL VECTOBAC"],
        ([dia.isoformat(), setor, quarteirao, TIPOS_RECIPIENTE[tipo][0], tipo, TIPOS_RECIPIENTE[tipo][1],
          len(conta["imoveis"]), *(conta[c] for c in colunas)]
         for (dia, setor, quarteirao, _bloco, tipo), conta in sorted(somas.items(), key=lambda item: (
             item[0][0], item[0][1], item[0][2], item[0][3], item[0][4]))))


COLUNAS_BOLETIM = ["IM TRAB", "IM FECH", "IM DESOC", "IM TEMP", "IM PARC", "IM RECUSA", "IM. LARVA",
                   "IM MECANICO", "IM ALTERNATIVO", "IM FOCAL", "REC. EXIST.", "REC. AGUA", "REC. LARVA"]


def boletim(inicio: date, fim: date) -> list[dict]:
    """Totais por dia e quarteirão, nas colunas do arquivo oficial. Vale a última visita do imóvel no dia."""
    ultimas = {}
    for visita in _visitas_do_periodo(inicio, fim):
        ultimas[(visita.data_visita, visita.bloco, visita.imovel)] = visita
    linhas: dict = {}
    for (dia, bloco, _imovel), v in ultimas.items():
        linha = linhas.setdefault((dia, v.setor, v.quarteirao, bloco),
                                  {"DATA": dia.isoformat(), "SETOR": v.setor, "QUARTEIRAO": v.quarteirao,
                                   **{coluna: 0 for coluna in COLUNAS_BOLETIM}})
        linha[COLUNA_SITUACAO[v.situacao]] += 1
        linha["IM. LARVA"] += bool(v.larvas_encontradas)
        linha["IM MECANICO"] += bool(v.controle_mecanico)
        linha["IM ALTERNATIVO"] += bool(v.controle_alternativo)
        linha["IM FOCAL"] += bool(v.tratamento_focal)
        linha["REC. EXIST."] += v.recipientes_existentes or 0
        linha["REC. AGUA"] += v.recipientes_agua or 0
        linha["REC. LARVA"] += v.recipientes_larva or 0
    return [linhas[chave] for chave in sorted(linhas, key=lambda c: (c[0], c[1], c[2], c[3]))]


def boletim_csv(inicio: date, fim: date) -> str:
    cabecalho = ["DATA", "SETOR", "QUARTEIRAO", *COLUNAS_BOLETIM]
    return _csv(cabecalho, ([linha[coluna] for coluna in cabecalho] for linha in boletim(inicio, fim)))


# ---------------------------------------------------------------------------
# Relatório do escritório: tudo por dia e por quarteirão
# ---------------------------------------------------------------------------

_CONTAS_RELATORIO = ("imoveis", "trabalhados", "fechados", "desocupados", "temporada", "parciais", "recusas",
                     "com_larva", "tubitos", "rec_existentes", "rec_agua", "rec_larva", "mecanico", "alternativo",
                     "focal", "natular", "vectobac", "recuperados")
_CONTA_SITUACAO = {"TRABALHADO": "trabalhados", "FECHADO": "fechados", "DESOCUPADO": "desocupados",
                   "TEMPORADA": "temporada", "PARCIAL": "parciais", "RECUSA": "recusas"}


def _casa_do_relatorio(visita=None, imovel=None, ruas=()) -> dict:
    """Uma casa do relatório: o endereço da base (ou o anotado na visita) e o que foi registrado nela."""
    if imovel is not None:
        endereco = {"imovel": imovel[0], "rua": ruas[imovel[3]], "numero": imovel[4], "complemento": imovel[5]}
    else:
        endereco = {"imovel": visita.imovel, "rua": visita.logradouro or "", "numero": visita.numero or "",
                    "complemento": visita.complemento or ""}
    if visita is None:
        return {**endereco, "situacao": ""}
    return {**endereco, "situacao": visita.situacao, "hora": (_iso(visita.horario_visita) or "")[11:16],
            "agente": visita.agente or "", "larva": bool(visita.larvas_encontradas), "tubitos": visita.tubitos or 0,
            "rec_existentes": visita.recipientes_existentes or 0, "rec_agua": visita.recipientes_agua or 0,
            "rec_larva": visita.recipientes_larva or 0, "mecanico": bool(visita.controle_mecanico),
            "alternativo": bool(visita.controle_alternativo), "focal": bool(visita.tratamento_focal),
            "produtos": _nomes_produtos(visita.focal_produto), "recuperado": bool(visita.recuperacao),
            "recipientes": _tipos_em_texto(visita), "observacao": visita.observacao or "",
            # Cada tipo anotado vira uma linha no boletim oficial impresso (coluna TIPO).
            "tipos": [{"t": linha.get("t"), "e": linha.get("e", 0), "a": linha.get("a", 0), "l": linha.get("l", 0),
                       "c": linha.get("c", ""), "p": linha.get("p", "")} for linha in recipientes_da_visita(visita)
                      if isinstance(linha, dict)]}


def _incluir_casas(linhas: dict, ultimas: dict) -> None:
    """Põe em cada quarteirão do relatório uma linha por casa, na ordem da volta.

    Entram também as casas sem visita no dia. As visitadas que hoje não estão na base
    do quarteirão (endereço excluído ou movido) vão no fim: a lista sempre fecha com os totais.
    """
    dados = base()
    dos_blocos = {bloco for _dia, bloco in linhas}
    previstas = defaultdict(list)
    for imovel in dados["imoveis"]:
        bloco = dados["blocos"][imovel[6]]["id"]
        if bloco in dos_blocos:
            previstas[bloco].append(imovel)
    visitas, no_dia = defaultdict(dict), defaultdict(set)
    for (dia, bloco, imovel), visita in ultimas.items():
        visitas[(dia, bloco)][imovel] = visita
        no_dia[dia].add(imovel)
    for (dia, bloco), linha in linhas.items():
        restantes = dict(visitas[(dia, bloco)])
        casas = []
        for imovel in previstas[bloco]:
            visita = restantes.pop(imovel[0], None)
            # Visitada no mesmo dia por outro quarteirão (endereço movido depois): já aparece lá.
            if visita is not None or imovel[0] not in no_dia[dia]:
                casas.append(_casa_do_relatorio(visita, imovel, dados["ruas"]))
        casas.extend(_casa_do_relatorio(visita) for visita in sorted(
            restantes.values(), key=lambda v: (v.logradouro or "", v.numero or "", v.id)))
        linha["casas"] = casas


def relatorio(inicio: date, fim: date, com_casas: bool = False, so_bloco: str | None = None) -> dict:
    """Dias do período, cada um com totais e uma linha por quarteirão trabalhado ou planejado.

    Vale a última visita de cada imóvel no dia, como no boletim. Cada quarteirão traz
    também o plano (responsáveis, Ls, atividade, se foi concluído), os agentes que
    registraram e os recipientes por grupo (A a G). ``com_casas`` acrescenta uma linha
    por casa e ``so_bloco`` limita a resposta a um quarteirão.
    """
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q

    casas_por_bloco = indice()["casas"]
    ultimas = {}
    for visita in _visitas_do_periodo(inicio, fim):
        ultimas[(visita.data_visita, visita.bloco, visita.imovel)] = visita

    def nova_linha(dia, bloco, setor, quarteirao):
        return {"data": dia.isoformat(), "bloco": bloco, "setor": setor, "quarteirao": quarteirao,
                "previstos": casas_por_bloco.get(bloco, 0), "planos": [], "agentes": [], "atividades": [],
                "concluido": False, "grupos": {grupo: 0 for grupo, _t, _ in GRUPOS_RECIPIENTE},
                **{conta: 0 for conta in _CONTAS_RELATORIO}}

    linhas: dict = {}
    for (dia, bloco, _imovel), v in ultimas.items():
        if so_bloco not in (None, bloco):
            continue
        linha = linhas.setdefault((dia, bloco), nova_linha(dia, bloco, v.setor, v.quarteirao))
        linha["imoveis"] += 1
        linha[_CONTA_SITUACAO.get(v.situacao, "trabalhados")] += 1
        linha["com_larva"] += bool(v.larvas_encontradas)
        linha["tubitos"] += v.tubitos or 0
        linha["rec_existentes"] += v.recipientes_existentes or 0
        linha["rec_agua"] += v.recipientes_agua or 0
        linha["rec_larva"] += v.recipientes_larva or 0
        linha["mecanico"] += bool(v.controle_mecanico)
        linha["alternativo"] += bool(v.controle_alternativo)
        linha["focal"] += bool(v.tratamento_focal)
        produtos = str(v.focal_produto or "").split(",")
        linha["natular"] += "NATULAR" in produtos
        linha["vectobac"] += "VECTOBAC" in produtos
        linha["recuperados"] += bool(v.recuperacao)
        for tipo in recipientes_da_visita(v):
            grupo = TIPOS_RECIPIENTE.get(tipo.get("t"), (None,))[0]
            if grupo:
                linha["grupos"][grupo] += tipo.get("e", 0)
        if v.agente and v.agente not in linha["agentes"]:
            linha["agentes"].append(v.agente)
        if v.atividade and v.atividade not in linha["atividades"]:
            linha["atividades"].append(v.atividade)

    for plano in Q.query.filter(Q.data >= inicio, Q.data <= fim).order_by(Q.id).all():
        if so_bloco not in (None, plano.bloco):
            continue
        linha = linhas.setdefault((plano.data, plano.bloco), nova_linha(plano.data, plano.bloco, plano.setor,
                                                                        plano.quarteirao))
        linha["planos"].append({"responsavel": plano.responsavel or "", "parte": plano.parte or "",
                                "concluido": plano.concluido_em is not None})
        if plano.atividade and plano.atividade not in linha["atividades"]:
            linha["atividades"].append(plano.atividade)
    for linha in linhas.values():
        linha["concluido"] = bool(linha["planos"]) and all(p["concluido"] for p in linha["planos"])
    if com_casas:
        _incluir_casas(linhas, ultimas)

    dias = []
    for dia in sorted({chave[0] for chave in linhas}, reverse=True):
        do_dia = sorted((linha for (d, _b), linha in linhas.items() if d == dia),
                        key=lambda linha: (_ordem_natural(linha["setor"]), _ordem_natural(linha["quarteirao"])))
        totais = {conta: sum(linha[conta] for linha in do_dia) for conta in _CONTAS_RELATORIO}
        totais.update(quarteiroes=len(do_dia), concluidos=sum(linha["concluido"] for linha in do_dia),
                      agentes=sorted({agente for linha in do_dia for agente in linha["agentes"]}))
        dias.append({"data": dia.isoformat(), "totais": totais, "quarteiroes": do_dia})
    return {"inicio": inicio.isoformat(), "fim": fim.isoformat(), "dias": dias, "atividades": ATIVIDADES,
            "grupos": {grupo: titulo for grupo, titulo, _ in GRUPOS_RECIPIENTE}}


def relatorio_dias(ate: date) -> list[dict]:
    """Histórico do relatório: cada dia com quarteirão planejado ou visitado, do mais novo ao mais antigo.

    Os números são os mesmos totais de ``relatorio`` (vale a última visita de cada imóvel
    no dia), mas somados no banco: o histórico inteiro sai sem carregar as visitas.
    """
    from extensions import db
    from models.entomologia import EntomologiaQuarteiraoTrabalho as Q, EntomologiaVisitaDomiciliar as V

    ultimas = (db.select(db.func.max(V.id)).where(V.excluido_em.is_(None), V.data_visita <= ate)
               .group_by(V.data_visita, V.bloco, V.imovel))
    visitas = db.session.execute(
        db.select(V.data_visita, V.bloco, V.agente, db.func.count(V.id),
                  db.func.sum(db.case((V.larvas_encontradas.is_(True), 1), else_=0)))
        .where(V.id.in_(ultimas)).group_by(V.data_visita, V.bloco, V.agente))
    dias: dict = defaultdict(lambda: {"blocos": set(), "planos": {}, "agentes": set(), "imoveis": 0, "com_larva": 0})
    for dia, bloco, agente, imoveis, com_larva in visitas:
        conta = dias[dia]
        conta["blocos"].add(bloco)
        conta["imoveis"] += imoveis
        conta["com_larva"] += com_larva
        if agente:
            conta["agentes"].add(agente)
    planos = db.session.execute(db.select(Q.data, Q.bloco, Q.concluido_em).where(Q.data <= ate))
    for dia, bloco, concluido_em in planos:
        conta = dias[dia]
        conta["blocos"].add(bloco)
        # Dividido em Ls, o quarteirão só conclui quando todas as partes concluem.
        conta["planos"][bloco] = conta["planos"].get(bloco, True) and concluido_em is not None
    return [{"data": dia.isoformat(), "quarteiroes": len(conta["blocos"]), "concluidos": sum(conta["planos"].values()),
             "imoveis": conta["imoveis"], "com_larva": conta["com_larva"], "agentes": sorted(conta["agentes"])}
            for dia, conta in sorted(dias.items(), reverse=True)]


def _ordem_natural(texto) -> tuple:
    return tuple(int(parte) if parte.isdigit() else parte for parte in re.split(r"(\d+)", str(texto or "")))


def relatorio_csv(inicio: date, fim: date) -> str:
    """O relatório do escritório numa planilha: uma linha por dia e quarteirão."""
    grupos = [grupo for grupo, _t, _ in GRUPOS_RECIPIENTE]
    cabecalho = ["DATA", "SETOR", "QUARTEIRAO", "ATIVIDADE", "RESPONSAVEIS", "AGENTES", "CONCLUIDO",
                 "IMOVEIS PREVISTOS", "IMOVEIS VISITADOS", "TRABALHADOS", "FECHADOS", "DESOCUPADOS", "RECUSAS",
                 "TEMPORADA", "PARCIAIS", "RECUPERADOS", "COM LARVA", "TUBITOS", "REC. EXIST.", "REC. AGUA",
                 "REC. LARVA", "MECANICO", "ALTERNATIVO", "FOCAL", "NATULAR", "VECTOBAC",
                 *[f"RECIPIENTES {grupo}" for grupo in grupos]]
    linhas = []
    for dia in reversed(relatorio(inicio, fim)["dias"]):
        for q in dia["quarteiroes"]:
            responsaveis = " + ".join(p["responsavel"] + (f" ({NOME_PARTE[p['parte']]})" if p["parte"] else "")
                                      for p in q["planos"] if p["responsavel"])
            linhas.append([q["data"], q["setor"], q["quarteirao"],
                           " / ".join(ATIVIDADES.get(a, a) for a in q["atividades"]),
                           _texto_de_planilha(responsaveis), _texto_de_planilha(" + ".join(q["agentes"])),
                           "SIM" if q["concluido"] else "NAO", q["previstos"], q["imoveis"], q["trabalhados"],
                           q["fechados"], q["desocupados"], q["recusas"], q["temporada"], q["parciais"],
                           q["recuperados"], q["com_larva"], q["tubitos"], q["rec_existentes"], q["rec_agua"],
                           q["rec_larva"], q["mecanico"], q["alternativo"], q["focal"], q["natular"], q["vectobac"],
                           *[q["grupos"][grupo] for grupo in grupos]])
    return _csv(cabecalho, linhas)


def relatorio_casas_csv(inicio: date, fim: date, so_bloco: str | None = None) -> str:
    """O relatório do quarteirão aberto: uma linha por casa, com as que ficaram sem visita no dia."""
    sim = lambda valor: "SIM" if valor else "NAO"
    cabecalho = ["DATA", "SETOR", "QUARTEIRAO", "ORDEM", "LOGRADOURO", "NUMERO", "COMPLEMENTO", "SITUACAO", "HORA",
                 "AGENTE", "COM LARVA", "TUBITOS", "REC. EXIST.", "REC. AGUA", "REC. LARVA", "MECANICO",
                 "ALTERNATIVO", "FOCAL", "PRODUTO FOCAL", "RECUPERADO", "TIPOS DE RECIPIENTE", "OBSERVACAO"]
    linhas = []
    for dia in reversed(relatorio(inicio, fim, True, so_bloco)["dias"]):
        for q in dia["quarteiroes"]:
            for ordem, casa in enumerate(q["casas"], 1):
                linha = [q["data"], q["setor"], q["quarteirao"], ordem, _texto_de_planilha(casa["rua"]),
                         _texto_de_planilha(casa["numero"]), _texto_de_planilha(casa["complemento"])]
                if casa["situacao"]:
                    linha += [SITUACOES.get(casa["situacao"], casa["situacao"]), casa["hora"],
                              _texto_de_planilha(casa["agente"]), sim(casa["larva"]), casa["tubitos"],
                              casa["rec_existentes"], casa["rec_agua"], casa["rec_larva"], sim(casa["mecanico"]),
                              sim(casa["alternativo"]), sim(casa["focal"]), casa["produtos"],
                              sim(casa["recuperado"]), casa["recipientes"], _texto_de_planilha(casa["observacao"])]
                else:
                    linha += ["Sem visita"] + [""] * (len(cabecalho) - len(linha) - 1)
                linhas.append(linha)
    return _csv(cabecalho, linhas)

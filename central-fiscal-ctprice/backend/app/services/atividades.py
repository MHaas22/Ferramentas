"""Atividades do cartão CNPJ → o que a empresa emite e quais serviços presta.

Classificação pela estrutura oficial da CNAE 2.3 (IBGE/CONCLA): os dois primeiros dígitos da subclasse
são a divisão, e cada divisão pertence a uma seção.
  - Seção G (divisões 45 a 47): comércio → contribuinte do ICMS (IE obrigatória) → NF-e 55; o varejo
    (divisão 47) também vende a consumidor final → NFC-e 65.
  - Seção C (divisões 10 a 33): indústria de transformação → ICMS/IPI → NF-e 55.
  - Divisão 49 (transporte terrestre), grupos 49.3/49.2/49.1: transporte intermunicipal/interestadual é
    ICMS → CT-e 57 (carga) e CT-e OS 67 (passageiros/fretamento); a transportadora de carga também emite
    MDF-e 58. O transporte estritamente municipal é ISS (LC 116, subitem 16.01/16.02).
  - Demais divisões de serviço (seções F, H restante, I a S): ISS → NFS-e, com o subitem da Lista de
    Serviços (LC 116/2003) obtido da correlação CNAE × LC 116.

É sempre uma SUGESTÃO para o cadastro: o responsável fiscal confere antes de salvar.
"""
from __future__ import annotations

import re
from functools import lru_cache

from ..fiscal import lista_servicos

COMERCIO = range(45, 48)
INDUSTRIA = range(10, 34)
EXTRATIVA = range(5, 10)      # seção B: também contribuinte do ICMS
VAREJO = 47
# Seção I, divisão 56 (alimentação: restaurantes, bares, lanchonetes) — fornecimento de alimentação é ICMS
# (LC 87/96 art. 2º, I) e sai em NFC-e; não é serviço da LC 116.
ALIMENTACAO = 56

SECOES = [("A", 1, 3), ("B", 5, 9), ("C", 10, 33), ("D", 35, 35), ("E", 36, 39), ("F", 41, 43), ("G", 45, 47),
          ("H", 49, 53), ("I", 55, 56), ("J", 58, 63), ("K", 64, 66), ("L", 68, 68), ("M", 69, 75), ("N", 77, 82),
          ("O", 84, 84), ("P", 85, 85), ("Q", 86, 88), ("R", 90, 93), ("S", 94, 96), ("T", 97, 97), ("U", 99, 99)]


def secao(cnae: str) -> str | None:
    d = int(cnae[:2])
    return next((s for s, a, b in SECOES if a <= d <= b), None)


def _d(c: str) -> str:
    return re.sub(r"\D", "", c or "").zfill(7)


def tipo(cnae: str) -> str:
    """comercio | industria | transporte | alimentacao | servico | outro"""
    c = _d(cnae)
    div = int(c[:2])
    if div in COMERCIO:
        return "comercio"
    if div in INDUSTRIA or div in EXTRATIVA:
        return "industria"
    if div == 49 and c[:4] not in ("4911", "4912"):   # ferroviário fica fora (outro autorizador)
        return "transporte"
    if div == ALIMENTACAO:
        return "alimentacao"
    if div in (1, 2, 3):
        return "outro"   # agropecuária: produtor rural (NFA-e/NF-e de produtor), fora do escopo automático
    return "servico"


# ------------------------------------------------------------------ CNAE → subitem da LC 116
# Correlação por classe (5 primeiros dígitos) ou subclasse (7). Base: descrições oficiais da CNAE 2.3 e da
# Lista de Serviços anexa à LC 116/2003 (com LC 157/2016). Quando a classe não consta aqui, a sugestão vem
# por semelhança entre a descrição da atividade e a descrição do subitem (marcada como "por semelhança").
CORRELACAO: dict[str, list[str]] = {
    # J — informação e comunicação
    "62015": ["0101"], "62023": ["0102"], "62031": ["0104", "0105"], "62040": ["0106"],
    "62091": ["0107"], "63119": ["0103", "0109"], "63194": ["0103"], "63917": ["1007"],
    "59111": ["1303"], "59120": ["1303", "1302"], "59138": ["1303"], "59146": ["1202"], "59201": ["1302"],
    "73190": ["1706"], "73114": ["1706"], "73122": ["1706"], "73203": ["1701"],
    # M — atividades profissionais, científicas e técnicas
    "69117": ["1714"], "69125": ["2101"], "69206": ["1719", "1718"], "70204": ["1701", "1720"],
    "71111": ["0703"], "71120": ["0701", "0703"], "71197": ["0701", "0720"], "71201": ["1709"],
    "72100": ["1701"], "72207": ["1701"], "74102": ["2301"], "74200": ["1303"],
    "74901": ["1701"], "75001": ["0501"],
    # N — atividades administrativas e serviços complementares
    "78108": ["1705", "1704"], "78205": ["1705"], "78301": ["1705"],
    "80111": ["1102"], "80129": ["1102"], "80200": ["1102"], "80307": ["1102"],
    "81117": ["0710"], "81125": ["0710", "0711"], "81214": ["0710"], "81222": ["0710"], "81290": ["0710"],
    "81303": ["0711"], "82113": ["1702"], "82199": ["1702"], "82202": ["1702"], "82300": ["1710"],
    "82911": ["1722"], "82920": ["1405"], "82997": ["1702"], "77110": [], "77195": [],   # locação de bens móveis não é serviço (STF, SV 31)
    "79112": ["0902"], "79121": ["0902"], "79902": ["0903"],
    # F — construção
    "41204": ["0702"], "42111": ["0702"], "42120": ["0702"], "42138": ["0702"], "42219": ["0702"],
    "42227": ["0702"], "42995": ["0702"], "43118": ["0704"], "43126": ["0702"], "43134": ["0702"],
    "43193": ["0702"], "43215": ["0702", "1406"], "43223": ["0702", "1406"], "43291": ["0702"],
    "43304": ["0705", "0706"], "43916": ["0702"], "43991": ["0702", "0705"],
    # I — alojamento
    "55108": ["0901"], "55906": ["0901"],
    # P — educação
    "85112": ["0801"], "85121": ["0801"], "85139": ["0801"], "85201": ["0801"], "85317": ["0801"],
    "85325": ["0801"], "85333": ["0801"], "85414": ["0801"], "85422": ["0801"], "85503": ["0802"],
    "85911": ["0802"], "85929": ["0802"], "85937": ["0802"], "85996": ["0802"],
    # Q — saúde
    "86101": ["0403"], "86216": ["0403"], "86224": ["0403"], "86305": ["0401", "0402"],
    "86402": ["0402"], "86500": ["0408", "0410", "0416"], "86607": ["0401"], "86909": ["0402"],
    "87115": ["0417"], "87301": ["0417"],
    # R/S — artes, recreação, serviços pessoais
    "90019": ["1207", "1201"], "90027": ["1207"], "90035": ["1205"], "93131": ["0604"], "93191": ["1209"],
    "93298": ["1205", "1217"], "96025": ["0601", "0602"], "96033": ["2501"], "96092": ["0601", "0603"],
    "96017": ["1410"],
    # S — manutenção e reparação
    "95118": ["1401", "1402"], "95126": ["1401"], "95215": ["1401"], "95291": ["1401"],
    "33147": ["1401", "1406"], "33121": ["1401"], "33139": ["1401"], "33112": ["1401"], "33198": ["1401"],
    "33210": ["1406"], "33295": ["1406"], "45200": ["1401"], "45439": ["1401"],
    # K/L — financeiras, seguros, imobiliárias
    "66223": ["1001"], "66126": ["1002"], "68218": ["1005"], "68226": ["1712", "1005"],
        # H — transporte municipal, armazenagem, agenciamento
    "49299": ["1601"], "49221": ["1601"], "49230": ["1601"], "49302": ["1602"], "52117": ["1101"],
    "52125": ["1101"], "52290": ["2001"], "52508": ["1703"],
    # E — gestão de resíduos
    "38114": ["0709"], "38122": ["0709"], "38211": ["0709"], "39005": ["0712"],
}
CORRELACAO_SUBCLASSE: dict[str, list[str]] = {
    "4930201": ["1602"],            # carga municipal (frete dentro do município): ISS
    "4930202": [],                  # carga intermunicipal/interestadual: ICMS (CT-e), não ISS
    "4930203": [], "4930204": [],   # produtos perigosos / mudanças intermunicipais
    "4520001": ["1401"], "4520002": ["1401"], "4520003": ["1401"], "4520004": ["1401"],
    "4520005": ["1401"], "4520006": ["1401"], "4520007": ["1406"], "4520008": ["1401"],
    "8299799": ["1702"], "8630504": ["0412"], "8630501": ["0401"], "8630502": ["0401"],
    "8630503": ["0401"], "8650004": ["0408"], "8650002": ["0410"], "8650003": ["0416"],
}


@lru_cache
def _subitens() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for s in lista_servicos.buscar_servicos(limite=10_000):
        out.setdefault(s["codigo"][:4], []).append(s)
    return out


_STOP = set("de da do das dos e em para a o as os com sem por ou na no nas nos outras outros nao especificadas "
            "especificados anteriormente atividades atividade servicos servico".split())


def _palavras(t: str) -> set[str]:
    from ..fiscal.lista_servicos import _sem_acento
    return {w for w in re.findall(r"[a-z]{4,}", _sem_acento(t or "")) if w not in _STOP}


def _por_semelhanca(descricao: str, limite: int = 2) -> list[str]:
    alvo = _palavras(descricao)
    if not alvo:
        return []
    notas = []
    for sub, lst in _subitens().items():
        txt = " ".join(filter(None, [lst[0].get("subitem"), *(x["descricao"] for x in lst)]))
        comuns = alvo & _palavras(txt)
        if len(comuns) >= 2 or (len(alvo) <= 2 and comuns):
            notas.append((len(comuns) / len(alvo), sub))
    notas.sort(reverse=True)
    return [s for n, s in notas[:limite] if n >= 0.34]


def servicos_do_cnae(cnae: str, descricao: str | None = None) -> tuple[list[dict], str]:
    """Códigos da lista nacional (cTribNac, 6 dígitos) sugeridos para a atividade, e a origem da sugestão."""
    c = _d(cnae)
    if c in CORRELACAO_SUBCLASSE:
        subs, origem = CORRELACAO_SUBCLASSE[c], "correlacao"
    elif c[:5] in CORRELACAO:
        subs, origem = CORRELACAO[c[:5]], "correlacao"
    else:
        subs, origem = _por_semelhanca(descricao or ""), "semelhanca"
    out = []
    for sub in subs:
        for s in _subitens().get(sub, []):
            if s["codigo"].endswith("01") or len(_subitens()[sub]) == 1:   # o desdobro "01" é o próprio subitem
                out.append({"codigo": s["codigo"], "descricao": s["descricao"]})
                break
    return out, origem


def analisar(cnae_principal: str | None, descricao_principal: str | None, secundarios: list[dict]) -> dict:
    """Resumo para o cadastro do emissor: tipos de atividade, modelos a habilitar e serviços sugeridos."""
    atividades = []
    lista = [{"codigo": cnae_principal, "descricao": descricao_principal, "principal": True}] if cnae_principal else []
    lista += [{"codigo": s.get("codigo"), "descricao": s.get("descricao"), "principal": False} for s in secundarios or []]
    vistos: set[str] = set()
    servicos: dict[str, dict] = {}
    for a in lista:
        if not a["codigo"] or _d(a["codigo"]) in vistos or not int(_d(a["codigo"])):
            continue
        c = _d(a["codigo"])
        vistos.add(c)
        t = tipo(c)
        sug, origem = servicos_do_cnae(c, a["descricao"]) if t in ("servico", "transporte") else ([], None)
        for s in sug:
            s2 = servicos.setdefault(s["codigo"], {**s, "cnaes": [], "origem": origem})
            s2["cnaes"].append(c)
            if origem == "correlacao":
                s2["origem"] = "correlacao"
        atividades.append({"cnae": c, "descricao": a["descricao"], "principal": a["principal"], "tipo": t,
                           "secao": secao(c), "servicos": [s["codigo"] for s in sug], "origem": origem})
    tipos = {a["tipo"] for a in atividades}
    comercio = bool(tipos & {"comercio", "industria", "alimentacao"})
    varejo = any(int(a["cnae"][:2]) == VAREJO or a["tipo"] == "alimentacao" for a in atividades)
    transporte_carga = any(a["cnae"][:4] == "4930" for a in atividades)
    transporte_pass = any(a["cnae"][:4] in ("4921", "4922", "4929") for a in atividades)
    servico = bool(servicos) or "servico" in tipos
    modelos = (["NFSE"] if servico else []) + (["55"] if comercio else []) + (["65"] if varejo else []) \
        + (["57", "58"] if transporte_carga else []) + (["67"] if transporte_pass else [])
    return {
        "atividades": atividades,
        "comercio": comercio, "servico": servico, "varejo": varejo,
        "modelos_sugeridos": modelos,
        "precisa_ie": comercio or transporte_carga or transporte_pass,
        "servicos_sugeridos": sorted(servicos.values(), key=lambda s: s["codigo"]),
    }

"""Painel de Notas Fiscais (sistema "Lucros, Pro-labore e Notas Fiscais") espelhado na Central.

O painel é a fonte das notas de cada empresa: emitente, tipo de nota, tomador, valor mensal. A revisão diária lê o
painel e grava aqui o retrato, uma linha por nota do painel. A Central compara esse retrato com o próprio cadastro:

* nota que entrou ou saiu do painel vira alerta no Painel da Central até alguém marcar como revisada
  (a primeira revisão é só a base e não gera alerta de inclusão);
* cada nota ativa mostra o que falta na Central para emitir: emissor, certificado A1, CNPJ do tomador, tomador,
  valor e programação. O calendário do escritório é NFS-e no dia 19 e NF-e (vendas) no dia 20.

Aluguel (imóveis, máquinas) não tem NFS-e nem NF-e: fica no retrato, sem pendência de cadastro.
"""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Certificate, Customer, Issuer, PainelNota, RecurrenceRule, ServiceProfile, utcnow
from ..fiscal.catalogo import NFE_UFS
from ..models_fiscal import Product
from ..security import cnpj_valido
from . import audit
from .emission import tz

DIA_PROGRAMACAO = {"servicos": 19, "vendas": 20}
TIPOS = {"servicos": "Serviços (NFS-e)", "vendas": "Vendas (NF-e)", "rurais": "Vendas rurais (NFP)",
         "maquinas": "Locação de máquinas/veículos", "imoveis": "Locação de imóveis"}
SEM_NOTA = ("imoveis", "maquinas")
CAMPOS = ("cnpj_emissor", "razao", "grupo", "uf", "tipo", "tomador", "tomador_cnpj", "valor", "frequencia", "encerrado")
EXTRAS = ("cidade", "regime", "descricao", "historico", "tomador_dados", "emitidas")
# Dados do tomador que o painel mostra (vêm da empresa do tomador no painel ou de campos tomadorXxx da nota)
INFO_TOMADOR = ("razao", "grupo", "uf", "cidade", "ie", "email", "telefone")
_RE_CAMPO_TOMADOR = re.compile(r"tomador_?(razao|grupo|uf|cidade|ie|inscricao_?estadual|email|telefone)", re.I)
HORAS_SEM_REVISAO = 36
_RE_CNPJ = re.compile(r"\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}")


# Correção feita na tela da Central (CNPJ do tomador, valor mensal) quando o painel não traz o dado. Fica em
# dados["correcao"] = {campo: {"valor": novo, "painel": o que o painel tinha}, "por", "em"} e vale enquanto o painel
# continuar como estava; a revisão diária devolve a correção ao painel. Painel com o mesmo dado: cumprida, sai.
# Painel com outro dado: o painel manda e a correção sai.
CORRIGIVEIS = ("tomador_cnpj", "valor")


class RevisaoRecusada(Exception):
    """Lista do painel suspeita (vazia ou sem a maior parte das notas): nada é gravado."""


def _dig(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


def _valor(v) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _tomador_cnpj(data: dict) -> str | None:
    """CNPJ do tomador: um campo com "cnpj"/"cpf"/"documento" no nome (fora o do emitente) ou um CNPJ no texto."""
    for k, v in data.items():
        if k != "empresaId" and re.search(r"cnpj|cpf|documento", k, re.I) and not isinstance(v, (dict, list)):
            d = _dig(v)
            if len(d) in (11, 14):
                return d
    m = _RE_CNPJ.search(str(data.get("tomadores") or data.get("tomador") or ""))
    return _dig(m.group()) if m else None


def _tomador_dados(data: dict, empresa: dict) -> dict:
    """Dados do tomador no painel: os da empresa do tomador (mesmo CNPJ) e, por cima, campos tomadorXxx da nota."""
    out = {k: str(empresa[k]).strip() for k in INFO_TOMADOR if empresa.get(k) not in (None, "")}
    for k, v in data.items():
        m = _RE_CAMPO_TOMADOR.fullmatch(k)
        if m and v not in (None, "") and not isinstance(v, (dict, list)):
            chave = m.group(1).lower().replace("_", "")
            out["ie" if chave.startswith("inscricao") else chave] = str(v).strip()
    return {k: v for k, v in out.items() if v}


def para_cliente(td: dict, cliente: Customer | None = None) -> dict:
    """Campos do cliente.salvar que os dados do tomador no painel preenchem. Com cliente já cadastrado, só o que
    está vazio nele (o painel completa, não troca o que a Central já tem). Endereço continua vindo da Receita."""
    out: dict[str, str] = {}
    ie = str(td.get("ie") or "").strip()
    if ie.upper() == "ISENTO":
        out.update(inscricao_estadual="ISENTO", ind_ie_dest="2")
    elif 2 <= len(_dig(ie)) <= 14:
        out.update(inscricao_estadual=_dig(ie), ind_ie_dest="1")
    email = next((p for p in re.split(r"[;,\s]+", str(td.get("email") or "")) if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", p)),
                 None)
    if email:
        out["email"] = email.lower()
    if len(_dig(td.get("telefone"))) >= 10:
        out["telefone"] = _dig(td.get("telefone"))
    if cliente is not None:
        if getattr(cliente, "inscricao_estadual", None):
            out.pop("inscricao_estadual", None)
            out.pop("ind_ie_dest", None)
        for k in ("email", "telefone"):
            if getattr(cliente, k, None):
                out.pop(k, None)
    return out


def de_painel(conteudo) -> list[dict]:
    """Converte o que foi lido do painel no formato da revisão.

    Aceita {"notas": [...], "empresas": [...]} com os documentos como o banco do painel devolve ({"id", "data"}),
    ou uma lista já no formato da revisão (id, cnpj_emissor, tipo, tomador, tomador_cnpj, valor...).
    Exemplos fictícios do painel ficam de fora.
    """
    if isinstance(conteudo, list):
        notas, empresas = conteudo, []
    else:
        notas, empresas = conteudo.get("notas") or [], conteudo.get("empresas") or []
    emp = {}
    for e in empresas:
        d = e.get("data", e)
        if _dig(d.get("cnpj")):
            emp[_dig(d.get("cnpj"))] = d
    out = []
    for n in notas:
        if "data" not in n:  # já no formato da revisão
            x = dict(n)
            x["cnpj_emissor"] = _dig(x.get("cnpj_emissor") or x.get("cnpj"))
            x["tomador_cnpj"] = _dig(x.get("tomador_cnpj")) or None
            out.append(x)
            continue
        d, oid = n["data"], str(n.get("id") or "")
        if oid.startswith("ex-") or "EXEMPLO FICT" in str(d.get("obs") or "").upper():
            continue
        cnpj = _dig(d.get("empresaId"))
        e = emp.get(cnpj, {})
        tc = _tomador_cnpj(d)
        out.append({"id": oid, "cnpj_emissor": cnpj, "razao": e.get("razao"), "grupo": e.get("grupo"),
                    "uf": e.get("uf"), "cidade": e.get("cidade"), "regime": e.get("regime"), "tipo": d.get("tipo"),
                    "tomador": d.get("tomadores"), "tomador_cnpj": tc, "valor": d.get("valor"),
                    "frequencia": d.get("frequencia"), "encerrado": bool(d.get("encerrado")),
                    "descricao": d.get("descricao"), "historico": d.get("historico"),
                    "emitidas": sorted(k for k, v in (d.get("emissoes") or {}).items() if v) or None,
                    "tomador_dados": _tomador_dados(d, emp.get(tc or "", {})) or None})
    return out


def empresas_para_ler(db: Session, tenant_id, conteudo) -> list[str]:
    """Documentos da coleção de empresas que a revisão precisa ler: a empresa das notas que a Central ainda não
    conhece e a empresa de cada tomador com CNPJ (é dela que o painel tira grupo, IE e contato do tomador)."""
    if not isinstance(conteudo, dict):
        return []
    lidas = {str(e.get("id")) for e in conteudo.get("empresas") or []}
    conhecidas = set(db.scalars(select(PainelNota.cnpj_emissor).where(PainelNota.tenant_id == tenant_id,
                                                                      PainelNota.razao.is_not(None))))
    out: list[str] = []
    for n in conteudo.get("notas") or []:
        d, oid = n.get("data") or {}, str(n.get("id") or "")
        eid = str(d.get("empresaId") or "")
        if not eid or oid.startswith("ex-") or "EXEMPLO FICT" in str(d.get("obs") or "").upper():
            continue
        if _dig(eid) not in conhecidas and eid not in lidas and eid not in out:
            out.append(eid)
        tc = _tomador_cnpj(d)
        if tc and len(tc) == 14 and f"hub-{tc}" not in lidas and f"hub-{tc}" not in out:
            out.append(f"hub-{tc}")
    return out


def contexto_automacao(db: Session):
    """Contexto da chave de automação de perfil admin (a revisão diária roda com ela)."""
    from ..deps import Ctx
    from ..models import AutomationKey, User
    k = db.scalar(select(AutomationKey).where(AutomationKey.ativa.is_(True), AutomationKey.perfil == "admin")
                  .order_by(AutomationKey.created_at))
    if k is None:
        raise RevisaoRecusada("não há chave de automação de perfil admin ativa para a revisão diária")
    return Ctx(user=db.get(User, k.user_id), session=None, tenant_id=k.tenant_id, role=k.perfil, ip="127.0.0.1")


def _campos(d: dict) -> dict:
    c = {k: d.get(k) for k in CAMPOS}
    c["cnpj_emissor"] = _dig(c["cnpj_emissor"])
    c["tomador_cnpj"] = _dig(c["tomador_cnpj"]) or None
    c["valor"] = _valor(c["valor"])
    c["encerrado"] = bool(c["encerrado"])
    c["tipo"] = str(c["tipo"] or "").strip().lower() or "servicos"
    for k in ("razao", "grupo", "tomador", "frequencia"):
        c[k] = (str(c[k]).strip()[:300] or None) if c[k] not in (None, "") else None
    c["razao"] = c["razao"][:200] if c["razao"] else None
    c["grupo"] = c["grupo"][:120] if c["grupo"] else None
    c["frequencia"] = c["frequencia"][:40] if c["frequencia"] else None
    c["uf"] = str(c["uf"]).strip().upper()[:2] if c["uf"] else None
    return c


def _norm(campo: str, v):
    if campo == "valor":
        x = _valor(v)
        return str(x) if x is not None else None
    return _dig(v) or None


def _aplicar_correcao(c: dict, correcao: dict | None) -> dict:
    """Aplica na leitura do painel a correção feita na Central; devolve a parte da correção que continua valendo."""
    fica = {}
    for k in CORRIGIVEIS:
        cor = (correcao or {}).get(k)
        if not isinstance(cor, dict) or cor.get("valor") in (None, ""):
            continue
        lido = _norm(k, c[k])
        if lido == _norm(k, cor["valor"]):   # o painel já traz o dado corrigido
            continue
        if lido == _norm(k, cor.get("painel")):   # painel ainda como estava: vale a correção
            c[k] = _valor(cor["valor"]) if k == "valor" else _dig(cor["valor"])
            fica[k] = cor
        # painel mudou para outro dado: o painel manda
    if fica:
        fica.update({m: correcao[m] for m in ("por", "em") if correcao.get(m)})
    return fica


def sincronizar(db: Session, tenant_id, notas: list[dict], *, agora: dt.datetime | None = None,
                permitir_remocao_em_massa: bool = False) -> dict:
    """Grava o retrato do painel e devolve o que mudou (novas, removidas, alteradas)."""
    agora = agora or utcnow()
    validas = [d for d in notas if d.get("id") and len(_dig(d.get("cnpj_emissor"))) in (11, 14)]
    if not validas:
        raise RevisaoRecusada("a leitura do painel veio vazia; nada foi gravado para não dar todas as notas como removidas")
    atuais = {n.origem_id: n for n in db.scalars(select(PainelNota).where(PainelNota.tenant_id == tenant_id))}
    ativas = [n for n in atuais.values() if n.removida_em is None]
    ids = {str(d["id"]) for d in validas}
    sumiram = [n for n in ativas if n.origem_id not in ids]
    if len(sumiram) > 5 and len(sumiram) > len(ativas) / 2 and not permitir_remocao_em_massa:
        raise RevisaoRecusada(f"a leitura do painel não trouxe {len(sumiram)} de {len(ativas)} notas; parece leitura "
                              "incompleta, nada foi gravado")
    base = not atuais
    novas, alteradas, voltaram = [], [], []
    irmas = {x.cnpj_emissor: x for x in atuais.values() if x.razao}  # dados da empresa já conhecidos
    for d in validas:
        oid = str(d["id"])[:80]
        c = _campos(d)
        extra = {k: d.get(k) for k in EXTRAS if d.get(k) not in (None, "", [])}
        n = atuais.get(oid)
        irma = irmas.get(c["cnpj_emissor"])
        if n is None and irma is not None:  # nota nova de empresa já conhecida: aproveita razão, grupo, UF...
            for k in ("razao", "grupo", "uf"):
                if c[k] is None:
                    c[k] = getattr(irma, k)
            for k in ("cidade", "regime"):
                if k not in extra and (irma.dados or {}).get(k):
                    extra[k] = irma.dados[k]
        if n is None:
            n = PainelNota(tenant_id=tenant_id, origem_id=oid, incluida_em=agora, visto_em=agora, dados=extra, **c)
            if base:
                n.revisada_em = agora
            db.add(n)
            atuais[oid] = n
            novas.append(oid)
            continue
        for k in ("razao", "grupo", "uf"):  # leitura sem os dados da empresa não apaga o que já se sabe
            if c[k] is None:
                c[k] = getattr(n, k)
        for k in ("cidade", "regime"):
            if k not in extra and (n.dados or {}).get(k):
                extra[k] = n.dados[k]
        if (n.dados or {}).get("tomador_dados") and n.tomador_cnpj == c["tomador_cnpj"]:
            # leitura sem a empresa do tomador: mantém o que se sabe, o que veio agora prevalece
            extra["tomador_dados"] = {**n.dados["tomador_dados"], **(extra.get("tomador_dados") or {})}
        cor = _aplicar_correcao(c, (n.dados or {}).get("correcao"))
        if cor:
            extra["correcao"] = cor
        mudou = [k for k in CAMPOS if getattr(n, k) != c[k]]
        for k in mudou:
            setattr(n, k, c[k])
        if mudou:
            n.alterada_em = agora
            alteradas.append({"id": oid, "campos": mudou})
        if n.removida_em is not None:  # voltou ao painel: é inclusão de novo
            n.removida_em, n.revisada_em, n.revisada_por, n.incluida_em = None, None, None, agora
            voltaram.append(oid)
        n.visto_em, n.dados = agora, extra
    for n in sumiram:
        n.removida_em, n.revisada_em, n.revisada_por = agora, None, None
    resumo = {"total": len(validas), "base": base, "novas": [] if base else novas, "carregadas": len(novas) if base else 0,
              "voltaram": voltaram, "removidas": [n.origem_id for n in sumiram], "alteradas": alteradas}
    audit.registrar(db, "painel_notas.revisado", tenant_id=tenant_id, detalhes=resumo)
    db.commit()
    return resumo


def _contexto(db: Session, tenant_id) -> dict:
    agora = utcnow()
    emissores = {i.cnpj: i for i in db.scalars(select(Issuer).where(Issuer.tenant_id == tenant_id))}
    com_cert = set(db.scalars(select(Certificate.issuer_id).where(Certificate.tenant_id == tenant_id,
                                                                  Certificate.ativo.is_(True),
                                                                  Certificate.not_after > agora)))
    tomadores = {}
    for c in db.scalars(select(Customer).where(Customer.tenant_id == tenant_id, Customer.documento.is_not(None))):
        tomadores[(c.issuer_id, c.documento)] = c.id
    regras = set()
    for r in db.scalars(select(RecurrenceRule).where(RecurrenceRule.tenant_id == tenant_id,
                                                     RecurrenceRule.status == "ativa")).unique():
        regras.add((r.issuer_id, None))
        regras.add((r.issuer_id, r.customer_id))
    servicos = set(db.scalars(select(ServiceProfile.issuer_id).where(ServiceProfile.tenant_id == tenant_id)))
    produtos = set(db.scalars(select(Product.issuer_id).where(Product.tenant_id == tenant_id)))
    return {"emissores": emissores, "com_cert": com_cert, "tomadores": tomadores, "regras": regras,
            "servicos": servicos, "produtos": produtos}


def situacao(n: PainelNota) -> str:
    if n.removida_em is not None:
        return "removida"
    if n.encerrado:
        return "encerrada"
    if n.tipo in SEM_NOTA:
        return "sem_nota"
    return "ativa"


def pendencias_da_nota(n: PainelNota, ctx: dict) -> list[str]:
    if situacao(n) != "ativa":
        return []
    p = []
    em = ctx["emissores"].get(n.cnpj_emissor)
    if em is None:
        if n.tipo == "vendas" and (n.uf or "MS") not in NFE_UFS:
            p.append(f"NF-e de empresa de {n.uf}: a Central ainda não tem a ligação com a SEFAZ-{n.uf}")
        elif n.tipo == "vendas" and (n.uf or "MS") != "MS":
            p.append("emissor não cadastrado na Central")
        elif (n.uf or "MS") != "MS":
            p.append(f"empresa de {n.uf}: confirmar se o município emite pela NFS-e Nacional e cadastrar o emissor")
        else:
            p.append("emissor não cadastrado na Central")
    elif em.id not in ctx["com_cert"]:
        p.append("falta o certificado A1 (enviar pela tela Cadastros › Emissores)")
    if em is not None and n.tipo == "servicos" and em.id not in ctx["servicos"]:
        p.append("nenhum serviço cadastrado para o emissor")
    if em is not None and n.tipo == "vendas" and em.id not in ctx["produtos"]:
        p.append("nenhum produto cadastrado para o emissor (NF-e precisa também da regra tributária)")
    if n.tomador_cnpj and em is not None and ctx["tomadores"].get((em.id, n.tomador_cnpj)) is None:
        p.append("tomador ainda não cadastrado para este emissor")
    return p


def falta_no_painel(n: PainelNota) -> list[str]:
    """O que só o painel de Emissão de Notas Fiscais pode resolver: a Central não inventa tomador nem valor."""
    if situacao(n) != "ativa":
        return []
    p = []
    if not n.tomador_cnpj:
        p.append("CNPJ do tomador")
    # nota sem valor fixo que já saiu neste mês não falta nada: o valor volta a ser cobrado no mês seguinte
    if n.valor is None and f"{utcnow().astimezone(tz()):%Y-%m}" not in ((n.dados or {}).get("emitidas") or []):
        p.append("valor mensal")
    return p


def lista(db: Session, tenant_id) -> dict:
    ctx = _contexto(db, tenant_id)
    linhas = []
    for n in db.scalars(select(PainelNota).where(PainelNota.tenant_id == tenant_id)
                        .order_by(PainelNota.grupo, PainelNota.razao, PainelNota.origem_id)):
        st = situacao(n)
        em = ctx["emissores"].get(n.cnpj_emissor)
        novidade = None if n.revisada_em is not None else ("removida" if n.removida_em else "nova")
        linhas.append({
            "id": str(n.id), "origem_id": n.origem_id, "cnpj_emissor": n.cnpj_emissor, "razao": n.razao,
            "grupo": n.grupo, "uf": n.uf, "tipo": n.tipo, "tipo_nome": TIPOS.get(n.tipo, n.tipo), "tomador": n.tomador,
            "tomador_cnpj": n.tomador_cnpj, "tomador_dados": (n.dados or {}).get("tomador_dados"),
            "valor": str(n.valor) if n.valor is not None else None,
            "frequencia": n.frequencia, "situacao": st, "novidade": novidade,
            "emissor_id": str(em.id) if em else None, "dia_programacao": DIA_PROGRAMACAO.get(n.tipo),
            "pendencias": pendencias_da_nota(n, ctx), "falta_no_painel": falta_no_painel(n),
            "correcao": (n.dados or {}).get("correcao") or None, "incluida_em": n.incluida_em.isoformat(),
            "removida_em": n.removida_em.isoformat() if n.removida_em else None,
            "alterada_em": n.alterada_em.isoformat() if n.alterada_em else None,
        })
    ultima = db.scalar(select(func.max(PainelNota.visto_em)).where(PainelNota.tenant_id == tenant_id))
    return {"ultima_revisao": ultima.isoformat() if ultima else None, "notas": linhas}


def revisar(db: Session, tenant_id, nota_id, user_id) -> PainelNota | None:
    n = db.scalar(select(PainelNota).where(PainelNota.tenant_id == tenant_id, PainelNota.id == nota_id))
    if n is None:
        return None
    n.revisada_em, n.revisada_por = utcnow(), user_id
    audit.registrar(db, "painel_notas.novidade_revisada", tenant_id=tenant_id, user_id=user_id, entidade="painel_nota",
                    entidade_id=n.id, detalhes={"origem_id": n.origem_id, "removida": n.removida_em is not None})
    db.commit()
    return n


class CorrecaoInvalida(ValueError):
    pass


def _nota(db: Session, tenant_id, nota_id) -> PainelNota | None:
    return db.scalar(select(PainelNota).where(PainelNota.tenant_id == tenant_id, PainelNota.id == nota_id))


def cadastrar_tomador(db: Session, ctx, n: PainelNota) -> dict:
    """Cadastra (pela Receita) ou completa o tomador da nota no emissor dela, como a revisão diária faz."""
    from ..api.automacao import executar_um
    if not n.tomador_cnpj:
        return {"ok": False, "erro": "a nota não tem CNPJ do tomador"}
    em = db.scalar(select(Issuer).where(Issuer.tenant_id == n.tenant_id, Issuer.cnpj == n.cnpj_emissor))
    if em is None:
        return {"ok": False, "erro": "o emissor ainda não está cadastrado na Central"}
    cli = db.scalar(select(Customer).where(Customer.tenant_id == n.tenant_id, Customer.issuer_id == em.id,
                                           Customer.documento == n.tomador_cnpj))
    campos = para_cliente((n.dados or {}).get("tomador_dados") or {}, cli)
    if cli is not None and not campos:
        return {"ok": True, "id": str(cli.id), "ja_cadastrado": True}
    r = executar_um(db, ctx, "cliente.salvar", {"cnpj_emissor": em.cnpj, "cpf_cnpj": n.tomador_cnpj, **campos},
                    aplicar=True)
    if not r.get("ok"):
        db.rollback()
    return r


def corrigir(db: Session, ctx, nota_id, *, tomador_cnpj: str | None = None, valor=None) -> dict | None:
    """Correção manual, na tela da Central, do que falta no painel. Vale já; a revisão diária devolve ao painel."""
    n = _nota(db, ctx.tenant_id, nota_id)
    if n is None:
        return None
    if situacao(n) != "ativa":
        raise CorrecaoInvalida("só nota ativa no painel pode ser corrigida")
    cor = {k: v for k, v in ((n.dados or {}).get("correcao") or {}).items() if k in CORRIGIVEIS}
    novo: dict = {}
    if tomador_cnpj not in (None, ""):
        d = re.sub(r"[^0-9A-Za-z]", "", str(tomador_cnpj)).upper()
        if not ((len(d) == 14 and cnpj_valido(d)) or (len(d) == 11 and d.isdigit())):
            raise CorrecaoInvalida("CNPJ (ou CPF) do tomador inválido")
        novo["tomador_cnpj"] = d
    if valor not in (None, ""):
        v = _valor(str(valor).replace(".", "").replace(",", ".") if isinstance(valor, str) and "," in valor else valor)
        if v is None or v <= 0:
            raise CorrecaoInvalida("valor mensal inválido")
        novo["valor"] = v
    if not novo:
        raise CorrecaoInvalida("informe o CNPJ do tomador ou o valor mensal")
    dados = dict(n.dados or {})
    for k, v in novo.items():
        base = cor[k]["painel"] if k in cor else (str(getattr(n, k)) if getattr(n, k) is not None else None)
        cor[k] = {"valor": str(v), "painel": base}
        if k == "tomador_cnpj" and v != n.tomador_cnpj:
            dados.pop("tomador_dados", None)  # eram do tomador anterior
        setattr(n, k, v)
    cor.update(por=getattr(ctx.user, "nome", None), em=utcnow().isoformat())
    dados["correcao"] = cor
    n.dados, n.alterada_em = dados, utcnow()
    audit.registrar(db, "painel_notas.corrigida", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="painel_nota",
                    entidade_id=n.id, detalhes={"origem_id": n.origem_id, **{k: str(v) for k, v in novo.items()}})
    db.commit()
    out = {"ok": True, "corrigido": sorted(novo)}
    if "tomador_cnpj" in novo:
        out["tomador"] = cadastrar_tomador(db, ctx, n)
    return out


def _cnpj_f(c: str) -> str:
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}" if len(c) == 14 else c


def correcoes_para_o_painel(db: Session, tenant_id) -> list[dict]:
    """O que a revisão diária grava no painel: as correções feitas na Central que o painel ainda não tem."""
    out = []
    for n in db.scalars(select(PainelNota).where(PainelNota.tenant_id == tenant_id, PainelNota.removida_em.is_(None))):
        cor = (n.dados or {}).get("correcao") or {}
        item = {}
        if "tomador_cnpj" in cor:
            nome = _RE_CNPJ.sub("", re.sub(r"\(\s*CNPJ[^)]*\)", "", n.tomador or "")).strip(" -()")
            if not nome:
                c = db.scalar(select(Customer).join(Issuer, Customer.issuer_id == Issuer.id)
                              .where(Customer.tenant_id == tenant_id, Issuer.cnpj == n.cnpj_emissor,
                                     Customer.documento == n.tomador_cnpj))
                nome = (getattr(c, "razao_social", None) or getattr(c, "nome", None) or "").strip() if c else ""
            doc = "CPF" if len(n.tomador_cnpj or "") == 11 else "CNPJ"
            item["tomadores"] = f"{nome} ({doc} {_cnpj_f(n.tomador_cnpj)})".strip()
        if "valor" in cor and n.valor is not None:
            item["valor"] = float(n.valor)
        if item:
            out.append({"id": n.origem_id, **item, "por": cor.get("por"), "em": cor.get("em")})
    return out


REGIME = {"simples nacional": "3", "mei": "2", "lucro presumido": "1", "lucro real": "1"}


def revisao_diaria(db: Session, conteudo, *, cadastrar: bool = True, pausa_s: float = 1.0) -> dict:
    """Revisão diária: grava o retrato do painel e cadastra o que dá para cadastrar sozinho.

    Emissor novo de MS (NFS-e ou NF-e) entra pelo mesmo caminho do cadastro automático da Automação (Receita,
    nasce em produção como na tela); tomador com CNPJ no painel entra pela Receita, com IE, e-mail e telefone que o
    painel traz do tomador (cliente já cadastrado só ganha o que estiver vazio nele). Certificado, regra tributária
    continuam com as pessoas. A programação NÃO é criada aqui: vem do outro sistema
    (nota.preparar da Automação), só para as notas que ele escolher emitir no período. Roda com a chave de automação de perfil admin.
    """
    import time

    from ..api.automacao import executar_um
    from ..api.automacao_nota import emissor_automatico

    ctx = contexto_automacao(db)
    notas = de_painel(conteudo)
    resumo = sincronizar(db, ctx.tenant_id, notas)
    resumo.update(emissores_cadastrados=[], emissores_nao_cadastrados=[], tomadores_cadastrados=[],
                  tomadores_completados=[], tomadores_nao_cadastrados=[])
    if cadastrar:
        ativas = [n for n in db.scalars(select(PainelNota).where(PainelNota.tenant_id == ctx.tenant_id))
                  if situacao(n) == "ativa" and n.tipo in ("servicos", "vendas")]
        tentados: set[str] = set()
        for n in ativas:
            uf_ok = (n.uf or "MS") == "MS" or (n.tipo == "vendas" and n.uf in NFE_UFS)
            if n.cnpj_emissor in tentados or not uf_ok or len(n.cnpj_emissor) != 14:
                continue
            if db.scalar(select(Issuer.id).where(Issuer.tenant_id == ctx.tenant_id, Issuer.cnpj == n.cnpj_emissor)):
                continue
            tentados.add(n.cnpj_emissor)
            avisos: list[str] = []
            try:
                em, info = emissor_automatico(db, ctx, n.cnpj_emissor, "NFSE" if n.tipo == "servicos" else "55", avisos,
                                              consultar_ie=True,
                                              regime_informado=REGIME.get(str(n.dados.get("regime") or "").lower()))
            except Exception as ex:  # noqa: BLE001 — uma empresa com problema não para a revisão
                em, info = None, {"motivo": f"{type(ex).__name__}: {ex}"[:300]}
            if em is None:
                db.rollback()
                resumo["emissores_nao_cadastrados"].append({"cnpj": n.cnpj_emissor, "motivo": info.get("motivo")})
            else:
                db.commit()
                resumo["emissores_cadastrados"].append({"cnpj": n.cnpj_emissor, "razao": info.get("razao_social")})
            time.sleep(pausa_s)
        ctx_cad = _contexto(db, ctx.tenant_id)
        dados_tomador: dict[tuple, dict] = {}  # várias notas do mesmo tomador: junta o que cada uma traz
        for n in ativas:
            if n.tomador_cnpj:
                k = (n.cnpj_emissor, n.tomador_cnpj)
                dados_tomador[k] = {**dados_tomador.get(k, {}),
                                    **{c: v for c, v in ((n.dados or {}).get("tomador_dados") or {}).items() if v}}
        feitos: set[tuple] = set()
        for n in ativas:
            em = ctx_cad["emissores"].get(n.cnpj_emissor)
            if em is None or not n.tomador_cnpj or (em.id, n.tomador_cnpj) in feitos:
                continue
            feitos.add((em.id, n.tomador_cnpj))
            cid = ctx_cad["tomadores"].get((em.id, n.tomador_cnpj))
            campos = para_cliente(dados_tomador.get((n.cnpj_emissor, n.tomador_cnpj), {}),
                                  db.get(Customer, cid) if cid else None)
            if cid and not campos:  # já cadastrado e nada a completar
                continue
            r = executar_um(db, ctx, "cliente.salvar", {"cnpj_emissor": em.cnpj, "cpf_cnpj": n.tomador_cnpj, **campos},
                            aplicar=True)
            if r.get("ok"):
                ctx_cad["tomadores"][(em.id, n.tomador_cnpj)] = r.get("id")
                resumo["tomadores_completados" if cid else "tomadores_cadastrados"].append(
                    {"emissor": em.cnpj, "tomador": n.tomador_cnpj, "campos_do_painel": sorted(campos)})
            else:
                db.rollback()
                resumo["tomadores_nao_cadastrados"].append({"emissor": em.cnpj, "tomador": n.tomador_cnpj,
                                                            "motivo": r.get("erro")})
            time.sleep(pausa_s)
    linhas = lista(db, ctx.tenant_id)["notas"]
    resumo["empresas_com_pendencia"] = len({x["cnpj_emissor"] for x in linhas
                                             if x["situacao"] == "ativa" and x["pendencias"]})
    resumo["notas_com_falta_no_painel"] = sum(1 for x in linhas if x["falta_no_painel"])
    return resumo


def _nomes(linhas: list[dict]) -> str:
    nomes = sorted({x["razao"] or x["cnpj_emissor"] for x in linhas})
    return ", ".join(nomes[:3]) + (f" e mais {len(nomes) - 3}" if len(nomes) > 3 else "")


def alertas(db: Session, tenant_id) -> list[dict]:
    """Linhas para o quadro de alertas do Painel da Central."""
    if not db.scalar(select(PainelNota.id).where(PainelNota.tenant_id == tenant_id).limit(1)):
        return []
    dados = lista(db, tenant_id)
    linhas = dados["notas"]
    out = []
    novas = [x for x in linhas if x["novidade"] == "nova"]
    removidas = [x for x in linhas if x["novidade"] == "removida"]
    tela = "/automacao?ver=painel-notas"
    if novas:
        out.append({"nivel": "aviso", "texto": f"Painel de Notas Fiscais: {len(novas)} nota(s) nova(s) — "
                    f"{_nomes(novas)}. Ajuste o cadastro", "link": tela + "&filtro=novidades", "acao": "Ver as novas"})
    if removidas:
        out.append({"nivel": "aviso", "texto": f"Painel de Notas Fiscais: {len(removidas)} nota(s) removida(s) — "
                    f"{_nomes(removidas)}. Revise o cadastro e a programação", "link": tela + "&filtro=novidades",
                    "acao": "Ver as removidas"})
    pend = {x["cnpj_emissor"] for x in linhas if x["situacao"] == "ativa" and x["pendencias"]}
    if pend:
        out.append({"nivel": "aviso", "texto": f"Painel de Notas Fiscais: {len(pend)} empresa(s) com cadastro a "
                    "ajustar na Central", "link": tela, "acao": "Ver o que falta"})
    # um aviso para cada dado: juntos, "sem CNPJ ou valor" parecia falta de CNPJ quando só faltava o valor
    for campo in ("CNPJ do tomador", "valor mensal"):
        faltam = [x for x in linhas if campo in x["falta_no_painel"]]
        if faltam:
            out.append({"nivel": "aviso", "texto": f"Painel de Notas Fiscais: {len(faltam)} nota(s) sem {campo} — "
                        f"{_nomes(faltam)}. Complete no painel Emissão de Notas Fiscais; a Central atualiza na revisão diária",
                        "link": tela + "&filtro=painel", "acao": "Ver as notas"})
    ultima = dados["ultima_revisao"]
    if ultima and dt.datetime.fromisoformat(ultima) < utcnow() - dt.timedelta(hours=HORAS_SEM_REVISAO):
        out.append({"nivel": "erro", "texto": f"A revisão diária do painel de Notas Fiscais não roda há mais de "
                    f"{HORAS_SEM_REVISAO} horas", "link": tela, "acao": "Abrir o painel de notas"})
    return out

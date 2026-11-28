"""Motor tributário com regras versionadas por vigência.

Princípios (docs/ARQUITETURA.md):
- Nenhuma alíquota é inventada: todos os percentuais vêm de uma versão de regra APROVADA.
- A regra é escolhida por operação + UF de origem (obrigatórios) e critérios opcionais
  (UF destino, CRT, contribuinte, finalidade, prefixo NCM, produto) — nunca pelo NCM isolado.
- Sem regra vigente ou com empate entre regras igualmente específicas → bloqueio.
- Decimal em todo o cálculo; arredondamento ROUND_HALF_UP em 2 casas por item (CONFIRMAR no MOC);
  totais = soma dos itens arredondados.
- Trilha de cálculo por item. Resultado é cálculo para emissão, não apuração definitiva.

Parâmetros de uma versão (JSON), todos opcionais exceto o grupo de ICMS:
  icms_cst | icms_csosn, icms_mod_bc, icms_aliquota, icms_reducao_bc, fcp_aliquota,
  st_mva, st_aliquota, st_reducao_bc, sn_aliquota_credito,
  ipi_cst, ipi_enquadramento, ipi_aliquota,
  pis_cst, pis_aliquota, cofins_cst, cofins_aliquota,
  cbenef, ibs_cbs: {cst, cclasstrib, ...} (armazenado, não serializado)
"""
from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models_fiscal import TaxRule, TaxRuleVersion
from .adapters.base import BloqueioFiscal

D0 = Decimal("0")
C2 = Decimal("0.01")
CEM = Decimal("100")

ICMS_CST_SUPORTADOS = {"00", "10", "20", "40", "41", "50", "60"}
CSOSN_SUPORTADOS = {"101", "102", "103", "300", "400", "500"}
PIS_TRIB = {"01", "02"}
PIS_NT = {"04", "05", "06", "07", "08", "09"}
PIS_OUTR = {"49", "50", "51", "52", "53", "54", "55", "56", "60", "61", "62", "63", "64", "65", "66", "67",
            "70", "71", "72", "73", "74", "75", "98", "99"}


def r2(v: Decimal) -> Decimal:
    return Decimal(v).quantize(C2, rounding=ROUND_HALF_UP)


def pct(v) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else D0


@dataclass
class Contexto:
    modelo: str
    operacao: str
    uf_origem: str
    uf_destino: str | None
    crt: str | None
    ind_ie_dest: str | None
    finalidade: str | None
    ncm: str
    product_id: uuid.UUID | None
    data: dt.date
    issuer_id: uuid.UUID | None = None


@dataclass
class ResultadoItem:
    cfop: str
    regra_versao_id: uuid.UUID
    tributos: dict
    trilha: list[str] = field(default_factory=list)


def _especificidade(r: TaxRule) -> int:
    s = 0
    s += 1000 if r.product_id else 0
    s += 10 * len(r.ncm_prefixo or "")
    s += 50 if r.uf_destino else 0
    s += 40 if r.crt else 0
    s += 30 if r.ind_ie_dest else 0
    s += 20 if r.finalidade else 0
    s += 5 if r.issuer_id else 0
    return s


def escolher_regra(db: Session, tenant_id, ctx: Contexto) -> tuple[TaxRule, TaxRuleVersion]:
    q = (select(TaxRule, TaxRuleVersion)
         .join(TaxRuleVersion, TaxRuleVersion.rule_id == TaxRule.id)
         .where(TaxRule.tenant_id == tenant_id, TaxRule.ativa.is_(True), TaxRule.modelo == ctx.modelo,
                TaxRule.operacao == ctx.operacao, TaxRule.uf_origem == ctx.uf_origem,
                TaxRuleVersion.status == "aprovada", TaxRuleVersion.vigencia_inicio <= ctx.data,
                or_(TaxRuleVersion.vigencia_fim.is_(None), TaxRuleVersion.vigencia_fim >= ctx.data),
                or_(TaxRule.issuer_id.is_(None), TaxRule.issuer_id == ctx.issuer_id),
                or_(TaxRule.uf_destino.is_(None), TaxRule.uf_destino == (ctx.uf_destino or ctx.uf_origem)),
                or_(TaxRule.crt.is_(None), TaxRule.crt == ctx.crt),
                or_(TaxRule.ind_ie_dest.is_(None), TaxRule.ind_ie_dest == ctx.ind_ie_dest),
                or_(TaxRule.finalidade.is_(None), TaxRule.finalidade == ctx.finalidade),
                or_(TaxRule.product_id.is_(None), TaxRule.product_id == ctx.product_id)))
    cands = [(r, v) for r, v in db.execute(q).all() if not r.ncm_prefixo or ctx.ncm.startswith(r.ncm_prefixo)]
    if not cands:
        raise BloqueioFiscal(f"Sem regra tributária aprovada e vigente em {ctx.data:%d/%m/%Y} para operação "
                             f"'{ctx.operacao}', {ctx.uf_origem}→{ctx.uf_destino or ctx.uf_origem}, NCM {ctx.ncm}.")
    # mesma regra com 2 versões vigentes também é conflito
    por_regra: dict = {}
    for r, v in cands:
        por_regra.setdefault(r.id, []).append(v)
    for rid, vs in por_regra.items():
        if len(vs) > 1:
            raise BloqueioFiscal(f"Conflito: regra {rid} possui {len(vs)} versões aprovadas vigentes na mesma data.")
    cands.sort(key=lambda rv: _especificidade(rv[0]), reverse=True)
    topo = _especificidade(cands[0][0])
    empatadas = [rv for rv in cands if _especificidade(rv[0]) == topo]
    if len(empatadas) > 1:
        nomes = ", ".join(r.nome for r, _ in empatadas)
        raise BloqueioFiscal(f"Conflito entre regras igualmente específicas: {nomes}. Ajuste e aprove antes de emitir.")
    return cands[0]


def calcular_item(versao: TaxRuleVersion, regra: TaxRule, *, quantidade: Decimal, valor_unitario: Decimal,
                  desconto: Decimal, origem: str) -> ResultadoItem:
    p = versao.parametros
    t: list[str] = [f"Regra '{regra.nome}' v{versao.versao} (vigência {versao.vigencia_inicio:%d/%m/%Y}"
                    f"{' a ' + format(versao.vigencia_fim, '%d/%m/%Y') if versao.vigencia_fim else ''}), CFOP {regra.cfop}"]
    v_prod = r2(Decimal(quantidade) * Decimal(valor_unitario))
    desconto = r2(desconto or D0)
    if desconto > v_prod:
        raise BloqueioFiscal("Desconto maior que o valor do item")
    t.append(f"vProd = {quantidade} × {valor_unitario} = {v_prod}; vDesc = {desconto}")
    trib: dict = {"origem": origem, "v_prod": str(v_prod), "v_desc": str(desconto)}

    # ---------------- IPI (base = vProd)
    v_ipi = D0
    if p.get("ipi_cst"):
        if not p.get("ipi_enquadramento"):
            raise BloqueioFiscal("Regra com IPI sem código de enquadramento (cEnq)")
        if p["ipi_cst"] in ("00", "49", "50", "99"):
            bc_ipi = v_prod
            v_ipi = r2(bc_ipi * pct(p.get("ipi_aliquota")) / CEM)
            trib["ipi"] = {"cst": p["ipi_cst"], "cenq": p["ipi_enquadramento"], "v_bc": str(bc_ipi),
                           "p_ipi": str(pct(p.get("ipi_aliquota"))), "v_ipi": str(v_ipi)}
            t.append(f"IPI: {bc_ipi} × {pct(p.get('ipi_aliquota'))}% = {v_ipi}")
        else:
            trib["ipi"] = {"cst": p["ipi_cst"], "cenq": p["ipi_enquadramento"]}

    # ---------------- ICMS
    base_icms = v_prod - desconto
    if p.get("icms_csosn"):
        csosn = p["icms_csosn"]
        if csosn not in CSOSN_SUPORTADOS:
            raise BloqueioFiscal(f"CSOSN {csosn} não suportado pelo gerador de XML")
        g = {"csosn": csosn}
        if csosn == "101":
            cred = r2(base_icms * pct(p.get("sn_aliquota_credito")) / CEM)
            g.update(p_cred_sn=str(pct(p.get("sn_aliquota_credito"))), v_cred=str(cred))
            t.append(f"Crédito SN: {base_icms} × {pct(p.get('sn_aliquota_credito'))}% = {cred}")
        trib["icms"] = g
        t.append(f"ICMS Simples Nacional CSOSN {csosn}")
    elif p.get("icms_cst"):
        cst = p["icms_cst"]
        if cst not in ICMS_CST_SUPORTADOS:
            raise BloqueioFiscal(f"CST ICMS {cst} não suportado pelo gerador de XML")
        g = {"cst": cst}
        v_icms = D0
        if cst in ("00", "10", "20"):
            red = pct(p.get("icms_reducao_bc")) if cst == "20" else D0
            bc = r2(base_icms * (CEM - red) / CEM)
            aliq = pct(p.get("icms_aliquota"))
            if aliq <= 0:
                raise BloqueioFiscal(f"CST {cst} exige alíquota de ICMS na regra")
            v_icms = r2(bc * aliq / CEM)
            g.update(mod_bc=p.get("icms_mod_bc", "3"), v_bc=str(bc), p_icms=str(aliq), v_icms=str(v_icms))
            if red:
                g["p_red_bc"] = str(red)
            t.append(f"ICMS: BC {base_icms} × (1 − {red}%) = {bc}; {bc} × {aliq}% = {v_icms}")
            if p.get("fcp_aliquota"):
                v_fcp = r2(bc * pct(p["fcp_aliquota"]) / CEM)
                g.update(p_fcp=str(pct(p["fcp_aliquota"])), v_fcp=str(v_fcp))
                t.append(f"FCP: {bc} × {pct(p['fcp_aliquota'])}% = {v_fcp}")
        if cst == "10":
            mva = pct(p.get("st_mva"))
            aliq_st = pct(p.get("st_aliquota"))
            if aliq_st <= 0:
                raise BloqueioFiscal("CST 10 exige alíquota interna de ST na regra")
            bc_st = r2((base_icms + v_ipi) * (CEM + mva) / CEM * (CEM - pct(p.get("st_reducao_bc"))) / CEM)
            v_st = max(D0, r2(bc_st * aliq_st / CEM) - v_icms)
            g.update(mod_bc_st=p.get("st_mod_bc", "4"), p_mva_st=str(mva), v_bc_st=str(bc_st), p_icms_st=str(aliq_st),
                     v_icms_st=str(v_st))
            t.append(f"ST: BC ({base_icms} + IPI {v_ipi}) × (1 + {mva}%) = {bc_st}; {bc_st} × {aliq_st}% − {v_icms} = {v_st}")
        if cst in ("40", "41", "50", "60"):
            t.append(f"ICMS CST {cst}: sem destaque")
        trib["icms"] = g
    else:
        raise BloqueioFiscal("Regra sem CST/CSOSN de ICMS")
    if p.get("cbenef"):
        trib["cbenef"] = p["cbenef"]

    # ---------------- PIS / COFINS (base = vProd − vDesc, conforme regra; CONFIRMAR exclusões aplicáveis)
    for tributo in ("pis", "cofins"):
        cst = p.get(f"{tributo}_cst")
        if not cst:
            raise BloqueioFiscal(f"Regra sem CST de {tributo.upper()}")
        if cst in PIS_TRIB or cst in PIS_OUTR:
            aliq = pct(p.get(f"{tributo}_aliquota"))
            bc = r2(base_icms)
            v = r2(bc * aliq / CEM)
            trib[tributo] = {"cst": cst, "v_bc": str(bc), "aliq": str(aliq), "valor": str(v)}
            t.append(f"{tributo.upper()}: {bc} × {aliq}% = {v}")
        elif cst in PIS_NT:
            trib[tributo] = {"cst": cst}
            t.append(f"{tributo.upper()} CST {cst}: não tributado")
        else:
            raise BloqueioFiscal(f"CST de {tributo.upper()} {cst} não suportado")
    if p.get("ibs_cbs"):
        trib["ibs_cbs"] = p["ibs_cbs"]
        t.append("IBS/CBS: classificação armazenada; grupo não serializado até validação do leiaute RTC")
    return ResultadoItem(cfop=regra.cfop, regra_versao_id=versao.id, tributos=trib, trilha=t)


def totalizar(itens: list[dict]) -> dict:
    """itens: lista de dicts 'tributos'. Retorna ICMSTot (strings)."""
    s = {k: D0 for k in ("v_bc", "v_icms", "v_fcp", "v_bc_st", "v_st", "v_prod", "v_desc", "v_ipi", "v_pis", "v_cofins")}
    for t in itens:
        s["v_prod"] += Decimal(t["v_prod"])
        s["v_desc"] += Decimal(t["v_desc"])
        ic = t.get("icms", {})
        s["v_bc"] += Decimal(ic.get("v_bc", "0"))
        s["v_icms"] += Decimal(ic.get("v_icms", "0"))
        s["v_fcp"] += Decimal(ic.get("v_fcp", "0"))
        s["v_bc_st"] += Decimal(ic.get("v_bc_st", "0"))
        s["v_st"] += Decimal(ic.get("v_icms_st", "0"))
        s["v_ipi"] += Decimal(t.get("ipi", {}).get("v_ipi", "0"))
        s["v_pis"] += Decimal(t.get("pis", {}).get("valor", "0"))
        s["v_cofins"] += Decimal(t.get("cofins", {}).get("valor", "0"))
    v_nf = s["v_prod"] - s["v_desc"] + s["v_st"] + s["v_ipi"]
    out = {k: str(r2(v)) for k, v in s.items()}
    out["v_nf"] = str(r2(v_nf))
    return out

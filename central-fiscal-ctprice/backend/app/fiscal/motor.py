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
  cbenef, icms_dif (pDif, CST 51),
  ibs_cbs: {cst, cclasstrib, p_red_aliq, p_ibs_uf, p_ibs_mun, p_cbs, c_ativ_sn, tp_regime, p_ibs_sn, p_cbs_sn}
    (NT 2025.002 v1.60 e NT 2026.005 v1.01; alíquotas ausentes = as fixadas na LC 214/2025 para o ano).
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

ICMS_CST_SUPORTADOS = {"00", "10", "20", "30", "40", "41", "50", "51", "60", "70", "90"}
CSOSN_SUPORTADOS = {"101", "102", "103", "201", "202", "203", "300", "400", "500", "900"}
CST_COM_ST = {"10", "30", "70"}
CSOSN_COM_ST = {"201", "202", "203"}

# IBS/CBS — CST da tabela nacional suportados e se exigem o grupo gIBSCBS (indicador ind_gIBSCBS).
# 000 tributação integral; 200 alíquota reduzida (exige gRed); 400 isenção; 410 imunidade e não incidência.
IBSCBS_CST = {"000": True, "200": True, "400": False, "410": False}
C_ATIV_SN = {"01", "02", "03", "04", "90"}


def aliquotas_legais(ano: int) -> dict | None:
    """Alíquotas de teste fixadas em lei (LC 214/2025, arts. 343, 344 e 346), validadas pela SEFAZ
    (regras UB18-20, UB37-10, UB56-10). Para 2027 em diante a CBS é a de referência: exigir na regra."""
    if ano <= 2026:
        return {"p_ibs_uf": Decimal("0.10"), "p_ibs_mun": Decimal("0.00"), "p_cbs": Decimal("0.90")}
    if ano <= 2028:
        return {"p_ibs_uf": Decimal("0.05"), "p_ibs_mun": Decimal("0.05")}
    return None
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
                  desconto: Decimal, origem: str, crt: str | None = None, data: dt.date | None = None) -> ResultadoItem:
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

    def _st(g: dict, v_icms_proprio: Decimal) -> Decimal:
        mva = pct(p.get("st_mva"))
        aliq_st = pct(p.get("st_aliquota"))
        if aliq_st <= 0:
            raise BloqueioFiscal("Substituição tributária exige alíquota interna de ST na regra (st_aliquota)")
        bc_st = r2((base_icms + v_ipi) * (CEM + mva) / CEM * (CEM - pct(p.get("st_reducao_bc"))) / CEM)
        v_st = max(D0, r2(bc_st * aliq_st / CEM) - v_icms_proprio)
        g.update(mod_bc_st=p.get("st_mod_bc", "4"), p_mva_st=str(mva), v_bc_st=str(bc_st), p_icms_st=str(aliq_st),
                 v_icms_st=str(v_st))
        if p.get("st_reducao_bc"):
            g["p_red_bc_st"] = str(pct(p["st_reducao_bc"]))
        t.append(f"ST: BC ({base_icms} + IPI {v_ipi}) × (1 + {mva}%) = {bc_st}; {bc_st} × {aliq_st}% − {v_icms_proprio} = {v_st}")
        return v_st

    def _proprio(g: dict, cst: str, exige: bool = True) -> Decimal:
        red = pct(p.get("icms_reducao_bc"))
        bc = r2(base_icms * (CEM - red) / CEM)
        aliq = pct(p.get("icms_aliquota"))
        if aliq <= 0:
            if exige:
                raise BloqueioFiscal(f"CST/CSOSN {cst} exige alíquota de ICMS na regra")
            return D0
        v = r2(bc * aliq / CEM)
        g.update(mod_bc=p.get("icms_mod_bc", "3"), v_bc=str(bc), p_icms=str(aliq), v_icms=str(v))
        if red:
            g["p_red_bc"] = str(red)
        t.append(f"ICMS: BC {base_icms} × (1 − {red}%) = {bc}; {bc} × {aliq}% = {v}")
        return v

    if p.get("icms_csosn"):
        csosn = p["icms_csosn"]
        if csosn not in CSOSN_SUPORTADOS:
            raise BloqueioFiscal(f"CSOSN {csosn} não suportado pelo gerador de XML")
        g = {"csosn": csosn}
        if csosn == "900":
            v_prop = _proprio(g, csosn, exige=False)
            if p.get("st_aliquota"):
                _st(g, v_prop)
        elif csosn in CSOSN_COM_ST:
            _st(g, r2(base_icms * pct(p.get("icms_aliquota")) / CEM))
        if csosn in ("101", "201", "900") and p.get("sn_aliquota_credito"):
            cred = r2(base_icms * pct(p.get("sn_aliquota_credito")) / CEM)
            g.update(p_cred_sn=str(pct(p.get("sn_aliquota_credito"))), v_cred=str(cred))
            t.append(f"Crédito SN: {base_icms} × {pct(p.get('sn_aliquota_credito'))}% = {cred}")
        elif csosn in ("101", "201"):
            raise BloqueioFiscal(f"CSOSN {csosn} exige a alíquota de crédito do Simples (sn_aliquota_credito)")
        # ICMS do SN não é destacado: só a ST entra nos totais
        trib["icms"] = g
        t.append(f"ICMS Simples Nacional CSOSN {csosn}")
    elif p.get("icms_cst"):
        cst = p["icms_cst"]
        if cst not in ICMS_CST_SUPORTADOS:
            raise BloqueioFiscal(f"CST ICMS {cst} não suportado pelo gerador de XML")
        g = {"cst": cst}
        v_icms = D0
        if cst in ("00", "10", "20", "70"):
            if cst in ("20", "70") and not pct(p.get("icms_reducao_bc")):
                raise BloqueioFiscal(f"CST {cst} exige percentual de redução da BC (icms_reducao_bc)")
            if cst in ("00", "10") and p.get("icms_reducao_bc"):
                raise BloqueioFiscal(f"CST {cst} não admite redução de BC: use CST 20/70")
            v_icms = _proprio(g, cst)
            if p.get("fcp_aliquota"):
                v_fcp = r2(Decimal(g["v_bc"]) * pct(p["fcp_aliquota"]) / CEM)
                g.update(p_fcp=str(pct(p["fcp_aliquota"])), v_fcp=str(v_fcp))
                t.append(f"FCP: {g['v_bc']} × {pct(p['fcp_aliquota'])}% = {v_fcp}")
        elif cst == "51":
            p_dif = pct(p.get("icms_dif"))
            if pct(p.get("icms_aliquota")) > 0:
                v_op = _proprio(g, cst)
                v_dif = r2(v_op * p_dif / CEM)
                v_icms = v_op - v_dif
                g.update(v_icms_op=str(v_op), p_dif=str(p_dif), v_icms_dif=str(v_dif), v_icms=str(v_icms))
                t.append(f"Diferimento: {v_op} × {p_dif}% = {v_dif}; ICMS devido {v_icms}")
            else:
                t.append("ICMS CST 51: diferimento total, sem destaque")
        elif cst == "90":
            v_icms = _proprio(g, cst, exige=False)
        if cst == "30":
            _st(g, r2(base_icms * pct(p.get("icms_aliquota")) / CEM))
        elif cst in ("10", "70") or (cst == "90" and p.get("st_aliquota")):
            _st(g, v_icms)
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
        trib["ibs_cbs"] = ibs_cbs_item(p["ibs_cbs"], trib, crt=crt, data=data, t=t)
    return ResultadoItem(cfop=regra.cfop, regra_versao_id=versao.id, tributos=trib, trilha=t)


def regime_ibscbs(crt: str | None, tp_regime: str | None) -> dict:
    """Quadro da NT 2026.005 (item 2.3): o que informar conforme CRT e tpRegimeIBSCBS."""
    crt = crt or "3"
    if crt == "4":
        raise BloqueioFiscal("MEI (CRT 4) não informa o grupo IBSCBS (NT 2026.005)")
    if tp_regime and tp_regime not in ("1", "2", "3", "4"):
        raise BloqueioFiscal(f"tpRegimeIBSCBS {tp_regime} inválido")
    if crt in ("1", "2") and tp_regime not in (None, "", "1"):
        raise BloqueioFiscal("Simples Nacional (CRT 1/2) só admite tpRegimeIBSCBS=1 (opção pelo regime regular)")
    if crt == "3" and tp_regime == "1":
        raise BloqueioFiscal("tpRegimeIBSCBS=1 é exclusivo do Simples Nacional (CRT 1/2)")
    sn = crt in ("1", "2") or tp_regime in ("2", "3", "4")
    if crt in ("1", "2") and tp_regime == "1":
        return {"c_ativ_sn": True, "gibscbs": True, "cbs_zero": False, "ibs_sn": False, "cbs_sn": False}
    if crt == "1":
        return {"c_ativ_sn": True, "gibscbs": False, "cbs_zero": False, "ibs_sn": True, "cbs_sn": True}
    if crt == "2":
        return {"c_ativ_sn": True, "gibscbs": True, "cbs_zero": True, "ibs_sn": False, "cbs_sn": True}
    return {"c_ativ_sn": sn, "gibscbs": True, "cbs_zero": False, "ibs_sn": tp_regime == "2",
            "cbs_sn": tp_regime in ("2", "3")}


def ibs_cbs_item(cfg: dict, trib: dict, *, crt: str | None, data: dt.date | None, t: list[str]) -> dict:
    """Grupo IBSCBS do item (NT 2025.002 v1.60 / NT 2026.005 v1.01).
    Base (UB16): vProd − vDesc − vPIS − vCOFINS − vICMS − vFCP (frete/seguro/outras/II e ICMS-UFDest não usados
    pelo gerador). Valor = BC × alíquota (efetiva, se houver redução); em 2026 não soma ao vNF."""
    data = data or dt.date.today()
    cst, cclass = str(cfg.get("cst") or ""), str(cfg.get("cclasstrib") or "")
    if cst not in IBSCBS_CST:
        raise BloqueioFiscal(f"CST do IBS/CBS {cst or '(vazio)'} não suportado (suportados: {', '.join(IBSCBS_CST)})")
    if len(cclass) != 6 or not cclass.isdigit():
        raise BloqueioFiscal("cClassTrib do IBS/CBS deve ter 6 dígitos (tabela cClassTrib)")
    if not cclass.startswith(cst):
        raise BloqueioFiscal(f"cClassTrib {cclass} não pertence ao CST {cst}")
    tp_regime = str(cfg.get("tp_regime") or "") or None
    reg = regime_ibscbs(crt, tp_regime)
    out: dict = {"cst": cst, "cclasstrib": cclass}
    if tp_regime:
        out["tp_regime"] = tp_regime
    if reg["c_ativ_sn"]:
        c = str(cfg.get("c_ativ_sn") or "")
        if c not in C_ATIV_SN:
            raise BloqueioFiscal("Simples Nacional: informe o código de atividade cAtivSN (01, 02, 03, 04 ou 90) na regra")
        out["c_ativ_sn"] = c
    ic = trib.get("icms", {})
    bc = r2(Decimal(trib["v_prod"]) - Decimal(trib["v_desc"]) - Decimal(trib.get("pis", {}).get("valor", "0"))
            - Decimal(trib.get("cofins", {}).get("valor", "0")) - Decimal(ic.get("v_icms", "0"))
            - Decimal(ic.get("v_fcp", "0")))
    out["v_bc"] = str(bc)
    if reg["gibscbs"] and IBSCBS_CST[cst]:
        legais = aliquotas_legais(data.year) or {}
        aliqs = {}
        for k in ("p_ibs_uf", "p_ibs_mun", "p_cbs"):
            v = cfg.get(k)
            if v in (None, ""):
                if k not in legais:
                    raise BloqueioFiscal(f"Informe {k} na regra: não há alíquota fixada em lei para {data.year}")
                v = legais[k]
            aliqs[k] = pct(v)
        if reg["cbs_zero"]:
            aliqs["p_cbs"] = D0
        red = pct(cfg.get("p_red_aliq"))
        if cst == "200" and red <= 0:
            raise BloqueioFiscal("CST 200 (alíquota reduzida) exige p_red_aliq na regra")
        if cst != "200" and red:
            raise BloqueioFiscal(f"CST {cst} não admite redução de alíquota (gRed)")
        g = {"grupo": True, "p_red_aliq": str(red) if red else None}
        total_ibs = D0
        for k, nome in (("p_ibs_uf", "ibs_uf"), ("p_ibs_mun", "ibs_mun"), ("p_cbs", "cbs")):
            a = aliqs[k]
            efet = (a * (CEM - red) / CEM).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if red else a
            v = r2(bc * efet / CEM)
            g[k] = str(a)
            if red:
                g[f"p_efet_{nome}"] = str(efet)
            g[f"v_{nome}"] = str(v)
            if nome != "cbs":
                total_ibs += v
        g["v_ibs"] = str(total_ibs)
        out.update(g)
        t.append(f"IBS/CBS CST {cst} cClassTrib {cclass}: BC {bc}; IBS UF {aliqs['p_ibs_uf']}% = {g['v_ibs_uf']}, "
                 f"IBS Mun {aliqs['p_ibs_mun']}% = {g['v_ibs_mun']}, CBS {aliqs['p_cbs']}% = {g['v_cbs']}"
                 + (f" (redução de alíquota {red}%)" if red else ""))
    else:
        out["grupo"] = False
        t.append(f"IBS/CBS CST {cst} cClassTrib {cclass}: sem grupo gIBSCBS")
    if reg["ibs_sn"] or reg["cbs_sn"]:
        sn = {}
        for k, ativo in (("ibs", reg["ibs_sn"]), ("cbs", reg["cbs_sn"])):
            if not ativo:
                continue
            a = cfg.get(f"p_{k}_sn")
            if a in (None, ""):
                raise BloqueioFiscal(f"Simples Nacional: informe a alíquota efetiva p_{k}_sn na regra (NT 2026.005, gTribSN)")
            v = r2(bc * pct(a) / CEM)
            sn[f"p_{k}_sn"], sn[f"v_{k}_sn"] = str(pct(a)), str(v)
        out["sn"] = sn
        t.append("IBS/CBS Simples Nacional (gTribSN): " + ", ".join(f"{k}={v}" for k, v in sn.items()))
    return out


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
    ib = [t["ibs_cbs"] for t in itens if t.get("ibs_cbs")]
    if ib:
        z = {k: D0 for k in ("v_bc_ibscbs", "v_ibs_uf", "v_ibs_mun", "v_ibs", "v_cbs", "v_ibs_sn", "v_cbs_sn")}
        for g in ib:
            if g.get("grupo"):
                z["v_bc_ibscbs"] += Decimal(g["v_bc"])
                for k in ("v_ibs_uf", "v_ibs_mun", "v_ibs", "v_cbs"):
                    z[k] += Decimal(g[k])
            for k in ("v_ibs_sn", "v_cbs_sn"):
                z[k] += Decimal(g.get("sn", {}).get(k, "0"))
        out["ibs_cbs"] = {k: str(r2(v)) for k, v in z.items()}
        out["ibs_cbs"]["gibscbs"] = any(g.get("grupo") for g in ib)
        out["ibs_cbs"]["ibs_sn"] = any("v_ibs_sn" in g.get("sn", {}) for g in ib)
        out["ibs_cbs"]["cbs_sn"] = any("v_cbs_sn" in g.get("sn", {}) for g in ib)
    return out

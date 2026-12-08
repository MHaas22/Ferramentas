"""NF-e 55: grupo IBS/CBS (NT 2025.002 v1.60 / NT 2026.005 v1.01) e grupos de ICMS ampliados,
validados contra o PL_010i de referência (xsd/referencia/nfe)."""
from __future__ import annotations

import datetime as dt
import types
from decimal import Decimal

import pytest
from lxml import etree
from sqlalchemy import select

from app.fiscal import nfe_xml
from app.fiscal.adapters.base import BloqueioFiscal
from app.models_fiscal import TaxRule, TaxRuleVersion
from app.services import storage

from .fiscal_fixtures import cenario_fiscal
from .test_dfe import emitir
from .test_xsd_referencia import REF, assert_valido

N = "{http://www.portalfiscal.inf.br/nfe}"
BASE = {"pis_cst": "01", "pis_aliquota": "1.65", "cofins_cst": "01", "cofins_aliquota": "7.6"}
SN = {"icms_csosn": "102", "pis_cst": "99", "pis_aliquota": "0", "cofins_cst": "99", "cofins_aliquota": "0"}
pytestmark = pytest.mark.skipif(not REF.is_dir(), reason="xsd/referencia ausente")


@pytest.fixture
def fx(db):
    return cenario_fiscal(db)


def configurar(db, fx, params: dict, crt: str = "3"):
    fx["issuer"].crt = crt
    r = db.scalar(select(TaxRule).where(TaxRule.tenant_id == fx["tenant"].id, TaxRule.modelo == "55"))
    v = db.scalar(select(TaxRuleVersion).where(TaxRuleVersion.rule_id == r.id))
    v.parametros = params
    db.commit()


def nota(db, fx, params, crt="3"):
    configurar(db, fx, params, crt)
    doc = emitir(db, fx, "55")
    assert doc.status == "autorizado", doc.status_motivo
    xml = storage.read(doc.xml_path)
    assert_valido(xml, "nfe/nfe_v4.00.xsd")
    return doc, etree.fromstring(xml)


def test_regime_normal_cst_000_serializa_gibscbs_com_aliquotas_de_2026(db, fx):
    doc, x = nota(db, fx, {"icms_cst": "00", "icms_aliquota": "17", **BASE,
                           "ibs_cbs": {"cst": "000", "cclasstrib": "000001"}})
    ib = x.find(f".//{N}det/{N}imposto/{N}IBSCBS")
    assert ib.findtext(f"{N}CST") == "000" and ib.findtext(f"{N}cClassTrib") == "000001"
    g = ib.find(f"{N}gIBSCBS")
    assert g.findtext(f"{N}gIBSUF/{N}pIBSUF") == "0.1000" and g.findtext(f"{N}gIBSMun/{N}pIBSMun") == "0.0000"
    assert g.findtext(f"{N}gCBS/{N}pCBS") == "0.9000"
    # BC = vProd − vDesc − vPIS − vCOFINS − vICMS (item 1: 99,99)
    vbc = Decimal(g.findtext(f"{N}vBC"))
    assert vbc == Decimal("99.99") - Decimal("1.65") - Decimal("7.60") - Decimal("17.00")
    assert Decimal(g.findtext(f"{N}gCBS/{N}vCBS")) == (vbc * Decimal("0.009")).quantize(Decimal("0.01"))
    tot = x.find(f".//{N}total/{N}IBSCBSTot")
    soma = sum(Decimal(e.text) for e in x.iterfind(f".//{N}gIBSCBS/{N}gCBS/{N}vCBS"))
    assert Decimal(tot.findtext(f"{N}gCBS/{N}vCBS")) == soma and tot.find(f"{N}gTribSN") is None
    assert x.find(f".//{N}emit/{N}tpRegimeIBSCBS") is None and x.find(f".//{N}prod/{N}cAtivSN") is None
    # em 2026 o IBS/CBS não soma ao vNF
    assert x.findtext(f".//{N}ICMSTot/{N}vNF") == doc.totais["v_nf"] and x.find(f".//{N}vNFTot") is None


def test_cst_200_reducao_de_aliquota_gera_gred(db, fx):
    _, x = nota(db, fx, {"icms_cst": "00", "icms_aliquota": "17", **BASE,
                         "ibs_cbs": {"cst": "200", "cclasstrib": "200003", "p_red_aliq": "60"}})
    r = x.find(f".//{N}gCBS/{N}gRed")
    assert r.findtext(f"{N}pRedAliq") == "60.0000" and r.findtext(f"{N}pAliqEfet") == "0.3600"


def test_simples_sem_regime_regular_usa_gtribsn_sem_gibscbs(db, fx):
    _, x = nota(db, fx, {**SN, "ibs_cbs": {"cst": "000", "cclasstrib": "000001", "c_ativ_sn": "01",
                                           "p_ibs_sn": "0.5", "p_cbs_sn": "1.2"}}, crt="1")
    ib = x.find(f".//{N}IBSCBS")
    assert ib.find(f"{N}gIBSCBS") is None and ib.find(f"{N}gTribSN/{N}gIBSSN/{N}pIBSSN").text == "0.5000"
    assert x.findtext(f".//{N}prod/{N}cAtivSN") == "01"
    tot = x.find(f".//{N}IBSCBSTot")
    assert tot.find(f"{N}gIBS") is None and tot.find(f"{N}gTribSN/{N}vCBSSN") is not None
    assert Decimal(tot.findtext(f"{N}gTribSN/{N}vIBSSN")) == sum(
        Decimal(e.text) for e in x.iterfind(f".//{N}gIBSSN/{N}vIBSSN"))


def test_simples_excesso_sublimite_cbs_zerada_e_so_gcbssn(db, fx):
    _, x = nota(db, fx, {**SN, "ibs_cbs": {"cst": "000", "cclasstrib": "000001", "c_ativ_sn": "01",
                                           "p_cbs_sn": "1.2"}}, crt="2")
    ib = x.find(f".//{N}IBSCBS")
    assert ib.findtext(f"{N}gIBSCBS/{N}gCBS/{N}pCBS") == "0.0000"
    assert ib.find(f"{N}gTribSN/{N}gIBSSN") is None and ib.find(f"{N}gTribSN/{N}gCBSSN") is not None


def test_simples_com_regime_regular_informa_tpregime_1(db, fx):
    _, x = nota(db, fx, {**SN, "ibs_cbs": {"cst": "000", "cclasstrib": "000001", "c_ativ_sn": "01",
                                           "tp_regime": "1"}}, crt="1")
    assert x.findtext(f".//{N}emit/{N}tpRegimeIBSCBS") == "1"
    assert x.find(f".//{N}gIBSCBS") is not None and x.find(f".//{N}IBSCBS/{N}gTribSN") is None


def test_isencao_cst_400_sem_grupo(db, fx):
    _, x = nota(db, fx, {"icms_cst": "40", **BASE, "ibs_cbs": {"cst": "400", "cclasstrib": "400001"}})
    assert x.find(f".//{N}gIBSCBS") is None and x.find(f".//{N}IBSCBSTot/{N}gIBS") is None


@pytest.mark.parametrize("params,crt,grupo", [
    ({"icms_cst": "30", "icms_aliquota": "12", "st_mva": "40", "st_aliquota": "17"}, "3", "ICMS30"),
    ({"icms_cst": "51", "icms_aliquota": "17", "icms_dif": "33.33"}, "3", "ICMS51"),
    ({"icms_cst": "51"}, "3", "ICMS51"),
    ({"icms_cst": "70", "icms_aliquota": "17", "icms_reducao_bc": "41.18", "st_mva": "35", "st_aliquota": "17"},
     "3", "ICMS70"),
    ({"icms_cst": "90", "icms_aliquota": "17", "st_mva": "30", "st_aliquota": "17"}, "3", "ICMS90"),
    ({"icms_cst": "90"}, "3", "ICMS90"),
    ({"icms_csosn": "201", "icms_aliquota": "12", "st_mva": "40", "st_aliquota": "17", "sn_aliquota_credito": "1.25"},
     "1", "ICMSSN201"),
    ({"icms_csosn": "202", "icms_aliquota": "12", "st_mva": "40", "st_aliquota": "17"}, "1", "ICMSSN202"),
    ({"icms_csosn": "203", "icms_aliquota": "12", "st_mva": "40", "st_aliquota": "17"}, "1", "ICMSSN202"),
    ({"icms_csosn": "900", "icms_aliquota": "17", "sn_aliquota_credito": "2"}, "1", "ICMSSN900"),
])
def test_grupos_de_icms_ampliados_validam_no_xsd(db, fx, params, crt, grupo):
    doc, x = nota(db, fx, {**params, **(BASE if "icms_cst" in params else
                                       {"pis_cst": "99", "pis_aliquota": "0", "cofins_cst": "99", "cofins_aliquota": "0"})},
                  crt=crt)
    assert x.find(f".//{N}ICMS/{N}{grupo}") is not None
    if "st_aliquota" in params:
        assert Decimal(doc.totais["v_st"]) > 0 and x.findtext(f".//{N}ICMSTot/{N}vST") == doc.totais["v_st"]


def test_icms51_diferimento_parcial_calcula_icms_devido(db, fx):
    _, x = nota(db, fx, {"icms_cst": "51", "icms_aliquota": "17", "icms_dif": "33.33", **BASE})
    g = x.find(f".//{N}ICMS51")
    op, dif = Decimal(g.findtext(f"{N}vICMSOp")), Decimal(g.findtext(f"{N}vICMSDif"))
    assert Decimal(g.findtext(f"{N}vICMS")) == op - dif and dif == (op * Decimal("0.3333")).quantize(Decimal("0.01"))


@pytest.mark.parametrize("cfg,msg", [
    ({"cst": "999", "cclasstrib": "999001"}, "não suportado"),
    ({"cst": "000", "cclasstrib": "200001"}, "não pertence"),
    ({"cst": "200", "cclasstrib": "200003"}, "p_red_aliq"),
    ({"cst": "000", "cclasstrib": "000001", "tp_regime": "2"}, None),
])
def test_validacoes_do_grupo_ibscbs(db, fx, cfg, msg):
    configurar(db, fx, {"icms_cst": "00", "icms_aliquota": "17", **BASE, "ibs_cbs": cfg})
    # bloqueia na aprovação, antes de numerar (CRT 3 com opção pendente pelo Simples exige cAtivSN)
    with pytest.raises(BloqueioFiscal, match=msg or "cAtivSN"):
        emitir(db, fx, "55")


def _doc(crt="3", ambiente="homologacao", data=dt.date(2026, 12, 8), finalidade="1"):
    d = types.SimpleNamespace(dh_emi=dt.datetime.combine(data, dt.time(10)), modelo="55", ambiente=ambiente,
                              finalidade=finalidade)
    return d, {"crt": crt}


def test_regime_normal_sem_ibscbs_bloqueia_fora_do_simulador():
    d, em = _doc()
    with pytest.raises(BloqueioFiscal, match="1115"):
        nfe_xml._checar_ibscbs(d, em, [], [object()], "2")
    nfe_xml._checar_ibscbs(*_doc(finalidade="4"), [], [object()], "2")     # devolução: exceção da UB12-10
    nfe_xml._checar_ibscbs(*_doc(crt="1"), [], [object()], "1")              # Simples: só a partir de 01/03/2027
    with pytest.raises(BloqueioFiscal, match="01/03/2027"):
        nfe_xml._checar_ibscbs(*_doc(crt="1", data=dt.date(2027, 3, 1)), [], [object()], "1")


def test_campos_do_simples_so_em_producao_a_partir_de_14_12_2026():
    g = [{"c_ativ_sn": "01", "sn": {}}]
    with pytest.raises(BloqueioFiscal, match="14/12/2026"):
        nfe_xml._checar_ibscbs(*_doc(crt="1", ambiente="producao"), g, [object()], "1")
    nfe_xml._checar_ibscbs(*_doc(crt="1", ambiente="producao", data=dt.date(2026, 12, 14)), g, [object()], "1")
    nfe_xml._checar_ibscbs(*_doc(crt="1"), g, [object()], "2")   # homologação já aceita

"""NF-e 55 de emissor de SP: SEFAZ-SP, cUF 35 na chave e contingência na SVC-AN (tpEmis=6)."""
from __future__ import annotations

import types

import pytest
from lxml import etree

from app.fiscal import catalogo, dfe
from app.services import storage

from .fiscal_fixtures import cenario_fiscal, dados_doc, regra
from .test_dfe import fab
from .test_xsd_referencia import REF, assert_valido

N = "{http://www.portalfiscal.inf.br/nfe}"
MAT = types.SimpleNamespace(cert_pem=b"", key_pem=b"", chain_pem=b"")


@pytest.fixture
def fx_sp(db):
    fx = cenario_fiscal(db)
    for o in (fx["issuer"], fx["dest"]):
        o.uf, o.municipio_ibge, o.municipio_nome, o.cep = "SP", "3550308", "SAO PAULO", "01001000"
    fx["issuer"].inscricao_estadual = "110042490114"
    fx["dest"].inscricao_estadual = "111111111119"
    regra(db, fx["tenant"], modelo="55", uf_origem="SP")
    db.commit()
    return fx


def test_cliente_sefaz_da_uf_do_emitente():
    for amb, host_sp in (("homologacao", "homologacao.nfe.fazenda.sp.gov.br"), ("producao", "//nfe.fazenda.sp.gov.br")):
        sp = dfe.cliente_padrao(None, types.SimpleNamespace(modelo="55", tp_emis="1", emitente={"uf": "SP"}), amb, MAT)
        assert all(host_sp in u for u in sp.ws.values()) and "CadConsultaCadastro4" in sp.ws
        svc = dfe.cliente_padrao(None, types.SimpleNamespace(modelo="55", tp_emis="6", emitente={"uf": "SP"}), amb, MAT)
        assert all("sefazvirtual.fazenda.gov.br" in u for u in svc.ws.values()) and "NFeInutilizacao4" not in svc.ws
        inut = dfe.cliente_padrao(None, types.SimpleNamespace(modelo="55", uf="SP"), amb, MAT)
        assert host_sp in inut.ws["NFeInutilizacao4"] and inut.uf == "SP"
        ms = dfe.cliente_padrao(None, types.SimpleNamespace(modelo="55", tp_emis="1", emitente={"uf": "MS"}), amb, MAT)
        assert "sefaz.ms.gov.br" in ms.ws["NFeAutorizacao4"]


def test_capacidade_e_uf_atendida(db):
    catalogo.sincronizar(db)
    cap = catalogo.capacidade(db, "55", "SP")
    assert cap and cap.adaptador and cap.contingencia_permitida and not cap.producao_habilitada
    assert catalogo.dfe_atende_uf("55", "SP") and not catalogo.dfe_atende_uf("65", "SP")
    assert not catalogo.dfe_atende_uf("55", "RJ")


def test_nfe_de_emissor_de_sp_chave_35_e_xml_valido(db, fx_sp):
    assert dfe.validar_emitente(fx_sp["issuer"], "55") == []
    d = dfe.criar_documento(db, fx_sp["tenant"].id, None, dados_doc(fx_sp, "55"))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    db.commit()
    d = dfe.processar_um(db, fab())
    assert d.status == "autorizado" and d.chave[:2] == "35", (d.status, d.status_motivo)
    x = etree.fromstring(storage.read(d.xml_path))
    assert x.findtext(f".//{N}ide/{N}cUF") == "35" and x.findtext(f".//{N}emit/{N}enderEmit/{N}UF") == "SP"
    if REF.is_dir():
        assert_valido(storage.read(d.xml_path), "nfe/nfe_v4.00.xsd")


def test_contingencia_de_sp_vai_para_svc_an_tpemis_6(db, fx_sp):
    d = dfe.criar_documento(db, fx_sp["tenant"].id, None, dados_doc(fx_sp, "55"))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    dfe.solicitar_contingencia(db, d, "SEFAZ-SP fora do ar, SVC-AN ativada", None)
    db.commit()
    d = dfe.processar_um(db, fab())
    assert d.status == "autorizado" and d.tp_emis == "6" and d.chave[34] == "6"
    if REF.is_dir():
        assert_valido(storage.read(d.xml_path), "nfe/nfe_v4.00.xsd")


def test_emissor_de_rj_continua_bloqueado(db, fx_sp):
    fx_sp["issuer"].uf = "RJ"
    assert any("SEFAZ-RJ" in e for e in dfe.validar_emitente(fx_sp["issuer"], "55"))

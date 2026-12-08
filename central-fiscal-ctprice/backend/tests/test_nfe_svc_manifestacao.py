"""NF-e 55: contingência SVC-RS (tpEmis=7) e manifestação do destinatário (eventos 2102xx no Ambiente Nacional)."""
from __future__ import annotations

import types

import pytest
from lxml import etree
from sqlalchemy import select

from app.fiscal import dfe
from app.fiscal.adapters.base import BloqueioFiscal
from app.fiscal.devolucao import importar_resumo, importar_xml
from app.fiscal.sefaz import Retorno
from app.models_fiscal import IssuerEnablement, Manifestacao, ReceivedDocument, ReceivedItem
from app.services import storage

from .fiscal_fixtures import cenario_fiscal, dados_doc
from .test_dfe import _nota_do_fornecedor, fab
from .test_xsd_referencia import REF, assert_valido

N = "{http://www.portalfiscal.inf.br/nfe}"
NS = "http://www.portalfiscal.inf.br/nfe"


@pytest.fixture
def fx(db):
    return cenario_fiscal(db)


# ---------------------------------------------------------------- SVC-RS
def test_nfe_em_contingencia_svc_rs_tpemis_7(db, fx):
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx, "55"))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    dfe.solicitar_contingencia(db, d, "SEFAZ-MS fora do ar, SVC-RS ativada", None)
    db.commit()
    d = dfe.processar_um(db, fab())
    assert d.status == "autorizado" and d.tp_emis == "7" and d.chave[34] == "7"
    x = etree.fromstring(storage.read(d.xml_path))
    assert x.findtext(f".//{N}ide/{N}tpEmis") == "7" and x.findtext(f".//{N}ide/{N}xJust").startswith("SEFAZ-MS")
    if REF.is_dir():
        assert_valido(storage.read(d.xml_path), "nfe/nfe_v4.00.xsd")


def test_cliente_da_contingencia_aponta_para_svc_rs():
    mat = types.SimpleNamespace(cert_pem=b"", key_pem=b"", chain_pem=b"")
    for amb, host in (("homologacao", "nfe-homologacao.svrs.rs.gov.br"), ("producao", "nfe.svrs.rs.gov.br")):
        c = dfe.cliente_padrao(None, types.SimpleNamespace(modelo="55", tp_emis="7"), amb, mat)
        assert all(host in u for u in c.ws.values()) and "NFeInutilizacao4" not in c.ws
        normal = dfe.cliente_padrao(None, types.SimpleNamespace(modelo="55", tp_emis="1"), amb, mat)
        assert "sefaz.ms.gov.br" in normal.ws["NFeAutorizacao4"]


def test_contingencia_nao_contorna_documento_ja_preparado(db, fx):
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx, "55"))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    db.commit()
    d = dfe.processar_um(db, fab())
    with pytest.raises(BloqueioFiscal):
        dfe.solicitar_contingencia(db, d, "tentando contornar o retorno", None)


# ---------------------------------------------------------------- manifestação do destinatário
def _resumo(proc: bytes) -> bytes:
    x = etree.fromstring(proc)
    inf = x.find(f"{N}NFe/{N}infNFe")
    r = etree.Element(f"{{{NS}}}resNFe", nsmap={None: NS})
    r.set("versao", "1.01")
    for tag, val in (("chNFe", inf.get("Id")[3:]), ("CNPJ", inf.findtext(f"{N}emit/{N}CNPJ")),
                     ("xNome", inf.findtext(f"{N}emit/{N}xNome")), ("IE", inf.findtext(f"{N}emit/{N}IE")),
                     ("dhEmi", inf.findtext(f"{N}ide/{N}dhEmi")), ("tpNF", "1"),
                     ("vNF", inf.findtext(f"{N}total/{N}ICMSTot/{N}vNF")), ("digVal", "x"),
                     ("dhRecbto", inf.findtext(f"{N}ide/{N}dhEmi")),
                     ("nProt", x.findtext(f"{N}protNFe/{N}infProt/{N}nProt")), ("cSitNFe", "1")):
        etree.SubElement(r, f"{{{NS}}}{tag}").text = val
    return etree.tostring(r)


def test_resumo_manifestacao_e_xml_completo(db, fx):
    db.add(IssuerEnablement(tenant_id=fx["tenant"].id, issuer_id=fx["issuer"].id, modelo="55", ambiente="simulado"))
    db.commit()
    proc = _nota_do_fornecedor(db, fx)
    rd = importar_resumo(db, fx["tenant"].id, fx["issuer"], _resumo(proc), nsu="5")
    assert rd.tipo == "resumo" and rd.valor_total > 0
    assert importar_resumo(db, fx["tenant"].id, fx["issuer"], _resumo(proc)) is None  # repetido: ignora

    with pytest.raises(BloqueioFiscal, match="justificativa"):
        dfe.solicitar_manifestacao(db, rd, "210240", "curta", None)
    dfe.solicitar_manifestacao(db, rd, "210210", None, None)
    with pytest.raises(BloqueioFiscal, match="já solicitada"):
        dfe.solicitar_manifestacao(db, rd, "210210", None, None)
    db.commit()
    m = dfe.processar_manifestacao_um(db, fab())
    assert m.status == "registrado" and m.protocolo
    ev = etree.fromstring(storage.read(m.xml_path))
    assert ev.findtext(f".//{N}cOrgao") == "91" and ev.findtext(f".//{N}tpEvento") == "210210"
    assert ev.findtext(f".//{N}descEvento") == "Ciencia da Operacao" and ev.findtext(f".//{N}CNPJ") == fx["issuer"].cnpj

    dfe.solicitar_manifestacao(db, rd, "210200", None, None)
    db.commit()
    assert dfe.processar_manifestacao_um(db, fab()).status == "registrado"
    with pytest.raises(BloqueioFiscal, match="conclusiva"):
        dfe.solicitar_manifestacao(db, db.get(ReceivedDocument, rd.id), "210210", None, None)

    # XML completo chega depois e substitui o resumo, mantendo as manifestações
    completo = importar_xml(db, fx["tenant"].id, fx["issuer"], proc, origem="distribuicao", nsu="6")
    assert completo.id == rd.id and completo.tipo == "completo"
    assert db.scalar(select(ReceivedItem.id).where(ReceivedItem.received_document_id == rd.id))
    assert len(db.scalars(select(Manifestacao).where(Manifestacao.received_document_id == rd.id)).all()) == 2
    with pytest.raises(BloqueioFiscal, match="já importado"):
        importar_xml(db, fx["tenant"].id, fx["issuer"], proc)


def test_manifestacao_vai_ao_ambiente_nacional(db, fx):
    proc = _nota_do_fornecedor(db, fx)
    rd = importar_resumo(db, fx["tenant"].id, fx["issuer"], _resumo(proc))
    dfe.solicitar_manifestacao(db, rd, "210240", "Mercadoria nunca foi entregue ao destinatario", None)
    db.commit()
    chamadas = []

    class Cliente:
        def evento(self, xml, nacional=False):
            chamadas.append((etree.fromstring(xml), nacional))
            return Retorno("rejeitado", "596", "Rejeição: Evento apresentado após o prazo")

    m = dfe.processar_manifestacao_um(db, lambda *a: Cliente())
    assert chamadas[0][1] is True and m.status == "rejeitado" and m.cstat == "596"
    assert chamadas[0][0].findtext(f".//{N}xJust").startswith("Mercadoria")

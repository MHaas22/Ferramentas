"""Valida o XML gerado pela Central contra cópias de referência dos XSD oficiais (xsd/referencia).

Não substitui a validação obrigatória contra o pacote oficial em XSD_DIR (feita antes de transmitir);
serve para detectar, já no desenvolvimento, desvios de leiaute (ordem de tags, campos obrigatórios).
"""
from __future__ import annotations

import functools
from pathlib import Path

import pytest
from lxml import etree

from app.fiscal import dfe
from app.models import FiscalDocument, FiscalEvent
from app.services import emission, storage

from .fiscal_fixtures import cenario_fiscal, dados_doc
from .test_dfe import emitir, fab
from .test_emissao import AGORA, fabrica

REF = Path(__file__).resolve().parents[2] / "xsd" / "referencia"
pytestmark = pytest.mark.skipif(not REF.is_dir(), reason="xsd/referencia ausente")


@functools.cache
def schema(rel: str) -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(REF / rel)))


def assert_valido(xml: bytes | etree._Element, rel: str) -> None:
    el = etree.fromstring(xml) if isinstance(xml, bytes) else xml
    s = schema(rel)
    if not s.validate(el):
        erros = "\n".join(f"linha {e.line}: {e.message}" for e in s.error_log)
        pytest.fail(f"XML não valida contra {rel}:\n{erros}")


@pytest.fixture
def fx(db):
    return cenario_fiscal(db)


# ---------------------------------------------------------------- NFS-e Nacional
def test_dps_assinada_valida_no_xsd(db, cenario):
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    assert job.status == "autorizado"
    doc = db.get(FiscalDocument, job.document_id)
    assert_valido(storage.read(doc.xml_dps_path), "nfse/DPS_v1.01.xsd")


def test_dps_com_retencoes_e_ibs_cbs_valida_no_xsd(db, cenario):
    sv = cenario["service"]
    sv.retencoes = {"piscofins": {"CST": "01", "vBCPisCofins": "1500.00", "pAliqPis": "0.65", "pAliqCofins": "3.00",
                                  "vPis": "9.75", "vCofins": "45.00", "tpRetPisCofins": "1"},
                    "vRetIRRF": "22.50", "vRetCSLL": "15.00"}
    sv.ibs_cbs = {"CST": "000", "cClassTrib": "000001", "indFinal": "0", "cIndOp": "100301", "indDest": "0"}
    db.commit()
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    doc = db.get(FiscalDocument, job.document_id)
    xml = storage.read(doc.xml_dps_path)
    assert b"<tribFed>" in xml and b"<IBSCBS>" in xml
    assert_valido(xml, "nfse/DPS_v1.01.xsd")


def test_pedido_cancelamento_nfse_valida_no_xsd(db, cenario):
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    doc = db.get(FiscalDocument, job.document_id)
    db.add(FiscalEvent(tenant_id=job.tenant_id, document_id=doc.id, tipo="cancelamento",
                       codigo_motivo="1", motivo="Serviço não prestado por desistência do cliente"))
    db.commit()
    ev = emission.processar_evento(db, fabrica())
    assert ev.xml_pedido_path
    assert_valido(storage.read(ev.xml_pedido_path), "nfse/pedRegEvento_v1.01.xsd")


# ---------------------------------------------------------------- NF-e 55 / NFC-e 65
@pytest.mark.parametrize("modelo", ["55", "65"])
def test_nfe_e_nfce_assinadas_validam_no_xsd(db, fx, modelo):
    doc = emitir(db, fx, modelo)
    assert doc.status == "autorizado"
    assert_valido(storage.read(doc.xml_path), "nfe/nfe_v4.00.xsd")
    assert_valido(storage.read(doc.xml_proc_path), "nfe/procNFe_v4.00.xsd")


def test_nfce_contingencia_offline_valida_no_xsd(db, fx):
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx, "65"))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    dfe.solicitar_contingencia(db, d, "SEFAZ indisponível no momento da venda", None)
    db.commit()
    d = dfe.processar_um(db, fab("indisponivel"))
    assert_valido(storage.read(d.xml_path), "nfe/nfe_v4.00.xsd")


def test_eventos_nfe_validam_no_xsd(db, fx):
    doc = emitir(db, fx)
    dfe.solicitar_evento(db, doc, "110110", {"correcao": "Correção do endereço de entrega do destinatário"}, None)
    db.commit()
    cce = dfe.processar_evento_um(db, fab())
    dfe.solicitar_evento(db, doc, "110111", {"justificativa": "Erro na emissão: operação não realizada"}, None)
    db.commit()
    canc = dfe.processar_evento_um(db, fab())
    for ev, pasta, raiz in ((cce, "nfe_evento_cce", "CCe"), (canc, "nfe_evento_cancel", "CancNFe")):
        x = etree.fromstring(storage.read(ev.xml_path))
        nome = etree.QName(x).localname
        arquivo = {"envEvento": f"env{raiz if raiz == 'CCe' else 'EventoCancNFe'}_v1.00.xsd",
                   "evento": f"{raiz if raiz == 'CCe' else 'eventoCancNFe'}_v1.00.xsd"}[nome]
        assert_valido(x, f"{pasta}/{arquivo}")


def test_inutilizacao_valida_no_xsd(db, fx):
    doc = emitir(db, fx)
    dfe.solicitar_inutilizacao(db, fx["tenant"].id, fx["issuer"], "55", doc.serie, 2, 4,
                               "Quebra de sequência na numeração", None)
    db.commit()
    inut = dfe.processar_inutilizacao_um(db, fab())
    assert_valido(storage.read(inut.xml_path), "nfe/inutNFe_v4.00.xsd")


def test_dps_assinada_em_sha1_valida_e_verifica(db, cenario, monkeypatch):
    """Alternativa configurável (NFSE_ASSINATURA_ALGORITMO=sha1) para conferência na produção restrita."""
    from app.config import get_settings
    from app.services.certs import material_simulacao, verificar_assinatura
    monkeypatch.setenv("NFSE_ASSINATURA_ALGORITMO", "sha1")
    get_settings.cache_clear()
    try:
        emission.agendar(db, AGORA)
        job = emission.processar_um(db, fabrica(), agora=AGORA)
        doc = db.get(FiscalDocument, job.document_id)
        xml = storage.read(doc.xml_dps_path)
        assert b"rsa-sha1" in xml
        assert_valido(xml, "nfse/DPS_v1.01.xsd")
        verificar_assinatura(etree.fromstring(xml), material_simulacao(storage.root()).cert_pem)
    finally:
        monkeypatch.delenv("NFSE_ASSINATURA_ALGORITMO")
        get_settings.cache_clear()

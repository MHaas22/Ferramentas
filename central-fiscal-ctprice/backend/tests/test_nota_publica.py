"""Página da nota sem login (/nota/<chave>) — dados FICTÍCIOS."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.api import nota_publica
from app.deps import _hits
from app.models import AuditLog, FiscalDocument
from app.services import emission

from .conftest import criar_usuario, login
from .fiscal_fixtures import cenario_fiscal
from .test_dfe import emitir

CHAVE = "5" * 50


@pytest.fixture(autouse=True)
def _zera_limite():
    _hits.clear()
    yield
    _hits.clear()


@pytest.fixture
def doc(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    j = client.post("/api/emissoes/avulsa", headers=h, json={
        "issuer_id": str(cenario["issuer"].id), "customer_id": str(cenario["customer"].id),
        "service_profile_id": str(cenario["service"].id), "valor": "250.00", "competencia": "2026-11-01"}).json()
    client.post(f"/api/emissoes/{j['id']}/enviar-para-aprovacao", headers=h)
    client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h)
    d = db.get(FiscalDocument, emission.processar_um(db).document_id)
    d.chave_acesso, d.ambiente = CHAVE, "producao"
    db.commit()
    client.cookies.clear()  # daqui em diante, sem login
    return d


def test_abre_na_tela_sem_login_fora_dos_buscadores_e_na_auditoria(client, db, doc):
    r = client.get(f"/nota/{CHAVE}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert 'src="data:image/png;base64,iVBOR' in r.text and f'href="/nota/{CHAVE}/pdf"' in r.text and "Baixar PDF" in r.text
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert "noindex" in r.headers["x-robots-tag"] and r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.acao == "documento.visto_pelo_link")) == 1
    assert client.get(f"/api/documentos/{doc.id}/danfse").status_code == 401  # o resto continua com login


def test_baixar_pdf_sem_login_e_na_auditoria(client, db, doc):
    r = client.get(f"/nota/{CHAVE}/pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == f'attachment; filename="DANFSe-{CHAVE}.pdf"'
    assert "noindex" in r.headers["x-robots-tag"] and r.headers["cache-control"] == "no-store"
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.acao == "documento.baixado_pelo_link")) == 1


def test_sem_a_imagem_abre_o_pdf(client, doc, monkeypatch):
    def falha(_pdf):
        raise RuntimeError("PDFium")
    monkeypatch.setattr(nota_publica.danfse, "imagens", falha)
    r = client.get(f"/nota/{CHAVE}")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and r.headers["content-disposition"].startswith("inline")


def test_so_abre_nota_de_producao_emitida_e_com_a_chave_inteira(client, db, doc):
    for c in ("4" * 50, "5" * 49, "5" * 51, "x", "%25", "5" * 49 + "%0A"):
        r = client.get(f"/nota/{c}")
        assert r.status_code == 404 and b"%PDF" not in r.content
        assert client.get(f"/nota/{c}/pdf").status_code == 404
    for campo, valor in (("ambiente", "homologacao"), ("status", "rejeitado")):
        antes = getattr(doc, campo)
        setattr(doc, campo, valor)
        db.commit()
        assert client.get(f"/nota/{CHAVE}").status_code == client.get(f"/nota/{CHAVE}/pdf").status_code == 404
        setattr(doc, campo, antes)
        db.commit()
    doc.status = "cancelado"
    db.commit()
    r = client.get(f"/nota/{CHAVE}")
    assert r.status_code == 200 and "(cancelada)" in r.text


def test_limite_vale_tambem_para_a_chave_certa(client, doc, monkeypatch):
    monkeypatch.setattr(nota_publica, "LIMITE", 3)
    for _ in range(3):
        assert client.get("/nota/" + "4" * 50).status_code == 404
    r = client.get(f"/nota/{CHAVE}")
    assert r.status_code == 429 and b"%PDF" not in r.content
    assert client.get(f"/nota/{CHAVE}/pdf").status_code == 429


@pytest.fixture
def nfe(client, db):
    d = emitir(db, cenario_fiscal(db))
    assert d.status == "autorizado" and len(d.chave) == 44
    d.ambiente = "producao"
    db.commit()
    return d


def test_nfe_abre_o_danfe_sem_login_e_fica_na_auditoria(client, db, nfe):
    r = client.get(f"/nota/{nfe.chave}")
    assert r.status_code == 200 and "data:image/png;base64," in r.text and f"Nota fiscal nº {nfe.numero}" in r.text
    pdf = client.get(f"/nota/{nfe.chave}/pdf")
    assert pdf.content.startswith(b"%PDF") and pdf.headers["content-disposition"] == f'attachment; filename="DANFE-{nfe.chave}.pdf"'
    assert "noindex" in r.headers["x-robots-tag"] and r.headers["cache-control"] == "no-store"
    log = db.scalar(select(AuditLog).where(AuditLog.acao == "documento.visto_pelo_link"))
    assert log.entidade == "dfe" and str(log.entidade_id) == str(nfe.id)
    for caminho in ("danfe", "proc"):  # o resto continua com login
        assert client.get(f"/api/dfe/{nfe.id}/arquivo/{caminho}").status_code == 401


def test_nfe_so_abre_de_producao_emitida_e_modelo_55(client, db, nfe):
    chave = nfe.chave
    for c in (chave[:-1], chave + "0", "4" * 44, chave[:-1] + "%0A"):
        assert client.get(f"/nota/{c}").status_code == 404
    for campo, valor in (("ambiente", "homologacao"), ("status", "rejeitado"), ("status", "bloqueado"), ("modelo", "65")):
        antes = getattr(nfe, campo)
        setattr(nfe, campo, valor)
        db.commit()
        assert client.get(f"/nota/{chave}").status_code == 404, (campo, valor)
        setattr(nfe, campo, antes)
        db.commit()
    nfe.status = "cancelado"
    db.commit()
    assert client.get(f"/nota/{chave}").status_code == 200


def test_nfe_com_arquivo_indisponivel_avisa_sem_erro(client, db, nfe):
    nfe.xml_proc_path = "sumiu/nao-existe-procNFe.xml"
    db.commit()
    r = client.get(f"/nota/{nfe.chave}")
    assert r.status_code == 404 and "não está disponível" in r.text

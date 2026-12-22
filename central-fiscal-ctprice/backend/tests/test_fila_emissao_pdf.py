"""Relatório em PDF da Fila de emissão: respeita os filtros marcados na tela — dados FICTÍCIOS."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import select

from app.models import AuditLog, EmissionJob, utcnow

from .conftest import criar_cenario, criar_usuario, login
from .test_painel_notas import _texto_pdf

URL = "/api/emissoes/relatorio.pdf"


def _job(db, cen, status, tomador, comp=dt.date(2026, 12, 1), valor="1500.00", motivo=None):
    db.add(EmissionJob(tenant_id=cen["tenant"].id, issuer_id=cen["issuer"].id, customer_id=cen["customer"].id,
                       origem="painel", competencia=comp, ambiente="simulado", status=status, status_motivo=motivo,
                       agendado_para=utcnow(), valor=Decimal(valor),
                       snapshot={"issuer": {"razao_social": cen["issuer"].razao_social, "cnpj": cen["issuer"].cnpj},
                                 "customer": {"razao_social": tomador, "documento": "11444777000161"},
                                 "service": {"nome": "16.02.01 Frete"}, "descricao": "Frete"}))


def test_pdf_da_fila_respeita_os_filtros_marcados(client, db):
    cen = criar_cenario(db, "Empresa A", "11222333000181")
    t = cen["tenant"].id
    _job(db, cen, "bloqueado", "BLOQUEADA & CIA <LTDA>", motivo="Painel: escolha o serviço da nota → use Trocar serviço")
    _job(db, cen, "rejeitado", "REJEITADA LTDA", valor="2000.00")
    _job(db, cen, "autorizado", "AUTORIZADA LTDA")
    _job(db, cen, "bloqueado", "NOVEMBRO LTDA", comp=dt.date(2026, 11, 1))
    outra = criar_cenario(db, "Empresa B", "11444777000161")
    _job(db, outra, "bloqueado", "DE OUTRA EMPRESA LTDA")
    criar_usuario(db, t)
    db.commit()
    h = login(client, tenant_id=t)
    prob = "?status=bloqueado,resultado_incerto,rejeitado"
    r = client.get(URL + prob, headers=h)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    txt = _texto_pdf(r.content).replace("\r\n", " ")
    assert "Filtro: Com problema" in txt and "BLOQUEADA & CIA <LTDA>" in txt and "REJEITADA LTDA" in txt and "NOVEMBRO" in txt
    assert "AUTORIZADA LTDA" not in txt and "DE OUTRA EMPRESA" not in txt
    assert "3 notas neste relatório" in txt and "R$ 5.000,00" in txt and "escolha o serviço" in txt
    assert txt.count("A escolher") == 1 and txt.count("16.02.01 Frete") == 2
    txt = _texto_pdf(client.get(URL + prob + "&competencia=2026-12-01&q=bloq", headers=h).content)
    assert "BLOQUEADA" in txt and "REJEITADA LTDA" not in txt and "NOVEMBRO" not in txt and "12/2026" in txt
    lista = client.get("/api/emissoes?q=bloq", headers=h)  # a busca da tela usa o mesmo filtro
    assert lista.status_code == 200 and lista.json()["total"] == 1
    todas = _texto_pdf(client.get(URL, headers=h).content)
    assert "Filtro: Todas" in todas and "AUTORIZADA LTDA" in todas and "4 notas" in todas
    assert "Nenhuma emissão neste filtro" in _texto_pdf(client.get(URL + "?status=cancelado", headers=h).content)
    assert client.get("/api/dfe?q=bloq", headers=h).status_code == 200  # mesma busca na tela de NF-e
    assert client.get(f"{URL}?issuer_id={outra['issuer'].id}", headers=h).status_code == 404
    assert len(list(db.scalars(select(AuditLog).where(AuditLog.acao == "emissoes.relatorio_pdf")))) == 4


def test_pdf_da_fila_nao_corta_a_lista_calado(client, db, monkeypatch):
    from app.api import emissoes
    cen = criar_cenario(db, "Empresa A", "11222333000181")
    for i in range(2):
        _job(db, cen, "autorizado", f"T{i}")
    criar_usuario(db, cen["tenant"].id)
    db.commit()
    h = login(client, tenant_id=cen["tenant"].id)
    monkeypatch.setattr(emissoes, "PDF_MAX", 1)
    r = client.get(URL, headers=h)
    assert r.status_code == 422 and "escolha uma competência" in r.json()["detail"]
    client.cookies.clear()
    assert client.get(URL).status_code == 401

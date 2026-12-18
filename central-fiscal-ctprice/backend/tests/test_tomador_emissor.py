"""Troca do emissor no cadastro do tomador — dados FICTÍCIOS."""
from __future__ import annotations

from decimal import Decimal

from app.models import Customer, Issuer

from .conftest import criar_cenario, criar_usuario, login


def _segundo_emissor(db, cen):
    i = Issuer(tenant_id=cen["tenant"].id, cnpj="11444777000161", razao_social="EMPRESA B LTDA", municipio_ibge="5002704",
               uf="MS", op_simples_nacional="3", reg_ap_trib_sn="1", reg_especial_trib="0", ambiente="simulado",
               serie_dps="900", p_tot_trib_sn=Decimal("6.00"))
    db.add(i)
    db.commit()
    return i


def _corpo(c: Customer, issuer_id) -> dict:
    return {"issuer_id": str(issuer_id), "documento": c.documento, "razao_social": c.razao_social, "email": c.email,
            "cep": c.cep, "logradouro": c.logradouro, "numero": c.numero, "bairro": c.bairro,
            "municipio_ibge": c.municipio_ibge, "uf": c.uf}


def test_troca_emissor_de_tomador_sem_historico(client, db):
    cen = criar_cenario(db, "Empresa A", "11222333000181")
    criar_usuario(db, cen["tenant"].id)
    b = _segundo_emissor(db, cen)
    novo = Customer(tenant_id=cen["tenant"].id, issuer_id=cen["issuer"].id, external_id="C2", tipo_documento="CPF",
                    documento="52998224725", razao_social="OUTRO TOMADOR", cep="79002000", logradouro="Rua A",
                    numero="1", bairro="Centro", municipio_ibge="5002704", uf="MS")
    db.add(novo)
    db.commit()
    h = login(client, tenant_id=cen["tenant"].id)
    r = client.put(f"/api/tomadores/{novo.id}", headers=h, json=_corpo(novo, b.id))
    assert r.status_code == 200, r.text
    assert r.json()["issuer_id"] == str(b.id)


def test_tomador_com_programacao_nao_troca_de_emissor(client, db):
    cen = criar_cenario(db, "Empresa A", "11222333000181")
    criar_usuario(db, cen["tenant"].id)
    b = _segundo_emissor(db, cen)
    h = login(client, tenant_id=cen["tenant"].id)
    r = client.put(f"/api/tomadores/{cen['customer'].id}", headers=h, json=_corpo(cen["customer"], b.id))
    assert r.status_code == 409 and "1 programação(ões)" in r.json()["detail"]
    db.refresh(cen["customer"])
    assert cen["customer"].issuer_id == cen["issuer"].id

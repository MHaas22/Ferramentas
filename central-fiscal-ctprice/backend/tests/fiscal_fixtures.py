"""Fixtures FICTÍCIAS para os testes DF-e (nenhum dado real)."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from app.fiscal import catalogo
from app.models import Customer, Issuer, Tenant
from app.models_fiscal import Product, TaxRule, TaxRuleVersion


def cnpj_com_dv(base12: str) -> str:
    vals = [int(c) for c in base12]
    for n in (12, 13):
        pesos = list(range(n - 7, 1, -1)) + list(range(9, 1, -1))
        r = sum(v * p for v, p in zip(vals, pesos)) % 11
        vals.append(0 if r < 2 else 11 - r)
    return "".join(map(str, vals))


def emissor(db, tenant, cnpj: str, nome: str, ambiente="simulado") -> Issuer:
    i = Issuer(tenant_id=tenant.id, cnpj=cnpj, razao_social=nome, municipio_ibge="5002704", municipio_nome="CAMPO GRANDE",
               uf="MS", inscricao_estadual="280000000", crt="3", op_simples_nacional="1", reg_especial_trib="0",
               cep="79002000", logradouro="RUA FICTICIA", numero="100", bairro="CENTRO", ambiente=ambiente, serie_dps="900")
    db.add(i)
    db.flush()
    return i


def regra(db, tenant, *, modelo="55", operacao="venda", cfop="5102", inicio=dt.date(2026, 1, 1), fim=None,
          params=None, nome=None, aprovar=True, **filtros) -> TaxRule:
    r = TaxRule(tenant_id=tenant.id, nome=nome or f"{operacao} {modelo} {cfop}", modelo=modelo, operacao=operacao,
                cfop=cfop, uf_origem=filtros.pop("uf_origem", "MS"), **filtros)
    db.add(r)
    db.flush()
    p = params or {"icms_cst": "00", "icms_aliquota": "17", "pis_cst": "01", "pis_aliquota": "1.65",
                   "cofins_cst": "01", "cofins_aliquota": "7.6"}
    n = len(db.query(TaxRuleVersion).filter(TaxRuleVersion.rule_id == r.id).all()) + 1
    db.add(TaxRuleVersion(tenant_id=tenant.id, rule_id=r.id, versao=n, vigencia_inicio=inicio, vigencia_fim=fim,
                          parametros=p, status="aprovada" if aprovar else "rascunho"))
    db.flush()
    return r


def cenario_fiscal(db, nome="Empresa DF-e", cnpj="11222333000181") -> dict:
    catalogo.sincronizar(db)
    t = Tenant(nome=nome)
    db.add(t)
    db.flush()
    i = emissor(db, t, cnpj, f"{nome} LTDA (FICTICIA)")
    dest_cnpj = cnpj_com_dv("987654320001")
    c = Customer(tenant_id=t.id, issuer_id=i.id, external_id="D1", tipo_documento="CNPJ", documento=dest_cnpj,
                 razao_social="CLIENTE CONTRIBUINTE FICTICIO", inscricao_estadual="281234567", ind_ie_dest="1",
                 cep="79002000", logradouro="AV FICTICIA", numero="50", bairro="CENTRO", municipio_ibge="5002704",
                 municipio_nome="CAMPO GRANDE", uf="MS", email="cliente@exemplo.com.br")
    cf = Customer(tenant_id=t.id, issuer_id=i.id, external_id="CF1", tipo_documento="CPF", documento="01234567890",
                  razao_social="CONSUMIDOR FICTICIO", ind_ie_dest="9")
    p1 = Product(tenant_id=t.id, issuer_id=i.id, codigo="P001", descricao="PRODUTO FICTICIO A", ncm="22030000",
                 unidade="UN", origem="0", valor_unitario=Decimal("33.33"), gtin="7891000315507")
    p2 = Product(tenant_id=t.id, issuer_id=i.id, codigo="P002", descricao="PRODUTO FICTICIO B", ncm="61091000",
                 unidade="UN", origem="0", valor_unitario=Decimal("10.00"))
    db.add_all([c, cf, p1, p2])
    db.flush()
    regra(db, t, modelo="55")
    regra(db, t, modelo="65", cfop="5102")
    db.commit()
    return {"tenant": t, "issuer": i, "dest": c, "consumidor": cf, "p1": p1, "p2": p2}


def dados_doc(c: dict, modelo="55", **extra) -> dict:
    d = {"issuer_id": c["issuer"].id, "modelo": modelo,
         "customer_id": c["dest"].id if modelo == "55" else None,
         "itens": [{"product_id": c["p1"].id, "quantidade": Decimal("3"), "desconto": Decimal("0")},
                   {"product_id": c["p2"].id, "quantidade": Decimal("2"), "valor_unitario": Decimal("10.005")}],
         "pagamentos": [{"meio": "01", "valor": Decimal("200.00")}], "info_adicional": "Documento de teste"}
    d.update(extra)
    return d

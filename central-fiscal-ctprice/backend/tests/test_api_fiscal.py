"""API da Central Fiscal: RBAC, isolamento, matriz, pausa geral, habilitações, regras e DF-e."""
from decimal import Decimal

from sqlalchemy import select

from app.models_fiscal import DfeDocument, FiscalCapability, IssuerEnablement

from .conftest import criar_usuario, login
from .fiscal_fixtures import cenario_fiscal


def _corpo(fx, modelo="55"):
    return {"issuer_id": str(fx["issuer"].id), "modelo": modelo,
            "customer_id": str(fx["dest"].id) if modelo == "55" else None,
            "itens": [{"product_id": str(fx["p1"].id), "quantidade": "2"}],
            "pagamentos": [{"meio": "01", "valor": "100.00"}]}


def test_matriz_de_capacidades(client, db):
    fx = cenario_fiscal(db)
    criar_usuario(db, fx["tenant"].id)
    h = login(client, tenant_id=fx["tenant"].id)
    m = client.get("/api/capacidades", headers=h).json()
    por = {(c["modelo"], c["uf"]): c for c in m["itens"]}
    assert por[("55", "MS")]["adaptador"] == "nfe_ms" and por[("65", "MS")]["contingencia_permitida"]
    assert por[("NFSE", "BR")]["recorrencia_permitida"] and por[("55", "MS")]["recorrencia_permitida"]
    assert not por[("63", "MS")]["recorrencia_permitida"]
    assert por[("57", "MS")]["adaptador"] == "cte_ms" and "event:110112" in por[("58", "MS")]["operacoes"]
    assert "inutilizar" not in por[("57", "MS")]["operacoes"] + por[("67", "MS")]["operacoes"] + por[("58", "MS")]["operacoes"]
    for mod in ("63", "64", "62", "66", "75", "76", "77", "99"):
        assert por[(mod, "MS")]["adaptador"] is None and por[(mod, "MS")]["operacoes"] == []
    assert not any(c["producao_habilitada"] or c["homologacao_comprovada"] for c in m["itens"])
    assert m["servidor"]["dfe_producao"] is False


def test_rbac_e_fluxo_dfe_pela_api(client, db):
    fx = cenario_fiscal(db)
    t = fx["tenant"].id
    criar_usuario(db, t, email="leitor@t.com", role="consulta")
    criar_usuario(db, t, email="fiscal@t.com", role="fiscal")
    hl = login(client, "leitor@t.com", tenant_id=t)
    assert client.post("/api/dfe", headers=hl, json=_corpo(fx)).status_code == 403
    client.cookies.clear()
    hf = login(client, "fiscal@t.com", tenant_id=t)
    r = client.post("/api/dfe", headers=hf, json=_corpo(fx))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "rascunho" and d["totais"]["v_nf"] == "66.66" and len(d["itens"][0]["trilha"]) >= 3
    assert client.post(f"/api/dfe/{d['id']}/enviar-aprovacao", headers=hf).json()["status"] == "aguardando_aprovacao"
    assert client.post(f"/api/dfe/{d['id']}/aprovar", headers=hf).json()["status"] == "pendente"
    from app.fiscal import dfe
    assert dfe.processar_um(db).status == "autorizado"
    assert client.get(f"/api/dfe/{d['id']}/arquivo/proc", headers=hf).status_code == 200
    r = client.get(f"/api/dfe/{d['id']}/arquivo/danfe", headers=hf)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content[:5] == b"%PDF-"
    # fiscal não autoriza produção
    assert client.post(f"/api/emissores/{fx['issuer'].id}/habilitacoes/producao", headers=hf,
                       json={"modelo": "55", "serie": "1", "autorizar": True, "confirmacao": fx["issuer"].cnpj}).status_code == 403
    # modelo sem adaptador
    r = client.post("/api/dfe", headers=hf, json=_corpo(fx, "62"))
    assert r.status_code == 422 and "adaptador" in r.json()["detail"]


def test_isolamento_dfe(client, db):
    a = cenario_fiscal(db, "A", "11222333000181")
    b = cenario_fiscal(db, "B", "11444777000161")
    from app.fiscal import dfe
    from .fiscal_fixtures import dados_doc
    doc_b = dfe.criar_documento(db, b["tenant"].id, None, dados_doc(b))
    db.commit()
    criar_usuario(db, a["tenant"].id)
    h = login(client, tenant_id=a["tenant"].id)
    assert client.get(f"/api/dfe/{doc_b.id}", headers=h).status_code == 404
    assert client.get("/api/dfe", headers=h).json()["total"] == 0
    corpo = _corpo(a)
    corpo["itens"][0]["product_id"] = str(b["p1"].id)  # produto de outra empresa
    assert client.post("/api/dfe", headers=h, json=corpo).status_code == 422
    assert client.get(f"/api/produtos?issuer_id={b['issuer'].id}", headers=h).json() == []


def test_pausa_geral_permissoes(client, db):
    fx = cenario_fiscal(db)
    criar_usuario(db, fx["tenant"].id)
    h = login(client, tenant_id=fx["tenant"].id)
    assert client.post("/api/sistema/pausa", headers=h, json={"ativa": True, "motivo": "incidente"}).json()["ativa"]
    assert client.post("/api/sistema/pausa", headers=h, json={"ativa": False}).status_code == 403  # retomar = superadmin


def test_habilitacao_csc_nao_retorna_e_producao_bloqueada(client, db):
    fx = cenario_fiscal(db)
    criar_usuario(db, fx["tenant"].id)
    h = login(client, tenant_id=fx["tenant"].id)
    iid = fx["issuer"].id
    r = client.put(f"/api/emissores/{iid}/habilitacoes", headers=h, json={
        "modelo": "65", "ambiente": "homologacao", "serie": "2", "credenciamento_confirmado": True,
        "csc_id": "000001", "csc": "CSC-FICTICIO-1234567890"})
    assert r.status_code == 200 and r.json()["csc_configurado"] and "csc" not in r.json() and "csc_enc" not in r.json()
    assert "CSC-FICTICIO" not in client.get(f"/api/emissores/{iid}/habilitacoes", headers=h).text
    assert client.put(f"/api/emissores/{iid}/habilitacoes", headers=h,
                      json={"modelo": "55", "ambiente": "producao"}).status_code == 409
    r = client.post(f"/api/emissores/{iid}/habilitacoes/producao", headers=h,
                    json={"modelo": "55", "serie": "1", "autorizar": True, "confirmacao": fx["issuer"].cnpj})
    assert r.status_code == 409 and "matriz" in r.json()["detail"]
    # admin de empresa não marca homologação/produção na matriz (somente superadmin)
    cap = db.scalar(select(FiscalCapability).where(FiscalCapability.modelo == "55"))
    assert client.post(f"/api/capacidades/{cap.id}/homologacao", headers=h,
                       json={"comprovada": True, "evidencia": "x" * 40}).status_code == 403


def test_regras_api_vigencia_sobreposta_e_simulacao(client, db):
    fx = cenario_fiscal(db)
    criar_usuario(db, fx["tenant"].id)
    h = login(client, tenant_id=fx["tenant"].id)
    r = client.post("/api/regras-fiscais", headers=h, json={"nome": "Venda interestadual", "modelo": "55",
                    "operacao": "venda", "cfop": "6102", "uf_origem": "MS", "uf_destino": "SP"}).json()
    params = {"icms_cst": "00", "icms_aliquota": "12", "pis_cst": "01", "pis_aliquota": "1.65", "cofins_cst": "01",
              "cofins_aliquota": "7.6"}
    r = client.post(f"/api/regras-fiscais/{r['id']}/versoes", headers=h,
                    json={"vigencia_inicio": "2026-01-01", "parametros": params, "fundamento": "Informado pelo fiscal"}).json()
    v1 = r["versoes"][0]["id"]
    assert client.post(f"/api/regras-fiscais/versoes/{v1}/aprovar", headers=h).status_code == 200
    r = client.post(f"/api/regras-fiscais/{r['id']}/versoes", headers=h,
                    json={"vigencia_inicio": "2026-06-01", "parametros": params}).json()
    v2 = r["versoes"][0]["id"]
    assert client.post(f"/api/regras-fiscais/versoes/{v2}/aprovar", headers=h).status_code == 409  # sobreposição
    s = client.post("/api/regras-fiscais/simular", headers=h, json={
        "issuer_id": str(fx["issuer"].id), "product_id": str(fx["p1"].id), "modelo": "55", "uf_destino": "SP",
        "ind_ie_dest": "1", "quantidade": "1", "valor_unitario": "100"}).json()
    assert s["ok"] and s["cfop"] == "6102" and s["tributos"]["icms"]["v_icms"] == "12.00"
    s = client.post("/api/regras-fiscais/simular", headers=h, json={
        "issuer_id": str(fx["issuer"].id), "product_id": str(fx["p1"].id), "modelo": "55", "uf_destino": "PR",
        "operacao": "remessa", "quantidade": "1", "valor_unitario": "100"}).json()
    assert not s["ok"] and "Sem regra" in s["erro"]


def test_produto_gtin_invalido(client, db):
    fx = cenario_fiscal(db)
    criar_usuario(db, fx["tenant"].id)
    h = login(client, tenant_id=fx["tenant"].id)
    base = {"issuer_id": str(fx["issuer"].id), "codigo": "X1", "descricao": "Item", "ncm": "22030000", "unidade": "UN"}
    assert client.post("/api/produtos", headers=h, json={**base, "gtin": "7891000315508"}).status_code == 422
    assert client.post("/api/produtos", headers=h, json={**base, "ncm": "2203"}).status_code == 422
    assert client.post("/api/produtos", headers=h, json={**base, "gtin": "7891000315507"}).status_code == 200


def test_relatorios_dfe_e_contabil(client, db):
    import datetime as dt
    from app.fiscal import dfe
    from .fiscal_fixtures import dados_doc
    fx = cenario_fiscal(db)
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    db.commit()
    dfe.processar_um(db)
    criar_usuario(db, fx["tenant"].id)
    h = login(client, tenant_id=fx["tenant"].id)
    r = client.get("/api/relatorios/dfe", headers=h).json()
    assert r["totais"]["autorizado"] == "120.00" and r["quantidade"] == 1
    assert client.get("/api/relatorios/dfe.xlsx", headers=h).status_code == 200
    assert client.get("/api/relatorios/dfe-zip", headers=h).status_code == 200
    hoje = dt.date.today()
    c = client.get(f"/api/relatorios/contabil.csv?de={hoje.replace(day=1)}&ate={hoje}", headers=h).text
    linhas = c.strip().splitlines()
    assert linhas[0].lstrip("﻿").startswith("tipo;modelo") and linhas[1].startswith("DFE;55") and ";5102;" in linhas[1]
    dash = client.get("/api/dashboard", headers=h).json()
    assert dash["dfe_por_status"]["55:autorizado"] == 1 and dash["pausa_geral"] is False

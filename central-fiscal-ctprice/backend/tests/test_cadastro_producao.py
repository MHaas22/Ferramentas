"""Cadastro de emissor que já nasce em produção, com habilitações e programações prontas."""
from __future__ import annotations

import types

from sqlalchemy import select

from app.api import cadastros
from app.models import Issuer, RecurrenceRule
from app.models_fiscal import IssuerEnablement

from .conftest import criar_usuario, login

CNPJ = "11444777000161"


def _corpo(**extra):
    return {"cnpj": "11.444.777/0001-61", "razao_social": "NOVA EMPRESA LTDA", "municipio_ibge": "5002704", "uf": "MS",
            "op_simples_nacional": "3", "reg_ap_trib_sn": "1", "p_tot_trib_sn": "6", "serie_dps": "1",
            "ambiente": "producao", "emissao_api_confirmada": True, **extra}


def _liberar(monkeypatch, dfe=True):
    monkeypatch.setattr(cadastros, "producao_liberada_no_servidor", lambda: True)
    s = types.SimpleNamespace(app_env="producao", dfe_producao_habilitada=dfe, nfse_producao_habilitada=True,
                              **{k: getattr(cadastros.get_settings(), k) for k in ("cnpj_consulta_timeout_s",)})
    monkeypatch.setattr(cadastros, "get_settings", lambda: s)


def test_servidor_bloqueado_recusa_cadastro_em_producao(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    r = client.post("/api/emissores", headers=h, json=_corpo())
    assert r.status_code == 409 and "bloqueada" in r.json()["detail"]


def test_cadastro_nasce_em_producao_autorizado_por_quem_cadastrou(client, db, cenario, monkeypatch):
    u = criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    _liberar(monkeypatch)
    assert client.post("/api/emissores", headers=h, json=_corpo(emissao_api_confirmada=False)).status_code == 409
    r = client.post("/api/emissores", headers=h, json=_corpo())
    assert r.status_code == 200, r.text
    em = db.get(Issuer, r.json()["id"])
    assert em.ambiente == "producao" and em.producao_autorizada and em.producao_autorizada_por == u.id

    # modelos DF-e marcados: homologação + produção já autorizada; credenciamento fica para a SEFAZ confirmar
    r = client.post(f"/api/emissores/{em.id}/habilitacoes/automaticas", headers=h, json={"modelos": ["55", "65"]})
    assert len(r.json()["pendentes"]) == 2          # matriz do banco de teste não libera produção DF-e
    from app.fiscal import catalogo
    monkeypatch.setattr(catalogo, "capacidade", lambda *a: types.SimpleNamespace(producao_habilitada=True))
    r = client.post(f"/api/emissores/{em.id}/habilitacoes/automaticas", headers=h, json={"modelos": ["55", "65"]})
    assert not r.json()["pendentes"]
    hs = db.scalars(select(IssuerEnablement).where(IssuerEnablement.issuer_id == em.id)).all()
    prod = {h.modelo: h for h in hs if h.ambiente == "producao"}
    assert {h.ambiente for h in hs} == {"homologacao", "producao"}
    assert all(not h.credenciamento_confirmado for h in hs)
    assert set(prod) <= {"55", "65"} and all(h.autorizado for h in prod.values())

    # programação criada por administrador para emissor em produção já sai autorizada
    db.refresh(em)
    cli = client.post("/api/tomadores", headers=h, json={"issuer_id": str(em.id), "documento": "01234567890",
                                                          "razao_social": "TOMADOR", "email": "t@exemplo.com.br"})
    assert cli.status_code == 200, cli.text
    serv = client.post("/api/lista-nacional/servicos/carregar", headers=h, json={"issuer_id": str(em.id), "codigos": ["171901"]})
    assert serv.status_code == 200, serv.text
    sid = client.get(f"/api/servicos?issuer_id={em.id}", headers=h).json()[0]["id"]
    rr = client.post("/api/recorrencias", headers=h, json={
        "issuer_id": str(em.id), "customer_id": cli.json()["id"], "service_profile_id": sid, "external_id": "C1",
        "valor": "100.00", "dia": 10, "data_inicio": "2027-01-01"})
    assert rr.status_code == 200, rr.text
    assert db.get(RecurrenceRule, rr.json()["id"]).producao_autorizada


def test_confirmacao_com_cnpj_mascarado_e_aceita(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    r = client.post(f"/api/emissores/{cenario['issuer'].id}/producao", headers=h,
                    json={"autorizar": True, "confirmacao": "11.222.333/0001-81"})
    assert r.status_code == 409 and "bloqueada" in r.json()["detail"]   # passou da conferência do CNPJ


def test_revisao_lista_pendencias_e_habilita(client, db, cenario, monkeypatch):
    from app.api import revisao
    from app.models import Certificate, utcnow
    import datetime as dt
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    em = cenario["issuer"]
    monkeypatch.setattr(revisao, "producao_liberada_no_servidor", lambda: True)
    linha = client.get("/api/revisao-producao", headers=h).json()[0]
    assert linha["situacao"] == "pendente" and any("certificado" in p["mensagem"].lower() for p in linha["pendencias"])
    assert client.post(f"/api/revisao-producao/{em.id}/habilitar", headers=h, json={}).status_code == 409

    db.add(Certificate(tenant_id=em.tenant_id, issuer_id=em.id, pfx_enc=b"x", senha_enc=b"x", subject="CN=X", cnpj_titular=em.cnpj,
                       not_before=utcnow() - dt.timedelta(days=1), not_after=utcnow() + dt.timedelta(days=200),
                       fingerprint_sha256="f" * 64))
    em.emissao_api_confirmada = False
    db.commit()
    linha = client.get("/api/revisao-producao", headers=h).json()[0]
    assert linha["pode_habilitar"] and linha["situacao"] == "pronta" and linha["servicos_prontos"] == 1
    assert linha["programacoes_sem_autorizacao"] == 1
    r = client.post(f"/api/revisao-producao/{em.id}/habilitar", headers=h, json={"confirmar_emissao_api": True})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert em.ambiente == "producao" and em.producao_autorizada and em.emissao_api_confirmada
    assert cenario["rule"].producao_autorizada
    assert r.json()["revisao"]["situacao"] == "producao"

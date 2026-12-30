"""Pedido de nota pelo link (/pedir-nota) — dados FICTÍCIOS, sem rede."""
from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy import func, select

from app.api import pedidos
from app.models import AuditLog, Customer, EmissionJob, Issuer, Membership, PedidoAcesso, PedidoNota
from app.services import cnpj_publico, emission

from .conftest import criar_cenario, criar_usuario, login

EMISSOR, CLIENTE = "11222333000181", "11444777000161"
CARTAO = {"razao_social": "CLIENTE MODELO LTDA", "cep": "79002000", "logradouro": "Rua B", "numero": "10", "complemento": None,
          "bairro": "Centro", "municipio_ibge": "5002704", "municipio_nome": "CAMPO GRANDE", "uf": "MS", "email": "contador@exemplo.com.br"}


@pytest.fixture(autouse=True)
def _sem_rede(monkeypatch):
    def consultar(doc, timeout=0):
        if doc != CLIENTE:
            raise cnpj_publico.CnpjNaoEncontrado(doc)
        return dict(CARTAO)
    monkeypatch.setattr(cnpj_publico, "consultar", consultar)


@pytest.fixture
def h(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    return login(client, tenant_id=cenario["tenant"].id)


@pytest.fixture
def codigo(client, h, cenario):
    r = client.post(f"/api/pedidos/acessos/{cenario['issuer'].id}/codigo", headers=h)
    assert r.status_code == 200, r.text
    return r.json()["codigo"]


def corpo(cenario, codigo, **k):
    return {"cnpj": "11.222.333/0001-81", "codigo": codigo, "chave_envio": str(uuid.uuid4()), "documento": "11.444.777/0001-61",
            "service_profile_id": str(cenario["service"].id), "valor": "2500.00", "competencia": dt.date.today().replace(day=1).isoformat(),
            "descricao": "Serviços do mês", "solicitante": "Pessoa Exemplo", "contato": "pessoa@exemplo.com.br"} | k


def pedir(client, b):
    r = client.post("/api/publico/pedidos", json=b)
    assert r.status_code == 200, r.text
    return r.json()["protocolo"]


def final(p, **k):
    return {c: p[c] for c in ("service_profile_id", "valor", "competencia", "descricao")} | k


def test_link_leva_a_pagina(client):
    r = client.get("/pedir-nota", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/#/pedir-nota"


def test_so_entra_com_cnpj_e_codigo_certos(client, db, h, cenario, codigo):
    ir = lambda c, k: client.post("/api/publico/pedidos/empresa", json={"cnpj": c, "codigo": k})  # noqa: E731
    r = ir(EMISSOR, codigo.lower().replace("-", " "))
    assert r.status_code == 200 and r.json()["empresa"] == "Empresa A LTDA"
    assert r.json()["servicos"] == [{"id": str(cenario["service"].id), "nome": "Honorários"}]
    errado, desconhecido = ir(EMISSOR, "AAAA-AAAA"), ir(CLIENTE, codigo)
    assert errado.status_code == desconhecido.status_code == 403 and errado.json() == desconhecido.json()
    # o código fica cifrado no banco
    assert codigo.replace("-", "").encode() not in db.scalar(select(PedidoAcesso.codigo_cifrado))
    # trocar o código derruba o anterior; desativar derruba o novo
    novo = client.post(f"/api/pedidos/acessos/{cenario['issuer'].id}/codigo", headers=h).json()["codigo"]
    assert ir(EMISSOR, codigo).status_code == 403 and ir(EMISSOR, novo).status_code == 200
    r = client.post(f"/api/pedidos/acessos/{cenario['issuer'].id}/desativar", headers=h).json()
    assert r["ativo"] is False and r["codigo"] is None and ir(EMISSOR, novo).status_code == 403


def test_tentativas_seguidas_sao_barradas(client, codigo, monkeypatch):
    monkeypatch.setattr(pedidos, "LIMITE_IP", 3)
    rs = [client.post("/api/publico/pedidos/empresa", json={"cnpj": EMISSOR, "codigo": "X"}).status_code for _ in range(4)]
    assert rs == [403, 403, 403, 429]
    assert client.post("/api/publico/pedidos/empresa", json={"cnpj": EMISSOR, "codigo": codigo}).status_code == 429


def test_cliente_vem_do_cadastro_ou_do_cartao(client, cenario, codigo):
    ver = lambda d: client.post("/api/publico/pedidos/tomador", json={"cnpj": EMISSOR, "codigo": codigo, "documento": d})  # noqa: E731
    assert ver("012.345.678-90").json() == {"razao_social": "TOMADOR TESTE", "municipio_nome": None, "uf": None, "cadastrado": True}
    assert ver(CLIENTE).json()["razao_social"] == "CLIENTE MODELO LTDA"
    assert ver("529.982.247-25").json()["razao_social"] is None
    assert ver("123").status_code == 422
    assert client.post("/api/publico/pedidos/tomador", json={"cnpj": EMISSOR, "codigo": "X", "documento": CLIENTE}).status_code == 403


def test_pedido_nao_emite_nada_ate_autorizar(client, db, h, cenario, codigo):
    b = corpo(cenario, codigo, email_cliente="financeiro@exemplo.com.br")
    n = pedir(client, b)
    assert pedir(client, b) == n  # segundo clique: mesmo protocolo
    assert db.scalar(select(func.count()).select_from(PedidoNota)) == 1
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 0
    assert db.scalar(select(func.count()).select_from(Customer).where(Customer.documento == CLIENTE)) == 0
    assert client.get("/api/pedidos/abertos", headers=h).json() == {"abertos": 1}
    p = client.get("/api/pedidos", headers=h).json()["itens"][0]
    assert p["protocolo"] == n and p["tomador"] == "CLIENTE MODELO LTDA" and p["avisos"][0].startswith("Cliente novo")
    aviso = client.get("/api/notificacoes?desde=2026-01-01T00:00:00Z", headers=h).json()["itens"][-1]
    assert aviso["tipo"] == "pedido" and aviso["job_id"] == p["id"]

    r = client.post(f"/api/pedidos/{p['id']}/autorizar", headers=h, json=final(p, valor="2600.00", descricao="Texto conferido"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "autorizado" and r.json()["situacao"] == "em_emissao"
    db.expire_all()
    j = db.get(EmissionJob, uuid.UUID(r.json()["job_id"]))
    assert (j.origem, j.status, str(j.valor)) == ("pedido", "pendente", "2600.00") and j.aprovado_por
    assert j.snapshot["descricao"] == "Honorarios contabeis - Texto conferido"
    c = db.get(Customer, j.customer_id)
    assert c.logradouro == "Rua B" and c.email == "financeiro@exemplo.com.br"  # nunca o e-mail do cartão CNPJ
    assert client.post(f"/api/pedidos/{p['id']}/autorizar", headers=h, json=final(p)).status_code == 409
    assert emission.processar_um(db).status == "autorizado"
    ped = client.post("/api/publico/pedidos/empresa", json={"cnpj": EMISSOR, "codigo": codigo}).json()["pedidos"][0]
    assert ped["situacao"] == "emitida" and ped["numero"] and ped["link"] is None  # link só para nota de produção
    acoes = set(db.scalars(select(AuditLog.acao)))
    assert {"pedido.recebido", "pedido.autorizado", "job.aprovado", "pedido.codigo_gerado"} <= acoes


def test_sem_se_identificar_e_cliente_sem_consulta(client, db, h, cenario, codigo):
    pedir(client, corpo(cenario, codigo, documento=None, sem_tomador=True))
    b = corpo(cenario, codigo, documento="529.982.247-25")
    r = client.post("/api/publico/pedidos", json=b)
    assert r.status_code == 422 and "nome do cliente" in r.json()["detail"]
    pedir(client, b | {"nome_cliente": "Cliente  Pessoa Física"})
    for p in client.get("/api/pedidos", headers=h).json()["itens"]:
        r = client.post(f"/api/pedidos/{p['id']}/autorizar", headers=h, json=final(p))
        assert r.status_code == 200, r.text
    nomes = {j.snapshot["customer"]["razao_social"] for j in db.scalars(select(EmissionJob))}
    assert nomes == {"Tomador não informado", "Cliente Pessoa Física"}


def test_nota_repetida_pede_confirmacao(client, db, h, cenario, codigo):
    pedir(client, corpo(cenario, codigo))
    pedir(client, corpo(cenario, codigo))
    p1, p2 = client.get("/api/pedidos", headers=h).json()["itens"]
    assert any("também está aberto" in a for a in p1["avisos"])
    assert client.post(f"/api/pedidos/{p1['id']}/autorizar", headers=h, json=final(p1)).status_code == 409
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 0
    assert client.post(f"/api/pedidos/{p1['id']}/autorizar", headers=h, json=final(p1, confirmar_repetida=True)).status_code == 200
    r = client.post(f"/api/pedidos/{p2['id']}/autorizar", headers=h, json=final(p2))
    assert r.status_code == 409 and "Já existe nota" in r.json()["detail"]
    r = client.post(f"/api/pedidos/{p2['id']}/devolver", headers=h, json={"motivo": "Pedido repetido"})
    assert r.json()["status"] == "devolvido"
    ped = client.post("/api/publico/pedidos/empresa", json={"cnpj": EMISSOR, "codigo": codigo}).json()["pedidos"][0]
    assert ped["situacao"] == "devolvido" and ped["motivo"] == "Pedido repetido"


def test_falha_ao_autorizar_nao_deixa_nada_pela_metade(client, db, h, cenario, codigo):
    pedir(client, corpo(cenario, codigo))
    db.get(Issuer, cenario["issuer"].id).op_simples_nacional = "1"  # não optante sem pTotTrib: a nota não valida
    db.commit()
    p = client.get("/api/pedidos", headers=h).json()["itens"][0]
    r = client.post(f"/api/pedidos/{p['id']}/autorizar", headers=h, json=final(p))
    assert r.status_code == 409 and "Cadastro incompleto" in r.json()["detail"]
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 0
    assert db.scalar(select(func.count()).select_from(Customer).where(Customer.documento == CLIENTE)) == 0
    assert client.get("/api/pedidos/abertos", headers=h).json() == {"abertos": 1}


@pytest.mark.parametrize("campo", [
    {"valor": "0"}, {"valor": "-5"}, {"descricao": "  "}, {"competencia": "2099-01-01"}, {"competencia": "2020-01-01"},
    {"sem_tomador": True}, {"documento": None}, {"email_cliente": "a@b.com, c@d.com"}, {"service_profile_id": str(uuid.uuid4())}])
def test_dados_invalidos_sao_recusados(client, cenario, codigo, campo):
    assert client.post("/api/publico/pedidos", json=corpo(cenario, codigo, **campo)).status_code == 422


def test_cada_empresa_e_cada_usuario_no_seu_lugar(client, db, h, cenario, codigo):
    outra = criar_cenario(db, "Empresa B", CLIENTE)
    r = client.post("/api/publico/pedidos", json=corpo(cenario, codigo, service_profile_id=str(outra["service"].id)))
    assert r.status_code == 422  # serviço de outra empresa
    pedir(client, corpo(cenario, codigo))
    p = client.get("/api/pedidos", headers=h).json()["itens"][0]
    criar_usuario(db, outra["tenant"].id, email="b@teste.com")
    client.cookies.clear()
    assert client.get("/api/pedidos", headers=h).status_code == 401
    hb = login(client, "b@teste.com", tenant_id=outra["tenant"].id)
    assert client.get("/api/pedidos", headers=hb).json()["itens"] == []
    assert client.post(f"/api/pedidos/{p['id']}/autorizar", headers=hb, json=final(p)).status_code == 404
    assert client.post(f"/api/pedidos/acessos/{cenario['issuer'].id}/codigo", headers=hb).status_code == 404
    # fiscal sem o módulo de aprovação vê, mas não autoriza; e não mexe nos códigos
    u = criar_usuario(db, cenario["tenant"].id, email="f@teste.com", role="fiscal")
    db.scalar(select(Membership).where(Membership.user_id == u.id)).permissoes = ["emissoes"]
    db.commit()
    client.cookies.clear()
    hf = login(client, "f@teste.com", tenant_id=cenario["tenant"].id)
    assert len(client.get("/api/pedidos", headers=hf).json()["itens"]) == 1
    assert client.post(f"/api/pedidos/{p['id']}/autorizar", headers=hf, json=final(p)).status_code == 403
    assert client.get("/api/pedidos/acessos", headers=hf).status_code == 403

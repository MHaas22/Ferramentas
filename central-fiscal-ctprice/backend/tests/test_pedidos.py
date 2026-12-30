"""Pedido de nota pelo link (/pedir-nota) — dados FICTÍCIOS, sem rede."""
from __future__ import annotations

import datetime as dt
import json
import uuid

import pytest
from sqlalchemy import func, select

from app.api import pedidos
from app.models import AuditLog, Customer, EmissionJob, Issuer, Membership, PedidoNota
from app.services import cnpj_publico, emission, hub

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


def corpo(cenario, **k):
    return {"cnpj": "11.222.333/0001-81", "chave_envio": str(uuid.uuid4()), "documento": "11.444.777/0001-61",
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


def situacao(client, *chaves):
    r = client.post("/api/publico/pedidos/situacao", json={"cnpj": EMISSOR, "chaves": [str(c) for c in chaves]})
    assert r.status_code == 200, r.text
    return r.json()


def test_entra_so_com_o_cnpj_e_o_administrador_pode_bloquear(client, db, h, cenario):
    ir = lambda c: client.post("/api/publico/pedidos/empresa", json={"cnpj": c})  # noqa: E731
    r = ir("11.222.333/0001-81")
    assert r.status_code == 200 and r.json()["empresa"] == "Empresa A LTDA"
    assert r.json()["servicos"] == [{"id": str(cenario["service"].id), "nome": "Honorários"}] and "pedidos" not in r.json()
    assert r.json()["liberada"] is True and ir("123").status_code == 422
    assert ir(CLIENTE).json() == {"liberada": False, "empresa": "CLIENTE MODELO LTDA", "municipio": "CAMPO GRANDE", "uf": "MS", "servicos": []}
    mudar = lambda v: client.put(f"/api/pedidos/acessos/{cenario['issuer'].id}", headers=h, json={"liberado": v})  # noqa: E731
    assert mudar(False).json() == {"liberado": False} and client.get("/api/pedidos/acessos", headers=h).json()[0]["liberado"] is False
    r = ir(EMISSOR).json()  # bloqueada: nada do cadastro aparece
    assert r["liberada"] is False and r["empresa"] is None and r["servicos"] == []
    assert mudar(True).status_code == 200 and ir(EMISSOR).json()["liberada"] is True
    assert {"pedido.empresa_bloqueada", "pedido.empresa_liberada"} <= set(db.scalars(select(AuditLog.acao)))


def test_consultas_e_envios_seguidos_sao_barrados(client, cenario, monkeypatch):
    monkeypatch.setattr(pedidos, "LIMITE_ENVIO_IP", 2)
    assert [client.post("/api/publico/pedidos", json=corpo(cenario)).status_code for _ in range(3)] == [200, 200, 429]
    monkeypatch.setattr(pedidos, "LIMITE_IP", 5)
    assert [client.post("/api/publico/pedidos/empresa", json={"cnpj": CLIENTE}).status_code for _ in range(3)] == [200, 200, 429]


def test_o_cnpj_sozinho_nao_revela_clientes_nem_pedidos(client, h, cenario):
    ver = lambda d: client.post("/api/publico/pedidos/tomador", json={"cnpj": EMISSOR, "documento": d})  # noqa: E731
    vazio = {"razao_social": None, "municipio_nome": None, "uf": None}
    assert ver("012.345.678-90").json() == vazio == ver("529.982.247-25").json()  # cadastrado e desconhecido: mesma resposta
    assert ver(CLIENTE).json()["razao_social"] == "CLIENTE MODELO LTDA"  # cartão CNPJ, que é público
    assert ver("123").status_code == 422
    # cadastrado sem consulta pública: a página mostra só o que a pessoa digitou; a Central mostra o cadastro e avisa
    b = corpo(cenario, documento="012.345.678-90")
    assert client.post("/api/publico/pedidos", json=b).status_code == 422
    n = pedir(client, b | {"nome_cliente": "Nome Digitado"})
    assert situacao(client, uuid.uuid4()) == []
    ped = situacao(client, b["chave_envio"], uuid.uuid4())
    assert [(p["protocolo"], p["cliente"], p["situacao"]) for p in ped] == [(n, "Nome Digitado", "recebido")]
    p = client.get("/api/pedidos", headers=h).json()["itens"][0]
    assert p["tomador"] == "TOMADOR TESTE" and any("Nome Digitado" in a for a in p["avisos"])


NOVA = "19131243000197"


def test_empresa_sem_cadastro_pede_e_espera_a_liberacao(client, db, h, cenario):
    b = corpo(cenario, cnpj=NOVA, service_profile_id=None)
    r = client.post("/api/publico/pedidos", json=b)
    assert r.status_code == 422 and "nome da empresa" in r.json()["detail"]
    b["nome_empresa"] = "Empresa Nova"
    r = client.post("/api/publico/pedidos", json=b)
    assert r.status_code == 200 and r.json()["aguarda_liberacao"] is True
    assert client.post("/api/publico/pedidos", json=b).json() == r.json()  # segundo clique
    pedir(client, corpo(cenario, cnpj=NOVA, service_profile_id=None, nome_empresa="Empresa Nova", valor="10.00"))
    sit = lambda: client.post("/api/publico/pedidos/situacao", json={"cnpj": NOVA, "chaves": [b["chave_envio"]]}).json()[0]  # noqa: E731
    assert sit()["situacao"] == "credenciar"
    lista = lambda s: client.get(f"/api/pedidos?status={s}", headers=h).json()  # noqa: E731
    assert lista("recebido")["itens"] == [] and lista("recebido")["credenciar"] == 2
    assert client.get("/api/pedidos/abertos", headers=h).json() == {"abertos": 2}
    p = lista("credenciar")["itens"][0]
    assert p["emissor"] == "Empresa Nova" and p["issuer_id"] is None and p["pode_liberar"] is False and "não cadastrada" in p["avisos"][0]
    aviso = client.get("/api/notificacoes?desde=2026-01-01T00:00:00Z", headers=h).json()["itens"][-1]
    assert aviso["tomador"] == "Empresa Nova" and aviso["mensagem"] == "Empresa aguardando liberação"
    # sem cadastro não libera; sem liberar não autoriza
    liberar = lambda: client.post(f"/api/pedidos/{p['id']}/liberar", headers=h)  # noqa: E731
    assert liberar().status_code == 409
    r = client.post(f"/api/pedidos/{p['id']}/autorizar", headers=h, json=final(p, service_profile_id=str(cenario["service"].id)))
    assert r.status_code == 409 and "liberar a empresa" in r.json()["detail"]
    em = Issuer(tenant_id=cenario["tenant"].id, cnpj=NOVA, razao_social="EMPRESA NOVA LTDA", municipio_ibge="5002704", uf="MS", ativo=False)
    db.add(em)
    db.commit()
    assert "inativo" in liberar().json()["detail"]
    em.ativo = True
    db.commit()
    p = lista("credenciar")["itens"][0]
    assert p["pode_liberar"] is True and p["emissor"] == "EMPRESA NOVA LTDA" and any("certificado" in a for a in p["avisos"])
    r = liberar()
    assert r.status_code == 200 and r.json()["liberados"] == 2 and r.json()["status"] == "recebido" and r.json()["issuer_id"] == str(em.id)
    assert liberar().status_code == 409 and lista("credenciar")["itens"] == [] and len(lista("recebido")["itens"]) == 2
    assert sit()["situacao"] == "recebido"
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 0  # liberar não emite


def _hub(*cnpjs, **extra):
    return [{"id": f"hub-{c}", "data": {"cnpj": c, "razao": f"EMPRESA {c}", "origem": "hubstrom"} | extra} for c in cnpjs]


def test_so_empresa_do_hub_pede_liberacao_ou_e_cadastrada(client, db, h, cenario):
    t = cenario["tenant"].id
    novo = {"cnpj": NOVA, "razao_social": "EMPRESA NOVA LTDA", "municipio_ibge": "5002704", "uf": "MS", "op_simples_nacional": "2"}
    b = corpo(cenario, cnpj=NOVA, service_profile_id=None, nome_empresa="Empresa Nova")
    pedir(client, b)  # sem base carregada a regra não se aplica
    hub.carregar(db, t, _hub(EMISSOR, CLIENTE))
    db.commit()
    entrar = lambda c: client.post("/api/publico/pedidos/empresa", json={"cnpj": c})  # noqa: E731
    r = entrar(NOVA)
    assert r.status_code == 403 and "base de clientes" in r.json()["detail"]
    assert client.post("/api/publico/pedidos", json=b | {"chave_envio": str(uuid.uuid4())}).status_code == 403
    assert entrar(CLIENTE).json()["liberada"] is False and entrar(EMISSOR).json()["liberada"] is True
    p = client.get("/api/pedidos?status=credenciar", headers=h).json()["itens"][0]
    assert p["pode_liberar"] is False and p["pode_cadastrar"] is False and "HUB" in p["avisos"][0]
    r = client.post("/api/emissores", headers=h, json=novo)
    assert r.status_code == 409 and "HUB" in r.json()["detail"]
    hub.carregar(db, t, _hub(EMISSOR, CLIENTE, NOVA))
    db.commit()
    assert client.get("/api/pedidos?status=credenciar", headers=h).json()["itens"][0]["pode_cadastrar"] is True
    r = client.post("/api/emissores", headers=h, json=novo)
    assert r.status_code == 200, r.text
    assert client.post(f"/api/pedidos/{p['id']}/liberar", headers=h).status_code == 200


def test_base_do_hub_e_trocada_por_inteiro_e_recusa_lista_cortada(db, cenario):
    t = cenario["tenant"].id
    r = hub.carregar(db, t, _hub(EMISSOR, CLIENTE, NOVA) + _hub("11222333000262", origem="exemplo") + _hub("123"))
    assert r == {"ativas": 3, "novas": 3, "sairam": 0, "ignoradas": 2}
    with pytest.raises(hub.ListaRecusada):
        hub.carregar(db, t, _hub(EMISSOR))
    assert hub.na_base(db, t, NOVA)
    r = hub.carregar(db, t, _hub(EMISSOR, CLIENTE) + _hub(NOVA, inativa=True))
    assert r["novas"] == 0 and not hub.na_base(db, t, NOVA) and hub.na_base(db, t, CLIENTE)
    linhas = "\n".join("aviso " + json.dumps(x) for x in _hub(EMISSOR, NOVA))
    assert [i["data"]["cnpj"] for i in hub.ler(linhas)] == [EMISSOR, NOVA]
    assert len(hub.ler(json.dumps({"empresas": _hub(EMISSOR)}))) == 1
    with pytest.raises(hub.ListaRecusada):
        hub.ler(linhas[:-10])


def test_empresa_bloqueada_espera_e_segue_ate_a_emissao(client, db, h, cenario):
    db.get(Issuer, cenario["issuer"].id).aceita_pedido_link = False
    db.commit()
    b = corpo(cenario, nome_empresa="Empresa A")
    assert client.post("/api/publico/pedidos", json=b).json()["aguarda_liberacao"] is True
    p = client.get("/api/pedidos?status=credenciar", headers=h).json()["itens"][0]
    assert p["pode_liberar"] is True and p["service_profile_id"] is None
    assert client.post(f"/api/pedidos/{p['id']}/liberar", headers=h).status_code == 200
    r = client.post(f"/api/pedidos/{p['id']}/autorizar", headers=h, json=final(p, service_profile_id=str(cenario["service"].id)))
    assert r.status_code == 200, r.text
    assert emission.processar_um(db).status == "autorizado" and situacao(client, b["chave_envio"])[0]["situacao"] == "emitida"


def test_so_o_administrador_libera_ou_recusa_empresa(client, db, h, cenario):
    b = corpo(cenario, cnpj=NOVA, service_profile_id=None, nome_empresa="Empresa Nova")
    pedir(client, b)
    p = client.get("/api/pedidos?status=credenciar", headers=h).json()["itens"][0]
    criar_usuario(db, cenario["tenant"].id, email="f@teste.com", role="fiscal")
    client.cookies.clear()
    hf = login(client, "f@teste.com", tenant_id=cenario["tenant"].id)
    assert client.post(f"/api/pedidos/{p['id']}/liberar", headers=hf).status_code == 403
    assert client.post(f"/api/pedidos/{p['id']}/devolver", headers=hf, json={"motivo": "Não atendemos"}).status_code == 403
    client.cookies.clear()
    ha = login(client, tenant_id=cenario["tenant"].id)
    r = client.post(f"/api/pedidos/{p['id']}/devolver", headers=ha, json={"motivo": "Não atendemos"})
    assert r.status_code == 200 and r.json()["emissor"] == "Empresa Nova"
    assert client.get("/api/pedidos?status=devolvido", headers=ha).json()["itens"][0]["emissor_cnpj"] == NOVA
    s = client.post("/api/publico/pedidos/situacao", json={"cnpj": NOVA, "chaves": [b["chave_envio"]]}).json()[0]
    assert s["situacao"] == "devolvido" and s["motivo"] == "Não atendemos"


def test_pedido_nao_emite_nada_ate_autorizar(client, db, h, cenario):
    b = corpo(cenario, email_cliente="financeiro@exemplo.com.br")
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
    ped = situacao(client, b["chave_envio"])[0]
    assert ped["situacao"] == "emitida" and ped["numero"] and ped["link"] is None  # link só para nota de produção
    acoes = set(db.scalars(select(AuditLog.acao)))
    assert {"pedido.recebido", "pedido.autorizado", "job.aprovado"} <= acoes


def test_sem_se_identificar_e_cliente_sem_consulta(client, db, h, cenario):
    pedir(client, corpo(cenario, documento=None, sem_tomador=True))
    b = corpo(cenario, documento="529.982.247-25")
    r = client.post("/api/publico/pedidos", json=b)
    assert r.status_code == 422 and "nome do cliente" in r.json()["detail"]
    pedir(client, b | {"nome_cliente": "Cliente  Pessoa Física"})
    for p in client.get("/api/pedidos", headers=h).json()["itens"]:
        r = client.post(f"/api/pedidos/{p['id']}/autorizar", headers=h, json=final(p))
        assert r.status_code == 200, r.text
    nomes = {j.snapshot["customer"]["razao_social"] for j in db.scalars(select(EmissionJob))}
    assert nomes == {"Tomador não informado", "Cliente Pessoa Física"}


def test_resumo_do_painel_traz_as_situacoes_e_os_abertos_primeiro(client, db, h, cenario):
    for n in range(6):
        pedir(client, corpo(cenario, valor=f"{100 + n}.00"))
    ps = client.get("/api/pedidos", headers=h).json()["itens"]
    novo = ps[-1]
    assert client.post(f"/api/pedidos/{novo['id']}/devolver", headers=h, json={"motivo": "pedido de teste"}).status_code == 200
    assert client.post(f"/api/pedidos/{ps[0]['id']}/autorizar", headers=h, json=final(ps[0])).status_code == 200
    r = client.get("/api/pedidos/resumo", headers=h).json()
    assert r["por_status"] == {"recebido": 4, "autorizado": 1, "devolvido": 1}
    assert [p["protocolo"] for p in r["itens"]] == [p["protocolo"] for p in reversed(ps[1:5])] + [novo["protocolo"]]


def test_nota_repetida_pede_confirmacao(client, db, h, cenario):
    pedir(client, corpo(cenario))
    b = corpo(cenario)
    pedir(client, b)
    p1, p2 = client.get("/api/pedidos", headers=h).json()["itens"]
    assert any("também está aberto" in a for a in p1["avisos"])
    assert client.post(f"/api/pedidos/{p1['id']}/autorizar", headers=h, json=final(p1)).status_code == 409
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 0
    assert client.post(f"/api/pedidos/{p1['id']}/autorizar", headers=h, json=final(p1, confirmar_repetida=True)).status_code == 200
    r = client.post(f"/api/pedidos/{p2['id']}/autorizar", headers=h, json=final(p2))
    assert r.status_code == 409 and "Já existe nota" in r.json()["detail"]
    r = client.post(f"/api/pedidos/{p2['id']}/devolver", headers=h, json={"motivo": "Pedido repetido"})
    assert r.json()["status"] == "devolvido"
    ped = situacao(client, b["chave_envio"])[0]
    assert ped["situacao"] == "devolvido" and ped["motivo"] == "Pedido repetido"


def test_falha_ao_autorizar_nao_deixa_nada_pela_metade(client, db, h, cenario):
    pedir(client, corpo(cenario))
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
def test_dados_invalidos_sao_recusados(client, cenario, campo):
    assert client.post("/api/publico/pedidos", json=corpo(cenario, **campo)).status_code == 422


def test_cada_empresa_e_cada_usuario_no_seu_lugar(client, db, h, cenario):
    outra = criar_cenario(db, "Empresa B", CLIENTE)
    r = client.post("/api/publico/pedidos", json=corpo(cenario, service_profile_id=str(outra["service"].id)))
    assert r.status_code == 422  # serviço de outra empresa
    pedir(client, corpo(cenario))
    p = client.get("/api/pedidos", headers=h).json()["itens"][0]
    criar_usuario(db, outra["tenant"].id, email="b@teste.com")
    client.cookies.clear()
    assert client.get("/api/pedidos", headers=h).status_code == 401
    hb = login(client, "b@teste.com", tenant_id=outra["tenant"].id)
    assert client.get("/api/pedidos", headers=hb).json()["itens"] == []
    assert client.post(f"/api/pedidos/{p['id']}/autorizar", headers=hb, json=final(p)).status_code == 404
    assert client.put(f"/api/pedidos/acessos/{cenario['issuer'].id}", headers=hb, json={"liberado": False}).status_code == 404
    # fiscal sem o módulo de aprovação vê, mas não autoriza; e não mexe nas empresas liberadas
    u = criar_usuario(db, cenario["tenant"].id, email="f@teste.com", role="fiscal")
    db.scalar(select(Membership).where(Membership.user_id == u.id)).permissoes = ["emissoes"]
    db.commit()
    client.cookies.clear()
    hf = login(client, "f@teste.com", tenant_id=cenario["tenant"].id)
    assert len(client.get("/api/pedidos", headers=hf).json()["itens"]) == 1
    assert client.post(f"/api/pedidos/{p['id']}/autorizar", headers=hf, json=final(p)).status_code == 403
    assert client.get("/api/pedidos/acessos", headers=hf).status_code == 403

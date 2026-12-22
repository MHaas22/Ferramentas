"""Conector da Central (OAuth + MCP) para o painel #9_0 — dados FICTÍCIOS, ambiente simulado."""
from __future__ import annotations

import base64
import hashlib
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import func, select

from app.api import conector
from app.models import EmissionJob

from .conftest import criar_cenario, criar_usuario, login
from .test_execucao_painel import EMISSOR, _pedido

REDIRECT = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()


@pytest.fixture(autouse=True)
def _sem_espera(monkeypatch):
    monkeypatch.setattr(conector, "ESPERA_EMISSAO_S", 0)


def _cliente(client) -> str:
    r = client.post("/oauth/register", json={"client_name": "Claude", "redirect_uris": [REDIRECT]})
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


def _autorizar(client, cid, email="fiscal@teste.com", senha="SenhaForte#2026", **extra):
    form = {"client_id": cid, "redirect_uri": REDIRECT, "state": "xyz", "code_challenge": CHALLENGE,
            "code_challenge_method": "S256", "email": email, "senha": senha} | extra
    return client.post("/oauth/authorize", data=form, follow_redirects=False)


def _tokens(client, db, role="fiscal"):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    criar_usuario(db, cen["tenant"].id, email="fiscal@teste.com", role=role)
    cid = _cliente(client)
    r = _autorizar(client, cid)
    assert r.status_code == 302, r.text
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["state"] == ["xyz"]
    t = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": q["code"][0],
                                          "client_id": cid, "redirect_uri": REDIRECT, "code_verifier": VERIFIER})
    assert t.status_code == 200, t.text
    return cen, cid, q["code"][0], t.json()


def _rpc(client, tok, metodo, params=None, mid=1):
    return client.post("/mcp", headers={"Authorization": f"Bearer {tok}"},
                       json={"jsonrpc": "2.0", "id": mid, "method": metodo, "params": params or {}})


def test_metadados_e_401_apontam_para_o_oauth(client):
    assert client.get("/.well-known/oauth-protected-resource").json()["resource"].endswith("/mcp")
    m = client.get("/.well-known/oauth-authorization-server").json()
    assert m["code_challenge_methods_supported"] == ["S256"] and m["registration_endpoint"].endswith("/oauth/register")
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401 and "resource_metadata=" in r.headers["www-authenticate"]
    assert client.get("/mcp").status_code == 405


def test_cadastro_so_aceita_retorno_do_claude(client):
    r = client.post("/oauth/register", json={"redirect_uris": ["https://evil.example.com/cb"]})
    assert r.status_code == 400 and r.json()["error"] == "invalid_redirect_uri"
    assert client.post("/oauth/register", json={"redirect_uris": ["http://claude.ai/cb"]}).status_code == 400


def test_login_errado_pkce_errado_e_codigo_de_uso_unico(client, db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    criar_usuario(db, cen["tenant"].id, email="fiscal@teste.com", role="fiscal")
    cid = _cliente(client)
    assert client.get("/oauth/authorize", params={"client_id": cid, "redirect_uri": REDIRECT, "response_type": "code",
                                                  "code_challenge": CHALLENGE}).status_code == 200
    assert client.get("/oauth/authorize", params={"client_id": cid, "redirect_uri": "https://claude.ai/outro",
                                                  "code_challenge": CHALLENGE}).status_code == 400
    r = _autorizar(client, cid, senha="errada-errada")
    assert r.status_code == 200 and "inválidos" in r.text
    code = parse_qs(urlparse(_autorizar(client, cid).headers["location"]).query)["code"][0]
    base = {"grant_type": "authorization_code", "code": code, "client_id": cid, "redirect_uri": REDIRECT}
    assert client.post("/oauth/token", data=base | {"code_verifier": "x" * 64}).status_code == 400
    assert client.post("/oauth/token", data=base | {"code_verifier": VERIFIER}).status_code == 200
    assert client.post("/oauth/token", data=base | {"code_verifier": VERIFIER}).status_code == 400  # uso único


def test_tela_de_login_deixa_o_navegador_voltar_ao_claude(client):
    cid = _cliente(client)
    r = _autorizar(client, cid, email="ninguem@teste.com")  # volta para a tela, com o mesmo cabeçalho
    acao = next(d for d in r.headers["content-security-policy"].split(";") if d.strip().startswith("form-action")).split()
    assert "'self'" in acao and "https://claude.ai" in acao and "https://claude.com" in acao


def test_perfil_consulta_nao_conecta(client, db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    criar_usuario(db, cen["tenant"].id, email="leitor@teste.com", role="consulta")
    r = _autorizar(client, _cliente(client), email="leitor@teste.com")
    assert r.status_code == 200 and "perfil fiscal/admin" in r.text


def test_mcp_emite_pedido_do_painel_sem_duplicar_e_consulta(client, db):
    _, cid, _, tk = _tokens(client, db)
    ini = _rpc(client, tk["access_token"], "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                          "clientInfo": {"name": "t", "version": "1"}}).json()
    assert ini["result"]["protocolVersion"] == "2025-06-18" and "tools" in ini["result"]["capabilities"]
    assert client.post("/mcp", headers={"Authorization": f"Bearer {tk['access_token']}"},
                       json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    nomes = {t["name"] for t in _rpc(client, tk["access_token"], "tools/list").json()["result"]["tools"]}
    assert nomes == {"emitir_notas_painel", "situacao_pedido_painel", "desistir_notas_painel",
                     "ver_nota_painel"}

    p = _pedido()
    r = _rpc(client, tk["access_token"], "tools/call", {"name": "emitir_notas_painel", "arguments": {"pedido": p}}).json()
    out = r["result"]["structuredContent"]["pedido"]
    assert r["result"]["isError"] is False and out["id"] == p["id"]
    assert any(x["txt"] == "Central recebeu o pedido" for x in out["passos"])
    assert out["resultados"]["pd-nf-teste1"]["st"] in ("emitindo", "aprovacao")
    job = db.scalar(select(EmissionJob))
    assert job.origem == "painel" and job.snapshot["painel"]["pedido"] == p["id"]

    # clicar de novo não emite outra nota; a consulta não cria nada
    _rpc(client, tk["access_token"], "tools/call", {"name": "emitir_notas_painel", "arguments": {"pedido": p}})
    s = _rpc(client, tk["access_token"], "tools/call", {"name": "situacao_pedido_painel",
                                                        "arguments": {"pedido": _pedido("outro", id="pd-nf-nova")}}).json()
    assert s["result"]["structuredContent"]["pedido"]["resultados"]["pd-nf-nova"]["st"] == "pendente"
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 1

    ruim = _rpc(client, tk["access_token"], "tools/call", {"name": "emitir_notas_painel", "arguments": {}}).json()
    assert ruim["result"]["isError"] is True


def test_renovacao_rotativa_e_token_antigo_recusado(client, db):
    _, cid, _, tk = _tokens(client, db)
    r = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tk["refresh_token"],
                                          "client_id": cid})
    assert r.status_code == 200
    novo = r.json()
    assert _rpc(client, novo["access_token"], "ping").json()["result"] == {}
    assert client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tk["refresh_token"],
                                             "client_id": cid}).status_code == 400


def test_novo_clique_recria_nota_descartada_e_pedido_ja_visto_nao(client, db):
    from app.services import emission
    _, _, _, tk = _tokens(client, db)

    def clicar(pid):
        r = _rpc(client, tk["access_token"], "tools/call",
                 {"name": "emitir_notas_painel", "arguments": {"pedido": _pedido(pid)}}).json()
        return r["result"]["structuredContent"]["pedido"]["resultados"]["pd-nf-teste1"]["st"]

    clicar("ex1")
    clicar("ex2")  # visto enquanto a nota existia
    emission.descartar(db, db.scalar(select(EmissionJob)))
    db.commit()
    assert clicar("ex1") == "descartada" and clicar("ex2") == "descartada"
    assert clicar("ex3") in ("emitindo", "aprovacao")
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 2


def test_desistir_pelo_painel(client, db):
    _, _, _, tk = _tokens(client, db)

    def chamar(nome, **args):
        return _rpc(client, tk["access_token"], "tools/call", {"name": nome, "arguments": args}).json()["result"]

    p = _pedido("ex1")
    chamar("emitir_notas_painel", pedido=p)
    assert chamar("desistir_notas_painel", pedido=p)["isError"] is True  # sem dizer de qual nota
    assert chamar("desistir_notas_painel", pedido=p, notas=["pd-nf-outra"])["isError"] is True
    out = chamar("desistir_notas_painel", pedido=p, notas=["pd-nf-teste1"])["structuredContent"]["pedido"]
    assert out["status"] == "executado" and out["resultados"]["pd-nf-teste1"]["st"] == "descartada"
    assert "desistência pelo painel" in out["passos"][-1]["txt"]
    assert db.scalar(select(EmissionJob)).status == "cancelado"


def test_ver_nota_no_painel_devolve_as_paginas_em_imagem(client, db):
    import json

    from app.models import FiscalDocument
    from app.services import emission
    cen, _, _, tk = _tokens(client, db)
    criar_usuario(db, cen["tenant"].id, email="adm@teste.com", role="admin")
    h = login(client, email="adm@teste.com", tenant_id=cen["tenant"].id)
    j = client.post("/api/emissoes/avulsa", headers=h, json={
        "issuer_id": str(cen["issuer"].id), "customer_id": str(cen["customer"].id), "service_profile_id": str(cen["service"].id),
        "valor": "250.00", "competencia": "2026-11-01"}).json()
    client.post(f"/api/emissoes/{j['id']}/enviar-para-aprovacao", headers=h)
    client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h)
    doc = db.get(FiscalDocument, emission.processar_um(db).document_id)
    doc.chave_acesso = "5" * 50
    db.commit()

    def ver(tok=tk["access_token"], **args):
        return _rpc(client, tok, "tools/call", {"name": "ver_nota_painel", "arguments": args}).json()["result"]

    res = ver(chave="5" * 50)
    assert res["isError"] is False and "structuredContent" not in res
    nota = json.loads(res["content"][0]["text"])["nota"]
    assert nota["numero"] == doc.numero_nfse and nota["situacao"] == "autorizado"
    assert len(nota["paginas"]) >= 1
    assert all(base64.b64decode(p).startswith(b"\x89PNG") for p in nota["paginas"])
    assert len(res["content"][0]["text"]) < 400_000
    assert ver(chave="4" * 50)["isError"] is True and ver(chave="x")["isError"] is True and ver()["isError"] is True

    outra = criar_cenario(db, "Empresa B", "11444777000161")  # usuário de outra empresa não vê a nota
    criar_usuario(db, outra["tenant"].id, email="b@teste.com", role="fiscal")
    client.cookies.clear()
    app = _cliente(client)
    cod = parse_qs(urlparse(_autorizar(client, app, email="b@teste.com").headers["location"]).query)["code"][0]
    tb = client.post("/oauth/token", data={"grant_type": "authorization_code", "code": cod, "client_id": app,
                                           "redirect_uri": REDIRECT, "code_verifier": VERIFIER}).json()
    res = ver(tb["access_token"], chave="5" * 50)
    assert res["isError"] is True and "não está na Central" in res["content"][0]["text"]

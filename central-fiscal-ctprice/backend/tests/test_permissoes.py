"""Permissões por módulo escolhidas pelo administrador para usuários fiscal/consulta."""
from app.models import Tenant, User
from app.permissoes import modulos_exigidos, normalizar, permitido

from .conftest import criar_usuario, login


def test_mapa_de_rotas():
    assert modulos_exigidos("POST", "/api/emissoes/abc/aprovar") == ("aprovar",)
    assert modulos_exigidos("POST", "/api/emissoes/aprovar-lote") == ("aprovar",)
    assert modulos_exigidos("POST", "/api/emissoes/abc/cancelar-nfse") == ("cancelar",)
    assert modulos_exigidos("POST", "/api/emissoes/avulsa") == ("emissoes",)
    assert "emissoes" in modulos_exigidos("GET", "/api/tomadores")
    assert modulos_exigidos("POST", "/api/tomadores") == ("cadastros",)
    assert modulos_exigidos("POST", "/api/importacoes/cadastros/tomadores/previa") == ("cadastros",)
    assert modulos_exigidos("POST", "/api/importacoes/previa") == ("emissoes",)
    assert modulos_exigidos("GET", "/api/relatorios/documentos.csv") == ("relatorios",)
    assert modulos_exigidos("GET", "/api/relatorios/dfe") == ("dfe",)
    assert modulos_exigidos("GET", "/api/dashboard") is None
    assert modulos_exigidos("GET", "/api/sistema/status") is None


def test_normalizar():
    assert normalizar("admin", ["cadastros"]) is None
    assert normalizar("fiscal", None) is None
    assert normalizar("consulta", ["aprovar", "relatorios", "xyz"]) == ["relatorios"]
    assert permitido("fiscal", [], "GET", "/api/dashboard")
    assert not permitido("fiscal", ["emissoes"], "POST", "/api/emissoes/x/aprovar")


def test_admin_escolhe_modulos_e_api_respeita(client, db, cenario):
    t = cenario["tenant"].id
    criar_usuario(db, t)
    h = login(client, tenant_id=t)
    mods = {m["id"] for m in client.get("/api/usuarios/modulos", headers=h).json()}
    assert {"cadastros", "emissoes", "aprovar", "cancelar", "recorrencias", "relatorios"} <= mods
    r = client.post("/api/usuarios", headers=h, json={"email": "f@teste.com", "nome": "F", "role": "fiscal",
                                                      "senha_inicial": "SenhaForte#2026",
                                                      "permissoes": ["relatorios", "emissoes"]})
    assert r.status_code == 200, r.text
    u = next(x for x in client.get("/api/usuarios", headers=h).json() if x["email"] == "f@teste.com")
    assert u["permissoes"] == ["emissoes", "relatorios"]

    client.cookies.clear()
    hf = login(client, "f@teste.com", tenant_id=t)
    me = client.get("/api/auth/me").json()
    assert me["empresas"][0]["permissoes"] == ["emissoes", "relatorios"]
    assert client.get("/api/emissores", headers=hf).status_code == 200  # leitura p/ emitir
    r = client.post("/api/feriados", json={"data": "2027-08-26", "descricao": "Aniversário"}, headers=hf)
    assert r.status_code == 403 and "módulo" in r.json()["detail"]
    assert client.get("/api/recorrencias", headers=hf).status_code == 403
    assert client.get("/api/dashboard", headers=hf).status_code == 200

    # admin libera cadastros; sem enviar 'permissoes' a lista é mantida
    client.cookies.clear()
    h = login(client, tenant_id=t)
    mid = u["membership_id"]
    assert client.put(f"/api/usuarios/{mid}", headers=h,
                      json={"role": "fiscal", "permissoes": ["cadastros", "emissoes"]}).status_code == 200
    assert client.put(f"/api/usuarios/{mid}", headers=h, json={"role": "fiscal"}).status_code == 200
    u = next(x for x in client.get("/api/usuarios", headers=h).json() if x["email"] == "f@teste.com")
    assert u["permissoes"] == ["cadastros", "emissoes"]

    client.cookies.clear()
    hf = login(client, "f@teste.com", tenant_id=t)
    assert client.post("/api/feriados", json={"data": "2027-08-26", "descricao": "Aniversário"}, headers=hf).status_code == 200


def test_usuario_antigo_sem_lista_tem_tudo(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id, email="velho@teste.com", role="fiscal")
    h = login(client, "velho@teste.com", tenant_id=cenario["tenant"].id)
    assert client.post("/api/feriados", json={"data": "2027-08-26", "descricao": "Aniversário"}, headers=h).status_code == 200


def _tentar(client, email, senha):
    client.cookies.clear()
    return client.post("/api/auth/login", json={"email": email, "senha": senha}).status_code


def test_vincular_de_novo_reativa_e_vale_a_senha_nova(client, db, cenario):
    t = cenario["tenant"].id
    criar_usuario(db, t)
    m = criar_usuario(db, t, email="m@teste.com", role="fiscal")
    m.ativo = False
    db.commit()
    h = login(client, tenant_id=t)
    u = next(x for x in client.get("/api/usuarios", headers=h).json() if x["email"] == "m@teste.com")
    assert u["ativo"] is False
    assert client.delete(f"/api/usuarios/{u['membership_id']}", headers=h).status_code == 200
    corpo = {"email": "m@teste.com", "nome": "M", "role": "fiscal"}
    assert client.post("/api/usuarios", headers=h, json=corpo).status_code == 400  # inativo sem senha nova: avisa
    r = client.post("/api/usuarios", headers=h, json=corpo | {"senha_inicial": "OutraSenha#2026"})
    assert r.status_code == 200 and r.json()["reativado"] and r.json()["senha_trocada"], r.text
    assert _tentar(client, "m@teste.com", "SenhaForte#2026") == 401
    assert _tentar(client, "m@teste.com", "OutraSenha#2026") == 200


def test_admin_inativa_reativa_e_redefine_senha(client, db, cenario):
    t = cenario["tenant"].id
    criar_usuario(db, t)
    criar_usuario(db, t, email="m@teste.com", role="fiscal")
    login(client, "m@teste.com", tenant_id=t)
    sessao_antiga = dict(client.cookies)
    client.cookies.clear()
    h = login(client, tenant_id=t)
    url = "/api/usuarios/" + next(x for x in client.get("/api/usuarios", headers=h).json()
                                  if x["email"] == "m@teste.com")["membership_id"]
    admin = dict(client.cookies)
    assert client.put(url, headers=h, json={"role": "fiscal", "ativo": False}).status_code == 200
    assert _tentar(client, "m@teste.com", "SenhaForte#2026") == 401
    client.cookies.clear()
    client.cookies.update(admin)
    r = client.put(url, headers=h, json={"role": "fiscal", "ativo": True, "nova_senha": "OutraSenha#2026"})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    client.cookies.update(sessao_antiga)
    assert client.get("/api/auth/me").status_code == 401  # a sessão da senha antiga caiu
    assert _tentar(client, "m@teste.com", "OutraSenha#2026") == 200


def test_admin_nao_toma_conta_de_superadmin_nem_de_outra_empresa(client, db, cenario):
    t = cenario["tenant"].id
    criar_usuario(db, t)
    outra = Tenant(nome="Outra")
    db.add(outra)
    db.commit()
    criar_usuario(db, outra.id, email="outra@teste.com", role="fiscal")
    db.add(User(email="super@teste.com", nome="S", password_hash="x", is_superadmin=True))
    db.commit()
    h = login(client, tenant_id=t)
    for email in ("outra@teste.com", "super@teste.com"):
        corpo = {"email": email, "nome": "X", "role": "fiscal"}
        assert client.post("/api/usuarios", headers=h, json=corpo | {"senha_inicial": "Invasao#2026x"}).status_code == 409
        assert client.post("/api/usuarios", headers=h, json=corpo).status_code == 200  # só vincular continua valendo
        mid = next(x for x in client.get("/api/usuarios", headers=h).json() if x["email"] == email)["membership_id"]
        for mud in ({"nova_senha": "Invasao#2026x"}, {"ativo": False}):
            assert client.put(f"/api/usuarios/{mid}", headers=h, json={"role": "fiscal"} | mud).status_code == 403
    assert _tentar(client, "outra@teste.com", "SenhaForte#2026") == 200

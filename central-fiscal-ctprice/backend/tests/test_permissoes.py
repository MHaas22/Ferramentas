"""Permissões por módulo escolhidas pelo administrador para usuários fiscal/consulta."""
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

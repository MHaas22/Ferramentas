"""Lista de Serviços Nacional (Anexo B oficial), id externo automático do tomador e consulta de CEP."""
from app.fiscal import lista_servicos as ls
from app.services import cnpj_publico as cp

from .conftest import criar_usuario, login


def test_lista_oficial_completa():
    f = ls.fonte()
    assert f["servicos"] == 338 and f["nbs"] > 900 and "v1.01" in f["fonte"]
    s = ls.servico("010701")
    assert s["descricao"].startswith("Suporte técnico em informática")
    assert s["item"] == "Serviços de Informática e congêneres."
    assert all(len(x["codigo"]) == 6 for x in ls.buscar_servicos(limite=400))
    assert all(len(x["codigo"]) == 9 for x in ls.buscar_nbs(limite=1000))


def test_busca_por_codigo_e_descricao_sem_acento():
    assert [s["codigo"] for s in ls.buscar_servicos("01.07")] == ["010701"]
    r = ls.buscar_servicos("contabilidade")
    assert any(s["codigo"] == "171901" for s in r)
    assert ls.buscar_servicos("informatica suporte")[0]["codigo"] == "010701"  # sem acento, termos em qualquer ordem
    assert ls.buscar_servicos("xyzinexistente") == []


def test_api_lista_e_validacao_do_servico(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    r = client.get("/api/lista-nacional/servicos?q=hospedagem", headers=h)
    assert r.status_code == 200 and any(i["codigo"] == "010302" for i in r.json()["itens"])
    assert client.get("/api/lista-nacional/nbs?q=edificacoes residenciais", headers=h).json()["itens"]
    base = {"issuer_id": str(cenario["issuer"].id), "nome": "Suporte", "descricao": "Suporte técnico"}
    assert client.post("/api/servicos", headers=h, json={**base, "codigo_trib_nacional": "010701"}).status_code == 200
    r = client.post("/api/servicos", headers=h, json={**base, "codigo_trib_nacional": "019999"})
    assert r.status_code == 422 and "Lista de Serviços Nacional" in r.text


def test_tomador_sem_id_externo_usa_documento(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    body = {"issuer_id": str(cenario["issuer"].id), "documento": "33.000.167/0001-01", "razao_social": "PETROBRAS"}
    r = client.post("/api/tomadores", headers=h, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["external_id"] == "33000167000101"
    cid = r.json()["id"]
    r = client.put(f"/api/tomadores/{cid}", headers=h, json={**body, "external_id": "", "razao_social": "PETROBRAS SA"})
    assert r.status_code == 200 and r.json()["external_id"] == "33000167000101"
    assert client.post("/api/tomadores", headers=h, json=body).status_code == 409  # mesmo CNPJ no mesmo emissor
    ex = {"issuer_id": str(cenario["issuer"].id), "exterior": True, "nif": "ab-123", "razao_social": "ACME INC"}
    assert client.post("/api/tomadores", headers=h, json=ex).json()["external_id"] == "EX-AB123"


class Resp:
    def __init__(self, status, data=None):
        self.status_code, self._d = status, data

    def json(self):
        return self._d


def test_consulta_cep_traz_ibge():
    cp.limpar_cache()
    viacep = {"cep": "79002-000", "logradouro": "Rua 14 de Julho", "complemento": "", "bairro": "Centro",
              "localidade": "Campo Grande", "uf": "MS", "ibge": "5002704"}
    d = cp.consultar_cep("79002000", http_get=lambda url, t: Resp(200, viacep))
    assert (d["municipio_ibge"], d["municipio_nome"], d["uf"], d["cep"]) == ("5002704", "CAMPO GRANDE", "MS", "79002000")
    cp.limpar_cache()
    import pytest
    with pytest.raises(cp.CnpjNaoEncontrado):
        cp.consultar_cep("99999999", http_get=lambda url, t: Resp(200, {"erro": "true"}))

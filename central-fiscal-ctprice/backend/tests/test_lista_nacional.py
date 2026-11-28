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


def test_correlacao_nbs_e_local_incidencia():
    unica = ls.nbs_correlatas("170601")  # 17.06 propaganda e publicidade
    assert unica and all(len(n["codigo"]) == 9 for n in unica)
    assert len(ls.nbs_correlatas("010101")) == 11  # 01.01 tem 11 NBS no Anexo VIII v1.02.00
    assert ls.nbs_correlatas("990101") == []
    assert ls.local_incidencia_excecao("070201").startswith("local da execução da obra")
    assert ls.local_incidencia_excecao("120101") and ls.local_incidencia_excecao("121301") is None
    assert ls.local_incidencia_excecao("171901") is None  # contabilidade: estabelecimento do prestador


def test_api_sugestao_ao_escolher_ctribnac(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    iid = str(cenario["issuer"].id)
    unico = next(x["codigo"] for x in ls.buscar_servicos(limite=400) if len(ls.nbs_correlatas(x["codigo"])) == 1)
    r = client.get(f"/api/lista-nacional/servicos/{unico}/sugestao?issuer_id={iid}", headers=h).json()
    assert r["nbs"] == r["nbs_opcoes"][0]["codigo"]
    assert r["municipio_incidencia_ibge"] == cenario["issuer"].municipio_ibge
    r = client.get(f"/api/lista-nacional/servicos/010101/sugestao?issuer_id={iid}", headers=h).json()
    assert r["nbs"] is None and len(r["nbs_opcoes"]) == 11  # várias: o usuário escolhe
    # código municipal: reaproveita o já usado pela empresa para o mesmo cTribNac
    base = {"issuer_id": iid, "nome": "Sistemas", "descricao": "Desenvolvimento", "codigo_trib_nacional": "010101",
            "codigo_trib_municipal": "001"}
    assert client.post("/api/servicos", headers=h, json=base).status_code == 200
    r = client.get(f"/api/lista-nacional/servicos/010101/sugestao?issuer_id={iid}", headers=h).json()
    assert r["codigo_trib_municipal"] == "001" and r["codigo_trib_municipal_origem"] == "Sistemas"
    assert client.get("/api/lista-nacional/servicos/019999/sugestao", headers=h).status_code == 404


def test_carregar_lista_nacional_para_o_emissor(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    iid = str(cenario["issuer"].id)
    antes = client.get(f"/api/servicos?issuer_id={iid}", headers=h).json()  # o cenário já tem 171901
    r = client.post("/api/lista-nacional/servicos/carregar", headers=h, json={"issuer_id": iid}).json()
    assert r["criados"] == 338 - len({s["codigo_trib_nacional"] for s in antes}) and r["total_lista"] == 338
    lista = client.get(f"/api/servicos?issuer_id={iid}", headers=h).json()
    assert len({s["codigo_trib_nacional"] for s in lista}) == 338
    s = next(x for x in lista if x["codigo_trib_nacional"] == "010101")
    assert s["nome"].startswith("01.01.01 Análise e desenvolvimento de sistemas")
    assert s["municipio_incidencia_ibge"] == cenario["issuer"].municipio_ibge and s["revisado_em"] is None
    unico = next(x for x in lista if len(ls.nbs_correlatas(x["codigo_trib_nacional"])) == 1 and x["nome"][0] != "1")
    assert unico["nbs"] and len(unico["nbs"]) == 9
    # de novo: não duplica
    assert client.post("/api/lista-nacional/servicos/carregar", headers=h, json={"issuer_id": iid}).json()["criados"] == 0


def test_atribuir_servicos_prestados_ao_emissor(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    iid = str(cenario["issuer"].id)
    r = client.post("/api/lista-nacional/servicos/carregar", headers=h,
                    json={"issuer_id": iid, "codigos": ["01.07.01", "171901"]}).json()
    assert r["criados"] == 1  # 171901 já existia no cenário
    lista = client.get(f"/api/servicos?issuer_id={iid}", headers=h).json()
    assert sorted(s["codigo_trib_nacional"] for s in lista) == ["010701", "171901"]
    sid = next(s["id"] for s in lista if s["codigo_trib_nacional"] == "010701")
    assert client.post(f"/api/servicos/{sid}/ativo", headers=h, json={"ativo": False}).json()["ativo"] is False
    r = client.post("/api/lista-nacional/servicos/carregar", headers=h, json={"issuer_id": iid, "codigos": ["010701"]}).json()
    assert r["criados"] == 0 and r["reativados"] == 1
    r = client.post("/api/lista-nacional/servicos/carregar", headers=h, json={"issuer_id": iid, "codigos": ["019999"]})
    assert r.status_code == 422 and "019999" in r.text


def test_emissao_so_com_servico_ativo(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    sid = cenario["service"].id
    client.post(f"/api/servicos/{sid}/ativo", headers=h, json={"ativo": False})
    corpo = {"issuer_id": str(cenario["issuer"].id), "customer_id": str(cenario["customer"].id),
             "service_profile_id": str(sid), "valor": "100.00", "competencia": "2026-11-01"}
    r = client.post("/api/emissoes/simular", headers=h, json=corpo)
    assert r.status_code == 422 and "serviços prestados" in r.text


def test_retirar_em_lote_os_servicos_carregados_de_uma_vez(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    iid = str(cenario["issuer"].id)
    client.post("/api/lista-nacional/servicos/carregar", headers=h, json={"issuer_id": iid})
    lista = client.get(f"/api/servicos?issuer_id={iid}", headers=h).json()
    manter = {"171901", "010701"}
    retirar = [s["id"] for s in lista if s["codigo_trib_nacional"] not in manter]
    r = client.post("/api/servicos/ativo-lote", headers=h, json={"ids": retirar, "ativo": False})
    assert r.status_code == 200 and r.json()["alterados"] == len(retirar) == 336
    lista = client.get(f"/api/servicos?issuer_id={iid}", headers=h).json()
    assert {s["codigo_trib_nacional"] for s in lista if s["ativo"]} == manter
    assert len(lista) == 338  # nada é apagado
    # devolver um
    r = client.post("/api/servicos/ativo-lote", headers=h, json={"ids": retirar[:1], "ativo": True}).json()
    assert r["alterados"] == 1
    # id de outro tenant/inexistente
    import uuid as _uuid
    r = client.post("/api/servicos/ativo-lote", headers=h, json={"ids": [str(_uuid.uuid4())], "ativo": False})
    assert r.status_code == 404

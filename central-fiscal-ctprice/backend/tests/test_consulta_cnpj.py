"""Consulta pública do cartão CNPJ (BrasilAPI → CNPJá). Nenhum teste acessa a rede: o HTTP é simulado."""
import pytest

from app.services import cnpj_publico as cp

from .conftest import criar_usuario, login

# Recortes reais das respostas públicas (CNPJ 33.000.167/0001-01), 28/11/2026.
BRASILAPI = {
    "uf": "RJ", "cep": "20031170", "cnpj": "33000167000101", "email": None, "porte": "DEMAIS", "bairro": "CENTRO",
    "numero": "65", "municipio": "RIO DE JANEIRO", "logradouro": "REPUBLICA DO CHILE", "cnae_fiscal": 600001,
    "complemento": "", "razao_social": "PETROLEO BRASILEIRO S A PETROBRAS", "nome_fantasia": "PETROBRAS - EDISE",
    "ddd_telefone_1": "2121660000", "opcao_pelo_mei": None, "codigo_municipio": 6001,
    "cnaes_secundarios": [{"codigo": 1921700, "descricao": "Fabricação de produtos do refino de petróleo"}],
    "natureza_juridica": "Sociedade de Economia Mista", "opcao_pelo_simples": None, "situacao_cadastral": 2,
    "cnae_fiscal_descricao": "Extração de petróleo e gás natural", "codigo_municipio_ibge": 3304557,
    "data_inicio_atividade": "1966-09-28", "data_situacao_cadastral": "2005-11-03",
    "descricao_situacao_cadastral": "ATIVA", "descricao_tipo_de_logradouro": "AVENIDA",
    "descricao_identificador_matriz_filial": "MATRIZ",
}
CNPJA = {
    "taxId": "33000167000101", "alias": "Petrobras - Edise", "founded": "1966-09-28", "head": True,
    "company": {"name": "PETROLEO BRASILEIRO S A PETROBRAS", "nature": {"id": 2038, "text": "Sociedade de Economia Mista"},
                "size": {"id": 5, "acronym": "DEMAIS", "text": "Demais"},
                "simples": {"optant": False, "since": None}, "simei": {"optant": False, "since": None}},
    "statusDate": "2005-11-03", "status": {"id": 2, "text": "Ativa"},
    "address": {"municipality": 3304557, "street": "Avenida Republica do Chile", "number": "65", "district": "Centro",
                "city": "Rio de Janeiro", "state": "RJ", "details": None, "zip": "20031170"},
    "phones": [{"type": "LANDLINE", "area": "21", "number": "21660000"}],
    "emails": [{"ownership": "CORPORATE", "address": "cc-rfisc@petrobras.com.br"}],
    "mainActivity": {"id": 600001, "text": "Extração de petróleo e gás natural"},
    "sideActivities": [{"id": 1921700, "text": "Fabricação de produtos do refino de petróleo"}],
}
CNPJ = "33000167000101"


class Resp:
    def __init__(self, status, data=None):
        self.status_code, self._d = status, data

    def json(self):
        return self._d


def fake(*respostas):
    chamadas = []

    def get(url, timeout):
        chamadas.append(url)
        r = respostas[len(chamadas) - 1]
        if isinstance(r, Exception):
            raise r
        return r
    get.chamadas = chamadas
    return get


@pytest.fixture(autouse=True)
def _cache():
    cp.limpar_cache()
    yield
    cp.limpar_cache()


def test_brasilapi_normaliza_cartao_cnpj():
    d = cp.consultar(CNPJ, http_get=fake(Resp(200, BRASILAPI)))
    assert d["razao_social"] == "PETROLEO BRASILEIRO S A PETROBRAS"
    assert d["nome_fantasia"] == "PETROBRAS - EDISE"
    assert d["logradouro"] == "AVENIDA REPUBLICA DO CHILE"
    assert (d["numero"], d["bairro"], d["cep"], d["complemento"]) == ("65", "CENTRO", "20031170", None)
    assert (d["municipio_ibge"], d["municipio_nome"], d["uf"]) == ("3304557", "RIO DE JANEIRO", "RJ")
    assert d["cnae"] == "0600001"  # zero à esquerda preservado (7 dígitos, como o cadastro exige)
    assert d["telefone"] == "2121660000"  # só dígitos: formato aceito na DPS
    assert d["situacao_cadastral"] == "ATIVA"
    assert d["op_simples_nacional_sugerido"] is None  # BrasilAPI sem informação do Simples: não sugere
    assert d["fonte"].startswith("BrasilAPI")


def test_fallback_cnpja_quando_brasilapi_falha():
    import requests
    get = fake(requests.ConnectionError("sem rede"), Resp(200, CNPJA))
    d = cp.consultar(CNPJ, http_get=get)
    assert len(get.chamadas) == 2 and "open.cnpja.com" in get.chamadas[1]
    assert d["fonte"].startswith("CNPJá")
    assert (d["municipio_ibge"], d["municipio_nome"], d["uf"], d["cep"]) == ("3304557", "RIO DE JANEIRO", "RJ", "20031170")
    assert d["cnae"] == "0600001" and d["email"] == "cc-rfisc@petrobras.com.br"
    assert d["matriz_filial"] == "MATRIZ"
    assert d["op_simples_nacional_sugerido"] == "1"  # não optante (Simples e MEI = false)


def test_cache_evita_nova_consulta():
    get = fake(Resp(200, BRASILAPI))
    cp.consultar(CNPJ, http_get=get)
    cp.consultar(CNPJ, http_get=get)
    assert len(get.chamadas) == 1


def test_nao_encontrado_e_indisponivel():
    with pytest.raises(cp.CnpjNaoEncontrado):
        cp.consultar(CNPJ, http_get=fake(Resp(404), Resp(404)))
    with pytest.raises(cp.ConsultaIndisponivel):
        cp.consultar(CNPJ, http_get=fake(Resp(429), Resp(500)))


def test_sugestao_simples_mei():
    mei = {**CNPJA, "company": {**CNPJA["company"], "simples": {"optant": True}, "simei": {"optant": True}}}
    me = {**CNPJA, "company": {**CNPJA["company"], "simples": {"optant": True}, "simei": {"optant": False}}}
    assert cp.normalizar_cnpja(mei)["op_simples_nacional_sugerido"] == "2"
    assert cp.normalizar_cnpja(me)["op_simples_nacional_sugerido"] == "3"


def test_api_consulta_cnpj(client, db, cenario, monkeypatch):
    monkeypatch.setattr(cp, "_http_get", fake(Resp(200, BRASILAPI)))
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    r = client.get("/api/consulta-cnpj/33.000.167-0001-01", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["municipio_ibge"] == "3304557"
    assert client.get("/api/consulta-cnpj/33000167000100", headers=h).status_code == 422  # DV errado


def test_api_consulta_cnpj_exige_perfil_fiscal(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id, email="leitor@teste.com", role="consulta")
    h = login(client, "leitor@teste.com", tenant_id=cenario["tenant"].id)
    assert client.get(f"/api/consulta-cnpj/{CNPJ}", headers=h).status_code == 403


def test_api_consulta_cnpj_indisponivel(client, db, cenario, monkeypatch):
    monkeypatch.setattr(cp, "_http_get", fake(Resp(503), Resp(429)))
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    r = client.get(f"/api/consulta-cnpj/{CNPJ}", headers=h)
    assert r.status_code == 502 and "manualmente" in r.json()["detail"]

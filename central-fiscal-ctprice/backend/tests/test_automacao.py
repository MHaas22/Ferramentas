"""Automação por chave: cria chave, envia cliente e programação, simula, reajusta e revoga."""
from decimal import Decimal

from app.models import AutomationLog, Customer, RecurrenceAdjustment, RecurrenceRule
from tests.conftest import criar_usuario, login
from tests.test_importacao_cadastros import receita  # noqa: F401  (Receita/CEP simulados)


def _chave(client, db, cenario, perfil="fiscal"):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    r = client.post("/api/automacao/chaves", json={"nome": "Outro Claude", "perfil": perfil}, headers=h)
    assert r.status_code == 200, r.text
    return h, {"Authorization": "Bearer " + r.json()["chave"]}


def _exec(client, k, comandos, simular=False):
    r = client.post("/api/automacao/v1/executar", json={"comandos": comandos, "simular": simular}, headers=k)
    assert r.status_code == 200, r.text
    return r.json()


def test_chave_invalida_e_ping(client, db, cenario):
    assert client.get("/api/automacao/v1/ping", headers={"Authorization": "Bearer xyz"}).status_code == 401
    h, k = _chave(client, db, cenario)
    r = client.get("/api/automacao/v1/ping", headers=k).json()
    assert r["perfil"] == "fiscal" and r["emissores"][0]["cnpj"] == "11222333000181"
    # a chave não serve para a tela (sem cookie) e o usuário técnico não faz login
    assert client.get("/api/automacao/chaves", headers=k).status_code in (400, 401, 403)
    assert "chave" not in client.get("/api/automacao/chaves", headers=h).json()[0]


def test_cliente_completado_pela_receita_e_programacao(client, db, cenario):
    h, k = _chave(client, db, cenario)
    em = cenario["issuer"].cnpj
    r = _exec(client, k, [
        {"ref": "c1", "acao": "cliente.salvar", "dados": {"cnpj_emissor": em, "cpf_cnpj": "33.000.167/0001-01",
                                                          "email": "fin@petro.com.br", "id_externo": "CLI-9"}},
        {"ref": "p1", "acao": "programacao.salvar", "dados": {"cnpj_emissor": em, "id_externo": "CT-1",
                                                               "cliente": "CLI-9", "servico": "17.19", "valor": "800.00",
                                                               "dia": 5}},
        {"ref": "x", "acao": "nada.disso", "dados": {}},
    ])
    assert r["ok"] == 2 and r["com_erro"] == 1, r
    c1, p1, x = r["resultados"]
    assert c1["ok"] and c1["acao_feita"] == "criar" and "razao_social" in c1["completado_pela_receita"]
    cli = db.get(Customer, __import__("uuid").UUID(c1["id"]))
    assert cli.external_id == "CLI-9" and cli.razao_social
    assert p1["ok"] and p1["acao_feita"] == "criar" and p1["analise"]["nota_teste_ok"], p1
    assert p1["programacao"]["tomador"] == cli.razao_social and p1["proximas"]
    assert not x["ok"] and "desconhecida" in x["erro"]
    assert db.query(AutomationLog).count() == 3

    # mesmo id_externo com valor novo: atualiza e vira reajuste (sem duplicar)
    r = _exec(client, k, [{"acao": "programacao.salvar", "dados": {"cnpj_emissor": em, "id_externo": "CT-1",
                                                                   "valor": 900, "dia": 7}}])
    assert r["resultados"][0]["acao_feita"] == "atualizar", r
    regra = db.query(RecurrenceRule).filter_by(external_id="CT-1").one()
    db.refresh(regra)
    assert regra.dia == 7 and regra.valor == Decimal("800.00")
    assert db.query(RecurrenceAdjustment).filter_by(rule_id=regra.id).one().valor == Decimal("900.00")


def test_simular_nao_grava_e_erros_claros(client, db, cenario):
    h, k = _chave(client, db, cenario)
    em = cenario["issuer"].cnpj
    r = _exec(client, k, [
        {"acao": "cliente.salvar", "dados": {"cnpj_emissor": em, "cpf_cnpj": "33000167000101"}},
        {"acao": "programacao.salvar", "dados": {"cnpj_emissor": em, "id_externo": "CT-2", "cliente": "01234567890",
                                                  "servico": "01.01", "valor": "10", "dia": 3}},
        {"acao": "programacao.salvar", "dados": {"cnpj_emissor": "99999999000191", "id_externo": "X"}},
    ], simular=True)
    a, b, c = r["resultados"]
    assert a["ok"] and a["acao_feita"] == "criar"
    assert not b["ok"] and "17.19" in b["erro"]          # mostra os serviços ativos do emissor
    assert not c["ok"] and "não cadastrado" in c["erro"]
    assert db.query(Customer).filter_by(documento="33000167000101").count() == 0
    assert db.query(RecurrenceRule).filter_by(external_id="CT-2").count() == 0


def test_revogar_chave_e_consultas(client, db, cenario):
    h, k = _chave(client, db, cenario)
    r = _exec(client, k, [{"acao": "consultar.emissores", "dados": {}},
                          {"acao": "consultar.previa", "dados": {"cnpj_emissor": cenario["issuer"].cnpj}},
                          {"acao": "consultar.programacoes", "dados": {"cnpj_emissor": cenario["issuer"].cnpj}}])
    assert r["ok"] == 3, r
    assert r["resultados"][0]["resultado"][0]["cnpj"] == "11222333000181"
    assert r["resultados"][2]["resultado"][0]["external_id"] == "R1"
    kid = client.get("/api/automacao/chaves", headers=h).json()[0]["id"]
    assert client.post(f"/api/automacao/chaves/{kid}/revogar", headers=h).json()["ativa"] is False
    assert client.get("/api/automacao/v1/ping", headers=k).status_code == 401
    assert len(client.get("/api/automacao/registro", headers=h).json()) == 3

def test_correcoes_automaticas_e_cliente_pela_receita(client, db, cenario):
    h, k = _chave(client, db, cenario)
    em = cenario["issuer"].cnpj
    # campos com outros nomes, valor no formato brasileiro, modelo/modo escritos de outro jeito e cliente CNPJ
    # que ainda não existe: tudo corrigido sem ação humana
    r = _exec(client, k, [{"ref": "p", "acao": "Programacao.Criar", "dados": {
        "emissor": em, "contrato": "CT-9", "tomador": "33.000.167/0001-01", "codigo_servico": "17.19",
        "valor_mensal": "R$ 1.234,50", "dia": "10", "modelo": "NFS-e", "modo": "Automático"}}])
    p = r["resultados"][0]
    assert p["ok"], p
    txt = " | ".join(p["correcoes"])
    assert "cadastrado automaticamente" in txt and "1234.50" in txt and "'tomador'" in txt, txt
    assert db.query(Customer).filter_by(documento="33000167000101").count() == 1
    regra = db.query(RecurrenceRule).filter_by(external_id="CT-9").one()
    assert regra.valor == Decimal("1234.50") and regra.dia == 10 and regra.modo == "automatico"
    pn = client.get("/api/automacao/painel", headers=h).json()
    assert pn["totais"]["corrigidos_automaticamente"] == 1 and pn["pendencias"] == []
    assert pn["correcoes_recentes"][0]["referencia"] == "p"


def test_painel_pendencias_resolver_e_reprocessar(client, db, cenario):
    h, k = _chave(client, db, cenario)
    em = cenario["issuer"].cnpj
    _exec(client, k, [
        {"ref": "a", "acao": "programacao.salvar", "dados": {"cnpj_emissor": em, "id_externo": "CT-A",
                                                              "cliente": "33000167000101", "servico": "01.01",
                                                              "valor": "10", "dia": 3}},
        {"ref": "b", "acao": "programacao.salvar", "dados": {"cnpj_emissor": "99999999000191", "id_externo": "X"}},
    ])
    pn = client.get("/api/automacao/painel", headers=h).json()
    assert pn["situacao"] == "erro" and pn["totais"]["pendencias"] == 2
    por_ref = {p["referencia"]: p for p in pn["pendencias"]}
    assert por_ref["a"]["orientacao"]["quem"] == "central" and por_ref["a"]["pode_reprocessar"]
    assert por_ref["b"]["orientacao"]["link"] == "/cadastros/emissores"
    # simulação com erro não vira pendência
    _exec(client, k, [{"ref": "s", "acao": "programacao.salvar", "dados": {"cnpj_emissor": em}}], simular=True)
    assert client.get("/api/automacao/painel", headers=h).json()["totais"]["pendencias"] == 2
    # a origem corrige e reenvia "a": o acerto resolve a pendência sozinho
    _exec(client, k, [{"ref": "a", "acao": "programacao.salvar", "dados": {
        "cnpj_emissor": em, "id_externo": "CT-A", "cliente": "33000167000101", "servico": "17.19", "valor": "10",
        "dia": 3}}])
    pn = client.get("/api/automacao/painel", headers=h).json()
    assert [p["referencia"] for p in pn["pendencias"]] == ["b"]
    # reprocessar "b" ainda falha (emissor não existe) e continua pendente; "resolvido" tira da lista
    b = pn["pendencias"][0]["id"]
    rr = client.post(f"/api/automacao/registro/{b}/reprocessar", headers=h).json()
    assert rr["ok"] is False and "não cadastrado" in rr["erro"]
    assert client.get("/api/automacao/painel", headers=h).json()["totais"]["pendencias"] == 1
    novo = client.get("/api/automacao/painel", headers=h).json()["pendencias"][0]["id"]
    assert client.post(f"/api/automacao/registro/{novo}/resolver", headers=h).json()["ok"]
    pn = client.get("/api/automacao/painel", headers=h).json()
    assert pn["pendencias"] == [] and pn["situacao"] in ("ok", "atencao")

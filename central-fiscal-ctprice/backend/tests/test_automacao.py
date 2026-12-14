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


# ----------------------------------------------------------------------------- pacote da nota (NF-e)
def _fx_nfe(client, db):
    from tests.fiscal_fixtures import cenario_fiscal
    fx = cenario_fiscal(db)
    h, k = _chave(client, db, fx, perfil="admin")
    return fx, h, k


def _pacote(fx, **extra):
    p = {"cnpj_emissor": fx["issuer"].cnpj, "modelo": "NF-e", "id_externo": "APOSTILAS-502",
         "tomador": {"cnpj": "33.000.167/0001-01", "id_externo": "502", "email": "Financeiro@Cliente.com.br"},
         "itens": [{"codigo": "APOSTILA-01", "descricao": "APOSTILAS ESCOLARES", "ncm": "4901.10.00", "unidade": "un",
                    "origem": 0, "quantidade": 1, "valor_unitario": "R$ 13.000,00"}],
         "pagamento": "boleto", "tributacao": "ICMS IMUNE / PIS/COFINS IMUNE",
         "programacao": {"dia": "5", "modo": "Automático", "data_inicio": "2026-01-01"}}
    p.update(extra)
    return p


def test_requisitos_dizem_o_que_enviar(client, db):
    fx, h, k = _fx_nfe(client, db)
    r = client.get("/api/automacao/v1/requisitos?modelo=55", headers=k)
    assert r.status_code == 200, r.text
    m = r.json()["modelos"]["55"]
    campos = " ".join(c["campo"] for c in m["enviar"])
    assert "ind_ie_dest" in campos and "itens[].ncm" in campos and "pagamento.meio" in campos
    assert any("Regra tributária" in c["item"] for c in m["na_central"])
    assert m["exemplo"]["acao"] == "nota.preparar"
    assert client.get("/api/automacao/v1/requisitos", headers={"Authorization": "Bearer x"}).status_code == 401
    r = _exec(client, k, [{"acao": "nota.requisitos", "dados": {}}])
    assert set(r["resultados"][0]["resultado"]["modelos"]) == {"NFSE", "55", "65"}


def test_nota_verificar_aponta_o_que_falta_e_nao_grava(client, db):
    fx, h, k = _fx_nfe(client, db)
    # CNPJ sem inscrição estadual e sem ind_ie_dest: a origem precisa dizer se é contribuinte
    r = _exec(client, k, [{"acao": "nota.verificar", "dados": _pacote(fx)}])["resultados"][0]
    assert r["ok"] and r["pronto_para_emitir"] is False, r
    assert [p["campo"] for p in r["faltando_da_origem"]] == ["destinatario.ind_ie_dest"], r["faltando_da_origem"]
    # preparar com dado faltando: nada gravado, orientação para a origem
    r = _exec(client, k, [{"acao": "nota.preparar", "dados": _pacote(fx)}])["resultados"][0]
    assert not r["ok"] and r["orientacao"]["quem"] == "origem" and "Nada foi gravado" in r["orientacao"]["texto"]
    assert db.query(Customer).filter_by(documento="33000167000101").count() == 0
    assert db.query(RecurrenceRule).filter_by(external_id="APOSTILAS-502").count() == 0

    # completo: correções de forma, nota de teste montada; falta só o que é da Central (certificado, produção)
    pac = _pacote(fx)
    pac["tomador"]["ind_ie_dest"] = "9"
    r = _exec(client, k, [{"acao": "nota.verificar", "dados": pac}])["resultados"][0]
    assert r["ok"] and r["faltando_da_origem"] == [], r["faltando_da_origem"]
    txt = " | ".join(r["correcoes"])
    assert "ind_final: 1" in txt and "15 (boleto" in txt and "13000.00" in txt, txt
    assert r["valor_calculado"] == "13000.00" and r["itens_calculados"][0]["cfop"] == "5102"
    assert {p["link"] for p in r["depende_da_central"]} == {"/cadastros/emissores", "/administracao/revisao"}
    assert db.query(Customer).filter_by(documento="33000167000101").count() == 0
    from app.models_fiscal import Product
    assert db.query(Product).filter_by(codigo="APOSTILA-01").count() == 0


def test_nota_preparar_grava_tudo_e_painel_mostra_o_que_falta(client, db):
    fx, h, k = _fx_nfe(client, db)
    pac = _pacote(fx)
    pac["tomador"]["ind_ie_dest"] = "9"
    r = _exec(client, k, [{"ref": "502", "acao": "nota.emitir", "dados": pac}])["resultados"][0]
    assert r["ok"] and r["acao"] == "nota.preparar", r
    assert "entendido como nota.preparar" in " ".join(r["correcoes"])
    assert r["gravado"]["destinatario"]["acao_feita"] == "criar"
    assert r["gravado"]["produtos"][0]["acao_feita"] == "criar"
    assert r["pronto_para_emitir"] is False and "Ainda não emite" in r["emissao"]
    from app.models_fiscal import Product
    cli = db.query(Customer).filter_by(documento="33000167000101").one()
    assert cli.ind_ie_dest == "9" and cli.external_id == "502" and cli.email == "financeiro@cliente.com.br"
    p = db.query(Product).filter_by(codigo="APOSTILA-01").one()
    assert p.ncm == "49011000" and p.unidade == "UN"
    regra = db.query(RecurrenceRule).filter_by(external_id="APOSTILAS-502").one()
    assert regra.modelo == "55" and regra.dia == 5 and regra.modo == "automatico" and regra.valor == Decimal("13000.00")
    assert regra.dados_dfe["ind_final"] == "1" and regra.dados_dfe["pagamento"]["meio"] == "15"
    # reenviar o mesmo pacote atualiza (não duplica)
    r = _exec(client, k, [{"ref": "502", "acao": "nota.preparar", "dados": pac}])["resultados"][0]
    assert r["ok"] and r["gravado"]["programacao"]["acao_feita"] == "atualizar"
    assert db.query(RecurrenceRule).filter_by(external_id="APOSTILAS-502").count() == 1
    pn = client.get("/api/automacao/painel", headers=h).json()
    assert pn["pendencias"] == [] and pn["situacao"] == "atencao"
    assert any("certificado" in i.lower() for i in pn["atencao"][0]["itens"]), pn["atencao"]


def test_sem_regra_tributaria_vira_pendencia_e_reprocessa(client, db):
    from tests.fiscal_fixtures import regra
    fx, h, k = _fx_nfe(client, db)
    pac = _pacote(fx, operacao="remessa", natureza_operacao="REMESSA DE MATERIAL")
    pac["tomador"]["ind_ie_dest"] = "9"
    r = _exec(client, k, [{"ref": "502", "acao": "nota.preparar", "dados": pac}])["resultados"][0]
    assert not r["ok"] and r["orientacao"]["quem"] == "central" and r["orientacao"]["link"] == "/cadastros/regras", r
    assert "ICMS IMUNE" in r["orientacao"]["texto"]
    assert r["gravado"]["destinatario"] and r["gravado"]["produtos"] and not r["gravado"]["programacao"]
    assert db.query(RecurrenceRule).filter_by(external_id="APOSTILAS-502").count() == 0
    pn = client.get("/api/automacao/painel", headers=h).json()
    assert pn["situacao"] == "erro" and pn["pendencias"][0]["orientacao"]["quem"] == "central"
    assert any("regra" in p["mensagem"].lower() for p in pn["pendencias"][0]["pendentes"])
    # a equipe aprova a regra na Central e reprocessa: a programação é criada com os dados já recebidos
    regra(db, fx["tenant"], modelo="55", operacao="remessa", cfop="6949")
    db.commit()
    rr = client.post(f"/api/automacao/registro/{pn['pendencias'][0]['id']}/reprocessar", headers=h).json()
    assert rr["ok"], rr
    assert db.query(RecurrenceRule).filter_by(external_id="APOSTILAS-502").one().dados_dfe["operacao"] == "remessa"
    assert client.get("/api/automacao/painel", headers=h).json()["pendencias"] == []


def test_emissor_nao_cadastrado_diz_que_depende_da_central(client, db):
    fx, h, k = _fx_nfe(client, db)
    pac = _pacote(fx, cnpj_emissor="64.775.892/0001-85")
    pac["tomador"]["ind_ie_dest"] = "9"
    r = _exec(client, k, [{"acao": "nota.preparar", "dados": pac}])["resultados"][0]
    assert not r["ok"] and r["orientacao"]["quem"] == "central" and r["orientacao"]["link"] == "/cadastros/emissores"
    # mesmo sem emissor, o destinatário é conferido na Receita para a origem saber se o CNPJ está certo
    assert any(i["ok"] and "PETROLEO" in i["mensagem"] for i in r["checklist"]), r["checklist"]
    assert r["faltando_da_origem"] == []


def test_nota_preparar_nfse(client, db, cenario):
    h, k = _chave(client, db, cenario)
    pac = {"cnpj_emissor": cenario["issuer"].cnpj, "modelo": "nfse", "id_externo": "SERV-77",
           "destinatario": "33.000.167/0001-01", "codigo_servico": "17.19", "valor_mensal": "R$ 800,00",
           "programacao": {"dia": 7, "modo": "automatico"}}
    r = _exec(client, k, [{"acao": "nota.verificar", "dados": pac}])["resultados"][0]
    assert r["ok"] and r["faltando_da_origem"] == [], r
    assert any(i["ok"] and i["item"] == "nota_teste" for i in r["checklist"]), r["checklist"]
    r = _exec(client, k, [{"acao": "nota.preparar", "dados": pac}])["resultados"][0]
    assert r["ok"] and r["gravado"]["programacao"]["acao_feita"] == "criar", r
    regra = db.query(RecurrenceRule).filter_by(external_id="SERV-77").one()
    assert regra.modelo == "NFSE" and regra.valor == Decimal("800.00") and regra.dia == 7
    # serviço que o emissor não presta: depende da Central (ativar serviço muda a tributação)
    r = _exec(client, k, [{"acao": "nota.verificar", "dados": {**pac, "codigo_servico": "01.01"}}])["resultados"][0]
    assert any(p["link"] == "/cadastros/servicos" for p in r["depende_da_central"]), r

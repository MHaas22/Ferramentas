"""Importação de emissores e tomadores por planilha (modelo, prévia, Receita, atualização sem duplicar)."""
import io

import pytest
from openpyxl import Workbook, load_workbook

from app.models import Customer, Issuer, ServiceProfile
from app.services import cnpj_publico
from tests.conftest import criar_usuario, login
from tests.test_consulta_cnpj import BRASILAPI, Resp

VIACEP = {"cep": "79002-000", "logradouro": "Rua 14 de Julho", "bairro": "Centro", "localidade": "Campo Grande",
          "uf": "MS", "ibge": "5002704"}


@pytest.fixture(autouse=True)
def receita(monkeypatch):
    chamadas = []

    def get(url, t):
        chamadas.append(url)
        if "brasilapi" in url and "33000167000101" in url:
            return Resp(200, BRASILAPI)
        if "viacep" in url:
            return Resp(200, VIACEP)
        return Resp(404)
    cnpj_publico.limpar_cache()
    monkeypatch.setattr(cnpj_publico, "_http_get", get)
    yield chamadas
    cnpj_publico.limpar_cache()


def _xlsx(linhas: list[list]) -> bytes:
    wb = Workbook()
    for l in linhas:
        wb.active.append(l)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _previa(client, h, tipo, conteudo, nome="p.xlsx", **form):
    return client.post(f"/api/importacoes/cadastros/{tipo}/previa", headers=h,
                       files={"arquivo": (nome, conteudo)}, data={k: str(v) for k, v in form.items()})


def _h(client, db, cenario, role="admin"):
    criar_usuario(db, cenario["tenant"].id, role=role)
    return login(client, tenant_id=cenario["tenant"].id)


def test_modelo_xlsx_tem_colunas_e_instrucoes(client, db, cenario):
    h = _h(client, db, cenario)
    for tipo, chave in (("emissores", "cnpj"), ("tomadores", "cpf_cnpj")):
        r = client.get(f"/api/importacoes/cadastros/{tipo}/modelo.xlsx", headers=h)
        assert r.status_code == 200
        wb = load_workbook(io.BytesIO(r.content))
        cab = [c.value for c in wb.worksheets[0][1]]
        assert chave in cab and "Instruções" in wb.sheetnames
    cab = [c.value for c in load_workbook(io.BytesIO(client.get(
        "/api/importacoes/cadastros/emissores/modelo.xlsx", headers=h).content)).worksheets[0][1]]
    for c in ("op_simples_nacional", "reg_ap_trib_sn", "p_tot_trib_sn", "enviar_im_prestador", "servicos_prestados"):
        assert c in cab
    assert "certificado" not in " ".join(cab) and "ambiente" not in cab


def test_emissor_completado_pela_receita_e_servicos(client, db, cenario, receita):
    h = _h(client, db, cenario)
    arq = _xlsx([["cnpj", "op_simples_nacional", "reg_ap_trib_sn", "p_tot_trib_sn", "inscricao_municipal",
                  "enviar_im_prestador", "servicos_prestados"],
                 ["33.000.167/0001-01", "ME/EPP", "1", "6,5", "123456", "SIM", "17.19.01, 01.07.01"]])
    r = _previa(client, h, "emissores", arq).json()
    l = r["linhas"][0]
    assert l["erros"] == [] and l["acao"] == "criar"
    assert l["dados"]["razao_social"] == "PETROLEO BRASILEIRO S A PETROBRAS"
    assert l["dados"]["municipio_ibge"] == "3304557" and l["dados"]["p_tot_trib_sn"] == "6.50"
    assert "razao_social" in l["receita"] and l["servicos"] == ["171901", "010701"]
    c = client.post(f"/api/importacoes/cadastros/{r['id']}/confirmar", headers=h, json={}).json()
    assert c["criados"] == 1 and c["servicos_atribuidos"] == 2
    i = db.query(Issuer).filter_by(tenant_id=cenario["tenant"].id, cnpj="33000167000101").one()
    assert i.ambiente == "simulado" and i.enviar_im_prestador and i.op_simples_nacional == "3"
    assert {s.codigo_trib_nacional for s in db.query(ServiceProfile).filter_by(issuer_id=i.id)} == {"171901", "010701"}

    # mesma planilha de novo, mudando a IM: atualiza, não duplica, e não consulta a Receita (nada vazio)
    receita.clear()
    arq = _xlsx([["cnpj", "inscricao_municipal"], ["33000167000101", "999"]])
    r = _previa(client, h, "emissores", arq).json()
    assert r["linhas"][0]["acao"] == "atualizar" and r["linhas"][0]["erros"] == []
    client.post(f"/api/importacoes/cadastros/{r['id']}/confirmar", headers=h, json={})
    db.expire_all()
    i = db.query(Issuer).filter_by(tenant_id=cenario["tenant"].id, cnpj="33000167000101").one()
    assert i.inscricao_municipal == "999" and i.p_tot_trib_sn is not None and i.razao_social.startswith("PETROLEO")
    assert not [u for u in receita if "brasilapi" in u]


def test_emissor_regras_do_regime(client, db, cenario):
    h = _h(client, db, cenario)
    arq = _xlsx([["cnpj", "razao_social", "municipio_ibge", "uf", "op_simples_nacional", "reg_especial_trib",
                  "enviar_im_prestador", "servicos_prestados"],
                 ["11444777000161", "ME SEM PTOT", "5002704", "MS", "3", "0", "", ""],
                 ["11444777000161", "REPETIDO", "5002704", "MS", "2", "0", "", ""],
                 ["45997418000153", "MEI ERRADO", "5002704", "MS", "MEI", "3", "SIM", "99.99.99"],
                 ["12345678000100", "CNPJ RUIM", "5002704", "MS", "2", "0", "", ""]])
    r = _previa(client, h, "emissores", arq, consultar_receita=False).json()
    e = [l["erros"] for l in r["linhas"]]
    assert any("reg_ap_trib_sn" in x for x in e[0]) and any("p_tot_trib_sn" in x for x in e[0])
    assert "repetido" in e[1][0]
    assert any("E0174" in x for x in e[2]) and any("inscricao_municipal" in x for x in e[2])
    assert any("999999" in x for x in e[2])
    assert "inválido" in e[3][0]
    assert r["resumo"]["invalidas"] == 4
    c = client.post(f"/api/importacoes/cadastros/{r['id']}/confirmar", headers=h, json={})
    assert c.status_code == 422


def test_emissores_exigem_admin(client, db, cenario):
    h = _h(client, db, cenario, role="fiscal")
    arq = _xlsx([["cnpj"], ["33000167000101"]])
    assert _previa(client, h, "emissores", arq).status_code == 403


def test_tomadores_cnpj_receita_cpf_manual_e_cep(client, db, cenario, receita):
    h = _h(client, db, cenario, role="fiscal")
    iid = str(cenario["issuer"].id)
    csv = ("cpf_cnpj;razao_social;cep;email;id_externo\n"
           "33000167000101;;;;\n"
           "529.982.247-25;;79002000;;\n"
           "11144477735;Fulano;79002000;;\n"
           "01234567890;TOMADOR TESTE ATUALIZADO;;novo@exemplo.com.br;\n")
    r = _previa(client, h, "tomadores", csv.encode(), nome="t.csv", issuer_id=iid).json()
    l = r["linhas"]
    assert l[0]["erros"] == [] and l[0]["dados"]["razao_social"].startswith("PETROLEO")
    assert l[0]["dados"]["municipio_ibge"] == "3304557"
    assert any("obrigatório para CPF" in x for x in l[1]["erros"])  # CPF sem nome
    assert l[2]["erros"] == [] and l[2]["dados"]["municipio_ibge"] == "5002704"  # CEP completou
    assert l[2]["dados"]["logradouro"] == "Rua 14 de Julho"
    assert l[3]["acao"] == "atualizar" and l[3]["dados"]["cep"] == "79002000"  # vazio não apaga
    assert not [u for u in receita if "52998224725" in u or "11144477735" in u]  # CPF nunca vai à Receita
    c = client.post(f"/api/importacoes/cadastros/{r['id']}/confirmar", headers=h, json={"ignorar_invalidas": True}).json()
    assert c == {"ok": True, "criados": 2, "atualizados": 1, "ignoradas": 1}
    db.expire_all()
    clientes = db.query(Customer).filter_by(issuer_id=cenario["issuer"].id).all()
    assert len(clientes) == 3
    atual = next(x for x in clientes if x.documento == "01234567890")
    assert atual.email == "novo@exemplo.com.br" and atual.external_id == "C1" and atual.logradouro == "Rua A"


def test_tomador_emissor_pela_coluna_e_id_externo_em_uso(client, db, cenario):
    h = _h(client, db, cenario)
    arq = _xlsx([["cnpj_emissor", "cpf_cnpj", "razao_social", "id_externo"],
                 ["99999999000191", "52998224725", "X", ""],
                 [cenario["issuer"].cnpj, "52998224725", "Fulano", "C1"],
                 ["", "52998224725", "Fulano", ""]])
    r = _previa(client, h, "tomadores", arq, consultar_receita=False).json()
    e = [l["erros"] for l in r["linhas"]]
    assert "não cadastrado" in e[0][0]
    assert "já pertence" in e[1][0]
    assert "escolha o emissor" in e[2][0]


def test_previa_de_cadastro_nao_confirma_pela_rota_antiga(client, db, cenario):
    h = _h(client, db, cenario)
    r = _previa(client, h, "tomadores", _xlsx([["cpf_cnpj", "razao_social"], ["52998224725", "Fulano"]]),
                issuer_id=cenario["issuer"].id, consultar_receita=False).json()
    assert client.post(f"/api/importacoes/{r['id']}/confirmar", headers=h, json={}).status_code == 409


def test_emissor_proximo_numero_dps_pela_planilha(client, db, cenario):
    """28/11/2026: E0014 porque a empresa já tinha usado a série 1 nº 1 no Emissor Nacional."""
    from app.services.emission import numeracao_dps
    h = _h(client, db, cenario)
    arq = _xlsx([["cnpj", "razao_social", "municipio_ibge", "uf", "op_simples_nacional", "reg_especial_trib",
                  "proximo_numero_dps"],
                 ["45997418000153", "MEI FICTICIO", "5002704", "MS", "2", "0", "15"],
                 ["11444777000161", "OUTRO FICTICIO", "5002704", "MS", "2", "0", "abc"]])
    r = _previa(client, h, "emissores", arq, consultar_receita=False).json()
    assert r["linhas"][0]["erros"] == [] and r["linhas"][0]["proximo_numero_dps"] == 15
    assert any("proximo_numero_dps" in x for x in r["linhas"][1]["erros"])
    c = client.post(f"/api/importacoes/cadastros/{r['id']}/confirmar", headers=h, json={"ignorar_invalidas": True})
    assert c.status_code == 200, c.text
    i = db.query(Issuer).filter(Issuer.cnpj == "45997418000153").one()
    assert numeracao_dps(db, i, "producao")["proximo"] == 15

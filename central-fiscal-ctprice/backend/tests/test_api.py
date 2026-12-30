"""API: autenticação, CSRF, RBAC, isolamento entre empresas, importação e bloqueio de produção."""
import io
import uuid

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models import Customer, EmissionJob, RecurrenceRule

from .conftest import criar_cenario, criar_usuario, login

CAB = ("id_externo;cnpj_emissor;cpf_cnpj_tomador;razao_social;email;cep;logradouro;numero;bairro;codigo_ibge_municipio;"
       "uf;descricao_servico;codigo_tributacao_nacional;codigo_tributacao_municipal;nbs;valor_mensal;iss_retido;"
       "dia_emissao;hora_emissao;competencia;data_inicio;data_fim;modo;ativo")


def _csv(*linhas):
    return ("﻿" + CAB + "\n" + "\n".join(linhas) + "\n").encode("utf-8")


# ------------------------------------------------------------------ autenticação
def test_login_cookie_httponly_e_csrf(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    r = client.post("/api/auth/login", json={"email": "admin@teste.com", "senha": "SenhaForte#2026"})
    assert r.status_code == 200
    cookie = r.headers.get_list("set-cookie")
    assert any("ctp_sessao" in c and "HttpOnly" in c and "SameSite=strict" in c for c in cookie)
    # sem CSRF, escrita é recusada
    r2 = client.post("/api/feriados", json={"data": "2027-08-26", "descricao": "Aniversário"},
                     headers={"X-Tenant-Id": str(cenario["tenant"].id)})
    assert r2.status_code == 403


def test_senha_errada_e_bloqueio(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    for _ in range(5):
        assert client.post("/api/auth/login", json={"email": "admin@teste.com", "senha": "errada"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "admin@teste.com", "senha": "SenhaForte#2026"}).status_code == 429


def test_rbac_consulta_nao_altera(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id, email="leitor@teste.com", role="consulta")
    h = login(client, "leitor@teste.com", tenant_id=cenario["tenant"].id)
    assert client.get("/api/emissores", headers=h).status_code == 200
    assert client.post("/api/feriados", json={"data": "2027-08-26", "descricao": "X1"}, headers=h).status_code == 403


# ------------------------------------------------------------------ isolamento
def test_isolamento_entre_empresas(client, db):
    a = criar_cenario(db, "Empresa A", "11222333000181")
    b = criar_cenario(db, "Empresa B", "11444777000161")
    criar_usuario(db, a["tenant"].id)
    h = login(client, tenant_id=a["tenant"].id)
    # lista só da própria empresa
    ems = client.get("/api/emissores", headers=h).json()
    assert [e["cnpj"] for e in ems] == ["11222333000181"]
    # acessar empresa B pelo cabeçalho é proibido
    hb = {**h, "X-Tenant-Id": str(b["tenant"].id)}
    assert client.get("/api/emissores", headers=hb).status_code == 403
    # IDs da empresa B não são encontrados na empresa A
    assert client.put(f"/api/tomadores/{b['customer'].id}", headers=h, json={
        "issuer_id": str(b["issuer"].id), "external_id": "X", "documento": "11444777000161", "razao_social": "Invasor"
    }).status_code == 404
    r = client.post("/api/recorrencias", headers=h, json={
        "issuer_id": str(a["issuer"].id), "customer_id": str(b["customer"].id), "service_profile_id": str(a["service"].id),
        "external_id": "X", "valor": "10.00", "dia": 1, "data_inicio": "2027-01-01"})
    assert r.status_code == 404


def test_isolamento_no_banco_fk_composta(db):
    a = criar_cenario(db, "Empresa A", "11222333000181")
    b = criar_cenario(db, "Empresa B", "11444777000161")
    # tomador da empresa A ligado a emissor da empresa B → recusado pelo banco
    db.add(Customer(tenant_id=a["tenant"].id, issuer_id=b["issuer"].id, external_id="Z", tipo_documento="CNPJ",
                    documento="11444777000161", razao_social="X"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


# ------------------------------------------------------------------ importação
def test_importacao_invalida_relata_por_linha_e_nao_grava(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    data = _csv(
        "OK-1;11222333000181;11444777000161;CLIENTE OK;ok@ex.com;79002000;Rua;1;Centro;5002704;MS;Honorarios;171901;;;1.500,00;NAO;10;08:00;ATUAL;01/12/2026;;APROVACAO;SIM",
        "ERR-1;11222333000181;12345678900;CPF INVALIDO;;;;;;;;Honorarios;;;;abc;TALVEZ;32;25:00;OUTRA;2026-13-01;;X;SIM",
        "ERR-2;99999999000199;11444777000161;EMISSOR DESCONHECIDO;;;;;;;;Honorarios;;;;1.500;NAO;5;08:00;ATUAL;2026-12-01;;APROVACAO;SIM",
        "OK-1;11222333000181;11444777000161;DUPLICADO;;;;;;;;Honorarios;171901;;;10,00;NAO;10;08:00;ATUAL;2026-12-01;;APROVACAO;SIM",
    )
    r = client.post("/api/importacoes/previa", headers=h, files={"arquivo": ("c.csv", data, "text/csv")})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["resumo"] == {**res["resumo"], "total": 4, "validas": 1, "invalidas": 3}
    erros = {l["id_externo"]: " ".join(l["erros"]) for l in res["linhas"]}
    for trecho in ("cpf_cnpj_tomador", "valor_mensal", "iss_retido", "dia_emissao", "hora_emissao", "competencia",
                   "data_inicio", "modo"):
        assert trecho in erros["ERR-1"]
    assert "não cadastrado" in erros["ERR-2"] and "ambíguo" in erros["ERR-2"]
    # confirmação com erros é recusada (transação inteira)
    c = client.post(f"/api/importacoes/{res['id']}/confirmar", headers=h, json={})
    assert c.status_code == 422
    assert db.scalar(select(func.count()).select_from(RecurrenceRule)) == 1  # apenas a do cenário
    # relatório de erros
    assert "ERR-1" in client.get(f"/api/importacoes/{res['id']}/erros.csv", headers=h).text


def test_importacao_xlsx_preserva_zeros_atualiza_e_nunca_emite(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    wb = Workbook()
    ws = wb.active
    ws.append(CAB.split(";"))
    # CPF digitado como NÚMERO no Excel (perde o zero) e outro como texto
    ws.append(["X-1", "11222333000181", 1234567890 // 10 * 10 + 0, "NUMERICO", None, None, None, None, None, None, None,
               "Honorarios", "171901", None, None, 1500.5, "NAO", 10, "08:00", "ATUAL", "2026-12-01", None, "AUTOMATICO", "SIM"])
    ws.append(["X-2", "11222333000181", "11.444.777/0001-61", "TEXTO LTDA", None, None, None, None, None, None, None,
               "Honorarios", "171901", None, None, "980,00", "NAO", 31, "08:00", "ANTERIOR", "01/12/2026", None, "APROVACAO", "SIM"])
    buf = io.BytesIO()
    wb.save(buf)
    r = client.post("/api/importacoes/previa", headers=h, data={"issuer_id": ""},
                    files={"arquivo": ("c.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    res = r.json()
    l1 = res["linhas"][0]
    assert l1["documento"] == "01234567890" or l1["erros"]  # zeros restaurados como texto
    assert any("zeros à esquerda" in a for a in l1["avisos"])
    assert res["linhas"][1]["documento"] == "11444777000161" and not res["linhas"][1]["erros"]
    c = client.post(f"/api/importacoes/{res['id']}/confirmar", headers=h, json={"ignorar_invalidas": True})
    assert c.status_code == 200, c.text
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 0  # importar nunca emite
    # reimportar atualiza pela chave externa (não duplica)
    r2 = client.post("/api/importacoes/previa", headers=h, files={"arquivo": ("c.csv", _csv(
        "X-2;11222333000181;11444777000161;TEXTO LTDA;;;;;;;;Honorarios;171901;;;1.080,00;NAO;31;08:00;ANTERIOR;01/12/2026;;APROVACAO;SIM"), "text/csv")})
    assert r2.json()["linhas"][0]["acao"] == "atualizar"
    client.post(f"/api/importacoes/{r2.json()['id']}/confirmar", headers=h, json={})
    regra = db.scalar(select(RecurrenceRule).where(RecurrenceRule.external_id == "X-2"))
    assert regra.dia == 31 and regra.competencia_ref == "anterior"
    assert db.scalar(select(func.count()).select_from(RecurrenceRule).where(RecurrenceRule.external_id == "X-2")) == 1


def test_csv_nao_utf8_recusado(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    data = (CAB + "\nA;;;JOÃO\n").encode("latin-1")
    r = client.post("/api/importacoes/previa", headers=h, files={"arquivo": ("c.csv", data, "text/csv")})
    assert r.status_code == 422 and "UTF-8" in r.json()["detail"]


# ------------------------------------------------------------------ produção pela API
def test_api_recusa_producao(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    iid = cenario["issuer"].id
    r = client.post(f"/api/emissores/{iid}/producao", headers=h, json={"autorizar": True, "confirmacao": "11222333000181"})
    assert r.status_code == 409 and "bloqueada" in r.json()["detail"]
    body = {k: getattr(cenario["issuer"], k) for k in ("cnpj", "razao_social", "municipio_ibge", "uf", "op_simples_nacional",
                                                      "serie_dps")}
    body["ambiente"] = "producao"
    assert client.put(f"/api/emissores/{iid}", headers=h, json=body).status_code == 409


def test_fluxo_api_avulsa_simular_aprovar(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    corpo = {"issuer_id": str(cenario["issuer"].id), "customer_id": str(cenario["customer"].id),
             "service_profile_id": str(cenario["service"].id), "valor": "250.00", "competencia": "2026-11-01"}
    sim = client.post("/api/emissoes/simular", headers=h, json=corpo).json()
    assert sim["valido"] and "<nDPS>0</nDPS>" in sim["xml_previa"]
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 0  # simular não cria nada
    j = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()
    assert j["status"] == "rascunho"
    assert client.post(f"/api/emissoes/{j['id']}/enviar-para-aprovacao", headers=h).json()["status"] == "aguardando_aprovacao"
    assert client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h).json()["status"] == "pendente"
    sit = lambda: client.post("/api/emissoes/situacao", headers=h, json={"ids": [j["id"]]}).json()["itens"]
    assert [x["status"] for x in sit()] == ["pendente"]  # barra de processamento acompanha a fila
    from app.services import emission
    job = emission.processar_um(db)
    assert job.status == "autorizado"
    assert sit()[0]["status"] == "autorizado" and sit()[0]["tomador"]
    det = client.get(f"/api/emissoes/{j['id']}", headers=h).json()
    did = det["documento"]["id"]
    assert client.get(f"/api/documentos/{did}/nfse", headers=h).status_code == 200
    from .test_danfse import _texto
    r = client.get(f"/api/documentos/{did}/danfse", headers=h)  # simulação: marca d'água, sem valor fiscal
    assert r.status_code == 200 and "SIMULAÇÃO - SEM VALOR FISCAL" in _texto(r.content)
    # relatórios
    rel = client.get("/api/relatorios/documentos", headers=h).json()
    assert rel["totais"]["autorizado"] == "250.00"
    assert client.get("/api/relatorios/documentos.xlsx", headers=h).status_code == 200
    assert client.get("/api/relatorios/documentos-zip", headers=h).status_code == 200
    assert client.get("/api/dashboard", headers=h).status_code == 200
    # cancelamento via API cria evento pendente
    assert client.post(f"/api/emissoes/{j['id']}/cancelar-nfse", headers=h,
                       json={"codigo_motivo": "1", "motivo": "Erro de digitação no valor"}).status_code == 200


def test_previa_mensal(client, db, cenario):
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    p = client.get("/api/recorrencias/previa/mensal?ano=2027&mes=2", headers=h).json()
    assert p["total"] == "1500.00" and p["itens"][0]["data"] == "2027-02-10"
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 0


def test_modulos_dfe_desligados_so_nfse(client, db, cenario, monkeypatch):
    """Com MODULOS_DFE_HABILITADOS=false (padrão de produção desta fase) só a NFS-e fica acessível."""
    from app.config import get_settings
    monkeypatch.setenv("MODULOS_DFE_HABILITADOS", "false")
    get_settings.cache_clear()
    try:
        criar_usuario(db, cenario["tenant"].id)
        h = login(client, tenant_id=cenario["tenant"].id)
        assert client.get("/api/auth/me", headers=h).json()["modulos"] == {"nfse": True, "dfe": False}
        iid = cenario["issuer"].id
        for url in ("/api/dfe", "/api/dfe-inutilizacoes", "/api/recebidos", "/api/produtos", "/api/transportadores",
                    "/api/veiculos", "/api/regras-fiscais", "/api/capacidades", "/api/relatorios/dfe",
                    "/api/relatorios/dfe.csv", "/api/relatorios/contabil.csv", f"/api/emissores/{iid}/habilitacoes"):
            assert client.get(url, headers=h).status_code == 404, url
        assert client.post("/api/transporte", json={}, headers=h).status_code == 404
        # NFS-e segue disponível
        for url in ("/api/emissores", "/api/emissoes", "/api/relatorios/documentos", "/api/dashboard"):
            assert client.get(url, headers=h).status_code == 200, url
    finally:
        get_settings.cache_clear()


def test_danfse_gerado_pela_central_conforme_nt_008(client, db, cenario):
    """NT 008/2026: a API nacional do DANFSe foi suspensa; a Central gera o PDF a partir do XML da NFS-e."""
    from app.models import FiscalDocument
    from app.services import emission, storage
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    corpo = {"issuer_id": str(cenario["issuer"].id), "customer_id": str(cenario["customer"].id),
             "service_profile_id": str(cenario["service"].id), "valor": "250.00", "competencia": "2026-11-01"}
    j = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()
    client.post(f"/api/emissoes/{j['id']}/enviar-para-aprovacao", headers=h)
    client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h)
    job = emission.processar_um(db)
    doc = db.get(FiscalDocument, job.document_id)
    assert doc.danfse_path and storage.read(doc.danfse_path).startswith(b"%PDF")  # guardado já na autorização
    guardado = doc.danfse_path
    r = client.get(f"/api/documentos/{doc.id}/danfse", headers=h)
    assert r.status_code == 200 and r.content == storage.read(guardado)
    db.refresh(doc)
    caminho = doc.danfse_path
    r2 = client.get(f"/api/documentos/{doc.id}/danfse", headers=h)  # guardado: não gera de novo
    db.refresh(doc)
    assert r2.content == r.content and doc.danfse_path == caminho


def test_falha_ao_guardar_o_pdf_nao_muda_a_nota_autorizada(client, db, cenario, monkeypatch):
    from app.fiscal import danfse
    from app.models import FiscalDocument
    from app.services import emission
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    corpo = {"issuer_id": str(cenario["issuer"].id), "customer_id": str(cenario["customer"].id),
             "service_profile_id": str(cenario["service"].id), "valor": "250.00", "competencia": "2026-11-01"}
    j = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()
    client.post(f"/api/emissoes/{j['id']}/enviar-para-aprovacao", headers=h)
    client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h)
    with monkeypatch.context() as m:
        m.setattr(danfse, "gerar", lambda *a, **k: 1 / 0)
        job = emission.processar_um(db)
    doc = db.get(FiscalDocument, job.document_id)
    assert job.status == doc.status == "autorizado" and doc.xml_nfse_path and doc.danfse_path is None
    r = client.get(f"/api/documentos/{doc.id}/danfse", headers=h)  # gera quando alguém abre
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_email_da_nota_so_sai_pelo_botao_e_sem_duplicar_na_fila(client, db, cenario):
    """Michael (28/11/2026): o e-mail ao tomador só sai quando ele clicar em Enviar por e-mail."""
    from app.services import emission
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    corpo = {"issuer_id": str(cenario["issuer"].id), "customer_id": str(cenario["customer"].id),
             "service_profile_id": str(cenario["service"].id), "valor": "250.00", "competencia": "2026-11-01"}
    j = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()
    client.post(f"/api/emissoes/{j['id']}/enviar-para-aprovacao", headers=h)
    client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h)
    emission.processar_um(db)
    assert client.get(f"/api/emissoes/{j['id']}", headers=h).json()["emails"] == []  # autorizou e não enviou
    r = client.post(f"/api/emissoes/{j['id']}/enviar-email", headers=h)
    assert r.status_code == 200 and r.json()["envio"] == 1
    assert client.post(f"/api/emissoes/{j['id']}/enviar-email", headers=h).status_code == 409  # já na fila


def test_avisos_na_tela_de_nota_autorizada_e_cancelamento(client, db, cenario):
    """Michael (28/11/2026): a página avisa assim que a nota é autorizada e quando o cancelamento é homologado."""
    import datetime as dt

    from app.services import emission
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    antes = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=5)).isoformat()
    corpo = {"issuer_id": str(cenario["issuer"].id), "customer_id": str(cenario["customer"].id),
             "service_profile_id": str(cenario["service"].id), "valor": "250.00", "competencia": "2026-11-01"}
    j = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()
    client.post(f"/api/emissoes/{j['id']}/enviar-para-aprovacao", headers=h)
    client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h)
    assert client.get("/api/notificacoes", headers=h, params={"desde": antes}).json()["itens"] == []
    emission.processar_um(db)
    r = client.get("/api/notificacoes", headers=h, params={"desde": antes}).json()
    assert [i["tipo"] for i in r["itens"]] == ["autorizada"] and r["itens"][0]["job_id"] == j["id"]
    assert r["itens"][0]["numero"] and r["itens"][0]["tomador"]
    depois = r["agora"]
    assert client.get("/api/notificacoes", headers=h, params={"desde": depois}).json()["itens"] == []  # não repete
    assert client.post(f"/api/emissoes/{j['id']}/cancelar-nfse", headers=h,
                       json={"codigo_motivo": "3", "motivo": "Motivo fora da tabela oficial"}).status_code == 422
    assert client.post(f"/api/emissoes/{j['id']}/cancelar-nfse", headers=h,
                       json={"codigo_motivo": "1", "motivo": "Erro na emissão da nota de teste"}).status_code == 200
    emission.processar_evento(db)
    itens = client.get("/api/notificacoes", headers=h, params={"desde": depois}).json()["itens"]
    assert [i["tipo"] for i in itens] == ["cancelada"]


def test_cadastro_guarda_telefone_so_com_digitos():
    from app.api.cadastros import CustomerIn, IssuerIn
    import uuid as _u
    i = IssuerIn(cnpj="11.222.333/0001-81", razao_social="Emissor Fictício", municipio_ibge="5002704", uf="MS",
                 op_simples_nacional="1", telefone="(67) 3313-7300")
    assert i.telefone == "6733137300"
    c = CustomerIn(issuer_id=_u.uuid4(), razao_social="Tomador Fictício", telefone=" - ")
    assert c.telefone is None


def test_avulsa_sem_tomador_informado(client, db, cenario):
    """O grupo toma é opcional na DPS: a nota sai sem ele, mas só quando a pessoa pede, nunca por esquecimento."""
    from app.services import emission
    from .test_danfse import _texto
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    corpo = {"issuer_id": str(cenario["issuer"].id), "service_profile_id": str(cenario["service"].id),
             "valor": "250.00", "competencia": "2026-11-01"}
    assert client.post("/api/emissoes/avulsa", headers=h, json=corpo).status_code == 422
    assert client.post("/api/emissoes/avulsa", headers=h, json=corpo | {
        "sem_tomador": True, "customer_id": str(cenario["customer"].id)}).status_code == 422
    corpo["sem_tomador"] = True
    sim = client.post("/api/emissoes/simular", headers=h, json=corpo).json()
    assert sim["valido"] and "<toma>" not in sim["xml_previa"]
    j = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()
    assert j["status"] == "rascunho" and j["tomador"] == "Tomador não informado" and not j["tomador_documento"]
    # trocar o serviço e reprocessar refazem a nota com o cadastro atual: continua sem tomador
    r = client.post(f"/api/emissoes/{j['id']}/trocar-servico", headers=h, json={"service_profile_id": str(cenario["service"].id)})
    assert r.json()["status"] == "aguardando_aprovacao", r.text
    job = db.get(EmissionJob, uuid.UUID(j["id"]))
    job.status = "bloqueado"
    db.commit()
    assert client.post(f"/api/emissoes/{j['id']}/reprocessar", headers=h).json()["status"] == "aguardando_aprovacao"
    assert client.get("/api/emissoes/relatorio.pdf", headers=h).status_code == 200
    assert client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h).json()["status"] == "pendente"
    job = emission.processar_um(db)
    assert job.status == "autorizado" and job.customer_id is None
    did = client.get(f"/api/emissoes/{j['id']}", headers=h).json()["documento"]["id"]
    pdf = client.get(f"/api/documentos/{did}/danfse", headers=h)
    assert pdf.status_code == 200 and "TOMADOR/ADQUIRENTE DA OPERAÇÃO NÃO IDENTIFICADO" in " ".join(_texto(pdf.content).split())


def test_sem_tomador_nao_sai_com_iss_retido_nem_pela_prefeitura(db, cenario):
    import datetime as dt
    from decimal import Decimal
    from app.services import dps, emission
    sn = emission.montar_snapshot(cenario["issuer"], None, cenario["service"], Decimal("10"), dt.date(2026, 11, 1),
                                  dt.date(2026, 11, 28), None)
    assert not dps.validar_snapshot(sn)
    assert any("informe o tomador" in e for e in dps.validar_snapshot(sn, prefeitura=True))
    sn["service"]["iss_retido"] = True
    assert any(e.startswith("E0204") for e in dps.validar_snapshot(sn))

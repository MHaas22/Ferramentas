"""Painel de Notas Fiscais espelhado na Central: revisão diária, alertas e pendências — dados FICTÍCIOS."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, Certificate, Issuer, PainelNota, utcnow
from app.services import painel_notas as pn

from .conftest import criar_cenario, criar_usuario, login
from .test_automacao import LIVRARIA_MS, _producao_no_servidor, receita_ms  # noqa: F401
from .test_importacao_cadastros import receita  # noqa: F401  (Receita/CEP simulados)

EMISSOR = "11222333000181"
OUTRA = "11444777000161"  # emissor que não existe na Central (mesmo CNPJ da livraria da Receita simulada)


def _nota(i, cnpj=EMISSOR, **kw):
    d = {"id": f"pd-nf-{i}", "cnpj_emissor": cnpj, "razao": f"EMPRESA {i} LTDA", "grupo": "GRUPO", "uf": "MS",
         "tipo": "servicos", "tomador": "TOMADOR TESTE", "tomador_cnpj": None, "valor": "1500", "frequencia": "Mensal",
         "encerrado": False}
    d.update(kw)
    return d


def _textos(db, t) -> str:
    return " | ".join(a["texto"] for a in pn.alertas(db, t))


def test_primeira_revisao_e_base_e_depois_avisa_entrada_e_saida(db):
    t = criar_cenario(db, "Empresa A", EMISSOR)["tenant"].id
    r = pn.sincronizar(db, t, [_nota(1), _nota(2, OUTRA)])
    assert r["base"] and r["carregadas"] == 2 and r["novas"] == []
    assert "nova(s)" not in _textos(db, t) and "removida(s)" not in _textos(db, t)
    # dia seguinte: a nota 2 saiu do painel e a 3 entrou
    r = pn.sincronizar(db, t, [_nota(1), _nota(3, OUTRA, razao="EMPRESA NOVA LTDA")])
    assert r["novas"] == ["pd-nf-3"] and r["removidas"] == ["pd-nf-2"]
    assert "1 nota(s) nova(s) — EMPRESA NOVA LTDA" in _textos(db, t)
    assert "1 nota(s) removida(s) — EMPRESA 2 LTDA" in _textos(db, t)
    for n in db.scalars(select(PainelNota).where(PainelNota.revisada_em.is_(None))).all():
        pn.revisar(db, t, n.id, None)
    assert "nova(s)" not in _textos(db, t) and "removida(s)" not in _textos(db, t)
    # valor alterado no painel é gravado; nota que volta ao painel é entrada de novo
    r = pn.sincronizar(db, t, [_nota(1, valor="2000.00"), _nota(2, OUTRA), _nota(3, OUTRA, razao="EMPRESA NOVA LTDA")])
    assert r["voltaram"] == ["pd-nf-2"] and r["alteradas"] == [{"id": "pd-nf-1", "campos": ["valor"]}]
    assert "1 nota(s) nova(s) — EMPRESA 2 LTDA" in _textos(db, t)
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.acao == "painel_notas.revisado")) == 3
    # leitura só das notas (sem a coleção de empresas): razão social, grupo e UF já gravados continuam
    r = pn.sincronizar(db, t, [_nota(1, valor="2000.00", razao=None, grupo=None, uf=None), _nota(2, OUTRA),
                               _nota(3, OUTRA, razao="EMPRESA NOVA LTDA")])
    assert r["alteradas"] == []
    n1 = db.scalar(select(PainelNota).where(PainelNota.origem_id == "pd-nf-1"))
    assert (n1.razao, n1.grupo, n1.uf) == ("EMPRESA 1 LTDA", "GRUPO", "MS")


def test_leitura_vazia_ou_incompleta_nao_apaga_o_painel(db):
    t = criar_cenario(db, "Empresa A", EMISSOR)["tenant"].id
    pn.sincronizar(db, t, [_nota(i) for i in range(10)])
    with pytest.raises(pn.RevisaoRecusada, match="vazia"):
        pn.sincronizar(db, t, [])
    with pytest.raises(pn.RevisaoRecusada, match="incompleta"):
        pn.sincronizar(db, t, [_nota(0), _nota(1)])
    db.rollback()
    assert db.scalar(select(func.count()).select_from(PainelNota).where(PainelNota.removida_em.is_not(None))) == 0


def test_pendencias_do_cadastro(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    t, i = cen["tenant"].id, cen["issuer"]
    pn.sincronizar(db, t, [
        _nota(1),                                            # sem certificado e sem CNPJ do tomador
        _nota(2, OUTRA, valor=None),                         # emissor não cadastrado e sem valor
        _nota(3, "11555666000172", tipo="vendas", uf="SP"),  # NF-e de SP
        _nota(4, tipo="imoveis"),                            # aluguel: sem nota
        _nota(5, encerrado=True),                            # encerrada no painel
        _nota(6, tomador_cnpj="01234567890"),                # tomador do cenário, com programação ativa
    ])
    por = {x["origem_id"]: x for x in pn.lista(db, t)["notas"]}
    assert por["pd-nf-1"]["pendencias"][0].startswith("falta o certificado A1")
    assert por["pd-nf-1"]["falta_no_painel"] == ["CNPJ do tomador"]
    assert por["pd-nf-2"]["pendencias"] == ["emissor não cadastrado na Central"]
    assert por["pd-nf-2"]["falta_no_painel"] == ["CNPJ do tomador", "valor mensal"]
    assert por["pd-nf-4"]["falta_no_painel"] == [] and por["pd-nf-5"]["falta_no_painel"] == []
    assert por["pd-nf-3"]["pendencias"] == ["emissor não cadastrado na Central"]  # SP já tem NF-e
    assert por["pd-nf-4"]["situacao"] == "sem_nota" and por["pd-nf-4"]["pendencias"] == []
    assert por["pd-nf-5"]["situacao"] == "encerrada" and por["pd-nf-5"]["pendencias"] == []
    assert "1 empresa(s) com cadastro a ajustar" not in _textos(db, t)  # são 3 empresas com pendência
    assert "3 nota(s) sem CNPJ do tomador — " in _textos(db, t) and "1 nota(s) sem valor mensal — EMPRESA 2 LTDA" in _textos(db, t)
    db.add(Certificate(tenant_id=t, issuer_id=i.id, pfx_enc=b"x", senha_enc=b"x", subject="CN=TESTE",
                       not_before=utcnow() - dt.timedelta(days=1), not_after=utcnow() + dt.timedelta(days=300),
                       fingerprint_sha256="0" * 64))
    db.commit()
    por = {x["origem_id"]: x for x in pn.lista(db, t)["notas"]}
    assert por["pd-nf-6"]["pendencias"] == [] and por["pd-nf-6"]["falta_no_painel"] == []
    # o que só o painel resolve não conta como cadastro a ajustar na Central
    assert por["pd-nf-1"]["pendencias"] == [] and por["pd-nf-1"]["falta_no_painel"] == ["CNPJ do tomador"]


def test_aviso_separa_cnpj_de_valor_e_nota_ja_emitida_no_mes_nao_conta(db):
    """Sem valor fixo e já emitida no mês: não falta nada até o mês seguinte. Só falta valor: não fala em CNPJ."""
    from app.services.emission import tz
    t = criar_cenario(db, "Empresa A", EMISSOR)["tenant"].id
    mes = f"{utcnow().astimezone(tz()):%Y-%m}"
    base = {"empresaId": f"hub-{EMISSOR}", "tipo": "servicos", "tomadores": "CLIENTE Y (CNPJ 11.444.777/0001-61)"}
    ler = lambda e1: pn.sincronizar(db, t, pn.de_painel({"notas": [  # noqa: E731
        {"id": "pd-nf-1", "data": {**base, "emissoes": e1}}, {"id": "pd-nf-2", "data": base},
        {"id": "pd-nf-3", "data": {**base, "emissoes": {"2020-01": {"numero": "1"}}}}]}))
    falta = lambda: {x["origem_id"]: x["falta_no_painel"] for x in pn.lista(db, t)["notas"]}  # noqa: E731
    ler({mes: {"numero": "7"}})
    assert falta() == {"pd-nf-1": [], "pd-nf-2": ["valor mensal"], "pd-nf-3": ["valor mensal"]}
    assert "2 nota(s) sem valor mensal" in _textos(db, t) and "sem CNPJ" not in _textos(db, t)
    ler({})  # a marca de emitida saiu do painel: volta a cobrar o valor
    assert falta()["pd-nf-1"] == ["valor mensal"]


def test_de_painel_le_os_documentos_do_banco_do_painel():
    conteudo = {"notas": [
        {"id": "ex-nf-1", "data": {"empresaId": "m-00000000000191", "tipo": "vendas", "obs": "EXEMPLO FICTÍCIO. Pode excluir."}},
        {"id": "pd-nf-1", "data": {"empresaId": "hub-11222333000181", "tipo": "servicos", "tomadores": "CLIENTE X",
                                   "tomadorCnpj": "11.444.777/0001-61", "valor": 52000, "frequencia": "Mensal"}},
        {"id": "pd-nf-2", "data": {"empresaId": "hub-11222333000181", "tipo": "vendas",
                                   "tomadores": "CLIENTE Y - CNPJ 11.555.666/0001-72", "encerrado": True}},
    ], "empresas": [{"id": "hub-11222333000181", "data": {"cnpj": "11222333000181", "razao": "EMPRESA A LTDA",
                                                          "grupo": "A", "uf": "MS", "regime": "Lucro presumido"}}]}
    out = pn.de_painel(conteudo)
    assert [x["id"] for x in out] == ["pd-nf-1", "pd-nf-2"]
    assert out[0]["cnpj_emissor"] == "11222333000181" and out[0]["tomador_cnpj"] == "11444777000161"
    assert out[0]["razao"] == "EMPRESA A LTDA" and out[0]["regime"] == "Lucro presumido" and out[0]["valor"] == 52000
    assert out[1]["tomador_cnpj"] == "11555666000172" and out[1]["encerrado"] is True


def test_api_lista_revisa_e_alerta_no_painel(db, client):
    t = criar_cenario(db, "Empresa A", EMISSOR)["tenant"].id
    criar_usuario(db, t)
    pn.sincronizar(db, t, [_nota(1)])
    pn.sincronizar(db, t, [_nota(1), _nota(2, OUTRA, razao="EMPRESA NOVA LTDA")])
    h = login(client, tenant_id=t)
    r = client.get("/api/painel-notas", headers=h)
    assert r.status_code == 200, r.text
    nova = next(x for x in r.json()["notas"] if x["origem_id"] == "pd-nf-2")
    assert nova["novidade"] == "nova" and nova["pendencias"][0] == "emissor não cadastrado na Central"
    alerta = next(a for a in client.get("/api/dashboard", headers=h).json()["alertas"] if "EMPRESA NOVA LTDA" in a["texto"])
    assert alerta["link"] == "/automacao?ver=painel-notas&filtro=novidades"  # botão do quadro de Alertas
    assert client.post(f"/api/painel-notas/{nova['id']}/revisar", headers=h).status_code == 200
    assert not any("nota(s) nova(s)" in a["texto"] for a in client.get("/api/dashboard", headers=h).json()["alertas"])


def test_revisao_diaria_cadastra_emissor_de_ms_pela_receita(db, client, receita_ms, monkeypatch):  # noqa: F811
    _producao_no_servidor(monkeypatch, False)
    t = criar_cenario(db, "Empresa A", EMISSOR)["tenant"].id
    criar_usuario(db, t)
    h = login(client, tenant_id=t)
    assert client.post("/api/automacao/chaves", json={"nome": "Revisão diária", "perfil": "admin"},
                       headers=h).status_code == 200
    r = pn.revisao_diaria(db, [_nota(1), _nota(2, LIVRARIA_MS, razao="LIVRARIA", regime="Simples nacional"),
                               _nota(3, "11555666000172", tipo="vendas", uf="SP")], pausa_s=0)
    assert r["base"] and [e["cnpj"] for e in r["emissores_cadastrados"]] == [LIVRARIA_MS], r
    # a NF-e de SP agora é tentada (a Central emite NF-e de SP); o CNPJ fictício não existe na Receita simulada
    assert [e["cnpj"] for e in r["emissores_nao_cadastrados"]] == ["11555666000172"]
    assert db.scalar(select(Issuer.tenant_id).where(Issuer.cnpj == LIVRARIA_MS)) == t
    por = {x["origem_id"]: x for x in pn.lista(db, t)["notas"]}
    assert por["pd-nf-2"]["emissor_id"] and por["pd-nf-2"]["pendencias"][0].startswith("falta o certificado A1")


def test_revisao_le_so_empresas_novas_e_nota_nova_aproveita_a_empresa(db):
    t = criar_cenario(db, "Empresa A", EMISSOR)["tenant"].id
    pn.sincronizar(db, t, [_nota(1)])
    conteudo = {"notas": [{"id": "pd-nf-1", "data": {"empresaId": f"hub-{EMISSOR}", "tipo": "servicos"}},
                          {"id": "pd-nf-9", "data": {"empresaId": f"hub-{EMISSOR}", "tipo": "vendas"}},
                          {"id": "pd-nf-8", "data": {"empresaId": f"hub-{OUTRA}", "tipo": "servicos"}},
                          {"id": "ex-nf-1", "data": {"empresaId": "m-00000000000191"}}]}
    assert pn.empresas_para_ler(db, t, conteudo) == [f"hub-{OUTRA}"]
    conteudo["empresas"] = [{"id": f"hub-{OUTRA}", "data": {"cnpj": OUTRA, "razao": "OUTRA LTDA", "uf": "MS"}}]
    assert pn.empresas_para_ler(db, t, conteudo) == []
    pn.sincronizar(db, t, pn.de_painel(conteudo))
    por = {n.origem_id: n for n in db.scalars(select(PainelNota))}
    assert por["pd-nf-9"].razao == "EMPRESA 1 LTDA" and por["pd-nf-9"].uf == "MS"  # da nota irmã
    assert por["pd-nf-8"].razao == "OUTRA LTDA"


def test_de_painel_traz_os_dados_do_tomador_da_empresa_dele(db):
    t = criar_cenario(db, "Empresa A", EMISSOR)["tenant"].id
    pn.sincronizar(db, t, [_nota(1)])
    conteudo = {"notas": [{"id": "pd-nf-1", "data": {"empresaId": f"hub-{EMISSOR}", "tipo": "vendas",
                                                     "tomadores": f"CLIENTE Y - MATRIZ (CNPJ 11.444.777/0001-61)",
                                                     "tomadorEmail": "Compras@ClienteY.com.br"}}]}
    assert pn.empresas_para_ler(db, t, conteudo) == [f"hub-{OUTRA}"]  # a empresa do tomador
    conteudo["empresas"] = [{"id": f"hub-{OUTRA}", "data": {"cnpj": OUTRA, "razao": "CLIENTE Y - MATRIZ",
                                                            "grupo": "GRUPO Y", "ie": "282943951", "uf": "MS",
                                                            "email": "", "telefone": "(67) 3333-4444"}}]
    assert pn.empresas_para_ler(db, t, conteudo) == []
    td = pn.de_painel(conteudo)[0]["tomador_dados"]
    assert td == {"razao": "CLIENTE Y - MATRIZ", "grupo": "GRUPO Y", "uf": "MS", "ie": "282943951",
                  "telefone": "(67) 3333-4444", "email": "Compras@ClienteY.com.br"}
    assert pn.para_cliente(td) == {"inscricao_estadual": "282943951", "ind_ie_dest": "1",
                                   "email": "compras@clientey.com.br", "telefone": "6733334444"}
    pn.sincronizar(db, t, pn.de_painel(conteudo))
    del conteudo["empresas"]  # leitura seguinte sem a empresa do tomador não apaga o que já se sabe
    pn.sincronizar(db, t, pn.de_painel(conteudo))
    n = db.scalar(select(PainelNota).where(PainelNota.origem_id == "pd-nf-1"))
    assert n.dados["tomador_dados"]["ie"] == "282943951"
    assert next(x for x in pn.lista(db, t)["notas"])["tomador_dados"]["grupo"] == "GRUPO Y"


def test_para_cliente_so_completa_o_que_esta_vazio():
    from app.models import Customer
    c = Customer(inscricao_estadual=None, email="ja@tem.com.br", telefone=None)
    assert pn.para_cliente({"ie": "ISENTO", "email": "outro@x.com", "telefone": "67 99999-0000"}, c) == \
        {"inscricao_estadual": "ISENTO", "ind_ie_dest": "2", "telefone": "67999990000"}
    c.inscricao_estadual, c.telefone = "123456789", "6733334444"
    assert pn.para_cliente({"ie": "282943951", "telefone": "6799990000"}, c) == {}
    assert pn.para_cliente({"ie": "x", "email": "sem-arroba", "telefone": "123"}) == {}


def test_revisao_diaria_cadastra_e_completa_tomador_com_dados_do_painel(db, client, receita):  # noqa: F811
    from app.models import Customer
    TOMADOR = "33000167000101"  # o CNPJ que a Receita simulada conhece
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    t = cen["tenant"].id
    criar_usuario(db, t)
    h = login(client, tenant_id=t)
    assert client.post("/api/automacao/chaves", json={"nome": "Revisão", "perfil": "admin"}, headers=h).status_code == 200
    td = {"ie": "282943951", "email": "nf@cliente.com.br", "grupo": "G"}
    r = pn.revisao_diaria(db, [_nota(1, tomador_cnpj=TOMADOR, tomador_dados=td),
                               _nota(2, tomador_cnpj=TOMADOR, tomador_dados=td)], pausa_s=0)
    assert [x["tomador"] for x in r["tomadores_cadastrados"]] == [TOMADOR], r  # uma vez por emissor
    assert r["tomadores_cadastrados"][0]["campos_do_painel"] == ["email", "ind_ie_dest", "inscricao_estadual"]
    c = db.scalar(select(Customer).where(Customer.documento == TOMADOR))
    assert (c.inscricao_estadual, c.ind_ie_dest, c.email) == ("282943951", "1", "nf@cliente.com.br")
    assert c.logradouro  # endereço continua vindo da Receita
    c.email = "trocado@pela.equipe.com.br"
    c.telefone = None  # a Receita tinha preenchido; o painel completa o que ficar vazio
    db.commit()
    r = pn.revisao_diaria(db, [_nota(1, tomador_cnpj=TOMADOR, tomador_dados={**td, "telefone": "6733334444"}),
                               _nota(2, tomador_cnpj=TOMADOR, tomador_dados=td)], pausa_s=0)
    assert r["tomadores_cadastrados"] == [] and r["tomadores_completados"][0]["campos_do_painel"] == ["telefone"]
    db.refresh(c)
    assert c.email == "trocado@pela.equipe.com.br" and c.telefone == "6733334444"


def test_revisao_nao_cria_programacao_quem_escolhe_e_o_outro_sistema(db, client):
    from app.models import RecurrenceRule
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    t, i = cen["tenant"].id, cen["issuer"]
    cen["rule"].status = "encerrada"
    db.add(Certificate(tenant_id=t, issuer_id=i.id, pfx_enc=b"x", senha_enc=b"x", subject="CN=TESTE",
                       not_before=utcnow() - dt.timedelta(days=1), not_after=utcnow() + dt.timedelta(days=300),
                       fingerprint_sha256="2" * 64))
    db.commit()
    criar_usuario(db, t)
    h = login(client, tenant_id=t)
    assert client.post("/api/automacao/chaves", json={"nome": "Revisão", "perfil": "admin"}, headers=h).status_code == 200
    antes = db.scalar(select(func.count()).select_from(RecurrenceRule))
    r = pn.revisao_diaria(db, [_nota(1, tomador_cnpj="01234567890", valor="2500")], pausa_s=0)
    assert "programacoes_criadas" not in r
    assert db.scalar(select(func.count()).select_from(RecurrenceRule)) == antes
    por = {x["origem_id"]: x for x in pn.lista(db, t)["notas"]}
    assert por["pd-nf-1"]["pendencias"] == []  # sem programação não é pendência: ela vem do comando do outro sistema


def test_correcao_na_tela_vale_ja_fica_ate_o_painel_ter_e_volta_ao_painel(db, client, receita):  # noqa: F811
    from unittest.mock import ANY
    TOMADOR = "33000167000101"  # o CNPJ que a Receita simulada conhece
    t = criar_cenario(db, "Empresa A", EMISSOR)["tenant"].id
    criar_usuario(db, t)
    h = login(client, tenant_id=t)
    pn.sincronizar(db, t, [_nota(1, valor=None), _nota(2)])
    nid = db.scalar(select(PainelNota.id).where(PainelNota.origem_id == "pd-nf-1"))
    assert client.post(f"/api/painel-notas/{nid}/corrigir", json={"tomador_cnpj": "11.111.111/1111-11"},
                       headers=h).status_code == 422
    r = client.post(f"/api/painel-notas/{nid}/corrigir", json={"tomador_cnpj": "33.000.167/0001-01", "valor": "52.000,00"},
                    headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["tomador"]["ok"], r.json()  # tomador cadastrado na hora, pela Receita
    linha = next(x for x in client.get("/api/painel-notas", headers=h).json()["notas"] if x["origem_id"] == "pd-nf-1")
    assert (linha["tomador_cnpj"], linha["valor"], linha["falta_no_painel"]) == (TOMADOR, "52000.00", [])
    assert not any(p.startswith("tomador ainda não") for p in linha["pendencias"]) and linha["correcao"]
    # revisão com o painel ainda sem o dado: a correção continua valendo e vai para o painel
    pn.sincronizar(db, t, [_nota(1, valor=None), _nota(2)])
    db.expire_all()
    n = db.get(PainelNota, nid)
    assert (n.tomador_cnpj, n.valor) == (TOMADOR, Decimal("52000.00"))
    assert pn.correcoes_para_o_painel(db, t) == [{"id": "pd-nf-1", "tomadores": "TOMADOR TESTE (CNPJ 33.000.167/0001-01)",
                                                  "valor": 52000.0, "por": ANY, "em": ANY}]
    # o painel passou a ter o CNPJ e o valor: correção cumprida, sai
    pn.sincronizar(db, t, [_nota(1, tomador_cnpj=TOMADOR, valor="52000"), _nota(2)])
    db.expire_all()
    assert "correcao" not in db.get(PainelNota, nid).dados and pn.correcoes_para_o_painel(db, t) == []
    # nova correção do valor, mas depois o painel muda para outro valor: vale o do painel
    assert client.post(f"/api/painel-notas/{nid}/corrigir", json={"valor": "60000"}, headers=h).status_code == 200
    db.expire_all()  # a tela gravou por outra sessão
    pn.sincronizar(db, t, [_nota(1, tomador_cnpj=TOMADOR, valor="70000"), _nota(2)])
    db.expire_all()
    n = db.get(PainelNota, nid)
    assert n.valor == Decimal("70000.00") and "correcao" not in n.dados


def _texto_pdf(pdf: bytes) -> str:
    import pypdfium2
    doc = pypdfium2.PdfDocument(pdf)
    return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))


def test_relatorio_em_pdf_respeita_o_filtro_da_tela(client, db):
    t = criar_cenario(db, "Empresa A", EMISSOR)["tenant"].id
    criar_usuario(db, t)
    h = login(client, tenant_id=t)
    pn.sincronizar(db, t, [_nota(1, tomador_cnpj="11444777000161", razao="COMPLETA & CIA <LTDA>"),
                           _nota(2, OUTRA, razao="FALTA VALOR LTDA", valor=None),
                           _nota(3, razao="ENCERRADA LTDA", encerrado=True)])
    db.commit()
    r = client.get("/api/painel-notas/relatorio.pdf?filtro=painel", headers=h)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
    txt = _texto_pdf(r.content)
    assert "Falta no painel" in txt and "FALTA VALOR LTDA" in txt and "CNPJ do tomador e valor mensal" in txt.replace("\r\n", " ")
    assert "COMPLETA" not in txt and "ENCERRADA" not in txt and "Página 1 de 1" in txt
    txt = _texto_pdf(client.get("/api/painel-notas/relatorio.pdf?filtro=todas", headers=h).content)
    assert "COMPLETA & CIA <LTDA>" in txt and "ENCERRADA LTDA" in txt and "R$ 1.500,00" in txt
    assert "Nenhuma nota neste filtro" in _texto_pdf(
        client.get("/api/painel-notas/relatorio.pdf?filtro=novidades", headers=h).content)
    assert client.get("/api/painel-notas/relatorio.pdf?filtro=x", headers=h).status_code == 422
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.acao == "painel_notas.relatorio_pdf")) == 3


def test_relatorio_em_pdf_so_para_administrador(client, db):
    t = criar_cenario(db, "Empresa A", EMISSOR)["tenant"].id
    criar_usuario(db, t, "fiscal@teste.com", role="fiscal")
    h = login(client, "fiscal@teste.com", tenant_id=t)
    assert client.get("/api/painel-notas/relatorio.pdf", headers=h).status_code == 403

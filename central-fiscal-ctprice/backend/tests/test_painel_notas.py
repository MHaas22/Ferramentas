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
    assert "falta o CNPJ do tomador no painel" in por["pd-nf-1"]["pendencias"]
    assert por["pd-nf-2"]["pendencias"][0] == "emissor não cadastrado na Central"
    assert "valor mensal não informado no painel" in por["pd-nf-2"]["pendencias"]
    assert por["pd-nf-3"]["pendencias"][0].startswith("NF-e de empresa de SP")
    assert por["pd-nf-4"]["situacao"] == "sem_nota" and por["pd-nf-4"]["pendencias"] == []
    assert por["pd-nf-5"]["situacao"] == "encerrada" and por["pd-nf-5"]["pendencias"] == []
    assert "1 empresa(s) com cadastro a ajustar" not in _textos(db, t)  # são 3 empresas com pendência
    db.add(Certificate(tenant_id=t, issuer_id=i.id, pfx_enc=b"x", senha_enc=b"x", subject="CN=TESTE",
                       not_before=utcnow() - dt.timedelta(days=1), not_after=utcnow() + dt.timedelta(days=300),
                       fingerprint_sha256="0" * 64))
    db.commit()
    por = {x["origem_id"]: x for x in pn.lista(db, t)["notas"]}
    assert por["pd-nf-6"]["pendencias"] == [], por["pd-nf-6"]["pendencias"]
    assert por["pd-nf-1"]["pendencias"] == ["falta o CNPJ do tomador no painel"]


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
    assert not any("EMPRESA NOVA LTDA" in a["texto"] for a in client.get("/api/dashboard", headers=h).json()["alertas"])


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
    assert r["emissores_nao_cadastrados"] == []  # a NF-e de SP nem é tentada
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

"""Vendas do painel #9_0 → NF-e: nunca saem sozinhas; o que falta aparece no motivo. Dados FICTÍCIOS, simulador."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.fiscal import dfe
from app.models import EmissionJob, utcnow
from app.models_fiscal import DfeDocument, DocumentItem, Payment, Product, TaxRule
from app.services import emission, programacao_dfe, venda_painel
from app.services import execucao_painel as ep

from .fiscal_fixtures import cenario_fiscal, dados_doc
from .test_dfe import emitir, fab
from .test_execucao_painel import _comp, _ctx, _pedido

NID = "pd-nf-venda1"


@pytest.fixture
def fx(db):
    return cenario_fiscal(db)


def _venda(fx, pid="exv1", comp=None, **nota):
    base = {"id": NID, "tipo": "vendas", "cnpj": fx["issuer"].cnpj, "valor": 1000,
            "tomadores": f"CLIENTE (CNPJ {fx['dest'].documento})",
            "descricao": "Revenda Produto: B - NCM: 6109.10.00 // ICMS NORMAL // Valor Aproximado: R$ 1.000,00"}
    return _pedido(pid, comp, **(base | nota))


def _pedir(db, ctx, p, **kw):
    r = ep.processar_pedido(db, ctx, p, **kw)[NID]
    return r, db.get(EmissionJob, uuid.UUID(r["job"])) if r.get("job") else None


def _pronta(db, fx, ctx, pid="exv1", **nota):
    _, j = _pedir(db, ctx, _venda(fx, pid, **nota), clique_novo=True)
    venda_painel.ajustar(db, j, fx["p2"].id, "15")
    db.commit()
    return j


def _autorizar(db, j, ctx, falha=None):
    emission.aprovar(db, j, ctx.user.id, "admin")
    db.commit()
    agora = utcnow() + dt.timedelta(seconds=5)
    j = emission.processar_um(db, agora=agora)
    assert j.status == "transmitindo", j.status_motivo
    dfe.processar_um(db, fab(falha))
    programacao_dfe.sincronizar(db)
    db.refresh(j)
    return j


def test_venda_espera_aprovacao_emite_e_devolve_o_numero_ao_painel(db, fx):
    ctx = _ctx(db, fx)
    r, j = _pedir(db, ctx, _venda(fx))
    # o NCM do painel achou o produto; só a forma de pagamento, que o painel não traz, falta
    assert r["st"] == "aprovacao" and j.modelo == "55" and j.status == "bloqueado"
    assert "forma de pagamento" in j.status_motivo and j.snapshot["venda"]["product_id"] == str(fx["p2"].id)
    assert [p["onde"] for p in emission.conferir(db, j)] == ["nota"]
    venda_painel.ajustar(db, j, fx["p2"].id, "15")
    db.commit()
    assert j.status == "aguardando_aprovacao" and "100 UN de PRODUTO FICTICIO B a R$ 10,00, pagamento: Boleto" in j.status_motivo
    assert emission.processar_um(db, agora=utcnow()) is None  # sem aprovação, nada sai
    assert db.scalar(select(func.count()).select_from(DfeDocument)) == 0
    j = _autorizar(db, j, ctx)
    doc = db.get(DfeDocument, j.document_id)
    it = db.scalar(select(DocumentItem).where(DocumentItem.document_id == doc.id))
    assert (it.quantidade, it.valor_unitario, doc.valor_total) == (Decimal("100"), Decimal("10"), Decimal("1000.00"))
    assert db.scalar(select(Payment.meio).where(Payment.document_id == doc.id)) == "15"
    p = _venda(fx)
    novo = ep.atualizar_pedido(p, ep.processar_pedido(db, ctx, p))
    assert novo["status"] == "executado" and novo["resultados"][NID]["numero"] == str(doc.numero)
    assert novo["resultados"][NID]["chave"] == doc.chave
    assert any(f"NF-e nº {doc.numero} emitida" in x["txt"] for x in novo["passos"])


def test_mes_seguinte_repete_produto_e_pagamento_mas_ainda_espera(db, fx):
    ctx = _ctx(db, fx)
    db.add(Product(tenant_id=fx["tenant"].id, issuer_id=fx["issuer"].id, codigo="P003", descricao="OUTRO B",
                   ncm="61091000", unidade="UN", origem="0", valor_unitario=Decimal("5")))
    db.commit()
    _, j = _pedir(db, ctx, _venda(fx, "exant", _comp(1)))
    assert "escolha o produto da venda" in j.status_motivo
    venda_painel.ajustar(db, j, fx["p2"].id, "17")
    db.commit()
    assert _autorizar(db, j, ctx).status == "autorizado"
    db.execute(DfeDocument.__table__.update().values(created_at=utcnow() - dt.timedelta(days=40)))
    db.commit()
    _, novo = _pedir(db, ctx, _venda(fx, valor=2000))
    assert novo.id != j.id and novo.status == "aguardando_aprovacao" and novo.aprovado_por is None
    assert novo.snapshot["venda"] == {"product_id": str(fx["p2"].id), "meio": "17"}
    assert "200 UN" in novo.status_motivo


def test_mesmo_pedido_nao_duplica_e_valor_corrigido_substitui(db, fx):
    ctx = _ctx(db, fx)
    j = _pronta(db, fx, ctx)
    _pedir(db, ctx, _venda(fx))
    _pedir(db, ctx, _venda(fx, "exv2"), clique_novo=True)
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 1
    _, novo = _pedir(db, ctx, _venda(fx, "exv3", valor=1500), clique_novo=True)
    db.refresh(j)
    assert novo.id != j.id and j.status == "cancelado" and novo.valor == Decimal("1500.00")


def test_cadastro_que_falta_bloqueia_com_o_lugar_e_reprocessar_libera(db, fx):
    ctx = _ctx(db, fx)
    fx["p2"].valor_unitario = None
    regra = db.scalar(select(TaxRule).where(TaxRule.modelo == "55"))
    regra.ativa = False
    db.commit()
    j = _pronta(db, fx, ctx)
    assert j.status == "bloqueado" and "sem preço unitário padrão" in j.status_motivo
    assert j.valor == Decimal("1000.00")
    fx["p2"].valor_unitario = Decimal("10")
    db.commit()
    assert [p["onde"] for p in emission.reprocessar(db, j)["pendencias"]] == ["regra"]
    regra.ativa = True
    db.commit()
    assert emission.reprocessar(db, j)["pendencias"] == []
    assert j.status == "aguardando_aprovacao" and j.snapshot["venda"]["meio"] == "15"
    assert j.snapshot["painel"]["nota"] == NID


@pytest.mark.parametrize("descricao, ativos, trecho", [
    ("NCM: 2508.40.90", True, "nenhum produto do emissor tem o NCM 25084090"),
    ("NCM: 6109.10.00", False, "não tem produto cadastrado (NCM 61091000 no painel)"),
])
def test_sem_produto_certo_fica_na_fila_com_o_motivo(db, fx, descricao, ativos, trecho):
    ctx = _ctx(db, fx)
    if not ativos:
        fx["p1"].ativo = fx["p2"].ativo = False
        db.commit()
    r, j = _pedir(db, ctx, _venda(fx, descricao=descricao))
    assert r["st"] == "aprovacao" and j.status == "bloqueado" and trecho in j.status_motivo


def test_comprador_sem_indicador_de_ie_bloqueia(db, fx):
    ctx = _ctx(db, fx)
    fx["dest"].ind_ie_dest = None
    db.commit()
    assert "indicador de inscrição estadual" in _pronta(db, fx, ctx).status_motivo


def test_quantidade_quebrada_e_centavos_aparecem_no_motivo(db, fx):
    ctx = _ctx(db, fx)
    fx["p2"].valor_unitario = Decimal("333.33")
    db.commit()
    j = _pronta(db, fx, ctx, valor=1000.5)
    assert j.status == "aguardando_aprovacao" and "3,0015 UN" in j.status_motivo and "não é inteira" in j.status_motivo
    assert j.valor == Decimal("1000.49") and "a nota fecha em R$ 1.000,49" in j.status_motivo
    r, mesmo = _pedir(db, ctx, _venda(fx, "exv9", valor=1000.5), clique_novo=True)
    assert mesmo.id == j.id and "valor no painel" not in r["motivo"]  # os centavos não contam como correção


def test_rejeitada_pela_sefaz_volta_com_o_motivo_e_pode_ser_refeita_ou_desistida(db, fx):
    ctx = _ctx(db, fx)
    j = _autorizar(db, _pronta(db, fx, ctx), ctx, falha="rejeitar")
    assert j.status == "rejeitado"
    assert _pedir(db, ctx, _venda(fx))[0]["st"] == "aprovacao"
    recusado = j.document_id
    assert emission.reprocessar(db, j)["pendencias"] == [] and j.status == "aguardando_aprovacao" and j.document_id is None
    db.commit()
    assert db.get(DfeDocument, recusado).status == "rejeitado"  # fica no histórico
    j = _autorizar(db, j, ctx, falha="rejeitar")
    assert j.status == "rejeitado"
    r = ep.desistir_notas(db, ctx, _venda(fx), [NID])[NID]
    assert r["st"] == "descartada" and "desistência pelo painel" in r["motivo"]


def test_autorizada_nao_desiste_e_clique_novo_espera_com_aviso(db, fx):
    ctx = _ctx(db, fx)
    j = _autorizar(db, _pronta(db, fx, ctx), ctx)
    r = ep.desistir_notas(db, ctx, _venda(fx), [NID])[NID]
    assert r["st"] == "emitida" and "cancele a NF-e na Central" in r["motivo"]
    _, segunda = _pedir(db, ctx, _venda(fx, "exv2"), clique_novo=True)
    numero = db.get(DfeDocument, j.document_id).numero
    assert segunda.id != j.id and segunda.status == "aguardando_aprovacao"
    assert f"já foi emitida nesta competência (NF-e nº {numero})" in segunda.status_motivo


def test_nfe_feita_na_tela_no_mes_gera_aviso(db, fx):
    ctx = _ctx(db, fx)
    doc = emitir(db, fx)
    assert doc.status == "autorizado", dados_doc(fx)
    _, j = _pedir(db, ctx, _venda(fx))
    assert f"já existe NF-e nº {doc.numero} para este comprador neste mês" in j.status_motivo


def test_outro_tipo_de_nota_continua_pela_central(db, fx):
    r, j = _pedir(db, _ctx(db, fx), _venda(fx, tipo="imoveis"))
    assert r["st"] == "pendente" and j is None and "só serviços e vendas" in r["motivo"]


def test_ajustar_recusa_produto_de_outro_emissor_e_meio_invalido(db, fx):
    ctx = _ctx(db, fx)
    j = _pronta(db, fx, ctx)
    for pid, meio in ((uuid.uuid4(), "15"), (fx["p2"].id, "77")):
        with pytest.raises(emission.AcaoInvalida):
            venda_painel.ajustar(db, j, pid, meio)


def test_programacao_de_nfe_nao_sai_sozinha_se_o_painel_ja_pediu(db, fx):
    from .conftest import local
    from .test_programacao_dfe import _nfe, _regra
    ctx = _ctx(db, fx)
    agora = local(2027, 3, 10, 9, 0)
    j = _pronta(db, fx, ctx)
    j.competencia = dt.date(2027, 3, 1)
    db.commit()
    _regra(db, fx, "55", _nfe(fx))
    assert emission.agendar(db, agora)
    prog = db.scalar(select(EmissionJob).where(EmissionJob.origem == "recorrente"))
    assert prog.status == "aguardando_aprovacao" and "o painel já pediu nota deste tomador" in prog.status_motivo


@pytest.mark.parametrize("texto, ncm", [
    ("APOSTILAS - NCM: 49.01.10.00 // ICMS IMUNE", "49011000"), ("CARNE - NCM: 1602.50.00 // ICMS", "16025000"),
    ("NCM 25084090.", "25084090"), ("NCM: 6305.32 //", None), ("sem código", None)])
def test_ncm_nos_formatos_do_painel(texto, ncm):
    assert venda_painel.ncm_do_painel({"descricao": texto}) == ncm

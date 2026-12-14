"""Programação de emissão para os modelos DF-e (NF-e, NFC-e, CT-e, CT-e OS, MDF-e) — simulador, dados FICTÍCIOS."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.fiscal import dfe
from app.fiscal.adapters.base import BloqueioFiscal
from app.models import EmissionJob, RecurrenceRule
from app.models_fiscal import DfeDocument, Payment
from app.services import emission, programacao_dfe

from .conftest import local
from .fiscal_fixtures import cenario_fiscal
from .test_dfe import fab
from .test_transporte import CTE_DADOS, emitir as emitir_tx
from .test_transporte import fab as fab_tx

AGORA = local(2027, 3, 10, 9, 0)


@pytest.fixture
def fx(db):
    return cenario_fiscal(db)


def _regra(db, fx, modelo, dados, customer=True, **extra) -> RecurrenceRule:
    valor = programacao_dfe.simular(db, fx["issuer"], modelo, fx["dest"].id if customer else None,
                                    programacao_dfe.normalizar(modelo, dados))
    r = RecurrenceRule(tenant_id=fx["tenant"].id, issuer_id=fx["issuer"].id, modelo=modelo,
                       customer_id=fx["dest"].id if customer else None, external_id=f"P{modelo}",
                       dados_dfe=programacao_dfe.normalizar(modelo, dados), valor=valor, dia=10, hora=dt.time(8, 0),
                       competencia_ref="atual", data_inicio=dt.date(2026, 1, 1), modo="automatico", **extra)
    db.add(r)
    db.commit()
    db.execute(text("update recurrence_rules set created_at = '2025-01-01' where id = :i"), {"i": r.id})
    db.commit()
    db.refresh(r)
    return r


def _nfe(fx):
    return {"itens": [{"product_id": str(fx["p1"].id), "quantidade": "3"},
                      {"product_id": str(fx["p2"].id), "quantidade": "2", "valor_unitario": "10.00"}],
            "pagamento": {"meio": "01"}, "natureza_operacao": "VENDA MENSAL"}


def test_simular_calcula_o_valor_e_nao_grava_nada(db, fx):
    v = programacao_dfe.simular(db, fx["issuer"], "55", fx["dest"].id, programacao_dfe.normalizar("55", _nfe(fx)))
    assert v == Decimal("3") * Decimal("33.33") + Decimal("20.00")
    db.commit()
    assert db.scalar(select(DfeDocument.id)) is None


def test_nfe_programada_vira_documento_autorizado(db, fx):
    r = _regra(db, fx, "55", _nfe(fx), descricao_complementar="Contrato 12")
    assert emission.agendar(db, AGORA)
    job = db.scalar(select(EmissionJob))
    assert job.modelo == "55" and job.status == "pendente" and job.snapshot["dados"]["itens"]

    job = emission.processar_um(db, agora=AGORA)
    assert job.status == "transmitindo" and job.document_id, job.status_motivo
    doc = db.get(DfeDocument, job.document_id)
    assert doc.status == "pendente" and doc.natureza_operacao == "VENDA MENSAL"
    assert "Contrato 12" in doc.info_adicional
    pg = db.scalar(select(Payment).where(Payment.document_id == doc.id))
    assert pg.meio == "01" and pg.valor == Decimal(doc.totais["v_nf"]) == r.valor

    # a fila NFS-e não mexe no job DF-e; a fila DF-e transmite e o job espelha o resultado
    assert emission.recuperar_leases(db, AGORA + dt.timedelta(hours=2)) == 0
    assert emission.resolver_incerto(db, agora=AGORA) is None
    doc = dfe.processar_um(db, fab())
    assert doc.status == "autorizado"
    assert programacao_dfe.sincronizar(db) == 1
    db.refresh(job)
    assert job.status == "autorizado"
    # mesma competência não gera de novo
    assert emission.agendar(db, AGORA + dt.timedelta(days=1)) == []


def test_cancelamento_da_nota_autorizada_espelha_na_emissao(db, fx):
    _regra(db, fx, "55", _nfe(fx))
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, agora=AGORA)
    doc = dfe.processar_um(db, fab())
    assert doc.status == "autorizado"
    programacao_dfe.sincronizar(db)
    db.refresh(job)
    assert job.status == "autorizado"
    # cancelada depois, na tela da nota: a emissão da programação acompanha (antes ficava "Autorizada")
    dfe.solicitar_evento(db, doc, "110111", {"justificativa": "Nota de teste emitida por engano"}, None)
    db.commit()
    assert dfe.processar_evento_um(db, fab()).status == "registrado"
    assert programacao_dfe.sincronizar(db) == 1
    db.refresh(job)
    assert job.status == "cancelado" and job.status_motivo.startswith("NF-e cancelada em "), job.status_motivo
    assert programacao_dfe.sincronizar(db) == 0
    # a competência cancelada não volta a ser gerada sozinha
    assert emission.agendar(db, AGORA + dt.timedelta(hours=1)) == []


def test_nfce_sem_destinatario_e_sem_pagamento(db, fx):
    dados = _nfe(fx) | {"pagamento": {"meio": "90"}}
    _regra(db, fx, "65", dados, customer=False)
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, agora=AGORA)
    assert job.status == "transmitindo", job.status_motivo
    assert db.get(DfeDocument, job.document_id).customer_id is None


def test_cte_programado_a_partir_de_documento_existente(db):
    fx = cenario_fiscal(db, nome="Transportadora")
    base = emitir_tx(db, fx, "57", CTE_DADOS, info="Frete mensal")
    dados = programacao_dfe.modelo_de_documento(base, db)
    assert dados["transporte"]["valor_prestacao"] == "500.00"
    r = _regra(db, fx, "57", dados)
    assert r.valor == Decimal("500.00")
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, agora=AGORA)
    assert job.status == "transmitindo", job.status_motivo
    doc = dfe.processar_um(db, fab_tx())
    assert doc.status == "autorizado" and doc.modelo == "57" and doc.numero == 2
    programacao_dfe.sincronizar(db)
    db.refresh(job)
    assert job.status == "autorizado"


def test_rejeicao_e_bloqueio_espelham_no_job(db, fx):
    _regra(db, fx, "55", _nfe(fx))
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, agora=AGORA)
    doc = dfe.processar_um(db, fab("rejeicao"))
    programacao_dfe.sincronizar(db)
    db.refresh(job)
    assert job.status == programacao_dfe.ESPELHO.get(doc.status, "transmitindo")


def test_validacoes_da_programacao(db, fx):
    with pytest.raises(BloqueioFiscal, match="ao menos um item"):
        programacao_dfe.normalizar("55", {"pagamento": {"meio": "01"}})
    with pytest.raises(BloqueioFiscal, match="forma de pagamento"):
        programacao_dfe.normalizar("55", {"itens": [{"product_id": "x", "quantidade": "1"}]})
    with pytest.raises(BloqueioFiscal, match="documento já emitido"):
        programacao_dfe.normalizar("57", {})
    with pytest.raises(BloqueioFiscal, match="destinatário"):
        programacao_dfe.simular(db, fx["issuer"], "55", None, programacao_dfe.normalizar("55", _nfe(fx)))


def test_travas_de_producao_e_habilitacao(db, fx):
    _regra(db, fx, "55", _nfe(fx))
    fx["issuer"].ambiente = "homologacao"
    db.commit()
    with pytest.raises(BloqueioFiscal, match="habilitação"):
        programacao_dfe.checar_modelo(db, fx["issuer"], "55")
    emission.agendar(db, AGORA)
    job = db.scalar(select(EmissionJob))
    assert job.status == "bloqueado" and "habilitação" in job.status_motivo
    # job bloqueado sem documento pode ser reprocessado; NFS-e-only actions recusam
    with pytest.raises(emission.AcaoInvalida):
        emission.reenviar_mesma_dps(db, job, "admin")
    assert emission.conferir(db, job) == []
    # job de produção com emissor em outro ambiente: bloqueia antes de criar o documento
    job.status, job.status_motivo, job.ambiente = "pendente", None, "producao"
    db.commit()
    job = emission.processar_um(db, agora=AGORA)
    assert job.status == "bloqueado" and "difere" in job.status_motivo
    assert db.scalar(select(DfeDocument.id)) is None

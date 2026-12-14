"""Erro de homologação (sem validade jurídica) pode ser descartado; % aproximado do Simples pela atividade."""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from app.models import Issuer
from app.services.tributos_aproximados import anexo_simples, percentual_simples

from .conftest import criar_cenario


def test_percentual_aproximado_pela_atividade(db):
    assert anexo_simples("4930201") == "III" and percentual_simples("4930201") == Decimal("6.00")
    assert anexo_simples("4321500") == "IV" and anexo_simples("4761001") == "I" and anexo_simples("1091101") == "II"
    cen = criar_cenario(db, "Empresa ME", "11222333000181")
    i = db.get(Issuer, cen["issuer"].id)
    i.op_simples_nacional, i.cnae, i.p_tot_trib_sn = "3", "4930201", None
    db.commit()
    assert db.scalar(select(Issuer.p_tot_trib_sn).where(Issuer.id == i.id)) == Decimal("6.00")
    i.p_tot_trib_sn = Decimal("8.25")  # informado na tela: fica
    db.commit()
    assert db.scalar(select(Issuer.p_tot_trib_sn).where(Issuer.id == i.id)) == Decimal("8.25")


def test_descarta_rejeitada_de_homologacao_mas_nao_de_producao():
    import pytest

    from app.fiscal import dfe
    from app.fiscal.dfe import BloqueioFiscal

    class Doc:
        transmitido_em = "x"
        status, status_motivo = "rejeitado", "297: Rejeicao: Assinatura difere do calculado"

    h = Doc(); h.ambiente = "homologacao"
    dfe.descartar(None, h)
    assert h.status == "descartado" and "homologação" in h.status_motivo
    p = Doc(); p.ambiente = "producao"
    with pytest.raises(BloqueioFiscal):
        dfe.descartar(None, p)

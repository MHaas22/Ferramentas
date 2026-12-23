"""Município que não libera o Emissor Nacional para o regime da empresa (E0039): depois da primeira recusa, as próximas
notas param antes do envio, com o motivo — dados FICTÍCIOS, ambiente simulado."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update

from app.models import EmissionJob, FiscalDocument, Issuer, utcnow
from app.services import emission
from app.services import execucao_painel as ep
from app.services.sefin import Resultado, SimuladorSefin

from .conftest import criar_cenario
from .test_emissao import fabrica
from .test_execucao_painel import EMISSOR, _ctx, _pedido

NOTA = "pd-nf-teste1"
OUTRO = "11444777000161"


def _e0039(db, ambiente, mat):
    s = SimuladorSefin(db)
    s.enviar_dps = lambda xml: Resultado("rejeitado", http_status=400, mensagens=[
        {"Codigo": "E0039", "Descricao": "O município emissor informado na DPS deve estar parametrizado"}])
    return s


def _regime(db, cen, regime="1", municipio="5002704"):
    i = cen["issuer"]
    i.op_simples_nacional, i.municipio_ibge = regime, municipio
    if regime == "1":
        i.reg_ap_trib_sn = i.p_tot_trib_sn = None
        i.p_tot_trib_fed, i.p_tot_trib_est, i.p_tot_trib_mun = Decimal("3.65"), Decimal("0"), Decimal("5")
        cen["service"].aliquota_iss = None
    db.commit()
    return cen


def _novo_na_empresa(db, cen, cnpj, regime="1", municipio="5002704"):
    """Outro emissor da mesma empresa (tenant)."""
    from app.models import Customer, ServiceProfile
    base = cen["issuer"]
    campos = {c.key: getattr(base, c.key) for c in Issuer.__table__.columns if c.key not in ("id", "created_at", "updated_at")}
    i = Issuer(**campos | {"cnpj": cnpj, "razao_social": "EMPRESA B LTDA", "municipio_ibge": municipio})
    db.add(i)
    db.flush()
    for m, k in ((Customer, "customer"), (ServiceProfile, "service")):
        o = cen[k]
        d = {c.key: getattr(o, c.key) for c in m.__table__.columns if c.key not in ("id", "created_at", "updated_at")}
        db.add(m(**d | {"issuer_id": i.id}))
    db.flush()
    novo = {"tenant": cen["tenant"], "issuer": i,
            "service": db.scalar(select(ServiceProfile).where(ServiceProfile.issuer_id == i.id))}
    return _regime(db, novo, regime, municipio)


def _envia(db, f=None):
    return emission.processar_um(db, f or fabrica(), agora=utcnow() + dt.timedelta(seconds=5))


def _docs(db):
    return db.scalar(select(func.count()).select_from(FiscalDocument))


def _recusada(db):
    cen = _regime(db, criar_cenario(db, "Empresa A", EMISSOR))
    ctx = _ctx(db, cen)
    assert ep.processar_pedido(db, ctx, _pedido())[NOTA]["st"] == "emitindo"
    return cen, ctx, _envia(db, _e0039)


def _outra(db, ctx, pid="ex2"):
    r = ep.processar_pedido(db, ctx, _pedido(pid, cnpj=OUTRO, id="pd-nf-b"))["pd-nf-b"]
    return db.get(EmissionJob, r["job"])


def test_a_nota_recusada_para_com_o_motivo_e_pode_ser_descartada(db):
    _, _, j = _recusada(db)
    assert j.status == "bloqueado" and "sistema da prefeitura" in j.status_motivo and "E0039" in j.status_motivo
    assert [p["onde"] for p in emission.conferir(db, j)] == ["prefeitura"]
    emission.reprocessar(db, j)
    assert j.status == "bloqueado"
    emission.descartar(db, j)
    assert j.status == "cancelado"


def test_a_proxima_do_mesmo_municipio_e_regime_nem_sai(db):
    cen, ctx, _ = _recusada(db)
    _novo_na_empresa(db, cen, OUTRO)
    j = _outra(db, ctx)
    assert j.status == "bloqueado" and "fora do Simples Nacional" in j.status_motivo
    assert _envia(db) is None and _docs(db) == 1


@pytest.mark.parametrize("regime,municipio", [("3", "5002704"), ("1", "5003702")])
def test_outro_regime_ou_municipio_continua_emitindo(db, regime, municipio):
    cen, ctx, _ = _recusada(db)
    novo = _novo_na_empresa(db, cen, OUTRO, regime, municipio)
    if regime == "3":
        novo["issuer"].reg_ap_trib_sn, novo["issuer"].p_tot_trib_sn = "1", Decimal("6")
        db.commit()
    j = _outra(db, ctx)
    assert j.status == "pendente", j.status_motivo
    assert _envia(db).status == "autorizado"


def test_aprovar_e_transmitir_tambem_param(db):
    cen, ctx, _ = _recusada(db)
    novo = _novo_na_empresa(db, cen, OUTRO)
    recusa = emission.recusa_do_municipio(db, novo["issuer"], "simulado")
    j = _outra(db, ctx)
    j.status = "aguardando_aprovacao"
    db.commit()
    with pytest.raises(emission.AcaoInvalida, match="sistema da prefeitura"):
        emission.aprovar(db, j, ctx.user.id, "admin")
    j.status, j.next_attempt_at = "pendente", utcnow()  # aprovada antes de a recusa chegar
    db.commit()
    j = _envia(db)
    assert j.status == "bloqueado" and j.status_motivo == recusa and j.document_id is None and _docs(db) == 1


def test_a_recusa_vence_em_30_dias_e_some_quando_uma_nota_e_autorizada(db):
    cen, _, _ = _recusada(db)
    i = cen["issuer"]
    assert emission.recusa_do_municipio(db, i, "simulado")
    assert emission.recusa_do_municipio(db, i, "producao") is None  # recusa de outro ambiente não conta
    db.execute(update(FiscalDocument).values(transmitido_em=utcnow() - dt.timedelta(days=31)))
    assert emission.recusa_do_municipio(db, i, "simulado") is None
    db.execute(update(FiscalDocument).values(transmitido_em=utcnow() - dt.timedelta(days=2)))
    assert emission.recusa_do_municipio(db, i, "simulado")
    d = db.scalar(select(FiscalDocument))
    campos = {c.key: getattr(d, c.key) for c in FiscalDocument.__table__.columns
              if c.key not in ("id", "job_id", "created_at", "updated_at", "id_dps", "numero_dps")}
    db.add(FiscalDocument(**campos | {"status": "autorizado", "autorizado_em": utcnow(), "job_id": d.job_id,
                                      "numero_dps": 99, "id_dps": d.id_dps[:-2] + "99"}))
    db.flush()
    assert emission.recusa_do_municipio(db, i, "simulado") is None


def test_outra_rejeicao_nao_aciona_a_trava(db):
    cen = _regime(db, criar_cenario(db, "Empresa A", EMISSOR))
    ep.processar_pedido(db, _ctx(db, cen), _pedido())
    j = _envia(db, fabrica("rejeitar"))
    assert j.status == "aguardando_aprovacao"
    assert emission.recusa_do_municipio(db, cen["issuer"], "simulado") is None

"""Nota duplicada, indevida ou com valor errado: pedidos simultâneos, programação x painel, desistência, valor
corrigido, números ambíguos, reimportação e competência trocada — dados FICTÍCIOS, ambiente simulado."""
from __future__ import annotations

import datetime as dt
import threading
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.api import conector
from app.api.automacao import Falha, _numero_br, executar_um
from app.db import SessionLocal
from app.deps import Ctx
from app.models import EmissionJob, FiscalDocument, RecurrenceAdjustment, RecurrenceOverride, User, utcnow
from app.services import emission, importer
from app.services import execucao_painel as ep
from app.services.numeros import NumeroAmbiguo, ler_numero, texto_numero

from .conftest import criar_cenario, local
from .test_emissao import fabrica
from .test_execucao_painel import EMISSOR, _comp, _ctx, _pedido, _transmitir

NOTA = "pd-nf-teste1"


def _avulsa(db, cen, status="aguardando_aprovacao", valor="1500.00", ambiente="simulado"):
    comp = dt.date.fromisoformat(_comp() + "-01")
    snap = emission.montar_snapshot(cen["issuer"], cen["customer"], cen["service"], Decimal(valor), comp,
                                    utcnow().date(), None)
    j = EmissionJob(tenant_id=cen["tenant"].id, issuer_id=cen["issuer"].id, customer_id=cen["customer"].id,
                    origem="avulsa", competencia=comp, ambiente=ambiente, status=status, agendado_para=utcnow(),
                    snapshot=snap, valor=Decimal(valor))
    db.add(j)
    db.commit()
    return j


def _jobs(db):
    db.expire_all()
    return list(db.scalars(select(EmissionJob).order_by(EmissionJob.created_at)))


# ------------------------------------------------------------------ painel
@pytest.mark.parametrize("pedidos", [("ex1", "ex1"), ("ex1", "ex2")])
def test_pedidos_simultaneos_emitem_uma_nota_so(db, pedidos):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    uid, tid = _ctx(db, cen).user.id, cen["tenant"].id
    juntos, erros = threading.Barrier(2), []

    def clicar(pid):
        try:
            with SessionLocal() as s:
                c = Ctx(user=s.get(User, uid), session=None, tenant_id=tid, role="admin", ip="x")
                juntos.wait()
                conector._chamar(s, c, "emitir_notas_painel", {"pedido": _pedido(pid)}, 0)
        except Exception as e:  # noqa: BLE001
            erros.append(repr(e))

    ts = [threading.Thread(target=clicar, args=(p,)) for p in pedidos]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not erros
    while _transmitir(db):
        pass
    assert db.scalar(select(func.count()).select_from(FiscalDocument).where(FiscalDocument.status == "autorizado")) == 1


@pytest.mark.parametrize("emitida", [True, False])
def test_programacao_depois_do_painel_espera_aprovacao(db, emitida):
    ctx = _ctx(db, criar_cenario(db, "Empresa A", EMISSOR))
    r = ep.processar_pedido(db, ctx, _pedido(), clique_novo=True)[NOTA]
    if emitida:
        assert _transmitir(db).status == "autorizado"
    hoje = utcnow().astimezone(emission.tz()).date()
    emission.agendar(db, agora=local(hoje.year, hoje.month, 10, 8, 5))
    j = next(x for x in _jobs(db) if x.origem == "recorrente")
    assert j.status == "aguardando_aprovacao" and "SEGUNDA nota" in j.status_motivo
    assert emission.agendar(db, agora=local(hoje.year, hoje.month, 10, 8, 6)) == []  # continua criando uma vez só
    assert str(next(x for x in _jobs(db) if x.origem == "painel").id) == r["job"]


def test_nota_do_painel_descartada_nao_segura_a_programacao(db):
    ctx = _ctx(db, criar_cenario(db, "Empresa A", EMISSOR))
    p = _pedido()
    ep.processar_pedido(db, ctx, p, clique_novo=True)
    ep.desistir_notas(db, ctx, p, [NOTA])
    hoje = utcnow().astimezone(emission.tz()).date()
    emission.agendar(db, agora=local(hoje.year, hoje.month, 10, 8, 5))
    j = next(x for x in _jobs(db) if x.origem == "recorrente")
    assert "SEGUNDA" not in (j.status_motivo or "")


def test_desistir_de_nota_de_outro_caminho_nao_finge_que_descartou(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx, j, p = _ctx(db, cen), _avulsa(db, cen), _pedido()
    ep.processar_pedido(db, ctx, p, clique_novo=True)
    assert ep.consultar_pedido(db, ctx, p)[NOTA]["job"] == str(j.id)
    r = ep.desistir_notas(db, ctx, p, [NOTA])[NOTA]
    assert r["st"] == "aprovacao" and "descarte-a na Central" in r["motivo"]
    db.refresh(j)
    assert j.status == "aguardando_aprovacao"
    # depois de descartada na Central, a desistência vale
    emission.descartar(db, j)
    db.commit()
    assert ep.desistir_notas(db, ctx, p, [NOTA])[NOTA]["st"] == "descartada"


def test_reler_o_pedido_nao_recria_a_avulsa_descartada(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx, j = _ctx(db, cen), _avulsa(db, cen)
    ep.processar_pedido(db, ctx, _pedido("ex1"), clique_novo=True)
    emission.descartar(db, j)
    db.commit()
    assert ep.processar_pedido(db, ctx, _pedido("ex1"))[NOTA]["st"] == "descartada"
    assert ep.processar_pedido(db, ctx, _pedido("ex2"))[NOTA]["st"] == "descartada"
    assert len(_jobs(db)) == 1
    # clique novo do analista: aí sim cria
    assert ep.processar_pedido(db, ctx, _pedido("ex3"), clique_novo=True)[NOTA]["st"] == "emitindo"
    assert len(_jobs(db)) == 2


def test_nota_de_outro_ambiente_nao_conta(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    j = _avulsa(db, cen, ambiente="homologacao")
    assert ep.processar_pedido(db, ctx, _pedido(), clique_novo=True)[NOTA]["job"] != str(j.id)


def test_valor_corrigido_substitui_a_nota_nao_transmitida(db):
    ctx = _ctx(db, criar_cenario(db, "Empresa A", EMISSOR))
    ep.processar_pedido(db, ctx, _pedido("ex1"), clique_novo=True)
    # só reler não troca nada, mas avisa e devolve o valor que está na Central
    r = ep.processar_pedido(db, ctx, _pedido("ex2", valor=2000))[NOTA]
    assert r["valor"] == Decimal("1500.00") and "valor no painel R$ 2.000,00" in r["motivo"]
    r = ep.processar_pedido(db, ctx, _pedido("ex2", valor=2000), clique_novo=True)[NOTA]
    velha, nova = _jobs(db)
    assert velha.status == "cancelado" and nova.valor == Decimal("2000.00") == r["valor"] and r["job"] == str(nova.id)
    assert _transmitir(db).id == nova.id and _transmitir(db) is None


def test_valor_corrigido_nao_mexe_na_nota_em_transmissao(db):
    ctx = _ctx(db, criar_cenario(db, "Empresa A", EMISSOR))
    ep.processar_pedido(db, ctx, _pedido("ex1"), clique_novo=True)
    j = _jobs(db)[0]
    j.status = "transmitindo"
    db.commit()
    r = ep.processar_pedido(db, ctx, _pedido("ex2", valor=2000), clique_novo=True)[NOTA]
    assert len(_jobs(db)) == 1 and r["st"] == "emitindo" and r["valor"] == Decimal("1500.00") and "ATENÇÃO" in r["motivo"]


def test_corrigir_a_segunda_via_mantem_o_aviso(db):
    ctx = _ctx(db, criar_cenario(db, "Empresa A", EMISSOR))
    ep.processar_pedido(db, ctx, _pedido("ex1"), clique_novo=True)
    assert _transmitir(db).status == "autorizado"
    ep.processar_pedido(db, ctx, _pedido("ex2"), clique_novo=True)
    r = ep.processar_pedido(db, ctx, _pedido("ex3", valor=2000), clique_novo=True)[NOTA]
    assert r["st"] == "aprovacao" and "SEGUNDA" in r["motivo"] and r["valor"] == Decimal("2000.00")


# ------------------------------------------------------------------ números
@pytest.mark.parametrize("txt,certo", [("1.500,00", "1500.00"), ("R$ 1.500", "1500"), ("1.500.000", "1500000"),
                                       ("1500.00", "1500.00"), ("0.500", "0.500"), ("1,5", "1.5"), ("12.5", "12.5"),
                                       (1.125, "1.125"), (1500, "1500"), ("abc", None), ("", None)])
def test_ler_numero(txt, certo):
    assert ler_numero(txt) == (Decimal(certo) if certo else None)


def test_numero_ambiguo_e_recusado():
    for t in ("1.500", "12.345", "-1.500"):
        with pytest.raises(NumeroAmbiguo):
            ler_numero(t)
    with pytest.raises(Falha, match="valor: '1.500'"):
        _numero_br("1.500", "valor", [])
    assert ler_numero(texto_numero(Decimal("1.125"))) == Decimal("1.125")


def _salvar(db, ctx, cen, valor):
    return executar_um(db, ctx, "programacao.salvar", {
        "cnpj_emissor": EMISSOR, "id_externo": cen["rule"].external_id, "valor": valor}, aplicar=True)


def test_automacao_recusa_valor_ambiguo_e_volta_ao_valor_original(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx, regra = _ctx(db, cen), cen["rule"]
    r = _salvar(db, ctx, cen, "1.700")
    assert not r["ok"] and "dois jeitos" in r["erro"]
    hoje = utcnow().astimezone(emission.tz()).date()

    def vale():
        db.expire_all()
        return emission.ocorrencias_regra(db, regra, cen["issuer"], hoje.year, hoje.month).valor

    original = vale()
    assert _salvar(db, ctx, cen, "1.700,00")["ok"] and vale() == Decimal("1700.00")
    assert _salvar(db, ctx, cen, str(original))["ok"] and vale() == original
    n = db.scalar(select(func.count()).select_from(RecurrenceAdjustment))
    assert _salvar(db, ctx, cen, str(original))["ok"]  # mesmo valor: nenhum reajuste novo
    assert db.scalar(select(func.count()).select_from(RecurrenceAdjustment)) == n


# ------------------------------------------------------------------ importação e reprocesso
def test_reimportar_nao_reabre_programacao(db, cenario):
    regra, c = cenario["rule"], cenario["customer"]
    cab = ["id_externo", "cnpj_emissor", "cpf_cnpj_tomador", "razao_social", "descricao_servico",
           "codigo_tributacao_nacional", "valor_mensal", "dia_emissao", "data_inicio"]
    linha = [regra.external_id, cenario["issuer"].cnpj, c.documento, c.razao_social, "Honorarios contabeis", "171901",
             "1500,00", "10", "01/01/2026"]

    def importar(situacao, ativo=None):
        regra.status = situacao
        db.commit()
        extra = [] if ativo is None else [ativo]
        r = importer.validar(db, cenario["tenant"].id, cab + ["ativo"] * len(extra), [linha + extra], None, None)
        assert not r["linhas"][0]["erros"], r["linhas"][0]["erros"]
        importer.confirmar(db, cenario["tenant"].id, r["linhas"], None, False)
        db.commit()
        db.refresh(regra)
        return regra.status, r["linhas"][0]["avisos"]

    assert importar("encerrada")[0] == "encerrada"
    st, avisos = importar("encerrada", "SIM")
    assert st == "encerrada" and any("não a reabre" in a for a in avisos)
    assert importar("pausada")[0] == "pausada"
    assert importar("pausada", "SIM")[0] == "ativa"
    assert importar("ativa", "NAO")[0] == "pausada"
    assert importar("ativa")[0] == "ativa"


@pytest.mark.parametrize("ref,comp", [("atual", dt.date(2026, 3, 1)), ("anterior", dt.date(2026, 2, 1))])
def test_reprocessar_usa_o_valor_da_competencia_da_nota(db, cenario, ref, comp):
    """Nota adiada para o mês seguinte: vale a exceção da competência dela, não a do mês em que foi agendada."""
    regra = cenario["rule"]
    regra.competencia_ref = ref
    prox = (comp.replace(day=28) + dt.timedelta(days=5)).replace(day=1)
    for c, v in ((comp, "1111.00"), (prox, "2222.00")):
        db.add(RecurrenceOverride(tenant_id=regra.tenant_id, rule_id=regra.id, competencia=c, valor=Decimal(v)))
    db.commit()
    emission.agendar(db, agora=local(2026, 3, 10, 8, 5))
    j = db.scalar(select(EmissionJob))
    assert j.competencia == comp and j.valor == Decimal("1111.00")
    j.status, j.agendado_para = "bloqueado", local(2026, 4, 1, 8, 0)
    db.commit()
    emission.reprocessar(db, j)
    assert j.valor == Decimal("1111.00") and j.snapshot["valor"] == "1111.00"

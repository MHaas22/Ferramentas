"""Execuções da tela Notas do painel #9_0: a Central emite na hora o que não tem nada a conferir e deixa o resto
pendente de aprovação, com o motivo — dados FICTÍCIOS, ambiente simulado."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select

from app.deps import Ctx
from app.models import EmissionJob, FiscalDocument, ServiceProfile, utcnow
from app.services import emission
from app.services import execucao_painel as ep

from .conftest import criar_cenario, criar_usuario
from .test_emissao import fabrica

EMISSOR = "11222333000181"


def _comp(meses_antes: int = 0) -> str:
    d = utcnow().astimezone(emission.tz()).date().replace(day=1)
    for _ in range(meses_antes):
        d = (d - dt.timedelta(days=1)).replace(day=1)
    return f"{d:%Y-%m}"


def _pedido(pid="exteste1", comp=None, **nota):
    n = {"id": "pd-nf-teste1", "cnpj": EMISSOR, "empresa": "EMPRESA A LTDA", "prestador": "EMPRESA A LTDA",
         "tipo": "servicos", "tomadores": "TOMADOR TESTE (CPF 012.345.678-90)", "valor": 1500,
         "descricao": "CNAE 69.20-6-01 Contabilidade R$ 1.500,00"}
    n.update(nota)
    return {"id": pid, "tela": "notas", "col": "notas", "comp": comp or _comp(), "status": "na-fila",
            "t": utcnow().timestamp() * 1000, "por": "u_teste", "passos": [{"em": "x", "txt": "Na fila do Claude"}],
            "resultado": "Peça ao Claude: processar a fila de automações.", "notas": [n]}


def _ctx(db, cen):
    u = criar_usuario(db, cen["tenant"].id)
    return Ctx(user=u, session=None, tenant_id=cen["tenant"].id, role="admin", ip="127.0.0.1")


def _transmitir(db, falha=None):
    return emission.processar_um(db, fabrica(falha), agora=utcnow() + dt.timedelta(seconds=5))


def _emitir_mes_anterior(db, ctx, valor=1500):
    """Primeira nota do tomador: vai para aprovação; aprovada, é autorizada (vira a referência dos meses seguintes)."""
    r = ep.processar_pedido(db, ctx, _pedido("exant", _comp(1), id="pd-nf-ant", valor=valor))
    j = db.get(EmissionJob, r["pd-nf-ant"]["job"])
    emission.aprovar(db, j, ctx.user.id, "admin")
    db.commit()
    assert _transmitir(db).status == "autorizado"


def test_primeira_nota_do_tomador_vai_para_aprovacao_e_nao_duplica(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    p = _pedido()
    r = ep.processar_pedido(db, ctx, p)["pd-nf-teste1"]
    assert r["st"] == "aprovacao" and "primeira nota deste tomador" in r["motivo"]
    j = db.get(EmissionJob, r["job"])
    assert j.origem == "painel" and j.status == "aguardando_aprovacao" and j.aprovado_por is None
    assert j.snapshot["painel"] == {"pedido": "exteste1", "nota": "pd-nf-teste1", "por": "u_teste"}
    # o mesmo pedido lido de novo (e a mesma nota em outro pedido) não cria outra nota
    ep.processar_pedido(db, ctx, p)
    ep.processar_pedido(db, ctx, _pedido("exteste2"))
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 1
    novo = ep.atualizar_pedido(p, ep.processar_pedido(db, ctx, p))
    assert novo["status"] == "erro" and "1 aguardando aprovação na Central" in novo["resultado"]
    assert any("Central recebeu o pedido" == x["txt"] for x in novo["passos"])
    assert novo["resultados"]["pd-nf-teste1"]["st"] == "aprovacao"


def test_mesma_nota_do_mes_anterior_sai_na_hora_e_volta_com_o_numero(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    _emitir_mes_anterior(db, ctx)
    p = _pedido()
    mud = ep.acompanhar(db, ctx, [p, {"tela": "distribuicao", "status": "na-fila"}])
    assert len(mud) == 1 and mud[0]["status"] == "executando"
    j = db.scalar(select(EmissionJob).where(EmissionJob.competencia == dt.date.fromisoformat(_comp() + "-01")))
    assert j.status == "pendente" and j.aprovado_por == ctx.user.id
    assert _transmitir(db).status == "autorizado"
    mud = ep.acompanhar(db, ctx, mud)
    doc = db.get(FiscalDocument, db.get(EmissionJob, j.id).document_id)
    assert mud[0]["status"] == "executado" and mud[0]["resultados"]["pd-nf-teste1"]["numero"] == doc.numero_nfse
    assert any(f"NFS-e nº {doc.numero_nfse} emitida" in x["txt"] for x in mud[0]["passos"])
    assert ep.acompanhar(db, ctx, mud) == []  # nada mudou: a rotina não grava de novo


def test_valor_diferente_do_mes_anterior_vai_para_aprovacao(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    _emitir_mes_anterior(db, ctx)
    r = ep.processar_pedido(db, ctx, _pedido(valor=1750))["pd-nf-teste1"]
    assert r["st"] == "aprovacao" and "valor diferente da última nota (R$ 1.500,00" in r["motivo"]


def test_rejeicao_da_prefeitura_volta_para_aprovacao_com_o_motivo(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    _emitir_mes_anterior(db, ctx)
    r = ep.processar_pedido(db, ctx, _pedido())["pd-nf-teste1"]
    assert r["st"] == "emitindo"
    j = _transmitir(db, "rejeitar")
    assert j.status == "aguardando_aprovacao" and j.status_motivo.startswith("Rejeitada pela Prefeitura/SEFIN")
    assert j.document_id is None and j.snapshot["painel"]["nota"] == "pd-nf-teste1"
    assert ep.processar_pedido(db, ctx, _pedido())["pd-nf-teste1"]["st"] == "aprovacao"


def test_varios_servicos_sem_indicacao_pede_escolha_e_trocar_servico_libera(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    outro = ServiceProfile(tenant_id=cen["tenant"].id, issuer_id=cen["issuer"].id, nome="Consultoria",
                           descricao="Consultoria empresarial", codigo_trib_nacional="170101",
                           aliquota_iss=Decimal("2.00"), retencoes={}, deducoes={}, ibs_cbs={})
    db.add(outro)
    db.commit()
    r = ep.processar_pedido(db, ctx, _pedido(descricao="sem cnae"))["pd-nf-teste1"]
    j = db.get(EmissionJob, r["job"])
    assert j.status == "bloqueado" and "escolha o serviço" in j.status_motivo
    emission.trocar_servico(db, j, outro.id)
    db.commit()
    assert j.status == "aguardando_aprovacao" and j.snapshot["service"]["id"] == str(outro.id)
    assert j.snapshot["painel"]["nota"] == "pd-nf-teste1"


def test_venda_emissor_desconhecido_e_nota_ja_feita_por_outro_caminho(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    assert ep.processar_pedido(db, ctx, _pedido(tipo="vendas"))["pd-nf-teste1"]["st"] == "pendente"
    r = ep.processar_pedido(db, ctx, _pedido(cnpj="11444777000161"))["pd-nf-teste1"]
    assert r["st"] == "pendente" and "não cadastrado" in r["motivo"]
    # nota avulsa do mesmo emissor e tomador na competência: o painel acompanha essa, não cria outra
    snap = emission.montar_snapshot(cen["issuer"], cen["customer"], cen["service"], Decimal("1500"),
                                    dt.date.fromisoformat(_comp() + "-01"), utcnow().date(), None)
    av = EmissionJob(tenant_id=cen["tenant"].id, issuer_id=cen["issuer"].id, customer_id=cen["customer"].id,
                     origem="avulsa", competencia=dt.date.fromisoformat(_comp() + "-01"), ambiente="simulado",
                     status="rascunho", agendado_para=utcnow(), snapshot=snap, valor=Decimal("1500"))
    db.add(av)
    db.commit()
    r = ep.processar_pedido(db, ctx, _pedido())["pd-nf-teste1"]
    assert r["job"] == str(av.id) and db.scalar(select(func.count()).select_from(EmissionJob)) == 1

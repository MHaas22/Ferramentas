"""Execuções da tela Notas do painel #9_0: a Central emite na hora o que não tem nada a conferir e deixa o resto
pendente de aprovação, com o motivo — dados FICTÍCIOS, ambiente simulado."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select

from app.deps import Ctx
from app.models import EmissionJob, FiscalDocument, ServiceProfile, utcnow
from app.services import audit, emission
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
    """Primeira nota do tomador: sai direto e é autorizada (vira a referência dos meses seguintes)."""
    r = ep.processar_pedido(db, ctx, _pedido("exant", _comp(1), id="pd-nf-ant", valor=valor))
    assert r["pd-nf-ant"]["st"] == "emitindo"
    assert _transmitir(db).status == "autorizado"


def test_primeira_nota_do_tomador_sai_direto_e_nao_duplica(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    p = _pedido()
    r = ep.processar_pedido(db, ctx, p)["pd-nf-teste1"]
    assert r["st"] == "emitindo"
    j = db.get(EmissionJob, r["job"])
    assert j.origem == "painel" and j.status == "pendente" and j.aprovado_por == ctx.user.id
    assert "primeira nota deste tomador" in j.status_motivo
    assert j.snapshot["painel"] == {"pedido": "exteste1", "nota": "pd-nf-teste1", "por": "u_teste"}
    # o mesmo pedido lido de novo (e a mesma nota em outro pedido) não cria outra nota
    ep.processar_pedido(db, ctx, p)
    ep.processar_pedido(db, ctx, _pedido("exteste2"))
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 1
    novo = ep.atualizar_pedido(p, ep.processar_pedido(db, ctx, p))
    assert novo["status"] == "executando" and any("Central recebeu o pedido" == x["txt"] for x in novo["passos"])
    assert novo["resultados"]["pd-nf-teste1"]["st"] == "emitindo"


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


def _nota_do_link(db, cen, comp, valor, status="autorizado"):
    j = EmissionJob(tenant_id=cen["tenant"].id, issuer_id=cen["issuer"].id, customer_id=cen["customer"].id, origem="pedido",
                    competencia=dt.date.fromisoformat(comp + "-01"), ambiente="simulado", status=status,
                    agendado_para=utcnow(), snapshot={"service": {"id": "outro"}, "descricao_extra": "texto do link"},
                    valor=Decimal(valor))
    db.add(j)
    db.commit()
    return j


def test_nota_do_link_nao_substitui_a_mensal_do_painel(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    _emitir_mes_anterior(db, ctx)
    link = _nota_do_link(db, cen, _comp(), 800)
    antes = ep.consultar_pedido(db, ctx, _pedido())["pd-nf-teste1"]
    assert antes["st"] == "pendente" and "não recebeu" in antes["motivo"]  # consultar também não confunde as duas
    r = ep.processar_pedido(db, ctx, _pedido())["pd-nf-teste1"]
    assert r["st"] == "emitindo" and r["job"] != str(link.id)
    j = db.get(EmissionJob, r["job"])
    assert j.origem == "painel" and j.valor == 1500 and j.status == "pendente" and "aviso" not in j.snapshot["painel"]
    db.refresh(link)
    assert link.status == "autorizado" and link.valor == 800


def test_nota_do_link_com_o_mesmo_valor_espera_aprovacao(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    link = _nota_do_link(db, cen, _comp(), 1500, "pendente")
    r = ep.processar_pedido(db, ctx, _pedido())["pd-nf-teste1"]
    assert r["st"] == "aprovacao" and "pedida pelo link" in r["motivo"] and r["job"] != str(link.id)
    ep.processar_pedido(db, ctx, _pedido())  # reler o pedido não cria outra
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 2


def test_nota_do_link_cancelada_ou_do_mes_anterior_nao_conta(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    _emitir_mes_anterior(db, ctx)
    _nota_do_link(db, cen, _comp(1), 800)  # mais recente que a mensal: não vira referência de valor, serviço nem texto
    _nota_do_link(db, cen, _comp(), 1500, "cancelado")
    r = ep.processar_pedido(db, ctx, _pedido())["pd-nf-teste1"]
    assert r["st"] == "emitindo"
    assert db.get(EmissionJob, r["job"]).snapshot.get("descricao_extra") != "texto do link"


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
    assert ep.processar_pedido(db, ctx, _pedido(tipo="maquinas"))["pd-nf-teste1"]["st"] == "pendente"  # venda: test_venda_painel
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


def test_nota_descartada_so_volta_com_clique_novo(db):
    ctx = _ctx(db, criar_cenario(db, "Empresa A", EMISSOR))
    j1 = ep.processar_pedido(db, ctx, _pedido("ex1"), clique_novo=True)["pd-nf-teste1"]["job"]
    emission.descartar(db, db.get(EmissionJob, j1))
    db.commit()
    # o mesmo pedido, ou qualquer pedido só relido pela rotina, não recria
    assert ep.processar_pedido(db, ctx, _pedido("ex1"), clique_novo=True)["pd-nf-teste1"]["st"] == "descartada"
    assert ep.processar_pedido(db, ctx, _pedido("ex2"))["pd-nf-teste1"]["st"] == "descartada"
    ep.acompanhar(db, ctx, [_pedido("ex2")])
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 1
    r = ep.processar_pedido(db, ctx, _pedido("ex2"), clique_novo=True)["pd-nf-teste1"]
    assert r["st"] == "emitindo" and r["job"] != j1
    assert _transmitir(db).status == "autorizado"


def test_ja_emitida_ou_cancelada_pedida_de_novo_espera_aprovacao_manual(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)

    def clicar(pid):
        return ep.processar_pedido(db, ctx, _pedido(pid), clique_novo=True)["pd-nf-teste1"]

    j1 = db.get(EmissionJob, clicar("ex1")["job"])
    assert _transmitir(db).status == "autorizado"
    num = db.get(FiscalDocument, j1.document_id).numero_nfse
    # já emitida: o clique novo cria a segunda, parada na aprovação e com o número da primeira
    r = clicar("ex2")
    j2 = db.get(EmissionJob, r["job"])
    assert r["st"] == "aprovacao" and j2.id != j1.id and j2.status == "aguardando_aprovacao" and not j2.aprovado_por
    assert str(num) in j2.status_motivo and "SEGUNDA" in j2.status_motivo
    assert _transmitir(db) is None  # o worker não envia nada sozinho
    # clicar mais uma vez acompanha a que já espera; o pedido original continua mostrando a nota emitida
    assert clicar("ex3")["job"] == str(j2.id)
    assert ep.consultar_pedido(db, ctx, _pedido("ex1"))["pd-nf-teste1"]["st"] == "emitida"
    # trocar o serviço não apaga o aviso
    emission.trocar_servico(db, j2, cen["service"].id)
    db.commit()
    assert "SEGUNDA" in j2.status_motivo and j2.status == "aguardando_aprovacao"
    j2.status = "bloqueado"
    emission.reprocessar(db, j2)
    db.commit()
    assert "SEGUNDA" in j2.status_motivo and j2.status == "aguardando_aprovacao"
    # descartar a segunda não abre caminho para emitir direto
    emission.descartar(db, j2)
    db.commit()
    assert clicar("ex4")["st"] == "aprovacao"
    j4 = db.scalar(select(EmissionJob).order_by(EmissionJob.created_at.desc()).limit(1))
    emission.descartar(db, j4)
    # cancelada na prefeitura (evento fiscal): também espera aprovação
    j1.status, j1.status_motivo = "cancelado", None
    db.commit()
    r = clicar("ex5")
    assert r["st"] == "aprovacao" and "cancelada na prefeitura" in r["motivo"]
    assert _transmitir(db) is None


def test_cancelada_por_outro_caminho_tambem_espera_aprovacao(db):
    ctx = _ctx(db, criar_cenario(db, "Empresa A", EMISSOR))
    j = db.get(EmissionJob, ep.processar_pedido(db, ctx, _pedido("ex1"))["pd-nf-teste1"]["job"])
    assert _transmitir(db).status == "autorizado"
    j.origem, j.status = "avulsa", "cancelado"
    db.commit()
    r = ep.processar_pedido(db, ctx, _pedido("ex2"), clique_novo=True)["pd-nf-teste1"]
    assert r["st"] == "aprovacao" and "cancelada na prefeitura" in r["motivo"]


def test_desistir_pelo_painel_so_antes_de_transmitir(db):
    ctx = _ctx(db, criar_cenario(db, "Empresa A", EMISSOR))
    p = _pedido("ex1")
    j = db.get(EmissionJob, ep.processar_pedido(db, ctx, p, clique_novo=True)["pd-nf-teste1"]["job"])
    assert ep.desistir_notas(db, ctx, p, ["pd-nf-teste1"])["pd-nf-teste1"]["st"] == "descartada"
    assert _transmitir(db) is None and ep.processar_pedido(db, ctx, p)["pd-nf-teste1"]["st"] == "descartada"
    # pedir de novo, num pedido novo, continua possível; depois de emitida não dá mais para desistir
    p2 = _pedido("ex2")
    r = ep.processar_pedido(db, ctx, p2, clique_novo=True)["pd-nf-teste1"]
    j2 = db.get(EmissionJob, r["job"])
    assert j2.id != j.id
    j2.status = "transmitindo"
    db.commit()
    r = ep.desistir_notas(db, ctx, p2, ["pd-nf-teste1"])["pd-nf-teste1"]
    assert r["st"] == "emitindo" and "não dá mais para desistir" in r["motivo"]
    j2.status = "pendente"
    db.commit()
    assert _transmitir(db).status == "autorizado"
    r = ep.desistir_notas(db, ctx, p2, ["pd-nf-teste1"])["pd-nf-teste1"]
    assert r["st"] == "emitida" and r["numero"] and "cancele a NFS-e na Central" in r["motivo"]


def test_desistir_de_nota_que_ainda_nao_virou_emissao(db):
    """Pedido parado por pendência: a rotina não pode criar a nota depois da desistência."""
    ctx = _ctx(db, criar_cenario(db, "Empresa A", EMISSOR))
    p = _pedido("ex1")
    assert ep.desistir_notas(db, ctx, p, ["pd-nf-teste1"])["pd-nf-teste1"]["st"] == "descartada"
    assert ep.processar_pedido(db, ctx, p, clique_novo=True)["pd-nf-teste1"]["st"] == "descartada"
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 0


FRETE = "CNAE 4930-2/01 - Serviços de frete municipal R$ 1.500,00"


def test_unico_servico_que_o_cnae_nao_confirma_espera_aprovacao(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    r = ep.processar_pedido(db, ctx, _pedido(descricao=FRETE))["pd-nf-teste1"]
    assert r["st"] == "aprovacao" and "CNAE 4930201 do painel não confirma o único serviço" in r["motivo"]
    j = db.get(EmissionJob, r["job"])
    assert j.status == "aguardando_aprovacao" and j.aprovado_por is None and _transmitir(db) is None
    r = ep.processar_pedido(db, ctx, _pedido("exsem", id="pd-nf-sem", descricao="Verificar o valor mensal"))
    assert r["pd-nf-sem"]["st"] == "aprovacao" and "não traz um CNAE" in r["pd-nf-sem"]["motivo"]


def test_unico_servico_de_frete_confirmado_pelo_cnae_sai_direto(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    s = db.scalar(select(ServiceProfile).where(ServiceProfile.issuer_id == cen["issuer"].id))
    s.codigo_trib_nacional = "160201"
    db.commit()
    assert ep.processar_pedido(db, ctx, _pedido(descricao=FRETE))["pd-nf-teste1"]["st"] == "emitindo"


def _anterior(db, ctx):
    """Nota de frete do mês anterior, com serviço que o CNAE não confirma, autorizada."""
    r = ep.processar_pedido(db, ctx, _pedido("exant", _comp(1), id="pd-nf-ant", descricao=FRETE))["pd-nf-ant"]
    j = db.get(EmissionJob, r["job"])
    emission.aprovar(db, j, ctx.user.id, "admin")
    db.commit()
    assert _transmitir(db).status == "autorizado"
    return j


def test_nota_que_saiu_sozinha_sem_conferencia_nao_vira_referencia(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    _anterior(db, ctx)  # sem job.aprovado na auditoria: como as que saíram antes desta regra
    r = ep.processar_pedido(db, ctx, _pedido(descricao=FRETE))["pd-nf-teste1"]
    assert r["st"] == "aprovacao" and "não confirma" in r["motivo"]


def test_servico_aprovado_por_alguem_vale_para_os_meses_seguintes(db):
    cen = criar_cenario(db, "Empresa A", EMISSOR)
    ctx = _ctx(db, cen)
    j = _anterior(db, ctx)
    audit.registrar(db, "job.aprovado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="emission_job",
                    entidade_id=j.id)
    db.commit()
    r = ep.processar_pedido(db, ctx, _pedido(descricao=FRETE))["pd-nf-teste1"]
    assert r["st"] == "emitindo"
    # a que saiu sozinha com o serviço já conferido também serve de referência para a próxima
    assert ep._servico_conferido(db, db.get(EmissionJob, r["job"]))

"""Nota que ficava com a situação errada ou parada para sempre (revisão de 22/12/2026, itens 13 a 27)."""
from __future__ import annotations

import datetime as dt

from decimal import Decimal

import pytest
from lxml import etree
from sqlalchemy import select, text

from app.fiscal import dfe, nfe_xml, sefaz
from app.fiscal.adapters.base import BloqueioFiscal
from app.fiscal.sefaz import NS as NFE, FalhaTransitoriaSefaz, Retorno, SefazSoap, SimuladorSefaz
from app.models import DpsSequence, EmissionJob, FiscalDocument, FiscalEvent, utcnow
from app.models_fiscal import DfeDocument, DistributionCursor, Inutilizacao, IssuerEnablement
from app.services import emission, storage
from app.services import execucao_painel as ep
from app.services import programacao_dfe as prog
from app.services.scheduling import data_emissao
from app.services.sefin import FalhaTransitoria, Resultado, SefinHttp, SimuladorSefin

from .conftest import criar_cenario, criar_usuario, local, login
from .test_dfe import emitir, fx  # noqa: F401  (fixture)
from .test_emissao import fabrica
from .test_execucao_painel import _ctx, _pedido
from .test_programacao_dfe import _nfe, _regra

EMISSOR = "11222333000181"
JUST = {"justificativa": "Erro na emissão: operação não realizada"}


def _autorizada(db, mes=3):
    emission.agendar(db, agora=local(2026, mes, 10, 8, 5))
    j = emission.processar_um(db, fabrica(), agora=local(2026, mes, 10, 8, 6))
    assert j.status == "autorizado", j.status_motivo
    return j, db.get(FiscalDocument, j.document_id)


def _cancelamento(db, doc):
    ev = FiscalEvent(tenant_id=doc.tenant_id, document_id=doc.id, tipo="cancelamento", codigo_evento="101101",
                     codigo_motivo="1", motivo="Erro na emissão da nota")
    db.add(ev)
    db.commit()
    return ev


# ------------------------------------------------------------------ 13: cancelamento da NFS-e
@pytest.mark.parametrize("codigo,corpo,tipo", [
    (504, None, "incerto"), (503, {"erros": []}, "incerto"), (429, None, "incerto"), (302, None, "incerto"),
    (400, {"erros": [{"codigo": "E1"}]}, "rejeitado"), (201, {"eventoXmlGZipB64": "lixo"}, "autorizado")])
def test_evento_so_e_recusado_quando_o_sistema_nacional_recusa(monkeypatch, codigo, corpo, tipo):
    class R:
        status_code, text, headers = codigo, "<html>", {"content-type": "application/json"}

        def json(self):
            if corpo is None:
                raise ValueError
            return corpo
    c = object.__new__(SefinHttp)
    c.base = "x"
    monkeypatch.setattr(SefinHttp, "_req", lambda self, *a, **k: R())
    assert c.registrar_evento("1", b"<x/>").tipo == tipo


def test_cancelamento_sem_resposta_pode_ser_pedido_de_novo_com_o_mesmo_xml(client, db, cenario):
    j, doc = _autorizada(db)
    ev = _cancelamento(db, doc)
    enviados = []

    class Mudo:
        def registrar_evento(self, chave, xml):
            enviados.append(xml)
            return Resultado("incerto")
    t = utcnow()
    for k in range(5):
        emission.processar_evento(db, lambda *a: Mudo(), agora=t + dt.timedelta(minutes=10 * k))
    db.refresh(ev)
    assert ev.status == "resultado_incerto" and len(enviados) == 3
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    r = client.post(f"/api/emissoes/{j.id}/cancelar-nfse", headers=h, json={"codigo_motivo": "1", "motivo": "Erro na emissão da nota"})
    assert r.status_code == 200 and r.json()["id"] == str(ev.id)  # o mesmo pedido, nunca um segundo
    assert client.post(f"/api/emissoes/{j.id}/cancelar-nfse", headers=h,
                       json={"codigo_motivo": "1", "motivo": "Erro na emissão da nota"}).status_code == 409
    emission.processar_evento(db, lambda *a: Mudo())
    assert len(set(enviados)) == 1 and len(enviados) == 4


def test_cancelamento_registrado_sem_a_resposta_chegar_e_confirmado_por_consulta(db, cenario):
    j, doc = _autorizada(db)
    ev = _cancelamento(db, doc)

    class C:
        n = 0

        def registrar_evento(self, chave, xml):
            C.n += 1
            return Resultado("incerto") if C.n == 1 else Resultado("rejeitado", mensagens=[{"codigo": "DUP"}])

        def consultar_evento(self, chave, codigo):
            return b"<evento/>"
    emission.processar_evento(db, lambda *a: C())
    emission.processar_evento(db, lambda *a: C(), agora=utcnow() + dt.timedelta(minutes=10))
    db.expire_all()
    assert db.get(FiscalEvent, ev.id).status == "registrado"
    assert db.get(EmissionJob, j.id).status == "cancelado"


# ------------------------------------------------------------------ 17, 18, 19 e 20: fila da NFS-e
def test_servidor_fora_do_ar_para_de_tentar_e_avisa(db, cenario):
    t = local(2026, 3, 10, 8, 5)
    emission.agendar(db, agora=t)

    class Fora:
        def enviar_dps(self, xml):
            raise FalhaTransitoria("fora do ar")
    esperas = []
    for _ in range(12):
        j = emission.processar_um(db, lambda *a: Fora(), agora=t)
        esperas.append(j.next_attempt_at - t)
        t += dt.timedelta(hours=2)
    assert j.status == "bloqueado" and j.tentativas == 12
    assert esperas[0] < dt.timedelta(minutes=2) and esperas[6] >= dt.timedelta(hours=1)  # espera cada vez maior


def test_homologacao_e_producao_podem_repetir_o_numero_da_dps(db, cenario):
    _, d = _autorizada(db)
    d.ambiente = "homologacao"
    db.scalar(select(DpsSequence)).ambiente = "homologacao"
    db.execute(text("delete from sim_sefin_registros"))  # o simulador é um só; a SEFIN tem um registro por ambiente
    db.commit()
    _, d2 = _autorizada(db, 4)
    assert d2.id_dps == d.id_dps


def test_xml_que_nao_veio_na_hora_e_buscado_depois(db, cenario):
    emission.agendar(db, agora=local(2026, 3, 10, 8, 5))

    class SemXml(SimuladorSefin):
        def enviar_dps(self, xml):
            r = super().enviar_dps(xml)
            r.xml_nfse = r.numero_nfse = None
            return r

        def obter_nfse(self, chave):
            raise ConnectionError("fora do ar")
    j = emission.processar_um(db, lambda s, *a: SemXml(s), agora=local(2026, 3, 10, 8, 6))
    doc = db.get(FiscalDocument, j.document_id)
    assert j.status == "autorizado" and doc.xml_nfse_path is None
    assert emission.buscar_xml_pendente(db, fabrica()) == 0  # ainda não é hora
    assert emission.buscar_xml_pendente(db, fabrica(), agora=utcnow() + dt.timedelta(minutes=20)) == 1
    db.refresh(doc)
    assert doc.numero_nfse and storage.exists(doc.xml_nfse_path) and storage.exists(doc.danfse_path)


def test_erro_inesperado_em_uma_nota_nao_para_as_outras(db, monkeypatch):
    from app import worker
    a, b = criar_cenario(db, "A", EMISSOR), criar_cenario(db, "B", "11444777000161")
    ruim = a["issuer"].id
    original = emission.preparar_documento

    def preparar(s, job, issuer, mat):
        if issuer.id == ruim:
            raise KeyError("campo")
        return original(s, job, issuer, mat)
    monkeypatch.setattr(emission, "preparar_documento", preparar)
    hoje = utcnow().astimezone(emission.tz())
    for c in (a, b):
        db.add(EmissionJob(tenant_id=c["tenant"].id, issuer_id=c["issuer"].id, customer_id=c["customer"].id, origem="avulsa",
                           competencia=hoje.date().replace(day=1), ambiente="simulado", status="pendente",
                           agendado_para=utcnow() - dt.timedelta(minutes=5 if c is a else 1), valor=Decimal("10"),
                           snapshot=emission.montar_snapshot(c["issuer"], c["customer"], c["service"], Decimal("10"),
                                                             hoje.date().replace(day=1), hoje.date(), None)))
    for c in (a, b):
        c["rule"].status = "pausada"
    db.commit()
    out = worker.ciclo()
    db.expire_all()
    st = {j.issuer_id: j for j in db.scalars(select(EmissionJob))}
    assert st[b["issuer"].id].status == "autorizado" and out["processados"] == 2
    assert st[ruim].status == "pendente" and "Erro inesperado" in st[ruim].status_motivo


def test_etapa_com_erro_nao_derruba_o_ciclo(db, cenario, monkeypatch):
    from app import worker
    monkeypatch.setattr(emission, "agendar", lambda *a, **k: 1 / 0)
    assert worker.ciclo()["erros"] == 1


def test_programacao_com_erro_nao_impede_as_outras(db, monkeypatch):
    a, b = criar_cenario(db, "A", EMISSOR), criar_cenario(db, "B", "11444777000161")
    original = emission.montar_snapshot
    monkeypatch.setattr(emission, "montar_snapshot",
                        lambda i, *x, **k: 1 / 0 if i.id == a["issuer"].id else original(i, *x, **k))
    assert len(emission.agendar(db, agora=local(2026, 3, 10, 8, 5))) == 1
    monkeypatch.setattr(emission, "montar_snapshot", original)
    monkeypatch.setattr(emission, "validar_snapshot", lambda *x, **k: ["motivo muito longo " * 60])
    assert len(emission.agendar(db, agora=local(2026, 3, 10, 8, 5))) == 1
    assert db.scalar(select(EmissionJob).where(EmissionJob.issuer_id == a["issuer"].id)).status == "bloqueado"
    assert b


# ------------------------------------------------------------------ 21, 22 e 23
def test_valor_ilegivel_no_pedido_nao_derruba_a_resposta(db):
    cen = criar_cenario(db, "A", EMISSOR)
    p = _pedido(valor="1.500,00")
    assert ep.atualizar_pedido(p, ep.processar_pedido(db, _ctx(db, cen), p))
    assert ep._brl("1.500,00") == "R$ 1.500,00" and ep._brl("a combinar") == "a combinar" and ep._brl("1.500") == "1.500"


def test_antecipar_nao_sai_do_mes():
    assert data_emissao(2026, 8, 1, "antecipar") == dt.date(2026, 8, 3)  # 01/08/2026 é sábado
    assert data_emissao(2027, 1, 1, "antecipar") == dt.date(2027, 1, 4)  # feriado e depois fim de semana
    assert data_emissao(2026, 8, 9, "antecipar") == dt.date(2026, 8, 7)
    assert data_emissao(2026, 10, 31, "postergar") == dt.date(2026, 11, 3)


def test_horario_ja_passado_nao_e_prometido_como_automatico(db, cenario):
    from app.api.automacao import _proximas
    from app.api.automacao_nota import _como_sai
    r, em = cenario["rule"], cenario["issuer"]
    hoje = utcnow().astimezone(emission.tz()).date()
    r.dia, r.hora = hoje.day, dt.time(0, 0)
    db.execute(text("update recurrence_rules set created_at = now() where id = :i"), {"i": r.id})
    db.commit()
    db.refresh(r)
    em.ambiente, r.producao_autorizada = "producao", True
    prox = _proximas(db, r, em)
    assert prox[0]["horario_passou"] and not prox[1]["horario_passou"]
    frase = _como_sai(em, r, prox, {"depende_da_central": []})
    assert "já passou" in frase and "aguardar aprovação" in frase and "emissão automática em" in frase


# ------------------------------------------------------------------ 14, 16 e 17: eventos da NF-e
class _Sefaz(SimuladorSefaz):
    """Simulador com a resposta do evento/inutilização trocada."""
    def __init__(self, db, respostas):
        super().__init__(db)
        self.respostas, self.xmls = respostas, []

    def _r(self, xml, normal):
        self.xmls.append(xml)
        r = self.respostas.pop(0) if self.respostas else None
        if isinstance(r, Exception):
            raise r
        return r or normal(xml)

    def evento(self, xml, nacional=False):
        return self._r(xml, super().evento)

    def inutilizar(self, xml):
        return self._r(xml, super().inutilizar)


def test_cancelar_nfe_de_novo_depois_de_recusado(db, fx):  # noqa: F811
    doc = emitir(db, fx)
    cli = _Sefaz(db, [Retorno("rejeitado", "222", "Protocolo difere")])
    dfe.solicitar_evento(db, doc, "110111", JUST, None)
    db.commit()
    assert dfe.processar_evento_um(db, lambda *a: cli).status == "rejeitado"
    novo = dfe.solicitar_evento(db, doc, "110111", JUST, None)
    db.commit()
    assert novo.n_seq == 1
    assert dfe.processar_evento_um(db, lambda *a: cli).status == "registrado"
    db.refresh(doc)
    assert doc.status == "cancelado"


def test_carta_de_correcao_recusada_nao_pula_a_sequencia(db, fx):  # noqa: F811
    doc = emitir(db, fx)
    d = {"correcao": "Correção do endereço de entrega"}
    dfe.solicitar_evento(db, doc, "110110", d, None).status = "rejeitado"
    db.commit()
    assert dfe.solicitar_evento(db, doc, "110110", d, None).n_seq == 1
    assert dfe.solicitar_evento(db, doc, "110110", d, None).n_seq == 2


def test_evento_sem_resposta_e_reenviado_e_a_duplicidade_confirma(db, fx):  # noqa: F811
    doc = emitir(db, fx)
    cli = _Sefaz(db, [Retorno("incerto"), Retorno("rejeitado", "573", "Duplicidade de Evento")])
    dfe.solicitar_evento(db, doc, "110111", JUST, None)
    db.commit()
    assert dfe.processar_evento_um(db, lambda *a: cli).status == "resultado_incerto"
    assert dfe.processar_evento_um(db, lambda *a: cli) is None  # espera antes de repetir
    assert dfe.processar_evento_um(db, lambda *a: cli, agora=utcnow() + dt.timedelta(minutes=6)).status == "registrado"
    assert cli.xmls[0] == cli.xmls[1]
    db.refresh(doc)
    assert doc.status == "cancelado"


def test_duplicidade_no_primeiro_envio_continua_recusa(db, fx):  # noqa: F811
    doc = emitir(db, fx)
    cli = _Sefaz(db, [Retorno("rejeitado", "573", "Duplicidade de Evento")])
    dfe.solicitar_evento(db, doc, "110111", JUST, None)
    db.commit()
    assert dfe.processar_evento_um(db, lambda *a: cli).status == "rejeitado"


def test_evento_que_esgotou_os_envios_pode_ser_pedido_de_novo(db, fx):  # noqa: F811
    doc = emitir(db, fx)
    ev = dfe.solicitar_evento(db, doc, "110111", JUST, None)
    db.commit()
    t = utcnow()
    for k in range(12):
        dfe.processar_evento_um(db, lambda *a: _Sefaz(db, [Retorno("incerto")]), agora=t + dt.timedelta(hours=k))
    db.refresh(ev)
    assert ev.status == "resultado_incerto" and ev.envios == dfe.EVENTO_ENVIOS
    assert dfe.solicitar_evento(db, doc, "110111", JUST, None).id == ev.id
    db.commit()
    with pytest.raises(BloqueioFiscal, match="Já existe"):
        dfe.solicitar_evento(db, doc, "110111", JUST, None)
    assert dfe.processar_evento_um(db, lambda *a: _Sefaz(db, [])).status == "registrado"


def test_evento_interrompido_ou_com_erro_nao_trava_a_fila(db, fx):  # noqa: F811
    doc = emitir(db, fx)
    ev = dfe.solicitar_evento(db, doc, "110111", JUST, None)
    db.commit()
    cli = _Sefaz(db, [RuntimeError("queda")])
    assert dfe.processar_evento_um(db, lambda *a: cli).status == "resultado_incerto"
    db.refresh(ev)
    ev.status = "pendente"  # processo caiu depois de assinar e antes da resposta
    db.commit()
    assert dfe.processar_evento_um(db, lambda *a: cli).status == "registrado"
    assert cli.xmls[0] == cli.xmls[1]


def test_inutilizacao_sem_resposta_e_reenviada(db, fx):  # noqa: F811
    em = fx["issuer"]
    dfe.solicitar_inutilizacao(db, em.tenant_id, em, "55", "1", 500, 501, "Numeração pulada por engano", None)
    db.commit()
    cli = _Sefaz(db, [Retorno("incerto"), Retorno("rejeitado", "563", "Já existe pedido com a mesma faixa")])
    assert dfe.processar_inutilizacao_um(db, lambda *a: cli).status == "resultado_incerto"
    assert dfe.processar_inutilizacao_um(db, lambda *a: cli, agora=utcnow() + dt.timedelta(minutes=6)).status == "registrado"
    assert db.scalar(select(Inutilizacao)).envios == 2


def test_consulta_de_nfe_sem_certificado_espera_o_novo(db, fx, monkeypatch):  # noqa: F811
    doc = emitir(db, fx, falha="timeout_apos_autorizar")
    assert doc.status == "resultado_incerto"
    original = dfe.material_certificado
    monkeypatch.setattr(dfe, "material_certificado", lambda *a: (_ for _ in ()).throw(ValueError("vencido")))
    t = utcnow() + dt.timedelta(hours=1)
    dfe.resolver_incerto_um(db, agora=t)
    db.refresh(doc)
    assert doc.status == "resultado_incerto" and "certificado" in doc.status_motivo and doc.consultas == 0
    monkeypatch.setattr(dfe, "material_certificado", original)
    assert dfe.resolver_incerto_um(db, agora=t + dt.timedelta(minutes=30)) is None
    assert dfe.resolver_incerto_um(db, agora=t + dt.timedelta(hours=2)).status == "autorizado"


# ------------------------------------------------------------------ 15: resposta da SEFAZ que não decide nada
def _ret(cstat=None, prot=None, raiz="retEnviNFe"):
    x = etree.Element(f"{{{NFE}}}{raiz}", nsmap={None: NFE})
    if cstat:
        etree.SubElement(x, f"{{{NFE}}}cStat").text = cstat
        etree.SubElement(x, f"{{{NFE}}}xMotivo").text = "motivo"
    if prot:
        inf = etree.SubElement(etree.SubElement(x, f"{{{NFE}}}protNFe"), f"{{{NFE}}}infProt")
        etree.SubElement(inf, f"{{{NFE}}}cStat").text = prot
    return x


def _soap(monkeypatch, resposta):
    c = object.__new__(SefazSoap)
    c.ws = c.ws_an = {k: "x" for k in ("NFeAutorizacao4", "NFeConsultaProtocolo4", "NFeRecepcaoEvento4", "RecepcaoEvento4",
                                       "NFeInutilizacao4")}
    c.ambiente, c.uf = "producao", "MS"

    def post(self, *a, **k):
        if isinstance(resposta, Exception):
            raise resposta
        return resposta
    monkeypatch.setattr(SefazSoap, "_post", post)
    return c


XML = f'<NFe xmlns="{NFE}"/>'.encode()


@pytest.mark.parametrize("resposta,tipo", [
    (_ret(), "incerto"), (_ret("999"), "incerto"), (_ret("104"), "incerto"), (_ret("106"), "incerto"),
    (_ret("104", "999"), "incerto"), (_ret("104", "204"), "rejeitado"), (_ret("225"), "rejeitado"),
    (etree.XMLSyntaxError("html", 0, 0, 0), "incerto")])
def test_autorizacao_so_e_rejeitada_com_codigo_de_rejeicao(monkeypatch, resposta, tipo):
    assert _soap(monkeypatch, resposta).autorizar(XML).tipo == tipo


@pytest.mark.parametrize("cstat", ["108", "109", "656"])
def test_sefaz_parada_nao_e_rejeicao(monkeypatch, cstat):
    c = _soap(monkeypatch, _ret(cstat))
    with pytest.raises(FalhaTransitoriaSefaz):
        c.autorizar(XML)
    assert c.consultar("1" * 44).tipo == "erro"
    assert c.evento(b"<evento/>").tipo == "incerto" and c.inutilizar(b"<x/>").tipo == "incerto"
    assert sefaz._ler_ret_autorizacao(_ret(cstat)).tipo == "erro"


def test_transporte_usa_a_cadeia_da_sefaz_e_nao_rejeita_servico_parado(monkeypatch):
    import requests
    from app.fiscal.transporte import sefaz as ts
    from app.fiscal.transporte.xml import NS_CTE
    visto = {}

    class R:
        content = (f'<s:Envelope xmlns:s="{ts.SOAP12}"><s:Body><r><retCTe xmlns="{NS_CTE}"><cStat>108</cStat>'
                   "<xMotivo>Paralisado</xMotivo></retCTe></r></s:Body></s:Envelope>").encode()

        def raise_for_status(self):
            pass
    monkeypatch.setattr(requests, "post", lambda url, **k: visto.update(k) or R())
    monkeypatch.setattr(ts, "_ca_bundle", lambda: "cadeia.pem")
    c = ts.TransporteSoap("57", "MS", "homologacao", b"", b"")
    with pytest.raises(FalhaTransitoriaSefaz):
        c.autorizar(b"<CTe/>")
    assert visto["verify"] == "cadeia.pem" and c.consultar("1" * 44).tipo == "erro"


# ------------------------------------------------------------------ 24: programação de NF-e
def test_nfe_programada_rejeitada_nao_perde_a_competencia(db, fx):  # noqa: F811
    from .test_dfe import fab
    r = _regra(db, fx, "55", _nfe(fx))
    t = local(2026, 3, 10, 8, 5)
    jid = emission.agendar(db, agora=t)[0]
    emission.processar_um(db, agora=t)
    dfe.processar_um(db, fab("rejeitar"), agora=utcnow() + dt.timedelta(minutes=1))
    prog.sincronizar(db)
    db.expire_all()
    job = db.get(EmissionJob, jid)
    antigo = job.document_id
    assert job.status == "rejeitado" and job.rule_id == r.id
    emission.reprocessar(db, job)
    assert job.status == "aguardando_aprovacao" and job.document_id is None
    assert db.get(DfeDocument, antigo).status == "rejeitado"  # fica no histórico


def test_documento_reenviado_depois_do_bloqueio_atualiza_a_emissao(db, fx):  # noqa: F811
    _regra(db, fx, "55", _nfe(fx))
    t = local(2026, 3, 10, 8, 5)
    jid = emission.agendar(db, agora=t)[0]
    emission.processar_um(db, agora=t)
    job = db.get(EmissionJob, jid)
    doc = db.get(DfeDocument, job.document_id)
    job.status = doc.status = "bloqueado"
    doc.transmitido_em = utcnow()
    db.commit()
    with pytest.raises(emission.AcaoInvalida, match="SEFAZ"):
        emission.reprocessar(db, job)
    doc.status = "autorizado"
    db.commit()
    prog.sincronizar(db)
    assert db.get(EmissionJob, jid).status == "autorizado"


# ------------------------------------------------------------------ 25: distribuição
@pytest.mark.parametrize("ret,minutos", [
    (Retorno("registrado", "656", "Consumo indevido", ult_nsu="000000000000000"), 60),
    (Retorno("registrado", "137", ult_nsu="7", max_nsu="7"), 60), (Retorno("erro", xmotivo="timeout"), 14),
    (Retorno("registrado", "138", ult_nsu="9", max_nsu="9"), 60), (Retorno("registrado", "138", ult_nsu="9", max_nsu="50"), 0)])
def test_intervalo_da_distribuicao(db, fx, ret, minutos):  # noqa: F811
    db.add(IssuerEnablement(tenant_id=fx["tenant"].id, issuer_id=fx["issuer"].id, modelo="55", ambiente="simulado"))
    db.commit()
    agora = utcnow()
    dfe.distribuir(db, agora=agora)
    cur = db.scalar(select(DistributionCursor))
    cur.ult_nsu, cur.proxima_consulta = "5", None
    db.commit()

    class C:
        def distribuicao(self, cnpj, nsu):
            return ret
    dfe.distribuir(db, lambda *a: C(), agora=agora)
    db.refresh(cur)
    espera = (cur.proxima_consulta - agora).total_seconds() / 60
    assert minutos < espera <= minutos + 2 and int(cur.ult_nsu) >= 5


# ------------------------------------------------------------------ 27: devolução
def _det(icms: str):
    return etree.fromstring(f'<det xmlns="{NFE}" nItem="1"><imposto><ICMS>{icms}</ICMS></imposto></det>')


ST = "<modBCST>4</modBCST><pMVAST>40.00</pMVAST><vBCST>140.00</vBCST><pICMSST>17.00</pICMSST><vICMSST>6.80</vICMSST>"


@pytest.mark.parametrize("icms", [
    f"<ICMSSN202><orig>0</orig><CSOSN>202</CSOSN>{ST}</ICMSSN202>",
    f"<ICMSSN202><orig>0</orig><CSOSN>203</CSOSN>{ST}</ICMSSN202>",
    f"<ICMSSN201><orig>0</orig><CSOSN>201</CSOSN>{ST}<pCredSN>1.25</pCredSN><vCredICMSSN>1.25</vCredICMSSN></ICMSSN201>",
    "<ICMS51><orig>0</orig><CST>51</CST></ICMS51>",
    "<ICMS51><orig>0</orig><CST>51</CST><modBC>3</modBC><vBC>100.00</vBC></ICMS51>",
    "<ICMS51><orig>0</orig><CST>51</CST><modBC>3</modBC><vBC>100.00</vBC><pICMS>17.00</pICMS><vICMSOp>17.00</vICMSOp>"
    "<pDif>50.00</pDif><vICMSDif>8.50</vICMSDif><vICMS>8.50</vICMS></ICMS51>"])
def test_icms_da_nota_de_origem_volta_igual_na_devolucao(icms):
    from app.fiscal.devolucao import _icms_de
    det = _det(icms)
    x = etree.Element(f"{{{NFE}}}imposto", nsmap={None: NFE})
    nfe_xml._icms(x, {"origem": "0", "icms": _icms_de(det)[0]})

    def campos(e):
        return [(etree.QName(c).localname, c.text if not (c.text or "").replace(".", "").isdigit() else float(c.text))
                for c in e.iter() if not len(c)]
    assert campos(x) == campos(det.find(f".//{{{NFE}}}ICMS"))


def test_mesmo_item_duas_vezes_respeita_o_saldo(db, fx):  # noqa: F811
    from app.fiscal.devolucao import gerar_devolucao, importar_xml
    from app.models_fiscal import ReceivedItem
    from .test_dfe import _nota_do_fornecedor
    em = fx["issuer"]
    rd = importar_xml(db, em.tenant_id, em, _nota_do_fornecedor(db, fx))
    ri = db.scalar(select(ReceivedItem).where(ReceivedItem.received_document_id == rd.id))
    tudo = {"received_item_id": ri.id, "quantidade": str(ri.quantidade)}
    with pytest.raises(BloqueioFiscal, match="excede o saldo"):
        gerar_devolucao(db, em.tenant_id, None, rd, [tudo, dict(tudo)], "5202")



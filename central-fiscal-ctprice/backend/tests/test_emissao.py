"""Agendador, fila, estados, idempotência, ambiente, certificado, cancelamento e e-mail."""
import datetime as dt
import threading
from decimal import Decimal

import pytest
from lxml import etree
from sqlalchemy import func, select, text

from app.db import SessionLocal
from app.models import (
    Certificate, EmailJob, EmissionJob, FiscalDocument, FiscalEvent, RecurrenceAdjustment, RecurrenceOverride,
    SimulatedSefinRecord, utcnow,
)
from app.security import encrypt
from app.services import email as email_svc
from app.services import emission, storage
from app.services.certs import gerar_pfx_teste, material_simulacao, verificar_assinatura
from app.services.sefin import SimuladorSefin

from .conftest import criar_cenario, local

AGORA = local(2027, 3, 10, 9, 0)  # 10/03/2027 09:00 em Campo Grande (regra: dia 10 às 08:00)


def fabrica(falha=None, consulta=None):
    def f(db, ambiente, mat):
        s = SimuladorSefin(db, falha=falha)
        if consulta:
            s.consultar_dps = consulta
        return s
    return f


def _jobs(db):
    return db.scalars(select(EmissionJob)).all()


# ------------------------------------------------------------------ agendamento
def test_agenda_e_autoriza_no_simulador(db, cenario):
    assert emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    assert job.status == "autorizado"
    doc = db.get(FiscalDocument, job.document_id)
    assert doc.numero_dps == 1 and doc.chave_acesso and doc.competencia == dt.date(2027, 3, 1)
    assert doc.valor_servico == Decimal("1500.00")
    # XML assinado é imutável e confere com o hash
    xml = storage.read(doc.xml_dps_path)
    assert storage.sha256(xml) == doc.xml_dps_sha256
    verificar_assinatura(etree.fromstring(xml), material_simulacao(storage.root()).cert_pem)
    assert b"<tpAmb>2</tpAmb>" in xml  # nunca tpAmb=1 fora de produção


def test_nao_agenda_antes_do_horario(db, cenario):
    assert emission.agendar(db, local(2027, 3, 10, 7, 59)) == []
    assert emission.agendar(db, local(2027, 3, 10, 8, 0))


def test_agendador_idempotente_e_sem_meses_anteriores(db, cenario):
    emission.agendar(db, AGORA)
    emission.agendar(db, AGORA)
    emission.agendar(db, AGORA + dt.timedelta(days=5))
    jobs = _jobs(db)
    assert len(jobs) == 1 and jobs[0].competencia == dt.date(2027, 3, 1)  # jan/fev de 2027 não foram criados


def test_pausa_nao_gera_job(db, cenario):
    cenario["rule"].status = "pausada"
    db.commit()
    assert emission.agendar(db, AGORA) == []


def test_excecao_mensal_altera_so_uma_competencia(db, cenario):
    r = cenario["rule"]
    db.add(RecurrenceOverride(tenant_id=r.tenant_id, rule_id=r.id, competencia=dt.date(2027, 3, 1),
                              valor=Decimal("99.90"), descricao="Ajuste de março"))
    db.add(RecurrenceOverride(tenant_id=r.tenant_id, rule_id=r.id, competencia=dt.date(2027, 4, 1), pular=True))
    db.commit()
    emission.agendar(db, AGORA)
    emission.agendar(db, local(2027, 4, 10, 9))
    emission.agendar(db, local(2027, 5, 10, 9))
    jobs = sorted(_jobs(db), key=lambda j: j.competencia)
    assert [j.competencia.month for j in jobs] == [3, 5]  # abril pulado
    assert jobs[0].valor == Decimal("99.90") and "Ajuste de março" in jobs[0].snapshot["descricao"]
    assert jobs[1].valor == Decimal("1500.00")
    db.refresh(r)
    assert r.valor == Decimal("1500.00")  # contrato inalterado


def test_reajuste_aplicado_no_snapshot(db, cenario):
    r = cenario["rule"]
    db.add(RecurrenceAdjustment(tenant_id=r.tenant_id, rule_id=r.id, vigente_desde=dt.date(2027, 3, 1), valor=Decimal("1650.00")))
    db.commit()
    emission.agendar(db, AGORA)
    assert _jobs(db)[0].snapshot["valor"] == "1650.00"


def test_dia_31_em_fevereiro_agenda_no_ultimo_dia(db):
    criar_cenario(db, "B", "11444777000161", dia=31)
    assert emission.agendar(db, local(2027, 2, 27, 23)) == []
    assert emission.agendar(db, local(2027, 2, 28, 8, 1))


def test_competencia_anterior_em_janeiro(db):
    criar_cenario(db, "B", "11444777000161", competencia_ref="anterior", dia=5)
    emission.agendar(db, local(2027, 1, 5, 9))
    j = _jobs(db)[0]
    assert j.competencia == dt.date(2026, 12, 1) and j.snapshot["dcompet"] == "2026-12-31"


def test_atraso_exige_aprovacao(db, cenario):
    emission.agendar(db, local(2027, 3, 25, 9))  # 15 dias depois (servidor parado)
    j = _jobs(db)[0]
    assert j.atrasado and j.status == "aguardando_aprovacao"
    assert emission.processar_um(db, fabrica(), agora=local(2027, 3, 25, 9)) is None


def test_modo_aprovacao(db):
    c = criar_cenario(db, "B", "11444777000161", modo="aprovacao")
    emission.agendar(db, AGORA)
    j = _jobs(db)[0]
    assert j.status == "aguardando_aprovacao"
    from .conftest import criar_usuario
    u = criar_usuario(db, c["tenant"].id, role="fiscal")
    emission.aprovar(db, j, u.id, "fiscal")
    db.commit()
    assert emission.processar_um(db, fabrica(), agora=AGORA).status == "autorizado"


def test_cadastro_incompleto_bloqueia(db, cenario):
    cenario["service"].codigo_trib_nacional = None
    db.commit()
    emission.agendar(db, AGORA)
    j = _jobs(db)[0]
    assert j.status == "bloqueado" and "cTribNac" in j.status_motivo


# ------------------------------------------------------------------ concorrência
def test_regras_concorrentes_agendadores_paralelos_criam_um_job(db, cenario):
    erros = []

    def rodar():
        s = SessionLocal()
        try:
            emission.agendar(s, AGORA)
        except Exception as e:  # pragma: no cover
            erros.append(e)
        finally:
            s.close()

    ts = [threading.Thread(target=rodar) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not erros
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 1


def test_workers_paralelos_numeracao_sem_duplicidade(db):
    base = criar_cenario(db, "B", "11444777000161")
    for n in range(2, 9):  # 8 programações do mesmo emissor
        db.execute(text("""insert into recurrence_rules (id, tenant_id, issuer_id, customer_id, service_profile_id,
            external_id, valor, dia, hora, competencia_ref, data_inicio, status, modo, politica_dia_nao_util,
            politica_atraso, producao_autorizada, enviar_email, created_at, updated_at)
            values (gen_random_uuid(), :t, :i, :c, :s, :e, 100, 10, '08:00', 'atual', '2026-01-01', 'ativa',
            'automatico', 'emitir', 'aprovacao', false, false, '2025-01-01', now())"""),
                   {"t": base["tenant"].id, "i": base["issuer"].id, "c": base["customer"].id, "s": base["service"].id,
                    "e": f"R{n}"})
    db.commit()
    emission.agendar(db, AGORA)

    def worker():
        s = SessionLocal()
        try:
            while emission.processar_um(s, fabrica(), worker=f"w{threading.get_ident()}", agora=AGORA):
                pass
        finally:
            s.close()

    ts = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    nums = sorted(int(n) for n in db.scalars(select(FiscalDocument.numero_dps)))
    assert nums == list(range(1, 9))
    assert all(j.status == "autorizado" for j in _jobs(db))


# ------------------------------------------------------------------ falhas e reinício
def test_timeout_apos_autorizacao_consulta_e_nao_duplica(db, cenario):
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica("timeout_apos_autorizar"), agora=AGORA)
    assert j.status == "resultado_incerto"
    doc = db.get(FiscalDocument, j.document_id)
    numero, ident = doc.numero_dps, doc.id_dps
    # nada é reenviado como 'pendente'
    assert emission.processar_um(db, fabrica(), agora=AGORA + dt.timedelta(minutes=5)) is None
    j = emission.resolver_incerto(db, fabrica(), agora=AGORA + dt.timedelta(minutes=5))
    assert j.status == "autorizado"
    doc = db.get(FiscalDocument, j.document_id)
    assert doc.numero_dps == numero and doc.id_dps == ident and doc.chave_acesso
    assert db.scalar(select(func.count()).select_from(SimulatedSefinRecord)) == 1
    assert db.scalar(select(func.count()).select_from(FiscalDocument)) == 1


def test_incerto_sem_certeza_bloqueia_para_revisao(db, cenario):
    from app.services.sefin import Consulta
    emission.agendar(db, AGORA)
    # timeout sem que o servidor tenha registrado → consulta nunca encontra
    j = emission.processar_um(db, fabrica("timeout_apos_autorizar"), agora=AGORA)
    db.execute(text("delete from sim_sefin_registros"))
    db.commit()
    t = AGORA
    for _ in range(3):
        t += dt.timedelta(minutes=10)
        j = emission.resolver_incerto(db, fabrica(consulta=lambda _id: Consulta("erro", detalhe="503")), agora=t)
    assert j.status == "bloqueado" and "Revisão manual" in j.status_motivo
    # reenvio manual reutiliza a MESMA DPS (sem novo número)
    doc_id = j.document_id
    emission.reenviar_mesma_dps(db, j, "admin")
    db.commit()
    j = emission.processar_um(db, fabrica(), agora=t)
    assert j.status == "autorizado" and j.document_id == doc_id
    assert db.scalar(select(func.max(FiscalDocument.numero_dps))) == 1


def test_reinicio_durante_transmissao_recupera_sem_duplicar(db, cenario):
    emission.agendar(db, AGORA)
    # simula queda: job 'transmitindo', documento já transmitido, lease vencido
    j = emission.processar_um(db, fabrica("timeout_apos_autorizar"), agora=AGORA)
    db.execute(text("update emission_jobs set status='transmitindo', lease_until = now() - interval '1 hour'"))
    db.commit()
    assert emission.recuperar_leases(db, AGORA + dt.timedelta(hours=1)) == 1
    db.refresh(j)
    assert j.status == "resultado_incerto"
    j = emission.resolver_incerto(db, fabrica(), agora=AGORA + dt.timedelta(hours=2))
    assert j.status == "autorizado"
    # novo ciclo do agendador após reinício não cria outro job
    emission.agendar(db, AGORA + dt.timedelta(hours=2))
    assert db.scalar(select(func.count()).select_from(EmissionJob)) == 1


def test_queda_antes_do_envio_volta_para_pendente(db, cenario):
    emission.agendar(db, AGORA)
    db.execute(text("update emission_jobs set status='transmitindo', lease_until = now() - interval '1 hour'"))
    db.commit()
    emission.recuperar_leases(db)
    assert _jobs(db)[0].status == "pendente"


def test_falha_transitoria_retry_com_mesmo_numero(db, cenario):
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica("indisponivel"), agora=AGORA)
    assert j.status == "pendente" and j.next_attempt_at > AGORA
    doc_id = j.document_id
    j = emission.processar_um(db, fabrica(), agora=j.next_attempt_at + dt.timedelta(seconds=1))
    assert j.status == "autorizado" and j.document_id == doc_id


def test_rejeicao_nao_e_reenviada(db, cenario):
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica("rejeitar"), agora=AGORA)
    assert j.status == "rejeitado" and "SIM-REJ" in j.status_motivo
    assert emission.processar_um(db, fabrica(), agora=AGORA + dt.timedelta(days=1)) is None


def test_rejeitada_pode_ser_reprocessada_com_cadastro_corrigido(db, cenario):
    """Rejeição definitiva da SEFIN (ex.: E0313 em 28/11/2026): a nota volta para aprovação com o cadastro atual,
    a DPS rejeitada fica guardada como histórico e a nova DPS recebe o próximo número."""
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica("rejeitar"), agora=AGORA)
    rejeitado = db.get(FiscalDocument, j.document_id)
    assert j.status == "rejeitado" and rejeitado.transmitido_em is not None
    cenario["service"].descricao = "Descrição corrigida após a rejeição"
    db.commit()
    emission.reprocessar(db, j)
    assert j.status == "aguardando_aprovacao" and j.document_id is None
    assert j.snapshot["descricao"].startswith("Descrição corrigida")
    emission.aprovar(db, j, None, "admin")
    db.commit()
    j = emission.processar_um(db, fabrica(), agora=AGORA + dt.timedelta(minutes=5))
    novo = db.get(FiscalDocument, j.document_id)
    assert j.status == "autorizado" and novo.id != rejeitado.id
    assert int(novo.numero_dps) == int(rejeitado.numero_dps) + 1
    db.refresh(rejeitado)
    assert rejeitado.status == "rejeitado"  # histórico preservado


def test_rejeitada_pode_ser_descartada(db, cenario):
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica("rejeitar"), agora=AGORA)
    emission.descartar(db, j)
    assert j.status == "cancelado"
    assert db.get(FiscalDocument, j.document_id).status == "rejeitado"


def test_transmitida_sem_rejeicao_nao_pode_ser_descartada(db, cenario):
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica("timeout_apos_autorizar"), agora=AGORA)
    assert j.status == "resultado_incerto"
    with pytest.raises(emission.AcaoInvalida):
        emission.descartar(db, j)
    with pytest.raises(emission.AcaoInvalida):
        emission.reprocessar(db, j)


def _bloqueada_por_cadastro(db, cenario):
    """Nota avulsa bloqueada (como a DPS barrada no XSD em 28/11/2026)."""
    from app.models import EmissionJob
    snap = emission.montar_snapshot(cenario["issuer"], cenario["customer"], cenario["service"], Decimal("100"),
                                    dt.date(2027, 3, 1), dt.date(2027, 3, 10), None)
    j = EmissionJob(tenant_id=cenario["tenant"].id, issuer_id=cenario["issuer"].id, customer_id=cenario["customer"].id,
                    origem="avulsa", competencia=dt.date(2027, 3, 1), ambiente="simulado", status="bloqueado",
                    status_motivo="DPS inválida", agendado_para=AGORA, snapshot=snap, valor=Decimal("100"))
    db.add(j)
    db.commit()
    return j


def test_reprocessar_aplica_correcoes_seguras_e_libera(db, cenario):
    sv = cenario["service"]
    sv.codigo_trib_nacional, sv.nbs, sv.codigo_trib_municipal = "010801", "113022100", "000"
    db.commit()
    j = _bloqueada_por_cadastro(db, cenario)
    r = emission.reprocessar(db, j)
    assert j.status == "aguardando_aprovacao" and r["pendencias"] == []
    assert sv.nbs == "115023000" and sv.codigo_trib_municipal is None and len(r["correcoes"]) == 2
    assert j.snapshot["service"]["nbs"] == "115023000"


def test_reprocessar_mei_retira_codigo_municipal(db, cenario):
    cenario["issuer"].op_simples_nacional = "2"
    cenario["service"].codigo_trib_municipal = "17"
    db.commit()
    j = _bloqueada_por_cadastro(db, cenario)
    r = emission.reprocessar(db, j)
    assert cenario["service"].codigo_trib_municipal is None and "E0313" in r["correcoes"][0]
    assert j.status == "aguardando_aprovacao"


def test_reprocessar_com_pendencia_diz_onde_corrigir_e_nao_completa_com_zero(db, cenario):
    cenario["service"].codigo_trib_municipal = "17"   # 3 NBS possíveis e sem lista do ADN: nada a adivinhar
    cenario["customer"].razao_social = ""
    db.commit()
    j = _bloqueada_por_cadastro(db, cenario)
    r = emission.reprocessar(db, j)
    assert j.status == "bloqueado" and "Corrija e reprocesse" in j.status_motivo
    assert cenario["service"].codigo_trib_municipal == "17" and r["correcoes"] == []
    onde = {p["onde"]: p for p in r["pendencias"]}
    assert onde["servico"]["id"] == str(cenario["service"].id) and "3 dígitos" in onde["servico"]["mensagem"]
    assert onde["tomador"]["id"] == str(cenario["customer"].id) and "Tomadores" in onde["tomador"]["onde_rotulo"]
    cenario["service"].codigo_trib_municipal = "017"   # o usuário corrige e reprocessa de novo
    cenario["customer"].razao_social = "Cliente Corrigido"
    db.commit()
    assert emission.reprocessar(db, j)["pendencias"] == [] and j.status == "aguardando_aprovacao"


def test_hash_alterado_bloqueia(db, cenario):
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica("indisponivel"), agora=AGORA)
    doc = db.get(FiscalDocument, j.document_id)
    p = storage._safe(doc.xml_dps_path)
    p.chmod(0o600)
    p.write_bytes(p.read_bytes().replace(b"1500.00", b"9500.00"))
    j = emission.processar_um(db, fabrica(), agora=j.next_attempt_at + dt.timedelta(seconds=1))
    assert j.status == "bloqueado" and "Hash" in j.status_motivo


# ------------------------------------------------------------------ certificado / ambiente / produção
def test_certificado_vencido_bloqueia(db, monkeypatch, cenario):
    import os
    i = cenario["issuer"]
    pfx = gerar_pfx_teste(i.cnpj, "teste123", dias=30, inicio=dt.datetime(2025, 1, 1, tzinfo=dt.timezone.utc))
    from app.services.certs import carregar_pfx
    info = carregar_pfx(pfx, "teste123").info
    db.add(Certificate(tenant_id=i.tenant_id, issuer_id=i.id, pfx_enc=encrypt(pfx), senha_enc=encrypt(b"teste123"),
                       subject=info.subject, cnpj_titular=info.cnpj, not_before=info.not_before, not_after=info.not_after,
                       fingerprint_sha256=info.fingerprint))
    i.ambiente, i.emissao_api_confirmada = "homologacao", True
    db.commit()
    # XSD presente e homologação habilitada: o único impedimento deve ser o certificado
    xsd = os.path.join(os.environ["XSD_DIR"], "DPS_v1.01.xsd")
    open(xsd, "w").write('<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>')
    monkeypatch.setenv("NFSE_HOMOLOGACAO_HABILITADA", "true")
    from app.config import get_settings
    get_settings.cache_clear()
    try:
        emission.agendar(db, AGORA)
        j = emission.processar_um(db, fabrica(), agora=AGORA)
        assert j.status == "bloqueado" and "vencido" in j.status_motivo.lower()
        assert j.document_id is None  # nenhum número consumido
    finally:
        os.remove(xsd)
        monkeypatch.setenv("NFSE_HOMOLOGACAO_HABILITADA", "false")
        get_settings.cache_clear()


def test_ambiente_incorreto_bloqueia(db, cenario):
    emission.agendar(db, AGORA)
    cenario["issuer"].ambiente = "homologacao"  # mudou depois de o job ser criado
    db.commit()
    j = emission.processar_um(db, fabrica(), agora=AGORA)
    assert j.status == "bloqueado" and "difere" in j.status_motivo


def test_homologacao_bloqueada_por_padrao(db, cenario):
    cenario["issuer"].ambiente = "homologacao"
    cenario["issuer"].emissao_api_confirmada = True
    db.commit()
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica(), agora=AGORA)
    assert j.status == "bloqueado"
    assert "XSD" in j.status_motivo or "Homologação desabilitada" in j.status_motivo


def test_bloqueio_de_producao(db, cenario):
    i, r = cenario["issuer"], cenario["rule"]
    # o banco recusa ambiente 'producao' sem autorização
    i.ambiente = "producao"
    with pytest.raises(Exception):
        db.commit()
    db.rollback()
    # mesmo autorizado no emissor e na regra, o servidor bloqueia sem NFSE_PRODUCAO_HABILITADA
    i = db.get(type(i), i.id)
    i.producao_autorizada, i.ambiente, i.emissao_api_confirmada = True, "producao", True
    r = db.get(type(r), r.id)
    r.producao_autorizada = True
    db.commit()
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica(), agora=AGORA)
    assert j.status == "bloqueado"
    assert db.scalar(select(func.count()).select_from(FiscalDocument)) == 0


def test_producao_sem_autorizacao_da_programacao(db, cenario):
    i = cenario["issuer"]
    i.producao_autorizada, i.ambiente = True, "producao"
    db.commit()
    emission.agendar(db, AGORA)
    j = _jobs(db)[0]
    assert j.status == "bloqueado" and "não autorizada" in j.status_motivo


# ------------------------------------------------------------------ cancelamento e e-mail
def _autorizado(db):
    emission.agendar(db, AGORA)
    return emission.processar_um(db, fabrica(), agora=AGORA)


def test_cancelamento_por_evento(db, cenario):
    j = _autorizado(db)
    with pytest.raises(emission.AcaoInvalida):
        emission.descartar(db, j)  # descarte local não substitui cancelamento fiscal
    db.add(FiscalEvent(tenant_id=j.tenant_id, document_id=j.document_id, tipo="cancelamento",
                       codigo_motivo="1", motivo="Erro na emissão do documento de teste"))
    db.commit()
    ev = emission.processar_evento(db, fabrica())
    assert ev.status == "registrado"
    doc = db.get(FiscalDocument, j.document_id)
    assert doc.status == "cancelado" and doc.cancelado_em and storage.exists(ev.xml_pedido_path)
    assert db.get(EmissionJob, j.id).status == "cancelado"
    # documento continua existindo (cancelamento ≠ exclusão)
    assert db.scalar(select(func.count()).select_from(FiscalDocument)) == 1


class TransporteFake:
    def __init__(self):
        self.enviados = []

    def enviar(self, msg):
        self.enviados.append(msg)


def test_email_somente_apos_autorizacao_e_sem_duplicidade(db, cenario):
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica("rejeitar"), agora=AGORA)
    assert db.scalar(select(func.count()).select_from(EmailJob)) == 0  # rejeitada: sem e-mail


def test_autorizacao_nao_envia_email_sozinha(db, cenario):
    """Michael (28/11/2026): o e-mail ao tomador só sai quando ele clicar em Enviar por e-mail."""
    _autorizado(db)
    assert db.scalar(select(func.count()).select_from(EmailJob)) == 0


def test_email_sem_smtp_fica_na_fila_sem_gastar_tentativa(db, cenario, monkeypatch):
    j = _autorizado(db)
    emission.enfileirar_email(db, db.get(FiscalDocument, j.document_id), j.snapshot["customer"])
    db.commit()
    monkeypatch.setattr(email_svc, "get_settings", lambda: type("S", (), {"smtp_host": ""})())
    ej = email_svc.processar_um(db)
    assert ej.status == "pendente" and ej.tentativas == 0 and "SMTP não configurado" in ej.ultimo_erro


def test_email_em_producao_anexa_danfse_gerado_e_link_da_consulta_publica(db, cenario):
    j = _autorizado(db)
    doc = db.get(FiscalDocument, j.document_id)
    doc.ambiente = "producao"
    emission.enfileirar_email(db, doc, j.snapshot["customer"], envio="1")
    db.commit()
    t = TransporteFake()
    ej = email_svc.processar_um(db, t)
    assert ej.status == "enviado" and ej.tentativas == 1
    msg = t.enviados[0]
    nomes = [p.get_filename() for p in msg.iter_attachments()]
    assert any(n.endswith(".xml") for n in nomes) and any(n.startswith("DANFSe-") for n in nomes)
    corpo = msg.get_body(("plain",)).get_content()
    assert f"https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave={doc.chave_acesso}" in corpo


def test_email_sem_xml_da_nfse_sai_so_com_o_link(db, cenario):
    j = _autorizado(db)
    doc = db.get(FiscalDocument, j.document_id)
    doc.ambiente, doc.xml_nfse_path, doc.danfse_path = "producao", None, None
    emission.enfileirar_email(db, doc, j.snapshot["customer"], envio="1")
    db.commit()
    t = TransporteFake()
    assert email_svc.processar_um(db, t).status == "enviado"
    assert not any(p.get_filename().endswith(".pdf") for p in t.enviados[0].iter_attachments())


def test_email_interrompido_nao_reenvia_automaticamente(db, cenario):
    j = _autorizado(db)
    emission.enfileirar_email(db, db.get(FiscalDocument, j.document_id), j.snapshot["customer"])
    db.commit()
    db.execute(text("update email_jobs set status='enviando', lease_until = now() - interval '1 hour'"))
    db.commit()
    t = TransporteFake()
    email_svc.processar_um(db, t)
    assert t.enviados == []
    assert db.scalar(select(EmailJob.status)) == "falhou"


def test_im_do_prestador_so_vai_na_dps_quando_o_emissor_marca(db, cenario):
    """E0120 (produção, 28/11/2026): IM sem informações complementares no CNC NFS-e é rejeitada."""
    from .test_xsd_referencia import _dps_direto, assert_valido
    ns = "{http://www.sped.fazenda.gov.br/nfse}"
    cenario["issuer"].inscricao_municipal = "123456"
    db.commit()
    el = _dps_direto(cenario, "v101")
    assert el.find(f".//{ns}prest/{ns}IM") is None
    assert_valido(el, "nfse-producao/DPS_v1.01.xsd")
    cenario["issuer"].enviar_im_prestador = True
    db.commit()
    assert _dps_direto(cenario, "v101").find(f".//{ns}prest/{ns}IM").text == "123456"


def test_reprocessar_rejeitada_por_e0120_desliga_envio_da_im(db, cenario):
    cenario["issuer"].inscricao_municipal, cenario["issuer"].enviar_im_prestador = "123456", True
    db.commit()
    emission.agendar(db, AGORA)
    j = emission.processar_um(db, fabrica("rejeitar"), agora=AGORA)
    j.status_motivo = "E0120: IM do prestador não deve ser informado"
    db.commit()
    r = emission.reprocessar(db, j)
    assert cenario["issuer"].enviar_im_prestador is False and "E0120" in r["correcoes"][0]
    assert j.status == "aguardando_aprovacao" and j.snapshot["issuer"]["enviar_im_prestador"] is False


def test_cancelamento_incerto_reenvia_o_mesmo_pedido_e_para_em_3(db, cenario):
    """Rede caiu no envio do evento: reenvia o MESMO pedido assinado depois de 5 min, no máximo 3 envios."""
    j = _autorizado(db)
    db.add(FiscalEvent(tenant_id=j.tenant_id, document_id=j.document_id, tipo="cancelamento",
                       codigo_motivo="1", motivo="Erro na emissão do documento de teste"))
    db.commit()
    enviados = []

    class Cai(SimuladorSefin):
        def registrar_evento(self, chave, xml):
            enviados.append(xml)
            raise ConnectionError("conexão interrompida")

    def f(db_, amb, mat):
        return Cai(db_)
    ev = emission.processar_evento(db, f)
    assert ev.status == "resultado_incerto" and ev.resposta["envios"] == 1
    assert emission.processar_evento(db, f) is None  # espera 5 minutos
    t = utcnow() + dt.timedelta(minutes=6)
    assert emission.processar_evento(db, f, agora=t).resposta["envios"] == 2
    db.execute(text("update fiscal_events set updated_at = now() - interval '1 hour'"))
    db.commit()
    assert emission.processar_evento(db, f, agora=t + dt.timedelta(hours=1)).resposta["envios"] == 3
    db.execute(text("update fiscal_events set updated_at = now() - interval '2 hour'"))
    db.commit()
    assert emission.processar_evento(db, f, agora=t + dt.timedelta(hours=2)) is None  # parou: conferir no portal
    assert len(enviados) == 3 and len(set(enviados)) == 1  # sempre o mesmo pedido
    ev = emission.processar_evento(db, fabrica()) or db.scalar(select(FiscalEvent))
    assert db.get(FiscalDocument, j.document_id).status == "autorizado"


def test_descartar_nao_queima_competencia_se_reprogramar(db, cenario):
    """28/11/2026: job recorrente descartado impedia nova nota da competência mesmo após mudar o horário."""
    emission.agendar(db, AGORA)
    j = _jobs(db)[0]
    emission.descartar(db, j)
    db.commit()
    # sem reprogramar, o agendador continua sem gerar (evita recriar sozinho o que o usuário descartou)
    assert emission.agendar(db, AGORA + dt.timedelta(minutes=5)) == []
    emission.reprogramar(db, j)
    db.commit()
    assert j.liberado and "reprogramada" in j.status_motivo
    novos = emission.agendar(db, AGORA + dt.timedelta(minutes=6))
    assert len(novos) == 1
    novo = db.get(EmissionJob, novos[0])
    assert novo.competencia == j.competencia and novo.status in ("pendente", "aguardando_aprovacao")
    assert emission.agendar(db, AGORA + dt.timedelta(minutes=7)) == []  # continua idempotente
    with pytest.raises(emission.AcaoInvalida):
        emission.reprogramar(db, j)  # só uma vez


def test_reprogramar_so_descartada_de_programacao(db, cenario):
    emission.agendar(db, AGORA)
    j = _jobs(db)[0]
    with pytest.raises(emission.AcaoInvalida):
        emission.reprogramar(db, j)  # não descartada
    avulsa = _bloqueada_por_cadastro(db, cenario)
    emission.descartar(db, avulsa)
    with pytest.raises(emission.AcaoInvalida):
        emission.reprogramar(db, avulsa)  # avulsa não tem programação


def test_api_reprogramar_e_previa(client, db, cenario):
    from .conftest import criar_usuario, login
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    emission.agendar(db, AGORA)
    j = _jobs(db)[0]
    assert client.post(f"/api/emissoes/{j.id}/descartar", headers=h).status_code == 200
    p = client.get("/api/recorrencias/previa/mensal?ano=2027&mes=3", headers=h).json()
    assert p["itens"][0]["descartada"] is True and p["itens"][0]["job_status"] == "cancelado"
    r = client.post(f"/api/emissoes/{j.id}/reprogramar", headers=h)
    assert r.status_code == 200, r.text
    p = client.get("/api/recorrencias/previa/mensal?ano=2027&mes=3", headers=h).json()
    assert p["itens"][0]["descartada"] is False and p["itens"][0]["job_status"] is None
    assert client.post(f"/api/emissoes/{j.id}/reprogramar", headers=h).status_code == 409


def test_excluir_programacao(client, db, cenario):
    """Michael (28/11/2026): opção de excluir a programação."""
    from app.models import RecurrenceRule
    from .conftest import criar_usuario, login
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    rid = cenario["rule"].id
    emission.agendar(db, AGORA)
    j = _jobs(db)[0]
    # com nota em andamento não exclui (evita sumir com algo na fila)
    j.status = "aguardando_aprovacao"
    db.commit()
    r = client.delete(f"/api/recorrencias/{rid}", headers=h)
    assert r.status_code == 409 and "em andamento" in r.json()["detail"]
    client.post(f"/api/emissoes/{j.id}/descartar", headers=h)
    r = client.delete(f"/api/recorrencias/{rid}", headers=h)
    assert r.status_code == 200 and r.json()["modo"] == "encerrada_oculta"
    db.expire_all()
    regra = db.get(RecurrenceRule, rid)
    assert regra.status == "encerrada" and regra.excluida_em and "~excluida-" in regra.external_id
    assert all(x["id"] != str(rid) for x in client.get("/api/recorrencias", headers=h).json())
    assert client.post(f"/api/recorrencias/{rid}/status", json={"status": "ativa"}, headers=h).status_code == 404
    assert emission.agendar(db, AGORA + dt.timedelta(days=31)) == []
    assert db.get(EmissionJob, j.id) is not None  # histórico mantido


def test_excluir_programacao_sem_notas_apaga(client, db, cenario):
    from app.models import RecurrenceRule
    from .conftest import criar_usuario, login
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    rid = cenario["rule"].id
    r = client.delete(f"/api/recorrencias/{rid}", headers=h)
    assert r.status_code == 200 and r.json()["modo"] == "apagada"
    db.expire_all()
    assert db.get(RecurrenceRule, rid) is None


# ------------------------------------------------------------------ E0014: número da DPS já usado fora da Central
class _SefinE0014(SimuladorSefin):
    """Responde como a SEFIN real quando série e número já viraram NFS-e."""
    def enviar_dps(self, xml):
        r = super().enviar_dps(xml)
        if any(m.get("codigo") == "SIM-DUP" for m in r.mensagens):
            r.mensagens = [{"Codigo": "E0014", "Descricao": "Conjunto de Série, Número... já existe em uma NFS-e"}]
        return r


def _e0014(db, ambiente, mat):
    return _SefinE0014(db)


def _notas_de_fora(db, cenario, numeros, competencia="2020-01-01", tomador=None):
    """NFS-e que a empresa emitiu em outro sistema, com a mesma série."""
    from app.services.dps import montar_dps, serializar
    i = cenario["issuer"]
    snap = emission.montar_snapshot(i, cenario["customer"], cenario["service"], Decimal("77.00"),
                                    dt.date.fromisoformat(competencia), dt.date.fromisoformat(competencia), None)
    if tomador:
        snap["customer"]["documento"] = tomador
    sim = SimuladorSefin(db)
    for n in numeros:
        xml, ident = montar_dps(snap, ambiente=i.ambiente, serie=i.serie_dps, numero=n,
                                dh_emissao=dt.datetime(2020, 1, 31, 12, tzinfo=dt.timezone.utc))
        chave = f"{n:050d}"
        db.add(SimulatedSefinRecord(id_dps=ident, chave_acesso=chave,
                                    xml_nfse=sim._xml_nfse(chave, str(n), serializar(xml)).decode()))
    db.commit()


@pytest.mark.parametrize("usados,proximo", [([1], 2), ([1, 2, 3, 4], 5), (list(range(1, 24)), 24), ([1, 2, 5], 6)])
def test_e0014_ajusta_a_numeracao_e_emite_sozinha(db, cenario, usados, proximo):
    _notas_de_fora(db, cenario, usados)
    emission.agendar(db, agora=AGORA)
    j = emission.processar_um(db, _e0014, agora=AGORA)
    assert j.status == "pendente" and j.document_id is None and f"continuar do {proximo}" in j.status_motivo
    depois = utcnow() + dt.timedelta(seconds=5)
    j = emission.processar_um(db, _e0014, agora=max(depois, AGORA))
    novo = db.get(FiscalDocument, j.document_id)
    assert j.status == "autorizado" and int(novo.numero_dps) == proximo
    assert db.scalar(select(func.count()).select_from(FiscalDocument).where(FiscalDocument.status == "rejeitado")) == 1


def test_e0014_com_nota_de_fora_do_mesmo_tomador_e_mes_espera_aprovacao(db, cenario):
    emission.agendar(db, agora=AGORA)
    comp = _jobs(db)[0].competencia
    _notas_de_fora(db, cenario, [1, 2], competencia=comp.isoformat())
    j = emission.processar_um(db, _e0014, agora=AGORA)
    assert j.status == "aguardando_aprovacao" and "SEGUNDA" in j.status_motivo and "77,00" in j.status_motivo
    assert j.aprovado_por is None and j.document_id is None
    assert emission.processar_um(db, _e0014, agora=max(utcnow(), AGORA) + dt.timedelta(minutes=5)) is None


def test_e0014_da_propria_nota_recupera_a_chave_sem_emitir_outra(db, cenario):
    emission.agendar(db, agora=AGORA)
    j = emission.processar_um(db, fabrica("timeout_apos_autorizar"), agora=AGORA)
    doc = db.get(FiscalDocument, j.document_id)
    j.status, doc.status = "pendente", "pendente"
    db.commit()
    j = emission.processar_um(db, _e0014, agora=max(utcnow(), AGORA) + dt.timedelta(minutes=5))
    assert j.status == "autorizado" and j.document_id == doc.id and doc.chave_acesso
    assert db.scalar(select(func.count()).select_from(SimulatedSefinRecord)) == 1


def test_e0014_sem_consulta_disponivel_segue_rejeitada(db, cenario):
    _notas_de_fora(db, cenario, [1])

    def f(db_, ambiente, mat):
        return _SefinE0014(db_, falha="consulta_indisponivel")
    emission.agendar(db, agora=AGORA)
    j = emission.processar_um(db, f, agora=AGORA)
    assert j.status == "rejeitado" and "E0014" in j.status_motivo

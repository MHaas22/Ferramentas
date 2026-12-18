"""Quadro de Alertas do Painel: cada alerta traz o caminho da tela onde se resolve — dados FICTÍCIOS."""
from __future__ import annotations

import datetime as dt
import uuid

from app.models import Certificate, EmailJob, utcnow

from .conftest import criar_usuario, login


def _alerta(client, h, comeco: str) -> dict:
    return next(a for a in client.get("/api/dashboard", headers=h).json()["alertas"] if comeco in a["texto"])


def test_alertas_levam_a_tela_do_problema(client, db, cenario):
    t, i = cenario["tenant"].id, cenario["issuer"]
    criar_usuario(db, t)
    h = login(client, tenant_id=t)
    # nota autorizada cujo e-mail falhou: o alerta abre a fila só com essas notas
    corpo = {"issuer_id": str(i.id), "customer_id": str(cenario["customer"].id),
             "service_profile_id": str(cenario["service"].id), "valor": "250.00", "competencia": "2026-11-01"}
    j = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()
    client.post(f"/api/emissoes/{j['id']}/enviar-para-aprovacao", headers=h)
    client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h)
    from app.services import emission
    assert emission.processar_um(db).status == "autorizado"
    outra = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()  # sem e-mail: fica fora do filtro
    did = client.get(f"/api/emissoes/{j['id']}", headers=h).json()["documento"]["id"]
    db.add(EmailJob(tenant_id=t, document_id=uuid.UUID(did), destinatarios="contato@exemplo.com.br",
                    idempotency_key=f"teste-falhou-{did}", status="falhou", ultimo_erro="SMTP recusou"))
    db.add(Certificate(tenant_id=t, issuer_id=i.id, pfx_enc=b"x", senha_enc=b"x", subject="CN=TESTE",
                       not_before=utcnow() - dt.timedelta(days=360), not_after=utcnow() + dt.timedelta(days=5),
                       fingerprint_sha256="1" * 64))
    db.commit()

    email = _alerta(client, h, "e-mail(s) com falha")
    assert email["link"] == "/emissoes?status=&email=falhou"
    ids = [x["id"] for x in client.get("/api/emissoes?email=falhou", headers=h).json()["itens"]]
    assert ids == [j["id"]] and outra["id"] not in ids
    cert = _alerta(client, h, "certificado(s) vencendo")
    assert cert["tipo"] == "certificados" and cert["acao"] == "Ver certificados" and cert["texto"].startswith("1 ")
    assert not any(a["texto"].startswith("Certificado de") for a in client.get("/api/dashboard", headers=h).json()["alertas"])
    assert _alerta(client, h, "Worker de emissão")["link"] == "/administracao/sistema"  # sem worker nos testes
    assert all(a.get("link") and a.get("acao") for a in client.get("/api/dashboard", headers=h).json()["alertas"])


def test_dashboard_traz_notas_por_dia_e_mes_anterior(client, db, cenario):
    """Bloco de faturamento do Painel (bento): gráfico de notas por dia e comparação com o mês anterior."""
    from app.services import emission
    from app.services.emission import tz
    t, i = cenario["tenant"].id, cenario["issuer"]
    criar_usuario(db, t)
    h = login(client, tenant_id=t)
    hoje = utcnow().astimezone(tz()).date()
    comp_ant = (hoje.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
    corpo = {"issuer_id": str(i.id), "customer_id": str(cenario["customer"].id),
             "service_profile_id": str(cenario["service"].id), "valor": "250.00", "competencia": comp_ant.isoformat()}
    j = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()
    client.post(f"/api/emissoes/{j['id']}/enviar-para-aprovacao", headers=h)
    client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h)
    assert emission.processar_um(db).status == "autorizado"
    d = client.get("/api/dashboard", headers=h).json()
    assert d["faturamento_mes_anterior"] == "250.00"
    assert [x["dia"] for x in d["notas_por_dia"]] == list(range(1, hoje.day + 1))
    assert d["notas_por_dia"][-1]["qtd"] == 1 and d["notas_por_dia"][-1]["valor"] == "250.00"
    assert d["emitidas_hoje"] == 1


def test_lista_de_emitidas_filtra_pela_data_de_emissao(client, db, cenario):
    """Card "Hoje" do Painel: abre a lista das notas emitidas, filtrável pelo dia da autorização."""
    from app.services import emission
    from app.services.emission import tz
    t, i = cenario["tenant"].id, cenario["issuer"]
    criar_usuario(db, t)
    h = login(client, tenant_id=t)
    hoje = utcnow().astimezone(tz()).date()
    corpo = {"issuer_id": str(i.id), "customer_id": str(cenario["customer"].id),
             "service_profile_id": str(cenario["service"].id), "valor": "250.00", "competencia": hoje.replace(day=1).isoformat()}
    j = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()
    client.post(f"/api/emissoes/{j['id']}/enviar-para-aprovacao", headers=h)
    client.post(f"/api/emissoes/{j['id']}/aprovar", headers=h)
    assert emission.processar_um(db).status == "autorizado"
    rascunho = client.post("/api/emissoes/avulsa", headers=h, json=corpo).json()  # não emitida: fica fora

    def ids(qs):
        return [x["id"] for x in client.get(f"/api/emissoes?{qs}", headers=h).json()["itens"]]
    assert ids(f"emitida_de={hoje}&emitida_ate={hoje}") == [j["id"]]
    assert ids(f"status=autorizado&emitida_de={hoje}") == [j["id"]]
    assert ids(f"emitida_ate={hoje - dt.timedelta(days=1)}") == []
    assert ids(f"emitida_de={hoje + dt.timedelta(days=1)}") == []
    assert rascunho["id"] in ids("")
    assert client.get("/api/dashboard", headers=h).json()["emitidas_hoje"] == 1

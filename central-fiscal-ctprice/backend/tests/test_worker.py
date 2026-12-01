"""Ciclo completo do worker (o mesmo que roda no servidor, sem navegador)."""
from sqlalchemy import func, select

from app.models import EmissionJob, WorkerHeartbeat
from app.worker import ciclo


def test_ciclo_worker_registra_heartbeat_e_nao_emite_atrasado(db, cenario):
    r = ciclo()
    assert r["agendados"] == 1
    j = db.scalar(select(EmissionJob))
    # a data do mês corrente já passou há dias: atrasada → exige aprovação, nada é transmitido
    assert j.status == "aguardando_aprovacao" and j.atrasado and j.document_id is None
    assert db.scalar(select(func.count()).select_from(WorkerHeartbeat)) == 1
    assert ciclo()["agendados"] == 0  # idempotente


def test_dps_gerada_tem_campos_do_leiaute(db, cenario):
    import datetime as dt
    from lxml import etree
    from app.services.dps import NS, montar_dps
    from app.services.emission import montar_snapshot
    sn = montar_snapshot(cenario["issuer"], cenario["customer"], cenario["service"], cenario["rule"].valor,
                         dt.date(2027, 3, 1), dt.date(2027, 3, 10), None)
    xml, ident = montar_dps(sn, ambiente="simulado", serie="900", numero=42,
                            dh_emissao=dt.datetime(2027, 3, 10, 8, tzinfo=dt.timezone(dt.timedelta(hours=-4))))
    assert ident == "DPS5002704211222333000181" + "00900" + "000000000000042"
    assert len(ident) == 45
    f = lambda p: xml.findtext(p, namespaces={"n": NS})  # noqa: E731
    assert f("n:infDPS/n:tpAmb") == "2" and f("n:infDPS/n:dhEmi") == "2027-03-10T08:00:00-04:00"
    assert f("n:infDPS/n:toma/n:CPF") == "01234567890"  # texto, com zero à esquerda
    assert f("n:infDPS/n:valores/n:vServPrest/n:vServ") == "1500.00"
    assert f("n:infDPS/n:serv/n:cServ/n:cTribNac") == "171901"
    assert etree.tostring(xml).count(b"IBSCBS") == 0  # grupo IBS/CBS não serializado sem XSD validado

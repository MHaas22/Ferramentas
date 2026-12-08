"""Worker independente: agendador (a cada minuto) + fila de emissão + consultas + eventos + e-mail.

Roda como serviço separado (Docker `worker`, systemd ou Serviço do Windows) e NÃO depende de
navegador, do Claude ou do computador do usuário. Vários workers podem rodar em paralelo:
o agendador é idempotente (índice único) e a fila usa SELECT ... FOR UPDATE SKIP LOCKED + lease.

Rollback/pausa: `WORKER_PAUSADO=true` (ou parar o serviço) interrompe novas transmissões sem
cancelar nem alterar documentos já autorizados.
"""
from __future__ import annotations

import logging
import os
import signal
import time

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .config import get_settings
from .db import SessionLocal
from .models import WorkerHeartbeat, utcnow
from .fiscal import catalogo
from .fiscal import dfe
from .services import email as email_svc
from .services import emission

log = logging.getLogger("ctprice.worker")
_parar = False


def _sinal(*_):
    global _parar
    _parar = True
    log.info("Sinal recebido — encerrando após o ciclo atual")


def heartbeat(db, papel: str, info: dict):
    db.execute(pg_insert(WorkerHeartbeat).values(worker_id=emission.WORKER_ID, papel=papel, visto_em=utcnow(), info=info)
               .on_conflict_do_update(index_elements=["worker_id"], set_={"visto_em": utcnow(), "info": info}))
    db.commit()


def ciclo(client_factory=None, transporte=None, dfe_factory=None) -> dict:
    """Um ciclo completo. Exposto para testes."""
    out = {"agendados": 0, "processados": 0, "consultas": 0, "eventos": 0, "emails": 0, "recuperados": 0,
           "dfe_processados": 0, "dfe_retornos": 0, "dfe_consultas": 0, "dfe_eventos": 0, "dfe_inutilizacoes": 0,
           "distribuidos": 0, "pausa_geral": False}
    db = SessionLocal()
    try:
        if dfe.pausa_geral(db):
            out["pausa_geral"] = True
            heartbeat(db, "worker", out)
            return out
        # trava consultiva: apenas um agendador por vez (os demais só processam a fila)
        if db.execute(text("select pg_try_advisory_xact_lock(724501)")).scalar():
            out["agendados"] = len(emission.agendar(db))
        else:
            db.rollback()
        out["recuperados"] = emission.recuperar_leases(db)
        for _ in range(50):
            if not emission.processar_um(db, client_factory):
                break
            out["processados"] += 1
        for _ in range(20):
            if not emission.resolver_incerto(db, client_factory):
                break
            out["consultas"] += 1
        for _ in range(20):
            if not emission.processar_evento(db, client_factory):
                break
            out["eventos"] += 1
        # ---------------- DF-e (NF-e / NFC-e / CT-e / MDF-e) — só com MODULOS_DFE_HABILITADOS=true
        if get_settings().modulos_dfe_habilitados:
            _ciclo_dfe(db, dfe_factory, out)
        for _ in range(50):
            if not email_svc.processar_um(db, transporte):
                break
            out["emails"] += 1
        heartbeat(db, "worker", out)
    finally:
        db.close()
    return out


def _ciclo_dfe(db, dfe_factory, out: dict) -> None:
    out["recuperados"] += dfe.recuperar_leases(db)
    for chave_out, fn in (("dfe_processados", dfe.processar_um), ("dfe_retornos", dfe.reconciliar_um),
                          ("dfe_consultas", dfe.resolver_incerto_um)):
        for _ in range(50):
            if not fn(db, dfe_factory):
                break
            out[chave_out] += 1
    for _ in range(20):
        if not dfe.processar_evento_um(db, dfe_factory):
            break
        out["dfe_eventos"] += 1
    for _ in range(20):
        if not dfe.processar_manifestacao_um(db, dfe_factory):
            break
        out["dfe_manifestacoes"] = out.get("dfe_manifestacoes", 0) + 1
    for _ in range(10):
        if not dfe.processar_inutilizacao_um(db, dfe_factory):
            break
        out["dfe_inutilizacoes"] += 1
    out["distribuidos"] = dfe.distribuir(db, dfe_factory)
    from .services import programacao_dfe
    out["programacoes_dfe"] = programacao_dfe.sincronizar(db)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    signal.signal(signal.SIGTERM, _sinal)
    signal.signal(signal.SIGINT, _sinal)
    s = get_settings()
    with SessionLocal() as db0:
        catalogo.sincronizar(db0)
        db0.commit()
    log.info("Worker %s iniciado (ambiente=%s, homologação=%s, produção=%s)", emission.WORKER_ID, s.app_env,
             s.nfse_homologacao_habilitada, s.nfse_producao_habilitada)
    while not _parar:
        inicio = time.monotonic()
        if os.getenv("WORKER_PAUSADO", "false").lower() == "true":
            log.warning("WORKER_PAUSADO=true — nenhuma emissão será processada")
        else:
            try:
                r = ciclo()
                if any(r.values()):
                    log.info("ciclo: %s", r)
            except Exception:
                log.exception("Erro no ciclo do worker (será repetido)")
        espera = max(1.0, s.scheduler_interval_s - (time.monotonic() - inicio))
        while espera > 0 and not _parar:
            time.sleep(min(1.0, espera))
            espera -= 1


if __name__ == "__main__":
    main()

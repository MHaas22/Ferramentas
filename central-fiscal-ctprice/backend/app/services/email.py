"""Fila de e-mail separada, idempotente.

- Criada apenas após autorização (enfileirar_email).
- 'enviando' com lease: se o processo cair durante o envio, o item vai para 'falhou'
  (revisão manual) em vez de reenviar às cegas — evita e-mail duplicado.
- Logs nunca contêm o conteúdo dos anexos.
"""
from __future__ import annotations

import datetime as dt
import logging
import smtplib
import ssl
from email.message import EmailMessage

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import EmailJob, FiscalDocument, Issuer, utcnow
from . import storage

log = logging.getLogger("ctprice.email")

SMTP_AUSENTE = "SMTP não configurado: preencha SMTP_HOST, SMTP_USER, SMTP_PASSWORD e SMTP_FROM no .env e reinicie a Central"


class Transporte:
    def enviar(self, msg: EmailMessage) -> None:
        s = get_settings()
        if not s.smtp_host:
            raise RuntimeError("SMTP não configurado")
        ctx = ssl.create_default_context()
        if s.smtp_port == 465:
            with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ctx, timeout=30) as c:
                if s.smtp_user:
                    c.login(s.smtp_user, s.smtp_password)
                c.send_message(msg)
        else:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as c:
                if s.smtp_starttls:
                    c.starttls(context=ctx)
                if s.smtp_user:
                    c.login(s.smtp_user, s.smtp_password)
                c.send_message(msg)


def consulta_publica_url(chave: str | None) -> str:
    """Consulta Pública da NFS-e com a chave preenchida: o mesmo endereço do QR Code do DANFSe (NT 008/2026)."""
    return f"https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave={chave or ''}"


def montar(doc: FiscalDocument, issuer: Issuer, destinatarios: str) -> EmailMessage:
    s = get_settings()
    simulado = doc.ambiente != "producao"
    prefixo = "[SIMULAÇÃO] " if doc.ambiente == "simulado" else ("[HOMOLOGAÇÃO] " if doc.ambiente == "homologacao" else "")
    msg = EmailMessage()
    msg["From"] = s.smtp_from
    msg["To"] = destinatarios
    msg["Subject"] = f"{prefixo}NFS-e {doc.numero_nfse or ''} — {issuer.razao_social} — competência {doc.competencia:%m/%Y}"
    corpo = [
        f"Prezado(a) {doc.tomador_nome},", "",
        f"Segue a NFS-e emitida por {issuer.razao_social} referente à competência {doc.competencia:%m/%Y}.",
        f"Valor do serviço: R$ {doc.valor_servico:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
        f"Chave de acesso: {doc.chave_acesso}",
        f"Consulte a autenticidade no portal nacional: {consulta_publica_url(doc.chave_acesso)}", "",
    ]
    if simulado:
        corpo.insert(0, "ATENÇÃO: documento de teste, SEM VALOR FISCAL.\n")
    corpo.append("Mensagem automática — CT Price Organização Contábil.")
    msg.set_content("\n".join(corpo))
    if doc.xml_nfse_path and storage.exists(doc.xml_nfse_path):
        msg.add_attachment(storage.read(doc.xml_nfse_path), maintype="application", subtype="xml",
                           filename=f"NFSe-{doc.chave_acesso}.xml")
    if doc.danfse_path and storage.exists(doc.danfse_path):  # somente DANFSe oficial
        msg.add_attachment(storage.read(doc.danfse_path), maintype="application", subtype="pdf",
                           filename=f"DANFSe-{doc.chave_acesso}.pdf")
    return msg


def processar_um(db: Session, transporte: Transporte | None = None, agora: dt.datetime | None = None) -> EmailJob | None:
    agora = agora or utcnow()
    db.expire_all()
    # lease vencido em 'enviando' → falhou (não reenviar automaticamente)
    db.execute(update(EmailJob).where(EmailJob.status == "enviando", EmailJob.lease_until < agora)
               .values(status="falhou", ultimo_erro="Interrompido durante envio — verificar antes de reenviar"))
    ej = db.scalar(select(EmailJob).where(EmailJob.status == "pendente",
                                          or_(EmailJob.next_attempt_at.is_(None), EmailJob.next_attempt_at <= agora))
                   .order_by(EmailJob.created_at).limit(1).with_for_update(skip_locked=True))
    if not ej:
        db.commit()
        return None
    doc = db.get(FiscalDocument, ej.document_id)
    if doc.status != "autorizado":
        ej.status, ej.ultimo_erro = "cancelado", f"Documento em '{doc.status}'"
        db.commit()
        return ej
    if transporte is None and not get_settings().smtp_host:
        # sem SMTP não é tentativa: o e-mail fica na fila e sai sozinho quando o SMTP for configurado
        ej.ultimo_erro, ej.next_attempt_at = SMTP_AUSENTE, agora + dt.timedelta(minutes=10)
        db.commit()
        return ej
    if doc.ambiente != "simulado" and not (doc.danfse_path and storage.exists(doc.danfse_path)):
        from .emission import obter_danfse  # import local: emission não depende deste módulo
        try:
            obter_danfse(db, doc)
        except Exception as e:  # noqa: BLE001 — sem PDF: o e-mail sai com o XML e o link da Consulta Pública
            log.info("E-mail %s sem DANFSe anexo: %s", ej.id, type(e).__name__)
    ej.status, ej.lease_until = "enviando", agora + dt.timedelta(minutes=5)
    ej.tentativas += 1
    db.commit()
    try:
        (transporte or Transporte()).enviar(montar(doc, db.get(Issuer, doc.issuer_id), ej.destinatarios))
        ej.status, ej.enviado_em, ej.ultimo_erro = "enviado", utcnow(), None
    except Exception as e:  # erro de conexão/autenticação SMTP: antes da aceitação → pode tentar de novo
        log.warning("Falha no envio do e-mail %s: %s", ej.id, type(e).__name__)
        ej.ultimo_erro = f"{type(e).__name__}: {str(e)[:200]}"
        if ej.tentativas >= 5:
            ej.status = "falhou"
        else:
            ej.status = "pendente"
            ej.next_attempt_at = utcnow() + dt.timedelta(minutes=5 * 2 ** ej.tentativas)
    ej.lease_until = None
    db.commit()
    return ej

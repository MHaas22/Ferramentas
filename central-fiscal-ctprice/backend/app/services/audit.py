from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from ..models import AuditLog

_SENSIVEIS = {"senha", "password", "pfx", "certificado", "xml", "token", "csrf", "mfa"}


def _limpar(d: dict | None) -> dict:
    out = {}
    for k, v in (d or {}).items():
        if any(s in k.lower() for s in _SENSIVEIS):
            out[k] = "***"
        elif isinstance(v, (str, int, float, bool)) or v is None:
            out[k] = v if not isinstance(v, str) else v[:300]
        else:
            out[k] = str(v)[:300]
    return out


def registrar(db: Session, acao: str, *, tenant_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None,
              entidade: str | None = None, entidade_id=None, detalhes: dict | None = None, ip: str | None = None) -> None:
    db.add(AuditLog(tenant_id=tenant_id, user_id=user_id, acao=acao, entidade=entidade,
                    entidade_id=str(entidade_id) if entidade_id else None, detalhes=_limpar(detalhes), ip=ip))

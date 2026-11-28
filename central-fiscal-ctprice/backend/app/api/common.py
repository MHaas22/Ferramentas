from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy.orm import Session


def to_dict(obj, exclude: tuple[str, ...] = ()) -> dict:
    out = {}
    for col in obj.__table__.columns:
        k = col.key
        if k in exclude:
            continue
        v = getattr(obj, k)
        if isinstance(v, uuid.UUID):
            v = str(v)
        elif isinstance(v, Decimal):
            v = str(v)
        elif isinstance(v, (dt.datetime, dt.date, dt.time)):
            v = v.isoformat()
        elif isinstance(v, bytes):
            continue
        out[k] = v
    return out


def owned(db: Session, model, obj_id, tenant_id):
    """Busca a entidade garantindo que pertence ao tenant (senão 404 — não revela existência)."""
    try:
        oid = obj_id if isinstance(obj_id, uuid.UUID) else uuid.UUID(str(obj_id))
    except ValueError:
        raise HTTPException(404, "Não encontrado") from None
    obj = db.get(model, oid)
    if obj is None or getattr(obj, "tenant_id", None) != tenant_id:
        raise HTTPException(404, "Não encontrado")
    return obj


def apply(obj, data: dict, campos: tuple[str, ...]):
    for k in campos:
        if k in data:
            setattr(obj, k, data[k])

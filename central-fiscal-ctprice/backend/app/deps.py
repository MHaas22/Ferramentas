"""Dependências da API: sessão (cookie HttpOnly), CSRF, contexto de empresa (tenant) e RBAC."""
from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import AuthSession, Membership, User, utcnow
from .permissoes import permitido
from .security import consteq, token_hash

COOKIE = "ctp_sessao"
CSRF_COOKIE = "ctp_csrf"
HIERARQUIA = {"consulta": 0, "fiscal": 1, "admin": 2}


@dataclass
class Ctx:
    user: User
    session: AuthSession
    tenant_id: uuid.UUID | None = None
    role: str | None = None
    ip: str | None = None


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def current_user(request: Request, db: Session = Depends(get_db)) -> Ctx:
    tok = request.cookies.get(COOKIE)
    if not tok:
        raise HTTPException(401, "Não autenticado")
    sess = db.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash(tok)))
    if not sess or sess.expires_at < utcnow():
        raise HTTPException(401, "Sessão expirada")
    user = db.get(User, sess.user_id)
    if not user or not user.ativo:
        raise HTTPException(401, "Usuário inativo")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        hdr = request.headers.get("x-csrf-token", "")
        if not hdr or not consteq(hdr, sess.csrf_token):
            raise HTTPException(403, "Token CSRF inválido")
    return Ctx(user=user, session=sess, ip=_ip(request))


def tenant_ctx(minimo: str = "consulta"):
    def dep(request: Request, ctx: Ctx = Depends(current_user), x_tenant_id: str | None = Header(None),
            db: Session = Depends(get_db)) -> Ctx:
        if not x_tenant_id:
            raise HTTPException(400, "Cabeçalho X-Tenant-Id obrigatório")
        try:
            tid = uuid.UUID(x_tenant_id)
        except ValueError:
            raise HTTPException(400, "X-Tenant-Id inválido") from None
        m = db.scalar(select(Membership).where(Membership.tenant_id == tid, Membership.user_id == ctx.user.id))
        if not m:
            raise HTTPException(403, "Sem acesso a esta empresa")
        if HIERARQUIA[m.role] < HIERARQUIA[minimo]:
            raise HTTPException(403, f"Requer perfil {minimo}")
        if not permitido(m.role, m.permissoes, request.method, request.url.path):
            raise HTTPException(403, "Sem permissão para este módulo. Peça ao administrador.")
        ctx.tenant_id, ctx.role = tid, m.role
        return ctx
    return dep


# ----------------------------------------------------------------- rate limit simples (por processo)
_hits: dict[str, deque] = defaultdict(deque)


def rate_limit(chave: str, limite: int, janela_s: int) -> None:
    agora = time.monotonic()
    q = _hits[chave]
    while q and agora - q[0] > janela_s:
        q.popleft()
    if len(q) >= limite:
        raise HTTPException(429, "Muitas tentativas. Aguarde alguns minutos.")
    q.append(agora)

from __future__ import annotations

import datetime as dt
import uuid

import pyotp
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import COOKIE, CSRF_COOKIE, Ctx, current_user, rate_limit, tenant_ctx
from ..models import AuthSession, Membership, OAuthToken, Tenant, User, utcnow
from ..permissoes import MODULOS, normalizar
from ..security import decrypt, encrypt, hash_password, new_token, token_hash, verify_password
from ..services import audit
from .common import owned, to_dict

router = APIRouter(prefix="/api", tags=["auth"])


class LoginIn(BaseModel):
    email: str
    senha: str
    codigo_mfa: str | None = None


def _set_cookies(resp: Response, token: str, csrf: str):
    s = get_settings()
    max_age = s.session_hours * 3600
    resp.set_cookie(COOKIE, token, max_age=max_age, httponly=True, secure=s.cookie_secure,
                    samesite=s.cookie_samesite, path="/")
    # cookie CSRF legível pelo frontend (double submit)
    resp.set_cookie(CSRF_COOKIE, csrf, max_age=max_age, httponly=False, secure=s.cookie_secure,
                    samesite=s.cookie_samesite, path="/")


def _me(db: Session, user: User) -> dict:
    ms = db.execute(select(Membership, Tenant).join(Tenant, Tenant.id == Membership.tenant_id)
                    .where(Membership.user_id == user.id, Tenant.ativo.is_(True))).all()
    return {"modulos": {"nfse": True, "dfe": get_settings().modulos_dfe_habilitados},
            "id": str(user.id), "email": user.email, "nome": user.nome, "is_superadmin": user.is_superadmin,
            "mfa_ativo": bool(user.mfa_secret_enc),
            "empresas": [{"id": str(t.id), "nome": t.nome, "role": m.role, "permissoes": normalizar(m.role, m.permissoes)}
                         for m, t in ms]}


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    rate_limit(f"login:{ip}", 10, 300)
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    agora = utcnow()
    if user and user.bloqueado_ate and user.bloqueado_ate > agora:
        raise HTTPException(429, "Usuário temporariamente bloqueado por tentativas inválidas")
    if not user or not user.ativo or not verify_password(body.senha, user.password_hash):
        if user:
            user.falhas_login += 1
            if user.falhas_login >= 5:
                user.bloqueado_ate = agora + dt.timedelta(minutes=15)
                user.falhas_login = 0
            audit.registrar(db, "login.falha", user_id=user.id, ip=ip)
            db.commit()
        raise HTTPException(401, "E-mail ou senha inválidos")
    if user.mfa_secret_enc:
        if not body.codigo_mfa:
            raise HTTPException(401, "MFA_REQUERIDO")
        if not pyotp.TOTP(decrypt(user.mfa_secret_enc.encode()).decode()).verify(body.codigo_mfa, valid_window=1):
            raise HTTPException(401, "Código MFA inválido")
    user.falhas_login = 0
    tok, csrf = new_token(), new_token()
    db.add(AuthSession(token_hash=token_hash(tok), csrf_token=csrf, user_id=user.id, ip=ip,
                       user_agent=(request.headers.get("user-agent") or "")[:300],
                       expires_at=agora + dt.timedelta(hours=get_settings().session_hours)))
    audit.registrar(db, "login.ok", user_id=user.id, ip=ip)
    db.commit()
    _set_cookies(response, tok, csrf)
    return {**_me(db, user), "csrf": csrf}


@router.post("/auth/logout")
def logout(response: Response, ctx: Ctx = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(db.get(AuthSession, ctx.session.id))
    db.commit()
    response.delete_cookie(COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(ctx: Ctx = Depends(current_user), db: Session = Depends(get_db)):
    return {**_me(db, ctx.user), "csrf": ctx.session.csrf_token}


class SenhaIn(BaseModel):
    atual: str
    nova: str = Field(min_length=10)


@router.post("/auth/senha")
def trocar_senha(body: SenhaIn, ctx: Ctx = Depends(current_user), db: Session = Depends(get_db)):
    if not verify_password(body.atual, ctx.user.password_hash):
        raise HTTPException(400, "Senha atual incorreta")
    u = db.get(User, ctx.user.id)
    u.password_hash = hash_password(body.nova)
    audit.registrar(db, "senha.alterada", user_id=u.id)
    db.commit()
    return {"ok": True}


@router.post("/auth/mfa/iniciar")
def mfa_iniciar(ctx: Ctx = Depends(current_user)):
    segredo = pyotp.random_base32()
    uri = pyotp.TOTP(segredo).provisioning_uri(ctx.user.email, issuer_name="CT Price NFS-e")
    return {"segredo": segredo, "uri": uri}


class MfaIn(BaseModel):
    segredo: str
    codigo: str


@router.post("/auth/mfa/ativar")
def mfa_ativar(body: MfaIn, ctx: Ctx = Depends(current_user), db: Session = Depends(get_db)):
    if not pyotp.TOTP(body.segredo).verify(body.codigo, valid_window=1):
        raise HTTPException(400, "Código inválido")
    u = db.get(User, ctx.user.id)
    u.mfa_secret_enc = encrypt(body.segredo.encode()).decode()
    audit.registrar(db, "mfa.ativado", user_id=u.id)
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ usuários da empresa (admin)
class UsuarioIn(BaseModel):
    email: EmailStr
    nome: str
    role: str = Field(pattern="^(admin|fiscal|consulta)$")
    senha_inicial: str | None = Field(None, min_length=10)
    permissoes: list[str] | None = None  # None = todos os módulos do perfil


def _conta_da_empresa(db: Session, u: User, tenant_id: uuid.UUID) -> bool:
    """O administrador só mexe na conta (senha, ativo) de quem é exclusivamente da empresa dele: nunca em
    superadministrador, usuário técnico da automação ou quem também está em outra empresa."""
    if u.is_superadmin or u.email.endswith("@central.local"):
        return False
    return db.scalar(select(Membership.id).where(Membership.user_id == u.id, Membership.tenant_id != tenant_id)
                     .limit(1)) is None


def _definir_senha(db: Session, u: User, senha: str) -> None:
    """Senha nova libera o bloqueio por tentativas e derruba os acessos abertos com a senha antiga."""
    u.password_hash = hash_password(senha)
    u.falhas_login, u.bloqueado_ate = 0, None
    db.execute(delete(AuthSession).where(AuthSession.user_id == u.id))
    db.execute(update(OAuthToken).where(OAuthToken.user_id == u.id).values(revogado=True))


@router.get("/usuarios/modulos")
def modulos_disponiveis(ctx: Ctx = Depends(tenant_ctx("admin"))):
    dfe = get_settings().modulos_dfe_habilitados
    return [{"id": k, "rotulo": r, "perfis": list(p)} for k, (r, p) in MODULOS.items() if k != "dfe" or dfe]


@router.get("/usuarios")
def listar_usuarios(ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    rows = db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                      .where(Membership.tenant_id == ctx.tenant_id).order_by(User.nome)).all()
    return [{"membership_id": str(m.id), "user_id": str(u.id), "email": u.email, "nome": u.nome, "role": m.role,
             "permissoes": normalizar(m.role, m.permissoes), "ativo": u.ativo, "mfa": bool(u.mfa_secret_enc)}
            for m, u in rows]


@router.post("/usuarios")
def criar_usuario(body: UsuarioIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    email = body.email.lower()
    u = db.scalar(select(User).where(User.email == email))
    if u is None:
        if not body.senha_inicial:
            raise HTTPException(400, "Informe a senha inicial (mín. 10 caracteres)")
        u = User(email=email, nome=body.nome, password_hash=hash_password(body.senha_inicial))
        db.add(u)
        db.flush()
        novo = True
    else:
        novo = False
    if db.scalar(select(Membership).where(Membership.tenant_id == ctx.tenant_id, Membership.user_id == u.id)):
        raise HTTPException(409, "Usuário já vinculado a esta empresa. Para reativar ou trocar a senha, use o cadeado na lista")
    reativado = senha_trocada = False
    if not novo:  # e-mail que já existia: a senha digitada e a reativação não podem ser ignoradas em silêncio
        if (body.senha_inicial or not u.ativo) and not _conta_da_empresa(db, u, ctx.tenant_id):
            raise HTTPException(409, "Este e-mail já tem conta na Central e não pode ser reativado nem ter a senha "
                                     "trocada por aqui. Para só vincular uma conta ativa, deixe a senha em branco")
        if not u.ativo:
            if not body.senha_inicial:
                raise HTTPException(400, "Este usuário estava inativo. Informe uma senha inicial para reativá-lo")
            u.ativo = reativado = True
        if body.senha_inicial:
            _definir_senha(db, u, body.senha_inicial)
            senha_trocada = True
        u.nome = body.nome if _conta_da_empresa(db, u, ctx.tenant_id) else u.nome
    perms = normalizar(body.role, body.permissoes)
    db.add(Membership(tenant_id=ctx.tenant_id, user_id=u.id, role=body.role, permissoes=perms))
    audit.registrar(db, "usuario.vinculado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="user",
                    entidade_id=u.id, detalhes={"role": body.role, "permissoes": perms, "reativado": reativado,
                                                 "redefinicao": senha_trocada})
    db.commit()
    return {"ok": True, "reativado": reativado, "senha_trocada": senha_trocada}


class RoleIn(BaseModel):
    role: str = Field(pattern="^(admin|fiscal|consulta)$")
    # ausente = mantém as atuais; null = todos os módulos; lista = só os marcados
    permissoes: list[str] | None = None
    ativo: bool | None = None  # ausente = não muda
    nova_senha: str | None = Field(None, min_length=10)


@router.put("/usuarios/{membership_id}")
def alterar_role(membership_id: uuid.UUID, body: RoleIn, ctx: Ctx = Depends(tenant_ctx("admin")),
                 db: Session = Depends(get_db)):
    m = owned(db, Membership, membership_id, ctx.tenant_id)
    if m.user_id == ctx.user.id and body.role != "admin":
        raise HTTPException(400, "Você não pode remover seu próprio perfil de administrador")
    u = db.get(User, m.user_id)
    muda_ativo = body.ativo is not None and body.ativo != u.ativo
    if muda_ativo or body.nova_senha:
        if u.id == ctx.user.id:
            raise HTTPException(400, "Para a sua própria senha, use Minha conta")
        if not _conta_da_empresa(db, u, ctx.tenant_id):
            raise HTTPException(403, "Esta conta não pode ser alterada pelo administrador da empresa")
        if muda_ativo:
            u.ativo = body.ativo
            audit.registrar(db, "usuario.reativado" if u.ativo else "usuario.inativado", tenant_id=ctx.tenant_id,
                            user_id=ctx.user.id, entidade="user", entidade_id=u.id)
        if body.nova_senha:
            _definir_senha(db, u, body.nova_senha)
            audit.registrar(db, "usuario.senha_redefinida", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                            entidade="user", entidade_id=u.id)
    m.role = body.role
    if "permissoes" in body.model_fields_set:
        m.permissoes = body.permissoes
    m.permissoes = normalizar(m.role, m.permissoes)
    audit.registrar(db, "usuario.perfil", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="membership",
                    entidade_id=m.id, detalhes={"role": body.role, "permissoes": m.permissoes})
    db.commit()
    return {"ok": True}


@router.delete("/usuarios/{membership_id}")
def remover_usuario(membership_id: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    m = owned(db, Membership, membership_id, ctx.tenant_id)
    if m.user_id == ctx.user.id:
        raise HTTPException(400, "Você não pode remover a si mesmo")
    db.delete(m)
    audit.registrar(db, "usuario.desvinculado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="membership",
                    entidade_id=membership_id)
    db.commit()
    return {"ok": True}


class TenantIn(BaseModel):
    nome: str = Field(min_length=2, max_length=160)


@router.post("/empresas")
def criar_tenant(body: TenantIn, ctx: Ctx = Depends(current_user), db: Session = Depends(get_db)):
    if not ctx.user.is_superadmin:
        raise HTTPException(403, "Somente superadministrador")
    t = Tenant(nome=body.nome)
    db.add(t)
    db.flush()
    db.add(Membership(tenant_id=t.id, user_id=ctx.user.id, role="admin"))
    audit.registrar(db, "empresa.criada", tenant_id=t.id, user_id=ctx.user.id)
    db.commit()
    return to_dict(t)

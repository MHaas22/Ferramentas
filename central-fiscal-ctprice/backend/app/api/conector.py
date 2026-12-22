"""Conector da Central para o painel #9_0: OAuth 2.1 (PKCE + cadastro dinâmico) e servidor MCP.

O painel #9_0 roda dentro do Claude e não alcança a Central por HTTP comum; ele chama os conectores do Claude
de quem está usando. Com a Central cadastrada como conector, o botão "Executar API agora" chama a ferramenta
`emitir_notas_painel` na hora, com o login do próprio analista na Central, e recebe a situação de cada nota.

  /.well-known/oauth-protected-resource   quem autoriza o acesso ao /mcp (RFC 9728)
  /.well-known/oauth-authorization-server  metadados do OAuth (RFC 8414)
  /oauth/register                          cadastro dinâmico do cliente (RFC 7591), só redirect para o Claude
  /oauth/authorize                         tela de login da Central (e-mail, senha, MFA)
  /oauth/token                             troca do código (PKCE S256) e renovação
  /mcp                                     MCP (JSON-RPC por HTTP): tools/list e tools/call

As regras de emissão são as mesmas da fila (services.execucao_painel): sai na hora o que não tem nada a
conferir; o resto fica aguardando aprovação na Central, com o motivo.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import html
import json
import re
import time
from urllib.parse import urlencode, urlparse

import pyotp
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import HIERARQUIA, Ctx, rate_limit
from ..models import AuditLog, FiscalDocument, Membership, OAuthClient, OAuthCode, OAuthToken, Tenant, User, utcnow
from ..permissoes import permitido
from ..security import consteq, decrypt, new_token, token_hash, verify_password
from ..fiscal import danfse
from ..services import audit, storage
from ..services import execucao_painel as ep
from ..services.emission import DanfseIndisponivel, obter_danfse

router = APIRouter(tags=["conector"])

ACCESS_TTL = dt.timedelta(hours=1)
REFRESH_TTL = dt.timedelta(days=30)
CODE_TTL = dt.timedelta(minutes=5)
VERSOES_MCP = ("2025-06-18", "2025-03-26", "2024-11-05")
ESPERA_EMISSAO_S = 25  # quanto a ferramenta espera o worker devolver o número da nota


def _base(request: Request) -> str:
    return (get_settings().public_url or str(request.base_url)).rstrip("/")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


# ================================================================== metadados
@router.get("/.well-known/oauth-protected-resource", include_in_schema=False)
@router.get("/.well-known/oauth-protected-resource/mcp", include_in_schema=False)
def recurso(request: Request):
    b = _base(request)
    return {"resource": f"{b}/mcp", "authorization_servers": [b], "bearer_methods_supported": ["header"],
            "resource_name": "Central Fiscal CT Price"}


@router.get("/.well-known/oauth-authorization-server", include_in_schema=False)
@router.get("/.well-known/openid-configuration", include_in_schema=False)
def servidor(request: Request):
    b = _base(request)
    return {"issuer": b, "authorization_endpoint": f"{b}/oauth/authorize", "token_endpoint": f"{b}/oauth/token",
            "registration_endpoint": f"{b}/oauth/register", "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": ["emissao"]}


# ================================================================== cadastro dinâmico
def _redirect_ok(uri: str) -> bool:
    u = urlparse(uri or "")
    hosts = {h.strip().lower() for h in get_settings().conector_redirect_hosts.split(",") if h.strip()}
    host = (u.hostname or "").lower()
    if u.scheme == "https" and (host in hosts or any(host.endswith("." + h) for h in hosts)):
        return True
    return u.scheme == "http" and host in ("localhost", "127.0.0.1") and "localhost" in hosts


def _erro(codigo: str, descricao: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": codigo, "error_description": descricao}, status_code=status)


@router.post("/oauth/register", include_in_schema=False)
async def registrar(request: Request, db: Session = Depends(get_db)):
    rate_limit(f"oauth-reg:{_ip(request)}", 20, 3600)
    try:
        body = await request.json()
    except Exception:
        return _erro("invalid_client_metadata", "JSON inválido")
    uris = body.get("redirect_uris") or []
    if not isinstance(uris, list) or not uris or not all(isinstance(u, str) and _redirect_ok(u) for u in uris):
        return _erro("invalid_redirect_uri", "redirect_uri não permitido para o conector da Central")
    c = OAuthClient(client_id="ctpc_" + new_token()[:32], nome=str(body.get("client_name") or "")[:200] or None,
                    redirect_uris=uris)
    db.add(c)
    audit.registrar(db, "conector.cliente", detalhes={"nome": c.nome, "redirect_uris": uris}, ip=_ip(request))
    db.commit()
    return JSONResponse({"client_id": c.client_id, "client_id_issued_at": int(time.time()), "redirect_uris": uris,
                         "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                         "token_endpoint_auth_method": "none", "client_name": c.nome}, status_code=201)


# ================================================================== autorização (tela de login)
CAMPOS_AUTH = ("client_id", "redirect_uri", "state", "code_challenge", "code_challenge_method", "scope", "resource")


def _validar_pedido(db: Session, p: dict) -> tuple[OAuthClient | None, str | None]:
    c = db.scalar(select(OAuthClient).where(OAuthClient.client_id == (p.get("client_id") or "")))
    if c is None:
        return None, "Cliente do conector desconhecido. Remova e adicione o conector de novo no Claude."
    if p.get("redirect_uri") not in (c.redirect_uris or []):
        return None, "Endereço de retorno não cadastrado para este cliente."
    if p.get("response_type", "code") != "code":
        return None, "response_type não suportado."
    if not p.get("code_challenge") or (p.get("code_challenge_method") or "S256") != "S256":
        return None, "PKCE (S256) é obrigatório."
    return c, None


def _empresas(db: Session, user: User) -> list[tuple[Tenant, Membership]]:
    rows = db.execute(select(Tenant, Membership).join(Membership, Membership.tenant_id == Tenant.id)
                      .where(Membership.user_id == user.id, Tenant.ativo.is_(True)).order_by(Tenant.nome)).all()
    return [(t, m) for t, m in rows
            if HIERARQUIA[m.role] >= HIERARQUIA["fiscal"] and permitido(m.role, m.permissoes, "POST", "/api/emissoes")]


def _form_action() -> str:
    """O navegador aplica o form-action também ao 302 que segue o POST: sem os hosts de retorno (os mesmos aceitos no
    cadastro), o login é aceito mas a volta ao Claude é bloqueada em silêncio."""
    hosts = [h.strip().lower() for h in get_settings().conector_redirect_hosts.split(",") if h.strip()]
    return " ".join(["'self'"] + [o for h in hosts for o in (
        ("http://localhost:*", "http://127.0.0.1:*") if h == "localhost" else (f"https://{h}", f"https://*.{h}"))])


# Olhinho da senha. O CSP libera só este script, pelo hash.
JS_OLHO = ("var b=document.getElementById('olho'),s=document.getElementById('senha');"
           "b.addEventListener('click',function(){var v=s.type==='password';s.type=v?'text':'password';"
           "b.setAttribute('aria-pressed',v);b.classList.toggle('on',v);"
           "b.title=v?'Ocultar senha':'Mostrar senha';b.setAttribute('aria-label',b.title);s.focus()});"
           "s.form.addEventListener('submit',function(){s.type='password'})")
JS_OLHO_HASH = "sha256-" + base64.b64encode(hashlib.sha256(JS_OLHO.encode()).digest()).decode()


def _pagina(p: dict, erro: str | None = None, email: str = "", empresas: list | None = None) -> HTMLResponse:
    esc = lambda v: html.escape(str(v or ""), quote=True)  # noqa: E731
    ocultos = "".join(f'<input type="hidden" name="{k}" value="{esc(p.get(k))}">' for k in CAMPOS_AUTH)
    sel = ""
    if empresas and len(empresas) > 1:
        ops = "".join(f'<option value="{t.id}">{esc(t.nome)}</option>' for t, _ in empresas)
        sel = f'<label>Empresa<select name="tenant_id">{ops}</select></label>'
    msg = f'<p class="erro">{esc(erro)}</p>' if erro else ""
    corpo = f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Central Fiscal — conectar</title>
<style>body{{font-family:system-ui,Segoe UI,sans-serif;background:#f3f6f4;margin:0;display:flex;min-height:100vh;
align-items:center;justify-content:center;color:#1d2b24}}form{{background:#fff;padding:28px 32px;border-radius:14px;
box-shadow:0 4px 24px rgba(0,0,0,.08);width:340px}}h1{{font-size:20px;margin:0 0 4px;color:#0b5a3c}}
p{{font-size:14px;color:#55665d;margin:0 0 18px}}label{{display:block;font-size:13px;margin:12px 0 4px;font-weight:600}}
input,select{{width:100%;box-sizing:border-box;padding:9px 10px;border:1px solid #c9d6cf;border-radius:8px;font-size:14px;
margin-top:4px}}button{{margin-top:20px;width:100%;padding:11px;border:0;border-radius:8px;background:#0b5a3c;color:#fff;
font-size:15px;font-weight:600;cursor:pointer}}.campo{{position:relative}}.campo input{{padding-right:44px}}
#olho{{position:absolute;right:2px;bottom:1px;width:38px;height:36px;margin:0;padding:8px;background:none;color:#55665d}}
#olho svg{{display:block;width:20px;height:20px;margin:auto}}#olho .risco{{display:none}}#olho.on .risco{{display:inline}}
.erro{{background:#fdecec;color:#a12b2b;padding:8px 10px;border-radius:8px}}
</style></head><body><form method="post" action="/oauth/authorize" autocomplete="on">
<h1>Central Fiscal CT Price</h1><p>Entre com o seu login da Central para o painel de notas emitir em seu nome.</p>
{msg}{ocultos}<label>E-mail<input name="email" type="email" required value="{esc(email)}" autocomplete="username"></label>
<label for="senha">Senha</label><div class="campo"><input id="senha" name="senha" type="password" required
autocomplete="current-password"><button type="button" id="olho" title="Mostrar senha" aria-label="Mostrar senha"
aria-pressed="false"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"
aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>
<path class="risco" d="M4 4l16 16"/></svg></button></div>
<label>Código MFA (se tiver)<input name="codigo_mfa" inputmode="numeric" autocomplete="one-time-code"></label>
{sel}<button type="submit">Entrar e autorizar</button></form><script>{JS_OLHO}</script></body></html>"""
    return HTMLResponse(corpo, status_code=200,
                        headers={"Cache-Control": "no-store", "Content-Security-Policy":
                                 f"default-src 'none'; style-src 'unsafe-inline'; script-src '{JS_OLHO_HASH}'; form-action {_form_action()}; "
                                 "frame-ancestors 'none'"})


@router.get("/oauth/authorize", include_in_schema=False)
def autorizar_tela(request: Request, db: Session = Depends(get_db)):
    p = dict(request.query_params)
    _, erro = _validar_pedido(db, p)
    if erro:
        return HTMLResponse(f"<p>{html.escape(erro)}</p>", status_code=400)
    return _pagina(p)


@router.post("/oauth/authorize", include_in_schema=False)
async def autorizar(request: Request, db: Session = Depends(get_db)):
    p = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    c, erro = _validar_pedido(db, p)
    if erro:
        return HTMLResponse(f"<p>{html.escape(erro)}</p>", status_code=400)
    ip = _ip(request)
    rate_limit(f"login:{ip}", 10, 300)
    email = (p.get("email") or "").strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    agora = utcnow()
    if user and user.bloqueado_ate and user.bloqueado_ate > agora:
        return _pagina(p, "Usuário temporariamente bloqueado por tentativas inválidas", email)
    if not user or not user.ativo or not verify_password(p.get("senha") or "", user.password_hash):
        if user:
            user.falhas_login += 1
            if user.falhas_login >= 5:
                user.bloqueado_ate = agora + dt.timedelta(minutes=15)
                user.falhas_login = 0
            audit.registrar(db, "login.falha", user_id=user.id, ip=ip, detalhes={"via": "conector"})
            db.commit()
        return _pagina(p, "E-mail ou senha inválidos", email)
    if user.mfa_secret_enc:
        cod = (p.get("codigo_mfa") or "").strip()
        if not cod or not pyotp.TOTP(decrypt(user.mfa_secret_enc.encode()).decode()).verify(cod, valid_window=1):
            return _pagina(p, "Informe o código MFA do seu aplicativo autenticador", email)
    empresas = _empresas(db, user)
    if not empresas:
        return _pagina(p, "Seu usuário não tem perfil fiscal/admin com acesso a Emissões na Central", email)
    escolhida = next((t for t, _ in empresas if str(t.id) == p.get("tenant_id")), None)
    if escolhida is None:
        if len(empresas) > 1:
            return _pagina(p, "Escolha a empresa", email, empresas)
        escolhida = empresas[0][0]
    user.falhas_login = 0
    code = new_token()
    db.add(OAuthCode(code_hash=token_hash(code), client_id=c.client_id, user_id=user.id, tenant_id=escolhida.id,
                     redirect_uri=p["redirect_uri"], code_challenge=p["code_challenge"], expires_at=agora + CODE_TTL))
    audit.registrar(db, "conector.autorizado", tenant_id=escolhida.id, user_id=user.id, ip=ip,
                    detalhes={"cliente": c.nome or c.client_id})
    db.commit()
    q = {"code": code} | ({"state": p["state"]} if p.get("state") else {})
    sep = "&" if "?" in p["redirect_uri"] else "?"
    return RedirectResponse(p["redirect_uri"] + sep + urlencode(q), status_code=302)


# ================================================================== token
def _pkce_ok(verifier: str, challenge: str) -> bool:
    calc = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return bool(verifier) and consteq(calc, challenge)


def _emitir_tokens(db: Session, client_id: str, user_id, tenant_id) -> dict:
    acc, ref, agora = new_token(), new_token(), utcnow()
    db.add(OAuthToken(access_hash=token_hash(acc), refresh_hash=token_hash(ref), client_id=client_id, user_id=user_id,
                      tenant_id=tenant_id, expires_at=agora + ACCESS_TTL, refresh_expires_at=agora + REFRESH_TTL))
    return {"access_token": acc, "token_type": "Bearer", "expires_in": int(ACCESS_TTL.total_seconds()),
            "refresh_token": ref, "scope": "emissao"}


@router.post("/oauth/token", include_in_schema=False)
async def token(request: Request, db: Session = Depends(get_db)):
    rate_limit(f"oauth-token:{_ip(request)}", 60, 300)
    f = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    agora = utcnow()
    if f.get("grant_type") == "authorization_code":
        cod = db.scalar(select(OAuthCode).where(OAuthCode.code_hash == token_hash(f.get("code") or "")))
        if (cod is None or cod.usado or cod.expires_at < agora or cod.client_id != f.get("client_id")
                or cod.redirect_uri != f.get("redirect_uri")):
            return _erro("invalid_grant", "código inválido, usado ou expirado")
        if not _pkce_ok(f.get("code_verifier") or "", cod.code_challenge):
            return _erro("invalid_grant", "code_verifier não confere (PKCE)")
        cod.usado = True
        out = _emitir_tokens(db, cod.client_id, cod.user_id, cod.tenant_id)
        db.commit()
        return JSONResponse(out, headers={"Cache-Control": "no-store"})
    if f.get("grant_type") == "refresh_token":
        t = db.scalar(select(OAuthToken).where(OAuthToken.refresh_hash == token_hash(f.get("refresh_token") or "")))
        if t is None or t.revogado or t.refresh_expires_at < agora or (f.get("client_id") and f["client_id"] != t.client_id):
            return _erro("invalid_grant", "renovação inválida ou expirada")
        u = db.get(User, t.user_id)
        if not u or not u.ativo:
            return _erro("invalid_grant", "usuário inativo")
        t.revogado = True  # renovação rotativa
        out = _emitir_tokens(db, t.client_id, t.user_id, t.tenant_id)
        db.commit()
        return JSONResponse(out, headers={"Cache-Control": "no-store"})
    return _erro("unsupported_grant_type", "use authorization_code ou refresh_token")


# ================================================================== MCP
def _nao_autorizado(request: Request, motivo: str) -> JSONResponse:
    meta = f"{_base(request)}/.well-known/oauth-protected-resource"
    return JSONResponse({"error": "invalid_token", "error_description": motivo}, status_code=401,
                        headers={"WWW-Authenticate": f'Bearer error="invalid_token", resource_metadata="{meta}"'})


def _ctx_token(request: Request, db: Session) -> Ctx | str:
    h = request.headers.get("authorization") or ""
    if not h.lower().startswith("bearer "):
        return "token ausente"
    t = db.scalar(select(OAuthToken).where(OAuthToken.access_hash == token_hash(h[7:].strip())))
    if t is None or t.revogado or t.expires_at < utcnow():
        return "token inválido ou expirado"
    u = db.get(User, t.user_id)
    m = db.scalar(select(Membership).where(Membership.user_id == t.user_id, Membership.tenant_id == t.tenant_id))
    if not u or not u.ativo or m is None or HIERARQUIA[m.role] < HIERARQUIA["fiscal"] \
            or not permitido(m.role, m.permissoes, "POST", "/api/emissoes"):
        return "usuário sem acesso a Emissões nesta empresa"
    t.ultimo_uso_em = utcnow()
    return Ctx(user=u, session=None, tenant_id=t.tenant_id, role=m.role, ip=request.client.host if request.client else None)


NOTA_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "id da nota no painel (ex.: pd-nf-39ce2a99)"},
        "cnpj": {"type": "string", "description": "CNPJ do prestador (emissor)"},
        "empresa": {"type": "string"}, "prestador": {"type": "string"},
        "tipo": {"type": "string", "description": "servicos ou vendas"},
        "tomadores": {"type": "string", "description": "RAZÃO SOCIAL (CNPJ xx.xxx.xxx/xxxx-xx)"},
        "valor": {"type": "number"}, "descricao": {"type": "string"},
    },
    "required": ["id", "cnpj", "tipo", "tomadores", "valor"],
}
PEDIDO_SCHEMA = {
    "type": "object",
    "properties": {"pedido": {
        "type": "object", "description": "o pedido da fila de execuções do painel, como está gravado",
        "properties": {"id": {"type": "string"}, "comp": {"type": "string", "description": "AAAA-MM"},
                       "por": {"type": "string"}, "passos": {"type": "array", "items": {"type": "object"}},
                       "notas": {"type": "array", "items": NOTA_SCHEMA}},
        "required": ["id", "comp", "notas"]}},
    "required": ["pedido"],
}
FERRAMENTAS = [
    {"name": "emitir_notas_painel", "title": "Emitir as notas do pedido do painel",
     "description": ("Recebe o pedido do botão 'Executar API agora' do painel #9_0 e emite as NFS-e. Sai na hora o que "
                     "não tem nada a conferir; o resto fica aguardando aprovação na Central, com o motivo. Não emite "
                     "duas vezes a mesma nota. Devolve o pedido atualizado (status, resultado, passos e resultados)."),
     "inputSchema": PEDIDO_SCHEMA,
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}},
    {"name": "situacao_pedido_painel", "title": "Situação das notas do pedido do painel",
     "description": "Só consulta: a situação, na Central, de cada nota do pedido (número da NFS-e quando emitida).",
     "inputSchema": PEDIDO_SCHEMA,
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "desistir_notas_painel", "title": "Desistir de notas do pedido do painel",
     "description": ("Desiste das notas indicadas em 'notas' (ids do pedido) que ainda não foram enviadas à Prefeitura: "
                     "são descartadas na Central, sem efeito fiscal. Nota já emitida não é cancelada aqui. Devolve o "
                     "pedido atualizado."),
     "inputSchema": {"type": "object",
                     "properties": {**PEDIDO_SCHEMA["properties"],
                                    "notas": {"type": "array", "minItems": 1, "items": {"type": "string"},
                                              "description": "ids das notas do pedido de que o analista desistiu"}},
                     "required": ["pedido", "notas"]},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False}},
    {"name": "ver_nota_painel", "title": "Ver a nota fiscal emitida",
     "description": ("Só consulta: a NFS-e emitida, pela chave de acesso. Devolve número, situação e as páginas do "
                     "DANFSe em imagem PNG (base64), para mostrar no painel. O documento continua guardado na Central."),
     "inputSchema": {"type": "object",
                     "properties": {"chave": {"type": "string", "pattern": "^[0-9]{50}$",
                                              "description": "chave de acesso da NFS-e (50 dígitos)"}},
                     "required": ["chave"]},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
]


def _pedido(args: dict) -> dict:
    p = args.get("pedido")
    if not isinstance(p, dict) or not isinstance(p.get("notas"), list) or not p.get("id"):
        raise ValueError("informe o pedido com id, comp e notas")
    if len(p["notas"]) > 200:
        raise ValueError("no máximo 200 notas por pedido")
    return p


def _ver_nota(db: Session, ctx: Ctx, args: dict) -> dict:
    """A nota da empresa do usuário, em imagem. Mesma permissão do download na Central; fica na auditoria."""
    chave = args.get("chave")
    if not isinstance(chave, str) or not re.fullmatch(r"[0-9]{50}", chave):
        raise ValueError("informe a chave de acesso da NFS-e (50 dígitos)")
    doc = db.scalar(select(FiscalDocument).where(FiscalDocument.tenant_id == ctx.tenant_id,
                                                 FiscalDocument.chave_acesso == chave,
                                                 FiscalDocument.status.in_(("autorizado", "cancelado"))))
    if doc is None:
        raise ValueError("esta nota não está na Central Fiscal")
    try:
        paginas = danfse.imagens(storage.read(obter_danfse(db, doc)))
    except DanfseIndisponivel as e:
        raise ValueError(f"o PDF desta nota não está disponível: {e}") from None
    audit.registrar(db, "documento.visto_no_painel", tenant_id=ctx.tenant_id, user_id=ctx.user.id, ip=ctx.ip,
                    entidade="fiscal_document", entidade_id=doc.id)
    out = {"numero": doc.numero_nfse, "chave": chave, "situacao": doc.status,
           "paginas": [base64.b64encode(p).decode() for p in paginas]}
    db.commit()
    return out


def _chamar(db: Session, ctx: Ctx, nome: str, args: dict, espera_s: float) -> dict:
    p = _pedido(args)
    if nome == "situacao_pedido_painel":
        return ep.atualizar_pedido(p, ep.consultar_pedido(db, ctx, p))
    if nome == "desistir_notas_painel":
        ids = args.get("notas")
        do_pedido = {str(n.get("id")) for n in p["notas"] if isinstance(n, dict)}
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i in do_pedido for i in ids):
            raise ValueError("informe em 'notas' os ids das notas deste pedido de que quer desistir")
        return ep.atualizar_pedido(p, ep.desistir_notas(db, ctx, p, list(dict.fromkeys(ids))))
    visto = db.scalar(select(AuditLog.id).where(AuditLog.tenant_id == ctx.tenant_id, AuditLog.acao == "conector.pedido",
                                                AuditLog.detalhes["pedido"].as_string() == str(p["id"])).limit(1))
    res = ep.processar_pedido(db, ctx, p, clique_novo=visto is None)
    audit.registrar(db, "conector.pedido", tenant_id=ctx.tenant_id, user_id=ctx.user.id, ip=ctx.ip,
                    detalhes={"pedido": p.get("id"), "notas": len(p["notas"]),
                              "situacao": {k: v.get("st") for k, v in res.items()}})
    db.commit()
    limite = time.monotonic() + espera_s
    while espera_s > 0 and any(r.get("st") == "emitindo" for r in res.values()) and time.monotonic() < limite:
        time.sleep(2)
        db.expire_all()
        res = ep.consultar_pedido(db, ctx, p)
    return ep.atualizar_pedido(p, res)


def _resposta(mid, result=None, erro: tuple[int, str] | None = None) -> dict:
    if erro:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": erro[0], "message": erro[1]}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _mensagem(db: Session, ctx: Ctx, msg: dict) -> dict | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _resposta(msg.get("id") if isinstance(msg, dict) else None, erro=(-32600, "requisição inválida"))
    mid, metodo, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:  # notificação (notifications/initialized etc.)
        return None
    if metodo == "initialize":
        v = params.get("protocolVersion")
        return _resposta(mid, {"protocolVersion": v if v in VERSOES_MCP else VERSOES_MCP[0],
                               "capabilities": {"tools": {"listChanged": False}},
                               "serverInfo": {"name": "central-fiscal-ctprice", "title": "Central Fiscal CT Price",
                                              "version": "1.0.0"},
                               "instructions": "Emissão de NFS-e da CT Price a partir do painel #9_0."})
    if metodo == "ping":
        return _resposta(mid, {})
    if metodo == "tools/list":
        return _resposta(mid, {"tools": FERRAMENTAS})
    if metodo == "tools/call":
        nome = params.get("name")
        if nome not in {f["name"] for f in FERRAMENTAS}:
            return _resposta(mid, erro=(-32602, f"ferramenta desconhecida: {nome}"))
        try:
            if nome == "ver_nota_painel":  # só no texto: repetir a imagem no structuredContent dobraria a resposta
                nota = _ver_nota(db, ctx, params.get("arguments") or {})
                return _resposta(mid, {"content": [{"type": "text", "text": json.dumps({"nota": nota})}], "isError": False})
            out = _chamar(db, ctx, nome, params.get("arguments") or {}, ESPERA_EMISSAO_S)
        except ValueError as e:
            db.rollback()
            return _resposta(mid, {"content": [{"type": "text", "text": str(e)}], "isError": True})
        return _resposta(mid, {"content": [{"type": "text", "text": json.dumps({"pedido": out}, ensure_ascii=False)}],
                               "structuredContent": {"pedido": out}, "isError": False})
    return _resposta(mid, erro=(-32601, f"método não suportado: {metodo}"))


@router.post("/mcp", include_in_schema=False)
async def mcp(request: Request, db: Session = Depends(get_db)):
    ctx = _ctx_token(request, db)
    if isinstance(ctx, str):
        return _nao_autorizado(request, ctx)
    db.commit()
    try:
        corpo = await request.json()
    except Exception:
        return JSONResponse(_resposta(None, erro=(-32700, "JSON inválido")), status_code=400)
    from starlette.concurrency import run_in_threadpool
    if isinstance(corpo, list):
        saidas = [r for r in [await run_in_threadpool(_mensagem, db, ctx, m) for m in corpo] if r is not None]
        return JSONResponse(saidas) if saidas else Response(status_code=202)
    r = await run_in_threadpool(_mensagem, db, ctx, corpo)
    return JSONResponse(r) if r is not None else Response(status_code=202)


@router.get("/mcp", include_in_schema=False)
@router.delete("/mcp", include_in_schema=False)
def mcp_sem_stream():
    return Response(status_code=405, headers={"Allow": "POST"})

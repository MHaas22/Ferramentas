from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from .api import (auth, automacao, cadastros, catalogo_nacional, cnpj, conector, dfe, emissoes, fiscal, importacao,
                  importacao_cadastros, nota_publica, pedidos, revisao, painel_notas, recorrencias, relatorios)
from .config import get_settings
from .db import get_engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

s = get_settings()
app = FastAPI(title=s.app_name, version="1.0.0", docs_url="/api/docs" if s.app_env != "producao" else None,
              redoc_url=None, openapi_url="/api/openapi.json" if s.app_env != "producao" else None)

app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in s.allowed_origins.split(",") if o.strip()],
                   allow_credentials=True, allow_methods=["GET", "POST", "PUT", "DELETE"],
                   allow_headers=["Content-Type", "X-CSRF-Token", "X-Tenant-Id"])


@app.middleware("http")
async def seguranca(request: Request, call_next):
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > (s.max_upload_mb + 1) * 1024 * 1024:
        return JSONResponse({"detail": "Requisição muito grande"}, status_code=413)
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    if s.cookie_secure:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


# Rotas dos módulos NF-e/NFC-e/CT-e/MDF-e (desligados enquanto MODULOS_DFE_HABILITADOS=false)
_ROTAS_DFE = re.compile(r"^/api/(dfe|transporte|recebidos|produtos|transportadores|veiculos|regras-fiscais|capacidades"
                        r"|relatorios/(dfe|contabil)|emissores/[^/]+/habilitacoes)(/|\.|-|$)")


@app.middleware("http")
async def modulos_desligados(request: Request, call_next):
    if not get_settings().modulos_dfe_habilitados and _ROTAS_DFE.match(request.url.path):
        return JSONResponse({"detail": "Módulo desativado: nesta fase a Central opera apenas NFS-e Nacional"},
                            status_code=404)
    return await call_next(request)


for r in (auth.router, cadastros.router, recorrencias.router, emissoes.router, importacao_cadastros.router,
          importacao.router, relatorios.router,
          fiscal.router, dfe.router, cnpj.router, catalogo_nacional.router, revisao.router, automacao.router,
          painel_notas.router, conector.router, nota_publica.router,
          pedidos.router):
    app.include_router(r)


@app.on_event("startup")
def _catalogo():
    from .db import SessionLocal
    from .fiscal import catalogo
    try:
        with SessionLocal() as db:
            catalogo.sincronizar(db)
            db.commit()
    except Exception:  # banco ainda sem migração: o worker/CLI sincroniza depois
        logging.getLogger("ctprice").warning("Catálogo fiscal não sincronizado na inicialização")


@app.get("/api/health")
def health():
    with get_engine().connect() as c:
        c.execute(text("select 1"))
    return {"ok": True, "ambiente": s.app_env}


# Frontend compilado (single container). Em desenvolvimento use o Vite (porta 5173).
DIST = Path(os.getenv("FRONTEND_DIST", Path(__file__).resolve().parents[2] / "frontend" / "dist"))
if DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")
    if (DIST / "brand").is_dir():
        app.mount("/brand", StaticFiles(directory=DIST / "brand"), name="brand")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Não encontrado"}, status_code=404)
        return FileResponse(DIST / "index.html")

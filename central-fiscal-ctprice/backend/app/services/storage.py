"""Armazenamento privado de XML/PDF (fora da pasta pública do frontend).

Arquivos são gravados uma única vez (modo exclusivo) e nunca sobrescritos:
o XML assinado da DPS é imutável e seu SHA-256 é gravado no banco antes da transmissão.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from ..config import get_settings


def root() -> Path:
    p = Path(get_settings().storage_dir).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _safe(rel: str) -> Path:
    base = root()
    full = (base / rel).resolve()
    if base not in full.parents and full != base:
        raise ValueError("Caminho fora do armazenamento")
    return full


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_once(rel: str, data: bytes) -> str:
    full = _safe(rel)
    full.parent.mkdir(parents=True, exist_ok=True)
    if full.exists():
        if full.read_bytes() == data:
            return rel
        raise FileExistsError(f"Arquivo imutável já existe com conteúdo diferente: {rel}")
    fd = os.open(full, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return rel


def write_new_version(rel: str, data: bytes) -> str:
    """Grava retornos do fisco (procNFe, XML da NFS-e, retornos de evento) sem sobrescrever.

    Um retorno pode ser obtido duas vezes para o mesmo documento (ex.: queda depois de gravar o
    arquivo e antes do commit, seguida de consulta). O segundo retorno costuma diferir só no
    horário de recebimento; em vez de travar o documento, guarda-se uma nova versão ao lado
    (sufixo -v2, -v3...). Nenhuma versão anterior é apagada ou alterada.
    """
    try:
        return write_once(rel, data)
    except FileExistsError:
        stem, dot, ext = rel.rpartition(".")
        if not dot:
            stem, ext = rel, ""
        for n in range(2, 1000):
            cand = f"{stem}-v{n}.{ext}" if ext else f"{stem}-v{n}"
            try:
                return write_once(cand, data)
            except FileExistsError:
                continue
        raise


def read(rel: str) -> bytes:
    return _safe(rel).read_bytes()


def exists(rel: str | None) -> bool:
    return bool(rel) and _safe(rel).exists()

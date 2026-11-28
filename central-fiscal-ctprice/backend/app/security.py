"""Senhas, tokens de sessão, criptografia em repouso e validações de documentos."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings

_ph = PasswordHasher()


def hash_password(pw: str) -> str:
    if len(pw) < 10:
        raise ValueError("A senha deve ter ao menos 10 caracteres.")
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, pw)
    except (VerifyMismatchError, Exception):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def consteq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


# ----------------------------------------------------------------- criptografia em repouso
class MasterKeyMissing(RuntimeError):
    pass


def _fernet() -> Fernet:
    key = get_settings().master_key
    if not key:
        raise MasterKeyMissing("MASTER_KEY não configurada: não é possível guardar/ler certificados.")
    return Fernet(key.encode())


def encrypt(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def decrypt(token: bytes) -> bytes:
    try:
        return _fernet().decrypt(token)
    except InvalidToken as e:  # chave errada ou dado corrompido
        raise MasterKeyMissing("Falha ao descriptografar: MASTER_KEY incorreta.") from e


# ----------------------------------------------------------------- CPF / CNPJ
_ONLY = re.compile(r"[^0-9A-Za-z]")


def limpar_documento(v: str | None) -> str:
    """Remove pontuação preservando zeros à esquerda e letras (CNPJ alfanumérico)."""
    if v is None:
        return ""
    return _ONLY.sub("", str(v)).upper()


def limpar_telefone(v: str | None) -> str | None:
    """Telefone só com dígitos (XSD da DPS: [0-9]{6,20}); '(67) 3313-7300' -> '6733137300'."""
    d = re.sub(r"\D", "", str(v or ""))
    return d or None


def cpf_valido(cpf: str) -> bool:
    if not re.fullmatch(r"\d{11}", cpf) or cpf == cpf[0] * 11:
        return False
    for n in (9, 10):
        s = sum(int(cpf[i]) * ((n + 1) - i) for i in range(n))
        d = (s * 10) % 11 % 10
        if d != int(cpf[n]):
            return False
    return True


def cnpj_valido(cnpj: str) -> bool:
    """Valida CNPJ numérico e alfanumérico (IN RFB 2.229/2024: 12 posições A-Z0-9 + 2 DV numéricos).

    Valor de cada caractere = código ASCII − 48 (para dígitos coincide com o próprio dígito).
    """
    if not re.fullmatch(r"[0-9A-Z]{12}\d{2}", cnpj) or cnpj == cnpj[0] * 14:
        return False
    vals = [ord(c) - 48 for c in cnpj]

    def dv(n: int) -> int:
        pesos = list(range(n - 7, 1, -1)) + list(range(9, 1, -1))
        s = sum(v * p for v, p in zip(vals[:n], pesos))
        r = s % 11
        return 0 if r < 2 else 11 - r

    return dv(12) == vals[12] and dv(13) == vals[13]


def tipo_documento(doc: str) -> str | None:
    if len(doc) == 11 and cpf_valido(doc):
        return "CPF"
    if len(doc) == 14 and cnpj_valido(doc):
        return "CNPJ"
    return None

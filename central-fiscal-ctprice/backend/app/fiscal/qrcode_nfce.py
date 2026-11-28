"""QR Code da NFC-e.

Versão 2 (NT 2015.002 e atualizações — CONFIRMAR versão exigida por MS):
  online : URL?p=chave|2|tpAmb|cIdToken|cHashQRCode
           cHashQRCode = SHA1(chave|2|tpAmb|cIdToken + CSC) em hexadecimal maiúsculo
  offline: URL?p=chave|2|tpAmb|dia|vNF|digVal|cIdToken|cHashQRCode
           digVal = DigestValue da assinatura convertido para hexadecimal
           cHashQRCode = SHA1(chave|2|tpAmb|dia|vNF|digVal|cIdToken + CSC)
Outras versões são bloqueadas até implementação e teste.
"""
from __future__ import annotations

import base64
import hashlib

from .adapters.base import BloqueioFiscal

VERSOES_SUPORTADAS = ("2",)


def montar(versao: str, url_qr: str, chave: str, tp_amb: str, csc_id: str, csc: str, *, offline: bool = False,
           dia: str | None = None, v_nf: str | None = None, digest_b64: str | None = None) -> str:
    if versao not in VERSOES_SUPORTADAS:
        raise BloqueioFiscal(f"QR Code versão {versao} não implementada/validada. Versões suportadas: {VERSOES_SUPORTADAS}")
    if not csc or not csc_id:
        raise BloqueioFiscal("CSC/ID do CSC não configurado para o emissor (NFC-e)")
    id_token = str(int(csc_id))
    if offline:
        if not (dia and v_nf and digest_b64):
            raise ValueError("QR offline exige dia, vNF e DigestValue")
        # Manual NFC-e / XSD (QR v2 offline): DigestValue em hexadecimal = os 28 caracteres base64 convertidos
        # byte a byte em hex (56 dígitos), e não o resumo binário decodificado (40 dígitos).
        dig_hex = digest_b64.strip().encode("ascii").hex().upper()
        dados = f"{chave}|2|{tp_amb}|{dia}|{v_nf}|{dig_hex}|{id_token}"
    else:
        dados = f"{chave}|2|{tp_amb}|{id_token}"
    h = hashlib.sha1((dados + csc).encode()).hexdigest().upper()
    sep = "&" if "?" in url_qr else "?"
    return f"{url_qr}{sep}p={dados}|{h}"


def svg(conteudo: str) -> str:
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(conteudo, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    return img.to_string(encoding="unicode")

"""XMLDSig enveloped, implementação própria (bibliotecas atuais recusam SHA-1 e não fixam o perfil exato).

- DF-e SEFAZ (NF-e/NFC-e/CT-e/MDF-e, eventos, inutilização), MOC: RSA-SHA1, digest SHA-1, C14N 1.0 inclusiva,
  transforms enveloped + C14N.
- NFS-e Nacional (DPS e pedRegEvento): C14N EXCLUSIVA obrigatória na prática — a validação da SEFIN rejeita a
  inclusiva (E0714); RSA-SHA256/SHA-256 (o mesmo perfil que a SEFIN usa ao assinar a NFS-e).
Em ambos: X509Certificate do certificado final em KeyInfo, Signature sem prefixo, irmã do elemento assinado.
"""
from __future__ import annotations

import base64
import copy
import hashlib

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from lxml import etree

DS = "http://www.w3.org/2000/09/xmldsig#"
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
EXC_C14N = "http://www.w3.org/2001/10/xml-exc-c14n#"
ALG = {"sha1": (DS + "rsa-sha1", DS + "sha1", hashlib.sha1, hashes.SHA1),
       "sha256": ("http://www.w3.org/2001/04/xmldsig-more#rsa-sha256", "http://www.w3.org/2001/04/xmlenc#sha256",
                  hashlib.sha256, hashes.SHA256)}


class AssinaturaInvalida(ValueError):
    pass


def _c14n(el, exclusivo: bool = False) -> bytes:
    if exclusivo:
        return etree.tostring(el, method="c14n", exclusive=True, with_comments=False)
    # C14N 1.0 inclusiva de SUBÁRVORE: o lxml 6.2.1 / libxml2 2.11.9 emite xmlns="" indevido nos netos
    # (ex.: <ide><cUF xmlns="">), o que muda o DigestValue — a SEFAZ-MS rejeitou com 297 em 08/12/2026 e o .NET
    # SignedXml também acusa falha. Canonicalizar uma cópia independente (que leva as declarações de namespace
    # em escopo) produz a saída correta da especificação.
    return etree.tostring(copy.deepcopy(el), method="c14n", exclusive=False, with_comments=False)


def _cert_b64(cert_pem: bytes) -> str:
    c = x509.load_pem_x509_certificate(cert_pem)
    return base64.b64encode(c.public_bytes(serialization.Encoding.DER)).decode()


def assinar(elemento_assinado, key_pem: bytes, cert_pem: bytes, alg: str = "sha1", exclusivo: bool = False):
    """Assina `elemento_assinado` (que tem atributo Id) e anexa <Signature> ao elemento pai."""
    ident = elemento_assinado.get("Id")
    if not ident:
        raise ValueError("Elemento sem atributo Id")
    return _anexar(elemento_assinado.getparent(), elemento_assinado, "#" + ident, key_pem, cert_pem, alg, exclusivo)


def assinar_documento(raiz, key_pem: bytes, cert_pem: bytes, alg: str = "sha1", exclusivo: bool = False):
    """Assina a mensagem inteira (URI vazia) e põe a <Signature> como último filho da raiz."""
    return _anexar(raiz, raiz, "", key_pem, cert_pem, alg, exclusivo)


def _anexar(pai, alvo, uri: str, key_pem: bytes, cert_pem: bytes, alg: str, exclusivo: bool):
    sig_alg, dig_alg, hfn, hcls = ALG[alg]
    c14n_uri = EXC_C14N if exclusivo else C14N
    digest = base64.b64encode(hfn(_c14n(alvo, exclusivo)).digest()).decode()
    sig = etree.SubElement(pai, f"{{{DS}}}Signature", nsmap={None: DS})
    si = etree.SubElement(sig, f"{{{DS}}}SignedInfo")
    etree.SubElement(si, f"{{{DS}}}CanonicalizationMethod", Algorithm=c14n_uri)
    etree.SubElement(si, f"{{{DS}}}SignatureMethod", Algorithm=sig_alg)
    ref = etree.SubElement(si, f"{{{DS}}}Reference", URI=uri)
    tr = etree.SubElement(ref, f"{{{DS}}}Transforms")
    etree.SubElement(tr, f"{{{DS}}}Transform", Algorithm=DS + "enveloped-signature")
    etree.SubElement(tr, f"{{{DS}}}Transform", Algorithm=c14n_uri)
    etree.SubElement(ref, f"{{{DS}}}DigestMethod", Algorithm=dig_alg)
    etree.SubElement(ref, f"{{{DS}}}DigestValue").text = digest
    key = serialization.load_pem_private_key(key_pem, password=None)
    valor = key.sign(_c14n(si, exclusivo), padding.PKCS1v15(), hcls())
    etree.SubElement(sig, f"{{{DS}}}SignatureValue").text = base64.b64encode(valor).decode()
    ki = etree.SubElement(sig, f"{{{DS}}}KeyInfo")
    xd = etree.SubElement(ki, f"{{{DS}}}X509Data")
    etree.SubElement(xd, f"{{{DS}}}X509Certificate").text = _cert_b64(cert_pem)
    return sig


def verificar(raiz, cert_pem: bytes | None = None) -> x509.Certificate:
    """Verifica a primeira assinatura do documento (digest + valor). Retorna o certificado usado.
    Sem cert_pem, usa o certificado embutido (confere integridade, não a cadeia ICP-Brasil)."""
    sig = raiz.find(f".//{{{DS}}}Signature")
    if sig is None:
        raise AssinaturaInvalida("Documento sem assinatura")
    si = sig.find(f"{{{DS}}}SignedInfo")
    ref = si.find(f"{{{DS}}}Reference")
    uri = ref.get("URI", "")[1:]
    if uri:
        alvo = raiz.xpath("//*[@Id=$i]", i=uri)
    else:  # mensagem inteira, sem a própria assinatura
        copia = copy.deepcopy(raiz)
        s = copia.find(f"{{{DS}}}Signature")
        alvo = [copia] if s is not None else []
        if alvo:
            copia.remove(s)
    if not alvo:
        raise AssinaturaInvalida("Elemento referenciado não encontrado")
    exc_si = si.find(f"{{{DS}}}CanonicalizationMethod").get("Algorithm", "").startswith(EXC_C14N)
    exc_ref = any(t.get("Algorithm", "").startswith(EXC_C14N) for t in ref.iter(f"{{{DS}}}Transform"))
    dig_alg = ref.find(f"{{{DS}}}DigestMethod").get("Algorithm")
    hfn = hashlib.sha1 if dig_alg.endswith("sha1") else hashlib.sha256
    if base64.b64encode(hfn(_c14n(alvo[0], exc_ref)).digest()).decode() != ref.findtext(f"{{{DS}}}DigestValue").strip():
        raise AssinaturaInvalida("DigestValue não confere (conteúdo alterado)")
    if cert_pem:
        cert = x509.load_pem_x509_certificate(cert_pem)
    else:
        b64 = sig.findtext(f".//{{{DS}}}X509Certificate")
        if not b64:
            raise AssinaturaInvalida("Certificado ausente na assinatura")
        cert = x509.load_der_x509_certificate(base64.b64decode(b64))
    sm = si.find(f"{{{DS}}}SignatureMethod").get("Algorithm")
    hcls = hashes.SHA1 if sm.endswith("sha1") else hashes.SHA256
    try:
        cert.public_key().verify(base64.b64decode(sig.findtext(f"{{{DS}}}SignatureValue")), _c14n(si, exc_si),
                                 padding.PKCS1v15(), hcls())
    except Exception as e:
        raise AssinaturaInvalida("SignatureValue inválido") from e
    return cert


def digest_value(raiz) -> str:
    return raiz.findtext(f".//{{{DS}}}DigestValue")

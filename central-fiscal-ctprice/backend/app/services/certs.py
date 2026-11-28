"""Certificado A1 (PKCS#12): leitura, verificação de validade/titularidade e assinatura XMLDSig.

Assinatura enveloped, C14N 1.0 (http://www.w3.org/TR/2001/REC-xml-c14n-20010315), referência ao Id do infDPS.
Algoritmo configurável (NFSE_ASSINATURA_ALGORITMO): "sha256" (padrão, RSA-SHA256/SHA-256) ou "sha1"
(RSA-SHA1/SHA-1, usado por bibliotecas como nfse-php e nfelib). CONFIRMAR na produção restrita qual a SEFIN aceita.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from lxml import etree
from signxml import XMLSigner, XMLVerifier, methods

C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
OID_CNPJ_ICP = "2.16.76.1.3.3"  # otherName com CNPJ em certificados ICP-Brasil (e-CNPJ)


class CertificadoInvalido(ValueError):
    pass


@dataclass
class CertInfo:
    subject: str
    cnpj: str | None
    not_before: dt.datetime
    not_after: dt.datetime
    fingerprint: str


@dataclass
class CertMaterial:
    key_pem: bytes
    cert_pem: bytes
    chain_pem: bytes
    info: CertInfo


def _cnpj_do_cert(cert: x509.Certificate) -> str | None:
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        for gn in san:
            if isinstance(gn, x509.OtherName) and gn.type_id.dotted_string == OID_CNPJ_ICP:
                m = re.search(rb"([0-9A-Z]{12}\d{2})", gn.value)
                if m:
                    return m.group(1).decode()
    except x509.ExtensionNotFound:
        pass
    cns = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    if cns:
        m = re.search(r":([0-9A-Z]{12}\d{2})$", cns[0].value)
        if m:
            return m.group(1)
    return None


def carregar_pfx(pfx: bytes, senha: str) -> CertMaterial:
    try:
        key, cert, chain = pkcs12.load_key_and_certificates(pfx, senha.encode())
    except Exception as e:  # senha errada / arquivo inválido — sem detalhes sensíveis
        raise CertificadoInvalido("Não foi possível abrir o certificado (arquivo ou senha inválidos).") from e
    if key is None or cert is None:
        raise CertificadoInvalido("O arquivo não contém chave privada e certificado.")
    info = CertInfo(
        subject=cert.subject.rfc4514_string()[:400],
        cnpj=_cnpj_do_cert(cert),
        not_before=cert.not_valid_before_utc,
        not_after=cert.not_valid_after_utc,
        fingerprint=cert.fingerprint(hashes.SHA256()).hex(),
    )
    return CertMaterial(
        key_pem=key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()),
        cert_pem=cert.public_bytes(serialization.Encoding.PEM),
        chain_pem=b"".join(c.public_bytes(serialization.Encoding.PEM) for c in (chain or [])),
        info=info,
    )


def verificar_uso(info: CertInfo, cnpj_emissor: str, agora: dt.datetime | None = None) -> None:
    agora = agora or dt.datetime.now(dt.timezone.utc)
    if agora < info.not_before:
        raise CertificadoInvalido("Certificado ainda não é válido.")
    if agora > info.not_after:
        raise CertificadoInvalido(f"Certificado vencido em {info.not_after:%d/%m/%Y}.")
    if info.cnpj and info.cnpj[:8] != cnpj_emissor[:8]:
        # Mesma raiz (matriz/filial) é aceita; outra raiz exige procuração eletrônica no portal.
        raise CertificadoInvalido("O CNPJ do certificado não pertence ao emissor (raiz diferente).")


def assinar(xml: etree._Element, ref_id: str, mat: CertMaterial) -> etree._Element:
    from ..config import get_settings
    if get_settings().nfse_assinatura_algoritmo == "sha1":
        from ..fiscal import dsig
        alvo = xml.find(f".//*[@Id='{ref_id}']")
        dsig.assinar(alvo, mat.key_pem, mat.cert_pem, alg="sha1")
        return xml
    signer = XMLSigner(method=methods.enveloped, signature_algorithm="rsa-sha256",
                       digest_algorithm="sha256", c14n_algorithm=C14N)
    signer.namespaces = {None: "http://www.w3.org/2000/09/xmldsig#"}
    return signer.sign(xml, key=mat.key_pem, cert=mat.cert_pem, reference_uri="#" + ref_id, id_attribute="Id")


def verificar_assinatura(xml: etree._Element, cert_pem: bytes) -> None:
    metodo = xml.find(".//{http://www.w3.org/2000/09/xmldsig#}SignatureMethod")
    if metodo is not None and metodo.get("Algorithm", "").endswith("rsa-sha1"):
        from ..fiscal import dsig
        dsig.verificar(xml, cert_pem)
        return
    XMLVerifier().verify(xml, x509_cert=cert_pem, id_attribute="Id", expect_references=1)


# ------------------------------------------------------------------- certificados de teste
def gerar_pfx_teste(cnpj: str, senha: str, *, dias: int = 365, inicio: dt.datetime | None = None,
                    nome: str = "EMPRESA TESTE") -> bytes:
    """Gera um PKCS#12 AUTOASSINADO apenas para testes e para o ambiente simulado.
    Não tem validade jurídica e não é aceito pelo Sistema Nacional."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    inicio = inicio or (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1))
    nm = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{nome}:{cnpj}"),
                    x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SIMULACAO SEM VALOR")])
    cert = (x509.CertificateBuilder().subject_name(nm).issuer_name(nm).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(inicio)
            .not_valid_after(inicio + dt.timedelta(days=dias)).sign(key, hashes.SHA256()))
    return pkcs12.serialize_key_and_certificates(
        b"teste", key, cert, None, serialization.BestAvailableEncryption(senha.encode()))


def material_simulacao(storage_root: Path) -> CertMaterial:
    """Certificado autoassinado persistente usado só pelo ambiente 'simulado'."""
    p = storage_root / "_simulacao" / "cert-simulacao.p12"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(gerar_pfx_teste("00000000000000", "simulacao", dias=3650, nome="SIMULACAO CT PRICE"))
    return carregar_pfx(p.read_bytes(), "simulacao")


def fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

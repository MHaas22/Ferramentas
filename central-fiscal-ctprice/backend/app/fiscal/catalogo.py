"""Catálogo de documentos fiscais (docs/MODELOS.md) e sincronização da matriz de capacidades.

Catálogo NÃO significa autorização disponível. Somente modelos com adaptador implementado
têm operações; os demais ficam integralmente bloqueados.

Campos controlados pelo código: nome, versão, adaptador, operações, testes_locais, fonte, pendência.
Campos controlados por pessoas (auditados): homologação comprovada e produção habilitada.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models_fiscal import FiscalCapability

F_NFSE = "https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/documentacao-atual"
F_NFE = "https://www.nfe.fazenda.gov.br/portal (MOC 7.0, NT vigentes, esquemas PL); https://www.dfe.ms.gov.br/"
PEND_PADRAO = ("Adaptador não implementado. Validar disponibilidade oficial, versão do leiaute, número do "
               "modelo, credenciamento e canal de autorização antes de implementar.")

CATALOGO: list[dict] = [
    {"modelo": "NFSE", "nome": "NFS-e Nacional (DPS)", "uf": "BR", "versao_leiaute": "1.00 (confirmar)",
     "adaptador": "nfse_nacional", "recorrencia_permitida": True, "contingencia_permitida": False, "testes_locais": True,
     "operacoes": ["validate", "build", "sign", "submit", "reconcile", "query", "event:cancelamento", "render:danfse_oficial"],
     "fonte": F_NFSE,
     "pendencia": "XSD/Swagger vigentes não conferidos (sem acesso ao gov.br no desenvolvimento); IBS/CBS e retenções "
                  "federais não serializados; homologação não executada."},
    {"modelo": "55", "nome": "NF-e", "uf": "MS", "versao_leiaute": "4.00",
     "adaptador": "nfe_ms", "recorrencia_permitida": False, "contingencia_permitida": False, "testes_locais": True,
     "operacoes": ["validate", "build", "sign", "submit", "reconcile", "query", "event:110111", "event:110110",
                   "inutilizar", "render:danfe", "distribuir", "devolucao"],
     "fonte": F_NFE,
     "pendencia": "XSD do pacote de liberação vigente não carregado; URLs SEFAZ/MS a confirmar; grupo IBS/CBS "
                  "(RTC) não serializado; contingência SVC e manifestação do destinatário não implementadas; DANFE em HTML "
                  "não conferido com o MOC; grupos de ICMS limitados (00/10/20/40/41/50/60, SN 101/102/103/300/400/500)."},
    {"modelo": "65", "nome": "NFC-e", "uf": "MS", "versao_leiaute": "4.00",
     "adaptador": "nfce_ms", "recorrencia_permitida": False, "contingencia_permitida": True, "testes_locais": True,
     "operacoes": ["validate", "build", "sign", "submit", "reconcile", "query", "event:110111", "inutilizar",
                   "render:danfce", "qrcode:2", "contingencia:offline"],
     "fonte": F_NFE,
     "pendencia": "QR Code versão 2 implementado — confirmar versão exigida por MS (versão 3 bloqueada); URLs de "
                  "consulta MS a confirmar; CSC obtido no portal SEFAZ/MS; regras de contingência offline da UF a confirmar."},
]
for modelo, nome, uf in [
    ("57", "CT-e", "MS"), ("67", "CT-e OS", "MS"), ("58", "MDF-e", "MS"), ("63", "BP-e", "MS"),
    ("64", "GTV-e", "MS"), ("62", "NFCom", "MS"), ("66", "NF3-e", "MS"), ("75", "NFAg", "MS"),
    ("76", "NFGas", "MS"), ("77", "NF-e ABI (alienação de imóveis)", "MS"), ("99", "DC-e", "MS"),
    ("NFSE_VIA", "NFS-e Via", "BR"), ("NFAE", "NFA-e / produtor rural", "MS"), ("DERE", "DeRE", "BR"),
    ("DUIMP", "Duimp / DIR (aduaneiro)", "BR"),
]:
    extra = ""
    if modelo in ("75", "76", "77", "99", "NFSE_VIA"):
        extra = " Número do modelo e cronograma a validar em fonte oficial atual."
    if modelo in ("NFAE",):
        extra = " Não presumir API: verificar modalidade e canal da UF."
    if modelo in ("DERE", "DUIMP"):
        extra = " Não é nota fiscal; integração futura por canal oficial."
    CATALOGO.append({"modelo": modelo, "nome": nome, "uf": uf, "versao_leiaute": None, "adaptador": None,
                     "recorrencia_permitida": False, "contingencia_permitida": False, "testes_locais": False,
                     "operacoes": [], "fonte": "docs/especificacao/docs/MODELOS.md", "pendencia": PEND_PADRAO + extra})

CAMPOS_CODIGO = ("nome", "versao_leiaute", "adaptador", "operacoes", "recorrencia_permitida",
                 "contingencia_permitida", "testes_locais", "fonte", "pendencia")


def sincronizar(db: Session) -> int:
    n = 0
    for item in CATALOGO:
        cap = db.scalar(select(FiscalCapability).where(FiscalCapability.modelo == item["modelo"],
                                                       FiscalCapability.uf == item["uf"]))
        if cap is None:
            cap = FiscalCapability(modelo=item["modelo"], uf=item["uf"])
            db.add(cap)
            n += 1
        for k in CAMPOS_CODIGO:
            setattr(cap, k, item[k])
        if not item["adaptador"]:
            cap.producao_habilitada = False
    db.flush()
    return n


def capacidade(db: Session, modelo: str, uf: str) -> FiscalCapability | None:
    return db.scalar(select(FiscalCapability).where(FiscalCapability.modelo == modelo,
                                                    FiscalCapability.uf.in_((uf, "BR"))))

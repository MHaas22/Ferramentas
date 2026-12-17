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
F_CTE = "https://www.cte.fazenda.gov.br/portal (MOC CT-e 4.00, webServices.aspx)"
F_MDFE = "https://dfe-portal.svrs.rs.gov.br/MDFe (MOC MDF-e 3.00, Servicos)"
PEND_PADRAO = ("Adaptador não implementado. Validar disponibilidade oficial, versão do leiaute, número do "
               "modelo, credenciamento e canal de autorização antes de implementar.")

CATALOGO: list[dict] = [
    {"modelo": "NFSE", "nome": "NFS-e Nacional (DPS)", "uf": "BR", "versao_leiaute": "1.01",
     "adaptador": "nfse_nacional", "recorrencia_permitida": True, "contingencia_permitida": False, "testes_locais": True,
     "operacoes": ["validate", "build", "sign", "submit", "reconcile", "query", "event:cancelamento", "render:danfse_oficial"],
     "fonte": F_NFSE,
     "pendencia": "DPS 1.01 validada contra XSD de referência (28/11/2026). Pendentes: URL base da SEFIN de produção "
                  "restrita, algoritmo de assinatura exigido (sha256|sha1 configurável), DANFSe local (NT 008); "
                  "homologação não executada."},
    {"modelo": "55", "nome": "NF-e", "uf": "MS", "versao_leiaute": "4.00",
     "adaptador": "nfe_ms", "recorrencia_permitida": True, "contingencia_permitida": True, "testes_locais": True,
     "operacoes": ["validate", "build", "sign", "submit", "reconcile", "query", "event:110111", "event:110110",
                   "event:210200", "event:210210", "event:210220", "event:210240", "inutilizar", "render:danfe",
                   "distribuir", "devolucao", "contingencia:svc-rs"],
     "fonte": F_NFE,
     "pendencia": "XML validado contra o PL_010i v1.02 oficial (XSD_DIR, 08/12/2026); URLs SEFAZ/MS, Ambiente Nacional e "
                  "SVC-RS conferidas em 08/12/2026; infRespTec; BA02-35. IBS/CBS (NT 2025.002 v1.60 e NT 2026.005 v1.01) "
                  "serializado: CST 000/200/400/410, gRed, tpRegimeIBSCBS, cAtivSN, gTribSN e IBSCBSTot, alíquotas de "
                  "2026 da LC 214/2025 (UB18/UB37/UB56); regime normal sem IBS/CBS é bloqueado (1115); campos do Simples "
                  "em produção só a partir de 14/12/2026. Demais CST de IBS/CBS (diferimento, monofasia, crédito "
                  "presumido, compra governamental), vItem/vNFTot (2027) e o IBS/CBS na devolução não implementados. "
                  "Contingência SVC-RS (tpEmis=7) e manifestação do destinatário (210200/210210/210220/210240) "
                  "implementadas, não testadas na SEFAZ. DANFE em PDF no leiaute da NT 2026.010. ICMS 00/10/20/30/"
                  "40/41/50/51/60/70/90 e SN 101/102/103/201/202/203/300/400/500/900 (sem FCP-ST, desoneração e "
                  "partilha/DIFAL). Envio síncrono obrigatório em produção em 05/04/2027 (já configurado)."},
    {"modelo": "55", "nome": "NF-e", "uf": "SP", "versao_leiaute": "4.00",
     "adaptador": "nfe_ms", "recorrencia_permitida": True, "contingencia_permitida": True, "testes_locais": True,
     "operacoes": ["validate", "build", "sign", "submit", "reconcile", "query", "event:110111", "event:110110",
                   "event:210200", "event:210210", "event:210220", "event:210240", "inutilizar", "render:danfe",
                   "distribuir", "devolucao", "contingencia:svc-an"],
     "fonte": F_NFE,
     "pendencia": "Mesmo leiaute e gerador da NF-e de MS (PL_010i). URLs da SEFAZ-SP e da SVC-AN (contingência, "
                  "tpEmis=6) conferidas em 17/12/2026 na 'Relação de Serviços Web' do Portal NF-e. Homologação na "
                  "SEFAZ-SP ainda não executada: a produção só abre depois dela. Regras tributárias com UF de origem "
                  "SP (alíquota interna de SP) precisam ser cadastradas por emissor."},
    {"modelo": "65", "nome": "NFC-e", "uf": "MS", "versao_leiaute": "4.00",
     "adaptador": "nfce_ms", "recorrencia_permitida": True, "contingencia_permitida": True, "testes_locais": True,
     "operacoes": ["validate", "build", "sign", "submit", "reconcile", "query", "event:110111", "inutilizar",
                   "render:danfce", "qrcode:2", "contingencia:offline"],
     "fonte": F_NFE,
     "pendencia": "QR Code versão 2 implementado (versão 3 bloqueada até confirmação); URL de autorização e do QR "
                  "conferidas, demais serviços NFC-e MS a confirmar; CSC obtido no portal SEFAZ/MS; regras de contingência offline da UF a confirmar."},
    {"modelo": "57", "nome": "CT-e", "uf": "MS", "versao_leiaute": "4.00",
     "adaptador": "cte_ms", "recorrencia_permitida": True, "contingencia_permitida": False, "testes_locais": True,
     "operacoes": ["validate", "build", "sign", "submit", "reconcile", "query", "event:110111", "qrcode"],
     "fonte": F_CTE,
     "pendencia": "Modal rodoviário, tpCTe normal; XML validado contra XSD 4.00 de referência; URLs SEFAZ-MS "
                  "conferidas (28/11/2026). Sem CC-e, EPEC, complementar/substituto, DACTE e contingência SVC; "
                  "envio SOAP nunca testado na SEFAZ; não há inutilização no CT-e 4.00."},
    {"modelo": "67", "nome": "CT-e OS", "uf": "MS", "versao_leiaute": "4.00",
     "adaptador": "cteos_ms", "recorrencia_permitida": True, "contingencia_permitida": False, "testes_locais": True,
     "operacoes": ["validate", "build", "sign", "submit", "reconcile", "query", "event:110111", "qrcode"],
     "fonte": F_CTE,
     "pendencia": "Modal rodoviário (fretamento/passageiros), XML validado contra XSD 4.00 de referência; "
                  "URL CTeRecepcaoOSV4 de homologação pelo padrão da SEFAZ-MS (conferir no credenciamento); sem DACTE OS."},
    {"modelo": "58", "nome": "MDF-e", "uf": "MS", "versao_leiaute": "3.00",
     "adaptador": "mdfe_ms", "recorrencia_permitida": True, "contingencia_permitida": False, "testes_locais": True,
     "operacoes": ["validate", "build", "sign", "submit", "reconcile", "query", "event:110111", "event:110112",
                   "event:110114", "qrcode"],
     "fonte": F_MDFE,
     "pendencia": "Modal rodoviário, autorizador SVRS (URLs conferidas em 28/11/2026); XML validado contra XSD 3.00 "
                  "de referência. Sem DAMDFE, inclusão de DF-e, pagamento do frete (infPag) e consulta de não "
                  "encerrados; envio SOAP nunca testado."},
]
for modelo, nome, uf in [
    ("63", "BP-e", "MS"),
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


# UFs com NF-e (55) ligada à SEFAZ e a Sefaz Virtual de Contingência de cada uma (MOC 7.0, Anexo III)
NFE_UFS = {"MS": ("SVC-RS", "7"), "SP": ("SVC-AN", "6")}


def dfe_atende_uf(modelo: str, uf: str | None) -> bool:
    return (uf or "MS") in (NFE_UFS if modelo == "55" else ("MS",))


def capacidade(db: Session, modelo: str, uf: str) -> FiscalCapability | None:
    return db.scalar(select(FiscalCapability).where(FiscalCapability.modelo == modelo,
                                                    FiscalCapability.uf.in_((uf, "BR"))))

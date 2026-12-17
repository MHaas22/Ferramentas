"""Inscrição estadual pelo CNPJ: Consulta Cadastro de contribuintes do ICMS na SEFAZ (CadConsultaCadastro4).

Base legal: Ajuste SINIEF 07/05, cláusula décima sétima-B — as UFs disponibilizam às empresas autorizadas a
emitir NF-e a consulta eletrônica da situação cadastral dos contribuintes do ICMS (leiaute consCad 2.00 do MOC).
A consulta exige conexão com certificado A1 (mTLS) de um contribuinte; em MS, a SEFAZ responde a quem é emissor
de NF-e. As consultas públicas gratuitas de CNPJ (BrasilAPI, CNPJá aberta) não trazem a IE.

Certificado usado, nesta ordem:
  1. o do próprio emissor (quando já foi enviado em Cadastros › Emissores);
  2. o de um emissor "consulente" escolhido pelo administrador para a empresa (opcional, auditado).
Nada é gravado aqui: o resultado é sugestão para o formulário. A consulta é só leitura (não emite nada) e vai
sempre ao ambiente de produção da SEFAZ, que é onde está o cadastro real.

Conferido em 08/12/2026 contra https://nfe.sefaz.ms.gov.br/ws/CadConsultaCadastro4 com o certificado de um
emissor de NF-e: cStat 111, IE, cSit, indCredNFe/indCredCTe, xRegApur e endereço vieram; o CNAE não veio.
"""
from __future__ import annotations

import re
from typing import Callable

from lxml import etree
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..fiscal.nfe_xml import NS
from ..models import Issuer
from ..models_fiscal import SystemSetting

N = f"{{{NS}}}"
SITUACAO = {"0": "não habilitado", "1": "habilitado"}
CRED = {"0": "não credenciado", "1": "credenciado", "2": "credenciado com obrigatoriedade total",
        "3": "credenciado com obrigatoriedade parcial", "4": "obrigado (credenciamento automático)"}


class ConsultaIEIndisponivel(Exception):
    pass


def _chave(tenant_id) -> str:
    return f"consulta_cadastro:{tenant_id}"


def consulente(db: Session, tenant_id) -> Issuer | None:
    s = db.get(SystemSetting, _chave(tenant_id))
    iid = s and s.valor.get("issuer_id")
    return db.get(Issuer, iid) if iid else None


def definir_consulente(db: Session, tenant_id, issuer_id, user_id) -> None:
    from ..models import utcnow
    s = db.get(SystemSetting, _chave(tenant_id))
    valor = {"issuer_id": str(issuer_id) if issuer_id else None}
    if s is None:
        db.add(SystemSetting(chave=_chave(tenant_id), valor=valor, atualizado_por=user_id))
    else:
        s.valor, s.atualizado_por, s.atualizado_em = valor, user_id, utcnow()


def ler_retorno(ret: etree._Element) -> dict:
    inf = ret.find(f"{N}infCons") if ret.tag != f"{N}infCons" else ret
    if inf is None:
        inf = ret.find(f".//{N}infCons")
    if inf is None:
        raise ConsultaIEIndisponivel("Resposta da SEFAZ sem infCons")
    cstat, motivo = inf.findtext(f"{N}cStat"), inf.findtext(f"{N}xMotivo")
    cads = []
    for c in inf.iterfind(f"{N}infCad"):
        e = c.find(f"{N}ender")
        cads.append({
            "ie": c.findtext(f"{N}IE"), "uf": c.findtext(f"{N}UF"),
            "situacao": c.findtext(f"{N}cSit"), "situacao_texto": SITUACAO.get(c.findtext(f"{N}cSit") or "", "?"),
            "cred_nfe": CRED.get(c.findtext(f"{N}indCredNFe") or ""), "cred_cte": CRED.get(c.findtext(f"{N}indCredCTe") or ""),
            "credenciado_nfe": (c.findtext(f"{N}indCredNFe") or "0") != "0",
            "credenciado_cte": (c.findtext(f"{N}indCredCTe") or "0") != "0",
            "razao_social": c.findtext(f"{N}xNome"), "nome_fantasia": c.findtext(f"{N}xFant"),
            "regime_apuracao": c.findtext(f"{N}xRegApur"), "cnae": c.findtext(f"{N}CNAE"),
            "inicio_atividade": c.findtext(f"{N}dIniAtiv"), "ultima_situacao": c.findtext(f"{N}dUltSit"),
            "municipio_ibge": e.findtext(f"{N}cMun") if e is not None else None,
        })
    cads.sort(key=lambda c: c["situacao"] != "1")  # habilitada primeiro
    return {"cstat": cstat, "motivo": motivo, "cadastros": cads,
            "ie": cads[0]["ie"] if cads and cads[0]["situacao"] == "1" else None}


def _cliente_padrao(mat, uf: str = "MS"):
    from ..fiscal.sefaz import SefazSoap
    return SefazSoap("55", uf, "producao", mat.cert_pem, mat.key_pem, mat.chain_pem)


def consultar(db: Session, tenant_id, cnpj: str, uf: str, emissor: Issuer | None = None,
              cliente: Callable | None = None) -> dict:
    """Consulta a IE do CNPJ na UF. `emissor`: usa o certificado dele; senão, o consulente da empresa."""
    from .certs import carregar_pfx
    from ..models import Certificate
    from ..security import decrypt
    cnpj = re.sub(r"\D", "", cnpj)
    from ..fiscal.catalogo import NFE_UFS
    if uf not in NFE_UFS:
        raise ConsultaIEIndisponivel(f"Consulta cadastro configurada só para {', '.join(NFE_UFS)} (UF {uf}): "
                                     "informe a IE manualmente")
    fonte = None
    for cand in (emissor, consulente(db, tenant_id)):
        if cand is None or cand.tenant_id != tenant_id:
            continue
        cert = db.scalar(select(Certificate).where(Certificate.issuer_id == cand.id, Certificate.tenant_id == tenant_id,
                                                   Certificate.ativo.is_(True)).order_by(Certificate.not_after.desc()))
        if cert:
            fonte = (cand, cert)
            break
    if fonte is None:
        raise ConsultaIEIndisponivel(
            "Sem certificado para consultar a SEFAZ: envie o certificado A1 deste emissor (a IE é buscada logo "
            "após o envio) ou escolha, no fim de Cadastros › Emissores, um emissor de NF-e como consulente")
    cand, cert = fonte
    mat = carregar_pfx(decrypt(cert.pfx_enc), decrypt(cert.senha_enc).decode())
    try:
        ret = (cliente(mat) if cliente else _cliente_padrao(mat, uf)).consulta_cadastro(uf, cnpj)
    except ConsultaIEIndisponivel:
        raise
    except Exception as e:  # rede, TLS, SOAP fault
        raise ConsultaIEIndisponivel(f"SEFAZ-{uf} não respondeu à consulta cadastro: {str(e)[:160]}") from None
    r = ler_retorno(ret)
    r["consultado_com"] = cand.razao_social
    return r

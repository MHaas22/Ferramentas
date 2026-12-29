"""Pré-validação local das regras de negócio da DPS que dependem do regime do prestador e dos dados das partes.

Fonte: Anexo I — Leiautes e Regras de Negócio SEFIN/ADN, DPS/NFS-e, v1.01 de 09/02/2026 (gov.br/nfse,
anexo_i-sefin_adn-dps_nfse-snnfse-v1-01-20260209.xlsx), aba de regras da DPS. Cada mensagem começa pelo código
de rejeição oficial. Só entram regras verificáveis com os dados do cadastro; regras que dependem de cadastros
da SEFIN (CNC, cadastro do Simples, parametrização do município) ficam com a própria SEFIN.

Premissa: o convênio do município de incidência está "Ativo" no Sistema Nacional (NFSE_CONVENIO_MUNICIPAL_ATIVO,
padrão true; o Michael informou em 28/11/2026 que todas as prefeituras aderiram). Ela decide as regras de pAliq.
"""
from __future__ import annotations

import re

from ..security import cnpj_valido, cpf_valido

MEI, ME_EPP, NAO_OPTANTE = "2", "3", "1"
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# E0370: o grupo obra é obrigatório nestes códigos; nos demais é proibido (E0372), salvo no 99.01.01
OBRA_OBRIGATORIA = frozenset(("070201", "070202", "070401", "070501", "070502", "070601", "070602", "070701",
                              "070801", "071701", "071901", "141403", "141404"))


def verificar_obra(sv: dict) -> list[str]:
    cod, obra = sv.get("codigo_trib_nacional") or "", sv.get("obra") or {}
    if cod in OBRA_OBRIGATORIA and not (obra.get("cObra") or obra.get("cCIB")):
        return ["E0370: este serviço exige os dados da obra: informe o CNO/CEI (ou o CIB) no perfil de serviço"]
    if obra and cod not in OBRA_OBRIGATORIA and cod != "990101":
        return ["E0372: este serviço não admite dados da obra: apague-os no perfil de serviço"]
    return []


def _tem(v) -> bool:
    return v not in (None, "", {}, [])


def _retencoes_federais(ret: dict) -> bool:
    ret = ret or {}
    return bool((ret.get("piscofins") or {}).get("CST")) or any(_tem(ret.get(k)) for k in ("vRetCP", "vRetIRRF", "vRetCSLL"))


def aliquota_permitida(em: dict, sv: dict, convenio_ativo: bool = True) -> bool:
    """pAliq só vai na DPS onde o Anexo I permite (E0600, E0602, E0617, E0625, E0631, E0635)."""
    op, reg_ap = em.get("op_simples_nacional"), em.get("reg_ap_trib_sn")
    if str(sv.get("trib_issqn") or "1") in ("2", "3", "4") or op == MEI:
        return False
    if op == ME_EPP and reg_ap == "1":
        return bool(sv.get("iss_retido"))  # sem retenção: E0625 (ativo) / E0631 (não ativo)
    if op == ME_EPP:
        return not convenio_ativo  # E0635
    return not convenio_ativo  # não optante: E0617


def aliquota_exigida(em: dict, sv: dict, convenio_ativo: bool = True) -> bool:
    """pAliq obrigatória (E0621, E0628, E0640, E0619)."""
    op, reg_ap = em.get("op_simples_nacional"), em.get("reg_ap_trib_sn")
    if op == ME_EPP and reg_ap == "1":
        return bool(sv.get("iss_retido"))
    if op == ME_EPP:
        return not convenio_ativo
    if op == NAO_OPTANTE:
        return not convenio_ativo and str(em.get("reg_especial_trib") or "0") == "0"
    return False


def verificar(sn: dict, *, convenio_ativo: bool = True) -> list[str]:
    em, to, sv = sn.get("issuer", {}), sn.get("customer", {}), sn.get("service", {})
    op = em.get("op_simples_nacional")
    reg_ap = em.get("reg_ap_trib_sn") if op == ME_EPP else None
    reg_esp = str(em.get("reg_especial_trib") or "0")
    retido = bool(sv.get("iss_retido"))
    aliq = _tem(sv.get("aliquota_iss"))
    trib = str(sv.get("trib_issqn") or "1")
    e: list[str] = []

    # --- prestador
    if em.get("cnpj") and not cnpj_valido(em["cnpj"]):
        e.append("E0080: CNPJ do emissor inválido (dígito verificador)")
    if em.get("email") and not _EMAIL.match(em["email"]):
        e.append("E0148: e-mail do emissor inválido")

    # --- MEI (opSimpNac = 2)
    if op == MEI:
        if reg_esp != "0":
            e.append("E0174: emissor MEI deve ter regime especial de tributação 'Nenhum' (0)")
        if retido:
            e.append("E0583: emissor MEI não pode ter retenção do ISSQN: desmarque 'ISS retido' no perfil de serviço")
        if _retencoes_federais(sv.get("retencoes")):
            e.append("E0676: emissor MEI não informa tributos federais: apague as retenções no perfil de serviço")

    # --- Simples ME/EPP (opSimpNac = 3)
    if op == ME_EPP and reg_ap == "1" and reg_esp != "0":
        e.append("E0175: emissor ME/EPP com apuração pelo Simples (regApTribSN 1) deve ter regime especial 'Nenhum' (0)")
    # pAliq exigida (as recusas de pAliq "não permitida" são resolvidas em aliquota_permitida: a DPS não a envia)
    if trib == "1" and not aliq and aliquota_exigida(em, sv, convenio_ativo):
        e.append("E0621/E0628/E0640/E0619: neste regime a alíquota do ISS é obrigatória: informe-a no perfil de serviço")

    # --- Não optante (opSimpNac = 1): o pTotTrib por esfera (E0713) é conferido em services/dps.validar_snapshot

    # --- qualquer regime
    if retido and reg_esp != "0":
        e.append("E0588: emissor com regime especial de tributação não pode ter ISS retido: desmarque 'ISS retido' "
                 "no perfil de serviço")
    if trib in ("2", "3", "4"):
        if retido:
            e.append("E0580: imunidade, exportação ou não incidência não admitem ISS retido: desmarque 'ISS retido' "
                     "no perfil de serviço")
    if sv.get("codigo_trib_nacional") == "990101" and trib != "4":
        e.append("E0532: o serviço 99.01.01 exige tributação do ISSQN '4 - Não incidência' no perfil de serviço")

    # --- tomador
    doc, tipo = (to.get("documento") or ""), to.get("tipo_documento")
    if tipo == "CNPJ" and doc and not cnpj_valido(doc):
        e.append("E0188: CNPJ do tomador inválido (dígito verificador)")
    if tipo == "CPF" and doc and not cpf_valido(doc):
        e.append("CPF do tomador inválido (dígito verificador; o código da rejeição não aparece no Anexo I)")
    end_nac = bool(to.get("municipio_ibge") and to.get("cep") and to.get("logradouro"))
    if tipo == "CNPJ" and not end_nac:
        e.append("E0235: tomador com CNPJ precisa de endereço completo (CEP, município e logradouro) no cadastro do tomador")
    if retido and tipo not in ("CNPJ", "CPF"):
        e.append("E0204: ISS retido exige tomador identificado por CNPJ ou CPF (cadastro do tomador)")
    elif retido and not end_nac and tipo != "CNPJ":
        e.append("E0237: ISS retido exige endereço completo do tomador (CEP, município e logradouro)")
    if tipo == "EXTERIOR" and not to.get("razao_social"):
        e.append("E0233: tomador do exterior precisa de nome no cadastro do tomador")
    return e

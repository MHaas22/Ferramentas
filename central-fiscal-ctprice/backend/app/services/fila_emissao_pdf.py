"""Relatório em PDF da Fila de emissão: as notas dos filtros marcados na tela, com o motivo de cada uma."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal

from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Spacer

from ..models import utcnow
from .painel_notas_pdf import (
    _BASE, _DIREITA, _NOTA, AVISO, CINZA, OK, TINTA, _brl, _tx, documento, quadros, tabela,
)

# mesmos grupos dos botões da tela (Emissoes.vue, GRUPOS)
GRUPOS = {"aguardando_aprovacao,rascunho": "Para aprovar", "pendente,transmitindo": "Na fila",
          "bloqueado,resultado_incerto,rejeitado": "Com problema", "autorizado": "Autorizadas", "cancelado": "Canceladas"}
STATUS = {"rascunho": "Rascunho", "aguardando_aprovacao": "Aguardando aprovação", "pendente": "Pendente",
          "transmitindo": "Transmitindo", "processando": "Processando", "resultado_incerto": "Resultado incerto",
          "autorizado": "Autorizada", "rejeitado": "Rejeitada", "bloqueado": "Bloqueada", "cancelado": "Cancelada"}
AMBIENTE = {"simulado": "Simulado", "homologacao": "Homologação", "producao": "Produção"}
PROBLEMA = {"bloqueado", "rejeitado", "resultado_incerto", "aguardando_aprovacao"}


def nome_do_filtro(status: str | None) -> str:
    if not status:
        return "Todas"
    return GRUPOS.get(status) or ", ".join(STATUS.get(s, s) for s in status.split(","))


def _doc(v) -> str:
    v = str(v or "")
    if len(v) == 14:
        return f"{v[:2]}.{v[2:5]}.{v[5:8]}/{v[8:12]}-{v[12:]}"
    return f"{v[:3]}.{v[3:6]}.{v[6:9]}-{v[9:]}" if len(v) == 11 else v


def _parte(p: dict) -> str:
    return f"<b>{_tx(p.get('razao_social')) or '—'}</b><br/>{_tx(_doc(p.get('cnpj') or p.get('documento') or p.get('nif')))}"


def _linha(j, numero) -> list:
    sn = j.snapshot or {}
    cor = OK if j.status == "autorizado" else AVISO if j.status in PROBLEMA else CINZA if j.status == "cancelado" else TINTA
    situacao = f'<font color="#{cor.hexval()[2:]}"><b>{STATUS.get(j.status, _tx(j.status))}</b></font>'
    if numero:
        situacao += f"<br/>nº {_tx(numero)}"
    if j.ambiente != "producao":
        situacao += f"<br/>{AMBIENTE.get(j.ambiente, _tx(j.ambiente))}"
    servico = (sn.get("service") or {}).get("nome") or sn.get("descricao")
    servico = _tx(servico if len(servico or "") <= 110 else servico[:107] + "...")
    if j.status == "bloqueado" and "escolha o serviço" in (j.status_motivo or ""):
        servico = "<i>A escolher</i>"  # o do cadastro é só provisório: ninguém o confirmou
    return [Paragraph(_parte(sn.get("issuer") or {}), _BASE), Paragraph(_parte(sn.get("customer") or {}), _BASE),
            Paragraph(servico or "—", _BASE), Paragraph(f"{j.competencia:%m/%Y}", _BASE), Paragraph(_brl(j.valor), _DIREITA),
            Paragraph(situacao, _BASE), Paragraph(_tx(j.status_motivo) or "—", _BASE)]


def gerar(jobs: list, numeros: dict, *, filtros: list[str], empresa: str = "", agora: dt.datetime | None = None) -> bytes:
    """`jobs` = as emissões já filtradas; `numeros` = {document_id: número da nota}; `filtros` = textos do cabeçalho."""
    jobs = sorted(jobs, key=lambda j: ((((j.snapshot or {}).get("issuer") or {}).get("razao_social") or "").upper(),
                                       j.competencia, j.created_at))
    por: dict[str, list] = defaultdict(list)
    for j in jobs:
        por[j.status].append(Decimal(j.valor or 0))
    itens = [(len(por[s]), f"{nome}<br/>{_brl(sum(por[s]))}", s in PROBLEMA) for s, nome in STATUS.items() if por.get(s)]
    total = sum((v for vs in por.values() for v in vs), Decimal(0))
    contagem = f"{len(jobs)} {'nota' if len(jobs) == 1 else 'notas'} neste relatório | valor total: {_brl(total)}"
    corpo = ([quadros(itens), Spacer(1, 4 * mm)] if itens else []) + [Paragraph(contagem, _NOTA), Spacer(1, 2 * mm)]
    if jobs:
        corpo.append(tabela(("Emissor", "Tomador", "Serviço", "Mês", "Valor", "Situação", "Motivo"),
                            [_linha(j, numeros.get(j.document_id)) for j in jobs],
                            (0.19, 0.18, 0.155, 0.055, 0.09, 0.095, 0.235)))
    else:
        corpo.append(Paragraph("Nenhuma emissão neste filtro.", _BASE))
    return documento("Fila de Emissão", "Filtro: " + "  |  ".join(filtros), corpo, assunto=filtros[0], empresa=empresa,
                     agora=agora or utcnow())

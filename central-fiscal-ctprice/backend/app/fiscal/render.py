"""Documentos auxiliares (DANFE / DANFCE) em HTML imprimível, gerados A PARTIR DO XML ARMAZENADO.

- Só é gerado para documento autorizado, ou NFC-e emitida em contingência offline (com aviso).
- Ambiente simulado/homologação recebem tarja "SEM VALOR FISCAL".
- Layout simplificado: NÃO foi conferido com o Anexo II do MOC (pendência registrada). O XML
  autorizado é o documento fiscal; o HTML é apenas representação auxiliar.
"""
from __future__ import annotations

import html
from decimal import Decimal

from ..models_fiscal import DfeDocument
from ..services import storage
from . import qrcode_nfce
from .adapters.base import BloqueioFiscal
from .dfe import parse_xml_armazenado
from .nfe_xml import NS

N = f"{{{NS}}}"


def _brl(v) -> str:
    s = f"{Decimal(v or 0):,.2f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def _chave_fmt(c: str) -> str:
    return " ".join(c[i:i + 4] for i in range(0, 44, 4))


def gerar(doc: DfeDocument) -> str:
    if doc.status not in ("autorizado", "contingencia_offline", "cancelado"):
        raise BloqueioFiscal("Documento auxiliar só é gerado para documento autorizado ou NFC-e em contingência")
    raiz = parse_xml_armazenado(doc.xml_proc_path or doc.xml_path)
    inf = raiz.find(f".//{N}infNFe")
    e = lambda el, p: html.escape(el.findtext("/".join(N + x for x in p.split("/"))) or "")  # noqa: E731
    emit, dest = inf.find(f"{N}emit"), inf.find(f"{N}dest")
    tarjas = []
    if doc.ambiente != "producao":
        tarjas.append("SEM VALOR FISCAL — " + ("SIMULAÇÃO" if doc.ambiente == "simulado" else "HOMOLOGAÇÃO"))
    if doc.status == "contingencia_offline":
        tarjas.append("EMITIDA EM CONTINGÊNCIA — pendente de autorização")
    if doc.status == "cancelado":
        tarjas.append("NF-e CANCELADA")
    linhas = []
    for det in inf.findall(f"{N}det"):
        p = det.find(f"{N}prod")
        linhas.append(f"<tr><td>{e(p,'cProd')}</td><td>{e(p,'xProd')}</td><td>{e(p,'NCM')}</td><td>{e(p,'CFOP')}</td>"
                      f"<td>{e(p,'uCom')}</td><td class=n>{Decimal(p.findtext(N+'qCom')):.4f}</td>"
                      f"<td class=n>{_brl(p.findtext(N+'vUnCom'))}</td><td class=n>{_brl(p.findtext(N+'vProd'))}</td></tr>")
    tot = inf.find(f"{N}total/{N}ICMSTot")
    titulo = "DANFCE — Documento Auxiliar da NFC-e" if doc.modelo == "65" else "DANFE — Documento Auxiliar da NF-e"
    qr = ""
    if doc.modelo == "65" and doc.qr_code:
        qr = (f"<div class=qr>{qrcode_nfce.svg(doc.qr_code)}<p>Consulte pela chave de acesso em<br>{html.escape(doc.url_chave or '')}</p></div>")
    prot = raiz.findtext(f".//{N}protNFe/{N}infProt/{N}nProt")
    dhrec = raiz.findtext(f".//{N}protNFe/{N}infProt/{N}dhRecbto")
    return f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><title>{titulo}</title>
<style>body{{font:12px Arial,sans-serif;margin:16px;color:#000}}h1{{font-size:15px;margin:0 0 6px}}
.box{{border:1px solid #000;padding:6px 8px;margin-bottom:6px}}table{{width:100%;border-collapse:collapse}}
td,th{{border:1px solid #000;padding:3px 4px;font-size:11px;text-align:left}}.n{{text-align:right}}
.tarja{{border:2px solid #B42318;color:#B42318;font-weight:bold;text-align:center;padding:6px;margin-bottom:6px;font-size:14px}}
.qr{{text-align:center}}.qr svg{{width:160px;height:160px}}.mono{{font-family:monospace;font-size:12px}}
.aviso{{font-size:10px;color:#444;margin-top:8px}}@media print{{.aviso{{display:none}}}}</style></head><body>
{''.join(f'<div class=tarja>{html.escape(t)}</div>' for t in tarjas)}
<div class=box><h1>{titulo}</h1>
<b>{e(emit,'xNome')}</b> — CNPJ {e(emit,'CNPJ')} — IE {e(emit,'IE')}<br>
{e(emit,'enderEmit/xLgr')}, {e(emit,'enderEmit/nro')} — {e(emit,'enderEmit/xBairro')} — {e(emit,'enderEmit/xMun')}/{e(emit,'enderEmit/UF')}</div>
<div class=box>Nº {doc.numero} · Série {int(doc.serie)} · Emissão {e(inf,'ide/dhEmi')} · Natureza: {e(inf,'ide/natOp')}<br>
Chave de acesso: <span class=mono>{_chave_fmt(doc.chave)}</span><br>
Protocolo de autorização: {html.escape(prot or '—')} {html.escape(dhrec or '')}</div>
{f"<div class=box>Destinatário: <b>{e(dest,'xNome')}</b> — {e(dest,'CNPJ') or e(dest,'CPF')}</div>" if dest is not None else "<div class=box>Consumidor não identificado</div>"}
<table><thead><tr><th>Código</th><th>Descrição</th><th>NCM</th><th>CFOP</th><th>Un</th><th class=n>Qtd</th><th class=n>V. unit.</th><th class=n>V. total</th></tr></thead>
<tbody>{''.join(linhas)}</tbody></table>
<div class=box style="margin-top:6px">BC ICMS {_brl(tot.findtext(N+'vBC'))} · ICMS {_brl(tot.findtext(N+'vICMS'))} ·
BC ST {_brl(tot.findtext(N+'vBCST'))} · ST {_brl(tot.findtext(N+'vST'))} · IPI {_brl(tot.findtext(N+'vIPI'))} ·
Produtos {_brl(tot.findtext(N+'vProd'))} · Desconto {_brl(tot.findtext(N+'vDesc'))} ·
<b>Total da nota {_brl(tot.findtext(N+'vNF'))}</b></div>
{qr}
<p class=aviso>Representação auxiliar gerada pela Central Fiscal CT Price a partir do XML. Layout simplificado,
não conferido com o Anexo II do MOC. O documento fiscal é o XML autorizado.</p>
</body></html>"""

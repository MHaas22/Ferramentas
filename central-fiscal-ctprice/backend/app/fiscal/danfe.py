"""DANFE (NF-e modelo 55) em PDF, retrato A4, gerado A PARTIR DO XML ARMAZENADO.

Leiaute de referência: Manual de Orientação do Contribuinte (Anexo II — Manual do DANFE) com as alterações da
NT 2026.010 v1.10 (DANFE da Reforma Tributária, produção 01/12/2026), modelo "DANFE - Modelo55 - Vertical":

- canhoto; quadro do emitente com o CÓDIGO DO REGIME TRIBUTÁRIO (CRT) e o campo reservado "TIPO DE REGIME DE
  APURAÇÃO DO IBS E DA CBS" (sem conteúdo até haver tag — NT 4.2/4.6);
- quadro "TOTAL DOS PRODUTOS E TOTAL DA NOTA", "TOTAL DO ICMS / IPI" e o novo "TOTAL DO IBS / CBS / IS" (NT 4.1);
- itens com CST/CFOP, QTD/UN, valores e as colunas BASES DE CÁLCULO / ALÍQUOTAS / VALOR DOS TRIBUTOS para
  ICMS, IBS/CBS, IS e IPI, NCM e cClassTrib (NT 4.3); alíquota efetiva quando houver gRed (NT 4.3, obs.);
- campos facultativos/condicionados (FCP, DIFAL, monofásico, fatura, ISSQN, QR Code) só quando existem no XML
  (NT 4.6): o DANFE nunca imprime informação que não esteja no XML;
- tarja "SEM VALOR FISCAL" em homologação e marca d'água "CANCELADA" para NF-e cancelada.
"""
from __future__ import annotations

import datetime as dt
import io
from decimal import Decimal, InvalidOperation

from reportlab.graphics.barcode import code128
from reportlab.lib.colors import Color, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from ..models_fiscal import DfeDocument
from .adapters.base import BloqueioFiscal
from .dfe import parse_xml_armazenado
from .nfe_xml import NS

N = f"{{{NS}}}"
PW, PH = A4
MX, MY = 0.4 * cm, 0.4 * cm
LARG = PW - 2 * MX
F, FB = "Helvetica", "Helvetica-Bold"
TAM_ROT, TAM_VAL = 5.2, 7.6
H_CAMPO = 0.74 * cm
CINZA = Color(0.93, 0.93, 0.93)

CRT_TXT = {"1": "1 - SIMPLES NACIONAL", "2": "2 - SIMPLES NACIONAL - EXCESSO DE SUBLIMITE DA RECEITA BRUTA",
           "3": "3 - REGIME NORMAL", "4": "4 - SIMPLES NACIONAL - MEI"}
FRETE_TXT = {"0": "0 - Remetente (CIF)", "1": "1 - Destinatário (FOB)", "2": "2 - Terceiros",
             "3": "3 - Próprio Remetente", "4": "4 - Próprio Destinatário", "9": "9 - Sem Ocorrência de Transporte"}


# --------------------------------------------------------------------------- formatação
def _t(el, caminho: str) -> str:
    if el is None:
        return ""
    return (el.findtext("/".join(N + p for p in caminho.split("/"))) or "").strip()


def _dec(v) -> Decimal | None:
    try:
        return Decimal(str(v)) if v not in (None, "") else None
    except InvalidOperation:
        return None


def num(v, casas: int = 2) -> str:
    d = _dec(v)
    if d is None:
        return ""
    s = f"{d:,.{casas}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def num_var(v, minimo: int = 2, maximo: int = 10) -> str:
    """Valor unitário: mostra as casas informadas no XML (mínimo 2)."""
    d = _dec(v)
    if d is None:
        return ""
    casas = max(minimo, min(maximo, -d.normalize().as_tuple().exponent if d != d.to_integral() else 0))
    return num(d, casas)


def pct(v) -> str:
    d = _dec(v)
    return "" if d is None else num(d, 2 if d == d.quantize(Decimal("0.01")) else 4) + "%"


def doc_fmt(cnpj: str = "", cpf: str = "") -> str:
    if cnpj and len(cnpj) == 14:
        return f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}"
    if cpf and len(cpf) == 11:
        return f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}"
    return cnpj or cpf


def cep_fmt(c: str) -> str:
    return f"{c[:5]}-{c[5:]}" if c and len(c) == 8 else c


def fone_fmt(f: str) -> str:
    if len(f) in (10, 11):
        return f"({f[:2]}) {f[2:-4]}-{f[-4:]}"
    return f


def data_hora(v: str) -> tuple[str, str]:
    if not v:
        return "", ""
    try:
        d = dt.datetime.fromisoformat(v)
        return d.strftime("%d/%m/%Y"), d.strftime("%H:%M:%S")
    except ValueError:
        return v[:10], ""


def chave_fmt(c: str) -> str:
    return " ".join(c[i:i + 4] for i in range(0, len(c), 4))


def _quebrar(texto: str, fonte: str, tam: float, largura: float) -> list[str]:
    linhas: list[str] = []
    for par in (texto or "").splitlines() or [""]:
        atual = ""
        for palavra in par.split(" "):
            prova = (atual + " " + palavra).strip()
            if stringWidth(prova, fonte, tam) <= largura:
                atual = prova
                continue
            if atual:
                linhas.append(atual)
            while stringWidth(palavra, fonte, tam) > largura and len(palavra) > 1:  # palavra maior que a coluna
                corte = len(palavra)
                while corte > 1 and stringWidth(palavra[:corte], fonte, tam) > largura:
                    corte -= 1
                linhas.append(palavra[:corte])
                palavra = palavra[corte:]
            atual = palavra
        linhas.append(atual)
    return linhas


def _cabe(texto: str, fonte: str, tam: float, largura: float) -> str:
    if stringWidth(texto, fonte, tam) <= largura:
        return texto
    while texto and stringWidth(texto + "…", fonte, tam) > largura:
        texto = texto[:-1]
    return texto + "…"


# --------------------------------------------------------------------------- desenho
class _Pagina:
    def __init__(self, c: canvas.Canvas):
        self.c = c

    def campo(self, x, y, w, h, rotulo, valor="", *, alinhar="esq", tam=TAM_VAL, negrito=True, fundo=None):
        """Retângulo com rótulo (canto superior) e conteúdo; y = topo do campo."""
        c = self.c
        if fundo is not None:
            c.setFillColor(fundo)
            c.rect(x, y - h, w, h, stroke=0, fill=1)
            c.setFillColor(black)
        c.setLineWidth(0.5)
        c.rect(x, y - h, w, h)
        c.setFont(F, TAM_ROT)
        c.drawString(x + 1.5, y - TAM_ROT - 1, _cabe(rotulo, F, TAM_ROT, w - 3))
        if valor:
            fonte = FB if negrito else F
            v = _cabe(str(valor), fonte, tam, w - 4)
            c.setFont(fonte, tam)
            yb = y - h + 2.6
            if alinhar == "dir":
                c.drawRightString(x + w - 2, yb, v)
            elif alinhar == "centro":
                c.drawCentredString(x + w / 2, yb, v)
            else:
                c.drawString(x + 2, yb, v)

    def linha(self, y, campos, h=H_CAMPO):
        """campos: lista de (largura_relativa, rótulo, valor[, alinhar]). Ocupa a largura útil."""
        total = sum(cp[0] for cp in campos)
        x = MX
        for cp in campos:
            w = LARG * cp[0] / total
            self.campo(x, y, w, h, cp[1], cp[2], alinhar=cp[3] if len(cp) > 3 else "esq")
            x += w
        return y - h

    def titulo(self, y, texto):
        self.c.setFont(FB, 6.2)
        self.c.drawString(MX, y - 7, texto)
        return y - 8.5


# --------------------------------------------------------------------------- dados
def _itens(inf) -> list[dict]:
    out = []
    for det in inf.findall(f"{N}det"):
        p, imp = det.find(f"{N}prod"), det.find(f"{N}imposto")
        icms_g = imp.find(f"{N}ICMS") if imp is not None else None
        icms = icms_g[0] if icms_g is not None and len(icms_g) else None
        orig = _t(icms, "orig")
        if icms is not None and _t(icms, "CSOSN"):
            cst = f"CSOSN {orig}{_t(icms, 'CSOSN')}"
        elif icms is not None:
            cst = f"CST {orig}{_t(icms, 'CST')}"
        else:
            cst = ""
        bases, aliqs, vals = [], [], []

        def add(rot, base, aliq, valor):
            if base not in (None, ""):
                bases.append((rot, num(base)))
            if aliq not in (None, ""):
                aliqs.append((rot, pct(aliq)))
            if valor not in (None, ""):
                vals.append((rot, num(valor)))

        if icms is not None:
            add("ICMS", _t(icms, "vBC") or None, _t(icms, "pICMS") or None, _t(icms, "vICMS") or None)
        ibscbs = imp.find(f"{N}IBSCBS") if imp is not None else None
        cclass = ""
        if ibscbs is not None:
            cclass = _t(ibscbs, "cClassTrib")
            g = ibscbs.find(f"{N}gIBSCBS")
            if g is not None:
                if _t(g, "vBC"):
                    bases.append(("IBS/CBS", num(_t(g, "vBC"))))
                for rot, grupo, aliq, valor in (("CBS", "gCBS", "pCBS", "vCBS"), ("IBS UF", "gIBSUF", "pIBSUF", "vIBSUF"),
                                                ("IBS MUN", "gIBSMun", "pIBSMun", "vIBSMun")):
                    gg = g.find(f"{N}{grupo}")
                    if gg is None:
                        continue
                    efet = _t(gg, "gRed/pAliqEfet")  # NT 2026.010 4.3: com gRed, imprime a alíquota efetiva
                    a = efet or _t(gg, aliq)
                    if a:
                        aliqs.append((rot, pct(a)))
                    if _t(gg, valor):
                        vals.append((rot, num(_t(gg, valor))))
        is_ = imp.find(f"{N}IS") if imp is not None else None
        if is_ is not None:
            add("IS", _t(is_, "vBCIS") or None, _t(is_, "pIS") or None, _t(is_, "vIS") or None)
        ipi = imp.find(f"{N}IPI/{N}IPITrib") if imp is not None else None
        if ipi is not None:
            add("IPI", _t(ipi, "vBC") or None, _t(ipi, "pIPI") or None, _t(ipi, "vIPI") or None)
        desc = [f"{_t(p, 'cProd')} - {_t(p, 'xProd')}"]
        if _t(det, "infAdProd"):
            desc.append(_t(det, "infAdProd"))
        cod = f"NCM {_t(p, 'NCM')}"
        if _t(p, "CEST"):
            cod += f"  CEST {_t(p, 'CEST')}"
        if cclass:
            cod += f"  cClassTrib {cclass}"
        desc.append(cod)
        out.append({"desc": desc, "cst": cst, "cfop": _t(p, "CFOP"), "qtd": num(_t(p, "qCom"), 4), "un": _t(p, "uCom"),
                    "vun": num_var(_t(p, "vUnCom")), "vtot": num(_t(p, "vProd")),
                    "bases": bases, "aliqs": aliqs, "vals": vals})
    return out


# colunas dos itens (larguras relativas, NT 2026.010 modelo vertical)
COLS = [("DESCRIÇÃO DO PRODUTO / SERVIÇO", 6.1), ("CST / CFOP", 1.75), ("QTD / UN", 1.6), ("VLR UNIT", 1.75),
        ("VLR TOTAL", 1.8), ("BASES DE CÁLCULO", 2.55), ("ALÍQUOTAS", 2.0), ("VALOR DOS TRIBUTOS", 2.65)]
TAM_IT = 6.2
LH = TAM_IT + 1.6


def _larguras():
    total = sum(w for _, w in COLS)
    return [LARG * w / total for _, w in COLS]


def _linhas_item(it, ws) -> list[list[str]]:
    pares = lambda ls: [f"{r} {v}" for r, v in ls]  # noqa: E731
    desc = []
    for i, d in enumerate(it["desc"]):
        desc += _quebrar(d, FB if i == 0 else F, TAM_IT, ws[0] - 4)
    return [desc, [it["cst"], f"CFOP {it['cfop']}"], [it["qtd"], it["un"]], [it["vun"]], [it["vtot"]],
            pares(it["bases"]), pares(it["aliqs"]), pares(it["vals"])]


def _altura_item(it, ws) -> float:
    return max(len(col) for col in _linhas_item(it, ws)) * LH + 3


def _cab_itens(pg: _Pagina, y) -> float:
    y = pg.titulo(y, "DADOS DOS PRODUTOS / SERVIÇOS")
    ws, x, h = _larguras(), MX, 0.42 * cm
    c = pg.c
    c.setFillColor(CINZA)
    c.rect(MX, y - h, LARG, h, stroke=0, fill=1)
    c.setFillColor(black)
    for (rot, _), w in zip(COLS, ws):
        c.setLineWidth(0.5)
        c.rect(x, y - h, w, h)
        c.setFont(FB, TAM_ROT)
        c.drawCentredString(x + w / 2, y - h + 3.5, rot)
        x += w
    return y - h


def _desenhar_item(pg: _Pagina, y, it) -> float:
    ws = _larguras()
    cols = _linhas_item(it, ws)
    h = _altura_item(it, ws)
    c, x = pg.c, MX
    for k, (w, linhas) in enumerate(zip(ws, cols)):
        c.setLineWidth(0.3)
        c.line(x, y, x, y - h)
        for j, txt in enumerate(linhas):
            fonte = FB if (k == 0 and j == 0) else F
            c.setFont(fonte, TAM_IT)
            yy = y - (j + 1) * LH
            if k in (2, 3, 4) or (k >= 5 and " " in txt):
                if k >= 5:  # "ICMS 0,00": rótulo à esquerda, valor à direita
                    rot, val = txt.split(" ", 1) if not txt.startswith("IBS ") else (" ".join(txt.split(" ")[:2]),
                                                                                       txt.split(" ", 2)[2])
                    c.drawString(x + 2, yy, rot)
                    c.drawRightString(x + w - 2, yy, val)
                else:
                    c.drawRightString(x + w - 2, yy, txt)
            else:
                c.drawString(x + 2, yy, _cabe(txt, fonte, TAM_IT, w - 4))
        x += w
    c.line(MX + LARG, y, MX + LARG, y - h)
    c.setLineWidth(0.3)
    c.line(MX, y - h, MX + LARG, y - h)
    return y - h


# --------------------------------------------------------------------------- blocos
def _canhoto(pg: _Pagina, y, emit_nome, numero, serie) -> float:
    h = 1.0 * cm
    w_nf = 3.3 * cm
    pg.campo(MX, y, LARG - w_nf, h / 2, f"RECEBEMOS DE {emit_nome} OS PRODUTOS/SERVIÇOS CONSTANTES DA NOTA FISCAL "
                                        "ELETRÔNICA INDICADA AO LADO")
    pg.campo(MX, y - h / 2, 4.2 * cm, h / 2, "DATA DE RECEBIMENTO")
    pg.campo(MX + 4.2 * cm, y - h / 2, LARG - w_nf - 4.2 * cm, h / 2, "IDENTIFICAÇÃO E ASSINATURA DO RECEBEDOR")
    c = pg.c
    x = MX + LARG - w_nf
    c.rect(x, y - h, w_nf, h)
    c.setFont(FB, 10)
    c.drawCentredString(x + w_nf / 2, y - 11, "NF-e")
    c.setFont(FB, 7.5)
    c.drawCentredString(x + w_nf / 2, y - 20, f"Nº {numero}")
    c.drawCentredString(x + w_nf / 2, y - 27.5, f"SÉRIE {serie}")
    y -= h + 4
    c.setDash(2, 2)
    c.setLineWidth(0.4)
    c.line(MX, y, MX + LARG, y)
    c.setDash()
    return y - 4


def _cabecalho(pg: _Pagina, y, raiz, inf, folha: str, numero: str, serie: str, chave: str) -> float:
    emit, ide = inf.find(f"{N}emit"), inf.find(f"{N}ide")
    c = pg.c
    h = 3.3 * cm
    w_emit, w_danfe = 7.6 * cm, 3.4 * cm
    w_ch = LARG - w_emit - w_danfe
    # emitente
    c.setLineWidth(0.5)
    c.rect(MX, y - h, w_emit, h)
    c.setFont(F, TAM_ROT)
    c.drawString(MX + 1.5, y - TAM_ROT - 1, "IDENTIFICAÇÃO DO EMITENTE")
    yy = y - 0.75 * cm
    for ln in _quebrar(_t(emit, "xNome"), FB, 10, w_emit - 8)[:2]:
        c.setFont(FB, 10)
        c.drawCentredString(MX + w_emit / 2, yy, ln)
        yy -= 11
    end = (f"{_t(emit, 'enderEmit/xLgr')}, {_t(emit, 'enderEmit/nro')}"
           + (f" - {_t(emit, 'enderEmit/xCpl')}" if _t(emit, "enderEmit/xCpl") else ""))
    linhas = [end, f"{_t(emit, 'enderEmit/xBairro')} - CEP {cep_fmt(_t(emit, 'enderEmit/CEP'))}",
              f"{_t(emit, 'enderEmit/xMun')} - {_t(emit, 'enderEmit/UF')}"]
    if _t(emit, "enderEmit/fone"):
        linhas.append(f"Fone: {fone_fmt(_t(emit, 'enderEmit/fone'))}")
    c.setFont(F, 7.2)
    for ln in linhas:
        for sub in _quebrar(ln, F, 7.2, w_emit - 8)[:2]:
            c.drawCentredString(MX + w_emit / 2, yy - 2, sub)
            yy -= 8.6
    # DANFE
    x = MX + w_emit
    c.rect(x, y - h, w_danfe, h)
    c.setFont(FB, 13)
    c.drawCentredString(x + w_danfe / 2, y - 15, "DANFE")
    c.setFont(F, 6.3)
    c.drawCentredString(x + w_danfe / 2, y - 24, "DOCUMENTO AUXILIAR DA")
    c.drawCentredString(x + w_danfe / 2, y - 31, "NOTA FISCAL ELETRÔNICA")
    c.setFont(F, 6.8)
    c.drawString(x + 0.35 * cm, y - 44, "0 - ENTRADA")
    c.drawString(x + 0.35 * cm, y - 52, "1 - SAÍDA")
    bx = x + w_danfe - 0.95 * cm
    c.rect(bx, y - 54, 0.55 * cm, 0.55 * cm)
    c.setFont(FB, 11)
    c.drawCentredString(bx + 0.275 * cm, y - 50.5, _t(ide, "tpNF"))
    c.setFont(FB, 8)
    c.drawCentredString(x + w_danfe / 2, y - 66, f"Nº {numero}")
    c.drawCentredString(x + w_danfe / 2, y - 75, f"SÉRIE {serie}")
    c.setFont(F, 7.5)
    c.drawCentredString(x + w_danfe / 2, y - 84, f"FOLHA {folha}")
    # chave / código de barras
    x += w_danfe
    c.rect(x, y - h, w_ch, h)
    bar_h = 1.15 * cm
    bc = code128.Code128(chave, barHeight=bar_h, barWidth=1.0, quiet=False)
    bc.barWidth = (w_ch - 0.5 * cm) / bc.width
    bc = code128.Code128(chave, barHeight=bar_h, barWidth=bc.barWidth, quiet=False)
    bc.drawOn(c, x + (w_ch - bc.width) / 2, y - 0.2 * cm - bar_h)
    yk = y - 0.2 * cm - bar_h - 0.12 * cm
    c.line(x, yk, x + w_ch, yk)
    c.setFont(F, TAM_ROT)
    c.drawString(x + 1.5, yk - TAM_ROT - 1, "CHAVE DE ACESSO")
    c.setFont(FB, 8.2)
    c.drawCentredString(x + w_ch / 2, yk - 15, chave_fmt(chave))
    c.line(x, yk - 19, x + w_ch, yk - 19)
    c.setFont(F, 7)
    for i, ln in enumerate(_quebrar("Consulte a autenticidade no portal nacional da NF-e www.nfe.fazenda.gov.br/portal "
                                    "ou no site da SEFAZ autorizadora", F, 7, w_ch - 8)):
        c.drawCentredString(x + w_ch / 2, yk - 28 - i * 8.5, ln)
    y -= h
    # natureza / protocolo
    prot = raiz.find(f".//{N}protNFe/{N}infProt")
    d, hr = data_hora(_t(prot, "dhRecbto"))
    prot_txt = f"{_t(prot, 'nProt')} - {d} {hr}" if prot is not None else ""
    y = pg.linha(y, [(w_emit + w_danfe, "NATUREZA DA OPERAÇÃO", _t(ide, "natOp")),
                     (w_ch, "PROTOCOLO DE AUTORIZAÇÃO DE USO", prot_txt, "centro")])
    doc_emit = doc_fmt(_t(emit, "CNPJ"), _t(emit, "CPF"))
    y = pg.linha(y, [(1, "INSCRIÇÃO ESTADUAL", _t(emit, "IE")), (1, "INSCRIÇÃO ESTADUAL DO SUBSTITUTO TRIBUTÁRIO",
                                                                    _t(emit, "IEST")),
                     (1, "CNPJ / CPF", doc_emit)])
    crt = _t(emit, "CRT")
    y = pg.linha(y, [(1, "CÓDIGO DO REGIME TRIBUTÁRIO", CRT_TXT.get(crt, crt)),
                     (1, "TIPO DE REGIME DE APURAÇÃO DO IBS E DA CBS", "")])  # NT 2026.010 4.6: campo reservado
    return y


def _destinatario(pg: _Pagina, y, inf) -> float:
    dest, ide = inf.find(f"{N}dest"), inf.find(f"{N}ide")
    y = pg.titulo(y - 2, "DESTINATÁRIO / REMETENTE")
    emi_d, _ = data_hora(_t(ide, "dhEmi"))
    sai_d, sai_h = data_hora(_t(ide, "dhSaiEnt"))
    end = ""
    if dest is not None:
        end = f"{_t(dest, 'enderDest/xLgr')}, {_t(dest, 'enderDest/nro')}"
        if _t(dest, "enderDest/xCpl"):
            end += f" - {_t(dest, 'enderDest/xCpl')}"
    y = pg.linha(y, [(11, "NOME / RAZÃO SOCIAL", _t(dest, "xNome")),
                     (4.2, "CNPJ / CPF", doc_fmt(_t(dest, "CNPJ"), _t(dest, "CPF")) or _t(dest, "idEstrangeiro")),
                     (2.6, "DATA DA EMISSÃO", emi_d, "centro")])
    y = pg.linha(y, [(8.4, "ENDEREÇO", end), (4.0, "BAIRRO / DISTRITO", _t(dest, "enderDest/xBairro")),
                     (2.8, "CEP", cep_fmt(_t(dest, "enderDest/CEP")), "centro"),
                     (2.6, "DATA DE ENTRADA / SAÍDA", sai_d, "centro")])
    y = pg.linha(y, [(6.6, "MUNICÍPIO", _t(dest, "enderDest/xMun")),
                     (3.6, "FONE / FAX", fone_fmt(_t(dest, "enderDest/fone"))),
                     (1.2, "UF", _t(dest, "enderDest/UF"), "centro"), (3.8, "INSCRIÇÃO ESTADUAL", _t(dest, "IE")),
                     (2.6, "HORA DE SAÍDA", sai_h, "centro")])
    return y


def _fatura(pg: _Pagina, y, inf) -> float:
    dups = inf.findall(f"{N}cobr/{N}dup")
    fat = inf.find(f"{N}cobr/{N}fat")
    if not dups and fat is None:  # NT 2026.010 4.6: quadro facultativo, suprimido sem cobrança no XML
        return y
    y = pg.titulo(y - 2, "FATURA / DUPLICATAS")
    if fat is not None:
        y = pg.linha(y, [(1, "NÚMERO DA FATURA", _t(fat, "nFat")), (1, "VALOR ORIGINAL", num(_t(fat, "vOrig")), "dir"),
                         (1, "DESCONTO", num(_t(fat, "vDesc")), "dir"), (1, "VALOR LÍQUIDO", num(_t(fat, "vLiq")), "dir")])
    por_linha = 6
    for i in range(0, len(dups), por_linha):
        grupo = dups[i:i + por_linha]
        campos = []
        for d in grupo:
            venc, _ = data_hora(_t(d, "dVenc"))
            campos.append((1, f"DUPLICATA {_t(d, 'nDup')}", f"{venc}  {num(_t(d, 'vDup'))}"))
        campos += [(1, "", "")] * (por_linha - len(grupo))
        y = pg.linha(y, campos)
    return y


def _totais(pg: _Pagina, y, inf) -> float:
    t = inf.find(f"{N}total/{N}ICMSTot")
    y = pg.titulo(y - 2, "TOTAL DOS PRODUTOS E TOTAL DA NOTA")
    vnf = _t(inf, "total/vNFTot") or _t(t, "vNF")  # NT 2026.010 4.11: coincide com vNFTot quando informado
    y = pg.linha(y, [(1, "VALOR TOTAL DOS PRODUTOS", num(_t(t, "vProd")), "dir"),
                     (1, "VALOR DO FRETE", num(_t(t, "vFrete")), "dir"), (1, "VALOR DO SEGURO", num(_t(t, "vSeg")), "dir"),
                     (1, "DESCONTO", num(_t(t, "vDesc")), "dir"), (1, "OUTRAS DESPESAS", num(_t(t, "vOutro")), "dir"),
                     (1, "VALOR TOTAL DA NOTA", num(vnf), "dir")])
    y = pg.titulo(y - 2, "TOTAL DO ICMS / IPI")
    y = pg.linha(y, [(1, "BASE DE CÁLCULO DO ICMS", num(_t(t, "vBC")), "dir"),
                     (1, "VALOR DO ICMS", num(_t(t, "vICMS")), "dir"),
                     (1, "BASE DE CÁLCULO DO ICMS ST", num(_t(t, "vBCST")), "dir"),
                     (1, "VALOR DO ICMS ST", num(_t(t, "vST")), "dir"), (1, "VALOR DO IPI", num(_t(t, "vIPI")), "dir")])
    # condicionados (NT 4.6): só se o XML traz valor diferente de zero
    cond = [(rot, _t(t, tag)) for rot, tag in (("VALOR DO FCP", "vFCP"), ("VALOR DO FCP RETIDO POR ST", "vFCPST"),
                                                ("VALOR DO DIFAL NA UF DE DESTINO", "vICMSUFDest"),
                                                ("VALOR DO FCP NA UF DE DESTINO", "vFCPUFDest"))]
    cond = [(r, v) for r, v in cond if (_dec(v) or 0) != 0]
    if cond:
        y = pg.linha(y, [(1, r, num(v), "dir") for r, v in cond])
    mono = [(rot, _t(t, tag)) for rot, tag in (("BC DO ICMS MONOFÁSICO", "qBCMono"), ("VALOR DO ICMS MONOFÁSICO", "vICMSMono"),
                                                ("BC DO ICMS MONOFÁSICO POR RETENÇÃO", "qBCMonoReten"),
                                                ("VALOR DO ICMS MONOFÁSICO POR RETENÇÃO", "vICMSMonoReten"))]
    mono = [(r, v) for r, v in mono if (_dec(v) or 0) != 0]
    if mono:
        y = pg.linha(y, [(1, r, num(v), "dir") for r, v in mono])
    # NT 2026.010 4.1: novo bloco; campos vazios quando o XML não traz o grupo IBSCBSTot / ISTot
    ib = inf.find(f"{N}total/{N}IBSCBSTot")
    y = pg.titulo(y - 2, "TOTAL DO IBS / CBS / IS")
    y = pg.linha(y, [(1, "VALOR DA CBS", num(_t(ib, "gCBS/vCBS")), "dir"),
                     (1, "VALOR DO IBS UF", num(_t(ib, "gIBS/gIBSUF/vIBSUF")), "dir"),
                     (1, "VALOR DO IBS MUNICÍPIO", num(_t(ib, "gIBS/gIBSMun/vIBSMun")), "dir"),
                     (1, "VALOR DO IMPOSTO SELETIVO", num(_t(inf, "total/ISTot/vIS")), "dir")])
    gm = ib.find(f"{N}gMono") if ib is not None else None
    if gm is not None:
        y = pg.linha(y, [(1, "VALOR DO IBS MONOFÁSICO", num(_t(gm, "vIBSMono")), "dir"),
                         (1, "VALOR DA CBS MONOFÁSICA", num(_t(gm, "vCBSMono")), "dir"),
                         (1, "VALOR DO IBS MONOFÁSICO POR RETENÇÃO", num(_t(gm, "vIBSMonoReten")), "dir"),
                         (1, "VALOR DA CBS MONOFÁSICA POR RETENÇÃO", num(_t(gm, "vCBSMonoReten")), "dir")])
    return y


def _transporte(pg: _Pagina, y, inf) -> float:
    tr = inf.find(f"{N}transp")
    y = pg.titulo(y - 2, "TRANSPORTADOR / VOLUMES TRANSPORTADOS")
    ta, vei = tr.find(f"{N}transporta") if tr is not None else None, tr.find(f"{N}veicTransp") if tr is not None else None
    mod = _t(tr, "modFrete")
    y = pg.linha(y, [(5.0, "RAZÃO SOCIAL", _t(ta, "xNome")), (4.6, "FRETE POR CONTA", FRETE_TXT.get(mod, mod)),
                     (1.8, "CÓDIGO ANTT", _t(vei, "RNTC")), (1.8, "PLACA DO VEÍCULO", _t(vei, "placa")),
                     (0.8, "UF", _t(vei, "UF"), "centro"),
                     (3.5, "CNPJ / CPF", doc_fmt(_t(ta, "CNPJ"), _t(ta, "CPF")))])
    if ta is not None or tr.find(f"{N}vol") is not None:
        y = pg.linha(y, [(7.6, "ENDEREÇO", _t(ta, "xEnder")), (5.6, "MUNICÍPIO", _t(ta, "xMun")),
                         (0.8, "UF", _t(ta, "UF"), "centro"), (3.5, "INSCRIÇÃO ESTADUAL", _t(ta, "IE"))])
        vol = tr.find(f"{N}vol")
        y = pg.linha(y, [(1, "QUANTIDADE", _t(vol, "qVol"), "dir"), (1, "ESPÉCIE", _t(vol, "esp")),
                         (1, "MARCA", _t(vol, "marca")), (1, "NUMERAÇÃO", _t(vol, "nVol")),
                         (1, "PESO BRUTO", num(_t(vol, "pesoB"), 3), "dir"),
                         (1, "PESO LÍQUIDO", num(_t(vol, "pesoL"), 3), "dir")])
    return y


def _issqn(pg: _Pagina, y, inf, emit) -> float:
    iss = inf.find(f"{N}total/{N}ISSQNtot")
    if iss is None:  # NT 2026.010 4.6 / MOC: suprimido quando não se aplica
        return y
    y = pg.titulo(y - 2, "CÁLCULO DO ISSQN")
    return pg.linha(y, [(1, "INSCRIÇÃO MUNICIPAL", _t(emit, "IM")),
                        (1, "VALOR TOTAL DOS SERVIÇOS", num(_t(iss, "vServ")), "dir"),
                        (1, "BASE DE CÁLCULO DO ISSQN", num(_t(iss, "vBC")), "dir"),
                        (1, "VALOR DO ISSQN", num(_t(iss, "vISS")), "dir")])


H_ADIC = 3.2 * cm


def _adicionais(pg: _Pagina, y, inf, raiz) -> float:
    c = pg.c
    y = pg.titulo(y - 2, "DADOS ADICIONAIS")
    qr = _t(raiz, "infNFeSupl/qrCode")
    w_qr = 3.2 * cm if qr else 0
    w_fisco = 5.0 * cm
    w_inf = LARG - w_fisco - w_qr
    texto = []
    if _t(inf, "infAdic/infAdFisco"):
        texto.append(_t(inf, "infAdic/infAdFisco"))
    if _t(inf, "infAdic/infCpl"):
        texto.append(_t(inf, "infAdic/infCpl"))
    if _t(inf, "infRespTec/CNPJ"):
        texto.append(f"Responsável técnico: {doc_fmt(_t(inf, 'infRespTec/CNPJ'))} - {_t(inf, 'infRespTec/xContato')} - "
                     f"{_t(inf, 'infRespTec/email')}")
    pg.campo(MX, y, w_inf, H_ADIC, "INFORMAÇÕES COMPLEMENTARES")
    c.setFont(F, 6.4)
    yy = y - 12
    for ln in _quebrar("\n".join(texto), F, 6.4, w_inf - 6)[: int((H_ADIC - 14) // 7.6)]:
        c.drawString(MX + 3, yy, ln)
        yy -= 7.6
    pg.campo(MX + w_inf, y, w_fisco, H_ADIC, "RESERVADO AO FISCO")
    if qr:  # NT 2026.010 4.7: só quando o XML traz o grupo infNFeSupl
        import qrcode
        from reportlab.lib.utils import ImageReader
        x = MX + w_inf + w_fisco
        pg.campo(x, y, w_qr, H_ADIC, "QR CODE")
        img = qrcode.make(qr, border=0)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        lado = min(w_qr, H_ADIC) - 0.55 * cm
        c.drawImage(ImageReader(buf), x + (w_qr - lado) / 2, y - H_ADIC + 0.15 * cm, lado, lado)
    return y - H_ADIC


def _marca(c, tpamb: str, cancelada: bool):
    textos = []
    if tpamb == "2":
        textos.append("SEM VALOR FISCAL")
    if cancelada:
        textos.append("CANCELADA")
    if not textos:
        return
    c.saveState()
    c.setFillColor(Color(0.75, 0.1, 0.1, alpha=0.18))
    c.translate(PW / 2, PH / 2)
    c.rotate(45)
    c.setFont(FB, 64)
    for i, t in enumerate(textos):
        c.drawCentredString(0, -i * 72, t)
    c.restoreState()


def _rodape(c):
    c.setFont(F, 5.2)
    c.drawRightString(MX + LARG, MY - 7 + 4, f"Impresso em {dt.datetime.now():%d/%m/%Y %H:%M:%S} - Central Fiscal CT Price")


# --------------------------------------------------------------------------- geração
def gerar_pdf_xml(raiz, *, cancelada: bool = False) -> bytes:
    inf = raiz.find(f".//{N}infNFe")
    if inf is None:
        raise BloqueioFiscal("XML sem infNFe")
    ide, emit = inf.find(f"{N}ide"), inf.find(f"{N}emit")
    chave = inf.get("Id", "")[3:]
    numero = f"{int(_t(ide, 'nNF')):09d}"
    numero = f"{numero[:3]}.{numero[3:6]}.{numero[6:]}"
    serie = f"{int(_t(ide, 'serie')):03d}"
    itens = _itens(inf)
    ws = _larguras()

    # paginação: altura disponível para itens na 1ª página e nas seguintes
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"DANFE {chave}")
    c.setAuthor("Central Fiscal CT Price")

    def primeira(folha):
        pg = _Pagina(c)
        y = PH - MY
        y = _canhoto(pg, y, _t(emit, "xNome"), numero, serie)
        y = _cabecalho(pg, y, raiz, inf, folha, numero, serie, chave)
        y = _destinatario(pg, y, inf)
        y = _fatura(pg, y, inf)
        y = _totais(pg, y, inf)
        y = _transporte(pg, y, inf)
        return pg, _cab_itens(pg, y)

    def seguinte(folha):
        pg = _Pagina(c)
        y = _cabecalho(pg, PH - MY, raiz, inf, folha, numero, serie, chave)
        return pg, _cab_itens(pg, y - 2)

    # simula para contar páginas
    def distribuir():
        paginas, atual = [], []
        sim = canvas.Canvas(io.BytesIO(), pagesize=A4)
        nonlocal c
        real, c = c, sim
        _, y0 = primeira("1/1")
        rodape_1 = MY + H_ADIC + 8.5 + 4 + _issqn_altura(inf)
        _, ys = seguinte("1/1")
        c = real
        y, limite = y0, rodape_1
        for it in itens:
            h = _altura_item(it, ws)
            if y - h < limite and atual:
                paginas.append(atual)
                atual, y, limite = [], ys, MY + 10
            atual.append(it)
            y -= h
        paginas.append(atual)
        return paginas

    paginas = distribuir()
    total = len(paginas)
    tpamb = _t(ide, "tpAmb")
    for n, grupo in enumerate(paginas, start=1):
        folha = f"{n}/{total}"
        pg, y = primeira(folha) if n == 1 else seguinte(folha)
        for it in grupo:
            y = _desenhar_item(pg, y, it)
        if n == 1:
            if _issqn_altura(inf):
                _issqn(pg, MY + H_ADIC + 8.5 + _issqn_altura(inf), inf, emit)
            _adicionais(pg, MY + H_ADIC + 8.5, inf, raiz)
        _marca(c, tpamb, cancelada)
        _rodape(c)
        c.showPage()
    c.save()
    return buf.getvalue()


def _issqn_altura(inf) -> float:
    return (H_CAMPO + 8.5 + 2) if inf.find(f"{N}total/{N}ISSQNtot") is not None else 0


def gerar(doc: DfeDocument) -> bytes:
    if doc.modelo != "55":
        raise BloqueioFiscal("DANFE em PDF é só para NF-e (modelo 55)")
    if doc.status not in ("autorizado", "cancelado"):
        raise BloqueioFiscal("DANFE só é gerado para NF-e autorizada (ou cancelada, com marca d'água)")
    raiz = parse_xml_armazenado(doc.xml_proc_path or doc.xml_path)
    return gerar_pdf_xml(raiz, cancelada=doc.status == "cancelado")

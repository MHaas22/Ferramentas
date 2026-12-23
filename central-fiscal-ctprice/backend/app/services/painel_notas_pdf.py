"""Relatório em PDF do Painel de Notas Fiscais: os mesmos números, filtros e linhas da tela Automação."""
from __future__ import annotations

import datetime as dt
import io
from decimal import Decimal
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from reportlab.lib.colors import HexColor, white
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..config import get_settings
from ..models import utcnow
from .painel_notas import _cnpj_f

# chave = valor do seletor da tela
FILTROS = {"pendentes": "Novidades e pendências", "novidades": "Só novidades", "painel": "Falta no painel",
           "todas": "Todas as notas"}
SITUACOES = {"ativa": "Ativa", "encerrada": "Encerrada", "sem_nota": "Sem nota (aluguel)", "removida": "Removida"}

VERDE, MENTA, TINTA, CINZA = HexColor("#05471F"), HexColor("#E5F2EA"), HexColor("#14202B"), HexColor("#5B6776")
LINHA, AVISO, OK, ZEBRA = HexColor("#D9E0E8"), HexColor("#9A5B00"), HexColor("#137A3E"), HexColor("#F7F9FB")
PAGINA, MARGEM = landscape(A4), 12 * mm
LARGURA = PAGINA[0] - 2 * MARGEM

_BASE = ParagraphStyle("base", fontName="Helvetica", fontSize=7.8, leading=9.6, textColor=TINTA)
_DIREITA = ParagraphStyle("direita", parent=_BASE, alignment=TA_RIGHT)
_CAB = ParagraphStyle("cab", parent=_BASE, fontName="Helvetica-Bold", textColor=white)
_CAB_DIR = ParagraphStyle("cabdir", parent=_CAB, alignment=TA_RIGHT)
_NUM = ParagraphStyle("num", parent=_BASE, fontName="Helvetica-Bold", fontSize=15, leading=18)
_NOTA = ParagraphStyle("nota", parent=_BASE, textColor=CINZA)


def _tx(v) -> str:
    """Texto seguro para o PDF: a fonte padrão só tem os caracteres do Windows-1252."""
    return escape(str(v or "").encode("cp1252", "replace").decode("cp1252"))


def _brl(v) -> str:
    return "—" if v is None else "R$ " + f"{Decimal(v):,.2f}".translate(str.maketrans(",.", ".,"))


def _quando(d: dt.datetime) -> str:
    return d.astimezone(ZoneInfo(get_settings().timezone)).strftime("%d/%m/%Y, %H:%M")


def filtrar(notas: list[dict], filtro: str) -> list[dict]:
    """Mesma escolha da tela (Automacao.vue, pnLinhas): novidades sempre primeiro."""
    regra = {"todas": lambda n: True,
             "novidades": lambda n: n["novidade"],
             "painel": lambda n: n["falta_no_painel"],
             "pendentes": lambda n: n["novidade"] or (n["situacao"] == "ativa" and n["pendencias"])}[filtro]
    return sorted((n for n in notas if regra(n)), key=lambda n: not n["novidade"])


def resumo(notas: list[dict]) -> list[tuple[int, str, bool]]:
    """Os seis quadros da tela: (número, legenda, é aviso)."""
    def empresas(f) -> int:
        return len({n["cnpj_emissor"] for n in notas if f(n)})
    novas = sum(1 for n in notas if n["novidade"])
    ajustar = empresas(lambda n: n["situacao"] == "ativa" and n["pendencias"])
    sem_cnpj, sem_valor = (sum(1 for n in notas if c in n["falta_no_painel"]) for c in ("CNPJ do tomador", "valor mensal"))
    sem_cert = empresas(lambda n: any(p.startswith("falta o certificado") for p in n["pendencias"]))
    return [(sum(1 for n in notas if n["situacao"] == "ativa"), "notas ativas no painel", False),
            (novas, "entradas ou saídas a revisar", novas > 0),
            (ajustar, "empresas com cadastro a ajustar na Central", ajustar > 0),
            (sem_cnpj, "notas sem CNPJ do tomador no painel", sem_cnpj > 0),
            (sem_valor, "notas sem valor do mês no painel", sem_valor > 0),
            (sem_cert, "sem certificado A1", sem_cert > 0)]


def _situacao(n: dict) -> tuple[str, object]:
    if n["novidade"]:
        return ("Nova no painel" if n["novidade"] == "nova" else "Saiu do painel"), AVISO
    if n["situacao"] != "ativa":
        return SITUACOES[n["situacao"]], CINZA
    return ("Ativa", AVISO) if n["pendencias"] or n["falta_no_painel"] else ("Pronta", OK)


def _linha(n: dict) -> list:
    empresa = f"<b>{_tx(n['razao'] or _cnpj_f(n['cnpj_emissor']))}</b><br/>{_cnpj_f(n['cnpj_emissor'])}"
    if n["grupo"]:
        empresa += f" · {_tx(n['grupo'])}"
    nota = _tx(n["tipo_nome"]) + (f"<br/>dia {n['dia_programacao']}" if n["dia_programacao"] else "")
    tomador = _tx(n["tomador"]) or "—"
    if n["tomador_cnpj"] and _cnpj_f(n["tomador_cnpj"]) not in tomador:  # no painel o nome às vezes já traz o CNPJ
        tomador += f"<br/>{_cnpj_f(n['tomador_cnpj'])}"
    falta = [f"Central: {_tx(p)}" for p in n["pendencias"]]
    if n["falta_no_painel"]:
        falta.append("No painel: falta " + _tx(" e ".join(n["falta_no_painel"])))
    if n["correcao"]:
        por = n["correcao"].get("por")
        falta.append(f"Corrigido na Central{' por ' + _tx(por) if por else ''}; volta ao painel na revisão diária")
    st, cor = _situacao(n)
    return [Paragraph(empresa, _BASE), Paragraph(nota, _BASE), Paragraph(tomador, _BASE), Paragraph(_brl(n["valor"]), _DIREITA),
            Paragraph(f'<font color="#{cor.hexval()[2:]}"><b>{st}</b></font>', _BASE),
            Paragraph("<br/>".join(falta) or "—", _BASE)]


class _Paginas(canvas.Canvas):
    """Rodapé com 'Página X de Y': o total só se sabe no fim."""
    rodape = ""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._guardadas: list[dict] = []

    def showPage(self):
        self._guardadas.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._guardadas)
        for i, estado in enumerate(self._guardadas, start=1):
            self.__dict__.update(estado)
            self.setFont("Helvetica", 7.5)
            self.setFillColor(CINZA)
            self.drawString(MARGEM, 7 * mm, self.rodape)
            self.drawRightString(PAGINA[0] - MARGEM, 7 * mm, f"Página {i} de {total}")
            super().showPage()
        super().save()


def quadros(itens: list[tuple[object, str, bool]]) -> Table:
    """Quadros do topo: (número, legenda, é aviso)."""
    n = len(itens)
    t = Table([[[Paragraph(f'<font color="#{(AVISO if aviso else VERDE).hexval()[2:]}">{num}</font>', _NUM),
                 Paragraph(leg, _NOTA)] for num, leg, aviso in itens]], colWidths=[LARGURA / n] * n)
    t.setStyle(TableStyle([("BOX", (i, 0), (i, 0), 0.6, LINHA) for i in range(n)] + [
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return t


def tabela(titulos: tuple[str, ...], linhas: list[list], larguras: tuple[float, ...]) -> Table:
    """`larguras` em fração da página; coluna de valor (título começando por "Valor") vai alinhada à direita."""
    cab = [Paragraph(t, _CAB_DIR if t.startswith("Valor") else _CAB) for t in titulos]
    t = Table([cab] + linhas, repeatRows=1, colWidths=[LARGURA * p for p in larguras])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), VERDE), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [white, ZEBRA]),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINHA), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return t


def documento(titulo: str, subtitulo: str, corpo: list, *, assunto: str, empresa: str, agora: dt.datetime) -> bytes:
    """Página paisagem com a faixa da CT Price no topo e o rodapé com a numeração."""
    def topo(c, _doc):
        c.saveState()
        alt = 17 * mm
        c.setFillColor(VERDE)
        c.rect(0, PAGINA[1] - alt, PAGINA[0], alt, stroke=0, fill=1)
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", 14)
        c.drawString(MARGEM, PAGINA[1] - 8 * mm, titulo)
        c.setFont("Helvetica", 9)
        c.drawString(MARGEM, PAGINA[1] - 13 * mm, subtitulo.encode("cp1252", "replace").decode("cp1252")[:150])
        c.setFont("Helvetica-Bold", 11)
        c.drawRightString(PAGINA[0] - MARGEM, PAGINA[1] - 8 * mm, "CT PRICE")
        c.setFont("Helvetica", 8)
        c.drawRightString(PAGINA[0] - MARGEM, PAGINA[1] - 13 * mm, "Organização Contábil")
        c.restoreState()

    buf = io.BytesIO()
    paginas = type("_P", (_Paginas,), {"rodape": " | ".join(x for x in (
        "Central Fiscal CT Price", empresa.encode("cp1252", "replace").decode("cp1252")[:80], f"gerado em {_quando(agora)}") if x)})
    SimpleDocTemplate(buf, pagesize=PAGINA, leftMargin=MARGEM, rightMargin=MARGEM, topMargin=22 * mm, bottomMargin=13 * mm,
                      title=f"{titulo} - {assunto}", author="CT Price").build(
        corpo, onFirstPage=topo, onLaterPages=topo, canvasmaker=paginas)
    return buf.getvalue()


def gerar(dados: dict, filtro: str = "pendentes", *, empresa: str = "", agora: dt.datetime | None = None) -> bytes:
    """`dados` = painel_notas.lista(). O PDF só mostra o que a tela mostra; não grava nem consulta nada."""
    agora = agora or utcnow()
    notas = dados["notas"]
    linhas = filtrar(notas, filtro)
    ultima = _quando(dt.datetime.fromisoformat(dados["ultima_revisao"])) if dados["ultima_revisao"] else "—"
    soma = sum((Decimal(n["valor"]) for n in linhas if n["valor"] is not None), Decimal(0))
    contagem = f"{len(linhas)} {'nota' if len(linhas) == 1 else 'notas'} neste relatório"
    if soma:
        contagem += f" | soma dos valores mensais informados: {_brl(soma)}"
    corpo = [quadros(resumo(notas)), Spacer(1, 4 * mm), Paragraph(contagem, _NOTA), Spacer(1, 2 * mm)]
    if linhas:
        corpo.append(tabela(("Empresa", "Nota", "Tomador", "Valor mensal", "Situação", "O que falta"),
                            [_linha(n) for n in linhas], (0.25, 0.115, 0.20, 0.09, 0.095, 0.25)))
    else:
        corpo.append(Paragraph("Nenhuma nota neste filtro.", _BASE))
    return documento("Painel de Notas Fiscais", f"Filtro: {FILTROS[filtro]}  |  Última revisão do painel: {ultima}", corpo,
                     assunto=FILTROS[filtro], empresa=empresa, agora=agora)

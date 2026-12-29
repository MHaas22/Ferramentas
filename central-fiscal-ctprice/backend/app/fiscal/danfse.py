"""DANFSe v2.0 gerado a partir do XML da NFS-e, conforme a Nota Técnica SE/CGNFS-e nº 008/2026 v1.02.

Desde 03/08/2026 a API nacional de geração do DANFSe está suspensa (NT 008, item 1): o sistema emissor
gera o documento. Regras seguidas (trechos em docs/referencias/nt_008_v1.02_danfse.md):

- 2.1: só imprime o que consta do XML da NFS-e (os nomes de município de prestador e tomador são a
  descrição do código IBGE do XML); campo sem informação sai com traço (nota 12).
- 2.2: A4 retrato, página única, borda de 1 pt, divisórias de 0,5 pt, cabeçalho/títulos de bloco,
  "Emitente da NFS-e" e "Valor Líquido da NFS-e + IBS/CBS" com fundo cinza 5%.
- 2.3: blocos sem dados viram a frase da NT (notas 2, 3 e 4); canhoto (opcional) não é impresso.
- 2.4: títulos de bloco 7 pt negrito caixa alta, títulos de campo 6 pt negrito, conteúdo 7 pt;
  cabeçalho com a logomarca oficial, "DANFSe v2.0 / Documento Auxiliar da NFS-e" 9 pt negrito,
  município 8 pt e ambientes 6 pt; QR Code (mín. 1,52 cm) com a Consulta Pública e o texto de 3 linhas;
  produção restrita (tpAmb=2) com "NFS-e SEM VALIDADE JURÍDICA" em vermelho.
- 2.4.5: posições e larguras sugeridas (colunas 0,30 / 5,41 / 10,51 / 15,62 cm); a altura dos blocos
  segue o que há na nota, como a NT permite.
- 2.5: marca d'água "CANCELADA" / "SUBSTITUÍDA" na diagonal, 50 pt, cinza K35.

Fontes: a NT pede Arial (títulos) e Microsoft Sans Serif (conteúdo), que não podem ser distribuídas na
imagem Docker; usamos Helvetica, a fonte padrão do PDF com as mesmas métricas da Arial.
"""
from __future__ import annotations

import datetime as dt
import io
import threading
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

import qrcode
from reportlab.lib.colors import Color, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas


LOGO = Path(__file__).parent / "dados" / "logo-nfse-horizontal.png"  # gov.br, "Logo - NFS-e - Horizontal.png"
CONSULTA = "https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave="
TZ = ZoneInfo("America/Cuiaba")
F, FB = "Helvetica", "Helvetica-Bold"
CINZA = Color(0.95, 0.95, 0.95)  # 5% de densidade
K35 = Color(0.65, 0.65, 0.65)
VERMELHO = Color(1, 0, 0)  # M100/Y100

# Descrições do leiaute (tiposSimples_v1.01.xsd)
EMITENTE = {"1": "Prestador", "2": "Tomador", "3": "Intermediário"}
SITUACAO = {"100": "NFS-e Gerada", "101": "NFS-e de Substituição Gerada", "102": "NFS-e de Decisão Judicial",
            "103": "NFS-e Avulsa", "107": "NFS-e MEI"}
FINALIDADE = {"0": "NFS-e regular"}
OP_SN = {"1": "Não Optante", "2": "Optante - Microempreendedor Individual (MEI)",
         "3": "Optante - Microempresa ou Empresa de Pequeno Porte (ME/EPP)"}
REG_AP_SN = {"1": "Regime de apuração dos tributos federais e municipal pelo SN",
             "2": "Regime de apuração dos tributos federais pelo SN e ISSQN por fora do SN conforme respectiva "
                  "legislação municipal do tributo",
             "3": "Regime de apuração dos tributos federais e municipal por fora do SN conforme respectivas "
                  "legislações federal e municipal de cada tributo"}
REG_ESP = {"0": "Nenhum", "1": "Ato Cooperado (Cooperativa)", "2": "Estimativa", "3": "Microempresa Municipal",
           "4": "Notário ou Registrador", "5": "Profissional Autônomo", "6": "Sociedade de Profissionais", "9": "Outros"}
TRIB_ISSQN = {"1": "Operação Tributável", "2": "Imunidade", "3": "Exportação de Serviço", "4": "Não Incidência"}
IMUNIDADE = {"0": "Imunidade (tipo não informado na nota de origem)",
             "1": "Patrimônio, renda ou serviços, uns dos outros (CF88, Art 150, VI, a)",
             "2": "Templos de qualquer culto (CF88, Art 150, VI, b)",
             "3": "Patrimônio, renda ou serviços dos partidos políticos, entidades sindicais, instituições de "
                  "educação e assistência social (CF88, Art 150, VI, c)",
             "4": "Livros, jornais, periódicos e o papel destinado a sua impressão (CF88, Art 150, VI, d)",
             "5": "Fonogramas e videofonogramas musicais produzidos no Brasil (CF88, Art 150, VI, e)"}
SUSPENSAO = {"1": "Exigibilidade Suspensa por Decisão Judicial", "2": "Exigibilidade Suspensa por Processo Administrativo"}
RET_ISSQN = {"1": "Não Retido", "2": "Retido pelo Tomador", "3": "Retido pelo Intermediário"}
RET_PISCOFINS = {"0": "PIS/COFINS/CSLL Não Retidos", "1": "PIS/COFINS Retidos", "2": "PIS/COFINS Não Retidos",
                 "3": "PIS/COFINS/CSLL Retidos", "4": "PIS/COFINS Retidos, CSLL Não Retido",
                 "5": "PIS Retido, COFINS/CSLL Não Retido", "6": "COFINS Retido, PIS/CSLL Não Retido",
                 "7": "PIS Não Retido, COFINS/CSLL Retidos", "8": "PIS/COFINS Não Retidos, CSLL Retido",
                 "9": "COFINS Não Retido, PIS/CSLL Retidos"}
TIPO_BM = {"1": "Isenção", "2": "Redução da BC em %", "3": "Redução da BC em R$", "4": "Alíquota Diferenciada"}
AMB_GER = {"1": "Prefeitura", "2": "Sistema Nacional da NFS-e"}
TP_AMB = {"1": "Produção", "2": "Homologação"}
UF_IBGE = {"11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO", "21": "MA", "22": "PI",
           "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL", "28": "SE", "29": "BA", "31": "MG", "32": "ES",
           "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS", "50": "MS", "51": "MT", "52": "GO", "53": "DF"}

# colunas da NT 008 item 2.4.5 (cm a partir da borda esquerda)
X0, W_PAG = 0.30, 20.40
COLS = [0.30, 5.41, 10.51, 15.62]


class DanfseErro(Exception):
    pass


# ------------------------------------------------------------------ leitura do XML
class _X:
    def __init__(self, el):
        self.el = el

    def __call__(self, caminho: str) -> str | None:
        if self.el is None:
            return None
        partes = "/".join(f"*[local-name()='{p}']" for p in caminho.split("/"))
        r = self.el.xpath(f"./{partes}")
        if not r:
            return None
        t = (r[0].text or "").strip()
        return t or None

    def no(self, caminho: str) -> "_X":
        partes = "/".join(f"*[local-name()='{p}']" for p in caminho.split("/"))
        r = self.el.xpath(f"./{partes}") if self.el is not None else []
        return _X(r[0] if r else None)

    @property
    def existe(self) -> bool:
        return self.el is not None


class _Comb(_X):
    """Lê do grupo principal e, no que faltar, do grupo emit (enderNac → end/endNac + logradouro)."""

    _EMIT = {"end/endNac": "enderNac", "end/xLgr": "enderNac/xLgr", "end/nro": "enderNac/nro",
             "end/xCpl": "enderNac/xCpl", "end/xBairro": "enderNac/xBairro"}

    def __init__(self, a: _X, b: _X):
        super().__init__(a.el)
        self.a, self.b = a, b

    def __call__(self, caminho: str) -> str | None:
        return self.a(caminho) or self.b(self._EMIT.get(caminho, caminho))

    def no(self, caminho: str) -> _X:
        n = self.a.no(caminho)
        return n if n.existe else self.b.no(self._EMIT.get(caminho, caminho))


def _dec(v: str | None) -> Decimal | None:
    try:
        return Decimal(v) if v not in (None, "") else None
    except InvalidOperation:
        return None


def brl(v) -> str:
    d = v if isinstance(v, Decimal) else _dec(v)
    if d is None:
        return "-"
    return "R$ " + f"{d:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def pct(v) -> str:
    d = _dec(v)
    return "-" if d is None else f"{d:.2f}".replace(".", ",") + "%"


def doc_fmt(x: _X) -> str:
    if c := x("CNPJ"):
        return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}" if len(c) == 14 else c
    if c := x("CPF"):
        return f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]}" if len(c) == 11 else c
    return x("NIF") or "-"


def cep_fmt(c: str | None) -> str:
    return f"{c[:2]}.{c[2:5]}-{c[5:]}" if c and len(c) == 8 else (c or "-")


def data_br(v: str | None, hora: bool = False) -> str:
    if not v:
        return "-"
    try:
        if not hora:
            return dt.date.fromisoformat(v[:10]).strftime("%d/%m/%Y")
        d = dt.datetime.fromisoformat(v)
        if d.tzinfo:
            d = d.astimezone(TZ)
        return d.strftime("%d/%m/%Y %H:%M:%S")
    except ValueError:
        return v


def _ou(*v) -> str:
    for x in v:
        if x:
            return x
    return "-"


def _nome_mun(cmun: str | None, nomes: dict[str, str]) -> str:
    if not cmun:
        return "-"
    nome = nomes.get(cmun)
    uf = UF_IBGE.get(cmun[:2], "")
    return f"{nome} / {uf}" if nome else (f"{cmun} / {uf}" if uf else cmun)


# ------------------------------------------------------------------ desenho
class _Pagina:
    def __init__(self, c: canvas.Canvas):
        self.c = c
        self.h = A4[1]

    def y(self, top_cm: float, alt_cm: float) -> float:  # topo em cm (a partir do alto) → base em pt
        return self.h - (top_cm + alt_cm) * cm

    def caixa(self, x, top, w, alt, fundo=None):
        self.c.setLineWidth(0.5)
        if fundo:
            self.c.setFillColor(fundo)
            self.c.rect(x * cm, self.y(top, alt), w * cm, alt * cm, stroke=1, fill=1)
            self.c.setFillColor(black)
        else:
            self.c.rect(x * cm, self.y(top, alt), w * cm, alt * cm, stroke=1, fill=0)

    def texto(self, x, top, s, fonte=F, tam=7.0, cor=black, largura=None, centro=False):
        s = _cabe(s, fonte, tam, largura) if largura else s
        self.c.setFont(fonte, tam)
        self.c.setFillColor(cor)
        base = self.h - top * cm - tam
        if centro:
            self.c.drawCentredString(x * cm, base, s)
        else:
            self.c.drawString(x * cm, base, s)
        self.c.setFillColor(black)

    def campo(self, x, top, w, alt, rotulo, valor, rot_tam=6.0, val_tam=7.0, fundo=None, rot_caixa_alta=False):
        self.caixa(x, top, w, alt, fundo)
        self.texto(x + 0.08, top + 0.05, rotulo.upper() if rot_caixa_alta else rotulo, FB, rot_tam, largura=w - 0.16)
        self.texto(x + 0.08, top + 0.05 + (rot_tam + 1.5) / 28.35, valor or "-", F, val_tam, largura=w - 0.16)

    def paragrafo(self, x, top, w, alt, texto, tam=7.0) -> None:
        linhas = _quebrar(texto, F, tam, (w - 0.16) * cm)
        cabe = max(1, int((alt - 0.1) * cm // (tam + 1.5)))
        if len(linhas) > cabe:
            linhas = linhas[:cabe]
            linhas[-1] = _cabe(linhas[-1] + " ...", F, tam, w - 0.16)
        self.c.setFont(F, tam)
        for i, ln in enumerate(linhas):
            self.c.drawString((x + 0.08) * cm, self.h - top * cm - tam - i * (tam + 1.5), ln)


def _cabe(s: str, fonte: str, tam: float, largura_cm: float) -> str:
    s = str(s)
    if stringWidth(s, fonte, tam) <= largura_cm * cm:
        return s
    while s and stringWidth(s + "...", fonte, tam) > largura_cm * cm:
        s = s[:-1]
    return s + "..."


def _quebrar(texto: str, fonte: str, tam: float, largura_pt: float) -> list[str]:
    out: list[str] = []
    for par in (texto or "").splitlines() or [""]:
        linha = ""
        for p in par.split(" "):
            t = (linha + " " + p).strip()
            if stringWidth(t, fonte, tam) <= largura_pt:
                linha = t
            else:
                if linha:
                    out.append(linha)
                while stringWidth(p, fonte, tam) > largura_pt:  # palavra maior que a linha
                    i = len(p)
                    while i > 1 and stringWidth(p[:i], fonte, tam) > largura_pt:
                        i -= 1
                    out.append(p[:i])
                    p = p[i:]
                linha = p
        out.append(linha)
    return out


def _qr_png(url: str) -> ImageReader:
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0, box_size=8)
    q.add_data(url)
    q.make(fit=True)
    b = io.BytesIO()
    q.make_image(fill_color="black", back_color="white").save(b, format="PNG")
    b.seek(0)
    return ImageReader(b)


# ------------------------------------------------------------------ geração
_PDFIUM = threading.Lock()  # o PDFium não aceita uso por duas threads ao mesmo tempo


def imagens(pdf: bytes, dpi: int = 130) -> list[bytes]:
    """As páginas do PDF em PNG, para o painel (roda isolado dentro do Claude) e para a página pública da nota."""
    import pypdfium2
    saida = []
    with _PDFIUM:
        doc = pypdfium2.PdfDocument(pdf)
        try:
            for pagina in doc:
                b = io.BytesIO()
                pagina.render(scale=dpi / 72).to_pil().convert("RGB").quantize(32).save(b, "PNG", optimize=True)
                saida.append(b.getvalue())
        finally:
            doc.close()
    return saida


def gerar(xml_nfse: bytes, *, municipios: dict[str, str] | None = None, cancelada: bool = False,
          substituida: bool = False, simulado: bool = False) -> bytes:
    """PDF do DANFSe (NT 008/2026 v1.02) a partir do XML da NFS-e autorizada.

    `municipios`: nome do município por código IBGE, para descrever cMun de prestador/tomador
    (o XML da NFS-e só traz o nome do município emissor, de prestação e de incidência)."""
    from ..services.dps import parse_seguro  # import local: services importa este módulo
    try:
        raiz = parse_seguro(xml_nfse)
    except Exception as e:  # noqa: BLE001
        raise DanfseErro(f"XML da NFS-e ilegível: {e}") from None
    nos = raiz.xpath("//*[local-name()='infNFSe']")
    if not nos:
        raise DanfseErro("XML não contém infNFSe")
    nf = _X(nos[0])
    dps = nf.no("DPS/infDPS")
    if not dps.existe:
        raise DanfseErro("XML da NFS-e sem a DPS")
    nomes = dict(municipios or {})
    chave = (nf.el.get("Id") or "").removeprefix("NFS")
    if not chave:
        raise DanfseErro("NFS-e sem chave de acesso (Id)")

    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=A4)
    c.setTitle(f"DANFSe {chave}")
    c.setAuthor("CT Price - Central de Documentos Fiscais")
    p = _Pagina(c)
    W = [COLS[1] - COLS[0], COLS[2] - COLS[1], COLS[3] - COLS[2], X0 + W_PAG - COLS[3]]

    # ---------------- cabeçalho (0,30 → 1,46)
    p.caixa(X0, 0.30, W_PAG, 1.16, CINZA)
    if LOGO.exists():
        c.drawImage(ImageReader(str(LOGO)), 0.49 * cm, p.y(0.44, 0.85), width=4.0 * cm, height=0.85 * cm,
                    preserveAspectRatio=True, anchor="w", mask="auto")
    p.texto(10.50, 0.42, "DANFSe v2.0", FB, 9, centro=True)
    p.texto(10.50, 0.78, "Documento Auxiliar da NFS-e", FB, 9, centro=True)
    tp_amb = dps("tpAmb")
    if tp_amb == "2":
        p.texto(10.50, 1.12, "NFS-e SEM VALIDADE JURÍDICA", FB, 9, cor=VERMELHO, centro=True)
    ctn = dps("serv/cServ/cTribNac") or ""
    if ctn[:2] != "99":  # NT: não exibir o município quando o item do cTribNac for 99
        mun_emi = f"{_ou(nf('xLocEmi'))} / {_ou(nf('emit/enderNac/UF'))}"
        p.texto(15.70, 0.38, f"Município: {mun_emi}", F, 8, largura=4.9)
    p.texto(15.70, 0.80, f"Ambiente Gerador: {AMB_GER.get(nf('ambGer') or '', '-')}", F, 6, largura=4.9)
    p.texto(15.70, 1.05, f"Tipo de Ambiente: {TP_AMB.get(tp_amb or '', '-')}", F, 6, largura=4.9)

    # ---------------- dados da NFS-e (1,48 → 4,32)
    top = 1.48
    p.caixa(X0, top, W_PAG, 2.84)
    p.campo(X0, top, 15.30, 0.77, "CHAVE DE ACESSO DA NFS-E", chave, 7, 7)
    linhas = [
        [("NÚMERO DA NFS-E", _ou(nf("nNFSe"))), ("COMPETÊNCIA DA NFS-E", data_br(dps("dCompet"))),
         ("DATA E HORA DA EMISSÃO DA NFS-E", data_br(nf("dhProc"), True))],
        [("NÚMERO DA DPS", _ou(dps("nDPS"))), ("SÉRIE DA DPS", _ou(dps("serie"))),
         ("DATA E HORA DA EMISSÃO DA DPS", data_br(dps("dhEmi"), True))],
        [("EMITENTE DA NFS-E", EMITENTE.get(dps("tpEmit") or "", "-")),
         ("SITUAÇÃO DA NFS-E", SITUACAO.get(nf("cStat") or "", _ou(nf("cStat")))),
         ("FINALIDADE", FINALIDADE.get(dps("IBSCBS/finNFSe") or "", "-"))],
    ]
    for i, linha in enumerate(linhas):
        t = 2.27 + i * 0.69
        for j, (rot, val) in enumerate(linha):
            p.campo(COLS[j] if j < 2 else COLS[2], t, 5.09 if j < 2 else 5.09, 0.67, rot, val, 7, 7,
                    fundo=CINZA if (i == 2 and j == 0) else None)
    c.drawImage(_qr_png(CONSULTA + chave), 17.48 * cm, p.y(1.67, 1.52), width=1.52 * cm, height=1.52 * cm)
    for i, ln in enumerate(["A autenticidade desta NFS-e pode ser verificada", "pela leitura deste código QR ou pela consulta",
                            "da chave de acesso no portal nacional da NFS-e"]):
        p.texto(18.24, 3.36 + i * 0.25, ln, F, 6, centro=True)

    # ---------------- blocos com linhas de 4 campos (altura conforme a nota)
    y = 4.34
    H = 0.63

    def bloco(titulo: str, linhas_bloco: list[list[tuple[str, str, int]]]):
        """linhas: [(rótulo, valor, nº de colunas ocupadas)]; o título ocupa a 1ª célula da 1ª linha."""
        nonlocal y
        for k, ln in enumerate(linhas_bloco):
            col = 0
            if k == 0:
                p.caixa(COLS[0], y, W[0], H, CINZA)
                p.texto(COLS[0] + 0.08, y + 0.2, titulo, FB, 7, largura=W[0] - 0.16)
                col = 1
            for rot, val, span in ln:
                w = sum(W[col:col + span])
                p.campo(COLS[col], y, w, H, rot, val)
                col += span
            y += H + 0.01

    def frase(texto: str):
        nonlocal y
        p.caixa(X0, y, W_PAG, 0.32, CINZA)
        p.texto(X0 + 0.08, y + 0.04, texto, FB, 7, largura=W_PAG - 0.16)
        y += 0.33

    def endereco(e: _X) -> str:
        partes = [e(t) for t in ("end/xLgr", "end/nro", "end/xCpl", "end/xBairro")]
        return ", ".join(x for x in partes if x) or "-"

    def pessoa(x: _X, titulo: str, com_im: bool = True, emit: _X | None = None):
        """emit: grupo infNFSe/emit, que o Sistema Nacional preenche com nome e endereço do emitente quando a
        DPS do prestador emitente só traz o CNPJ/CPF (os dados continuam sendo do XML da NFS-e)."""
        if emit is not None and emit.existe:
            x = _Comb(x, emit)
        nac = x.no("end/endNac")
        ext = x.no("end/endExt")
        if nac.existe:
            mun, ibge_cep = _nome_mun(nac("cMun"), nomes), f"{_ou(nac('cMun'))} / {cep_fmt(nac('CEP'))}"
        elif ext.existe:
            mun, ibge_cep = f"{_ou(ext('xCidade'))} / {_ou(ext('cPais'))}", f"- / {_ou(ext('cEndPost'))}"
        else:
            mun, ibge_cep = "-", "-"
        l1 = [("CNPJ / CPF / NIF", doc_fmt(x), 1)]
        l1 += [("Indicador Municipal (Inscrição)", _ou(x("IM")), 1)] if com_im else [("", "", 1)]
        l1 += [("Telefone", _ou(x("fone")), 1)]
        bloco(titulo, [l1, [("Nome / Nome Empresarial", _ou(x("xNome")), 2), ("Município / Sigla UF", mun, 1),
                            ("Código IBGE / CEP", ibge_cep, 1)]])
        # linha de endereço/e-mail (nota 1: pode ser suprimida; impressa quando há dado)
        if endereco(x) != "-" or x("email"):
            p.campo(COLS[0], y, W[0] + W[1], H, "Endereço", endereco(x))
            p.campo(COLS[2], y, W[2] + W[3], H, "E-mail", _ou(x("email")))
            y_inc()

    def y_inc():
        nonlocal y
        y += H + 0.01

    prest = dps.no("prest")
    pessoa(prest, "PRESTADOR / FORNECEDOR", emit=nf.no("emit") if dps("tpEmit") in (None, "1") else None)
    reg = prest.no("regTrib")
    op = reg("opSimpNac")
    p.campo(COLS[0], y, W[0] + W[1], H, "Simples Nacional na Data de Competência", OP_SN.get(op or "", "-"))
    p.campo(COLS[2], y, W[2] + W[3], H, "Regime de Apuração Tributária pelo SN", REG_AP_SN.get(reg("regApTribSN") or "", "-"))
    y_inc()

    toma = dps.no("toma")
    if toma.existe:
        pessoa(toma, "TOMADOR / ADQUIRENTE")
    else:
        frase("TOMADOR/ADQUIRENTE DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e")
    dest = dps.no("IBSCBS/dest")
    if dest.existe:
        pessoa(dest, "DESTINATÁRIO DA OPERAÇÃO", com_im=False)
    elif toma.existe and dps("IBSCBS/indDest") in (None, "0"):
        frase("O DESTINATÁRIO É O PRÓPRIO TOMADOR/ADQUIRENTE DA OPERAÇÃO")
    else:
        frase("DESTINATÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e")
    interm = dps.no("interm")
    if interm.existe:
        pessoa(interm, "INTERMEDIÁRIO DA OPERAÇÃO")
    else:
        frase("INTERMEDIÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e")

    # ---------------- serviço prestado
    cserv = dps.no("serv/cServ")
    ctm = cserv("cTribMun")
    cod = (f"{ctn[:2]}.{ctn[2:4]}.{ctn[4:6]}" if len(ctn) == 6 else _ou(ctn)) + (f" / {ctm}" if ctm else "")
    nbs = cserv("cNBS")
    nbs_fmt = f"{nbs[0]}.{nbs[1:5]}.{nbs[5:7]}.{nbs[7:]}" if nbs and len(nbs) == 9 else _ou(nbs)
    loc_prest = dps("serv/locPrest/cLocPrestacao")
    if loc_prest:
        local = f"{_ou(nf('xLocPrestacao'))} / {UF_IBGE.get(loc_prest[:2], '-')} / BR"
    else:
        local = f"{_ou(nf('xLocPrestacao'))} / - / {_ou(dps('serv/locPrest/cPaisPrestacao'))}"
    bloco("SERVIÇO PRESTADO", [[("Código de Tributação Nacional / Municipal", cod, 1), ("Código da NBS", nbs_fmt, 1),
                                ("Local da Prestação / Sigla UF / País", local, 1)]])
    desc_cod = nf("xTribMun") or nf("xTribNac") or "-"
    p.caixa(X0, y, W_PAG, 0.38)
    p.texto(X0 + 0.08, y + 0.08, desc_cod, F, 7, largura=W_PAG - 0.16)
    y += 0.39
    desc = cserv("xDescServ") or "-"
    alt_desc = max(0.63, min(3.2, 0.32 + len(_quebrar(desc, F, 7, (W_PAG - 0.16) * cm)) * 0.30))
    p.caixa(X0, y, W_PAG, alt_desc)
    p.texto(X0 + 0.08, y + 0.05, "Descrição do Serviço", FB, 6)
    p.paragrafo(X0, y + 0.30, W_PAG, alt_desc - 0.30, desc)
    y += alt_desc + 0.01

    # ---------------- tributação municipal (ISSQN)
    tmun = dps.no("valores/trib/tribMun")
    trib = tmun("tribISSQN")
    val = nf.no("valores")
    if trib == "4" or not tmun.existe:
        frase("TRIBUTAÇÃO MUNICIPAL (ISSQN) - OPERAÇÃO NÃO SUJEITA AO ISSQN")
    else:
        pais_inc = tmun("cPaisResult") or "BR"
        inc = f"{_ou(nf('xLocIncid'))} / {UF_IBGE.get((nf('cLocIncid') or '')[:2], '-')} / {pais_inc}"
        bloco("TRIBUTAÇÃO MUNICIPAL (ISSQN)", [[("Tipo de Tributação do ISSQN", TRIB_ISSQN.get(trib or "", "-"), 1),
                                                ("Município / Sigla UF / País de Incidência do ISSQN", inc, 2)]])
        l2 = [("Regime Especial de Tributação do ISSQN", REG_ESP.get(reg("regEspTrib") or "", "-")),
              ("Tipo de Imunidade do ISSQN", IMUNIDADE.get(tmun("tpImunidade") or "", "-")),
              ("Suspensão da Exigibilidade do ISSQN", SUSPENSAO.get(tmun("exigSusp/tpSusp") or "", "-")),
              ("Número Processo Suspensão", _ou(tmun("exigSusp/nProcesso")))]
        if any(v != "-" for _, v in l2[1:]) or reg("regEspTrib") not in (None, "0"):  # nota 5
            for j, (r, v) in enumerate(l2):
                p.campo(COLS[j], y, W[j], H, r, v)
            y_inc()
        vdr = dps("valores/vDedRed/vDR") or val("vCalcDR")
        l3 = [("Benefício Municipal", TIPO_BM.get(val("tpBM") or "", "-")),
              ("Cálculo do BM", brl(val("vCalcBM") or tmun("BM/vRedBCBM")) if (val("vCalcBM") or tmun("BM/vRedBCBM")) else "-"),
              ("Total Deduções/Reduções", brl(vdr) if vdr else "-"),
              ("Desconto Incondicionado", brl(dps("valores/vDescCondIncond/vDescIncond")) if dps("valores/vDescCondIncond/vDescIncond") else "-")]
        if any(v != "-" for _, v in l3):  # nota 5
            for j, (r, v) in enumerate(l3):
                p.campo(COLS[j], y, W[j], H, r, v)
            y_inc()
        l4 = [("BC ISSQN", brl(val("vBC"))), ("Alíquota Aplicada", pct(val("pAliqAplic"))),
              ("Retenção do ISSQN", RET_ISSQN.get(tmun("tpRetISSQN") or "", "-")), ("ISSQN Apurado", brl(val("vISSQN")))]
        for j, (r, v) in enumerate(l4):
            p.campo(COLS[j], y, W[j], H, r, v)
        y_inc()

    # ---------------- tributação federal (exceto CBS)
    fed = dps.no("valores/trib/tribFed")
    pc = fed.no("piscofins")
    ret_pc = pc("tpRetPisCofins")
    csll = _dec(fed("vRetCSLL")) or Decimal(0)
    if ret_pc == "1":
        contrib = csll + (_dec(pc("vPis")) or 0) + (_dec(pc("vCofins")) or 0)
    else:
        contrib = _dec(fed("vRetCSLL"))
    bloco("TRIBUTAÇÃO FEDERAL (EXCETO CBS)", [[("IRRF", brl(fed("vRetIRRF")) if fed("vRetIRRF") else "-", 1),
                                               ("Contribuição Previdenciária - Retida", brl(fed("vRetCP")) if fed("vRetCP") else "-", 1),
                                               ("Contribuições Sociais - Retidas", brl(contrib) if contrib is not None else "-", 1)]])
    compet = dps("dCompet") or ""
    if compet[:4] and compet[:4] <= "2026":  # nota 6
        pis = "R$ 0,00" if ret_pc == "1" else (brl(pc("vPis")) if pc("vPis") else "-")
        cof = "R$ 0,00" if ret_pc == "1" else (brl(pc("vCofins")) if pc("vCofins") else "-")
        p.campo(COLS[0], y, W[0], H, "PIS - Débito Apuração Própria", pis)
        p.campo(COLS[1], y, W[1], H, "COFINS - Débito Apuração Própria", cof)
        p.campo(COLS[2], y, W[2] + W[3], H, "Descrição Contrib. Sociais - Retidas", RET_PISCOFINS.get(ret_pc or "", "-"))
        y_inc()

    # ---------------- tributação IBS / CBS
    ib = nf.no("IBSCBS")
    gib = dps.no("IBSCBS/valores/trib/gIBSCBS")
    cst = f"{_ou(gib('CST'))} / {_ou(gib('cClassTrib'))}" if gib.existe else "-"
    ind = (f"{_ou(dps('IBSCBS/cIndOp'))} / {_ou(ib('cLocalidadeIncid'))} / {_ou(ib('xLocalidadeIncid'))} / "
           f"{UF_IBGE.get((ib('cLocalidadeIncid') or '')[:2], '-')}") if ib.existe or dps("IBSCBS/cIndOp") else "-"
    iv = ib.no("valores")
    excl = [_dec(dps("valores/vDescCondIncond/vDescIncond")), _dec(iv("vCalcReeRepRes")), _dec(val("vISSQN")),
            _dec(pc("vPis")), _dec(pc("vCofins"))]
    excl_txt = brl(sum((e for e in excl if e is not None), Decimal(0))) if ib.existe else "-"
    tot = ib.no("totCIBS")

    def m(v):
        return brl(v) if v else "-"

    bloco("TRIBUTAÇÃO IBS / CBS", [
        [("CST / cClassTrib", cst, 1), ("Indicador de Operação / Código IBGE Incidência / Município Incidência / Sigla UF", ind, 2)],
        [("Exclusões e Reduções da Base de Cálculo", excl_txt, 1), ("Base de Cálculo Após Exclusões e Reduções", m(iv("vBC")), 1),
         ("Red. Alíquota IBS / Red. Alíquota CBS", " / ".join(pct(iv(t)) for t in ("uf/pRedAliqUF", "mun/pRedAliqMun", "fed/pRedAliqCBS"))
          if ib.existe else "-", 1)],
    ])
    for j, (r, v) in enumerate([("Alíquota - IBS UF / IBS Mun", f"{pct(iv('uf/pIBSUF'))} / {pct(iv('mun/pIBSMun'))}" if ib.existe else "-"),
                                ("Alíq. Efetiva Municipal - IBS", pct(iv("mun/pAliqEfetMun"))),
                                ("Valor Apurado Municipal - IBS", m(tot("gIBS/gIBSMunTot/vIBSMun"))),
                                ("Alíq. Efetiva Estadual - IBS", pct(iv("uf/pAliqEfetUF")))]):
        p.campo(COLS[j], y, W[j], H, r, v)
    y_inc()
    for j, (r, v) in enumerate([("Valor Apurado Estadual - IBS", m(tot("gIBS/gIBSUFTot/vIBSUF"))),
                                ("Valor Total Apurado - IBS", m(tot("gIBS/vIBSTot"))), ("Alíquota - CBS", pct(iv("fed/pCBS"))),
                                ("Valor Total Apurado - CBS", m(tot("gCBS/vCBS")))]):
        p.campo(COLS[j], y, W[j], H, r, v)
    y_inc()

    # ---------------- valor total
    H2 = 0.67
    vdesc = dps.no("valores/vDescCondIncond")
    ibs_cbs = (_dec(tot("gIBS/vIBSTot")) or Decimal(0)) + (_dec(tot("gCBS/vCBS")) or Decimal(0))
    linhas_v = [[("VALOR TOTAL DA NFS-E", None), ("Valor da Operação / Serviço", brl(dps("valores/vServPrest/vServ"))),
                 ("Desconto Incondicionado", m(vdesc("vDescIncond"))), ("Desconto Condicionado", m(vdesc("vDescCond")))],
                [("Total das Retenções (ISSQN / Federais)", m(val("vTotalRet"))), ("Valor Líquido da NFS-e", brl(val("vLiq"))),
                 ("Total do IBS/CBS", brl(ibs_cbs) if tot.existe else "-"),
                 ("Valor Líquido da NFS-e + IBS/CBS", brl(tot("vTotNF") or val("vLiq")))]]
    for i, ln in enumerate(linhas_v):
        for j, (r, v) in enumerate(ln):
            if v is None:
                p.caixa(COLS[j], y, W[j], H2, CINZA)
                p.texto(COLS[j] + 0.08, y + 0.22, r, FB, 7, largura=W[j] - 0.16)
            else:
                p.campo(COLS[j], y, W[j], H2, r, v, fundo=CINZA if (i == 1 and j == 3) else None)
        y += H2 + 0.01

    # ---------------- informações complementares (até o fim da página; canhoto não impresso)
    ic = dps.no("serv/infoCompl")
    partes = []
    for rot, v in (("Inf. Cont.", ic("xInfComp")), ("NFS-e Subst.", dps("subst/chSubstda")), ("Doc. Ref.", ic("docRef")),
                   ("Cod. Obra", dps("serv/obra/cObra")), ("Insc. Imob.", dps("serv/obra/inscImobFisc")),
                   ("Cod. Evt.", dps("serv/atvEvento/idAtvEvt")), ("Doc. Tec.", ic("idDocTec")), ("Núm. Ped.", ic("xPed")),
                   ("Item Ped.", ic("gItemPed/xItemPed")), ("Inf. A. T. Mun.", nf("xOutInf"))):
        if v:
            partes.append(f"{rot}: {v}")
    tt = dps.no("valores/trib/totTrib")
    if tt("vTotTrib/vTotTribFed") or tt("vTotTrib/vTotTribEst") or tt("vTotTrib/vTotTribMun"):
        totais = (f"Federais: {brl(tt('vTotTrib/vTotTribFed'))}; Estaduais: {brl(tt('vTotTrib/vTotTribEst'))}; "
                  f"Municipais: {brl(tt('vTotTrib/vTotTribMun'))}")
    elif tt("pTotTrib/pTotTribFed") or tt("pTotTrib/pTotTribEst") or tt("pTotTrib/pTotTribMun"):
        totais = (f"Federais: {pct(tt('pTotTrib/pTotTribFed'))}; Estaduais: {pct(tt('pTotTrib/pTotTribEst'))}; "
                  f"Municipais: {pct(tt('pTotTrib/pTotTribMun'))}")
    elif tt("pTotTribSN"):
        totais = f"Simples Nacional: {pct(tt('pTotTribSN'))}"
    else:
        totais = "Não informados (Decreto nº 8.264/2014)" if tt("indTotTrib") == "0" else "-"
    linha_totais = f"Totais Aproximados dos Tributos cfe. Lei nº 12.741/2012: {totais}"
    texto_ic = " | ".join(partes)
    if len(texto_ic) > 1997:
        texto_ic = texto_ic[:1997] + "..."
    fim = 29.70 - 0.30
    p.caixa(X0, y, W_PAG, 0.39, CINZA)
    p.texto(X0 + 0.08, y + 0.10, "INFORMAÇÕES COMPLEMENTARES", FB, 7)
    y += 0.40
    p.caixa(X0, y, W_PAG, fim - y)
    p.paragrafo(X0, y + 0.08, W_PAG, fim - y - 0.1, (texto_ic + "\n" if texto_ic else "") + linha_totais)

    # ---------------- borda da página (1 pt) e marcas d'água
    c.setLineWidth(1)
    c.rect(X0 * cm, p.y(0.30, fim - 0.30), W_PAG * cm, (fim - 0.30) * cm, stroke=1, fill=0)
    for marca, ativo in (("CANCELADA", cancelada), ("SUBSTITUÍDA", substituida), ("SIMULAÇÃO - SEM VALOR FISCAL", simulado)):
        if ativo:
            c.saveState()
            c.setFillColor(K35)
            c.setFont(F, 50 if len(marca) < 15 else 40)
            c.translate(A4[0] / 2, A4[1] / 2)
            c.rotate(45)
            c.drawCentredString(0, 0, marca)
            c.restoreState()
    c.showPage()
    c.save()
    return b.getvalue()

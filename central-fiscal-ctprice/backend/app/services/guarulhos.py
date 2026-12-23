"""Canal da prefeitura de Guarulhos/SP: NFS-e pelo web service do GissOnline (ABRASF 2.04).

Guarulhos usa emissor próprio: o Emissor Nacional recusa as empresas da cidade. Contrato: "Manual Técnico – Serviços
Prestados" V1.8 e pacote de esquemas v2.04 (cópia em xsd/referencia/nfse-guarulhos). SOAP 1.1 com certificado do
contribuinte na conexão; cada operação leva o cabeçalho e os dados como texto XML e responde em <outputXML>.

Visto no web service (23/12/2026), e que o manual não diz:
- toda mensagem tem de ser assinada, inclusive consulta (E174 sem assinatura): RSA-SHA1, C14N inclusiva, enveloped;
- cabeçalho na versão 2.00; prefixos de namespace na mensagem quebram a assinatura (E172), por isso só há xmlns padrão;
- o código do serviço é o da prefeitura (até 20 dígitos), diferente do cTribMun de 3 dígitos do padrão nacional.

O canal nasce desligado (GUARULHOS_PRODUCAO_HABILITADA / GUARULHOS_HOMOLOGACAO_HABILITADA).
"""
from __future__ import annotations

import datetime as dt
import html
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from lxml import etree

from ..config import get_settings
from ..fiscal import dsig
from ..fiscal.xsd_carga import carregar_schema
from .dps import MEI, NS, _doc, _fone, id_dps, parse_seguro
from .sefin import Consulta, FalhaTransitoria, Resultado, SefinHttp

CANAL = "guarulhos"
MUNICIPIO = "3518800"
BASE_NS = "http://www.giss.com.br/"
T = BASE_NS + "tipos-v2_04.xsd"
WS = "http://nfse.abrasf.org.br"
CENT = Decimal("0.01")
RPS_REPETIDO = "E10"      # já existe RPS com este número, série e tipo
RPS_SEM_NOTA = {"E4", "E89", "E91"}  # RPS sem NFS-e; E92 (ainda não convertido) não entra: a nota pode sair
JA_CANCELADA = "E79"
BRASIL = "0076"  # tabela do IBGE, como na nota do portal
SERIE_NACIONAL = "10000"  # série da DPS com que a prefeitura registra as notas no Sistema Nacional (SerieDPS)


def _ns(mensagem: str) -> str:
    return f"{BASE_NS}{mensagem}-v2_04.xsd"


def _el(pai, tag: str, texto=None, ns: str = T):
    e = etree.SubElement(pai, f"{{{ns}}}{tag}", nsmap={None: ns})
    if texto is not None:
        e.text = str(texto)
    return e


def _op(pai, tag: str, texto) -> None:
    if texto not in (None, ""):
        _el(pai, tag, texto)


def _v(x) -> str:
    return str(Decimal(str(x)).quantize(CENT, ROUND_HALF_UP))


def _raiz(mensagem: str, tag: str):
    ns = _ns(mensagem)
    return etree.Element(f"{{{ns}}}{tag}", nsmap={None: ns}), ns


# ------------------------------------------------------------------------- montagem
def pendencias(em: dict, sv: dict) -> list[str]:
    """O que o web service de Guarulhos exige além do que a SEFIN pede."""
    e, ib = [], sv.get("ibs_cbs") or {}
    onde = "Prefeitura de Guarulhos: "
    if not em.get("inscricao_municipal"):
        e.append(onde + "informe a inscrição municipal no emissor")
    if not sv.get("nbs"):
        e.append(onde + "informe a NBS no perfil de serviço")
    if not sv.get("codigo_servico_prefeitura"):
        e.append(onde + "informe o código do serviço na prefeitura no perfil de serviço")
    if sv.get("aliquota_iss") in (None, ""):
        e.append(onde + "informe a alíquota do ISS no perfil de serviço")
    if (sv.get("trib_issqn") or "1") != "1":
        e.append(onde + "a Central só emite serviço com ISS tributável; emita este no portal da prefeitura")
    if (sv.get("municipio_incidencia_ibge") or MUNICIPIO) != MUNICIPIO:
        e.append(onde + "a Central só emite serviço prestado em Guarulhos; emita este no portal da prefeitura")
    if any((sv.get("retencoes") or {}).get(k) not in (None, "", 0, "0") for k in ("vRetCP", "vRetIRRF", "vRetCSLL")):
        e.append(onde + "retenção de INSS, IRRF ou CSLL ainda não é enviada pela Central; emita no portal da prefeitura")
    if ((sv.get("retencoes") or {}).get("piscofins") or {}).get("tpRetPisCofins") not in (None, "", "0", "2", 0, 2):
        e.append(onde + "retenção de PIS/COFINS ainda não é enviada pela Central; emita no portal da prefeitura")
    if em.get("reg_especial_trib") not in (None, "", "0"):
        e.append(onde + "a Central ainda não envia o regime especial de tributação do emissor; emita no portal da prefeitura")
    if not (ib.get("CST") and ib.get("cClassTrib") and ib.get("cIndOp")):
        e.append(onde + "preencha IBS/CBS (CST, cClassTrib e cIndOp) no perfil de serviço")
    return e


def _prestador(pai, em: dict, ns: str = T) -> None:
    p = _el(pai, "Prestador", ns=ns)
    _el(_el(p, "CpfCnpj"), "Cnpj", _doc(em["cnpj"]))
    _el(p, "InscricaoMunicipal", re.sub(r"\D", "", em["inscricao_municipal"]))


def montar_rps(sn: dict, *, serie: str, numero: int, emissao: dt.date) -> tuple[etree._Element, str]:
    """GerarNfseEnvio (não assinado) a partir do mesmo retrato fiscal usado na DPS nacional."""
    em, to, sv = sn["issuer"], sn["customer"], sn["service"]
    valor = Decimal(str(sn["valor"]))
    aliq = Decimal(str(sv["aliquota_iss"]))
    iss = (valor * aliq / 100).quantize(CENT, ROUND_HALF_UP)
    ident = f"RPS{serie}N{int(numero)}"
    raiz, ns = _raiz("gerar-nfse-envio", "GerarNfseEnvio")
    inf = _el(_el(raiz, "Rps", ns=ns), "InfDeclaracaoPrestacaoServico")
    inf.set("Id", ident)
    rps = _el(inf, "Rps")
    ir = _el(rps, "IdentificacaoRps")
    _el(ir, "Numero", int(numero))
    _el(ir, "Serie", serie)
    _el(ir, "Tipo", 1)
    _el(rps, "DataEmissao", emissao.isoformat())
    _el(rps, "Status", 1)
    _el(inf, "Competencia", sn["dcompet"])

    serv = _el(inf, "Servico")
    val = _el(serv, "Valores")
    _el(val, "ValorServicos", _v(valor))
    # opcionais no manual, mas o portal da prefeitura os grava zerados: vão explícitos, como na nota feita lá
    # (`pendencias` já barra serviço com retenção de INSS, IRRF ou CSLL)
    for k in ("ValorDeducoes", "ValorInss", "ValorIr", "ValorCsll"):
        _el(val, k, "0.00")
    _el(val, "ValorIss", _v(iss))
    _el(val, "Aliquota", str((aliq / 100).quantize(Decimal("0.0001"))))
    _el(val, "DescontoIncondicionado", "0.00")
    _el(val, "DescontoCondicionado", "0.00")
    trib = _el(val, "trib")
    pc = (sv.get("retencoes") or {}).get("piscofins") or {}
    if pc.get("CST"):
        g = _el(_el(trib, "tribFed"), "piscofins")
        for k in ("CST", "vBCPisCofins", "pAliqPis", "pAliqCofins", "vPis", "vCofins", "tpRetPisCofins"):
            if pc.get(k) not in (None, ""):
                _el(g, k, _v(pc[k]) if k.startswith(("v", "p")) else pc[k])
    tot = _el(trib, "totTrib")
    esferas = [em.get(k) for k in ("p_tot_trib_fed", "p_tot_trib_est", "p_tot_trib_mun")]
    if em["op_simples_nacional"] == "3" and em.get("p_tot_trib_sn") not in (None, ""):
        _el(tot, "pTotTribSN", _v(em["p_tot_trib_sn"]))
    elif all(x not in (None, "") for x in esferas):
        pt = _el(tot, "pTotTrib")
        for tag, x in zip(("pTotTribFed", "pTotTribEst", "pTotTribMun"), esferas):
            _el(pt, tag, _v(x))
    else:
        _el(tot, "indTotTrib", 0)
    ib = sv["ibs_cbs"]
    g = _el(val, "IBSCBS")
    _el(g, "finNFSe", 0)
    _el(g, "indFinal", ib.get("indFinal") or 0)
    _el(g, "cIndOp", ib["cIndOp"])
    _el(g, "indDest", ib.get("indDest") or 0)
    gv = _el(g, "valores")
    gi = _el(_el(gv, "trib"), "gIBSCBS")
    _el(gi, "CST", ib["CST"])
    _el(gi, "cClassTrib", ib["cClassTrib"])
    _el(gv, "cLocalidadeIncid", MUNICIPIO)
    _el(gv, "pRedutor", "0.00")
    base = valor - iss  # manual: vServ − ISS − PIS − COFINS até 2026; de 2027 em diante só o ISS
    if int(sn["dcompet"][:4]) <= 2026:
        base -= Decimal(str(pc.get("vPis") or 0)) + Decimal(str(pc.get("vCofins") or 0))
    _el(gv, "vBC", _v(base))

    _el(serv, "IssRetido", 1 if sv.get("iss_retido") else 2)
    if sv.get("iss_retido"):
        _el(serv, "ResponsavelRetencao", 1)  # 1 = tomador
    cod = sv["codigo_trib_nacional"]
    _el(serv, "ItemListaServico", f"{cod[:2]}.{cod[2:4]}")
    _el(serv, "CodigoTributacaoMunicipio", sv["codigo_servico_prefeitura"])
    _el(serv, "CodigoNbs", re.sub(r"\D", "", sv["nbs"]))
    _el(serv, "Discriminacao", sn["descricao"][:2000])
    _el(serv, "CodigoMunicipio", MUNICIPIO)
    _el(serv, "CodigoPais", BRASIL)
    _el(serv, "ExigibilidadeISS", 1)
    _el(serv, "MunicipioIncidencia", MUNICIPIO)
    _prestador(inf, em)
    _tomador(inf, to)
    simples = {MEI: "5", "3": "6"}.get(em["op_simples_nacional"])  # E166: optante informa 5 (MEI) ou 6 (ME/EPP)
    if simples:
        _el(inf, "RegimeEspecialTributacao", simples)
    _el(inf, "OptanteSimplesNacional", 2 if em["op_simples_nacional"] == "1" else 1)
    _el(inf, "IncentivoFiscal", 2)
    return raiz, ident


def _tomador(inf, to: dict) -> None:
    t = _el(inf, "TomadorServico")
    fora = to["tipo_documento"] == "EXTERIOR"
    if fora:
        _op(t, "NifTomador", to.get("nif"))
    else:
        doc = _doc(to["documento"])
        _el(_el(_el(t, "IdentificacaoTomador"), "CpfCnpj"), "Cpf" if to["tipo_documento"] == "CPF" else "Cnpj", doc)
    _el(t, "RazaoSocial", to["razao_social"][:150])
    if not fora and to.get("municipio_ibge") and to.get("cep") and to.get("logradouro") and to.get("uf"):
        e = _el(t, "Endereco")
        _el(e, "Endereco", to["logradouro"])
        _el(e, "Numero", to.get("numero") or "S/N")
        _op(e, "Complemento", (to.get("complemento") or "")[:60])
        _el(e, "Bairro", (to.get("bairro") or "Centro")[:60])
        _el(e, "CodigoMunicipio", to["municipio_ibge"])
        _el(e, "Uf", to["uf"])
        _el(e, "Cep", re.sub(r"\D", "", str(to["cep"])))
    fone, email = _fone(to.get("telefone")), to.get("email")
    if fone or email:
        c = _el(t, "Contato")
        _op(c, "Telefone", fone)
        _op(c, "Email", (email or "")[:80])


# ------------------------------------------------------------------------- XSD oficial
def xsd_dir() -> Path:
    s = get_settings()
    return Path(s.guarulhos_xsd_dir) if s.guarulhos_xsd_dir else Path(s.xsd_dir) / "referencia" / "nfse-guarulhos"


_schemas: dict[str, etree.XMLSchema] = {}


def validar_xsd(raiz) -> list[str]:
    arq = xsd_dir() / etree.QName(raiz).namespace.rsplit("/", 1)[1]
    if not arq.is_file():
        return [f"XSD oficial de Guarulhos não encontrado em {arq}"]
    p = str(arq.resolve())
    if p not in _schemas:
        _schemas[p] = carregar_schema(p)[0]
    sch = _schemas[p]
    # confere o que vai pela rede: lê de novo o texto, como a prefeitura faz
    return [] if sch.validate(parse_seguro(etree.tostring(raiz))) else [f"linha {e.line}: {e.message}" for e in sch.error_log]


# ------------------------------------------------------------------------- cliente
class GuarulhosHttp(SefinHttp):
    def __init__(self, ambiente: str, cert_pem: bytes, key_pem: bytes, chain_pem: bytes = b"", *, prestador: dict):
        super().__init__(ambiente, cert_pem, key_pem, chain_pem)
        s = get_settings()
        self.prestador = prestador  # cnpj e inscricao_municipal
        self.url = s.guarulhos_url_producao if ambiente == "producao" else s.guarulhos_url_homologacao
        self.timeout = s.guarulhos_timeout_s

    def _chamar(self, operacao: str, dados: bytes):
        """Devolve (http, raiz da resposta ou None, texto). Erro de rede sobe para quem chamou."""
        nc = _ns("cabecalho")
        cab = f'<cabecalho xmlns="{nc}" versao="2.00"><versaoDados>2.00</versaoDados></cabecalho>'
        env = (f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" xmlns:n="{WS}"><s:Body><n:{operacao}Request>'
               f"<nfseCabecMsg>{html.escape(cab, quote=False)}</nfseCabecMsg>"
               f"<nfseDadosMsg>{html.escape(dados.decode('utf-8'), quote=False)}</nfseDadosMsg>"
               f"</n:{operacao}Request></s:Body></s:Envelope>")
        r = self._req("POST", self.url, data=env.encode("utf-8"),
                      headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f"{WS}/{operacao}"})
        texto = r.content.decode("utf-8", "replace")
        try:
            saida = next((e.text for e in parse_seguro(r.content).iter() if etree.QName(e).localname == "outputXML"), None)
            raiz = parse_seguro(saida.encode("utf-8")) if saida else None
        except Exception:  # noqa: BLE001 — resposta que não é do web service (proxy, página de erro)
            raiz = None
        return r.status_code, raiz, texto

    def _assinar_raiz(self, raiz) -> bytes:
        dsig.assinar_documento(raiz, self._key, self._cert)
        return etree.tostring(raiz)

    # ---- emissão
    def enviar_dps(self, xml_assinado: bytes) -> Resultado:
        """Envia o GerarNfseEnvio já assinado. O nome é o do contrato comum dos canais."""
        import requests
        try:
            http, raiz, texto = self._chamar("GerarNfse", _sem_declaracao(xml_assinado))
        except requests.ConnectTimeout as e:
            raise FalhaTransitoria(str(e)[:200]) from e
        except (requests.Timeout, requests.ConnectionError) as e:
            return Resultado("incerto", mensagens=[{"codigo": "CONEXAO", "descricao": str(e)[:200]}])
        nota, msgs = _primeira(raiz, "CompNfse"), _mensagens(raiz)
        if nota is not None:
            d = _dados(nota)
            pedido = _dados(parse_seguro(xml_assinado))
            if not d["numero"] or any(d[k] != pedido[k] for k in ("valor", "tomador")):
                return Resultado("incerto", http_status=http, bruto=_guardar(nota), mensagens=[
                    {"codigo": "RESPOSTA", "descricao": "A prefeitura devolveu uma NFS-e diferente da enviada"}])
            chave, xml = self._sem_erro(d)
            return Resultado("autorizado", chave_acesso=chave, xml_nfse=xml, numero_nfse=d["numero"], http_status=http,
                             bruto=_guardar(nota), mensagens=msgs)
        recusas = [m for m in msgs if m["codigo"].startswith("E")]
        if http == 200 and recusas and not any(m["codigo"] == RPS_REPETIDO for m in recusas):
            return Resultado("rejeitado", http_status=http, mensagens=recusas)
        # RPS repetido, consulta em andamento, resposta sem código: só a consulta pelo RPS diz se a nota saiu
        return Resultado("incerto", http_status=http, mensagens=msgs or [
            {"codigo": f"HTTP {http}", "descricao": "Prefeitura de Guarulhos sem resposta definitiva"}],
            bruto=None if msgs else {"texto": texto[:500]})

    def consultar_dps(self, id_dps: str) -> Consulta:
        """A nota gerada pelo RPS (série e número vêm do nosso Id)."""
        try:
            m, ns = _raiz("consultar-nfse-rps-envio", "ConsultarNfseRpsEnvio")
            ident = _el(m, "IdentificacaoRps", ns=ns)
            _el(ident, "Numero", int(id_dps[-15:]))
            _el(ident, "Serie", id_dps[-20:-15])
            _el(ident, "Tipo", 1)
            _prestador(m, self.prestador, ns)
            http, raiz, _ = self._chamar("ConsultarNfsePorRps", self._assinar_raiz(m))
            nota, msgs = _primeira(raiz, "CompNfse"), _mensagens(raiz)
            if nota is None:
                if http == 200 and any(x["codigo"] in RPS_SEM_NOTA for x in msgs):
                    return Consulta("nao_encontrada")
                return Consulta("erro", detalhe="; ".join(f"{x['codigo']}: {x['descricao']}" for x in msgs)[:200] or f"HTTP {http}")
            d = _dados(nota)
            if not d["numero"]:
                return Consulta("erro", detalhe="A prefeitura devolveu a nota sem número")
            chave, xml = self._sem_erro(d)
            return Consulta("encontrada", chave, numero_nfse=d["numero"], valor=d["valor"], tomador=d["tomador"],
                            xml_nfse=xml)
        except Exception as e:  # noqa: BLE001
            return Consulta("erro", detalhe=f"{type(e).__name__}: {str(e)[:180]}")

    # ---- chave e XML nacionais
    def _sem_erro(self, d: dict) -> tuple[str | None, bytes | None]:
        """A nota já existe; a falta da chave nacional não pode virar erro de emissão."""
        try:
            return self.nota_nacional(d["numero"], d["valor"], d["tomador"], d["serie"])
        except Exception:  # noqa: BLE001
            return None, None

    def nota_nacional(self, numero: str, valor: Decimal, tomador: str | None,
                      serie: str | None = None) -> tuple[str | None, bytes | None]:
        """Chave e XML oficiais no Sistema Nacional. Guarulhos registra a nota lá com DPS de número igual ao da NFS-e;
        pode levar alguns minutos. Só vale se o XML for mesmo desta nota."""
        cons = SefinHttp.consultar_dps(self, id_dps(MUNICIPIO, "CNPJ", _doc(self.prestador["cnpj"]),
                                                    serie or SERIE_NACIONAL, int(numero)))
        xml = self.obter_nfse(cons.chave_acesso) if cons.situacao == "encontrada" and cons.chave_acesso else None
        if not xml:
            return None, None
        x = parse_seguro(xml)
        g = lambda c: x.findtext(".//" + "/".join(f"{{{NS}}}{t}" for t in c.split("/")))  # noqa: E731
        confere = (g("nNFSe") == str(int(numero)) and g("emit/CNPJ") == _doc(self.prestador["cnpj"])
                   and Decimal(g("vServPrest/vServ") or "0") == valor
                   and tomador in (None, g("toma/CNPJ"), g("toma/CPF"), g("toma/NIF")))
        return (cons.chave_acesso, xml) if confere else (None, None)

    # ---- cancelamento
    def registrar_evento(self, chave: str, xml_evento_assinado: bytes) -> Resultado:
        import requests
        try:
            http, raiz, texto = self._chamar("CancelarNfse", _sem_declaracao(xml_evento_assinado))
        except (requests.Timeout, requests.ConnectionError) as e:
            return Resultado("incerto", mensagens=[{"codigo": "TIMEOUT", "descricao": str(e)[:200]}])
        if _primeira(raiz, "RetCancelamento") is not None:
            return Resultado("autorizado", chave_acesso=chave, http_status=http,
                             xml_nfse=etree.tostring(raiz, encoding="UTF-8", xml_declaration=True))
        msgs = _mensagens(raiz)
        if any(m["codigo"] == JA_CANCELADA for m in msgs):
            xml = self.consultar_evento(chave, "")
            if xml:
                return Resultado("autorizado", chave_acesso=chave, http_status=http, xml_nfse=xml, mensagens=msgs)
        recusas = [m for m in msgs if m["codigo"].startswith("E") and m["codigo"] != JA_CANCELADA]
        if http == 200 and recusas:
            return Resultado("rejeitado", http_status=http, mensagens=recusas)
        return Resultado("incerto", http_status=http, mensagens=msgs or [
            {"codigo": f"HTTP {http}", "descricao": "Prefeitura de Guarulhos sem resposta definitiva"}],
            bruto=None if msgs else {"texto": texto[:500]})

    def consultar_evento(self, chave: str, codigo: str) -> bytes | None:
        """O registro de cancelamento desta nota, ou None se ela não está, sem dúvida, cancelada."""
        numero = numero_da_chave(chave)
        try:
            m, ns = _raiz("consultar-nfse-faixa-envio", "ConsultarNfseFaixaEnvio")
            _prestador(m, self.prestador, ns)
            faixa = _el(m, "Faixa", ns=ns)
            _el(faixa, "NumeroNfseInicial", numero, ns)
            _el(faixa, "NumeroNfseFinal", numero, ns)
            _el(m, "Pagina", 1, ns)
            nota = _primeira(self._chamar("ConsultarNfsePorFaixa", self._assinar_raiz(m))[1], "CompNfse")
        except Exception:  # noqa: BLE001
            return None
        if nota is None or _dados(nota)["numero"] != str(numero) or _primeira(nota, "NfseCancelamento") is None:
            return None
        return etree.tostring(nota, encoding="UTF-8", xml_declaration=True)


def numero_da_chave(chave: str) -> int:
    """Chave da NFS-e: município(7) ambiente(1) tipo(1) inscrição(14) número(13) ano-mês(4) código(9) dígito(1)."""
    return int(chave[23:36])


MOTIVOS = {"1": 1, "2": 2}  # erro na emissão e serviço não prestado: iguais no padrão nacional e na prefeitura


def montar_cancelamento(chave: str, em: dict, cod_motivo: str) -> tuple[etree._Element, str]:
    if cod_motivo not in MOTIVOS:
        raise ValueError("Guarulhos só aceita cancelar por erro na emissão ou serviço não prestado: escolha um dos dois")
    numero = numero_da_chave(chave)
    raiz, ns = _raiz("cancelar-nfse-envio", "CancelarNfseEnvio")
    inf = _el(_el(raiz, "Pedido", ns=ns), "InfPedidoCancelamento")
    ident = f"CANC{numero}"
    inf.set("Id", ident)
    n = _el(inf, "IdentificacaoNfse")
    _el(n, "Numero", numero)
    _el(_el(n, "CpfCnpj"), "Cnpj", _doc(em["cnpj"]))
    _el(n, "InscricaoMunicipal", re.sub(r"\D", "", em["inscricao_municipal"] or ""))
    _el(n, "CodigoMunicipio", MUNICIPIO)
    _el(inf, "CodigoCancelamento", MOTIVOS[cod_motivo])
    return raiz, ident


# ------------------------------------------------------------------------- leitura das respostas
def _sem_declaracao(xml: bytes) -> bytes:
    """O texto vai dentro do SOAP: sem <?xml …?>, e sem mudar um byte do que foi assinado."""
    return re.sub(rb"^\s*<\?xml[^>]*\?>\s*", b"", xml)


def _primeira(raiz, tag: str):
    return None if raiz is None else next((e for e in raiz.iter("{*}" + tag)), None)


def _mensagens(raiz) -> list[dict]:
    out = []
    for m in ([] if raiz is None else raiz.iter("{*}MensagemRetorno")):
        cod, txt, corr = (" ".join((m.findtext("{*}" + t) or "").split()) for t in ("Codigo", "Mensagem", "Correcao"))
        if cod == "V999" and re.fullmatch(r"[A-Z]\d{1,4}", txt):  # erro genérico que traz o código real no texto
            cod, txt = txt, CONHECIDOS.get(txt, "Recusada pela prefeitura; veja o código na tabela de erros da NFS-e de Guarulhos")
        out.append({"codigo": cod or "?", "descricao": " — ".join(t for t in (txt, corr) if t)[:500]})
    return out


CONHECIDOS = {
    "E89": "Não existe NFS-e emitida para o RPS informado", "E160": "Mensagem fora do esquema XML da prefeitura",
    "E172": "Assinatura da mensagem não confere", "E174": "Mensagem sem assinatura",
    "E183": "Cabeçalho fora do padrão", "E179": "O certificado não tem autorização para esta empresa na prefeitura",
    "A02": "Já existe uma consulta desta empresa em andamento na prefeitura",
}


def _dados(e) -> dict:
    """Número, série nacional, valor e tomador, do pedido (RPS) ou da NFS-e."""
    inf, toma, valor = _primeira(e, "InfNfse"), _primeira(e, "TomadorServico"), _primeira(e, "ValorServicos")
    doc = next((x.text for t in ("Cnpj", "Cpf", "NifTomador") for x in toma.iter("{*}" + t)), None) if toma is not None else None
    serie = e.findtext("{*}SerieDPS")
    return {"numero": (inf.findtext("{*}Numero") or "").strip() or None if inf is not None else None, "serie": serie,
            "valor": Decimal(valor.text).quantize(CENT) if valor is not None else None, "tomador": doc}


def _guardar(nota) -> dict:
    """O que a prefeitura devolveu fica com a nota até o XML nacional chegar."""
    inf = _primeira(nota, "InfNfse")
    return {"codigo_verificacao": inf.findtext("{*}CodigoVerificacao") if inf is not None else None,
            "nfse_prefeitura": etree.tostring(nota, encoding="unicode")[:60000]}

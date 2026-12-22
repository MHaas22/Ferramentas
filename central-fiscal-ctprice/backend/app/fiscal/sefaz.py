"""Clientes do autorizador SEFAZ (NF-e/NFC-e 4.00).

- SimuladorSefaz: sem rede, persistido em tabela própria (sobrevive a reinícios). Valida assinatura,
  DV da chave, duplicidade (204/539), suporta modo assíncrono (103/104), eventos, inutilização e
  distribuição. Falhas injetáveis por atributo `falha` ou marcador em infCpl: [SIMULAR:REJEITAR],
  [SIMULAR:TIMEOUT_APOS_AUTORIZAR], [SIMULAR:INDISPONIVEL], [SIMULAR:ASSINCRONO], [SIMULAR:DENEGAR].
- SefazSoap: SOAP 1.2 + mTLS. Endpoints em webservices.json (A CONFIRMAR). NUNCA testado contra a SEFAZ.

Códigos cStat usados (MOC — confirmar): 100 autorizado, 103 lote recebido, 104 lote processado,
105 lote em processamento, 110/301/302 denegado, 135 evento registrado, 102 inutilização homologada,
204 duplicidade, 217 NF-e não consta, 539 duplicidade com diferença na chave, 137/138 distribuição.
"""
from __future__ import annotations

import base64
import datetime as dt
import gzip
import json
import os
import random
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models_fiscal import SimSefazInut, SimSefazRecord
from ..services.dps import parse_seguro
from . import chave as chv
from .dsig import AssinaturaInvalida, verificar
from .nfe_xml import NS

WSDL = "http://www.portalfiscal.inf.br/nfe/wsdl/"
SOAP12 = "http://www.w3.org/2003/05/soap-envelope"
def _ca_bundle():
    """Cadeia confiável para os servidores SEFAZ (ICP-Brasil não está no certifi). SEFAZ_CA_BUNDLE vazio = padrão."""
    from ..config import get_settings
    b = get_settings().sefaz_ca_bundle
    return str(b) if b else True


# Operação SOAP de cada serviço (WSDL do Portal NF-e) — vai no parâmetro "action" do Content-Type (SOAP 1.2).
OPERACAO = {"NFeAutorizacao4": "nfeAutorizacaoLote", "NFeRetAutorizacao4": "nfeRetAutorizacaoLote",
            "NFeConsultaProtocolo4": "nfeConsultaNF", "NFeStatusServico4": "nfeStatusServicoNF",
            "NFeRecepcaoEvento4": "nfeRecepcaoEvento", "NFeInutilizacao4": "nfeInutilizacaoNF",
            "NFeDistribuicaoDFe": "nfeDistDFeInteresse", "CadConsultaCadastro4": "consultaCadastro"}


@dataclass
class Retorno:
    tipo: str  # autorizado | rejeitado | denegado | recebido | incerto | registrado | erro
    cstat: str | None = None
    xmotivo: str | None = None
    protocolo: str | None = None
    recibo: str | None = None
    xml_ret: bytes | None = None      # protNFe / retEvento / retInutNFe
    docs: list = field(default_factory=list)
    ult_nsu: str | None = None
    max_nsu: str | None = None


# O autorizador respondeu que NÃO processou o pedido: dá para mandar o MESMO XML de novo mais tarde
PARADO = {"108", "109", "656"}  # paralisado (momentaneamente / sem previsão) e consumo indevido


def sem_resposta(cstat: str | None) -> bool:
    """Retorno que não decide nada: vazio, ilegível, serviço paralisado ou erro interno não catalogado."""
    return not (cstat or "").strip().isdigit() or cstat in PARADO or cstat == "999"


class FalhaTransitoriaSefaz(Exception):
    """Falha comprovadamente antes do envio (pode tentar de novo com o MESMO XML)."""


def _prot_xml(chave: str, tp_amb: str, cstat: str, xmotivo: str, protocolo: str | None, digest: str | None) -> bytes:
    prot = etree.Element(f"{{{NS}}}protNFe", nsmap={None: NS})
    prot.set("versao", "4.00")
    inf = etree.SubElement(prot, f"{{{NS}}}infProt")
    for tag, val in (("tpAmb", tp_amb), ("verAplic", "SIMULADOR-CTPRICE"), ("chNFe", chave),
                     ("dhRecbto", dt.datetime.now(dt.timezone(dt.timedelta(hours=-4))).isoformat(timespec="seconds")),
                     ("nProt", protocolo), ("digVal", digest), ("cStat", cstat), ("xMotivo", xmotivo)):
        if val is not None:
            etree.SubElement(inf, f"{{{NS}}}{tag}").text = val
    return etree.tostring(prot, encoding="UTF-8")


class SimuladorSefaz:
    def __init__(self, db: Session, falha: str | None = None, modelo: str = "55"):
        self.db, self.falha, self.modelo = db, falha, modelo

    def _marcador(self, xml) -> str | None:
        if self.falha:
            return self.falha
        txt = xml.findtext(f".//{{{NS}}}infCpl") or ""
        for f in ("REJEITAR", "TIMEOUT_APOS_AUTORIZAR", "INDISPONIVEL", "ASSINCRONO", "DENEGAR"):
            if f"[SIMULAR:{f}]" in txt:
                return f.lower()
        return None

    def _protocolo(self) -> str:
        n = (self.db.scalar(select(func.count()).select_from(SimSefazRecord)) or 0) + 1
        return f"9{dt.date.today():%y}{n:012d}"

    def autorizar(self, xml_nfe: bytes, sincrono: bool = True) -> Retorno:
        xml = parse_seguro(xml_nfe)
        inf = xml.find(f"{{{NS}}}infNFe")
        chave = inf.get("Id", "")[3:]
        tp = inf.findtext(f"{{{NS}}}ide/{{{NS}}}tpAmb")
        falha = self._marcador(xml)
        if falha == "indisponivel":
            raise FalhaTransitoriaSefaz("Simulador: serviço paralisado (requisição não entregue)")
        try:
            verificar(xml)
        except AssinaturaInvalida as e:
            return Retorno("rejeitado", "297", f"Rejeição: Assinatura difere do calculado ({e})")
        if not chv.valida(chave):
            return Retorno("rejeitado", "502", "Rejeição: Erro na Chave de Acesso - Campo Id não corresponde")
        existente = self.db.get(SimSefazRecord, chave)
        if existente:
            return Retorno("rejeitado", "204", "Rejeição: Duplicidade de NF-e", protocolo=existente.protocolo)
        mesmo_num = self.db.scalar(select(SimSefazRecord).where(SimSefazRecord.chave.like(chave[:34] + "%")))
        if mesmo_num:
            return Retorno("rejeitado", "539", "Rejeição: Duplicidade de NF-e com diferença na Chave de Acesso")
        if falha == "rejeitar":
            return Retorno("rejeitado", "999", "Rejeição: rejeição simulada para teste")
        if falha == "denegar":
            return Retorno("denegado", "302", "Uso Denegado: Irregularidade fiscal do destinatário (simulado)",
                           protocolo=self._protocolo())
        digest = xml.findtext(".//{http://www.w3.org/2000/09/xmldsig#}DigestValue")
        dest = xml.findtext(f"{{{NS}}}infNFe/{{{NS}}}dest/{{{NS}}}CNPJ")
        prot = self._protocolo()
        nsu = (self.db.scalar(select(func.max(SimSefazRecord.nsu))) or 0) + 1
        assinc = falha == "assincrono" or not sincrono
        recibo = f"5{random.randint(10**13, 10**14 - 1)}" if assinc else None
        self.db.add(SimSefazRecord(chave=chave, protocolo=prot, xml=xml_nfe.decode(), dest_documento=dest, nsu=nsu,
                                   recibo=recibo, processado=not assinc))
        self.db.flush()
        if falha == "timeout_apos_autorizar":
            return Retorno("incerto", xmotivo="Tempo esgotado aguardando resposta")
        if assinc:
            return Retorno("recebido", "103", "Lote recebido com sucesso", recibo=recibo)
        return Retorno("autorizado", "100", "Autorizado o uso da NF-e", protocolo=prot,
                       xml_ret=_prot_xml(chave, tp, "100", "Autorizado o uso da NF-e", prot, digest))

    def ret_autorizacao(self, recibo: str) -> Retorno:
        r = self.db.scalar(select(SimSefazRecord).where(SimSefazRecord.recibo == recibo))
        if not r:
            return Retorno("rejeitado", "248", "Rejeição: UF do Recibo difere da UF do Web Service / recibo inexistente")
        if not r.processado:
            r.processado = True  # na primeira consulta: "em processamento"
            return Retorno("recebido", "105", "Lote em processamento", recibo=recibo)
        xml = parse_seguro(r.xml.encode())
        tp = xml.findtext(f".//{{{NS}}}tpAmb")
        digest = xml.findtext(".//{http://www.w3.org/2000/09/xmldsig#}DigestValue")
        return Retorno("autorizado", "100", "Autorizado o uso da NF-e", protocolo=r.protocolo,
                       xml_ret=_prot_xml(r.chave, tp, "100", "Autorizado o uso da NF-e", r.protocolo, digest))

    def consultar(self, chave: str) -> Retorno:
        if self.falha == "consulta_indisponivel":
            return Retorno("erro", xmotivo="Simulador: consulta indisponível")
        r = self.db.get(SimSefazRecord, chave)
        if not r or not r.processado:
            return Retorno("rejeitado", "217", "Rejeição: NF-e não consta na base de dados da SEFAZ")
        xml = parse_seguro(r.xml.encode())
        tp = xml.findtext(f".//{{{NS}}}tpAmb")
        digest = xml.findtext(".//{http://www.w3.org/2000/09/xmldsig#}DigestValue")
        cstat = "101" if r.situacao == "cancelada" else "100"
        return Retorno("autorizado" if cstat == "100" else "cancelado", cstat, r.situacao, protocolo=r.protocolo,
                       xml_ret=_prot_xml(chave, tp, "100", "Autorizado o uso da NF-e", r.protocolo, digest))

    def evento(self, xml_evento: bytes, nacional: bool = False) -> Retorno:
        ev = parse_seguro(xml_evento)
        try:
            verificar(ev)
        except AssinaturaInvalida as e:
            return Retorno("rejeitado", "297", f"Rejeição: assinatura do evento inválida ({e})")
        inf = ev.find(f"{{{NS}}}infEvento")
        chave, tipo = inf.findtext(f"{{{NS}}}chNFe"), inf.findtext(f"{{{NS}}}tpEvento")
        r = self.db.get(SimSefazRecord, chave)
        if not r:
            return Retorno("rejeitado", "217", "Rejeição: NF-e não consta na base de dados da SEFAZ")
        if r.situacao == "cancelada":
            return Retorno("rejeitado", "218", "Rejeição: NF-e já está cancelada na base de dados da SEFAZ")
        if tipo == "110110" and chave[20:22] == "65":
            return Retorno("rejeitado", "494", "Rejeição: evento não permitido para o modelo (CC-e em NFC-e)")
        if tipo == "110111":
            if inf.findtext(f"{{{NS}}}detEvento/{{{NS}}}nProt") != r.protocolo:
                return Retorno("rejeitado", "222", "Rejeição: Protocolo de Autorização de Uso difere do cadastrado")
            r.situacao = "cancelada"
        n = len(r.eventos) + 1
        prot = f"8{dt.date.today():%y}{random.randint(10**11, 10**12 - 1)}"
        r.eventos = [*r.eventos, {"tipo": tipo, "protocolo": prot}]
        ret = etree.Element(f"{{{NS}}}retEvento", nsmap={None: NS})
        ret.set("versao", "1.00")
        ri = etree.SubElement(ret, f"{{{NS}}}infEvento")
        for tag, val in (("cStat", "135"), ("xMotivo", "Evento registrado e vinculado a NF-e"), ("chNFe", chave),
                         ("tpEvento", tipo), ("nSeqEvento", str(n)), ("nProt", prot)):
            etree.SubElement(ri, f"{{{NS}}}{tag}").text = val
        return Retorno("registrado", "135", "Evento registrado e vinculado a NF-e", protocolo=prot,
                       xml_ret=etree.tostring(ret, encoding="UTF-8"))

    def inutilizar(self, xml_inut: bytes) -> Retorno:
        x = parse_seguro(xml_inut)
        try:
            verificar(x)
        except AssinaturaInvalida as e:
            return Retorno("rejeitado", "297", f"Rejeição: assinatura inválida ({e})")
        ident = x.find(f"{{{NS}}}infInut").get("Id")
        if self.db.get(SimSefazInut, ident):
            return Retorno("rejeitado", "256", "Rejeição: Uma NF-e da faixa já está inutilizada na Base de dados da SEFAZ")
        inf = x.find(f"{{{NS}}}infInut")
        ini, fim = int(inf.findtext(f"{{{NS}}}nNFIni")), int(inf.findtext(f"{{{NS}}}nNFFin"))
        prefixo = ident[2:4] + "%" + ident[8:22]
        for r in self.db.scalars(select(SimSefazRecord).where(SimSefazRecord.chave.like(prefixo + "%"))):
            if r.chave[20:22] == inf.findtext(f"{{{NS}}}mod") and ini <= int(r.chave[25:34]) <= fim and \
                    int(r.chave[22:25]) == int(inf.findtext(f"{{{NS}}}serie")):
                return Retorno("rejeitado", "241", "Rejeição: Um número da faixa já foi utilizado")
        prot = f"7{dt.date.today():%y}{random.randint(10**11, 10**12 - 1)}"
        self.db.add(SimSefazInut(id=ident, protocolo=prot))
        return Retorno("registrado", "102", "Inutilização de número homologado", protocolo=prot)

    def distribuicao(self, cnpj: str, ult_nsu: str) -> Retorno:
        docs = list(self.db.scalars(select(SimSefazRecord).where(SimSefazRecord.dest_documento == cnpj,
                                                                 SimSefazRecord.nsu > int(ult_nsu))
                                    .order_by(SimSefazRecord.nsu).limit(50)))
        mx = self.db.scalar(select(func.max(SimSefazRecord.nsu))) or 0
        if not docs:
            return Retorno("registrado", "137", "Nenhum documento localizado", ult_nsu=ult_nsu, max_nsu=str(mx))
        saida = []
        for r in docs:
            proc = _proc(r.xml.encode(), _prot_xml(r.chave, "2", "100", "Autorizado o uso da NF-e", r.protocolo, None))
            saida.append({"nsu": str(r.nsu), "schema": "procNFe_v4.00.xsd", "xml": proc})
        return Retorno("registrado", "138", "Documento localizado", docs=saida, ult_nsu=str(docs[-1].nsu), max_nsu=str(mx))


def _proc(nfe: bytes, prot: bytes) -> bytes:
    raiz = etree.Element(f"{{{NS}}}nfeProc", nsmap={None: NS})
    raiz.set("versao", "4.00")
    raiz.append(parse_seguro(nfe))
    raiz.append(parse_seguro(prot))
    return etree.tostring(raiz, encoding="UTF-8", xml_declaration=True)


montar_proc = _proc


# ===================================================================== SOAP real (não testado)
_WS = json.loads((Path(__file__).parent / "webservices.json").read_text(encoding="utf-8"))


class SefazSoap:
    def __init__(self, modelo: str, uf: str, ambiente: str, cert_pem: bytes, key_pem: bytes, chain_pem: bytes = b"",
                 svc: str | None = None):
        if ambiente not in ("homologacao", "producao"):
            raise ValueError("SefazSoap não atende o ambiente simulado")
        # svc: NF-e em contingência vai para a Sefaz Virtual da UF (SVC-RS para MS, tpEmis=7; SVC-AN para SP, tpEmis=6)
        self.ws = _WS[modelo][svc][ambiente] if svc else _WS[modelo][uf][ambiente]
        self.ws_an = _WS["55"]["AN"][ambiente]
        self.ambiente, self.uf = ambiente, uf
        self._cert, self._key, self._chain = cert_pem, key_pem, chain_pem

    def _post(self, url: str, servico: str, corpo, timeout: int = 45) -> etree._Element:
        """corpo: elemento lxml ou bytes já serializados (inseridos sem alteração no nfeDadosMsg)."""
        import requests
        if isinstance(corpo, (bytes, bytearray)):
            dados = (b'<?xml version="1.0" encoding="UTF-8"?><soap12:Envelope xmlns:soap12="' + SOAP12.encode()
                     + b'"><soap12:Body><nfeDadosMsg xmlns="' + (WSDL + servico).encode() + b'">' + bytes(corpo)
                     + b"</nfeDadosMsg></soap12:Body></soap12:Envelope>")
        else:
            env = etree.Element(f"{{{SOAP12}}}Envelope", nsmap={"soap12": SOAP12})
            body = etree.SubElement(env, f"{{{SOAP12}}}Body")
            msg = etree.SubElement(body, f"{{{WSDL}{servico}}}nfeDadosMsg", nsmap={None: WSDL + servico})
            msg.append(corpo)
            dados = etree.tostring(env, encoding="UTF-8", xml_declaration=True)
        with tempfile.TemporaryDirectory() as tmp:
            cp, kp = Path(tmp) / "c.pem", Path(tmp) / "k.pem"
            cp.write_bytes(self._cert + self._chain)
            fd = os.open(kp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(self._key)
            r = requests.post(url, data=dados, cert=(str(cp), str(kp)), timeout=timeout, verify=_ca_bundle(),
                              headers={"Content-Type": f'application/soap+xml; charset=utf-8; action="{WSDL}{servico}/{OPERACAO[servico]}"'})
        r.raise_for_status()
        resp = parse_seguro(r.content)
        res = resp.find(f".//{{{SOAP12}}}Body")
        return res[0][0] if len(res) and len(res[0]) else res

    def consulta_cadastro(self, uf: str, cnpj: str) -> etree._Element:
        """Consulta Cadastro de contribuintes do ICMS (consCad 2.00, Ajuste SINIEF 07/05 cl. 17ª-B)."""
        c = etree.Element(f"{{{NS}}}ConsCad", nsmap={None: NS})
        c.set("versao", "2.00")
        inf = etree.SubElement(c, f"{{{NS}}}infCons")
        etree.SubElement(inf, f"{{{NS}}}xServ").text = "CONS-CAD"
        etree.SubElement(inf, f"{{{NS}}}UF").text = uf
        etree.SubElement(inf, f"{{{NS}}}CNPJ").text = cnpj
        return self._post(self.ws["CadConsultaCadastro4"], "CadConsultaCadastro4", c, timeout=30)

    def autorizar(self, xml_nfe: bytes, sincrono: bool = True) -> Retorno:
        import requests
        # Lote montado como texto: a NF-e assinada entra byte a byte, com o próprio xmlns. Se passar pelo lxml
        # (append), o xmlns redundante do <NFe> é removido e a SEFAZ rejeita com 297 (assinatura difere).
        nfe = etree.tostring(parse_seguro(xml_nfe), encoding="UTF-8")  # valida e remove a declaração <?xml?>
        if not nfe.startswith(b'<NFe xmlns="' + NS.encode() + b'"'):
            raise ValueError("NF-e assinada sem xmlns próprio no elemento NFe")
        envi = (b'<enviNFe xmlns="' + NS.encode() + b'" versao="4.00"><idLote>'
                + str(random.randint(1, 10**15 - 1)).encode() + b"</idLote><indSinc>"
                + (b"1" if sincrono else b"0") + b"</indSinc>" + nfe + b"</enviNFe>")
        try:
            ret = self._post(self.ws["NFeAutorizacao4"], "NFeAutorizacao4", envi)
        except requests.ConnectTimeout as e:
            raise FalhaTransitoriaSefaz(str(e)[:200]) from e
        except (requests.RequestException, etree.XMLSyntaxError, ValueError) as e:  # inclui resposta que não é XML
            return Retorno("incerto", xmotivo=str(e)[:200])
        r = _ler_ret_autorizacao(ret)
        if r.tipo == "erro":
            raise FalhaTransitoriaSefaz(f"{r.cstat} {r.xmotivo}")
        return r

    def ret_autorizacao(self, recibo: str) -> Retorno:
        c = etree.Element(f"{{{NS}}}consReciNFe", nsmap={None: NS})
        c.set("versao", "4.00")
        etree.SubElement(c, f"{{{NS}}}tpAmb").text = "1" if self.ambiente == "producao" else "2"
        etree.SubElement(c, f"{{{NS}}}nRec").text = recibo
        try:
            return _ler_ret_autorizacao(self._post(self.ws["NFeRetAutorizacao4"], "NFeRetAutorizacao4", c))
        except Exception as e:
            return Retorno("erro", xmotivo=str(e)[:200])

    def consultar(self, chave: str) -> Retorno:
        c = etree.Element(f"{{{NS}}}consSitNFe", nsmap={None: NS})
        c.set("versao", "4.00")
        etree.SubElement(c, f"{{{NS}}}tpAmb").text = "1" if self.ambiente == "producao" else "2"
        etree.SubElement(c, f"{{{NS}}}xServ").text = "CONSULTAR"
        etree.SubElement(c, f"{{{NS}}}chNFe").text = chave
        try:
            ret = self._post(self.ws["NFeConsultaProtocolo4"], "NFeConsultaProtocolo4", c)
        except Exception as e:
            return Retorno("erro", xmotivo=str(e)[:200])
        cstat = ret.findtext(f"{{{NS}}}cStat")
        prot = ret.find(f"{{{NS}}}protNFe")
        if cstat in ("100", "150"):
            return Retorno("autorizado", cstat, ret.findtext(f"{{{NS}}}xMotivo"),
                           protocolo=prot.findtext(f".//{{{NS}}}nProt") if prot is not None else None,
                           xml_ret=etree.tostring(prot) if prot is not None else None)
        if cstat in ("101", "151", "155"):
            return Retorno("cancelado", cstat, ret.findtext(f"{{{NS}}}xMotivo"))
        if cstat in ("110", "301", "302", "303") and prot is not None:
            return Retorno("denegado", cstat, ret.findtext(f"{{{NS}}}xMotivo"),
                           protocolo=prot.findtext(f".//{{{NS}}}nProt"), xml_ret=etree.tostring(prot))
        return Retorno("erro" if sem_resposta(cstat) else "rejeitado", cstat, ret.findtext(f"{{{NS}}}xMotivo"))

    def evento(self, xml_evento: bytes, nacional: bool = False) -> Retorno:
        # mesmo cuidado do lote de NF-e: o <evento> assinado entra byte a byte, com o próprio xmlns (evita 297)
        ev = etree.tostring(parse_seguro(xml_evento), encoding="UTF-8")
        env = (b'<envEvento xmlns="' + NS.encode() + b'" versao="1.00"><idLote>'
               + str(random.randint(1, 10**15 - 1)).encode() + b"</idLote>" + ev + b"</envEvento>")
        url = self.ws_an["RecepcaoEvento4"] if nacional else self.ws["NFeRecepcaoEvento4"]
        try:
            ret = self._post(url, "NFeRecepcaoEvento4", env)
        except Exception as e:
            return Retorno("incerto", xmotivo=str(e)[:200])
        re_ = ret.find(f".//{{{NS}}}retEvento")
        cstat = re_.findtext(f".//{{{NS}}}cStat") if re_ is not None else ret.findtext(f"{{{NS}}}cStat")
        if cstat in ("135", "136", "155"):
            return Retorno("registrado", cstat, re_.findtext(f".//{{{NS}}}xMotivo"),
                           protocolo=re_.findtext(f".//{{{NS}}}nProt"), xml_ret=etree.tostring(re_))
        # lote processado (128) sem o retorno do evento também não diz se ele foi registrado
        duvida = sem_resposta(cstat) or (re_ is None and cstat == "128")
        return Retorno("incerto" if duvida else "rejeitado", cstat,
                       (re_ if re_ is not None else ret).findtext(f".//{{{NS}}}xMotivo"))

    def inutilizar(self, xml_inut: bytes) -> Retorno:
        try:
            ret = self._post(self.ws["NFeInutilizacao4"], "NFeInutilizacao4", parse_seguro(xml_inut))
        except Exception as e:
            return Retorno("incerto", xmotivo=str(e)[:200])
        cstat = ret.findtext(f".//{{{NS}}}cStat")
        tipo = "registrado" if cstat == "102" else "incerto" if sem_resposta(cstat) else "rejeitado"
        return Retorno(tipo, cstat, ret.findtext(f".//{{{NS}}}xMotivo"),
                       protocolo=ret.findtext(f".//{{{NS}}}nProt"), xml_ret=etree.tostring(ret))

    def distribuicao(self, cnpj: str, ult_nsu: str) -> Retorno:
        c = etree.Element(f"{{{NS}}}distDFeInt", nsmap={None: NS})
        c.set("versao", "1.01")
        etree.SubElement(c, f"{{{NS}}}tpAmb").text = "1" if self.ambiente == "producao" else "2"
        etree.SubElement(c, f"{{{NS}}}cUFAutor").text = chv.CUF.get(self.uf, "50")
        etree.SubElement(c, f"{{{NS}}}CNPJ").text = cnpj
        d = etree.SubElement(c, f"{{{NS}}}distNSU")
        etree.SubElement(d, f"{{{NS}}}ultNSU").text = f"{int(ult_nsu):015d}"
        try:
            ret = self._post(self.ws_an["NFeDistribuicaoDFe"], "NFeDistribuicaoDFe", c)
        except Exception as e:
            return Retorno("erro", xmotivo=str(e)[:200])
        docs = []
        for dz in ret.iter(f"{{{NS}}}docZip"):
            raw = gzip.decompress(base64.b64decode(dz.text))
            if len(raw) > 5_000_000:
                continue
            docs.append({"nsu": dz.get("NSU"), "schema": dz.get("schema"), "xml": raw})
        return Retorno("registrado", ret.findtext(f"{{{NS}}}cStat"), ret.findtext(f"{{{NS}}}xMotivo"), docs=docs,
                       ult_nsu=ret.findtext(f"{{{NS}}}ultNSU"), max_nsu=ret.findtext(f"{{{NS}}}maxNSU"))


def _ler_ret_autorizacao(ret: etree._Element) -> Retorno:
    cstat = ret.findtext(f"{{{NS}}}cStat")
    if cstat == "103":
        return Retorno("recebido", cstat, ret.findtext(f"{{{NS}}}xMotivo"),
                       recibo=ret.findtext(f"{{{NS}}}infRec/{{{NS}}}nRec"))
    if cstat == "105":
        return Retorno("recebido", cstat, ret.findtext(f"{{{NS}}}xMotivo"))
    prot = ret.find(f"{{{NS}}}protNFe")
    if cstat == "104" and prot is not None:
        pc = prot.findtext(f".//{{{NS}}}cStat")
        xm = prot.findtext(f".//{{{NS}}}xMotivo")
        if sem_resposta(pc):
            return Retorno("incerto", pc, xm)
        np_ = prot.findtext(f".//{{{NS}}}nProt")
        if pc in ("100", "150"):
            return Retorno("autorizado", pc, xm, protocolo=np_, xml_ret=etree.tostring(prot))
        if pc in ("110", "301", "302", "303"):
            return Retorno("denegado", pc, xm, protocolo=np_, xml_ret=etree.tostring(prot))
        return Retorno("rejeitado", pc, xm)
    xm = ret.findtext(f"{{{NS}}}xMotivo")
    if cstat in PARADO:
        return Retorno("erro", cstat, xm)  # lote não processado
    # 104 sem protocolo e 106 (lote não localizado): só a consulta pela chave esclarece
    return Retorno("incerto" if sem_resposta(cstat) or cstat in ("104", "106") else "rejeitado", cstat, xm)

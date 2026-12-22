"""Autorizadores de CT-e 4.00 (57/67) e MDF-e 3.00 (58).

- SimuladorTransporte: sem rede, persistido em SimSefazRecord (mesma tabela do simulador NF-e; a chave
  inclui o modelo). Valida assinatura, DV da chave e duplicidade; eventos de cancelamento, encerramento
  e inclusão de condutor. Marcadores em xObs/infCpl: [SIMULAR:REJEITAR], [SIMULAR:TIMEOUT_APOS_AUTORIZAR],
  [SIMULAR:INDISPONIVEL].
- TransporteSoap: SOAP 1.2 + mTLS, envio síncrono com XML compactado (gzip + Base64) conforme os MOC
  CT-e 4.00 / MDF-e 3.00. NUNCA testado contra a SEFAZ: confirmar contra o WSDL no credenciamento.

Não há inutilização no CT-e 4.00 nem no MDF-e: a operação é bloqueada no adaptador.
"""
from __future__ import annotations

import base64
import datetime as dt
import gzip
import json
import os
import random
import tempfile
from pathlib import Path

from lxml import etree
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models_fiscal import SimSefazRecord
from ...services.dps import parse_seguro
from .. import chave as chv
from ..dsig import DS, AssinaturaInvalida, verificar
from ..sefaz import PARADO, FalhaTransitoriaSefaz, Retorno, _ca_bundle, sem_resposta
from .xml import NS, NS_CTE, NS_MDFE, VERSAO_CTE, VERSAO_MDFE

RAIZ = {"57": "CTe", "67": "CTeOS", "58": "MDFe"}
INF = {"57": "infCte", "67": "infCte", "58": "infMDFe"}
PROT = {"57": "protCTe", "67": "protCTe", "58": "protMDFe"}
CH = {"57": "chCTe", "67": "chCTe", "58": "chMDFe"}
PROC = {"57": "cteProc", "67": "cteOSProc", "58": "mdfeProc"}
VERSAO = {"57": VERSAO_CTE, "67": VERSAO_CTE, "58": VERSAO_MDFE}
NOME = {"57": "CT-e", "67": "CT-e OS", "58": "MDF-e"}
SUFIXO = {"57": "cte", "67": "cteos", "58": "mdfe"}


def modelo_do_xml(raiz) -> str:
    local = etree.QName(raiz).localname
    return {"CTe": "57", "CTeOS": "67", "MDFe": "58"}[local]


def prot_xml(modelo: str, chave: str, tp_amb: str, cstat: str, xmotivo: str, protocolo: str | None,
             digest: str | None) -> bytes:
    ns = NS[modelo]
    prot = etree.Element(f"{{{ns}}}{PROT[modelo]}", nsmap={None: ns}, versao=VERSAO[modelo])
    inf = etree.SubElement(prot, f"{{{ns}}}infProt")
    agora = dt.datetime.now(dt.timezone(dt.timedelta(hours=-4))).replace(microsecond=0).isoformat()
    for tag, val in (("tpAmb", tp_amb), ("verAplic", "SIMULADOR-CTPRICE"), (CH[modelo], chave), ("dhRecbto", agora),
                     ("nProt", protocolo), ("digVal", digest), ("cStat", cstat), ("xMotivo", xmotivo)):
        if val is not None:
            etree.SubElement(inf, f"{{{ns}}}{tag}").text = val
    return etree.tostring(prot, encoding="UTF-8")


def montar_proc(doc_xml: bytes, prot: bytes) -> bytes:
    d = parse_seguro(doc_xml)
    modelo = modelo_do_xml(d)
    ns = NS[modelo]
    raiz = etree.Element(f"{{{ns}}}{PROC[modelo]}", nsmap={None: ns}, versao=VERSAO[modelo])
    raiz.append(d)
    raiz.append(parse_seguro(prot))
    return etree.tostring(raiz, encoding="UTF-8", xml_declaration=True)


class SimuladorTransporte:
    def __init__(self, db: Session, modelo: str, falha: str | None = None):
        self.db, self.modelo, self.falha = db, modelo, falha
        self.ns = NS[modelo]

    def _marcador(self, xml) -> str | None:
        if self.falha:
            return self.falha
        txt = (xml.findtext(f".//{{{self.ns}}}xObs") or "") + (xml.findtext(f".//{{{self.ns}}}infCpl") or "")
        for f in ("REJEITAR", "TIMEOUT_APOS_AUTORIZAR", "INDISPONIVEL"):
            if f"[SIMULAR:{f}]" in txt:
                return f.lower()
        return None

    def _protocolo(self, prefixo: str) -> str:
        n = (self.db.scalar(select(func.count()).select_from(SimSefazRecord)) or 0) + 1
        return f"{prefixo}{dt.date.today():%y}{n:012d}"

    def autorizar(self, xml_doc: bytes, sincrono: bool = True) -> Retorno:
        xml = parse_seguro(xml_doc)
        modelo = modelo_do_xml(xml)
        inf = xml.find(f"{{{self.ns}}}{INF[modelo]}")
        chave = inf.get("Id", "")[len("CTe" if modelo != "58" else "MDFe"):]
        tp = xml.findtext(f".//{{{self.ns}}}ide/{{{self.ns}}}tpAmb")
        falha = self._marcador(xml)
        if falha == "indisponivel":
            raise FalhaTransitoriaSefaz("Simulador: serviço paralisado (requisição não entregue)")
        try:
            verificar(xml)
        except AssinaturaInvalida as e:
            return Retorno("rejeitado", "297", f"Rejeição: Assinatura difere do calculado ({e})")
        if not chv.valida(chave) or chave[20:22] != modelo:
            return Retorno("rejeitado", "502", "Rejeição: Erro na Chave de Acesso - Campo Id não corresponde")
        existente = self.db.get(SimSefazRecord, chave)
        if existente:
            return Retorno("rejeitado", "204", f"Rejeição: Duplicidade de {NOME[modelo]}", protocolo=existente.protocolo)
        if self.db.scalar(select(SimSefazRecord).where(SimSefazRecord.chave.like(chave[:34] + "%"))):
            return Retorno("rejeitado", "539", f"Rejeição: Duplicidade de {NOME[modelo]} com diferença na Chave de Acesso")
        if falha == "rejeitar":
            return Retorno("rejeitado", "999", "Rejeição: rejeição simulada para teste")
        digest = xml.findtext(f".//{{{DS}}}DigestValue")
        prot = self._protocolo("9" if modelo == "58" else "1")
        nsu = (self.db.scalar(select(func.max(SimSefazRecord.nsu))) or 0) + 1
        self.db.add(SimSefazRecord(chave=chave, protocolo=prot, xml=xml_doc.decode(), dest_documento=None, nsu=nsu,
                                   recibo=None, processado=True))
        self.db.flush()
        if falha == "timeout_apos_autorizar":
            return Retorno("incerto", xmotivo="Tempo esgotado aguardando resposta")
        msg = f"Autorizado o uso do {NOME[modelo]}"
        return Retorno("autorizado", "100", msg, protocolo=prot,
                       xml_ret=prot_xml(modelo, chave, tp, "100", msg, prot, digest))

    def ret_autorizacao(self, recibo: str) -> Retorno:
        return Retorno("erro", xmotivo="Envio síncrono: não há consulta de recibo para este modelo")

    def consultar(self, chave: str) -> Retorno:
        r = self.db.get(SimSefazRecord, chave)
        modelo = chave[20:22]
        if not r:
            return Retorno("rejeitado", "217", f"Rejeição: {NOME.get(modelo, 'documento')} não consta na base de dados")
        xml = parse_seguro(r.xml.encode())
        tp = xml.findtext(f".//{{{self.ns}}}tpAmb")
        digest = xml.findtext(f".//{{{DS}}}DigestValue")
        msg = f"Autorizado o uso do {NOME[modelo]}"
        if r.situacao == "cancelada":
            return Retorno("cancelado", "101", "Cancelamento homologado", protocolo=r.protocolo)
        return Retorno("autorizado", "100", msg, protocolo=r.protocolo,
                       xml_ret=prot_xml(modelo, chave, tp, "100", msg, r.protocolo, digest))

    def evento(self, xml_evento: bytes) -> Retorno:
        ev = parse_seguro(xml_evento)
        try:
            verificar(ev)
        except AssinaturaInvalida as e:
            return Retorno("rejeitado", "297", f"Rejeição: assinatura do evento inválida ({e})")
        ns = ev.nsmap[None]
        mdfe = ns == NS_MDFE
        inf = ev.find(f"{{{ns}}}infEvento")
        chave = inf.findtext(f"{{{ns}}}{'chMDFe' if mdfe else 'chCTe'}")
        tipo = inf.findtext(f"{{{ns}}}tpEvento")
        n_seq = inf.findtext(f"{{{ns}}}nSeqEvento")
        r = self.db.get(SimSefazRecord, chave)
        if not r:
            return Retorno("rejeitado", "217", "Rejeição: documento não consta na base de dados")
        if r.situacao in ("cancelada", "encerrada"):
            return Retorno("rejeitado", "218" if r.situacao == "cancelada" else "609",
                           f"Rejeição: documento já está {r.situacao}")
        det = inf.find(f"{{{ns}}}detEvento")
        if tipo in ("110111", "110112"):
            if det.findtext(f".//{{{ns}}}nProt") != r.protocolo:
                return Retorno("rejeitado", "222", "Rejeição: Protocolo de Autorização de Uso difere do cadastrado")
            r.situacao = "cancelada" if tipo == "110111" else "encerrada"
        prot = f"8{dt.date.today():%y}{random.randint(10**11, 10**12 - 1)}"
        r.eventos = [*r.eventos, {"tipo": tipo, "protocolo": prot}]
        ret = etree.Element(f"{{{ns}}}{'retEventoMDFe' if mdfe else 'retEventoCTe'}", nsmap={None: ns},
                            versao=VERSAO_MDFE if mdfe else VERSAO_CTE)
        ri = etree.SubElement(ret, f"{{{ns}}}infEvento")
        agora = dt.datetime.now(dt.timezone(dt.timedelta(hours=-4))).replace(microsecond=0).isoformat()
        for tag, val in (("tpAmb", inf.findtext(f"{{{ns}}}tpAmb")), ("verAplic", "SIMULADOR-CTPRICE"),
                         ("cOrgao", inf.findtext(f"{{{ns}}}cOrgao")), ("cStat", "135"),
                         ("xMotivo", "Evento registrado e vinculado"), ("chMDFe" if mdfe else "chCTe", chave),
                         ("tpEvento", tipo), ("nSeqEvento", n_seq), ("dhRegEvento", agora), ("nProt", prot)):
            etree.SubElement(ri, f"{{{ns}}}{tag}").text = val
        return Retorno("registrado", "135", "Evento registrado e vinculado", protocolo=prot,
                       xml_ret=etree.tostring(ret, encoding="UTF-8"))

    def inutilizar(self, xml_inut: bytes) -> Retorno:
        return Retorno("rejeitado", None, "Inutilização não existe para este modelo")

    def distribuicao(self, cnpj: str, ult_nsu: str) -> Retorno:
        return Retorno("registrado", "137", "Nenhum documento localizado", ult_nsu=ult_nsu, max_nsu=ult_nsu)


# ===================================================================== SOAP real (não testado)
SOAP12 = "http://www.w3.org/2003/05/soap-envelope"
_WS = json.loads((Path(__file__).parent.parent / "webservices.json").read_text(encoding="utf-8"))
SERVICOS = {
    "57": {"autorizar": "CTeRecepcaoSincV4", "consultar": "CTeConsultaV4", "evento": "CTeRecepcaoEventoV4"},
    "67": {"autorizar": "CTeRecepcaoOSV4", "consultar": "CTeConsultaV4", "evento": "CTeRecepcaoEventoV4"},
    "58": {"autorizar": "MDFeRecepcaoSinc", "consultar": "MDFeConsulta", "evento": "MDFeRecepcaoEvento"},
}


class TransporteSoap:
    def __init__(self, modelo: str, uf: str, ambiente: str, cert_pem: bytes, key_pem: bytes, chain_pem: bytes = b""):
        if ambiente not in ("homologacao", "producao"):
            raise ValueError("TransporteSoap não atende o ambiente simulado")
        self.modelo, self.ambiente, self.ns = modelo, ambiente, NS[modelo]
        self.ws = _WS[modelo][uf][ambiente]
        self._cert, self._key, self._chain = cert_pem, key_pem, chain_pem

    def _post(self, servico: str, conteudo, compactar: bool = False, timeout: int = 45) -> etree._Element:
        import requests
        wsdl = f"{'http://www.portalfiscal.inf.br/mdfe' if self.modelo == '58' else 'http://www.portalfiscal.inf.br/cte'}/wsdl/{servico}"
        env = etree.Element(f"{{{SOAP12}}}Envelope", nsmap={"soap12": SOAP12})
        body = etree.SubElement(env, f"{{{SOAP12}}}Body")
        msg = etree.SubElement(body, f"{{{wsdl}}}{'mdfeDadosMsg' if self.modelo == '58' else 'cteDadosMsg'}",
                               nsmap={None: wsdl})
        if compactar:
            msg.text = base64.b64encode(gzip.compress(conteudo)).decode()
        else:
            msg.append(parse_seguro(conteudo) if isinstance(conteudo, bytes) else conteudo)
        dados = etree.tostring(env, encoding="UTF-8", xml_declaration=True)
        with tempfile.TemporaryDirectory() as tmp:
            cp, kp = Path(tmp) / "c.pem", Path(tmp) / "k.pem"
            cp.write_bytes(self._cert + self._chain)
            fd = os.open(kp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(self._key)
            r = requests.post(self.ws[servico], data=dados, cert=(str(cp), str(kp)), timeout=timeout, verify=_ca_bundle(),
                              headers={"Content-Type": "application/soap+xml; charset=utf-8"})
        r.raise_for_status()
        res = parse_seguro(r.content).find(f".//{{{SOAP12}}}Body")
        return res[0][0] if len(res) and len(res[0]) else res

    def autorizar(self, xml_doc: bytes, sincrono: bool = True) -> Retorno:
        import requests
        try:
            ret = self._post(SERVICOS[self.modelo]["autorizar"], xml_doc, compactar=True)
        except requests.ConnectTimeout as e:
            raise FalhaTransitoriaSefaz(str(e)[:200]) from e
        except (requests.RequestException, etree.XMLSyntaxError, ValueError) as e:  # inclui resposta que não é XML
            return Retorno("incerto", xmotivo=str(e)[:200])
        ns = self.ns
        prot = ret.find(f".//{{{ns}}}{PROT[self.modelo]}")
        if prot is None:
            cs, xm = ret.findtext(f".//{{{ns}}}cStat"), ret.findtext(f".//{{{ns}}}xMotivo")
            if cs in PARADO:
                raise FalhaTransitoriaSefaz(f"{cs} {xm}")
            return Retorno("incerto" if sem_resposta(cs) or cs in ("100", "104") else "rejeitado", cs, xm)
        cs, xm = prot.findtext(f".//{{{ns}}}cStat"), prot.findtext(f".//{{{ns}}}xMotivo")
        if cs in ("100", "150"):
            return Retorno("autorizado", cs, xm, protocolo=prot.findtext(f".//{{{ns}}}nProt"),
                           xml_ret=etree.tostring(prot))
        return Retorno("incerto" if sem_resposta(cs) else "rejeitado", cs, xm)

    def ret_autorizacao(self, recibo: str) -> Retorno:
        return Retorno("erro", xmotivo="Envio síncrono: não há consulta de recibo para este modelo")

    def consultar(self, chave: str) -> Retorno:
        ns, mdfe = self.ns, self.modelo == "58"
        c = etree.Element(f"{{{ns}}}{'consSitMDFe' if mdfe else 'consSitCTe'}", nsmap={None: ns}, versao=VERSAO[self.modelo])
        etree.SubElement(c, f"{{{ns}}}tpAmb").text = "1" if self.ambiente == "producao" else "2"
        etree.SubElement(c, f"{{{ns}}}xServ").text = "CONSULTAR"
        etree.SubElement(c, f"{{{ns}}}{CH[self.modelo]}").text = chave
        try:
            ret = self._post(SERVICOS[self.modelo]["consultar"], c)
        except Exception as e:
            return Retorno("erro", xmotivo=str(e)[:200])
        cs, xm = ret.findtext(f"{{{ns}}}cStat"), ret.findtext(f"{{{ns}}}xMotivo")
        prot = ret.find(f"{{{ns}}}{PROT[self.modelo]}")
        if cs in ("100", "150"):
            return Retorno("autorizado", cs, xm, protocolo=prot.findtext(f".//{{{ns}}}nProt") if prot is not None else None,
                           xml_ret=etree.tostring(prot) if prot is not None else None)
        if cs in ("101", "151"):
            return Retorno("cancelado", cs, xm)
        return Retorno("erro" if sem_resposta(cs) else "rejeitado", cs, xm)

    def evento(self, xml_evento: bytes) -> Retorno:
        ns = self.ns
        try:
            ret = self._post(SERVICOS[self.modelo]["evento"], xml_evento)
        except Exception as e:
            return Retorno("incerto", xmotivo=str(e)[:200])
        cs = ret.findtext(f".//{{{ns}}}cStat")
        if cs in ("134", "135", "136"):
            return Retorno("registrado", cs, ret.findtext(f".//{{{ns}}}xMotivo"),
                           protocolo=ret.findtext(f".//{{{ns}}}nProt"), xml_ret=etree.tostring(ret))
        return Retorno("incerto" if sem_resposta(cs) else "rejeitado", cs, ret.findtext(f".//{{{ns}}}xMotivo"))

    def inutilizar(self, xml_inut: bytes) -> Retorno:
        return Retorno("rejeitado", None, "Inutilização não existe para este modelo")

    def distribuicao(self, cnpj: str, ult_nsu: str) -> Retorno:
        return Retorno("erro", xmotivo="Distribuição de CT-e/MDF-e não implementada")


__all__ = ["SimuladorTransporte", "TransporteSoap", "montar_proc", "prot_xml", "SUFIXO", "NOME", "NS_CTE"]

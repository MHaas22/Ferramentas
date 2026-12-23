"""Clientes da API SEFIN Nacional / ADN.

- SimuladorSefin: sem rede. Persiste em tabela própria para sobreviver a reinícios e
  permite injetar falhas (timeout após autorizar, rejeição, indisponibilidade).
- SefinHttp: produção restrita (homologação) e produção, mTLS com certificado A1.
  Endpoints/payloads conforme Swagger da SEFIN Nacional conhecido até jun/2026 — CONFIRMAR
  em https://sefin.producaorestrita.nfse.gov.br/API/SefinNacional/docs/index antes de habilitar.
"""
from __future__ import annotations

import base64
import datetime as dt
import gzip
import os
import random
import tempfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from lxml import etree
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import SimulatedSefinRecord
from .dps import NS, parse_seguro


def gz64(data: bytes) -> str:
    return base64.b64encode(gzip.compress(data)).decode()


def ungz64(s: str) -> bytes:
    raw = base64.b64decode(s)
    out = gzip.decompress(raw)
    if len(out) > 10_000_000:
        raise ValueError("Resposta descompactada excede o limite")
    return out


@dataclass
class Resultado:
    tipo: str  # autorizado | rejeitado | transitorio | incerto
    chave_acesso: str | None = None
    xml_nfse: bytes | None = None
    numero_nfse: str | None = None
    mensagens: list[dict] = field(default_factory=list)
    http_status: int | None = None
    bruto: dict | None = None


@dataclass
class Consulta:
    situacao: str  # encontrada | nao_encontrada | erro
    chave_acesso: str | None = None
    detalhe: str | None = None
    # canal que acha a nota antes da chave nacional (Guarulhos)
    numero_nfse: str | None = None
    valor: Decimal | None = None
    tomador: str | None = None
    xml_nfse: bytes | None = None


@dataclass
class AliquotaMunicipal:
    existe: bool              # False = o município não administra esse código na competência (HTTP 404)
    aliquota: Decimal | None = None
    http_status: int | None = None
    mensagem: str | None = None


class FalhaTransitoria(Exception):
    """Falha ANTES de o servidor receber a requisição (pode reenviar com segurança)."""


class SefinCliente:
    def enviar_dps(self, xml_assinado: bytes) -> Resultado: ...
    def consultar_dps(self, id_dps: str) -> Consulta: ...
    def obter_nfse(self, chave: str) -> bytes | None: ...
    def registrar_evento(self, chave: str, xml_evento_assinado: bytes) -> Resultado: ...
    def consultar_evento(self, chave: str, codigo: str) -> bytes | None:
        """XML do evento já registrado para a nota, ou None quando não há certeza."""
        return None
    def consultar_aliquota(self, municipio_ibge: str, codigo_servico: str, competencia: str) -> "AliquotaMunicipal":
        """ADN Parâmetros Municipais. codigo_servico = cTribNac + cTribMun com pontos (NN.NN.NN.CCC)."""
        ...


# ======================================================================= SIMULADOR
class SimuladorSefin(SefinCliente):
    """Simulador determinístico. Falhas podem ser injetadas por:
    - atributo `falha` ('timeout_apos_autorizar' | 'rejeitar' | 'indisponivel' | 'timeout_sem_receber'), ou
    - marcador no texto da descrição: [SIMULAR:REJEITAR], [SIMULAR:TIMEOUT_APOS_AUTORIZAR], [SIMULAR:INDISPONIVEL].
    """
    # Códigos municipais do simulador: {(cMun, cTribNac): {cTribMun: alíquota}}. Padrão: só "000" a 5%.
    codigos_municipais: dict = {}

    def consultar_aliquota(self, municipio_ibge: str, codigo_servico: str, competencia: str) -> AliquotaMunicipal:
        ctn, ctm = codigo_servico.replace(".", "")[:6], codigo_servico.replace(".", "")[6:]
        tabela = self.codigos_municipais.get((municipio_ibge, ctn), {"000": "5.00"})
        if ctm not in tabela:
            return AliquotaMunicipal(False, http_status=404)
        return AliquotaMunicipal(True, Decimal(tabela[ctm]), 200)


    def __init__(self, db: Session, falha: str | None = None):
        self.db = db
        self.falha = falha

    def _falha_da(self, xml: etree._Element) -> str | None:
        if self.falha:
            return self.falha
        desc = xml.findtext(f".//{{{NS}}}xDescServ") or ""
        for f in ("REJEITAR", "TIMEOUT_APOS_AUTORIZAR", "INDISPONIVEL", "TIMEOUT_SEM_RECEBER"):
            if f"[SIMULAR:{f}]" in desc:
                return f.lower()
        return None

    def _chave(self, inf: etree._Element) -> tuple[str, str]:
        cmun = inf.findtext(f"{{{NS}}}cLocEmi") or "0000000"
        cnpj = inf.findtext(f"{{{NS}}}prest/{{{NS}}}CNPJ") or "0" * 14
        n = self.db.scalar(select(func.count()).select_from(SimulatedSefinRecord)) or 0
        nnfse = n + 1
        aamm = dt.date.today().strftime("%y%m")
        base = f"{cmun}2" + "2" + f"{cnpj:0>14}" + f"{nnfse:013d}" + aamm + f"{random.randint(0, 10**9 - 1):09d}"
        dv = sum(int(c) if c.isdigit() else ord(c) - 48 for c in base) % 10
        return base + str(dv), str(nnfse)

    def enviar_dps(self, xml_assinado: bytes) -> Resultado:
        xml = parse_seguro(xml_assinado)
        if xml.find("{http://www.w3.org/2000/09/xmldsig#}Signature") is None:
            return Resultado("rejeitado", mensagens=[{"codigo": "SIM-ASS", "descricao": "DPS sem assinatura"}])
        inf = xml.find(f"{{{NS}}}infDPS")
        ident = inf.get("Id")
        falha = self._falha_da(xml)
        if falha in ("indisponivel", "timeout_sem_receber"):
            raise FalhaTransitoria("Simulador: serviço indisponível (requisição não recebida)")
        if falha == "rejeitar":
            return Resultado("rejeitado", http_status=400, mensagens=[
                {"codigo": "SIM-REJ", "descricao": "Rejeição simulada para teste"}])
        existente = self.db.get(SimulatedSefinRecord, ident)
        if existente:
            return Resultado("rejeitado", http_status=400, chave_acesso=None, mensagens=[
                {"codigo": "SIM-DUP", "descricao": "DPS já recebida anteriormente (duplicidade)"}])
        chave, nnfse = self._chave(inf)
        nfse = self._xml_nfse(chave, nnfse, xml_assinado)
        self.db.add(SimulatedSefinRecord(id_dps=ident, chave_acesso=chave, xml_nfse=nfse.decode()))
        self.db.flush()
        if falha == "timeout_apos_autorizar":
            return Resultado("incerto", mensagens=[{"codigo": "TIMEOUT", "descricao": "Tempo esgotado após envio"}])
        return Resultado("autorizado", chave_acesso=chave, xml_nfse=nfse, numero_nfse=nnfse, http_status=201)

    def _xml_nfse(self, chave: str, nnfse: str, dps: bytes) -> bytes:
        root = etree.Element(f"{{{NS}}}NFSe", nsmap={None: NS})
        root.set("versao", "1.00")
        root.append(etree.Comment(" DOCUMENTO SIMULADO - SEM VALOR FISCAL - CT PRICE "))
        inf = etree.SubElement(root, f"{{{NS}}}infNFSe")
        inf.set("Id", "NFS" + chave)
        etree.SubElement(inf, f"{{{NS}}}xOutInf").text = "DOCUMENTO SIMULADO - SEM VALOR FISCAL"
        etree.SubElement(inf, f"{{{NS}}}nNFSe").text = nnfse
        etree.SubElement(inf, f"{{{NS}}}dhProc").text = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        inf.append(parse_seguro(dps))
        return etree.tostring(root, encoding="UTF-8", xml_declaration=True)

    def consultar_dps(self, id_dps: str) -> Consulta:
        if self.falha == "consulta_indisponivel":
            return Consulta("erro", detalhe="Simulador: consulta indisponível")
        r = self.db.get(SimulatedSefinRecord, id_dps)
        return Consulta("encontrada", r.chave_acesso) if r else Consulta("nao_encontrada")

    def obter_nfse(self, chave: str) -> bytes | None:
        r = self.db.scalar(select(SimulatedSefinRecord).where(SimulatedSefinRecord.chave_acesso == chave))
        return r.xml_nfse.encode() if r else None

    def registrar_evento(self, chave: str, xml_evento_assinado: bytes) -> Resultado:
        r = self.db.scalar(select(SimulatedSefinRecord).where(SimulatedSefinRecord.chave_acesso == chave))
        if not r:
            return Resultado("rejeitado", mensagens=[{"codigo": "SIM-404", "descricao": "NFS-e não encontrada"}])
        if r.cancelada:
            return Resultado("rejeitado", mensagens=[{"codigo": "SIM-CANC", "descricao": "NFS-e já cancelada"}])
        r.cancelada = True
        ev = etree.Element(f"{{{NS}}}evento", nsmap={None: NS})
        ev.append(etree.Comment(" EVENTO SIMULADO - SEM VALOR FISCAL "))
        ev.append(parse_seguro(xml_evento_assinado))
        return Resultado("autorizado", chave_acesso=chave, xml_nfse=etree.tostring(ev, encoding="UTF-8", xml_declaration=True))


# ======================================================================= HTTP (mTLS)
class SefinHttp(SefinCliente):
    def __init__(self, ambiente: str, cert_pem: bytes, key_pem: bytes, chain_pem: bytes = b""):
        s = get_settings()
        if ambiente == "producao":
            self.base, self.adn = s.sefin_url_producao, s.adn_url_producao
        elif ambiente == "homologacao":
            self.base, self.adn = s.sefin_url_homologacao, s.adn_url_homologacao
        else:
            raise ValueError("SefinHttp não atende o ambiente simulado")
        self.timeout = s.sefin_timeout_s
        self._cert, self._key, self._chain = cert_pem, key_pem, chain_pem

    def _req(self, metodo: str, url: str, **kw):
        import requests  # import tardio: só o worker usa
        with tempfile.TemporaryDirectory() as tmp:
            cp, kp = Path(tmp) / "c.pem", Path(tmp) / "k.pem"
            cp.write_bytes(self._cert + self._chain)
            fd = os.open(kp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(self._key)
            return requests.request(metodo, url, cert=(str(cp), str(kp)), timeout=self.timeout,
                                    allow_redirects=False, verify=True, **kw)

    def enviar_dps(self, xml_assinado: bytes) -> Resultado:
        import requests
        try:
            r = self._req("POST", f"{self.base}/nfse", json={"dpsXmlGZipB64": gz64(xml_assinado)})
        except (requests.ConnectionError,) as e:
            # ConnectTimeout/ConnectionError: não houve entrega garantida? ConnectionError pode
            # ocorrer após envio parcial; só ConnectTimeout é seguro como transitório.
            if isinstance(e, requests.ConnectTimeout):
                raise FalhaTransitoria(str(e)[:200]) from e
            return Resultado("incerto", mensagens=[{"codigo": "CONEXAO", "descricao": str(e)[:200]}])
        except requests.Timeout as e:
            return Resultado("incerto", mensagens=[{"codigo": "TIMEOUT", "descricao": str(e)[:200]}])
        try:
            body = r.json()
        except ValueError:
            body = {"texto": r.text[:2000]}
        if r.status_code in (200, 201) and body.get("chaveAcesso"):
            xml = ungz64(body["nfseXmlGZipB64"]) if body.get("nfseXmlGZipB64") else None
            return Resultado("autorizado", chave_acesso=body["chaveAcesso"], xml_nfse=xml,
                             http_status=r.status_code, bruto=_sem_xml(body),
                             mensagens=body.get("alertas") or [])
        if r.status_code in (429, 502, 503, 504) or r.status_code >= 500:
            # servidor recebeu a requisição: não é seguro reenviar sem consultar
            return Resultado("incerto", http_status=r.status_code, bruto=_sem_xml(body))
        return Resultado("rejeitado", http_status=r.status_code, bruto=_sem_xml(body),
                         mensagens=body.get("erros") or body.get("erro") or [body])

    def consultar_dps(self, id_dps: str) -> Consulta:
        try:
            r = self._req("GET", f"{self.base}/dps/{id_dps}")
        except Exception as e:
            return Consulta("erro", detalhe=str(e)[:200])
        if r.status_code == 200:
            try:
                return Consulta("encontrada", r.json().get("chaveAcesso"))
            except ValueError:
                return Consulta("erro", detalhe="Resposta não-JSON")
        if r.status_code == 404:
            return Consulta("nao_encontrada")
        return Consulta("erro", detalhe=f"HTTP {r.status_code}")

    def obter_nfse(self, chave: str) -> bytes | None:
        r = self._req("GET", f"{self.base}/nfse/{chave}")
        if r.status_code == 200 and r.json().get("nfseXmlGZipB64"):
            return ungz64(r.json()["nfseXmlGZipB64"])
        return None

    def registrar_evento(self, chave: str, xml_evento_assinado: bytes) -> Resultado:
        import requests
        try:
            r = self._req("POST", f"{self.base}/nfse/{chave}/eventos",
                          json={"pedidoRegistroEventoXmlGZipB64": gz64(xml_evento_assinado)})
        except (requests.Timeout, requests.ConnectionError) as e:
            return Resultado("incerto", mensagens=[{"codigo": "TIMEOUT", "descricao": str(e)[:200]}])
        try:
            body = r.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {"texto": (r.text or "")[:500]}
        if r.status_code in (200, 201):
            try:
                xml = ungz64(body["eventoXmlGZipB64"]) if body.get("eventoXmlGZipB64") else None
            except Exception:  # noqa: BLE001 — registrado; só o XML do retorno veio ilegível
                xml = None
            return Resultado("autorizado", chave_acesso=chave, xml_nfse=xml, http_status=r.status_code, bruto=_sem_xml(body))
        if not 400 <= r.status_code < 500 or r.status_code in (408, 429):
            # fora do ar, sobrecarregado ou redirecionado: não é recusa do cancelamento
            return Resultado("incerto", http_status=r.status_code, bruto=_sem_xml(body), mensagens=[
                {"codigo": f"HTTP {r.status_code}", "descricao": "Sistema Nacional sem resposta definitiva"}])
        return Resultado("rejeitado", http_status=r.status_code, bruto=_sem_xml(body),
                         mensagens=body.get("erros") or [body])

    def consultar_evento(self, chave: str, codigo: str) -> bytes | None:
        """Só devolve o XML quando ele é, sem dúvida, o evento pedido desta nota."""
        try:
            r = self._req("GET", f"{self.base}/nfse/{chave}/eventos/{codigo}/1")
            xml = ungz64(r.json()["eventoXmlGZipB64"]) if r.status_code == 200 else None
            raiz = parse_seguro(xml) if xml else None
        except Exception:  # noqa: BLE001
            return None
        if raiz is None or raiz.findtext(f".//{{{NS}}}chNFSe") != chave or raiz.find(f".//{{{NS}}}e{codigo}") is None:
            return None
        return xml

    def consultar_aliquota(self, municipio_ibge: str, codigo_servico: str, competencia: str) -> AliquotaMunicipal:
        r = self._req("GET", f"{self.adn}/parametrizacao/{municipio_ibge}/{codigo_servico}/{competencia}/aliquota")
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code == 404:
            return AliquotaMunicipal(False, http_status=404, mensagem=(body or {}).get("mensagem"))
        if r.status_code != 200:
            raise RuntimeError(f"ADN parâmetros municipais: HTTP {r.status_code} {str(body)[:200]}")
        lista = ((body or {}).get("aliquotas") or {}).get(codigo_servico) or []
        aliq = next((x.get("Aliq") for x in lista if x.get("Aliq") is not None), None)
        return AliquotaMunicipal(True, Decimal(str(aliq)) if aliq is not None else None, 200)


def _sem_xml(body: dict) -> dict:
    """Remove blocos de XML da resposta antes de persistir/logar."""
    return {k: v for k, v in body.items() if not k.lower().endswith("gzipb64")}

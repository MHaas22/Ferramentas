"""Canal da prefeitura de Campo Grande para empresas fora do Simples — dados FICTÍCIOS, sem rede."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
import requests
from lxml import etree
from sqlalchemy import select, update

from app.config import get_settings
from app.fiscal import dsig
from app.models import DpsSequence, EmissionJob, FiscalDocument, FiscalEvent, utcnow
from app.services import dps, emission, prefeitura_cg, storage
from app.services.certs import material_simulacao
from app.services.sefin import FalhaTransitoria, gz64

from .conftest import criar_cenario
from .test_emissao import AGORA
from .test_recusa_municipio import _regime

NS = dps.NS
XSD = Path(__file__).resolve().parents[2] / "xsd" / "referencia" / "nfse-producao"
IBS = {"CST": "000", "cClassTrib": "000001", "cIndOp": "070101", "indDest": "0"}


class R:
    def __init__(self, status, corpo=None, texto="<html>"):
        self.status_code, self._c, self.text = status, corpo, texto

    def json(self):
        if self._c is None:
            raise ValueError
        return self._c


class Prefeitura:
    """Imita a API do manual V7: guarda as notas pela DPS."""

    def __init__(self):
        self.notas, self.chamadas, self.antes = {}, [], {}

    def __call__(self, cli, metodo, url, **kw):
        rota = url.split("/notafiscal-ws", 1)[1]
        self.chamadas.append((metodo, rota))
        forcar = self.antes.pop(metodo + " " + ("dps" if "/dps/" in rota else "eventos" if "eventos" in rota else "nfse"), None)
        if metodo == "POST" and rota == "/nfse":
            xml = prefeitura_cg.ungz64(kw["json"]["dpsXmlGZipB64"])
            ident = etree.fromstring(xml).find(f"{{{NS}}}infDPS").get("Id")
            if callable(forcar) or forcar is None:
                if ident in self.notas:
                    return R(400, {"erros": [{"codigo": "L9", "mensagem": "DPS repetida"}]})
                chave = f"5002704{len(self.notas) + 1:043d}"
                nota = f'<NFSe xmlns="{NS}"><infNFSe Id="NFS{chave}"><nNFSe>7</nNFSe>'.encode() + xml.split(b"?>", 1)[1] + b"</infNFSe></NFSe>"
                self.notas[ident] = (chave, nota)
            if forcar is not None:
                return forcar() if callable(forcar) else forcar
            return R(201, {"chaveAcesso": "NFS" + chave, "nfseXmlGZipB64": gz64(nota), "idDps": ident, "alertas": []})
        if forcar is not None:
            return forcar() if callable(forcar) else forcar
        if "/dps/" in rota:
            n = self.notas.get(rota.rsplit("/", 1)[1])
            return R(200, {"chaveAcesso": "NFS" + n[0]}) if n else R(404, {"tipoAmbiente": 2})
        if rota.endswith("/eventos"):
            return R(201, {"eventoXmlGZipB64": gz64(prefeitura_cg.ungz64(kw["json"]["pedidoRegistroEventoXmlGZipB64"]))})
        n = next((x for x in self.notas.values() if x[0] == rota.rsplit("/", 1)[1]), None)
        return R(200, {"chaveAcesso": n[0], "nfseXmlGZipB64": gz64(n[1])}) if n else R(404, {})


@pytest.fixture
def pref(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "prefeitura_cg_homologacao_habilitada", True)
    monkeypatch.setattr(s, "nfse_homologacao_habilitada", True)
    monkeypatch.setattr(s, "xsd_dir_nfse_producao", XSD)
    monkeypatch.setattr(s, "xsd_dir_nfse_homologacao", XSD)
    monkeypatch.setattr(emission, "material_certificado", lambda *a: material_simulacao(storage.root()))
    p = Prefeitura()
    monkeypatch.setattr(prefeitura_cg.PrefeituraCgHttp, "_req", lambda self, *a, **k: p(self, *a, **k))
    return p


def _cenario(db, **serv):
    cen = _regime(db, criar_cenario(db, "Empresa A", "11222333000181"))
    i, sv = cen["issuer"], cen["service"]
    i.ambiente, i.emissao_api_confirmada, i.inscricao_municipal = "homologacao", True, "00123456001"
    i.p_tot_trib_fed = i.p_tot_trib_est = i.p_tot_trib_mun = None
    sv.codigo_trib_nacional, sv.codigo_trib_municipal, sv.nbs = "160201", "002", "105011900"
    sv.municipio_incidencia_ibge, sv.aliquota_iss, sv.ibs_cbs = "5002704", Decimal("5"), IBS
    for k, v in serv.items():
        setattr(sv, k, v)
    db.commit()
    emission.agendar(db, AGORA)
    return cen


def _envia(db, quando=AGORA):
    return emission.processar_um(db, agora=quando)


def _consulta(db, j):
    db.execute(update(EmissionJob).where(EmissionJob.id == j.id).values(next_attempt_at=AGORA))
    db.commit()
    return emission.resolver_incerto(db, agora=AGORA + dt.timedelta(minutes=5))


def test_emite_pela_prefeitura_no_formato_dela(db, pref):
    _cenario(db)
    j = _envia(db)
    assert j.status == "autorizado", j.status_motivo
    d = db.get(FiscalDocument, j.document_id)
    assert pref.chamadas == [("POST", "/nfse")] and d.serie == "20001" and d.numero_nfse == "7" and d.chave_acesso == f"5002704{1:043d}"
    x = etree.fromstring(storage.read(d.xml_dps_path))
    g = lambda t: x.findtext(f".//{{{NS}}}{t}")  # noqa: E731
    assert (g("IM"), g("pAliq"), g("cTribMun"), g("cNBS"), g("indTotTrib"), g("cIndOp"), g("tpAmb")) == (
        "00123456001", "5.00", "002", "105011900", "0", "070101", "2")
    alg = {e.get("Algorithm") for e in x.iter(f"{{{dps.DSIG}}}SignatureMethod", f"{{{dps.DSIG}}}DigestMethod",
                                              f"{{{dps.DSIG}}}CanonicalizationMethod", f"{{{dps.DSIG}}}Transform")}
    assert alg == {dps.DSIG + "rsa-sha1", dps.DSIG + "sha1", dps.DSIG + "enveloped-signature",
                   "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"}
    dsig.verificar(x)
    assert db.scalar(select(DpsSequence.ultimo_numero).where(DpsSequence.serie == "20001")) == 1


def test_desligado_ou_fora_do_piloto_segue_pela_sefin(monkeypatch):
    s, em = get_settings(), {"cnpj": "11222333000181", "municipio_ibge": "5002704", "op_simples_nacional": "1"}
    assert not dps.pela_prefeitura(em, "producao") and not dps.pela_prefeitura(em, "homologacao")
    monkeypatch.setattr(s, "prefeitura_cg_producao_habilitada", True)
    assert dps.pela_prefeitura(em, "producao") and not dps.pela_prefeitura(em, "simulado")
    assert not dps.pela_prefeitura(em | {"op_simples_nacional": "3"}, "producao")
    assert not dps.pela_prefeitura(em | {"municipio_ibge": "5003702"}, "producao")
    monkeypatch.setattr(s, "prefeitura_cg_somente_cnpjs", "11.444.777/0001-61")
    assert not dps.pela_prefeitura(em, "producao") and dps.pela_prefeitura(em | {"cnpj": "11444777000161"}, "producao")


def test_cadastro_incompleto_para_antes_do_envio(db, pref):
    _cenario(db, ibs_cbs={}, nbs=None, aliquota_iss=None)
    assert _envia(db) is None
    j = db.scalar(select(EmissionJob))
    assert j.status == "bloqueado" and not pref.chamadas
    assert all(x in j.status_motivo for x in ("IBS/CBS", "NBS", "alíquota"))


@pytest.mark.parametrize("falha", [requests.ReadTimeout, requests.ConnectionError])
def test_sem_resposta_consulta_e_nunca_reenvia(db, pref, falha):
    def cai():
        raise falha("caiu")
    pref.antes["POST nfse"] = cai  # a nota sai, mas a resposta se perde
    _cenario(db)
    j = _envia(db)
    assert j.status == "resultado_incerto"
    j = _consulta(db, j)
    assert j.status == "autorizado" and len(pref.notas) == 1
    assert [c for c in pref.chamadas if c[0] == "POST"] == [("POST", "/nfse")]


def test_conexao_que_nem_abriu_pode_tentar_de_novo(db, pref, monkeypatch):
    def cai(*a, **k):
        raise requests.ConnectTimeout("sem rota")
    c = prefeitura_cg.PrefeituraCgHttp("homologacao", b"", b"")
    monkeypatch.setattr(prefeitura_cg.PrefeituraCgHttp, "_req", cai)
    with pytest.raises(FalhaTransitoria):
        c.enviar_dps(f'<DPS xmlns="{NS}"><infDPS Id="DPS1"/></DPS>'.encode())


@pytest.mark.parametrize("resposta,status", [
    (R(400, {"erros": [{"Codigo": "E1", "Descricao": "ruim"}]}), "rejeitado"),
    (R(400, {"Alertas": [{"codigo": "E1", "mensagem": "ruim"}]}), "rejeitado"),
    (R(403, None, "ruim E1"), "rejeitado"), (R(302), "resultado_incerto"), (R(500), "resultado_incerto"),
    (R(201, {}), "resultado_incerto")])
def test_so_e_recusada_quando_a_prefeitura_recusa(db, pref, resposta, status):
    pref.antes["POST nfse"] = resposta
    _cenario(db)
    j = _envia(db)
    assert j.status == status
    if status == "rejeitado":
        assert "E1" in j.status_motivo and "ruim" in j.status_motivo


def test_recusa_sem_poder_consultar_fica_incerta(db, pref):
    pref.antes = {"POST nfse": R(400, {"erros": [{"codigo": "L1", "mensagem": "x"}]}), "GET dps": R(503)}
    _cenario(db)
    assert _envia(db).status == "resultado_incerto"


def test_dps_que_ja_virou_nota_e_reconhecida_sem_duplicar(db, pref):
    _cenario(db)
    j = _envia(db)
    d = db.get(FiscalDocument, j.document_id)
    chave = d.chave_acesso
    d.chave_acesso, d.status, d.transmitido_em, j.status, j.next_attempt_at = None, "pendente", None, "pendente", AGORA
    db.commit()
    j = _envia(db, AGORA + dt.timedelta(minutes=1))
    assert j.status == "autorizado" and len(pref.notas) == 1
    assert db.get(FiscalDocument, j.document_id).chave_acesso == chave


def test_chave_de_outra_dps_nao_e_aceita(db, pref):
    _cenario(db)
    _envia(db)
    chave, nota = next(iter(pref.notas.values()))
    c = prefeitura_cg.PrefeituraCgHttp("homologacao", b"", b"")
    pref.notas["DPSOUTRA"] = (chave, nota)
    assert c.consultar_dps("DPSOUTRA").situacao == "erro"
    pref.antes["POST nfse"] = R(201, {"chaveAcesso": chave, "nfseXmlGZipB64": gz64(nota)})
    assert c.enviar_dps(f'<DPS xmlns="{NS}"><infDPS Id="DPSX"/></DPS>'.encode()).tipo == "incerto"
    pref.antes["GET dps"] = R(404)  # página de erro do servidor não prova que a nota não existe
    assert c.consultar_dps("DPSX").situacao == "erro"


@pytest.mark.parametrize("resposta,final", [(None, "cancelado"), (R(201, {"eventoXmlGZipB64": gz64(b"<x/>")}), "autorizado"),
                                            (R(400, {"erros": [{"codigo": "L5", "mensagem": "motivo"}]}), "autorizado")])
def test_cancelamento_vai_para_a_prefeitura_mesmo_com_o_canal_desligado_depois(db, pref, monkeypatch, resposta, final):
    _cenario(db)
    j = _envia(db)
    d = db.get(FiscalDocument, j.document_id)
    monkeypatch.setattr(get_settings(), "prefeitura_cg_homologacao_habilitada", False)
    if resposta:
        pref.antes["POST eventos"] = resposta
    ev = FiscalEvent(tenant_id=d.tenant_id, document_id=d.id, tipo="cancelamento", codigo_evento="101101",
                     codigo_motivo="9", motivo="Erro na emissão da nota")
    db.add(ev)
    db.commit()
    emission.processar_evento(db, agora=utcnow())
    db.refresh(d)
    assert d.status == final and pref.chamadas[-1] == ("POST", f"/nfse/{d.chave_acesso}/eventos")
    assert ev.status == {"cancelado": "registrado"}.get(final) or (resposta and ev.status in ("resultado_incerto", "rejeitado"))

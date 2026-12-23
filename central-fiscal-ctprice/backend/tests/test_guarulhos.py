"""Canal da prefeitura de Guarulhos (GissOnline, ABRASF 2.04) — dados FICTÍCIOS, sem rede."""
from __future__ import annotations

import datetime as dt
import html
import re
from decimal import Decimal
from pathlib import Path

import pytest
import requests
from lxml import etree
from sqlalchemy import select, update

from app.config import get_settings
from app.fiscal import dsig
from app.models import EmissionJob, FiscalDocument, FiscalEvent, utcnow
from app.services import dps, emission, guarulhos, storage
from app.services.certs import material_simulacao
from app.services.sefin import FalhaTransitoria, gz64

from .conftest import criar_cenario
from .test_emissao import AGORA
from .test_prefeitura_cg import IBS, R, _consulta
from .test_recusa_municipio import _regime

XSD = Path(__file__).resolve().parents[2] / "xsd" / "referencia"
CNPJ = "11222333000181"
PIS = {"piscofins": {"CST": "01", "vBCPisCofins": "1500.00", "pAliqPis": "0.65", "pAliqCofins": "3.00", "vPis": "9.75",
                     "vCofins": "45.00", "tpRetPisCofins": "0"}}


def _soap(op, corpo):
    env = (f'<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><ns2:{op}Response '
           f'xmlns:ns2="{guarulhos.WS}"><outputXML>{html.escape(corpo)}</outputXML></ns2:{op}Response></soap:Body></soap:Envelope>')
    r = R(200)
    r.content, r.text = env.encode(), env
    return r


def _http(status, texto="<html/>"):
    r = R(status)
    r.content, r.text = texto.encode(), texto
    return r


def _erro(op, cod, msg="ruim"):
    return _soap(op, f'<r xmlns:n="{guarulhos.T}"><ListaMensagemRetorno><n:MensagemRetorno><n:Codigo>{cod}</n:Codigo>'
                     f"<n:Mensagem>{msg}</n:Mensagem></n:MensagemRetorno></ListaMensagemRetorno></r>")


class Giss:
    """Imita o web service da cidade e o Sistema Nacional, com o formato visto em produção."""

    def __init__(self):
        self.notas, self.ops, self.antes, self.nacional, self.canceladas = {}, [], {}, True, set()

    def __call__(self, cli, metodo, url, **kw):
        if metodo == "GET":
            return self._nacional(url)
        op = kw["headers"]["SOAPAction"].rsplit("/", 1)[1]
        self.ops.append(op)
        corpo = etree.fromstring(kw["data"])
        assert "<versaoDados>2.00<" in corpo.findtext(".//nfseCabecMsg")
        m = etree.fromstring(corpo.findtext(".//nfseDadosMsg"))
        assert guarulhos.validar_xsd(m) == []
        dsig.verificar(m)  # tudo vai assinado, consulta também
        forcar = self.antes.pop(op, None)
        if forcar is not None and not callable(forcar):
            return forcar
        g = lambda t: m.findtext(f".//{{{guarulhos.T}}}{t}")  # noqa: E731
        if op == "GerarNfse":
            rps = m.find(f".//{{{guarulhos.T}}}IdentificacaoRps")
            k = (rps.findtext("{*}Serie"), rps.findtext("{*}Numero"))
            if k in self.notas:
                return _erro(op, "E10", "RPS já informado.")
            self.notas[k] = (len(self.notas) + 25, m)
            if forcar:
                forcar()
            return _soap(op, f"<r><ListaNfse>{self._comp(k)}</ListaNfse></r>")
        if op == "ConsultarNfsePorRps":
            k = (g("Serie"), g("Numero"))
            return _soap(op, f"<r>{self._comp(k)}</r>") if k in self.notas else _erro(op, "V999", "E89")
        if op == "CancelarNfse":
            self.canceladas.add(int(g("Numero")))
            return _soap(op, "<r><RetCancelamento/></r>")
        n = int(next(m.iter("{*}NumeroNfseInicial")).text)
        k = next((k for k, v in self.notas.items() if v[0] == n), None)
        return _soap(op, f"<r><ListaNfse>{self._comp(k)}</ListaNfse></r>")

    def _comp(self, k):
        n, m = self.notas[k]
        decl = etree.tostring(m.find("{*}Rps/{*}InfDeclaracaoPrestacaoServico"), encoding="unicode")
        canc = "<n:NfseCancelamento/>" if n in self.canceladas else ""
        return (f'<CompNfse xmlns:n="{guarulhos.T}"><n:Nfse versao="2.00"><n:InfNfse><n:Numero>{n}</n:Numero>'
                f"<n:CodigoVerificacao>ABC123XYZ</n:CodigoVerificacao><n:DeclaracaoPrestacaoServico>{decl}"
                f"</n:DeclaracaoPrestacaoServico></n:InfNfse></n:Nfse>{canc}<n:SerieDPS>10000</n:SerieDPS></CompNfse>")

    def chave(self, n):
        return f"351880012{CNPJ}{n:013d}2612{n:010d}"

    def _nacional(self, url):
        cauda = url.rsplit("/", 1)[1]
        for n, m in self.notas.values():
            if self.nacional and cauda == dps.id_dps("3518800", "CNPJ", CNPJ, "10000", n):
                return R(200, {"chaveAcesso": self.chave(n)})
            if cauda == self.chave(n):
                valor = next(m.iter("{*}ValorServicos")).text
                xml = (f'<NFSe xmlns="{dps.NS}"><infNFSe Id="NFS{cauda}"><nNFSe>{n}</nNFSe><emit><CNPJ>{CNPJ}</CNPJ></emit><DPS>'
                       f"<infDPS><toma><CPF>01234567890</CPF></toma><valores><vServPrest><vServ>{valor}</vServ></vServPrest>"
                       "</valores></infDPS></DPS></infNFSe></NFSe>")
                return R(200, {"nfseXmlGZipB64": gz64(xml.encode())})
        return R(404, {})


@pytest.fixture
def giss(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "guarulhos_homologacao_habilitada", True)
    monkeypatch.setattr(s, "guarulhos_xsd_dir", XSD / "nfse-guarulhos")
    monkeypatch.setattr(s, "nfse_homologacao_habilitada", True)
    monkeypatch.setattr(s, "xsd_dir_nfse_homologacao", XSD / "nfse-producao")
    monkeypatch.setattr(emission, "material_certificado", lambda *a: material_simulacao(storage.root()))
    g = Giss()
    monkeypatch.setattr(guarulhos.GuarulhosHttp, "_req", lambda self, *a, **k: g(self, *a, **k))
    return g


def _cenario(db, issuer=None, **serv):
    cen = _regime(db, criar_cenario(db, "Empresa A", CNPJ), municipio="3518800")
    i, sv = cen["issuer"], cen["service"]
    i.ambiente, i.emissao_api_confirmada, i.inscricao_municipal = "homologacao", True, "123.456"
    sv.codigo_trib_nacional, sv.codigo_trib_municipal, sv.nbs = "160201", "025", "105011210"
    sv.codigo_servico_prefeitura = "493020101"
    sv.municipio_incidencia_ibge, sv.aliquota_iss, sv.ibs_cbs, sv.retencoes = None, Decimal("5"), IBS, PIS
    for k, v in (issuer or {}).items():
        setattr(i, k, v)
    for k, v in serv.items():
        setattr(sv, k, v)
    db.commit()
    emission.agendar(db, AGORA)
    return cen


def _envia(db, quando=AGORA):
    return emission.processar_um(db, agora=quando)


def _doc(db, j):
    return db.get(FiscalDocument, j.document_id)


def test_emite_no_formato_da_cidade_e_traz_a_chave_nacional(db, giss):
    _cenario(db)
    j = _envia(db)
    assert j.status == "autorizado", j.status_motivo
    d = _doc(db, j)
    assert (d.serie, d.numero_nfse, d.chave_acesso, giss.ops) == ("20001", "25", giss.chave(25), ["GerarNfse"])
    assert j.status_motivo is None and b"<nNFSe>25<" in storage.read(d.xml_nfse_path)
    x = etree.fromstring(storage.read(d.xml_dps_path))
    g = lambda t: next(x.iter("{*}" + t)).text  # noqa: E731
    assert [g(t) for t in ("Aliquota", "ValorIss", "ItemListaServico", "CodigoTributacaoMunicipio", "CodigoNbs", "vPis",
                           "OptanteSimplesNacional", "IssRetido", "pTotTribFed", "InscricaoMunicipal")] == [
        "0.0500", "75.00", "16.02", "493020101", "105011210", "9.75", "2", "2", "3.65", "123456"]
    zerados = ("ValorDeducoes", "ValorInss", "ValorIr", "ValorCsll", "DescontoIncondicionado", "DescontoCondicionado")
    assert {g(t) for t in zerados} == {"0.00"} and g("CodigoPais") == "0076"
    assert "ABC123XYZ" in str(d.ultima_resposta) and d.ultima_resposta["canal"] == "guarulhos"


@pytest.mark.parametrize("ano,base", [(2026, "1370.25"), (2027, "1425.00")])
def test_base_do_ibs_deixa_de_descontar_pis_e_cofins_em_2027(db, giss, ano, base):
    cen = _cenario(db)
    sn = emission.montar_snapshot(cen["issuer"], cen["customer"], cen["service"], Decimal("1500"), dt.date(ano, 1, 1),
                                  dt.date(ano, 1, 10), None)
    x, _ = guarulhos.montar_rps(sn, serie="1", numero=1, emissao=dt.date(ano, 1, 10))
    assert next(x.iter("{*}vBC")).text == base


def test_chave_nacional_que_demora_chega_depois(db, giss):
    giss.nacional = False
    _cenario(db)
    j = _envia(db)
    d = _doc(db, j)
    assert (j.status, d.numero_nfse, d.chave_acesso, d.xml_nfse_path) == ("autorizado", "25", None, None)
    assert "nº 25" in j.status_motivo
    depois = utcnow() + dt.timedelta(minutes=11)
    assert emission.buscar_xml_pendente(db, agora=depois) == 0 and _doc(db, j).chave_acesso is None
    giss.nacional = True
    assert emission.buscar_xml_pendente(db, agora=depois + dt.timedelta(minutes=11)) == 1
    db.refresh(j)
    d = _doc(db, j)
    assert d.chave_acesso == giss.chave(25) and d.xml_nfse_path and j.status_motivo is None
    assert giss.ops == ["GerarNfse"]


def test_xml_nacional_de_outra_nota_nao_e_aceito(db, giss):
    giss.nacional = False
    _cenario(db)
    d = _doc(db, _envia(db))
    giss.nacional = True
    c = emission._cliente(db, d, material_simulacao(storage.root()), None)
    assert c.nota_nacional("25", Decimal("1500.00"), "01234567890")[0] == giss.chave(25)
    assert c.nota_nacional("25", Decimal("1500.01"), "01234567890") == (None, None)
    assert c.nota_nacional("25", Decimal("1500.00"), "99999999999") == (None, None)


def test_desligado_ou_fora_do_piloto_nada_muda(monkeypatch):
    s, em = get_settings(), {"cnpj": CNPJ, "municipio_ibge": "3518800", "op_simples_nacional": "1"}
    assert not dps.por_guarulhos(em, "producao") and not dps.por_guarulhos(em, "homologacao")
    monkeypatch.setattr(s, "guarulhos_producao_habilitada", True)
    assert dps.por_guarulhos(em, "producao") and not dps.por_guarulhos(em, "simulado")
    assert not dps.por_guarulhos(em | {"municipio_ibge": "5002704"}, "producao") and not dps.pela_prefeitura(em, "producao")
    monkeypatch.setattr(s, "guarulhos_somente_cnpjs", "11.444.777/0001-61")
    assert not dps.por_guarulhos(em, "producao")


def test_cadastro_incompleto_para_antes_do_envio(db, giss):
    _cenario(db, issuer={"inscricao_municipal": None}, ibs_cbs={}, nbs=None, aliquota_iss=None, codigo_servico_prefeitura=None,
             retencoes={"vRetIRRF": "10.00"}, municipio_incidencia_ibge="3550308")
    assert _envia(db) is None
    j = db.scalar(select(EmissionJob))
    sn = emission.diagnosticar(db, j.snapshot, j, "homologacao")
    texto = " ".join(p["mensagem"] for p in sn)
    assert j.status == "bloqueado" and not giss.ops
    assert all(t in texto for t in ("inscrição municipal", "NBS", "código do serviço", "alíquota", "IBS/CBS", "IRRF",
                                    "prestado em Guarulhos"))


@pytest.mark.parametrize("falha", [requests.ReadTimeout, requests.ConnectionError])
def test_sem_resposta_consulta_e_nunca_reenvia(db, giss, falha):
    def cai():
        raise falha("caiu")
    giss.antes["GerarNfse"] = cai  # a nota sai, mas a resposta se perde
    _cenario(db)
    j = _envia(db)
    assert j.status == "resultado_incerto"
    j = _consulta(db, j)
    assert j.status == "autorizado" and _doc(db, j).numero_nfse == "25"
    assert giss.ops == ["GerarNfse", "ConsultarNfsePorRps"] and len(giss.notas) == 1


def test_conexao_que_nem_abriu_pode_tentar_de_novo(monkeypatch):
    def cai(*a, **k):
        raise requests.ConnectTimeout("sem rota")
    monkeypatch.setattr(guarulhos.GuarulhosHttp, "_req", cai)
    with pytest.raises(FalhaTransitoria):
        guarulhos.GuarulhosHttp("homologacao", b"", b"", prestador={}).enviar_dps(b"<x/>")


@pytest.mark.parametrize("resposta,status,texto", [
    (_erro("GerarNfse", "E361", "Empresa não localizada."), "rejeitado", "E361: Empresa não localizada."),
    (_erro("GerarNfse", "V999", "E172"), "rejeitado", "E172: Assinatura"),
    (_erro("GerarNfse", "A02"), "resultado_incerto", ""), (_erro("GerarNfse", "V999", "falhou"), "resultado_incerto", ""),
    (_erro("GerarNfse", "E10"), "resultado_incerto", ""),
    (_http(500), "resultado_incerto", ""), (_http(200, "<html>"), "resultado_incerto", ""), (_http(403), "resultado_incerto", "")])
def test_so_e_recusada_quando_a_prefeitura_recusa(db, giss, resposta, status, texto):
    giss.antes["GerarNfse"] = resposta
    _cenario(db)
    j = _envia(db)
    assert j.status == status and texto in j.status_motivo


def test_rps_de_outra_nota_fica_bloqueado(db, giss):
    """Outro programa usou a série da Central: a nota encontrada não é esta."""
    _cenario(db)
    j = _envia(db)
    d = _doc(db, j)
    d.chave_acesso, d.numero_nfse, d.status, d.valor_servico = None, None, "resultado_incerto", Decimal("99")
    db.execute(update(EmissionJob).where(EmissionJob.id == j.id).values(status="resultado_incerto"))
    db.commit()
    j = _consulta(db, j)
    assert j.status == "bloqueado" and "outra nota" in j.status_motivo and _doc(db, j).numero_nfse is None


def test_resposta_com_outra_nota_nao_autoriza(db, giss):
    _cenario(db)
    d = _doc(db, _envia(db))
    c = emission._cliente(db, d, material_simulacao(storage.root()), None)
    outro = storage.read(d.xml_dps_path)
    giss.antes["GerarNfse"] = _soap("GerarNfse", "<r>" + re.sub(r"<ValorServicos>[^<]*", "<ValorServicos>1.00",
                                                                giss._comp(("20001", "1"))) + "</r>")
    assert c.enviar_dps(outro).tipo == "incerto"


@pytest.mark.parametrize("motivo,resposta,final", [
    ("1", None, "registrado"), ("9", None, "rejeitado"), ("1", _erro("CancelarNfse", "E388"), "rejeitado"),
    ("1", _http(500), "resultado_incerto"), ("1", _erro("CancelarNfse", "E79"), "resultado_incerto")])
def test_cancelamento_vai_para_a_cidade_mesmo_com_o_canal_desligado_depois(db, giss, monkeypatch, motivo, resposta, final):
    _cenario(db)
    j = _envia(db)
    d = _doc(db, j)
    monkeypatch.setattr(get_settings(), "guarulhos_homologacao_habilitada", False)
    if resposta:
        giss.antes["CancelarNfse"] = resposta
    ev = FiscalEvent(tenant_id=d.tenant_id, document_id=d.id, tipo="cancelamento", codigo_evento="101101", codigo_motivo=motivo,
                     motivo="Erro na emissão da nota")
    db.add(ev)
    db.commit()
    emission.processar_evento(db, agora=utcnow())
    db.refresh(d)
    assert ev.status == final and d.status == ("cancelado" if final == "registrado" else "autorizado")
    assert ("CancelarNfse" in giss.ops) == (motivo != "9") and giss.canceladas == ({25} if final == "registrado" else set())


def test_cancelamento_ja_feito_e_reconhecido(db, giss):
    _cenario(db)
    d = _doc(db, _envia(db))
    c = emission._cliente(db, d, material_simulacao(storage.root()), None)
    assert c.consultar_evento(d.chave_acesso, "101101") is None
    giss.canceladas.add(25)
    assert b"NfseCancelamento" in c.consultar_evento(d.chave_acesso, "101101")

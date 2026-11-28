"""CT-e 57 / CT-e OS 67 / MDF-e 58 (MS) — ambiente simulado, sem rede. Dados FICTÍCIOS."""
from __future__ import annotations

import copy
import datetime as dt

import pytest
from lxml import etree

from app.fiscal import chave as chv
from app.fiscal import dfe, dsig
from app.fiscal.adapters.base import BloqueioFiscal
from app.fiscal.transporte import xml as tx
from app.fiscal.transporte.sefaz import SimuladorTransporte
from app.models_fiscal import DfeEvent
from app.services import storage
from app.services.certs import material_simulacao

from .fiscal_fixtures import cenario_fiscal
from .test_xsd_referencia import REF, assert_valido

CTE = f"{{{tx.NS_CTE}}}"
MDFE = f"{{{tx.NS_MDFE}}}"
ref = pytest.mark.skipif(not REF.is_dir(), reason="xsd/referencia ausente")

END_SP = dict(logradouro="RUA FICTICIA B", numero="2", bairro="BAIRRO", municipio_ibge="3550308",
              municipio_nome="SAO PAULO", uf="SP", cep="01001000")
END_MS = END_SP | dict(municipio_ibge="5002704", municipio_nome="CAMPO GRANDE", uf="MS", cep="79002000")
NFE_FICTICIA = chv.montar("MS", dt.date(2026, 11, 1), "98765432000198", "55", "1", 10, "1", "12345678")

CTE_DADOS = dict(
    cfop="6353", toma="0",
    mun_ini=dict(cod="5002704", nome="CAMPO GRANDE", uf="MS"), mun_fim=dict(cod="3550308", nome="SAO PAULO", uf="SP"),
    remetente=dict(documento="98765432000198", ie="281234567", nome="REMETENTE FICTICIO", endereco=END_MS),
    destinatario=dict(documento="01234567890", nome="DESTINATARIO FICTICIO", endereco=END_SP),
    valor_prestacao="500.00", icms=dict(cst="00", base="500.00", aliquota="12"),
    carga=dict(valor="10000.00", produto="SOJA EM GRAOS", quantidades=[dict(unid="01", tipo="PESO BRUTO", qtd="1000")]),
    nfes=[NFE_FICTICIA], rntrc="12345678")
CTEOS_DADOS = dict(
    cfop="5357", mun_ini=CTE_DADOS["mun_ini"], mun_fim=CTE_DADOS["mun_ini"], tomador=CTE_DADOS["remetente"],
    valor_prestacao="300.00", icms=dict(cst="SN"), descricao_servico="FRETAMENTO FICTICIO", placa="ABC1D23",
    rntrc="12345678", taf="123456789012")


def mdfe_dados(ctes):
    return dict(
        tp_emit="1", uf_ini="MS", uf_fim="SP", mun_carrega=[dict(cod="5002704", nome="CAMPO GRANDE")], percurso=["PR"],
        descarga=[dict(cod="3550308", nome="SAO PAULO", ctes=ctes)],
        veiculo=dict(placa="ABC1D23", tara="8000", cap_kg="20000", tp_rod="02", tp_car="02", uf="MS"),
        condutores=[dict(nome="CONDUTOR FICTICIO", cpf="01234567890")], rntrc="12345678",
        carga=dict(valor="10000.00", unid="01", qtd="1000"),
        produto_predominante=dict(tipo_carga="05", descricao="SOJA EM GRAOS", ncm="12019000"))


def fab(falha=None):
    return lambda db, doc, amb, mat: SimuladorTransporte(db, doc if isinstance(doc, str) else doc.modelo, falha=falha)


@pytest.fixture
def fx(db):
    return cenario_fiscal(db, nome="Transportadora")


def emitir(db, fx, modelo, dados, falha=None, info=None):
    d = dfe.criar_documento(db, fx["tenant"].id, None, {"issuer_id": fx["issuer"].id, "modelo": modelo,
                                                        "transporte": copy.deepcopy(dados), "info_adicional": info})
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    db.commit()
    return dfe.processar_um(db, fab(falha))


def xml_de(doc, proc=False):
    return etree.fromstring(storage.read(doc.xml_proc_path if proc else doc.xml_path))


# ------------------------------------------------------------------ autorização
@ref
def test_cte_autorizado_e_valido_no_xsd(db, fx):
    doc = emitir(db, fx, "57", CTE_DADOS)
    assert doc.status == "autorizado" and doc.cstat == "100" and doc.protocolo
    assert doc.chave[20:22] == "57" and chv.valida(doc.chave) and doc.numero == 1
    assert doc.xml_path.endswith("-cte.xml") and doc.xml_proc_path.endswith("-procCTe.xml")
    x = xml_de(doc)
    dsig.verificar(x, material_simulacao(storage.root()).cert_pem)
    assert x.find(f"{CTE}infCte").get("Id") == f"CTe{doc.chave}"
    assert x.findtext(f".//{CTE}vTPrest") == "500.00"
    assert doc.qr_code.startswith("http://www.dfe.ms.gov.br/cte/qrcode?chCTe=" + doc.chave)
    assert_valido(x, "cte/cte_v4.00.xsd")
    assert_valido(x.find(f".//{CTE}rodo"), "cte/cteModalRodoviario_v4.00.xsd")
    assert_valido(xml_de(doc, proc=True), "cte/procCTe_v4.00.xsd")


@ref
def test_cteos_autorizado_e_valido_no_xsd(db, fx):
    doc = emitir(db, fx, "67", CTEOS_DADOS)
    assert doc.status == "autorizado" and doc.chave[20:22] == "67"
    x = xml_de(doc)
    assert etree.QName(x).localname == "CTeOS"
    assert_valido(x, "cte/cteOS_v4.00.xsd")
    assert_valido(x.find(f".//{CTE}rodoOS"), "cte/cteModalRodoviarioOS_v4.00.xsd")
    assert_valido(xml_de(doc, proc=True), "cte/procCTeOS_v4.00.xsd")


@ref
def test_mdfe_autorizado_e_valido_no_xsd(db, fx):
    cte = emitir(db, fx, "57", CTE_DADOS)
    doc = emitir(db, fx, "58", mdfe_dados([cte.chave]))
    assert doc.status == "autorizado" and doc.chave[20:22] == "58"
    x = xml_de(doc)
    assert x.find(f"{MDFE}infMDFe").get("Id") == f"MDFe{doc.chave}"
    assert x.findtext(f".//{MDFE}chCTe") == cte.chave
    assert doc.qr_code.startswith("https://dfe-portal.svrs.rs.gov.br/mdfe/qrCode?chMDFe=")
    assert_valido(x, "mdfe/mdfe_v3.00.xsd")
    assert_valido(x.find(f".//{MDFE}rodo"), "mdfe/mdfeModalRodoviario_v3.00.xsd")
    assert_valido(xml_de(doc, proc=True), "mdfe/procMDFe_v3.00.xsd")


def test_numeracao_separada_por_modelo(db, fx):
    a = emitir(db, fx, "57", CTE_DADOS)
    b = emitir(db, fx, "57", CTE_DADOS)
    c = emitir(db, fx, "67", CTEOS_DADOS)
    assert (a.numero, b.numero, c.numero) == (1, 2, 1)
    assert len({a.chave, b.chave, c.chave}) == 3


# ------------------------------------------------------------------ validação de negócio
def test_dados_incompletos_bloqueiam_antes_de_numerar(db, fx):
    ruim = copy.deepcopy(CTE_DADOS)
    del ruim["cfop"]
    ruim["remetente"]["documento"] = "123"
    with pytest.raises(BloqueioFiscal, match="CFOP"):
        dfe.criar_documento(db, fx["tenant"].id, None, {"issuer_id": fx["issuer"].id, "modelo": "57", "transporte": ruim})
    with pytest.raises(BloqueioFiscal):
        dfe.criar_documento(db, fx["tenant"].id, None, {"issuer_id": fx["issuer"].id, "modelo": "58", "transporte": {}})


# ------------------------------------------------------------------ falhas do autorizador
def test_rejeicao_nao_reenvia(db, fx):
    doc = emitir(db, fx, "57", CTE_DADOS, info="[SIMULAR:REJEITAR]")
    assert doc.status == "rejeitado" and doc.cstat == "999"
    assert dfe.processar_um(db, fab()) is None


def test_timeout_consulta_pela_chave_sem_duplicar(db, fx):
    doc = emitir(db, fx, "58", mdfe_dados([]) | {"descarga": [dict(cod="3550308", nome="SAO PAULO",
                                                                      nfes=[NFE_FICTICIA])]},
                 info="[SIMULAR:TIMEOUT_APOS_AUTORIZAR]")
    assert doc.status == "resultado_incerto"
    sha = doc.xml_sha256
    doc.next_attempt_at = None
    db.commit()
    doc = dfe.resolver_incerto_um(db, fab())
    assert doc.status == "autorizado" and doc.xml_sha256 == sha and doc.xml_proc_path


def test_indisponivel_volta_para_fila_com_mesmo_xml(db, fx):
    doc = emitir(db, fx, "57", CTE_DADOS, info="[SIMULAR:INDISPONIVEL]")
    assert doc.status == "pendente" and doc.xml_path and doc.transmitido_em is None


# ------------------------------------------------------------------ eventos
@ref
def test_cancelamento_cte(db, fx):
    doc = emitir(db, fx, "57", CTE_DADOS)
    with pytest.raises(BloqueioFiscal, match="15 a 255"):
        dfe.solicitar_evento(db, doc, "110111", {"justificativa": "curta"}, None)
    with pytest.raises(BloqueioFiscal):
        dfe.solicitar_evento(db, doc, "110110", {"correcao": "x" * 20}, None)  # CC-e de CT-e não implementada
    dfe.solicitar_evento(db, doc, "110111", {"justificativa": "Erro na emissao do documento ficticio"}, None)
    db.commit()
    ev = dfe.processar_evento_um(db, fab())
    assert ev.status == "registrado" and ev.cstat == "135"
    db.refresh(doc)
    assert doc.status == "cancelado"
    x = etree.fromstring(storage.read(ev.xml_path))
    assert_valido(x, "cte/eventoCTe_v4.00.xsd")
    assert_valido(x.find(f".//{CTE}detEvento")[0], "cte/evCancCTe_v4.00.xsd")
    assert_valido(storage.read(ev.xml_ret_path), "cte/retEventoCTe_v4.00.xsd")


@ref
def test_mdfe_inclusao_condutor_e_encerramento(db, fx):
    doc = emitir(db, fx, "58", mdfe_dados([emitir(db, fx, "57", CTE_DADOS).chave]))
    with pytest.raises(BloqueioFiscal, match="CPF"):
        dfe.solicitar_evento(db, doc, "110114", {"nome": "X", "cpf": "1"}, None)
    dfe.solicitar_evento(db, doc, "110114", {"nome": "SEGUNDO CONDUTOR FICTICIO", "cpf": "123.456.789-09"}, None)
    db.commit()
    ev = dfe.processar_evento_um(db, fab())
    assert ev.status == "registrado"
    assert_valido(etree.fromstring(storage.read(ev.xml_path)), "mdfe/eventoMDFe_v3.00.xsd")

    with pytest.raises(BloqueioFiscal, match="UF e município"):
        dfe.solicitar_evento(db, doc, "110112", {"uf": "SP"}, None)
    dfe.solicitar_evento(db, doc, "110112", {"uf": "SP", "municipio_ibge": "3550308", "data": "2026-11-29"}, None)
    db.commit()
    ev = dfe.processar_evento_um(db, fab())
    assert ev.status == "registrado"
    db.refresh(doc)
    assert doc.status == "encerrado" and doc.encerrado_em
    x = etree.fromstring(storage.read(ev.xml_path))
    assert_valido(x.find(f".//{MDFE}detEvento")[0], "mdfe/evEncMDFe_v3.00.xsd")
    assert_valido(storage.read(ev.xml_ret_path), "mdfe/retEventoMDFe_v3.00.xsd")
    with pytest.raises(BloqueioFiscal, match="autorizado"):
        dfe.solicitar_evento(db, doc, "110111", {"justificativa": "Cancelar depois de encerrado nao pode"}, None)


def test_evento_nao_previsto_para_o_modelo_bloqueado(db, fx):
    doc = emitir(db, fx, "57", CTE_DADOS)
    with pytest.raises(BloqueioFiscal):
        dfe.solicitar_evento(db, doc, "110112", {"uf": "SP", "municipio_ibge": "3550308"}, None)
    assert db.query(DfeEvent).count() == 0


def test_inutilizacao_nao_existe_para_transporte(db, fx):
    for m in ("57", "67", "58"):
        with pytest.raises(BloqueioFiscal, match="inutilizar"):
            dfe.solicitar_inutilizacao(db, fx["tenant"].id, fx["issuer"], m, "1", 1, 2,
                                       "Justificativa de teste ficticia", None)


# ------------------------------------------------------------------ travas
def test_homologacao_transporte_segue_as_travas(db, fx, monkeypatch):
    fx["issuer"].ambiente = "homologacao"
    db.commit()
    d = dfe.criar_documento(db, fx["tenant"].id, None, {"issuer_id": fx["issuer"].id, "modelo": "57",
                                                        "transporte": copy.deepcopy(CTE_DADOS)})
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    db.commit()
    doc = dfe.processar_um(db, fab())
    assert doc.status == "bloqueado" and "Credenciamento" in doc.status_motivo and doc.numero is None


def test_api_transporte(client, db):
    """Criação via API, download do XML com o nome correto; DACTE ainda bloqueado."""
    from .conftest import criar_usuario, login
    fx = cenario_fiscal(db, nome="Transportadora API")
    criar_usuario(db, fx["tenant"].id)
    h = login(client, tenant_id=fx["tenant"].id)
    corpo = {"issuer_id": str(fx["issuer"].id), "modelo": "57", "transporte": CTE_DADOS}
    assert client.post("/api/transporte", headers=h, json=corpo | {"modelo": "55"}).status_code == 422
    r = client.post("/api/transporte", headers=h, json=corpo)
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    assert r.json()["dados_transporte"]["cfop"] == "6353"
    assert client.post(f"/api/dfe/{did}/enviar-aprovacao", headers=h).json()["status"] == "aguardando_aprovacao"
    assert client.post(f"/api/dfe/{did}/aprovar", headers=h).json()["status"] == "pendente"
    db.expire_all()
    assert dfe.processar_um(db, fab()).status == "autorizado"
    r = client.get(f"/api/dfe/{did}/arquivo/proc", headers=h)
    assert r.status_code == 200 and "-procCTe.xml" in r.headers["content-disposition"]
    assert client.get(f"/api/dfe/{did}/arquivo/danfe", headers=h).status_code == 422

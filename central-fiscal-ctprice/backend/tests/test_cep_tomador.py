"""CEP do tomador conferido no ViaCEP antes do envio da NFS-e — dados FICTÍCIOS, sem acesso à rede."""
from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, Customer, EmissionJob, FiscalDocument, utcnow
from app.services import cep_tomador, cnpj_publico, emission

from .conftest import criar_cenario
from .test_emissao import AGORA, fabrica

IBGE = "5099999"


class Resp:
    def __init__(self, dados, status=200):
        self.dados, self.status_code = dados, status

    def json(self):
        return self.dados


def _rua(cep="79993-307", logradouro="Rua das Acacias", bairro="Vila Modelo", ibge=IBGE, complemento=""):
    return {"cep": cep, "logradouro": logradouro, "bairro": bairro, "ibge": ibge, "complemento": complemento,
            "localidade": "Cidade Teste", "uf": "MS"}


@pytest.fixture
def web(monkeypatch):
    """ViaCEP falso: `ceps` responde por CEP (ausente = não existe) e `ruas` a busca por endereço."""
    est = {"ceps": {}, "ruas": [_rua()], "fora": False, "urls": []}

    def get(url, timeout):
        est["urls"].append(url)
        if est["fora"]:
            raise TimeoutError("sem rede")
        p = url.split("/ws/")[1].split("/")
        return Resp(est["ceps"].get(p[0], {"erro": "true"}) if len(p) == 3 else est["ruas"])

    cnpj_publico.limpar_cache()
    monkeypatch.setattr(cnpj_publico, "_http_get", get)
    monkeypatch.setattr(cep_tomador, "_fora_do_ar_ate", 0.0)
    monkeypatch.setattr(cep_tomador, "deve_conferir", lambda amb: True)
    yield est
    cnpj_publico.limpar_cache()


@pytest.fixture
def cust(db):
    c = criar_cenario(db, "Empresa A", "11222333000181")["customer"]
    c.cep, c.logradouro, c.bairro, c.municipio_ibge, c.municipio_nome = ("79990000", "R. DAS ACACIAS", "VILA MODELO",
                                                                         IBGE, "CIDADE TESTE")
    db.commit()
    return c


def _envia(db, agora=AGORA):
    return emission.processar_um(db, fabrica(), agora=agora)


def _docs(db):
    return db.scalar(select(func.count()).select_from(FiscalDocument))


def test_corrige_quando_ha_um_unico_cep_e_a_nota_sai(db, cust, web):
    emission.agendar(db, agora=AGORA)
    j = _envia(db)
    assert j.status == "autorizado" and j.snapshot["customer"]["cep"] == "79993307"
    db.refresh(cust)
    assert cust.cep == "79993307"
    a = db.scalar(select(AuditLog).where(AuditLog.acao == "tomador.cep_corrigido"))
    assert (a.detalhes["antes"], a.detalhes["depois"]) == ("79990000", "79993307")
    doc = db.get(FiscalDocument, j.document_id)
    assert b"79993307" in emission.storage.read(doc.xml_dps_path)


def test_cep_certo_nao_muda_nem_busca_a_rua(db, cust, web):
    web["ceps"]["79990000"] = _rua("79990-000", "", "")
    assert cep_tomador.conferir(db, cust) == (None, None)
    assert cust.cep == "79990000" and len(web["urls"]) == 1


def test_cep_de_outro_municipio_e_corrigido(db, cust, web):
    web["ceps"]["79990000"] = _rua("79990-000", ibge="5002704")
    assert cep_tomador.conferir(db, cust) == ("79993307", None)


@pytest.mark.parametrize("ruas", [
    [], {"erro": True}, [_rua(), _rua("79993-308")], [_rua(bairro="Centro")], [_rua(logradouro="Rua das Acacias Velha")],
    [_rua(ibge="5002704")], [_rua(complemento="até 500 - lado par")],
])
def test_em_duvida_nao_altera_e_avisa(db, cust, web, ruas):
    web["ruas"] = ruas
    novo, aviso = cep_tomador.conferir(db, cust)
    assert novo is None and "79990-000" in aviso and "não existe" in aviso and cust.cep == "79990000"


def test_em_duvida_a_nota_para_uma_vez_e_depois_segue(db, cust, web):
    web["ruas"] = []
    emission.agendar(db, agora=AGORA)
    j = _envia(db)
    assert j.status == "bloqueado" and "Cadastros › Tomadores" in j.status_motivo and _docs(db) == 0
    emission.reprocessar(db, j)
    assert j.status == "aguardando_aprovacao"
    emission.aprovar(db, j, None, "admin")
    db.commit()
    assert _envia(db, max(utcnow(), AGORA) + dt.timedelta(seconds=5)).status == "autorizado"


def test_corrigido_a_mao_a_nota_segue_com_o_cep_novo(db, cust, web):
    web["ruas"] = []
    emission.agendar(db, agora=AGORA)
    j = _envia(db)
    cust.cep = "79993307"
    web["ceps"]["79993307"] = _rua()
    emission.reprocessar(db, j)
    emission.aprovar(db, j, None, "admin")
    db.commit()
    j = _envia(db, max(utcnow(), AGORA) + dt.timedelta(seconds=5))
    assert j.status == "autorizado" and j.snapshot["customer"]["cep"] == "79993307"


def test_viacep_fora_do_ar_nao_segura_e_nao_insiste(db, cust, web):
    web["fora"] = True
    emission.agendar(db, agora=AGORA)
    assert _envia(db).status == "autorizado" and len(web["urls"]) == 1
    assert cep_tomador.conferir(db, cust) == (None, None) and len(web["urls"]) == 1
    assert db.get(Customer, cust.id).cep == "79990000"


def test_exterior_e_ambiente_simulado_nao_consultam(db, cust, web, monkeypatch):
    cust.tipo_documento = "EXTERIOR"
    assert cep_tomador.conferir(db, cust) == (None, None)
    db.rollback()
    monkeypatch.undo()
    assert not cep_tomador.deve_conferir("simulado") and cep_tomador.deve_conferir("producao")
    assert web["urls"] == [] and db.scalar(select(func.count()).select_from(EmissionJob)) == 0

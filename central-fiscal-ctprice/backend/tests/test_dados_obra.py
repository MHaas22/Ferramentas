"""Grupo obra da DPS (E0370/E0372): cadastro no perfil de serviço, bloqueio local e XML."""
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.api.cadastros import ObraIn, ServiceIn
from app.fiscal import regras_dps as r
from app.models import FiscalDocument
from app.services import dps, emission, storage

from .test_emissao import AGORA, fabrica
from .test_xsd_referencia import assert_valido

CNO = "12.345.67890/12"


def _servico(sv, codigo, obra):
    sv.codigo_trib_nacional, sv.codigo_trib_municipal, sv.nbs = codigo, None, None
    sv.obra = obra


@pytest.mark.parametrize("obra,trecho", [
    ({"cObra": CNO}, "<obra><cObra>12.345.67890/12</cObra></obra>"),
    ({"cCIB": "A1B2C3D4", "inscImobFisc": "99"}, "<obra><inscImobFisc>99</inscImobFisc><cCIB>A1B2C3D4</cCIB></obra>"),
])
def test_nota_de_obra_leva_o_grupo_e_valida_no_xsd(db, cenario, obra, trecho):
    _servico(cenario["service"], "070501", obra)
    db.commit()
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    assert job.status == "autorizado", job.status_motivo
    xml = storage.read(db.get(FiscalDocument, job.document_id).xml_dps_path)
    assert trecho.encode() in xml
    assert_valido(xml, "nfse/DPS_v1.01.xsd")


def test_sem_os_dados_da_obra_nada_e_transmitido(db, cenario):
    _servico(cenario["service"], "070501", {})
    db.commit()
    emission.agendar(db, AGORA)
    job = emission.processar_um(db, fabrica(), agora=AGORA)
    assert job is None or (job.status != "autorizado" and "E0370" in (job.status_motivo or ""))
    assert db.query(FiscalDocument).filter(FiscalDocument.status == "autorizado").count() == 0


def test_regra_por_codigo():
    v = lambda c, o=None: [m[:5] for m in r.verificar_obra({"codigo_trib_nacional": c, "obra": o})]
    assert v("070501") == ["E0370"] and v("141404", {}) == ["E0370"]
    assert v("070501", {"cObra": CNO}) == []
    assert v("160201") == [] and v("160201", {"cObra": CNO}) == ["E0372"]
    assert v("990101", {"cObra": CNO}) == []


def test_guarulhos_nao_exige_o_grupo():
    sn = {"service": {"codigo_trib_nacional": "070501"}}
    assert any("E0370" in e for e in dps.validar_snapshot(sn))
    assert not any("E0370" in e for e in dps.validar_snapshot(sn, guarulhos=True))


def test_cadastro_guarda_so_o_preenchido():
    base = dict(issuer_id="00000000-0000-0000-0000-000000000001", nome="Obra", descricao="Reforma", valor=Decimal(1))
    assert ServiceIn(**base, obra={"cObra": f" {CNO} ", "cCIB": None}).model_dump()["obra"] == {"cObra": CNO}
    assert ServiceIn(**base).model_dump()["obra"] == {}


@pytest.mark.parametrize("obra", [{"cObra": CNO, "cCIB": "A1B2C3D4"}, {"inscImobFisc": "99"}, {"cCIB": "123"}, {"x": "1"}])
def test_cadastro_recusa_obra_incoerente(obra):
    with pytest.raises(ValidationError):
        ObraIn(**obra)

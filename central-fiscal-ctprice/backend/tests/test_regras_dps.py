"""Pré-validação das regras do Anexo I (v1.01, 09/02/2026) que dependem do regime e das partes."""
import pytest

from app.fiscal import regras_dps as r

CNPJ_OK = "11222333000181"


def _sn(op="3", reg_ap="1", reg_esp="0", retido=False, aliq=None, trib="1", toma=None, ret=None, ctn="171901"):
    return {"issuer": {"cnpj": CNPJ_OK, "op_simples_nacional": op, "reg_ap_trib_sn": reg_ap, "reg_especial_trib": reg_esp,
                       "email": "fiscal@exemplo.com.br"},
            "customer": toma or {"tipo_documento": "CNPJ", "documento": CNPJ_OK, "razao_social": "Cliente",
                                 "municipio_ibge": "5002704", "cep": "79000000", "logradouro": "Rua A"},
            "service": {"iss_retido": retido, "aliquota_iss": aliq, "trib_issqn": trib, "retencoes": ret or {},
                        "codigo_trib_nacional": ctn}}


def _codigos(sn, **kw):
    return {m.split(":")[0] for m in r.verificar(sn, **kw)}


def test_cadastro_coerente_passa():
    assert r.verificar(_sn()) == []
    assert r.verificar(_sn(op="2", reg_ap=None)) == []


def test_mei():
    assert {"E0583", "E0174", "E0676"} <= _codigos(_sn(op="2", reg_ap=None, reg_esp="1", retido=True,
                                                       ret={"vRetIRRF": "10.00"}))


def test_me_epp():
    assert "E0175" in _codigos(_sn(reg_esp="3"))
    assert "E0621/E0628/E0640/E0619" in _codigos(_sn(retido=True, aliq=None))
    assert r.verificar(_sn(retido=True, aliq="2.00")) == []


def test_nao_optante_nao_e_mais_bloqueado_pelas_regras():
    # o pTotTrib por esfera (E0713) agora é enviado; a falta dele é conferida em dps.validar_snapshot
    assert "E0713" not in _codigos(_sn(op="1", reg_ap=None))


@pytest.mark.parametrize("em,sv,ok", [
    ({"op_simples_nacional": "2"}, {"iss_retido": True}, False),                       # E0600
    ({"op_simples_nacional": "3", "reg_ap_trib_sn": "1"}, {"iss_retido": False}, False),  # E0625/E0631
    ({"op_simples_nacional": "3", "reg_ap_trib_sn": "1"}, {"iss_retido": True}, True),
    ({"op_simples_nacional": "3", "reg_ap_trib_sn": "2"}, {}, False),                    # E0635 (convênio ativo)
    ({"op_simples_nacional": "1"}, {}, False),                                           # E0617
    ({"op_simples_nacional": "3", "reg_ap_trib_sn": "1"}, {"iss_retido": True, "trib_issqn": "2"}, False),  # E0602
])
def test_aliquota_so_vai_na_dps_onde_o_anexo_permite(em, sv, ok):
    assert r.aliquota_permitida(em, sv) is ok


def test_regras_gerais_e_tomador():
    assert "E0588" in _codigos(_sn(reg_ap="2", reg_esp="1", retido=True, aliq="2"))
    assert "E0580" in _codigos(_sn(trib="2", retido=True, aliq="2"))
    assert "E0532" in _codigos(_sn(ctn="990101"))
    assert "E0188" in _codigos(_sn(toma={"tipo_documento": "CNPJ", "documento": "11222333000100", "razao_social": "X",
                                         "municipio_ibge": "5002704", "cep": "79000000", "logradouro": "Rua"}))
    assert "E0235" in _codigos(_sn(toma={"tipo_documento": "CNPJ", "documento": CNPJ_OK, "razao_social": "X"}))
    assert "E0237" in _codigos(_sn(retido=True, aliq="2", toma={"tipo_documento": "CPF", "documento": "52998224725",
                                                               "razao_social": "Pessoa"}))


def test_dps_de_mei_sai_sem_aliquota_e_reprocessar_tira_retencao(db, cenario):
    from .test_emissao import _bloqueada_por_cadastro
    from .test_xsd_referencia import _dps_direto
    from app.services import emission
    ns = "{http://www.sped.fazenda.gov.br/nfse}"
    em, sv = cenario["issuer"], cenario["service"]
    em.op_simples_nacional, sv.aliquota_iss = "2", 5
    db.commit()
    assert _dps_direto(cenario, "v101").find(f".//{ns}pAliq") is None
    sv.iss_retido = True
    db.commit()
    j = _bloqueada_por_cadastro(db, cenario)
    res = emission.reprocessar(db, j)
    assert sv.iss_retido is False and any("E0583" in c for c in res["correcoes"])
    assert j.status == "aguardando_aprovacao"
    assert j.snapshot["service"]["iss_retido"] is False


def test_cadastro_de_servico_mei_recusa_retencao(client, db, cenario):
    from .conftest import criar_usuario, login
    cenario["issuer"].op_simples_nacional = "2"
    db.commit()
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    body = {"issuer_id": str(cenario["issuer"].id), "nome": "Contab", "descricao": "Serviços contábeis",
            "codigo_trib_nacional": "171901", "iss_retido": True}
    r_ = client.post("/api/servicos", json=body, headers=h)
    assert r_.status_code == 422 and "E0583" in r_.text

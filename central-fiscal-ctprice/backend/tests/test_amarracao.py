"""Amarração cTribNac → NBS → código municipal (regra do Michael, 28/11/2026)."""
import pytest

from app.fiscal import amarracao
from app.services.sefin import SimuladorSefin

from .conftest import criar_usuario, login

CG = "5002704"  # Campo Grande/MS


def test_nbs_tem_de_ser_correlata_ao_ctribnac():
    assert amarracao.verificar("171901", None, "113022100") == []
    erros = amarracao.verificar("171901", None, "115013000")
    assert erros and "113022100" in erros[0]


def test_sem_ctribnac_nao_aceita_nbs_nem_municipal():
    assert amarracao.verificar(None, "001", None)
    assert amarracao.verificar(None, None, "113022100")


def test_codigo_municipal_amarrado_a_lista_do_municipio():
    lista = [{"codigo": "001"}, {"codigo": "002"}]
    assert amarracao.verificar("171901", "001", None, lista) == []
    assert "001, 002" in amarracao.verificar("171901", "017", None, lista)[0]
    assert "17" in amarracao.verificar("171901", "17", None, lista)[0]          # sem completar com zero
    assert "exige código municipal" in amarracao.verificar("171901", None, None, lista)[0]
    assert amarracao.verificar("171901", None, None, [{"codigo": "000"}]) == []  # sem desdobro: campo vazio
    assert "em branco" in amarracao.verificar("171901", "000", None, [{"codigo": "000"}])[0]


def test_consulta_adn_descobre_codigos_e_grava(db, monkeypatch):
    monkeypatch.setattr(SimuladorSefin, "codigos_municipais",
                        {(CG, "171901"): {"001": "2.00", "002": "5.00", "005": "3.00"}})
    lista = amarracao.consultar_no_adn(db, SimuladorSefin(db), CG, "171901", "simulado")
    assert [c["codigo"] for c in lista] == ["001", "002", "005"]
    assert lista[0]["aliquota"] == "2.0000"
    assert amarracao.codigos_municipais(db, CG, "171901") == lista
    assert amarracao.codigos_municipais(db, CG, "010701") is None  # ainda não consultado


def test_api_consulta_sugere_e_cadastro_recusa_combinacao_incoerente(client, db, cenario, monkeypatch):
    monkeypatch.setattr(SimuladorSefin, "codigos_municipais", {(CG, "171901"): {"003": "2.00"}})
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    iid = str(cenario["issuer"].id)
    assert cenario["issuer"].municipio_ibge == CG
    r = client.post(f"/api/lista-nacional/servicos/171901/municipais?issuer_id={iid}", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["sugerido"] == "003" and "ADN" in r.json()["fonte"]
    s = client.get(f"/api/lista-nacional/servicos/171901/sugestao?issuer_id={iid}", headers=h).json()
    assert s["codigo_trib_municipal"] == "003" and s["nbs"] is None and len(s["nbs_opcoes"]) == 3
    base = {"issuer_id": iid, "nome": "Contabilidade", "descricao": "Serviços contábeis", "codigo_trib_nacional": "171901"}
    r = client.post("/api/servicos", json={**base, "codigo_trib_municipal": "001", "nbs": "113022100"}, headers=h)
    assert r.status_code == 422 and "003" in r.text
    r = client.post("/api/servicos", json={**base, "codigo_trib_municipal": "003", "nbs": "115013000"}, headers=h)
    assert r.status_code == 422 and "Anexo VIII" in r.text
    r = client.post("/api/servicos", json={**base, "codigo_trib_municipal": "17"}, headers=h)
    assert r.status_code == 422  # padrão de 3 dígitos
    r = client.post("/api/servicos", json={**base, "codigo_trib_municipal": "003", "nbs": "113022100"}, headers=h)
    assert r.status_code == 200, r.text


def test_emissao_bloqueia_servico_antigo_incoerente(db, cenario):
    """Serviço gravado antes da regra (ex.: cTribMun '17' ou NBS de outro serviço) é barrado antes de numerar."""
    from app.services.dps import validar_snapshot
    from app.services.emission import montar_snapshot
    import datetime as dt
    from decimal import Decimal
    sv = cenario["service"]
    sv.nbs = "115013000"
    db.commit()
    snap = montar_snapshot(cenario["issuer"], cenario["customer"], sv, Decimal("100"), dt.date(2026, 11, 1),
                           dt.date(2026, 11, 28), None)
    assert any("Anexo VIII" in e for e in validar_snapshot(snap))


# --- MEI (opSimpNac 2): E0313, cTribMun não pode ir na DPS ------------------------------------------------------
@pytest.mark.parametrize("leiaute", ["v101", "nt009"])
def test_dps_de_mei_sai_sem_ctribmun_e_sem_regime_de_apuracao(db, cenario, leiaute):
    from .test_xsd_referencia import _dps_direto, assert_valido
    em, sv = cenario["issuer"], cenario["service"]
    em.op_simples_nacional, sv.codigo_trib_municipal, sv.nbs = "2", "001", "113022100"
    db.commit()
    el = _dps_direto(cenario, leiaute)
    ns = "{http://www.sped.fazenda.gov.br/nfse}"
    assert el.find(f".//{ns}cTribMun") is None and el.find(f".//{ns}regApTribSN") is None
    assert el.find(f".//{ns}opSimpNac").text == "2" and el.find(f".//{ns}cNBS").text == "113022100"
    assert_valido(el, "nfse-producao/DPS_v1.01.xsd" if leiaute == "v101" else "nfse/DPS_v1.01.xsd")


def test_simples_continua_com_ctribmun_amarrado_e_ptottribsn(db, cenario):
    from .test_xsd_referencia import _dps_direto
    cenario["service"].codigo_trib_municipal = "001"
    db.commit()
    el = _dps_direto(cenario, "v101")
    ns = "{http://www.sped.fazenda.gov.br/nfse}"
    assert el.find(f".//{ns}cTribMun").text == "001" and el.find(f".//{ns}pTotTribSN") is not None


def test_validacao_de_mei_ignora_codigo_municipal_mas_mantem_nbs_amarrada(db, cenario):
    import datetime as dt
    from decimal import Decimal
    from app.services.dps import validar_snapshot
    from app.services.emission import montar_snapshot
    em, sv = cenario["issuer"], cenario["service"]
    em.op_simples_nacional, sv.codigo_trib_municipal = "2", "17"
    db.commit()
    snap = lambda: montar_snapshot(em, cenario["customer"], sv, Decimal("100"), dt.date(2026, 11, 1), dt.date(2026, 11, 28), None)
    assert validar_snapshot(snap()) == []
    sv.nbs = "115013000"
    assert any("Anexo VIII" in e for e in validar_snapshot(snap()))


def test_cadastro_de_servico_mei_recusa_codigo_municipal(client, db, cenario):
    cenario["issuer"].op_simples_nacional = "2"
    db.commit()
    criar_usuario(db, cenario["tenant"].id)
    h = login(client, tenant_id=cenario["tenant"].id)
    iid = str(cenario["issuer"].id)
    base = {"issuer_id": iid, "nome": "Contabilidade", "descricao": "Serviços contábeis", "codigo_trib_nacional": "171901"}
    r = client.post("/api/servicos", json={**base, "codigo_trib_municipal": "001"}, headers=h)
    assert r.status_code == 422 and "E0313" in r.text
    assert client.post("/api/servicos", json={**base, "nbs": "113022100"}, headers=h).status_code == 200
    s = client.get(f"/api/lista-nacional/servicos/171901/sugestao?issuer_id={iid}", headers=h).json()
    assert s["mei"] is True and s["codigo_trib_municipal"] is None
    assert client.post(f"/api/lista-nacional/servicos/171901/municipais?issuer_id={iid}", headers=h).status_code == 409

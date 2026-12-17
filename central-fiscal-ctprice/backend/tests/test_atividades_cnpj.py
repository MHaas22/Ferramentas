"""Atividades do cartão CNPJ → modelos e serviços; IE pela Consulta Cadastro da SEFAZ (sem rede)."""
from __future__ import annotations

import pytest
from lxml import etree

from app.services import atividades as at
from app.services import inscricao_estadual as ie

NS = "http://www.portalfiscal.inf.br/nfe"


def test_classifica_pela_divisao_da_cnae():
    assert at.tipo("4711302") == "comercio" and at.tipo("4639701") == "comercio" and at.tipo("4520001") == "comercio"
    assert at.tipo("1091102") == "industria" and at.tipo("0600001") == "industria"
    assert at.tipo("4930202") == "transporte" and at.tipo("5611201") == "alimentacao"
    assert at.tipo("6920601") == "servico" and at.tipo("0111301") == "outro"
    assert at.secao("4711302") == "G" and at.secao("6920601") == "M"


def test_correlacoes_apontam_para_subitens_existentes():
    subs = at._subitens()
    for mapa in (at.CORRELACAO, at.CORRELACAO_SUBCLASSE):
        for cnae, lista in mapa.items():
            assert all(s in subs for s in lista), cnae


def test_contabilidade_com_comercio_varejista_habilita_nfse_nfe_e_nfce():
    r = at.analisar("6920601", "Atividades de contabilidade", [
        {"codigo": "4751201", "descricao": "Comércio varejista especializado de equipamentos e suprimentos de informática"},
        {"codigo": "9511800", "descricao": "Reparação e manutenção de computadores e de equipamentos periféricos"}])
    assert r["comercio"] and r["servico"] and r["varejo"] and r["precisa_ie"]
    assert r["modelos_sugeridos"] == ["NFSE", "55", "65"]
    cods = [s["codigo"] for s in r["servicos_sugeridos"]]
    assert "171901" in cods and "140101" in cods
    assert all(s["origem"] == "correlacao" for s in r["servicos_sugeridos"])


def test_so_servico_nao_pede_ie_e_atacado_nao_habilita_nfce():
    r = at.analisar("6201501", "Desenvolvimento de programas de computador sob encomenda", [])
    assert r["modelos_sugeridos"] == ["NFSE"] and not r["precisa_ie"]
    assert [s["codigo"] for s in r["servicos_sugeridos"]] == ["010101"]
    r = at.analisar("4639701", "Comércio atacadista de produtos alimentícios em geral", [])
    assert r["modelos_sugeridos"] == ["55"] and r["precisa_ie"] and not r["servicos_sugeridos"]


def test_transportadora_de_carga_intermunicipal_e_icms():
    r = at.analisar("4930202", "Transporte rodoviário de carga, intermunicipal", [])
    assert r["modelos_sugeridos"] == ["57", "58"] and r["precisa_ie"] and not r["servicos_sugeridos"]


def test_sem_correlacao_sugere_por_semelhanca():
    sug, origem = at.servicos_do_cnae("9999999", "Serviços de tinturaria e lavanderia")
    assert origem == "semelhanca" and sug and sug[0]["codigo"].startswith("1410")


def _ret(cstat, *cads):
    r = etree.Element(f"{{{NS}}}retConsCad", nsmap={None: NS})
    inf = etree.SubElement(r, f"{{{NS}}}infCons")
    for t, v in (("cStat", cstat), ("xMotivo", "Consulta cadastro com uma ocorrencia")):
        etree.SubElement(inf, f"{{{NS}}}{t}").text = v
    for c in cads:
        cad = etree.SubElement(inf, f"{{{NS}}}infCad")
        for t, v in c.items():
            etree.SubElement(cad, f"{{{NS}}}{t}").text = v
    return r


def test_le_retorno_da_consulta_cadastro_e_prefere_ie_habilitada():
    r = ie.ler_retorno(_ret("112", {"IE": "280000001", "UF": "MS", "cSit": "0", "xNome": "X"},
                            {"IE": "283456789", "UF": "MS", "cSit": "1", "indCredNFe": "1", "xNome": "X",
                             "xRegApur": "SIMPLES NACIONAL", "CNAE": "4711302"}))
    assert r["ie"] == "283456789" and r["cadastros"][0]["cred_nfe"] == "credenciado"
    assert r["cadastros"][0]["regime_apuracao"] == "SIMPLES NACIONAL"
    nada = ie.ler_retorno(_ret("259"))
    assert nada["ie"] is None and nada["cstat"] == "259"


def test_consulta_ie_sem_certificado_explica_o_que_fazer(db):
    from .fiscal_fixtures import cenario_fiscal
    fx = cenario_fiscal(db)
    with pytest.raises(ie.ConsultaIEIndisponivel, match="certificado A1"):
        ie.consultar(db, fx["tenant"].id, "11222333000181", "MS", fx["issuer"])
    with pytest.raises(ie.ConsultaIEIndisponivel, match="só para MS, SP"):
        ie.consultar(db, fx["tenant"].id, "11222333000181", "RJ", fx["issuer"])


def test_envio_do_certificado_preenche_ie_vazia(db, monkeypatch):
    import types
    from app.api.cadastros import _buscar_ie
    from .fiscal_fixtures import cenario_fiscal
    fx = cenario_fiscal(db)
    em = fx["issuer"]
    em.inscricao_estadual = None
    db.commit()
    ctx = types.SimpleNamespace(tenant_id=fx["tenant"].id, user=types.SimpleNamespace(id=None))
    from app.models_fiscal import IssuerEnablement
    h = IssuerEnablement(tenant_id=em.tenant_id, issuer_id=em.id, modelo="55", ambiente="producao", autorizado=True)
    db.add(h)
    db.commit()
    monkeypatch.setattr(ie, "consultar", lambda *a, **k: {"ie": "283456789", "cstat": "111", "motivo": "ok",
                                                          "cadastros": [{"credenciado_nfe": True, "credenciado_cte": False}]})
    assert _buscar_ie(db, ctx, em) == {"ie": "283456789", "credenciamento_confirmado": ["55/producao"]}
    db.refresh(em)
    db.refresh(h)
    assert em.inscricao_estadual == "283456789" and h.credenciamento_confirmado
    monkeypatch.setattr(ie, "consultar", lambda *a, **k: {"ie": None, "cstat": "259", "motivo": "CNPJ nao cadastrado"})
    assert "259" in _buscar_ie(db, ctx, em)["ie_erro"]

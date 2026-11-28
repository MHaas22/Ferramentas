"""Teste EXTERNO (opt-in) contra a Produção Restrita do Sistema Nacional NFS-e.

Só executa com:
  NFSE_TESTE_EXTERNO=1
  NFSE_TESTE_PFX=/caminho/local/certificado.pfx      (fornecido pelo operador, nunca versionado)
  NFSE_TESTE_SENHA=...                               (variável de ambiente local)
  NFSE_TESTE_DPS=/caminho/dps-sem-assinatura.xml     (tpAmb=2, conforme XSD vigente)
  XSD_DIR com os XSD oficiais

Não emite em produção: o cliente HTTP é instanciado com ambiente='homologacao'.
"""
import os

import pytest




@pytest.mark.skipif(os.getenv("NFSE_TESTE_EXTERNO") != "1", reason="teste externo NFS-e opt-in")
def test_envio_dps_homologacao():
    from app.services.certs import assinar, carregar_pfx
    from app.services.dps import NS, parse_seguro, serializar, validar_xsd
    from app.services.sefin import SefinHttp

    mat = carregar_pfx(open(os.environ["NFSE_TESTE_PFX"], "rb").read(), os.environ["NFSE_TESTE_SENHA"])
    xml = parse_seguro(open(os.environ["NFSE_TESTE_DPS"], "rb").read())
    inf = xml.find(f"{{{NS}}}infDPS")
    assert inf.findtext(f"{{{NS}}}tpAmb") == "2", "A DPS de teste deve ter tpAmb=2"
    assert validar_xsd(xml, assinado=False) == []
    assinado = assinar(xml, inf.get("Id"), mat)
    assert validar_xsd(assinado, assinado=True) == []
    cli = SefinHttp("homologacao", mat.cert_pem, mat.key_pem, mat.chain_pem)
    res = cli.enviar_dps(serializar(assinado))
    print("Resultado:", res.tipo, res.http_status, res.mensagens)
    if res.tipo == "incerto":
        print("Consulta:", cli.consultar_dps(inf.get("Id")))
    assert res.tipo in ("autorizado", "rejeitado", "incerto")


@pytest.mark.skipif(os.getenv("NFE_TESTE_EXTERNO") != "1", reason="teste externo NF-e opt-in")
def test_consulta_nfe_homologacao_ms():
    """NFE_TESTE_EXTERNO=1 NFE_TESTE_PFX=... NFE_TESTE_SENHA=... NFE_TESTE_CHAVE=<chave de homologação>"""
    from app.fiscal.sefaz import SefazSoap
    from app.services.certs import carregar_pfx
    mat = carregar_pfx(open(os.environ["NFE_TESTE_PFX"], "rb").read(), os.environ["NFE_TESTE_SENHA"])
    cli = SefazSoap("55", "MS", "homologacao", mat.cert_pem, mat.key_pem, mat.chain_pem)
    r = cli.consultar(os.environ["NFE_TESTE_CHAVE"])
    print("Consulta:", r.tipo, r.cstat, r.xmotivo)
    assert r.cstat is not None

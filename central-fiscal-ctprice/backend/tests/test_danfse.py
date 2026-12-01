"""DANFSe v2.0 gerado pela Central (NT SE/CGNFS-e 008/2026 v1.02). Dados fictícios."""
import base64
import re
import zlib

import pytest

from app.fiscal import danfse

NS = "http://www.sped.fazenda.gov.br/nfse"
CHAVE = "50027042212345678000195000000000000126110000000017"


def _xml(tp_amb="1", toma=True, trib="1", compet="2026-11-28", extra_valores=""):
    tomador = ("<toma><CNPJ>98765432000198</CNPJ><xNome>TOMADOR FICTICIO SA</xNome><end><endNac><cMun>5002704</cMun>"
               "<CEP>79002000</CEP></endNac><xLgr>Av. B</xLgr><nro>100</nro><xBairro>Centro</xBairro></end></toma>") if toma else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<NFSe xmlns="{NS}" versao="1.01"><infNFSe Id="NFS{CHAVE}">
<xLocEmi>Campo Grande</xLocEmi><xLocPrestacao>Campo Grande</xLocPrestacao><nNFSe>1</nNFSe>
<cLocIncid>5002704</cLocIncid><xLocIncid>Campo Grande</xLocIncid><xTribNac>Contabilidade.</xTribNac>
<ambGer>2</ambGer><cStat>100</cStat><dhProc>2026-11-28T14:11:05-04:00</dhProc>
<emit><CNPJ>12345678000195</CNPJ><xNome>EMPRESA FICTICIA LTDA</xNome><enderNac><xLgr>Rua A</xLgr><nro>1</nro>
<xBairro>Centro</xBairro><cMun>5002704</cMun><UF>MS</UF><CEP>79002000</CEP></enderNac></emit>
<valores><vBC>250.00</vBC><pAliqAplic>2.00</pAliqAplic><vISSQN>5.00</vISSQN><vTotalRet>0.00</vTotalRet><vLiq>250.00</vLiq></valores>
<DPS versao="1.01"><infDPS Id="DPS500270421234567800019500001000000000000007">
<tpAmb>{tp_amb}</tpAmb><dhEmi>2026-11-28T14:10:00-04:00</dhEmi><serie>1</serie><nDPS>7</nDPS><dCompet>{compet}</dCompet>
<tpEmit>1</tpEmit><cLocEmi>5002704</cLocEmi>
<prest><CNPJ>12345678000195</CNPJ><regTrib><opSimpNac>2</opSimpNac><regEspTrib>0</regEspTrib></regTrib></prest>{tomador}
<serv><locPrest><cLocPrestacao>5002704</cLocPrestacao></locPrest><cServ><cTribNac>171901</cTribNac>
<xDescServ>Honorarios contabeis de novembro.</xDescServ><cNBS>113011000</cNBS></cServ></serv>
<valores><vServPrest><vServ>250.00</vServ></vServPrest><trib><tribMun><tribISSQN>{trib}</tribISSQN><tpRetISSQN>1</tpRetISSQN></tribMun>
<totTrib><pTotTribSN>6.00</pTotTribSN></totTrib></trib>{extra_valores}</valores>
</infDPS></DPS></infNFSe></NFSe>""".encode()


def _texto(pdf: bytes) -> str:
    """Conteúdo das páginas (streams descompactados) para procurar os textos impressos."""
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        dados = m.group(1).strip()
        try:
            if dados.endswith(b"~>"):  # ReportLab: /ASCII85Decode /FlateDecode
                dados = base64.a85decode(dados.removeprefix(b"<~")[:-2])
            out.append(zlib.decompress(dados).decode("latin-1"))
        except (ValueError, zlib.error):
            pass
    t = "\n".join(out)  # textos em WinAnsi com escapes octais (\\303 = Ã)
    t = re.sub(r"\\(\d{3})", lambda m: bytes([int(m.group(1), 8)]).decode("cp1252"), t)
    return t.replace("\\(", "(").replace("\\)", ")")


def test_danfse_uma_pagina_com_cabecalho_chave_e_campos_da_nota():
    pdf = danfse.gerar(_xml(), municipios={"5002704": "Campo Grande"})
    assert pdf.startswith(b"%PDF") and pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page>") <= 1
    t = _texto(pdf)
    for esperado in ("DANFSe v2.0", "Documento Auxiliar da NFS-e", CHAVE, "12.345.678/0001-95", "EMPRESA FICTICIA LTDA",
                     "TOMADOR FICTICIO SA", "17.19.01", "1.1301.10.00", "R$ 250,00", "2,00%", "Lei nº 12.741/2012",
                     "Simples Nacional: 6,00%", "28/11/2026 14:11:05"):
        assert esperado in t, esperado
    assert "SEM VALIDADE" not in t and "CANCELADA" not in t


def test_producao_restrita_tem_sem_validade_juridica():
    assert "NFS-e SEM VALIDADE JURÍDICA" in _texto(danfse.gerar(_xml(tp_amb="2")))


def test_blocos_sem_dados_usam_as_frases_da_nt():
    t = _texto(danfse.gerar(_xml(toma=False, trib="4")))
    assert "TOMADOR/ADQUIRENTE DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e" in t
    assert "TRIBUTAÇÃO MUNICIPAL (ISSQN) - OPERAÇÃO NÃO SUJEITA AO ISSQN" in t


def test_cancelada_tem_marca_dagua_e_pis_cofins_so_ate_2026():
    t = _texto(danfse.gerar(_xml(), cancelada=True))
    assert "CANCELADA" in t and "PIS - Débito Apuração Própria" in t
    assert "PIS - Débito" not in _texto(danfse.gerar(_xml(compet="2027-01-10")))


def test_xml_sem_nfse_e_recusado():
    with pytest.raises(danfse.DanfseErro):
        danfse.gerar(b"<a/>")

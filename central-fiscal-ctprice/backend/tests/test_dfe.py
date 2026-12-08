"""NF-e 55 / NFC-e 65 (MS) — ambiente simulado, sem rede. Cenários de docs/ACEITE.md."""
import datetime as dt
import hashlib
import os
import threading
from decimal import Decimal

import pytest
from lxml import etree
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.fiscal import chave as chv
from app.fiscal import dfe, dsig, motor, qrcode_nfce, render
from app.fiscal.adapters.base import BloqueioFiscal
from app.fiscal.devolucao import gerar_devolucao, importar_xml, saldo
from app.fiscal.nfe_xml import NS
from app.fiscal.sefaz import SimuladorSefaz
from app.models_fiscal import (
    DfeDocument, DistributionCursor, FiscalCapability, Inutilizacao, IssuerEnablement, ReceivedDocument, ReceivedItem,
    TransmissionAttempt,
)
from app.services import storage
from app.services.certs import material_simulacao

from .fiscal_fixtures import cenario_fiscal, dados_doc, regra

N = f"{{{NS}}}"


def fab(falha=None):
    return lambda db, doc, amb, mat: SimuladorSefaz(db, falha=falha)


@pytest.fixture
def fx(db):
    return cenario_fiscal(db)


def emitir(db, fx, modelo="55", falha=None, **extra) -> DfeDocument:
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx, modelo, **extra))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    db.commit()
    return dfe.processar_um(db, fab(falha))


def xml_de(doc, proc=False):
    return etree.fromstring(storage.read(doc.xml_proc_path if proc else doc.xml_path))


# ------------------------------------------------------------------ chave / assinatura
def test_chave_de_acesso_dv_mod11():
    c = chv.montar("MS", dt.date(2027, 3, 1), "11222333000181", "55", "1", 123, "1", "12345678")
    assert len(c) == 44 and c.startswith("50270311222333000181550010000001231") and chv.valida(c)
    assert not chv.valida(c[:-1] + str((int(c[-1]) + 1) % 10))
    d = chv.decompor(c)
    assert d["mod"] == "55" and d["nNF"] == "000000123" and d["cNF"] == "12345678"
    assert chv.dv_mod11("5206043300991100250655012000000780026730161") == "5"  # exemplo de cálculo publicado no MOC


def test_assinatura_detecta_adulteracao(db, fx):
    doc = emitir(db, fx)
    x = xml_de(doc)
    dsig.verificar(x, material_simulacao(storage.root()).cert_pem)
    x.find(f".//{N}vNF").text = "1.00"
    with pytest.raises(dsig.AssinaturaInvalida):
        dsig.verificar(x)


# ------------------------------------------------------------------ motor tributário
def test_regras_fiscais_por_vigencia(db, fx):
    t = fx["tenant"]
    r = regra(db, t, operacao="transferencia", cfop="5152", inicio=dt.date(2027, 1, 1), fim=dt.date(2027, 6, 30),
              params={"icms_cst": "00", "icms_aliquota": "17", "pis_cst": "07", "cofins_cst": "07"})
    from app.models_fiscal import TaxRuleVersion
    db.add(TaxRuleVersion(tenant_id=t.id, rule_id=r.id, versao=2, vigencia_inicio=dt.date(2027, 7, 1),
                          parametros={"icms_cst": "00", "icms_aliquota": "19", "pis_cst": "07", "cofins_cst": "07"},
                          status="aprovada"))
    db.commit()
    ctx = lambda d: motor.Contexto(modelo="55", operacao="transferencia", uf_origem="MS", uf_destino="MS", crt="3",  # noqa
                                   ind_ie_dest="1", finalidade="1", ncm="22030000", product_id=None, data=d)
    _, v1 = motor.escolher_regra(db, t.id, ctx(dt.date(2027, 6, 30)))
    _, v2 = motor.escolher_regra(db, t.id, ctx(dt.date(2027, 7, 1)))
    assert v1.parametros["icms_aliquota"] == "17" and v2.parametros["icms_aliquota"] == "19"
    with pytest.raises(BloqueioFiscal, match="Sem regra"):
        motor.escolher_regra(db, t.id, ctx(dt.date(2026, 12, 31)))


def test_regra_inexistente_ou_conflito_bloqueia(db, fx):
    t = fx["tenant"]
    regra(db, t, modelo="55", nome="Duplicada 1")  # mesma especificidade da regra base → conflito
    db.commit()
    d = dfe.criar_documento(db, t.id, None, dados_doc(fx))
    assert d.totais == {} and "Conflito" in d.status_motivo
    with pytest.raises(BloqueioFiscal):
        dfe.enviar_aprovacao(db, d)


def test_regra_especifica_por_produto_prevalece(db, fx):
    regra(db, fx["tenant"], modelo="55", nome="Produto A isento", product_id=fx["p1"].id,
          params={"icms_cst": "40", "pis_cst": "06", "cofins_cst": "06"})
    db.commit()
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx))
    its = dfe.itens_de(db, d)
    assert its[0].tributos["icms"] == {"cst": "40"} and its[1].tributos["icms"]["cst"] == "00"


def test_calculo_decimal_e_trilha(db, fx):
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx))
    i1, i2 = dfe.itens_de(db, d)
    assert i1.tributos["v_prod"] == "99.99" and i1.tributos["icms"]["v_icms"] == "17.00"  # 99.99 × 17% = 16.9983
    assert i2.tributos["v_prod"] == "20.01"   # 2 × 10.005 com arredondamento meio-para-cima
    assert d.totais["v_nf"] == "120.00" and d.totais["v_icms"] == "20.40"
    assert any("Regra" in l for l in i1.trilha) and any("ICMS" in l for l in i1.trilha)


# ------------------------------------------------------------------ fluxos de autorização
def test_nfe_autorizada_no_simulador(db, fx):
    doc = emitir(db, fx)
    assert doc.status == "autorizado" and doc.protocolo and chv.valida(doc.chave) and doc.numero == 1
    proc = xml_de(doc, proc=True)
    assert proc.tag == f"{N}nfeProc" and proc.findtext(f".//{N}protNFe/{N}infProt/{N}cStat") == "100"
    assert proc.findtext(f".//{N}ide/{N}tpAmb") == "2"
    assert "HOMOLOGACAO" in proc.findtext(f".//{N}dest/{N}xNome")
    assert proc.findtext(f".//{N}pag/{N}vTroco") == "80.00"
    assert storage.sha256(storage.read(doc.xml_path)) == doc.xml_sha256
    assert db.scalar(select(func.count()).select_from(TransmissionAttempt)) == 1
    html = render.gerar(doc)
    assert "SEM VALOR FISCAL" in html and doc.chave[:4] in html
    from app.fiscal import danfe
    pdf = danfe.gerar(doc)
    assert pdf[:5] == b"%PDF-" and len(pdf) > 3000


def test_danfe_nfe_pdf_segue_leiaute_nt_2026_010(db, fx, monkeypatch):
    import functools
    from app.fiscal import danfe
    monkeypatch.setattr(danfe.canvas, "Canvas", functools.partial(danfe.canvas.Canvas, pageCompression=0))
    doc = emitir(db, fx)
    pdf = danfe.gerar(doc).decode("latin-1")
    for bloco in ("RECEBEMOS DE", "DANFE", "CHAVE DE ACESSO", "PROTOCOLO DE AUTORIZA", "TOTAL DO IBS",
                  "TRANSPORTADOR", "DADOS ADICIONAIS", "RESERVADO AO FISCO", "SEM VALOR FISCAL", "FOLHA 1/1"):
        assert bloco in pdf, bloco
    assert danfe.chave_fmt(doc.chave) in pdf


def test_nfce_autorizada_com_qrcode(db, fx):
    doc = emitir(db, fx, "65")
    assert doc.status == "autorizado"
    x = xml_de(doc)
    qr = x.findtext(f"{N}infNFeSupl/{N}qrCode")
    assert qr == doc.qr_code and f"p={doc.chave}|2|2|1|" in qr
    assert x.find(f"{N}infNFeSupl").getnext().tag.endswith("Signature")
    assert "HOMOLOGACAO" in x.findtext(f".//{N}det/{N}prod/{N}xProd")
    assert "<svg" in render.gerar(doc)


def test_qrcode_conforme_versao():
    chave = "5" * 43 + "0"
    url = qrcode_nfce.montar("2", "http://x/qr", chave, "2", "000001", "CSCTESTE123")
    esperado = hashlib.sha1(f"{chave}|2|2|1CSCTESTE123".encode()).hexdigest().upper()
    assert url == f"http://x/qr?p={chave}|2|2|1|{esperado}"
    import base64
    dig = base64.b64encode(b"\x01\xab").decode()
    off = qrcode_nfce.montar("2", "http://x/qr", chave, "2", "000001", "CSCTESTE123", offline=True, dia="05",
                             v_nf="10.00", digest_b64=dig)
    # DigestValue em hexadecimal: caracteres base64 "Aas=" -> 41 61 73 3D (exigência do XSD: 56 hex p/ SHA-1)
    assert f"|05|10.00|4161733D|1|" in off
    with pytest.raises(BloqueioFiscal, match="versão 3"):
        qrcode_nfce.montar("3", "http://x/qr", chave, "2", "000001", "CSC")
    with pytest.raises(BloqueioFiscal, match="CSC"):
        qrcode_nfce.montar("2", "http://x/qr", chave, "2", "", "")


def test_retorno_assincrono(db, fx):
    doc = emitir(db, fx, falha="assincrono")
    assert doc.status == "aguardando_retorno" and doc.recibo
    t = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=1)
    doc = dfe.reconciliar_um(db, fab(), agora=t)
    assert doc.status == "aguardando_retorno" and doc.cstat is None or doc.status == "aguardando_retorno"  # 105
    doc = dfe.reconciliar_um(db, fab(), agora=t + dt.timedelta(minutes=5))
    assert doc.status == "autorizado" and doc.xml_proc_path


def test_consulta_apos_timeout_nao_duplica(db, fx):
    doc = emitir(db, fx, falha="timeout_apos_autorizar")
    assert doc.status == "resultado_incerto"
    chave, numero = doc.chave, doc.numero
    assert dfe.processar_um(db, fab()) is None  # nada é reenviado
    doc = dfe.resolver_incerto_um(db, fab(), agora=dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5))
    assert doc.status == "autorizado" and doc.chave == chave and doc.numero == numero
    from app.models_fiscal import SimSefazRecord
    assert db.scalar(select(func.count()).select_from(SimSefazRecord)) == 1


def test_duplicidade_204_consulta_e_autoriza(db, fx):
    doc = emitir(db, fx)
    # simula perda do retorno: volta o documento para pendente com o mesmo XML
    db.execute(text("update dfe_documents set status='pendente', protocolo=null, xml_proc_path=null"))
    db.commit()
    doc = dfe.processar_um(db, fab())
    assert doc.status == "resultado_incerto" and "204" in doc.status_motivo
    doc = dfe.resolver_incerto_um(db, fab(), agora=dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5))
    assert doc.status == "autorizado"


def test_duplicidade_de_numero_impedida_no_banco(db, fx):
    doc = emitir(db, fx)
    dup = DfeDocument(tenant_id=doc.tenant_id, issuer_id=doc.issuer_id, modelo="55", ambiente="simulado", serie=doc.serie,
                      numero=doc.numero, natureza_operacao="X", emitente={}, status="rascunho")
    db.add(dup)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_rejeicao_nao_reenvia(db, fx):
    doc = emitir(db, fx, falha="rejeitar")
    assert doc.status == "rejeitado" and doc.cstat == "999"
    assert dfe.processar_um(db, fab()) is None


def test_denegacao(db, fx):
    doc = emitir(db, fx, falha="denegar")
    assert doc.status == "denegado" and doc.protocolo


def test_numeracao_concorrente(db, fx):
    for _ in range(8):
        d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx))
        dfe.enviar_aprovacao(db, d)
        dfe.aprovar(db, d, None, "fiscal")
    db.commit()

    def w():
        s = SessionLocal()
        try:
            while dfe.processar_um(s, fab(), worker=f"w{threading.get_ident()}"):
                pass
        finally:
            s.close()

    ts = [threading.Thread(target=w) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(db.scalars(select(DfeDocument.numero))) == list(range(1, 9))
    assert db.scalar(select(func.count()).where(DfeDocument.status == "autorizado")) == 8


def test_reinicio_worker_dfe(db, fx):
    doc = emitir(db, fx, falha="timeout_apos_autorizar")
    db.execute(text("update dfe_documents set status='transmitindo', lease_until = now() - interval '1 hour'"))
    db.commit()
    assert dfe.recuperar_leases(db) == 1
    db.refresh(doc)
    assert doc.status == "resultado_incerto"


def test_xml_invalido_contra_xsd_bloqueia(db, fx, monkeypatch):
    from app.config import get_settings
    xsd = os.path.join(os.environ["XSD_DIR"], "nfe_v4.00.xsd")
    open(xsd, "w").write("""<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"
      targetNamespace="http://www.portalfiscal.inf.br/nfe" elementFormDefault="qualified">
      <xs:element name="NFe"><xs:complexType><xs:sequence><xs:element name="exigido" type="xs:string"/>
      </xs:sequence></xs:complexType></xs:element></xs:schema>""")
    dfe._schema.clear()
    try:
        doc = emitir(db, fx)
        assert doc.status == "bloqueado" and "XSD" in doc.status_motivo and doc.numero is None
    finally:
        os.remove(xsd)
        dfe._schema.clear()


# ------------------------------------------------------------------ eventos / inutilização
def test_cancelamento_e_cce(db, fx):
    doc = emitir(db, fx)
    ev = dfe.solicitar_evento(db, doc, "110110", {"correcao": "Correção do endereço de entrega do destinatário"}, None)
    ev2 = dfe.solicitar_evento(db, doc, "110110", {"correcao": "Segunda correção: complemento do endereço"}, None)
    db.commit()
    assert (ev.n_seq, ev2.n_seq) == (1, 2)
    assert dfe.processar_evento_um(db, fab()).status == "registrado"
    assert dfe.processar_evento_um(db, fab()).status == "registrado"
    with pytest.raises(BloqueioFiscal):
        dfe.solicitar_evento(db, doc, "110111", {"justificativa": "curta"}, None)
    dfe.solicitar_evento(db, doc, "110111", {"justificativa": "Erro na emissão: operação não realizada"}, None)
    db.commit()
    ev = dfe.processar_evento_um(db, fab())
    db.refresh(doc)
    assert ev.status == "registrado" and doc.status == "cancelado" and ev.xml_ret_path
    with pytest.raises(BloqueioFiscal):
        dfe.descartar(db, doc)


def test_cce_nao_admitida_na_nfce(db, fx):
    doc = emitir(db, fx, "65")
    with pytest.raises(BloqueioFiscal, match="110110"):
        dfe.solicitar_evento(db, doc, "110110", {"correcao": "Tentativa de correção em NFC-e"}, None)


def test_inutilizacao(db, fx):
    doc = emitir(db, fx)  # número 1 usado
    with pytest.raises(BloqueioFiscal, match="já transmitido"):
        dfe.solicitar_inutilizacao(db, fx["tenant"].id, fx["issuer"], "55", doc.serie, 1, 3, "Quebra de sequência na numeração", None)
    dfe.solicitar_inutilizacao(db, fx["tenant"].id, fx["issuer"], "55", doc.serie, 2, 4, "Quebra de sequência na numeração", None)
    db.commit()
    inut = dfe.processar_inutilizacao_um(db, fab())
    assert inut.status == "registrado" and inut.protocolo
    with pytest.raises(BloqueioFiscal, match="sobrepõe"):
        dfe.solicitar_inutilizacao(db, fx["tenant"].id, fx["issuer"], "55", doc.serie, 4, 6, "Quebra de sequência na numeração", None)
    nova = emitir(db, fx)
    assert nova.numero == 5  # 2..4 inutilizados são pulados


# ------------------------------------------------------------------ contingência
def test_contingencia_nfce_permitida(db, fx):
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx, "65"))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    dfe.solicitar_contingencia(db, d, "SEFAZ indisponível no momento da venda", None)
    db.commit()
    d = dfe.processar_um(db, fab("indisponivel"))
    assert d.status == "contingencia_offline" and d.tp_emis == "9" and d.chave[34] == "9"
    x = xml_de(d)
    assert x.findtext(f".//{N}ide/{N}tpEmis") == "9" and x.findtext(f".//{N}ide/{N}xJust")
    assert d.qr_code.count("|") == 7  # formato offline
    assert "CONTINGÊNCIA" in render.gerar(d)
    d = dfe.processar_um(db, fab(), agora=d.next_attempt_at + dt.timedelta(seconds=1))
    assert d.status == "autorizado"


def test_contingencia_bloqueada_para_nfe_e_para_documento_ja_preparado(db, fx):
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx, "55"))
    with pytest.raises(BloqueioFiscal):
        dfe.solicitar_contingencia(db, d, "SEFAZ indisponível no momento da venda", None)
    n = emitir(db, fx, "65", falha="timeout_apos_autorizar")
    assert n.status == "resultado_incerto"
    with pytest.raises(BloqueioFiscal, match="duplicidade"):
        dfe.solicitar_contingencia(db, n, "Tentar contornar timeout com contingência", None)


# ------------------------------------------------------------------ travas
def test_ambiente_errado_bloqueia(db, fx):
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    fx["issuer"].ambiente = "homologacao"
    db.commit()
    d = dfe.processar_um(db, fab())
    assert d.status == "bloqueado" and "difere" in d.status_motivo


def test_homologacao_dfe_bloqueada_por_padrao_e_certificado_expirado(db, fx, monkeypatch):
    from app.config import get_settings
    from app.models import Certificate
    from app.security import encrypt
    from app.services.certs import carregar_pfx, gerar_pfx_teste
    i = fx["issuer"]
    i.ambiente = "homologacao"
    db.add(IssuerEnablement(tenant_id=i.tenant_id, issuer_id=i.id, modelo="55", ambiente="homologacao",
                            credenciamento_confirmado=True))
    db.commit()
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    db.commit()
    d = dfe.processar_um(db, fab())
    assert d.status == "bloqueado" and ("XSD" in d.status_motivo or "desabilitada" in d.status_motivo)
    # com XSD e homologação habilitada, o certificado vencido passa a ser o bloqueio
    xsd = os.path.join(os.environ["XSD_DIR"], "nfe_v4.00.xsd")
    open(xsd, "w").write('<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>')
    monkeypatch.setenv("DFE_HOMOLOGACAO_HABILITADA", "true")
    get_settings.cache_clear()
    try:
        # sem responsável técnico (infRespTec, exigido pela SEFAZ-MS) a transmissão fica bloqueada
        for k in ("RESP_TEC_CNPJ", "RESP_TEC_CONTATO", "RESP_TEC_EMAIL", "RESP_TEC_FONE"):
            monkeypatch.setenv(k, "")
        get_settings.cache_clear()
        d1 =dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx))
        dfe.enviar_aprovacao(db, d1)
        dfe.aprovar(db, d1, None, "fiscal")
        db.commit()
        d1 = dfe.processar_um(db, fab())
        assert d1.status == "bloqueado" and "Responsável técnico" in d1.status_motivo
        for k, v in (("RESP_TEC_CNPJ", "12345678000195"), ("RESP_TEC_CONTATO", "Suporte"),
                     ("RESP_TEC_EMAIL", "suporte@exemplo.com.br"), ("RESP_TEC_FONE", "6733334444")):
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
        pfx = gerar_pfx_teste(i.cnpj, "x123", dias=10, inicio=dt.datetime(2025, 1, 1, tzinfo=dt.timezone.utc))
        info = carregar_pfx(pfx, "x123").info
        db.add(Certificate(tenant_id=i.tenant_id, issuer_id=i.id, pfx_enc=encrypt(pfx), senha_enc=encrypt(b"x123"),
                           subject=info.subject, cnpj_titular=info.cnpj, not_before=info.not_before,
                           not_after=info.not_after, fingerprint_sha256=info.fingerprint))
        d2 = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx))
        dfe.enviar_aprovacao(db, d2)
        dfe.aprovar(db, d2, None, "fiscal")
        db.commit()
        d2 = dfe.processar_um(db, fab())
        assert d2.status == "bloqueado" and "vencido" in d2.status_motivo.lower() and d2.numero is None
    finally:
        os.remove(xsd)
        monkeypatch.setenv("DFE_HOMOLOGACAO_HABILITADA", "false")
        get_settings.cache_clear()


def test_producao_exige_homologacao_comprovada_no_banco(db, fx):
    cap = db.scalar(select(FiscalCapability).where(FiscalCapability.modelo == "55"))
    cap.producao_habilitada = True
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_modelo_sem_adaptador_bloqueado(db, fx):
    for m in ("62", "63", "66"):
        with pytest.raises(BloqueioFiscal, match="sem adaptador"):
            dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx, m))


def test_pausa_geral(db, fx):
    from app.services import emission
    d = dfe.criar_documento(db, fx["tenant"].id, None, dados_doc(fx))
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    dfe.definir_pausa(db, True, None, "teste")
    db.commit()
    assert dfe.processar_um(db, fab()) is None and emission.processar_um(db) is None
    from app.worker import ciclo
    assert ciclo()["pausa_geral"] is True
    dfe.definir_pausa(db, False, None, None)
    db.commit()
    assert dfe.processar_um(db, fab()).status == "autorizado"


# ------------------------------------------------------------------ devolução e distribuição
def _nota_do_fornecedor(db, fx_dest) -> bytes:
    """Fornecedor fictício (outra empresa) emite NF-e para o emissor do cenário principal."""
    forn = cenario_fiscal(db, "Fornecedor", "11444777000161")
    from app.models import Customer
    c = Customer(tenant_id=forn["tenant"].id, issuer_id=forn["issuer"].id, external_id="CT", tipo_documento="CNPJ",
                 documento=fx_dest["issuer"].cnpj, razao_social="EMPRESA DF-E LTDA", inscricao_estadual="280000000",
                 ind_ie_dest="1", cep="79002000", logradouro="RUA FICTICIA", numero="100", bairro="CENTRO",
                 municipio_ibge="5002704", municipio_nome="CAMPO GRANDE", uf="MS")
    db.add(c)
    db.commit()
    dados = dados_doc(forn, customer_id=c.id)
    dados["itens"] = [{"product_id": forn["p1"].id, "quantidade": Decimal("10"), "valor_unitario": Decimal("12.50")}]
    d = dfe.criar_documento(db, forn["tenant"].id, None, dados)
    dfe.enviar_aprovacao(db, d)
    dfe.aprovar(db, d, None, "fiscal")
    db.commit()
    d = dfe.processar_um(db, fab())
    assert d.status == "autorizado"
    return storage.read(d.xml_proc_path)


def test_devolucao_parcial_com_saldo(db, fx):
    xml = _nota_do_fornecedor(db, fx)
    rd = importar_xml(db, fx["tenant"].id, fx["issuer"], xml)
    db.commit()
    assert rd.validacao["assinatura"] == "íntegra"
    item = db.scalar(select(ReceivedItem).where(ReceivedItem.received_document_id == rd.id))
    assert item.quantidade == Decimal("10")
    with pytest.raises(BloqueioFiscal, match="já importado"):
        importar_xml(db, fx["tenant"].id, fx["issuer"], xml)
    dev = gerar_devolucao(db, fx["tenant"].id, None, rd, [{"received_item_id": item.id, "quantidade": Decimal("4")}], "5202")
    db.commit()
    assert saldo(db, item) == Decimal("6") and dev.finalidade == "4" and dev.revisao_fiscal_exigida
    it = dfe.itens_de(db, dev)[0]
    assert it.valor_bruto == Decimal("50.00") and Decimal(it.tributos["icms"]["v_icms"]) == Decimal("8.50")  # 17% de 50
    with pytest.raises(BloqueioFiscal, match="excede o saldo"):
        gerar_devolucao(db, fx["tenant"].id, None, rd, [{"received_item_id": item.id, "quantidade": Decimal("7")}], "5202")
    db.rollback()
    # aprovação exige revisão fiscal
    dfe.enviar_aprovacao(db, dev)
    with pytest.raises(BloqueioFiscal, match="revisão fiscal"):
        dfe.aprovar(db, dev, None, "fiscal")
    dfe.revisar(db, dev, None)
    dfe.aprovar(db, dev, None, "fiscal")
    db.commit()
    dev = dfe.processar_um(db, fab())
    assert dev.status == "autorizado"
    x = xml_de(dev)
    assert x.findtext(f".//{N}ide/{N}finNFe") == "4" and x.findtext(f".//{N}NFref/{N}refNFe") == rd.chave
    # devolução cancelada devolve o saldo
    dfe.solicitar_evento(db, dev, "110111", {"justificativa": "Devolução lançada com quantidade errada"}, None)
    db.commit()
    dfe.processar_evento_um(db, fab())
    assert saldo(db, item) == Decimal("10")


def test_xml_importado_invalido(db, fx):
    with pytest.raises(BloqueioFiscal, match="malformado"):
        importar_xml(db, fx["tenant"].id, fx["issuer"], b"<nfeProc><NFe>")
    xml = _nota_do_fornecedor(db, fx)
    adulterado = xml.replace(b"<vNF>", b"<vNF>9")
    with pytest.raises(BloqueioFiscal, match="Assinatura"):
        importar_xml(db, fx["tenant"].id, fx["issuer"], adulterado)
    outro = cenario_fiscal(db, "Outra", "33000167000101")
    with pytest.raises(BloqueioFiscal, match="não é destinado"):
        importar_xml(db, outro["tenant"].id, outro["issuer"], xml)


def test_distribuicao_dfe(db, fx):
    db.add(IssuerEnablement(tenant_id=fx["tenant"].id, issuer_id=fx["issuer"].id, modelo="55", ambiente="simulado"))
    db.commit()
    _nota_do_fornecedor(db, fx)
    assert dfe.distribuir(db, fab()) == 1
    rd = db.scalar(select(ReceivedDocument).where(ReceivedDocument.issuer_id == fx["issuer"].id))
    assert rd.origem == "distribuicao" and rd.nsu
    cur = db.scalar(select(DistributionCursor))
    assert cur.ult_nsu == rd.nsu
    assert dfe.distribuir(db, fab()) == 0  # intervalo mínimo respeitado

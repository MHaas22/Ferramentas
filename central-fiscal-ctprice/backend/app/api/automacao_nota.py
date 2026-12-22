"""Automação › pacote da nota: o que o sistema de origem envia para a Central emitir a nota fiscal.

Comandos (no mesmo POST /api/automacao/v1/executar; também GET /api/automacao/v1/requisitos):
- nota.requisitos: o que enviar para cada tipo de nota (NFS-e, NF-e, NFC-e) e o que depende da Central.
- nota.verificar: confere um pacote completo (emissor, destinatário, itens ou serviço, pagamento e programação),
  monta a nota de teste numa transação desfeita e devolve a lista do que falta e de quem resolve. Não grava nada.
- nota.preparar: a mesma conferência; grava o destinatário, os produtos e a programação. O que depende de
  autorização aqui (emissor, certificado, regra tributária, produção) vira pendência no painel da Automação
  e é reprocessado depois que alguém resolve.

A nota sai pela programação (dia e hora), com as mesmas travas e autorizações da tela: a automação não
transmite nota na hora e nunca cria nem aprova regra tributária nem certificado. O emissor que ainda não
existe é cadastrado pela Receita, como a tela Cadastros › Emissores faz (só chave de perfil admin; NF-e de
empresa de MS ou SP, NFC-e só de MS).
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from ..fiscal.adapters.base import BloqueioFiscal
from ..models import Certificate, Customer, Issuer, RecurrenceRule, utcnow
from ..models_fiscal import Product
from ..security import limpar_documento, tipo_documento
from ..services.numeros import NumeroAmbiguo, ler_numero, texto_numero

MODELOS = {"NFSE": "NFS-e", "55": "NF-e", "65": "NFC-e"}
TPAG = {"01": "dinheiro", "02": "cheque", "03": "cartão de crédito", "04": "cartão de débito", "05": "crédito loja",
        "10": "vale alimentação", "11": "vale refeição", "12": "vale presente", "13": "vale combustível",
        "15": "boleto bancário", "16": "depósito bancário", "17": "PIX", "18": "transferência bancária / carteira digital",
        "19": "programa de fidelidade / cashback", "90": "sem pagamento", "99": "outros (envie pagamento.descricao)"}
PAGAMENTO_NOMES = {"dinheiro": "01", "cheque": "02", "cartao de credito": "03", "cartao credito": "03", "credito": "03",
                   "cartao de debito": "04", "cartao debito": "04", "debito": "04", "boleto": "15",
                   "boleto bancario": "15", "deposito": "16", "deposito bancario": "16", "pix": "17",
                   "transferencia": "18", "transferencia bancaria": "18", "ted": "18", "doc": "18",
                   "sem pagamento": "90", "nenhum": "90", "outros": "99"}
IND_PRES = {"0": "não se aplica", "1": "presencial", "2": "internet", "3": "teleatendimento", "4": "NFC-e com entrega",
            "5": "presencial fora do estabelecimento", "9": "não presencial, outros"}
CAMPOS_PROGRAMACAO = ("dia", "hora", "data_inicio", "data_fim", "modo", "status", "competencia_ref",
                      "politica_dia_nao_util", "politica_atraso", "descricao_complementar", "enviar_email", "valor_desde")
CAMPOS_DESTINATARIO = ("cpf_cnpj", "nif", "razao_social", "id_externo", "email", "emails_copia", "telefone", "cep",
                       "logradouro", "numero", "complemento", "bairro", "municipio_ibge", "municipio_nome", "uf",
                       "inscricao_estadual", "ind_ie_dest", "cod_pais", "cidade_exterior")
CAMPOS_PRODUTO = ("descricao", "ncm", "unidade", "origem", "cest", "gtin", "valor_unitario")
ALIAS_DESTINATARIO = {"cnpj": "cpf_cnpj", "cpf": "cpf_cnpj", "documento": "cpf_cnpj", "cnpj_cpf": "cpf_cnpj",
                      "cpfcnpj": "cpf_cnpj", "nome": "razao_social", "razao": "razao_social", "e-mail": "email",
                      "ie": "inscricao_estadual", "ibge": "municipio_ibge", "codigo_ibge": "municipio_ibge",
                      "cidade": "municipio_nome", "municipio": "municipio_nome", "endereco": "logradouro",
                      "rua": "logradouro", "codigo": "id_externo", "id": "id_externo"}
ALIAS_ITEM = {"produto": "codigo", "cod": "codigo", "codigo_produto": "codigo", "nome": "descricao",
              "descricao_produto": "descricao", "un": "unidade", "unid": "unidade", "qtd": "quantidade",
              "quantidade_mensal": "quantidade", "preco": "valor_unitario", "valor": "valor_unitario", "ean": "gtin"}

LINK_EMISSORES, LINK_REGRAS, LINK_SERVICOS = "/cadastros/emissores", "/cadastros/regras", "/cadastros/servicos"
LINK_REVISAO = "/administracao/revisao"
# pendências que impedem montar a nota (e por isso a programação não é gravada)
TRAVA_PROGRAMACAO = ("emissor", "habilitacao", "servico", "regra_tributaria", "nota_teste")

# ------------------------------------------------------------------------------- requisitos (o que mandar)
_DEST = [
    {"campo": "cpf_cnpj", "obrigatorio": "sim", "descricao": "CPF ou CNPJ do destinatário/tomador (com ou sem pontuação). "
     "Exterior: mande nif e cod_pais no lugar."},
    {"campo": "razao_social", "obrigatorio": "CPF: sim · CNPJ: não", "descricao": "Para CNPJ vem da Receita Federal."},
    {"campo": "id_externo", "obrigatorio": "não", "descricao": "Código do cliente no seu sistema (ex.: 502)."},
    {"campo": "email", "obrigatorio": "recomendado", "descricao": "E-mail que recebe a nota."},
    {"campo": "cep, logradouro, numero, bairro, municipio_ibge, uf", "obrigatorio": "CPF: sim · CNPJ: não",
     "descricao": "Endereço. Para CNPJ vem da Receita; para CPF o CEP completa rua, bairro e município."},
]
_DEST_NFE = [
    {"campo": "inscricao_estadual", "obrigatorio": "se for contribuinte do ICMS",
     "descricao": "Números ou ISENTO. Com inscrição, ind_ie_dest vira 1 automaticamente."},
    {"campo": "ind_ie_dest", "obrigatorio": "se não mandar a inscrição",
     "descricao": "1 = contribuinte do ICMS (exige inscrição), 2 = contribuinte isento, 9 = não contribuinte "
     "(ex.: escola, prestador de serviço, pessoa física). CPF sem inscrição vira 9 automaticamente."},
]
_ITENS = [
    {"campo": "itens[].codigo", "obrigatorio": "sim", "descricao": "Código do produto no seu sistema. Se já existir "
     "na Central para o emissor, os outros campos do produto são opcionais."},
    {"campo": "itens[].descricao", "obrigatorio": "produto novo", "descricao": "Descrição do produto (2 a 120 caracteres)."},
    {"campo": "itens[].ncm", "obrigatorio": "produto novo", "descricao": "NCM com 8 dígitos (ex.: 49011000 ou 4901.10.00)."},
    {"campo": "itens[].unidade", "obrigatorio": "produto novo", "descricao": "Unidade comercial (UN, KG, CX...)."},
    {"campo": "itens[].quantidade", "obrigatorio": "sim", "descricao": "Quantidade (maior que zero)."},
    {"campo": "itens[].valor_unitario", "obrigatorio": "sim (ou cadastrado no produto)",
     "descricao": "Valor unitário. Aceita '13000.00' ou 'R$ 13.000,00'. O total da nota é calculado pelos itens."},
    {"campo": "itens[].origem", "obrigatorio": "recomendado", "descricao": "Origem da mercadoria 0 a 8 (0 = nacional). "
     "Sem informar: 0."},
    {"campo": "itens[].cest, itens[].gtin, itens[].desconto", "obrigatorio": "não",
     "descricao": "CEST (7 dígitos) quando houver substituição tributária; GTIN/EAN válido; desconto em R$."},
    {"campo": "pagamento.meio", "obrigatorio": "sim", "descricao": "Forma de pagamento (tPag): "
     + ", ".join(f"{k} = {v}" for k, v in TPAG.items()) + ". Aceita também o nome (pix, boleto...)."},
    {"campo": "natureza_operacao", "obrigatorio": "recomendado", "descricao": "Ex.: VENDA DE MERCADORIA (padrão)."},
    {"campo": "ind_pres", "obrigatorio": "recomendado", "descricao": "Presença do comprador: "
     + ", ".join(f"{k} = {v}" for k, v in IND_PRES.items()) + ". Sem informar: 1."},
    {"campo": "ind_final", "obrigatorio": "não", "descricao": "1 = consumidor final, 0 = não. Destinatário não "
     "contribuinte (ind_ie_dest 9) é sempre consumidor final: a Central ajusta sozinha."},
    {"campo": "info_adicional", "obrigatorio": "não", "descricao": "Informações complementares impressas na nota."},
    {"campo": "tributacao_informada", "obrigatorio": "recomendado", "descricao": "Como a operação é tributada no seu "
     "sistema (ex.: ICMS IMUNE / PIS/COFINS IMUNE). Não é aplicado direto: vai para quem aprova a regra tributária."},
]
_SERVICO = [
    {"campo": "servico", "obrigatorio": "sim", "descricao": "Código do serviço (17.02 ou 170201) ou o nome, entre os "
     "serviços ativos do emissor (consultar.emissores mostra)."},
    {"campo": "valor", "obrigatorio": "sim", "descricao": "Valor do serviço. Aceita '1500.00' ou 'R$ 1.500,00'."},
    {"campo": "descricao_complementar", "obrigatorio": "não", "descricao": "Texto que entra na descrição da nota."},
]
_PROGRAMACAO = [
    {"campo": "id_externo", "obrigatorio": "sim", "descricao": "Código da cobrança/contrato no seu sistema. Reenviar o "
     "mesmo código ATUALIZA a programação (não duplica)."},
    {"campo": "programacao.dia", "obrigatorio": "sim", "descricao": "Dia do mês da emissão (1 a 31)."},
    {"campo": "programacao.hora", "obrigatorio": "não", "descricao": "Hora da emissão (padrão 08:00)."},
    {"campo": "programacao.data_inicio / data_fim", "obrigatorio": "não", "descricao": "Vigência (AAAA-MM-DD). "
     "Sem data_fim: todo mês, por prazo indeterminado. Nota única: data_inicio e data_fim no mesmo mês."},
    {"campo": "programacao.modo", "obrigatorio": "recomendado", "descricao": "automatico = sai sozinha na data; "
     "aprovacao = cada nota espera aprovação na tela (padrão)."},
]
_CENTRAL_COMUM = [
    {"item": "Emissor cadastrado", "onde": "Cadastros › Emissores",
     "descricao": "Se a empresa ainda não estiver na Central, o nota.preparar cadastra sozinho pela Receita (chave de "
     "perfil admin), como a tela faz: razão social, endereço, regime e CRT pela opção no Simples, já em produção "
     "quando o servidor libera. NF-e: empresa de MS ou SP; NFC-e: só MS."},
    {"item": "Certificado A1", "onde": "Cadastros › Emissores", "descricao": "Certificado digital válido, importado só "
     "pela tela (nunca pela automação). Em MS e SP, a inscrição estadual do emissor é buscada na SEFAZ assim que o "
     "certificado é enviado."},
    {"item": "Produção autorizada", "onde": "Administração › Revisão para produção",
     "descricao": "Emissor em produção. Com chave de perfil fiscal, cada programação também espera essa autorização."},
]
_CENTRAL_NFE = [
    {"item": "Inscrição estadual, CRT e endereço do emissor", "onde": "Cadastros › Emissores",
     "descricao": "Exigidos na NF-e. Vêm do cadastro (Receita) e, a IE, da SEFAZ da UF (MS ou SP) quando o certificado é "
     "enviado. Emissor de MS ou SP."},
    {"item": "Habilitação do modelo", "onde": "Administração", "descricao": "NF-e/NFC-e habilitada e credenciada na SEFAZ."},
    {"item": "Regra tributária aprovada", "onde": "Cadastros › Regras fiscais",
     "descricao": "CFOP, CST/CSOSN, PIS e COFINS da operação (UF de origem e destino, contribuinte, NCM). Decisão "
     "fiscal de quem responde pela empresa: a automação só informa a tributação_informada."},
]
_CENTRAL_NFSE = [
    {"item": "Serviço ativo no emissor", "onde": "Cadastros › Serviços",
     "descricao": "O código do serviço precisa estar entre os serviços prestados pelo emissor."},
]

EXEMPLOS = {
    "55": {"cnpj_emissor": "11222333000181", "modelo": "55", "id_externo": "CONTRATO-APOSTILAS-001",
           "destinatario": {"cpf_cnpj": "11444777000161", "id_externo": "CLI-502", "ind_ie_dest": "9",
                            "email": "financeiro@cliente.com.br"},
           "itens": [{"codigo": "APOSTILA-01", "descricao": "APOSTILAS ESCOLARES", "ncm": "49011000", "unidade": "UN",
                      "origem": "0", "quantidade": "1", "valor_unitario": "13000.00"}],
           "pagamento": {"meio": "15"}, "natureza_operacao": "VENDA DE MERCADORIA", "ind_pres": "9",
           "tributacao_informada": "ICMS IMUNE / PIS/COFINS IMUNE",
           "programacao": {"dia": 5, "hora": "08:00", "data_inicio": "2026-01-01", "modo": "automatico"}},
    "NFSE": {"cnpj_emissor": "11222333000181", "modelo": "NFSE", "id_externo": "CONTRATO-001",
             "destinatario": {"cpf_cnpj": "11444777000161", "email": "financeiro@cliente.com.br"},
             "servico": "17.02", "valor": "1500.00",
             "programacao": {"dia": 5, "modo": "automatico", "descricao_complementar": "Referente ao mês"}},
    "65": {"cnpj_emissor": "11222333000181", "modelo": "65", "id_externo": "VENDA-BALCAO-001",
           "itens": [{"codigo": "P001", "quantidade": "1", "valor_unitario": "50.00"}], "pagamento": {"meio": "17"},
           "ind_pres": "1", "programacao": {"dia": 10, "modo": "aprovacao"}},
}


def requisitos(modelo: str | None = None) -> dict:
    out = {}
    for m, nome in MODELOS.items():
        if modelo and m != modelo:
            continue
        enviar = [{"campo": "cnpj_emissor", "obrigatorio": "sim", "descricao": "CNPJ da empresa que emite (o /v1/ping "
                   "lista os emissores cadastrados). Se ainda não estiver na Central, é cadastrada automaticamente "
                   "pela Receita no nota.preparar (chave de perfil admin; NF-e/NFC-e só de MS)."},
                  {"campo": "modelo", "obrigatorio": "sim", "descricao": f"{m} ({nome})."}]
        enviar += _PROGRAMACAO
        if m == "65":
            enviar += [{**c, "obrigatorio": "não (consumidor identificado)"} for c in _DEST] + _ITENS
        elif m == "55":
            enviar += _DEST + _DEST_NFE + _ITENS
        else:
            enviar += _DEST + _SERVICO
        out[m] = {"nome": nome, "enviar": enviar,
                  "na_central": _CENTRAL_COMUM + (_CENTRAL_NFSE if m == "NFSE" else _CENTRAL_NFE),
                  "exemplo": {"acao": "nota.preparar", "dados": EXEMPLOS[m]}}
    return {"modelos": out, "fluxo": [
        "1. nota.verificar com o pacote completo: volta pronto_para_emitir, faltando_da_origem e depende_da_central.",
        "2. Corrija o que está em faltando_da_origem e verifique de novo.",
        "3. nota.preparar grava destinatário, produtos e programação. O que depende da Central aparece no painel "
        "da Automação para a equipe resolver; não reenvie em repetição.",
        "4. A nota sai pela programação (dia/hora). Reenviar o mesmo id_externo atualiza a programação."]}


# ------------------------------------------------------------------------------- normalização do pacote
def _sem_acento(s: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _dec(v) -> Decimal | None:
    try:
        return ler_numero(v)
    except NumeroAmbiguo as e:
        from .automacao import Falha
        raise Falha(f"número: {e}") from None


def normalizar_pacote(d: dict, correcoes: list[str]) -> dict:
    """Ajustes de forma do pacote (o normalizar geral já tratou nomes de campo do primeiro nível)."""
    d = dict(d)
    dest = d.get("destinatario")
    if isinstance(dest, str):  # mandou só o documento
        d["destinatario"] = dest = {"cpf_cnpj": dest}
    if isinstance(dest, dict):
        novo = {}
        for k, v in dest.items():
            nome = str(k).strip().lower().replace(" ", "_")
            alvo = ALIAS_DESTINATARIO.get(nome, nome)
            if alvo != nome and alvo in dest:
                continue
            if alvo != str(k):
                correcoes.append(f"destinatario: campo '{k}' entendido como '{alvo}'")
            novo[alvo] = v.strip() if isinstance(v, str) else v
        if isinstance(novo.get("email"), str) and novo["email"] != novo["email"].lower():
            novo["email"] = novo["email"].lower()
        if isinstance(novo.get("uf"), str):
            novo["uf"] = novo["uf"].upper()
        d["destinatario"] = novo
    itens = d.get("itens")
    if isinstance(itens, dict):
        d["itens"] = itens = [itens]
    if isinstance(itens, list):
        lista = []
        for n, it in enumerate(itens, 1):
            if not isinstance(it, dict):
                lista.append(it)
                continue
            novo = {}
            for k, v in it.items():
                nome = str(k).strip().lower().replace(" ", "_")
                alvo = ALIAS_ITEM.get(nome, nome)
                if alvo != nome and alvo in it:
                    continue
                if alvo != str(k) and not (nome == "produto" and alvo == "codigo"):
                    correcoes.append(f"itens[{n}]: campo '{k}' entendido como '{alvo}'")
                novo[alvo] = v.strip() if isinstance(v, str) else v
            for campo in ("codigo", "ncm", "cest", "gtin", "origem", "unidade"):
                if isinstance(novo.get(campo), int) and not isinstance(novo[campo], bool):
                    novo[campo] = str(novo[campo])
            if isinstance(novo.get("ncm"), str) and not novo["ncm"].isdigit():
                limpo = limpar_documento(novo["ncm"])
                if limpo != novo["ncm"]:
                    novo["ncm"] = limpo
            if isinstance(novo.get("unidade"), str):
                novo["unidade"] = novo["unidade"].upper()
            for campo in ("quantidade", "valor_unitario", "desconto"):
                if isinstance(novo.get(campo), (int, float)) and not isinstance(novo[campo], bool):
                    novo[campo] = texto_numero(_dec(novo[campo]))
                if isinstance(novo.get(campo), str):
                    try:
                        v = ler_numero(novo[campo])
                    except NumeroAmbiguo as e:
                        from .automacao import Falha
                        raise Falha(f"itens[{n}].{campo}: {e}") from None
                    if v is not None and texto_numero(v) != novo[campo]:
                        if "," in novo[campo] or "R$" in novo[campo]:
                            correcoes.append(f"itens[{n}].{campo}: '{novo[campo]}' convertido para {v}")
                        novo[campo] = texto_numero(v)
            lista.append(novo)
        d["itens"] = lista
    pg = d.get("pagamento")
    if isinstance(pg, (str, int)):
        d["pagamento"] = pg = {"meio": str(pg)}
    if isinstance(pg, dict) and pg.get("meio") is not None:
        meio = str(pg["meio"]).strip()
        if meio.isdigit() and len(meio) == 1:
            meio = "0" + meio
        elif not meio.isdigit():
            cod = PAGAMENTO_NOMES.get(_sem_acento(meio).lower())
            if cod:
                correcoes.append(f"pagamento: '{pg['meio']}' entendido como {cod} ({TPAG[cod]})")
                meio = cod
        d["pagamento"] = {**pg, "meio": meio}
    prog = d.get("programacao") if isinstance(d.get("programacao"), dict) else {}
    juntos = {k: d[k] for k in CAMPOS_PROGRAMACAO if k in d}
    juntos.update(prog)
    if isinstance(juntos.get("dia"), str) and juntos["dia"].strip().isdigit():
        juntos["dia"] = int(juntos["dia"])
    if isinstance(juntos.get("modo"), str):
        from .automacao import MODO
        m = MODO.get(_sem_acento(juntos["modo"]).lower())
        if m and m != juntos["modo"]:
            correcoes.append(f"programacao.modo: '{juntos['modo']}' entendido como {m}")
            juntos["modo"] = m
    d["programacao"] = juntos
    for k in CAMPOS_PROGRAMACAO:
        d.pop(k, None)
    for campo in ("ind_pres", "ind_final", "finalidade"):
        if isinstance(d.get(campo), int):
            d[campo] = str(d[campo])
    return d


# ------------------------------------------------------------------------------- conferência
class _Lista:
    def __init__(self):
        self.itens: list[dict] = []

    def ok(self, item: str, mensagem: str):
        self.itens.append({"item": item, "ok": True, "mensagem": mensagem})

    def falta(self, item: str, mensagem: str, *, quem: str, campo: str | None = None, como: str | None = None,
              link: str | None = None, bloqueia: bool = True):
        self.itens.append({"item": item, "ok": False, "mensagem": mensagem, "quem": quem, "campo": campo,
                           "como_resolver": como, "link": link, "bloqueia": bloqueia})

    def tem(self, quem: str | None = None) -> bool:
        return any(not i["ok"] and i["bloqueia"] and (quem is None or i["quem"] == quem) for i in self.itens)


def _quem_bloqueio(msg: str) -> tuple[str, str | None, str]:
    """Classifica a recusa do motor/documento: quem resolve, onde e o que fazer."""
    m = msg.lower()
    if "regra" in m or "cst" in m or "csosn" in m or "cfop" in m or "alíquota" in m or "aliquota" in m:
        return ("central", LINK_REGRAS, "Cadastre e aprove a regra tributária desta operação (CFOP, CST/CSOSN, PIS e "
                "COFINS) em Cadastros › Regras fiscais. É decisão fiscal: a automação não cria nem aprova regra.")
    if "emitente" in m or "habilita" in m or "adaptador" in m or "matriz" in m or "uf do emitente" in m:
        return ("central", LINK_EMISSORES, "Complete o cadastro/habilitação do emissor na Central.")
    if "destinat" in m or "tomador" in m or "pagamento" in m or "item" in m or "valor" in m or "desconto" in m:
        return ("origem", None, "Corrija o dado no sistema de origem e envie de novo.")
    return ("central", None, "Confira na Central (detalhe na mensagem).")


def _produto_valido(em_id, cod: str, it: dict, existente: Product | None, lista: _Lista, n: int) -> dict | None:
    """Valida os campos do produto do item. Devolve os campos (já no formato da Central) ou None se faltar algo."""
    from .automacao import _erros_pydantic_lista
    from .fiscal import ProdutoIn, gtin_valido
    campos = {k: it[k] for k in CAMPOS_PRODUTO if it.get(k) not in (None, "")}
    if "valor_unitario" in campos:
        v = _dec(campos["valor_unitario"])
        if v is None or v <= 0:
            lista.falta(f"itens[{n}].valor_unitario", f"Item {n}: valor unitário inválido ({it.get('valor_unitario')})",
                        quem="origem", campo=f"itens[{n}].valor_unitario", como="Envie um número maior que zero.")
            return None
        campos["valor_unitario"] = v
    base = {}
    if existente:
        base = {k: getattr(existente, k) for k in ("descricao", "ncm", "unidade", "origem", "cest", "gtin",
                                                   "valor_unitario") if getattr(existente, k) not in (None, "")}
    try:
        p = ProdutoIn(issuer_id=em_id or uuid.uuid4(), codigo=cod, **{**base, **campos})
    except ValidationError as e:
        for msg in _erros_pydantic_lista(e):
            campo = msg.split(":", 1)[0].strip()
            lista.falta(f"itens[{n}].{campo}", f"Item {n} ({cod}): {msg}", quem="origem", campo=f"itens[{n}].{campo}",
                        como="Produto novo precisa de descricao, ncm (8 dígitos) e unidade." if not existente else None)
        return None
    if p.gtin and not gtin_valido(p.gtin):
        lista.falta(f"itens[{n}].gtin", f"Item {n} ({cod}): GTIN com dígito verificador inválido", quem="origem",
                    campo=f"itens[{n}].gtin")
        return None
    if not existente and not it.get("origem"):
        lista.itens.append({"item": f"itens[{n}].origem", "ok": True,
                            "mensagem": f"Item {n} ({cod}): origem não informada, usada 0 (nacional)"})
    return p.model_dump(exclude={"issuer_id"})


def _analisar(db, ctx, d: dict, avisos: list[str], correcoes: list[str]) -> tuple[dict, dict | None]:
    """Confere o pacote e sempre termina desfazendo tudo. Emissor ainda não cadastrado: é cadastrado numa transação
    desfeita, só para a conferência mostrar a nota inteira (o nota.preparar grava de verdade depois).
    Devolve (resultado, info do cadastro automático ou None)."""
    cnpj = limpar_documento(str(d.get("cnpj_emissor") or ""))
    modelo = str(d.get("modelo") or "").upper()
    auto, sp = None, None
    try:
        if len(cnpj) == 14 and modelo in MODELOS and not db.scalar(
                select(Issuer.id).where(Issuer.tenant_id == ctx.tenant_id, Issuer.cnpj == cnpj)):
            sp = db.begin_nested()
            _, auto = emissor_automatico(db, ctx, cnpj, modelo, avisos, consultar_ie=False)
        r = analisar(db, ctx, d, avisos, correcoes, emissor_auto=auto)
    finally:
        if sp is not None and sp.is_active:
            sp.rollback()
        db.rollback()
    return r, auto


def emissor_automatico(db, ctx, cnpj: str, modelo: str, avisos: list[str], *, consultar_ie: bool,
                       regime_informado: str | None = None) -> tuple:
    """Cadastra o emissor que ainda não existe, como a tela Cadastros › Emissores faz com o cartão CNPJ.

    Só chave de perfil admin (na tela, só administrador cadastra emissor). Dados da Receita; regime e CRT pela
    opção no Simples; nasce em produção quando o servidor libera (igual à tela), com a habilitação do modelo
    DF-e do pacote e, na NFS-e, os serviços sugeridos pelas atividades. Certificado e regra tributária
    continuam só pela tela. Sem commit: quem chama grava (nota.preparar) ou desfaz (conferência).
    `regime_informado` (opSimpNac 1, 2 ou 3, do cadastro do escritório) só vale quando a Receita não informa a
    opção pelo Simples — acontece com empresas do Lucro Presumido.
    Devolve (emissor, info); emissor None com info["motivo"], info["como"] e info["link"] quando não cadastra.
    """
    from ..config import get_settings
    from ..services import atividades, audit, cnpj_publico, inscricao_estadual
    from ..services.importer_cadastros import _CAMPOS_RECEITA_EMISSOR
    from .automacao import _erros_pydantic_lista
    from .cadastros import IssuerIn, habilitar_modelos, producao_liberada_no_servidor
    from .catalogo_nacional import atribuir_servicos

    def nao(motivo: str, como: str | None = None, link: str | None = LINK_EMISSORES):
        return None, {"motivo": motivo, "link": link, "como": como or "Cadastre a empresa em Cadastros › Emissores "
                      "e importe o certificado A1 pela tela. Depois clique em Reprocessar no painel da Automação."}

    if ctx.role != "admin":
        return nao("chave de perfil fiscal não cadastra emissor (na tela, só administrador cadastra)")
    s = get_settings()
    if not s.cnpj_consulta_habilitada:
        return nao("a consulta pública de CNPJ está desligada no servidor")
    try:
        rfb = cnpj_publico.consultar(cnpj, timeout=s.cnpj_consulta_timeout_s)
    except cnpj_publico.CnpjNaoEncontrado:
        return nao("CNPJ não encontrado na base pública da Receita",
                   "Confira o cnpj_emissor; se estiver certo, cadastre a empresa em Cadastros › Emissores.")
    except cnpj_publico.ConsultaIndisponivel:
        return nao("a consulta à Receita está indisponível agora", "Tente de novo em alguns minutos (Reprocessar).")
    uf = rfb.get("uf")
    quem_e = f"{rfb.get('razao_social')} ({rfb.get('municipio_nome') or '?'}/{uf or '?'})"
    sit = rfb.get("situacao_cadastral")
    if sit and sit != "ATIVA":
        return nao(f"{quem_e} está com situação {sit} na Receita", "Confira com o cliente antes de cadastrar.")
    from ..fiscal.catalogo import NFE_UFS, dfe_atende_uf
    if modelo in ("55", "65") and not dfe_atende_uf(modelo, uf):
        return nao(f"{quem_e}: a {MODELOS[modelo]} da Central ainda não atende empresa de {uf}",
                   f"A {MODELOS[modelo]} de empresa de {uf} depende de a Central ganhar a ligação com a SEFAZ-{uf}. "
                   "Por enquanto, emita esta nota fora da Central.", link=None)

    dados = {c: rfb[c] for c in _CAMPOS_RECEITA_EMISSOR if rfb.get(c)}
    dados["cnpj"] = cnpj
    regime_origem = "receita"
    if rfb.get("op_simples_nacional_sugerido"):
        dados["op_simples_nacional"] = rfb["op_simples_nacional_sugerido"]
    elif regime_informado in ("1", "2", "3"):
        dados["op_simples_nacional"], regime_origem = regime_informado, "cadastro do escritório"
    crt = ("4" if rfb.get("optante_mei") else "1" if rfb.get("optante_simples")
           else "3" if rfb.get("optante_simples") is False else None)
    if crt is None and regime_origem != "receita":
        crt = {"1": "3", "2": "4", "3": "1"}[regime_informado]
    if crt:
        dados["crt"] = crt
    analise = atividades.analisar(rfb.get("cnae"), rfb.get("cnae_descricao"), rfb.get("cnaes_secundarios") or [])
    info = {"criado": True, "razao_social": rfb.get("razao_social"), "municipio": rfb.get("municipio_nome"), "uf": uf,
            "crt": crt, "op_simples_nacional": dados.get("op_simples_nacional"), "regime_origem": regime_origem,
            "ie": None}
    if uf in NFE_UFS and (modelo in ("55", "65") or analise.get("precisa_ie")):
        info["ie"] = f"buscada na SEFAZ-{uf} quando o certificado A1 for enviado pela tela"
        if consultar_ie:  # com o certificado consulente da empresa, se houver (o do emissor ainda não existe)
            try:
                r = inscricao_estadual.consultar(db, ctx.tenant_id, cnpj, uf, None)
                if r.get("ie"):
                    dados["inscricao_estadual"] = r["ie"]
                    info["ie"] = f"{r['ie']} (SEFAZ-{uf}, consulta com o certificado de {r['consultado_com']})"
                else:
                    info["ie"] = f"SEFAZ-{uf}: {r['cstat']} — {r['motivo'] or 'sem inscrição habilitada'}"
            except inscricao_estadual.ConsultaIEIndisponivel:
                pass
    prod = producao_liberada_no_servidor()
    if prod:
        dados.update(ambiente="producao", emissao_api_confirmada=True)
    try:
        body = IssuerIn(**dados)
    except ValidationError as e:
        return nao(f"dados da Receita incompletos para o cadastro automático ({'; '.join(_erros_pydantic_lista(e))})")
    em = Issuer(tenant_id=ctx.tenant_id, **body.model_dump())
    if prod:
        em.producao_autorizada, em.producao_autorizada_por, em.producao_autorizada_em = True, ctx.user.id, utcnow()
    db.add(em)
    db.flush()
    feitos: list[str] = []
    if modelo in ("55", "65"):
        feitos, pend = habilitar_modelos(db, ctx, em, [modelo])
        avisos += [f"Emissor: habilitação {p}" for p in pend if f"Emissor: habilitação {p}" not in avisos]
    servicos = 0
    if modelo == "NFSE" and analise.get("servicos_sugeridos"):
        servicos = atribuir_servicos(db, ctx.tenant_id, em, [x["codigo"] for x in analise["servicos_sugeridos"]])["criados"]
    audit.registrar(db, "emissor.criado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer",
                    entidade_id=em.id, detalhes={"ambiente": em.ambiente, "producao_autorizada": em.producao_autorizada,
                                                 "origem": "automacao", "habilitacoes": feitos, "servicos": servicos})
    aviso = ("Emissor: regime e CRT sugeridos pela opção no Simples na Receita — confira com o contador"
             if regime_origem == "receita" else
             "Emissor: a Receita não informa a opção pelo Simples; regime e CRT vieram do cadastro do escritório")
    if dados.get("op_simples_nacional") and aviso not in avisos:
        avisos.append(aviso)
    info.update(id=str(em.id), ambiente=em.ambiente, producao_autorizada=em.producao_autorizada, habilitacoes=feitos,
                servicos_atribuidos=servicos)
    return em, info


def analisar(db, ctx, d: dict, avisos: list[str], correcoes: list[str], emissor_auto: dict | None = None) -> dict:
    """Confere o pacote e monta a nota de teste sem gravar. Devolve o resultado e o contexto para gravar."""
    from ..services import programacao_dfe
    from ..services.importer_cadastros import COLUNAS, _Receita, confirmar_tomadores, validar_tomadores
    from .automacao import Falha, _hoje, _servico, _texto
    from .recorrencias import RuleIn

    lista = _Lista()
    modelo = str(d.get("modelo") or "").upper()
    ctxo: dict = {"modelo": modelo, "emissor": None, "simulacao_ok": False, "produtos": {}, "destinatario": None}
    if modelo not in MODELOS:
        lista.falta("modelo", "modelo: informe NFSE (NFS-e), 55 (NF-e) ou 65 (NFC-e)", quem="origem", campo="modelo",
                    como="Para CT-e/MDF-e use programacao.salvar com o bloco de transporte.")
        return _saida(lista, ctxo, d)
    nome = MODELOS[modelo]

    # ---------------- emissor
    cnpj = limpar_documento(str(d.get("cnpj_emissor") or ""))
    em = None
    if len(cnpj) != 14:
        lista.falta("emissor", "cnpj_emissor: informe o CNPJ (14 dígitos) da empresa que emite", quem="origem",
                    campo="cnpj_emissor", como="O /v1/ping lista os emissores cadastrados na Central.")
    else:
        em = db.scalar(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id, Issuer.cnpj == cnpj))
        auto = emissor_auto or {}
        if not em:
            lista.falta("emissor", f"Emissor {cnpj} não cadastrado na Central"
                        + (f": {auto['motivo']}" if auto.get("motivo") else ""), quem="central",
                        link=auto["link"] if "link" in auto else LINK_EMISSORES,
                        como=auto.get("como") or "Cadastre a empresa em Cadastros › Emissores e importe o certificado "
                        "A1 pela tela. Depois clique em Reprocessar no painel da Automação.")
        elif not em.ativo:
            lista.falta("emissor", f"Emissor {em.razao_social} está inativo", quem="central", link=LINK_EMISSORES,
                        como="Reative o emissor em Cadastros › Emissores.")
            em = None
        elif auto.get("criado"):
            ctxo["emissor"] = em
            lista.ok("emissor", f"Emissor ainda não cadastrado: o nota.preparar cadastra pela Receita — {em.razao_social} "
                     f"({em.municipio_nome}/{em.uf}), {em.ambiente}, CRT {em.crt or '?'}"
                     + (f"; inscrição estadual {auto['ie']}" if auto.get("ie") else ""))
        else:
            ctxo["emissor"] = em
            lista.ok("emissor", f"Emissor: {em.razao_social} ({em.ambiente})")

    # ---------------- código da programação
    ext = str(d.get("id_externo") or "").strip()
    if not ext:
        lista.falta("id_externo", "id_externo: obrigatório (código da cobrança/contrato no seu sistema)", quem="origem",
                    campo="id_externo", como="Use sempre o mesmo código: reenviar atualiza a programação.")
    elif len(ext) > 60:
        lista.falta("id_externo", "id_externo: no máximo 60 caracteres", quem="origem", campo="id_externo")

    # ---------------- destinatário
    dest = d.get("destinatario") if isinstance(d.get("destinatario"), dict) else {}
    doc = limpar_documento(str(dest.get("cpf_cnpj") or ""))
    tipo = tipo_documento(doc) if doc else None
    existente = None
    if not dest:
        if modelo in ("NFSE", "55"):
            lista.falta("destinatario", f"{nome}: envie o bloco destinatario com cpf_cnpj", quem="origem",
                        campo="destinatario", como="Ex.: \"destinatario\": {\"cpf_cnpj\": \"...\", \"email\": \"...\"}")
    elif not doc and not dest.get("nif"):
        lista.falta("destinatario.cpf_cnpj", "destinatario.cpf_cnpj: obrigatório (ou nif para exterior)", quem="origem",
                    campo="destinatario.cpf_cnpj")
    elif doc and not tipo:
        lista.falta("destinatario.cpf_cnpj", f"destinatario.cpf_cnpj: CPF/CNPJ inválido ({dest.get('cpf_cnpj')})",
                    quem="origem", campo="destinatario.cpf_cnpj", como="Confira os dígitos verificadores.")
    else:
        if em and doc:
            existente = db.scalar(select(Customer).where(Customer.tenant_id == ctx.tenant_id,
                                                         Customer.issuer_id == em.id, Customer.documento == doc))
        if tipo == "CPF" and not dest.get("razao_social") and not existente:
            lista.falta("destinatario.razao_social", "destinatario.razao_social: obrigatório para CPF", quem="origem",
                        campo="destinatario.razao_social")
        if modelo == "55":
            _ie_nfe(d, dest, tipo, existente, lista, correcoes)
        if tipo == "CNPJ" and not em:
            # sem emissor não dá para gravar; ainda assim confere o CNPJ na Receita para a origem saber se está certo
            avs: list[str] = []
            rfb = _Receita(True, 10.0).cnpj(doc, avs)
            if rfb:
                sit = rfb.get("situacao_cadastral")
                lista.ok("destinatario", f"Destinatário na Receita: {rfb.get('razao_social')} — "
                         f"{rfb.get('municipio_nome') or ''}/{rfb.get('uf') or ''}" + (f" ({sit})" if sit else ""))
            avisos += [f"Destinatário: {a}" for a in avs]

    # ---------------- itens / serviço
    itens_ok: list[dict] = []
    if modelo in ("55", "65"):
        itens = d.get("itens")
        if not isinstance(itens, list) or not itens:
            lista.falta("itens", f"{nome}: envie ao menos um item em itens", quem="origem", campo="itens",
                        como="Cada item: codigo, quantidade, valor_unitario e, se o produto for novo, descricao, ncm e unidade.")
        else:
            for n, it in enumerate(itens, 1):
                if not isinstance(it, dict):
                    lista.falta(f"itens[{n}]", f"itens[{n}]: cada item deve ser um objeto", quem="origem", campo=f"itens[{n}]")
                    continue
                cod = str(it.get("codigo") or "").strip()
                if not cod:
                    lista.falta(f"itens[{n}].codigo", f"Item {n}: codigo do produto obrigatório", quem="origem",
                                campo=f"itens[{n}].codigo")
                    continue
                qtd = _dec(it.get("quantidade"))
                if qtd is None or qtd <= 0:
                    lista.falta(f"itens[{n}].quantidade", f"Item {n} ({cod}): quantidade obrigatória e maior que zero",
                                quem="origem", campo=f"itens[{n}].quantidade")
                    continue
                prod = db.scalar(select(Product).where(Product.issuer_id == em.id, Product.codigo == cod)) if em else None
                campos = _produto_valido(em.id if em else None, cod, it, prod, lista, n)
                if campos is None:
                    continue
                if not campos.get("valor_unitario"):
                    lista.falta(f"itens[{n}].valor_unitario", f"Item {n} ({cod}): valor_unitario obrigatório",
                                quem="origem", campo=f"itens[{n}].valor_unitario")
                    continue
                desc = _dec(it.get("desconto")) or Decimal("0")
                itens_ok.append({"n": n, "codigo": cod, "existe": bool(prod), "campos": campos, "quantidade": qtd,
                                 "valor_unitario": campos["valor_unitario"], "desconto": desc,
                                 "novo_dado": any(k in it for k in CAMPOS_PRODUTO if k != "valor_unitario")})
        pg = d.get("pagamento") if isinstance(d.get("pagamento"), dict) else {}
        meio = str(pg.get("meio") or "")
        if not meio:
            lista.falta("pagamento.meio", "pagamento.meio: obrigatório", quem="origem", campo="pagamento.meio",
                        como="Códigos: " + ", ".join(f"{k} = {v}" for k, v in TPAG.items()))
        elif meio not in TPAG:
            lista.falta("pagamento.meio", f"pagamento.meio {meio} não reconhecido", quem="origem", campo="pagamento.meio",
                        como="Códigos: " + ", ".join(f"{k} = {v}" for k, v in TPAG.items()))
        elif meio == "99" and not pg.get("descricao"):
            lista.falta("pagamento.descricao", "pagamento.descricao: obrigatória quando meio = 99 (outros)", quem="origem",
                        campo="pagamento.descricao")
        if d.get("ind_pres") not in (None, "") and str(d["ind_pres"]) not in IND_PRES:
            lista.falta("ind_pres", f"ind_pres {d['ind_pres']} inválido", quem="origem", campo="ind_pres",
                        como="Use: " + ", ".join(f"{k} = {v}" for k, v in IND_PRES.items()))
        elif d.get("ind_pres") in (None, "") and modelo == "55":
            avisos.append("ind_pres não informado: usado 1 (presencial). Venda pela internet = 2; não presencial = 9")
        if not d.get("natureza_operacao"):
            avisos.append("natureza_operacao não informada: VENDA DE MERCADORIA")
    else:
        if not d.get("servico"):
            lista.falta("servico", "servico: código do serviço obrigatório (ex.: 17.02)", quem="origem", campo="servico")
        v = _dec(d.get("valor"))
        if v is None or v <= 0:
            lista.falta("valor", "valor: obrigatório e maior que zero", quem="origem", campo="valor")
        elif em and d.get("servico"):
            try:
                ctxo["servico"] = _servico(db, em, d["servico"])
                lista.ok("servico", f"Serviço: {ctxo['servico'].nome}")
            except Falha as e:
                ambig = "ambíguo" in str(e)
                lista.falta("servico", str(e), quem="origem" if ambig else "central",
                            link=None if ambig else LINK_SERVICOS,
                            como=("Envie o código com 6 dígitos (ex.: 170201)." if ambig else
                                  "Ativar um serviço no emissor muda a tributação: cadastre em Cadastros › Serviços "
                                  "e depois clique em Reprocessar no painel."))

    # ---------------- programação (formato)
    prog = d.get("programacao") or {}
    if prog.get("dia") in (None, ""):
        lista.falta("programacao.dia", "programacao.dia: dia do mês da emissão obrigatório (1 a 31)", quem="origem",
                    campo="programacao.dia")
    else:
        try:
            RuleIn(issuer_id=uuid.uuid4(), modelo=modelo, external_id=ext or "x",
                   **{k: v for k, v in prog.items() if k in RuleIn.model_fields and k != "data_inicio"},
                   data_inicio=prog.get("data_inicio") or _hoje())
        except ValidationError as e:
            from .automacao import _erros_pydantic_lista
            for msg in _erros_pydantic_lista(e):
                lista.falta("programacao", f"programacao: {msg}", quem="origem", campo="programacao")
    if not prog.get("modo"):
        avisos.append("programacao.modo não informado: aprovacao (cada nota espera aprovação na tela). "
                      "Para sair sozinha na data, envie modo = automatico")

    # ---------------- prontidão na Central
    if em:
        cert = db.scalar(select(Certificate).where(Certificate.issuer_id == em.id, Certificate.ativo.is_(True))
                         .order_by(Certificate.not_after.desc()))
        if not cert:
            lista.falta("certificado", "Emissor sem certificado A1", quem="central", link=LINK_EMISSORES,
                        como="Importe o certificado pela tela Cadastros › Emissores (nunca pela automação).")
        elif cert.not_after < utcnow():
            lista.falta("certificado", f"Certificado vencido em {cert.not_after:%d/%m/%Y}", quem="central",
                        link=LINK_EMISSORES, como="Importe o certificado novo em Cadastros › Emissores.")
        else:
            lista.ok("certificado", f"Certificado válido até {cert.not_after:%d/%m/%Y}")
        if modelo in ("55", "65"):
            from ..fiscal import dfe
            for e in dfe.validar_emitente(em, modelo):
                if "Inscrição estadual" in e and em.uf in ("MS", "SP"):
                    como = (f"Envie o certificado A1 em Cadastros › Emissores: a Central busca a IE na SEFAZ-{em.uf} "
                            "na hora.")
                elif "UF do emitente" in e:
                    como = f"A {nome} da Central atende hoje empresas de MS e SP (NF-e)."
                else:
                    como = "Complete em Cadastros › Emissores."
                lista.falta("emissor", e, quem="central", link=LINK_EMISSORES, como=como)
            try:
                programacao_dfe.checar_modelo(db, em, modelo)
            except BloqueioFiscal as e:
                lista.falta("habilitacao", str(e), quem="central", link=LINK_REVISAO,
                            como=f"Habilite a {nome} para este emissor (Administração).")
        if em.ambiente != "producao":
            lista.falta("producao", f"Emissor em ambiente {em.ambiente}: as notas não têm valor fiscal", quem="central",
                        link=LINK_REVISAO, como="Habilite a empresa em Administração › Revisão para produção.")
        else:
            lista.ok("producao", "Emissor em produção")

    # ---------------- nota de teste (transação desfeita)
    if em and not lista.tem("origem") and not any(not i["ok"] and i["item"] in ("emissor", "habilitacao", "servico")
                                                   for i in lista.itens):
        sp = db.begin_nested()
        try:
            c = None
            if dest:
                permitidos = {x[0] for x in COLUNAS["tomadores"]}
                reg = {k: _texto(v) for k, v in dest.items() if k in permitidos and v not in (None, "")}
                reg.update(_linha=1, cnpj_emissor=em.cnpj)
                linha = validar_tomadores(db, ctx.tenant_id, [reg])["linhas"][0]
                avisos += [f"Destinatário: {a}" for a in linha["avisos"]]
                if linha["erros"]:
                    for e in linha["erros"]:
                        lista.falta("destinatario", f"Destinatário: {e}", quem="origem", campo="destinatario")
                    raise _Parar()
                faltando = [x for x in ("logradouro", "bairro", "municipio_ibge", "uf")
                            if not (linha["dados"] or {}).get(x)] if modelo == "55" else []
                if faltando:
                    lista.falta("destinatario.endereco", "Destinatário sem endereço completo: " + ", ".join(faltando),
                                quem="origem", campo="destinatario", como="Envie cep, logradouro, numero, bairro, "
                                "municipio_ibge e uf (CNPJ: confira o cadastro na Receita).")
                    raise _Parar()
                confirmar_tomadores(db, ctx.tenant_id, [linha], False)
                db.flush()
                dd = linha["dados"]
                cond = Customer.documento == dd["documento"] if dd.get("documento") else Customer.nif == dd.get("nif")
                c = db.scalar(select(Customer).where(Customer.issuer_id == em.id, cond))
                ctxo["destinatario"] = {"acao": linha["acao"], "razao_social": c.razao_social, "receita": linha["receita"]}
                lista.ok("destinatario", f"Destinatário: {c.razao_social} — {c.municipio_nome or ''}/{c.uf or ''} "
                         f"({'já cadastrado' if linha['acao'] == 'atualizar' else 'será cadastrado'}"
                         + (", dados da Receita" if linha["receita"] else "") + ")")
            if modelo == "NFSE":
                _nota_teste_nfse(db, em, c, ctxo, d, lista)
            else:
                _nota_teste_dfe(db, ctx, em, c, modelo, itens_ok, d, lista, ctxo)
        except _Parar:
            pass
        finally:
            sp.rollback()
    return _saida(lista, ctxo, d)


class _Parar(Exception):
    pass


def _ie_nfe(d: dict, dest: dict, tipo: str | None, existente: Customer | None, lista: _Lista, correcoes: list[str]):
    ie = str(dest.get("inscricao_estadual") or "").strip().upper()
    ind = str(dest.get("ind_ie_dest") or "").strip()
    if not ind:
        if ie and ie != "ISENTO":
            ind = "1"
            correcoes.append("destinatario.ind_ie_dest: 1 (contribuinte), porque veio a inscrição estadual")
        elif ie == "ISENTO":
            ind = "2"
            correcoes.append("destinatario.ind_ie_dest: 2 (contribuinte isento), porque a inscrição veio ISENTO")
        elif tipo == "CPF":
            ind = "9"
            correcoes.append("destinatario.ind_ie_dest: 9 (não contribuinte), pessoa física sem inscrição estadual")
        elif existente and existente.ind_ie_dest:
            ind = existente.ind_ie_dest
        else:
            lista.falta("destinatario.ind_ie_dest", "Destinatário CNPJ sem inscrição estadual e sem ind_ie_dest",
                        quem="origem", campo="destinatario.ind_ie_dest",
                        como="Envie a inscricao_estadual se for contribuinte do ICMS, ou ind_ie_dest = 9 se não for "
                        "(ex.: escola, prestador de serviço), ou 2 se for contribuinte isento.")
            return
        dest["ind_ie_dest"] = ind
    if ind not in ("1", "2", "9"):
        lista.falta("destinatario.ind_ie_dest", f"destinatario.ind_ie_dest {ind} inválido (use 1, 2 ou 9)", quem="origem",
                    campo="destinatario.ind_ie_dest")
        return
    if ind == "1" and not ie and not (existente and existente.inscricao_estadual):
        lista.falta("destinatario.inscricao_estadual", "ind_ie_dest 1 (contribuinte) exige a inscrição estadual",
                    quem="origem", campo="destinatario.inscricao_estadual")
    if ind == "9":
        if d.get("ind_final") in (None, ""):
            d["ind_final"] = "1"
            correcoes.append("ind_final: 1 (consumidor final), obrigatório para destinatário não contribuinte "
                             "(a SEFAZ recusa o contrário)")
        elif str(d["ind_final"]) != "1":
            lista.falta("ind_final", "Destinatário não contribuinte (ind_ie_dest 9) exige ind_final = 1", quem="origem",
                        campo="ind_final")


def _nota_teste_nfse(db, em: Issuer, c: Customer | None, ctxo: dict, d: dict, lista: _Lista):
    from ..services.dps import leiaute, validar_snapshot
    from ..services.emission import montar_snapshot
    from .automacao import _hoje
    s = ctxo.get("servico")
    if not c or not s:
        return
    hoje = _hoje()
    valor = _dec(d.get("valor"))
    desc = (d.get("programacao") or {}).get("descricao_complementar")
    sn = montar_snapshot(em, c, s, valor, hoje.replace(day=1), hoje, desc)
    erros = validar_snapshot(sn, leiaute_dps=leiaute("producao"))
    for e in erros:
        origem = "tomador" in e.lower() or "e0235" in e.lower()
        lista.falta("nota_teste", f"Nota de teste: {e}", quem="origem" if origem else "central",
                    link=None if origem else LINK_EMISSORES,
                    como="Corrija o cadastro do tomador na origem." if origem else "Corrija o cadastro na Central.")
    if not erros:
        ctxo["simulacao_ok"] = True
        ctxo["valor"] = valor
        lista.ok("nota_teste", f"Nota de teste da NFS-e validada (valor {valor})")


def _nota_teste_dfe(db, ctx, em: Issuer, c: Customer | None, modelo: str, itens_ok: list[dict], d: dict, lista: _Lista,
                    ctxo: dict):
    from ..fiscal import dfe
    from ..services import programacao_dfe
    if modelo == "55" and not c:
        return
    itens = []
    for it in itens_ok:
        p = db.scalar(select(Product).where(Product.issuer_id == em.id, Product.codigo == it["codigo"]))
        if p is None:
            p = Product(tenant_id=ctx.tenant_id, issuer_id=em.id, codigo=it["codigo"])
            db.add(p)
        for k, v in it["campos"].items():
            setattr(p, k, v)
        db.flush()
        ctxo["produtos"][it["codigo"]] = "atualizar" if it["existe"] else "criar"
        itens.append({"product_id": str(p.id), "quantidade": str(it["quantidade"]),
                      "valor_unitario": str(it["valor_unitario"]), "desconto": str(it["desconto"])})
    if not itens:
        return
    try:
        dados = programacao_dfe.normalizar(modelo, {"itens": itens, **{k: d[k] for k in (
            "pagamento", "natureza_operacao", "operacao", "finalidade", "ind_pres", "ind_final", "info_adicional")
            if d.get(k) not in (None, "")}})
        doc = programacao_dfe._criar(db, em, modelo, c.id if c else None, dados, None, None)
        erros = dfe.validar_negocio(db, doc)
        if erros:
            raise BloqueioFiscal("; ".join(erros))
    except BloqueioFiscal as e:
        msg = str(e)
        quem, link, como = _quem_bloqueio(msg)
        if quem == "central" and link == LINK_REGRAS and d.get("tributacao_informada"):
            como += f" A origem informou: {d['tributacao_informada']}."
        lista.falta("regra_tributaria" if link == LINK_REGRAS else "nota_teste", f"Nota de teste: {msg}", quem=quem,
                    link=link, como=como)
        return
    calc = []
    for it in dfe.itens_de(db, doc):
        regra = (it.trilha or [""])[0]
        calc.append({"item": it.n_item, "codigo": it.codigo, "cfop": it.cfop, "valor": str(it.valor_bruto),
                     "regra": regra.split(", CFOP")[0] if regra else None})
    ctxo.update(simulacao_ok=True, valor=Decimal(doc.valor_total or 0), itens_calculados=calc)
    lista.ok("nota_teste", f"Nota de teste montada: valor R$ {doc.valor_total}; tributos calculados pela regra "
             "aprovada (CFOP " + ", ".join(sorted({x['cfop'] for x in calc if x['cfop']})) + ")")


def _saida(lista: _Lista, ctxo: dict, d: dict) -> dict:
    falt = [i for i in lista.itens if not i["ok"]]
    pend = [{k: i.get(k) for k in ("item", "mensagem", "quem", "campo", "como_resolver", "link")}
            for i in falt if i["bloqueia"]]
    # o que impede montar a nota vem primeiro (é o que trava a programação)
    pend.sort(key=lambda p: p["item"] not in TRAVA_PROGRAMACAO)
    return {
        "modelo": ctxo.get("modelo"), "modelo_nome": MODELOS.get(ctxo.get("modelo") or "", None),
        "pronto_para_emitir": not lista.tem(),
        "checklist": lista.itens,
        "faltando_da_origem": [p for p in pend if p["quem"] == "origem"],
        "depende_da_central": [p for p in pend if p["quem"] == "central"],
        "valor_calculado": str(ctxo["valor"]) if ctxo.get("valor") is not None else None,
        "itens_calculados": ctxo.get("itens_calculados"),
        "_ctx": ctxo,
    }


# ------------------------------------------------------------------------------- comandos
def nota_requisitos(db, ctx, d, aplicar, avisos):
    m = str(d.get("modelo") or "").upper() or None
    if m and m not in MODELOS:
        from .automacao import Falha
        raise Falha("modelo: use NFSE, 55 ou 65 (ou não informe, para ver todos)")
    return {"resultado": requisitos(m)}


def nota_verificar(db, ctx, d, aplicar, avisos):
    correcoes: list[str] = []
    d = normalizar_pacote(d, correcoes)
    r, _ = _analisar(db, ctx, d, avisos, correcoes)
    r.pop("_ctx", None)
    return {"acao_feita": "verificado", **r, "_correcoes": correcoes, "_dados_normalizados": d}


def nota_preparar(db, ctx, d, aplicar, avisos):
    """Confere e grava emissor (se ainda não existe), destinatário, produtos e programação.
    Sem gravar nada quando falta dado da origem."""
    from .automacao import Falha, _cliente_salvar, _produto_salvar, _programacao_salvar
    correcoes: list[str] = []
    d = normalizar_pacote(d, correcoes)
    r, auto = _analisar(db, ctx, d, avisos, correcoes)
    cx = r.pop("_ctx")
    em: Issuer | None = cx.get("emissor")
    extra = {**r, "correcoes": correcoes, "_dados_normalizados": d}
    if r["faltando_da_origem"]:
        p = r["faltando_da_origem"]
        raise Falha(f"Faltam dados do sistema de origem ({len(p)}): " + "; ".join(x["mensagem"] for x in p[:5]),
                    extra={**extra, "orientacao": {
                        "quem": "origem", "link": None,
                        "texto": "Nada foi gravado. O sistema de origem deve completar o pacote (veja faltando_da_origem) "
                                 "e enviar de novo."}})
    if em is None:
        p = r["depende_da_central"]
        raise Falha("Depende da Central: " + "; ".join(x["mensagem"] for x in p[:3]),
                    extra={**extra, "orientacao": {"quem": "central", "link": p[0]["link"] if p else LINK_EMISSORES,
                                                   "texto": (p[0]["como_resolver"] if p else None)
                                                   or "Cadastre o emissor na Central e clique em Reprocessar."}})
    if not aplicar:
        return {"acao_feita": "simulado", **r, "_correcoes": correcoes, "_dados_normalizados": d,
                "gravado": None, "mensagem": "Simulação: nada foi gravado."
                + (" O emissor seria cadastrado automaticamente pela Receita." if auto and auto.get("criado") else "")}

    gravado: dict = {"emissor": None, "destinatario": None, "produtos": [], "programacao": None}
    if auto and auto.get("criado"):
        # cadastra o emissor de verdade (agora com a consulta da IE) e refaz a conferência com ele gravado
        av: list[str] = []  # o emissor da conferência foi desfeito: usa o CNPJ do pacote
        em, info = emissor_automatico(db, ctx, limpar_documento(str(d.get("cnpj_emissor") or "")), cx["modelo"], av,
                                      consultar_ie=True)
        if em is None:
            db.rollback()
            raise Falha(f"Cadastro automático do emissor não foi feito: {info['motivo']}",
                        extra={**extra, "orientacao": {"quem": "central", "link": info.get("link"), "texto": info["como"]}})
        db.commit()
        gravado["emissor"] = {"id": info["id"], "acao_feita": "criar", "razao_social": info["razao_social"],
                              "ambiente": info["ambiente"], "producao_autorizada": info["producao_autorizada"],
                              "crt": info["crt"], "inscricao_estadual": info["ie"], "habilitacoes": info["habilitacoes"]}
        co: list[str] = []
        r, _ = _analisar(db, ctx, d, av, co)
        avisos += [a for a in av if a not in avisos]
        correcoes += [c for c in co if c not in correcoes]
        cx = r.pop("_ctx")
        em = cx.get("emissor")
        extra = {**r, "correcoes": correcoes, "_dados_normalizados": d, "gravado": gravado}
        if em is None:  # não deve acontecer: acabou de ser gravado
            raise Falha("Emissor cadastrado, mas não foi encontrado na conferência", extra=extra)
    dest = d.get("destinatario") or {}
    try:
        if dest:
            out = _cliente_salvar(db, ctx, {**{k: v for k, v in dest.items() if k in CAMPOS_DESTINATARIO},
                                            "cnpj_emissor": em.cnpj}, True, avisos)
            gravado["destinatario"] = {"id": out.get("id"), "acao_feita": out.get("acao_feita")}
        for it in d.get("itens") or []:
            if not isinstance(it, dict) or not any(k in it for k in CAMPOS_PRODUTO if k != "valor_unitario"):
                continue  # item só referencia produto já cadastrado
            out = _produto_salvar(db, ctx, {"cnpj_emissor": em.cnpj, "codigo": it.get("codigo"),
                                            **{k: it[k] for k in CAMPOS_PRODUTO if it.get(k) not in (None, "")}},
                                  True, avisos)
            gravado["produtos"].append({"codigo": it.get("codigo"), "id": out.get("id"), "acao_feita": out.get("acao_feita")})
    except (Falha, HTTPException, ValidationError, BloqueioFiscal) as e:
        db.rollback()
        msg = e.detail if isinstance(e, HTTPException) else str(e)
        raise Falha(f"Falha ao gravar o cadastro: {msg}", extra={**extra, "gravado": gravado}) from None

    if not cx.get("simulacao_ok"):
        p = r["depende_da_central"] or [{"mensagem": "Nota de teste não montada", "link": None, "como_resolver": None}]
        raise Falha("Cadastro gravado; a programação depende da Central: " + "; ".join(x["mensagem"] for x in p[:3]),
                    extra={**extra, "gravado": gravado, "orientacao": {
                        "quem": "central", "link": p[0].get("link"),
                        "texto": (p[0].get("como_resolver") or "Resolva na Central")
                        + " Depois clique em Reprocessar: a programação é criada com os dados já recebidos."}})

    prog = dict(d.get("programacao") or {})
    dados_prog = {"cnpj_emissor": em.cnpj, "id_externo": d["id_externo"], "modelo": cx["modelo"], **prog}
    if dest:
        dados_prog["cliente"] = limpar_documento(str(dest.get("cpf_cnpj") or "")) or dest.get("id_externo")
    if cx["modelo"] == "NFSE":
        dados_prog.update(servico=d.get("servico"), valor=str(_dec(d.get("valor"))))
    else:
        dados_prog["itens"] = [{"produto": it.get("codigo"), "quantidade": str(_dec(it.get("quantidade"))),
                                **({"valor_unitario": str(_dec(it["valor_unitario"]))} if it.get("valor_unitario") else {}),
                                **({"desconto": str(_dec(it["desconto"]))} if it.get("desconto") else {})}
                               for it in d.get("itens") or [] if isinstance(it, dict)]
        for k in ("pagamento", "natureza_operacao", "operacao", "finalidade", "ind_pres", "ind_final", "info_adicional"):
            if d.get(k) not in (None, ""):
                dados_prog[k] = d[k]
    try:
        out = _programacao_salvar(db, ctx, dados_prog, True, avisos)
    except (Falha, HTTPException, ValidationError, BloqueioFiscal) as e:
        db.rollback()
        msg = e.detail if isinstance(e, HTTPException) else str(e)
        raise Falha(f"Cadastro gravado, mas a programação foi recusada: {msg}",
                    extra={**extra, "gravado": gravado}) from None
    correcoes += out.pop("_correcoes", [])
    regra = db.get(RecurrenceRule, uuid.UUID(out["id"]))
    gravado["programacao"] = {"id": out["id"], "acao_feita": out.get("acao_feita"), "modo": regra.modo,
                              "producao_autorizada": regra.producao_autorizada}
    return {"acao_feita": "preparado", **r, "_correcoes": correcoes, "_dados_normalizados": d, "gravado": gravado,
            "id": out["id"], "proximas": out.get("proximas"), "producao_autorizada": regra.producao_autorizada,
            "emissao": _como_sai(em, regra, out.get("proximas") or [], r)}


def _como_sai(em: Issuer, regra: RecurrenceRule, proximas: list[dict], r: dict) -> str:
    if r["depende_da_central"]:
        return "Ainda não emite: " + "; ".join(p["mensagem"] for p in r["depende_da_central"][:3])
    if em.ambiente != "producao":
        return f"Emissor em {em.ambiente}: as notas não têm valor fiscal."
    if not regra.producao_autorizada:
        return "Programação aguardando autorização de produção (Administração › Revisão para produção)."
    validas = [p for p in proximas if not p.get("pulada")]
    passou = validas[0] if validas and validas[0].get("horario_passou") else None
    prox = next((p for p in validas if not p.get("horario_passou")), None)
    quando = (f"{dt.date.fromisoformat(prox['data']):%d/%m/%Y} às {prox['hora']}" if prox else "na próxima data")
    if passou:
        espera = ("vai aguardar aprovação na tela" if regra.politica_atraso == "aprovacao"
                  else "vai ficar bloqueada, para vocês reprocessarem")
        return (f"O horário de hoje ({passou['hora']}) já passou: a nota de hoje {espera}. Depois, "
                + (f"emissão automática em {quando}." if regra.modo == "automatico"
                   else f"a nota de {quando} também aguarda aprovação."))
    if regra.modo == "automatico":
        return f"Emissão automática em {quando}."
    return f"A nota de {quando} vai aguardar aprovação na tela (modo aprovação)."

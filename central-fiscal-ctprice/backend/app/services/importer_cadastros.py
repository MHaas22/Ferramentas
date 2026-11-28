"""Importação de cadastros (emissores e tomadores) por planilha.

O fluxo é separado da origem dos dados, para que a planilha possa ser trocada por uma integração:

    registros (list[dict] campo -> texto)  ->  validar_*()  ->  prévia por linha  ->  confirmar_*()

Hoje `ler_planilha()` produz os registros a partir de .xlsx/.csv. Uma integração futura só precisa
entregar a mesma lista de dicionários (com os nomes de campo de COLUNAS) e reaproveita a validação,
a busca na Receita e a gravação.

Regras:
- Emissor é atualizado pelo CNPJ; tomador, pelo CPF/CNPJ (ou NIF) dentro do emissor. Nada é duplicado.
- Célula vazia não apaga o que já está cadastrado.
- CNPJ: campos vazios são completados pelo cartão CNPJ (BrasilAPI → CNPJá). CPF: preenchimento manual;
  só o CEP completa o endereço (ViaCEP).
- Certificado digital, ambiente e autorização de produção NÃO entram por planilha.
"""
from __future__ import annotations

import io
import re
from decimal import Decimal, InvalidOperation
from typing import Callable

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..fiscal import lista_servicos
from ..models import Customer, Issuer
from ..security import cnpj_valido, limpar_documento, tipo_documento
from . import cnpj_publico
from .importer import ArquivoInvalido, _cell_str, _simnao, ler_arquivo

TIPOS = ("emissores", "tomadores")
MAX_CONSULTAS_RECEITA = 300

# (campo, obrigatório, descrição, exemplo)
COLUNAS: dict[str, list[tuple[str, bool, str, str]]] = {
    "emissores": [
        ("cnpj", True, "CNPJ do emissor (14 dígitos). É a chave: se já existir, o cadastro é atualizado.", "33000167000101"),
        ("razao_social", False, "Razão social. Vazio: vem da Receita pelo CNPJ.", ""),
        ("nome_fantasia", False, "Nome fantasia. Vazio: vem da Receita.", ""),
        ("inscricao_municipal", False, "Inscrição municipal (IM).", "123456"),
        ("enviar_im_prestador", False, "SIM para enviar a IM na nota. Só marque se a IM estiver no CNC NFS-e do "
                                       "município (senão a SEFIN recusa com E0120). Padrão: NAO.", "NAO"),
        ("op_simples_nacional", True, "Regime: 1 ou NAO OPTANTE; 2 ou MEI; 3 ou ME/EPP (Simples). Vazio: sugestão "
                                      "da Receita (confira).", "3"),
        ("reg_ap_trib_sn", False, "Só ME/EPP (obrigatório): 1 federais e ISS pelo Simples; 2 federais pelo Simples e "
                                  "ISS por fora; 3 tudo por fora.", "1"),
        ("p_tot_trib_sn", False, "Só ME/EPP (obrigatório): % aproximado dos tributos do Simples (pTotTribSN).", "6,00"),
        ("reg_especial_trib", False, "Regime especial de tributação (regEspTrib), 0 a 9. Padrão 0 (nenhum). "
                                     "MEI deve ser 0.", "0"),
        ("servicos_prestados", False, "Códigos cTribNac da Lista Nacional que a empresa presta, separados por "
                                      "vírgula. Eles são adicionados aos já existentes.", "17.19.01, 01.07.01"),
        ("cep", False, "CEP (8 dígitos). Vazio: vem da Receita.", ""),
        ("logradouro", False, "Vazio: vem da Receita.", ""),
        ("numero", False, "Vazio: vem da Receita.", ""),
        ("complemento", False, "", ""),
        ("bairro", False, "Vazio: vem da Receita.", ""),
        ("municipio_ibge", False, "Código IBGE do município (7 dígitos). Vazio: vem da Receita.", ""),
        ("municipio_nome", False, "", ""),
        ("uf", False, "Sigla da UF. Vazio: vem da Receita.", ""),
        ("telefone", False, "", ""),
        ("email", False, "", ""),
        ("cnae", False, "CNAE principal (7 dígitos). Vazio: vem da Receita.", ""),
        ("inscricao_estadual", False, "Números ou ISENTO.", ""),
        ("crt", False, "CRT (1 a 4), usado só em NF-e.", ""),
        ("serie_dps", False, "Série da DPS. Padrão 1.", "1"),
        ("proximo_numero_dps", False, "Próximo número da DPS em produção nesta série. Use quando a empresa já emitiu "
                                     "por outro sistema (ex.: Emissor Nacional), para não repetir número (E0014). "
                                     "Só avança.", ""),
        ("enquadramento", False, "Descrição livre do enquadramento.", ""),
        ("ativo", False, "SIM ou NAO. Padrão SIM.", "SIM"),
    ],
    "tomadores": [
        ("cnpj_emissor", False, "CNPJ do emissor que atende este tomador. Vazio: o emissor escolhido na tela.", ""),
        ("cpf_cnpj", True, "CPF (11) ou CNPJ (14) do tomador. É a chave: se já existir no emissor, é atualizado. "
                           "Vazio só para tomador do exterior (informe nif).", "12345678909"),
        ("razao_social", False, "Nome ou razão social. Obrigatório para CPF; para CNPJ vem da Receita.",
         "CLIENTE ILUSTRATIVO"),
        ("id_externo", False, "Código do cliente no seu sistema. Vazio: usa o CPF/CNPJ.", ""),
        ("email", False, "E-mail para envio da nota.", "cliente@exemplo.com.br"),
        ("emails_copia", False, "Outros e-mails, separados por vírgula.", ""),
        ("telefone", False, "", ""),
        ("cep", False, "CEP. Para CPF, completa logradouro, bairro e município.", "79002000"),
        ("logradouro", False, "", ""),
        ("numero", False, "", "100"),
        ("complemento", False, "", ""),
        ("bairro", False, "", ""),
        ("municipio_ibge", False, "Código IBGE (7 dígitos). Vazio: vem do CEP ou da Receita.", ""),
        ("municipio_nome", False, "", ""),
        ("uf", False, "", ""),
        ("inscricao_estadual", False, "Números ou ISENTO (NF-e).", ""),
        ("ind_ie_dest", False, "Indicador de IE do destinatário (1, 2 ou 9), NF-e.", ""),
        ("nif", False, "Só exterior: número de identificação fiscal.", ""),
        ("cod_pais", False, "Só exterior: código do país com 2 letras (ex.: US).", ""),
        ("cidade_exterior", False, "Só exterior: cidade.", ""),
        ("ativo", False, "SIM ou NAO. Padrão SIM.", "SIM"),
    ],
}

ALIASES: dict[str, dict[str, str]] = {
    "emissores": {
        "cnpj_emissor": "cnpj", "cnpj_prestador": "cnpj", "nome": "razao_social", "razao": "razao_social",
        "fantasia": "nome_fantasia", "im": "inscricao_municipal", "enviar_im": "enviar_im_prestador",
        "regime": "op_simples_nacional", "opsimpnac": "op_simples_nacional", "simples": "op_simples_nacional",
        "regaptribsn": "reg_ap_trib_sn", "ptottribsn": "p_tot_trib_sn", "regesptrib": "reg_especial_trib",
        "servicos": "servicos_prestados", "ctribnac": "servicos_prestados", "codigos_servico": "servicos_prestados",
        "ibge": "municipio_ibge", "codigo_ibge_municipio": "municipio_ibge", "municipio": "municipio_nome",
        "cidade": "municipio_nome", "ie": "inscricao_estadual",
    },
    "tomadores": {
        "cpf_cnpj_tomador": "cpf_cnpj", "documento": "cpf_cnpj", "cnpj_cpf": "cpf_cnpj", "cnpj": "cpf_cnpj",
        "cpf": "cpf_cnpj", "nome": "razao_social", "cliente": "razao_social", "external_id": "id_externo",
        "ibge": "municipio_ibge", "codigo_ibge_municipio": "municipio_ibge", "municipio": "municipio_nome",
        "cidade": "municipio_nome", "ie": "inscricao_estadual", "pais": "cod_pais",
    },
}

_DICA_CELULA = {"cnpj": "cnpj_emissor", "cnpj_emissor": "cnpj_emissor", "cpf_cnpj": "cpf_cnpj_tomador",
                "cep": "cep", "municipio_ibge": "codigo_ibge_municipio"}

ROTULOS = {c: c for t in COLUNAS.values() for c, *_ in t}
ROTULOS.update({"op_simples_nacional": "Regime (op_simples_nacional)", "reg_ap_trib_sn": "reg_ap_trib_sn",
                "p_tot_trib_sn": "p_tot_trib_sn", "municipio_ibge": "municipio_ibge", "uf": "uf"})


def campos(tipo: str) -> list[str]:
    return [c for c, *_ in COLUNAS[tipo]]


def _norm_header(tipo: str, h: str) -> str:
    h = (h or "").strip().lower()
    h = re.sub(r"[^a-z0-9]+", "_", h).strip("_")
    return ALIASES[tipo].get(h, ALIASES[tipo].get(h.replace("_", ""), h))


# ------------------------------------------------------------------------------------------- origem: planilha
def ler_planilha(tipo: str, nome: str, data: bytes) -> tuple[list[dict], list[str]]:
    """Lê .xlsx/.csv e devolve (registros, colunas_ignoradas). Cada registro tem `_linha` e `_avisos`."""
    headers, rows = ler_arquivo(nome, data)
    norm = [_norm_header(tipo, h) for h in headers]
    conhecidos = set(campos(tipo))
    ignoradas = [h for h, n in zip(headers, norm) if h and n not in conhecidos]
    if not (set(norm) & conhecidos):
        raise ArquivoInvalido("Nenhuma coluna reconhecida. Use o modelo para baixar desta tela.")
    registros = []
    for i, row in enumerate(rows, start=2):
        avisos: list[str] = []
        reg: dict = {"_linha": i, "_avisos": avisos}
        for campo, v in zip(norm, row):
            if campo in conhecidos:
                reg[campo] = _cell_str(v, _DICA_CELULA.get(campo, campo), avisos)
        registros.append(reg)
    return registros, ignoradas


def modelo_xlsx(tipo: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = tipo.capitalize()
    cols = COLUNAS[tipo]
    verde = PatternFill("solid", fgColor="0B5D3B")
    for j, (campo, obrig, _d, exemplo) in enumerate(cols, start=1):
        c = ws.cell(row=1, column=j, value=campo)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = verde if obrig else PatternFill("solid", fgColor="4B7F6A")
        ex = ws.cell(row=2, column=j, value=exemplo or None)
        ex.number_format = "@"
        letra = get_column_letter(j)
        ws.column_dimensions[letra].width = max(14, len(campo) + 4)
        for r in range(2, 1001):  # tudo como Texto: preserva zeros à esquerda de CPF/CNPJ/CEP/IBGE
            ws.cell(row=r, column=j).number_format = "@"
    ws.freeze_panes = "A2"

    inst = wb.create_sheet("Instruções")
    inst.append(["Coluna", "Obrigatória", "O que preencher", "Exemplo"])
    for c in inst[1]:
        c.font = Font(bold=True)
    for campo, obrig, desc, exemplo in cols:
        inst.append([campo, "SIM" if obrig else "", desc, exemplo])
    inst.append([])
    for linha in _INSTRUCOES[tipo]:
        inst.append([linha])
    inst.column_dimensions["A"].width = 24
    inst.column_dimensions["B"].width = 12
    inst.column_dimensions["C"].width = 100
    inst.column_dimensions["D"].width = 22
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


_INSTRUCOES = {
    "emissores": [
        "A linha 2 é só um exemplo: apague ou substitua antes de importar.",
        "Emissor com CNPJ já cadastrado é atualizado. Célula vazia não apaga o que já está no cadastro.",
        "Com a busca na Receita ligada, os campos vazios são completados pelo cartão CNPJ.",
        "Certificado digital, ambiente e autorização de produção não entram pela planilha: faça no cadastro do emissor.",
        "Emissores novos entram no ambiente Simulado.",
    ],
    "tomadores": [
        "A linha 2 é só um exemplo: apague ou substitua antes de importar.",
        "Tomador com o mesmo CPF/CNPJ no mesmo emissor é atualizado. Célula vazia não apaga o que já está no cadastro.",
        "CNPJ: com a busca na Receita ligada, nome e endereço vazios vêm do cartão CNPJ.",
        "CPF: preencha o nome à mão. O CEP completa logradouro, bairro e município.",
        "Importe os emissores antes dos tomadores.",
    ],
}


# ------------------------------------------------------------------------------------------- utilidades
def _pct(v: str) -> str:
    s = (v or "").strip().replace("%", "").replace(" ", "")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError(f"percentual inválido '{v}'") from None
    if Decimal(0) < d < 1 and "." in s and len(s.split(".")[1]) > 2:  # célula com formato % (0,06 = 6%)
        d *= 100
    return str(d.quantize(Decimal("0.01")))


_REGIMES = {"1": "1", "NAO OPTANTE": "1", "NÃO OPTANTE": "1", "NAO": "1", "NÃO": "1", "2": "2", "MEI": "2",
            "3": "3", "ME/EPP": "3", "ME": "3", "EPP": "3", "ME EPP": "3", "SIMPLES": "3", "SIMPLES NACIONAL": "3"}


def _regime(v: str) -> str:
    r = _REGIMES.get(re.sub(r"\s+", " ", (v or "").strip().upper()))
    if not r:
        raise ValueError(f"regime '{v}' não reconhecido: use 1 (não optante), 2 (MEI) ou 3 (ME/EPP)")
    return r


def _codigos(v: str) -> list[str]:
    return [c.replace(".", "").replace("-", "") for c in re.split(r"[,;\s/|]+", v or "") if c.strip()]


def _erros_pydantic(e: ValidationError) -> list[str]:
    out = []
    for err in e.errors():
        campo = ".".join(str(x) for x in err.get("loc", ())) or "registro"
        msg = err.get("msg", "")
        if err.get("type") == "missing":
            msg = "obrigatório"
        elif msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        elif "pattern" in msg or "should be" in msg.lower() or "valid" in msg.lower():
            valor = err.get("input")
            msg = f"valor inválido{f' ({valor})' if valor not in (None, '') else ''}"
        out.append(f"{ROTULOS.get(campo, campo)}: {msg}")
    return out


def _juntar(erros: list[str], novos: list[str]) -> None:
    """Acrescenta erros de validação sem repetir campo que já tem mensagem mais clara."""
    for x in novos:
        campo = x.split(":", 1)[0]
        if not any(e.split(":", 1)[0] == campo for e in erros):
            erros.append(x)


class _Receita:
    """Consultas públicas com limite por prévia e parada rápida quando as fontes estão fora do ar."""

    def __init__(self, ligada: bool, timeout: float):
        self.ligada, self.timeout = ligada, timeout
        self.consultas = 0
        self.falhas_seguidas = 0

    def _pode(self) -> bool:
        return self.ligada and self.consultas < MAX_CONSULTAS_RECEITA and self.falhas_seguidas < 3

    def cnpj(self, cnpj: str, avisos: list[str]) -> dict:
        if not self.ligada or not cnpj.isdigit():
            return {}
        if not self._pode():
            avisos.append("Receita não consultada nesta linha (limite da prévia ou serviço fora do ar): "
                          "preencha os campos vazios ou gere a prévia de novo mais tarde")
            return {}
        self.consultas += 1
        try:
            d = cnpj_publico.consultar(cnpj, timeout=self.timeout)
            self.falhas_seguidas = 0
            return d
        except cnpj_publico.CnpjNaoEncontrado:
            avisos.append("CNPJ não encontrado na base pública da Receita: preencha os dados na planilha")
        except cnpj_publico.ConsultaIndisponivel:
            self.falhas_seguidas += 1
            avisos.append("Consulta à Receita indisponível agora: os campos vazios não foram completados")
        return {}

    def cep(self, cep: str, avisos: list[str]) -> dict:
        if not self._pode():
            return {}
        self.consultas += 1
        try:
            return cnpj_publico.consultar_cep(cep, timeout=self.timeout)
        except cnpj_publico.CnpjNaoEncontrado:
            avisos.append(f"CEP {cep} não encontrado: informe o código IBGE do município")
        except cnpj_publico.ConsultaIndisponivel:
            self.falhas_seguidas += 1
        return {}


def _completar(dados: dict, fonte: dict, campos_fonte: tuple[str, ...], preenchidos: list[str]) -> None:
    for c in campos_fonte:
        if not dados.get(c) and fonte.get(c):
            dados[c] = fonte[c]
            preenchidos.append(c)


# ------------------------------------------------------------------------------------------- emissores
_CAMPOS_RECEITA_EMISSOR = ("razao_social", "nome_fantasia", "cep", "logradouro", "numero", "complemento", "bairro",
                           "municipio_ibge", "municipio_nome", "uf", "telefone", "email", "cnae")
_BOOL_EMISSOR = {"enviar_im_prestador": False, "ativo": True}
_FIXOS_EMISSOR = ("ambiente", "emissao_api_confirmada")  # nunca vêm da planilha


def validar_emissores(db: Session, tenant_id, registros: list[dict], *, consultar_receita: bool = True,
                      timeout: float = 10.0) -> dict:
    from ..api.cadastros import CAMPOS_ISSUER, IssuerIn
    from ..api.common import to_dict

    receita = _Receita(consultar_receita, timeout)
    vistos: dict[str, int] = {}
    linhas = []
    for reg in registros:
        erros: list[str] = []
        avisos: list[str] = list(reg.get("_avisos") or [])
        n = reg.get("_linha")
        plan = {k: (v or "").strip() for k, v in reg.items() if not k.startswith("_") and isinstance(v, str)}
        cnpj = limpar_documento(plan.get("cnpj"))
        res = {"linha": n, "chave": cnpj, "nome": plan.get("razao_social") or "", "acao": "", "dados": None,
               "servicos": [], "receita": [], "erros": erros, "avisos": avisos}
        linhas.append(res)
        if not cnpj:
            erros.append("cnpj: obrigatório")
            continue
        if not cnpj_valido(cnpj):
            erros.append(f"cnpj: inválido ({plan.get('cnpj')})")
            continue
        if cnpj in vistos:
            erros.append(f"cnpj repetido na planilha (linha {vistos[cnpj]})")
            continue
        vistos[cnpj] = n
        existente = db.scalar(select(Issuer).where(Issuer.tenant_id == tenant_id, Issuer.cnpj == cnpj))
        res["acao"] = "atualizar" if existente else "criar"
        base = {k: v for k, v in to_dict(existente).items() if k in CAMPOS_ISSUER} if existente else {}
        base = {k: v for k, v in base.items() if v not in (None, "")}

        # planilha (só o que veio preenchido)
        dados = dict(base)
        for campo, valor in plan.items():
            if not valor or campo in ("cnpj", "servicos_prestados"):
                continue
            if campo == "proximo_numero_dps":
                n_txt = limpar_documento(valor)
                if not n_txt.isdigit() or not 1 <= int(n_txt) <= 999_999_999_999_999:
                    erros.append(f"proximo_numero_dps: número inválido ({valor})")
                else:
                    res["proximo_numero_dps"] = int(n_txt)
                continue
            try:
                if campo in _BOOL_EMISSOR:
                    dados[campo] = _simnao(valor, _BOOL_EMISSOR[campo])
                elif campo == "op_simples_nacional":
                    dados[campo] = _regime(valor)
                elif campo == "p_tot_trib_sn":
                    dados[campo] = _pct(valor)
                elif campo in ("cep", "municipio_ibge", "cnae"):
                    dados[campo] = limpar_documento(valor)
                elif campo == "uf":
                    dados[campo] = valor.upper()
                elif campo == "inscricao_estadual":
                    dados[campo] = "ISENTO" if valor.upper() == "ISENTO" else limpar_documento(valor)
                else:
                    dados[campo] = valor
            except ValueError as e:
                erros.append(f"{ROTULOS.get(campo, campo)}: {e}")
        dados["cnpj"] = cnpj

        # Receita: completa o que ficou vazio
        faltando = [c for c in _CAMPOS_RECEITA_EMISSOR + ("op_simples_nacional",) if not dados.get(c)]
        if faltando:
            rfb = receita.cnpj(cnpj, avisos)
            if rfb:
                _completar(dados, rfb, _CAMPOS_RECEITA_EMISSOR, res["receita"])
                if not dados.get("op_simples_nacional") and rfb.get("op_simples_nacional_sugerido"):
                    dados["op_simples_nacional"] = rfb["op_simples_nacional_sugerido"]
                    res["receita"].append("op_simples_nacional")
                    avisos.append("Regime sugerido pela situação pública na Receita: confira com o contador")
                sit = rfb.get("situacao_cadastral")
                if sit and sit != "ATIVA":
                    avisos.append(f"Situação cadastral na Receita: {sit}")

        # regras do regime (Anexo I da NFS-e)
        op = dados.get("op_simples_nacional")
        dados.setdefault("reg_especial_trib", "0")
        if op == "2":
            for c in ("reg_ap_trib_sn", "p_tot_trib_sn"):
                if dados.pop(c, None) and plan.get(c):
                    avisos.append(f"{c} ignorado: não se aplica a MEI")
            if str(dados.get("reg_especial_trib")) != "0":
                erros.append("reg_especial_trib: MEI deve ser 0 (E0174)")
        elif op == "3":
            if not dados.get("reg_ap_trib_sn"):
                erros.append("reg_ap_trib_sn: obrigatório para ME/EPP (1, 2 ou 3)")
            if not dados.get("p_tot_trib_sn"):
                erros.append("p_tot_trib_sn: obrigatório para ME/EPP (% aproximado dos tributos do Simples)")
        elif op == "1":
            dados.pop("reg_ap_trib_sn", None)
            avisos.append("Não optante do Simples: a emissão fica bloqueada até a Central enviar os tributos "
                          "por esfera (E0713)")
        elif not op:
            erros.append("op_simples_nacional: obrigatório (1 não optante, 2 MEI, 3 ME/EPP)")
        if dados.get("enviar_im_prestador") and not dados.get("inscricao_municipal"):
            erros.append("enviar_im_prestador: SIM exige inscricao_municipal")

        # serviços prestados
        for c in _codigos(plan.get("servicos_prestados", "")):
            if not lista_servicos.servico(c):
                erros.append(f"servicos_prestados: {c} não está na Lista de Serviços Nacional")
            elif c not in res["servicos"]:
                res["servicos"].append(c)

        for c in _FIXOS_EMISSOR:
            dados.pop(c, None)
        try:
            modelo = IssuerIn(**dados)
            res["dados"] = modelo.model_dump(mode="json", exclude=set(_FIXOS_EMISSOR))
        except ValidationError as e:
            _juntar(erros, _erros_pydantic(e))
        res["nome"] = dados.get("razao_social") or res["nome"]
        if existente and res.get("proximo_numero_dps"):
            from .emission import numeracao_dps
            serie = dados.get("serie_dps") or existente.serie_dps
            atual = numeracao_dps(db, existente, "producao", serie)["proximo"]
            if res["proximo_numero_dps"] < atual:
                erros.append(f"proximo_numero_dps: a numeração só avança; o próximo número já é {atual}")
    return _resumo(linhas, receita)


def confirmar_emissores(db: Session, tenant_id, linhas: list[dict], ignorar_invalidas: bool) -> dict:
    from ..api.cadastros import CAMPOS_ISSUER, IssuerIn
    from ..api.catalogo_nacional import atribuir_servicos

    validas, invalidas = _separar(linhas, ignorar_invalidas)
    criados = atualizados = servicos = 0
    for l in validas:
        body = IssuerIn(**l["dados"]).model_dump()
        i = db.scalar(select(Issuer).where(Issuer.tenant_id == tenant_id, Issuer.cnpj == l["chave"]))
        if i:
            for k in CAMPOS_ISSUER:
                if k not in _FIXOS_EMISSOR and k in l["dados"]:
                    setattr(i, k, body[k])
            atualizados += 1
        else:
            body.update(ambiente="simulado", emissao_api_confirmada=False)
            i = Issuer(tenant_id=tenant_id, **body)
            db.add(i)
            criados += 1
        db.flush()
        if l.get("proximo_numero_dps"):
            from .emission import definir_proximo_numero, numeracao_dps
            n = int(l["proximo_numero_dps"])
            if n > numeracao_dps(db, i, "producao")["proximo"]:  # só avança (validado antes; a fila pode ter andado)
                definir_proximo_numero(db, i, "producao", i.serie_dps, n)
        if l.get("servicos"):
            r = atribuir_servicos(db, tenant_id, i, l["servicos"])
            servicos += r["criados"] + r["reativados"]
    return {"criados": criados, "atualizados": atualizados, "ignoradas": invalidas, "servicos_atribuidos": servicos}


# ------------------------------------------------------------------------------------------- tomadores
_CAMPOS_RECEITA_TOMADOR = ("razao_social", "email", "telefone", "cep", "logradouro", "numero", "complemento",
                           "bairro", "municipio_ibge", "municipio_nome", "uf")
_CAMPOS_CEP = ("logradouro", "bairro", "municipio_ibge", "municipio_nome", "uf")
_MAPA_TOMADOR = {"id_externo": "external_id"}


def validar_tomadores(db: Session, tenant_id, registros: list[dict], *, issuer_padrao=None,
                      consultar_receita: bool = True, timeout: float = 10.0) -> dict:
    from ..api.cadastros import CustomerIn, _norm_customer
    from ..api.common import to_dict

    receita = _Receita(consultar_receita, timeout)
    emissores = {i.cnpj: i for i in db.scalars(select(Issuer).where(Issuer.tenant_id == tenant_id))}
    padrao = next((i for i in emissores.values() if str(i.id) == str(issuer_padrao)), None) if issuer_padrao else None
    campos_cliente = set(CustomerIn.model_fields)
    vistos: dict[tuple, int] = {}
    linhas = []
    for reg in registros:
        erros: list[str] = []
        avisos: list[str] = list(reg.get("_avisos") or [])
        n = reg.get("_linha")
        plan = {k: (v or "").strip() for k, v in reg.items() if not k.startswith("_") and isinstance(v, str)}
        doc = limpar_documento(plan.get("cpf_cnpj"))
        nif = limpar_documento(plan.get("nif"))
        res = {"linha": n, "chave": doc or (f"EX-{nif}" if nif else ""), "nome": plan.get("razao_social") or "",
               "emissor": "", "issuer_id": None, "acao": "", "dados": None, "receita": [], "erros": erros,
               "avisos": avisos}
        linhas.append(res)

        cnpj_em = limpar_documento(plan.get("cnpj_emissor"))
        em = emissores.get(cnpj_em) if cnpj_em else padrao
        if not em:
            erros.append(f"cnpj_emissor: emissor {plan.get('cnpj_emissor')} não cadastrado (importe os emissores antes)"
                         if cnpj_em else "cnpj_emissor: informe o emissor na coluna ou escolha o emissor na tela")
            continue
        res["emissor"], res["issuer_id"] = em.razao_social, str(em.id)

        exterior = not doc and bool(nif)
        tipo = None
        if not exterior:
            tipo = tipo_documento(doc)
            if not doc:
                erros.append("cpf_cnpj: obrigatório (ou nif para tomador do exterior)")
                continue
            if not tipo:
                erros.append(f"cpf_cnpj: CPF/CNPJ inválido ({plan.get('cpf_cnpj')})")
                continue
        chave = (em.id, res["chave"])
        if chave in vistos:
            erros.append(f"tomador repetido na planilha para o mesmo emissor (linha {vistos[chave]})")
            continue
        vistos[chave] = n

        cond = Customer.documento == doc if not exterior else Customer.nif == plan.get("nif")
        existente = db.scalar(select(Customer).where(Customer.tenant_id == tenant_id, Customer.issuer_id == em.id, cond))
        ext = plan.get("id_externo")
        if ext:
            dono = db.scalar(select(Customer).where(Customer.tenant_id == tenant_id, Customer.issuer_id == em.id,
                                                    Customer.external_id == ext))
            if dono and (not existente or dono.id != existente.id):
                erros.append(f"id_externo {ext} já pertence a outro tomador deste emissor ({dono.razao_social})")
                continue
        res["acao"] = "atualizar" if existente else "criar"
        dados = {k: v for k, v in to_dict(existente).items() if k in campos_cliente and v not in (None, "")} \
            if existente else {}
        for campo, valor in plan.items():
            if not valor or campo in ("cnpj_emissor", "cpf_cnpj"):
                continue
            destino = _MAPA_TOMADOR.get(campo, campo)
            try:
                if campo == "ativo":
                    dados[destino] = _simnao(valor, True)
                elif campo in ("cep", "municipio_ibge"):
                    dados[destino] = limpar_documento(valor)
                elif campo in ("uf", "cod_pais"):
                    dados[destino] = valor.upper()
                elif campo == "inscricao_estadual":
                    dados[destino] = "ISENTO" if valor.upper() == "ISENTO" else limpar_documento(valor)
                else:
                    dados[destino] = valor
            except ValueError as e:
                erros.append(f"{campo}: {e}")
        dados.update(issuer_id=str(em.id), documento=doc or None, exterior=exterior)

        if tipo == "CNPJ" and any(not dados.get(c) for c in _CAMPOS_RECEITA_TOMADOR):
            rfb = receita.cnpj(doc, avisos)
            if rfb:
                _completar(dados, rfb, _CAMPOS_RECEITA_TOMADOR, res["receita"])
                sit = rfb.get("situacao_cadastral")
                if sit and sit != "ATIVA":
                    avisos.append(f"Situação cadastral na Receita: {sit}")
        if not exterior and dados.get("cep") and not dados.get("municipio_ibge"):
            _completar(dados, receita.cep(dados["cep"], avisos), _CAMPOS_CEP, res["receita"])
        if tipo == "CPF" and not dados.get("razao_social"):
            erros.append("razao_social: obrigatório para CPF (preenchimento manual)")
        if tipo == "CNPJ" and not all(dados.get(c) for c in ("cep", "municipio_ibge", "logradouro")):
            avisos.append("Endereço incompleto (CEP, município e logradouro): a SEFIN recusa nota para CNPJ assim (E0235)")

        try:
            body = CustomerIn(**dados)
            _norm_customer(body)
            res["dados"] = body.model_dump(mode="json")
        except ValidationError as e:
            _juntar(erros, _erros_pydantic(e))
        except HTTPException as e:
            erros.append(str(e.detail))
        res["nome"] = dados.get("razao_social") or res["nome"]
    return _resumo(linhas, receita)


def confirmar_tomadores(db: Session, tenant_id, linhas: list[dict], ignorar_invalidas: bool) -> dict:
    from ..api.cadastros import CustomerIn, _norm_customer

    validas, invalidas = _separar(linhas, ignorar_invalidas)
    criados = atualizados = 0
    for l in validas:
        body = CustomerIn(**l["dados"])
        d = _norm_customer(body)
        cond = Customer.documento == d["documento"] if d.get("documento") else Customer.nif == d.get("nif")
        c = db.scalar(select(Customer).where(Customer.tenant_id == tenant_id, Customer.issuer_id == body.issuer_id, cond))
        if c:
            if not (body.external_id or "").strip():
                d.pop("external_id")
            for k, v in d.items():
                setattr(c, k, v)
            atualizados += 1
        else:
            db.add(Customer(tenant_id=tenant_id, **d))
            criados += 1
        db.flush()
    return {"criados": criados, "atualizados": atualizados, "ignoradas": invalidas}


# ------------------------------------------------------------------------------------------- comum
def _resumo(linhas: list[dict], receita: _Receita) -> dict:
    invalidas = sum(1 for l in linhas if l["erros"])
    return {"linhas": linhas, "resumo": {
        "total": len(linhas), "validas": len(linhas) - invalidas, "invalidas": invalidas,
        "criar": sum(1 for l in linhas if not l["erros"] and l["acao"] == "criar"),
        "atualizar": sum(1 for l in linhas if not l["erros"] and l["acao"] == "atualizar"),
        "consultas_receita": receita.consultas, "receita_ligada": receita.ligada,
    }}


def _separar(linhas: list[dict], ignorar_invalidas: bool) -> tuple[list[dict], int]:
    invalidas = [l for l in linhas if l["erros"]]
    if invalidas and not ignorar_invalidas:
        raise ArquivoInvalido(f"{len(invalidas)} linha(s) com erro: corrija ou importe só as válidas")
    return [l for l in linhas if not l["erros"] and l.get("dados")], len(invalidas)


VALIDAR: dict[str, Callable] = {"emissores": validar_emissores, "tomadores": validar_tomadores}
CONFIRMAR: dict[str, Callable] = {"emissores": confirmar_emissores, "tomadores": confirmar_tomadores}

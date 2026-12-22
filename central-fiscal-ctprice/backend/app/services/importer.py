"""Importação de carteira de clientes (CSV UTF-8 e XLSX).

Fluxo: arquivo → prévia (validação por linha, mapeamento, relatório) → confirmação transacional.
A importação NUNCA emite nota: apenas cria/atualiza tomadores, perfis de serviço e recorrências.
Atualização pela chave externa (id_externo) por emissor. CPF/CNPJ tratados como TEXTO.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import uuid
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..fiscal import lista_servicos
from ..models import Customer, Issuer, RecurrenceAdjustment, RecurrenceRule, ServiceProfile, utcnow
from ..security import limpar_documento, tipo_documento
from .scheduling import valor_vigente

CAMPOS = [
    "id_externo", "cnpj_emissor", "cpf_cnpj_tomador", "razao_social", "email", "cep", "logradouro", "numero",
    "bairro", "codigo_ibge_municipio", "uf", "descricao_servico", "codigo_tributacao_nacional",
    "codigo_tributacao_municipal", "nbs", "valor_mensal", "iss_retido", "dia_emissao", "hora_emissao",
    "competencia", "data_inicio", "data_fim", "modo", "ativo",
]
OBRIGATORIOS = {"id_externo", "cpf_cnpj_tomador", "razao_social", "descricao_servico", "valor_mensal",
                "dia_emissao", "data_inicio"}
ALIASES = {
    "cpf_cnpj": "cpf_cnpj_tomador", "documento": "cpf_cnpj_tomador", "cnpj_cpf": "cpf_cnpj_tomador",
    "nome": "razao_social", "cliente": "razao_social", "valor": "valor_mensal", "dia": "dia_emissao",
    "hora": "hora_emissao", "municipio_ibge": "codigo_ibge_municipio", "ibge": "codigo_ibge_municipio",
    "ctribnac": "codigo_tributacao_nacional", "ctribmun": "codigo_tributacao_municipal",
}
MAX_LINHAS = 5000


class ArquivoInvalido(ValueError):
    pass


def _norm_header(h: str) -> str:
    h = (h or "").strip().lower()
    h = re.sub(r"[^a-z0-9]+", "_", h).strip("_")
    return ALIASES.get(h, h)


def _cell_str(v, campo: str, avisos: list[str]) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "SIM" if v else "NAO"
    if isinstance(v, (dt.datetime, dt.date)):
        return (v.date() if isinstance(v, dt.datetime) else v).isoformat() if campo != "hora_emissao" else v.strftime("%H:%M")
    if isinstance(v, dt.time):
        return v.strftime("%H:%M")
    if isinstance(v, float) and v.is_integer() and campo not in ("valor_mensal",):
        v = int(v)
    if isinstance(v, int) and campo in ("cpf_cnpj_tomador", "cnpj_emissor", "cep", "codigo_ibge_municipio"):
        s = str(v)
        alvo = {"cep": 8, "codigo_ibge_municipio": 7}.get(campo)
        if campo in ("cpf_cnpj_tomador", "cnpj_emissor"):
            alvo = 11 if len(s) <= 11 and campo == "cpf_cnpj_tomador" else 14
        if alvo and len(s) < alvo:
            avisos.append(f"{campo}: célula numérica — zeros à esquerda restaurados ({s} → {s.zfill(alvo)}). "
                          "Formate a coluna como Texto na planilha.")
            s = s.zfill(alvo)
        return s
    return str(v).strip()


def ler_arquivo(nome: str, data: bytes) -> tuple[list[str], list[list]]:
    nome_l = nome.lower()
    if nome_l.endswith(".xlsx"):
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as e:
            raise ArquivoInvalido("Arquivo XLSX inválido ou corrompido") from e
        ws = wb.worksheets[0]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
    elif nome_l.endswith(".csv") or nome_l.endswith(".txt"):
        try:
            txt = data.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise ArquivoInvalido("O CSV deve estar em UTF-8 (salve como 'CSV UTF-8' no Excel)") from e
        primeira = txt.splitlines()[0] if txt else ""
        delim = ";" if primeira.count(";") >= primeira.count(",") else ","
        rows = [r for r in csv.reader(io.StringIO(txt), delimiter=delim)]
    else:
        raise ArquivoInvalido("Formato não suportado: envie .csv (UTF-8) ou .xlsx")
    rows = [r for r in rows if any(c not in (None, "") for c in r)]
    if not rows:
        raise ArquivoInvalido("Arquivo vazio")
    if len(rows) - 1 > MAX_LINHAS:
        raise ArquivoInvalido(f"Limite de {MAX_LINHAS} linhas por importação")
    return [str(h or "") for h in rows[0]], rows[1:]


def parse_valor(v: str) -> Decimal:
    s = (v or "").strip().replace("R$", "").replace(" ", "")
    if not s:
        raise ValueError("vazio")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif s.count(".") == 1 and len(s.split(".")[1]) == 3:
        raise ValueError(f"'{v}' é ambíguo (milhar ou decimal?). Use vírgula decimal, ex.: 1500,00")
    elif s.count(".") > 1:
        raise ValueError("formato numérico inválido")
    try:
        d = Decimal(s)
    except InvalidOperation as e:
        raise ValueError("não numérico") from e
    if d != d.quantize(Decimal("0.01")):
        raise ValueError("mais de 2 casas decimais")
    if d <= 0:
        raise ValueError("deve ser maior que zero")
    return d.quantize(Decimal("0.01"))


def parse_data(v: str) -> dt.date | None:
    v = (v or "").strip()
    if not v:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(v[:10], fmt).date()
        except ValueError:
            pass
    raise ValueError(f"data inválida '{v}' (use dd/mm/aaaa ou aaaa-mm-dd)")


def _simnao(v: str, padrao: bool | None) -> bool | None:
    v = (v or "").strip().upper()
    if not v:
        return padrao
    if v in ("SIM", "S", "TRUE", "1", "YES"):
        return True
    if v in ("NAO", "NÃO", "N", "FALSE", "0", "NO"):
        return False
    raise ValueError(f"use SIM ou NAO (recebido '{v}')")


def validar(db: Session, tenant_id, headers: list[str], rows: list[list], mapeamento: dict | None,
            emissor_padrao: uuid.UUID | None) -> dict:
    hn = [_norm_header(h) for h in headers]
    mapa = {c: c for c in CAMPOS}
    for campo, col in (mapeamento or {}).items():
        if campo in CAMPOS and col:
            mapa[campo] = _norm_header(col)
    idx = {campo: hn.index(col) for campo, col in mapa.items() if col in hn}
    faltando = [c for c in OBRIGATORIOS if c not in idx]
    issuers = {i.cnpj: i for i in db.scalars(select(Issuer).where(Issuer.tenant_id == tenant_id))}
    if emissor_padrao:
        ip = db.get(Issuer, emissor_padrao)
        if not ip or ip.tenant_id != tenant_id:
            raise ArquivoInvalido("Emissor padrão inválido")
    else:
        ip = None
    linhas, vistos = [], set()
    for n, raw in enumerate(rows, start=2):
        avisos: list[str] = []
        erros: list[str] = [f"coluna obrigatória ausente: {c}" for c in faltando]
        r = {c: _cell_str(raw[i] if i < len(raw) else None, c, avisos) for c, i in idx.items()}
        out: dict = {"linha": n, "id_externo": r.get("id_externo", "")}

        def campo(nome, fn):
            try:
                return fn(r.get(nome, ""))
            except ValueError as e:
                erros.append(f"{nome}: {e}")
                return None

        if not r.get("id_externo"):
            erros.append("id_externo: obrigatório")
        cnpj_em = limpar_documento(r.get("cnpj_emissor"))
        issuer = issuers.get(cnpj_em) if cnpj_em else ip
        if cnpj_em and not issuer:
            erros.append(f"cnpj_emissor: {cnpj_em} não cadastrado nesta empresa")
        elif not issuer:
            erros.append("cnpj_emissor: informe na planilha ou selecione o emissor da importação")
        if issuer:
            out["issuer_id"] = str(issuer.id)
            chave = (str(issuer.id), r.get("id_externo"))
            if chave in vistos:
                erros.append("id_externo repetido no arquivo para o mesmo emissor")
            vistos.add(chave)
        doc = limpar_documento(r.get("cpf_cnpj_tomador"))
        tipo = tipo_documento(doc) if doc else None
        if not doc:
            erros.append("cpf_cnpj_tomador: obrigatório")
        elif not tipo:
            erros.append(f"cpf_cnpj_tomador: '{r.get('cpf_cnpj_tomador')}' não é CPF/CNPJ válido")
        out.update(documento=doc, tipo_documento=tipo)
        out["razao_social"] = (r.get("razao_social") or "").strip()[:200]
        if not out["razao_social"]:
            erros.append("razao_social: obrigatório")
        email = (r.get("email") or "").strip()
        if email and not re.fullmatch(r"[^@\s;,]+@[^@\s;,]+\.[^@\s;,]+", email):
            erros.append("email: inválido")
        out["email"] = email or None
        cep = re.sub(r"\D", "", r.get("cep") or "")
        if cep and len(cep) != 8:
            erros.append("cep: deve ter 8 dígitos")
        ibge = re.sub(r"\D", "", r.get("codigo_ibge_municipio") or "")
        if ibge and len(ibge) != 7:
            erros.append("codigo_ibge_municipio: deve ter 7 dígitos")
        uf = (r.get("uf") or "").strip().upper()
        if uf and not re.fullmatch(r"[A-Z]{2}", uf):
            erros.append("uf: inválida")
        out.update(cep=cep or None, municipio_ibge=ibge or None, uf=uf or None,
                   logradouro=(r.get("logradouro") or None), numero=(r.get("numero") or None),
                   bairro=(r.get("bairro") or None))
        out["descricao_servico"] = (r.get("descricao_servico") or "").strip()[:2000]
        if not out["descricao_servico"]:
            erros.append("descricao_servico: obrigatório")
        ctn = re.sub(r"\D", "", r.get("codigo_tributacao_nacional") or "")
        if ctn and len(ctn) != 6:
            erros.append("codigo_tributacao_nacional: deve ter 6 dígitos")
        elif ctn and not lista_servicos.servico(ctn):
            erros.append(f"codigo_tributacao_nacional: {ctn} não consta na Lista de Serviços Nacional")
        if not ctn:
            avisos.append("codigo_tributacao_nacional vazio — a emissão ficará bloqueada até o preenchimento")
        ctm = (r.get("codigo_tributacao_municipal") or "").strip()
        if ctm and not (ctm.isdigit() and len(ctm) == 3):
            erros.append(f"codigo_tributacao_municipal: '{ctm}' deve ter exatamente 3 dígitos")
        out.update(codigo_trib_nacional=ctn or None,
                   codigo_trib_municipal=ctm or None,
                   nbs=re.sub(r"\D", "", r.get("nbs") or "") or None)
        v = campo("valor_mensal", parse_valor)
        out["valor"] = str(v) if v is not None else None
        out["iss_retido"] = campo("iss_retido", lambda x: _simnao(x, False))
        dia = campo("dia_emissao", lambda x: int(x))
        if dia is not None and not 1 <= dia <= 31:
            erros.append("dia_emissao: deve estar entre 1 e 31")
        out["dia"] = dia
        hora = (r.get("hora_emissao") or "08:00").strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", hora[:5]):
            erros.append("hora_emissao: use HH:MM")
        out["hora"] = hora[:5]
        comp = (r.get("competencia") or "ATUAL").strip().upper()
        if comp not in ("ATUAL", "ANTERIOR"):
            erros.append("competencia: use ATUAL ou ANTERIOR")
        out["competencia_ref"] = comp.lower()
        di = campo("data_inicio", parse_data)
        df = campo("data_fim", parse_data)
        if not di and "data_inicio: obrigatório" not in erros and r.get("data_inicio", "") == "":
            erros.append("data_inicio: obrigatório")
        if di and df and df < di:
            erros.append("data_fim anterior à data_inicio")
        out["data_inicio"] = di.isoformat() if di else None
        out["data_fim"] = df.isoformat() if df else None
        modo = (r.get("modo") or "APROVACAO").strip().upper().replace("Ç", "C").replace("Ã", "A")
        if modo not in ("AUTOMATICO", "APROVACAO"):
            erros.append("modo: use AUTOMATICO ou APROVACAO")
        out["modo"] = "automatico" if modo == "AUTOMATICO" else "aprovacao"
        out["ativo"] = campo("ativo", lambda x: _simnao(x, None))  # None = não informado: não mexe na situação
        if issuer and r.get("id_externo"):
            situacao = db.scalar(select(RecurrenceRule.status).where(RecurrenceRule.tenant_id == tenant_id,
                                                                     RecurrenceRule.issuer_id == issuer.id,
                                                                     RecurrenceRule.external_id == r["id_externo"]))
            out["acao"] = "atualizar" if situacao else "criar"
            if situacao == "encerrada":
                avisos.append("programação encerrada: a importação atualiza os dados, mas não a reabre"
                              + (" (ative na tela de Programações)" if out["ativo"] else ""))
        out["erros"], out["avisos"] = erros, avisos
        linhas.append(out)
    validas = sum(1 for l in linhas if not l["erros"])
    return {"linhas": linhas, "resumo": {"total": len(linhas), "validas": validas, "invalidas": len(linhas) - validas,
                                         "colunas_reconhecidas": sorted(idx), "colunas_faltando": faltando}}


def confirmar(db: Session, tenant_id, linhas: list[dict], user_id, ignorar_invalidas: bool) -> dict:
    """Aplica em UMA transação (o chamador faz commit). Lança erro se houver inválidas e não ignorar."""
    invalidas = [l for l in linhas if l["erros"]]
    if invalidas and not ignorar_invalidas:
        raise ArquivoInvalido(f"{len(invalidas)} linha(s) com erro. Corrija ou confirme ignorando as inválidas.")
    criados = atualizados = 0
    hoje = utcnow().date()
    for l in linhas:
        if l["erros"]:
            continue
        iid = uuid.UUID(l["issuer_id"])
        cust = db.scalar(select(Customer).where(Customer.tenant_id == tenant_id, Customer.issuer_id == iid,
                                                Customer.documento == l["documento"]))
        if cust is None:
            cust = db.scalar(select(Customer).where(Customer.tenant_id == tenant_id, Customer.issuer_id == iid,
                                                    Customer.external_id == l["id_externo"]))
        if cust is None:
            cust = Customer(tenant_id=tenant_id, issuer_id=iid, external_id=l["id_externo"])
            db.add(cust)
        cust.tipo_documento, cust.documento = l["tipo_documento"], l["documento"]
        cust.razao_social = l["razao_social"]
        for k in ("email", "cep", "logradouro", "numero", "bairro", "municipio_ibge", "uf"):
            if l.get(k):
                setattr(cust, k, l[k])
        db.flush()
        serv = db.scalar(select(ServiceProfile).where(
            ServiceProfile.tenant_id == tenant_id, ServiceProfile.issuer_id == iid, ServiceProfile.ativo.is_(True),
            ServiceProfile.descricao == l["descricao_servico"],
            ServiceProfile.codigo_trib_nacional.is_(None) if not l["codigo_trib_nacional"] else ServiceProfile.codigo_trib_nacional == l["codigo_trib_nacional"],
            ServiceProfile.iss_retido == bool(l["iss_retido"])))
        if serv is None:
            serv = ServiceProfile(tenant_id=tenant_id, issuer_id=iid, nome=l["descricao_servico"][:120],
                                  descricao=l["descricao_servico"], codigo_trib_nacional=l["codigo_trib_nacional"],
                                  codigo_trib_municipal=l["codigo_trib_municipal"], nbs=l["nbs"],
                                  iss_retido=bool(l["iss_retido"]), retencoes={}, deducoes={}, ibs_cbs={})
            db.add(serv)
            db.flush()
        rule = db.scalar(select(RecurrenceRule).where(RecurrenceRule.tenant_id == tenant_id,
                                                      RecurrenceRule.issuer_id == iid,
                                                      RecurrenceRule.external_id == l["id_externo"]))
        valor = Decimal(l["valor"])
        h, m = map(int, l["hora"].split(":"))
        if rule is None:
            rule = RecurrenceRule(tenant_id=tenant_id, issuer_id=iid, external_id=l["id_externo"], valor=valor)
            rule.status = "pausada" if l["ativo"] is False else "ativa"
            db.add(rule)
            criados += 1
        else:
            atualizados += 1
            reajustes = list(db.scalars(select(RecurrenceAdjustment).where(RecurrenceAdjustment.rule_id == rule.id)))
            vigente = valor_vigente(rule.valor, [(a.vigente_desde, a.valor) for a in reajustes], hoje.replace(day=1))
            if vigente != valor:
                mesmo = next((a for a in reajustes if a.vigente_desde == hoje.replace(day=1)), None)
                if mesmo:
                    mesmo.valor = valor
                else:
                    db.add(RecurrenceAdjustment(tenant_id=tenant_id, rule_id=rule.id, vigente_desde=hoje.replace(day=1),
                                                valor=valor, motivo="Importação de planilha", created_by=user_id))
        rule.customer_id, rule.service_profile_id = cust.id, serv.id
        rule.dia, rule.hora = l["dia"], dt.time(h, m)
        rule.competencia_ref, rule.modo = l["competencia_ref"], l["modo"]
        rule.data_inicio = dt.date.fromisoformat(l["data_inicio"])
        rule.data_fim = dt.date.fromisoformat(l["data_fim"]) if l["data_fim"] else None
        if l["ativo"] is not None and rule.status != "encerrada":  # encerrada nunca reabre por planilha
            rule.status = "ativa" if l["ativo"] else "pausada"
        db.flush()
    return {"criados": criados, "atualizados": atualizados, "ignorados": len(invalidas)}

"""Automação: outro sistema (ou outro agente Claude) envia comandos sem ação humana.

Autenticação por chave de acesso da empresa (cabeçalho ``Authorization: Bearer <chave>`` ou
``X-Chave-Automacao``). Cada comando reaproveita as mesmas regras e análises das telas: consulta da
Receita e do CEP no cliente, validação fiscal da NFS-e de teste na programação, cálculo do DF-e etc.

Perfil da chave:
- ``fiscal``: grava cadastros e programações; programações de emissor em produção ficam aguardando a
  autorização de produção por um administrador (Administração › Revisão para produção).
- ``admin``: além disso, programações de emissor já em produção saem autorizadas (emissão sem ação humana).

``simular: true`` faz só as análises (nada é gravado). O registro de tudo fica em Automação › Registro.
"""
from __future__ import annotations

import datetime as dt
import logging
import uuid
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, rate_limit, tenant_ctx
from ..fiscal.adapters.base import BloqueioFiscal
from ..models import (
    AutomationKey, AutomationLog, Customer, Issuer, RecurrenceAdjustment, RecurrenceRule, ServiceProfile, User, utcnow,
)
from ..models_fiscal import Product
from ..security import hash_password, limpar_documento, new_token, token_hash
from ..services import audit
from ..services.numeros import NumeroAmbiguo, ler_numero, texto_numero
from ..services.scheduling import valor_vigente
from .common import to_dict

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/automacao", tags=["automacao"])
MAX_COMANDOS = 200

# ------------------------------------------------------------------------------- catálogo (guia)
COMANDOS = [
    {"acao": "nota.requisitos", "descricao": "O QUE ENVIAR para a Central emitir cada tipo de nota (NFS-e, NF-e, "
     "NFC-e): campos do pacote, o que depende da Central e um exemplo completo. Não grava nada. "
     "Também em GET /api/automacao/v1/requisitos.", "exemplo": {"modelo": "55"}},
    {"acao": "nota.verificar", "descricao": "Confere o pacote completo de uma nota (emissor, destinatário, itens ou "
     "serviço, pagamento e programação), monta a nota de teste e devolve pronto_para_emitir, faltando_da_origem "
     "(o que você precisa mandar) e depende_da_central (o que a equipe resolve aqui). Não grava nada.",
     "campos": ["cnpj_emissor*", "modelo* (NFSE, 55, 65)", "id_externo*", "destinatario {cpf_cnpj*, ...}",
                "itens [{codigo*, quantidade*, valor_unitario*, descricao, ncm, unidade, origem}] (NF-e/NFC-e)",
                "pagamento {meio*} (NF-e/NFC-e)", "servico*, valor* (NFS-e)", "natureza_operacao", "ind_pres",
                "ind_final", "info_adicional", "tributacao_informada", "programacao {dia*, hora, data_inicio, data_fim, modo}"],
     "exemplo": {"modelo": "55", "cnpj_emissor": "11222333000181", "id_externo": "CONTRATO-APOSTILAS-001",
                 "destinatario": {"cpf_cnpj": "11444777000161", "ind_ie_dest": "9"},
                 "itens": [{"codigo": "APOSTILA-01", "descricao": "APOSTILAS ESCOLARES", "ncm": "49011000",
                            "unidade": "UN", "quantidade": "1", "valor_unitario": "13000.00"}],
                 "pagamento": {"meio": "15"}, "tributacao_informada": "ICMS IMUNE / PIS/COFINS IMUNE",
                 "programacao": {"dia": 5, "modo": "automatico"}}},
    {"acao": "nota.preparar", "descricao": "Mesmo pacote do nota.verificar: grava destinatário, produtos e "
     "programação de uma vez. Emissor que ainda não existe é cadastrado automaticamente pela Receita, como a tela "
     "faz (chave de perfil admin; NF-e/NFC-e só de empresa de MS). Se faltar dado da origem, nada é gravado e volta "
     "a lista do que mandar. O que depender da Central (certificado, regra tributária) vira pendência no painel e é "
     "reprocessado pela equipe. A nota sai pela programação, na data.", "exemplo": {"modelo": "55", "...": "igual ao nota.verificar"}},
    {"acao": "empresa.analisar", "descricao": "Consulta o CNPJ na Receita e analisa as atividades (CNAE): serviços e "
     "modelos sugeridos, se precisa de inscrição estadual e regime sugerido. Não grava nada.",
     "exemplo": {"cnpj": "34627266000180"}},
    {"acao": "cliente.salvar", "descricao": "Cria ou atualiza cliente/destinatário (chave: cpf_cnpj no emissor). "
     "CNPJ: razão social e endereço vêm da Receita quando faltarem; CEP completa o município.",
     "campos": ["cnpj_emissor*", "cpf_cnpj* (ou nif para exterior)", "razao_social", "id_externo", "email",
                "emails_copia", "telefone", "cep", "logradouro", "numero", "complemento", "bairro", "municipio_ibge",
                "uf", "inscricao_estadual", "ind_ie_dest (1, 2 ou 9; NF-e)", "ativo"],
     "exemplo": {"cnpj_emissor": "34627266000180", "cpf_cnpj": "11222333000181", "email": "financeiro@cliente.com.br",
                 "id_externo": "CLI-001"}},
    {"acao": "produto.salvar", "descricao": "Cria ou atualiza produto do emissor (chave: codigo). Usado na NF-e/NFC-e.",
     "campos": ["cnpj_emissor*", "codigo*", "descricao*", "ncm* (8 dígitos)", "unidade*", "cest", "gtin", "origem",
                "valor_unitario", "ativo"],
     "exemplo": {"cnpj_emissor": "34627266000180", "codigo": "P001", "descricao": "PRODUTO EXEMPLO", "ncm": "21069090",
                 "unidade": "UN", "valor_unitario": "10.00"}},
    {"acao": "programacao.salvar", "descricao": "Cria ou atualiza a programação de emissão (chave: id_externo no "
     "emissor). NFS-e: cliente, servico (código 17.06 / 170601 ou nome) e valor. NF-e/NFC-e: itens por código de "
     "produto e pagamento. Valor diferente numa NFS-e vira reajuste a partir de valor_desde (padrão: mês atual). "
     "Devolve a análise da nota de teste e as próximas datas.",
     "campos": ["cnpj_emissor*", "id_externo*", "modelo (NFSE, 55, 65)", "cliente (CPF/CNPJ ou id_externo)",
                "servico", "valor", "valor_desde", "dia*", "hora", "data_inicio", "data_fim", "competencia_ref",
                "modo (automatico|aprovacao)", "status", "politica_dia_nao_util", "politica_atraso",
                "descricao_complementar", "enviar_email", "itens [{produto, quantidade, valor_unitario}]",
                "pagamento {meio}", "natureza_operacao", "ind_pres", "ind_final", "info_adicional"],
     "exemplo": {"cnpj_emissor": "34627266000180", "id_externo": "CONTRATO-001", "cliente": "11222333000181",
                 "servico": "17.06", "valor": "1500.00", "dia": 5, "modo": "automatico"}},
    {"acao": "programacao.status", "descricao": "Ativa, pausa ou encerra uma programação.",
     "exemplo": {"cnpj_emissor": "34627266000180", "id_externo": "CONTRATO-001", "status": "pausada"}},
    {"acao": "consultar.emissores", "descricao": "Situação de cada emissor para produção (certificado, serviços, "
     "pendências), a mesma análise da Revisão para produção.", "exemplo": {}},
    {"acao": "consultar.programacoes", "descricao": "Programações do emissor.", "exemplo": {"cnpj_emissor": "34627266000180"}},
    {"acao": "consultar.previa", "descricao": "Prévia das notas do mês (datas, valores e situação de cada uma).",
     "exemplo": {"ano": 2026, "mes": 12, "cnpj_emissor": "34627266000180"}},
]
ACOES = {c["acao"] for c in COMANDOS}


class Falha(Exception):
    """Erro do comando. `extra` vai junto na resposta (ex.: a lista do que falta no pacote da nota)."""

    def __init__(self, msg: str, extra: dict | None = None):
        super().__init__(msg)
        self.extra = extra or {}


def _erros_pydantic_lista(e: ValidationError) -> list[str]:
    from ..services.importer_cadastros import _erros_pydantic
    return _erros_pydantic(e)


# ------------------------------------------------------------------------------- autenticação por chave
def chave_ctx(request: Request, authorization: str | None = Header(None), x_chave_automacao: str | None = Header(None),
              db: Session = Depends(get_db)) -> tuple[Ctx, AutomationKey]:
    tok = (x_chave_automacao or "").strip()
    if not tok and authorization and authorization.lower().startswith("bearer "):
        tok = authorization[7:].strip()
    ip = request.client.host if request.client else None
    k = db.scalar(select(AutomationKey).where(AutomationKey.token_hash == token_hash(tok))) if tok else None
    if not k or not k.ativa:
        rate_limit(f"automacao-falha:{ip}", 20, 300)
        raise HTTPException(401, "Chave de automação inválida ou revogada")
    rate_limit(f"automacao:{k.id}", 120, 60)
    user = db.get(User, k.user_id)
    k.ultimo_uso_em = utcnow()
    db.commit()
    return Ctx(user=user, session=None, tenant_id=k.tenant_id, role=k.perfil, ip=ip), k  # type: ignore[arg-type]


# ------------------------------------------------------------------------------- tela (administrador)
class ChaveIn(BaseModel):
    nome: str = Field(min_length=2, max_length=80)
    perfil: str = Field("fiscal", pattern="^(admin|fiscal)$")


def _chave_out(k: AutomationKey) -> dict:
    return {"id": str(k.id), "nome": k.nome, "prefixo": k.prefixo, "perfil": k.perfil, "ativa": k.ativa,
            "criada_em": k.created_at.isoformat() if k.created_at else None,
            "ultimo_uso_em": k.ultimo_uso_em.isoformat() if k.ultimo_uso_em else None}


@router.get("/chaves")
def listar_chaves(ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    return [_chave_out(k) for k in db.scalars(select(AutomationKey).where(AutomationKey.tenant_id == ctx.tenant_id)
                                              .order_by(AutomationKey.created_at.desc()))]


@router.post("/chaves")
def criar_chave(body: ChaveIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    tok = "ctpa_" + new_token()
    prefixo = tok[:13]
    tecnico = User(email=f"automacao.{uuid.uuid4().hex[:12]}@central.local", nome=f"Automação: {body.nome}"[:160],
                   password_hash=hash_password(new_token()), ativo=False)  # inativo: não faz login na tela
    db.add(tecnico)
    db.flush()
    k = AutomationKey(tenant_id=ctx.tenant_id, nome=body.nome, prefixo=prefixo, token_hash=token_hash(tok),
                      perfil=body.perfil, user_id=tecnico.id, criado_por=ctx.user.id)
    db.add(k)
    db.flush()
    audit.registrar(db, "automacao.chave_criada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="automation_key",
                    entidade_id=k.id, detalhes={"nome": body.nome, "perfil": body.perfil}, ip=ctx.ip)
    db.commit()
    return {**_chave_out(k), "chave": tok}  # a chave completa só aparece agora


@router.post("/chaves/{kid}/revogar")
def revogar_chave(kid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    k = db.get(AutomationKey, kid)
    if not k or k.tenant_id != ctx.tenant_id:
        raise HTTPException(404, "Chave não encontrada")
    k.ativa = False
    audit.registrar(db, "automacao.chave_revogada", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    entidade="automation_key", entidade_id=k.id, ip=ctx.ip)
    db.commit()
    return _chave_out(k)


@router.get("/registro")
def registro(limit: int = Query(100, le=500), so_erros: bool = False, ctx: Ctx = Depends(tenant_ctx("admin")),
             db: Session = Depends(get_db)):
    st = select(AutomationLog).where(AutomationLog.tenant_id == ctx.tenant_id)
    if so_erros:
        st = st.where(AutomationLog.ok.is_(False))
    nomes = {k.id: k.nome for k in db.scalars(select(AutomationKey).where(AutomationKey.tenant_id == ctx.tenant_id))}
    return [{**to_dict(x), "chave": nomes.get(x.key_id)}
            for x in db.scalars(st.order_by(AutomationLog.created_at.desc()).limit(limit))]


@router.get("/guia")
def guia(ctx: Ctx = Depends(tenant_ctx("admin"))):
    return {"comandos": COMANDOS, "max_comandos": MAX_COMANDOS}


# ------------------------------------------------------------------------------- painel: saúde da integração
def _atencao(x: AutomationLog) -> list[str]:
    """Comando aceito, mas com algo que precisa de olho humano antes da emissão."""
    res = x.resultado or {}
    itens = []
    if x.acao == "nota.preparar" and res.get("pronto_para_emitir") is False:
        for p in res.get("pendentes") or []:
            itens.append(p.get("mensagem") + (f" — {p['como_resolver']}" if p.get("como_resolver") else ""))
    if res.get("nota_teste_ok") is False:
        itens.append("A nota de teste desta programação tem erro de validação: ela seria recusada na emissão.")
    for a in res.get("avisos") or []:
        if a.startswith("Nota de teste:") and res.get("nota_teste_ok") is not False:
            itens.append(a)
        elif "aguarda a autorização de produção" in a:
            itens.append("Programação aguardando autorização de produção (Administração › Revisão para produção).")
        elif "sem endereço completo" in a or "sem e-mail" in a:
            itens.append(a)
    return list(dict.fromkeys(itens))


def _item_painel(x: AutomationLog, nomes: dict) -> dict:
    res = x.resultado or {}
    return {"id": str(x.id), "quando": x.created_at.isoformat(), "acao": x.acao, "referencia": x.referencia,
            "chave": nomes.get(x.key_id), "erro": res.get("erro"),
            "orientacao": (res.get("orientacao") or orientacao(res.get("erro") or "")) if not x.ok else None,
            "pendentes": res.get("pendentes") or [], "correcoes": res.get("correcoes") or [],
            "avisos": res.get("avisos") or [], "emissao": res.get("emissao"),
            "pode_reprocessar": bool(res.get("dados")) and x.acao in ACOES}


@router.get("/painel")
def painel(dias: int = Query(7, ge=1, le=90), ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    desde = utcnow() - dt.timedelta(days=dias)
    nomes = {k.id: k.nome for k in db.scalars(select(AutomationKey).where(AutomationKey.tenant_id == ctx.tenant_id))}
    logs = list(db.scalars(select(AutomationLog).where(AutomationLog.tenant_id == ctx.tenant_id,
                                                       AutomationLog.created_at >= desde)
                           .order_by(AutomationLog.created_at.desc())))
    reais = [x for x in logs if not x.simulado]
    # situação de cada cadastro/programação = o último comando gravado dele (um acerto depois resolve o erro)
    ultimo: dict = {}
    for x in reais:
        ultimo.setdefault((x.acao, x.referencia or str(x.id)), x)
    pendencias = [_item_painel(x, nomes) for x in ultimo.values() if not x.ok and not x.resolvido_em]
    atencao = []
    for x in ultimo.values():
        if x.ok and not x.resolvido_em and x.acao in ("programacao.salvar", "nota.preparar"):
            itens = _atencao(x)
            if itens:
                atencao.append({**_item_painel(x, nomes), "itens": itens})
    corrigidos = [x for x in logs if (x.resultado or {}).get("correcoes")]
    if pendencias:
        situacao = "erro"
    elif atencao:
        situacao = "atencao"
    else:
        situacao = "ok"
    return {
        "situacao": situacao, "dias": dias,
        "ultimo_comando_em": logs[0].created_at.isoformat() if logs else None,
        "totais": {"recebidos": len(logs), "gravados_ok": sum(1 for x in reais if x.ok),
                   "com_erro": sum(1 for x in reais if not x.ok), "simulados": len(logs) - len(reais),
                   "simulados_com_erro": sum(1 for x in logs if x.simulado and not x.ok),
                   "corrigidos_automaticamente": len(corrigidos), "pendencias": len(pendencias),
                   "atencao": len(atencao)},
        "pendencias": pendencias, "atencao": atencao,
        "correcoes_recentes": [_item_painel(x, nomes) for x in corrigidos[:20]],
    }


def _log_da_tela(db: Session, ctx: Ctx, lid: uuid.UUID) -> AutomationLog:
    x = db.get(AutomationLog, lid)
    if not x or x.tenant_id != ctx.tenant_id:
        raise HTTPException(404, "Registro não encontrado")
    return x


@router.post("/registro/{lid}/resolver")
def resolver(lid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    x = _log_da_tela(db, ctx, lid)
    x.resolvido_em, x.resolvido_por = utcnow(), ctx.user.id
    audit.registrar(db, "automacao.pendencia_resolvida", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    entidade="automation_log", entidade_id=x.id, detalhes={"acao": x.acao, "referencia": x.referencia},
                    ip=ctx.ip)
    db.commit()
    return {"ok": True}


@router.post("/registro/{lid}/reprocessar")
def reprocessar(lid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    """Executa de novo o mesmo comando (dados guardados) depois que a causa foi resolvida aqui na Central."""
    x = _log_da_tela(db, ctx, lid)
    dados = (x.resultado or {}).get("dados")
    if not dados:
        raise HTTPException(409, "Este registro não guardou os dados do comando; peça ao sistema de origem para reenviar")
    # roda com o perfil da chave que enviou (reprocessar não dá mais poder do que a chave tinha)
    k = db.get(AutomationKey, x.key_id)
    ctx_chave = Ctx(user=ctx.user, session=ctx.session, tenant_id=ctx.tenant_id, role=k.perfil if k else "fiscal",
                    ip=ctx.ip)
    r = executar_um(db, ctx_chave, x.acao, dict(dados), aplicar=True)
    novo = _registrar(db, ctx.tenant_id, x.key_id, str(uuid.uuid4()), x.acao, x.referencia, False, r)
    if r["ok"]:
        x = db.get(AutomationLog, lid)
        x.resolvido_em, x.resolvido_por = utcnow(), ctx.user.id
    audit.registrar(db, "automacao.reprocessado", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                    entidade="automation_log", entidade_id=novo.id, detalhes={"ok": r["ok"], "origem": str(lid)}, ip=ctx.ip)
    db.commit()
    r.pop("_dados", None)
    return r


# ------------------------------------------------------------------------------- uso pela automação
@router.get("/v1/ping")
def ping(par: tuple = Depends(chave_ctx), db: Session = Depends(get_db)):
    ctx, k = par
    ems = db.scalars(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id).order_by(Issuer.razao_social))
    return {"ok": True, "chave": k.nome, "perfil": k.perfil,
            "emissores": [{"cnpj": i.cnpj, "razao_social": i.razao_social, "ambiente": i.ambiente,
                           "em_producao": i.ambiente == "producao" and i.producao_autorizada, "ativo": i.ativo}
                          for i in ems]}


@router.get("/v1/comandos")
def comandos(par: tuple = Depends(chave_ctx)):
    return {"comandos": COMANDOS, "max_comandos": MAX_COMANDOS,
            "uso": "POST /api/automacao/v1/executar {comandos: [{acao, dados, ref?}], simular?: bool}",
            "para_emitir_nota": "Veja GET /api/automacao/v1/requisitos (o que enviar) e use nota.verificar / "
                                "nota.preparar com o pacote completo da nota."}


@router.get("/v1/requisitos")
def requisitos_v1(modelo: str | None = None, par: tuple = Depends(chave_ctx)):
    """O que o sistema de origem precisa enviar para a Central emitir cada tipo de nota."""
    from .automacao_nota import MODELOS, requisitos
    m = (modelo or "").upper() or None
    if m and m not in MODELOS:
        raise HTTPException(422, "modelo: use NFSE, 55 ou 65 (ou não informe, para ver todos)")
    return requisitos(m)


class ComandoIn(BaseModel):
    acao: str
    dados: dict = Field(default_factory=dict)
    ref: str | None = Field(None, max_length=120)  # devolvida no resultado, para o outro lado casar as respostas


class ExecutarIn(BaseModel):
    comandos: list[ComandoIn] = Field(min_length=1, max_length=MAX_COMANDOS)
    simular: bool = False


@router.post("/v1/executar")
def executar(body: ExecutarIn, par: tuple = Depends(chave_ctx), db: Session = Depends(get_db)):
    """Executa os comandos na ordem enviada; cada um é independente (um erro não desfaz os anteriores)."""
    ctx, k = par
    lote = str(uuid.uuid4())
    resultados = []
    for c in body.comandos:
        r = executar_um(db, ctx, c.acao, c.dados, aplicar=not body.simular)
        r["ref"] = c.ref
        resultados.append(r)
        _registrar(db, ctx.tenant_id, k.id, lote, r.get("acao") or c.acao, c.ref or _referencia(c.dados), body.simular, r)
    ok = sum(1 for r in resultados if r["ok"])
    for r in resultados:
        r.pop("_dados", None)
    return {"lote": lote, "simulado": body.simular, "total": len(resultados), "ok": ok, "com_erro": len(resultados) - ok,
            "resultados": resultados}


def _registrar(db: Session, tenant_id, key_id, lote: str, acao: str, referencia: str | None, simulado: bool, r: dict):
    # guarda os dados (já corrigidos) para poder reprocessar pela tela depois de resolver a causa
    res = {x: r.get(x) for x in ("erro", "avisos", "acao_feita", "id", "correcoes")}
    res["dados"] = r.get("_dados")
    if isinstance(r.get("analise"), dict):
        res["nota_teste_ok"] = r["analise"].get("nota_teste_ok")
    for x in ("producao_autorizada", "orientacao", "pronto_para_emitir", "valor_calculado", "emissao"):
        if r.get(x) is not None:
            res[x] = r[x]
    if "faltando_da_origem" in r or "depende_da_central" in r:  # pacote da nota: o que falta, para o painel
        res["pendentes"] = (r.get("faltando_da_origem") or []) + (r.get("depende_da_central") or [])
    lg = AutomationLog(tenant_id=tenant_id, key_id=key_id, lote=lote, acao=acao[:40],
                       referencia=(referencia or "")[:160] or None, simulado=simulado, ok=r["ok"], resultado=res)
    db.add(lg)
    db.commit()
    return lg


def _referencia(d: dict) -> str:
    return " ".join(str(d[x]) for x in ("cnpj_emissor", "id_externo", "cpf_cnpj", "codigo", "cnpj") if d.get(x))


def executar_um(db: Session, ctx: Ctx, acao: str, dados: dict, *, aplicar: bool) -> dict:
    from ..services.importer_cadastros import _erros_pydantic
    from . import automacao_nota as nota
    original = str(acao).strip().lower()
    acao = ALIAS_ACAO.get(original, original)
    correcoes: list[str] = []
    if original in EMITIR_AGORA:
        acao = "nota.preparar"
        correcoes.append(f"'{original}' entendido como nota.preparar: a automação não transmite nota na hora; a nota "
                         "sai pela programação (dia/hora), com as autorizações da Central")
    if acao not in ACOES:
        return {"acao": acao, "ok": False, "erro": f"Ação desconhecida. Use: {', '.join(sorted(ACOES))}. Para saber o que "
                "enviar para emitir uma nota: GET /api/automacao/v1/requisitos", "avisos": [], "correcoes": [],
                "orientacao": orientacao("ação desconhecida")}
    avisos: list[str] = []
    base = {"acao": acao, "_dados": dados if isinstance(dados, dict) else {}}
    extra: dict = {}
    try:
        dados = base["_dados"] = normalizar(acao, dados or {}, correcoes)
        fn = {"empresa.analisar": _empresa_analisar, "cliente.salvar": _cliente_salvar, "produto.salvar": _produto_salvar,
              "programacao.salvar": _programacao_salvar, "programacao.status": _programacao_status,
              "consultar.emissores": _consultar_emissores, "consultar.programacoes": _consultar_programacoes,
              "consultar.previa": _consultar_previa, "nota.requisitos": nota.nota_requisitos,
              "nota.verificar": nota.nota_verificar, "nota.preparar": nota.nota_preparar}[acao]
        out = fn(db, ctx, dados, aplicar, avisos)
        correcoes += out.pop("_correcoes", [])
        if "_dados_normalizados" in out:
            base["_dados"] = out.pop("_dados_normalizados")
        return {**base, "ok": True, **out, "avisos": avisos, "correcoes": correcoes}
    except Falha as e:
        erro = str(e)
        extra = dict(e.extra)
        correcoes += [c for c in extra.pop("correcoes", []) if c not in correcoes]
        if "_dados_normalizados" in extra:
            base["_dados"] = extra.pop("_dados_normalizados")
    except HTTPException as e:
        erro = e.detail if isinstance(e.detail, str) else str(e.detail)
    except ValidationError as e:
        erro = "; ".join(_erros_pydantic(e))
    except BloqueioFiscal as e:
        erro = str(e)
    except Exception:  # noqa: BLE001
        log.exception("automacao: falha em %s", acao)
        erro = "Erro interno ao processar o comando (registrado no log do servidor)"
    db.rollback()
    orient = extra.pop("orientacao", None) or orientacao(erro)
    return {**base, **extra, "ok": False, "erro": erro, "avisos": avisos, "correcoes": correcoes, "orientacao": orient}


# ------------------------------------------------------------------------------- correções automáticas seguras
# Só ajustes de FORMA (nome de campo, formato de número, maiúsculas, acentos): nunca inventam dado fiscal.
# Tudo o que é corrigido volta em "correcoes" e fica no registro.
ALIAS_ACAO = {"cliente.criar": "cliente.salvar", "destinatario.salvar": "cliente.salvar", "tomador.salvar": "cliente.salvar",
              "produto.criar": "produto.salvar", "programacao.criar": "programacao.salvar",
              "recorrencia.salvar": "programacao.salvar", "programacao.atualizar": "programacao.salvar",
              "nota.requisito": "nota.requisitos", "requisitos": "nota.requisitos", "nota.validar": "nota.verificar",
              "nota.conferir": "nota.verificar", "emissao.verificar": "nota.verificar",
              "emissao.preparar": "nota.preparar", "nota.programar": "nota.preparar"}
# pedidos de "emitir agora": viram nota.preparar (a nota sai pela programação, com as travas da Central)
EMITIR_AGORA = {"nota.emitir", "emitir", "nota.criar", "nfe.emitir", "nfse.emitir", "emissao.criar", "emitir.nota",
                "emissao.emitir"}
ALIAS_CAMPO = {
    "*": {"emissor": "cnpj_emissor", "cnpj_empresa": "cnpj_emissor", "empresa_cnpj": "cnpj_emissor",
          "cnpj_prestador": "cnpj_emissor", "cnpjemissor": "cnpj_emissor"},
    "cliente.salvar": {"cnpj": "cpf_cnpj", "cpf": "cpf_cnpj", "documento": "cpf_cnpj", "cnpj_cpf": "cpf_cnpj",
                       "cpfcnpj": "cpf_cnpj", "nome": "razao_social", "razao": "razao_social", "e-mail": "email",
                       "ibge": "municipio_ibge", "codigo_ibge": "municipio_ibge", "cod_municipio": "municipio_ibge",
                       "ie": "inscricao_estadual", "endereco": "logradouro", "rua": "logradouro",
                       "codigo": "id_externo", "id": "id_externo"},
    "produto.salvar": {"cod": "codigo", "codigo_produto": "codigo", "nome": "descricao", "descricao_produto": "descricao",
                       "un": "unidade", "unid": "unidade", "preco": "valor_unitario", "valor": "valor_unitario",
                       "ean": "gtin"},
    "programacao.salvar": {"tomador": "cliente", "destinatario": "cliente", "cliente_cnpj": "cliente",
                           "cpf_cnpj": "cliente", "cliente_id": "cliente", "codigo_servico": "servico",
                           "servico_codigo": "servico", "item_lista": "servico", "dia_emissao": "dia",
                           "valor_mensal": "valor", "valor_servico": "valor", "contrato": "id_externo",
                           "descricao": "descricao_complementar", "discriminacao": "descricao_complementar"},
    "programacao.status": {"contrato": "id_externo"},
    "nota.verificar": {"tomador": "destinatario", "cliente": "destinatario", "comprador": "destinatario",
                       "produtos": "itens", "contrato": "id_externo", "tributacao": "tributacao_informada",
                       "forma_pagamento": "pagamento", "meio_pagamento": "pagamento", "natureza": "natureza_operacao",
                       "codigo_servico": "servico", "valor_servico": "valor", "valor_mensal": "valor"},
}
ALIAS_CAMPO["nota.preparar"] = ALIAS_CAMPO["nota.verificar"]
MODELO = {"NFSE": "NFSE", "NFS-E": "NFSE", "NFS": "NFSE", "55": "55", "NFE": "55", "NF-E": "55", "65": "65", "NFCE": "65",
          "NFC-E": "65"}
MODO = {"automatico": "automatico", "automatica": "automatico", "auto": "automatico", "aprovacao": "aprovacao",
        "manual": "aprovacao", "aprovar": "aprovacao"}
STATUS = {"ativa": "ativa", "ativo": "ativa", "ativar": "ativa", "pausada": "pausada", "pausado": "pausada",
          "pausar": "pausada", "suspensa": "pausada", "encerrada": "encerrada", "encerrado": "encerrada",
          "encerrar": "encerrada", "cancelada": "encerrada"}


def _sem_acento(s: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _numero_br(v, campo: str, correcoes: list[str]):
    """'R$ 1.500,00' -> '1500.00'. Só mexe quando o formato é inequívoco; '1.500' é recusado (mil ou um e meio?)."""
    if not isinstance(v, str):
        return v
    try:
        d = ler_numero(v)
    except NumeroAmbiguo as e:
        raise Falha(f"{campo}: {e}") from None
    if d is None:
        return v
    s = texto_numero(d)
    if s != v:
        correcoes.append(f"{campo}: '{v}' convertido para {s}")
    return s


def normalizar(acao: str, dados: dict, correcoes: list[str]) -> dict:
    if not isinstance(dados, dict):
        return {}
    d: dict = {}
    mapa = {**ALIAS_CAMPO["*"], **ALIAS_CAMPO.get(acao, {})}
    for k, v in dados.items():
        chave = str(k).strip()
        nome = chave.lower().replace(" ", "_")
        destino = mapa.get(nome, nome)
        if destino != chave and destino in dados and chave != destino:
            continue  # o campo certo também veio: vale o certo
        if destino != chave:
            correcoes.append(f"campo '{chave}' entendido como '{destino}'")
        d[destino] = v.strip() if isinstance(v, str) else v
    for campo in ("valor", "valor_unitario"):
        if campo in d:
            d[campo] = _numero_br(d[campo], campo, correcoes)
    if isinstance(d.get("itens"), list):
        for i, it in enumerate(d["itens"], 1):
            if isinstance(it, dict):
                for campo in ("quantidade", "valor_unitario", "desconto"):
                    if campo in it:
                        it[campo] = _numero_br(it[campo], f"itens[{i}].{campo}", correcoes)
                if acao == "programacao.salvar" and "codigo" in it and "produto" not in it:
                    it["produto"] = it.pop("codigo")
                    correcoes.append(f"itens[{i}]: campo 'codigo' entendido como 'produto'")
    if isinstance(d.get("dia"), str) and d["dia"].isdigit():
        d["dia"] = int(d["dia"])
    if "modelo" in d and d["modelo"] is not None:
        m = MODELO.get(str(d["modelo"]).strip().upper().replace(" ", ""))
        if m and m != d["modelo"]:
            correcoes.append(f"modelo: '{d['modelo']}' entendido como {m}")
            d["modelo"] = m
    for campo, tabela in (("modo", MODO), ("status", STATUS)):
        if isinstance(d.get(campo), str):
            v = tabela.get(_sem_acento(d[campo]).lower())
            if v and v != d[campo]:
                correcoes.append(f"{campo}: '{d[campo]}' entendido como {v}")
                d[campo] = v
    for campo in ("email", "emails_copia"):
        if isinstance(d.get(campo), str) and d[campo] != d[campo].lower().replace(";", ","):
            d[campo] = d[campo].lower().replace(";", ",")
            correcoes.append(f"{campo}: ajustado para minúsculas")
    for campo in ("uf", "unidade"):
        if isinstance(d.get(campo), str) and d[campo] != d[campo].upper():
            d[campo] = d[campo].upper()
            correcoes.append(f"{campo}: ajustado para maiúsculas")
    return d


# ------------------------------------------------------------------------------- orientação dos erros
def orientacao(erro: str) -> dict:
    """Diz o que fazer e quem resolve: 'origem' (o sistema/Claude que envia), 'central' (alguém aqui na tela,
    porque precisa de autorização) ou 'suporte'."""
    e = (erro or "").lower()
    regras = [
        ("emissor" in e and "não cadastrado na central" in e, "central", "/cadastros/emissores",
         "O emissor não existe na Central. Cadastre a empresa em Cadastros › Emissores (com certificado) e depois "
         "clique em Reprocessar."),
        ("serviços ativos" in e, "central", "/cadastros/servicos",
         "O serviço não está ativo para este emissor. Ativar um serviço muda a tributação, por isso precisa de "
         "autorização: cadastre-o em Cadastros › Serviços e depois clique em Reprocessar."),
        ("ambíguo" in e, "origem", None,
         "O sistema de origem deve enviar o código do serviço com 6 dígitos (ex.: 170601)."),
        ("cliente:" in e and "não cadastrado" in e, "origem", None,
         "O cliente não existe neste emissor. Clientes com CNPJ são cadastrados automaticamente pela Receita; para "
         "CPF ou exterior, o sistema de origem deve enviar cliente.salvar antes."),
        ("produto" in e and "não cadastrado" in e, "origem", None,
         "O sistema de origem deve enviar o produto (produto.salvar, com NCM) antes da programação."),
        ("módulo de nf-e desligado" in e, "central", "/administracao/sistema",
         "O módulo de NF-e está desligado no servidor. Ligar é decisão do administrador."),
        ("trocar o modelo" in e, "origem", None,
         "Uma programação não muda de modelo. O sistema de origem deve usar outro id_externo para o novo modelo."),
        ("erro interno" in e, "suporte", None,
         "Falha inesperada do servidor (detalhe no log). Clique em Reprocessar; se repetir, avise o suporte."),
        ("receita" in e and ("indispon" in e or "tempo" in e or "falh" in e), "central", None,
         "Consulta à Receita indisponível no momento. Clique em Reprocessar mais tarde."),
        ("ação desconhecida" in e, "origem", None,
         "O sistema de origem usou um comando que não existe. A lista certa está em GET /v1/comandos."),
    ]
    for cond, quem, link, texto in regras:
        if cond:
            return {"quem": quem, "texto": texto, "link": link}
    return {"quem": "origem", "link": None,
            "texto": "Dado faltando ou inválido no sistema de origem: o outro Claude deve corrigir e reenviar o comando."}


# ------------------------------------------------------------------------------- comandos
def _emissor(db: Session, ctx: Ctx, d: dict) -> Issuer:
    cnpj = limpar_documento(str(d.get("cnpj_emissor") or ""))
    if not cnpj:
        raise Falha("cnpj_emissor: obrigatório")
    i = db.scalar(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id, Issuer.cnpj == cnpj))
    if not i:
        raise Falha(f"cnpj_emissor: emissor {cnpj} não cadastrado na Central (o nota.preparar, com o pacote da nota, "
                    "cadastra o emissor automaticamente pela Receita)")
    return i


def _texto(v) -> str:
    if isinstance(v, bool):
        return "SIM" if v else "NAO"
    return "" if v is None else str(v)


def _empresa_analisar(db, ctx, d, aplicar, avisos):
    from .cnpj import consultar_cnpj
    cnpj = limpar_documento(str(d.get("cnpj") or ""))
    if len(cnpj) != 14:
        raise Falha("cnpj: informe os 14 dígitos")
    return {"resultado": consultar_cnpj(cnpj, ctx)}


def _cliente_salvar(db, ctx, d, aplicar, avisos):
    from ..services.importer_cadastros import COLUNAS, confirmar_tomadores, validar_tomadores
    permitidos = {c[0] for c in COLUNAS["tomadores"]}
    estranhos = sorted(set(d) - permitidos)
    if estranhos:
        avisos.append(f"Campos ignorados: {', '.join(estranhos)}")
    em = _emissor(db, ctx, d)
    reg = {k: _texto(v) for k, v in d.items() if k in permitidos}
    reg.update(_linha=1, cnpj_emissor=em.cnpj)
    res = validar_tomadores(db, ctx.tenant_id, [reg])
    linha = res["linhas"][0]
    avisos += linha["avisos"]
    if linha["erros"]:
        raise Falha("; ".join(linha["erros"]))
    out = {"acao_feita": linha["acao"], "completado_pela_receita": linha["receita"], "dados": linha["dados"]}
    if not aplicar:
        db.rollback()
        return out
    confirmar_tomadores(db, ctx.tenant_id, [linha], False)
    dados = linha["dados"]
    cond = Customer.documento == dados["documento"] if dados.get("documento") else Customer.nif == dados.get("nif")
    c = db.scalar(select(Customer).where(Customer.tenant_id == ctx.tenant_id, Customer.issuer_id == em.id, cond))
    audit.registrar(db, "tomador.criado" if linha["acao"] == "criar" else "tomador.alterado", tenant_id=ctx.tenant_id,
                    user_id=ctx.user.id, entidade="customer", entidade_id=c.id, detalhes={"origem": "automacao"}, ip=ctx.ip)
    db.commit()
    return {**out, "id": str(c.id)}


def _produto_salvar(db, ctx, d, aplicar, avisos):
    from .fiscal import ProdutoIn, criar_produto, editar_produto, gtin_valido
    if not get_settings().modulos_dfe_habilitados:
        raise Falha("Módulo de NF-e desligado no servidor: produtos não podem ser cadastrados")
    em = _emissor(db, ctx, d)
    campos = {k: v for k, v in d.items() if k in ProdutoIn.model_fields and k != "issuer_id" and v not in (None, "")}
    if "ncm" in campos:
        campos["ncm"] = limpar_documento(str(campos["ncm"]))
    p = db.scalar(select(Product).where(Product.tenant_id == ctx.tenant_id, Product.issuer_id == em.id,
                                        Product.codigo == str(d.get("codigo") or "")))
    if p:
        base = {k: getattr(p, k) for k in ProdutoIn.model_fields if k != "issuer_id"}
        campos = {**{k: v for k, v in base.items() if v is not None}, **campos}
    body = ProdutoIn(issuer_id=em.id, **campos)
    if body.gtin and not gtin_valido(body.gtin):
        raise Falha("gtin: dígito verificador inválido")
    out = {"acao_feita": "atualizar" if p else "criar"}
    if not aplicar:
        return out
    r = editar_produto(p.id, body, ctx, db) if p else criar_produto(body, ctx, db)
    audit.registrar(db, "produto.salvo", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="product",
                    entidade_id=r["id"], detalhes={"origem": "automacao"}, ip=ctx.ip)
    db.commit()
    return {**out, "id": str(r["id"])}


def _cliente_da_regra(db, em: Issuer, ref) -> Customer:
    ref = str(ref).strip()
    doc = limpar_documento(ref)
    conds = [Customer.external_id == ref]
    if doc:
        conds.append(Customer.documento == doc)
    from sqlalchemy import or_
    achados = list(db.scalars(select(Customer).where(Customer.issuer_id == em.id, or_(*conds))))
    if not achados:
        raise Falha(f"cliente: {ref} não cadastrado neste emissor (envie cliente.salvar antes)")
    return achados[0]


def _cliente_ou_cadastra(db, ctx, em: Issuer, ref, avisos: list, correcoes: list) -> Customer:
    """Cliente da programação. Se for um CNPJ ainda não cadastrado, cadastra com os dados da Receita (correção
    automática: é o mesmo que o cliente.salvar faria). CPF/exterior não dá para completar: volta o erro."""
    try:
        return _cliente_da_regra(db, em, ref)
    except Falha:
        doc = limpar_documento(str(ref))
        if len(doc) != 14:
            raise
    from ..services.importer_cadastros import confirmar_tomadores, validar_tomadores
    linha = validar_tomadores(db, ctx.tenant_id, [{"_linha": 1, "cnpj_emissor": em.cnpj, "cpf_cnpj": doc}])["linhas"][0]
    if linha["erros"]:
        raise Falha(f"cliente: {doc} não cadastrado neste emissor e não deu para cadastrar pela Receita: "
                    + "; ".join(linha["erros"]))
    confirmar_tomadores(db, ctx.tenant_id, [linha], False)
    db.flush()
    c = db.scalar(select(Customer).where(Customer.issuer_id == em.id, Customer.documento == doc))
    if not c:
        raise Falha(f"cliente: {doc} não cadastrado neste emissor (envie cliente.salvar antes)")
    audit.registrar(db, "tomador.criado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="customer",
                    entidade_id=c.id, detalhes={"origem": "automacao", "correcao_automatica": True}, ip=ctx.ip)
    avisos += [f"Cliente {doc}: {a}" for a in linha["avisos"]]
    if not c.email:
        avisos.append(f"Cliente {doc} cadastrado sem e-mail: a nota não será enviada por e-mail até informar um")
    correcoes.append(f"cliente {doc} não existia: cadastrado automaticamente com os dados da Receita "
                     f"({c.razao_social})")
    return c


def _servico(db, em: Issuer, ref) -> ServiceProfile:
    ref = str(ref).strip()
    dig = limpar_documento(ref)
    ativos = list(db.scalars(select(ServiceProfile).where(ServiceProfile.issuer_id == em.id, ServiceProfile.ativo.is_(True))))
    if dig and len(dig) in (4, 6):
        achados = [s for s in ativos if (s.codigo_trib_nacional or "").startswith(dig)]
    else:
        achados = [s for s in ativos if s.nome.strip().upper() == ref.upper()]
    if not achados:
        disp = ", ".join(sorted({f"{s.codigo_trib_nacional[:2]}.{s.codigo_trib_nacional[2:4]}"
                                 for s in ativos if s.codigo_trib_nacional})) or "nenhum"
        raise Falha(f"servico: {ref} não está entre os serviços ativos do emissor (ativos: {disp})")
    if len(achados) > 1:
        raise Falha(f"servico: {ref} é ambíguo ({', '.join(s.nome for s in achados)}); use o código de 6 dígitos ou o nome")
    return achados[0]


def _hoje() -> dt.date:
    return dt.datetime.now(ZoneInfo(get_settings().timezone)).date()


def _programacao_salvar(db, ctx, d, aplicar, avisos):
    from .recorrencias import CAMPOS, RuleIn, _out, _validar_refs, criar, editar
    em = _emissor(db, ctx, d)
    ext = str(d.get("id_externo") or "").strip()
    if not ext:
        raise Falha("id_externo: obrigatório (código da programação/contrato no seu sistema)")
    r = db.scalar(select(RecurrenceRule).where(RecurrenceRule.tenant_id == ctx.tenant_id, RecurrenceRule.issuer_id == em.id,
                                               RecurrenceRule.external_id == ext, RecurrenceRule.excluida_em.is_(None)))
    modelo = str(d.get("modelo") or (r.modelo if r else "NFSE")).upper()
    if r and modelo != r.modelo:
        raise Falha(f"modelo: a programação {ext} é {r.modelo}; não dá para trocar o modelo")
    base = {f: getattr(r, f) for f in CAMPOS if f not in ("modelo", "external_id")} if r else {}
    novos = {f: d[f] for f in CAMPOS if f in d and f not in ("modelo", "external_id", "customer_id", "service_profile_id",
                                                             "dados_dfe")}
    dados = {**base, **novos, "modelo": modelo, "external_id": ext}
    dados.setdefault("data_inicio", _hoje())
    correcoes: list[str] = []
    if d.get("cliente"):
        dados["customer_id"] = _cliente_ou_cadastra(db, ctx, em, d["cliente"], avisos, correcoes).id
    if modelo == "NFSE" and d.get("servico"):
        dados["service_profile_id"] = _servico(db, em, d["servico"]).id
    campos_dfe = ("pagamento", "info_adicional", "transporte", "natureza_operacao", "operacao", "finalidade", "ind_pres",
                  "ind_final", "referencias")
    if modelo != "NFSE" and any(x in d for x in ("itens", *campos_dfe)):
        dfe = dict(r.dados_dfe or {}) if r else {}
        dfe.update({x: d[x] for x in campos_dfe if x in d})
        if "itens" in d:
            dfe["itens"] = [_item(db, em, it) for it in d["itens"] or []]
        dados["dados_dfe"] = dfe
    novo_valor = None
    if r and modelo == "NFSE" and "valor" in d:
        try:
            novo_valor = Decimal(str(d["valor"])).quantize(Decimal("0.01"))
        except InvalidOperation:
            raise Falha("valor: número inválido") from None
        dados["valor"] = r.valor  # valor diferente vira reajuste (o valor base fica versionado)
    body = RuleIn(issuer_id=em.id, **dados)
    _validar_refs(db, ctx, body)
    out = {"acao_feita": "atualizar" if r else "criar", "analise": _analise(db, em, body, novo_valor, avisos),
           "_correcoes": correcoes}
    if not aplicar:
        db.rollback()
        return out
    salvo = editar(r.id, body, ctx, db) if r else criar(body, ctx, db)
    regra = db.get(RecurrenceRule, uuid.UUID(str(salvo["id"])))
    if novo_valor is not None:
        _reajustar(db, ctx, regra, novo_valor, d.get("valor_desde"), avisos)
    out.update(id=str(regra.id), producao_autorizada=regra.producao_autorizada, proximas=_proximas(db, regra, em))
    if em.ambiente == "producao" and not regra.producao_autorizada:
        avisos.append("Emissor em produção: a programação aguarda a autorização de produção de um administrador "
                      "(Administração › Revisão para produção). Chaves com perfil admin já gravam autorizada.")
    out["programacao"] = _out(db, regra)
    return out


def _item(db, em: Issuer, it: dict) -> dict:
    if not isinstance(it, dict):
        raise Falha("itens: cada item deve ser um objeto {produto, quantidade}")
    x = {k: v for k, v in it.items() if k in ("product_id", "quantidade", "valor_unitario", "desconto")}
    if it.get("produto"):
        p = db.scalar(select(Product).where(Product.issuer_id == em.id, Product.codigo == str(it["produto"])))
        if not p:
            raise Falha(f"itens: produto {it['produto']} não cadastrado neste emissor (envie produto.salvar antes)")
        x["product_id"] = str(p.id)
    if not x.get("product_id") or not x.get("quantidade"):
        raise Falha("itens: informe produto (código) e quantidade")
    return x


def _reajustar(db, ctx, regra: RecurrenceRule, valor: Decimal, desde, avisos):
    try:
        vig = (dt.date.fromisoformat(str(desde)) if desde else _hoje()).replace(day=1)
    except ValueError:
        raise Falha("valor_desde: use AAAA-MM-DD") from None
    reajustes = list(db.scalars(select(RecurrenceAdjustment).where(RecurrenceAdjustment.rule_id == regra.id)))
    # compara com o que vale hoje (já reajustado), não com o valor original da programação
    if valor_vigente(regra.valor, [(a.vigente_desde, a.valor) for a in reajustes], vig) == valor:
        return
    a = next((x for x in reajustes if x.vigente_desde == vig), None)
    if a:
        a.valor = valor
    else:
        db.add(RecurrenceAdjustment(tenant_id=ctx.tenant_id, rule_id=regra.id, vigente_desde=vig, valor=valor,
                                    motivo="Automação", created_by=ctx.user.id))
    audit.registrar(db, "recorrencia.reajuste", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="rule",
                    entidade_id=regra.id, detalhes={"desde": vig.isoformat(), "valor": str(valor), "origem": "automacao"})
    db.commit()
    avisos.append(f"Valor alterado para {valor} a partir da competência {vig:%m/%Y} (reajuste)")


def _analise(db, em: Issuer, body, valor: Decimal | None, avisos) -> dict:
    """NFS-e: monta e valida a nota de teste como seria emitida (sem gravar). DF-e: valor calculado pelos itens."""
    if body.modelo != "NFSE":
        return {"valor_calculado": str(body.valor) if body.valor is not None else None}
    from ..services.dps import leiaute, validar_snapshot
    from ..services.emission import montar_snapshot
    c = db.get(Customer, body.customer_id)
    s = db.get(ServiceProfile, body.service_profile_id)
    hoje = _hoje()
    valor = valor or body.valor
    sn = montar_snapshot(em, c, s, valor, hoje.replace(day=1), hoje, body.descricao_complementar)
    erros = validar_snapshot(sn, leiaute_dps=leiaute("producao"))
    if erros:
        avisos += [f"Nota de teste: {e}" for e in erros]
    if c.tipo_documento == "CNPJ" and not all((c.cep, c.municipio_ibge, c.logradouro)):
        avisos.append("Cliente sem endereço completo: a SEFIN recusa NFS-e para CNPJ assim (E0235)")
    return {"nota_teste_ok": not erros, "erros_nota_teste": erros, "valor_testado": str(valor)}


def _proximas(db, regra: RecurrenceRule, em: Issuer) -> list[dict]:
    from ..services.emission import ocorrencias_regra
    h, agora = _hoje(), utcnow()
    out = []
    for ano, mes in ((h.year, h.month), (h.year + (h.month == 12), h.month % 12 + 1)):
        oc = ocorrencias_regra(db, regra, em, ano, mes)
        if oc is not None and oc.data >= h:
            # mesma conta do agendador: horário já passado quando a programação foi gravada (ou além da tolerância)
            # não sai sozinho, vai para aprovação
            passou = (oc.quando_utc < (regra.created_at or agora)
                      or agora - oc.quando_utc > dt.timedelta(minutes=get_settings().tolerancia_atraso_min))
            out.append({"data": oc.data.isoformat(), "hora": oc.quando_local.strftime("%H:%M"),
                        "competencia": oc.competencia.isoformat(), "valor": str(oc.valor), "pulada": oc.pulada,
                        "horario_passou": passou})
    return out


def _programacao_status(db, ctx, d, aplicar, avisos):
    from .recorrencias import StatusIn, mudar_status
    em = _emissor(db, ctx, d)
    r = db.scalar(select(RecurrenceRule).where(RecurrenceRule.issuer_id == em.id,
                                               RecurrenceRule.external_id == str(d.get("id_externo") or ""),
                                               RecurrenceRule.excluida_em.is_(None)))
    if not r:
        raise Falha(f"id_externo: programação {d.get('id_externo')} não encontrada neste emissor")
    body = StatusIn(status=str(d.get("status") or ""))
    if not aplicar:
        return {"acao_feita": "status", "id": str(r.id)}
    mudar_status(r.id, body, ctx, db)
    return {"acao_feita": "status", "id": str(r.id), "status": body.status}


def _consultar_emissores(db, ctx, d, aplicar, avisos):
    from .revisao import revisar
    ems = list(db.scalars(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id, Issuer.ativo.is_(True))
                          .order_by(Issuer.razao_social)))
    out = [revisar(db, i) for i in ems]
    db.rollback()
    return {"resultado": out}


def _consultar_programacoes(db, ctx, d, aplicar, avisos):
    from .recorrencias import listar
    em = _emissor(db, ctx, d)
    return {"resultado": listar(issuer_id=em.id, customer_id=None, status=d.get("status"), ctx=ctx, db=db)}


def _consultar_previa(db, ctx, d, aplicar, avisos):
    from .recorrencias import previa
    h = _hoje()
    em = _emissor(db, ctx, d) if d.get("cnpj_emissor") else None
    try:
        ano, mes = int(d.get("ano") or h.year), int(d.get("mes") or h.month)
    except ValueError:
        raise Falha("ano/mes: números") from None
    if not (2020 <= ano <= 2100 and 1 <= mes <= 12):
        raise Falha("ano/mes fora do intervalo")
    return {"resultado": previa(ano=ano, mes=mes, issuer_id=em.id if em else None, ctx=ctx, db=db)}

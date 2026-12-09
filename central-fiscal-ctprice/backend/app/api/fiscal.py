"""Matriz de capacidades, esquemas, pausa geral, habilitações por emissor/modelo/ambiente,
cadastros fiscais (produtos, transportadores, veículos) e regras tributárias versionadas."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, current_user, tenant_ctx
from ..fiscal import catalogo, motor
from ..fiscal.adapters.base import BloqueioFiscal
from ..fiscal.dfe import definir_pausa, pausa_geral
from ..models import Issuer, utcnow
from ..models_fiscal import (
    Carrier, FiscalCapability, IssuerEnablement, Product, SchemaVersion, SystemSetting, TaxRule, TaxRuleVersion, Vehicle,
)
from ..security import encrypt
from ..services import audit
from .common import apply, owned, to_dict

router = APIRouter(prefix="/api", tags=["fiscal"])


def _commit(db, msg="Registro duplicado ou inválido"):
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, msg) from e


# ======================================================================== capacidades
@router.get("/capacidades")
def matriz(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    s = get_settings()
    caps = db.scalars(select(FiscalCapability).order_by(FiscalCapability.adaptador.is_(None), FiscalCapability.modelo)).all()
    return {"servidor": {"app_env": s.app_env, "nfse_homologacao": s.nfse_homologacao_habilitada,
                         "nfse_producao": s.nfse_producao_habilitada, "dfe_homologacao": s.dfe_homologacao_habilitada,
                         "dfe_producao": s.dfe_producao_habilitada},
            "itens": [to_dict(c) for c in caps],
            "esquemas": [to_dict(v) for v in db.scalars(select(SchemaVersion).order_by(SchemaVersion.modelo))]}


class HomologIn(BaseModel):
    comprovada: bool
    evidencia: str = Field("", max_length=4000)


@router.post("/capacidades/{cid}/homologacao")
def registrar_homologacao(cid: uuid.UUID, body: HomologIn, ctx: Ctx = Depends(current_user), db: Session = Depends(get_db)):
    if not ctx.user.is_superadmin:
        raise HTTPException(403, "Somente superadministrador")
    c = db.get(FiscalCapability, cid)
    if not c:
        raise HTTPException(404, "Não encontrado")
    if body.comprovada and (not c.adaptador or len(body.evidencia.strip()) < 30):
        raise HTTPException(422, "Informe evidências (Ids/chaves, datas, protocolos) e use apenas modelos com adaptador")
    c.homologacao_comprovada, c.homologacao_evidencia = body.comprovada, body.evidencia or None
    c.homologacao_registrada_por, c.homologacao_registrada_em = ctx.user.id, utcnow()
    if not body.comprovada:
        c.producao_habilitada = False
    audit.registrar(db, "capacidade.homologacao", user_id=ctx.user.id, entidade="capability", entidade_id=c.id,
                    detalhes={"modelo": c.modelo, "uf": c.uf, "comprovada": body.comprovada})
    db.commit()
    return to_dict(c)


class ProdIn(BaseModel):
    habilitar: bool
    confirmacao: str = ""


@router.post("/capacidades/{cid}/producao")
def habilitar_producao(cid: uuid.UUID, body: ProdIn, ctx: Ctx = Depends(current_user), db: Session = Depends(get_db)):
    if not ctx.user.is_superadmin:
        raise HTTPException(403, "Somente superadministrador")
    c = db.get(FiscalCapability, cid)
    if not c:
        raise HTTPException(404, "Não encontrado")
    if body.habilitar:
        s = get_settings()
        if body.confirmacao != f"{c.modelo}/{c.uf}":
            raise HTTPException(400, f"Digite {c.modelo}/{c.uf} para confirmar")
        if not c.homologacao_comprovada:
            raise HTTPException(409, "Homologação não comprovada para este modelo/UF")
        if s.app_env != "producao":
            raise HTTPException(409, "Servidor não está em APP_ENV=producao")
    c.producao_habilitada = body.habilitar
    c.producao_habilitada_por, c.producao_habilitada_em = (ctx.user.id, utcnow()) if body.habilitar else (None, None)
    audit.registrar(db, "capacidade.producao", user_id=ctx.user.id, entidade="capability", entidade_id=c.id,
                    detalhes={"modelo": c.modelo, "uf": c.uf, "habilitada": body.habilitar})
    db.commit()
    return to_dict(c)


# ======================================================================== pausa geral
@router.get("/sistema/pausa")
def ver_pausa(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    s = db.get(SystemSetting, "pausa_geral")
    return {"ativa": pausa_geral(db), "motivo": s.valor.get("motivo") if s else None,
            "atualizado_em": s.atualizado_em.isoformat() if s else None}


class PausaIn(BaseModel):
    ativa: bool
    motivo: str | None = Field(None, max_length=300)


@router.post("/sistema/pausa")
def mudar_pausa(body: PausaIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    """Qualquer administrador pode PAUSAR. Retomar exige superadministrador. A pausa não cancela nem altera
    documentos autorizados: apenas impede novas transmissões, eventos e inutilizações."""
    if not body.ativa and not ctx.user.is_superadmin:
        raise HTTPException(403, "Retomar as transmissões exige superadministrador")
    definir_pausa(db, body.ativa, ctx.user.id, body.motivo)
    db.commit()
    return ver_pausa(ctx, db)


# ======================================================================== habilitações
class HabIn(BaseModel):
    modelo: str = Field(pattern=r"^(55|65|57|67|58)$")
    ambiente: str = Field(pattern=r"^(simulado|homologacao|producao)$")
    serie: str = Field("1", pattern=r"^\d{1,3}$")
    credenciamento_confirmado: bool = False
    contingencia_autorizada: bool = False
    csc_id: str | None = Field(None, pattern=r"^\d{1,6}$")
    csc: str | None = Field(None, min_length=8, max_length=64)   # write-only
    qrcode_versao: str = Field("2", pattern=r"^\d$")
    observacao: str | None = None


def _hab_out(h: IssuerEnablement) -> dict:
    return to_dict(h, exclude=("csc_enc",)) | {"csc_configurado": bool(h.csc_enc)}


@router.get("/emissores/{iid}/habilitacoes")
def listar_hab(iid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    i = owned(db, Issuer, iid, ctx.tenant_id)
    return [_hab_out(h) for h in db.scalars(select(IssuerEnablement).where(IssuerEnablement.issuer_id == i.id)
                                            .order_by(IssuerEnablement.modelo, IssuerEnablement.ambiente))]


@router.put("/emissores/{iid}/habilitacoes")
def salvar_hab(iid: uuid.UUID, body: HabIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    i = owned(db, Issuer, iid, ctx.tenant_id)
    if body.ambiente == "producao":
        raise HTTPException(409, "Habilitação de produção é feita pela ação 'Autorizar produção'")
    h = db.scalar(select(IssuerEnablement).where(IssuerEnablement.issuer_id == i.id, IssuerEnablement.modelo == body.modelo,
                                                 IssuerEnablement.ambiente == body.ambiente))
    if h is None:
        h = IssuerEnablement(tenant_id=ctx.tenant_id, issuer_id=i.id, modelo=body.modelo, ambiente=body.ambiente)
        db.add(h)
    apply(h, body.model_dump(), ("serie", "credenciamento_confirmado", "contingencia_autorizada", "csc_id",
                                 "qrcode_versao", "observacao"))
    if body.csc:
        h.csc_enc = encrypt(body.csc.encode())
    audit.registrar(db, "habilitacao.salva", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer",
                    entidade_id=i.id, detalhes={"modelo": body.modelo, "ambiente": body.ambiente,
                                                "credenciamento": body.credenciamento_confirmado, "csc": bool(body.csc)})
    _commit(db)
    return _hab_out(h)


class AutProdIn(BaseModel):
    modelo: str = Field(pattern=r"^(55|65)$")
    serie: str = Field(pattern=r"^\d{1,3}$")
    autorizar: bool
    confirmacao: str = ""


@router.post("/emissores/{iid}/habilitacoes/producao")
def autorizar_prod(iid: uuid.UUID, body: AutProdIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    i = owned(db, Issuer, iid, ctx.tenant_id)
    s = get_settings()
    cap = catalogo.capacidade(db, body.modelo, i.uf)
    h = db.scalar(select(IssuerEnablement).where(IssuerEnablement.issuer_id == i.id, IssuerEnablement.modelo == body.modelo,
                                                 IssuerEnablement.ambiente == "producao"))
    if body.autorizar:
        if "".join(ch for ch in (body.confirmacao or "") if ch.isalnum()).upper() != i.cnpj:
            raise HTTPException(400, "Digite o CNPJ do emissor para confirmar")
        if not (cap and cap.producao_habilitada):
            raise HTTPException(409, "Produção do modelo não está habilitada na matriz de capacidades")
        if s.app_env != "producao" or not s.dfe_producao_habilitada:
            raise HTTPException(409, "Produção DF-e bloqueada neste servidor")
        hom = db.scalar(select(IssuerEnablement).where(IssuerEnablement.issuer_id == i.id,
                                                       IssuerEnablement.modelo == body.modelo,
                                                       IssuerEnablement.ambiente == "homologacao"))
        if not hom or not hom.credenciamento_confirmado:
            raise HTTPException(409, "Conclua e confirme a homologação do emissor neste modelo antes")
        if h is None:
            h = IssuerEnablement(tenant_id=ctx.tenant_id, issuer_id=i.id, modelo=body.modelo, ambiente="producao",
                                 credenciamento_confirmado=True)
            db.add(h)
        h.serie, h.autorizado, h.autorizado_por, h.autorizado_em = body.serie, True, ctx.user.id, utcnow()
    elif h:
        h.autorizado = False
    audit.registrar(db, "habilitacao.producao", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer",
                    entidade_id=i.id, detalhes={"modelo": body.modelo, "autorizado": body.autorizar})
    db.commit()
    return {"ok": True}


# ======================================================================== produtos
class ProdutoIn(BaseModel):
    issuer_id: uuid.UUID
    codigo: str = Field(min_length=1, max_length=60)
    descricao: str = Field(min_length=2, max_length=120)
    ncm: str = Field(pattern=r"^\d{8}$")
    cest: str | None = Field(None, pattern=r"^\d{7}$")
    gtin: str | None = Field(None, pattern=r"^(\d{8}|\d{12}|\d{13}|\d{14})$")
    unidade: str = Field(min_length=1, max_length=6)
    origem: str = Field("0", pattern=r"^[0-8]$")
    valor_unitario: Decimal | None = Field(None, ge=0)
    ativo: bool = True


def gtin_valido(g: str) -> bool:
    d = [int(c) for c in g]
    s = sum(v * (3 if i % 2 == 0 else 1) for i, v in enumerate(reversed(d[:-1])))
    return (10 - s % 10) % 10 == d[-1]


@router.get("/produtos")
def listar_produtos(issuer_id: uuid.UUID | None = None, q: str | None = None, ctx: Ctx = Depends(tenant_ctx()),
                    db: Session = Depends(get_db)):
    st = select(Product).where(Product.tenant_id == ctx.tenant_id)
    if issuer_id:
        st = st.where(Product.issuer_id == issuer_id)
    if q:
        st = st.where(Product.descricao.ilike(f"%{q}%") | Product.codigo.ilike(f"%{q}%") | Product.ncm.like(f"{q}%"))
    return [to_dict(p) for p in db.scalars(st.order_by(Product.descricao).limit(1000))]


def _salvar_produto(db, ctx, p: Product, body: ProdutoIn):
    if body.gtin and not gtin_valido(body.gtin):
        raise HTTPException(422, "GTIN com dígito verificador inválido")
    apply(p, body.model_dump(), tuple(f for f in ProdutoIn.model_fields if f != "issuer_id"))
    _commit(db, "Já existe produto com este código no emissor")


@router.post("/produtos")
def criar_produto(body: ProdutoIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    owned(db, Issuer, body.issuer_id, ctx.tenant_id)
    p = Product(tenant_id=ctx.tenant_id, issuer_id=body.issuer_id, codigo=body.codigo, descricao=body.descricao,
                ncm=body.ncm, unidade=body.unidade)
    db.add(p)
    _salvar_produto(db, ctx, p, body)
    return to_dict(p)


@router.put("/produtos/{pid}")
def editar_produto(pid: uuid.UUID, body: ProdutoIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    p = owned(db, Product, pid, ctx.tenant_id)
    if p.issuer_id != body.issuer_id:
        raise HTTPException(400, "Não é possível mover o produto de emissor")
    _salvar_produto(db, ctx, p, body)
    return to_dict(p)


# ======================================================================== transportadores e veículos
class CarrierIn(BaseModel):
    documento: str = Field(pattern=r"^[0-9A-Z]{11,14}$")
    razao_social: str = Field(min_length=2, max_length=120)
    inscricao_estadual: str | None = None
    endereco: str | None = None
    municipio_nome: str | None = None
    uf: str | None = Field(None, pattern=r"^[A-Z]{2}$")
    rntrc: str | None = Field(None, pattern=r"^\d{8}$")


@router.get("/transportadores")
def listar_transp(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    return [to_dict(c) for c in db.scalars(select(Carrier).where(Carrier.tenant_id == ctx.tenant_id).order_by(Carrier.razao_social))]


@router.post("/transportadores")
def criar_transp(body: CarrierIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    c = Carrier(tenant_id=ctx.tenant_id, **body.model_dump())
    db.add(c)
    _commit(db, "Transportador já cadastrado")
    return to_dict(c)


class VehicleIn(BaseModel):
    placa: str = Field(pattern=r"^[A-Z]{3}[0-9][0-9A-Z][0-9]{2}$")
    uf: str = Field(pattern=r"^[A-Z]{2}$")
    rntrc: str | None = Field(None, pattern=r"^\d{8}$")
    tara_kg: int | None = Field(None, ge=0)
    capacidade_kg: int | None = Field(None, ge=0)
    carrier_id: uuid.UUID | None = None


@router.get("/veiculos")
def listar_veic(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    return [to_dict(v) for v in db.scalars(select(Vehicle).where(Vehicle.tenant_id == ctx.tenant_id).order_by(Vehicle.placa))]


@router.post("/veiculos")
def criar_veic(body: VehicleIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    if body.carrier_id:
        owned(db, Carrier, body.carrier_id, ctx.tenant_id)
    v = Vehicle(tenant_id=ctx.tenant_id, **body.model_dump())
    db.add(v)
    _commit(db, "Veículo já cadastrado")
    return to_dict(v)


# ======================================================================== regras tributárias
class RegraIn(BaseModel):
    issuer_id: uuid.UUID | None = None
    nome: str = Field(min_length=3, max_length=120)
    modelo: str = Field(pattern=r"^(55|65)$")
    operacao: str = Field(min_length=3, max_length=30)
    cfop: str = Field(pattern=r"^[1-7]\d{3}$")
    uf_origem: str = Field(pattern=r"^[A-Z]{2}$")
    uf_destino: str | None = Field(None, pattern=r"^[A-Z]{2}$")
    crt: str | None = Field(None, pattern=r"^[1-4]$")
    ind_ie_dest: str | None = Field(None, pattern=r"^[129]$")
    finalidade: str | None = Field(None, pattern=r"^[1-4]$")
    ncm_prefixo: str | None = Field(None, pattern=r"^\d{2,8}$")
    product_id: uuid.UUID | None = None
    ativa: bool = True


class VersaoIn(BaseModel):
    vigencia_inicio: dt.date
    vigencia_fim: dt.date | None = None
    parametros: dict
    fundamento: str | None = Field(None, max_length=500)


def _regra_out(db, r: TaxRule) -> dict:
    return to_dict(r) | {"versoes": [to_dict(v) for v in db.scalars(select(TaxRuleVersion).where(
        TaxRuleVersion.rule_id == r.id).order_by(TaxRuleVersion.versao.desc()))]}


@router.get("/regras-fiscais")
def listar_regras(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    return [_regra_out(db, r) for r in db.scalars(select(TaxRule).where(TaxRule.tenant_id == ctx.tenant_id)
                                                  .order_by(TaxRule.modelo, TaxRule.operacao, TaxRule.nome))]


@router.post("/regras-fiscais")
def criar_regra(body: RegraIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    if body.issuer_id:
        owned(db, Issuer, body.issuer_id, ctx.tenant_id)
    if body.product_id:
        owned(db, Product, body.product_id, ctx.tenant_id)
    r = TaxRule(tenant_id=ctx.tenant_id, **body.model_dump())
    db.add(r)
    _commit(db)
    audit.registrar(db, "regra.criada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="tax_rule", entidade_id=r.id)
    db.commit()
    return _regra_out(db, r)


@router.post("/regras-fiscais/{rid}/versoes")
def nova_versao(rid: uuid.UUID, body: VersaoIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    r = owned(db, TaxRule, rid, ctx.tenant_id)
    p = body.parametros
    if not (p.get("icms_cst") or p.get("icms_csosn")) or not p.get("pis_cst") or not p.get("cofins_cst"):
        raise HTTPException(422, "Parâmetros mínimos: CST/CSOSN de ICMS, CST de PIS e de COFINS")
    ib = p.get("ibs_cbs")
    if ib is not None and not isinstance(ib, dict):
        raise HTTPException(422, "ibs_cbs deve ser um objeto")
    pares = list(p.items()) + [(f"ibs_cbs.{k}", v) for k, v in (ib or {}).items() if k.startswith("p_")]
    for k, v in pares:
        if (k.endswith(("aliquota", "_mva", "reducao_bc", "credito", "icms_dif")) or k.startswith("ibs_cbs.")) \
                and v not in (None, ""):
            try:
                if not (Decimal(str(v)) >= 0 and Decimal(str(v)) <= 100 or k == "st_mva"):
                    raise ValueError
            except Exception:
                raise HTTPException(422, f"Percentual inválido em {k}") from None
    n = (db.scalar(select(TaxRuleVersion.versao).where(TaxRuleVersion.rule_id == r.id)
                   .order_by(TaxRuleVersion.versao.desc()).limit(1)) or 0) + 1
    v = TaxRuleVersion(tenant_id=ctx.tenant_id, rule_id=r.id, versao=n, vigencia_inicio=body.vigencia_inicio,
                       vigencia_fim=body.vigencia_fim, parametros=p, fundamento=body.fundamento, criado_por=ctx.user.id)
    db.add(v)
    _commit(db)
    audit.registrar(db, "regra.versao_criada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="tax_rule",
                    entidade_id=r.id, detalhes={"versao": n})
    db.commit()
    return _regra_out(db, r)


@router.post("/regras-fiscais/versoes/{vid}/aprovar")
def aprovar_versao(vid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    v = owned(db, TaxRuleVersion, vid, ctx.tenant_id)
    if v.status != "rascunho":
        raise HTTPException(409, "Somente versões em rascunho")
    # aprovadas da mesma regra com vigência sobreposta → conflito
    for o in db.scalars(select(TaxRuleVersion).where(TaxRuleVersion.rule_id == v.rule_id, TaxRuleVersion.status == "aprovada")):
        fim_o, fim_v = o.vigencia_fim or dt.date.max, v.vigencia_fim or dt.date.max
        if not (fim_v < o.vigencia_inicio or v.vigencia_inicio > fim_o):
            raise HTTPException(409, f"Vigência sobrepõe a versão aprovada v{o.versao}. Encerre-a antes (revogar ou ajustar fim).")
    v.status, v.aprovado_por, v.aprovado_em = "aprovada", ctx.user.id, utcnow()
    audit.registrar(db, "regra.versao_aprovada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="tax_rule",
                    entidade_id=v.rule_id, detalhes={"versao": v.versao})
    db.commit()
    return to_dict(v)


@router.post("/regras-fiscais/versoes/{vid}/revogar")
def revogar_versao(vid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    v = owned(db, TaxRuleVersion, vid, ctx.tenant_id)
    v.status = "revogada"
    audit.registrar(db, "regra.versao_revogada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="tax_rule",
                    entidade_id=v.rule_id, detalhes={"versao": v.versao})
    db.commit()
    return to_dict(v)


class SimularIn(BaseModel):
    issuer_id: uuid.UUID
    product_id: uuid.UUID
    modelo: str = Field(pattern=r"^(55|65)$")
    operacao: str = "venda"
    uf_destino: str | None = None
    ind_ie_dest: str | None = "9"
    finalidade: str = "1"
    quantidade: Decimal = Field(gt=0)
    valor_unitario: Decimal = Field(gt=0)
    desconto: Decimal = Decimal("0")
    data: dt.date | None = None


@router.post("/regras-fiscais/simular")
def simular(body: SimularIn, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    i = owned(db, Issuer, body.issuer_id, ctx.tenant_id)
    p = owned(db, Product, body.product_id, ctx.tenant_id)
    c = motor.Contexto(modelo=body.modelo, operacao=body.operacao, uf_origem=i.uf, uf_destino=body.uf_destino or i.uf,
                       crt=i.crt, ind_ie_dest=body.ind_ie_dest, finalidade=body.finalidade, ncm=p.ncm, product_id=p.id,
                       data=body.data or dt.date.today(), issuer_id=i.id)
    try:
        regra, versao = motor.escolher_regra(db, ctx.tenant_id, c)
        r = motor.calcular_item(versao, regra, quantidade=body.quantidade, valor_unitario=body.valor_unitario,
                                desconto=body.desconto, origem=p.origem, crt=i.crt, data=c.data)
    except BloqueioFiscal as e:
        return {"ok": False, "erro": str(e)}
    return {"ok": True, "cfop": r.cfop, "tributos": r.tributos, "trilha": r.trilha,
            "aviso": "Cálculo para emissão conforme regra cadastrada; não substitui a apuração definitiva."}

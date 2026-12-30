"""Emissores, certificados, tomadores, perfis de serviço e feriados."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..fiscal import lista_servicos
from ..db import get_db
from ..deps import Ctx, tenant_ctx
from ..models import (Certificate, Customer, EmissionJob, FiscalDocument, Holiday, Issuer, RecurrenceRule, ServiceProfile,
                      utcnow)
from ..security import cnpj_valido, encrypt, limpar_documento, limpar_telefone, tipo_documento
from ..services import audit, hub
from ..services.certs import CertificadoInvalido, carregar_pfx
from .common import apply, owned, to_dict

router = APIRouter(prefix="/api", tags=["cadastros"])


def _commit(db: Session, msg: str = "Registro duplicado ou referência inválida"):
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, msg) from e


# ================================================================== emissores
class IssuerIn(BaseModel):
    cnpj: str
    razao_social: str = Field(min_length=2, max_length=200)
    nome_fantasia: str | None = None
    inscricao_municipal: str | None = None
    municipio_ibge: str = Field(pattern=r"^\d{7}$")
    municipio_nome: str | None = Field(None, max_length=60)
    uf: str = Field(pattern=r"^[A-Z]{2}$")
    inscricao_estadual: str | None = Field(None, pattern=r"^(\d{2,14}|ISENTO)$")
    crt: str | None = Field(None, pattern=r"^[1-4]$")
    cnae: str | None = Field(None, pattern=r"^\d{7}$")
    cep: str | None = Field(None, pattern=r"^\d{8}$")
    logradouro: str | None = None
    numero: str | None = None
    complemento: str | None = None
    bairro: str | None = None
    telefone: str | None = None
    email: str | None = None
    op_simples_nacional: str = Field(pattern=r"^[123]$")
    reg_ap_trib_sn: str | None = Field(None, pattern=r"^[123]$")
    reg_especial_trib: str = Field("0", pattern=r"^\d$")
    enquadramento: str | None = None
    serie_dps: str = Field("1", pattern=r"^([0-9]{1,4}|[0-8][0-9]{4})$")  # XSD: 90000–99999 reservadas
    p_tot_trib_sn: Decimal | None = Field(None, ge=0, le=100, max_digits=5, decimal_places=2)
    p_tot_trib_fed: Decimal | None = Field(None, ge=0, le=100, max_digits=5, decimal_places=2)
    p_tot_trib_est: Decimal | None = Field(None, ge=0, le=100, max_digits=5, decimal_places=2)
    p_tot_trib_mun: Decimal | None = Field(None, ge=0, le=100, max_digits=5, decimal_places=2)
    ambiente: str = Field("simulado", pattern=r"^(simulado|homologacao|producao)$")
    emissao_api_confirmada: bool = False
    enviar_im_prestador: bool = False  # IM na DPS só se cadastrada no CNC NFS-e do município (E0120)
    ativo: bool = True

    @field_validator("telefone")
    @classmethod
    def _fone(cls, v):
        return limpar_telefone(v)

    @field_validator("cnpj")
    @classmethod
    def _cnpj(cls, v):
        v = limpar_documento(v)
        if not cnpj_valido(v):
            raise ValueError("CNPJ inválido")
        return v


CAMPOS_ISSUER = tuple(IssuerIn.model_fields)


@router.get("/emissores")
def listar_emissores(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    agora = utcnow()
    out = []
    for i in db.scalars(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id).order_by(Issuer.razao_social)):
        d = to_dict(i)
        c = db.scalar(select(Certificate).where(Certificate.issuer_id == i.id, Certificate.ativo.is_(True))
                      .order_by(Certificate.not_after.desc()))
        d["certificado"] = ({"subject": c.subject, "cnpj_titular": c.cnpj_titular, "validade": c.not_after.isoformat(),
                             "dias_restantes": (c.not_after - agora).days} if c else None)
        out.append(d)
    return out


def producao_liberada_no_servidor() -> bool:
    s = get_settings()
    return s.app_env == "producao" and s.nfse_producao_habilitada


@router.post("/emissores")
def criar_emissor(body: IssuerIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    """Cadastro feito por administrador já nasce em produção (autorizado por quem cadastrou), quando o
    servidor libera produção e o administrador confirmou a emissão via API no município."""
    dados = body.model_dump()
    prod = body.ambiente == "producao"
    if prod:
        if not producao_liberada_no_servidor():
            raise HTTPException(409, "Produção está bloqueada neste servidor (APP_ENV/NFSE_PRODUCAO_HABILITADA)")
        if not body.emissao_api_confirmada:
            raise HTTPException(409, "Para cadastrar em produção, confirme a emissão via API do Emissor Nacional no município")
    if not hub.na_base(db, ctx.tenant_id, body.cnpj):
        raise HTTPException(409, hub.FORA)
    i = Issuer(tenant_id=ctx.tenant_id, **dados)
    if prod:
        i.producao_autorizada, i.producao_autorizada_por, i.producao_autorizada_em = True, ctx.user.id, utcnow()
    db.add(i)
    _commit(db, "Já existe emissor com este CNPJ nesta empresa")
    audit.registrar(db, "emissor.criado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer", entidade_id=i.id,
                    detalhes={"ambiente": i.ambiente, "producao_autorizada": i.producao_autorizada})
    db.commit()
    return to_dict(i)


@router.get("/emissores-producao-liberada")
def producao_liberada(ctx: Ctx = Depends(tenant_ctx())):
    s = get_settings()
    return {"nfse": producao_liberada_no_servidor(), "dfe": s.app_env == "producao" and s.dfe_producao_habilitada}


class AutoHabIn(BaseModel):
    modelos: list[str] = Field(default_factory=list)


@router.post("/emissores/{iid}/habilitacoes/automaticas")
def habilitar_automatico(iid: uuid.UUID, body: AutoHabIn, ctx: Ctx = Depends(tenant_ctx("admin")),
                         db: Session = Depends(get_db)):
    """Habilita os modelos DF-e marcados no cadastro, no ambiente do emissor (e na homologação).

    Em produção a habilitação já sai autorizada por quem cadastrou, se a matriz e o servidor permitirem; o
    credenciamento na SEFAZ é confirmado pela Consulta Cadastro quando o certificado é enviado."""
    i = owned(db, Issuer, iid, ctx.tenant_id)
    feitos, pendentes = habilitar_modelos(db, ctx, i, body.modelos)
    audit.registrar(db, "habilitacao.automatica", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer",
                    entidade_id=i.id, detalhes={"feitos": feitos, "pendentes": pendentes})
    db.commit()
    return {"feitos": feitos, "pendentes": pendentes}


def habilitar_modelos(db: Session, ctx: Ctx, i: Issuer, modelos: list[str]) -> tuple[list[str], list[str]]:
    """Cria as habilitações (sem commit). Usado pela tela e pelo cadastro automático da Automação."""
    from ..fiscal import catalogo
    from ..models_fiscal import IssuerEnablement
    s = get_settings()
    feitos, pendentes = [], []
    for m in dict.fromkeys(modelos):
        if m not in ("55", "65", "57", "67", "58"):
            continue
        ambientes = ["homologacao", "producao"] if i.ambiente == "producao" else [i.ambiente, "homologacao"]
        for amb in dict.fromkeys(ambientes):
            h = db.scalar(select(IssuerEnablement).where(IssuerEnablement.issuer_id == i.id, IssuerEnablement.modelo == m,
                                                         IssuerEnablement.ambiente == amb))
            if h is None:
                h = IssuerEnablement(tenant_id=ctx.tenant_id, issuer_id=i.id, modelo=m, ambiente=amb, serie="1")
                db.add(h)
            if amb == "producao":
                cap = catalogo.capacidade(db, m, i.uf)
                if not (cap and cap.producao_habilitada and s.dfe_producao_habilitada and s.app_env == "producao"):
                    pendentes.append(f"{m}: produção do modelo não liberada na matriz/servidor")
                    continue
                h.autorizado, h.autorizado_por, h.autorizado_em = True, ctx.user.id, utcnow()
            feitos.append(f"{m}/{amb}")
    return feitos, pendentes


@router.put("/emissores/{iid}")
def editar_emissor(iid: uuid.UUID, body: IssuerIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    i = owned(db, Issuer, iid, ctx.tenant_id)
    if body.cnpj != i.cnpj and not hub.na_base(db, ctx.tenant_id, body.cnpj):
        raise HTTPException(409, hub.FORA)
    antes = i.ambiente
    if body.ambiente == "producao" and not i.producao_autorizada:
        raise HTTPException(409, "Produção só pode ser habilitada pela autorização administrativa do emissor")
    if i.ambiente == "producao" and body.ambiente != "producao":
        # rollback de produção: desabilita sem afetar documentos autorizados
        i.producao_autorizada = False
    apply(i, body.model_dump(), CAMPOS_ISSUER)
    audit.registrar(db, "emissor.alterado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer",
                    entidade_id=i.id, detalhes={"ambiente_antes": antes, "ambiente": i.ambiente})
    _commit(db)
    return to_dict(i)


class ProducaoIn(BaseModel):
    autorizar: bool
    confirmacao: str = ""


@router.post("/emissores/{iid}/producao")
def autorizar_producao(iid: uuid.UUID, body: ProducaoIn, ctx: Ctx = Depends(tenant_ctx("admin")),
                       db: Session = Depends(get_db)):
    """Autorização administrativa EXPLÍCITA. Exige digitar o CNPJ como confirmação."""
    i = owned(db, Issuer, iid, ctx.tenant_id)
    s = get_settings()
    if body.autorizar:
        if limpar_documento(body.confirmacao or "") != i.cnpj:
            raise HTTPException(400, "Digite o CNPJ do emissor para confirmar")
        if not s.nfse_producao_habilitada or s.app_env != "producao":
            raise HTTPException(409, "Produção está bloqueada neste servidor (APP_ENV/NFSE_PRODUCAO_HABILITADA)")
        if not i.emissao_api_confirmada:
            raise HTTPException(409, "Confirme antes a disponibilidade de emissão via API para o município")
        i.producao_autorizada, i.producao_autorizada_por, i.producao_autorizada_em = True, ctx.user.id, utcnow()
        i.ambiente = "producao"
    else:
        i.ambiente = "homologacao" if i.ambiente == "producao" else i.ambiente
        i.producao_autorizada = False
    audit.registrar(db, "emissor.producao", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer",
                    entidade_id=i.id, detalhes={"autorizada": body.autorizar})
    db.commit()
    return to_dict(i)


@router.post("/emissores/{iid}/certificado")
async def enviar_certificado(iid: uuid.UUID, arquivo: UploadFile = File(...), senha: str = Form(...),
                             ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    i = owned(db, Issuer, iid, ctx.tenant_id)
    data = await arquivo.read(200_001)
    if len(data) > 200_000:
        raise HTTPException(413, "Arquivo de certificado muito grande")
    try:
        mat = carregar_pfx(data, senha)
    except CertificadoInvalido as e:
        raise HTTPException(400, str(e)) from None
    info = mat.info
    if info.not_after < utcnow():
        raise HTTPException(400, f"Certificado vencido em {info.not_after:%d/%m/%Y}")
    if info.cnpj and info.cnpj[:8] != i.cnpj[:8]:
        raise HTTPException(400, "CNPJ do certificado não corresponde ao emissor")
    for c in db.scalars(select(Certificate).where(Certificate.issuer_id == i.id, Certificate.ativo.is_(True))):
        c.ativo = False
    c = Certificate(tenant_id=ctx.tenant_id, issuer_id=i.id, pfx_enc=encrypt(data), senha_enc=encrypt(senha.encode()),
                    subject=info.subject, cnpj_titular=info.cnpj, not_before=info.not_before, not_after=info.not_after,
                    fingerprint_sha256=info.fingerprint)
    db.add(c)
    audit.registrar(db, "certificado.enviado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer",
                    entidade_id=i.id, detalhes={"fingerprint": info.fingerprint, "validade": info.not_after.isoformat()})
    db.commit()
    out = {"subject": info.subject, "cnpj_titular": info.cnpj, "validade": info.not_after.isoformat()}
    if i.uf in ("MS", "SP") and (not i.inscricao_estadual or _habilitacoes_sem_credenciamento(db, i)):
        out.update(_buscar_ie(db, ctx, i))
    # nunca devolve o certificado nem a senha
    return out


def _buscar_ie(db: Session, ctx: Ctx, i: Issuer) -> dict:
    """Com o certificado recém-enviado, busca a IE na Consulta Cadastro da SEFAZ e grava se o emissor não tiver."""
    from ..services import inscricao_estadual
    try:
        r = inscricao_estadual.consultar(db, ctx.tenant_id, i.cnpj, i.uf, i)
    except inscricao_estadual.ConsultaIEIndisponivel as e:
        return {"ie_erro": str(e)}
    if not r["ie"]:
        return {"ie_erro": f"SEFAZ: {r['cstat']} — {r['motivo'] or 'sem inscrição habilitada'}"}
    out = {"ie": r["ie"]}
    if not i.inscricao_estadual:
        i.inscricao_estadual = r["ie"]
        audit.registrar(db, "emissor.ie_preenchida", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer",
                        entidade_id=i.id, detalhes={"ie": r["ie"], "cstat": r["cstat"]})
    cad = r["cadastros"][0]
    cred = {"55": cad.get("credenciado_nfe"), "65": cad.get("credenciado_nfe"), "57": cad.get("credenciado_cte"),
            "67": cad.get("credenciado_cte")}
    confirmados = []
    for h in _habilitacoes_sem_credenciamento(db, i):
        if cred.get(h.modelo):
            h.credenciamento_confirmado = True
            confirmados.append(f"{h.modelo}/{h.ambiente}")
    if confirmados:
        audit.registrar(db, "habilitacao.credenciamento_sefaz", tenant_id=ctx.tenant_id, user_id=ctx.user.id,
                        entidade="issuer", entidade_id=i.id, detalhes={"confirmados": confirmados, "ie": r["ie"]})
        out["credenciamento_confirmado"] = confirmados
    db.commit()
    return out


def _habilitacoes_sem_credenciamento(db: Session, i: Issuer) -> list:
    from ..models_fiscal import IssuerEnablement
    return list(db.scalars(select(IssuerEnablement).where(
        IssuerEnablement.issuer_id == i.id, IssuerEnablement.ambiente.in_(("homologacao", "producao")),
        IssuerEnablement.credenciamento_confirmado.is_(False))))


# ================================================================== tomadores
class CustomerIn(BaseModel):
    issuer_id: uuid.UUID
    external_id: str | None = Field(None, max_length=60)  # vazio: CPF/CNPJ (ou EX-NIF)
    documento: str | None = None
    nif: str | None = None
    cod_pais: str | None = Field(None, pattern=r"^[A-Z]{2}$")
    razao_social: str = Field(min_length=2, max_length=200)
    email: str | None = None
    emails_copia: str | None = None
    telefone: str | None = None
    cep: str | None = None
    logradouro: str | None = None
    numero: str | None = None
    complemento: str | None = None
    bairro: str | None = None
    municipio_ibge: str | None = Field(None, pattern=r"^\d{7}$")
    municipio_nome: str | None = Field(None, max_length=60)
    uf: str | None = None
    cidade_exterior: str | None = None
    inscricao_estadual: str | None = Field(None, pattern=r"^(\d{2,14}|ISENTO)$")
    ind_ie_dest: str | None = Field(None, pattern=r"^[129]$")
    exterior: bool = False
    ativo: bool = True

    @field_validator("telefone")
    @classmethod
    def _fone(cls, v):
        return limpar_telefone(v)


def _norm_customer(body: CustomerIn) -> dict:
    d = body.model_dump(exclude={"exterior"})
    if body.exterior:
        if not body.nif:
            raise HTTPException(422, "Tomador no exterior exige NIF")
        d["tipo_documento"], d["documento"] = "EXTERIOR", None
    else:
        doc = limpar_documento(body.documento)
        t = tipo_documento(doc)
        if not t:
            raise HTTPException(422, "CPF/CNPJ inválido")
        d["tipo_documento"], d["documento"] = t, doc
    if d.get("cep"):
        d["cep"] = limpar_documento(d["cep"])
    d["external_id"] = (d.get("external_id") or "").strip() or None
    if not d["external_id"]:
        d["external_id"] = d["documento"] or f"EX-{limpar_documento(body.nif)}"[:60]
    return d


@router.get("/tomadores")
def listar_tomadores(issuer_id: uuid.UUID | None = None, q: str | None = None, limit: int = Query(200, le=1000),
                     offset: int = 0, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    st = select(Customer).where(Customer.tenant_id == ctx.tenant_id)
    if issuer_id:
        st = st.where(Customer.issuer_id == issuer_id)
    if q:
        like = f"%{q.strip()}%"
        st = st.where(or_(Customer.razao_social.ilike(like), Customer.documento.ilike(f"%{limpar_documento(q)}%"),
                          Customer.external_id.ilike(like), Customer.email.ilike(like)))
    total = db.scalar(select(func.count()).select_from(st.subquery()))
    itens = [to_dict(c) for c in db.scalars(st.order_by(Customer.razao_social).limit(limit).offset(offset))]
    return {"total": total, "itens": itens}


@router.post("/tomadores")
def criar_tomador(body: CustomerIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    owned(db, Issuer, body.issuer_id, ctx.tenant_id)
    c = Customer(tenant_id=ctx.tenant_id, **_norm_customer(body))
    db.add(c)
    _commit(db, "Já existe tomador com este id externo (ou CPF/CNPJ) para o emissor")
    audit.registrar(db, "tomador.criado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="customer", entidade_id=c.id)
    db.commit()
    return to_dict(c)


def _pode_trocar_emissor(db: Session, c: Customer, novo: Issuer) -> None:
    """Troca de emissor só para tomador sem histórico: nota, emissão ou programação ficariam no emissor errado."""
    filtro = lambda m: (m.tenant_id == c.tenant_id) & (m.customer_id == c.id)  # noqa: E731
    notas = db.scalar(select(func.count()).select_from(FiscalDocument).where(filtro(FiscalDocument)))
    emissoes = db.scalar(select(func.count()).select_from(EmissionJob)
                         .where(filtro(EmissionJob), EmissionJob.status != "cancelado"))
    regras = db.scalar(select(func.count()).select_from(RecurrenceRule).where(filtro(RecurrenceRule)))
    if notas or emissoes or regras:
        partes = [f"{n} {r}" for n, r in ((notas, "nota(s) emitida(s)"), (emissoes, "emissão(ões) na fila ou em aprovação"),
                                          (regras, "programação(ões)")) if n]
        raise HTTPException(409, "Este tomador já tem " + ", ".join(partes) + " no emissor atual. Para emitir por "
                            f"{novo.razao_social}, cadastre o tomador de novo nesse emissor (o mesmo CPF/CNPJ pode "
                            "existir em emissores diferentes); descarte antes as emissões pendentes, se for o caso.")


@router.put("/tomadores/{cid}")
def editar_tomador(cid: uuid.UUID, body: CustomerIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    c = owned(db, Customer, cid, ctx.tenant_id)
    antes = c.issuer_id
    if body.issuer_id != c.issuer_id:
        _pode_trocar_emissor(db, c, owned(db, Issuer, body.issuer_id, ctx.tenant_id))
    d = _norm_customer(body)
    if not (body.external_id or "").strip():
        d.pop("external_id")  # em branco na edição: mantém o id externo atual
    for k, v in d.items():
        setattr(c, k, v)
    audit.registrar(db, "tomador.alterado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="customer", entidade_id=c.id,
                    detalhes={"emissor_antes": str(antes), "emissor": str(c.issuer_id)} if antes != c.issuer_id else None)
    _commit(db, "Já existe tomador com este CPF/CNPJ (ou id externo) no emissor escolhido")
    return to_dict(c)


# ================================================================== serviços
class ObraIn(BaseModel):
    """Grupo obra da DPS (TCInfoObra): a obra é identificada por cObra ou por cCIB, nunca pelos dois."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    cObra: str | None = Field(None, max_length=30, description="CNO ou CEI")
    cCIB: str | None = Field(None, pattern=r"^([A-Za-z0-9]{8})?$", description="Cadastro Imobiliário Brasileiro")
    inscImobFisc: str | None = Field(None, max_length=30, description="Inscrição imobiliária na prefeitura")

    @model_validator(mode="after")
    def _uma_identificacao(self):
        if self.cObra and self.cCIB:
            raise ValueError("Dados da obra: informe o CNO/CEI ou o CIB, não os dois")
        if self.inscImobFisc and not (self.cObra or self.cCIB):
            raise ValueError("Dados da obra: a inscrição imobiliária precisa vir com o CNO/CEI ou o CIB")
        return self


class ServiceIn(BaseModel):
    issuer_id: uuid.UUID
    nome: str = Field(min_length=2, max_length=120)
    descricao: str = Field(min_length=2, max_length=2000)
    codigo_trib_nacional: str | None = Field(None, pattern=r"^\d{6}$")
    codigo_trib_municipal: str | None = Field(None, pattern=r"^\d{3}$", description="cTribMun: exatamente 3 dígitos (XSD)")
    codigo_servico_prefeitura: str | None = Field(None, pattern=r"^\d{4,20}$", description="Código do serviço no web "
                                                  "service da prefeitura (Guarulhos: CNAE + 2 dígitos)")
    nbs: str | None = Field(None, pattern=r"^\d{9}$")
    municipio_incidencia_ibge: str | None = Field(None, pattern=r"^\d{7}$")
    trib_issqn: str = Field("1", pattern=r"^[1-4]$")
    aliquota_iss: Decimal | None = Field(None, ge=0, le=100)
    iss_retido: bool = False
    retencoes: dict = {}
    deducoes: dict = {}
    ibs_cbs: dict = {}
    obra: ObraIn = Field(default_factory=ObraIn)
    vigencia_inicio: dt.date | None = None
    vigencia_fim: dt.date | None = None
    ativo: bool = True

    @field_serializer("obra")
    def _obra_json(self, v: ObraIn) -> dict:
        return {k: x for k, x in v.model_dump().items() if x}

    @field_validator("codigo_trib_nacional")
    @classmethod
    def _ctribnac_oficial(cls, v: str | None) -> str | None:
        if v and not lista_servicos.servico(v):
            raise ValueError("código de tributação nacional não consta na Lista de Serviços Nacional (Anexo B)")
        return v


@router.get("/servicos")
def listar_servicos(issuer_id: uuid.UUID | None = None, ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    st = select(ServiceProfile).where(ServiceProfile.tenant_id == ctx.tenant_id)
    if issuer_id:
        st = st.where(ServiceProfile.issuer_id == issuer_id)
    return [to_dict(s) for s in db.scalars(st.order_by(ServiceProfile.nome))]


def _amarracao(db: Session, body: "ServiceIn", em: Issuer) -> None:
    """cTribNac é a base: NBS e código municipal precisam bater com ele (recusa em vez de corrigir)."""
    from ..fiscal import amarracao
    if em.op_simples_nacional == "2":  # MEI não informa código municipal (rejeição E0313)
        if body.codigo_trib_municipal:
            raise HTTPException(422, "Emissor MEI não informa código de tributação municipal (a SEFIN rejeita com "
                                     "E0313): deixe o campo em branco")
        erros = amarracao.verificar(body.codigo_trib_nacional, None, body.nbs, None)
        if body.iss_retido:
            erros.append("Emissor MEI não pode ter retenção do ISS (a SEFIN rejeita com E0583)")
        if body.retencoes:
            erros.append("Emissor MEI não informa retenções federais (a SEFIN rejeita com E0676)")
        if erros:
            raise HTTPException(422, "; ".join(erros))
        return
    mun = body.municipio_incidencia_ibge or em.municipio_ibge
    erros = amarracao.verificar(body.codigo_trib_nacional, body.codigo_trib_municipal, body.nbs,
                                amarracao.codigos_municipais(db, mun, body.codigo_trib_nacional))
    if erros:
        raise HTTPException(422, "; ".join(erros))


@router.post("/servicos")
def criar_servico(body: ServiceIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    em = owned(db, Issuer, body.issuer_id, ctx.tenant_id)
    _amarracao(db, body, em)
    s = ServiceProfile(tenant_id=ctx.tenant_id, **body.model_dump())
    db.add(s)
    _commit(db)
    audit.registrar(db, "servico.criado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="service", entidade_id=s.id)
    db.commit()
    return to_dict(s)


@router.put("/servicos/{sid}")
def editar_servico(sid: uuid.UUID, body: ServiceIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    s = owned(db, ServiceProfile, sid, ctx.tenant_id)
    if body.issuer_id != s.issuer_id:
        raise HTTPException(400, "Não é possível mover o serviço para outro emissor")
    _amarracao(db, body, owned(db, Issuer, s.issuer_id, ctx.tenant_id))
    apply(s, body.model_dump(), tuple(ServiceIn.model_fields))
    s.versao += 1
    s.revisado_por = s.revisado_em = None  # alteração exige nova revisão fiscal
    audit.registrar(db, "servico.alterado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="service",
                    entidade_id=s.id, detalhes={"versao": s.versao})
    _commit(db)
    return to_dict(s)


class AtivoIn(BaseModel):
    ativo: bool


@router.post("/servicos/{sid}/ativo")
def ativar_servico(sid: uuid.UUID, body: AtivoIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Liga/desliga o serviço para o emissor sem apagar o histórico (notas já emitidas continuam ligadas a ele)."""
    s = owned(db, ServiceProfile, sid, ctx.tenant_id)
    s.ativo = body.ativo
    audit.registrar(db, "servico.ativado" if body.ativo else "servico.desativado", tenant_id=ctx.tenant_id,
                    user_id=ctx.user.id, entidade="service", entidade_id=s.id)
    db.commit()
    return to_dict(s)


class AtivoLoteIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)
    ativo: bool


@router.post("/servicos/ativo-lote")
def ativar_servicos_lote(body: AtivoLoteIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Retira (ou devolve) vários serviços de uma vez, sem apagar nada."""
    ids = set(body.ids)
    servicos = list(db.scalars(select(ServiceProfile).where(ServiceProfile.id.in_(ids),
                                                            ServiceProfile.tenant_id == ctx.tenant_id)))
    if len(servicos) != len(ids):
        raise HTTPException(404, "Um ou mais serviços não foram encontrados")
    alterados = [s for s in servicos if s.ativo != body.ativo]
    for s in alterados:
        s.ativo = body.ativo
    audit.registrar(db, "servico.ativado_lote" if body.ativo else "servico.desativado_lote", tenant_id=ctx.tenant_id,
                    user_id=ctx.user.id, entidade="service", detalhes={"quantidade": len(alterados)})
    db.commit()
    return {"alterados": len(alterados), "total": len(servicos)}


@router.post("/servicos/{sid}/revisar")
def revisar_servico(sid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    s = owned(db, ServiceProfile, sid, ctx.tenant_id)
    s.revisado_por, s.revisado_em = ctx.user.id, utcnow()
    audit.registrar(db, "servico.revisado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="service",
                    entidade_id=s.id, detalhes={"versao": s.versao})
    db.commit()
    return to_dict(s)


# ================================================================== feriados
class HolidayIn(BaseModel):
    data: dt.date
    municipio_ibge: str | None = Field(None, pattern=r"^\d{7}$")
    descricao: str = Field(min_length=2, max_length=120)


@router.get("/feriados")
def listar_feriados(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    return [to_dict(h) for h in db.scalars(select(Holiday).where(Holiday.tenant_id == ctx.tenant_id).order_by(Holiday.data))]


@router.post("/feriados")
def criar_feriado(body: HolidayIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    h = Holiday(tenant_id=ctx.tenant_id, **body.model_dump())
    db.add(h)
    _commit(db, "Feriado já cadastrado")
    return to_dict(h)


@router.delete("/feriados/{hid}")
def remover_feriado(hid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    db.delete(owned(db, Holiday, hid, ctx.tenant_id))
    db.commit()
    return {"ok": True}

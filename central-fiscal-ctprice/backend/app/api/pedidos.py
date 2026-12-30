"""Pedido de nota pelo link (/pedir-nota): quem precisa da nota preenche, a CT Price confere e autoriza.

Decisão do Michael (30/12/2026): link único para todos, com um código por empresa, porque o CNPJ é público e sozinho
não prova nada. Nada é emitido pelo link: o pedido espera em NFS-e › Pedidos recebidos até alguém autorizar.
Rotas /api/publico/*: sem login, com limite por IP; CNPJ sem acesso e código errado dão a mesma resposta.
"""
from __future__ import annotations

import datetime as dt
import re
import secrets
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, rate_limit, tenant_ctx
from ..models import (Customer, EmissionJob, FiscalDocument, Issuer, PedidoAcesso, PedidoNota, RecurrenceRule,
                      ServiceProfile, utcnow)
from ..security import consteq, decrypt, encrypt, limpar_documento, tipo_documento
from ..services import audit, cnpj_publico
from ..services.emission import AcaoInvalida, aprovar, tz
from .common import owned
from .emissoes import AvulsaIn, _criar_avulsa

router = APIRouter(tags=["pedidos"])

LETRAS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # sem 0/O e 1/I/L, que se confundem ao ditar o código
LIMITE_IP, JANELA_IP_S = 60, 300
LIMITE_EMPRESA, JANELA_EMPRESA_S = 100, 3600
MESES_ATRAS = 12
_CAMPOS_CARTAO = ("razao_social", "cep", "logradouro", "numero", "complemento", "bairro", "municipio_ibge",
                  "municipio_nome", "uf")


def _hoje() -> dt.date:
    return utcnow().astimezone(tz()).date()


def _espacos(v: str | None) -> str | None:
    return re.sub(r"\s+", " ", v).strip() or None if v else None


def _codigo_limpo(v: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", v.upper())


# ------------------------------------------------------------------ página pública
@router.get("/pedir-nota", include_in_schema=False)
def pagina():
    return RedirectResponse("/#/pedir-nota", status_code=302)


class AcessoIn(BaseModel):
    cnpj: str = Field(max_length=30)
    codigo: str = Field(max_length=30)


def _entrar(db: Session, request: Request, b: AcessoIn) -> tuple[PedidoAcesso, Issuer, str | None]:
    ip = request.client.host if request.client else None
    rate_limit(f"pedido:{ip or '?'}", LIMITE_IP, JANELA_IP_S)
    codigo = _codigo_limpo(b.codigo)
    for a, em in db.execute(select(PedidoAcesso, Issuer).join(Issuer, Issuer.id == PedidoAcesso.issuer_id).where(
            Issuer.cnpj == limpar_documento(b.cnpj), Issuer.ativo, PedidoAcesso.ativo)):
        if consteq(decrypt(a.codigo_cifrado).decode(), codigo):
            return a, em, ip
    # 403, e não 401: 401 levaria a página para o login da Central
    raise HTTPException(403, "CNPJ ou código da empresa não confere. Confira com a CT Price.")


def _tomador(db: Session, em: Issuer, documento: str) -> dict:
    """Dados do cliente: primeiro o cadastro do próprio emissor, depois o cartão CNPJ. CPF não tem consulta pública."""
    doc = limpar_documento(documento)
    tipo = tipo_documento(doc)
    if not tipo:
        raise HTTPException(422, "CNPJ ou CPF do cliente inválido")
    c = _cliente(db, em, doc)
    if c:
        return {"documento": doc, "tipo_documento": tipo, "razao_social": c.razao_social, "cadastrado": True}
    d = {"documento": doc, "tipo_documento": tipo, "razao_social": None, "cadastrado": False}
    s = get_settings()
    if tipo == "CNPJ" and doc.isdigit() and s.cnpj_consulta_habilitada:
        try:
            r = cnpj_publico.consultar(doc, timeout=s.cnpj_consulta_timeout_s)
            d |= {k: r.get(k) for k in _CAMPOS_CARTAO}
        except (cnpj_publico.CnpjNaoEncontrado, cnpj_publico.ConsultaIndisponivel):
            pass  # a pessoa digita o nome; quem autoriza confere
    return d


def _cliente(db: Session, em: Issuer, doc: str) -> Customer | None:
    return db.scalar(select(Customer).where(Customer.tenant_id == em.tenant_id, Customer.issuer_id == em.id,
                                            Customer.documento == doc).order_by(Customer.ativo.desc(), Customer.created_at).limit(1))


SITUACAO_JOB = {"autorizado": "emitida", "cancelado": "cancelada", "rejeitado": "em_analise", "bloqueado": "em_analise"}


def _nota(db: Session, p: PedidoNota) -> tuple[EmissionJob | None, FiscalDocument | None]:
    j = db.get(EmissionJob, p.job_id) if p.job_id else None
    return j, db.get(FiscalDocument, j.document_id) if j and j.document_id else None


def _situacao(p: PedidoNota, j: EmissionJob | None) -> str:
    """recebido, devolvido, em_emissao, emitida, em_analise ou cancelada."""
    return p.status if p.status != "autorizado" or j is None else SITUACAO_JOB.get(j.status, "em_emissao")


@router.post("/api/publico/pedidos/empresa")
def abrir_empresa(b: AcessoIn, request: Request, db: Session = Depends(get_db)):
    a, em, _ = _entrar(db, request, b)
    a.ultimo_uso_em = utcnow()
    servicos = db.scalars(select(ServiceProfile).where(ServiceProfile.tenant_id == em.tenant_id, ServiceProfile.issuer_id == em.id,
                                                       ServiceProfile.ativo).order_by(ServiceProfile.nome))
    pedidos = []
    for p in db.scalars(select(PedidoNota).where(PedidoNota.tenant_id == em.tenant_id, PedidoNota.issuer_id == em.id)
                        .order_by(PedidoNota.created_at.desc()).limit(10)):
        j, doc = _nota(db, p)
        sit = _situacao(p, j)
        pedidos.append({"protocolo": p.protocolo, "enviado_em": p.created_at, "cliente": p.tomador.get("razao_social"),
                        "valor": str(p.valor), "competencia": p.competencia, "situacao": sit,
                        "motivo": p.motivo_devolucao, "numero": doc.numero_nfse if doc and sit == "emitida" else None,
                        "link": f"/nota/{doc.chave_acesso}" if doc and sit == "emitida" and doc.ambiente == "producao" else None})
    out = {"empresa": em.razao_social, "municipio": em.municipio_nome, "uf": em.uf,
           "servicos": [{"id": str(s.id), "nome": s.nome} for s in servicos], "pedidos": pedidos}
    db.commit()
    return out


class TomadorIn(AcessoIn):
    documento: str = Field(max_length=30)


@router.post("/api/publico/pedidos/tomador")
def consultar_tomador(b: TomadorIn, request: Request, db: Session = Depends(get_db)):
    _, em, _ = _entrar(db, request, b)
    d = _tomador(db, em, b.documento)
    return {k: d.get(k) for k in ("razao_social", "municipio_nome", "uf", "cadastrado")}


class DadosNota(BaseModel):
    service_profile_id: uuid.UUID | None = None
    valor: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    competencia: dt.date
    descricao: str = Field(max_length=1000)

    @field_validator("descricao")
    @classmethod
    def _desc(cls, v):
        v = _espacos(v)
        if not v or len(v) < 5:
            raise ValueError("Descreva o serviço")
        return v

    @field_validator("competencia")
    @classmethod
    def _comp(cls, v):
        v, h = v.replace(day=1), _hoje().replace(day=1)
        if v > h:
            raise ValueError("O mês do serviço ainda não começou")
        if (h.year - v.year) * 12 + h.month - v.month > MESES_ATRAS:
            raise ValueError("Mês do serviço antigo demais: fale com a CT Price")
        return v


class PedidoIn(AcessoIn, DadosNota):
    chave_envio: uuid.UUID  # gerada pela página: o segundo clique devolve o mesmo protocolo
    sem_tomador: bool = False
    documento: str | None = Field(None, max_length=30)
    nome_cliente: str | None = Field(None, max_length=200)
    email_cliente: str | None = Field(None, max_length=254)
    solicitante: str = Field(min_length=2, max_length=120)
    contato: str = Field(min_length=8, max_length=160)

    @field_validator("email_cliente")
    @classmethod
    def _email(cls, v):
        v = _espacos(v)
        if v and not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+", v):
            raise ValueError("E-mail do cliente inválido")
        return v

    @field_validator("solicitante", "contato")
    @classmethod
    def _texto(cls, v):
        return _espacos(v) or ""

    @model_validator(mode="after")
    def _cliente_ou_sem(self):
        if self.sem_tomador == bool(self.documento):
            raise ValueError("Informe o CNPJ ou CPF do cliente, ou marque que ele não quer se identificar")
        return self


@router.post("/api/publico/pedidos")
def enviar(b: PedidoIn, request: Request, db: Session = Depends(get_db)):
    a, em, ip = _entrar(db, request, b)
    repetido = db.scalar(select(PedidoNota).where(PedidoNota.chave_envio == b.chave_envio, PedidoNota.issuer_id == em.id))
    if repetido:
        return {"protocolo": repetido.protocolo}
    rate_limit(f"pedido-empresa:{em.id}", LIMITE_EMPRESA, JANELA_EMPRESA_S)
    serv = db.get(ServiceProfile, b.service_profile_id) if b.service_profile_id else None
    if b.service_profile_id and (serv is None or serv.issuer_id != em.id or not serv.ativo):
        raise HTTPException(422, "Serviço não encontrado. Recarregue a página.")
    tomador = {}
    if not b.sem_tomador:
        tomador = _tomador(db, em, b.documento)
        tomador["razao_social"] = tomador["razao_social"] or _espacos(b.nome_cliente)
        if not tomador["razao_social"]:
            raise HTTPException(422, "Informe o nome do cliente")
        tomador["email"] = b.email_cliente
    p = PedidoNota(tenant_id=em.tenant_id, issuer_id=em.id, chave_envio=b.chave_envio, sem_tomador=b.sem_tomador, tomador=tomador,
                   service_profile_id=serv.id if serv else None, servico_nome=serv.nome if serv else None,
                   competencia=b.competencia, valor=b.valor, descricao=b.descricao, solicitante=b.solicitante,
                   contato=b.contato, ip=ip)
    db.add(p)
    a.ultimo_uso_em = utcnow()
    try:
        db.flush()
    except IntegrityError:  # dois envios iguais ao mesmo tempo
        db.rollback()
        p = db.scalar(select(PedidoNota).where(PedidoNota.chave_envio == b.chave_envio, PedidoNota.issuer_id == em.id))
        if p is None:
            raise HTTPException(409, "Não foi possível registrar o pedido. Recarregue a página.") from None
        return {"protocolo": p.protocolo}
    audit.registrar(db, "pedido.recebido", tenant_id=em.tenant_id, entidade="pedido_nota", entidade_id=p.id, ip=ip,
                    detalhes={"protocolo": p.protocolo, "valor": str(p.valor)})
    db.commit()
    return {"protocolo": p.protocolo}


# ------------------------------------------------------------------ Central: conferir, autorizar e devolver
def _repetidas(db: Session, p: PedidoNota, valor: Decimal, competencia: dt.date) -> list[str]:
    """Notas da Central com o mesmo emissor, cliente, mês e valor, e outros pedidos iguais ainda abertos."""
    cid = None
    out = []
    if not p.sem_tomador:
        ids = select(Customer.id).where(Customer.tenant_id == p.tenant_id, Customer.issuer_id == p.issuer_id,
                                        Customer.documento == p.tomador["documento"])
        cid = EmissionJob.customer_id.in_(ids)
    for j in db.scalars(select(EmissionJob).where(
            EmissionJob.tenant_id == p.tenant_id, EmissionJob.issuer_id == p.issuer_id, EmissionJob.status != "cancelado",
            EmissionJob.competencia == competencia, EmissionJob.valor == valor,
            cid if cid is not None else EmissionJob.customer_id.is_(None))):
        doc = db.get(FiscalDocument, j.document_id) if j.document_id and j.modelo == "NFSE" else None
        out.append(f"Já existe nota deste cliente, mês e valor na Central: "
                   + (f"nº {doc.numero_nfse}" if doc and doc.numero_nfse else f"situação {j.status.replace('_', ' ')}"))
    for o in db.scalars(select(PedidoNota).where(
            PedidoNota.tenant_id == p.tenant_id, PedidoNota.issuer_id == p.issuer_id, PedidoNota.id != p.id,
            PedidoNota.status == "recebido", PedidoNota.competencia == competencia, PedidoNota.valor == valor,
            PedidoNota.sem_tomador == p.sem_tomador)):
        if o.tomador.get("documento") == p.tomador.get("documento"):
            out.append(f"O pedido {o.protocolo} é igual a este e também está aberto")
    return out


def _avisos(db: Session, p: PedidoNota) -> list[str]:
    out = _repetidas(db, p, p.valor, p.competencia)
    if not p.sem_tomador:
        c = _cliente(db, db.get(Issuer, p.issuer_id), p.tomador["documento"])
        if c is None:
            out.append("Cliente novo: será cadastrado ao autorizar" + (
                "" if p.tomador.get("logradouro") else ". O nome foi digitado por quem pediu e não há endereço"))
        elif db.scalar(select(RecurrenceRule.id).where(RecurrenceRule.tenant_id == p.tenant_id, RecurrenceRule.customer_id == c.id,
                                                       RecurrenceRule.status == "ativa").limit(1)):
            out.append("Este cliente já tem programação mensal ativa: confira se a nota do mês não é a mesma")
    return out


def _pedido_out(db: Session, p: PedidoNota) -> dict:
    em = db.get(Issuer, p.issuer_id)
    j, doc = _nota(db, p)
    return {"id": str(p.id), "protocolo": p.protocolo, "enviado_em": p.created_at, "issuer_id": str(em.id), "emissor": em.razao_social,
            "emissor_cnpj": em.cnpj, "ambiente": em.ambiente, "sem_tomador": p.sem_tomador,
            "tomador": "Tomador não informado" if p.sem_tomador else p.tomador.get("razao_social"),
            "tomador_documento": p.tomador.get("documento"), "tomador_email": p.tomador.get("email"),
            "service_profile_id": str(p.service_profile_id) if p.service_profile_id else None, "servico_nome": p.servico_nome,
            "competencia": p.competencia, "valor": str(p.valor), "descricao": p.descricao, "solicitante": p.solicitante,
            "contato": p.contato, "status": p.status, "situacao": _situacao(p, j), "motivo_devolucao": p.motivo_devolucao,
            "job_id": str(p.job_id) if p.job_id else None, "numero_nfse": doc.numero_nfse if doc else None,
            "avisos": _avisos(db, p) if p.status == "recebido" else []}


@router.get("/api/pedidos")
def listar(status: str = "recebido", ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    st = select(PedidoNota).where(PedidoNota.tenant_id == ctx.tenant_id)
    if status:
        st = st.where(PedidoNota.status == status)
    ordem = PedidoNota.created_at if status == "recebido" else PedidoNota.created_at.desc()
    return {"abertos": _abertos(db, ctx.tenant_id), "itens": [_pedido_out(db, p) for p in db.scalars(st.order_by(ordem).limit(200))]}


def _abertos(db: Session, tenant_id) -> int:
    return db.scalar(select(func.count()).select_from(PedidoNota).where(PedidoNota.tenant_id == tenant_id,
                                                                        PedidoNota.status == "recebido")) or 0


@router.get("/api/pedidos/abertos")
def contar(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    return {"abertos": _abertos(db, ctx.tenant_id)}


def _aberto(db: Session, ctx: Ctx, pid: uuid.UUID) -> PedidoNota:
    p = db.scalar(select(PedidoNota).where(PedidoNota.id == pid, PedidoNota.tenant_id == ctx.tenant_id).with_for_update())
    if not p:
        raise HTTPException(404, "Não encontrado")
    if p.status != "recebido":
        raise HTTPException(409, "Este pedido já foi " + ("autorizado" if p.status == "autorizado" else "devolvido"))
    return p


def _decidir(db: Session, ctx: Ctx, p: PedidoNota, status: str) -> None:
    p.status, p.decidido_por, p.decidido_em = status, ctx.user.id, utcnow()
    audit.registrar(db, f"pedido.{status}", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="pedido_nota", entidade_id=p.id,
                    ip=ctx.ip, detalhes={"protocolo": p.protocolo, "job_id": str(p.job_id) if p.job_id else None})


class AutorizarIn(DadosNota):
    service_profile_id: uuid.UUID
    confirmar_repetida: bool = False


def _cadastrar_cliente(db: Session, ctx: Ctx, p: PedidoNota) -> Customer:
    t = p.tomador
    c = Customer(tenant_id=p.tenant_id, issuer_id=p.issuer_id, external_id=t["documento"], tipo_documento=t["tipo_documento"],
                 documento=t["documento"], email=t.get("email"), **{k: t.get(k) for k in _CAMPOS_CARTAO})
    db.add(c)
    db.flush()
    audit.registrar(db, "tomador.criado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="customer", entidade_id=c.id,
                    detalhes={"pedido": p.protocolo})
    return c


@router.post("/api/pedidos/{pid}/autorizar")
def autorizar(pid: uuid.UUID, b: AutorizarIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    """Cria a nota com os dados conferidos e já a aprova. Se algo impedir a emissão, nada muda e o pedido segue aberto."""
    p = _aberto(db, ctx, pid)
    rep = _repetidas(db, p, b.valor, b.competencia)
    if rep and not b.confirmar_repetida:
        raise HTTPException(409, "; ".join(rep) + ". Marque a confirmação para emitir mesmo assim.")
    try:
        c = None if p.sem_tomador else _cliente(db, db.get(Issuer, p.issuer_id), p.tomador["documento"]) or _cadastrar_cliente(db, ctx, p)
        j = _criar_avulsa(db, ctx, AvulsaIn(issuer_id=p.issuer_id, customer_id=c.id if c else None, sem_tomador=p.sem_tomador,
                                            service_profile_id=b.service_profile_id, valor=b.valor, competencia=b.competencia,
                                            descricao_complementar=b.descricao), "pedido")
        if j.status == "bloqueado":
            raise AcaoInvalida(j.status_motivo)
        aprovar(db, j, ctx.user.id, ctx.role)
    except (AcaoInvalida, HTTPException) as e:
        db.rollback()
        raise e if isinstance(e, HTTPException) else HTTPException(409, str(e)) from None
    audit.registrar(db, "job.aprovado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="emission_job", entidade_id=j.id, ip=ctx.ip)
    p.job_id = j.id
    _decidir(db, ctx, p, "autorizado")
    db.commit()
    return _pedido_out(db, p)


class DevolverIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=500)


@router.post("/api/pedidos/{pid}/devolver")
def devolver(pid: uuid.UUID, b: DevolverIn, ctx: Ctx = Depends(tenant_ctx("fiscal")), db: Session = Depends(get_db)):
    p = _aberto(db, ctx, pid)
    p.motivo_devolucao = b.motivo.strip()
    _decidir(db, ctx, p, "devolvido")
    db.commit()
    return _pedido_out(db, p)


# ------------------------------------------------------------------ códigos das empresas (administrador)
def _acesso_out(em: Issuer, a: PedidoAcesso | None) -> dict:
    cod = decrypt(a.codigo_cifrado).decode() if a and a.ativo else None
    return {"issuer_id": str(em.id), "emissor": em.razao_social, "cnpj": em.cnpj, "ativo": bool(cod),
            "codigo": f"{cod[:4]}-{cod[4:]}" if cod else None, "ultimo_uso_em": a.ultimo_uso_em if a else None}


@router.get("/api/pedidos/acessos")
def listar_acessos(ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    q = select(Issuer, PedidoAcesso).outerjoin(PedidoAcesso, PedidoAcesso.issuer_id == Issuer.id).where(
        Issuer.tenant_id == ctx.tenant_id, Issuer.ativo).order_by(Issuer.razao_social)
    return [_acesso_out(em, a) for em, a in db.execute(q)]


@router.post("/api/pedidos/acessos/{iid}/codigo")
def gerar_codigo(iid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    """Cria ou troca o código da empresa. O anterior deixa de valer na hora."""
    em = owned(db, Issuer, iid, ctx.tenant_id)
    a = db.scalar(select(PedidoAcesso).where(PedidoAcesso.tenant_id == ctx.tenant_id, PedidoAcesso.issuer_id == em.id).with_for_update())
    if a is None:
        a = PedidoAcesso(tenant_id=ctx.tenant_id, issuer_id=em.id)
        db.add(a)
    a.codigo_cifrado = encrypt("".join(secrets.choice(LETRAS) for _ in range(8)).encode())
    a.ativo, a.criado_por = True, ctx.user.id
    audit.registrar(db, "pedido.codigo_gerado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer", entidade_id=em.id, ip=ctx.ip)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "O código desta empresa acabou de ser gerado. Atualize a lista.") from None
    return _acesso_out(em, a)


@router.post("/api/pedidos/acessos/{iid}/desativar")
def desativar(iid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    em = owned(db, Issuer, iid, ctx.tenant_id)
    a = db.scalar(select(PedidoAcesso).where(PedidoAcesso.tenant_id == ctx.tenant_id, PedidoAcesso.issuer_id == em.id))
    if a:
        a.ativo = False
        audit.registrar(db, "pedido.codigo_desativado", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer", entidade_id=em.id, ip=ctx.ip)
        db.commit()
    return _acesso_out(em, a)

"""Pedido de nota pelo link (/pedir-nota): quem precisa da nota preenche, a CT Price confere e autoriza.

Decisão do Michael (30/12/2026): link único para todos, só com o CNPJ da empresa, sem código. Como o CNPJ é público, a
página não revela nada da empresa além do nome e dos serviços: nem clientes cadastrados, nem pedidos de outras pessoas.
Quem pediu acompanha pela chave_envio (UUID sorteado e guardado no aparelho).
Nada é emitido pelo link: o pedido espera em NFS-e › Pedidos recebidos até alguém autorizar.
Empresa não cadastrada ou bloqueada também pede: o pedido fica em "credenciar" até o administrador liberar a empresa.
A exceção é a empresa fora da base do HUB do escritório (services/hub.py): essa não pede nem é cadastrada.
Rotas /api/publico/*: sem login, com limite por IP.
"""
from __future__ import annotations

import datetime as dt
import re
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, rate_limit, tenant_ctx
from ..models import (Certificate, Customer, EmissionJob, FiscalDocument, Issuer, PedidoNota, RecurrenceRule, ServiceProfile,
                      Tenant, utcnow)
from ..security import limpar_documento, tipo_documento
from ..services import audit, cnpj_publico, hub
from ..services.emission import AcaoInvalida, aprovar, tz
from .common import owned
from .emissoes import AvulsaIn, _criar_avulsa

router = APIRouter(tags=["pedidos"])

LIMITE_IP, JANELA_IP_S = 60, 300
LIMITE_ENVIO_IP, LIMITE_ENVIO_EMPRESA, JANELA_ENVIO_S = 40, 100, 3600
MESES_ATRAS = 12
_CAMPOS_CARTAO = ("razao_social", "cep", "logradouro", "numero", "complemento", "bairro", "municipio_ibge",
                  "municipio_nome", "uf")


def _hoje() -> dt.date:
    return utcnow().astimezone(tz()).date()


def _espacos(v: str | None) -> str | None:
    return re.sub(r"\s+", " ", v).strip() or None if v else None


# ------------------------------------------------------------------ página pública
@router.get("/pedir-nota", include_in_schema=False)
def pagina():
    return RedirectResponse("/#/pedir-nota", status_code=302)


class AcessoIn(BaseModel):
    cnpj: str = Field(max_length=30)


def _entrar(db: Session, request: Request, b: AcessoIn) -> tuple[str, Issuer | None, bool, str]:
    """CNPJ limpo, emissor (se cadastrado), se ele está liberado para o link, e o IP."""
    ip = request.client.host if request.client else "?"
    rate_limit(f"pedido:{ip}", LIMITE_IP, JANELA_IP_S)
    cnpj = limpar_documento(b.cnpj)
    if tipo_documento(cnpj) != "CNPJ":
        raise HTTPException(422, "CNPJ da empresa inválido. Confira os números.")
    em = _emissor(db, cnpj)
    return cnpj, em, bool(em and em.ativo and em.aceita_pedido_link), ip


def _emissor(db: Session, cnpj: str, tenant_id=None) -> Issuer | None:
    st = select(Issuer).where(Issuer.cnpj == cnpj)
    if tenant_id:
        st = st.where(Issuer.tenant_id == tenant_id)
    return db.scalar(st.order_by(Issuer.ativo.desc(), Issuer.created_at).limit(1))


def _escritorio(db: Session, em: Issuer | None, cnpj: str) -> uuid.UUID:
    """De qual escritório é o pedido da empresa não liberada. Sem cadastro, vai para o primeiro (aqui só existe um)."""
    tid = em.tenant_id if em else db.scalar(select(Tenant.id).where(Tenant.ativo).order_by(Tenant.created_at).limit(1))
    if tid is None or not hub.na_base(db, tid, cnpj):
        raise HTTPException(403, "Este CNPJ não está na base de clientes da CT Price. Confira o número ou fale com a CT Price.")
    return tid


def _tomador(documento: str) -> dict:
    """Dados do cliente pelo cartão CNPJ, que é público. O cadastro da Central não é consultado: revelaria quem é cliente."""
    doc = limpar_documento(documento)
    tipo = tipo_documento(doc)
    if not tipo:
        raise HTTPException(422, "CNPJ ou CPF do cliente inválido")
    d = {"documento": doc, "tipo_documento": tipo, "razao_social": None}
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
    """credenciar, recebido, devolvido, em_emissao, emitida, em_analise ou cancelada."""
    return p.status if p.status != "autorizado" or j is None else SITUACAO_JOB.get(j.status, "em_emissao")


@router.post("/api/publico/pedidos/empresa")
def abrir_empresa(b: AcessoIn, request: Request, db: Session = Depends(get_db)):
    cnpj, em, liberada, _ = _entrar(db, request, b)
    if not liberada:  # só o que é público no cartão CNPJ
        _escritorio(db, em, cnpj)
        d = _tomador(cnpj)
        return {"liberada": False, "empresa": d["razao_social"], "municipio": d.get("municipio_nome"), "uf": d.get("uf"), "servicos": []}
    servicos = db.scalars(select(ServiceProfile).where(ServiceProfile.tenant_id == em.tenant_id, ServiceProfile.issuer_id == em.id,
                                                       ServiceProfile.ativo).order_by(ServiceProfile.nome))
    return {"liberada": True, "empresa": em.razao_social, "municipio": em.municipio_nome, "uf": em.uf,
            "servicos": [{"id": str(s.id), "nome": s.nome} for s in servicos]}


class SituacaoIn(AcessoIn):
    chaves: list[uuid.UUID] = Field(max_length=10)


@router.post("/api/publico/pedidos/situacao")
def situacao(b: SituacaoIn, request: Request, db: Session = Depends(get_db)):
    """Pedidos feitos neste aparelho. Só responde por quem tem a chave de cada envio; o CNPJ sozinho não mostra nada."""
    cnpj, *_ = _entrar(db, request, b)
    out = []
    for p in db.scalars(select(PedidoNota).where(PedidoNota.emissor_cnpj == cnpj, PedidoNota.chave_envio.in_(b.chaves)).order_by(PedidoNota.created_at.desc())):
        j, doc = _nota(db, p)
        sit = _situacao(p, j)
        out.append({"protocolo": p.protocolo, "enviado_em": p.created_at, "cliente": p.tomador.get("razao_social"),
                    "valor": str(p.valor), "competencia": p.competencia, "situacao": sit,
                    "motivo": p.motivo_devolucao, "numero": doc.numero_nfse if doc and sit == "emitida" else None,
                    "link": f"/nota/{doc.chave_acesso}" if doc and sit == "emitida" and doc.ambiente == "producao" else None})
    return out


class TomadorIn(AcessoIn):
    documento: str = Field(max_length=30)


@router.post("/api/publico/pedidos/tomador")
def consultar_tomador(b: TomadorIn, request: Request, db: Session = Depends(get_db)):
    _entrar(db, request, b)
    d = _tomador(b.documento)
    return {k: d.get(k) for k in ("razao_social", "municipio_nome", "uf")}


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
    nome_empresa: str | None = Field(None, max_length=200)  # empresa não liberada e sem consulta pública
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
    cnpj, em, liberada, ip = _entrar(db, request, b)
    ja_enviado = select(PedidoNota).where(PedidoNota.chave_envio == b.chave_envio, PedidoNota.emissor_cnpj == cnpj)
    if repetido := db.scalar(ja_enviado):
        return _enviado(repetido)
    rate_limit(f"pedido-envio:{ip}", LIMITE_ENVIO_IP, JANELA_ENVIO_S)
    rate_limit(f"pedido-empresa:{cnpj}", LIMITE_ENVIO_EMPRESA, JANELA_ENVIO_S)
    serv = None
    if liberada:
        serv = db.get(ServiceProfile, b.service_profile_id) if b.service_profile_id else None
        if b.service_profile_id and (serv is None or serv.issuer_id != em.id or not serv.ativo):
            raise HTTPException(422, "Serviço não encontrado. Recarregue a página.")
        tenant_id, nome = em.tenant_id, em.razao_social
    else:
        tenant_id = _escritorio(db, em, cnpj)
        nome = _tomador(cnpj)["razao_social"] or _espacos(b.nome_empresa)
        if not nome:
            raise HTTPException(422, "Informe o nome da empresa")
    tomador = {}
    if not b.sem_tomador:
        tomador = _tomador(b.documento)
        if not tomador["razao_social"]:
            tomador |= {"razao_social": _espacos(b.nome_cliente), "nome_digitado": True}
        if not tomador["razao_social"]:
            raise HTTPException(422, "Informe o nome do cliente")
        tomador["email"] = b.email_cliente
    p = PedidoNota(tenant_id=tenant_id, issuer_id=em.id if liberada else None, emissor_cnpj=cnpj, emissor_nome=nome,
                   status="recebido" if liberada else "credenciar", chave_envio=b.chave_envio, sem_tomador=b.sem_tomador, tomador=tomador,
                   service_profile_id=serv.id if serv else None, servico_nome=serv.nome if serv else None,
                   competencia=b.competencia, valor=b.valor, descricao=b.descricao, solicitante=b.solicitante,
                   contato=b.contato, ip=ip)
    db.add(p)
    try:
        db.flush()
    except IntegrityError:  # dois envios iguais ao mesmo tempo
        db.rollback()
        p = db.scalar(ja_enviado)
        if p is None:
            raise HTTPException(409, "Não foi possível registrar o pedido. Recarregue a página.") from None
        return _enviado(p)
    audit.registrar(db, "pedido.recebido", tenant_id=tenant_id, entidade="pedido_nota", entidade_id=p.id, ip=ip,
                    detalhes={"protocolo": p.protocolo, "valor": str(p.valor), "status": p.status})
    db.commit()
    return _enviado(p)


def _enviado(p: PedidoNota) -> dict:
    return {"protocolo": p.protocolo, "aguarda_liberacao": p.status == "credenciar"}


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
        nome = p.tomador["razao_social"]
        if c and p.tomador.get("nome_digitado") and c.razao_social.casefold() != nome.casefold():
            out.append(f"Quem pediu escreveu “{nome}”, mas este documento está cadastrado como “{c.razao_social}”")
        if c is None:
            out.append("Cliente novo: será cadastrado ao autorizar" + (
                "" if p.tomador.get("logradouro") else ". O nome foi digitado por quem pediu e não há endereço"))
        elif db.scalar(select(RecurrenceRule.id).where(RecurrenceRule.tenant_id == p.tenant_id, RecurrenceRule.customer_id == c.id,
                                                       RecurrenceRule.status == "ativa").limit(1)):
            out.append("Este cliente já tem programação mensal ativa: confira se a nota do mês não é a mesma")
    return out


def _impede_liberar(db: Session, p: PedidoNota, em: Issuer | None) -> str | None:
    if not hub.na_base(db, p.tenant_id, p.emissor_cnpj):
        return hub.FORA
    if em is None:
        return "Empresa ainda não cadastrada na Central: cadastre antes de liberar"
    if not em.ativo:
        return "O cadastro desta empresa está inativo: reative em Cadastros › Emissores antes de liberar"
    return None


def _falta_para_emitir(db: Session, p: PedidoNota, em: Issuer | None) -> list[str]:
    """O que o administrador vê antes de liberar a empresa."""
    if impede := _impede_liberar(db, p, em):
        return [impede]
    out = []
    if not db.scalar(select(Certificate.id).where(Certificate.issuer_id == em.id, Certificate.ativo, Certificate.not_after > utcnow()).limit(1)):
        out.append("Falta o certificado A1 válido")
    if not db.scalar(select(ServiceProfile.id).where(ServiceProfile.issuer_id == em.id, ServiceProfile.ativo).limit(1)):
        out.append("Falta atribuir os serviços da empresa")
    if em.ambiente != "producao":
        out.append("A empresa não está em produção: a nota sairia sem validade")
    return out or ["Cadastro pronto: só falta liberar"]


def _pedido_out(db: Session, p: PedidoNota) -> dict:
    esperando = p.status == "credenciar"
    em = _emissor(db, p.emissor_cnpj, p.tenant_id) if esperando else db.get(Issuer, p.issuer_id) if p.issuer_id else None
    j, doc = _nota(db, p)
    c = None if p.sem_tomador or em is None else _cliente(db, em, p.tomador["documento"])  # a nota sai com o nome do cadastro
    return {"id": str(p.id), "protocolo": p.protocolo, "enviado_em": p.created_at, "issuer_id": str(em.id) if em else None,
            "emissor": em.razao_social if em else p.emissor_nome, "emissor_cnpj": p.emissor_cnpj, "ambiente": em.ambiente if em else None,
            "pode_liberar": esperando and _impede_liberar(db, p, em) is None,
            "pode_cadastrar": esperando and em is None and hub.na_base(db, p.tenant_id, p.emissor_cnpj), "sem_tomador": p.sem_tomador,
            "tomador": "Tomador não informado" if p.sem_tomador else c.razao_social if c else p.tomador.get("razao_social"),
            "tomador_documento": p.tomador.get("documento"), "tomador_email": p.tomador.get("email"),
            "service_profile_id": str(p.service_profile_id) if p.service_profile_id else None, "servico_nome": p.servico_nome,
            "competencia": p.competencia, "valor": str(p.valor), "descricao": p.descricao, "solicitante": p.solicitante,
            "contato": p.contato, "status": p.status, "situacao": _situacao(p, j), "motivo_devolucao": p.motivo_devolucao,
            "job_id": str(p.job_id) if p.job_id else None, "numero_nfse": doc.numero_nfse if doc else None,
            "avisos": _falta_para_emitir(db, p, em) if esperando else _avisos(db, p) if p.status == "recebido" else []}


@router.get("/api/pedidos")
def listar(status: str = "recebido", ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    st = select(PedidoNota).where(PedidoNota.tenant_id == ctx.tenant_id)
    if status:
        st = st.where(PedidoNota.status == status)
    ordem = PedidoNota.created_at if status in ("credenciar", "recebido") else PedidoNota.created_at.desc()
    return {"abertos": _abertos(db, ctx.tenant_id, "recebido"), "credenciar": _abertos(db, ctx.tenant_id, "credenciar"),
            "itens": [_pedido_out(db, p) for p in db.scalars(st.order_by(ordem).limit(200))]}


def _abertos(db: Session, tenant_id, *status: str) -> int:
    return db.scalar(select(func.count()).select_from(PedidoNota).where(PedidoNota.tenant_id == tenant_id,
                                                                        PedidoNota.status.in_(status))) or 0


@router.get("/api/pedidos/abertos")
def contar(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    return {"abertos": _abertos(db, ctx.tenant_id, "recebido", "credenciar")}


@router.get("/api/pedidos/resumo")
def resumo(ctx: Ctx = Depends(tenant_ctx()), db: Session = Depends(get_db)):
    """Bloco da tela Painel: quantos pedidos há em cada situação e os 5 primeiros (abertos antes, depois os mais novos)."""
    por_status = dict(db.execute(select(PedidoNota.status, func.count()).where(PedidoNota.tenant_id == ctx.tenant_id)
                                 .group_by(PedidoNota.status)).all())
    decidido = case((PedidoNota.status.in_(("recebido", "credenciar")), 0), else_=1)
    itens = db.scalars(select(PedidoNota).where(PedidoNota.tenant_id == ctx.tenant_id)
                       .order_by(decidido, PedidoNota.created_at.desc()).limit(5))
    return {"por_status": por_status, "itens": [_pedido_out(db, p) for p in itens]}


def _aberto(db: Session, ctx: Ctx, pid: uuid.UUID, *aceitos: str) -> PedidoNota:
    p = db.scalar(select(PedidoNota).where(PedidoNota.id == pid, PedidoNota.tenant_id == ctx.tenant_id).with_for_update())
    if not p:
        raise HTTPException(404, "Não encontrado")
    if p.status not in (aceitos or ("recebido",)):
        raise HTTPException(409, {"credenciar": "O administrador precisa liberar a empresa antes",
                                  "recebido": "A empresa deste pedido já foi liberada"}.get(p.status, f"Este pedido já foi {p.status}"))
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
    p = _aberto(db, ctx, pid, "recebido", "credenciar")
    if p.status == "credenciar" and ctx.role != "admin":
        raise HTTPException(403, "Só o administrador recusa o pedido de uma empresa não liberada")
    p.motivo_devolucao = b.motivo.strip()
    _decidir(db, ctx, p, "devolvido")
    db.commit()
    return _pedido_out(db, p)


@router.post("/api/pedidos/{pid}/liberar")
def liberar(pid: uuid.UUID, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    """Libera a empresa para o link e manda para conferência todos os pedidos dela que esperavam. Não emite nada."""
    p = _aberto(db, ctx, pid, "credenciar")
    em = _emissor(db, p.emissor_cnpj, ctx.tenant_id)
    if impede := _impede_liberar(db, p, em):
        raise HTTPException(409, impede)
    em.aceita_pedido_link = True
    esperando = db.scalars(select(PedidoNota).where(PedidoNota.tenant_id == ctx.tenant_id, PedidoNota.emissor_cnpj == em.cnpj,
                                                    PedidoNota.status == "credenciar").with_for_update()).all()
    for o in esperando:
        o.issuer_id, o.status = em.id, "recebido"
    audit.registrar(db, "pedido.empresa_liberada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="issuer", entidade_id=em.id,
                    ip=ctx.ip, detalhes={"pedidos": [o.protocolo for o in esperando]})
    db.commit()
    return _pedido_out(db, p) | {"liberados": len(esperando)}


# ------------------------------------------------------------------ empresas que aceitam pedido pelo link (administrador)
class AcessoEmpresaIn(BaseModel):
    liberado: bool


@router.get("/api/pedidos/acessos")
def listar_acessos(ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    ultimo = dict(db.execute(select(PedidoNota.issuer_id, func.max(PedidoNota.created_at)).where(
        PedidoNota.tenant_id == ctx.tenant_id).group_by(PedidoNota.issuer_id)).all())
    return [{"issuer_id": str(em.id), "emissor": em.razao_social, "cnpj": em.cnpj, "liberado": em.aceita_pedido_link,
             "ultimo_pedido_em": ultimo.get(em.id)}
            for em in db.scalars(select(Issuer).where(Issuer.tenant_id == ctx.tenant_id, Issuer.ativo).order_by(Issuer.razao_social))]


@router.put("/api/pedidos/acessos/{iid}")
def mudar_acesso(iid: uuid.UUID, b: AcessoEmpresaIn, ctx: Ctx = Depends(tenant_ctx("admin")), db: Session = Depends(get_db)):
    em = owned(db, Issuer, iid, ctx.tenant_id)
    em.aceita_pedido_link = b.liberado
    audit.registrar(db, "pedido.empresa_liberada" if b.liberado else "pedido.empresa_bloqueada", tenant_id=ctx.tenant_id,
                    user_id=ctx.user.id, entidade="issuer", entidade_id=em.id, ip=ctx.ip)
    db.commit()
    return {"liberado": em.aceita_pedido_link}

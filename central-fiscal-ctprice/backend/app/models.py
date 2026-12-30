"""Modelo de dados.

Isolamento multiempresa: toda entidade de negócio possui tenant_id e as chaves
estrangeiras entre entidades de negócio são COMPOSTAS (tenant_id, id), de modo
que o banco recusa, por exemplo, um tomador da empresa A vinculado a um emissor
da empresa B.

Valores monetários: NUMERIC(15,2). Alíquotas: NUMERIC(7,4).
Timestamps: TIMESTAMP WITH TIME ZONE gravados em UTC.
Competência: DATE sempre no dia 1 do mês.
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint,
    Identity, Index, Integer, LargeBinary, Numeric, String, Text, Time, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

JSONType = JSON().with_variant(JSONB(), "postgresql")


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class TimestampMixin:
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=utcnow, nullable=False
    )


PK = lambda: mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)  # noqa: E731

# Estados do job de emissão (CLAUDE.md)
JOB_STATUS = (
    "rascunho", "aguardando_aprovacao", "pendente", "transmitindo", "resultado_incerto",
    "autorizado", "rejeitado", "bloqueado", "cancelado",
)
AMBIENTES = ("simulado", "homologacao", "producao")
ROLES = ("admin", "fiscal", "consulta")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


# --------------------------------------------------------------------------------------
# Identidade / acesso
# --------------------------------------------------------------------------------------
class Tenant(TimestampMixin, Base):
    __tablename__ = "tenants"
    id: Mapped[uuid.UUID] = PK()
    nome: Mapped[str] = mapped_column(String(160), nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = PK()
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False)
    nome: Mapped[str] = mapped_column(String(160), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    mfa_secret_enc: Mapped[str | None] = mapped_column(Text)
    is_superadmin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    falhas_login: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    bloqueado_ate: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class Membership(TimestampMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id"),
        CheckConstraint(_in("role", ROLES), name="ck_membership_role"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    # módulos liberados para fiscal/consulta (ver app/permissoes.py); NULL = todos
    permissoes: Mapped[list | None] = mapped_column(JSONType)
    tenant: Mapped[Tenant] = relationship()
    user: Mapped[User] = relationship()


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[uuid.UUID] = PK()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))


# --------------------------------------------------------------------------------------
# Emissores e certificados
# --------------------------------------------------------------------------------------
class Issuer(TimestampMixin, Base):
    __tablename__ = "issuers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_issuers_tenant_id"),
        UniqueConstraint("tenant_id", "cnpj", name="uq_issuers_tenant_cnpj"),
        CheckConstraint(_in("ambiente", AMBIENTES), name="ck_issuer_ambiente"),
        CheckConstraint("ambiente <> 'producao' OR producao_autorizada", name="ck_issuer_producao_autorizada"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True)
    cnpj: Mapped[str] = mapped_column(String(14), nullable=False)  # texto: preserva zeros e CNPJ alfanumérico
    razao_social: Mapped[str] = mapped_column(String(200), nullable=False)
    nome_fantasia: Mapped[str | None] = mapped_column(String(200))
    inscricao_municipal: Mapped[str | None] = mapped_column(String(20))
    municipio_ibge: Mapped[str] = mapped_column(String(7), nullable=False)
    municipio_nome: Mapped[str | None] = mapped_column(String(60))
    uf: Mapped[str] = mapped_column(String(2), nullable=False)
    inscricao_estadual: Mapped[str | None] = mapped_column(String(14))
    crt: Mapped[str | None] = mapped_column(String(1))  # Código de Regime Tributário (NF-e) — informado
    cnae: Mapped[str | None] = mapped_column(String(7))
    cep: Mapped[str | None] = mapped_column(String(8))
    logradouro: Mapped[str | None] = mapped_column(String(160))
    numero: Mapped[str | None] = mapped_column(String(20))
    complemento: Mapped[str | None] = mapped_column(String(80))
    bairro: Mapped[str | None] = mapped_column(String(80))
    telefone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(254))
    # Regime — códigos conforme leiaute DPS (opSimpNac, regApTribSN, regEspTrib). Informados, nunca inferidos.
    op_simples_nacional: Mapped[str] = mapped_column(String(1), nullable=False, default="1")
    reg_ap_trib_sn: Mapped[str | None] = mapped_column(String(1))
    reg_especial_trib: Mapped[str] = mapped_column(String(1), nullable=False, default="0")
    # % aproximado dos tributos do Simples Nacional (pTotTribSN). Exigido para ME/EPP (opSimpNac=3): a SEFIN
    # rejeita indTotTrib para ME/EPP (E0712). Vazio: preenchido pela atividade (services/tributos_aproximados.py);
    # o responsável fiscal pode trocar na tela.
    p_tot_trib_sn: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    # Não optante (opSimpNac=1): % aproximado dos tributos por esfera (pTotTrib: federal, estadual e municipal,
    # Lei 12.741/2012). A SEFIN exige para este regime (E0713); valores do responsável fiscal (ex.: tabela IBPT).
    p_tot_trib_fed: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    p_tot_trib_est: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    p_tot_trib_mun: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    enquadramento: Mapped[str | None] = mapped_column(String(120))  # descrição livre p/ conferência
    ambiente: Mapped[str] = mapped_column(String(12), nullable=False, default="simulado")
    producao_autorizada: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    producao_autorizada_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    producao_autorizada_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    serie_dps: Mapped[str] = mapped_column(String(5), nullable=False, default="1")
    emissao_api_confirmada: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # IM do prestador na DPS: só quando o município tem informações complementares no CNC NFS-e (senão E0120)
    enviar_im_prestador: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    ativo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Certificate(TimestampMixin, Base):
    __tablename__ = "certificates"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="CASCADE"),
        Index("ix_cert_issuer_ativo", "issuer_id", "ativo"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pfx_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)        # criptografado (Fernet)
    senha_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)      # criptografado (Fernet)
    subject: Mapped[str] = mapped_column(String(400), nullable=False)
    cnpj_titular: Mapped[str | None] = mapped_column(String(14))
    not_before: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    not_after: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fingerprint_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


# --------------------------------------------------------------------------------------
# Tomadores e serviços
# --------------------------------------------------------------------------------------
class Customer(TimestampMixin, Base):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_customers_tenant_id"),
        UniqueConstraint("tenant_id", "issuer_id", "external_id", name="uq_customer_external"),
        ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT"),
        CheckConstraint("tipo_documento IN ('CPF','CNPJ','EXTERIOR')", name="ck_customer_tipo_doc"),
        Index("ix_customer_busca", "tenant_id", "issuer_id", "razao_social"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    external_id: Mapped[str] = mapped_column(String(60), nullable=False)
    tipo_documento: Mapped[str] = mapped_column(String(8), nullable=False)
    documento: Mapped[str | None] = mapped_column(String(14))   # CPF/CNPJ como TEXTO
    nif: Mapped[str | None] = mapped_column(String(40))         # identificação no exterior
    cod_pais: Mapped[str | None] = mapped_column(String(2))
    razao_social: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str | None] = mapped_column(String(254))
    emails_copia: Mapped[str | None] = mapped_column(String(600))
    telefone: Mapped[str | None] = mapped_column(String(20))
    cep: Mapped[str | None] = mapped_column(String(8))
    logradouro: Mapped[str | None] = mapped_column(String(160))
    numero: Mapped[str | None] = mapped_column(String(20))
    complemento: Mapped[str | None] = mapped_column(String(80))
    bairro: Mapped[str | None] = mapped_column(String(80))
    municipio_ibge: Mapped[str | None] = mapped_column(String(7))
    municipio_nome: Mapped[str | None] = mapped_column(String(60))
    uf: Mapped[str | None] = mapped_column(String(2))
    cidade_exterior: Mapped[str | None] = mapped_column(String(80))
    inscricao_estadual: Mapped[str | None] = mapped_column(String(14))
    ind_ie_dest: Mapped[str | None] = mapped_column(String(1))  # 1 contribuinte, 2 isento, 9 não contribuinte
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ServiceProfile(TimestampMixin, Base):
    __tablename__ = "service_profiles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_services_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    nome: Mapped[str] = mapped_column(String(120), nullable=False)
    descricao: Mapped[str] = mapped_column(String(2000), nullable=False)
    codigo_trib_nacional: Mapped[str | None] = mapped_column(String(6))    # cTribNac
    codigo_trib_municipal: Mapped[str | None] = mapped_column(String(3))   # cTribMun
    # Código do serviço no cadastro da própria prefeitura, quando o canal dela pede (Guarulhos: CNAE + 2 dígitos)
    codigo_servico_prefeitura: Mapped[str | None] = mapped_column(String(20))
    nbs: Mapped[str | None] = mapped_column(String(9))
    municipio_incidencia_ibge: Mapped[str | None] = mapped_column(String(7))
    trib_issqn: Mapped[str] = mapped_column(String(1), default="1", nullable=False)   # 1 operação tributável…
    aliquota_iss: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))
    iss_retido: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Retenções federais, deduções e grupo IBS/CBS ficam em JSON versionado com o perfil.
    retencoes: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    deducoes: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    ibs_cbs: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    # Grupo obra da DPS: cObra (CNO/CEI) ou cCIB, mais inscImobFisc opcional
    obra: Mapped[dict] = mapped_column(JSONType, default=dict, server_default=text("'{}'"), nullable=False)
    vigencia_inicio: Mapped[dt.date | None] = mapped_column(Date)
    vigencia_fim: Mapped[dt.date | None] = mapped_column(Date)
    revisado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    revisado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    versao: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


# --------------------------------------------------------------------------------------
# Recorrências
# --------------------------------------------------------------------------------------
class RecurrenceRule(TimestampMixin, Base):
    __tablename__ = "recurrence_rules"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_rules_tenant_id"),
        UniqueConstraint("tenant_id", "issuer_id", "external_id", name="uq_rule_external"),
        ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["tenant_id", "customer_id"], ["customers.tenant_id", "customers.id"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["tenant_id", "service_profile_id"], ["service_profiles.tenant_id", "service_profiles.id"], ondelete="RESTRICT"),
        CheckConstraint("dia BETWEEN 1 AND 31", name="ck_rule_dia"),
        CheckConstraint("valor > 0", name="ck_rule_valor"),
        CheckConstraint("competencia_ref IN ('atual','anterior')", name="ck_rule_comp"),
        CheckConstraint("status IN ('ativa','pausada','encerrada')", name="ck_rule_status"),
        CheckConstraint("modo IN ('automatico','aprovacao')", name="ck_rule_modo"),
        CheckConstraint("politica_dia_nao_util IN ('emitir','antecipar','postergar')", name="ck_rule_politica"),
        CheckConstraint("politica_atraso IN ('aprovacao','bloquear')", name="ck_rule_atraso"),
        CheckConstraint("(modelo = 'NFSE' AND service_profile_id IS NOT NULL AND customer_id IS NOT NULL) OR "
                        "(modelo <> 'NFSE' AND dados_dfe IS NOT NULL)", name="ck_rule_modelo"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    # NFSE (DPS a partir do serviço) ou modelo DF-e (55, 65, 57, 67, 58) a partir do modelo em dados_dfe
    modelo: Mapped[str] = mapped_column(String(5), nullable=False, default="NFSE", server_default="NFSE")
    customer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    service_profile_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dados_dfe: Mapped[dict | None] = mapped_column(JSONType)
    external_id: Mapped[str] = mapped_column(String(60), nullable=False)
    descricao_complementar: Mapped[str | None] = mapped_column(String(1000))
    valor: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    dia: Mapped[int] = mapped_column(Integer, nullable=False)
    hora: Mapped[dt.time] = mapped_column(Time, nullable=False, default=dt.time(8, 0))
    competencia_ref: Mapped[str] = mapped_column(String(10), nullable=False, default="atual")
    data_inicio: Mapped[dt.date] = mapped_column(Date, nullable=False)
    data_fim: Mapped[dt.date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="ativa")
    modo: Mapped[str] = mapped_column(String(12), nullable=False, default="aprovacao")
    politica_dia_nao_util: Mapped[str] = mapped_column(String(10), nullable=False, default="emitir")
    politica_atraso: Mapped[str] = mapped_column(String(10), nullable=False, default="aprovacao")
    producao_autorizada: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    producao_autorizada_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    producao_autorizada_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    enviar_email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Exclusão pelo usuário quando já há notas da programação: some das telas, fica encerrada e o histórico é mantido.
    excluida_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    customer: Mapped[Customer] = relationship(
        primaryjoin="and_(RecurrenceRule.customer_id==Customer.id, RecurrenceRule.tenant_id==Customer.tenant_id)",
        foreign_keys="[RecurrenceRule.tenant_id, RecurrenceRule.customer_id]", viewonly=True, lazy="joined")
    service: Mapped[ServiceProfile] = relationship(
        primaryjoin="and_(RecurrenceRule.service_profile_id==ServiceProfile.id, RecurrenceRule.tenant_id==ServiceProfile.tenant_id)",
        foreign_keys="[RecurrenceRule.tenant_id, RecurrenceRule.service_profile_id]", viewonly=True, lazy="joined")


class RecurrenceAdjustment(Base):
    """Reajuste versionado: valor vigente a partir de uma competência."""
    __tablename__ = "recurrence_adjustments"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "rule_id"], ["recurrence_rules.tenant_id", "recurrence_rules.id"], ondelete="CASCADE"),
        UniqueConstraint("rule_id", "vigente_desde"),
        CheckConstraint("valor > 0", name="ck_adj_valor"),
        CheckConstraint("extract(day from vigente_desde) = 1", name="ck_adj_competencia"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    rule_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    vigente_desde: Mapped[dt.date] = mapped_column(Date, nullable=False)
    valor: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    motivo: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RecurrenceOverride(TimestampMixin, Base):
    """Exceção de UMA competência, sem alterar o contrato."""
    __tablename__ = "recurrence_overrides"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "rule_id"], ["recurrence_rules.tenant_id", "recurrence_rules.id"], ondelete="CASCADE"),
        UniqueConstraint("rule_id", "competencia"),
        CheckConstraint("extract(day from competencia) = 1", name="ck_override_competencia"),
        CheckConstraint("valor IS NULL OR valor > 0", name="ck_override_valor"),
        CheckConstraint("dia IS NULL OR dia BETWEEN 1 AND 31", name="ck_override_dia"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    rule_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    competencia: Mapped[dt.date] = mapped_column(Date, nullable=False)
    pular: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    valor: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    descricao: Mapped[str | None] = mapped_column(String(1000))
    dia: Mapped[int | None] = mapped_column(Integer)
    motivo: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


# --------------------------------------------------------------------------------------
# Emissão
# --------------------------------------------------------------------------------------
class DpsSequence(Base):
    __tablename__ = "dps_sequences"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT"),
        UniqueConstraint("issuer_id", "ambiente", "serie", name="uq_dps_sequence"),
        CheckConstraint(_in("ambiente", AMBIENTES), name="ck_seq_ambiente"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ambiente: Mapped[str] = mapped_column(String(12), nullable=False)
    serie: Mapped[str] = mapped_column(String(5), nullable=False)
    ultimo_numero: Mapped[int] = mapped_column(Numeric(15, 0), nullable=False, default=0)


class EmissionJob(TimestampMixin, Base):
    __tablename__ = "emission_jobs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_jobs_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["tenant_id", "rule_id"], ["recurrence_rules.tenant_id", "recurrence_rules.id"], ondelete="RESTRICT"),
        CheckConstraint(_in("status", JOB_STATUS), name="ck_job_status"),
        CheckConstraint(_in("ambiente", AMBIENTES), name="ck_job_ambiente"),
        CheckConstraint("extract(day from competencia) = 1", name="ck_job_competencia"),
        # Idempotência do agendador: um job por (tenant, emissor, ambiente, recorrência, competência)
        # Job descartado e depois reprogramado pelo usuário (liberado=true) sai do índice, liberando a competência.
        Index("uq_job_recorrente", "tenant_id", "issuer_id", "ambiente", "rule_id", "competencia",
              unique=True, postgresql_where=text("rule_id IS NOT NULL AND NOT liberado")),
        Index("ix_job_fila", "status", "next_attempt_at"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    rule_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    customer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # NFSE: document_id aponta para fiscal_documents; demais modelos: para dfe_documents
    modelo: Mapped[str] = mapped_column(String(5), nullable=False, default="NFSE", server_default="NFSE")
    origem: Mapped[str] = mapped_column(String(12), nullable=False, default="recorrente")  # recorrente|avulsa|lote|painel|pedido
    competencia: Mapped[dt.date] = mapped_column(Date, nullable=False)
    ambiente: Mapped[str] = mapped_column(String(12), nullable=False)
    status: Mapped[str] = mapped_column(String(22), nullable=False)
    status_motivo: Mapped[str | None] = mapped_column(String(600))
    agendado_para: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    atrasado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # True só em job recorrente descartado que o usuário mandou reprogramar (a competência volta a ser gerada)
    liberado: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONType, nullable=False)  # snapshot fiscal imutável
    valor: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    tentativas: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    consultas_incerto: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(80))
    lease_until: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    aprovado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    aprovado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    criado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class FiscalDocument(TimestampMixin, Base):
    __tablename__ = "fiscal_documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_docs_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["tenant_id", "job_id"], ["emission_jobs.tenant_id", "emission_jobs.id"], ondelete="RESTRICT"),
        # Chave única da DPS por emissor/ambiente/série/número
        UniqueConstraint("issuer_id", "ambiente", "serie", "numero_dps", name="uq_dps_numero"),
        # O Id da DPS não diz o ambiente: homologação e produção podem repetir a mesma série e número
        UniqueConstraint("ambiente", "id_dps", name="uq_docs_ambiente_id_dps"),
        # Um documento vivo por job; DPS rejeitadas pela SEFIN ficam como histórico quando o job é reprocessado
        Index("uq_doc_job", "job_id", unique=True, postgresql_where=text("status <> 'rejeitado'")),
        CheckConstraint(_in("ambiente", AMBIENTES), name="ck_doc_ambiente"),
        Index("ix_doc_relatorio", "tenant_id", "issuer_id", "competencia", "status"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    ambiente: Mapped[str] = mapped_column(String(12), nullable=False)
    serie: Mapped[str] = mapped_column(String(5), nullable=False)
    numero_dps: Mapped[int] = mapped_column(Numeric(15, 0), nullable=False)
    id_dps: Mapped[str] = mapped_column(String(60), nullable=False)  # atributo Id do infDPS
    competencia: Mapped[dt.date] = mapped_column(Date, nullable=False)
    valor_servico: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    tomador_nome: Mapped[str | None] = mapped_column(String(200))
    tomador_documento: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(22), nullable=False)  # espelha o job: autorizado/rejeitado/cancelado…
    xml_dps_path: Mapped[str] = mapped_column(String(400), nullable=False)
    xml_dps_sha256: Mapped[str] = mapped_column(String(64), nullable=False)  # hash imutável antes de transmitir
    chave_acesso: Mapped[str | None] = mapped_column(String(60), unique=True)
    numero_nfse: Mapped[str | None] = mapped_column(String(20))
    protocolo: Mapped[str | None] = mapped_column(String(60))
    xml_nfse_path: Mapped[str | None] = mapped_column(String(400))
    danfse_path: Mapped[str | None] = mapped_column(String(400))  # DANFSe v2.0 gerado do XML (NT 008/2026)
    ultima_resposta: Mapped[dict | None] = mapped_column(JSONType)
    transmitido_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    autorizado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    cancelado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class FiscalEvent(TimestampMixin, Base):
    __tablename__ = "fiscal_events"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"], ["fiscal_documents.tenant_id", "fiscal_documents.id"], ondelete="RESTRICT"),
        CheckConstraint("status IN ('pendente','registrado','rejeitado','resultado_incerto')", name="ck_event_status"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    tipo: Mapped[str] = mapped_column(String(30), nullable=False)  # cancelamento
    codigo_evento: Mapped[str | None] = mapped_column(String(10))
    codigo_motivo: Mapped[str | None] = mapped_column(String(4))
    motivo: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pendente")
    xml_pedido_path: Mapped[str | None] = mapped_column(String(400))
    xml_evento_path: Mapped[str | None] = mapped_column(String(400))
    resposta: Mapped[dict | None] = mapped_column(JSONType)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class EmailJob(TimestampMixin, Base):
    __tablename__ = "email_jobs"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"], ["fiscal_documents.tenant_id", "fiscal_documents.id"], ondelete="RESTRICT"),
        CheckConstraint("status IN ('pendente','enviando','enviado','falhou','cancelado')", name="ck_email_status"),
        Index("ix_email_fila", "status", "next_attempt_at"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    destinatarios: Mapped[str] = mapped_column(String(800), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pendente")
    tentativas: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    enviado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    ultimo_erro: Mapped[str | None] = mapped_column(String(500))


class ImportBatch(TimestampMixin, Base):
    __tablename__ = "import_batches"
    __table_args__ = (
        CheckConstraint("status IN ('previa','confirmado','descartado')", name="ck_import_status"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    arquivo_nome: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="previa")
    mapeamento: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    linhas: Mapped[list] = mapped_column(JSONType, nullable=False)
    resumo: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class Holiday(Base):
    """Feriados adicionais (municipais/estaduais). Nacionais são calculados em código."""
    __tablename__ = "holidays"
    __table_args__ = (UniqueConstraint("tenant_id", "data", "municipio_ibge"),)
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    data: Mapped[dt.date] = mapped_column(Date, nullable=False)
    municipio_ibge: Mapped[str | None] = mapped_column(String(7))
    descricao: Mapped[str] = mapped_column(String(120), nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_tenant_data", "tenant_id", "created_at"),)
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    acao: Mapped[str] = mapped_column(String(60), nullable=False)
    entidade: Mapped[str | None] = mapped_column(String(60))
    entidade_id: Mapped[str | None] = mapped_column(String(60))
    detalhes: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    worker_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    papel: Mapped[str] = mapped_column(String(20), nullable=False)
    visto_em: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    info: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)


class SimulatedSefinRecord(Base):
    """Registro do SIMULADOR local da SEFIN (ambiente 'simulado'). Não é documento fiscal."""
    __tablename__ = "sim_sefin_registros"
    id_dps: Mapped[str] = mapped_column(String(60), primary_key=True)
    chave_acesso: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    xml_nfse: Mapped[str] = mapped_column(Text, nullable=False)
    cancelada: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MunicipalTaxCode(Base):
    """Código de tributação municipal (cTribMun) que o município administra sob um cTribNac.

    Fonte: API oficial de Parâmetros Municipais do ADN (GET /parametrizacao/{cMun}/{NN.NN.NN.CCC}/{competencia}/aliquota),
    consultada com o certificado do emissor. "000" = serviço sem desdobro municipal (não vai no cTribMun da DPS).
    """
    __tablename__ = "municipal_tax_codes"
    __table_args__ = (UniqueConstraint("municipio_ibge", "codigo_trib_nacional", "codigo_trib_municipal",
                                       name="uq_municipal_tax_code"),)
    id: Mapped[uuid.UUID] = PK()
    municipio_ibge: Mapped[str] = mapped_column(String(7), nullable=False)
    codigo_trib_nacional: Mapped[str] = mapped_column(String(6), nullable=False)
    codigo_trib_municipal: Mapped[str] = mapped_column(String(3), nullable=False)
    aliquota: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))
    descricao: Mapped[str | None] = mapped_column(String(255))
    consultado_em: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class MunicipalTaxQuery(Base):
    """Registro de que a lista de cTribMun de (município, cTribNac) já foi consultada no ADN."""
    __tablename__ = "municipal_tax_queries"
    __table_args__ = (UniqueConstraint("municipio_ibge", "codigo_trib_nacional", name="uq_municipal_tax_query"),)
    id: Mapped[uuid.UUID] = PK()
    municipio_ibge: Mapped[str] = mapped_column(String(7), nullable=False)
    codigo_trib_nacional: Mapped[str] = mapped_column(String(6), nullable=False)
    ambiente: Mapped[str] = mapped_column(String(20), nullable=False)
    competencia: Mapped[dt.date] = mapped_column(Date, nullable=False)
    consultado_em: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# --------------------------------------------------------------------------------------
# Automação (outro sistema/agente envia cadastros e programações por chave de acesso)
# --------------------------------------------------------------------------------------
class AutomationKey(TimestampMixin, Base):
    __tablename__ = "automation_keys"
    __table_args__ = (CheckConstraint(_in("perfil", ("admin", "fiscal")), name="ck_automation_perfil"),)
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    nome: Mapped[str] = mapped_column(String(80), nullable=False)
    prefixo: Mapped[str] = mapped_column(String(20), nullable=False)        # mostrado na tela (o segredo não fica guardado)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    perfil: Mapped[str] = mapped_column(String(10), nullable=False)          # admin: programações saem autorizadas
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)   # usuário técnico (auditoria)
    criado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    ativa: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    ultimo_uso_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class OAuthClient(Base):
    """Cliente OAuth do conector (cadastro dinâmico, RFC 7591): por exemplo o conector da Central no Claude."""
    __tablename__ = "oauth_clients"
    id: Mapped[uuid.UUID] = PK()
    client_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    nome: Mapped[str | None] = mapped_column(String(200))
    redirect_uris: Mapped[list] = mapped_column(JSONType, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OAuthCode(Base):
    """Código de autorização (uso único, 5 min, PKCE S256)."""
    __tablename__ = "oauth_codes"
    id: Mapped[uuid.UUID] = PK()
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    redirect_uri: Mapped[str] = mapped_column(Text, nullable=False)
    code_challenge: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    usado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class OAuthToken(Base):
    """Acesso do conector: token de 1 h e renovação de 30 dias (só os hashes ficam gravados)."""
    __tablename__ = "oauth_tokens"
    id: Mapped[uuid.UUID] = PK()
    access_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    refresh_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    refresh_expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revogado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ultimo_uso_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class AutomationLog(Base):
    __tablename__ = "automation_logs"
    __table_args__ = (Index("ix_automation_logs_tenant_data", "tenant_id", "created_at"),)
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    key_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("automation_keys.id", ondelete="CASCADE"), nullable=False)
    lote: Mapped[str] = mapped_column(String(36), nullable=False)
    acao: Mapped[str] = mapped_column(String(40), nullable=False)
    referencia: Mapped[str | None] = mapped_column(String(160))
    simulado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    resultado: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    # pendência dada como resolvida na tela (Automação › Saúde da integração)
    resolvido_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    resolvido_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class PainelNota(TimestampMixin, Base):
    """Uma nota do painel de Notas Fiscais (sistema "Lucros, Pro-labore e Notas Fiscais"), espelhada pela revisão
    diária. Nota nova ou removida no painel gera alerta no Painel da Central até alguém marcar como revisada."""
    __tablename__ = "painel_notas"
    __table_args__ = (UniqueConstraint("tenant_id", "origem_id", name="uq_painel_notas_origem"),
                      Index("ix_painel_notas_tenant_cnpj", "tenant_id", "cnpj_emissor"))
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    origem_id: Mapped[str] = mapped_column(String(80), nullable=False)          # id da nota no painel
    cnpj_emissor: Mapped[str] = mapped_column(String(14), nullable=False)
    razao: Mapped[str | None] = mapped_column(String(200))
    grupo: Mapped[str | None] = mapped_column(String(120))
    uf: Mapped[str | None] = mapped_column(String(2))
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)               # servicos, vendas, rurais, maquinas, imoveis
    tomador: Mapped[str | None] = mapped_column(String(300))
    tomador_cnpj: Mapped[str | None] = mapped_column(String(14))
    valor: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    frequencia: Mapped[str | None] = mapped_column(String(40))
    encerrado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    dados: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)  # cidade, regime, descrição...
    incluida_em: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    visto_em: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    alterada_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    removida_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # novidade (inclusão ou remoção) conferida na tela; zera quando a nota muda de situação de novo
    revisada_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    revisada_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


# --------------------------------------------------------------------------------------
# Pedido de nota pelo link (/pedir-nota)
# --------------------------------------------------------------------------------------
class PedidoAcesso(TimestampMixin, Base):
    """Código que a empresa usa no link de pedidos. Cifrado, e não em hash: o administrador precisa vê-lo para reenviar."""
    __tablename__ = "pedido_acessos"
    __table_args__ = (
        UniqueConstraint("tenant_id", "issuer_id", name="uq_pedido_acesso_emissor"),
        ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    codigo_cifrado: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    criado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    ultimo_uso_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class PedidoNota(TimestampMixin, Base):
    """Pedido preenchido no link. Não tem efeito fiscal: a nota só nasce (job_id) quando alguém autoriza na Central."""
    __tablename__ = "pedidos_nota"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT"),
        CheckConstraint(_in("status", ("recebido", "autorizado", "devolvido")), name="ck_pedido_status"),
        CheckConstraint("extract(day from competencia) = 1", name="ck_pedido_competencia"),
        Index("ix_pedidos_fila", "tenant_id", "status", "created_at"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    protocolo: Mapped[int] = mapped_column(Integer, Identity(), unique=True, nullable=False)
    chave_envio: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="recebido", server_default="recebido", nullable=False)
    sem_tomador: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    tomador: Mapped[dict] = mapped_column(JSONType, default=dict, server_default=text("'{}'"), nullable=False)
    service_profile_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    servico_nome: Mapped[str | None] = mapped_column(String(120))   # vazio: a pessoa não achou o serviço na lista
    competencia: Mapped[dt.date] = mapped_column(Date, nullable=False)
    valor: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    descricao: Mapped[str] = mapped_column(String(1000), nullable=False)
    solicitante: Mapped[str] = mapped_column(String(120), nullable=False)
    contato: Mapped[str] = mapped_column(String(160), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64))
    motivo_devolucao: Mapped[str | None] = mapped_column(String(500))
    decidido_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decidido_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("emission_jobs.id"))


# % aproximado dos tributos do Simples (pTotTribSN): ME/EPP sem o percentual recebe o da atividade ao ser gravado
from sqlalchemy import event as _event  # noqa: E402


@_event.listens_for(Issuer, "before_insert")
@_event.listens_for(Issuer, "before_update")
def _p_tot_trib_sn_pela_atividade(mapper, connection, alvo):  # noqa: ARG001
    if alvo.op_simples_nacional == "3" and alvo.p_tot_trib_sn is None:
        from .services.tributos_aproximados import percentual_simples
        alvo.p_tot_trib_sn = percentual_simples(alvo.cnae)

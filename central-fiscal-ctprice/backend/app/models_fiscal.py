"""Modelo de dados da Central Fiscal (além do núcleo NFS-e em models.py).

Núcleo comum: capacidades por modelo/UF, versões de esquema, habilitação individual por
emissor/modelo/ambiente, configurações globais (pausa geral).
Cadastros: produtos, transportadores, veículos, regras tributárias versionadas.
DF-e (NF-e 55 / NFC-e 65): documentos, itens, referências, pagamentos, numeração,
tentativas de transmissão, eventos, inutilizações, documentos recebidos (compras) e cursor
de distribuição.
"""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import (
    Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, LargeBinary,
    Numeric, String, Text, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import AMBIENTES, JSONType, PK, TimestampMixin, _in

# Estados dos documentos DF-e: os mesmos do núcleo + específicos
DFE_STATUS = (
    "rascunho", "aguardando_aprovacao", "pendente", "transmitindo", "aguardando_retorno", "resultado_incerto",
    "contingencia_offline", "autorizado", "rejeitado", "denegado", "bloqueado", "cancelado", "descartado",
    "encerrado",  # MDF-e encerrado por evento 110112
)
MODELOS_DFE = ("55", "65", "57", "67", "58")


def _fk_issuer():
    return ForeignKeyConstraint(["tenant_id", "issuer_id"], ["issuers.tenant_id", "issuers.id"], ondelete="RESTRICT")


# ======================================================================== núcleo comum
class FiscalCapability(TimestampMixin, Base):
    """Matriz de capacidades: uma linha por modelo/UF. Global (não pertence a empresa)."""
    __tablename__ = "capabilities"
    id: Mapped[uuid.UUID] = PK()
    modelo: Mapped[str] = mapped_column(String(12), nullable=False)
    nome: Mapped[str] = mapped_column(String(80), nullable=False)
    uf: Mapped[str] = mapped_column(String(2), nullable=False)        # 'BR' = nacional
    versao_leiaute: Mapped[str | None] = mapped_column(String(20))
    adaptador: Mapped[str | None] = mapped_column(String(60))
    operacoes: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    recorrencia_permitida: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    contingencia_permitida: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    testes_locais: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    homologacao_comprovada: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    homologacao_evidencia: Mapped[str | None] = mapped_column(Text)
    homologacao_registrada_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    homologacao_registrada_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    producao_habilitada: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    producao_habilitada_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    producao_habilitada_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    fonte: Mapped[str | None] = mapped_column(Text)
    pendencia: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("modelo", "uf", name="uq_capability"),
        CheckConstraint("NOT producao_habilitada OR homologacao_comprovada", name="ck_cap_producao_exige_homologacao"),
    )


class SchemaVersion(Base):
    __tablename__ = "schema_versions"
    __table_args__ = (UniqueConstraint("modelo", "arquivo", "sha256"),)
    id: Mapped[uuid.UUID] = PK()
    modelo: Mapped[str] = mapped_column(String(12), nullable=False)
    versao: Mapped[str] = mapped_column(String(30), nullable=False)
    arquivo: Mapped[str] = mapped_column(String(200), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    fonte: Mapped[str | None] = mapped_column(String(400))
    data_publicacao: Mapped[dt.date | None] = mapped_column(Date)
    registrado_em: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    registrado_por: Mapped[str | None] = mapped_column(String(120))


class IssuerEnablement(TimestampMixin, Base):
    """Habilitação individual e auditada de um emissor para um modelo/ambiente."""
    __tablename__ = "issuer_enablements"
    __table_args__ = (
        _fk_issuer(),
        UniqueConstraint("issuer_id", "modelo", "ambiente", name="uq_enablement"),
        CheckConstraint(_in("ambiente", AMBIENTES), name="ck_enab_ambiente"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    modelo: Mapped[str] = mapped_column(String(12), nullable=False)
    ambiente: Mapped[str] = mapped_column(String(12), nullable=False)
    serie: Mapped[str] = mapped_column(String(3), nullable=False, default="1")
    credenciamento_confirmado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    autorizado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    autorizado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    autorizado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    contingencia_autorizada: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    csc_id: Mapped[str | None] = mapped_column(String(6))          # NFC-e: identificador do CSC
    csc_enc: Mapped[bytes | None] = mapped_column(LargeBinary)     # NFC-e: CSC criptografado
    qrcode_versao: Mapped[str] = mapped_column(String(3), nullable=False, default="2")
    observacao: Mapped[str | None] = mapped_column(String(500))


class SystemSetting(Base):
    __tablename__ = "system_settings"
    chave: Mapped[str] = mapped_column(String(60), primary_key=True)
    valor: Mapped[dict] = mapped_column(JSONType, nullable=False)
    atualizado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    atualizado_em: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ======================================================================== cadastros
class Product(TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_products_tenant_id"),
        UniqueConstraint("tenant_id", "issuer_id", "codigo", name="uq_product_codigo"),
        _fk_issuer(),
        CheckConstraint("ncm ~ '^[0-9]{8}$'", name="ck_product_ncm"),
        CheckConstraint("cest IS NULL OR cest ~ '^[0-9]{7}$'", name="ck_product_cest"),
        CheckConstraint("origem ~ '^[0-8]$'", name="ck_product_origem"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    codigo: Mapped[str] = mapped_column(String(60), nullable=False)
    descricao: Mapped[str] = mapped_column(String(120), nullable=False)
    ncm: Mapped[str] = mapped_column(String(8), nullable=False)
    cest: Mapped[str | None] = mapped_column(String(7))
    gtin: Mapped[str | None] = mapped_column(String(14))  # vazio = "SEM GTIN"
    unidade: Mapped[str] = mapped_column(String(6), nullable=False)
    origem: Mapped[str] = mapped_column(String(1), nullable=False, default="0")
    valor_unitario: Mapped[Decimal | None] = mapped_column(Numeric(21, 10))
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Carrier(TimestampMixin, Base):
    __tablename__ = "carriers"
    __table_args__ = (UniqueConstraint("tenant_id", "documento", name="uq_carrier_doc"),)
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    documento: Mapped[str] = mapped_column(String(14), nullable=False)
    razao_social: Mapped[str] = mapped_column(String(120), nullable=False)
    inscricao_estadual: Mapped[str | None] = mapped_column(String(14))
    endereco: Mapped[str | None] = mapped_column(String(160))
    municipio_nome: Mapped[str | None] = mapped_column(String(60))
    uf: Mapped[str | None] = mapped_column(String(2))
    rntrc: Mapped[str | None] = mapped_column(String(8))


class Vehicle(TimestampMixin, Base):
    __tablename__ = "vehicles"
    __table_args__ = (UniqueConstraint("tenant_id", "placa", name="uq_vehicle_placa"),)
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    placa: Mapped[str] = mapped_column(String(7), nullable=False)
    uf: Mapped[str] = mapped_column(String(2), nullable=False)
    rntrc: Mapped[str | None] = mapped_column(String(8))
    tara_kg: Mapped[int | None] = mapped_column(Integer)
    capacidade_kg: Mapped[int | None] = mapped_column(Integer)
    carrier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("carriers.id"))


class TaxRule(TimestampMixin, Base):
    """Regra tributária. Campos nulos = curinga. operacao e uf_origem são obrigatórios
    (a regra nunca é escolhida pelo NCM isoladamente)."""
    __tablename__ = "tax_rules"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_taxrule_tenant_id"),
        CheckConstraint("cfop ~ '^[1-7][0-9]{3}$'", name="ck_rule_cfop"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    nome: Mapped[str] = mapped_column(String(120), nullable=False)
    modelo: Mapped[str] = mapped_column(String(3), nullable=False)
    operacao: Mapped[str] = mapped_column(String(30), nullable=False)   # venda, devolucao, transferencia, remessa…
    cfop: Mapped[str] = mapped_column(String(4), nullable=False)
    uf_origem: Mapped[str] = mapped_column(String(2), nullable=False)
    uf_destino: Mapped[str | None] = mapped_column(String(2))
    crt: Mapped[str | None] = mapped_column(String(1))
    ind_ie_dest: Mapped[str | None] = mapped_column(String(1))
    finalidade: Mapped[str | None] = mapped_column(String(1))
    ncm_prefixo: Mapped[str | None] = mapped_column(String(8))
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    ativa: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class TaxRuleVersion(Base):
    __tablename__ = "tax_rule_versions"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "rule_id"], ["tax_rules.tenant_id", "tax_rules.id"], ondelete="CASCADE"),
        UniqueConstraint("rule_id", "versao"),
        CheckConstraint("vigencia_fim IS NULL OR vigencia_fim >= vigencia_inicio", name="ck_taxver_vigencia"),
        CheckConstraint("status IN ('rascunho','aprovada','revogada')", name="ck_taxver_status"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    rule_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    versao: Mapped[int] = mapped_column(Integer, nullable=False)
    vigencia_inicio: Mapped[dt.date] = mapped_column(Date, nullable=False)
    vigencia_fim: Mapped[dt.date | None] = mapped_column(Date)
    parametros: Mapped[dict] = mapped_column(JSONType, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="rascunho")
    fundamento: Mapped[str | None] = mapped_column(String(500))   # base legal informada pelo responsável
    criado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    aprovado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    aprovado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ======================================================================== DF-e (NF-e / NFC-e)
class NumberingSequence(Base):
    __tablename__ = "numbering_sequences"
    __table_args__ = (
        _fk_issuer(),
        UniqueConstraint("issuer_id", "modelo", "ambiente", "serie", name="uq_numbering"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    modelo: Mapped[str] = mapped_column(String(3), nullable=False)
    ambiente: Mapped[str] = mapped_column(String(12), nullable=False)
    serie: Mapped[str] = mapped_column(String(3), nullable=False)
    ultimo_numero: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class DfeDocument(TimestampMixin, Base):
    __tablename__ = "dfe_documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_dfe_tenant_id"),
        _fk_issuer(),
        # duplicidade de nota: impossível repetir número no mesmo emissor/modelo/ambiente/série
        UniqueConstraint("issuer_id", "modelo", "ambiente", "serie", "numero", name="uq_dfe_numero"),
        UniqueConstraint("chave", name="uq_dfe_chave"),
        CheckConstraint(_in("status", DFE_STATUS), name="ck_dfe_status"),
        CheckConstraint(_in("ambiente", AMBIENTES), name="ck_dfe_ambiente"),
        CheckConstraint(_in("modelo", MODELOS_DFE), name="ck_dfe_modelo"),
        Index("ix_dfe_fila", "status", "next_attempt_at"),
        Index("ix_dfe_relatorio", "tenant_id", "issuer_id", "modelo", "status"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    modelo: Mapped[str] = mapped_column(String(3), nullable=False)
    ambiente: Mapped[str] = mapped_column(String(12), nullable=False)
    serie: Mapped[str] = mapped_column(String(3), nullable=False)
    numero: Mapped[int | None] = mapped_column(Integer)
    chave: Mapped[str | None] = mapped_column(String(44))
    cnf: Mapped[str | None] = mapped_column(String(8))
    tp_emis: Mapped[str] = mapped_column(String(1), nullable=False, default="1")
    status: Mapped[str] = mapped_column(String(22), nullable=False, default="rascunho")
    status_motivo: Mapped[str | None] = mapped_column(String(800))
    operacao: Mapped[str] = mapped_column(String(30), nullable=False, default="venda")
    natureza_operacao: Mapped[str] = mapped_column(String(60), nullable=False)
    finalidade: Mapped[str] = mapped_column(String(1), nullable=False, default="1")   # finNFe
    tipo_nf: Mapped[str] = mapped_column(String(1), nullable=False, default="1")      # tpNF 0 entrada / 1 saída
    ind_final: Mapped[str] = mapped_column(String(1), nullable=False, default="0")
    ind_pres: Mapped[str] = mapped_column(String(1), nullable=False, default="1")
    destinatario: Mapped[dict | None] = mapped_column(JSONType)   # snapshot
    emitente: Mapped[dict] = mapped_column(JSONType, nullable=False)  # snapshot
    totais: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    # CT-e / CT-e OS / MDF-e: dados do documento de transporte (app/fiscal/transporte/xml.py)
    dados_transporte: Mapped[dict | None] = mapped_column(JSONType)
    encerrado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    valor_total: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    info_adicional: Mapped[str | None] = mapped_column(String(2000))
    revisao_fiscal_exigida: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    revisado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    revisado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    aprovado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    aprovado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    criado_por: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    dh_emi: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    dh_cont: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    x_just_cont: Mapped[str | None] = mapped_column(String(256))
    xml_path: Mapped[str | None] = mapped_column(String(400))
    xml_sha256: Mapped[str | None] = mapped_column(String(64))
    xml_proc_path: Mapped[str | None] = mapped_column(String(400))
    qr_code: Mapped[str | None] = mapped_column(String(800))
    url_chave: Mapped[str | None] = mapped_column(String(200))
    recibo: Mapped[str | None] = mapped_column(String(20))
    protocolo: Mapped[str | None] = mapped_column(String(20))
    cstat: Mapped[str | None] = mapped_column(String(4))
    xmotivo: Mapped[str | None] = mapped_column(String(400))
    transmitido_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    autorizado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    cancelado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    tentativas: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    consultas: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(80))
    lease_until: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentItem(Base):
    __tablename__ = "document_items"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"], ["dfe_documents.tenant_id", "dfe_documents.id"], ondelete="CASCADE"),
        UniqueConstraint("document_id", "n_item"),
        CheckConstraint("quantidade > 0", name="ck_item_qtd"),
        CheckConstraint("valor_unitario >= 0", name="ck_item_vun"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    n_item: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    codigo: Mapped[str] = mapped_column(String(60), nullable=False)
    descricao: Mapped[str] = mapped_column(String(120), nullable=False)
    ncm: Mapped[str] = mapped_column(String(8), nullable=False)
    cest: Mapped[str | None] = mapped_column(String(7))
    gtin: Mapped[str | None] = mapped_column(String(14))
    origem: Mapped[str] = mapped_column(String(1), nullable=False, default="0")
    cfop: Mapped[str | None] = mapped_column(String(4))
    unidade: Mapped[str] = mapped_column(String(6), nullable=False)
    quantidade: Mapped[Decimal] = mapped_column(Numeric(15, 4), nullable=False)
    valor_unitario: Mapped[Decimal] = mapped_column(Numeric(21, 10), nullable=False)
    valor_bruto: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    desconto: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    tributos: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    trilha: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    regra_versao_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    origem_item_recebido_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class DocumentReference(Base):
    __tablename__ = "document_references"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"], ["dfe_documents.tenant_id", "dfe_documents.id"], ondelete="CASCADE"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    tipo: Mapped[str] = mapped_column(String(10), nullable=False, default="refNFe")
    chave: Mapped[str] = mapped_column(String(44), nullable=False)
    received_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"], ["dfe_documents.tenant_id", "dfe_documents.id"], ondelete="CASCADE"),
        CheckConstraint("valor >= 0", name="ck_pay_valor"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    meio: Mapped[str] = mapped_column(String(2), nullable=False)   # tPag
    valor: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    descricao: Mapped[str | None] = mapped_column(String(60))      # xPag (quando tPag=99)


class TransmissionAttempt(Base):
    """Registro imutável (append-only) de cada chamada ao autorizador."""
    __tablename__ = "transmission_attempts"
    __table_args__ = (Index("ix_tx_doc", "document_id"),)
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    modelo: Mapped[str] = mapped_column(String(12), nullable=False)
    ambiente: Mapped[str] = mapped_column(String(12), nullable=False)
    operacao: Mapped[str] = mapped_column(String(30), nullable=False)
    resultado: Mapped[str] = mapped_column(String(20), nullable=False)
    cstat: Mapped[str | None] = mapped_column(String(4))
    xmotivo: Mapped[str | None] = mapped_column(String(400))
    iniciado_em: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finalizado_em: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DfeEvent(TimestampMixin, Base):
    __tablename__ = "dfe_events"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"], ["dfe_documents.tenant_id", "dfe_documents.id"], ondelete="RESTRICT"),
        # evento recusado não ocupa a sequência: o pedido corrigido usa o mesmo número
        Index("uq_dfe_evento", "document_id", "tipo_evento", "n_seq", unique=True,
              postgresql_where=text("status <> 'rejeitado'")),
        CheckConstraint("status IN ('pendente','registrado','rejeitado','resultado_incerto')", name="ck_dfe_ev_status"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    tipo_evento: Mapped[str] = mapped_column(String(6), nullable=False)
    n_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    dados: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pendente")
    protocolo: Mapped[str | None] = mapped_column(String(20))
    cstat: Mapped[str | None] = mapped_column(String(4))
    xmotivo: Mapped[str | None] = mapped_column(String(400))
    xml_path: Mapped[str | None] = mapped_column(String(400))
    xml_ret_path: Mapped[str | None] = mapped_column(String(400))
    envios: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")  # vezes transmitido
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class Inutilizacao(TimestampMixin, Base):
    __tablename__ = "inutilizacoes"
    __table_args__ = (
        _fk_issuer(),
        CheckConstraint("numero_inicial > 0 AND numero_final >= numero_inicial", name="ck_inut_faixa"),
        CheckConstraint("status IN ('pendente','registrado','rejeitado','resultado_incerto')", name="ck_inut_status"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    modelo: Mapped[str] = mapped_column(String(3), nullable=False)
    ambiente: Mapped[str] = mapped_column(String(12), nullable=False)
    serie: Mapped[str] = mapped_column(String(3), nullable=False)
    numero_inicial: Mapped[int] = mapped_column(Integer, nullable=False)
    numero_final: Mapped[int] = mapped_column(Integer, nullable=False)
    justificativa: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pendente")
    protocolo: Mapped[str | None] = mapped_column(String(20))
    cstat: Mapped[str | None] = mapped_column(String(4))
    xmotivo: Mapped[str | None] = mapped_column(String(400))
    xml_path: Mapped[str | None] = mapped_column(String(400))
    envios: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")  # vezes transmitido
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class ReceivedDocument(TimestampMixin, Base):
    """XML autorizado de terceiros (compras) importado ou obtido por distribuição."""
    __tablename__ = "received_documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_recv_tenant_id"),
        _fk_issuer(),
        UniqueConstraint("issuer_id", "chave", name="uq_recv_chave"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    chave: Mapped[str] = mapped_column(String(44), nullable=False)
    modelo: Mapped[str] = mapped_column(String(3), nullable=False)
    origem: Mapped[str] = mapped_column(String(12), nullable=False)   # importacao | distribuicao
    tipo: Mapped[str] = mapped_column(String(12), nullable=False, default="completo")  # completo | resumo
    emitente_documento: Mapped[str] = mapped_column(String(14), nullable=False)
    emitente_nome: Mapped[str] = mapped_column(String(120), nullable=False)
    emitente: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    dh_emi: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    valor_total: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    protocolo: Mapped[str | None] = mapped_column(String(20))
    nsu: Mapped[str | None] = mapped_column(String(15))
    xml_path: Mapped[str | None] = mapped_column(String(400))
    xml_sha256: Mapped[str | None] = mapped_column(String(64))
    validacao: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)


class ReceivedItem(Base):
    __tablename__ = "received_items"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "received_document_id"], ["received_documents.tenant_id", "received_documents.id"],
                             ondelete="CASCADE"),
        UniqueConstraint("received_document_id", "n_item"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    received_document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    n_item: Mapped[int] = mapped_column(Integer, nullable=False)
    codigo: Mapped[str] = mapped_column(String(60), nullable=False)
    descricao: Mapped[str] = mapped_column(String(120), nullable=False)
    ncm: Mapped[str] = mapped_column(String(8), nullable=False)
    cest: Mapped[str | None] = mapped_column(String(7))
    cfop: Mapped[str] = mapped_column(String(4), nullable=False)
    unidade: Mapped[str] = mapped_column(String(6), nullable=False)
    quantidade: Mapped[Decimal] = mapped_column(Numeric(15, 4), nullable=False)
    valor_unitario: Mapped[Decimal] = mapped_column(Numeric(21, 10), nullable=False)
    valor_bruto: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    desconto: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    origem: Mapped[str] = mapped_column(String(1), nullable=False, default="0")
    impostos: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)


class Manifestacao(TimestampMixin, Base):
    """Manifestação do destinatário (NT 2012.002 / MOC 7.0): eventos 210200 Confirmação, 210210 Ciência,
    210220 Desconhecimento e 210240 Operação não Realizada, enviados ao Ambiente Nacional (cOrgao 91)."""
    __tablename__ = "manifestacoes"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "received_document_id"], ["received_documents.tenant_id", "received_documents.id"],
                             ondelete="RESTRICT"),
        CheckConstraint("tipo_evento IN ('210200','210210','210220','210240')", name="ck_manif_tipo"),
        CheckConstraint("status IN ('pendente','registrado','rejeitado','resultado_incerto')", name="ck_manif_status"),
        Index("ix_manif_status", "status"),
    )
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    received_document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    tipo_evento: Mapped[str] = mapped_column(String(6), nullable=False)
    justificativa: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pendente")
    protocolo: Mapped[str | None] = mapped_column(String(20))
    cstat: Mapped[str | None] = mapped_column(String(4))
    xmotivo: Mapped[str | None] = mapped_column(String(400))
    xml_path: Mapped[str | None] = mapped_column(String(400))
    xml_ret_path: Mapped[str | None] = mapped_column(String(400))
    envios: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")  # vezes transmitido
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class DistributionCursor(Base):
    __tablename__ = "distribution_cursors"
    __table_args__ = (_fk_issuer(), UniqueConstraint("issuer_id", "ambiente", name="uq_dist_cursor"))
    id: Mapped[uuid.UUID] = PK()
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ambiente: Mapped[str] = mapped_column(String(12), nullable=False)
    ult_nsu: Mapped[str] = mapped_column(String(15), nullable=False, default="0")
    max_nsu: Mapped[str | None] = mapped_column(String(15))
    proxima_consulta: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    atualizado_em: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class SimSefazRecord(Base):
    """Base do SIMULADOR SEFAZ (ambiente 'simulado'). Não é documento fiscal."""
    __tablename__ = "sim_sefaz_registros"
    chave: Mapped[str] = mapped_column(String(44), primary_key=True)
    protocolo: Mapped[str] = mapped_column(String(20), nullable=False)
    situacao: Mapped[str] = mapped_column(String(12), nullable=False, default="autorizada")
    recibo: Mapped[str | None] = mapped_column(String(20))
    processado: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    xml: Mapped[str] = mapped_column(Text, nullable=False)
    dest_documento: Mapped[str | None] = mapped_column(String(14))
    nsu: Mapped[int | None] = mapped_column(Integer)
    eventos: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SimSefazInut(Base):
    __tablename__ = "sim_sefaz_inutilizacoes"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    protocolo: Mapped[str] = mapped_column(String(20), nullable=False)

"""Infra de testes: PostgreSQL real (constraints, locks e ON CONFLICT precisam do Postgres).

Defina TEST_DATABASE_URL (padrão: postgresql+psycopg://postgres@localhost:5432/ctprice_test).
O banco é recriado via Alembic (testa a migração) e truncado entre os testes.
Nenhum teste acessa a rede: o ambiente é 'simulado'. Testes externos são opt-in (test_externo_*.py).
"""
from __future__ import annotations

import datetime as dt
import os
import tempfile
import uuid
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet

TEST_DB = os.getenv("TEST_DATABASE_URL", "postgresql+psycopg://postgres@localhost:5432/ctprice_central_test")
os.environ["DATABASE_URL"] = TEST_DB
os.environ["MASTER_KEY"] = Fernet.generate_key().decode()
os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="ctprice-storage-")
os.environ["XSD_DIR"] = tempfile.mkdtemp(prefix="ctprice-xsd-")  # vazio: XSD ausente por padrão
os.environ["COOKIE_SECURE"] = "false"
os.environ["APP_ENV"] = "desenvolvimento"
os.environ["NFSE_HOMOLOGACAO_HABILITADA"] = "false"
os.environ["NFSE_PRODUCAO_HABILITADA"] = "false"
os.environ["MODULOS_DFE_HABILITADOS"] = "true"  # suíte cobre também o código guardado de NF-e/CT-e/MDF-e

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal, reset_engine  # noqa: E402
from app.models import (  # noqa: E402
    Customer, Issuer, Membership, RecurrenceRule, ServiceProfile, Tenant, User,
)
from app.security import hash_password  # noqa: E402

TZ = "America/Campo_Grande"


@pytest.fixture(scope="session", autouse=True)
def _schema():
    get_settings.cache_clear()
    eng = reset_engine(TEST_DB)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
def _limpar():
    from app.deps import _hits
    _hits.clear()
    yield
    from app.db import get_engine
    with get_engine().begin() as c:
        tabelas = c.execute(text("select tablename from pg_tables where schemaname='public' and tablename<>'alembic_version'")).scalars().all()
        c.execute(text("TRUNCATE " + ", ".join(tabelas) + " CASCADE"))


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


def local(y, m, d, h=12, mi=0) -> dt.datetime:
    from zoneinfo import ZoneInfo
    return dt.datetime(y, m, d, h, mi, tzinfo=ZoneInfo(TZ)).astimezone(dt.timezone.utc)


@pytest.fixture
def cenario(db):
    """Uma empresa com emissor, tomador, serviço e regra (simulado)."""
    return criar_cenario(db, "Empresa A", "11222333000181")


def criar_cenario(db, nome: str, cnpj: str, **regra) -> dict:
    t = Tenant(nome=nome)
    db.add(t)
    db.flush()
    i = Issuer(tenant_id=t.id, cnpj=cnpj, razao_social=f"{nome} LTDA", municipio_ibge="5002704", uf="MS",
               op_simples_nacional="3", reg_ap_trib_sn="1", reg_especial_trib="0", ambiente="simulado", serie_dps="900",
               p_tot_trib_sn=Decimal("6.00"))
    db.add(i)
    db.flush()
    c = Customer(tenant_id=t.id, issuer_id=i.id, external_id="C1", tipo_documento="CPF", documento="01234567890",
                 razao_social="TOMADOR TESTE", email="tomador@exemplo.com.br", cep="79002000", logradouro="Rua A",
                 numero="1", bairro="Centro", municipio_ibge="5002704", uf="MS")
    s = ServiceProfile(tenant_id=t.id, issuer_id=i.id, nome="Honorários", descricao="Honorarios contabeis",
                       codigo_trib_nacional="171901", aliquota_iss=Decimal("2.00"), retencoes={}, deducoes={}, ibs_cbs={})
    db.add_all([c, s])
    db.flush()
    params = dict(valor=Decimal("1500.00"), dia=10, hora=dt.time(8, 0), competencia_ref="atual",
                  data_inicio=dt.date(2026, 1, 1), modo="automatico")
    params.update(regra)
    r = RecurrenceRule(tenant_id=t.id, issuer_id=i.id, customer_id=c.id, service_profile_id=s.id,
                       external_id="R1", **params)
    db.add(r)
    db.commit()
    # created_at no passado para que ocorrências antigas não sejam marcadas como atrasadas por criação recente
    db.execute(text("update recurrence_rules set created_at = '2025-01-01' where id = :i"), {"i": r.id})
    db.commit()
    db.refresh(r)
    return {"tenant": t, "issuer": i, "customer": c, "service": s, "rule": r}


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def criar_usuario(db, tenant_id, email="admin@teste.com", role="admin", senha="SenhaForte#2026") -> User:
    u = User(email=email, nome="Usuário Teste", password_hash=hash_password(senha))
    db.add(u)
    db.flush()
    db.add(Membership(tenant_id=tenant_id, user_id=u.id, role=role))
    db.commit()
    return u


def login(client, email="admin@teste.com", senha="SenhaForte#2026", tenant_id: uuid.UUID | None = None) -> dict:
    r = client.post("/api/auth/login", json={"email": email, "senha": senha})
    assert r.status_code == 200, r.text
    h = {"X-CSRF-Token": r.json()["csrf"]}
    if tenant_id:
        h["X-Tenant-Id"] = str(tenant_id)
    return h

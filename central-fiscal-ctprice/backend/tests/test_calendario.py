"""Regras de calendário: dia 31 em fevereiro, bissexto, competência anterior em janeiro, feriados."""
import datetime as dt
from decimal import Decimal

from app.services.scheduling import (
    competencia_de, data_competencia_dps, data_emissao, feriados_nacionais, ocorrencia_no_mes, pascoa, valor_vigente,
)

TZ = "America/Campo_Grande"


def test_dia_31_em_fevereiro_usa_ultimo_dia():
    assert data_emissao(2027, 2, 31) == dt.date(2027, 2, 28)
    assert data_emissao(2027, 4, 31) == dt.date(2027, 4, 30)
    assert data_emissao(2027, 1, 31) == dt.date(2027, 1, 31)


def test_ano_bissexto():
    assert data_emissao(2028, 2, 31) == dt.date(2028, 2, 29)
    assert data_emissao(2028, 2, 29) == dt.date(2028, 2, 29)
    assert data_emissao(2027, 2, 29) == dt.date(2027, 2, 28)
    assert data_emissao(2100, 2, 29) == dt.date(2100, 2, 28)  # 2100 não é bissexto


def test_competencia_anterior_em_janeiro_vai_para_dezembro_do_ano_anterior():
    assert competencia_de(2027, 1, "anterior") == dt.date(2026, 12, 1)
    assert competencia_de(2027, 1, "atual") == dt.date(2027, 1, 1)
    oc = ocorrencia_no_mes(ano=2027, mes=1, dia=5, hora=dt.time(8), competencia_ref="anterior", politica="emitir",
                           tz=TZ, valor_base=Decimal("100.00"))
    assert oc.competencia == dt.date(2026, 12, 1)
    assert data_competencia_dps(oc.data, oc.competencia) == dt.date(2026, 12, 31)


def test_padrao_emite_em_fim_de_semana_e_feriado():
    # 25/12/2027 é sábado e feriado: política padrão 'emitir' mantém a data
    assert data_emissao(2027, 12, 25) == dt.date(2027, 12, 25)


def test_politicas_alternativas_explicitas():
    # 25/12/2027 (sáb, feriado) → antecipar: sexta 24/12; postergar: segunda 27/12
    assert data_emissao(2027, 12, 25, "antecipar") == dt.date(2027, 12, 24)
    assert data_emissao(2027, 12, 25, "postergar") == dt.date(2027, 12, 27)
    # feriado municipal cadastrado
    extras = {dt.date(2027, 8, 26)}
    assert data_emissao(2027, 8, 26, "postergar", extras) == dt.date(2027, 8, 27)


def test_feriados_moveis():
    assert pascoa(2027) == dt.date(2027, 3, 28)
    assert dt.date(2027, 3, 26) in feriados_nacionais(2027)  # Sexta-feira Santa
    assert dt.date(2027, 11, 20) in feriados_nacionais(2027)  # Consciência Negra (Lei 14.759/2023)


def test_horario_local_convertido_para_utc():
    oc = ocorrencia_no_mes(ano=2027, mes=3, dia=10, hora=dt.time(8), competencia_ref="atual", politica="emitir",
                           tz=TZ, valor_base=Decimal("1"))
    assert oc.quando_utc.hour == 12 and oc.quando_utc.tzinfo == dt.timezone.utc  # UTC-4


def test_reajuste_versionado_por_competencia():
    rj = [(dt.date(2027, 3, 1), Decimal("1650.00")), (dt.date(2028, 1, 1), Decimal("1800.00"))]
    assert valor_vigente(Decimal("1500.00"), rj, dt.date(2027, 2, 1)) == Decimal("1500.00")
    assert valor_vigente(Decimal("1500.00"), rj, dt.date(2027, 3, 1)) == Decimal("1650.00")
    assert valor_vigente(Decimal("1500.00"), rj, dt.date(2028, 6, 1)) == Decimal("1800.00")


def test_vigencia_inicio_e_fim():
    kw = dict(dia=10, hora=dt.time(8), competencia_ref="atual", politica="emitir", tz=TZ, valor_base=Decimal("1"))
    assert ocorrencia_no_mes(ano=2027, mes=1, data_inicio=dt.date(2027, 1, 15), **kw) is None
    assert ocorrencia_no_mes(ano=2027, mes=5, data_fim=dt.date(2027, 5, 9), **kw) is None
    assert ocorrencia_no_mes(ano=2027, mes=5, data_fim=dt.date(2027, 5, 10), **kw) is not None

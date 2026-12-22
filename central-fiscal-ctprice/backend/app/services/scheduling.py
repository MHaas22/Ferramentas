"""Regras de calendário das recorrências (funções puras, testáveis sem banco)."""
from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo


def ultimo_dia(ano: int, mes: int) -> int:
    return calendar.monthrange(ano, mes)[1]


def primeiro_dia(d: dt.date) -> dt.date:
    return d.replace(day=1)


def mes_anterior(ano: int, mes: int) -> tuple[int, int]:
    return (ano - 1, 12) if mes == 1 else (ano, mes - 1)


def somar_meses(d: dt.date, n: int) -> dt.date:
    m = d.month - 1 + n
    return dt.date(d.year + m // 12, m % 12 + 1, 1)


def pascoa(ano: int) -> dt.date:
    """Algoritmo de Meeus/Jones/Butcher."""
    a = ano % 19
    b, c = divmod(ano, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return dt.date(ano, mes, dia)


def feriados_nacionais(ano: int) -> set[dt.date]:
    """Feriados nacionais (Lei 662/1949, 6.802/1980, 14.759/2023) + Sexta-feira Santa.

    Carnaval e Corpus Christi são pontos facultativos nacionais: cadastre-os na tabela
    de feriados se o escritório quiser tratá-los como dia não útil.
    """
    fixos = [(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (11, 20), (12, 25)]
    s = {dt.date(ano, m, d) for m, d in fixos}
    s.add(pascoa(ano) - dt.timedelta(days=2))
    return s


def dia_util(d: dt.date, extras: set[dt.date] | None = None) -> bool:
    if d.weekday() >= 5:
        return False
    if d in feriados_nacionais(d.year):
        return False
    return not (extras and d in extras)


def data_emissao(ano: int, mes: int, dia: int, politica: str = "emitir",
                 extras: set[dt.date] | None = None) -> dt.date:
    """Data de emissão no mês de referência.

    Dia inexistente (ex.: 31 em fevereiro) → último dia do mês.
    politica 'emitir' (padrão): emite mesmo em fim de semana/feriado.
    'antecipar': dia útil anterior, sem sair do mês (se não houver, o primeiro dia útil do mês: a nota não pode
    sair antes de a competência começar). 'postergar': próximo dia útil, mesmo que caia no mês seguinte.
    """
    d = dt.date(ano, mes, min(dia, ultimo_dia(ano, mes)))
    if politica == "emitir":
        return d
    if politica == "antecipar":
        antes = d
        while antes.month == mes:
            if dia_util(antes, extras):
                return antes
            antes -= dt.timedelta(days=1)
    for _ in range(15):
        if dia_util(d, extras):
            return d
        d += dt.timedelta(days=1)
    return d


def competencia_de(ano: int, mes: int, ref: str) -> dt.date:
    if ref == "anterior":
        ano, mes = mes_anterior(ano, mes)
    return dt.date(ano, mes, 1)


def data_competencia_dps(emissao: dt.date, competencia: dt.date) -> dt.date:
    """Valor do campo dCompet: a própria data de emissão quando a competência é o mês
    corrente; o último dia do mês quando é competência anterior."""
    if (emissao.year, emissao.month) == (competencia.year, competencia.month):
        return emissao
    return competencia.replace(day=ultimo_dia(competencia.year, competencia.month))


@dataclass
class Ocorrencia:
    mes_referencia: dt.date      # mês em que a emissão acontece (dia 1)
    competencia: dt.date         # competência fiscal (dia 1)
    data: dt.date                # data local de emissão
    quando_utc: dt.datetime      # instante agendado em UTC
    quando_local: dt.datetime
    valor: Decimal
    descricao_extra: str | None
    pulada: bool = False


def valor_vigente(valor_base: Decimal, reajustes: list[tuple[dt.date, Decimal]], competencia: dt.date) -> Decimal:
    """Reajustes versionados: vale o último cujo início <= competência."""
    v = valor_base
    for desde, valor in sorted(reajustes):
        if desde <= competencia:
            v = valor
    return v


def ocorrencia_no_mes(*, ano: int, mes: int, dia: int, hora: dt.time, competencia_ref: str,
                      politica: str, tz: str, valor_base: Decimal,
                      reajustes: list[tuple[dt.date, Decimal]] | None = None,
                      override: dict | None = None, extras: set[dt.date] | None = None,
                      data_inicio: dt.date | None = None, data_fim: dt.date | None = None) -> Ocorrencia | None:
    override = override or {}
    dia_eff = override.get("dia") or dia
    d = data_emissao(ano, mes, dia_eff, politica, extras)
    if data_inicio and d < data_inicio:
        return None
    if data_fim and d > data_fim:
        return None
    comp = competencia_de(ano, mes, competencia_ref)
    zona = ZoneInfo(tz)
    local = dt.datetime.combine(d, hora, tzinfo=zona)
    valor = override.get("valor") or valor_vigente(valor_base, reajustes or [], comp)
    return Ocorrencia(
        mes_referencia=dt.date(ano, mes, 1), competencia=comp, data=d,
        quando_utc=local.astimezone(dt.timezone.utc), quando_local=local,
        valor=Decimal(valor), descricao_extra=override.get("descricao"), pulada=bool(override.get("pular")),
    )

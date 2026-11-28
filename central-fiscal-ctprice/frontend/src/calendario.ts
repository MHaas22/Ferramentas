/** Calendário mensal das emissões programadas (prévia das recorrências). */
export interface ItemPrevia {
  data: string // AAAA-MM-DD
  hora: string
  tomador: string
  emissor: string
  valor: string
  pulada: boolean
  modo: 'automatico' | 'aprovacao' | string
  job_status: string | null
  job_id: string | null
  descartada?: boolean
}

export interface DiaCalendario {
  dia: number
  iso: string
  itens: ItemPrevia[] // sem as puladas e as descartadas
  descartadas: number
  qtd: number
  automaticas: number
  aprovacao: number
  valor: number
  hoje: boolean
  passado: boolean
}

export interface ResumoMes {
  qtd: number
  automaticas: number
  aprovacao: number
  pendentes: number // ainda não geradas (sem job)
  valor: number
}

const pad = (n: number) => String(n).padStart(2, '0')

/** Data de hoje (AAAA-MM-DD) no fuso informado. */
export function hojeNoFuso(fuso = 'America/Campo_Grande', agora = new Date()): string {
  const p = new Intl.DateTimeFormat('en-CA', { timeZone: fuso, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(agora)
  const v = (t: string) => p.find((x) => x.type === t)?.value
  return `${v('year')}-${v('month')}-${v('day')}`
}

/** Semanas (domingo a sábado) do mês; células fora do mês são null. */
export function montarCalendario(ano: number, mes: number, itens: ItemPrevia[], hoje: string): (DiaCalendario | null)[][] {
  const diasNoMes = new Date(ano, mes, 0).getDate()
  const primeiroDow = new Date(ano, mes - 1, 1).getDay()
  const porDia = new Map<string, ItemPrevia[]>()
  const descartadas = new Map<string, number>()
  for (const it of itens) {
    if (it.pulada) continue
    if (it.descartada) { descartadas.set(it.data, (descartadas.get(it.data) || 0) + 1); continue }
    const l = porDia.get(it.data) || []
    l.push(it)
    porDia.set(it.data, l)
  }
  const celulas: (DiaCalendario | null)[] = Array(primeiroDow).fill(null)
  for (let dia = 1; dia <= diasNoMes; dia++) {
    const iso = `${ano}-${pad(mes)}-${pad(dia)}`
    const l = (porDia.get(iso) || []).slice().sort((a, b) => a.hora.localeCompare(b.hora))
    celulas.push({
      dia, iso, itens: l, qtd: l.length, descartadas: descartadas.get(iso) || 0,
      automaticas: l.filter((i) => i.modo === 'automatico').length,
      aprovacao: l.filter((i) => i.modo !== 'automatico').length,
      valor: l.reduce((s, i) => s + Number(i.valor || 0), 0),
      hoje: iso === hoje, passado: iso < hoje,
    })
  }
  while (celulas.length % 7) celulas.push(null)
  const semanas: (DiaCalendario | null)[][] = []
  for (let i = 0; i < celulas.length; i += 7) semanas.push(celulas.slice(i, i + 7))
  return semanas
}

export function resumoMes(itens: ItemPrevia[]): ResumoMes {
  const ativos = itens.filter((i) => !i.pulada && !i.descartada)
  return {
    qtd: ativos.length,
    automaticas: ativos.filter((i) => i.modo === 'automatico').length,
    aprovacao: ativos.filter((i) => i.modo !== 'automatico').length,
    pendentes: ativos.filter((i) => !i.job_status).length,
    valor: ativos.reduce((s, i) => s + Number(i.valor || 0), 0),
  }
}

export const NOMES_MES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro']

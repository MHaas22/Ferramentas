// Barra de processamento das notas encaminhadas: resume a situação de cada job da fila.
export type Fase = 'autorizada' | 'problema' | 'descartada' | 'fila' | 'consulta' | 'aprovacao'

export function fase(status: string): Fase {
  if (status === 'autorizado') return 'autorizada'
  if (status === 'rejeitado' || status === 'bloqueado') return 'problema'
  if (status === 'cancelado') return 'descartada'
  if (status === 'resultado_incerto') return 'consulta'
  if (status === 'aguardando_aprovacao' || status === 'rascunho') return 'aprovacao'
  return 'fila' // pendente, transmitindo
}

export interface Resumo { total: number; concluidas: number; pct: number; terminou: boolean; por: Record<Fase, number> }

export function resumir(statuses: string[]): Resumo {
  const por: Record<Fase, number> = { autorizada: 0, problema: 0, descartada: 0, fila: 0, consulta: 0, aprovacao: 0 }
  for (const s of statuses) por[fase(s)]++
  const total = statuses.length
  const concluidas = por.autorizada + por.problema + por.descartada
  return { total, concluidas, pct: total ? Math.round((concluidas / total) * 100) : 0, terminou: total > 0 && concluidas === total, por }
}

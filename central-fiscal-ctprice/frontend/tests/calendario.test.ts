import { describe, expect, it } from 'vitest'
import { hojeNoFuso, montarCalendario, resumoMes, type ItemPrevia } from '../src/calendario'

const item = (data: string, extra: Partial<ItemPrevia> = {}): ItemPrevia => ({
  data, hora: '09:00', tomador: 'Tomador Fictício', emissor: 'Emissor Fictício', valor: '100.00',
  pulada: false, modo: 'automatico', job_status: null, job_id: null, ...extra,
})

describe('calendário de emissões', () => {
  it('monta as semanas de dezembro/2026 começando no domingo', () => {
    const sem = montarCalendario(2026, 12, [], '2026-11-28')
    expect(sem[0].slice(0, 2)).toEqual([null, null]) // 01/12/2026 é terça
    expect(sem[0][2]?.dia).toBe(1)
    expect(sem.flat().filter(Boolean)).toHaveLength(31)
    expect(sem.every((s) => s.length === 7)).toBe(true)
  })

  it('conta notas por dia, separa automáticas e ignora puladas', () => {
    const itens = [
      item('2026-12-05'), item('2026-12-05', { modo: 'aprovacao', valor: '50.50', hora: '08:00' }),
      item('2026-12-05', { pulada: true }), item('2026-12-10'),
    ]
    const dias = montarCalendario(2026, 12, itens, '2026-12-07').flat()
    const d5 = dias.find((d) => d?.dia === 5)!
    expect(d5.qtd).toBe(2)
    expect(d5.automaticas).toBe(1)
    expect(d5.aprovacao).toBe(1)
    expect(d5.valor).toBeCloseTo(150.5)
    expect(d5.itens[0].hora).toBe('08:00')
    expect(d5.passado).toBe(true)
    expect(dias.find((d) => d?.dia === 7)!.hoje).toBe(true)
    const r = resumoMes(itens)
    expect(r).toMatchObject({ qtd: 3, automaticas: 2, aprovacao: 1, pendentes: 3 })
    expect(r.valor).toBeCloseTo(250.5)
  })

  it('pendentes não contam as já geradas', () => {
    expect(resumoMes([item('2026-12-01', { job_status: 'autorizado' }), item('2026-12-02')]).pendentes).toBe(1)
  })

  it('usa o dia de Campo Grande', () => {
    expect(hojeNoFuso('America/Campo_Grande', new Date('2026-12-01T03:30:00Z'))).toBe('2026-11-30')
  })
})

describe('descartadas', () => {
  it('não contam como programadas, mas aparecem no dia', () => {
    const itens = [item('2026-11-29', { descartada: true, job_status: 'cancelado' }), item('2026-11-29')]
    const d = montarCalendario(2026, 11, itens, '2026-11-28').flat().find((x) => x?.dia === 29)!
    expect(d.qtd).toBe(1)
    expect(d.descartadas).toBe(1)
    expect(resumoMes(itens).qtd).toBe(1)
  })
})

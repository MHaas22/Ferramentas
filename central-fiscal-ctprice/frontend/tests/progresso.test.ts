import { describe, expect, it } from 'vitest'
import { resumir } from '../src/progresso'

describe('barra de processamento', () => {
  it('conta só autorizadas, com problema e descartadas como concluídas', () => {
    const r = resumir(['pendente', 'transmitindo', 'autorizado', 'rejeitado', 'resultado_incerto'])
    expect(r.concluidas).toBe(2)
    expect(r.pct).toBe(40)
    expect(r.terminou).toBe(false)
    expect(r.por).toMatchObject({ fila: 2, autorizada: 1, problema: 1, consulta: 1 })
  })
  it('termina quando todas chegam ao fim', () => {
    const r = resumir(['autorizado', 'bloqueado', 'cancelado'])
    expect(r.terminou).toBe(true)
    expect(r.pct).toBe(100)
  })
  it('lista vazia não termina', () => expect(resumir([]).terminou).toBe(false))
})

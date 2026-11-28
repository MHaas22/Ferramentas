import { describe, expect, it } from 'vitest'
import { brl, competenciaBR, documentoBR, paraDecimal } from '../src/format'

describe('formatação pt-BR', () => {
  it('converte valores digitados sem usar float', () => {
    expect(paraDecimal('1.500,00')).toBe('1500.00')
    expect(paraDecimal('R$ 2.350,7')).toBe('2350.70')
    expect(paraDecimal('980')).toBe('980.00')
    expect(paraDecimal('10,123')).toBeNull()
    expect(paraDecimal('abc')).toBeNull()
  })
  it('formata moeda, competência e documentos preservando zeros', () => {
    expect(brl('1500.5').replace(/\s/g, ' ')).toBe('R$ 1.500,50')
    expect(competenciaBR('2027-02-01')).toBe('02/2027')
    expect(documentoBR('01234567890')).toBe('012.345.678-90')
    expect(documentoBR('11222333000181')).toBe('11.222.333/0001-81')
  })
})

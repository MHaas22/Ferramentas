import { describe, expect, it } from 'vitest'
import { brl, competenciaBR, consultaPublicaUrl, documentoBR, lerNumero, paraDecimal, paraNumero } from '../src/format'

describe('formatação pt-BR', () => {
  it('converte valores digitados sem usar float', () => {
    expect(paraDecimal('1.500,00')).toBe('1500.00')
    expect(paraDecimal('R$ 2.350,7')).toBe('2350.70')
    expect(paraDecimal('980')).toBe('980.00')
    expect(paraDecimal('10,123')).toBeNull()
    expect(paraDecimal('abc')).toBeNull()
  })
  it('lê quantidade e preço sem trocar milhar por decimal', () => {
    expect(paraNumero('1.500')).toBeNull()
    expect(paraNumero('R$ 1.500')).toBe('1500')
    expect(paraNumero('1.500,00')).toBe('1500.00')
    expect(paraNumero('1.500.000')).toBe('1500000')
    expect(paraNumero('1,125', 4)).toBe('1.125')
    expect(paraNumero('0.500')).toBe('0.500')
    expect(paraNumero('1500.5')).toBe('1500.5')
    expect(paraNumero('1,23456', 4)).toBeNull()
    expect(paraNumero('15,00,00')).toBeNull()
    expect(paraNumero('abc')).toBeNull()
    expect(lerNumero('', 'Desconto')).toBeNull()
    expect(() => lerNumero('1.500', 'Quantidade')).toThrow('Quantidade: "1.500" não é um número válido')
  })
  it('formata moeda, competência e documentos preservando zeros', () => {
    expect(brl('1500.5').replace(/\s/g, ' ')).toBe('R$ 1.500,50')
    expect(competenciaBR('2027-02-01')).toBe('02/2027')
    expect(documentoBR('01234567890')).toBe('012.345.678-90')
    expect(documentoBR('11222333000181')).toBe('11.222.333/0001-81')
  })
})

describe('Consulta Pública da NFS-e', () => {
  it('abre o portal nacional com a chave de acesso preenchida (endereço do QR Code do DANFSe)', () => {
    const chave = '50027040200000000000000000000000000000000000000001'
    expect(consultaPublicaUrl(chave)).toBe(`https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave=${chave}`)
    expect(consultaPublicaUrl(' 5002 7040 ')).toBe('https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave=50027040')
  })
})

import { describe, expect, it } from 'vitest'
import { classeAviso, textoAviso, tituloAviso } from '../src/avisosNotas'

describe('avisos de nota na tela', () => {
  it('nota autorizada em produção mostra número, tomador e valor', () => {
    const a = { tipo: 'autorizada' as const, quando: '', job_id: 'j', numero: '12', tomador: 'TOMADOR', valor: '250.00', ambiente: 'producao' }
    expect(tituloAviso(a)).toBe('NFS-e autorizada nº 12')
    expect(textoAviso(a)).toContain('TOMADOR')
    expect(textoAviso(a)).toContain('250,00')
    expect(classeAviso(a)).toBe('ok')
  })
  it('cancelamento recusado aparece como erro com a mensagem do Sistema Nacional', () => {
    const a = { tipo: 'cancelamento_recusado' as const, quando: '', job_id: 'j', numero: '3', mensagem: 'E1234 prazo', ambiente: 'homologacao' }
    expect(tituloAviso(a)).toBe('Cancelamento recusado nº 3 (homologação)')
    expect(textoAviso(a)).toBe('E1234 prazo')
    expect(classeAviso(a)).toBe('erro')
  })
})

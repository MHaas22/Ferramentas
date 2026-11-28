import { describe, expect, it } from 'vitest'
import { aplicarCartaoCnpj, somenteCnpj } from '../src/cnpj'

const cartao = {
  cnpj: '33000167000101', razao_social: 'PETROLEO BRASILEIRO S A PETROBRAS', nome_fantasia: 'PETROBRAS - EDISE',
  cep: '20031170', logradouro: 'AVENIDA REPUBLICA DO CHILE', numero: '65', complemento: null, bairro: 'CENTRO',
  municipio_ibge: '3304557', municipio_nome: 'RIO DE JANEIRO', uf: 'RJ', cnae: '0600001', telefone: '(21) 2166-0000',
  email: null, op_simples_nacional_sugerido: '1',
}

describe('cartão CNPJ', () => {
  it('limpa a máscara', () => expect(somenteCnpj('33.000.167/0001-01')).toBe('33000167000101'))

  it('preenche os campos e não apaga o que não veio', () => {
    const form: any = { razao_social: '', uf: 'MS', email: 'fiscal@empresa.com', complemento: 'sala 2', op_simples_nacional: '' }
    const alt = aplicarCartaoCnpj(form, cartao)
    expect(form.razao_social).toBe('PETROLEO BRASILEIRO S A PETROBRAS')
    expect(form.uf).toBe('RJ')
    expect(form.municipio_ibge).toBe('3304557')
    expect(form.email).toBe('fiscal@empresa.com')
    expect(form.complemento).toBe('sala 2')
    expect(form.op_simples_nacional).toBe('1')
    expect(alt).toContain('logradouro')
    expect(alt).not.toContain('email')
  })

  it('não troca o opSimpNac já informado', () => {
    const form: any = { op_simples_nacional: '3' }
    aplicarCartaoCnpj(form, cartao)
    expect(form.op_simples_nacional).toBe('3')
  })
})

describe('tomador e validação', () => {
  it('no tomador não sugere opSimpNac nem copia campos de emissor', async () => {
    const { CAMPOS_TOMADOR } = await import('../src/cnpj')
    const form: any = { documento: '33000167000101' }
    aplicarCartaoCnpj(form, cartao, CAMPOS_TOMADOR, false)
    expect(form.razao_social).toBe('PETROLEO BRASILEIRO S A PETROBRAS')
    expect(form.municipio_ibge).toBe('3304557')
    expect(form.op_simples_nacional).toBeUndefined()
    expect(form.cnae).toBeUndefined()
  })

  it('mensagem de campo inválido cita o rótulo', async () => {
    const { mensagemCampoInvalido } = await import('../src/cnpj')
    document.body.innerHTML = '<div class="ct-field"><label>Município (IBGE)</label><input pattern="\\d{7}" title="7 dígitos"></div>'
    const el = document.querySelector('input')!
    el.value = '123'
    expect(mensagemCampoInvalido(el)).toBe('Município (IBGE): 7 dígitos')
    el.required = true; el.value = ''
    expect(mensagemCampoInvalido(el)).toBe('Município (IBGE): obrigatório')
  })
})

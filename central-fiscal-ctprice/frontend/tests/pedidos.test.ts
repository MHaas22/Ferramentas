import { describe, expect, it } from 'vitest'
import { classeAviso, tituloAviso } from '../src/avisosNotas'
import { cnpjOuCpfCompleto } from '../src/cnpj'
import { chavesGuardadas, errosDoPedido, guardarChave, mensagemDoLink, mesesDoServico, type FormPedido } from '../src/pedidos'

const bom: FormPedido = { sem_tomador: false, documento: '11.444.777/0001-61', nome_cliente: '', pede_nome: false, email_cliente: '',
  servico: 's', competencia: '2026-12', valor: '1.500,00', descricao: 'Serviço de teste', solicitante: 'Pessoa', contato: '67 99999-0000' }

describe('pedido de nota pelo link', () => {
  it('meses atravessam a virada do ano', () => {
    expect(mesesDoServico(new Date(2027, 0, 31), 3)).toEqual(['2027-01', '2026-12', '2026-11'])
  })
  it('aceita o pedido completo e aponta cada campo errado', () => {
    expect(errosDoPedido(bom)).toEqual({})
    expect(errosDoPedido({ ...bom, sem_tomador: true, documento: '' })).toEqual({})
    const e = errosDoPedido({ ...bom, documento: '123', email_cliente: 'x', servico: '', valor: '0,00', descricao: ' ', solicitante: '', contato: '1' })
    expect(Object.keys(e)).toEqual(['documento', 'email_cliente', 'servico', 'valor', 'descricao', 'solicitante', 'contato'])
    expect(errosDoPedido({ ...bom, pede_nome: true }).nome_cliente).toBeTruthy()
  })
  it('empresa não liberada sem consulta pública pede o nome dela', () => {
    expect(Object.keys(errosDoPedido({ ...bom, pede_empresa: true, nome_empresa: ' ' }))).toEqual(['nome_empresa'])
    expect(errosDoPedido({ ...bom, pede_empresa: true, nome_empresa: 'Empresa Nova' })).toEqual({})
  })
  it('reconhece CPF, CNPJ e CNPJ com letras', () => {
    expect(['529.982.247-25', '11.444.777/0001-61', '12.ABC.345/01DE-35', '1234'].map(cnpjOuCpfCompleto)).toEqual([true, true, true, false])
  })
  it('guarda no aparelho as 10 últimas chaves de cada empresa', () => {
    const m: Record<string, string> = {}
    const g = { getItem: (k: string) => m[k] ?? null, setItem: (k: string, v: string) => { m[k] = v } }
    for (let i = 0; i < 12; i++) guardarChave('A', `a${i}`, g)
    guardarChave('B', 'b0', g)
    expect(chavesGuardadas('A', g)).toHaveLength(10)
    expect(chavesGuardadas('A', g)[0]).toBe('a11')
    expect(chavesGuardadas('B', g)).toEqual(['b0'])
    m['ctprice-pedidos'] = 'estragado'
    expect(chavesGuardadas('A', g)).toEqual([])
  })
  it('mensagem leva o link; aviso de pedido não é erro', () => {
    expect(mensagemDoLink('https://exemplo.com')).toContain('https://exemplo.com/pedir-nota')
    const a = { tipo: 'pedido' as const, quando: '', job_id: 'p', numero: '7', ambiente: 'producao' }
    expect(tituloAviso(a)).toBe('Pedido de nota recebido nº 7')
    expect(classeAviso(a)).toBe('ok')
  })
})

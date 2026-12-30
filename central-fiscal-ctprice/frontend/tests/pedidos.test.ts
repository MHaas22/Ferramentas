import { describe, expect, it } from 'vitest'
import { classeAviso, tituloAviso } from '../src/avisosNotas'
import { cnpjOuCpfCompleto } from '../src/cnpj'
import { errosDoPedido, mensagemDeAcesso, mesesDoServico, type FormPedido } from '../src/pedidos'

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
  it('reconhece CPF, CNPJ e CNPJ com letras', () => {
    expect(['529.982.247-25', '11.444.777/0001-61', '12.ABC.345/01DE-35', '1234'].map(cnpjOuCpfCompleto)).toEqual([true, true, true, false])
  })
  it('mensagem leva link e código; aviso de pedido não é erro', () => {
    const m = mensagemDeAcesso('Empresa Exemplo', '11.222.333/0001-81', 'ABCD-2345', 'https://exemplo.com')
    expect(m).toContain('https://exemplo.com/pedir-nota')
    expect(m).toContain('ABCD-2345')
    const a = { tipo: 'pedido' as const, quando: '', job_id: 'p', numero: '7', ambiente: 'producao' }
    expect(tituloAviso(a)).toBe('Pedido de nota recebido nº 7')
    expect(classeAviso(a)).toBe('ok')
  })
})

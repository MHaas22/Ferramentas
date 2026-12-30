import { cnpjOuCpfCompleto } from './cnpj'
import { paraDecimal } from './format'

export const SITUACAO_PEDIDO: Record<string, { rotulo: string; classe: string }> = {
  recebido: { rotulo: 'Aguardando conferência', classe: 'st-aviso' },
  em_emissao: { rotulo: 'Autorizado, em emissão', classe: 'st-info' },
  emitida: { rotulo: 'Nota emitida', classe: 'st-ok' },
  em_analise: { rotulo: 'Em análise na CT Price', classe: 'st-aviso' },
  devolvido: { rotulo: 'Devolvido', classe: 'st-erro' },
  cancelada: { rotulo: 'Cancelada', classe: 'st-neutro' },
}

/** Mês atual e os anteriores, do mais novo para o mais antigo, como AAAA-MM. */
export function mesesDoServico(hoje: Date, quantos = 6): string[] {
  return Array.from({ length: quantos }, (_, i) => {
    const d = new Date(hoje.getFullYear(), hoje.getMonth() - i, 1)
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
  })
}

export interface FormPedido {
  sem_tomador: boolean; documento: string; nome_cliente: string; pede_nome: boolean; email_cliente: string
  servico: string; competencia: string; valor: string; descricao: string; solicitante: string; contato: string
}

/** Erros por campo; vazio quando o pedido pode ser enviado. O servidor confere tudo de novo. */
export function errosDoPedido(f: FormPedido): Record<string, string> {
  const e: Record<string, string> = {}
  if (!f.sem_tomador) {
    if (!cnpjOuCpfCompleto(f.documento)) e.documento = 'Informe um CNPJ ou CPF completo'
    else if (f.pede_nome && f.nome_cliente.trim().length < 2) e.nome_cliente = 'Informe o nome do cliente'
    if (f.email_cliente.trim() && !/^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$/.test(f.email_cliente.trim())) e.email_cliente = 'Confira o e-mail'
  }
  if (!f.servico) e.servico = 'Escolha o serviço'
  if (!f.competencia) e.competencia = 'Escolha o mês'
  const v = paraDecimal(f.valor)
  if (!v || Number(v) <= 0) e.valor = 'Informe o valor, como 1.500,00'
  if (f.descricao.trim().length < 5) e.descricao = 'Descreva o serviço'
  if (f.solicitante.trim().length < 2) e.solicitante = 'Informe seu nome'
  if (f.contato.trim().length < 8) e.contato = 'Informe um WhatsApp com DDD ou um e-mail'
  return e
}

/** Texto pronto para mandar à empresa junto com o link. */
export function mensagemDeAcesso(empresa: string, cnpj: string, codigo: string, origem: string): string {
  return `Para pedir a emissão de nota fiscal de ${empresa}, acesse ${origem}/pedir-nota\n`
    + `CNPJ: ${cnpj}\nCódigo da empresa: ${codigo}\n`
    + 'Passe o código só a quem pode pedir nota. A CT Price confere cada pedido antes de emitir.'
}

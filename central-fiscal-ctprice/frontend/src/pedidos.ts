import { cnpjOuCpfCompleto } from './cnpj'
import { paraDecimal } from './format'

/** Situações da tela Pedidos recebidos, na ordem das abas; o Painel mostra as mesmas. */
export const GRUPOS_PEDIDO = [
  { id: 'recebido', rotulo: 'Aguardando' }, { id: 'credenciar', rotulo: 'Empresas a liberar' },
  { id: 'autorizado', rotulo: 'Autorizados' }, { id: 'devolvido', rotulo: 'Devolvidos' },
]

export const SITUACAO_PEDIDO: Record<string, { rotulo: string; classe: string }> = {
  credenciar: { rotulo: 'Aguardando liberação da empresa', classe: 'st-aviso' },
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
  pede_empresa?: boolean; nome_empresa?: string  // empresa não liberada e sem consulta pública do CNPJ
  sem_tomador: boolean; documento: string; nome_cliente: string; pede_nome: boolean; email_cliente: string
  servico: string; competencia: string; valor: string; descricao: string; solicitante: string; contato: string
}

/** Erros por campo; vazio quando o pedido pode ser enviado. O servidor confere tudo de novo. */
export function errosDoPedido(f: FormPedido): Record<string, string> {
  const e: Record<string, string> = {}
  if (f.pede_empresa && (f.nome_empresa || '').trim().length < 2) e.nome_empresa = 'Informe o nome da empresa'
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

/** Texto pronto para mandar a quem pede nota; serve para todas as empresas. */
export function mensagemDoLink(origem: string): string {
  return `Para pedir a emissão de nota fiscal, acesse ${origem}/pedir-nota\n`
    + 'Informe o CNPJ da sua empresa e preencha os dados da nota. A CT Price confere cada pedido antes de emitir.'
}

// Chaves dos pedidos feitos neste aparelho: só com elas a página mostra a situação, porque o CNPJ é público.
const GUARDADOS = 'ctprice-pedidos'
type Guarda = Pick<Storage, 'getItem' | 'setItem'>
function lerTudo(g: Guarda): Record<string, string[]> {
  try { const v = JSON.parse(g.getItem(GUARDADOS) || '{}'); return v && typeof v === 'object' ? v : {} } catch { return {} }
}
export function chavesGuardadas(cnpj: string, g: Guarda = localStorage): string[] {
  const v = lerTudo(g)[cnpj]
  return Array.isArray(v) ? v : []
}
export function guardarChave(cnpj: string, chave: string, g: Guarda = localStorage): void {
  const t = lerTudo(g)
  t[cnpj] = [chave, ...chavesGuardadas(cnpj, g)].slice(0, 10)
  try { g.setItem(GUARDADOS, JSON.stringify(t)) } catch { /* navegação sem armazenamento: o pedido vale, só não aparece na lista */ }
}

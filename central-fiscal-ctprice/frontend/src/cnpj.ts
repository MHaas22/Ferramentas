// Pré-preenchimento do cadastro a partir do cartão CNPJ (consulta pública feita pelo backend).
export const CAMPOS_CARTAO = ['razao_social', 'nome_fantasia', 'cep', 'logradouro', 'numero', 'complemento', 'bairro',
  'municipio_ibge', 'municipio_nome', 'uf', 'cnae', 'telefone', 'email'] as const

export const somenteCnpj = (v: string) => (v || '').replace(/[^0-9A-Za-z]/g, '').toUpperCase()

/** Copia para o formulário os campos do cartão CNPJ que vieram preenchidos. Devolve os campos alterados.
 *  O opSimpNac sugerido só entra se o formulário ainda não tiver um valor (é decisão do responsável fiscal). */
export function aplicarCartaoCnpj(form: Record<string, any>, dados: Record<string, any>,
  campos: readonly string[] = CAMPOS_CARTAO, sugerirSimples = true): string[] {
  const alterados: string[] = []
  for (const k of campos) {
    const v = dados[k]
    if (v !== null && v !== undefined && v !== '' && form[k] !== v) { form[k] = v; alterados.push(k) }
  }
  if (sugerirSimples && !form.op_simples_nacional && dados.op_simples_nacional_sugerido) {
    form.op_simples_nacional = dados.op_simples_nacional_sugerido; alterados.push('op_simples_nacional')
  }
  return alterados
}

export const CAMPOS_TOMADOR = ['razao_social', 'email', 'telefone', 'cep', 'logradouro', 'numero', 'complemento', 'bairro',
  'municipio_ibge', 'municipio_nome', 'uf'] as const
export const CAMPOS_CEP = ['logradouro', 'bairro', 'municipio_ibge', 'municipio_nome', 'uf'] as const

/** Mensagem legível para o primeiro campo inválido de um formulário (o balão nativo some dentro do modal). */
export function mensagemCampoInvalido(el: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement): string {
  const rotulo = el.closest('.ct-field')?.querySelector('label')?.textContent?.trim()
    || el.closest('label')?.textContent?.trim() || el.name || 'Campo'
  const v = el.validity
  let motivo = el.validationMessage || 'valor inválido'
  if (v.valueMissing) motivo = 'obrigatório'
  else if (v.patternMismatch) motivo = el.title || 'formato inválido'
  return `${rotulo}: ${motivo}`
}

/** 14 posições de CNPJ (com letras, no formato novo) ou 11 números de CPF. */
export const cnpjOuCpfCompleto = (v: string) => /^([0-9A-Z]{12}\d{2}|\d{11})$/.test(somenteCnpj(v))

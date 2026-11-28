// Pré-preenchimento do cadastro a partir do cartão CNPJ (consulta pública feita pelo backend).
export const CAMPOS_CARTAO = ['razao_social', 'nome_fantasia', 'cep', 'logradouro', 'numero', 'complemento', 'bairro',
  'municipio_ibge', 'municipio_nome', 'uf', 'cnae', 'telefone', 'email'] as const

export const somenteCnpj = (v: string) => (v || '').replace(/[^0-9A-Za-z]/g, '').toUpperCase()

/** Copia para o formulário os campos do cartão CNPJ que vieram preenchidos. Devolve os campos alterados.
 *  O opSimpNac sugerido só entra se o formulário ainda não tiver um valor (é decisão do responsável fiscal). */
export function aplicarCartaoCnpj(form: Record<string, any>, dados: Record<string, any>): string[] {
  const alterados: string[] = []
  for (const k of CAMPOS_CARTAO) {
    const v = dados[k]
    if (v !== null && v !== undefined && v !== '' && form[k] !== v) { form[k] = v; alterados.push(k) }
  }
  if (!form.op_simples_nacional && dados.op_simples_nacional_sugerido) {
    form.op_simples_nacional = dados.op_simples_nacional_sugerido; alterados.push('op_simples_nacional')
  }
  return alterados
}

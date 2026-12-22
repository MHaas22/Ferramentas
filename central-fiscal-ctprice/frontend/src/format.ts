export const brl = (v: string | number | null | undefined) =>
  v === null || v === undefined || v === '' ? '—'
    : Number(v).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' })

/** Aceita "1.500,00", "1500,00" ou "1500.00" e devolve string decimal "1500.00" (sem float na API). */
export function paraDecimal(txt: string): string | null {
  let s = (txt || '').replace(/[R$\s]/g, '')
  if (!s) return null
  if (s.includes(',')) s = s.replace(/\./g, '').replace(',', '.')
  if (!/^\d+(\.\d{1,2})?$/.test(s)) return null
  const [i, d = ''] = s.split('.')
  return `${i}.${(d + '00').slice(0, 2)}`
}

/** Quantidade, preço ou alíquota com até `casas` decimais. "1.500" é recusado: pode ser mil e quinhentos ou um e meio. */
export function paraNumero(txt: string, casas = 10): string | null {
  const real = /R\$/.test(txt || '')
  let s = (txt || '').replace(/R\$|\s/g, '')
  if (s.includes(',')) {
    if (!/^(\d+|\d{1,3}(\.\d{3})+),\d+$/.test(s)) return null
    s = s.replace(/\./g, '').replace(',', '.')
  } else if (/^[1-9]\d{0,2}\.\d{3}$/.test(s) && !real) return null
  else if (/^[1-9]\d{0,2}(\.\d{3})+$/.test(s)) s = s.replace(/\./g, '')
  return /^\d+(\.\d+)?$/.test(s) && (s.split('.')[1] || '').length <= casas ? s : null
}

/** Como paraNumero, mas explica o erro. Campo vazio devolve null, para a tela decidir se é obrigatório. */
export function lerNumero(txt: string, campo: string, casas = 10): string | null {
  if (!(txt || '').trim()) return null
  const v = paraNumero(txt, casas)
  if (v === null) throw new Error(`${campo}: "${txt}" não é um número válido. Use 1500 ou 1.500,00 para mil e quinhentos e 1,5 para um e meio.`)
  return v
}

export const dataBR = (iso?: string | null) => {
  if (!iso) return '—'
  const d = iso.length <= 10 ? new Date(iso + 'T12:00:00') : new Date(iso)
  return d.toLocaleDateString('pt-BR', { timeZone: 'America/Campo_Grande' })
}

export const dataHoraBR = (iso?: string | null) => iso
  ? new Date(iso).toLocaleString('pt-BR', { timeZone: 'America/Campo_Grande', dateStyle: 'short', timeStyle: 'short' })
  : '—'

export const competenciaBR = (iso?: string | null) => (iso ? `${iso.slice(5, 7)}/${iso.slice(0, 4)}` : '—')

export function documentoBR(doc?: string | null): string {
  if (!doc) return '—'
  if (doc.length === 11) return `${doc.slice(0, 3)}.${doc.slice(3, 6)}.${doc.slice(6, 9)}-${doc.slice(9)}`
  if (doc.length === 14) return `${doc.slice(0, 2)}.${doc.slice(2, 5)}.${doc.slice(5, 8)}/${doc.slice(8, 12)}-${doc.slice(12)}`
  return doc
}

export const STATUS: Record<string, { rotulo: string; classe: string }> = {
  rascunho: { rotulo: 'Rascunho', classe: 'st-neutro' },
  aguardando_aprovacao: { rotulo: 'Aguardando aprovação', classe: 'st-aviso' },
  pendente: { rotulo: 'Pendente', classe: 'st-info' },
  transmitindo: { rotulo: 'Transmitindo', classe: 'st-info' },
  resultado_incerto: { rotulo: 'Resultado incerto', classe: 'st-erro' },
  autorizado: { rotulo: 'Autorizada', classe: 'st-ok' },
  rejeitado: { rotulo: 'Rejeitada', classe: 'st-erro' },
  bloqueado: { rotulo: 'Bloqueada', classe: 'st-erro' },
  cancelado: { rotulo: 'Cancelada', classe: 'st-neutro' },
}

export const AMBIENTE: Record<string, string> = { simulado: 'Simulado', homologacao: 'Homologação', producao: 'Produção' }

export const STATUS_DFE: Record<string, { rotulo: string; classe: string }> = {
  ...STATUS,
  aguardando_retorno: { rotulo: 'Aguardando retorno', classe: 'st-info' },
  contingencia_offline: { rotulo: 'Contingência offline', classe: 'st-aviso' },
  denegado: { rotulo: 'Denegada', classe: 'st-erro' },
  descartado: { rotulo: 'Descartada', classe: 'st-neutro' },
  encerrado: { rotulo: 'Encerrado', classe: 'st-ok' },
}
export const MODELO: Record<string, string> = { '55': 'NF-e', '65': 'NFC-e', '57': 'CT-e', '67': 'CT-e OS', '58': 'MDF-e' }
export const TRANSPORTE = ['57', '67', '58']
export const UFS = ['AC', 'AL', 'AM', 'AP', 'BA', 'CE', 'DF', 'ES', 'GO', 'MA', 'MG', 'MS', 'MT', 'PA', 'PB', 'PE', 'PI', 'PR',
  'RJ', 'RN', 'RO', 'RR', 'RS', 'SC', 'SE', 'SP', 'TO']
export const MEIOS_PAG: [string, string][] = [
  ['01', '01 — Dinheiro'], ['02', '02 — Cheque'], ['03', '03 — Cartão de crédito'], ['04', '04 — Cartão de débito'],
  ['05', '05 — Crédito loja'], ['15', '15 — Boleto'], ['17', '17 — PIX'], ['90', '90 — Sem pagamento'], ['99', '99 — Outros'],
]

/** Consulta Pública da NFS-e com a chave preenchida: o mesmo endereço do QR Code do DANFSe (NT 008/2026). */
/** Só há nota para ver depois da autorização; a cancelada continua disponível, com a marca CANCELADA. */
export function temNotaParaVer(doc: { status?: string; chave_acesso?: string | null } | null | undefined): boolean {
  return !!doc?.chave_acesso && ['autorizado', 'cancelado'].includes(doc.status || '')
}

export function consultaPublicaUrl(chave: string | null | undefined): string {
  return `https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave=${encodeURIComponent((chave || '').replace(/\D/g, ''))}`
}

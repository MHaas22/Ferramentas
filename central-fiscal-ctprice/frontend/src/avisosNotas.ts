/** Texto dos avisos de nota (autorizada, rejeitada, cancelamento homologado ou recusado). */
export interface AvisoNota {
  tipo: 'autorizada' | 'rejeitada' | 'cancelada' | 'cancelamento_recusado' | 'pedido'
  quando: string
  job_id: string  // no aviso de pedido, o id do pedido
  numero?: string | null
  tomador?: string | null
  valor?: string | number | null
  ambiente?: string
  mensagem?: string | null
}

const TITULO: Record<AvisoNota['tipo'], string> = {
  autorizada: 'NFS-e autorizada',
  rejeitada: 'NFS-e rejeitada',
  cancelada: 'Cancelamento homologado',
  cancelamento_recusado: 'Cancelamento recusado',
  pedido: 'Pedido de nota recebido',
}

export function tituloAviso(a: AvisoNota): string {
  const amb = a.ambiente && a.ambiente !== 'producao' ? ` (${a.ambiente === 'simulado' ? 'simulação' : 'homologação'})` : ''
  return TITULO[a.tipo] + (a.numero ? ` nº ${a.numero}` : '') + amb
}

export function textoAviso(a: AvisoNota): string {
  const partes: string[] = []
  if (a.tomador) partes.push(a.tomador)
  if (a.valor != null && a.valor !== '') {
    const v = Number(a.valor)
    if (!Number.isNaN(v)) partes.push(v.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' }))
  }
  if (a.mensagem) partes.push(a.mensagem)
  return partes.join(' · ')
}

export const classeAviso = (a: AvisoNota) => (['autorizada', 'cancelada', 'pedido'].includes(a.tipo) ? 'ok' : 'erro')

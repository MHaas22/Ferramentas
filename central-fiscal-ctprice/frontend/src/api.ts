import { sessao } from './store'

export class ApiError extends Error {
  constructor(public status: number, message: string, public detail?: unknown) { super(message) }
}

function cookie(nome: string): string {
  const m = document.cookie.match(new RegExp('(?:^|; )' + nome + '=([^;]*)'))
  return m ? decodeURIComponent(m[1]) : ''
}

function headers(extra: Record<string, string> = {}): Record<string, string> {
  const h: Record<string, string> = { ...extra }
  const csrf = sessao.csrf || cookie('ctp_csrf')
  if (csrf) h['X-CSRF-Token'] = csrf
  if (sessao.empresaId) h['X-Tenant-Id'] = sessao.empresaId
  return h
}

function mensagem(detail: unknown, status: number): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail.map((d: any) => `${(d.loc || []).slice(1).join('.')}: ${d.msg}`).join('; ')
  }
  return `Erro ${status}`
}

async function req<T>(metodo: string, url: string, body?: unknown, form?: FormData): Promise<T> {
  const init: RequestInit = { method: metodo, credentials: 'same-origin', headers: headers() }
  if (form) init.body = form
  else if (body !== undefined) {
    init.body = JSON.stringify(body)
    ;(init.headers as Record<string, string>)['Content-Type'] = 'application/json'
  }
  const r = await fetch(url, init)
  if (r.status === 401 && !url.endsWith('/auth/login') && !url.endsWith('/auth/me')) {
    sessao.usuario = null
    location.hash = '#/login'
  }
  const ct = r.headers.get('content-type') || ''
  const data = ct.includes('application/json') ? await r.json() : await r.text()
  if (!r.ok) {
    const det = (data as any)?.detail ?? data
    throw new ApiError(r.status, mensagem(det, r.status), det)
  }
  return data as T
}

export const api = {
  get: <T = any>(u: string) => req<T>('GET', u),
  post: <T = any>(u: string, b?: unknown) => req<T>('POST', u, b ?? {}),
  put: <T = any>(u: string, b?: unknown) => req<T>('PUT', u, b),
  del: <T = any>(u: string) => req<T>('DELETE', u),
  upload: <T = any>(u: string, f: FormData) => req<T>('POST', u, undefined, f),
}

/** Download autenticado (cookie + cabeçalho da empresa) sem expor URLs públicas. */
export async function baixar(url: string, nome: string) {
  const r = await fetch(url, { credentials: 'same-origin', headers: headers() })
  if (!r.ok) {
    let msg = `Erro ${r.status}`
    try { msg = (await r.json()).detail || msg } catch { /* ignore */ }
    throw new ApiError(r.status, msg)
  }
  const blob = await r.blob()
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = nome
  document.body.appendChild(a)
  a.click()
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove() }, 500)
}

export function qs(o: Record<string, unknown>): string {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v))
  const s = p.toString()
  return s ? '?' + s : ''
}

/** PDF autenticado para mostrar dentro da tela. Quem chama libera a URL com URL.revokeObjectURL. */
export async function urlPdf(url: string): Promise<string> {
  const r = await fetch(url, { credentials: 'same-origin', headers: headers() })
  if (!r.ok) {
    let msg = `Erro ${r.status}`
    try { msg = (await r.json()).detail || msg } catch { /* ignore */ }
    throw new ApiError(r.status, msg)
  }
  return URL.createObjectURL(new Blob([await r.arrayBuffer()], { type: 'application/pdf' }))
}

/** Abre documento auxiliar (HTML) autenticado em nova aba, sem URL pública. */
export async function abrirHtml(url: string) {
  const janela = window.open('', '_blank')
  const r = await fetch(url, { credentials: 'same-origin', headers: headers() })
  if (!r.ok) {
    janela?.close()
    let msg = `Erro ${r.status}`
    try { msg = (await r.json()).detail || msg } catch { /* ignore */ }
    throw new ApiError(r.status, msg)
  }
  // DANFE NF-e 55 vem em PDF; DANFE NFC-e (65) segue em HTML.
  const pdf = (r.headers.get('content-type') || '').includes('application/pdf')
  const blob = pdf ? new Blob([await r.arrayBuffer()], { type: 'application/pdf' })
    : new Blob([await r.text()], { type: 'text/html' })
  if (janela) janela.location.href = URL.createObjectURL(blob)
}

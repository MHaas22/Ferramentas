import { reactive } from 'vue'

export interface Empresa { id: string; nome: string; role: 'admin' | 'fiscal' | 'consulta'; permissoes?: string[] | null }
export interface Usuario { id: string; email: string; nome: string; is_superadmin: boolean; mfa_ativo: boolean; empresas: Empresa[]; modulos?: { nfse: boolean; dfe: boolean } }

export const sessao = reactive({
  usuario: null as Usuario | null,
  csrf: '',
  empresaId: localStorage.getItem('ctp_empresa') || '',
  carregado: false,
})

export function empresaAtual(): Empresa | undefined {
  return sessao.usuario?.empresas.find(e => e.id === sessao.empresaId)
}

export function papel(): string { return empresaAtual()?.role || 'consulta' }
/** NF-e, NFC-e, CT-e e MDF-e ficam ocultos enquanto o servidor estiver com MODULOS_DFE_HABILITADOS=false. */
export const moduloDfe = () => !!sessao.usuario?.modulos?.dfe

/** Módulo liberado pelo administrador (admin e usuários sem lista têm todos). */
export function liberado(modulo: string): boolean {
  const e = empresaAtual()
  return !e || e.role === 'admin' || e.permissoes == null || e.permissoes.includes(modulo)
}

export const pode = {
  editar: () => ['admin', 'fiscal'].includes(papel()),
  admin: () => papel() === 'admin',
  modulo: liberado,
  aprovar: () => ['admin', 'fiscal'].includes(papel()) && liberado('aprovar'),
  cancelar: () => ['admin', 'fiscal'].includes(papel()) && liberado('cancelar'),
}

export function definirUsuario(u: Usuario & { csrf?: string }) {
  sessao.usuario = u
  if (u.csrf) sessao.csrf = u.csrf
  if (!u.empresas.some(e => e.id === sessao.empresaId)) sessao.empresaId = u.empresas[0]?.id || ''
  try { localStorage.setItem('ctp_empresa', sessao.empresaId) } catch { /* ignore */ }
}

export function trocarEmpresa(id: string) {
  sessao.empresaId = id
  try { localStorage.setItem('ctp_empresa', id) } catch { /* ignore */ }
}

// ---------------------------------------------------------------- avisos (toast)
export const avisos = reactive<{ id: number; tipo: 'ok' | 'erro' | 'info'; texto: string }[]>([])
let seq = 0
export function avisar(texto: string, tipo: 'ok' | 'erro' | 'info' = 'ok') {
  const id = ++seq
  avisos.push({ id, tipo, texto })
  setTimeout(() => { const i = avisos.findIndex(a => a.id === id); if (i >= 0) avisos.splice(i, 1) }, tipo === 'erro' ? 8000 : 4000)
}
export function falha(e: unknown) { avisar(e instanceof Error ? e.message : String(e), 'erro') }

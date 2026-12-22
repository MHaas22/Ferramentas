// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
vi.mock('../src/store', () => ({ sessao: { csrf: '', empresaId: '', usuario: null } }))
import VerNota from '../src/components/VerNota.vue'
import { temNotaParaVer } from '../src/format'

const doc = { id: 'd1', numero_nfse: '2', chave_acesso: '5002' }
beforeEach(() => { URL.createObjectURL = vi.fn(() => 'blob:nota'); URL.revokeObjectURL = vi.fn() })
afterEach(() => vi.unstubAllGlobals())

describe('ver a nota dentro da Central', () => {
  it('mostra o PDF guardado e libera a memória ao fechar', async () => {
    const f = vi.fn(async () => new Response('%PDF-1.4', { status: 200 }))
    vi.stubGlobal('fetch', f)
    const w = mount(VerNota, { props: { doc } })
    await flushPromises()
    expect((f.mock.calls[0] as any)[0]).toBe('/api/documentos/d1/danfse')
    expect(w.find('iframe').attributes('src')).toContain('blob:nota')
    expect(w.find('a[download]').attributes('download')).toBe('DANFSe-5002.pdf')
    w.unmount()
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:nota')
  })
  it('sem o PDF, mostra o motivo e o caminho da Consulta Pública', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ detail: 'XML da NFS-e não está guardado' }), { status: 409 })))
    const w = mount(VerNota, { props: { doc } })
    await flushPromises()
    expect(w.text()).toContain('XML da NFS-e não está guardado')
    expect(w.find('iframe').exists()).toBe(false)
    expect(w.find('a').attributes('href')).toContain('chave=5002')
  })
  it('só oferece a nota que foi autorizada', () => {
    expect(temNotaParaVer({ status: 'autorizado', chave_acesso: '5' })).toBe(true)
    expect(temNotaParaVer({ status: 'cancelado', chave_acesso: '5' })).toBe(true)
    expect(temNotaParaVer({ status: 'rejeitado', chave_acesso: null })).toBe(false)
    expect(temNotaParaVer(undefined)).toBe(false)
  })
})

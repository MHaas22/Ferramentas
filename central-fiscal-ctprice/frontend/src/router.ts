import { createRouter, createWebHashHistory } from 'vue-router'
import { liberado, moduloDfe, pode, sessao } from './store'

/** Aba/rota visível conforme os módulos liberados ao usuário. */
export function abaLiberada(path: string): boolean {
  if (path.startsWith('/cadastros')) return liberado('cadastros') || liberado('recorrencias')
  if (path.startsWith('/notas')) return liberado('emissoes') || (liberado('dfe') && moduloDfe())
  if (path.startsWith('/nfse')) return liberado('emissoes')
  if (path.startsWith('/emissoes')) return liberado('emissoes')
  if (path.startsWith('/dfe')) return liberado('dfe')
  if (path.startsWith('/relatorios')) return liberado('relatorios')
  if (path.startsWith('/automacao')) return pode.admin()
  return true
}

export const ABAS: { path: string; rotulo: string; icone: string; alias?: string[] }[] = [
  { path: '/painel', rotulo: 'Painel', icone: 'painel' },
  { path: '/cadastros', rotulo: 'Cadastros', icone: 'cadastros' },
  // NFS-e e NF-e numa aba só (CT-e/MDF-e continuam ativos dentro dela)
  { path: '/notas', rotulo: 'NFS-e · NF-e', icone: 'emissao', alias: ['/emissoes', '/dfe', '/nfse'] },
  { path: '/relatorios', rotulo: 'Relatórios', icone: 'relatorio' },
  { path: '/automacao', rotulo: 'Automação', icone: 'recorrencia' },
  { path: '/administracao', rotulo: 'Administração', icone: 'admin' },
]

export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', redirect: '/painel' },
    { path: '/login', component: () => import('./views/Login.vue'), meta: { publica: true } },
    { path: '/painel', component: () => import('./views/Painel.vue') },
    { path: '/cadastros/:sub?', component: () => import('./views/Cadastros.vue') },
    // Programações foram para Cadastros › Programações (links antigos continuam funcionando)
    { path: '/recorrencias/:sub?', redirect: to => ({ path: '/cadastros/programacoes', query: to.params.sub === 'previa' ? { ver: 'previa' } : {} }) },
    { path: '/pedir-nota', component: () => import('./views/PedirNota.vue'), meta: { publica: true, solta: true } },
    { path: '/emissoes/pedidos', component: () => import('./views/Pedidos.vue') },
    { path: '/emissoes/:sub?', component: () => import('./views/Emissoes.vue') },
    { path: '/notas', redirect: () => (liberado('emissoes') ? '/emissoes' : '/dfe') },
    { path: '/nfse', redirect: '/notas' },
    { path: '/dfe/:sub?', component: () => import('./views/Dfe.vue') },
    { path: '/relatorios', component: () => import('./views/Relatorios.vue') },
    { path: '/automacao', component: () => import('./views/Automacao.vue') },
    { path: '/administracao/:sub?', component: () => import('./views/Administracao.vue') },
    { path: '/:p(.*)*', redirect: '/painel' },
  ],
})

router.beforeEach(to => {
  if (!to.meta.publica && !sessao.usuario) return { path: '/login', query: { volta: to.fullPath } }
  if (to.path.startsWith('/dfe') && sessao.usuario && !moduloDfe()) return { path: '/emissoes' }
  if (sessao.usuario && !abaLiberada(to.path))
    return to.path.startsWith('/emissoes') && liberado('recorrencias') ? { path: '/cadastros/programacoes' } : { path: '/painel' }
})

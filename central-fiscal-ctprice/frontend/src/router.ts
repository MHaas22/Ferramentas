import { createRouter, createWebHashHistory } from 'vue-router'
import { liberado, moduloDfe, sessao } from './store'

/** Aba/rota visível conforme os módulos liberados ao usuário. */
export function abaLiberada(path: string): boolean {
  if (path.startsWith('/cadastros')) return liberado('cadastros') || liberado('recorrencias')
  if (path.startsWith('/nfse')) return liberado('emissoes')
  if (path.startsWith('/emissoes')) return liberado('emissoes')
  if (path.startsWith('/dfe')) return liberado('dfe')
  if (path.startsWith('/relatorios')) return liberado('relatorios')
  return true
}

export const ABAS: { path: string; rotulo: string; icone: string; alias?: string[] }[] = [
  { path: '/painel', rotulo: 'Painel', icone: 'painel' },
  { path: '/cadastros', rotulo: 'Cadastros', icone: 'cadastros' },
  { path: '/nfse', rotulo: 'NFS-e', icone: 'recorrencia', alias: ['/emissoes'] },
  { path: '/dfe', rotulo: 'NF-e · CT-e · MDF-e', icone: 'emissao' },
  { path: '/relatorios', rotulo: 'Relatórios', icone: 'relatorio' },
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
    { path: '/emissoes/:sub?', component: () => import('./views/Emissoes.vue') },
    { path: '/nfse', redirect: '/emissoes' },
    { path: '/dfe/:sub?', component: () => import('./views/Dfe.vue') },
    { path: '/relatorios', component: () => import('./views/Relatorios.vue') },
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

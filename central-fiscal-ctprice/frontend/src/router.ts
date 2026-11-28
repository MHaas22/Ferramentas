import { createRouter, createWebHashHistory } from 'vue-router'
import { moduloDfe, sessao } from './store'

export const ABAS: { path: string; rotulo: string; icone: string; alias?: string[] }[] = [
  { path: '/painel', rotulo: 'Painel', icone: 'painel' },
  { path: '/cadastros', rotulo: 'Cadastros', icone: 'cadastros' },
  { path: '/nfse', rotulo: 'NFS-e', icone: 'recorrencia', alias: ['/emissoes', '/recorrencias'] },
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
    { path: '/recorrencias/:sub?', component: () => import('./views/Recorrencias.vue') },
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
})

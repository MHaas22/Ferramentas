<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from './components/Icon.vue'
import AvisosNotas from './components/AvisosNotas.vue'
import { ABAS, abaLiberada } from './router'
import { api } from './api'
import { avisos, empresaAtual, pode, sessao, trocarEmpresa, moduloDfe } from './store'

const route = useRoute()
const router = useRouter()
const logado = computed(() => !!sessao.usuario && route.path !== '/login' && !route.meta.solta)
const abas = computed(() => ABAS.filter(a => (!['/administracao', '/automacao'].includes(a.path) || pode.admin()) && abaLiberada(a.path)))
const ativa = (p: string) => route.path.startsWith(p) || !!ABAS.find(a => a.path === p)?.alias?.some(x => route.path.startsWith(x))
const chave = ref(0)
const sistema = ref<any>(null)

const pausa = ref(false)
async function carregarStatus() {
  if (!sessao.usuario || !sessao.empresaId) return
  try { sistema.value = await api.get('/api/sistema/status') } catch { sistema.value = null }
  try { pausa.value = (await api.get('/api/sistema/pausa')).ativa } catch { pausa.value = false }
}
watch(() => route.path, carregarStatus)
watch(() => [sessao.usuario?.id, sessao.empresaId], carregarStatus, { immediate: true })

function mudarEmpresa(e: Event) {
  trocarEmpresa((e.target as HTMLSelectElement).value)
  chave.value++
}
async function sair() {
  try { await api.post('/api/auth/logout') } catch { /* ignore */ }
  sessao.usuario = null
  router.push('/login')
}
function teclado(e: KeyboardEvent, i: number) {
  const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0
  if (!d) return
  const n = abas.value[(i + d + abas.value.length) % abas.value.length]
  router.push(n.path)
  ;(document.querySelector(`[data-tab="${n.path}"]`) as HTMLElement | null)?.focus()
}
</script>

<template>
  <header class="ct-header" :class="{ app: logado }"><img src="/brand/ct-header.jpg" alt="CT Price Organização Contábil"></header>

  <nav v-if="logado" class="ct-nav" role="tablist" aria-label="Seções do emissor">
    <button v-for="(a, i) in abas" :key="a.path" class="ct-tab" role="tab" :data-tab="a.path"
            :aria-selected="ativa(a.path)" :tabindex="ativa(a.path) ? 0 : -1"
            @click="router.push(a.path)" @keydown="teclado($event, i)">
      <Icon :nome="a.icone" />{{ a.rotulo }}
    </button>
    <div class="nav-dir">
      <span v-if="pausa" class="selo-amb producao" title="Nenhuma transmissão está sendo feita">Pausa geral</span>
      <span v-if="sistema" class="selo-amb" :class="sistema.producao_habilitada ? 'producao' : sistema.homologacao_habilitada ? 'homologacao' : 'simulado'"
            :title="'Servidor: ' + sistema.app_env">
        {{ sistema.producao_habilitada ? 'Produção habilitada' : sistema.homologacao_habilitada ? 'Homologação' : 'Simulação' }}
      </span>
      <select v-if="(sessao.usuario?.empresas.length || 0) > 1" :value="sessao.empresaId" aria-label="Empresa" @change="mudarEmpresa">
        <option v-for="e in sessao.usuario!.empresas" :key="e.id" :value="e.id">{{ e.nome }}</option>
      </select>
      <span class="usuario hidden xl:inline">{{ sessao.usuario?.nome }} · {{ empresaAtual()?.role }}</span>
      <button class="nav-btn" type="button" @click="sair"><Icon nome="sair" />Sair</button>
    </div>
  </nav>

  <main class="ct-main">
    <router-view :key="chave" />
  </main>
  <footer class="ct-foot">CT Price Organização Contábil · Campo Grande/MS</footer>

  <AvisosNotas v-if="logado" />
  <div class="toasts" aria-live="polite">
    <div v-for="a in avisos" :key="a.id" class="toast" :class="a.tipo">{{ a.texto }}</div>
  </div>
</template>

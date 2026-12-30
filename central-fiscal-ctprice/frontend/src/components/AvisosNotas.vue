<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { sessao } from '../store'
import { classeAviso, textoAviso, tituloAviso, type AvisoNota } from '../avisosNotas'

// Avisa em qualquer tela da Central quando uma nota é autorizada/rejeitada ou o cancelamento é homologado/recusado.
const INTERVALO = 15000
const router = useRouter()
const lista = ref<(AvisoNota & { id: string })[]>([])
let timer: number | undefined
let tituloOriginal = document.title

const chaveDesde = () => `ct-avisos-desde:${sessao.empresaId}`
function lerDesde(): string | null { try { return localStorage.getItem(chaveDesde()) } catch { return null } }
function gravarDesde(v: string) { try { localStorage.setItem(chaveDesde(), v) } catch { /* sem storage: só nesta aba */ } }

let desdeMemoria: string | null = null
async function verificar() {
  if (!sessao.usuario || !sessao.empresaId) return
  const desde = lerDesde() || desdeMemoria || new Date().toISOString()
  try {
    const r = await api.get(`/api/notificacoes?desde=${encodeURIComponent(desde)}`)
    desdeMemoria = r.agora
    gravarDesde(r.agora)
    for (const a of r.itens as AvisoNota[]) {
      const id = `${a.tipo}:${a.job_id}:${a.quando}`
      if (lista.value.some(x => x.id === id)) continue
      lista.value.push({ ...a, id })
      if (lista.value.length > 6) lista.value.shift()
      try {
        if ('Notification' in window && Notification.permission === 'granted' && document.hidden)
          new Notification(tituloAviso(a), { body: textoAviso(a), tag: id })
      } catch { /* navegador sem suporte */ }
    }
    if (lista.value.length && document.hidden) document.title = `(${lista.value.length}) ${tituloOriginal}`
  } catch { /* sem rede: tenta de novo no próximo ciclo */ }
}

function fechar(id: string) {
  lista.value = lista.value.filter(x => x.id !== id)
  if (!lista.value.length) document.title = tituloOriginal
}
function abrir(a: AvisoNota & { id: string }) {
  fechar(a.id)
  router.push({ path: a.tipo === 'pedido' ? '/emissoes/pedidos' : '/emissoes', query: { abrir: a.job_id } })
}
const podePedir = () => 'Notification' in window && Notification.permission === 'default'
async function pedirPermissao() { try { await Notification.requestPermission() } catch { /* ignora */ } }
function visivel() { if (!document.hidden) document.title = lista.value.length ? tituloOriginal : document.title }

watch(() => [sessao.usuario?.id, sessao.empresaId], () => {
  window.clearInterval(timer)
  lista.value = []
  desdeMemoria = null
  tituloOriginal = document.title.replace(/^\(\d+\) /, '')
  if (sessao.usuario && sessao.empresaId) {
    verificar()
    timer = window.setInterval(verificar, INTERVALO)
  }
}, { immediate: true })
document.addEventListener('visibilitychange', visivel)
onBeforeUnmount(() => { window.clearInterval(timer); document.removeEventListener('visibilitychange', visivel) })
</script>

<template>
  <div v-if="lista.length" class="avisos-notas" role="status" aria-live="polite">
    <div v-for="a in lista" :key="a.id" class="aviso-nota" :class="classeAviso(a)">
      <div class="aviso-nota__topo">
        <b>{{ tituloAviso(a) }}</b>
        <button class="aviso-nota__x" type="button" aria-label="Fechar aviso" @click="fechar(a.id)">×</button>
      </div>
      <p v-if="textoAviso(a)">{{ textoAviso(a) }}</p>
      <div class="aviso-nota__acoes">
        <button class="ct-btn sm" type="button" @click="abrir(a)">{{ a.tipo === 'pedido' ? 'Abrir o pedido' : 'Abrir a nota' }}</button>
        <button v-if="podePedir()" class="ct-btn sm" type="button" title="Mostra o aviso também quando a Central estiver em outra aba"
                @click="pedirPermissao">Avisar fora da aba</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.avisos-notas { position: fixed; top: 16px; right: 16px; display: grid; gap: 10px; z-index: 70; width: min(380px, calc(100vw - 32px)) }
.aviso-nota { background: var(--ct-card); border: 1px solid var(--ct-line); border-left: 6px solid var(--ct-ok); border-radius: 10px;
  padding: 12px 14px; box-shadow: 0 10px 28px rgba(0,0,0,.2) }
.aviso-nota.erro { border-left-color: var(--ct-bad) }
.aviso-nota__topo { display: flex; justify-content: space-between; align-items: start; gap: 8px }
.aviso-nota p { margin: 4px 0 0; font-size: 13px; word-break: break-word }
.aviso-nota__acoes { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px }
.aviso-nota__x { background: none; border: 0; font-size: 20px; line-height: 1; cursor: pointer; color: inherit }
</style>

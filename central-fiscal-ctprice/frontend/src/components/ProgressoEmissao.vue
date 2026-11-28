<script setup lang="ts">
// Barra de processamento: acompanha as notas encaminhadas até cada uma ser autorizada, rejeitada ou descartada.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api } from '../api'
import { resumir } from '../progresso'
import StatusChip from './StatusChip.vue'
import { brl, dataHoraBR } from '../format'

const props = defineProps<{ ids: string[] }>()
const emit = defineEmits<{ fechar: []; problemas: []; mudou: [] }>()
const itens = ref<any[]>([])
const LIMITE_MS = 15 * 60 * 1000
let timer: number | undefined, inicio = Date.now(), ultimo = ''
const resumo = computed(() => resumir(itens.value.map(i => i.status)))
const expirou = ref(false)
const agora = () => new Date()

async function atualizar() {
  if (!props.ids.length) return
  try {
    itens.value = (await api.post('/api/emissoes/situacao', { ids: props.ids })).itens
    const assinatura = itens.value.map(i => i.status).join()
    if (assinatura !== ultimo) { ultimo = assinatura; emit('mudou') }
  } catch { /* tenta de novo no próximo ciclo */ }
  if (resumo.value.terminou) return parar()
  if (Date.now() - inicio > LIMITE_MS) { expirou.value = true; return parar() }
  timer = window.setTimeout(atualizar, 3000)
}
function parar() { clearTimeout(timer); timer = undefined }
function reiniciar() { parar(); inicio = Date.now(); expirou.value = false; ultimo = ''; atualizar() }
watch(() => props.ids.join(), reiniciar, { immediate: true })
onBeforeUnmount(parar)
const agendadaFutura = (i: any) => i.agendado_para && new Date(i.agendado_para) > agora()
</script>

<template>
  <div class="progresso" role="status" aria-live="polite">
    <div class="progresso-topo">
      <b>{{ resumo.terminou ? 'Processamento concluído' : 'Processando as notas encaminhadas…' }}</b>
      <span>{{ resumo.concluidas }} de {{ resumo.total || ids.length }} ({{ resumo.pct }}%)</span>
    </div>
    <div class="progresso-barra" :aria-valuenow="resumo.pct" aria-valuemin="0" aria-valuemax="100" role="progressbar">
      <div class="seg ok" :style="{ width: (resumo.total ? resumo.por.autorizada / resumo.total * 100 : 0) + '%' }"></div>
      <div class="seg bad" :style="{ width: (resumo.total ? resumo.por.problema / resumo.total * 100 : 0) + '%' }"></div>
      <div class="seg neutro" :style="{ width: (resumo.total ? resumo.por.descartada / resumo.total * 100 : 0) + '%' }"></div>
      <div v-if="!resumo.terminou" class="seg andando"></div>
    </div>
    <div class="progresso-legenda">
      <span><i class="ok"></i>Autorizadas: {{ resumo.por.autorizada }}</span>
      <span><i class="bad"></i>Com problema: {{ resumo.por.problema }}</span>
      <span v-if="resumo.por.fila"><i class="fila"></i>Na fila: {{ resumo.por.fila }}</span>
      <span v-if="resumo.por.consulta"><i class="fila"></i>Consultando na SEFIN: {{ resumo.por.consulta }}</span>
      <span v-if="resumo.por.aprovacao"><i class="fila"></i>Aguardando aprovação: {{ resumo.por.aprovacao }}</span>
      <span v-if="resumo.por.descartada"><i class="neutro"></i>Descartadas: {{ resumo.por.descartada }}</span>
    </div>
    <p v-if="expirou" class="ajuda">As notas que faltam continuam na fila. Acompanhe pela lista ou clique em Atualizar.</p>
    <details class="mt-2">
      <summary>Ver nota a nota</summary>
      <ul class="progresso-itens">
        <li v-for="i in itens" :key="i.id">
          <span>{{ i.tomador }} · {{ brl(i.valor) }}</span>
          <span><StatusChip :status="i.status" /><small v-if="i.status === 'pendente' && agendadaFutura(i)"> agendada para {{ dataHoraBR(i.agendado_para) }}</small></span>
          <small v-if="['rejeitado', 'bloqueado'].includes(i.status) && i.status_motivo" class="motivo">{{ i.status_motivo }}</small>
        </li>
      </ul>
    </details>
    <div class="ct-actions mt-2">
      <button v-if="resumo.por.problema" class="ct-btn sm" @click="emit('problemas')">Ver as com problema</button>
      <button v-if="expirou" class="ct-btn sm" @click="reiniciar">Atualizar</button>
      <button class="ct-btn sm" @click="emit('fechar')">{{ resumo.terminou ? 'Fechar' : 'Ocultar' }}</button>
    </div>
  </div>
</template>

<style scoped>
.progresso { border: 1px solid var(--ct-line); border-radius: 12px; padding: 14px 16px; margin-bottom: 16px; background: var(--ct-card) }
.progresso-topo { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; font-size: 14px }
.progresso-barra { position: relative; display: flex; height: 12px; border-radius: 999px; background: var(--ct-line); overflow: hidden }
.seg { height: 100%; transition: width .4s ease }
.seg.ok, i.ok { background: var(--ct-ok) }
.seg.bad, i.bad { background: var(--ct-bad) }
.seg.neutro, i.neutro { background: var(--ct-muted) }
i.fila { background: var(--ct-line); border: 1px solid var(--ct-muted) }
.seg.andando { flex: 1; background: linear-gradient(90deg, transparent, var(--ct-mint), transparent); background-size: 200% 100%; animation: andar 1.4s linear infinite; opacity: .6 }
@keyframes andar { from { background-position: 200% 0 } to { background-position: -200% 0 } }
@media (prefers-reduced-motion: reduce) { .seg.andando { animation: none } }
.progresso-legenda { display: flex; flex-wrap: wrap; gap: 6px 16px; margin-top: 8px; font-size: 13px; color: var(--ct-muted) }
.progresso-legenda i { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 6px; vertical-align: -1px }
.progresso-itens { list-style: none; padding: 0; margin: 8px 0 0; display: grid; gap: 6px; font-size: 13px }
.progresso-itens li { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 12px; border-bottom: 1px dashed var(--ct-line); padding-bottom: 6px }
.progresso-itens .motivo { flex-basis: 100%; color: var(--ct-bad) }
summary { cursor: pointer; font-size: 13px }
</style>

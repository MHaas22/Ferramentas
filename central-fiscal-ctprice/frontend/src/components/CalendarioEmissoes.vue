<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../api'
import CtCard from './CtCard.vue'
import { brl, STATUS } from '../format'
import { falha } from '../store'
import { hojeNoFuso, montarCalendario, NOMES_MES, resumoMes, type DiaCalendario, type ItemPrevia } from '../calendario'

const hoje = ref(hojeNoFuso())
const ano = ref(Number(hoje.value.slice(0, 4)))
const mes = ref(Number(hoje.value.slice(5, 7)))
const itens = ref<ItemPrevia[]>([])
const carregando = ref(false)
const selecionado = ref<string | null>(null)
let timer: number | undefined

async function carregar() {
  carregando.value = true
  try {
    const r: any = await api.get(`/api/recorrencias/previa/mensal?ano=${ano.value}&mes=${mes.value}`)
    itens.value = r.itens || []
    hoje.value = hojeNoFuso(r.fuso || undefined)
  } catch (e) { falha(e) } finally { carregando.value = false }
}
function mudarMes(delta: number) {
  let m = mes.value + delta, a = ano.value
  if (m < 1) { m = 12; a-- } else if (m > 12) { m = 1; a++ }
  mes.value = m; ano.value = a; selecionado.value = null
  carregar()
}
function mesAtual() {
  ano.value = Number(hoje.value.slice(0, 4)); mes.value = Number(hoje.value.slice(5, 7)); selecionado.value = null
  carregar()
}
onMounted(() => { carregar(); timer = window.setInterval(carregar, 60000) })
onBeforeUnmount(() => clearInterval(timer))

const semanas = computed(() => montarCalendario(ano.value, mes.value, itens.value, hoje.value))
const resumo = computed(() => resumoMes(itens.value))
const diaSel = computed<DiaCalendario | null>(() => semanas.value.flat().find((d) => d?.iso === selecionado.value) || null)
const titulo = computed(() => { const n = NOMES_MES[mes.value - 1]; return `${n[0].toUpperCase()}${n.slice(1)} de ${ano.value}` })
const situacao = (it: ItemPrevia) => it.job_status ? (STATUS[it.job_status]?.rotulo || it.job_status) : 'Programada'
const classeSit = (it: ItemPrevia) => it.job_status ? (STATUS[it.job_status]?.classe || 'st-neutro') : 'st-info'
function clicar(d: DiaCalendario | null) { if (d && (d.qtd || d.descartadas)) selecionado.value = selecionado.value === d.iso ? null : d.iso }
</script>

<template>
  <CtCard titulo="Calendário de emissões programadas" sub="Notas das recorrências ativas, por dia, no horário de Campo Grande." icone="calendario" class="cal-card">
    <div class="cal-topo">
      <div class="ct-actions">
        <button class="ct-btn sm" type="button" aria-label="Mês anterior" @click="mudarMes(-1)">‹</button>
        <b class="cal-mes">{{ titulo }}</b>
        <button class="ct-btn sm" type="button" aria-label="Próximo mês" @click="mudarMes(1)">›</button>
        <button class="ct-btn sm" type="button" @click="mesAtual">Hoje</button>
      </div>
      <div class="cal-resumo" aria-live="polite">
        <span><b>{{ resumo.qtd }}</b> programadas</span>
        <span><b>{{ resumo.automaticas }}</b> automáticas</span>
        <span><b>{{ resumo.aprovacao }}</b> com aprovação</span>
        <span><b>{{ resumo.pendentes }}</b> a gerar</span>
        <span><b>{{ brl(resumo.valor) }}</b> no mês</span>
      </div>
    </div>

    <div class="cal" role="grid" :aria-busy="carregando">
      <div v-for="s in ['Dom', 'Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb']" :key="s" class="cal-dow" role="columnheader">{{ s }}</div>
      <template v-for="(sem, i) in semanas" :key="i">
        <button v-for="(d, j) in sem" :key="`${i}-${j}`" type="button" class="cal-dia" role="gridcell"
          :class="{ vazio: !d, tem: d && (d.qtd || d.descartadas), hoje: d?.hoje, passado: d?.passado, sel: d && d.iso === selecionado }"
          :disabled="!d || (!d.qtd && !d.descartadas)" :title="d && d.qtd ? `${d.qtd} nota(s) · ${brl(d.valor)}` : ''" @click="clicar(d)">
          <template v-if="d">
            <span class="cal-num">{{ d.dia }}</span>
            <span v-if="d.qtd" class="cal-qtd">{{ d.qtd }} {{ d.qtd === 1 ? 'nota' : 'notas' }}</span>
            <span v-if="d.qtd" class="cal-val">{{ brl(d.valor) }}</span>
            <span v-if="d.aprovacao" class="cal-aprov">{{ d.aprovacao }} p/ aprovar</span>
            <span v-if="d.descartadas" class="cal-desc">{{ d.descartadas }} descartada{{ d.descartadas > 1 ? 's' : '' }}</span>
          </template>
        </button>
      </template>
    </div>

    <div v-if="diaSel" class="mt-4">
      <p v-if="diaSel.descartadas" class="ct-warn mb-2" style="font-weight:600">{{ diaSel.descartadas }} nota(s) deste dia foram descartadas e não serão emitidas. Para emitir, use Reprogramar em NFS-e › Prévia do mês (ou na nota, em Fila de emissão › Canceladas).</p>
      <b>{{ diaSel.iso.slice(8, 10) }}/{{ diaSel.iso.slice(5, 7) }}: {{ diaSel.qtd }} {{ diaSel.qtd === 1 ? 'nota' : 'notas' }} · {{ brl(diaSel.valor) }}</b>
      <div class="ct-table-wrap mt-2">
        <table class="ct-table">
          <thead><tr><th>Hora</th><th>Tomador</th><th>Modo</th><th>Situação</th><th class="n">Valor</th></tr></thead>
          <tbody>
            <tr v-for="(it, k) in diaSel.itens" :key="k">
              <td>{{ it.hora }}</td>
              <td>{{ it.tomador }}<br><small style="color:var(--ct-muted)">{{ it.emissor }}</small></td>
              <td>{{ it.modo === 'automatico' ? 'Automática' : 'Com aprovação' }}</td>
              <td><span class="ct-chip st" :class="classeSit(it)">{{ situacao(it) }}</span></td>
              <td class="n">{{ brl(it.valor) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <p v-else-if="!resumo.qtd && !carregando" class="text-sm mt-3" style="color:var(--ct-muted)">Nenhuma nota programada neste mês.</p>
    <p v-else class="text-sm mt-3" style="color:var(--ct-muted)">Clique num dia com notas para ver a lista.</p>
    <div class="ct-actions mt-3"><router-link class="ct-btn sm" :to="{ path: '/cadastros/programacoes', query: { ver: 'previa' } }">Abrir prévia completa</router-link></div>
  </CtCard>
</template>

<style scoped>
.cal-card { grid-column: 1 / -1 }
.cal-topo { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 10px; align-items: center; margin-bottom: 12px }
.cal-mes { min-width: 150px; text-align: center }
.cal-resumo { display: flex; flex-wrap: wrap; gap: 6px 14px; font-size: 13px; color: var(--ct-muted) }
.cal-resumo b { color: var(--ct-green-900); font-variant-numeric: tabular-nums }
.cal { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px }
.cal-dow { font-size: 12px; font-weight: 700; color: var(--ct-muted); text-align: center; padding: 2px 0 }
.cal-dia { min-height: 74px; border: 1px solid var(--ct-line); border-radius: 8px; background: var(--ct-card); padding: 4px 6px;
  display: flex; flex-direction: column; align-items: flex-start; gap: 1px; text-align: left; font: inherit; color: inherit; cursor: default; overflow: hidden }
.cal-dia.vazio { border: 0; background: transparent }
.cal-dia.passado { opacity: .6 }
.cal-dia.tem { cursor: pointer; border-color: var(--ct-green-700, #2e7d32); background: color-mix(in srgb, var(--ct-green-700, #2e7d32) 8%, var(--ct-card)) }
.cal-dia.hoje { box-shadow: inset 0 0 0 2px var(--ct-green-900, #1b5e20) }
.cal-dia.sel { background: color-mix(in srgb, var(--ct-green-700, #2e7d32) 20%, var(--ct-card)) }
.cal-num { font-size: 12px; font-weight: 700 }
.cal-qtd { font-size: 13px; font-weight: 700; color: var(--ct-green-900) }
.cal-val { font-size: 11px; color: var(--ct-muted); font-variant-numeric: tabular-nums; white-space: nowrap }
.cal-desc { font-size: 10px; color: var(--ct-bad, #b00020); font-weight: 600 }
.cal-aprov { font-size: 10px; color: var(--ct-warn, #b26a00); font-weight: 600 }
@media (max-width: 640px) {
  .cal-dia { min-height: 48px; padding: 3px }
  .cal-val, .cal-desc { font-size: 10px; color: var(--ct-bad, #b00020); font-weight: 600 }
.cal-aprov { display: none }
  .cal-qtd { font-size: 11px }
}
</style>

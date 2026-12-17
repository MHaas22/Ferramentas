<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { api, qs } from '../api'
import CtCard from '../components/CtCard.vue'
import Icon from '../components/Icon.vue'
import Modal from '../components/Modal.vue'
import { brl, competenciaBR, dataBR } from '../format'
import { falha, liberado, moduloDfe } from '../store'
import { abaLiberada } from '../router'

// Botão de cada alerta: leva à tela onde ele se resolve (só se o usuário tem acesso a ela)
const linkDoAlerta = (a: any) => (a.link && abaLiberada(String(a.link).split('?')[0]) ? a.link : '')

const d = ref<any>(null)
let timer: number | undefined
async function carregar() {
  try { d.value = await api.get('/api/dashboard') } catch (e) { falha(e) }
  carregarDatas()
}

// Datas em que há notas a emitir (deste mês e do próximo), sem calendário
const previas = ref<any[]>([])
async function carregarDatas() {
  if (!liberado('recorrencias')) return
  const h = new Date(), meses = [[h.getFullYear(), h.getMonth() + 1], h.getMonth() === 11 ? [h.getFullYear() + 1, 1] : [h.getFullYear(), h.getMonth() + 2]]
  try { previas.value = await Promise.all(meses.map(([ano, mes]) => api.get('/api/recorrencias/previa/mensal' + qs({ ano, mes })))) } catch { /* sem acesso */ }
}
const hojeIso = new Date().toLocaleDateString('sv-SE', { timeZone: 'America/Campo_Grande' })
const datas = computed(() => {
  const por: Record<string, { data: string; qtd: number; total: number; pendentes: number }> = {}
  for (const pv of previas.value) for (const it of pv.itens) {
    if (it.pulada || it.descartada || it.data < hojeIso || ['autorizado', 'cancelado'].includes(it.job_status)) continue
    const x = (por[it.data] ||= { data: it.data, qtd: 0, total: 0, pendentes: 0 })
    x.qtd++; x.total += Number(it.valor)
    if (it.modo !== 'automatico') x.pendentes++
  }
  return Object.values(por).sort((a, b) => a.data.localeCompare(b.data))
})
const SEMANA = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb']
const diaSemana = (iso: string) => SEMANA[new Date(iso + 'T12:00:00').getDay()]
onMounted(() => { carregar(); timer = window.setInterval(carregar, 60000) })
onBeforeUnmount(() => clearInterval(timer))
const n = (k: string) => d.value?.por_status?.[k] || 0
// Alerta único de certificados: a lista abre numa janela flutuante
const verCerts = ref(false)
const certsAlerta = computed(() => (d.value?.certificados || []).filter((c: any) => c.alerta))
</script>

<template>
 <div class="painel">
  <div v-if="d?.pausa_geral" class="ct-alert">PAUSA GERAL ATIVA — nenhuma transmissão está sendo feita (Administração › Sistema).</div>
  <section v-if="d" class="kpis" aria-label="Indicadores">
    <div class="kpi"><span>Autorizadas</span><b>{{ n('autorizado') }}</b></div>
    <div class="kpi"><span>Pendentes na fila</span><b>{{ n('pendente') + n('transmitindo') }}</b></div>
    <div class="kpi aviso"><span>Aguardando aprovação</span><b>{{ n('aguardando_aprovacao') }}</b></div>
    <div class="kpi erro"><span>Rejeitadas</span><b>{{ n('rejeitado') }}</b></div>
    <div class="kpi erro"><span>Bloqueadas / incertas</span><b>{{ n('bloqueado') + n('resultado_incerto') }}</b></div>
  </section>
  <section v-if="d && moduloDfe()" class="kpis" aria-label="Indicadores NF-e e NFC-e">
    <div class="kpi"><span>NF-e autorizadas</span><b>{{ d.dfe_por_status['55:autorizado'] || 0 }}</b></div>
    <div class="kpi"><span>NFC-e autorizadas</span><b>{{ d.dfe_por_status['65:autorizado'] || 0 }}</b></div>
    <div class="kpi aviso"><span>DF-e para aprovar</span><b>{{ ['55','65'].reduce((s, m) => s + (d.dfe_por_status[m + ':aguardando_aprovacao'] || 0), 0) }}</b></div>
    <div class="kpi aviso"><span>Contingência offline</span><b>{{ d.dfe_por_status['65:contingencia_offline'] || 0 }}</b></div>
    <div class="kpi"><span>NF-e/NFC-e no mês</span><b style="font-size:19px">{{ brl(d.dfe_autorizado_mes) }}</b></div>
  </section>

  <section v-if="d" class="painel-grid">
    <CtCard class="c-datas" titulo="Datas de emissão" sub="Dias em que há notas programadas a emitir (este mês e o próximo)." icone="calendario">
      <ul v-if="datas.length" class="datas">
        <li v-for="x in datas" :key="x.data" :class="{ hoje: x.data === hojeIso }">
          <b>{{ dataBR(x.data) }}</b><small>{{ diaSemana(x.data) }}</small>
          <span>{{ x.qtd }} nota(s)<template v-if="x.pendentes"> · {{ x.pendentes }} com aprovação</template></span>
          <b class="n">{{ brl(x.total) }}</b></li>
      </ul>
      <div v-else class="ct-info"><Icon nome="check" /><span>Nenhuma nota programada a emitir.</span></div>
    </CtCard>

    <CtCard class="c-fat" titulo="Faturamento NFS-e do mês" :sub="`Competência ${competenciaBR(d.competencia)} · valores dos documentos`" icone="dinheiro">
      <div class="ct-total"><span>Total autorizado</span><b>{{ brl(d.faturamento_mes.autorizado) }}</b></div>
      <div class="ct-kv">
        <div><span>Cancelado</span><b>{{ brl(d.faturamento_mes.cancelado) }}</b></div>
        <div><span>Em processamento</span><b>{{ brl(d.faturamento_mes.pendente) }}</b></div>
      </div>
    </CtCard>

    <CtCard class="c-alertas" titulo="Alertas" sub="Situações que pedem atenção." icone="alerta">
      <div v-if="!d.alertas.length" class="ct-info"><Icon nome="check" /><span>Tudo em ordem. Worker ativo e fila sem pendências críticas.</span></div>
      <ul v-else class="grid gap-2">
        <li v-for="(a, i) in d.alertas" :key="i" class="alerta" :class="a.nivel === 'erro' ? 'ct-alert' : 'ct-warn'">
          <span>{{ a.texto }}</span>
          <button v-if="a.tipo === 'certificados'" type="button" class="ct-btn sm" @click="verCerts = true">{{ a.acao }} →</button>
          <router-link v-else-if="linkDoAlerta(a)" :to="linkDoAlerta(a)" class="ct-btn sm">{{ a.acao || 'Abrir' }} →</router-link>
        </li>
      </ul>
      <p class="text-sm mt-3" style="color:var(--ct-muted)">
        Worker de emissão: <b :style="{ color: d.worker_ativo ? 'var(--ct-ok)' : 'var(--ct-bad)' }">{{ d.worker_ativo ? 'ativo' : 'sem sinal' }}</b>
      </p>
    </CtCard>
  </section>

  <Modal v-if="verCerts" :titulo="`Certificados vencendo (${certsAlerta.length})`" largo @fechar="verCerts = false">
    <div class="ct-table-wrap">
      <table class="ct-table">
        <thead><tr><th>Emissor</th><th>Validade</th><th class="n">Dias</th><th></th></tr></thead>
        <tbody>
          <tr v-for="c in certsAlerta" :key="c.issuer_id + c.validade"><td>{{ c.emissor }}</td><td>{{ dataBR(c.validade) }}</td>
            <td class="n"><span class="ct-chip st" :class="c.dias < 0 ? 'st-erro' : 'st-aviso'">{{ c.dias < 0 ? 'vencido' : c.dias }}</span></td>
            <td><router-link class="ct-btn sm" :to="`/cadastros/emissores?certificado=${c.issuer_id}`" @click="verCerts = false">Trocar certificado</router-link></td></tr>
          <tr v-if="!certsAlerta.length"><td colspan="4" class="vazio">Nenhum certificado vencendo.</td></tr>
        </tbody>
      </table>
    </div>
  </Modal>
 </div>
</template>

<style scoped>
/* Tela inicial compacta: indicadores menores e quadros mais baixos, em grade equilibrada
   (Alertas à esquerda, ocupando a altura; Faturamento e Datas empilhados à direita). */
.painel { display: grid; gap: 14px }
.painel .kpis { grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px }
.painel .kpi { padding: 10px 14px; border-radius: 10px }
.painel .kpi span { font-size: 12.5px }
.painel .kpi b { font-size: 21px; margin-top: 0 }
.painel-grid { display: grid; gap: 14px; align-items: start;
  grid-template-columns: minmax(0, 7fr) minmax(0, 5fr); grid-template-areas: "alertas fat" "alertas datas" }
.c-alertas { grid-area: alertas; align-self: stretch }
.c-fat { grid-area: fat }
.c-datas { grid-area: datas }
@media (max-width: 900px) { .painel-grid { grid-template-columns: minmax(0, 1fr); grid-template-areas: "alertas" "fat" "datas" } }
.painel :deep(.ct-card) { padding: 18px 20px }
.painel :deep(.ct-card-head) { gap: 12px; margin-bottom: 14px }
.painel :deep(.ct-ic) { width: 42px; height: 42px; border-radius: 10px }
.painel :deep(.ct-ic svg) { width: 22px; height: 22px }
.painel :deep(.ct-card-title) { font-size: 17px }
.painel :deep(.ct-card-sub) { font-size: 13.5px; margin-top: 2px }
.painel :deep(.ct-info) { margin-top: 0; padding: 10px 14px; font-size: 14px }
.painel :deep(.ct-total) { margin-top: 0; padding: 12px 16px }
.painel :deep(.ct-total b) { font-size: 24px }
.painel :deep(.ct-kv) { margin-top: 10px; gap: 8px }
.painel :deep(.ct-kv div) { padding: 8px 12px }
.painel :deep(.ct-kv b) { font-size: 16px }
.alerta { padding: 9px 12px; font-size: 14px }
.alerta .ct-btn.sm { min-height: 32px; padding: 4px 12px; font-size: 13px }
.datas { max-height: 248px; overflow-y: auto }
.alerta { display: flex; align-items: center; justify-content: space-between; gap: 12px; font-weight: 600 }
.alerta .ct-btn { flex-shrink: 0; white-space: nowrap }
.datas { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px }
.datas li { display: grid; grid-template-columns: 92px 34px 1fr auto; gap: 8px; align-items: center; padding: 6px 10px;
  border: 1px solid var(--ct-line, #e2e8e4); border-radius: 8px; font-size: 13.5px }
.datas li small { color: var(--ct-muted) }
.datas li.hoje { border-color: var(--ct-green-700, #2f7d4f); background: color-mix(in srgb, var(--ct-ok, #2f7d4f) 8%, transparent) }
</style>

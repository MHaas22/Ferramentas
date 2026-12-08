<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref } from 'vue'
import { api } from '../api'
import CtCard from '../components/CtCard.vue'
import CalendarioEmissoes from '../components/CalendarioEmissoes.vue'
import Icon from '../components/Icon.vue'
import { brl, competenciaBR, dataBR, dataHoraBR } from '../format'
import { falha, moduloDfe } from '../store'

const d = ref<any>(null)
let timer: number | undefined
async function carregar() {
  try { d.value = await api.get('/api/dashboard') } catch (e) { falha(e) }
}
onMounted(() => { carregar(); timer = window.setInterval(carregar, 60000) })
onBeforeUnmount(() => clearInterval(timer))
const n = (k: string) => d.value?.por_status?.[k] || 0
</script>

<template>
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

  <section v-if="d" class="ct-grid">
    <CalendarioEmissoes />

    <CtCard titulo="Faturamento NFS-e do mês" :sub="`Competência ${competenciaBR(d.competencia)} · valores dos documentos`" icone="dinheiro">
      <div class="ct-total"><span>Total autorizado</span><b>{{ brl(d.faturamento_mes.autorizado) }}</b></div>
      <div class="ct-kv">
        <div><span>Cancelado</span><b>{{ brl(d.faturamento_mes.cancelado) }}</b></div>
        <div><span>Em processamento</span><b>{{ brl(d.faturamento_mes.pendente) }}</b></div>
      </div>
    </CtCard>

    <CtCard titulo="Alertas" sub="Situações que pedem atenção." icone="alerta">
      <div v-if="!d.alertas.length" class="ct-info"><Icon nome="check" /><span>Tudo em ordem. Worker ativo e fila sem pendências críticas.</span></div>
      <ul v-else class="grid gap-2">
        <li v-for="(a, i) in d.alertas" :key="i" :class="a.nivel === 'erro' ? 'ct-alert' : 'ct-warn'" style="font-weight:600">{{ a.texto }}</li>
      </ul>
      <p class="text-sm mt-3" style="color:var(--ct-muted)">
        Worker de emissão: <b :style="{ color: d.worker_ativo ? 'var(--ct-ok)' : 'var(--ct-bad)' }">{{ d.worker_ativo ? 'ativo' : 'sem sinal' }}</b>
      </p>
    </CtCard>

    <CtCard titulo="Próximas emissões" sub="Programações ativas, no horário de Campo Grande." icone="relogio">
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Quando</th><th>Tomador</th><th class="n">Valor</th></tr></thead>
          <tbody>
            <tr v-for="(p, i) in d.proximas" :key="i"><td>{{ dataHoraBR(p.quando) }}</td><td>{{ p.tomador }}<br><small style="color:var(--ct-muted)">{{ p.emissor }}</small></td><td class="n">{{ brl(p.valor) }}</td></tr>
            <tr v-if="!d.proximas.length"><td colspan="3" class="vazio">Nenhuma emissão programada.</td></tr>
          </tbody>
        </table>
      </div>
      <div class="ct-actions mt-4"><router-link class="ct-btn sm" :to="{ path: '/cadastros/programacoes', query: { ver: 'previa' } }">Ver prévia do mês</router-link></div>
    </CtCard>

    <CtCard titulo="Certificados digitais" sub="Vencimento dos certificados A1 dos emissores." icone="certificado">
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Emissor</th><th>Validade</th><th class="n">Dias</th></tr></thead>
          <tbody>
            <tr v-for="(c, i) in d.certificados" :key="i"><td>{{ c.emissor }}</td><td>{{ dataBR(c.validade) }}</td>
              <td class="n"><span class="ct-chip st" :class="c.dias < 0 ? 'st-erro' : c.alerta ? 'st-aviso' : 'st-ok'">{{ c.dias }}</span></td></tr>
            <tr v-if="!d.certificados.length"><td colspan="3" class="vazio">Nenhum certificado enviado (no ambiente simulado não é necessário).</td></tr>
          </tbody>
        </table>
      </div>
    </CtCard>
  </section>
</template>

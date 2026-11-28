<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { api, baixar, qs } from '../api'
import CtCard from '../components/CtCard.vue'
import Aviso from '../components/Aviso.vue'
import Icon from '../components/Icon.vue'
import StatusChip from '../components/StatusChip.vue'
import { useEmissores } from '../comum'
import { AMBIENTE, MODELO, brl, dataHoraBR } from '../format'
import { falha, pode } from '../store'

const { emissores } = useEmissores()
const hoje = new Date()
const ini = new Date(hoje.getFullYear(), hoje.getMonth(), 1).toISOString().slice(0, 10)
const f = reactive({ modelo: '', issuer_id: '', de: ini, ate: hoje.toISOString().slice(0, 10), status: '', ambiente: '' })
const r = ref<any>(null)
let t: number | undefined
watch(f, () => { clearTimeout(t); t = window.setTimeout(async () => { try { r.value = await api.get('/api/relatorios/dfe' + qs(f)) } catch (e) { falha(e) } }, 250) },
  { deep: true, immediate: true })
const exp = (fmt: string) => baixar(`/api/relatorios/dfe.${fmt}` + qs(f), `relatorio-dfe.${fmt}`).catch(falha)
const zip = () => baixar('/api/relatorios/dfe-zip' + qs(f), 'documentos-dfe.zip').catch(falha)
const contabil = () => baixar('/api/relatorios/contabil.csv' + qs({ de: f.de, ate: f.ate, issuer_id: f.issuer_id }), `contabil-${f.de}-${f.ate}.csv`).catch(falha)
</script>
<template>
  <section class="ct-grid ct-grid--wide">
    <CtCard titulo="Filtros NF-e / NFC-e" sub="Período de emissão, modelo, empresa e situação." icone="busca">
      <div class="ct-fields">
        <div class="ct-field"><label>Modelo</label><select v-model="f.modelo" class="ct-select"><option value="">Todos</option><option value="55">NF-e</option><option value="65">NFC-e</option></select></div>
        <div class="ct-field"><label>Emissor</label><select v-model="f.issuer_id" class="ct-select"><option value="">Todos</option>
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>De</label><input v-model="f.de" class="ct-input" type="date"></div>
        <div class="ct-field"><label>Até</label><input v-model="f.ate" class="ct-input" type="date"></div>
        <div class="ct-field"><label>Situação</label><select v-model="f.status" class="ct-select"><option value="">Todas</option><option value="autorizado">Autorizadas</option>
          <option value="cancelado">Canceladas</option><option value="rejeitado,denegado">Rejeitadas/denegadas</option></select></div>
        <div class="ct-field"><label>Ambiente</label><select v-model="f.ambiente" class="ct-select"><option value="">Todos</option><option value="simulado">Simulado</option><option value="homologacao">Homologação</option><option value="producao">Produção</option></select></div>
      </div>
      <div class="ct-actions">
        <button class="ct-btn sm" @click="exp('xlsx')"><Icon nome="importar" />Excel</button>
        <button class="ct-btn sm" @click="exp('csv')"><Icon nome="importar" />CSV</button>
        <button v-if="pode.editar()" class="ct-btn sm" @click="zip"><Icon nome="importar" />ZIP dos XML</button>
        <button v-if="pode.editar()" class="ct-btn sm" @click="contabil"><Icon nome="importar" />Arquivo contábil</button>
      </div>
      <Aviso>O arquivo contábil reúne NFS-e e NF-e/NFC-e autorizadas e canceladas do período, no leiaute descrito em docs/INTEGRACAO_CONTABIL.md.</Aviso>
    </CtCard>
    <CtCard titulo="Totais" sub="Autorizado separado de cancelado, pendente e rejeitado." icone="dinheiro">
      <template v-if="r">
        <div class="ct-total"><span>Total autorizado</span><b>{{ brl(r.totais.autorizado) }}</b></div>
        <div class="ct-kv"><div><span>Cancelado</span><b>{{ brl(r.totais.cancelado) }}</b></div><div><span>Pendente</span><b>{{ brl(r.totais.pendente) }}</b></div>
          <div><span>Rejeitado/denegado</span><b>{{ brl(Number(r.totais.rejeitado) + Number(r.totais.denegado)) }}</b></div><div><span>Documentos</span><b>{{ r.quantidade }}</b></div></div>
      </template>
    </CtCard>
  </section>
  <section v-if="r" class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Documentos NF-e / NFC-e" sub="Somente documentos numerados." icone="emissao">
      <div class="ct-table-wrap"><table class="ct-table">
        <thead><tr><th>Modelo</th><th>Emissão</th><th>Emissor</th><th>Série/Nº</th><th>Destinatário</th><th class="n">Valor</th><th>Ambiente</th><th>Situação</th></tr></thead>
        <tbody><tr v-for="d in r.itens" :key="d.id"><td>{{ MODELO[d.modelo] }}</td><td>{{ dataHoraBR(d.dh_emi) }}</td><td>{{ d.emissor }}</td><td>{{ d.serie }}/{{ d.numero }}</td>
          <td>{{ d.destinatario_nome || 'Consumidor' }}</td><td class="n">{{ brl(d.valor_total) }}</td><td><span class="selo-amb" :class="d.ambiente">{{ AMBIENTE[d.ambiente] }}</span></td>
          <td><StatusChip :status="d.status" dfe /></td></tr>
          <tr v-if="!r.itens.length"><td colspan="8" class="vazio">Nenhum documento.</td></tr></tbody>
      </table></div>
    </CtCard>
  </section>
</template>

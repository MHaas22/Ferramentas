<script setup lang="ts">
import { reactive, ref } from 'vue'
import { api } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Aviso from '../../components/Aviso.vue'
import { useEmissores } from '../../comum'
import { AMBIENTE, MODELO, dataHoraBR } from '../../format'
import { avisar, falha, pode } from '../../store'

const { emissores } = useEmissores()
const lista = ref<any[]>([])
const f = reactive({ issuer_id: '', modelo: '55', serie: '1', numero_inicial: '', numero_final: '', justificativa: '' })
const carregar = async () => { try { lista.value = await api.get('/api/dfe-inutilizacoes') } catch (e) { falha(e) } }
carregar()
async function enviar() {
  try {
    await api.post('/api/dfe-inutilizacoes', { ...f, numero_inicial: Number(f.numero_inicial), numero_final: Number(f.numero_final) })
    avisar('Pedido de inutilização registrado. O worker transmitirá.'); f.justificativa = ''; carregar()
  } catch (e) { falha(e) }
}
</script>
<template>
  <section class="ct-grid">
    <CtCard titulo="Inutilizar numeração" sub="Para números que não serão usados (quebra de sequência)." icone="x">
      <form v-if="pode.editar()" @submit.prevent="enviar">
        <div class="ct-fields">
          <div class="ct-field span-2"><label>Emissor</label><select v-model="f.issuer_id" class="ct-select" required>
            <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }} ({{ AMBIENTE[e.ambiente] }})</option></select></div>
          <div class="ct-field"><label>Modelo</label><select v-model="f.modelo" class="ct-select"><option value="55">NF-e</option><option value="65">NFC-e</option></select></div>
          <div class="ct-field"><label>Série</label><input v-model="f.serie" class="ct-input" required pattern="\d{1,3}"></div>
          <div class="ct-field"><label>Número inicial</label><input v-model="f.numero_inicial" class="ct-input" required inputmode="numeric"></div>
          <div class="ct-field"><label>Número final</label><input v-model="f.numero_final" class="ct-input" required inputmode="numeric"></div>
          <div class="ct-field span-2"><label>Justificativa (15 a 255)</label><input v-model="f.justificativa" class="ct-input" required minlength="15" maxlength="255"></div>
        </div>
        <div class="ct-actions"><button class="ct-btn ct-btn--primary">Solicitar inutilização</button></div>
      </form>
      <Aviso>A faixa não pode conter número já transmitido nem sobrepor outra inutilização. Os números inutilizados são pulados automaticamente na próxima emissão.</Aviso>
    </CtCard>
    <CtCard titulo="Pedidos" sub="Histórico de inutilizações." icone="fila">
      <div class="ct-table-wrap"><table class="ct-table">
        <thead><tr><th>Data</th><th>Modelo</th><th>Série</th><th>Faixa</th><th>Situação</th><th>Protocolo</th></tr></thead>
        <tbody><tr v-for="i in lista" :key="i.id"><td>{{ dataHoraBR(i.created_at) }}</td><td>{{ MODELO[i.modelo] }}</td><td>{{ i.serie }}</td>
          <td>{{ i.numero_inicial }}–{{ i.numero_final }}</td><td>{{ i.status }}<div v-if="i.xmotivo" class="text-xs" style="color:var(--ct-muted)">{{ i.cstat }} {{ i.xmotivo }}</div></td><td>{{ i.protocolo || '—' }}</td></tr>
          <tr v-if="!lista.length"><td colspan="6" class="vazio">Nenhuma inutilização.</td></tr></tbody>
      </table></div>
    </CtCard>
  </section>
</template>

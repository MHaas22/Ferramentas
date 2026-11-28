<script setup lang="ts">
import { reactive, ref } from 'vue'
import { api } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import { documentoBR } from '../../format'
import { avisar, falha, pode } from '../../store'

const transp = ref<any[]>([]), veic = ref<any[]>([])
const t = reactive({ documento: '', razao_social: '', inscricao_estadual: '', municipio_nome: '', uf: 'MS', rntrc: '' })
const v = reactive({ placa: '', uf: 'MS', rntrc: '', tara_kg: '', capacidade_kg: '', carrier_id: '' })
async function carregar() { try { [transp.value, veic.value] = await Promise.all([api.get('/api/transportadores'), api.get('/api/veiculos')]) } catch (e) { falha(e) } }
carregar()
const nulo = (o: any) => Object.fromEntries(Object.entries(o).map(([k, x]) => [k, x === '' ? null : x]))
async function salvarT() { try { await api.post('/api/transportadores', nulo({ ...t, documento: t.documento.replace(/\W/g, '') })); avisar('Transportador salvo.'); carregar() } catch (e) { falha(e) } }
async function salvarV() { try { await api.post('/api/veiculos', nulo({ ...v, placa: v.placa.toUpperCase().replace(/\W/g, '') })); avisar('Veículo salvo.'); carregar() } catch (e) { falha(e) } }
</script>
<template>
  <section class="ct-grid">
    <CtCard titulo="Transportadores" sub="Para NF-e e, futuramente, CT-e/MDF-e." icone="empresa">
      <form v-if="pode.editar()" @submit.prevent="salvarT"><div class="ct-fields">
        <div class="ct-field"><label>CNPJ/CPF</label><input v-model="t.documento" class="ct-input" required></div>
        <div class="ct-field"><label>Razão social</label><input v-model="t.razao_social" class="ct-input" required></div>
        <div class="ct-field"><label>IE</label><input v-model="t.inscricao_estadual" class="ct-input"></div>
        <div class="ct-field"><label>Município</label><input v-model="t.municipio_nome" class="ct-input"></div>
        <div class="ct-field"><label>UF</label><input v-model="t.uf" class="ct-input" maxlength="2"></div>
        <div class="ct-field"><label>RNTRC</label><input v-model="t.rntrc" class="ct-input" pattern="\d{8}"></div>
      </div><div class="ct-actions"><button class="ct-btn ct-btn--primary sm"><Icon nome="mais" />Incluir</button></div></form>
      <div class="ct-table-wrap mt-4"><table class="ct-table"><thead><tr><th>Transportador</th><th>Documento</th><th>UF</th></tr></thead>
        <tbody><tr v-for="x in transp" :key="x.id"><td>{{ x.razao_social }}</td><td class="mono">{{ documentoBR(x.documento) }}</td><td>{{ x.uf }}</td></tr>
          <tr v-if="!transp.length"><td colspan="3" class="vazio">Nenhum.</td></tr></tbody></table></div>
    </CtCard>
    <CtCard titulo="Veículos" sub="Placa Mercosul ou antiga, RNTRC, tara e capacidade." icone="relatorio">
      <form v-if="pode.editar()" @submit.prevent="salvarV"><div class="ct-fields">
        <div class="ct-field"><label>Placa</label><input v-model="v.placa" class="ct-input" required maxlength="8"></div>
        <div class="ct-field"><label>UF</label><input v-model="v.uf" class="ct-input" required maxlength="2"></div>
        <div class="ct-field"><label>RNTRC</label><input v-model="v.rntrc" class="ct-input"></div>
        <div class="ct-field"><label>Tara (kg)</label><input v-model="v.tara_kg" class="ct-input num" inputmode="numeric"></div>
        <div class="ct-field"><label>Capacidade (kg)</label><input v-model="v.capacidade_kg" class="ct-input num" inputmode="numeric"></div>
        <div class="ct-field"><label>Transportador</label><select v-model="v.carrier_id" class="ct-select"><option value="">—</option><option v-for="x in transp" :key="x.id" :value="x.id">{{ x.razao_social }}</option></select></div>
      </div><div class="ct-actions"><button class="ct-btn ct-btn--primary sm"><Icon nome="mais" />Incluir</button></div></form>
      <div class="ct-table-wrap mt-4"><table class="ct-table"><thead><tr><th>Placa</th><th>UF</th><th class="n">Capacidade</th></tr></thead>
        <tbody><tr v-for="x in veic" :key="x.id"><td class="mono">{{ x.placa }}</td><td>{{ x.uf }}</td><td class="n">{{ x.capacidade_kg ?? '—' }}</td></tr>
          <tr v-if="!veic.length"><td colspan="3" class="vazio">Nenhum.</td></tr></tbody></table></div>
      <Aviso>CT-e e MDF-e ainda não têm adaptador: estes cadastros já ficam prontos para a Fase 3.</Aviso>
    </CtCard>
  </section>
</template>

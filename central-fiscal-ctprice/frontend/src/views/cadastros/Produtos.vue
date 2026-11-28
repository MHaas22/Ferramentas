<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { api, qs } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Modal from '../../components/Modal.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import { useEmissores } from '../../comum'
import { brl, paraDecimal } from '../../format'
import { avisar, falha, pode } from '../../store'

const { emissores } = useEmissores()
const f = reactive({ issuer_id: '', q: '' })
const lista = ref<any[]>([])
const form = reactive<any>({})
const aberto = ref(false)
let t: number | undefined
watch(f, () => { clearTimeout(t); t = window.setTimeout(async () => { try { lista.value = await api.get('/api/produtos' + qs(f)) } catch (e) { falha(e) } }, 250) },
  { deep: true, immediate: true })
function editar(p?: any) {
  Object.assign(form, { id: '', issuer_id: f.issuer_id || emissores.value[0]?.id || '', codigo: '', descricao: '', ncm: '', cest: '', gtin: '',
    unidade: 'UN', origem: '0', valor_unitario: '', ativo: true },
    p ? { ...p, cest: p.cest || '', gtin: p.gtin || '', valor_unitario: p.valor_unitario ? Number(p.valor_unitario).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 10 }) : '' } : {})
  aberto.value = true
}
async function salvar() {
  const v = form.valor_unitario ? paraDecimal(form.valor_unitario) ?? form.valor_unitario.replace(/\./g, '').replace(',', '.') : null
  const body = { issuer_id: form.issuer_id, codigo: form.codigo, descricao: form.descricao, ncm: form.ncm, cest: form.cest || null,
    gtin: form.gtin || null, unidade: form.unidade, origem: form.origem, valor_unitario: v, ativo: form.ativo }
  try {
    if (form.id) await api.put(`/api/produtos/${form.id}`, body); else await api.post('/api/produtos', body)
    avisar('Produto salvo.'); aberto.value = false; f.q = f.q + ''
    lista.value = await api.get('/api/produtos' + qs(f))
  } catch (e) { falha(e) }
}
const ORIGENS = ['0 — Nacional', '1 — Estrangeira, importação direta', '2 — Estrangeira, mercado interno', '3 — Nacional, conteúdo importado > 40%',
  '4 — Nacional, processos básicos', '5 — Nacional, conteúdo importado ≤ 40%', '6 — Estrangeira direta, sem similar (CAMEX)',
  '7 — Estrangeira interna, sem similar (CAMEX)', '8 — Nacional, conteúdo importado > 70%']
</script>
<template>
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Produtos" sub="Mercadorias para NF-e e NFC-e: NCM, CEST, GTIN, unidade e origem." icone="servico">
      <template #acoes><button v-if="pode.editar()" class="ct-btn ct-btn--primary sm" :disabled="!emissores.length" @click="editar()"><Icon nome="mais" />Novo produto</button></template>
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="f.issuer_id" class="ct-select"><option value="">Todos</option>
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Buscar</label><div class="ct-search"><input v-model="f.q" class="ct-input" placeholder="Descrição, código ou NCM"><Icon nome="busca" /></div></div>
      </div>
      <div class="ct-table-wrap"><table class="ct-table">
        <thead><tr><th>Código</th><th>Descrição</th><th>NCM</th><th>CEST</th><th>GTIN</th><th>Un</th><th>Origem</th><th class="n">Preço</th><th></th></tr></thead>
        <tbody><tr v-for="p in lista" :key="p.id"><td class="mono">{{ p.codigo }}</td><td>{{ p.descricao }}</td><td class="mono">{{ p.ncm }}</td><td class="mono">{{ p.cest || '—' }}</td>
          <td class="mono">{{ p.gtin || 'SEM GTIN' }}</td><td>{{ p.unidade }}</td><td>{{ p.origem }}</td><td class="n">{{ p.valor_unitario ? brl(p.valor_unitario) : '—' }}</td>
          <td class="acoes"><button v-if="pode.editar()" class="icone-btn" title="Editar" @click="editar(p)"><Icon nome="editar" /></button></td></tr>
          <tr v-if="!lista.length"><td colspan="9" class="vazio">Nenhum produto.</td></tr></tbody>
      </table></div>
      <Aviso>A tributação não é deduzida do NCM: ela vem das <b>Regras fiscais</b> aprovadas (operação, UF, regime, destinatário e, opcionalmente, NCM ou produto).</Aviso>
    </CtCard>
  </section>
  <Modal v-if="aberto" :titulo="form.id ? 'Editar produto' : 'Novo produto'" largo @fechar="aberto = false">
    <form @submit.prevent="salvar">
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="form.issuer_id" class="ct-select" :disabled="!!form.id">
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Código</label><input v-model="form.codigo" class="ct-input" required></div>
        <div class="ct-field span-2"><label>Descrição</label><input v-model="form.descricao" class="ct-input" required maxlength="120"></div>
        <div class="ct-field"><label>NCM (8 dígitos)</label><input v-model="form.ncm" class="ct-input" required pattern="\d{8}"></div>
        <div class="ct-field"><label>CEST (7 dígitos)</label><input v-model="form.cest" class="ct-input" pattern="\d{7}"></div>
        <div class="ct-field"><label>GTIN (vazio = SEM GTIN)</label><input v-model="form.gtin" class="ct-input" pattern="\d{8}|\d{12,14}"></div>
        <div class="ct-field"><label>Unidade</label><input v-model="form.unidade" class="ct-input" required maxlength="6"></div>
        <div class="ct-field span-2"><label>Origem da mercadoria</label><select v-model="form.origem" class="ct-select">
          <option v-for="(o, k) in ORIGENS" :key="k" :value="String(k)">{{ o }}</option></select></div>
        <div class="ct-field"><label>Preço unitário padrão (R$)</label><input v-model="form.valor_unitario" class="ct-input num" inputmode="decimal" placeholder="0,00"></div>
        <label class="ct-check"><input v-model="form.ativo" type="checkbox"> Ativo</label>
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary">Salvar</button><button type="button" class="ct-btn" @click="aberto = false">Cancelar</button></div>
    </form>
  </Modal>
</template>

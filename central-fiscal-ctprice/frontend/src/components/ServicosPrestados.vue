<script setup lang="ts">
// Serviços que a empresa presta, escolhidos da Lista de Serviços Nacional. Só eles aparecem na emissão.
import { ref, watch } from 'vue'
import { api, qs } from '../api'
import { avisar, falha } from '../store'
import Icon from './Icon.vue'

const props = defineProps<{ issuerId: string }>()
const pendentes = defineModel<{ codigo: string; descricao: string }[]>('pendentes', { default: () => [] })

const atuais = ref<any[]>([])
const q = ref(''), achados = ref<any[]>([]), ocupado = ref(false)

async function carregar() {
  if (!props.issuerId) { atuais.value = []; return }
  try { atuais.value = (await api.get('/api/servicos' + qs({ issuer_id: props.issuerId }))).filter((s: any) => s.ativo && s.codigo_trib_nacional) }
  catch (e) { falha(e) }
}
watch(() => props.issuerId, carregar, { immediate: true })

let t: number | undefined
watch(q, () => { clearTimeout(t); t = window.setTimeout(buscar, 200) })
async function buscar() {
  if (!q.value.trim()) { achados.value = []; return }
  try { achados.value = (await api.get('/api/lista-nacional/servicos' + qs({ q: q.value, limite: 30 }))).itens } catch (e) { falha(e) }
}
const jaTem = (c: string) => atuais.value.some(s => s.codigo_trib_nacional === c) || pendentes.value.some(p => p.codigo === c)
const fmt = (c: string) => `${c.slice(0, 2)}.${c.slice(2, 4)}.${c.slice(4)}`

async function adicionar(s: any) {
  if (jaTem(s.codigo)) return
  if (!props.issuerId) { pendentes.value = [...pendentes.value, { codigo: s.codigo, descricao: s.descricao }]; return }
  ocupado.value = true
  try {
    await api.post('/api/lista-nacional/servicos/carregar', { issuer_id: props.issuerId, codigos: [s.codigo] })
    avisar(`Serviço ${fmt(s.codigo)} atribuído ao emissor.`); await carregar()
  } catch (e) { falha(e) } finally { ocupado.value = false }
}
async function remover(s: any) {
  ocupado.value = true
  try { await api.post(`/api/servicos/${s.id}/ativo`, { ativo: false }); avisar(`Serviço ${fmt(s.codigo_trib_nacional)} retirado do emissor.`); await carregar() }
  catch (e) { falha(e) } finally { ocupado.value = false }
}
</script>

<template>
  <div class="prestados">
    <h3 class="font-extrabold mb-1">Serviços prestados</h3>
    <p class="text-sm mb-3" style="color:var(--ct-muted)">Escolha na lista nacional os serviços que esta empresa presta. Só eles aparecem na hora de emitir a nota.
      NBS e município de incidência já vêm preenchidos; alíquota e código municipal se ajustam em Cadastros › Serviços.</p>
    <ul class="lista">
      <li v-for="s in atuais" :key="s.id"><span class="mono">{{ fmt(s.codigo_trib_nacional) }}</span><span class="d">{{ s.descricao }}</span>
        <button type="button" class="icone-btn" title="Retirar este serviço" :disabled="ocupado" @click="remover(s)">✕</button></li>
      <li v-for="p in pendentes" :key="p.codigo"><span class="mono">{{ fmt(p.codigo) }}</span><span class="d">{{ p.descricao }} <small>(salvo junto com o emissor)</small></span>
        <button type="button" class="icone-btn" title="Retirar" @click="pendentes = pendentes.filter(x => x.codigo !== p.codigo)">✕</button></li>
      <li v-if="!atuais.length && !pendentes.length" class="vazio">Nenhum serviço atribuído ainda.</li>
    </ul>
    <div class="ct-search mt-3"><input v-model="q" class="ct-input" placeholder="Adicionar serviço: código (ex.: 17.19) ou palavras da descrição" @keydown.enter.prevent><Icon nome="busca" /></div>
    <ul v-if="achados.length" class="lista achados">
      <li v-for="s in achados" :key="s.codigo"><span class="mono">{{ fmt(s.codigo) }}</span><span class="d">{{ s.descricao }}</span>
        <button type="button" class="ct-btn sm" :disabled="ocupado || jaTem(s.codigo)" @click="adicionar(s)">{{ jaTem(s.codigo) ? 'Já atribuído' : 'Adicionar' }}</button></li>
    </ul>
  </div>
</template>

<style scoped>
.prestados { grid-column: 1 / -1; border-top: 1px solid var(--ct-line, #e2e8e4); padding-top: 16px; margin-top: 4px }
.lista { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px }
.lista li { display: flex; gap: 10px; align-items: center; justify-content: space-between; padding: 8px 10px; border: 1px solid var(--ct-line, #e2e8e4); border-radius: 10px; font-size: 14px }
.lista li .mono { flex: none; font-weight: 700 }
.lista li .d { flex: 1 }
.lista li.vazio { justify-content: center; color: var(--ct-muted) }
.achados { max-height: 260px; overflow: auto; margin-top: 8px }
</style>

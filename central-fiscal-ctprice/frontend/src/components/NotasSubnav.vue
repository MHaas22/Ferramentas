<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from './Icon.vue'
import { api } from '../api'
import { liberado, moduloDfe, pode } from '../store'
// Sub-abas da aba única "NFS-e · NF-e": NFS-e e os documentos da SEFAZ (NF-e, NFC-e, CT-e, MDF-e)
const props = defineProps<{ pedidos?: number }>()
const route = useRoute(), router = useRouter()
// pedidos do link à espera; a tela de pedidos já sabe o número e passa pronto
const contagem = ref(0)
const contar = async () => {
  if (props.pedidos === undefined && liberado('emissoes')) try { contagem.value = (await api.get('/api/pedidos/abertos')).abertos } catch { /* tenta no próximo ciclo */ }
}
contar()
const timer = window.setInterval(contar, 60000)
onBeforeUnmount(() => clearInterval(timer))
const abertos = computed(() => props.pedidos ?? contagem.value)
const ITENS = computed(() => [
  ...(liberado('emissoes') ? [
    { to: '/emissoes', rotulo: 'NFS-e · fila', icone: 'fila' },
    { to: '/emissoes/nova', rotulo: 'NFS-e avulsa / lote', icone: 'mais', editar: true },
    { to: '/emissoes/pedidos', rotulo: 'Pedidos recebidos' + (abertos.value ? ` (${abertos.value})` : ''), icone: 'importar' },
  ] : []),
  ...(liberado('dfe') && moduloDfe() ? [
    { to: '/dfe/documentos', rotulo: 'NF-e · documentos', icone: 'fila', alt: '/dfe' },
    { to: '/dfe/nova', rotulo: 'Nova NF-e / NFC-e', icone: 'mais', editar: true },
    { to: '/dfe/transporte', rotulo: 'Novo CT-e / MDF-e', icone: 'mais', editar: true },
    { to: '/dfe/recebidos', rotulo: 'XML recebidos e devolução', icone: 'importar' },
    { to: '/dfe/inutilizacao', rotulo: 'Inutilização', icone: 'x' },
  ] : []),
].filter((i: any) => !i.editar || pode.editar()))
const ativo = (i: any) => route.path === i.to || route.path === i.alt
</script>
<template>
  <div class="sub-abas" role="tablist" aria-label="Notas fiscais">
    <button v-for="i in ITENS" :key="i.to" class="sub-aba" role="tab" :aria-selected="ativo(i)"
            @click="router.push(i.to)"><Icon :nome="i.icone" />{{ i.rotulo }}</button>
  </div>
</template>

<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router'
import Icon from './Icon.vue'
import { liberado, pode } from '../store'
const route = useRoute(), router = useRouter()
const ITENS = [
  { to: '/emissoes', rotulo: 'Fila de emissão', icone: 'fila' },
  { to: '/emissoes/nova', rotulo: 'Avulsa / lote', icone: 'mais', editar: true },
  { to: '/recorrencias', rotulo: 'Programações', icone: 'recorrencia' },
  { to: '/recorrencias/previa', rotulo: 'Prévia do mês', icone: 'calendario' },
]
</script>
<template>
  <div class="sub-abas" role="tablist" aria-label="NFS-e">
    <template v-for="i in ITENS" :key="i.to">
      <button v-if="(!i.editar || pode.editar()) && liberado(i.to.startsWith('/recorrencias') ? 'recorrencias' : 'emissoes')" class="sub-aba" role="tab" :aria-selected="route.path === i.to"
              @click="router.push(i.to)"><Icon :nome="i.icone" />{{ i.rotulo }}</button>
    </template>
  </div>
</template>

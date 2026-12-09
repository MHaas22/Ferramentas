<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import NotasSubnav from '../components/NotasSubnav.vue'
import Documentos from './dfe/Documentos.vue'
import NovaDfe from './dfe/NovaDfe.vue'
import NovoTransporte from './dfe/NovoTransporte.vue'
import Inutilizacao from './dfe/Inutilizacao.vue'
import Recebidos from './dfe/Recebidos.vue'

const SUBS = [
  { id: 'documentos', c: Documentos },
  { id: 'nova', c: NovaDfe },
  { id: 'transporte', c: NovoTransporte },
  { id: 'recebidos', c: Recebidos },
  { id: 'inutilizacao', c: Inutilizacao },
]
const route = useRoute()
const atual = computed(() => SUBS.find(s => s.id === route.params.sub) || SUBS[0])
</script>
<template>
  <NotasSubnav />
  <component :is="atual.c" />
</template>

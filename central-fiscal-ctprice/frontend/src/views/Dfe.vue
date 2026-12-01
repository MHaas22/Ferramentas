<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '../components/Icon.vue'
import Documentos from './dfe/Documentos.vue'
import NovaDfe from './dfe/NovaDfe.vue'
import NovoTransporte from './dfe/NovoTransporte.vue'
import Inutilizacao from './dfe/Inutilizacao.vue'
import Recebidos from './dfe/Recebidos.vue'
import { pode } from '../store'

const SUBS = [
  { id: 'documentos', rotulo: 'Documentos', icone: 'fila', c: Documentos },
  { id: 'nova', rotulo: 'Nova NF-e / NFC-e', icone: 'mais', c: NovaDfe, editar: true },
  { id: 'transporte', rotulo: 'Novo CT-e / MDF-e', icone: 'mais', c: NovoTransporte, editar: true },
  { id: 'recebidos', rotulo: 'XML recebidos e devolução', icone: 'importar', c: Recebidos },
  { id: 'inutilizacao', rotulo: 'Inutilização', icone: 'x', c: Inutilizacao },
]
const route = useRoute(), router = useRouter()
const atual = computed(() => SUBS.find(s => s.id === route.params.sub) || SUBS[0])
</script>
<template>
  <div class="sub-abas" role="tablist" aria-label="Documentos fiscais eletrônicos">
    <template v-for="s in SUBS" :key="s.id">
      <button v-if="!s.editar || pode.editar()" class="sub-aba" role="tab" :aria-selected="atual.id === s.id"
              @click="router.push('/dfe/' + s.id)"><Icon :nome="s.icone" />{{ s.rotulo }}</button>
    </template>
  </div>
  <component :is="atual.c" />
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '../components/Icon.vue'
import Emissores from './cadastros/Emissores.vue'
import Tomadores from './cadastros/Tomadores.vue'
import Servicos from './cadastros/Servicos.vue'
import Importacao from './cadastros/Importacao.vue'
import Feriados from './cadastros/Feriados.vue'
import Produtos from './cadastros/Produtos.vue'
import RegrasFiscais from './cadastros/RegrasFiscais.vue'
import Transporte from './cadastros/Transporte.vue'

const SUBS = [
  { id: 'emissores', rotulo: 'Emissores', icone: 'empresa', c: Emissores },
  { id: 'tomadores', rotulo: 'Clientes / destinatários', icone: 'usuario', c: Tomadores },
  { id: 'servicos', rotulo: 'Serviços (NFS-e)', icone: 'servico', c: Servicos },
  { id: 'produtos', rotulo: 'Produtos', icone: 'fila', c: Produtos },
  { id: 'regras', rotulo: 'Regras fiscais', icone: 'admin', c: RegrasFiscais },
  { id: 'transporte', rotulo: 'Transporte', icone: 'empresa', c: Transporte },
  { id: 'importacao', rotulo: 'Importar planilha', icone: 'importar', c: Importacao },
  { id: 'feriados', rotulo: 'Feriados', icone: 'calendario', c: Feriados },
]
const route = useRoute(), router = useRouter()
const atual = computed(() => SUBS.find(s => s.id === route.params.sub) || SUBS[0])
</script>
<template>
  <div class="sub-abas" role="tablist" aria-label="Cadastros">
    <button v-for="s in SUBS" :key="s.id" class="sub-aba" role="tab" :aria-selected="atual.id === s.id"
            @click="router.push('/cadastros/' + s.id)"><Icon :nome="s.icone" />{{ s.rotulo }}</button>
  </div>
  <component :is="atual.c" />
</template>

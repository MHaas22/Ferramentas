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
import Recorrencias from './Recorrencias.vue'
import { liberado, moduloDfe } from '../store'

const TODAS = [
  { id: 'emissores', rotulo: 'Emissores', icone: 'empresa', c: Emissores },
  { id: 'tomadores', rotulo: 'Clientes / destinatários', icone: 'usuario', c: Tomadores },
  { id: 'servicos', rotulo: 'Serviços (NFS-e)', icone: 'servico', c: Servicos },
  { id: 'produtos', rotulo: 'Produtos', icone: 'fila', c: Produtos, dfe: true },
  { id: 'regras', rotulo: 'Regras fiscais', icone: 'admin', c: RegrasFiscais, dfe: true },
  { id: 'transporte', rotulo: 'Transporte', icone: 'empresa', c: Transporte, dfe: true },
  { id: 'programacoes', rotulo: 'Programações', icone: 'recorrencia', c: Recorrencias, prog: true },
  { id: 'importacao', rotulo: 'Importar planilha', icone: 'importar', c: Importacao },
  { id: 'feriados', rotulo: 'Feriados', icone: 'calendario', c: Feriados },
]
const route = useRoute(), router = useRouter()
// Programações: liberada a quem tem o módulo de programações; as demais, a quem tem Cadastros.
const SUBS = computed(() => TODAS.filter(s => (!('dfe' in s) || moduloDfe()) && ('prog' in s ? liberado('recorrencias') : liberado('cadastros')))
  .map(s => s.id === 'tomadores' && !moduloDfe() ? { ...s, rotulo: 'Tomadores' } : s))
const atual = computed(() => SUBS.value.find(s => s.id === route.params.sub) || SUBS.value[0])
const chave = computed(() => atual.value.id + (route.query.ver ? ':' + route.query.ver : ''))
</script>
<template>
  <div class="sub-abas" role="tablist" aria-label="Cadastros">
    <button v-for="s in SUBS" :key="s.id" class="sub-aba" role="tab" :aria-selected="atual.id === s.id"
            @click="router.push('/cadastros/' + s.id)"><Icon :nome="s.icone" />{{ s.rotulo }}</button>
  </div>
  <component :is="atual.c" :key="chave" />
</template>

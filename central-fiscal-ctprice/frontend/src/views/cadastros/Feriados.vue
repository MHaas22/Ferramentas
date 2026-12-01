<script setup lang="ts">
import { reactive, ref } from 'vue'
import { api } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import { dataBR } from '../../format'
import { avisar, falha, pode } from '../../store'

const lista = ref<any[]>([])
const form = reactive({ data: '', municipio_ibge: '', descricao: '' })
const carregar = async () => { try { lista.value = await api.get('/api/feriados') } catch (e) { falha(e) } }
carregar()
async function salvar() {
  try {
    await api.post('/api/feriados', { ...form, municipio_ibge: form.municipio_ibge || null })
    avisar('Feriado incluído.'); Object.assign(form, { data: '', municipio_ibge: '', descricao: '' }); carregar()
  } catch (e) { falha(e) }
}
async function remover(id: string) { try { await api.del(`/api/feriados/${id}`); carregar() } catch (e) { falha(e) } }
</script>
<template>
  <section class="ct-grid">
    <CtCard titulo="Feriados adicionais" sub="Municipais, estaduais ou pontos facultativos usados pelas políticas de dia útil." icone="calendario">
      <form v-if="pode.editar()" @submit.prevent="salvar">
        <div class="ct-fields">
          <div class="ct-field"><label>Data</label><input v-model="form.data" class="ct-input" type="date" required></div>
          <div class="ct-field"><label>Município (IBGE, opcional)</label><input v-model="form.municipio_ibge" class="ct-input" pattern="\d{7}"></div>
          <div class="ct-field span-2"><label>Descrição</label><input v-model="form.descricao" class="ct-input" required></div>
        </div>
        <div class="ct-actions"><button class="ct-btn ct-btn--primary"><Icon nome="mais" />Incluir feriado</button></div>
      </form>
      <Aviso>Feriados nacionais (incluindo Sexta-feira Santa e 20/11) já são considerados. Por padrão as recorrências emitem inclusive em fins de semana e feriados; antecipar ou postergar é uma política escolhida em cada programação.</Aviso>
    </CtCard>
    <CtCard titulo="Cadastrados" sub="Feriados desta empresa." icone="fila">
      <div class="ct-table-wrap"><table class="ct-table">
        <thead><tr><th>Data</th><th>Descrição</th><th>Município</th><th></th></tr></thead>
        <tbody>
          <tr v-for="h in lista" :key="h.id"><td>{{ dataBR(h.data) }}</td><td>{{ h.descricao }}</td><td>{{ h.municipio_ibge || 'Todos' }}</td>
            <td class="acoes"><button v-if="pode.editar()" class="icone-btn" title="Remover" @click="remover(h.id)"><Icon nome="x" /></button></td></tr>
          <tr v-if="!lista.length"><td colspan="4" class="vazio">Nenhum feriado adicional.</td></tr>
        </tbody>
      </table></div>
    </CtCard>
  </section>
</template>

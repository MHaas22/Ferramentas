<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { api, baixar } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import ImportarCadastro from '../../components/ImportarCadastro.vue'
import { useEmissores } from '../../comum'
import { brl, documentoBR } from '../../format'
import { avisar, falha, pode } from '../../store'

const { emissores } = useEmissores()
const oque = ref<'emissores' | 'tomadores' | 'carteira'>('emissores')
const arquivo = ref<File | null>(null)
const emissor = ref('')
const mapa = reactive<Record<string, string>>({})
const campos = ref<string[]>([])
const res = ref<any>(null)
const so = ref<'todas' | 'erros'>('todas')
const ocupado = ref(false)
api.get('/api/importacoes/campos').then(r => (campos.value = r.campos)).catch(falha)

async function previa() {
  if (!arquivo.value) return
  ocupado.value = true
  const f = new FormData()
  f.append('arquivo', arquivo.value)
  f.append('issuer_id', emissor.value)
  f.append('mapeamento', JSON.stringify(Object.fromEntries(Object.entries(mapa).filter(([, v]) => v))))
  try { res.value = await api.upload('/api/importacoes/previa', f) } catch (e) { falha(e) } finally { ocupado.value = false }
}
async function confirmar(ignorar: boolean) {
  ocupado.value = true
  try {
    const r = await api.post(`/api/importacoes/${res.value.id}/confirmar`, { ignorar_invalidas: ignorar })
    avisar(`Importação concluída: ${r.criados} criada(s), ${r.atualizados} atualizada(s). Nenhuma nota foi emitida.`)
    res.value = null; arquivo.value = null
  } catch (e) { falha(e) } finally { ocupado.value = false }
}
const linhas = computed(() => (res.value?.linhas || []).filter((l: any) => so.value === 'todas' || l.erros.length))
</script>

<template>
  <div class="sub-abas mb-4" role="tablist" aria-label="O que importar">
    <button class="sub-aba" :aria-selected="oque === 'emissores'" @click="oque = 'emissores'">Emissores</button>
    <button class="sub-aba" :aria-selected="oque === 'tomadores'" @click="oque = 'tomadores'">Tomadores</button>
    <button class="sub-aba" :aria-selected="oque === 'carteira'" @click="oque = 'carteira'">Carteira com programações</button>
  </div>
  <ImportarCadastro v-if="oque !== 'carteira'" :tipo="oque" />
  <template v-else>
  <section class="ct-grid">
    <CtCard titulo="Importar carteira" sub="CSV (UTF-8) ou Excel .xlsx com tomadores e programações mensais." icone="importar">
      <div class="ct-fields" style="grid-template-columns:1fr">
        <div class="ct-field"><label>Arquivo</label>
          <input class="ct-input" type="file" accept=".csv,.xlsx" @change="arquivo = ($event.target as HTMLInputElement).files?.[0] || null; res = null"></div>
        <div class="ct-field"><label>Emissor padrão (quando a coluna cnpj_emissor estiver vazia)</label>
          <select v-model="emissor" class="ct-select"><option value="">— usar a coluna cnpj_emissor —</option>
            <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
      </div>
      <details class="mb-4"><summary class="cursor-pointer font-bold">Mapeamento de colunas (opcional)</summary>
        <p class="text-sm my-2" style="color:var(--ct-muted)">Informe o nome da coluna do seu arquivo apenas quando for diferente do modelo.</p>
        <div class="ct-fields"><div v-for="c in campos" :key="c" class="ct-field"><label class="text-sm">{{ c }}</label><input v-model="mapa[c]" class="ct-input" :placeholder="c"></div></div>
      </details>
      <div class="ct-actions">
        <button class="ct-btn ct-btn--primary" :disabled="!arquivo || ocupado || !pode.editar()" @click="previa"><Icon nome="olho" />Gerar prévia</button>
        <button class="ct-btn" @click="baixar('/api/importacoes/modelo.csv', 'modelo_clientes.csv').catch(falha)"><Icon nome="importar" />Baixar modelo</button>
      </div>
      <Aviso>A importação <b>nunca emite notas</b>. Ela cria ou atualiza tomadores, serviços e programações pela chave <b>id_externo</b> de cada emissor. Formate CPF/CNPJ, CEP e IBGE como <b>Texto</b> no Excel para preservar zeros à esquerda.</Aviso>
    </CtCard>

    <CtCard v-if="res" titulo="Resultado da validação" :sub="`${res.resumo.total} linha(s) lidas do arquivo`" icone="check">
      <div class="ct-kv" style="margin-top:0">
        <div><span>Válidas</span><b style="color:var(--ct-ok)">{{ res.resumo.validas }}</b></div>
        <div><span>Com erro</span><b style="color:var(--ct-bad)">{{ res.resumo.invalidas }}</b></div>
      </div>
      <p v-if="res.resumo.colunas_faltando.length" class="ct-alert mt-3">Colunas obrigatórias não encontradas: {{ res.resumo.colunas_faltando.join(', ') }}</p>
      <div class="ct-actions mt-4">
        <button class="ct-btn ct-btn--primary" :disabled="ocupado || res.resumo.invalidas > 0 || !res.resumo.validas" @click="confirmar(false)">Confirmar importação</button>
        <button v-if="res.resumo.invalidas && res.resumo.validas" class="ct-btn" :disabled="ocupado" @click="confirmar(true)">Importar só as válidas</button>
        <button v-if="res.resumo.invalidas" class="ct-btn" @click="baixar(`/api/importacoes/${res.id}/erros.csv`, 'erros-importacao.csv').catch(falha)">Relatório de erros</button>
      </div>
    </CtCard>
  </section>

  <section v-if="res" class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Prévia por linha" sub="Confira os dados antes de confirmar." icone="fila">
      <template #acoes>
        <div class="sub-abas"><button class="sub-aba" :aria-selected="so === 'todas'" @click="so = 'todas'">Todas</button>
          <button class="sub-aba" :aria-selected="so === 'erros'" @click="so = 'erros'">Só erros</button></div>
      </template>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Linha</th><th>Id externo</th><th>Tomador</th><th>CPF/CNPJ</th><th class="n">Valor</th><th>Dia</th><th>Ação</th><th>Erros / avisos</th></tr></thead>
          <tbody>
            <tr v-for="l in linhas" :key="l.linha">
              <td>{{ l.linha }}</td><td class="mono">{{ l.id_externo }}</td><td>{{ l.razao_social }}</td>
              <td class="mono">{{ documentoBR(l.documento) }}</td><td class="n">{{ l.valor ? brl(l.valor) : '—' }}</td><td>{{ l.dia ?? '—' }}</td>
              <td><span v-if="!l.erros.length" class="ct-chip">{{ l.acao }}</span></td>
              <td>
                <div v-for="(e, i) in l.erros" :key="'e' + i" style="color:var(--ct-bad);font-weight:600">{{ e }}</div>
                <div v-for="(a, i) in l.avisos" :key="'a' + i" style="color:var(--ct-warn)">{{ a }}</div>
                <span v-if="!l.erros.length && !l.avisos.length" style="color:var(--ct-ok)">OK</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </CtCard>
  </section>
  </template>
</template>

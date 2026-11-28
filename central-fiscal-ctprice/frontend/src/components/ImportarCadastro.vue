<script setup lang="ts">
// Importação de emissores ou tomadores por planilha: modelo, prévia validada por linha e confirmação.
import { computed, ref, watch } from 'vue'
import { api, baixar } from '../api'
import CtCard from './CtCard.vue'
import Aviso from './Aviso.vue'
import Icon from './Icon.vue'
import { useEmissores } from '../comum'
import { documentoBR } from '../format'
import { avisar, falha, pode } from '../store'

const props = defineProps<{ tipo: 'emissores' | 'tomadores' }>()
const { emissores, carregarEmissores } = useEmissores()
const arquivo = ref<File | null>(null)
const inputArq = ref<HTMLInputElement | null>(null)
const emissor = ref('')
const receita = ref(true)
const res = ref<any>(null)
const so = ref<'todas' | 'erros'>('todas')
const ocupado = ref(false)
const colunas = ref<any[]>([])
const nomeTipo = computed(() => props.tipo === 'emissores' ? 'emissores' : 'tomadores')
const podeImportar = computed(() => props.tipo === 'emissores' ? pode.admin() : pode.editar())

watch(() => props.tipo, async (t) => {
  res.value = null; arquivo.value = null; if (inputArq.value) inputArq.value.value = ''
  try { colunas.value = await api.get(`/api/importacoes/cadastros/${t}/colunas`) } catch (e) { falha(e) }
}, { immediate: true })

async function previa() {
  if (!arquivo.value) return
  ocupado.value = true
  const f = new FormData()
  f.append('arquivo', arquivo.value)
  f.append('issuer_id', emissor.value)
  f.append('consultar_receita', String(receita.value))
  try { res.value = await api.upload(`/api/importacoes/cadastros/${props.tipo}/previa`, f) } catch (e) { falha(e) } finally { ocupado.value = false }
}
async function confirmar(ignorar: boolean) {
  ocupado.value = true
  try {
    const r = await api.post(`/api/importacoes/cadastros/${res.value.id}/confirmar`, { ignorar_invalidas: ignorar })
    let msg = `Importação concluída: ${r.criados} criado(s) e ${r.atualizados} atualizado(s)`
    if (r.servicos_atribuidos) msg += `, ${r.servicos_atribuidos} serviço(s) atribuído(s)`
    avisar(msg + '.')
    res.value = null; arquivo.value = null; if (inputArq.value) inputArq.value.value = ''
    if (props.tipo === 'emissores') carregarEmissores()
  } catch (e) { falha(e) } finally { ocupado.value = false }
}
const linhas = computed(() => (res.value?.linhas || []).filter((l: any) => so.value === 'todas' || l.erros.length))
const fmtCod = (c: string) => `${c.slice(0, 2)}.${c.slice(2, 4)}.${c.slice(4)}`
const regime: Record<string, string> = { '1': 'Não optante', '2': 'MEI', '3': 'ME/EPP' }
</script>

<template>
  <section class="ct-grid">
    <CtCard :titulo="`Importar ${nomeTipo}`" sub="Excel .xlsx ou CSV (UTF-8). Baixe o modelo, preencha e gere a prévia antes de gravar." icone="importar">
      <div class="ct-fields" style="grid-template-columns:1fr">
        <div class="ct-field"><label>Arquivo</label>
          <input ref="inputArq" class="ct-input" type="file" accept=".csv,.xlsx" @change="arquivo = ($event.target as HTMLInputElement).files?.[0] || null; res = null"></div>
        <div v-if="tipo === 'tomadores'" class="ct-field"><label>Emissor (quando a coluna cnpj_emissor estiver vazia)</label>
          <select v-model="emissor" class="ct-select"><option value="">— usar a coluna cnpj_emissor —</option>
            <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <label class="ct-check"><input v-model="receita" type="checkbox"> Completar pela Receita os campos vazios dos CNPJ
          <small style="color:var(--ct-muted);font-weight:400">{{ tipo === 'tomadores' ? '(CPF é sempre manual; o CEP completa o endereço)' : '' }}</small></label>
      </div>
      <div class="ct-actions">
        <button class="ct-btn ct-btn--primary" :disabled="!arquivo || ocupado || !podeImportar" @click="previa"><Icon nome="olho" />{{ ocupado && !res ? 'Validando…' : 'Gerar prévia' }}</button>
        <button class="ct-btn" @click="baixar(`/api/importacoes/cadastros/${tipo}/modelo.xlsx`, `modelo_${tipo}.xlsx`).catch(falha)"><Icon nome="importar" />Baixar modelo (.xlsx)</button>
      </div>
      <details class="mt-3"><summary class="cursor-pointer font-bold">Colunas do modelo</summary>
        <div class="ct-table-wrap mt-2"><table class="ct-table"><tbody>
          <tr v-for="c in colunas" :key="c.campo"><td class="mono">{{ c.campo }}<b v-if="c.obrigatorio" style="color:var(--ct-bad)"> *</b></td>
            <td class="text-sm">{{ c.descricao }}</td></tr></tbody></table></div></details>
      <Aviso v-if="tipo === 'emissores'">Emissor com CNPJ já cadastrado é <b>atualizado</b>; célula vazia não apaga o que já existe. Certificado digital, ambiente e autorização de produção não entram pela planilha. Emissores novos entram em <b>Simulado</b>.</Aviso>
      <Aviso v-else>Tomador com o mesmo CPF/CNPJ no mesmo emissor é <b>atualizado</b>; célula vazia não apaga o que já existe. Importe os emissores antes. Formate CPF/CNPJ, CEP e IBGE como <b>Texto</b> no Excel.</Aviso>
    </CtCard>

    <CtCard v-if="res" titulo="Resultado da validação" :sub="`${res.resumo.total} linha(s) lidas do arquivo`" icone="check">
      <div class="ct-kv" style="margin-top:0">
        <div><span>Novos</span><b style="color:var(--ct-ok)">{{ res.resumo.criar }}</b></div>
        <div><span>Atualizados</span><b style="color:var(--ct-ok)">{{ res.resumo.atualizar }}</b></div>
        <div><span>Com erro</span><b style="color:var(--ct-bad)">{{ res.resumo.invalidas }}</b></div>
        <div v-if="res.resumo.receita_ligada"><span>Consultas à Receita</span><b>{{ res.resumo.consultas_receita }}</b></div>
      </div>
      <p v-if="res.resumo.colunas_ignoradas?.length" class="ct-alert mt-3">Colunas não reconhecidas (ignoradas): {{ res.resumo.colunas_ignoradas.join(', ') }}</p>
      <div class="ct-actions mt-4">
        <button class="ct-btn ct-btn--primary" :disabled="ocupado || res.resumo.invalidas > 0 || !res.resumo.validas" @click="confirmar(false)">Confirmar importação</button>
        <button v-if="res.resumo.invalidas && res.resumo.validas" class="ct-btn" :disabled="ocupado" @click="confirmar(true)">Importar só as válidas</button>
        <button v-if="res.resumo.invalidas" class="ct-btn" @click="baixar(`/api/importacoes/cadastros/${res.id}/erros.csv`, 'erros-importacao.csv').catch(falha)">Relatório de erros</button>
      </div>
    </CtCard>
  </section>

  <section v-if="res" class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Prévia por linha" sub="Confira os dados antes de confirmar. Em verde, o que veio da Receita." icone="fila">
      <template #acoes>
        <div class="sub-abas"><button class="sub-aba" :aria-selected="so === 'todas'" @click="so = 'todas'">Todas</button>
          <button class="sub-aba" :aria-selected="so === 'erros'" @click="so = 'erros'">Só erros</button></div>
      </template>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead v-if="tipo === 'emissores'"><tr><th>Linha</th><th>CNPJ</th><th>Razão social</th><th>Município</th><th>Regime</th><th>Serviços</th><th>Ação</th><th>Erros / avisos</th></tr></thead>
          <thead v-else><tr><th>Linha</th><th>CPF/CNPJ</th><th>Nome</th><th>Emissor</th><th>Município</th><th>E-mail</th><th>Ação</th><th>Erros / avisos</th></tr></thead>
          <tbody>
            <tr v-for="l in linhas" :key="l.linha">
              <td>{{ l.linha }}</td><td class="mono">{{ l.chave?.startsWith('EX-') ? l.chave : documentoBR(l.chave) }}</td>
              <td :class="{ rfb: l.receita.includes('razao_social') }">{{ l.nome || '—' }}</td>
              <template v-if="tipo === 'emissores'">
                <td :class="{ rfb: l.receita.includes('municipio_ibge') }">{{ l.dados ? `${l.dados.municipio_nome || l.dados.municipio_ibge}/${l.dados.uf}` : '—' }}</td>
                <td :class="{ rfb: l.receita.includes('op_simples_nacional') }">{{ l.dados ? regime[l.dados.op_simples_nacional] : '—' }}
                  <small v-if="l.dados?.p_tot_trib_sn" style="color:var(--ct-muted)"><br>{{ String(l.dados.p_tot_trib_sn).replace('.', ',') }}%</small></td>
                <td class="mono text-sm">{{ l.servicos.map(fmtCod).join(', ') || '—' }}</td>
              </template>
              <template v-else>
                <td>{{ l.emissor || '—' }}</td>
                <td :class="{ rfb: l.receita.includes('municipio_ibge') }">{{ l.dados ? `${l.dados.municipio_nome || l.dados.municipio_ibge || '—'}${l.dados.uf ? '/' + l.dados.uf : ''}` : '—' }}</td>
                <td :class="{ rfb: l.receita.includes('email') }">{{ l.dados?.email || '—' }}</td>
              </template>
              <td><span v-if="!l.erros.length" class="ct-chip">{{ l.acao === 'criar' ? 'novo' : 'atualizar' }}</span></td>
              <td>
                <div v-for="(e, i) in l.erros" :key="'e' + i" style="color:var(--ct-bad);font-weight:600">{{ e }}</div>
                <div v-for="(a, i) in l.avisos" :key="'a' + i" style="color:var(--ct-warn)">{{ a }}</div>
                <div v-if="l.receita.length" class="text-sm" style="color:var(--ct-muted)">Da Receita/CEP: {{ l.receita.join(', ') }}</div>
                <span v-if="!l.erros.length && !l.avisos.length && !l.receita.length" style="color:var(--ct-ok)">OK</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </CtCard>
  </section>
</template>

<style scoped>
.rfb { color: var(--ct-green-700); font-weight: 600 }
</style>

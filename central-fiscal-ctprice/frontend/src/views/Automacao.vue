<script setup lang="ts">
// Automação: chaves para outro sistema (ou outro Claude) enviar clientes, produtos e programações sem ação humana.
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { api, qs } from '../api'
import CtCard from '../components/CtCard.vue'
import Modal from '../components/Modal.vue'
import Aviso from '../components/Aviso.vue'
import Icon from '../components/Icon.vue'
import { dataHoraBR } from '../format'
import { avisar, falha } from '../store'

const chaves = ref<any[]>([]), registro = ref<any[]>([]), guia = ref<any>(null)
const soErros = ref(false)
async function carregar() {
  try {
    ;[chaves.value, registro.value] = await Promise.all([
      api.get('/api/automacao/chaves'),
      api.get('/api/automacao/registro' + qs({ limit: 200, so_erros: soErros.value || '' })),
    ])
  } catch (e) { falha(e) }
}
let t: number | undefined
onMounted(async () => {
  carregar(); t = window.setInterval(carregar, 30000)
  try { guia.value = await api.get('/api/automacao/guia') } catch { /* sem acesso */ }
})
onBeforeUnmount(() => clearInterval(t))

const nova = reactive({ aberta: false, nome: '', perfil: 'fiscal', chave: '' })
async function criar() {
  try {
    const r = await api.post('/api/automacao/chaves', { nome: nova.nome, perfil: nova.perfil })
    nova.chave = r.chave; carregar()
  } catch (e) { falha(e) }
}
async function copiar(txt: string) {
  try { await navigator.clipboard.writeText(txt); avisar('Copiado.') } catch { avisar('Selecione e copie manualmente.', 'info') }
}
async function revogar(k: any) {
  if (!confirm(`Revogar a chave "${k.nome}"? Quem usa esta chave deixa de conseguir enviar comandos.`)) return
  try { await api.post(`/api/automacao/chaves/${k.id}/revogar`, {}); avisar('Chave revogada.'); carregar() } catch (e) { falha(e) }
}

const base = computed(() => window.location.origin)
const exemplo = computed(() => JSON.stringify({
  simular: false,
  comandos: (guia.value?.comandos || []).filter((c: any) => ['cliente.salvar', 'programacao.salvar'].includes(c.acao))
    .map((c: any, i: number) => ({ ref: String(i + 1), acao: c.acao, dados: c.exemplo })),
}, null, 2))
const instrucoes = computed(() => `Central Fiscal CT Price — automação
Base: ${base.value}
Cabeçalho: Authorization: Bearer <CHAVE>
1. GET  /api/automacao/v1/ping       → confere a chave e lista os emissores
2. GET  /api/automacao/v1/comandos   → catálogo de comandos e campos
3. POST /api/automacao/v1/executar   → {"comandos": [{"ref", "acao", "dados"}], "simular": false}
Ordem: cliente.salvar e produto.salvar antes de programacao.salvar. Use "simular": true para só analisar.
Cada resultado traz ok, erro, avisos e a análise (nota de teste da NFS-e, próximas datas).`)
const PERFIL: Record<string, string> = { fiscal: 'Fiscal (produção aguarda autorização)', admin: 'Administrador (emite sem ação humana)' }
</script>

<template>
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Chaves de acesso" icone="cadeado"
            sub="Cada chave permite que outro sistema ou outro Claude envie cadastros e programações por comandos, sem ação humana. A Central faz as mesmas análises das telas.">
      <template #acoes>
        <button class="ct-btn ct-btn--primary sm" @click="Object.assign(nova, { aberta: true, nome: '', perfil: 'fiscal', chave: '' })"><Icon nome="mais" />Nova chave</button>
      </template>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Nome</th><th>Chave</th><th>Perfil</th><th>Último uso</th><th>Situação</th><th></th></tr></thead>
          <tbody>
            <tr v-for="k in chaves" :key="k.id">
              <td><b>{{ k.nome }}</b><br><small style="color:var(--ct-muted)">criada {{ dataHoraBR(k.criada_em) }}</small></td>
              <td class="mono">{{ k.prefixo }}…</td>
              <td>{{ PERFIL[k.perfil] }}</td>
              <td>{{ k.ultimo_uso_em ? dataHoraBR(k.ultimo_uso_em) : 'nunca usada' }}</td>
              <td><span class="ct-chip st" :class="k.ativa ? 'st-ok' : 'st-neutro'">{{ k.ativa ? 'ativa' : 'revogada' }}</span></td>
              <td class="n"><button v-if="k.ativa" class="ct-btn sm" @click="revogar(k)">Revogar</button></td>
            </tr>
            <tr v-if="!chaves.length"><td colspan="6" class="vazio">Nenhuma chave criada.</td></tr>
          </tbody>
        </table>
      </div>
    </CtCard>

    <CtCard titulo="Como o outro Claude usa" icone="importar" sub="Copie estas instruções junto com a chave para o agente que vai integrar.">
      <template #acoes><button class="ct-btn sm" @click="copiar(instrucoes + '\n\nExemplo:\n' + exemplo)">Copiar instruções</button></template>
      <pre class="codigo">{{ instrucoes }}</pre>
      <details class="mt-3"><summary>Exemplo de envio</summary><pre class="codigo">{{ exemplo }}</pre></details>
      <details v-if="guia" class="mt-3"><summary>Comandos disponíveis ({{ guia.comandos.length }})</summary>
        <ul class="cmds">
          <li v-for="c in guia.comandos" :key="c.acao"><b class="mono">{{ c.acao }}</b> — {{ c.descricao }}
            <div v-if="c.campos" class="campos">Campos: {{ c.campos.join(', ') }} <small>(* obrigatório)</small></div></li>
        </ul>
      </details>
    </CtCard>

    <CtCard titulo="Registro de comandos" icone="fila" sub="Tudo o que chegou pela automação, com o resultado de cada análise. Atualiza a cada 30 segundos.">
      <template #acoes>
        <label class="text-sm mr-2"><input v-model="soErros" type="checkbox" @change="carregar" /> só com erro</label>
        <button class="ct-btn sm" @click="carregar"><Icon nome="busca" />Atualizar</button>
      </template>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Quando</th><th>Chave</th><th>Comando</th><th>Referência</th><th>Resultado</th></tr></thead>
          <tbody>
            <tr v-for="x in registro" :key="x.id">
              <td>{{ dataHoraBR(x.created_at) }}</td>
              <td>{{ x.chave }}</td>
              <td class="mono">{{ x.acao }}<small v-if="x.simulado" style="color:var(--ct-muted)"> · simulado</small></td>
              <td class="mono">{{ x.referencia }}</td>
              <td>
                <span class="ct-chip st" :class="x.ok ? 'st-ok' : 'st-erro'">{{ x.ok ? (x.resultado?.acao_feita || 'ok') : 'erro' }}</span>
                <div v-if="x.resultado?.erro" style="color:var(--ct-bad)">{{ x.resultado.erro }}</div>
                <div v-for="(a, i) in x.resultado?.avisos || []" :key="i" style="color:var(--ct-warn)"><small>{{ a }}</small></div>
              </td>
            </tr>
            <tr v-if="!registro.length"><td colspan="5" class="vazio">Nenhum comando recebido.</td></tr>
          </tbody>
        </table>
      </div>
    </CtCard>
  </section>

  <Modal v-if="nova.aberta" titulo="Nova chave de automação" @fechar="nova.aberta = false">
    <template v-if="!nova.chave">
      <label class="ct-field"><span>Nome (quem vai usar)</span><input v-model="nova.nome" class="ct-input" placeholder="Ex.: Claude do sistema de contratos" /></label>
      <label class="ct-field mt-3"><span>Perfil</span>
        <select v-model="nova.perfil" class="ct-input">
          <option value="fiscal">{{ PERFIL.fiscal }}</option>
          <option value="admin">{{ PERFIL.admin }}</option>
        </select></label>
      <Aviso v-if="nova.perfil === 'admin'" tipo="warn" class="mt-3">
        Com perfil Administrador, programações de emissores já em produção saem autorizadas: as notas serão emitidas
        nas datas programadas sem nenhuma conferência humana.
      </Aviso>
      <div class="ct-actions mt-4">
        <button class="ct-btn" @click="nova.aberta = false">Cancelar</button>
        <button class="ct-btn ct-btn--primary" :disabled="nova.nome.trim().length < 2" @click="criar">Criar chave</button>
      </div>
    </template>
    <template v-else>
      <Aviso tipo="warn">Copie a chave agora: ela não aparece de novo. Guarde como senha (não envie por e-mail aberto nem publique).</Aviso>
      <pre class="codigo mt-3">{{ nova.chave }}</pre>
      <div class="ct-actions mt-4">
        <button class="ct-btn" @click="copiar(nova.chave)">Copiar chave</button>
        <button class="ct-btn ct-btn--primary" @click="nova.aberta = false">Pronto</button>
      </div>
    </template>
  </Modal>
</template>

<style scoped>
.codigo { white-space: pre-wrap; word-break: break-all; background: var(--ct-bg-soft, #f4f7f5); border: 1px solid var(--ct-line, #e2e8e4);
  border-radius: 10px; padding: 12px; font-size: 13px; margin: 0 }
.cmds { margin: 8px 0 0; padding-left: 18px; display: grid; gap: 8px; font-size: 14px }
.campos { color: var(--ct-muted); font-size: 13px }
summary { cursor: pointer; font-weight: 600 }
</style>

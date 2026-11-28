<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { api, qs } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Modal from '../../components/Modal.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import { useEmissores } from '../../comum'
import { dataHoraBR } from '../../format'
import { avisar, falha, pode } from '../../store'
import { avisarInvalido } from '../../validacao'

const { emissores } = useEmissores()
const filtro = ref('')
const lista = ref<any[]>([])
const form = reactive<any>({})
const aberto = ref(false)
const json = reactive({ retencoes: '{}', deducoes: '{}', ibs_cbs: '{}' })

const busca = ref('')
const semAcento = (t: string) => (t || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
const visiveis = computed(() => {
  const termos = semAcento(busca.value).replace(/[.\-]/g, '').split(/\s+/).filter(Boolean)
  if (!termos.length) return lista.value
  return lista.value.filter(s => {
    const alvo = semAcento(`${s.nome} ${s.descricao} ${s.codigo_trib_nacional || ''} ${s.nbs || ''}`).replace(/[.\-]/g, '')
    return termos.every(t => alvo.includes(t))
  })
})
const carga = reactive({ rodando: false })
const emissorDaCarga = computed(() => filtro.value || (emissores.value.length === 1 ? emissores.value[0].id : ''))
async function carregarListaNacional() {
  if (!emissorDaCarga.value || carga.rodando) return
  carga.rodando = true
  try {
    const r = await api.post('/api/lista-nacional/servicos/carregar', { issuer_id: emissorDaCarga.value })
    avisar(r.criados ? `${r.criados} serviços da lista nacional carregados. Confira alíquota e código municipal e faça a revisão fiscal.`
      : 'Todos os serviços da lista nacional já estão cadastrados para este emissor.')
    carregar()
  } catch (e) { falha(e) } finally { carga.rodando = false }
}
async function carregar() { try { lista.value = await api.get('/api/servicos' + qs({ issuer_id: filtro.value })) } catch (e) { falha(e) } }
watch(filtro, carregar, { immediate: true })

function editar(s?: any) {
  Object.assign(form, {
    id: '', issuer_id: filtro.value || emissores.value[0]?.id || '', nome: '', descricao: '', codigo_trib_nacional: '',
    codigo_trib_municipal: '', nbs: '', municipio_incidencia_ibge: '', trib_issqn: '1', aliquota_iss: '', iss_retido: false,
    vigencia_inicio: '', vigencia_fim: '', ativo: true,
  }, s ? Object.fromEntries(Object.entries(s).map(([k, v]) => [k, v ?? ''])) : {})
  nac.sug = null
  json.retencoes = JSON.stringify(s?.retencoes || {}, null, 1)
  json.deducoes = JSON.stringify(s?.deducoes || {}, null, 1)
  json.ibs_cbs = JSON.stringify(s?.ibs_cbs || {}, null, 1)
  if (form.aliquota_iss) form.aliquota_iss = String(form.aliquota_iss).replace('.', ',')
  aberto.value = true
}
// Lista de Serviços Nacional (Anexo B oficial da NFS-e): busca por código ou descrição
const nac = reactive({ q: '', itens: [] as any[], fonte: '', aberta: false, atual: null as any, sug: null as any })
let tq: number | undefined
watch(() => nac.q, () => { clearTimeout(tq); tq = window.setTimeout(buscarNacional, 200) })
async function buscarNacional() {
  try { const r = await api.get('/api/lista-nacional/servicos' + qs({ q: nac.q, limite: 400 })); nac.itens = r.itens; nac.fonte = r.fonte }
  catch (e) { falha(e) }
}
function escolherNacional(s: any) {
  const nomeDe = (d: string) => d.replace(/\.$/, '').slice(0, 120)
  const anterior = nac.atual?.descricao  // nome/descrição ainda iguais aos do código anterior: troca junto
  form.codigo_trib_nacional = s.codigo
  if (!form.nome || (anterior && form.nome === nomeDe(anterior))) form.nome = nomeDe(s.descricao)
  if (!form.descricao || form.descricao === anterior) form.descricao = s.descricao
  nac.atual = s; nac.aberta = false
  aplicarSugestao()
}
// Ao escolher o cTribNac: NBS (Anexo VIII), município de incidência (o do emissor) e código municipal já usado
async function aplicarSugestao() {
  const cod = form.codigo_trib_nacional
  if (!/^\d{6}$/.test(cod || '')) { nac.sug = null; return }
  try {
    const r = await api.get(`/api/lista-nacional/servicos/${cod}/sugestao` + qs({ issuer_id: form.issuer_id }))
    if (form.codigo_trib_nacional !== cod) return
    nac.sug = r
    if (r.nbs) form.nbs = r.nbs
    else if (!r.nbs_opcoes.some((n: any) => n.codigo === form.nbs)) form.nbs = ''
    if (r.municipio_incidencia_ibge) form.municipio_incidencia_ibge = r.municipio_incidencia_ibge
    if (r.codigo_trib_municipal) form.codigo_trib_municipal = r.codigo_trib_municipal
  } catch { nac.sug = null }
}
async function conferirCodigo() {
  nac.atual = null
  if (!/^\d{6}$/.test(form.codigo_trib_nacional || '')) return
  try { nac.atual = (await api.get('/api/lista-nacional/servicos' + qs({ q: form.codigo_trib_nacional, limite: 1 }))).itens[0] || false }
  catch { nac.atual = null }
}
watch(() => form.codigo_trib_nacional, conferirCodigo)
function abrirNacional() { nac.aberta = true; if (!nac.itens.length) buscarNacional() }
async function salvar() {
  const body: any = { ...form }
  for (const k of ['codigo_trib_nacional', 'codigo_trib_municipal', 'nbs', 'municipio_incidencia_ibge', 'vigencia_inicio', 'vigencia_fim'])
    if (body[k] === '') body[k] = null
  body.aliquota_iss = body.aliquota_iss === '' ? null : String(body.aliquota_iss).replace(',', '.')
  try {
    body.retencoes = JSON.parse(json.retencoes || '{}'); body.deducoes = JSON.parse(json.deducoes || '{}'); body.ibs_cbs = JSON.parse(json.ibs_cbs || '{}')
  } catch { return falha('Os campos de retenções/deduções/IBS-CBS devem ser JSON válido') }
  for (const k of ['id', 'tenant_id', 'versao', 'revisado_por', 'revisado_em', 'created_at', 'updated_at']) delete body[k]
  try {
    if (form.id) await api.put(`/api/servicos/${form.id}`, body)
    else await api.post('/api/servicos', body)
    avisar('Serviço salvo. Uma nova revisão fiscal é necessária.'); aberto.value = false; carregar()
  } catch (e) { falha(e) }
}
async function revisar(s: any) {
  try { await api.post(`/api/servicos/${s.id}/revisar`); avisar('Revisão fiscal registrada.'); carregar() } catch (e) { falha(e) }
}
</script>

<template>
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Serviços" sub="Perfis fiscais: códigos de tributação, NBS, ISS, retenções e grupo IBS/CBS, com versão e revisão." icone="servico">
      <template #acoes>
        <button v-if="pode.editar()" class="ct-btn sm" :disabled="!emissorDaCarga || carga.rodando" :title="emissorDaCarga ? 'Cria um serviço para cada código da lista nacional que o emissor ainda não tem' : 'Escolha o emissor no filtro abaixo'" @click="carregarListaNacional">
          <Icon nome="busca" />{{ carga.rodando ? 'Carregando…' : 'Carregar lista nacional' }}</button>
        <button v-if="pode.editar()" class="ct-btn ct-btn--primary sm ml-2" :disabled="!emissores.length" @click="editar()"><Icon nome="mais" />Novo serviço</button></template>
      <div class="ct-fields"><div class="ct-field"><label>Emissor</label>
        <select v-model="filtro" class="ct-select"><option value="">Todos</option><option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field span-2"><label>Buscar ({{ visiveis.length }} de {{ lista.length }})</label>
          <div class="ct-search"><input v-model="busca" class="ct-input" placeholder="Código (ex.: 17.19), NBS ou palavras da descrição"><Icon nome="busca" /></div></div></div>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Serviço</th><th>cTribNac</th><th>cTribMun</th><th>NBS</th><th class="n">ISS %</th><th>Retido</th><th>Versão</th><th>Revisão fiscal</th><th></th></tr></thead>
          <tbody>
            <tr v-for="s in visiveis" :key="s.id">
              <td><b>{{ s.nome }}</b><template v-if="!s.nome.endsWith(s.descricao.replace(/\.$/, ''))"><br><small style="color:var(--ct-muted)">{{ s.descricao }}</small></template></td>
              <td class="mono">{{ s.codigo_trib_nacional || '—' }}</td><td class="mono">{{ s.codigo_trib_municipal || '—' }}</td>
              <td class="mono">{{ s.nbs || '—' }}</td>
              <td class="n">{{ s.aliquota_iss ? Number(s.aliquota_iss).toLocaleString('pt-BR', { minimumFractionDigits: 2 }) : '—' }}</td>
              <td>{{ s.iss_retido ? 'Sim' : 'Não' }}</td><td>v{{ s.versao }}</td>
              <td><span class="ct-chip st" :class="s.revisado_em ? 'st-ok' : 'st-aviso'">{{ s.revisado_em ? dataHoraBR(s.revisado_em) : 'pendente' }}</span></td>
              <td class="acoes" v-if="pode.editar()">
                <button class="icone-btn" title="Editar" @click="editar(s)"><Icon nome="editar" /></button>
                <button v-if="!s.revisado_em" class="icone-btn ml-1" title="Marcar como revisado" @click="revisar(s)"><Icon nome="check" /></button>
              </td><td v-else></td>
            </tr>
            <tr v-if="!lista.length"><td colspan="9" class="vazio">Nenhum serviço cadastrado. Escolha o emissor e clique em <b>Carregar lista nacional</b> para trazer todos os serviços oficiais, já com NBS e município.</td></tr>
            <tr v-else-if="!visiveis.length"><td colspan="9" class="vazio">Nenhum serviço encontrado para esta busca.</td></tr>
          </tbody>
        </table>
      </div>
      <Aviso>Códigos, alíquotas e retenções devem ser preenchidos e validados pelo responsável fiscal conforme os parâmetros municipais vigentes para a competência. O sistema não deduz tributação automaticamente.</Aviso>
    </CtCard>
  </section>

  <Modal v-if="aberto" :titulo="form.id ? `Editar serviço (v${form.versao})` : 'Novo serviço'" largo @fechar="aberto = false">
    <form @submit.prevent="salvar" @invalid.capture="avisarInvalido">
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="form.issuer_id" class="ct-select" required :disabled="!!form.id">
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Nome interno</label><input v-model="form.nome" class="ct-input" required></div>
        <div class="ct-field span-2"><label>Descrição do serviço (xDescServ)</label><textarea v-model="form.descricao" class="ct-input" rows="3" required maxlength="2000"></textarea></div>
        <div class="ct-field span-2"><label>Código de tributação nacional (cTribNac)</label>
          <div class="flex gap-2"><input v-model="form.codigo_trib_nacional" class="ct-input" pattern="\d{6}" title="6 dígitos da Lista de Serviços Nacional" style="max-width:140px" placeholder="000000" @change="aplicarSugestao">
            <button type="button" class="ct-btn sm" @click="abrirNacional"><Icon nome="busca" />Buscar na lista nacional</button></div>
          <span v-if="nac.atual" class="ajuda"><b>{{ nac.atual.codigo }}</b> — {{ nac.atual.descricao }}</span>
          <span v-else-if="nac.atual === false" class="ajuda" style="color:var(--ct-bad)">Este código não consta na Lista de Serviços Nacional.</span></div>
        <div class="ct-field"><label>Código municipal</label><input v-model="form.codigo_trib_municipal" class="ct-input" pattern="\d{1,3}" title="até 3 dígitos">
          <span v-if="nac.sug?.codigo_trib_municipal_origem" class="ajuda">Mesmo código usado em "{{ nac.sug.codigo_trib_municipal_origem }}".</span>
          <span v-else-if="nac.sug" class="ajuda">Opcional. Não há tabela nacional: só preencha se a prefeitura exigir um desdobro municipal.</span></div>
        <div class="ct-field" :class="{ 'span-2': (nac.sug?.nbs_opcoes?.length || 0) > 1 }"><label>NBS (9 dígitos)</label>
          <select v-if="(nac.sug?.nbs_opcoes?.length || 0) > 1" v-model="form.nbs" class="ct-select">
            <option value="">Escolha entre as {{ nac.sug.nbs_opcoes.length }} NBS ligadas a este serviço…</option>
            <option v-for="n in nac.sug.nbs_opcoes" :key="n.codigo" :value="n.codigo">{{ n.codigo }} — {{ n.descricao }}</option></select>
          <input v-else v-model="form.nbs" class="ct-input" pattern="\d{9}" title="9 dígitos, sem pontos">
          <span v-if="nac.sug?.nbs" class="ajuda">Preenchida pela correlação oficial (Anexo VIII).</span>
          <span v-else-if="nac.sug && !nac.sug.nbs_opcoes.length" class="ajuda">Sem NBS correlacionada no Anexo VIII.</span></div>
        <div class="ct-field"><label>Município de incidência (IBGE)</label><input v-model="form.municipio_incidencia_ibge" class="ct-input" pattern="\d{7}" placeholder="padrão: do emissor">
          <span v-if="nac.sug?.local_incidencia_excecao" class="ajuda" style="color:var(--ct-warn)">Atenção: neste serviço o ISS é devido no {{ nac.sug.local_incidencia_excecao }} (LC 116, art. 3º). Ajuste se for outro município.</span>
          <span v-else-if="nac.sug" class="ajuda">Município do emissor (regra geral da LC 116, art. 3º).</span></div>
        <div class="ct-field"><label>Tributação ISSQN (tribISSQN)</label><select v-model="form.trib_issqn" class="ct-select">
          <option value="1">1 — Operação tributável</option><option value="2">2 — Imunidade</option><option value="3">3 — Exportação</option><option value="4">4 — Não incidência</option></select></div>
        <div class="ct-field"><label>Alíquota ISS (%)</label><input v-model="form.aliquota_iss" class="ct-input num" inputmode="decimal" placeholder="0,00"></div>
        <label class="ct-check"><input v-model="form.iss_retido" type="checkbox"> ISS retido pelo tomador</label>
        <div class="ct-field"><label>Vigência — início</label><input v-model="form.vigencia_inicio" class="ct-input" type="date"></div>
        <div class="ct-field"><label>Vigência — fim</label><input v-model="form.vigencia_fim" class="ct-input" type="date"></div>
        <div class="ct-field span-2"><label>Retenções federais (JSON)</label><textarea v-model="json.retencoes" class="ct-input mono" rows="2"></textarea></div>
        <div class="ct-field"><label>Deduções (JSON)</label><textarea v-model="json.deducoes" class="ct-input mono" rows="2"></textarea></div>
        <div class="ct-field"><label>IBS/CBS — classificação (JSON)</label><textarea v-model="json.ibs_cbs" class="ct-input mono" rows="2"></textarea>
          <span class="ajuda">Armazenado e versionado; só será enviado na DPS após validação contra o XSD oficial do leiaute com IBS/CBS.</span></div>
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary">Salvar</button><button type="button" class="ct-btn" @click="aberto = false">Cancelar</button></div>
    </form>
  </Modal>

  <Modal v-if="nac.aberta" titulo="Lista de Serviços Nacional (NFS-e)" largo @fechar="nac.aberta = false">
    <div class="ct-search mb-3"><input v-model="nac.q" class="ct-input" placeholder="Código (ex.: 17.19) ou palavras da descrição (ex.: contabilidade)" autofocus><Icon nome="busca" /></div>
    <div class="ct-table-wrap" style="max-height:60vh;overflow:auto"><table class="ct-table">
      <thead><tr><th>Código</th><th>Serviço</th><th></th></tr></thead>
      <tbody>
        <tr v-for="s in nac.itens" :key="s.codigo">
          <td class="mono">{{ s.codigo }}</td>
          <td>{{ s.descricao }}<br><small style="color:var(--ct-muted)">{{ s.item }}</small></td>
          <td class="acoes"><button type="button" class="ct-btn sm" @click="escolherNacional(s)">Usar</button></td>
        </tr>
        <tr v-if="!nac.itens.length"><td colspan="3" class="vazio">Nenhum serviço encontrado.</td></tr>
      </tbody></table></div>
    <p class="text-sm mt-3" style="color:var(--ct-muted)">Fonte: {{ nac.fonte }}. A alíquota e o código municipal continuam definidos pelo município.</p>
  </Modal>
</template>

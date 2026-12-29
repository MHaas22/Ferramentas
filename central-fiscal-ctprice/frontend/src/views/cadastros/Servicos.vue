<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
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
// Códigos em que a SEFIN exige os dados da obra (E0370): mesma lista de backend/app/fiscal/regras_dps.py
const CODIGOS_OBRA = ['070201', '070202', '070401', '070501', '070502', '070601', '070602', '070701', '070801', '071701', '071901', '141403', '141404']
const obra = reactive({ cObra: '', cCIB: '', inscImobFisc: '' })
const json = reactive({ retencoes: '{}', deducoes: '{}', ibs_cbs: '{}' })

const busca = ref('')
const verRetirados = ref(false)
const semAcento = (t: string) => (t || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
const retirados = computed(() => lista.value.filter(s => !s.ativo).length)
const visiveis = computed(() => {
  const base = verRetirados.value ? lista.value : lista.value.filter(s => s.ativo)
  const termos = semAcento(busca.value).replace(/[.\-]/g, '').split(/\s+/).filter(Boolean)
  if (!termos.length) return base
  return base.filter(s => {
    const alvo = semAcento(`${s.nome} ${s.descricao} ${s.codigo_trib_nacional || ''} ${s.nbs || ''}`).replace(/[.\-]/g, '')
    return termos.every(t => alvo.includes(t))
  })
})

// Seleção na tabela: retirar (ou devolver) vários serviços de uma vez. Nada é apagado.
const marcados = ref<Set<string>>(new Set())
const marcadosVisiveis = computed(() => visiveis.value.filter(s => marcados.value.has(s.id)))
const todosMarcados = computed(() => visiveis.value.length > 0 && marcadosVisiveis.value.length === visiveis.value.length)
function marcar(id: string, v: boolean) { const n = new Set(marcados.value); v ? n.add(id) : n.delete(id); marcados.value = n }
function marcarTodos(v: boolean) { const n = new Set(marcados.value); for (const s of visiveis.value) v ? n.add(s.id) : n.delete(s.id); marcados.value = n }
const lote = reactive({ rodando: false })
async function mudarAtivo(itens: any[], ativo: boolean) {
  const ids = itens.filter(s => s.ativo !== ativo).map(s => s.id)
  if (!ids.length || lote.rodando) return
  if (!ativo && ids.length > 1 && !confirm(`Retirar ${ids.length} serviços? Eles deixam de aparecer na emissão, mas o histórico é mantido e dá para devolver depois.`)) return
  lote.rodando = true
  try {
    const r = await api.post('/api/servicos/ativo-lote', { ids, ativo })
    avisar(ativo ? `${r.alterados} serviço(s) devolvido(s) ao emissor.` : `${r.alterados} serviço(s) retirado(s). Use "Mostrar retirados" para vê-los.`)
    marcados.value = new Set(); carregar()
  } catch (e) { falha(e) } finally { lote.rodando = false }
}

// Escolher na lista nacional só os serviços que o emissor presta (caixas de marcar)
const emissorDaCarga = computed(() => filtro.value || (emissores.value.length === 1 ? emissores.value[0].id : ''))
const esc = reactive({ aberta: false, emissor: '', q: '', todos: [] as any[], marcados: new Set<string>(), perfis: [] as any[], rodando: false })
const fmtCod = (c: string) => `${c.slice(0, 2)}.${c.slice(2, 4)}.${c.slice(4)}`
const escPerfil = (c: string) => esc.perfis.find(p => p.codigo_trib_nacional === c)
const escVisiveis = computed(() => {
  const termos = semAcento(esc.q).replace(/[.\-]/g, '').split(/\s+/).filter(Boolean)
  if (!termos.length) return esc.todos
  return esc.todos.filter(s => { const alvo = semAcento(`${s.codigo} ${s.descricao} ${s.item}`).replace(/[.\-]/g, ''); return termos.every(t => alvo.includes(t)) })
})
const escLivres = computed(() => escVisiveis.value.filter(s => !escPerfil(s.codigo)?.ativo))
async function abrirEscolha() {
  Object.assign(esc, { aberta: true, emissor: emissorDaCarga.value || emissores.value[0]?.id || '', q: '', marcados: new Set() })
  try { if (!esc.todos.length) esc.todos = (await api.get('/api/lista-nacional/servicos' + qs({ limite: 400 }))).itens } catch (e) { falha(e) }
}
watch(() => esc.emissor, async (id) => {
  esc.perfis = []; esc.marcados = new Set()
  if (!id) return
  try { esc.perfis = (await api.get('/api/servicos' + qs({ issuer_id: id }))).filter((p: any) => p.codigo_trib_nacional) } catch (e) { falha(e) }
})
function escMarcar(c: string, v: boolean) { const n = new Set(esc.marcados); v ? n.add(c) : n.delete(c); esc.marcados = n }
function escMarcarVisiveis(v: boolean) { const n = new Set(esc.marcados); for (const s of escLivres.value) v ? n.add(s.codigo) : n.delete(s.codigo); esc.marcados = n }
async function adicionarEscolhidos() {
  if (!esc.emissor || !esc.marcados.size || esc.rodando) return
  esc.rodando = true
  try {
    const r = await api.post('/api/lista-nacional/servicos/carregar', { issuer_id: esc.emissor, codigos: [...esc.marcados] })
    const n = (r.criados || 0) + (r.reativados || 0)
    avisar(`${n} serviço(s) adicionado(s). Confira alíquota e código municipal e faça a revisão fiscal.`)
    esc.aberta = false
    if (filtro.value && filtro.value !== esc.emissor) filtro.value = esc.emissor
    else carregar()
  } catch (e) { falha(e) } finally { esc.rodando = false }
}
async function carregar() { try { lista.value = await api.get('/api/servicos' + qs({ issuer_id: filtro.value })) } catch (e) { falha(e) } }
watch(filtro, carregar, { immediate: true })

function editar(s?: any) {
  Object.assign(form, {
    id: '', issuer_id: filtro.value || emissores.value[0]?.id || '', nome: '', descricao: '', codigo_trib_nacional: '',
    codigo_trib_municipal: '', codigo_servico_prefeitura: '', nbs: '', municipio_incidencia_ibge: '', trib_issqn: '1', aliquota_iss: '', iss_retido: false,
    vigencia_inicio: '', vigencia_fim: '', ativo: true,
  }, s ? Object.fromEntries(Object.entries(s).map(([k, v]) => [k, v ?? ''])) : {})
  nac.sug = null
  Object.assign(obra, { cObra: '', cCIB: '', inscImobFisc: '' }, s?.obra || {})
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
    if (r.mei) form.codigo_trib_municipal = ''
    else if (r.codigo_trib_municipal) form.codigo_trib_municipal = r.codigo_trib_municipal
  } catch { nac.sug = null }
}
// Códigos municipais oficiais: API de Parâmetros Municipais do ADN (usa o certificado do emissor)
const adn = reactive({ rodando: false })
async function consultarMunicipais() {
  const cod = form.codigo_trib_nacional
  if (!/^\d{6}$/.test(cod || '') || !form.issuer_id) return falha('Escolha o emissor e o código de tributação nacional primeiro')
  adn.rodando = true
  try {
    const r = await api.post(`/api/lista-nacional/servicos/${cod}/municipais` + qs({ issuer_id: form.issuer_id }), {})
    await aplicarSugestao()
    if (r.sugerido) form.codigo_trib_municipal = r.sugerido
    else if (r.sem_desdobro && !r.codigos_municipais.some((c: any) => c.codigo !== '000')) form.codigo_trib_municipal = ''
    avisar(r.codigos_municipais.length ? `${r.codigos_municipais.length} código(s) municipal(is) consultado(s) no ADN.` : 'O município não administra este código no ADN.')
  } catch (e) { falha(e) } finally { adn.rodando = false }
}
const emissorMei = () => emissores.value.find((x: any) => x.id === form.issuer_id)?.op_simples_nacional === '2'
const emissorGuarulhos = () => emissores.value.find((x: any) => x.id === form.issuer_id)?.municipio_ibge === '3518800'
watch(() => form.issuer_id, () => { if (aberto.value && emissorMei()) { form.codigo_trib_municipal = ''; form.iss_retido = false } })
const municipaisValidos = () => (nac.sug?.codigos_municipais || []).filter((c: any) => c.codigo !== '000')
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
  for (const k of ['codigo_trib_nacional', 'codigo_trib_municipal', 'codigo_servico_prefeitura', 'nbs', 'municipio_incidencia_ibge', 'vigencia_inicio', 'vigencia_fim'])
    if (body[k] === '') body[k] = null
  body.aliquota_iss = body.aliquota_iss === '' ? null : String(body.aliquota_iss).replace(',', '.')
  try {
    body.retencoes = JSON.parse(json.retencoes || '{}'); body.deducoes = JSON.parse(json.deducoes || '{}'); body.ibs_cbs = JSON.parse(json.ibs_cbs || '{}')
  } catch { return falha('Os campos de retenções/deduções/IBS-CBS devem ser JSON válido') }
  body.obra = { cObra: obra.cObra || null, cCIB: obra.cCIB || null, inscImobFisc: obra.inscImobFisc || null }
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

// Link "Corrigir em Cadastros" vindo da fila de emissão: abre o registro para edição
const rota = useRoute(), roteador = useRouter()
watch([lista, () => rota.query.editar], () => {
  const id = rota.query.editar
  const alvo = id && lista.value.find((x: any) => x.id === id)
  if (alvo) { editar(alvo); roteador.replace({ query: {} }) }
})
</script>

<template>
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Serviços" sub="Perfis fiscais: códigos de tributação, NBS, ISS, retenções e grupo IBS/CBS, com versão e revisão." icone="servico">
      <template #acoes>
        <button v-if="pode.editar()" class="ct-btn sm" :disabled="!emissores.length" title="Marque na lista nacional só os serviços que o emissor presta" @click="abrirEscolha">
          <Icon nome="busca" />Escolher da lista nacional</button>
        <button v-if="pode.editar()" class="ct-btn ct-btn--primary sm ml-2" :disabled="!emissores.length" @click="editar()"><Icon nome="mais" />Novo serviço</button></template>
      <div class="ct-fields"><div class="ct-field"><label>Emissor</label>
        <select v-model="filtro" class="ct-select"><option value="">Todos</option><option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field span-2"><label>Buscar ({{ visiveis.length }} de {{ verRetirados ? lista.length : lista.length - retirados }})</label>
          <div class="ct-search"><input v-model="busca" class="ct-input" placeholder="Código (ex.: 17.19), NBS ou palavras da descrição"><Icon nome="busca" /></div></div>
        <label v-if="retirados" class="ct-check"><input v-model="verRetirados" type="checkbox"> Mostrar retirados ({{ retirados }})</label></div>
      <div v-if="pode.editar() && marcadosVisiveis.length" class="barra-lote">
        <b>{{ marcadosVisiveis.length }} selecionado(s)</b>
        <button v-if="marcadosVisiveis.some(s => s.ativo)" class="ct-btn sm" :disabled="lote.rodando" @click="mudarAtivo(marcadosVisiveis, false)">Retirar do emissor</button>
        <button v-if="marcadosVisiveis.some(s => !s.ativo)" class="ct-btn sm" :disabled="lote.rodando" @click="mudarAtivo(marcadosVisiveis, true)">Devolver ao emissor</button>
        <button class="ct-btn sm" @click="marcados = new Set()">Limpar seleção</button></div>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th v-if="pode.editar()" class="sel"><input type="checkbox" :checked="todosMarcados" :disabled="!visiveis.length" title="Marcar todos os listados" @change="marcarTodos(($event.target as HTMLInputElement).checked)"></th><th>Serviço</th><th>cTribNac</th><th>cTribMun</th><th>NBS</th><th class="n">ISS %</th><th>Retido</th><th>Versão</th><th>Revisão fiscal</th><th></th></tr></thead>
          <tbody>
            <tr v-for="s in visiveis" :key="s.id" :class="{ retirado: !s.ativo }">
              <td v-if="pode.editar()" class="sel"><input type="checkbox" :checked="marcados.has(s.id)" @change="marcar(s.id, ($event.target as HTMLInputElement).checked)"></td>
              <td><b>{{ s.nome }}</b><span v-if="!s.ativo" class="ct-chip st st-aviso ml-2">retirado</span><template v-if="!s.nome.endsWith(s.descricao.replace(/\.$/, ''))"><br><small style="color:var(--ct-muted)">{{ s.descricao }}</small></template></td>
              <td class="mono">{{ s.codigo_trib_nacional || '—' }}</td><td class="mono">{{ s.codigo_trib_municipal || '—' }}</td>
              <td class="mono">{{ s.nbs || '—' }}</td>
              <td class="n">{{ s.aliquota_iss ? Number(s.aliquota_iss).toLocaleString('pt-BR', { minimumFractionDigits: 2 }) : '—' }}</td>
              <td>{{ s.iss_retido ? 'Sim' : 'Não' }}</td><td>v{{ s.versao }}</td>
              <td><span class="ct-chip st" :class="s.revisado_em ? 'st-ok' : 'st-aviso'">{{ s.revisado_em ? dataHoraBR(s.revisado_em) : 'pendente' }}</span></td>
              <td class="acoes" v-if="pode.editar()">
                <button class="icone-btn" title="Editar" @click="editar(s)"><Icon nome="editar" /></button>
                <button v-if="!s.revisado_em" class="icone-btn ml-1" title="Marcar como revisado" @click="revisar(s)"><Icon nome="check" /></button>
                <button v-if="s.ativo" class="icone-btn ml-1" title="Retirar do emissor (não aparece mais na emissão)" :disabled="lote.rodando" @click="mudarAtivo([s], false)">✕</button>
                <button v-else class="ct-btn sm ml-1" :disabled="lote.rodando" @click="mudarAtivo([s], true)">Devolver</button>
              </td><td v-else></td>
            </tr>
            <tr v-if="!lista.length || (!visiveis.length && !busca)"><td :colspan="pode.editar() ? 10 : 9" class="vazio">Nenhum serviço ativo. Clique em <b>Escolher da lista nacional</b> e marque os serviços que o emissor presta; eles já vêm com NBS e município.</td></tr>
            <tr v-else-if="!visiveis.length"><td :colspan="pode.editar() ? 10 : 9" class="vazio">Nenhum serviço encontrado para esta busca.</td></tr>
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
        <div v-if="emissorMei()" class="ct-field"><label>Código municipal</label>
          <span class="ajuda">Emissor MEI não informa código municipal: a SEFIN rejeita com E0313.</span></div>
        <div v-else class="ct-field"><label>Código municipal</label>
          <select v-if="municipaisValidos().length" v-model="form.codigo_trib_municipal" class="ct-select">
            <option v-if="nac.sug.codigos_municipais.some((c: any) => c.codigo === '000')" value="">Sem desdobro municipal</option>
            <option v-else value="">Escolha o código municipal…</option>
            <option v-for="c in municipaisValidos()" :key="c.codigo" :value="c.codigo">{{ c.codigo }}{{ c.aliquota ? ` — ISS ${String(c.aliquota).replace('.', ',')}%` : '' }}</option></select>
          <input v-else v-model="form.codigo_trib_municipal" class="ct-input" inputmode="numeric" maxlength="3" pattern="\d{3}" title="Exatamente 3 dígitos, como a prefeitura publica (ex.: 001)">
          <span v-if="form.codigo_trib_municipal && !/^\d{3}$/.test(form.codigo_trib_municipal)" class="erro-campo">O código municipal precisa ter exatamente 3 dígitos. Confira o código publicado pela prefeitura.</span>
          <span v-if="nac.sug?.codigos_municipais" class="ajuda">Lista oficial do município (ADN, Parâmetros Municipais).</span>
          <span v-else-if="nac.sug?.codigo_trib_municipal_origem" class="ajuda">Mesmo código usado em "{{ nac.sug.codigo_trib_municipal_origem }}".</span>
          <button v-if="/^\d{6}$/.test(form.codigo_trib_nacional || '')" type="button" class="ct-btn sm" :disabled="adn.rodando" @click="consultarMunicipais">{{ adn.rodando ? 'Consultando…' : 'Consultar códigos municipais no ADN' }}</button></div>
        <div v-if="emissorGuarulhos() || form.codigo_servico_prefeitura" class="ct-field"><label>Código do serviço na prefeitura</label>
          <input v-model="form.codigo_servico_prefeitura" class="ct-input" inputmode="numeric" maxlength="20" pattern="\d{4,20}" title="Só números, como no cadastro da empresa em Guarulhos">
          <span class="ajuda">Usado só no envio a Guarulhos. É a atividade do cadastro municipal: CNAE mais 2 dígitos, sem pontos (ex.: 493020101).</span></div>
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
        <template v-if="CODIGOS_OBRA.includes(form.codigo_trib_nacional) || obra.cObra || obra.cCIB || obra.inscImobFisc">
          <div class="ct-field"><label>Obra: CNO ou CEI</label><input v-model.trim="obra.cObra" class="ct-input" maxlength="30">
            <span class="ajuda">Este serviço só é autorizado com a identificação da obra (E0370). Vai em todas as notas deste perfil: para outra obra, crie outro serviço.</span></div>
          <div class="ct-field"><label>Obra: CIB</label><input v-model.trim="obra.cCIB" class="ct-input" pattern="[A-Za-z0-9]{8}" title="8 caracteres" maxlength="8">
            <span class="ajuda">Só quando a obra não tem CNO nem CEI.</span></div>
          <div class="ct-field"><label>Obra: inscrição imobiliária</label><input v-model.trim="obra.inscImobFisc" class="ct-input" maxlength="30">
            <span class="ajuda">Opcional.</span></div>
        </template>
        <div class="ct-field"><label>Tributação ISSQN (tribISSQN)</label><select v-model="form.trib_issqn" class="ct-select">
          <option value="1">1 — Operação tributável</option><option value="2">2 — Imunidade</option><option value="3">3 — Exportação</option><option value="4">4 — Não incidência</option></select></div>
        <div class="ct-field"><label>Alíquota ISS (%)</label><input v-model="form.aliquota_iss" class="ct-input num" inputmode="decimal" placeholder="0,00"></div>
        <label class="ct-check"><input v-model="form.iss_retido" type="checkbox" :disabled="emissorMei() && !form.iss_retido"> ISS retido pelo tomador</label>
        <span v-if="emissorMei()" class="ajuda">Emissor MEI: sem retenção do ISS (E0583) e a alíquota não vai na nota (E0600).</span>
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
  <Modal v-if="esc.aberta" titulo="Escolher serviços da lista nacional" largo @fechar="esc.aberta = false">
    <div class="ct-fields">
      <div class="ct-field"><label>Emissor</label><select v-model="esc.emissor" class="ct-select">
        <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
      <div class="ct-field span-2"><label>Buscar ({{ escVisiveis.length }} de {{ esc.todos.length }})</label>
        <div class="ct-search"><input v-model="esc.q" class="ct-input" placeholder="Código (ex.: 17.19) ou palavras (ex.: contabilidade)" autofocus><Icon nome="busca" /></div></div></div>
    <div class="flex gap-2 items-center my-2 text-sm">
      <button type="button" class="ct-btn sm" :disabled="!escLivres.length" @click="escMarcarVisiveis(true)">Marcar os {{ escLivres.length }} listados</button>
      <button type="button" class="ct-btn sm" :disabled="!esc.marcados.size" @click="esc.marcados = new Set()">Desmarcar todos</button>
      <span style="color:var(--ct-muted)">Marque só os serviços que a empresa presta.</span></div>
    <div class="ct-table-wrap" style="max-height:55vh;overflow:auto"><table class="ct-table">
      <tbody>
        <tr v-for="s in escVisiveis" :key="s.codigo">
          <template v-if="escPerfil(s.codigo)?.ativo">
            <td class="sel"><input type="checkbox" checked disabled></td>
            <td class="mono">{{ fmtCod(s.codigo) }}</td><td>{{ s.descricao }} <span class="ct-chip st st-ok ml-1">já prestado</span></td>
          </template>
          <template v-else>
            <td class="sel"><input :id="'esc-' + s.codigo" type="checkbox" :checked="esc.marcados.has(s.codigo)" @change="escMarcar(s.codigo, ($event.target as HTMLInputElement).checked)"></td>
            <td class="mono"><label :for="'esc-' + s.codigo">{{ fmtCod(s.codigo) }}</label></td>
            <td><label :for="'esc-' + s.codigo">{{ s.descricao }}</label><small v-if="escPerfil(s.codigo)" style="color:var(--ct-muted)"> (retirado antes; volta com a configuração que tinha)</small></td>
          </template>
        </tr>
        <tr v-if="!escVisiveis.length"><td colspan="3" class="vazio">Nenhum serviço encontrado.</td></tr>
      </tbody></table></div>
    <div class="ct-actions">
      <button type="button" class="ct-btn ct-btn--primary" :disabled="!esc.emissor || !esc.marcados.size || esc.rodando" @click="adicionarEscolhidos">
        {{ esc.rodando ? 'Adicionando…' : `Adicionar ${esc.marcados.size} serviço(s)` }}</button>
      <button type="button" class="ct-btn" @click="esc.aberta = false">Cancelar</button></div>
  </Modal>
</template>

<style scoped>
.sel { width: 36px; text-align: center }
.sel input { width: 18px; height: 18px; accent-color: var(--ct-green-700) }
tr.retirado td { opacity: .6 }
.barra-lote { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding: 8px 12px; margin: 8px 0;
  border-radius: 10px; background: var(--ct-surface-2, rgba(0,0,0,.04)) }
label[for] { cursor: pointer }
</style>

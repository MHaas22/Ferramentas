<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, baixar, qs } from '../api'
import { consultaPublicaUrl } from '../format'
import CtCard from '../components/CtCard.vue'
import Modal from '../components/Modal.vue'
import Aviso from '../components/Aviso.vue'
import Icon from '../components/Icon.vue'
import NotasSubnav from '../components/NotasSubnav.vue'
import ProgressoEmissao from '../components/ProgressoEmissao.vue'
import StatusChip from '../components/StatusChip.vue'
import VerNota from '../components/VerNota.vue'
import { useEmissores } from '../comum'
import { AMBIENTE, MEIOS_PAG, STATUS, brl, competenciaBR, dataHoraBR, documentoBR, paraDecimal, temNotaParaVer } from '../format'
import { avisar, falha, pode } from '../store'

const route = useRoute(), router = useRouter()
const sub = computed(() => (route.params.sub === 'nova' ? 'nova' : 'fila'))
const { emissores } = useEmissores()

// ------------------------------------------------------------------ fila
const GRUPOS = [
  { id: '', rotulo: 'Todas' },
  { id: 'aguardando_aprovacao,rascunho', rotulo: 'Para aprovar' },
  { id: 'pendente,transmitindo', rotulo: 'Na fila' },
  { id: 'bloqueado,resultado_incerto,rejeitado', rotulo: 'Com problema' },
  { id: 'autorizado', rotulo: 'Autorizadas' },
  { id: 'cancelado', rotulo: 'Canceladas' },
]
const filtro = reactive({ status: 'aguardando_aprovacao,rascunho', issuer_id: '', competencia: '', q: '', email: '' })
// botão dos alertas do Painel: /emissoes?status=...&email=falhou abre a fila já filtrada
watch(() => [route.query.status, route.query.email], ([s, e]) => {
  if (typeof s === 'string') filtro.status = s
  filtro.email = e === 'falhou' ? 'falhou' : ''
}, { immediate: true })
const jobs = ref<any[]>([]), total = ref(0)
const sel = ref<Set<string>>(new Set())
const filtrosApi = () => ({ ...filtro, competencia: filtro.competencia ? filtro.competencia + '-01' : '' })
// PDF das notas do filtro marcado na tela (botões, emissor, competência e tomador)
const gerandoPdf = ref(false)
async function gerarPdf() {
  gerandoPdf.value = true
  try {
    const d = new Date(), dia = [d.getFullYear(), d.getMonth() + 1, d.getDate()].map(x => String(x).padStart(2, '0')).join('-')
    const grupo = (GRUPOS.find(g => g.id === filtro.status)?.rotulo || 'filtro').toLowerCase().replace(/ /g, '-')
    await baixar('/api/emissoes/relatorio.pdf' + qs(filtrosApi()), `fila-emissao-${grupo}-${dia}.pdf`)
  } catch (e) { falha(e) } finally { gerandoPdf.value = false }
}
async function carregar() {
  try {
    const r = await api.get('/api/emissoes' + qs({ ...filtrosApi(), limit: 500 }))
    jobs.value = r.itens; total.value = r.total
    sel.value = new Set([...sel.value].filter(id => r.itens.some((j: any) => j.id === id)))
  } catch (e) { falha(e) }
}
let t: number | undefined, auto: number | undefined
watch(filtro, () => { clearTimeout(t); t = window.setTimeout(carregar, 250) }, { deep: true, immediate: true })
// aviso "Abrir a nota" (qualquer tela): /emissoes?abrir=<job>
watch(() => route.query.abrir, (id) => {
  if (typeof id !== 'string' || !id) return
  abrir({ id })
  router.replace({ query: { ...route.query, abrir: undefined } })
}, { immediate: true })
onMounted(() => { auto = window.setInterval(() => sub.value === 'fila' && !det.value && carregar(), 30000) })
onBeforeUnmount(() => clearInterval(auto))
const aprovaveis = computed(() => jobs.value.filter(j => j.status === 'aguardando_aprovacao'))
function alternarSel(id: string) { const s = new Set(sel.value); s.has(id) ? s.delete(id) : s.add(id); sel.value = s }
// Barra de processamento: notas encaminhadas (aprovadas) acompanhadas até o fim; sobrevive a recarregar a página
const CHAVE_ACOMP = 'ct-acompanhamento-emissoes'
const acompanhando = ref<string[]>((() => { try { return JSON.parse(localStorage.getItem(CHAVE_ACOMP) || '[]') } catch { return [] } })())
watch(acompanhando, v => { try { v.length ? localStorage.setItem(CHAVE_ACOMP, JSON.stringify(v)) : localStorage.removeItem(CHAVE_ACOMP) } catch { /* sem armazenamento */ } })
function acompanhar(ids: string[]) { if (ids.length) acompanhando.value = [...ids] }
function verProblemas() { filtro.status = 'bloqueado,resultado_incerto,rejeitado' }
async function aprovarLote() {
  try {
    const ids = [...sel.value]
    const r = await api.post('/api/emissoes/aprovar-lote', { ids })
    avisar(`${r.aprovados} aprovada(s).` + (r.erros.length ? ` ${r.erros.length} com erro: ${r.erros[0].erro}` : ''), r.erros.length ? 'erro' : 'ok')
    const comErro = new Set(r.erros.map((e: any) => e.id))
    acompanhar(ids.filter(id => !comErro.has(id)))
    sel.value = new Set(); carregar()
  } catch (e) { falha(e) }
}

// ------------------------------------------------------------------ detalhe
const det = ref<any>(null)
const verNota = ref<any>(null)  // documento da nota aberta na tela
const canc = reactive({ aberto: false, codigo_motivo: '1', motivo: '' })
watch(sub, () => { det.value = null; canc.aberto = false; troca.aberto = false; venda.aberto = false })
async function abrir(j: any) { if (det.value?.id !== j.id) { repro.value = null; venda.aberto = false } try { det.value = await api.get(`/api/emissoes/${j.id}`) } catch (e) { falha(e) } }
const repro = ref<{ correcoes: string[]; pendencias: any[] } | null>(null)
// Trocar serviço: nota avulsa/do painel ainda não transmitida (a do painel chega com o serviço a conferir)
const troca = reactive<{ aberto: boolean; lista: any[]; id: string }>({ aberto: false, lista: [], id: '' })
const podeTrocar = computed(() => !!det.value && !det.value.rule_id && (det.value.modelo || 'NFSE') === 'NFSE'
  && (det.value.status === 'rejeitado' || (['rascunho', 'aguardando_aprovacao', 'bloqueado'].includes(det.value.status) && !det.value.document_id)))
async function abrirTroca() {
  try {
    const ss = await api.get('/api/servicos' + qs({ issuer_id: det.value.issuer_id }))
    troca.lista = ss.filter((s: any) => s.ativo); troca.id = det.value.snapshot?.service?.id || ''; troca.aberto = true
  } catch (e) { falha(e) }
}
async function trocarServico() {
  try {
    const r = await api.post(`/api/emissoes/${det.value.id}/trocar-servico`, { service_profile_id: troca.id })
    avisar(r.status === 'bloqueado' ? 'Serviço trocado, mas há pendências: veja o motivo.' : 'Serviço trocado. Confira e aprove.', r.status === 'bloqueado' ? 'erro' : 'ok')
    troca.aberto = false; await abrir(det.value); carregar()
  } catch (e) { falha(e) }
}
// Venda do painel (NF-e): produto e forma de pagamento, que o painel não informa; a quantidade sai do preço do produto
const venda = reactive<{ aberto: boolean; lista: any[]; id: string; meio: string; salvando: boolean }>({ aberto: false, lista: [], id: '', meio: '', salvando: false })
const podeAjustarVenda = computed(() => !!det.value && det.value.modelo === '55' && det.value.origem === 'painel'
  && (det.value.status === 'rejeitado' || (['aguardando_aprovacao', 'bloqueado'].includes(det.value.status))))
async function abrirVenda() {
  try {
    const ps = await api.get('/api/produtos' + qs({ issuer_id: det.value.issuer_id }))
    venda.lista = (ps.itens || ps).filter((p: any) => p.ativo)
    venda.id = det.value.snapshot?.venda?.product_id || ''; venda.meio = det.value.snapshot?.venda?.meio || ''; venda.aberto = true
  } catch (e) { falha(e) }
}
async function ajustarVenda() {
  if (venda.salvando) return
  venda.salvando = true
  try {
    const r = await api.post(`/api/emissoes/${det.value.id}/ajustar-venda`, { product_id: venda.id, meio: venda.meio })
    const falta = r.status === 'bloqueado'
    avisar(falta ? 'Venda atualizada, mas há pendências: veja o motivo.' : 'Venda atualizada. Confira e aprove.', falta ? 'erro' : 'ok')
    venda.aberto = false; repro.value = null; await abrir(det.value); carregar()
  } catch (e) { falha(e) } finally { venda.salvando = false }
}
const ROTA_CADASTRO: Record<string, string> = { emissor: 'emissores', tomador: 'tomadores', servico: 'servicos', produto: 'produtos', regra: 'regras' }
function irCorrigir(p: any) {
  if (!ROTA_CADASTRO[p.onde]) return
  router.push({ path: '/cadastros/' + ROTA_CADASTRO[p.onde], query: p.id ? { editar: p.id } : {} })
}
async function acao(nome: string, msg: string) {
  try {
    const r = await api.post(`/api/emissoes/${det.value.id}/${nome}`)
    if (nome === 'reprocessar') {
      repro.value = { correcoes: r.correcoes || [], pendencias: r.pendencias || [] }
      msg = r.pendencias?.length ? 'Ainda há pendências: veja onde corrigir e reprocesse de novo.' : 'Reprocessada. Confira e aprove.'
      avisar(msg, r.pendencias?.length ? 'erro' : 'ok')
    } else avisar(msg)
    if (nome === 'aprovar' || nome === 'reenviar-mesma-dps') acompanhar([det.value.id])
    await abrir(det.value); carregar()
  } catch (e) { falha(e) }
}
async function cancelar() {
  try {
    await api.post(`/api/emissoes/${det.value.id}/cancelar-nfse`, { codigo_motivo: canc.codigo_motivo, motivo: canc.motivo })
    avisar('Pedido de cancelamento registrado. O worker transmitirá o evento.'); canc.aberto = false; canc.motivo = ''; abrir(det.value)
  } catch (e) { falha(e) }
}
const baixandoDanfse = ref(false)
const danfseFalhou = ref('')  // chave da nota cujo DANFSe não veio: mostra a Consulta Pública
async function baixarDanfse() {
  baixandoDanfse.value = true
  const chave = det.value.documento.chave_acesso
  try { await baixar(`/api/documentos/${det.value.documento.id}/danfse`, `DANFSe-${chave}.pdf`); await abrir(det.value) }
  catch (e) { danfseFalhou.value = chave; falha(e) } finally { baixandoDanfse.value = false }
}
async function copiarChave() {
  try { await navigator.clipboard.writeText(det.value.documento.chave_acesso); avisar('Chave de acesso copiada.') }
  catch { avisar('Não foi possível copiar: selecione a chave na tela.', 'erro') }
}
function download(tipo: string) {
  const d = det.value.documento
  const nome = tipo === 'dps' ? `DPS-${d.id_dps}.xml` : tipo === 'nfse' ? `NFSe-${d.chave_acesso}.xml` : `DANFSe-${d.chave_acesso}.pdf`
  baixar(`/api/documentos/${d.id}/${tipo}`, nome).catch(falha)
}

// ------------------------------------------------------------------ nova emissão
const modo = ref<'avulsa' | 'lote'>('avulsa')
const hoje = new Date()
const av = reactive<any>({ issuer_id: '', customer_id: '', service_profile_id: '', valor: '', competencia: `${hoje.getFullYear()}-${String(hoje.getMonth() + 1).padStart(2, '0')}`, descricao_complementar: '' })
const tomadores = ref<any[]>([]), servicos = ref<any[]>([])
const sim = ref<any>(null)
const lote = reactive<Record<string, { marcado: boolean; valor: string }>>({})
watch(() => av.issuer_id, async v => {
  if (!v) return
  try {
    const [tt, ss] = await Promise.all([api.get('/api/tomadores' + qs({ issuer_id: v, limit: 1000 })), api.get('/api/servicos' + qs({ issuer_id: v }))])
    tomadores.value = tt.itens; servicos.value = ss; sim.value = null
    for (const k of Object.keys(lote)) delete lote[k]
    for (const c of tt.itens) lote[c.id] = { marcado: false, valor: '' }
  } catch (e) { falha(e) }
})
watch(emissores, v => { if (!av.issuer_id && v.length) av.issuer_id = v[0].id }, { immediate: true })
const SEM_TOMADOR = 'sem-tomador'
function corpo(customer_id = av.customer_id, valorTxt = av.valor) {
  const valor = paraDecimal(valorTxt)
  if (!valor) throw new Error('Valor inválido. Use o formato 1.500,00')
  const sem = customer_id === SEM_TOMADOR
  return { issuer_id: av.issuer_id, customer_id: sem ? null : customer_id, sem_tomador: sem, service_profile_id: av.service_profile_id, valor,
    competencia: av.competencia + '-01', descricao_complementar: av.descricao_complementar || null }
}
async function simular() { try { sim.value = await api.post('/api/emissoes/simular', corpo()) } catch (e) { falha(e) } }
const criando = ref(false)  // o segundo clique, antes de o primeiro terminar, criaria a nota de novo
async function criarAvulsa() {
  if (criando.value) return
  criando.value = true
  try {
    const j = await api.post('/api/emissoes/avulsa', corpo())
    if (j.status === 'rascunho') await api.post(`/api/emissoes/${j.id}/enviar-para-aprovacao`)
    avisar('Emissão criada e enviada para aprovação.'); sim.value = null
    filtro.status = 'aguardando_aprovacao,rascunho'; router.push('/emissoes')
  } catch (e) { falha(e) } finally { criando.value = false }
}
const envio = reactive({ feito: 0, total: 0 })
async function criarLote() {
  if (criando.value) return
  criando.value = true
  try {
    const itens = Object.entries(lote).filter(([, v]) => v.marcado).map(([id, v]) => corpo(id, v.valor || av.valor))
    if (!itens.length) return falha('Marque ao menos um tomador')
    const r = await api.post('/api/emissoes/lote', { itens })
    Object.assign(envio, { feito: 0, total: r.ids.length })
    for (const id of r.ids) { await api.post(`/api/emissoes/${id}/enviar-para-aprovacao`).catch(() => null); envio.feito++ }
    avisar(`${r.criados} emissão(ões) criada(s) e enviadas para aprovação.`); router.push('/emissoes')
  } catch (e) { falha(e) } finally { criando.value = false; Object.assign(envio, { feito: 0, total: 0 }) }
}
const SITUACAO_EVENTO: Record<string, string> = {
  pendente: 'Aguardando envio', registrado: 'Homologado (NFS-e cancelada)', rejeitado: 'Recusado',
  resultado_incerto: 'Sem resposta: a Central tenta de novo; se continuar, confira na Consulta Pública e peça outra vez',
}
function retornoEvento(e: any): string {
  const r = e.resposta || {}
  const msgs = (r.mensagens || []).map((m: any) => [m.Codigo || m.codigo, m.Descricao || m.descricao].filter(Boolean).join(' ')).filter(Boolean)
  return msgs.join('; ') || r.erro || (r.envios ? `Envios: ${r.envios}` : '—')
}
const MOTIVOS = [{ v: '1', t: '1 — Erro na emissão' }, { v: '2', t: '2 — Serviço não prestado' }, { v: '9', t: '9 — Outros' }]
</script>

<template>
  <NotasSubnav />

  <section v-if="sub === 'fila'" class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Fila de emissão" :sub="`${total} registro(s). Aprove, acompanhe e trate rejeições.`" icone="fila">
      <template #acoes>
        <button v-if="pode.aprovar() && sel.size" class="ct-btn ct-btn--primary sm" @click="aprovarLote"><Icon nome="check" />Aprovar {{ sel.size }} selecionada(s)</button>
        <button class="ct-btn sm" :disabled="gerandoPdf || !jobs.length" title="Baixa em PDF as notas dos filtros marcados"
                @click="gerarPdf"><Icon nome="importar" />{{ gerandoPdf ? 'Gerando…' : 'Gerar PDF' }}</button>
      </template>
      <ProgressoEmissao v-if="acompanhando.length" :ids="acompanhando" @fechar="acompanhando = []" @problemas="verProblemas" @mudou="carregar" />
      <div class="sub-abas mb-4">
        <button v-for="g in GRUPOS" :key="g.id" class="sub-aba" :aria-selected="filtro.status === g.id" @click="filtro.status = g.id">{{ g.rotulo }}</button>
      </div>
      <div v-if="filtro.email" class="ct-warn mb-3">Somente notas com e-mail que falhou no envio.
        <button class="ct-btn sm ml-2" @click="filtro.email = ''; router.replace({ query: {} })">Mostrar todas</button></div>
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="filtro.issuer_id" class="ct-select"><option value="">Todos</option>
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Competência</label><input v-model="filtro.competencia" class="ct-input" type="month"></div>
        <div class="ct-field"><label>Tomador</label><div class="ct-search"><input v-model="filtro.q" class="ct-input" placeholder="Nome do tomador"><Icon nome="busca" /></div></div>
      </div>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr>
            <th><input v-if="aprovaveis.length && pode.aprovar()" type="checkbox" aria-label="Selecionar todas"
                       :checked="aprovaveis.every(j => sel.has(j.id))" @change="sel = ($event.target as HTMLInputElement).checked ? new Set(aprovaveis.map(j => j.id)) : new Set()"></th>
            <th>Agendada</th><th>Tomador</th><th>Competência</th><th class="n">Valor</th><th>Origem</th><th>Ambiente</th><th>Situação</th><th></th></tr></thead>
          <tbody>
            <tr v-for="j in jobs" :key="j.id">
              <td><input v-if="j.status === 'aguardando_aprovacao' && pode.aprovar()" type="checkbox" :checked="sel.has(j.id)" @change="alternarSel(j.id)"></td>
              <td>{{ dataHoraBR(j.agendado_para) }}<span v-if="j.atrasado" class="ct-chip st st-aviso ml-1">atrasada</span></td>
              <td><b>{{ j.tomador }}</b><br><small class="mono" style="color:var(--ct-muted)">{{ documentoBR(j.tomador_documento) }}</small></td>
              <td>{{ competenciaBR(j.competencia) }}</td>
              <td class="n">{{ brl(j.valor) }}</td>
              <td>{{ j.origem }}</td>
              <td><span class="selo-amb" :class="j.ambiente">{{ AMBIENTE[j.ambiente] }}</span></td>
              <td><StatusChip :status="j.status" /><div v-if="j.status_motivo" class="text-xs mt-1" style="color:var(--ct-muted);max-width:280px">{{ j.status_motivo }}</div></td>
              <td class="acoes"><button v-if="temNotaParaVer(j.documento)" class="ct-btn sm mr-2" @click="verNota = j.documento"><Icon nome="emissao" />Ver nota</button>
                <button class="ct-btn sm" @click="abrir(j)"><Icon nome="olho" />Abrir</button></td>
            </tr>
            <tr v-if="!jobs.length"><td colspan="9" class="vazio">Nenhuma emissão neste filtro.</td></tr>
          </tbody>
        </table>
      </div>
    </CtCard>
  </section>

  <section v-else class="ct-grid">
    <CtCard titulo="Nova emissão" sub="Avulsa para um tomador ou em lote para vários. Passa por simulação, revisão e aprovação." icone="emissao">
      <div class="sub-abas mb-4">
        <button class="sub-aba" :aria-selected="modo === 'avulsa'" @click="modo = 'avulsa'">Avulsa</button>
        <button class="sub-aba" :aria-selected="modo === 'lote'" @click="modo = 'lote'">Lote</button>
      </div>
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="av.issuer_id" class="ct-select">
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }} ({{ AMBIENTE[e.ambiente] }})</option></select></div>
        <div class="ct-field"><label>Serviço</label><select v-model="av.service_profile_id" class="ct-select"><option value="">Selecione…</option>
          <option v-for="s in servicos.filter(x => x.ativo || x.id === av.service_profile_id)" :key="s.id" :value="s.id">{{ s.nome }}{{ s.codigo_trib_nacional && !/^\d\d\.\d\d\.\d\d /.test(s.nome) ? ` (${s.codigo_trib_nacional})` : '' }}</option></select>
          <span v-if="!servicos.some(x => x.ativo)" class="ajuda" style="color:var(--ct-warn)">Este emissor ainda não tem serviços prestados. <router-link to="/cadastros/emissores">Atribua em Cadastros › Emissores</router-link> (editar o emissor › Serviços prestados).</span>
          <span v-else class="ajuda">Só aparecem os serviços atribuídos a este emissor.</span></div>
        <div v-if="modo === 'avulsa'" class="ct-field"><label>Tomador</label><select v-model="av.customer_id" class="ct-select"><option value="">Selecione…</option>
          <option :value="SEM_TOMADOR">Tomador não informado</option>
          <option v-for="c in tomadores" :key="c.id" :value="c.id">{{ c.razao_social }}</option></select></div>
        <div class="ct-field"><label>{{ modo === 'lote' ? 'Valor padrão (R$)' : 'Valor (R$)' }}</label><input v-model="av.valor" class="ct-input num" inputmode="decimal" placeholder="0,00"></div>
        <div class="ct-field"><label>Competência</label><input v-model="av.competencia" class="ct-input" type="month"></div>
        <div class="ct-field span-2"><label>Complemento da descrição</label><input v-model="av.descricao_complementar" class="ct-input"></div>
      </div>
      <div v-if="modo === 'avulsa'" class="ct-actions">
        <button class="ct-btn" :disabled="!av.customer_id || !av.service_profile_id" @click="simular"><Icon nome="olho" />Simular e validar</button>
        <button class="ct-btn ct-btn--primary" :disabled="!sim?.valido || criando" @click="criarAvulsa"><Icon nome="check" />Enviar para aprovação</button>
      </div>
      <template v-else>
        <div class="ct-table-wrap mb-4"><table class="ct-table">
          <thead><tr><th></th><th>Tomador</th><th>CPF/CNPJ</th><th class="n">Valor (vazio = padrão)</th></tr></thead>
          <tbody><tr v-for="c in tomadores" :key="c.id">
            <td><input v-model="lote[c.id].marcado" type="checkbox"></td><td>{{ c.razao_social }}</td><td class="mono">{{ documentoBR(c.documento) }}</td>
            <td class="n"><input v-model="lote[c.id].valor" class="ct-input num" style="min-height:38px;max-width:150px" inputmode="decimal" placeholder="0,00"></td></tr>
            <tr v-if="!tomadores.length"><td colspan="4" class="vazio">Nenhum tomador neste emissor.</td></tr></tbody>
        </table></div>
        <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="!av.service_profile_id || criando" @click="criarLote"><Icon nome="check" />{{ envio.total ? `Enviando ${envio.feito} de ${envio.total}…` : 'Criar lote e enviar para aprovação' }}</button></div>
        <progress v-if="envio.total" class="w-full mt-2" :value="envio.feito" :max="envio.total" aria-label="Envio do lote para aprovação"></progress>
      </template>
      <Aviso>A simulação monta a DPS de pré-visualização (número 0, sem assinatura) e não grava nada. Após aprovada, o worker numera, assina, valida e transmite.</Aviso>
    </CtCard>

    <CtCard v-if="modo === 'avulsa' && sim" titulo="Resultado da simulação" :sub="sim.valido ? 'DPS válida para os cadastros informados.' : 'Corrija os itens abaixo.'" :icone="sim.valido ? 'check' : 'alerta'">
      <ul v-if="sim.erros.length" class="grid gap-2 mb-3"><li v-for="(e, i) in sim.erros" :key="i" class="ct-alert">{{ e }}</li></ul>
      <pre v-if="sim.xml_previa" class="xml">{{ sim.xml_previa }}</pre>
      <p class="text-sm mt-2" style="color:var(--ct-muted)">Ambiente do emissor: {{ AMBIENTE[sim.ambiente] }}. A conformidade final é verificada com o XSD oficial antes da transmissão.</p>
    </CtCard>
  </section>

  <Modal v-if="det" :titulo="`Emissão — ${det.tomador}`" largo @fechar="det = null">
    <div class="flex flex-wrap gap-2 items-center mb-3">
      <StatusChip :status="det.status" /><span class="selo-amb" :class="det.ambiente">{{ AMBIENTE[det.ambiente] }}</span>
      <span class="ct-chip">{{ det.origem }}</span><span v-if="det.atrasado" class="ct-chip st st-aviso">atrasada</span>
    </div>
    <div v-if="det.status_motivo" :class="['bloqueado', 'rejeitado', 'resultado_incerto'].includes(det.status) ? 'ct-alert' : 'ct-warn'" class="mb-3">{{ det.status_motivo }}</div>
    <div v-if="repro?.correcoes.length" class="ct-warn mb-3"><b>Corrigido automaticamente no cadastro:</b>
      <ul class="lista-pend"><li v-for="c in repro.correcoes" :key="c">{{ c }}</li></ul></div>
    <div v-if="(repro?.pendencias || det.pendencias || []).length" class="ct-alert mb-3">
      <b>O que falta corrigir antes de reprocessar:</b>
      <ul class="lista-pend">
        <li v-for="p in (repro?.pendencias || det.pendencias)" :key="p.mensagem">
          {{ p.mensagem }}
          <button v-if="ROTA_CADASTRO[p.onde]" class="ct-btn sm ml-2" @click="irCorrigir(p)">Corrigir em {{ p.onde_rotulo }}</button>
          <span v-else class="ajuda"> ({{ p.onde_rotulo }})</span>
        </li>
      </ul>
      <small>Depois de corrigir, volte aqui e clique em Reprocessar.</small>
    </div>
    <div class="ct-kv" style="margin-top:0">
      <div><span>Valor</span><b>{{ brl(det.valor) }}</b></div>
      <div><span>Competência</span><b>{{ competenciaBR(det.competencia) }}</b></div>
      <div><span>Agendada</span><b style="font-size:15px">{{ dataHoraBR(det.agendado_para) }}</b></div>
      <div><span>Tentativas</span><b>{{ det.tentativas }}</b></div>
    </div>
    <p class="mt-3"><b>Descrição:</b> {{ det.descricao }}</p>
    <p class="mt-1"><b>Emissor:</b> {{ det.emissor }} · <b>Tomador:</b> {{ det.tomador }} ({{ documentoBR(det.tomador_documento) }})</p>

    <template v-if="det.dfe">
      <h3 class="font-extrabold mt-5 mb-2" style="color:var(--ct-green-900)">Documento DF-e ({{ det.modelo_nome }})</h3>
      <p><b>Situação:</b> <StatusChip :status="det.dfe.status" /> · <b>Nº:</b> {{ det.dfe.numero || '—' }}</p>
      <p class="mt-1 mono text-xs break-all"><b>Chave:</b> {{ det.dfe.chave || '—' }}</p>
      <p v-if="det.dfe.status_motivo" class="mt-1 text-xs">{{ det.dfe.status_motivo }}</p>
      <div class="ct-actions mt-2"><router-link class="ct-btn sm" to="/dfe">Abrir em NF-e · CT-e · MDF-e</router-link></div>
      <p class="mt-1 text-xs" style="color:var(--ct-muted)">Cancelamento, carta de correção e DANFE desta nota ficam na tela NF-e · CT-e · MDF-e.</p>
    </template>
    <template v-if="det.documento">
      <h3 class="font-extrabold mt-5 mb-2" style="color:var(--ct-green-900)">Documento fiscal</h3>
      <div class="ct-kv" style="margin-top:0">
        <div><span>Série / nº DPS</span><b>{{ det.documento.serie }} / {{ det.documento.numero_dps }}</b></div>
        <div><span>Nº NFS-e</span><b>{{ det.documento.numero_nfse || '—' }}</b></div>
        <div><span>Autorizada em</span><b style="font-size:15px">{{ dataHoraBR(det.documento.autorizado_em) }}</b></div>
      </div>
      <p class="mt-2 mono text-xs break-all"><b>Id DPS:</b> {{ det.documento.id_dps }}<br><b>Chave:</b> {{ det.documento.chave_acesso || '—' }}<br><b>SHA-256 do XML assinado:</b> {{ det.documento.xml_dps_sha256 }}</p>
      <div class="ct-actions mt-3">
        <button v-if="temNotaParaVer(det.documento)" class="ct-btn ct-btn--primary sm" @click="verNota = det.documento"><Icon nome="olho" />Ver nota</button>
        <button class="ct-btn sm" @click="download('dps')"><Icon nome="importar" />XML da DPS</button>
        <button class="ct-btn sm" :disabled="!det.documento.tem_xml_nfse" @click="download('nfse')"><Icon nome="importar" />XML da NFS-e</button>
        <button class="ct-btn sm" :disabled="!['autorizado', 'cancelado'].includes(det.status) || !det.documento.tem_xml_nfse || baixandoDanfse"
                title="DANFSe v2.0 gerado pela Central a partir do XML da NFS-e (NT 008/2026)" @click="baixarDanfse"><Icon nome="importar" />{{ baixandoDanfse ? 'Gerando…' : 'DANFSe (PDF)' }}</button>
      </div>
      <div v-if="danfseFalhou && danfseFalhou === det.documento.chave_acesso" class="mt-3">
        <Aviso tipo="warn">Não foi possível gerar o DANFSe. Confira e imprima a nota na Consulta Pública do portal nacional, com a chave já preenchida.</Aviso>
        <div class="ct-actions mt-2">
          <a class="ct-btn ct-btn--primary sm" :href="consultaPublicaUrl(det.documento.chave_acesso)" target="_blank" rel="noopener noreferrer"><Icon nome="olho" />Abrir na Consulta Pública</a>
          <button class="ct-btn sm" @click="copiarChave"><Icon nome="check" />Copiar chave</button>
        </div>
      </div>
      <div v-if="det.eventos?.length" class="ct-table-wrap mt-4"><table class="ct-table"><thead><tr><th>Evento</th><th>Situação</th><th>Motivo</th><th>Retorno do Sistema Nacional</th><th>Data</th></tr></thead>
        <tbody><tr v-for="e in det.eventos" :key="e.id"><td>{{ e.tipo }}</td><td>{{ SITUACAO_EVENTO[e.status] || e.status }}</td><td>{{ e.motivo }}</td>
          <td class="text-xs">{{ retornoEvento(e) }}</td><td>{{ dataHoraBR(e.updated_at || e.created_at) }}</td></tr></tbody></table></div>
      <div v-if="det.emails?.length" class="ct-table-wrap mt-4"><table class="ct-table"><thead><tr><th>E-mail</th><th>Situação</th><th>Tentativas</th><th>Enviado</th></tr></thead>
        <tbody><tr v-for="e in det.emails" :key="e.id"><td>{{ e.destinatarios }}</td><td>{{ e.status }}<div v-if="e.ultimo_erro" class="text-xs" style="color:var(--ct-bad)">{{ e.ultimo_erro }}</div></td><td>{{ e.tentativas }}</td><td>{{ dataHoraBR(e.enviado_em) }}</td></tr></tbody></table></div>
    </template>

    <div v-if="pode.editar()" class="ct-actions mt-5">
      <button v-if="det.status === 'rascunho'" class="ct-btn sm" @click="acao('enviar-para-aprovacao', 'Enviada para aprovação.')">Enviar para aprovação</button>
      <button v-if="['aguardando_aprovacao', 'rascunho'].includes(det.status) && pode.aprovar()" class="ct-btn ct-btn--primary sm" @click="acao('aprovar', 'Aprovada. O worker fará a transmissão.')"><Icon nome="check" />Aprovar</button>
      <button v-if="['bloqueado', 'rejeitado'].includes(det.status) && pode.aprovar()" class="ct-btn sm"
              :title="det.status === 'rejeitado' ? 'Corrija o cadastro antes. A nota volta para aprovação com os dados atuais e a nova DPS recebe o próximo número; a DPS rejeitada fica no histórico.' : 'Refaz a nota com o cadastro atual e devolve para aprovação'"
              @click="acao('reprocessar', 'Reprocessada. Confira e aprove.')">Reprocessar</button>
      <button v-if="det.status === 'bloqueado' && det.document_id && (det.modelo || 'NFSE') === 'NFSE' && pode.admin()" class="ct-btn sm perigo"
              title="Somente após confirmar no portal que a DPS NÃO foi registrada" @click="acao('reenviar-mesma-dps', 'Reenvio da mesma DPS autorizado.')">Reenviar a mesma DPS</button>
      <button v-if="det.status === 'autorizado' && (det.modelo || 'NFSE') === 'NFSE'" class="ct-btn sm" :disabled="det.emails?.some((e: any) => ['pendente', 'enviando'].includes(e.status))"
              title="Envia ao tomador o XML e o DANFSe oficial da NFS-e"
              @click="acao('enviar-email', 'E-mail na fila de envio ao tomador.')"><Icon nome="exportar" />{{ det.emails?.some((e: any) => e.status === 'enviado') ? 'Enviar de novo por e-mail' : 'Enviar por e-mail' }}</button>
      <button v-if="det.status === 'autorizado' && (det.modelo || 'NFSE') === 'NFSE' && pode.cancelar()" class="ct-btn sm perigo" @click="canc.aberto = true">Cancelar NFS-e</button>
      <button v-if="podeTrocar && pode.aprovar()" class="ct-btn sm" title="Escolhe outro serviço do emissor para esta nota; ela volta para aprovação" @click="abrirTroca">Trocar serviço</button>
      <button v-if="podeAjustarVenda && pode.editar()" class="ct-btn sm" title="Escolhe o produto e a forma de pagamento da venda; ela volta para aprovação" @click="abrirVenda">Produto e pagamento</button>
      <button v-if="det.status === 'rejeitado' || (['rascunho', 'aguardando_aprovacao', 'bloqueado'].includes(det.status) && !det.documento?.transmitido_em)"
              class="ct-btn sm perigo" :title="det.rule_id ? 'A programação não gera esta competência de novo sozinha; para voltar a emitir, use Reprogramar (aba Canceladas ou Prévia do mês)' : ''"
              @click="acao('descartar', 'Descartada (sem efeito fiscal).')">Descartar</button>
      <button v-if="det.rule_id && det.status === 'cancelado' && !det.liberado && (det.status_motivo || '').startsWith('Descartado')" class="ct-btn sm"
              title="Gera de novo a nota desta competência com a configuração atual da programação (dia, hora e valor). Se o horário já passou, ela entra em Aguardando aprovação."
              @click="acao('reprogramar', 'Competência reprogramada: a nota será gerada de novo pela programação.')">Reprogramar</button>
    </div>
    <div v-if="troca.aberto" class="mt-4">
      <div class="ct-fields">
        <div class="ct-field span-2"><label>Serviço da nota</label><select v-model="troca.id" class="ct-select"><option value="">Selecione…</option>
          <option v-for="s in troca.lista" :key="s.id" :value="s.id">{{ s.nome }}{{ s.codigo_trib_nacional && !/^\d\d\.\d\d\.\d\d /.test(s.nome) ? ` (${s.codigo_trib_nacional})` : '' }}</option></select>
          <span v-if="!troca.lista.length" class="ajuda">O emissor não tem serviços ativos. <router-link to="/cadastros/emissores">Atribua em Cadastros › Emissores</router-link>.</span></div>
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="!troca.id || troca.id === det.snapshot?.service?.id" @click="trocarServico">Trocar e devolver para aprovação</button>
        <button class="ct-btn" @click="troca.aberto = false">Fechar</button></div>
    </div>
    <div v-if="venda.aberto" class="mt-4">
      <div class="ct-fields">
        <div class="ct-field span-2"><label for="venda-produto">Produto da venda</label><select id="venda-produto" v-model="venda.id" class="ct-select"><option value="">Selecione…</option>
          <option v-for="p in venda.lista" :key="p.id" :value="p.id">{{ p.descricao }} · NCM {{ p.ncm }} · {{ p.valor_unitario ? `${brl(p.valor_unitario)} por ${p.unidade}` : 'sem preço' }}</option></select>
          <span v-if="!venda.lista.length" class="ajuda">O emissor não tem produtos ativos. <router-link to="/cadastros/produtos">Cadastre em Cadastros › Produtos</router-link>.</span>
          <span v-else class="ajuda">A quantidade é o valor do painel dividido pelo preço do produto.</span></div>
        <div class="ct-field"><label for="venda-meio">Forma de pagamento</label><select id="venda-meio" v-model="venda.meio" class="ct-select"><option value="">Selecione…</option>
          <option v-for="m in MEIOS_PAG" :key="m[0]" :value="m[0]">{{ m[1] }}</option></select></div>
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="!venda.id || !venda.meio || venda.salvando" @click="ajustarVenda">Refazer e devolver para aprovação</button>
        <button class="ct-btn" @click="venda.aberto = false">Fechar</button></div>
    </div>
    <div v-if="canc.aberto" class="mt-4">
      <Aviso tipo="warn">O cancelamento é um <b>evento fiscal</b> transmitido ao Sistema Nacional, sujeito a prazos e regras do município. Não é exclusão local.</Aviso>
      <div class="ct-fields mt-3">
        <div class="ct-field"><label>Motivo (código)</label><select v-model="canc.codigo_motivo" class="ct-select"><option v-for="m in MOTIVOS" :key="m.v" :value="m.v">{{ m.t }}</option></select>
          <span class="ajuda">Conferir códigos no leiaute de eventos vigente.</span></div>
        <div class="ct-field span-2"><label>Justificativa (mín. 15 caracteres)</label><input v-model="canc.motivo" class="ct-input" maxlength="255"></div>
      </div>
      <div class="ct-actions"><button class="ct-btn perigo" :disabled="canc.motivo.length < 15" @click="cancelar">Solicitar cancelamento</button></div>
    </div>
    <details class="mt-4"><summary class="cursor-pointer text-sm" style="color:var(--ct-muted)">Estados possíveis</summary>
      <p class="text-sm mt-2" style="color:var(--ct-muted)">{{ Object.values(STATUS).map(s => s.rotulo).join(' · ') }}</p></details>
  </Modal>
  <VerNota v-if="verNota" :doc="verNota" @fechar="verNota = null" />
</template>

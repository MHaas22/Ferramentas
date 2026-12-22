<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, qs } from '../api'
import CtCard from '../components/CtCard.vue'
import Modal from '../components/Modal.vue'
import Aviso from '../components/Aviso.vue'
import Icon from '../components/Icon.vue'
import StatusChip from '../components/StatusChip.vue'
import { useEmissores } from '../comum'
import { MEIOS_PAG, brl, competenciaBR, dataBR, lerNumero, paraDecimal } from '../format'
import { avisar, falha, moduloDfe, pode } from '../store'

const route = useRoute()
// Programações e prévia ficam em Cadastros › Programações; a prévia é um seletor interno da tela.
const sub = ref<'programacoes' | 'previa'>(route.query.ver === 'previa' ? 'previa' : 'programacoes')
const { emissores } = useEmissores()
const filtro = reactive({ issuer_id: '', status: '' })
const regras = ref<any[]>([])
const tomadores = ref<any[]>([]), servicos = ref<any[]>([]), produtos = ref<any[]>([]), modelos = ref<any[]>([])
const docsModelo = ref<any[]>([])
const MERCADORIA = ['55', '65']
const SEM_DEST = ['65', '58']
const NOME_MODELO: Record<string, string> = { NFSE: 'NFS-e', '55': 'NF-e', '65': 'NFC-e', '57': 'CT-e', '67': 'CT-e OS', '58': 'MDF-e' }

async function carregar() { try { regras.value = await api.get('/api/recorrencias' + qs(filtro)) } catch (e) { falha(e) } }
watch(filtro, carregar, { deep: true, immediate: true })

// ------------------------------------------------------------ formulário
const form = reactive<any>({})
const aberto = ref(false)
async function carregarRefs(iid: string) {
  if (!iid) return
  const [t, s, m] = await Promise.all([api.get('/api/tomadores' + qs({ issuer_id: iid, limit: 1000 })), api.get('/api/servicos' + qs({ issuer_id: iid })),
    moduloDfe() ? api.get('/api/recorrencias/modelos' + qs({ issuer_id: iid })) : Promise.resolve([])])
  tomadores.value = t.itens; servicos.value = s; modelos.value = m.length ? m : [{ modelo: 'NFSE', nome: 'NFS-e', liberado: true }]
  if (moduloDfe()) produtos.value = (await api.get('/api/produtos' + qs({ issuer_id: iid }))).filter((p: any) => p.ativo !== false)
}
async function carregarDocsModelo() {
  docsModelo.value = []
  if (!aberto.value || form.modelo === 'NFSE' || !form.issuer_id) return
  try { docsModelo.value = (await api.get('/api/dfe' + qs({ issuer_id: form.issuer_id, modelo: form.modelo, limit: 50 }))).itens } catch { /* sem acesso ao DF-e */ }
}
watch(() => form.issuer_id, v => { if (aberto.value) carregarRefs(v).catch(falha) })
watch(() => [form.modelo, form.issuer_id], () => { carregarDocsModelo() })
const ehDfe = computed(() => form.modelo && form.modelo !== 'NFSE')
const ehMercadoria = computed(() => MERCADORIA.includes(form.modelo))
function novoItem() { return { product_id: '', quantidade: '1', valor_unitario: '', desconto: '' } }
const docBase = ref('')
async function usarDocumento() {
  if (!docBase.value) return
  try {
    const m = await api.get(`/api/recorrencias/modelo-de-documento/${docBase.value}`)
    const d = m.dados_dfe
    form.dfeBase = d
    form.customer_id = m.customer_id || form.customer_id
    if (MERCADORIA.includes(form.modelo)) {
      form.itens = (d.itens || []).map((i: any) => ({ product_id: i.product_id, quantidade: fmtNum(i.quantidade),
        valor_unitario: fmtNum(i.valor_unitario), desconto: descontoTxt(i.desconto) }))
      Object.assign(form.pag, d.pagamento || { meio: '01' })
      form.natureza_operacao = d.natureza_operacao || form.natureza_operacao
      form.info_adicional = d.info_adicional || ''
    } else {
      form.transporte = d.transporte; form.info_adicional = d.info_adicional || ''
    }
    avisar('Conteúdo copiado do documento. Confira e salve.')
  } catch (e) { falha(e) }
}
function fmtNum(v: any) { return v == null || v === '' ? '' : Number(v).toLocaleString('pt-BR', { maximumFractionDigits: 10 }) }
const descontoTxt = (v: any) => (Number(v || 0) ? fmtNum(v) : '')
function dadosDfe() {
  const info = form.info_adicional || undefined
  if (!MERCADORIA.includes(form.modelo)) return { transporte: form.transporte, info_adicional: info }
  const itens = form.itens.filter((i: any) => i.product_id).map((i: any, n: number) => {
    const q = lerNumero(i.quantidade, `Item ${n + 1}: quantidade`, 4), vu = lerNumero(i.valor_unitario, `Item ${n + 1}: valor unitário`)
    const desc = lerNumero(i.desconto, `Item ${n + 1}: desconto`, 2)
    if (!q) throw new Error(`Item ${n + 1}: informe a quantidade`)
    return { product_id: i.product_id, quantidade: q, ...(vu ? { valor_unitario: vu } : {}), ...(desc ? { desconto: desc } : {}) }
  })
  // dfeBase: o que a tela não mostra (operação, finalidade, consumidor final, presença) continua como estava
  return { ...form.dfeBase, itens, pagamento: { meio: form.pag.meio, ...(form.pag.descricao ? { descricao: form.pag.descricao } : {}) },
    natureza_operacao: form.natureza_operacao || undefined, info_adicional: info }
}
function editar(r?: any) {
  const d = r?.dados_dfe || {}
  docBase.value = ''
  Object.assign(form, {
    id: '', modelo: 'NFSE', issuer_id: filtro.issuer_id || emissores.value[0]?.id || '', customer_id: '', service_profile_id: '', external_id: '',
    dfeBase: d, itens: [novoItem()], pag: { meio: '01', descricao: '' }, natureza_operacao: 'VENDA DE MERCADORIA', info_adicional: '', transporte: null,
    descricao_complementar: '', valor: '', dia: 10, hora: '08:00', competencia_ref: 'atual', data_inicio: '', data_fim: '',
    status: 'ativa', modo: 'aprovacao', politica_dia_nao_util: 'emitir', politica_atraso: 'aprovacao', enviar_email: true,
  }, r ? { ...r, hora: r.hora.slice(0, 5), valor: Number(r.valor).toLocaleString('pt-BR', { minimumFractionDigits: 2 }),
            data_fim: r.data_fim || '', descricao_complementar: r.descricao_complementar || '',
            customer_id: r.customer_id || '', service_profile_id: r.service_profile_id || '',
            itens: d.itens?.length ? d.itens.map((i: any) => ({ product_id: i.product_id, quantidade: fmtNum(i.quantidade),
              valor_unitario: fmtNum(i.valor_unitario), desconto: descontoTxt(i.desconto) })) : [novoItem()],
            pag: { meio: d.pagamento?.meio || '01', descricao: d.pagamento?.descricao || '' },
            natureza_operacao: d.natureza_operacao || 'VENDA DE MERCADORIA', info_adicional: d.info_adicional || '',
            transporte: d.transporte || null } : {})
  aberto.value = true
  carregarRefs(form.issuer_id).catch(falha)
}
async function salvar() {
  const body: any = { ...form, data_fim: form.data_fim || null, descricao_complementar: form.descricao_complementar || null,
    customer_id: form.customer_id || null, service_profile_id: null, dados_dfe: null, valor: null }
  if (form.modelo === 'NFSE') {
    body.valor = paraDecimal(form.valor)
    if (!body.valor) return falha('Valor inválido. Use o formato 1.500,00')
    body.service_profile_id = form.service_profile_id || null
  } else {
    if (!MERCADORIA.includes(form.modelo) && !form.transporte) return falha('Escolha um documento já emitido para usar como modelo.')
    try { body.dados_dfe = dadosDfe() } catch (e) { return falha(e) }
  }
  for (const k of Object.keys(body)) if (!(k in RULE_FIELDS)) delete body[k]
  try {
    if (form.id) await api.put(`/api/recorrencias/${form.id}`, body)
    else await api.post('/api/recorrencias', body)
    avisar('Programação salva.'); aberto.value = false; carregar()
  } catch (e) { falha(e) }
}
const RULE_FIELDS: Record<string, 1> = Object.fromEntries(['issuer_id', 'modelo', 'dados_dfe', 'customer_id', 'service_profile_id', 'external_id',
  'descricao_complementar', 'valor', 'dia', 'hora', 'competencia_ref', 'data_inicio', 'data_fim', 'status', 'modo',
  'politica_dia_nao_util', 'politica_atraso', 'enviar_email'].map(k => [k, 1]))

async function alternar(r: any) {
  try { await api.post(`/api/recorrencias/${r.id}/status`, { status: r.status === 'ativa' ? 'pausada' : 'ativa' }); carregar() } catch (e) { falha(e) }
}

async function reprogramar(it: any) {
  try {
    await api.post(`/api/emissoes/${it.job_id}/reprogramar`)
    avisar('Competência reprogramada: a nota será gerada de novo pela programação em até 1 minuto.')
    carregarPrevia()
  } catch (e) { falha(e) }
}

// Excluir: dois cliques (o primeiro pede confirmação na própria linha).
const excluindo = ref('')
async function excluir(r: any) {
  if (excluindo.value !== r.id) { excluindo.value = r.id; return }
  excluindo.value = ''
  try {
    const x = await api.del(`/api/recorrencias/${r.id}`)
    avisar(x.modo === 'apagada' ? 'Programação excluída.'
      : 'Programação excluída. As notas que ela já gerou continuam em Emissões e nos relatórios.')
    carregar()
  } catch (e) { falha(e) }
}

// ------------------------------------------------------------ reajuste / exceção / produção / manual
const reaj = reactive<any>({ regra: null, vigente_desde: '', valor: '', motivo: '' })
async function salvarReajuste() {
  const valor = paraDecimal(reaj.valor)
  if (!valor) return falha('Valor inválido')
  try {
    await api.post(`/api/recorrencias/${reaj.regra.id}/reajustes`, { vigente_desde: reaj.vigente_desde + '-01', valor, motivo: reaj.motivo || null })
    avisar('Reajuste registrado.'); reaj.regra = null; carregar()
  } catch (e) { falha(e) }
}
const exc = reactive<any>({ regra: null, lista: [], competencia: '', pular: false, valor: '', descricao: '', dia: '', motivo: '' })
async function abrirExcecoes(r: any) {
  Object.assign(exc, { regra: r, competencia: '', pular: false, valor: '', descricao: '', dia: '', motivo: '' })
  try { exc.lista = await api.get(`/api/recorrencias/${r.id}/excecoes`) } catch (e) { falha(e) }
}
async function salvarExcecao() {
  const valor = exc.valor ? paraDecimal(exc.valor) : null
  if (exc.valor && !valor) return falha('Valor inválido')
  try {
    await api.put(`/api/recorrencias/${exc.regra.id}/excecoes`, { competencia: exc.competencia + '-01', pular: exc.pular, valor,
      descricao: exc.descricao || null, dia: exc.dia ? Number(exc.dia) : null, motivo: exc.motivo || null })
    avisar('Exceção salva para a competência.'); abrirExcecoes(exc.regra)
  } catch (e) { falha(e) }
}
async function removerExcecao(o: any) {
  try { await api.del(`/api/recorrencias/${exc.regra.id}/excecoes/${o.id}`); abrirExcecoes(exc.regra) } catch (e) { falha(e) }
}
async function producao(r: any) {
  try {
    await api.post(`/api/recorrencias/${r.id}/producao`, { autorizar: !r.producao_autorizada })
    avisar(r.producao_autorizada ? 'Autorização de produção removida.' : 'Programação autorizada para produção.'); carregar()
  } catch (e) { falha(e) }
}
const man = reactive<any>({ regra: null, mes: '' })
async function gerarManual() {
  const [ano, mes] = man.mes.split('-').map(Number)
  try { await api.post(`/api/recorrencias/${man.regra.id}/gerar`, { ano, mes }); avisar('Emissão criada e aguardando aprovação na fila.'); man.regra = null }
  catch (e) { falha(e) }
}

// ------------------------------------------------------------ prévia mensal
const hoje = new Date()
const mesPrevia = ref(`${hoje.getFullYear()}-${String(hoje.getMonth() + 1).padStart(2, '0')}`)
const previa = ref<any>(null)
async function carregarPrevia() {
  const [ano, mes] = mesPrevia.value.split('-')
  try { previa.value = await api.get('/api/recorrencias/previa/mensal' + qs({ ano, mes: Number(mes), issuer_id: filtro.issuer_id })) } catch (e) { falha(e) }
}
watch([mesPrevia, sub, () => filtro.issuer_id], () => { if (sub.value === 'previa') carregarPrevia() }, { immediate: true })
const POL: Record<string, string> = { emitir: 'Emite mesmo sem expediente', antecipar: 'Antecipa p/ dia útil', postergar: 'Posterga p/ dia útil' }
</script>

<template>
  <div class="ct-actions mb-3" role="tablist" aria-label="Programações">
    <button class="ct-btn sm" :class="{ 'ct-btn--primary': sub === 'programacoes' }" role="tab" :aria-selected="sub === 'programacoes'" @click="sub = 'programacoes'"><Icon nome="recorrencia" />Programações</button>
    <button class="ct-btn sm" :class="{ 'ct-btn--primary': sub === 'previa' }" role="tab" :aria-selected="sub === 'previa'" @click="sub = 'previa'"><Icon nome="calendario" />Prévia do mês</button>
  </div>

  <section v-if="sub === 'programacoes'" class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Programações mensais" :sub="moduloDfe() ? 'Emissões mensais automáticas de qualquer modelo ativo: NFS-e, NF-e, NFC-e, CT-e, CT-e OS e MDF-e.' : 'Contratos recorrentes por tomador. Vários contratos por tomador são permitidos.'" icone="recorrencia">
      <template #acoes><button v-if="pode.editar()" class="ct-btn ct-btn--primary sm" :disabled="!emissores.length" @click="editar()"><Icon nome="mais" />Nova programação</button></template>
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="filtro.issuer_id" class="ct-select"><option value="">Todos</option>
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Situação</label><select v-model="filtro.status" class="ct-select"><option value="">Todas</option>
          <option value="ativa">Ativas</option><option value="pausada">Pausadas</option><option value="encerrada">Encerradas</option></select></div>
      </div>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Id</th><th>Modelo</th><th>Tomador / destinatário</th><th>Serviço / conteúdo</th><th class="n">Valor</th><th>Dia / hora</th><th>Competência</th><th>Modo</th><th>Vigência</th><th>Situação</th><th></th></tr></thead>
          <tbody>
            <tr v-for="r in regras" :key="r.id">
              <td class="mono">{{ r.external_id }}</td>
              <td><span class="ct-chip">{{ NOME_MODELO[r.modelo] || r.modelo }}</span></td>
              <td><b>{{ r.tomador || '(sem destinatário)' }}</b></td>
              <td>{{ r.servico }}</td>
              <td class="n">{{ brl(r.reajustes.length ? r.reajustes[r.reajustes.length - 1].valor : r.valor) }}
                <br v-if="r.reajustes.length"><small v-if="r.reajustes.length" style="color:var(--ct-muted)">{{ r.reajustes.length }} reajuste(s)</small></td>
              <td>dia {{ r.dia }} · {{ r.hora.slice(0, 5) }}<br><small style="color:var(--ct-muted)">{{ POL[r.politica_dia_nao_util] }}</small></td>
              <td>{{ r.competencia_ref === 'atual' ? 'Mês atual' : 'Mês anterior' }}</td>
              <td><span class="ct-chip st" :class="r.modo === 'automatico' ? 'st-info' : 'st-aviso'">{{ r.modo === 'automatico' ? 'Automática' : 'Com aprovação' }}</span>
                <span v-if="r.producao_autorizada" class="ct-chip st st-erro ml-1">produção</span></td>
              <td>{{ dataBR(r.data_inicio) }}<br><small style="color:var(--ct-muted)">até {{ r.data_fim ? dataBR(r.data_fim) : 'indeterminado' }}</small></td>
              <td><span class="ct-chip st" :class="r.status === 'ativa' ? 'st-ok' : 'st-neutro'">{{ r.status }}</span></td>
              <td class="acoes" v-if="pode.editar()">
                <button class="icone-btn" title="Editar" @click="editar(r)"><Icon nome="editar" /></button>
                <button class="icone-btn ml-1" :title="r.status === 'ativa' ? 'Pausar' : 'Reativar'" @click="alternar(r)"><Icon :nome="r.status === 'ativa' ? 'pausa' : 'play'" /></button>
                <button v-if="r.modelo === 'NFSE'" class="icone-btn ml-1" title="Reajuste" @click="Object.assign(reaj, { regra: r, vigente_desde: '', valor: '', motivo: '' })"><Icon nome="dinheiro" /></button>
                <button class="icone-btn ml-1" title="Exceção de uma competência" @click="abrirExcecoes(r)"><Icon nome="calendario" /></button>
                <button class="icone-btn ml-1" title="Gerar competência específica" @click="Object.assign(man, { regra: r, mes: '' })"><Icon nome="emissao" /></button>
                <button v-if="pode.admin()" class="icone-btn ml-1" title="Autorização de produção" @click="producao(r)"><Icon nome="cadeado" /></button>
                <button v-if="excluindo !== r.id" class="icone-btn ml-1" title="Excluir programação" @click="excluir(r)"><Icon nome="x" /></button>
                <span v-else class="ml-1" style="white-space:nowrap">
                  <button class="ct-btn sm perigo" @click="excluir(r)">Confirmar exclusão</button>
                  <button class="ct-btn sm ml-1" @click="excluindo = ''">Não</button>
                </span>
              </td><td v-else></td>
            </tr>
            <tr v-if="!regras.length"><td colspan="11" class="vazio">Nenhuma programação.</td></tr>
          </tbody>
        </table>
      </div>
      <Aviso>Dia inexistente no mês (ex.: 31 em fevereiro) usa o último dia. Emissões em atraso (servidor parado) ou de meses anteriores nunca são feitas automaticamente: entram na fila aguardando aprovação.</Aviso>
    </CtCard>
  </section>

  <section v-else class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Prévia mensal" sub="O que será emitido no mês escolhido, já com reajustes e exceções. Nada é criado aqui." icone="calendario">
      <div class="ct-fields">
        <div class="ct-field"><label>Mês</label><input v-model="mesPrevia" class="ct-input" type="month"></div>
        <div class="ct-field"><label>Emissor</label><select v-model="filtro.issuer_id" class="ct-select"><option value="">Todos</option>
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
      </div>
      <template v-if="previa">
        <div class="ct-table-wrap">
          <table class="ct-table">
            <thead><tr><th>Data</th><th>Hora</th><th>Modelo</th><th>Tomador</th><th>Emissor</th><th>Competência</th><th class="n">Valor</th><th>Modo</th><th>Fila</th></tr></thead>
            <tbody>
              <tr v-for="it in previa.itens" :key="it.rule_id" :style="it.pulada ? 'opacity:.55;text-decoration:line-through' : ''">
                <td>{{ dataBR(it.data) }}</td><td>{{ it.hora }}</td><td>{{ NOME_MODELO[it.modelo] || it.modelo }}</td><td>{{ it.tomador }} <span v-if="it.excecao" class="ct-chip ml-1">exceção</span></td>
                <td>{{ it.emissor }}</td><td>{{ competenciaBR(it.competencia) }}</td><td class="n">{{ brl(it.valor) }}</td>
                <td>{{ it.modo === 'automatico' ? 'Automática' : 'Aprovação' }}</td>
                <td><StatusChip v-if="it.job_status" :status="it.job_status" /><span v-else style="color:var(--ct-muted)">programada</span>
                  <div v-if="it.descartada" class="text-xs" style="color:var(--ct-bad)">Descartada: não será emitida.
                    <button v-if="pode.editar()" class="ct-btn sm ml-1" @click="reprogramar(it)">Reprogramar</button></div></td>
              </tr>
              <tr v-if="!previa.itens.length"><td colspan="9" class="vazio">Nenhuma emissão neste mês.</td></tr>
            </tbody>
          </table>
        </div>
        <div class="ct-total"><span>Total previsto ({{ previa.itens.filter((i: any) => !i.pulada).length }} notas)</span><b>{{ brl(previa.total) }}</b></div>
      </template>
    </CtCard>
  </section>

  <Modal v-if="aberto" :titulo="form.id ? 'Editar programação' : 'Nova programação'" largo @fechar="aberto = false">
    <form @submit.prevent="salvar">
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="form.issuer_id" class="ct-select" required :disabled="!!form.id">
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Modelo da nota</label><select v-model="form.modelo" class="ct-select" :disabled="!!form.id">
          <option v-for="m in modelos" :key="m.modelo" :value="m.modelo" :disabled="!m.liberado" :title="m.motivo || ''">{{ m.nome }}{{ m.liberado ? '' : ' — indisponível' }}</option></select>
          <span v-if="modelos.find(m => m.modelo === form.modelo && !m.liberado)" class="ajuda" style="color:var(--ct-warn)">{{ modelos.find(m => m.modelo === form.modelo)?.motivo }}</span>
          <span v-else-if="modelos.some(m => !m.liberado)" class="ajuda">Modelos indisponíveis precisam de habilitação do emissor (Administração › DF-e).</span></div>
        <div class="ct-field"><label>Id externo (contrato)</label><input v-model="form.external_id" class="ct-input" required></div>
        <div class="ct-field"><label>{{ ehDfe ? 'Destinatário / tomador' : 'Tomador' }}</label><select v-model="form.customer_id" class="ct-select" :required="!SEM_DEST.includes(form.modelo)"><option value="">{{ SEM_DEST.includes(form.modelo) ? 'Sem destinatário' : 'Selecione…' }}</option>
          <option v-for="t in tomadores" :key="t.id" :value="t.id">{{ t.razao_social }}</option></select></div>
        <div v-if="!ehDfe" class="ct-field"><label>Serviço</label><select v-model="form.service_profile_id" class="ct-select" required><option value="">Selecione…</option>
          <option v-for="s in servicos.filter(x => x.ativo || x.id === form.service_profile_id)" :key="s.id" :value="s.id">{{ s.nome }}{{ s.codigo_trib_nacional && !/^\d\d\.\d\d\.\d\d /.test(s.nome) ? ` (${s.codigo_trib_nacional})` : '' }}</option></select>
          <span v-if="!servicos.some(x => x.ativo)" class="ajuda" style="color:var(--ct-warn)">Este emissor ainda não tem serviços prestados. <router-link to="/cadastros/emissores">Atribua em Cadastros › Emissores</router-link> (editar o emissor › Serviços prestados).</span>
          <span v-else class="ajuda">Só aparecem os serviços atribuídos a este emissor.</span></div>
        <div v-if="!ehDfe" class="ct-field"><label>Valor mensal (R$)</label><input v-model="form.valor" class="ct-input num" inputmode="decimal" placeholder="0,00" required :disabled="!!form.id">
          <span v-if="form.id" class="ajuda">Para mudar o valor, use Reajuste (versionado).</span></div>
        <div v-else class="ct-field"><label>Usar documento já emitido como modelo</label>
          <div style="display:flex;gap:.5rem"><select v-model="docBase" class="ct-select"><option value="">{{ docsModelo.length ? 'Escolha…' : 'Nenhum documento deste modelo' }}</option>
            <option v-for="d in docsModelo" :key="d.id" :value="d.id">{{ d.numero ? 'Nº ' + d.numero : 'rascunho' }} · {{ d.destinatario?.razao_social || 'sem destinatário' }} · {{ brl(d.valor_total) }}</option></select>
            <button type="button" class="ct-btn sm" :disabled="!docBase" @click="usarDocumento">Copiar</button></div>
          <span class="ajuda">{{ ehMercadoria ? 'Opcional: copia itens, pagamento e natureza.' : 'Obrigatório no transporte: copia o bloco do CT-e/MDF-e (percurso, carga, valores).' }}</span>
          <span v-if="!ehMercadoria && form.transporte" class="ajuda" style="color:var(--ct-ok)">Conteúdo de transporte definido.</span></div>
        <div class="ct-field"><label>Dia de emissão (1–31)</label><input v-model.number="form.dia" class="ct-input" type="number" min="1" max="31" required></div>
        <div class="ct-field"><label>Horário (Campo Grande)</label><input v-model="form.hora" class="ct-input" type="time" required></div>
        <div class="ct-field"><label>Competência</label><select v-model="form.competencia_ref" class="ct-select">
          <option value="atual">Mês da emissão</option><option value="anterior">Mês anterior</option></select></div>
        <div class="ct-field"><label>Início</label><input v-model="form.data_inicio" class="ct-input" type="date" required></div>
        <div class="ct-field"><label>Fim (opcional)</label><input v-model="form.data_fim" class="ct-input" type="date"></div>
        <div class="ct-field"><label>Modo</label><select v-model="form.modo" class="ct-select">
          <option value="aprovacao">Com aprovação prévia</option><option value="automatico">Automática</option></select></div>
        <div class="ct-field"><label>Fim de semana / feriado</label><select v-model="form.politica_dia_nao_util" class="ct-select">
          <option value="emitir">Emitir na data (padrão)</option><option value="antecipar">Antecipar para dia útil</option><option value="postergar">Postergar para dia útil</option></select></div>
        <div class="ct-field"><label>Se a data já passou</label><select v-model="form.politica_atraso" class="ct-select">
          <option value="aprovacao">Pedir aprovação</option><option value="bloquear">Bloquear</option></select></div>
        <div class="ct-field"><label>Situação</label><select v-model="form.status" class="ct-select">
          <option value="ativa">Ativa</option><option value="pausada">Pausada</option><option value="encerrada">Encerrada</option></select></div>
        <div class="ct-field span-2"><label>{{ ehDfe ? 'Complemento das informações adicionais' : 'Complemento da descrição' }}</label><input v-model="form.descricao_complementar" class="ct-input" maxlength="1000"></div>
      </div>
      <template v-if="ehMercadoria">
        <h4 class="mt-4 mb-2">Itens da nota</h4>
        <div v-for="(it, n) in form.itens" :key="n" class="ct-fields">
          <div class="ct-field span-2"><label>Produto</label><select v-model="it.product_id" class="ct-select"><option value="">Selecione…</option>
            <option v-for="p in produtos" :key="p.id" :value="p.id">{{ p.codigo }} · {{ p.descricao }}{{ p.valor_unitario ? ' · ' + brl(p.valor_unitario) : '' }}</option></select></div>
          <div class="ct-field"><label>Quantidade</label><input v-model="it.quantidade" class="ct-input num" inputmode="decimal"></div>
          <div class="ct-field"><label>Valor unitário (vazio = do produto)</label><input v-model="it.valor_unitario" class="ct-input num" inputmode="decimal" placeholder="do cadastro"></div>
          <div class="ct-field"><label>Desconto do item</label>
            <div style="display:flex;gap:.5rem"><input v-model="it.desconto" class="ct-input num" inputmode="decimal" placeholder="0,00">
              <button type="button" class="icone-btn" title="Remover item" :disabled="form.itens.length === 1" @click="form.itens.splice(n, 1)"><Icon nome="x" /></button></div></div>
        </div>
        <button type="button" class="ct-btn sm" @click="form.itens.push(novoItem())"><Icon nome="mais" />Item</button>
        <span v-if="!produtos.length" class="ajuda ml-1" style="color:var(--ct-warn)">Cadastre produtos em Cadastros › Produtos.</span>
        <div class="ct-fields mt-3">
          <div class="ct-field"><label>Forma de pagamento</label><select v-model="form.pag.meio" class="ct-select"><option v-for="m in MEIOS_PAG" :key="m[0]" :value="m[0]">{{ m[1] }}</option></select></div>
          <div v-if="form.pag.meio === '99'" class="ct-field"><label>Descrição do pagamento</label><input v-model="form.pag.descricao" class="ct-input"></div>
          <div class="ct-field"><label>Natureza da operação</label><input v-model="form.natureza_operacao" class="ct-input" maxlength="60"></div>
          <div class="ct-field span-2"><label>Informações adicionais</label><input v-model="form.info_adicional" class="ct-input"></div>
        </div>
        <Aviso>O valor da nota é calculado pelos itens e pelas regras fiscais ao salvar (o documento é montado e conferido, sem ser gravado). Na data, a nota entra na fila de NF-e/NFC-e já aprovada pela programação.</Aviso>
      </template>
      <Aviso v-else-if="ehDfe">Na data, o documento é criado com o mesmo conteúdo de transporte e entra na fila DF-e já aprovado pela programação. Em produção valem as mesmas autorizações da NFS-e.</Aviso>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary">Salvar</button><button type="button" class="ct-btn" @click="aberto = false">Cancelar</button></div>
    </form>
  </Modal>

  <Modal v-if="reaj.regra" titulo="Reajuste de valor" @fechar="reaj.regra = null">
    <p class="mb-3">{{ reaj.regra.tomador }} — valor base {{ brl(reaj.regra.valor) }}</p>
    <div v-if="reaj.regra.reajustes.length" class="ct-table-wrap mb-4"><table class="ct-table"><thead><tr><th>A partir de</th><th class="n">Valor</th><th>Motivo</th></tr></thead>
      <tbody><tr v-for="a in reaj.regra.reajustes" :key="a.id"><td>{{ competenciaBR(a.vigente_desde) }}</td><td class="n">{{ brl(a.valor) }}</td><td>{{ a.motivo || '—' }}</td></tr></tbody></table></div>
    <form @submit.prevent="salvarReajuste">
      <div class="ct-fields">
        <div class="ct-field"><label>Vigente a partir da competência</label><input v-model="reaj.vigente_desde" class="ct-input" type="month" required></div>
        <div class="ct-field"><label>Novo valor (R$)</label><input v-model="reaj.valor" class="ct-input num" inputmode="decimal" placeholder="0,00" required></div>
        <div class="ct-field span-2"><label>Motivo</label><input v-model="reaj.motivo" class="ct-input" placeholder="Ex.: reajuste anual IPCA"></div>
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary">Registrar reajuste</button></div>
    </form>
  </Modal>

  <Modal v-if="exc.regra" titulo="Exceção de competência" largo @fechar="exc.regra = null">
    <p class="mb-3">Altera <b>apenas uma competência</b> de {{ exc.regra.tomador }}, sem mudar o contrato.</p>
    <form @submit.prevent="salvarExcecao">
      <div class="ct-fields">
        <div class="ct-field"><label>Competência</label><input v-model="exc.competencia" class="ct-input" type="month" required></div>
        <label class="ct-check"><input v-model="exc.pular" type="checkbox"> Não emitir nesta competência</label>
        <div v-if="exc.regra.modelo === 'NFSE'" class="ct-field"><label>Valor desta competência</label><input v-model="exc.valor" class="ct-input num" inputmode="decimal" placeholder="0,00" :disabled="exc.pular"></div>
        <div class="ct-field"><label>Outro dia de emissão</label><input v-model="exc.dia" class="ct-input" type="number" min="1" max="31" :disabled="exc.pular"></div>
        <div class="ct-field span-2"><label>Texto adicional na descrição</label><input v-model="exc.descricao" class="ct-input" :disabled="exc.pular"></div>
        <div class="ct-field span-2"><label>Motivo</label><input v-model="exc.motivo" class="ct-input"></div>
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary">Salvar exceção</button></div>
    </form>
    <div v-if="exc.lista.length" class="ct-table-wrap mt-4"><table class="ct-table">
      <thead><tr><th>Competência</th><th>Ação</th><th class="n">Valor</th><th>Dia</th><th>Motivo</th><th></th></tr></thead>
      <tbody><tr v-for="o in exc.lista" :key="o.id"><td>{{ competenciaBR(o.competencia) }}</td><td>{{ o.pular ? 'Não emitir' : 'Alterar' }}</td>
        <td class="n">{{ o.valor ? brl(o.valor) : '—' }}</td><td>{{ o.dia || '—' }}</td><td>{{ o.motivo || '—' }}</td>
        <td class="acoes"><button class="icone-btn" title="Remover" @click="removerExcecao(o)"><Icon nome="x" /></button></td></tr></tbody>
    </table></div>
  </Modal>

  <Modal v-if="man.regra" titulo="Gerar competência específica" @fechar="man.regra = null">
    <Aviso tipo="warn">Use para competências passadas ou antecipações. A emissão criada <b>sempre</b> aguarda aprovação na fila.</Aviso>
    <form class="mt-4" @submit.prevent="gerarManual">
      <div class="ct-field mb-4"><label>Mês de referência da emissão</label><input v-model="man.mes" class="ct-input" type="month" required></div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary">Gerar e enviar para aprovação</button></div>
    </form>
  </Modal>
</template>

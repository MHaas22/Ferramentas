<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, qs } from '../api'
import CtCard from '../components/CtCard.vue'
import Modal from '../components/Modal.vue'
import Aviso from '../components/Aviso.vue'
import Icon from '../components/Icon.vue'
import NfseSubnav from '../components/NfseSubnav.vue'
import StatusChip from '../components/StatusChip.vue'
import { useEmissores } from '../comum'
import { brl, competenciaBR, dataBR, paraDecimal } from '../format'
import { avisar, falha, pode } from '../store'

const route = useRoute(), router = useRouter()
const sub = computed(() => (route.params.sub === 'previa' ? 'previa' : 'programacoes'))
const { emissores } = useEmissores()
const filtro = reactive({ issuer_id: '', status: '' })
const regras = ref<any[]>([])
const tomadores = ref<any[]>([]), servicos = ref<any[]>([])

async function carregar() { try { regras.value = await api.get('/api/recorrencias' + qs(filtro)) } catch (e) { falha(e) } }
watch(filtro, carregar, { deep: true, immediate: true })

// ------------------------------------------------------------ formulário
const form = reactive<any>({})
const aberto = ref(false)
async function carregarRefs(iid: string) {
  if (!iid) return
  const [t, s] = await Promise.all([api.get('/api/tomadores' + qs({ issuer_id: iid, limit: 1000 })), api.get('/api/servicos' + qs({ issuer_id: iid }))])
  tomadores.value = t.itens; servicos.value = s
}
watch(() => form.issuer_id, v => { if (aberto.value) carregarRefs(v).catch(falha) })
function editar(r?: any) {
  Object.assign(form, {
    id: '', issuer_id: filtro.issuer_id || emissores.value[0]?.id || '', customer_id: '', service_profile_id: '', external_id: '',
    descricao_complementar: '', valor: '', dia: 10, hora: '08:00', competencia_ref: 'atual', data_inicio: '', data_fim: '',
    status: 'ativa', modo: 'aprovacao', politica_dia_nao_util: 'emitir', politica_atraso: 'aprovacao', enviar_email: true,
  }, r ? { ...r, hora: r.hora.slice(0, 5), valor: Number(r.valor).toLocaleString('pt-BR', { minimumFractionDigits: 2 }),
            data_fim: r.data_fim || '', descricao_complementar: r.descricao_complementar || '' } : {})
  aberto.value = true
  carregarRefs(form.issuer_id).catch(falha)
}
async function salvar() {
  const valor = paraDecimal(form.valor)
  if (!valor) return falha('Valor inválido. Use o formato 1.500,00')
  const body: any = { ...form, valor, data_fim: form.data_fim || null, descricao_complementar: form.descricao_complementar || null }
  for (const k of Object.keys(body)) if (!(k in RULE_FIELDS)) delete body[k]
  try {
    if (form.id) await api.put(`/api/recorrencias/${form.id}`, body)
    else await api.post('/api/recorrencias', body)
    avisar('Programação salva.'); aberto.value = false; carregar()
  } catch (e) { falha(e) }
}
const RULE_FIELDS: Record<string, 1> = Object.fromEntries(['issuer_id', 'customer_id', 'service_profile_id', 'external_id',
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
  <NfseSubnav />

  <section v-if="sub === 'programacoes'" class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Programações mensais" sub="Contratos recorrentes por tomador. Vários contratos por tomador são permitidos." icone="recorrencia">
      <template #acoes><button v-if="pode.editar()" class="ct-btn ct-btn--primary sm" :disabled="!emissores.length" @click="editar()"><Icon nome="mais" />Nova programação</button></template>
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="filtro.issuer_id" class="ct-select"><option value="">Todos</option>
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Situação</label><select v-model="filtro.status" class="ct-select"><option value="">Todas</option>
          <option value="ativa">Ativas</option><option value="pausada">Pausadas</option><option value="encerrada">Encerradas</option></select></div>
      </div>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Id</th><th>Tomador</th><th>Serviço</th><th class="n">Valor</th><th>Dia / hora</th><th>Competência</th><th>Modo</th><th>Vigência</th><th>Situação</th><th></th></tr></thead>
          <tbody>
            <tr v-for="r in regras" :key="r.id">
              <td class="mono">{{ r.external_id }}</td>
              <td><b>{{ r.tomador }}</b></td>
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
                <button class="icone-btn ml-1" title="Reajuste" @click="Object.assign(reaj, { regra: r, vigente_desde: '', valor: '', motivo: '' })"><Icon nome="dinheiro" /></button>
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
            <tr v-if="!regras.length"><td colspan="10" class="vazio">Nenhuma programação.</td></tr>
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
            <thead><tr><th>Data</th><th>Hora</th><th>Tomador</th><th>Emissor</th><th>Competência</th><th class="n">Valor</th><th>Modo</th><th>Fila</th></tr></thead>
            <tbody>
              <tr v-for="it in previa.itens" :key="it.rule_id" :style="it.pulada ? 'opacity:.55;text-decoration:line-through' : ''">
                <td>{{ dataBR(it.data) }}</td><td>{{ it.hora }}</td><td>{{ it.tomador }} <span v-if="it.excecao" class="ct-chip ml-1">exceção</span></td>
                <td>{{ it.emissor }}</td><td>{{ competenciaBR(it.competencia) }}</td><td class="n">{{ brl(it.valor) }}</td>
                <td>{{ it.modo === 'automatico' ? 'Automática' : 'Aprovação' }}</td>
                <td><StatusChip v-if="it.job_status" :status="it.job_status" /><span v-else style="color:var(--ct-muted)">programada</span>
                  <div v-if="it.descartada" class="text-xs" style="color:var(--ct-bad)">Descartada: não será emitida.
                    <button v-if="pode.editar()" class="ct-btn sm ml-1" @click="reprogramar(it)">Reprogramar</button></div></td>
              </tr>
              <tr v-if="!previa.itens.length"><td colspan="8" class="vazio">Nenhuma emissão neste mês.</td></tr>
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
        <div class="ct-field"><label>Id externo (contrato)</label><input v-model="form.external_id" class="ct-input" required></div>
        <div class="ct-field"><label>Tomador</label><select v-model="form.customer_id" class="ct-select" required><option value="">Selecione…</option>
          <option v-for="t in tomadores" :key="t.id" :value="t.id">{{ t.razao_social }}</option></select></div>
        <div class="ct-field"><label>Serviço</label><select v-model="form.service_profile_id" class="ct-select" required><option value="">Selecione…</option>
          <option v-for="s in servicos.filter(x => x.ativo || x.id === form.service_profile_id)" :key="s.id" :value="s.id">{{ s.nome }}{{ s.codigo_trib_nacional && !/^\d\d\.\d\d\.\d\d /.test(s.nome) ? ` (${s.codigo_trib_nacional})` : '' }}</option></select>
          <span v-if="!servicos.some(x => x.ativo)" class="ajuda" style="color:var(--ct-warn)">Este emissor ainda não tem serviços prestados. <router-link to="/cadastros/emissores">Atribua em Cadastros › Emissores</router-link> (editar o emissor › Serviços prestados).</span>
          <span v-else class="ajuda">Só aparecem os serviços atribuídos a este emissor.</span></div>
        <div class="ct-field"><label>Valor mensal (R$)</label><input v-model="form.valor" class="ct-input num" inputmode="decimal" placeholder="0,00" required :disabled="!!form.id">
          <span v-if="form.id" class="ajuda">Para mudar o valor, use Reajuste (versionado).</span></div>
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
        <div class="ct-field span-2"><label>Complemento da descrição</label><input v-model="form.descricao_complementar" class="ct-input" maxlength="1000"></div>
      </div>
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
        <div class="ct-field"><label>Valor desta competência</label><input v-model="exc.valor" class="ct-input num" inputmode="decimal" placeholder="0,00" :disabled="exc.pular"></div>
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

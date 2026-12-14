<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { abrirHtml, api, baixar, qs } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Modal from '../../components/Modal.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import StatusChip from '../../components/StatusChip.vue'
import { useEmissores } from '../../comum'
import { AMBIENTE, MODELO, TRANSPORTE, UFS, brl, dataHoraBR, documentoBR } from '../../format'
import { avisar, falha, pode } from '../../store'

const { emissores } = useEmissores()
const GRUPOS = [
  { id: '', rotulo: 'Todos' }, { id: 'rascunho,aguardando_aprovacao', rotulo: 'Para aprovar' },
  { id: 'pendente,transmitindo,aguardando_retorno,contingencia_offline', rotulo: 'Em processamento' },
  { id: 'bloqueado,resultado_incerto,rejeitado,denegado', rotulo: 'Com problema' },
  { id: 'autorizado', rotulo: 'Autorizados' }, { id: 'encerrado', rotulo: 'Encerrados (MDF-e)' }, { id: 'cancelado,descartado', rotulo: 'Cancelados' },
]
const f = reactive({ modelo: '', status: '', issuer_id: '', q: '' })
// botão dos alertas do Painel: /dfe/documentos?modelo=55&status=... abre já filtrado
const route = useRoute()
watch(() => [route.query.modelo, route.query.status], ([m, s]) => {
  if (typeof m === 'string') f.modelo = m
  if (typeof s === 'string') f.status = s
}, { immediate: true })
const lista = ref<any[]>([]), total = ref(0)
async function carregar() {
  try { const r = await api.get('/api/dfe' + qs(f)); lista.value = r.itens; total.value = r.total } catch (e) { falha(e) }
}
let t: number | undefined, auto: number | undefined
watch(f, () => { clearTimeout(t); t = window.setTimeout(carregar, 250) }, { deep: true, immediate: true })
onMounted(() => { auto = window.setInterval(() => !det.value && carregar(), 30000) })
onBeforeUnmount(() => clearInterval(auto))

const det = ref<any>(null)
const ev = reactive({ tipo: '', texto: '', uf: 'MS', municipio_ibge: '', data: '', nome: '', cpf: '' })
const cont = ref('')
const itemAberto = ref<number | null>(null)
async function abrir(id: string) { try { det.value = await api.get(`/api/dfe/${id}`) } catch (e) { falha(e) } }
async function acao(nome: string, msg: string, body?: unknown) {
  try { det.value = await api.post(`/api/dfe/${det.value.id}/${nome}`, body); avisar(msg); carregar() } catch (e) { falha(e) }
}
const evOk = computed(() => ev.tipo === '110112' ? /^\d{7}$/.test(ev.municipio_ibge)
  : ev.tipo === '110114' ? ev.nome.trim().length >= 2 && ev.cpf.replace(/\D/g, '').length === 11 : ev.texto.trim().length >= 15)
async function evento() {
  const body = ev.tipo === '110111' ? { tipo: ev.tipo, justificativa: ev.texto }
    : ev.tipo === '110112' ? { tipo: ev.tipo, uf: ev.uf, municipio_ibge: ev.municipio_ibge, data: ev.data || null }
    : ev.tipo === '110114' ? { tipo: ev.tipo, nome: ev.nome.trim(), cpf: ev.cpf.replace(/\D/g, '') }
    : { tipo: ev.tipo, correcao: ev.texto }
  try { await api.post(`/api/dfe/${det.value.id}/eventos`, body); avisar('Evento registrado na fila do worker.'); Object.assign(ev, { tipo: '', texto: '', municipio_ibge: '', nome: '', cpf: '' }); abrir(det.value.id) }
  catch (e) { falha(e) }
}
const baixarXml = (tipo: string) => baixar(`/api/dfe/${det.value.id}/arquivo/${tipo}`, `${det.value.chave}-${tipo}.xml`).catch(falha)
const transp = computed(() => TRANSPORTE.includes(det.value?.modelo))
const danfe = () => abrirHtml(`/api/dfe/${det.value.id}/arquivo/danfe`).catch(falha)
const TIPOS_EV: Record<string, string> = { '110111': 'Cancelamento', '110110': 'Carta de correção', '110112': 'Encerramento', '110114': 'Inclusão de condutor' }
</script>

<template>
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Documentos fiscais eletrônicos" :sub="`${total} documento(s). Mato Grosso do Sul — NF-e/NFC-e/CT-e 4.00, MDF-e 3.00.`" icone="emissao">
      <div class="sub-abas mb-4">
        <button v-for="g in GRUPOS" :key="g.id" class="sub-aba" :aria-selected="f.status === g.id" @click="f.status = g.id">{{ g.rotulo }}</button>
      </div>
      <div class="ct-fields">
        <div class="ct-field"><label>Modelo</label><select v-model="f.modelo" class="ct-select"><option value="">Todos</option>
          <option value="55">NF-e (55)</option><option value="65">NFC-e (65)</option>
          <option value="57">CT-e (57)</option><option value="67">CT-e OS (67)</option><option value="58">MDF-e (58)</option></select></div>
        <div class="ct-field"><label>Emissor</label><select v-model="f.issuer_id" class="ct-select"><option value="">Todos</option>
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Destinatário ou chave</label><div class="ct-search"><input v-model="f.q" class="ct-input"><Icon nome="busca" /></div></div>
      </div>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Modelo</th><th>Série/Nº</th><th>Emissão</th><th>Destinatário</th><th>Natureza</th><th class="n">Valor</th><th>Ambiente</th><th>Situação</th><th></th></tr></thead>
          <tbody>
            <tr v-for="d in lista" :key="d.id">
              <td><span class="ct-chip">{{ MODELO[d.modelo] }}</span></td>
              <td>{{ d.serie }}/{{ d.numero ?? '—' }}</td>
              <td>{{ dataHoraBR(d.dh_emi || d.created_at) }}</td>
              <td>{{ d.destinatario_nome || (TRANSPORTE.includes(d.modelo) ? '—' : 'Consumidor') }}</td>
              <td>{{ d.natureza_operacao }}<span v-if="d.finalidade === '4'" class="ct-chip st st-aviso ml-1">devolução</span></td>
              <td class="n">{{ brl(d.valor_total) }}</td>
              <td><span class="selo-amb" :class="d.ambiente">{{ AMBIENTE[d.ambiente] }}</span></td>
              <td><StatusChip :status="d.status" dfe /><div v-if="d.status_motivo" class="text-xs mt-1" style="color:var(--ct-muted);max-width:260px">{{ d.status_motivo }}</div></td>
              <td class="acoes"><button class="ct-btn sm" @click="abrir(d.id)"><Icon nome="olho" />Abrir</button></td>
            </tr>
            <tr v-if="!lista.length"><td colspan="9" class="vazio">Nenhum documento.</td></tr>
          </tbody>
        </table>
      </div>
    </CtCard>
  </section>

  <Modal v-if="det" :titulo="`${MODELO[det.modelo]} ${det.numero ? 'nº ' + det.numero : '(rascunho)'} — ${det.destinatario_nome || (transp ? det.natureza_operacao : 'Consumidor')}`" largo @fechar="det = null">
    <div class="flex flex-wrap gap-2 items-center mb-3">
      <StatusChip :status="det.status" dfe /><span class="selo-amb" :class="det.ambiente">{{ AMBIENTE[det.ambiente] }}</span>
      <span class="ct-chip">{{ det.operacao }}</span><span v-if="det.tp_emis === '9'" class="ct-chip st st-aviso">contingência offline</span>
      <span v-if="det.revisao_fiscal_exigida" class="ct-chip st" :class="det.revisado_em ? 'st-ok' : 'st-aviso'">revisão fiscal {{ det.revisado_em ? 'registrada' : 'pendente' }}</span>
    </div>
    <div v-if="det.status_motivo" :class="['bloqueado','rejeitado','resultado_incerto','denegado'].includes(det.status) ? 'ct-alert' : 'ct-warn'" class="mb-3">{{ det.status_motivo }}</div>
    <div v-if="transp" class="ct-kv" style="margin-top:0">
      <div><span>{{ det.modelo === '58' ? 'Valor da carga' : 'Valor da prestação' }}</span><b>{{ brl(det.valor_total) }}</b></div>
      <div v-if="det.dados_transporte?.cfop"><span>CFOP</span><b>{{ det.dados_transporte.cfop }}</b></div>
      <div v-if="det.dados_transporte?.mun_ini"><span>Percurso</span><b>{{ det.dados_transporte.mun_ini.nome }}/{{ det.dados_transporte.mun_ini.uf }} → {{ det.dados_transporte.mun_fim?.nome }}/{{ det.dados_transporte.mun_fim?.uf }}</b></div>
      <div v-if="det.dados_transporte?.uf_ini"><span>Percurso</span><b>{{ det.dados_transporte.uf_ini }} → {{ det.dados_transporte.uf_fim }}</b></div>
      <div v-if="det.dados_transporte?.veiculo"><span>Veículo</span><b>{{ det.dados_transporte.veiculo.placa }}</b></div>
    </div>
    <div v-else class="ct-kv" style="margin-top:0">
      <div><span>Total da nota</span><b>{{ brl(det.valor_total) }}</b></div>
      <div><span>ICMS</span><b>{{ brl(det.totais?.v_icms) }}</b></div>
      <div><span>ST</span><b>{{ brl(det.totais?.v_st) }}</b></div>
      <div><span>PIS + COFINS</span><b>{{ brl(Number(det.totais?.v_pis || 0) + Number(det.totais?.v_cofins || 0)) }}</b></div>
    </div>
    <p v-if="det.chave" class="mt-3 mono text-xs break-all"><b>Chave:</b> {{ det.chave }} · <b>Protocolo:</b> {{ det.protocolo || '—' }} · <b>cStat:</b> {{ det.cstat || '—' }} {{ det.xmotivo || '' }}</p>
    <p v-if="det.destinatario" class="mt-1 text-sm"><b>Destinatário:</b> {{ det.destinatario.razao_social }} ({{ documentoBR(det.destinatario.documento) }}) · IE {{ det.destinatario.inscricao_estadual || '—' }}</p>

    <template v-if="!transp">
    <h3 class="font-extrabold mt-4 mb-2" style="color:var(--ct-green-900)">Itens e cálculo</h3>
    <div class="ct-table-wrap"><table class="ct-table">
      <thead><tr><th>#</th><th>Produto</th><th>NCM</th><th>CFOP</th><th class="n">Qtd</th><th class="n">V. unit.</th><th class="n">V. total</th><th>ICMS</th><th></th></tr></thead>
      <tbody>
        <template v-for="i in det.itens" :key="i.id">
          <tr><td>{{ i.n_item }}</td><td>{{ i.descricao }}</td><td class="mono">{{ i.ncm }}</td><td>{{ i.cfop || '—' }}</td>
            <td class="n">{{ Number(i.quantidade).toLocaleString('pt-BR') }}</td><td class="n">{{ brl(i.valor_unitario) }}</td><td class="n">{{ brl(i.valor_bruto) }}</td>
            <td>{{ i.tributos?.icms?.cst || i.tributos?.icms?.csosn || '—' }} <span v-if="i.tributos?.icms?.v_icms">· {{ brl(i.tributos.icms.v_icms) }}</span></td>
            <td><button class="icone-btn" title="Trilha de cálculo" @click="itemAberto = itemAberto === i.n_item ? null : i.n_item"><Icon nome="info" /></button></td></tr>
          <tr v-if="itemAberto === i.n_item"><td colspan="9"><ul class="text-xs list-disc pl-5"><li v-for="(l, k) in i.trilha" :key="k">{{ l }}</li></ul></td></tr>
        </template>
      </tbody>
    </table></div>
    </template>

    <div v-if="det.eventos?.length" class="ct-table-wrap mt-4"><table class="ct-table">
      <thead><tr><th>Evento</th><th>Seq.</th><th>Situação</th><th>Protocolo</th><th>Retorno</th></tr></thead>
      <tbody><tr v-for="e in det.eventos" :key="e.id"><td>{{ TIPOS_EV[e.tipo_evento] || e.tipo_evento }}</td><td>{{ e.n_seq }}</td><td>{{ e.status }}</td>
        <td>{{ e.protocolo || '—' }}</td><td class="text-xs">{{ e.cstat }} {{ e.xmotivo }}</td></tr></tbody></table></div>
    <details v-if="det.tentativas_log?.length" class="mt-3"><summary class="cursor-pointer text-sm font-bold">Tentativas de transmissão ({{ det.tentativas_log.length }})</summary>
      <div class="ct-table-wrap mt-2"><table class="ct-table"><thead><tr><th>Quando</th><th>Operação</th><th>Resultado</th><th>cStat</th><th>Motivo</th></tr></thead>
        <tbody><tr v-for="t in det.tentativas_log" :key="t.id"><td>{{ dataHoraBR(t.iniciado_em) }}</td><td>{{ t.operacao }}</td><td>{{ t.resultado }}</td><td>{{ t.cstat || '—' }}</td><td class="text-xs">{{ t.xmotivo }}</td></tr></tbody></table></div></details>

    <div class="ct-actions mt-4">
      <button class="ct-btn sm" :disabled="!det.tem_xml" @click="baixarXml('xml')"><Icon nome="importar" />XML assinado</button>
      <button class="ct-btn sm" :disabled="!det.tem_proc" @click="baixarXml('proc')"><Icon nome="importar" />XML autorizado (proc)</button>
      <button v-if="!transp" class="ct-btn sm" :disabled="!['autorizado','contingencia_offline','cancelado'].includes(det.status)" @click="danfe"><Icon nome="olho" />{{ det.modelo === '65' ? 'DANFCE' : 'DANFE' }}</button>
    </div>
    <div v-if="pode.editar()" class="ct-actions mt-3">
      <button v-if="det.status === 'rascunho'" class="ct-btn sm" @click="acao('recalcular', 'Tributos recalculados.')">Recalcular</button>
      <button v-if="det.status === 'rascunho'" class="ct-btn sm" @click="acao('enviar-aprovacao', 'Enviado para aprovação.')">Enviar para aprovação</button>
      <button v-if="det.revisao_fiscal_exigida && !det.revisado_em && det.status !== 'rascunho'" class="ct-btn sm" @click="acao('revisao-fiscal', 'Revisão fiscal registrada.')"><Icon nome="check" />Registrar revisão fiscal</button>
      <button v-if="det.status === 'aguardando_aprovacao'" class="ct-btn ct-btn--primary sm" @click="acao('aprovar', 'Aprovado. O worker fará a transmissão.')"><Icon nome="check" />Aprovar</button>
      <button v-if="det.status === 'bloqueado' && det.tem_xml && pode.admin()" class="ct-btn sm perigo" title="Somente após confirmar no portal que o documento NÃO foi autorizado" @click="acao('reenviar-mesmo-xml', 'Reenvio do mesmo XML autorizado.')">Reenviar o mesmo XML</button>
      <button v-if="det.status === 'autorizado'" class="ct-btn sm perigo" @click="ev.tipo = '110111'">Cancelar</button>
      <button v-if="det.status === 'autorizado' && det.modelo === '55'" class="ct-btn sm" @click="ev.tipo = '110110'">Carta de correção</button>
      <button v-if="det.status === 'autorizado' && det.modelo === '58'" class="ct-btn ct-btn--primary sm" @click="ev.tipo = '110112'">Encerrar MDF-e</button>
      <button v-if="det.status === 'autorizado' && det.modelo === '58'" class="ct-btn sm" @click="ev.tipo = '110114'">Incluir condutor</button>
      <button v-if="['55','65'].includes(det.modelo) && ['pendente','aguardando_aprovacao'].includes(det.status) && !det.tem_xml" class="ct-btn sm" @click="cont = ' '">{{ det.modelo === '55' ? 'Emitir na SVC-RS (contingência)' : 'Emitir em contingência' }}</button>
      <button v-if="['rascunho','aguardando_aprovacao','pendente','bloqueado','rejeitado'].includes(det.status) && !det.transmitido_em" class="ct-btn sm perigo" @click="acao('descartar', 'Descartado (sem efeito fiscal).')">Descartar</button>
      <button v-else-if="det.ambiente === 'homologacao' && ['bloqueado','rejeitado'].includes(det.status)" class="ct-btn sm perigo" title="Homologação não tem validade jurídica" @click="acao('descartar', 'Erro de homologação descartado: sai da lista e do alerta.')">Descartar (homologação)</button>
    </div>
    <div v-if="ev.tipo === '110112'" class="mt-4">
      <Aviso tipo="warn">Encerramento informa o fim do percurso. Depois dele o MDF-e não pode ser cancelado.</Aviso>
      <div class="ct-fields mt-3">
        <div class="ct-field"><label>UF de encerramento</label><select v-model="ev.uf" class="ct-select"><option v-for="u in UFS" :key="u">{{ u }}</option></select></div>
        <div class="ct-field"><label>Município IBGE</label><input v-model="ev.municipio_ibge" class="ct-input num" maxlength="7"></div>
        <div class="ct-field"><label>Data (opcional, hoje se vazio)</label><input v-model="ev.data" type="date" class="ct-input"></div>
      </div>
      <div class="ct-actions mt-3"><button class="ct-btn ct-btn--primary sm" :disabled="!evOk" @click="evento">Registrar encerramento</button>
        <button class="ct-btn sm" @click="ev.tipo = ''">Cancelar</button></div>
    </div>
    <div v-else-if="ev.tipo === '110114'" class="mt-4">
      <div class="ct-fields">
        <div class="ct-field"><label>Nome do condutor</label><input v-model="ev.nome" class="ct-input" maxlength="60"></div>
        <div class="ct-field"><label>CPF</label><input v-model="ev.cpf" class="ct-input num" maxlength="14"></div>
      </div>
      <div class="ct-actions mt-3"><button class="ct-btn ct-btn--primary sm" :disabled="!evOk" @click="evento">Incluir condutor</button>
        <button class="ct-btn sm" @click="ev.tipo = ''">Cancelar</button></div>
    </div>
    <div v-else-if="ev.tipo" class="mt-4">
      <Aviso tipo="warn">{{ ev.tipo === '110111' ? 'Cancelamento é evento fiscal sujeito a prazo e regras do autorizador.' : 'A carta de correção não pode alterar valores, impostos, quantidades, remetente/destinatário nem a data de emissão.' }}</Aviso>
      <div class="ct-field mt-3"><label>{{ ev.tipo === '110111' ? 'Justificativa (15 a 255)' : 'Correção (15 a 1000)' }}</label>
        <textarea v-model="ev.texto" class="ct-input" rows="3" :maxlength="ev.tipo === '110111' ? 255 : 1000"></textarea></div>
      <div class="ct-actions mt-3"><button class="ct-btn ct-btn--primary sm" :disabled="!evOk" @click="evento">Registrar evento</button>
        <button class="ct-btn sm" @click="ev.tipo = ''">Cancelar</button></div>
    </div>
    <div v-if="cont" class="mt-4">
      <Aviso tipo="warn">{{ det.modelo === '55' ? 'NF-e: contingência na SVC-RS (tpEmis=7), só quando a SEFAZ-MS estiver fora e a SVC ativada, e se autorizada para o emissor.' : 'Contingência offline só para NFC-e nova, quando autorizada para o emissor e a UF.' }} Nunca use para contornar um envio com resultado incerto.</Aviso>
      <div class="ct-field mt-3"><label>Justificativa (mín. 15)</label><input v-model="cont" class="ct-input" maxlength="256"></div>
      <div class="ct-actions mt-3"><button class="ct-btn ct-btn--primary sm" :disabled="cont.trim().length < 15" @click="acao('contingencia', 'Contingência registrada.', { justificativa: cont.trim() }); cont = ''">Confirmar contingência</button></div>
    </div>
  </Modal>
</template>

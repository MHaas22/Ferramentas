<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { api, qs } from '../api'
import Icon from '../components/Icon.vue'
import Modal from '../components/Modal.vue'
import { brl, competenciaBR, dataBR, dataHoraBR, documentoBR } from '../format'
import { GRUPOS_PEDIDO, SITUACAO_PEDIDO } from '../pedidos'
import { falha, liberado, moduloDfe } from '../store'
import { abaLiberada } from '../router'

// Botão de cada alerta: leva à tela onde ele se resolve (só se o usuário tem acesso a ela)
const linkDoAlerta = (a: any) => (a.link && abaLiberada(String(a.link).split('?')[0]) ? a.link : '')

const d = ref<any>(null)
let timer: number | undefined
async function carregar() {
  try { d.value = await api.get('/api/dashboard') } catch (e) { falha(e) }
  carregarDatas()
  carregarPedidos()
}

// Pedidos de nota feitos pelo link /pedir-nota: o bloco conta e a lista abre numa janela, como a dos certificados
const contagem = ref<Record<string, number> | null>(null)
const abertos = computed(() => (contagem.value?.recebido || 0) + (contagem.value?.credenciar || 0))
async function carregarPedidos() {
  if (!liberado('emissoes')) return
  try { contagem.value = (await api.get('/api/pedidos/resumo')).por_status } catch { /* o resto do Painel continua */ }
}
const verPedidos = ref(false), grupo = ref('recebido'), pedidos = ref<any[] | null>(null)
async function abrirGrupo(g: string) {
  grupo.value = g; pedidos.value = null
  try { const r = await api.get('/api/pedidos' + qs({ status: g })); if (grupo.value === g) pedidos.value = r.itens }
  catch (e) { if (grupo.value === g) pedidos.value = []; falha(e) }
}
function abrirLista() {  // começa na primeira situação que tem pedido
  verPedidos.value = true
  abrirGrupo(GRUPOS_PEDIDO.find(g => contagem.value?.[g.id])?.id || 'recebido')
}
const irPara = (p: any) => ['recebido', 'credenciar'].includes(p.status) ? { abrir: p.id } : { status: p.status }

// Datas em que há notas a emitir (deste mês e do próximo), sem calendário
const previas = ref<any[]>([])
async function carregarDatas() {
  if (!liberado('recorrencias')) return
  const h = new Date(), meses = [[h.getFullYear(), h.getMonth() + 1], h.getMonth() === 11 ? [h.getFullYear() + 1, 1] : [h.getFullYear(), h.getMonth() + 2]]
  try { previas.value = await Promise.all(meses.map(([ano, mes]) => api.get('/api/recorrencias/previa/mensal' + qs({ ano, mes })))) } catch { /* sem acesso */ }
}
const hojeIso = new Date().toLocaleDateString('sv-SE', { timeZone: 'America/Campo_Grande' })
const datas = computed(() => {
  const por: Record<string, { data: string; qtd: number; total: number; pendentes: number }> = {}
  for (const pv of previas.value) for (const it of pv.itens) {
    if (it.pulada || it.descartada || it.data < hojeIso || ['autorizado', 'cancelado'].includes(it.job_status)) continue
    const x = (por[it.data] ||= { data: it.data, qtd: 0, total: 0, pendentes: 0 })
    x.qtd++; x.total += Number(it.valor)
    if (it.modo !== 'automatico') x.pendentes++
  }
  return Object.values(por).sort((a, b) => a.data.localeCompare(b.data))
})
const SEMANA = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb']
const diaSemana = (iso: string) => SEMANA[new Date(iso + 'T12:00:00').getDay()]
onMounted(() => { carregar(); timer = window.setInterval(carregar, 60000) })
onBeforeUnmount(() => clearInterval(timer))
const n = (k: string) => d.value?.por_status?.[k] || 0
// Alerta único de certificados: a lista abre numa janela flutuante
const verCerts = ref(false)
const certsAlerta = computed(() => (d.value?.certificados || []).filter((c: any) => c.alerta))
// Os outros alertas (certificados têm bloco próprio)
const outrosAlertas = computed(() => (d.value?.alertas || []).filter((a: any) => a.tipo !== 'certificados'))

// Faturamento do mês, comparação com o mês anterior e notas autorizadas por dia
const MESES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro']
const nomeMes = computed(() => (d.value ? MESES[Number(d.value.competencia.slice(5, 7)) - 1] : ''))
// Serviços (NFS-e) e vendas (NF-e e NFC-e) em blocos separados: valor, quantidade e gráfico de cada um
const TIPOS = [{ k: 'nfse', nome: 'Serviços (NFS-e)' }, { k: 'vendas', nome: 'Vendas (NF-e e NFC-e)' }]
const blocos = computed(() => TIPOS.map(({ k, nome }) => {
  const t = d.value?.por_tipo?.[k] || {}, atual = Number(t.autorizado || 0), ant = Number(t.anterior || 0)
  const dias = (d.value?.notas_por_dia || []).map((x: any) => ({ dia: x.dia, qtd: x[k]?.qtd || 0, valor: x[k]?.valor || 0 }))
  return { k, nome, ...t, dias, max: Math.max(1, ...dias.map((x: any) => x.qtd)),
    variacao: ant ? Math.round(((atual - ant) / ant) * 100) : null }
}).filter(b => b.k === 'nfse' || moduloDfe() || Number(b.qtd)))
const problemas = computed(() => n('rejeitado') + n('bloqueado') + n('resultado_incerto'))
</script>

<template>
 <div class="painel">
  <div v-if="d?.pausa_geral" class="ct-alert">PAUSA GERAL ATIVA — nenhuma transmissão está sendo feita (Administração › Sistema).</div>

  <section v-if="d" class="bento" aria-label="Resumo">
    <!-- Um bloco por tipo de nota: serviços e vendas não se misturam -->
    <article v-for="b in blocos" :key="b.k" class="tile hero" :class="{ sozinho: blocos.length === 1 }">
      <span class="rot">{{ b.nome }} · faturamento de {{ nomeMes }}</span>
      <b class="valor-hero">{{ brl(b.autorizado) }}</b>
      <div class="contas"><span><b>{{ b.hoje || 0 }}</b> emitida(s) hoje</span><span><b>{{ b.qtd || 0 }}</b> no mês</span></div>
      <span v-if="b.variacao !== null" class="var" :class="b.variacao >= 0 ? 'sobe' : 'desce'">
        {{ b.variacao >= 0 ? '+' : '' }}{{ b.variacao }}% sobre o mês anterior ({{ brl(b.anterior) }})</span>
      <span v-else class="rot">Sem notas no mês anterior para comparar</span>
      <svg class="barras" :viewBox="`0 0 ${b.dias.length * 10} 60`" preserveAspectRatio="none" role="img"
           :aria-label="`${b.nome}: ${b.qtd} notas autorizadas no mês, por dia`">
        <rect v-for="x in b.dias" :key="x.dia" :x="(x.dia - 1) * 10 + 1.5" width="7"
              :y="60 - Math.max(x.qtd ? 3 : 1, (x.qtd / b.max) * 58)" :height="Math.max(x.qtd ? 3 : 1, (x.qtd / b.max) * 58)"
              :class="{ hoje: x.dia === b.dias.length, vazio: !x.qtd }"><title>Dia {{ x.dia }}: {{ x.qtd }} nota(s) · {{ brl(x.valor) }}</title></rect>
      </svg>
      <div class="rodape">
        <span>Notas autorizadas por dia</span>
        <span>Cancelado {{ brl(b.cancelado) }} · Em processamento {{ brl(b.pendente) }}</span>
      </div>
    </article>

    <!-- Fila -->
    <article class="tile largo">
      <span class="rot">Fila de emissão de serviços (NFS-e)</span>
      <b class="valor">{{ n('pendente') + n('transmitindo') }} na fila</b>
      <span class="status" :class="d.worker_ativo ? 'ok' : 'erro'">{{ d.worker_ativo ? 'Worker ativo' : 'Worker sem sinal' }}</span>
    </article>

    <router-link class="tile clicavel" to="/emissoes?status=aguardando_aprovacao,rascunho">
      <span class="rot">Para aprovar</span>
      <b class="valor" :class="{ aviso: n('aguardando_aprovacao') }">{{ n('aguardando_aprovacao') }}</b>
    </router-link>
    <router-link class="tile clicavel" to="/emissoes?status=bloqueado,resultado_incerto,rejeitado">
      <span class="rot">Rejeitadas / bloqueadas</span>
      <b class="valor" :class="{ erro: problemas }">{{ problemas }}</b>
    </router-link>

    <!-- Pedidos feitos pelo link -->
    <button v-if="contagem" type="button" class="tile largo clicavel" @click="abrirLista">
      <span class="rot">Pedidos recebidos pelo link</span>
      <b class="valor" :class="{ aviso: abertos }">{{ abertos ? `${contagem.recebido || 0} aguardando` : 'Nenhum aguardando' }}<template v-if="contagem.credenciar"> · {{ contagem.credenciar }} empresa(s) a liberar</template></b>
      <span class="acao">Ver a lista →</span>
    </button>

    <!-- Certificados -->
    <button v-if="certsAlerta.length" type="button" class="tile largo clicavel" @click="verCerts = true">
      <span class="rot">Certificados digitais</span>
      <b class="valor aviso">{{ certsAlerta.length }} vencendo em até 30 dias</b>
      <span class="acao">Ver a lista →</span>
    </button>
    <article v-else class="tile largo">
      <span class="rot">Certificados digitais</span>
      <b class="valor">Todos em dia</b>
      <span class="calmo">{{ d.certificados.length }} certificado(s) ativo(s)</span>
    </article>

    <!-- Próximas emissões -->
    <article class="tile" :class="contagem ? 'inteiro' : 'largo'">
      <span class="rot">Próximas emissões</span>
      <ul v-if="datas.length" class="proximas">
        <li v-for="x in datas.slice(0, 4)" :key="x.data" :class="{ hoje: x.data === hojeIso }">
          <b>{{ dataBR(x.data).slice(0, 5) }}</b><small>{{ diaSemana(x.data) }}</small>
          <span>{{ x.qtd }} nota(s)<template v-if="x.pendentes"> · {{ x.pendentes }} p/ aprovar</template></span>
          <b class="n">{{ brl(x.total) }}</b></li>
      </ul>
      <span v-else class="calmo">Nenhuma nota programada.</span>
    </article>

    <!-- NF-e / NFC-e (só com o módulo) -->
    <article v-if="moduloDfe()" class="tile inteiro dfe">
      <span class="rot">NF-e e NFC-e</span>
      <div class="mini">
        <div><span>NF-e autorizadas</span><b>{{ d.dfe_por_status['55:autorizado'] || 0 }}</b></div>
        <div><span>NFC-e autorizadas</span><b>{{ d.dfe_por_status['65:autorizado'] || 0 }}</b></div>
        <div><span>Para aprovar</span><b>{{ ['55','65'].reduce((s, m) => s + (d.dfe_por_status[m + ':aguardando_aprovacao'] || 0), 0) }}</b></div>
        <div><span>Contingência offline</span><b>{{ d.dfe_por_status['65:contingencia_offline'] || 0 }}</b></div>
        <div><span>No mês</span><b>{{ brl(d.dfe_autorizado_mes) }}</b></div>
      </div>
    </article>

    <!-- Outros alertas -->
    <article class="tile inteiro">
      <span class="rot">Alertas</span>
      <ul v-if="outrosAlertas.length" class="alertas">
        <li v-for="(a, i) in outrosAlertas" :key="i" :class="a.nivel === 'erro' ? 'erro' : 'aviso'">
          <span>{{ a.texto }}</span>
          <router-link v-if="linkDoAlerta(a)" :to="linkDoAlerta(a)">{{ a.acao || 'Abrir' }} →</router-link>
        </li>
      </ul>
      <span v-else class="calmo"><Icon nome="check" /> Tudo em ordem.</span>
    </article>
  </section>

  <Modal v-if="verPedidos" titulo="Pedidos recebidos pelo link" largo @fechar="verPedidos = false">
    <div class="sub-abas mb-4">
      <button v-for="g in GRUPOS_PEDIDO" :key="g.id" class="sub-aba" :aria-selected="grupo === g.id" @click="abrirGrupo(g.id)">{{ g.rotulo }}{{ contagem?.[g.id] ? ` (${contagem[g.id]})` : '' }}</button>
    </div>
    <div class="ct-table-wrap"><table class="ct-table justa">
      <thead><tr><th>Pedido</th><th>Quem emite</th><th>Para quem</th><th>Serviço</th><th class="n">Valor</th><th>Quem pediu</th><th>Situação</th><th></th></tr></thead>
      <tbody>
        <tr v-for="p in pedidos || []" :key="p.id">
          <td><b>{{ p.protocolo }}</b><br><small class="fraco">{{ dataHoraBR(p.enviado_em) }}</small></td>
          <td><b>{{ p.emissor }}</b></td>
          <td><b>{{ p.tomador }}</b><br><small class="mono fraco">{{ documentoBR(p.tomador_documento) }}</small></td>
          <td>{{ p.servico_nome || 'Outro serviço' }}<br><small class="fraco">{{ competenciaBR(p.competencia) }}</small></td>
          <td class="n">{{ brl(p.valor) }}</td>
          <td>{{ p.solicitante }}<br><small class="fraco" style="overflow-wrap:anywhere">{{ p.contato }}</small></td>
          <td><span class="ct-chip st" :class="SITUACAO_PEDIDO[p.situacao]?.classe">{{ SITUACAO_PEDIDO[p.situacao]?.rotulo }}</span>
            <div v-if="p.motivo_devolucao" class="text-xs mt-1 fraco" style="max-width:220px">{{ p.motivo_devolucao }}</div></td>
          <td class="acoes"><router-link class="ct-btn sm" :to="{ path: '/emissoes/pedidos', query: irPara(p) }">{{ p.status === 'recebido' ? 'Conferir' : p.status === 'credenciar' ? 'Analisar' : 'Abrir' }}</router-link></td>
        </tr>
        <tr v-if="!pedidos?.length"><td colspan="8" class="vazio">{{ pedidos ? 'Nenhum pedido aqui.' : 'Carregando…' }}</td></tr>
      </tbody>
    </table></div>
  </Modal>

  <Modal v-if="verCerts" :titulo="`Certificados vencendo (${certsAlerta.length})`" largo @fechar="verCerts = false">
    <div class="ct-table-wrap">
      <table class="ct-table">
        <thead><tr><th>Emissor</th><th>Validade</th><th class="n">Dias</th><th></th></tr></thead>
        <tbody>
          <tr v-for="c in certsAlerta" :key="c.issuer_id + c.validade"><td>{{ c.emissor }}</td><td>{{ dataBR(c.validade) }}</td>
            <td class="n"><span class="ct-chip st" :class="c.dias < 0 ? 'st-erro' : 'st-aviso'">{{ c.dias < 0 ? 'vencido' : c.dias }}</span></td>
            <td><router-link class="ct-btn sm" :to="`/cadastros/emissores?certificado=${c.issuer_id}`" @click="verCerts = false">Trocar certificado</router-link></td></tr>
          <tr v-if="!certsAlerta.length"><td colspan="4" class="vazio">Nenhum certificado vencendo.</td></tr>
        </tbody>
      </table>
    </div>
  </Modal>
 </div>
</template>

<style scoped>
/* Tela inicial em blocos (bento): um bloco grande com o faturamento e blocos menores ao redor */
.painel { display: grid; gap: 14px }
.bento { display: grid; gap: 14px; grid-template-columns: repeat(4, minmax(0, 1fr)); grid-auto-flow: dense }
.tile { display: flex; flex-direction: column; gap: 6px; min-width: 0; text-align: left; font: inherit; color: var(--ct-ink);
  background: var(--ct-card); border: 1px solid var(--ct-line); border-radius: 14px; padding: 16px 18px; box-shadow: var(--ct-shadow) }
.hero { grid-column: span 2 }
.hero.sozinho { grid-row: span 4 }
.contas { display: flex; flex-wrap: wrap; gap: 4px 24px; font-size: 15px; color: var(--ct-ink); font-variant-numeric: tabular-nums }
.contas b { font-size: 22px; font-weight: 800 }
.largo { grid-column: span 2 }
.inteiro { grid-column: 1 / -1 }
.clicavel { cursor: pointer; text-decoration: none; transition: border-color .15s }
.clicavel:hover { border-color: var(--ct-green-700, #2f7d4f) }
.rot { font-size: 13px; font-weight: 600; color: var(--ct-muted) }
.valor { font-size: 22px; font-weight: 800; color: var(--ct-green-900); font-variant-numeric: tabular-nums; line-height: 1.2 }
.valor.aviso { color: var(--ct-warn) }
.valor.erro { color: var(--ct-bad) }
.valor-hero { font-size: clamp(30px, 3.4vw, 42px); font-weight: 800; color: var(--ct-green-900); font-variant-numeric: tabular-nums; line-height: 1.1 }
.var { font-size: 13.5px; font-weight: 700 }
.var.sobe { color: var(--ct-ok) }
.var.desce { color: var(--ct-bad) }
.barras { width: 100%; height: 120px; margin-top: auto; padding-top: 12px }
.barras rect { fill: color-mix(in srgb, var(--ct-ok, #2f7d4f) 55%, transparent) }
.barras rect.hoje { fill: var(--ct-ok, #2f7d4f) }
.barras rect.vazio { fill: var(--ct-line) }
.rodape { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; font-size: 12.5px; color: var(--ct-muted) }
.status { align-self: flex-start; font-size: 12.5px; font-weight: 700; padding: 3px 10px; border-radius: 999px }
.status.ok { background: color-mix(in srgb, var(--ct-ok, #2f7d4f) 15%, transparent); color: var(--ct-ok) }
.status.erro { background: var(--ct-bad-bg); color: var(--ct-bad) }
.acao { font-size: 13px; font-weight: 700; color: var(--ct-green-900) }
.calmo { font-size: 14px; color: var(--ct-muted); display: inline-flex; align-items: center; gap: 6px }
.calmo svg { width: 18px; height: 18px; color: var(--ct-ok) }
.proximas { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px }
.proximas li { display: grid; grid-template-columns: 46px 30px 1fr auto; gap: 8px; align-items: center; font-size: 13.5px;
  padding: 4px 0; border-top: 1px solid var(--ct-line) }
.proximas li:first-child { border-top: 0 }
.proximas li small { color: var(--ct-muted) }
.proximas li.hoje b:first-child { color: var(--ct-ok) }
.mini { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px }
.mini div { display: grid; gap: 2px }
.mini span { font-size: 12.5px; color: var(--ct-muted) }
.mini b { font-size: 18px; font-variant-numeric: tabular-nums }
.justa th, .justa td { padding-left: 7px; padding-right: 7px }
.fraco { color: var(--ct-muted) }
.alertas { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px }
.alertas li { display: flex; justify-content: space-between; align-items: center; gap: 12px; font-size: 14px; font-weight: 600;
  padding: 8px 12px; border-radius: 10px }
.alertas li.aviso { background: var(--ct-warn-bg); color: var(--ct-warn) }
.alertas li.erro { background: var(--ct-bad-bg); color: var(--ct-bad) }
.alertas a { flex-shrink: 0; white-space: nowrap; color: inherit; font-weight: 700 }
@media (max-width: 1000px) { .bento { grid-template-columns: repeat(2, minmax(0, 1fr)) } .hero.sozinho { grid-row: auto } }
@media (max-width: 600px) { .bento { grid-template-columns: minmax(0, 1fr) } .hero, .largo { grid-column: auto } }
</style>

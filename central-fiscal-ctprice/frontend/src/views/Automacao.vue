<script setup lang="ts">
// Automação: chaves para outro sistema (ou outro Claude) enviar clientes, produtos e programações sem ação humana.
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api, qs } from '../api'
import CtCard from '../components/CtCard.vue'
import Modal from '../components/Modal.vue'
import Aviso from '../components/Aviso.vue'
import Icon from '../components/Icon.vue'
import { dataHoraBR } from '../format'
import { avisar, falha } from '../store'

const chaves = ref<any[]>([]), registro = ref<any[]>([]), guia = ref<any>(null), painel = ref<any>(null)
const soErros = ref(false), dias = ref(7), ocupado = ref('')
async function carregar() {
  try {
    ;[chaves.value, registro.value, painel.value] = await Promise.all([
      api.get('/api/automacao/chaves'),
      api.get('/api/automacao/registro' + qs({ limit: 200, so_erros: soErros.value || '' })),
      api.get('/api/automacao/painel' + qs({ dias: dias.value })),
    ])
  } catch (e) { falha(e) }
}
async function reprocessar(p: any) {
  ocupado.value = p.id
  try {
    const r = await api.post(`/api/automacao/registro/${p.id}/reprocessar`, {})
    if (r.ok) avisar('Reprocessado com sucesso: pendência resolvida.')
    else avisar('Ainda com erro: ' + r.erro, 'info')
    carregar()
  } catch (e) { falha(e) } finally { ocupado.value = '' }
}
async function resolver(p: any) {
  if (!confirm('Marcar como resolvido? Ele sai do painel (o registro continua guardado).')) return
  try { await api.post(`/api/automacao/registro/${p.id}/resolver`, {}); carregar() } catch (e) { falha(e) }
}
const SITUACAO: Record<string, { titulo: string, texto: string, cls: string }> = {
  ok: { titulo: 'Tudo certo', texto: 'Tudo o que foi integrado foi gravado sem erro.', cls: 'ok' },
  atencao: { titulo: 'Integrado, mas precisa de conferência', texto: 'Os comandos foram gravados, mas há itens que podem impedir a emissão.', cls: 'warn' },
  erro: { titulo: 'Há erros na integração', texto: 'Alguns comandos não foram gravados. Veja abaixo o que fazer em cada um.', cls: 'bad' },
}
const QUEM: Record<string, string> = { origem: 'Sistema de origem corrige e reenvia', central: 'Precisa de autorização aqui na Central', suporte: 'Suporte' }
// Painel de Notas Fiscais (sistema Lucros, Pro-labore e Notas Fiscais) espelhado pela revisão diária
// botão dos alertas do Painel: /automacao?ver=painel-notas[&filtro=novidades] rola até o quadro já filtrado
const route = useRoute()
const pn = ref<any>(null), pnFiltro = ref(['novidades', 'painel'].includes(String(route.query.filtro)) ? String(route.query.filtro) : 'pendentes')
async function carregarPainelNotas(rolar = false) {
  try { pn.value = await api.get('/api/painel-notas') } catch { pn.value = null }
  if (rolar) { await nextTick(); document.getElementById('painel-notas')?.scrollIntoView({ behavior: 'smooth', block: 'start' }) }
}
async function revisarNota(n: any) {
  try { await api.post(`/api/painel-notas/${n.id}/revisar`, {}); carregarPainelNotas() } catch (e) { falha(e) }
}
const pnLinhas = computed(() => {
  const ls: any[] = pn.value?.notas || []
  const vis = pnFiltro.value === 'todas' ? ls
    : pnFiltro.value === 'novidades' ? ls.filter(x => x.novidade)
      : pnFiltro.value === 'painel' ? ls.filter(x => x.falta_no_painel?.length)
        : ls.filter(x => x.novidade || (x.situacao === 'ativa' && x.pendencias.length))
  return [...vis].sort((a, b) => (b.novidade ? 1 : 0) - (a.novidade ? 1 : 0))
})
const pnResumo = computed(() => {
  const ls: any[] = pn.value?.notas || []
  const empresas = (f: (x: any) => boolean) => new Set(ls.filter(f).map(x => x.cnpj_emissor)).size
  return {
    ativas: ls.filter(x => x.situacao === 'ativa').length,
    novidades: ls.filter(x => x.novidade).length,
    pendentes: empresas(x => x.situacao === 'ativa' && x.pendencias.length),
    noPainel: ls.filter(x => x.falta_no_painel?.length).length,
    semCert: empresas(x => x.pendencias.some((p: string) => p.startsWith('falta o certificado'))),
  }
})
// Correção pela própria tela: clicar na empresa abre a nota com o que falta e como resolver cada item.
// CNPJ do tomador e valor ficam salvos na Central na hora e voltam ao painel na revisão diária.
const cor = reactive<{ n: any; tomador: string; valor: string; salvando: boolean; resultado: string; erro: string }>(
  { n: null, tomador: '', valor: '', salvando: false, resultado: '', erro: '' })
function abrirCorrecao(n: any) {
  Object.assign(cor, { n, tomador: n.tomador_cnpj ? cnpjF(n.tomador_cnpj) : '', salvando: false, resultado: '', erro: '',
    valor: n.valor != null ? Number(n.valor).toLocaleString('pt-BR', { minimumFractionDigits: 2 }) : '' })
}
function resumoTomador(r: any) {
  if (!r) return ''
  if (r.ok) return r.ja_cadastrado ? 'Tomador já estava cadastrado no emissor.' : 'Tomador cadastrado no emissor pela Receita.'
  return `Tomador não cadastrado: ${r.erro || 'veja Cadastros › Clientes'}`
}
async function salvarCorrecao() {
  const n = cor.n, body: any = {}
  if (cor.tomador.trim() && cor.tomador.replace(/\D/g, '') !== (n.tomador_cnpj || '')) body.tomador_cnpj = cor.tomador
  if (cor.valor.trim() && cor.valor.trim() !== (n.valor != null ? Number(n.valor).toLocaleString('pt-BR', { minimumFractionDigits: 2 }) : '')) body.valor = cor.valor
  if (!Object.keys(body).length) { cor.erro = 'Nada mudou: informe o CNPJ do tomador ou o valor mensal.'; return }
  cor.salvando = true; cor.erro = ''; cor.resultado = ''
  try {
    const r: any = await api.post(`/api/painel-notas/${n.id}/corrigir`, body)
    cor.resultado = ['Correção salva na Central; vai para o painel na próxima revisão diária.', resumoTomador(r.tomador)].filter(Boolean).join(' ')
    await carregarPainelNotas()
    cor.n = pn.value?.notas?.find((x: any) => x.id === n.id) || n
  } catch (e: any) { cor.erro = e?.message || String(e) } finally { cor.salvando = false }
}
async function cadastrarTomador() {
  const n = cor.n
  cor.salvando = true; cor.erro = ''; cor.resultado = ''
  try {
    cor.resultado = resumoTomador(await api.post(`/api/painel-notas/${n.id}/cadastrar-tomador`, {}))
    await carregarPainelNotas()
    cor.n = pn.value?.notas?.find((x: any) => x.id === n.id) || n
  } catch (e: any) { cor.erro = e?.message || String(e) } finally { cor.salvando = false }
}
// "No painel: falta CNPJ do tomador": incluir o CNPJ ali mesmo, na linha
const cnpjLinha = reactive<Record<string, string>>({}), salvandoLinha = ref('')
async function incluirCnpj(n: any) {
  const v = (cnpjLinha[n.id] || '').trim()
  if (!v) return
  salvandoLinha.value = n.id
  try {
    const r: any = await api.post(`/api/painel-notas/${n.id}/corrigir`, { tomador_cnpj: v })
    delete cnpjLinha[n.id]
    avisar(['CNPJ do tomador incluído; vai para o painel na próxima revisão diária.', resumoTomador(r.tomador)].filter(Boolean).join(' '),
      r.tomador && !r.tomador.ok ? 'info' : 'ok')
    await carregarPainelNotas()
  } catch (e) { falha(e) } finally { salvandoLinha.value = '' }
}
// cada pendência da Central com o lugar onde ela se resolve
function acaoPend(p: string, n: any): { rotulo: string; to?: string; tomador?: boolean } | null {
  if (p.startsWith('tomador ainda não cadastrado')) return { rotulo: 'Cadastrar tomador agora', tomador: true }
  if (p.startsWith('falta o certificado')) return { rotulo: 'Enviar certificado', to: `/cadastros/emissores?certificado=${n.emissor_id}` }
  if (p.startsWith('nenhum serviço')) return { rotulo: 'Serviços do emissor', to: '/cadastros/emissores' }
  if (p.startsWith('nenhum produto')) return { rotulo: 'Cadastrar produto', to: '/cadastros/produtos' }
  if (p.startsWith('emissor não cadastrado') || p.includes('cadastrar o emissor')) return { rotulo: 'Cadastrar emissor', to: '/cadastros/emissores' }
  return null
}
const SIT: Record<string, string> = { ativa: 'Ativa', encerrada: 'Encerrada', sem_nota: 'Sem nota (aluguel)', removida: 'Removida' }
const moeda = (v: any) => v == null ? '—' : Number(v).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' })
const cnpjF = (c: string) => c?.length === 14 ? c.replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, '$1.$2.$3/$4-$5') : c

let t: number | undefined
onMounted(async () => {
  carregar(); t = window.setInterval(carregar, 30000)
  carregarPainelNotas(route.query.ver === 'painel-notas')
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
  comandos: (guia.value?.comandos || []).filter((c: any) => c.acao === 'nota.verificar')
    .map((c: any) => ({ ref: '1', acao: 'nota.preparar', dados: c.exemplo })),
}, null, 2))
const instrucoes = computed(() => `Central Fiscal CT Price — automação
Base: ${base.value}
Cabeçalho: Authorization: Bearer <CHAVE>
1. GET  /api/automacao/v1/ping        → confere a chave e lista os emissores
2. GET  /api/automacao/v1/requisitos  → O QUE ENVIAR para emitir cada nota (NFS-e, NF-e, NFC-e) + exemplo
3. POST /api/automacao/v1/executar    → {"comandos": [{"ref", "acao", "dados"}], "simular": false}
Para emitir: mande o pacote completo da nota em nota.verificar (não grava; diz o que falta e quem resolve)
e depois em nota.preparar (grava destinatário, produtos e programação). A nota sai pela programação, na data.
Respostas: pronto_para_emitir, faltando_da_origem (você corrige e reenvia) e depende_da_central
(a equipe resolve aqui; não reenvie em repetição). Catálogo completo: GET /api/automacao/v1/comandos.`)
const PERFIL: Record<string, string> = { fiscal: 'Fiscal (produção aguarda autorização)', admin: 'Administrador (emite sem ação humana)' }
</script>

<template>
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Saúde da integração" icone="info"
            sub="Confere tudo o que chegou pela automação. Erros de forma (nome de campo, formato de valor, cliente com CNPJ ainda não cadastrado) são corrigidos sozinhos; o que precisa de autorização aparece aqui.">
      <template #acoes>
        <select v-model.number="dias" class="ct-input sm mr-2" style="width:auto" @change="carregar">
          <option :value="1">Últimas 24 h</option><option :value="7">Últimos 7 dias</option><option :value="30">Últimos 30 dias</option>
        </select>
        <button class="ct-btn sm" @click="carregar"><Icon nome="busca" />Atualizar</button>
      </template>
      <template v-if="painel">
        <div class="banner" :class="SITUACAO[painel.situacao].cls">
          <b>{{ painel.totais.recebidos ? SITUACAO[painel.situacao].titulo : 'Nenhum comando recebido no período' }}</b>
          <span v-if="painel.totais.recebidos">{{ SITUACAO[painel.situacao].texto }}</span>
          <small>Último comando: {{ painel.ultimo_comando_em ? dataHoraBR(painel.ultimo_comando_em) : 'nenhum' }}</small>
        </div>
        <div class="kpis">
          <div><b>{{ painel.totais.recebidos }}</b><span>recebidos</span></div>
          <div class="ok"><b>{{ painel.totais.gravados_ok }}</b><span>gravados sem erro</span></div>
          <div class="info"><b>{{ painel.totais.corrigidos_automaticamente }}</b><span>corrigidos automaticamente</span></div>
          <div :class="painel.totais.pendencias ? 'bad' : ''"><b>{{ painel.totais.pendencias }}</b><span>erros pendentes</span></div>
          <div :class="painel.totais.atencao ? 'warn' : ''"><b>{{ painel.totais.atencao }}</b><span>para conferir</span></div>
          <div><b>{{ painel.totais.simulados }}</b><span>simulações ({{ painel.totais.simulados_com_erro }} com erro)</span></div>
        </div>

        <h4 v-if="painel.pendencias.length" class="sec bad">Erros pendentes</h4>
        <div v-for="p in painel.pendencias" :key="p.id" class="item bad">
          <div class="cab"><span class="mono">{{ p.acao }}</span> · <b class="mono">{{ p.referencia }}</b>
            <small> · {{ dataHoraBR(p.quando) }} · {{ p.chave }}</small></div>
          <div class="erro">{{ p.erro }}</div>
          <div class="oq"><span class="ct-chip st" :class="p.orientacao.quem === 'central' ? 'st-aviso' : 'st-neutro'">{{ QUEM[p.orientacao.quem] }}</span>
            {{ p.orientacao.texto }}
            <router-link v-if="p.orientacao.link" :to="p.orientacao.link">Abrir</router-link></div>
          <ul v-if="p.pendentes?.length" class="pend">
            <li v-for="(x, i) in p.pendentes" :key="i">
              <span class="ct-chip st" :class="x.quem === 'central' ? 'st-aviso' : 'st-neutro'">{{ x.quem === 'central' ? 'Central' : 'Origem' }}</span>
              {{ x.mensagem }}<small v-if="x.como_resolver"> — {{ x.como_resolver }}</small>
              <router-link v-if="x.link" :to="x.link"> Abrir</router-link>
            </li>
          </ul>
          <div class="ct-actions mt-2">
            <button v-if="p.pode_reprocessar" class="ct-btn sm ct-btn--primary" :disabled="ocupado === p.id" @click="reprocessar(p)">
              {{ ocupado === p.id ? 'Reprocessando…' : 'Reprocessar' }}</button>
            <button class="ct-btn sm" @click="resolver(p)">Marcar como resolvido</button>
          </div>
        </div>

        <h4 v-if="painel.atencao.length" class="sec warn">Gravados, mas precisam de conferência</h4>
        <div v-for="p in painel.atencao" :key="p.id" class="item warn">
          <div class="cab"><span class="mono">{{ p.acao }}</span> · <b class="mono">{{ p.referencia }}</b>
            <small> · {{ dataHoraBR(p.quando) }}</small></div>
          <ul><li v-for="(a, i) in p.itens" :key="i">{{ a }}</li></ul>
          <div class="ct-actions mt-2">
            <router-link class="ct-btn sm" to="/administracao/revisao">Revisão para produção</router-link>
            <router-link class="ct-btn sm" to="/cadastros/programacoes">Programações</router-link>
            <button class="ct-btn sm" @click="resolver(p)">Conferido</button>
          </div>
        </div>

        <details v-if="painel.correcoes_recentes.length" class="mt-3">
          <summary>Correções automáticas feitas ({{ painel.correcoes_recentes.length }})</summary>
          <div v-for="p in painel.correcoes_recentes" :key="p.id" class="item info">
            <div class="cab"><span class="mono">{{ p.acao }}</span> · <b class="mono">{{ p.referencia }}</b>
              <small> · {{ dataHoraBR(p.quando) }}</small></div>
            <ul><li v-for="(c, i) in p.correcoes" :key="i">{{ c }}</li></ul>
          </div>
        </details>
      </template>
    </CtCard>

    <CtCard id="painel-notas" titulo="Painel de Notas Fiscais" icone="fila"
            sub="Notas de cada empresa no painel Lucros, Pro-labore e Notas Fiscais, comparadas com o cadastro da Central. A revisão é diária: empresa que entra ou sai do painel aparece aqui e no quadro de Alertas. Calendário do escritório: NFS-e no dia 19, NF-e no dia 20.">
      <template #acoes>
        <select v-model="pnFiltro" class="ct-input sm mr-2" style="width:auto">
          <option value="pendentes">Novidades e pendências</option><option value="novidades">Só novidades</option><option value="painel">Falta no painel</option><option value="todas">Todas as notas</option>
        </select>
        <button class="ct-btn sm" @click="carregarPainelNotas()"><Icon nome="busca" />Atualizar</button>
      </template>
      <p v-if="!pn?.notas?.length" class="text-sm" style="color:var(--ct-muted)">A revisão diária ainda não trouxe o painel.</p>
      <template v-else>
        <div class="kpis">
          <div><b>{{ pnResumo.ativas }}</b><span>notas ativas no painel</span></div>
          <div :class="pnResumo.novidades ? 'warn' : ''"><b>{{ pnResumo.novidades }}</b><span>entradas ou saídas a revisar</span></div>
          <div :class="pnResumo.pendentes ? 'warn' : 'ok'"><b>{{ pnResumo.pendentes }}</b><span>empresas com cadastro a ajustar na Central</span></div>
          <div :class="pnResumo.noPainel ? 'warn' : 'ok'"><b>{{ pnResumo.noPainel }}</b><span>notas sem CNPJ do tomador ou valor no painel</span></div>
          <div :class="pnResumo.semCert ? 'warn' : 'ok'"><b>{{ pnResumo.semCert }}</b><span>sem certificado A1</span></div>
        </div>
        <small style="color:var(--ct-muted)">Última revisão do painel: {{ pn.ultima_revisao ? dataHoraBR(pn.ultima_revisao) : '—' }}</small>
        <div class="ct-table-wrap mt-2"><table class="ct-table">
          <thead><tr><th>Empresa</th><th>Nota</th><th>Tomador</th><th class="n">Valor mensal</th><th>Situação</th><th>O que falta</th><th></th></tr></thead>
          <tbody>
            <tr v-for="n in pnLinhas" :key="n.id">
              <td><button type="button" class="link-empresa" title="Ver e corrigir o que falta nesta nota" @click="abrirCorrecao(n)">{{ n.razao || cnpjF(n.cnpj_emissor) }}</button><br><small class="mono">{{ cnpjF(n.cnpj_emissor) }}</small><small v-if="n.grupo"> · {{ n.grupo }}</small></td>
              <td>{{ n.tipo_nome }}<br><small v-if="n.dia_programacao">dia {{ n.dia_programacao }}</small></td>
              <td>{{ n.tomador || '—' }}<br><small v-if="n.tomador_cnpj" class="mono">{{ cnpjF(n.tomador_cnpj) }}</small></td>
              <td class="n">{{ moeda(n.valor) }}</td>
              <td><span v-if="n.novidade" class="ct-chip st st-aviso">{{ n.novidade === 'nova' ? 'Nova no painel' : 'Saiu do painel' }}</span>
                <span v-else class="ct-chip st" :class="n.situacao !== 'ativa' ? 'st-neutro' : (n.pendencias.length || n.falta_no_painel?.length) ? 'st-aviso' : 'st-ok'">{{ n.situacao === 'ativa' && !n.pendencias.length && !n.falta_no_painel?.length ? 'Pronta' : SIT[n.situacao] }}</span></td>
              <td><ul v-if="n.pendencias.length" class="pend"><li v-for="(p, i) in n.pendencias" :key="i">Central: {{ p }}</li></ul>
                <ul v-if="n.falta_no_painel?.length" class="pend"><li>No painel: falta {{ n.falta_no_painel.join(' e ') }}</li></ul>
                <form v-if="n.falta_no_painel?.includes('CNPJ do tomador')" class="incluir-cnpj" @submit.prevent="incluirCnpj(n)">
                  <input v-model="cnpjLinha[n.id]" class="ct-input sm mono" placeholder="CNPJ do tomador" inputmode="numeric"
                         :aria-label="`CNPJ do tomador de ${n.razao || n.cnpj_emissor}`" />
                  <button class="ct-btn sm" type="submit" :disabled="!cnpjLinha[n.id]?.trim() || salvandoLinha === n.id">
                    {{ salvandoLinha === n.id ? 'Incluindo…' : 'Incluir CNPJ' }}</button>
                </form>
                <small v-if="n.correcao" class="corrigida">Corrigido na Central<span v-if="n.correcao.por"> por {{ n.correcao.por }}</span>; volta ao painel na revisão diária</small>
                <span v-if="!n.pendencias.length && !n.falta_no_painel?.length">—</span></td>
              <td><button v-if="n.novidade" class="ct-btn sm" title="Tira o aviso do quadro de Alertas" @click="revisarNota(n)">Revisado</button>
                <button v-else-if="n.situacao === 'ativa' && (n.pendencias.length || n.falta_no_painel?.length)" class="ct-btn sm" @click="abrirCorrecao(n)">Corrigir</button></td>
            </tr>
            <tr v-if="!pnLinhas.length"><td colspan="7" class="vazio">Nada pendente: todas as notas do painel estão prontas na Central.</td></tr>
          </tbody></table></div>
      </template>
    </CtCard>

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
                <div v-for="(c, i) in x.resultado?.correcoes || []" :key="'c' + i" style="color:var(--ct-info, #2563eb)"><small>corrigido: {{ c }}</small></div>
                <div v-if="x.resolvido_em"><small style="color:var(--ct-muted)">resolvido em {{ dataHoraBR(x.resolvido_em) }}</small></div>
                <div v-for="(a, i) in x.resultado?.avisos || []" :key="i" style="color:var(--ct-warn)"><small>{{ a }}</small></div>
              </td>
            </tr>
            <tr v-if="!registro.length"><td colspan="5" class="vazio">Nenhum comando recebido.</td></tr>
          </tbody>
        </table>
      </div>
    </CtCard>
  </section>

  <Modal v-if="cor.n" :titulo="cor.n.razao || cnpjF(cor.n.cnpj_emissor)" largo @fechar="cor.n = null">
    <p class="text-sm" style="color:var(--ct-muted);margin-top:-8px">
      {{ cnpjF(cor.n.cnpj_emissor) }}<span v-if="cor.n.grupo"> · {{ cor.n.grupo }}</span> · {{ cor.n.tipo_nome }}
      <span v-if="cor.n.dia_programacao"> · dia {{ cor.n.dia_programacao }}</span></p>
    <p class="text-sm mt-2"><b>Tomador no painel:</b> {{ cor.n.tomador || '—' }}</p>

    <template v-if="cor.n.situacao === 'ativa'">
      <h4 class="sec mt-4">Dados da nota</h4>
      <p class="text-sm" style="color:var(--ct-muted)">O que você salvar aqui vale na Central na hora e é gravado no painel
        Emissão de Notas Fiscais na próxima revisão diária. Se o painel for alterado depois com outro dado, vale o do painel.</p>
      <div class="grid-cor mt-2">
        <label class="ct-field"><span>CNPJ (ou CPF) do tomador</span>
          <input v-model="cor.tomador" class="ct-input mono" placeholder="00.000.000/0000-00" inputmode="numeric" /></label>
        <label class="ct-field"><span>Valor mensal (R$)</span>
          <input v-model="cor.valor" class="ct-input" placeholder="0,00" inputmode="decimal" /></label>
      </div>
      <small v-if="cor.n.correcao" class="corrigida">Já corrigido na Central<span v-if="cor.n.correcao.por"> por {{ cor.n.correcao.por }}</span><span v-if="cor.n.correcao.em"> em {{ dataHoraBR(cor.n.correcao.em) }}</span>; aguardando ir para o painel.</small>
      <div class="ct-actions mt-3">
        <button class="ct-btn ct-btn--primary" :disabled="cor.salvando" @click="salvarCorrecao">{{ cor.salvando ? 'Salvando…' : 'Salvar correção' }}</button>
      </div>

      <h4 class="sec mt-4">O que falta na Central</h4>
      <ul v-if="cor.n.pendencias.length" class="acoes-pend">
        <li v-for="(p, i) in cor.n.pendencias" :key="i"><span>{{ p }}</span>
          <template v-if="acaoPend(p, cor.n)">
            <button v-if="acaoPend(p, cor.n)!.tomador" class="ct-btn sm" :disabled="cor.salvando" @click="cadastrarTomador">{{ acaoPend(p, cor.n)!.rotulo }}</button>
            <router-link v-else class="ct-btn sm" :to="acaoPend(p, cor.n)!.to!">{{ acaoPend(p, cor.n)!.rotulo }}</router-link>
          </template></li>
      </ul>
      <p v-else class="text-sm">Nada: o cadastro da Central está completo para esta nota.</p>
    </template>
    <Aviso v-else tipo="info" class="mt-3">Esta nota está {{ SIT[cor.n.situacao]?.toLowerCase() }}: não há o que corrigir.</Aviso>

    <Aviso v-if="cor.resultado" :tipo="cor.resultado.includes('não cadastrado') ? 'warn' : 'info'" class="mt-3">{{ cor.resultado }}</Aviso>
    <Aviso v-if="cor.erro" tipo="alert" class="mt-3">{{ cor.erro }}</Aviso>
    <div class="ct-actions mt-4"><button class="ct-btn" @click="cor.n = null">Fechar</button></div>
  </Modal>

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
.banner { display: grid; gap: 2px; padding: 12px 14px; border-radius: 10px; border: 1px solid; margin-bottom: 12px }
.banner b { font-size: 16px }
.banner small { color: var(--ct-muted) }
.banner.ok { background: #ecfdf3; border-color: #a7e3bf; color: #11663a }
.banner.warn { background: #fff8e6; border-color: #f3d58a; color: #8a5a00 }
.banner.bad { background: #fdecec; border-color: #f1b0b0; color: #9b1c1c }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px; margin-bottom: 8px }
.kpis div { border: 1px solid var(--ct-line, #e2e8e4); border-radius: 10px; padding: 10px; display: grid }
.kpis b { font-size: 22px }
.kpis span { color: var(--ct-muted); font-size: 13px }
.kpis .ok b { color: #11663a } .kpis .bad b { color: #9b1c1c } .kpis .warn b { color: #8a5a00 } .kpis .info b { color: #2563eb }
.sec { margin: 16px 0 8px; font-size: 14px }
.sec.bad { color: #9b1c1c } .sec.warn { color: #8a5a00 }
.item { border: 1px solid var(--ct-line, #e2e8e4); border-left-width: 4px; border-radius: 8px; padding: 10px 12px; margin-bottom: 8px; font-size: 14px }
.item.bad { border-left-color: #d14343 } .item.warn { border-left-color: #e0a800 } .item.info { border-left-color: #2563eb }
.item ul { margin: 6px 0 0; padding-left: 18px }
.item .erro { color: #9b1c1c; margin-top: 4px }
.item .oq { margin-top: 6px }
.cab small { color: var(--ct-muted) }
.pend { margin: 8px 0 0; padding-left: 0; list-style: none; display: grid; gap: 4px }
.pend small { color: var(--ct-muted) }
.link-empresa { background: none; border: 0; padding: 0; font: inherit; font-weight: 700; color: inherit; text-align: left;
  cursor: pointer; text-decoration: underline; text-decoration-color: var(--ct-line, #5a6b62); text-underline-offset: 3px }
.link-empresa:hover, .link-empresa:focus-visible { color: var(--ct-accent, #4ade80); text-decoration-color: currentColor }
.corrigida { display: block; margin-top: 6px; color: var(--ct-ok, #4ade80) }
.incluir-cnpj { display: flex; gap: 6px; margin-top: 6px; flex-wrap: wrap }
.incluir-cnpj input { width: 170px }
.grid-cor { display: grid; grid-template-columns: 1fr 1fr; gap: 12px }
@media (max-width: 640px) { .grid-cor { grid-template-columns: 1fr } }
.acoes-pend { list-style: none; padding: 0; margin: 8px 0 0; display: grid; gap: 8px }
.acoes-pend li { display: flex; align-items: center; justify-content: space-between; gap: 12px; font-size: 14px;
  border: 1px solid var(--ct-line, #e2e8e4); border-radius: 10px; padding: 8px 12px }
</style>

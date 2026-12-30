<script setup lang="ts">
// NFS-e › Pedidos recebidos: o que chegou pelo link /pedir-nota. Conferir, autorizar (cria e aprova a nota) ou devolver.
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, qs } from '../api'
import CtCard from '../components/CtCard.vue'
import Icon from '../components/Icon.vue'
import Modal from '../components/Modal.vue'
import NotasSubnav from '../components/NotasSubnav.vue'
import { AMBIENTE, brl, competenciaBR, dataHoraBR, documentoBR, paraDecimal } from '../format'
import { SITUACAO_PEDIDO, mensagemDoLink } from '../pedidos'
import { avisar, falha, pode } from '../store'

const route = useRoute(), router = useRouter()
const GRUPOS = [{ id: 'recebido', rotulo: 'Aguardando' }, { id: 'credenciar', rotulo: 'Empresas a liberar' }, { id: 'autorizado', rotulo: 'Autorizados' }, { id: 'devolvido', rotulo: 'Devolvidos' }]
const status = ref('recebido'), itens = ref<any[]>([])
const fila = reactive<Record<string, number>>({ recebido: 0, credenciar: 0 })
async function carregar() {
  const s = status.value
  try {
    const r = await api.get('/api/pedidos' + qs({ status: s }))
    if (s === status.value) { itens.value = r.itens; Object.assign(fila, { recebido: r.abertos, credenciar: r.credenciar }) }
  } catch (e) { falha(e) }
}
watch(status, carregar, { immediate: true })
const auto = window.setInterval(() => { if (!det.value) carregar() }, 30000)
onBeforeUnmount(() => clearInterval(auto))

// ------------------------------------------------------------------ conferir
const det = ref<any>(null), servicos = ref<any[]>([]), ocupado = ref(false), erro = ref('')
const f = reactive({ service_profile_id: '', valor: '', competencia: '', descricao: '', confirmar_repetida: false })
const dev = reactive({ aberto: false, motivo: '' })
async function abrir(p: any) {
  Object.assign(f, { service_profile_id: p.service_profile_id || '', valor: String(p.valor).replace('.', ','),
    competencia: p.competencia.slice(0, 7), descricao: p.descricao, confirmar_repetida: false })
  Object.assign(dev, { aberto: false, motivo: '' })
  erro.value = ''; servicos.value = []; det.value = p
  if (p.status !== 'recebido') return
  try {
    const ss = await api.get('/api/servicos' + qs({ issuer_id: p.issuer_id }))
    if (det.value?.id !== p.id) return
    servicos.value = ss.filter((s: any) => s.ativo)
    if (!servicos.value.some(s => s.id === f.service_profile_id)) f.service_profile_id = ''
  } catch (e) { falha(e) }
}
const servico = computed(() => servicos.value.find(s => s.id === f.service_profile_id))
const textoDaNota = computed(() => [servico.value?.descricao, f.descricao.trim()].filter(Boolean).join(' - '))
const valorFinal = computed(() => paraDecimal(f.valor))
// com valor ou mês corrigido o aviso pode mudar: o servidor confere de novo e responde o que achou
const repetida = computed(() => /^Já existe nota|também está aberto/m.test((det.value?.avisos || []).join('\n')) || /confirmação para emitir/.test(erro.value))

// aviso "Abrir o pedido" (qualquer tela): /emissoes/pedidos?abrir=<pedido>
watch(() => route.query.abrir, async id => {
  if (typeof id !== 'string' || !id) return
  let p: any
  for (const s of ['recebido', 'credenciar']) {
    status.value = s
    await carregar()
    if ((p = itens.value.find(i => i.id === id))) break
  }
  if (!p) status.value = 'recebido'
  p ? abrir(p) : avisar('Este pedido já foi autorizado ou devolvido.', 'info')
  router.replace({ query: { ...route.query, abrir: undefined } })
}, { immediate: true })

async function decidir(caminho: string, corpo: unknown, msg: string) {
  if (ocupado.value) return
  ocupado.value = true; erro.value = ''
  try { await api.post(`/api/pedidos/${det.value.id}/${caminho}`, corpo); avisar(msg); det.value = null; carregar() }
  catch (e) { erro.value = e instanceof Error ? e.message : String(e) } finally { ocupado.value = false }
}
function autorizar() {
  if (!f.service_profile_id) { erro.value = 'Escolha o serviço da nota.'; return }
  if (!valorFinal.value) { erro.value = 'Valor inválido. Use o formato 1.500,00.'; return }
  if (!f.competencia) { erro.value = 'Escolha a competência.'; return }
  decidir('autorizar', { ...f, valor: valorFinal.value, competencia: f.competencia + '-01' }, 'Autorizado. A nota está em emissão.')
}
// empresa que pediu a liberação: libera todos os pedidos dela que esperavam e abre este para conferir
async function liberar() {
  if (ocupado.value) return
  ocupado.value = true; erro.value = ''
  try {
    const r = await api.post(`/api/pedidos/${det.value.id}/liberar`)
    avisar(`Empresa liberada. ${r.liberados === 1 ? 'O pedido está pronto' : `${r.liberados} pedidos estão prontos`} para conferir.`)
    det.value = null; status.value = 'recebido'
    if (pode.admin()) carregarAcessos()
    abrir(r)
  } catch (e) { erro.value = e instanceof Error ? e.message : String(e) } finally { ocupado.value = false }
}
function devolver() {
  if (dev.motivo.trim().length < 5) { erro.value = 'Escreva o motivo.'; return }
  decidir('devolver', { motivo: dev.motivo }, det.value.status === 'credenciar' ? 'Pedido recusado.' : 'Pedido devolvido.')
}

// ------------------------------------------------------------------ link e empresas liberadas (administrador)
const origem = location.origin, link = origem + '/pedir-nota'
const acessos = ref<any[]>([]), busca = ref('')
async function carregarAcessos() { try { acessos.value = await api.get('/api/pedidos/acessos') } catch (e) { falha(e) } }
if (pode.admin()) carregarAcessos()
const visiveis = computed(() => {
  const t = busca.value.trim().toLowerCase(), n = t.replace(/\D/g, '')
  return acessos.value.filter(a => !t || a.emissor.toLowerCase().includes(t) || (n.length > 2 && a.cnpj.includes(n)))
})
async function mudarAcesso(a: any) {
  try {
    a.liberado = (await api.put(`/api/pedidos/acessos/${a.issuer_id}`, { liberado: !a.liberado })).liberado
    avisar(a.liberado ? 'Empresa liberada para pedir nota pelo link.' : 'Empresa bloqueada: os próximos pedidos dela vão esperar a sua liberação.')
  } catch (e) { falha(e) }
}
async function copiar(texto: string, msg: string) {
  try { await navigator.clipboard.writeText(texto); avisar(msg) } catch { avisar('Não foi possível copiar: selecione o texto na tela.', 'erro') }
}
</script>

<template>
  <NotasSubnav :pedidos="fila.recebido + fila.credenciar" />
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Pedidos recebidos" sub="Pedidos feitos pelo link. Nenhuma nota sai sem a sua autorização." icone="importar">
      <div class="sub-abas mb-4">
        <button v-for="g in GRUPOS" :key="g.id" class="sub-aba" :aria-selected="status === g.id" @click="status = g.id">{{ g.rotulo }}{{ fila[g.id] ? ` (${fila[g.id]})` : '' }}</button>
      </div>
      <div class="ct-table-wrap"><table class="ct-table">
        <thead><tr><th>Pedido</th><th>Quem emite</th><th>Para quem</th><th>Serviço</th><th class="n">Valor</th><th>Quem pediu</th><th>Situação</th><th></th></tr></thead>
        <tbody>
          <tr v-for="p in itens" :key="p.id">
            <td><b>{{ p.protocolo }}</b><br><small style="color:var(--ct-muted)">{{ dataHoraBR(p.enviado_em) }}</small></td>
            <td><b>{{ p.emissor }}</b></td>
            <td><b>{{ p.tomador }}</b><br><small class="mono" style="color:var(--ct-muted)">{{ documentoBR(p.tomador_documento) }}</small></td>
            <td>{{ p.servico_nome || 'Outro serviço' }}<br><small style="color:var(--ct-muted)">{{ competenciaBR(p.competencia) }}</small></td>
            <td class="n">{{ brl(p.valor) }}</td>
            <td>{{ p.solicitante }}<br><small style="color:var(--ct-muted);overflow-wrap:anywhere">{{ p.contato }}</small></td>
            <td><span class="ct-chip st" :class="SITUACAO_PEDIDO[p.situacao]?.classe">{{ SITUACAO_PEDIDO[p.situacao]?.rotulo }}</span>
              <div v-if="p.avisos.length" class="text-xs mt-1" style="color:var(--ct-warn);max-width:240px">{{ p.avisos[0] }}</div></td>
            <td class="acoes"><button class="ct-btn sm" @click="abrir(p)"><Icon nome="olho" />{{ p.status === 'recebido' ? 'Conferir' : p.status === 'credenciar' ? 'Analisar' : 'Abrir' }}</button></td>
          </tr>
          <tr v-if="!itens.length"><td colspan="8" class="vazio">Nenhum pedido aqui.</td></tr>
        </tbody>
      </table></div>
    </CtCard>

    <CtCard v-if="pode.admin()" titulo="Link para pedir nota" sub="O link é o mesmo para todas as empresas. Quem pede entra só com o CNPJ." icone="cadeado">
      <div class="flex flex-wrap items-center gap-3 mb-4"><b class="mono" style="overflow-wrap:anywhere">{{ link }}</b>
        <button class="ct-btn sm" @click="copiar(link, 'Link copiado.')">Copiar link</button>
        <button class="ct-btn sm" @click="copiar(mensagemDoLink(origem), 'Mensagem copiada, com o link.')">Copiar mensagem</button></div>
      <div class="ct-field mb-4"><label for="busca-acesso">Buscar empresa</label>
        <div class="ct-search"><input id="busca-acesso" v-model="busca" class="ct-input" placeholder="Nome ou CNPJ"><Icon nome="busca" /></div></div>
      <div class="ct-table-wrap" style="max-height:420px;overflow-y:auto"><table class="ct-table">
        <thead><tr><th>Empresa</th><th>Pedidos pelo link</th><th>Último pedido</th><th></th></tr></thead>
        <tbody>
          <tr v-for="a in visiveis" :key="a.issuer_id">
            <td><b>{{ a.emissor }}</b><br><small class="mono" style="color:var(--ct-muted)">{{ documentoBR(a.cnpj) }}</small></td>
            <td><span class="ct-chip st" :class="a.liberado ? 'st-ok' : 'st-neutro'">{{ a.liberado ? 'Liberado' : 'Bloqueado' }}</span></td>
            <td>{{ a.ultimo_pedido_em ? dataHoraBR(a.ultimo_pedido_em) : '—' }}</td>
            <td class="acoes"><button class="ct-btn sm" @click="mudarAcesso(a)">{{ a.liberado ? 'Bloquear' : 'Liberar' }}</button></td>
          </tr>
          <tr v-if="!visiveis.length"><td colspan="4" class="vazio">Nenhuma empresa encontrada.</td></tr>
        </tbody>
      </table></div>
    </CtCard>
  </section>

  <Modal v-if="det" :titulo="`Pedido ${det.protocolo}`" largo @fechar="det = null">
    <ul v-if="det.avisos.length" class="grid gap-2 mb-3"><li v-for="a in det.avisos" :key="a" class="ct-warn">{{ a }}</li></ul>
    <p><b>Quem emite:</b> {{ det.emissor }} ({{ documentoBR(det.emissor_cnpj) }}) <span v-if="det.ambiente && det.ambiente !== 'producao'" class="selo-amb" :class="det.ambiente">{{ AMBIENTE[det.ambiente] }}</span></p>
    <p class="mt-1"><b>Para quem:</b> {{ det.tomador }}<template v-if="det.tomador_documento"> ({{ documentoBR(det.tomador_documento) }})</template><template v-if="det.tomador_email"> · {{ det.tomador_email }}</template></p>
    <p class="mt-1"><b>Quem pediu:</b> {{ det.solicitante }} · {{ det.contato }} · {{ dataHoraBR(det.enviado_em) }}</p>
    <p v-if="['recebido', 'credenciar'].includes(det.status)" class="ajuda">O link não confirma quem está pedindo. Na dúvida, fale com a empresa antes de autorizar.</p>

    <template v-if="det.status === 'recebido'">
      <div class="ct-fields mt-4">
        <div class="ct-field span-2"><label for="c-servico">Serviço da nota</label>
          <select id="c-servico" v-model="f.service_profile_id" class="ct-select" :disabled="!pode.aprovar()"><option value="">Selecione…</option>
            <option v-for="s in servicos" :key="s.id" :value="s.id">{{ s.nome }}</option></select>
          <span v-if="!det.servico_nome" class="ajuda">Quem pediu marcou “Outro serviço”.</span></div>
        <div class="ct-field"><label for="c-valor">Valor (R$)</label><input id="c-valor" v-model="f.valor" class="ct-input num" inputmode="decimal" :disabled="!pode.aprovar()"></div>
        <div class="ct-field"><label for="c-comp">Competência</label><input id="c-comp" v-model="f.competencia" class="ct-input" type="month" :disabled="!pode.aprovar()"></div>
        <div class="ct-field span-2"><label for="c-desc">Complemento da descrição</label><textarea id="c-desc" v-model="f.descricao" class="ct-input" rows="2" maxlength="1000" :disabled="!pode.aprovar()"></textarea></div>
      </div>
      <div v-if="servico" class="ct-info"><Icon nome="info" /><div><b>Vai sair na nota:</b> {{ textoDaNota }}<br>
        <small>ISS retido: {{ servico.iss_retido ? 'sim' : 'não' }}{{ servico.codigo_trib_nacional ? ` · código ${servico.codigo_trib_nacional}` : '' }}{{ servico.aliquota_iss ? ` · alíquota ${Number(servico.aliquota_iss).toLocaleString('pt-BR')}%` : '' }}</small></div></div>
      <label v-if="repetida && pode.aprovar()" class="ct-check mt-2"><input v-model="f.confirmar_repetida" type="checkbox"> Conferi e quero emitir mesmo com outra nota ou pedido igual</label>
    </template>
    <template v-else>
      <p class="mt-1"><b>Serviço:</b> {{ det.servico_nome || 'Outro serviço' }} · {{ competenciaBR(det.competencia) }} · {{ brl(det.valor) }}</p>
      <p class="mt-1"><b>Descrição pedida:</b> {{ det.descricao }}</p>
      <p v-if="det.motivo_devolucao" class="mt-1"><b>Motivo da devolução:</b> {{ det.motivo_devolucao }}</p>
      <div v-if="det.job_id" class="ct-actions mt-4"><router-link class="ct-btn sm" :to="{ path: '/emissoes', query: { status: '', abrir: det.job_id } }">Abrir a nota{{ det.numero_nfse ? ` nº ${det.numero_nfse}` : '' }}</router-link></div>
    </template>

    <p v-if="det.status === 'credenciar' && !pode.admin()" class="ct-info mt-3">Só o administrador libera ou recusa uma empresa.</p>
    <div v-if="dev.aberto" class="ct-field mt-3"><label for="c-motivo">{{ det.status === 'credenciar' ? 'Motivo da recusa' : 'Motivo da devolução' }}</label>
      <textarea id="c-motivo" v-model="dev.motivo" class="ct-input" rows="2" maxlength="500"></textarea>
      <span class="ajuda">Quem pediu vê este texto na página do link, no aparelho em que fez o pedido. A Central não manda mensagem.</span></div>
    <div aria-live="polite"><div v-if="erro" class="ct-alert mt-3">{{ erro }}</div></div>
    <div v-if="(det.status === 'recebido' && pode.editar()) || (det.status === 'credenciar' && pode.admin())" class="ct-actions mt-4">
      <template v-if="!dev.aberto && det.status === 'credenciar'">
        <button v-if="det.pode_liberar" class="ct-btn ct-btn--primary" :disabled="ocupado" @click="liberar"><Icon nome="check" />{{ ocupado ? 'Liberando…' : 'Liberar empresa' }}</button>
        <router-link v-else-if="det.pode_cadastrar" class="ct-btn ct-btn--primary" :to="{ path: '/cadastros/emissores', query: { novo: det.emissor_cnpj } }">Cadastrar empresa</router-link>
        <router-link v-else-if="det.issuer_id" class="ct-btn" to="/cadastros/emissores">Abrir emissores</router-link>
        <button class="ct-btn" :disabled="ocupado" @click="dev.aberto = true; erro = ''">Recusar</button>
      </template>
      <template v-else-if="!dev.aberto">
        <button v-if="pode.aprovar()" class="ct-btn ct-btn--primary" :disabled="ocupado || (repetida && !f.confirmar_repetida)" @click="autorizar"><Icon nome="check" />{{ ocupado ? 'Autorizando…' : `Autorizar emissão${valorFinal ? ` de ${brl(valorFinal)}` : ''}` }}</button>
        <button class="ct-btn" :disabled="ocupado" @click="dev.aberto = true; erro = ''">Devolver</button>
      </template>
      <template v-else>
        <button class="ct-btn perigo" :disabled="ocupado" @click="devolver">{{ det.status === 'credenciar' ? 'Recusar pedido' : 'Devolver pedido' }}</button>
        <button class="ct-btn" @click="dev.aberto = false; erro = ''">Voltar</button>
      </template>
    </div>
  </Modal>
</template>

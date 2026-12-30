<script setup lang="ts">
// Página pública do link /pedir-nota: a pessoa se identifica com CNPJ + código e pede a nota. Nada é emitido por aqui.
import { nextTick, reactive, ref, watch } from 'vue'
import { api, ApiError } from '../api'
import CtCard from '../components/CtCard.vue'
import Icon from '../components/Icon.vue'
import { cnpjOuCpfCompleto, somenteCnpj } from '../cnpj'
import { brl, competenciaBR, dataHoraBR, paraDecimal } from '../format'
import { SITUACAO_PEDIDO, errosDoPedido, mesesDoServico } from '../pedidos'

const OUTRO = 'outro'
const acesso = reactive({ cnpj: '', codigo: '' })
const empresa = ref<any>(null)
const ocupado = ref(false), erro = ref('')
const meses = mesesDoServico(new Date())
const vazio = () => ({ sem_tomador: false, documento: '', nome_cliente: '', pede_nome: false, email_cliente: '', servico: '',
  competencia: meses[0], valor: '', descricao: '' })
const f = reactive({ ...vazio(), solicitante: '', contato: '' })
const erros = ref<Record<string, string>>({})
const cliente = ref(''), buscando = ref(false)
const enviado = ref<number | null>(null)
let chave = novaChave()

function novaChave(): string {
  const b = crypto.getRandomValues(new Uint8Array(16))
  b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128
  const h = [...b].map(x => x.toString(16).padStart(2, '0')).join('')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`
}
const texto = (e: unknown) => (e instanceof ApiError ? e.message.replace(/(?:[\w.]+: )?Value error, /g, '') : 'Sem conexão. Tente de novo.')

async function entrar() {
  if (ocupado.value) return
  erro.value = ''
  if (somenteCnpj(acesso.cnpj).length !== 14 || !acesso.codigo.trim()) { erro.value = 'Informe o CNPJ completo e o código da empresa.'; return }
  ocupado.value = true
  try { empresa.value = await api.post('/api/publico/pedidos/empresa', acesso) }
  catch (e) { erro.value = texto(e) } finally { ocupado.value = false }
}
function trocarEmpresa() {
  Object.assign(f, vazio()); Object.assign(acesso, { cnpj: '', codigo: '' })
  empresa.value = null; enviado.value = null; erros.value = {}; erro.value = ''; cliente.value = ''; chave = novaChave()
}

// nome do cliente assim que o CNPJ/CPF fica completo; sem resultado, a pessoa digita
let vez = 0
watch(() => somenteCnpj(f.documento), async doc => {
  const n = ++vez
  cliente.value = ''; f.pede_nome = false; buscando.value = false
  if (!cnpjOuCpfCompleto(doc)) return
  buscando.value = true
  try {
    const r = await api.post('/api/publico/pedidos/tomador', { ...acesso, documento: doc })
    if (n !== vez) return
    cliente.value = [r.razao_social, [r.municipio_nome, r.uf].filter(Boolean).join('/')].filter(Boolean).join(' · ')
    f.pede_nome = !r.razao_social
  } catch (e) { if (n === vez) erros.value = { ...erros.value, documento: texto(e) } } finally { if (n === vez) buscando.value = false }
})
// o erro do campo some quando a pessoa corrige
for (const k of ['documento', 'nome_cliente', 'email_cliente', 'servico', 'competencia', 'valor', 'descricao', 'solicitante', 'contato'] as const)
  watch(() => f[k], () => { if (erros.value[k]) { const { [k]: _, ...resto } = erros.value; erros.value = resto } })

async function enviar() {
  if (ocupado.value || buscando.value) return
  erro.value = ''
  erros.value = errosDoPedido(f)
  const primeiro = Object.keys(erros.value)[0]
  if (primeiro) { await nextTick(); document.getElementById('p-' + primeiro)?.focus(); return }
  ocupado.value = true
  try {
    const r = await api.post('/api/publico/pedidos', { ...acesso, chave_envio: chave, sem_tomador: f.sem_tomador,
      documento: f.sem_tomador ? null : f.documento, nome_cliente: f.pede_nome ? f.nome_cliente : null,
      email_cliente: f.sem_tomador ? null : f.email_cliente || null, service_profile_id: f.servico === OUTRO ? null : f.servico,
      competencia: f.competencia + '-01', valor: paraDecimal(f.valor), descricao: f.descricao,
      solicitante: f.solicitante, contato: f.contato })
    enviado.value = r.protocolo
    chave = novaChave()
    Object.assign(f, vazio())
    window.scrollTo({ top: 0 })
    empresa.value = await api.post('/api/publico/pedidos/empresa', acesso).catch(() => empresa.value)
  } catch (e) { erro.value = texto(e) } finally { ocupado.value = false }
}
</script>

<template>
  <section class="ct-grid pedir">
    <CtCard v-if="!empresa" titulo="Pedir nota fiscal" sub="Entre com o CNPJ da empresa que vai emitir a nota e o código que a CT Price passou." icone="emissao">
      <form novalidate @submit.prevent="entrar">
        <div class="ct-fields">
          <div class="ct-field"><label for="p-cnpj">CNPJ da empresa</label>
            <input id="p-cnpj" v-model="acesso.cnpj" class="ct-input" autocomplete="off" maxlength="18" placeholder="00.000.000/0000-00"></div>
          <div class="ct-field"><label for="p-codigo">Código da empresa</label>
            <input id="p-codigo" v-model="acesso.codigo" class="ct-input" autocomplete="off" autocapitalize="characters" spellcheck="false" maxlength="12" placeholder="XXXX-XXXX"></div>
        </div>
        <div aria-live="polite"><div v-if="erro" class="ct-alert mb-4">{{ erro }}</div></div>
        <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="ocupado">{{ ocupado ? 'Entrando…' : 'Continuar' }}</button></div>
      </form>
      <p class="mt-4 text-sm" style="color:var(--ct-muted)">Não tem o código? Peça à CT Price.</p>
    </CtCard>

    <template v-else>
      <CtCard titulo="Pedir nota fiscal" sub="A nota só é emitida depois da conferência da CT Price." icone="emissao">
        <div class="empresa"><div class="grid"><small>Quem emite</small><b>{{ empresa.empresa }}</b>
          <span v-if="empresa.municipio">{{ empresa.municipio }}/{{ empresa.uf }}</span></div>
          <button class="ct-btn sm" type="button" @click="trocarEmpresa">Trocar empresa</button></div>

        <div v-if="enviado" class="recebido" role="status">
          <Icon nome="check" />
          <div><b>Pedido {{ enviado }} enviado.</b><p>Acompanhe a situação em Últimos pedidos, nesta página.</p></div>
        </div>
        <div v-if="enviado" class="ct-actions mt-4"><button class="ct-btn ct-btn--primary" type="button" @click="enviado = null">Fazer outro pedido</button></div>

        <form v-else novalidate @submit.prevent="enviar">
          <h3>Para quem é a nota</h3>
          <label class="ct-check"><input v-model="f.sem_tomador" type="checkbox"> O cliente não quer se identificar</label>
          <div v-if="!f.sem_tomador" class="ct-fields">
            <div class="ct-field"><label for="p-documento">CNPJ ou CPF do cliente</label>
              <input id="p-documento" v-model="f.documento" class="ct-input" autocomplete="off" maxlength="18" :aria-invalid="!!erros.documento" aria-describedby="a-documento">
              <span id="a-documento" aria-live="polite"><span v-if="erros.documento" class="erro-campo">{{ erros.documento }}</span>
                <span v-else-if="buscando" class="ajuda">Buscando o nome…</span><span v-else-if="cliente" class="achado">{{ cliente }}</span>
                <span v-else-if="f.pede_nome" class="ajuda">Digite também o nome do cliente.</span></span></div>
            <div v-if="f.pede_nome" class="ct-field"><label for="p-nome_cliente">Nome do cliente</label>
              <input id="p-nome_cliente" v-model="f.nome_cliente" class="ct-input" autocomplete="off" maxlength="200" :aria-invalid="!!erros.nome_cliente">
              <span v-if="erros.nome_cliente" class="erro-campo">{{ erros.nome_cliente }}</span></div>
            <div class="ct-field"><label for="p-email_cliente">E-mail do cliente (opcional)</label>
              <input id="p-email_cliente" v-model="f.email_cliente" class="ct-input" type="email" autocomplete="off" maxlength="254" :aria-invalid="!!erros.email_cliente">
              <span v-if="erros.email_cliente" class="erro-campo">{{ erros.email_cliente }}</span></div>
          </div>

          <h3>Dados da nota</h3>
          <div class="ct-fields">
            <div class="ct-field"><label for="p-servico">Serviço</label>
              <select id="p-servico" v-model="f.servico" class="ct-select" :aria-invalid="!!erros.servico"><option value="">Selecione…</option>
                <option v-for="s in empresa.servicos" :key="s.id" :value="s.id">{{ s.nome }}</option>
                <option :value="OUTRO">Outro serviço</option></select>
              <span v-if="erros.servico" class="erro-campo">{{ erros.servico }}</span></div>
            <div class="ct-field"><label for="p-competencia">Mês do serviço</label>
              <select id="p-competencia" v-model="f.competencia" class="ct-select"><option v-for="m in meses" :key="m" :value="m">{{ competenciaBR(m) }}</option></select>
              <span v-if="erros.competencia" class="erro-campo">{{ erros.competencia }}</span></div>
            <div class="ct-field"><label for="p-valor">Valor total (R$)</label>
              <input id="p-valor" v-model="f.valor" class="ct-input num" inputmode="decimal" autocomplete="off" placeholder="0,00" :aria-invalid="!!erros.valor">
              <span v-if="erros.valor" class="erro-campo">{{ erros.valor }}</span></div>
            <div class="ct-field span-2"><label for="p-descricao">O que foi feito</label>
              <textarea id="p-descricao" v-model="f.descricao" class="ct-input" rows="3" maxlength="1000" :aria-invalid="!!erros.descricao"></textarea>
              <span v-if="erros.descricao" class="erro-campo">{{ erros.descricao }}</span>
              <span v-else class="ajuda">Esse texto entra na descrição da nota.</span></div>
          </div>

          <h3>Seu contato</h3>
          <div class="ct-fields">
            <div class="ct-field"><label for="p-solicitante">Seu nome</label>
              <input id="p-solicitante" v-model="f.solicitante" class="ct-input" autocomplete="name" maxlength="120" :aria-invalid="!!erros.solicitante">
              <span v-if="erros.solicitante" class="erro-campo">{{ erros.solicitante }}</span></div>
            <div class="ct-field"><label for="p-contato">WhatsApp ou e-mail</label>
              <input id="p-contato" v-model="f.contato" class="ct-input" maxlength="160" :aria-invalid="!!erros.contato">
              <span v-if="erros.contato" class="erro-campo">{{ erros.contato }}</span></div>
          </div>
          <div aria-live="polite"><div v-if="erro" class="ct-alert mb-4">{{ erro }}</div></div>
          <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="ocupado">{{ ocupado ? 'Enviando…' : 'Enviar pedido' }}</button></div>
        </form>
      </CtCard>

      <CtCard titulo="Últimos pedidos" sub="Os 10 pedidos mais recentes desta empresa." icone="fila">
        <p v-if="!empresa.pedidos.length" class="vazio">Nenhum pedido ainda.</p>
        <ul v-else class="pedidos">
          <li v-for="p in empresa.pedidos" :key="p.protocolo">
            <div class="linha"><b>{{ p.cliente || 'Cliente não identificado' }}</b><b class="valor">{{ brl(p.valor) }}</b></div>
            <div class="linha"><small>Pedido {{ p.protocolo }} · {{ dataHoraBR(p.enviado_em) }} · serviço de {{ competenciaBR(p.competencia) }}</small>
              <span class="ct-chip st" :class="SITUACAO_PEDIDO[p.situacao]?.classe">{{ SITUACAO_PEDIDO[p.situacao]?.rotulo || p.situacao }}</span></div>
            <p v-if="p.situacao === 'devolvido' && p.motivo">Motivo: {{ p.motivo }}</p>
            <a v-if="p.link" class="ct-btn sm" :href="p.link" target="_blank" rel="noopener"><Icon nome="olho" />Ver nota nº {{ p.numero }}</a>
          </li>
        </ul>
      </CtCard>
    </template>
  </section>
</template>

<style scoped>
.pedir { grid-template-columns: minmax(0, 1fr); max-width: 860px; margin-inline: auto; width: 100% }
h3 { font-weight: 800; color: var(--ct-green-900); margin: 18px 0 6px }
.empresa { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; background: var(--ct-mint); border-radius: 10px; padding: 12px 16px }
.empresa small, .empresa span, .pedidos small { color: var(--ct-muted) }
.achado { display: block; font-size: 13.5px; font-weight: 600; color: var(--ct-ok); margin-top: 4px }
[aria-invalid="true"] { border-color: var(--ct-bad) }
.recebido { display: flex; gap: 12px; align-items: flex-start; margin-top: 16px; padding: 16px; border: 1px solid var(--ct-ok); border-radius: 10px }
.recebido svg { width: 26px; height: 26px; flex: none; color: var(--ct-ok) }
.pedidos { display: grid }
.pedidos li { display: grid; gap: 6px; padding: 14px 0; border-top: 1px solid var(--ct-line); justify-items: start }
.pedidos li:first-child { border-top: 0; padding-top: 0 }
.pedidos p { font-size: 14px }
.linha { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 4px 12px; width: 100% }
.valor { font-variant-numeric: tabular-nums }
</style>

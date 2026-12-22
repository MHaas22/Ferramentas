<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, qs } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import { useEmissores } from '../../comum'
import { AMBIENTE, MEIOS_PAG, brl, lerNumero, paraDecimal, paraNumero } from '../../format'
import { avisar, falha } from '../../store'

const router = useRouter()
const { emissores } = useEmissores()
const f = reactive<any>({ issuer_id: '', modelo: '55', customer_id: '', operacao: 'venda', natureza_operacao: 'VENDA DE MERCADORIA',
  finalidade: '1', ind_final: '0', ind_pres: '1', info_adicional: '' })
const itens = ref<{ product_id: string; quantidade: string; valor_unitario: string; desconto: string }[]>([])
const pags = ref<{ meio: string; valor: string }[]>([{ meio: '01', valor: '' }])
const produtos = ref<any[]>([]), destinatarios = ref<any[]>([])
const res = ref<any>(null)
watch(emissores, v => { if (!f.issuer_id && v.length) f.issuer_id = v[0].id }, { immediate: true })
watch(() => f.issuer_id, async v => {
  if (!v) return
  try {
    const [p, d] = await Promise.all([api.get('/api/produtos' + qs({ issuer_id: v })), api.get('/api/tomadores' + qs({ issuer_id: v, limit: 1000 }))])
    produtos.value = p.filter((x: any) => x.ativo); destinatarios.value = d.itens
    itens.value = [{ product_id: '', quantidade: '1', valor_unitario: '', desconto: '' }]
  } catch (e) { falha(e) }
})
watch(() => f.modelo, m => { if (m === '65') { f.ind_final = '1'; f.finalidade = '1' } })
const emissor = computed(() => emissores.value.find(e => e.id === f.issuer_id))
const prod = (id: string) => produtos.value.find(p => p.id === id)
const subtotal = computed(() => itens.value.reduce((s, i) => {
  const q = Number(paraNumero(i.quantidade) || 0)
  const v = Number(i.valor_unitario ? paraNumero(i.valor_unitario) || 0 : prod(i.product_id)?.valor_unitario || 0)
  return s + q * v - Number(paraDecimal(i.desconto) || 0)
}, 0))

async function criar() {
  try {
    const corpo = {
      ...f, customer_id: f.customer_id || null, info_adicional: f.info_adicional || null,
      itens: itens.value.filter(i => i.product_id).map((i, n) => ({
        product_id: i.product_id, quantidade: lerNumero(i.quantidade, `Item ${n + 1}: quantidade`, 4),
        valor_unitario: lerNumero(i.valor_unitario, `Item ${n + 1}: valor unitário`),
        desconto: lerNumero(i.desconto, `Item ${n + 1}: desconto`, 2) || '0' })),
      pagamentos: pags.value.map(p => ({ meio: p.meio, valor: p.meio === '90' ? '0' : paraDecimal(p.valor) })),
    }
    if (corpo.itens.some((i: any) => !i.quantidade)) return falha('Informe a quantidade de cada item')
    if (corpo.pagamentos.some((p: any) => p.valor === null)) return falha('Informe o valor de cada pagamento')
    res.value = await api.post('/api/dfe', corpo)
    avisar(res.value.status_motivo ? 'Rascunho criado com pendências de cálculo.' : 'Rascunho criado e tributos calculados.', res.value.status_motivo ? 'erro' : 'ok')
  } catch (e) { falha(e) }
}
async function enviar() {
  try { await api.post(`/api/dfe/${res.value.id}/enviar-aprovacao`); avisar('Enviado para aprovação.'); router.push('/dfe/documentos') }
  catch (e) { falha(e) }
}
</script>

<template>
  <section class="ct-grid ct-grid--wide">
    <CtCard titulo="Nova NF-e / NFC-e" sub="Rascunho → cálculo pelas regras aprovadas → aprovação → transmissão pelo worker." icone="emissao">
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="f.issuer_id" class="ct-select">
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }} ({{ AMBIENTE[e.ambiente] }})</option></select></div>
        <div class="ct-field"><label>Modelo</label><select v-model="f.modelo" class="ct-select"><option value="55">NF-e (55)</option><option value="65">NFC-e (65)</option></select></div>
        <div class="ct-field"><label>{{ f.modelo === '65' ? 'Consumidor (opcional)' : 'Destinatário' }}</label>
          <select v-model="f.customer_id" class="ct-select"><option value="">{{ f.modelo === '65' ? 'Não identificado' : 'Selecione…' }}</option>
            <option v-for="d in destinatarios" :key="d.id" :value="d.id">{{ d.razao_social }}</option></select></div>
        <div class="ct-field"><label>Operação (chave das regras)</label><input v-model="f.operacao" class="ct-input" list="ops">
          <datalist id="ops"><option value="venda" /><option value="transferencia" /><option value="remessa" /><option value="bonificacao" /><option value="retorno" /></datalist></div>
        <div class="ct-field span-2"><label>Natureza da operação</label><input v-model="f.natureza_operacao" class="ct-input" maxlength="60"></div>
        <div class="ct-field"><label>Finalidade</label><select v-model="f.finalidade" class="ct-select" :disabled="f.modelo === '65'">
          <option value="1">1 — Normal</option><option value="2">2 — Complementar</option><option value="3">3 — Ajuste</option></select>
          <span class="ajuda">Devolução: use “XML recebidos e devolução”.</span></div>
        <div class="ct-field"><label>Consumidor final</label><select v-model="f.ind_final" class="ct-select" :disabled="f.modelo === '65'"><option value="0">Não</option><option value="1">Sim</option></select></div>
        <div class="ct-field"><label>Presença</label><select v-model="f.ind_pres" class="ct-select">
          <option value="1">1 — Presencial</option><option value="2">2 — Internet</option><option value="4">4 — Entrega a domicílio (NFC-e)</option><option value="9">9 — Outros</option></select></div>
      </div>

      <h3 class="font-extrabold mb-2" style="color:var(--ct-green-900)">Itens</h3>
      <div class="ct-table-wrap mb-3"><table class="ct-table">
        <thead><tr><th>Produto</th><th class="n">Qtd</th><th class="n">V. unit.</th><th class="n">Desconto</th><th></th></tr></thead>
        <tbody>
          <tr v-for="(i, k) in itens" :key="k">
            <td><select v-model="i.product_id" class="ct-select" style="min-height:40px"><option value="">Selecione…</option>
              <option v-for="p in produtos" :key="p.id" :value="p.id">{{ p.codigo }} — {{ p.descricao }} (NCM {{ p.ncm }})</option></select></td>
            <td class="n"><input v-model="i.quantidade" class="ct-input num" style="min-height:40px;max-width:110px" inputmode="decimal"></td>
            <td class="n"><input v-model="i.valor_unitario" class="ct-input num" style="min-height:40px;max-width:130px" inputmode="decimal"
                                 :placeholder="prod(i.product_id)?.valor_unitario ? Number(prod(i.product_id).valor_unitario).toLocaleString('pt-BR', { minimumFractionDigits: 2 }) : '0,00'"></td>
            <td class="n"><input v-model="i.desconto" class="ct-input num" style="min-height:40px;max-width:110px" inputmode="decimal" placeholder="0,00"></td>
            <td><button class="icone-btn" title="Remover" @click="itens.splice(k, 1)"><Icon nome="x" /></button></td>
          </tr>
        </tbody></table></div>
      <button class="ct-btn sm" @click="itens.push({ product_id: '', quantidade: '1', valor_unitario: '', desconto: '' })"><Icon nome="mais" />Adicionar item</button>

      <h3 class="font-extrabold mt-5 mb-2" style="color:var(--ct-green-900)">Pagamento</h3>
      <div v-for="(p, k) in pags" :key="k" class="ct-fields" style="margin-bottom:8px">
        <div class="ct-field"><label>Meio</label><select v-model="p.meio" class="ct-select"><option v-for="m in MEIOS_PAG" :key="m[0]" :value="m[0]">{{ m[1] }}</option></select></div>
        <div class="ct-field"><label>Valor (R$)</label><input v-model="p.valor" class="ct-input num" inputmode="decimal" :disabled="p.meio === '90'" placeholder="0,00"></div>
      </div>
      <div class="ct-field mb-4"><label>Informações complementares</label><textarea v-model="f.info_adicional" class="ct-input" rows="2" maxlength="2000"></textarea></div>
      <div class="ct-total"><span>Subtotal estimado (sem tributos)</span><b>{{ brl(subtotal) }}</b></div>
      <div class="ct-actions mt-4"><button class="ct-btn ct-btn--primary" :disabled="!f.issuer_id || !itens.some(i => i.product_id)" @click="criar"><Icon nome="check" />Criar rascunho e calcular</button></div>
      <Aviso v-if="emissor && (!emissor.crt || !emissor.inscricao_estadual || !emissor.municipio_nome)" tipo="warn">
        O emissor precisa de CRT, inscrição estadual, nome do município e endereço completo (Cadastros › Emissores).</Aviso>
    </CtCard>

    <CtCard v-if="res" titulo="Resultado do cálculo" :sub="res.status_motivo ? 'Há pendências — ajuste as regras fiscais ou os cadastros.' : 'Tributos calculados pelas regras aprovadas e vigentes.'" :icone="res.status_motivo ? 'alerta' : 'check'">
      <div v-if="res.status_motivo" class="ct-alert mb-3">{{ res.status_motivo }}</div>
      <div v-for="i in res.itens" :key="i.id" class="mb-3">
        <b>{{ i.n_item }}. {{ i.descricao }}</b> — CFOP {{ i.cfop || '—' }} · {{ brl(i.valor_bruto) }}
        <ul class="text-xs list-disc pl-5 mt-1" style="color:var(--ct-muted)"><li v-for="(l, k) in i.trilha" :key="k">{{ l }}</li></ul>
      </div>
      <template v-if="res.totais?.v_nf">
        <div class="ct-kv"><div><span>ICMS</span><b>{{ brl(res.totais.v_icms) }}</b></div><div><span>ST</span><b>{{ brl(res.totais.v_st) }}</b></div>
          <div><span>IPI</span><b>{{ brl(res.totais.v_ipi) }}</b></div><div><span>PIS/COFINS</span><b>{{ brl(Number(res.totais.v_pis) + Number(res.totais.v_cofins)) }}</b></div></div>
        <div class="ct-total"><span>Total da nota</span><b>{{ brl(res.totais.v_nf) }}</b></div>
        <div class="ct-actions mt-4"><button class="ct-btn ct-btn--primary" @click="enviar">Enviar para aprovação</button></div>
      </template>
      <Aviso>O cálculo segue as regras cadastradas e aprovadas pelo responsável fiscal. Não substitui a apuração definitiva.</Aviso>
    </CtCard>
  </section>
</template>

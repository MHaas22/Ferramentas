<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, qs } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Modal from '../../components/Modal.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import { useEmissores } from '../../comum'
import { brl, dataHoraBR, documentoBR, lerNumero } from '../../format'
import { avisar, falha, pode } from '../../store'

const router = useRouter()
const { emissores } = useEmissores()
const emissor = ref('')
const lista = ref<any[]>([])
const arquivo = ref<File | null>(null)
watch(emissores, v => { if (!emissor.value && v.length) emissor.value = v[0].id }, { immediate: true })
async function carregar() { try { lista.value = await api.get('/api/recebidos' + qs({ issuer_id: emissor.value })) } catch (e) { falha(e) } }
watch(emissor, carregar, { immediate: true })
async function importar() {
  if (!arquivo.value) return
  const f = new FormData()
  f.append('arquivo', arquivo.value)
  try { await api.upload(`/api/recebidos/importar?issuer_id=${emissor.value}`, f); avisar('XML validado e importado.'); arquivo.value = null; carregar() }
  catch (e) { falha(e) }
}
const det = ref<any>(null)
const dev = reactive<{ cfop: string; natureza: string; qtd: Record<string, string> }>({ cfop: '', natureza: 'DEVOLUCAO DE COMPRA', qtd: {} })
async function abrir(r: any) {
  try { det.value = await api.get(`/api/recebidos/${r.id}`); dev.qtd = {} } catch (e) { falha(e) }
}
const MANIF: [string, string][] = [['210210', 'Ciência da operação'], ['210200', 'Confirmação da operação'],
  ['210220', 'Desconhecimento da operação'], ['210240', 'Operação não realizada']]
const manif = reactive({ tipo: '', just: '' })
async function manifestar() {
  try {
    await api.post(`/api/recebidos/${det.value.id}/manifestacao`, { tipo: manif.tipo, justificativa: manif.just.trim() || null })
    avisar('Manifestação enviada para a fila do worker (Ambiente Nacional).'); manif.tipo = ''; manif.just = ''; abrir(det.value)
  } catch (e) { falha(e) }
}
async function devolver() {
  try {
    const itens = Object.entries(dev.qtd).filter(([, q]) => (q || '').trim())
      .map(([id, q]) => ({ received_item_id: id, quantidade: lerNumero(q, 'Quantidade', 4) }))
    if (!itens.length) return falha('Informe a quantidade de ao menos um item')
    await api.post(`/api/recebidos/${det.value.id}/devolucao`, { cfop: dev.cfop, natureza: dev.natureza, itens })
    avisar('Espelho de devolução criado como rascunho — exige revisão fiscal.'); det.value = null; router.push('/dfe/documentos')
  } catch (e) { falha(e) }
}
</script>
<template>
  <section class="ct-grid ct-grid--wide">
    <CtCard titulo="Importar XML de compra" sub="NF-e autorizada (nfeProc) destinada ao emissor." icone="importar">
      <div class="ct-fields" style="grid-template-columns:1fr">
        <div class="ct-field"><label>Emissor (destinatário da nota)</label><select v-model="emissor" class="ct-select">
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Arquivo XML</label><input class="ct-input" type="file" accept=".xml" @change="arquivo = ($event.target as HTMLInputElement).files?.[0] || null"></div>
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="!arquivo || !pode.editar()" @click="importar"><Icon nome="check" />Validar e importar</button></div>
      <Aviso>Validação: estrutura, chave (DV), protocolo de autorização, integridade da assinatura, destinatário e ambiente. A cadeia ICP-Brasil do certificado do emitente não é verificada aqui. XML também chegam pela distribuição DF-e automática.</Aviso>
    </CtCard>
    <CtCard titulo="Documentos recebidos" sub="Base para devolução com controle de saldo." icone="fila">
      <div class="ct-table-wrap"><table class="ct-table">
        <thead><tr><th>Emissão</th><th>Fornecedor</th><th class="n">Valor</th><th>Origem</th><th></th></tr></thead>
        <tbody><tr v-for="r in lista" :key="r.id"><td>{{ dataHoraBR(r.dh_emi) }}</td><td>{{ r.emitente_nome }}<br><small class="mono" style="color:var(--ct-muted)">{{ documentoBR(r.emitente_documento) }}</small></td>
          <td class="n">{{ brl(r.valor_total) }}</td><td>{{ r.origem }}<span v-if="r.tipo === 'resumo'" class="ct-chip" style="margin-left:6px">resumo</span></td><td class="acoes"><button class="ct-btn sm" @click="abrir(r)">Abrir</button></td></tr>
          <tr v-if="!lista.length"><td colspan="5" class="vazio">Nenhum XML recebido.</td></tr></tbody>
      </table></div>
    </CtCard>
  </section>
  <Modal v-if="det" :titulo="`NF-e de ${det.emitente_nome}`" largo @fechar="det = null">
    <p class="mono text-xs break-all mb-3"><b>Chave:</b> {{ det.chave }} · <b>Protocolo:</b> {{ det.protocolo }}</p>
    <h4 class="mb-2">Manifestação do destinatário</h4>
    <div v-if="det.manifestacoes?.length" class="ct-table-wrap mb-3"><table class="ct-table">
      <thead><tr><th>Evento</th><th>Situação</th><th>Protocolo / retorno</th></tr></thead>
      <tbody><tr v-for="m in det.manifestacoes" :key="m.id"><td>{{ m.descricao }}</td><td>{{ m.status }}</td>
        <td class="text-xs">{{ m.protocolo || '' }} {{ m.cstat ? `(${m.cstat}) ${m.xmotivo || ''}` : '' }}</td></tr></tbody>
    </table></div>
    <div v-if="pode.editar()" class="ct-fields mb-3">
      <div class="ct-field"><label>Evento</label><select v-model="manif.tipo" class="ct-select"><option value="">Selecione…</option>
        <option v-for="[c, r] in MANIF" :key="c" :value="c">{{ r }}</option></select></div>
      <div v-if="manif.tipo === '210240'" class="ct-field span-2"><label>Justificativa (15 a 255)</label><input v-model="manif.just" class="ct-input" maxlength="255"></div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary sm" :disabled="!manif.tipo || (manif.tipo === '210240' && manif.just.trim().length < 15)" @click="manifestar">Enviar manifestação</button></div>
    </div>
    <Aviso v-if="det.tipo === 'resumo'" tipo="warn">Resumo (resNFe) recebido pela distribuição: o XML completo é liberado pela SEFAZ após Ciência ou Confirmação e chega na próxima consulta automática. Devolução só depois do XML completo.</Aviso>
    <div v-if="det.tipo !== 'resumo'"><div class="ct-table-wrap"><table class="ct-table">
      <thead><tr><th>#</th><th>Produto</th><th>CFOP</th><th class="n">Qtd original</th><th class="n">Saldo devolvível</th><th class="n">V. unit.</th><th class="n">Devolver</th></tr></thead>
      <tbody><tr v-for="i in det.itens" :key="i.id"><td>{{ i.n_item }}</td><td>{{ i.descricao }}</td><td>{{ i.cfop }}</td>
        <td class="n">{{ Number(i.quantidade).toLocaleString('pt-BR') }}</td><td class="n"><b>{{ Number(i.saldo).toLocaleString('pt-BR') }}</b></td><td class="n">{{ brl(i.valor_unitario) }}</td>
        <td class="n"><input v-model="dev.qtd[i.id]" class="ct-input num" style="min-height:38px;max-width:110px" inputmode="decimal" :disabled="Number(i.saldo) <= 0" placeholder="0"></td></tr></tbody>
    </table></div>
    <div v-if="pode.editar()" class="ct-fields mt-4">
      <div class="ct-field"><label>CFOP da devolução</label><input v-model="dev.cfop" class="ct-input" pattern="[5-7]\d{3}" placeholder="definido pelo fiscal"></div>
      <div class="ct-field span-2"><label>Natureza da operação</label><input v-model="dev.natureza" class="ct-input" maxlength="60"></div>
    </div>
    <div v-if="pode.editar()" class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="!/^[5-7]\d{3}$/.test(dev.cfop)" @click="devolver">Gerar espelho de devolução</button></div>
    <Aviso>Quantidades limitadas ao saldo; valores, descontos e impostos proporcionais à nota de origem, com referência à chave. O documento exige revisão fiscal antes da aprovação.</Aviso>
    </div>
  </Modal>
</template>

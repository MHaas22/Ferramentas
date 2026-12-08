<script setup lang="ts">
import { reactive, ref } from 'vue'
import { api } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Modal from '../../components/Modal.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import { useEmissores } from '../../comum'
import { brl, dataBR } from '../../format'
import { avisar, falha, pode } from '../../store'

const { emissores } = useEmissores()
const regras = ref<any[]>([])
const produtos = ref<any[]>([])
const carregar = async () => { try { regras.value = await api.get('/api/regras-fiscais') } catch (e) { falha(e) } }
carregar()
api.get('/api/produtos').then(p => (produtos.value = p)).catch(() => null)

const nova = reactive<any>({ aberto: false, nome: '', modelo: '55', operacao: 'venda', cfop: '', uf_origem: 'MS', uf_destino: '', crt: '',
  ind_ie_dest: '', finalidade: '', ncm_prefixo: '', product_id: '', issuer_id: '' })
async function criarRegra() {
  const b: any = { ...nova }
  delete b.aberto
  for (const k of ['uf_destino', 'crt', 'ind_ie_dest', 'finalidade', 'ncm_prefixo', 'product_id', 'issuer_id']) if (!b[k]) b[k] = null
  try { await api.post('/api/regras-fiscais', b); avisar('Regra criada. Cadastre uma versão com os parâmetros.'); nova.aberto = false; carregar() } catch (e) { falha(e) }
}
const ver = reactive<any>({ regra: null, vigencia_inicio: '', vigencia_fim: '', fundamento: '', p: {} as Record<string, string> })
const CAMPOS: [string, string][] = [['icms_cst', 'CST ICMS (00,10,20,30,40,41,50,51,60,70,90)'],
  ['icms_csosn', 'CSOSN (101,102,103,201,202,203,300,400,500,900)'], ['icms_dif', 'Diferimento ICMS % (CST 51)'],
  ['icms_aliquota', 'Alíquota ICMS %'], ['icms_reducao_bc', 'Redução BC ICMS %'], ['fcp_aliquota', 'FCP %'], ['st_mva', 'MVA ST %'],
  ['st_aliquota', 'Alíquota interna ST %'], ['sn_aliquota_credito', 'Crédito SN %'], ['ipi_cst', 'CST IPI'], ['ipi_enquadramento', 'cEnq IPI'],
  ['ipi_aliquota', 'Alíquota IPI %'], ['pis_cst', 'CST PIS'], ['pis_aliquota', 'Alíquota PIS %'], ['cofins_cst', 'CST COFINS'],
  ['cofins_aliquota', 'Alíquota COFINS %'], ['cbenef', 'cBenef'],
  // IBS/CBS (NT 2025.002 / NT 2026.005) — gravados em parametros.ibs_cbs
  ['ibs_cbs.cst', 'CST IBS/CBS (000, 200, 400, 410)'], ['ibs_cbs.cclasstrib', 'cClassTrib (6 dígitos)'],
  ['ibs_cbs.p_red_aliq', 'Redução de alíquota IBS/CBS % (CST 200)'], ['ibs_cbs.p_ibs_uf', 'IBS UF % (vazio = lei)'],
  ['ibs_cbs.p_ibs_mun', 'IBS Município % (vazio = lei)'], ['ibs_cbs.p_cbs', 'CBS % (vazio = lei)'],
  ['ibs_cbs.c_ativ_sn', 'cAtivSN Simples (01,02,03,04,90)'], ['ibs_cbs.tp_regime', 'tpRegimeIBSCBS (só optante/pendente)'],
  ['ibs_cbs.p_ibs_sn', 'IBS efetivo Simples %'], ['ibs_cbs.p_cbs_sn', 'CBS efetiva Simples %']]
function abrirVersao(r: any) {
  const ult = r.versoes[0]?.parametros || {}
  const valor = (k: string) => k.startsWith('ibs_cbs.') ? (ult.ibs_cbs || {})[k.slice(8)] : ult[k]
  Object.assign(ver, { regra: r, vigencia_inicio: '', vigencia_fim: '', fundamento: '', p: Object.fromEntries(CAMPOS.map(([k]) => [k, valor(k) ?? ''])) })
}
async function salvarVersao() {
  const parametros: Record<string, any> = {}
  for (const [k, v] of Object.entries(ver.p)) {
    if (v === '' || v === null || v === undefined) continue
    const txt = /cst|cclass|c_ativ|tp_regime|enquadramento|cbenef/.test(k) ? String(v).trim() : String(v).replace(',', '.')
    if (k.startsWith('ibs_cbs.')) (parametros.ibs_cbs ||= {})[k.slice(8)] = txt
    else parametros[k] = txt
  }
  try {
    await api.post(`/api/regras-fiscais/${ver.regra.id}/versoes`, { vigencia_inicio: ver.vigencia_inicio, vigencia_fim: ver.vigencia_fim || null,
      parametros, fundamento: ver.fundamento || null })
    avisar('Versão criada em rascunho. Aprove para entrar em uso.'); ver.regra = null; carregar()
  } catch (e) { falha(e) }
}
async function aprovar(v: any) { try { await api.post(`/api/regras-fiscais/versoes/${v.id}/aprovar`); avisar('Versão aprovada.'); carregar() } catch (e) { falha(e) } }
async function revogar(v: any) { try { await api.post(`/api/regras-fiscais/versoes/${v.id}/revogar`); avisar('Versão revogada.'); carregar() } catch (e) { falha(e) } }

const sim = reactive<any>({ issuer_id: '', product_id: '', modelo: '55', operacao: 'venda', uf_destino: 'MS', ind_ie_dest: '1', quantidade: '1', valor_unitario: '100', res: null })
async function simular() {
  try { sim.res = await api.post('/api/regras-fiscais/simular', { ...sim, res: undefined, valor_unitario: String(sim.valor_unitario).replace(',', '.'),
    quantidade: String(sim.quantidade).replace(',', '.') }) } catch (e) { falha(e) }
}
const ST: Record<string, string> = { rascunho: 'st-aviso', aprovada: 'st-ok', revogada: 'st-neutro' }
</script>
<template>
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Regras fiscais" sub="Motor tributário versionado por vigência. Nenhuma alíquota é presumida pelo sistema." icone="admin">
      <template #acoes><button v-if="pode.editar()" class="ct-btn ct-btn--primary sm" @click="nova.aberto = true"><Icon nome="mais" />Nova regra</button></template>
      <div class="ct-table-wrap"><table class="ct-table">
        <thead><tr><th>Regra</th><th>Modelo</th><th>Operação / CFOP</th><th>Critérios</th><th>Versões</th><th></th></tr></thead>
        <tbody>
          <tr v-for="r in regras" :key="r.id">
            <td><b>{{ r.nome }}</b></td><td>{{ r.modelo }}</td><td>{{ r.operacao }} · {{ r.cfop }}</td>
            <td class="text-xs">{{ r.uf_origem }}→{{ r.uf_destino || '*' }} · CRT {{ r.crt || '*' }} · IE dest {{ r.ind_ie_dest || '*' }}
              <span v-if="r.ncm_prefixo"> · NCM {{ r.ncm_prefixo }}*</span><span v-if="r.product_id"> · produto específico</span></td>
            <td><div v-for="v in r.versoes" :key="v.id" class="flex items-center gap-2 mb-1 flex-wrap">
                <span class="ct-chip st" :class="ST[v.status]">v{{ v.versao }} {{ v.status }}</span>
                <span class="text-xs">{{ dataBR(v.vigencia_inicio) }} – {{ v.vigencia_fim ? dataBR(v.vigencia_fim) : '…' }}</span>
                <button v-if="v.status === 'rascunho' && pode.editar()" class="ct-btn sm" @click="aprovar(v)">Aprovar</button>
                <button v-if="v.status === 'aprovada' && pode.editar()" class="ct-btn sm perigo" @click="revogar(v)">Revogar</button></div>
              <span v-if="!r.versoes.length" style="color:var(--ct-bad)">sem versão</span></td>
            <td class="acoes"><button v-if="pode.editar()" class="ct-btn sm" @click="abrirVersao(r)"><Icon nome="mais" />Versão</button></td>
          </tr>
          <tr v-if="!regras.length"><td colspan="6" class="vazio">Nenhuma regra. Sem regra aprovada e vigente, a emissão de NF-e/NFC-e é bloqueada.</td></tr>
        </tbody>
      </table></div>
      <Aviso>Escolha: a regra mais específica vence (produto &gt; prefixo NCM &gt; UF destino &gt; CRT &gt; contribuinte &gt; finalidade). Empate ou falta de regra bloqueia a autorização. Alíquotas, CST e base legal são informados e aprovados pelo responsável fiscal.</Aviso>
    </CtCard>
    <CtCard titulo="Simular cálculo" sub="Teste uma regra antes de emitir (não grava nada)." icone="olho">
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="sim.issuer_id" class="ct-select"><option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Produto</label><select v-model="sim.product_id" class="ct-select"><option v-for="p in produtos.filter(p => !sim.issuer_id || p.issuer_id === sim.issuer_id)" :key="p.id" :value="p.id">{{ p.descricao }}</option></select></div>
        <div class="ct-field"><label>Modelo</label><select v-model="sim.modelo" class="ct-select"><option value="55">55</option><option value="65">65</option></select></div>
        <div class="ct-field"><label>Operação</label><input v-model="sim.operacao" class="ct-input"></div>
        <div class="ct-field"><label>UF destino</label><input v-model="sim.uf_destino" class="ct-input" maxlength="2"></div>
        <div class="ct-field"><label>Destinatário</label><select v-model="sim.ind_ie_dest" class="ct-select"><option value="1">Contribuinte</option><option value="2">Isento</option><option value="9">Não contribuinte</option></select></div>
        <div class="ct-field"><label>Quantidade</label><input v-model="sim.quantidade" class="ct-input num"></div>
        <div class="ct-field"><label>Valor unitário</label><input v-model="sim.valor_unitario" class="ct-input num"></div>
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="!sim.issuer_id || !sim.product_id" @click="simular">Simular</button></div>
      <template v-if="sim.res">
        <div v-if="!sim.res.ok" class="ct-alert mt-4">{{ sim.res.erro }}</div>
        <template v-else><p class="mt-4"><b>CFOP {{ sim.res.cfop }}</b> · ICMS {{ brl(sim.res.tributos.icms?.v_icms) }}</p>
          <ul class="text-sm list-disc pl-5 mt-2"><li v-for="(l, k) in sim.res.trilha" :key="k">{{ l }}</li></ul>
          <p class="text-xs mt-2" style="color:var(--ct-muted)">{{ sim.res.aviso }}</p></template>
      </template>
    </CtCard>
  </section>
  <Modal v-if="nova.aberto" titulo="Nova regra fiscal" largo @fechar="nova.aberto = false">
    <form @submit.prevent="criarRegra"><div class="ct-fields">
      <div class="ct-field span-2"><label>Nome</label><input v-model="nova.nome" class="ct-input" required></div>
      <div class="ct-field"><label>Modelo</label><select v-model="nova.modelo" class="ct-select"><option value="55">NF-e 55</option><option value="65">NFC-e 65</option></select></div>
      <div class="ct-field"><label>Operação</label><input v-model="nova.operacao" class="ct-input" required list="ops2"><datalist id="ops2"><option value="venda" /><option value="transferencia" /><option value="remessa" /><option value="bonificacao" /></datalist></div>
      <div class="ct-field"><label>CFOP</label><input v-model="nova.cfop" class="ct-input" required pattern="[1-7]\d{3}"></div>
      <div class="ct-field"><label>UF origem</label><input v-model="nova.uf_origem" class="ct-input" required maxlength="2"></div>
      <div class="ct-field"><label>UF destino (vazio = mesma UF)</label><input v-model="nova.uf_destino" class="ct-input" maxlength="2"></div>
      <div class="ct-field"><label>CRT do emitente</label><select v-model="nova.crt" class="ct-select"><option value="">Qualquer</option><option v-for="c in ['1','2','3','4']" :key="c">{{ c }}</option></select></div>
      <div class="ct-field"><label>Destinatário</label><select v-model="nova.ind_ie_dest" class="ct-select"><option value="">Qualquer</option><option value="1">Contribuinte</option><option value="2">Isento</option><option value="9">Não contribuinte</option></select></div>
      <div class="ct-field"><label>Prefixo NCM (opcional)</label><input v-model="nova.ncm_prefixo" class="ct-input" pattern="\d{2,8}"></div>
      <div class="ct-field"><label>Produto específico (opcional)</label><select v-model="nova.product_id" class="ct-select"><option value="">Nenhum</option><option v-for="p in produtos" :key="p.id" :value="p.id">{{ p.descricao }}</option></select></div>
      <div class="ct-field"><label>Somente para o emissor</label><select v-model="nova.issuer_id" class="ct-select"><option value="">Todos</option><option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
    </div><div class="ct-actions"><button class="ct-btn ct-btn--primary">Criar regra</button></div></form>
  </Modal>
  <Modal v-if="ver.regra" :titulo="`Nova versão — ${ver.regra.nome}`" largo @fechar="ver.regra = null">
    <form @submit.prevent="salvarVersao"><div class="ct-fields">
      <div class="ct-field"><label>Vigência — início</label><input v-model="ver.vigencia_inicio" class="ct-input" type="date" required></div>
      <div class="ct-field"><label>Vigência — fim</label><input v-model="ver.vigencia_fim" class="ct-input" type="date"></div>
      <div v-for="[k, rot] in CAMPOS" :key="k" class="ct-field"><label class="text-sm">{{ rot }}</label><input v-model="ver.p[k]" class="ct-input"></div>
      <div class="ct-field span-2"><label>Fundamento legal / observação</label><input v-model="ver.fundamento" class="ct-input" maxlength="500"></div>
    </div>
    <Aviso>Informe CST/CSOSN de ICMS e CST de PIS e COFINS. Grupo IBS/CBS: pode ser registrado via API; não é enviado na NF-e até a validação do leiaute vigente.</Aviso>
    <div class="ct-actions mt-4"><button class="ct-btn ct-btn--primary">Salvar como rascunho</button></div></form>
  </Modal>
</template>

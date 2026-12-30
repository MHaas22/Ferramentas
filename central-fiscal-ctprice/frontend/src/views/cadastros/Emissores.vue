<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, qs } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Modal from '../../components/Modal.vue'
import CampoSenha from '../../components/CampoSenha.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import ServicosPrestados from '../../components/ServicosPrestados.vue'
import { useEmissores } from '../../comum'
import { AMBIENTE, dataBR, documentoBR } from '../../format'
import { avisar, falha, moduloDfe, pode } from '../../store'
import { aplicarCartaoCnpj, somenteCnpj } from '../../cnpj'
import { avisarInvalido } from '../../validacao'

const { emissores, carregarEmissores } = useEmissores()
const vazio = () => ({ id: '', cnpj: '', razao_social: '', nome_fantasia: '', inscricao_municipal: '', municipio_ibge: '', municipio_nome: '', uf: 'MS', inscricao_estadual: '', crt: '', cnae: '',
  cep: '', logradouro: '', numero: '', complemento: '', bairro: '', telefone: '', email: '', op_simples_nacional: '',
  reg_ap_trib_sn: '', reg_especial_trib: '0', enquadramento: '', serie_dps: '1', ambiente: 'simulado', p_tot_trib_sn: '',
  p_tot_trib_fed: '', p_tot_trib_est: '', p_tot_trib_mun: '',
  emissao_api_confirmada: false, enviar_im_prestador: false, ativo: true })
// Servidor liberado para produção: emissor novo já nasce em produção, pronto para emitir
const liberada = reactive({ nfse: false, dfe: false })
api.get('/api/emissores-producao-liberada').then(r => Object.assign(liberada, r)).catch(() => null)
const form = reactive<any>(vazio())
const aberto = ref(false)
const cert = reactive({ emissor: null as any, arquivo: null as File | null, senha: '', aposCadastro: false })
const prod = reactive({ emissor: null as any, confirmacao: '' })

function editar(e?: any) {
  Object.assign(form, vazio(), e ? Object.fromEntries(Object.entries(e).map(([k, v]) => [k, v ?? '']))
    : liberada.nfse ? { ambiente: 'producao', emissao_api_confirmada: true } : {})
  cartao.dados = null; cartao.erro = ''; cartao.ultimo = ''; servPendentes.value = []
  modelos.value = e ? [] : ['NFSE']; ieRes.dados = null; ieRes.erro = ''
  aberto.value = true
}

// ------------------------------------------------ atividades do cartão CNPJ → serviços, modelos e IE
const MODELOS = [{ id: 'NFSE', rotulo: 'NFS-e (serviços)' }, { id: '55', rotulo: 'NF-e 55 (venda de mercadoria)', dfe: true },
  { id: '65', rotulo: 'NFC-e 65 (varejo / consumidor final)', dfe: true }, { id: '57', rotulo: 'CT-e 57 (transporte de carga)', dfe: true },
  { id: '67', rotulo: 'CT-e OS 67 (transporte de passageiros)', dfe: true }, { id: '58', rotulo: 'MDF-e 58 (manifesto)', dfe: true }]
const TIPO: Record<string, [string, string]> = { comercio: ['Comércio', 'st-info'], industria: ['Indústria', 'st-info'],
  transporte: ['Transporte', 'st-info'], alimentacao: ['Alimentação (ICMS)', 'st-info'], servico: ['Serviço', 'st-ok'], outro: ['Outra', 'st-neutro'] }
const modelos = ref<string[]>(['NFSE'])
const semCertificado = computed(() => /certificado A1/.test(ieRes.erro))
const analise = computed(() => cartao.dados?.analise || null)
const ieRes = reactive({ carregando: false, dados: null as any, erro: '' })
async function consultarIe() {
  const cnpj = somenteCnpj(form.cnpj)
  if (cnpj.length !== 14 || ieRes.carregando) return
  ieRes.carregando = true; ieRes.erro = ''
  try {
    const r = await api.get(`/api/consulta-ie/${cnpj}` + qs({ uf: form.uf || 'MS', issuer_id: form.id || undefined }))
    ieRes.dados = r
    if (r.ie && form.inscricao_estadual !== r.ie) { form.inscricao_estadual = r.ie; avisar(`Inscrição estadual ${r.ie} preenchida pela SEFAZ-${form.uf}.`) }
    else if (!r.ie) ieRes.erro = `SEFAZ: ${r.cstat} — ${r.motivo || 'sem inscrição habilitada para este CNPJ'}`
  } catch (e: any) { ieRes.erro = e?.message || 'Não foi possível consultar a IE.' } finally { ieRes.carregando = false }
}
function aplicarAnalise(a: any) {
  if (!a) return
  if (!form.id) {
    modelos.value = MODELOS.filter(m => a.modelos_sugeridos.includes(m.id) && (!m.dfe || moduloDfe())).map(m => m.id)
    if (!modelos.value.length) modelos.value = ['NFSE']
    const novos = a.servicos_sugeridos.filter((s: any) => !servPendentes.value.some(p => p.codigo === s.codigo))
    servPendentes.value = [...servPendentes.value, ...novos.map((s: any) => ({ codigo: s.codigo, descricao: s.descricao }))]
  }
  if (a.precisa_ie && !form.inscricao_estadual) consultarIe()
}
async function atribuirSugeridos() {
  if (!form.id || !analise.value?.servicos_sugeridos.length) return
  try {
    const r = await api.post('/api/lista-nacional/servicos/carregar', { issuer_id: form.id, codigos: analise.value.servicos_sugeridos.map((s: any) => s.codigo) })
    avisar(`Serviços do cartão CNPJ: ${r.criados} atribuído(s), ${r.reativados} reativado(s).`); servKey.value++
  } catch (e) { falha(e) }
}
const servKey = ref(0)
async function habilitarModelos(iid: string) {
  const dfe = modelos.value.filter(m => m !== 'NFSE')
  if (!dfe.length) return { feitos: [], pendentes: [] }
  return api.post(`/api/emissores/${iid}/habilitacoes/automaticas`, { modelos: dfe })
}

// Consulente: certificado que consulta a IE de empresas que ainda não enviaram o próprio
const consulente = reactive({ issuer_id: '' })
async function carregarConsulente() { try { consulente.issuer_id = (await api.get('/api/consulta-ie-consulente')).issuer_id || '' } catch { /* sem acesso */ } }
async function salvarConsulente() {
  try { await api.put('/api/consulta-ie-consulente', { issuer_id: consulente.issuer_id || null }); avisar('Certificado consulente salvo.') } catch (e) { falha(e) }
}
if (moduloDfe()) carregarConsulente()

// Cartão CNPJ: ao completar os 14 caracteres (novo emissor) ou pelo botão, busca na base pública
// e preenche o formulário. Tudo continua editável; regime e enquadramento seguem com o fiscal.
const servPendentes = ref<{ codigo: string; descricao: string }[]>([])
const cartao = reactive({ carregando: false, dados: null as any, erro: '', ultimo: '' })
async function consultarCnpj(forcar = false) {
  const cnpj = somenteCnpj(form.cnpj)
  if (cnpj.length !== 14 || cartao.carregando || (!forcar && cnpj === cartao.ultimo)) return
  cartao.carregando = true; cartao.erro = ''; cartao.ultimo = cnpj
  try {
    const d = await api.get(`/api/consulta-cnpj/${cnpj}`)
    form.cnpj = cnpj
    const n = aplicarCartaoCnpj(form, d).length
    if (!form.crt && d.crt_sugerido) form.crt = d.crt_sugerido
    cartao.dados = d
    aplicarAnalise(d.analise)
    avisar(n ? `Dados do cartão CNPJ preenchidos (${n} campos). Confira antes de salvar.` : 'Cartão CNPJ consultado: nada a alterar.')
  } catch (e: any) {
    cartao.dados = null; cartao.erro = e?.message || 'Não foi possível consultar o CNPJ.'
  } finally { cartao.carregando = false }
}
function aoDigitarCnpj() {
  if (!form.id && somenteCnpj(form.cnpj).length === 14) consultarCnpj()
}
async function salvar() {
  const body: any = { ...form }
  for (const k of ['nome_fantasia', 'inscricao_municipal', 'cep', 'logradouro', 'numero', 'complemento', 'bairro', 'telefone', 'email', 'reg_ap_trib_sn', 'enquadramento', 'municipio_nome', 'inscricao_estadual', 'crt', 'cnae', 'p_tot_trib_sn', 'p_tot_trib_fed', 'p_tot_trib_est', 'p_tot_trib_mun'])
    if (body[k] === '' || body[k] === undefined) body[k] = null
  for (const k of ['p_tot_trib_sn', 'p_tot_trib_fed', 'p_tot_trib_est', 'p_tot_trib_mun'])
    if (body[k]) body[k] = String(body[k]).replace(',', '.')
  delete body.id; delete body.certificado
  try {
    if (form.id) await api.put(`/api/emissores/${form.id}`, body)
    else {
      const novo = await api.post('/api/emissores', body)
      if (servPendentes.value.length && modelos.value.includes('NFSE'))
        await api.post('/api/lista-nacional/servicos/carregar', { issuer_id: novo.id, codigos: servPendentes.value.map(p => p.codigo) })
      const h = moduloDfe() ? await habilitarModelos(novo.id) : { feitos: [], pendentes: [] }
      avisar((novo.ambiente === 'producao' ? 'Emissor salvo em PRODUÇÃO.' : 'Emissor salvo.')
        + (h.feitos.length ? ` Modelos DF-e habilitados: ${[...new Set(h.feitos.map((x: string) => x.split('/')[0]))].join(', ')}.` : '')
        + (h.pendentes.length ? ` Pendente: ${h.pendentes.join('; ')}.` : ''))
      aberto.value = false; carregarEmissores()
      // Próximo passo do cadastro: o certificado A1 (assina as notas e, sem IE, permite buscá-la na SEFAZ)
      Object.assign(cert, { emissor: novo, arquivo: null, senha: '', aposCadastro: true })
      return
    }
    avisar('Emissor salvo.'); aberto.value = false; carregarEmissores()
  } catch (e) { falha(e) }
}
async function enviarCert() {
  if (!cert.arquivo) return
  const f = new FormData()
  f.append('arquivo', cert.arquivo); f.append('senha', cert.senha)
  try {
    const r = await api.upload(`/api/emissores/${cert.emissor.id}/certificado`, f)
    avisar(`Certificado aceito. Validade até ${dataBR(r.validade)}.`
      + (r.ie ? ` Inscrição estadual ${r.ie} conferida na SEFAZ.` : r.ie_erro ? ` IE não preenchida: ${r.ie_erro}` : '')
      + (r.credenciamento_confirmado?.length ? ` Credenciamento SEFAZ confirmado: ${r.credenciamento_confirmado.join(', ')}.` : ''))
    cert.emissor = null; cert.senha = ''; cert.arquivo = null; cert.aposCadastro = false; carregarEmissores()
  } catch (e) { falha(e) } finally { cert.senha = '' }
}
const hab = reactive<any>({ emissor: null, lista: [], modelo: '55', ambiente: 'simulado', serie: '1', credenciamento_confirmado: false,
  contingencia_autorizada: false, csc_id: '', csc: '', qrcode_versao: '2', prodSerie: '1', confirmacao: '' })
async function abrirHab(e: any) {
  hab.emissor = e
  try { hab.lista = await api.get(`/api/emissores/${e.id}/habilitacoes`) } catch (er) { falha(er) }
}
async function salvarHab() {
  try {
    await api.put(`/api/emissores/${hab.emissor.id}/habilitacoes`, { modelo: hab.modelo, ambiente: hab.ambiente, serie: hab.serie,
      credenciamento_confirmado: hab.credenciamento_confirmado, contingencia_autorizada: hab.contingencia_autorizada,
      csc_id: hab.csc_id || null, csc: hab.csc || null, qrcode_versao: hab.qrcode_versao })
    hab.csc = ''; avisar('Habilitação salva.'); abrirHab(hab.emissor)
  } catch (e) { falha(e) }
}
async function prodDfe(autorizar: boolean) {
  try {
    await api.post(`/api/emissores/${hab.emissor.id}/habilitacoes/producao`, { modelo: hab.modelo, serie: hab.prodSerie, autorizar, confirmacao: hab.confirmacao })
    avisar(autorizar ? 'Produção autorizada.' : 'Produção desautorizada.'); abrirHab(hab.emissor)
  } catch (e) { falha(e) }
}
async function producao(autorizar: boolean) {
  try {
    await api.post(`/api/emissores/${prod.emissor.id}/producao`, { autorizar, confirmacao: prod.confirmacao })
    avisar(autorizar ? 'Produção autorizada para o emissor.' : 'Produção desativada (documentos autorizados preservados).')
    prod.emissor = null; prod.confirmacao = ''; carregarEmissores()
  } catch (e) { falha(e) }
}

// Link "Corrigir em Cadastros" vindo da fila de emissão: abre o registro para edição
const rota = useRoute(), roteador = useRouter()
// vindo de um pedido de nota: /cadastros/emissores?novo=<cnpj> abre o cadastro já com o cartão CNPJ
watch(() => rota.query.novo, novo => {
  if (typeof novo !== 'string' || !novo || !pode.admin()) return
  editar(); form.cnpj = novo; consultarCnpj()
  roteador.replace({ query: { ...rota.query, novo: undefined } })
}, { immediate: true })
watch([emissores, () => rota.query.editar, () => rota.query.certificado], () => {
  const id = rota.query.editar
  const alvo = id && emissores.value.find((x: any) => x.id === id)
  if (alvo) { editar(alvo); roteador.replace({ query: {} }) }
  // alerta "Certificado de … vence" no Painel: abre o envio do certificado desse emissor
  const idCert = rota.query.certificado
  const alvoCert = idCert && emissores.value.find((x: any) => x.id === idCert)
  if (alvoCert) { cert.emissor = alvoCert; roteador.replace({ query: {} }) }
}, { immediate: true })
</script>

<template>
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Empresas emissoras" sub="Prestadores que emitem NFS-e, com regime, série da DPS, ambiente e certificado." icone="empresa">
      <template #acoes><button v-if="pode.admin()" class="ct-btn ct-btn--primary sm" @click="editar()"><Icon nome="mais" />Novo emissor</button></template>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Emissor</th><th>CNPJ</th><th>Município</th><th>Série</th><th>Ambiente</th><th>Certificado</th><th></th></tr></thead>
          <tbody>
            <tr v-for="e in emissores" :key="e.id">
              <td><b>{{ e.razao_social }}</b><br><small style="color:var(--ct-muted)">IM {{ e.inscricao_municipal || '—' }}</small></td>
              <td class="mono">{{ documentoBR(e.cnpj) }}</td>
              <td>{{ e.municipio_ibge }} / {{ e.uf }}</td>
              <td>{{ e.serie_dps }}</td>
              <td><span class="selo-amb" :class="e.ambiente">{{ AMBIENTE[e.ambiente] }}</span></td>
              <td>
                <span v-if="e.certificado" class="ct-chip st" :class="e.certificado.dias_restantes < 0 ? 'st-erro' : e.certificado.dias_restantes < 30 ? 'st-aviso' : 'st-ok'">
                  até {{ dataBR(e.certificado.validade) }}</span>
                <span v-else class="ct-chip st st-neutro">não enviado</span>
              </td>
              <td class="acoes">
                <template v-if="pode.admin()">
                  <button class="icone-btn" title="Editar" @click="editar(e)"><Icon nome="editar" /></button>
                  <button class="icone-btn ml-1" title="Certificado A1" @click="cert.emissor = e"><Icon nome="certificado" /></button>
                  <button class="icone-btn ml-1" title="Produção NFS-e" @click="prod.emissor = e"><Icon nome="cadeado" /></button>
                  <button v-if="moduloDfe()" class="icone-btn ml-1" title="Habilitações NF-e/NFC-e" @click="abrirHab(e)"><Icon nome="emissao" /></button>
                </template>
              </td>
            </tr>
            <tr v-if="!emissores.length"><td colspan="7" class="vazio">Nenhum emissor cadastrado.</td></tr>
          </tbody>
        </table>
      </div>
      <Aviso>Regime e enquadramento são <b>informados</b> pelo responsável fiscal — o sistema não infere tributação a partir do regime.</Aviso>
      <div v-if="moduloDfe() && pode.admin()" class="ct-fields mt-3">
        <div class="ct-field span-2"><label>Certificado para buscar a IE de empresas novas (Consulta Cadastro SEFAZ)</label>
          <div class="flex gap-2"><select v-model="consulente.issuer_id" class="ct-select"><option value="">Nenhum: só com o certificado da própria empresa</option>
            <option v-for="e in emissores.filter((x: any) => x.certificado)" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select>
            <button type="button" class="ct-btn sm" @click="salvarConsulente">Salvar</button></div>
          <span class="ajuda">A SEFAZ (MS ou SP) só responde à consulta com certificado A1 de emissor de NF-e. Empresa que ainda não enviou o certificado é consultada com este.</span></div>
      </div>
    </CtCard>
  </section>

  <Modal v-if="aberto" :titulo="form.id ? 'Editar emissor' : 'Novo emissor'" largo @fechar="aberto = false">
    <form @submit.prevent="salvar" @invalid.capture="avisarInvalido">
      <div class="ct-fields">
        <div class="ct-field span-2"><label>CNPJ</label>
          <div class="flex gap-2"><input v-model="form.cnpj" class="ct-input" required placeholder="00.000.000/0000-00" @input="aoDigitarCnpj" @keydown.enter.prevent="consultarCnpj(true)">
            <button type="button" class="ct-btn sm" :disabled="cartao.carregando || somenteCnpj(form.cnpj).length !== 14" title="Preencher com os dados do cartão CNPJ (Receita Federal)" @click="consultarCnpj(true)">{{ cartao.carregando ? 'Buscando…' : 'Buscar' }}</button></div>
          <span v-if="cartao.erro" class="ajuda" style="color:var(--ct-bad)">{{ cartao.erro }}</span>
          <span v-else class="ajuda">Ao digitar o CNPJ, os dados do cartão CNPJ são preenchidos.</span></div>
        <div class="ct-field span-2"><label>Razão social</label><input v-model="form.razao_social" class="ct-input" required></div>
        <div class="ct-field"><label>Nome fantasia</label><input v-model="form.nome_fantasia" class="ct-input"></div>
        <div v-if="cartao.dados" style="grid-column:1/-1">
          <Aviso :tipo="cartao.dados.situacao_cadastral && cartao.dados.situacao_cadastral !== 'ATIVA' ? 'warn' : 'info'">
            Situação cadastral: <b>{{ cartao.dados.situacao_cadastral || '—' }}</b><template v-if="cartao.dados.data_situacao_cadastral"> desde {{ dataBR(cartao.dados.data_situacao_cadastral) }}</template>
            · {{ cartao.dados.matriz_filial || '' }} {{ cartao.dados.natureza_juridica || '' }}<template v-if="cartao.dados.porte"> · porte {{ cartao.dados.porte }}</template>
            <template v-if="cartao.dados.cnae"> · CNAE {{ cartao.dados.cnae }} {{ cartao.dados.cnae_descricao || '' }}</template>
            <template v-if="cartao.dados.optante_simples !== null"> · Simples: {{ cartao.dados.optante_mei ? 'MEI' : cartao.dados.optante_simples ? 'optante' : 'não optante' }}</template>.
            Fonte: {{ cartao.dados.fonte }}. Inscrição municipal, IE e regime tributário não constam do cartão: confira com o contador.
          </Aviso></div>
        <div v-if="analise" class="atividades" style="grid-column:1/-1">
          <h3 class="font-extrabold mb-1">Atividades do cartão CNPJ</h3>
          <ul class="lista-ativ">
            <li v-for="a in analise.atividades" :key="a.cnae"><span class="mono">{{ a.cnae.replace(/^(\d{4})(\d)(\d{2})$/, '$1-$2/$3') }}</span>
              <span class="d">{{ a.descricao }}<small v-if="a.principal"> (principal)</small>
                <small v-if="a.servicos.length" style="color:var(--ct-muted)"> → {{ a.servicos.map((s: string) => s.slice(0, 2) + '.' + s.slice(2, 4)).join(', ') }}{{ a.origem === 'semelhanca' ? ' (por semelhança: confira)' : '' }}</small></span>
              <span class="ct-chip st" :class="TIPO[a.tipo]?.[1]">{{ TIPO[a.tipo]?.[0] || a.tipo }}</span></li>
          </ul>
          <p class="text-sm mt-2" style="color:var(--ct-muted)">Comércio e indústria (ICMS) emitem NF-e; varejo e alimentação também NFC-e; transporte intermunicipal de carga emite CT-e/MDF-e;
            demais serviços emitem NFS-e com o subitem da LC 116/2003. Não há tabela oficial CNAE × LC 116: as sugestões seguem a descrição oficial dos dois cadastros e devem ser conferidas.</p>
          <button v-if="form.id && analise.servicos_sugeridos.length" type="button" class="ct-btn sm mt-2" @click="atribuirSugeridos">Atribuir os {{ analise.servicos_sugeridos.length }} serviço(s) sugerido(s)</button>
        </div>
        <div class="ct-field span-2"><label>Modelos que este emissor vai emitir</label>
          <div class="flex gap-2" style="flex-wrap:wrap">
            <label v-for="m in MODELOS.filter(x => !x.dfe || moduloDfe())" :key="m.id" class="ct-check">
              <input v-model="modelos" type="checkbox" :value="m.id" :disabled="!!form.id"> {{ m.rotulo }}</label></div>
          <span v-if="form.id" class="ajuda">Emissor já salvo: habilitações DF-e ficam no botão "Habilitações" da lista.</span>
          <span v-else class="ajuda">Marcados pelo cartão CNPJ. NF-e/NFC-e/CT-e/MDF-e ficam habilitados no simulador e na homologação, com credenciamento SEFAZ a confirmar; produção continua exigindo autorização de administrador.</span></div>
        <div class="ct-field"><label>Inscrição municipal</label><input v-model="form.inscricao_municipal" class="ct-input">
          <label class="ct-check mt-1"><input v-model="form.enviar_im_prestador" type="checkbox" :disabled="!form.inscricao_municipal">
            Enviar a IM na nota</label>
          <span class="ajuda">Marque só se a IM estiver nas informações complementares do CNC NFS-e do município. Sem isso a SEFIN rejeita com E0120.</span></div>
        <div class="ct-field"><label>Município (código IBGE)</label><input v-model="form.municipio_ibge" class="ct-input" required pattern="\d{7}" title="7 dígitos" placeholder="5002704"></div>
        <div class="ct-field"><label>Nome do município</label><input v-model="form.municipio_nome" class="ct-input" placeholder="CAMPO GRANDE"></div>
        <div class="ct-field"><label>UF</label><input v-model="form.uf" class="ct-input" required maxlength="2"></div>
        <div class="ct-field"><label>Inscrição estadual (NF-e/NFC-e)</label>
          <div class="flex gap-2"><input v-model="form.inscricao_estadual" class="ct-input">
            <button v-if="moduloDfe()" type="button" class="ct-btn sm" :disabled="ieRes.carregando || somenteCnpj(form.cnpj).length !== 14" title="Consulta Cadastro da SEFAZ (contribuintes do ICMS)" @click="consultarIe">{{ ieRes.carregando ? 'Buscando…' : 'Buscar na SEFAZ' }}</button></div>
          <span v-if="ieRes.erro && semCertificado && !form.id" class="ajuda">Sem certificado ainda: ao salvar, o sistema pede o certificado A1 e busca a IE na SEFAZ logo em seguida.</span>
          <span v-else-if="ieRes.erro" class="ajuda" style="color:var(--ct-warn)">{{ ieRes.erro }}</span>
          <span v-else-if="ieRes.dados?.cadastros?.length" class="ajuda">{{ ieRes.dados.cadastros[0].situacao_texto }} · NF-e {{ ieRes.dados.cadastros[0].cred_nfe || '—' }}<template v-if="ieRes.dados.cadastros[0].regime_apuracao"> · {{ ieRes.dados.cadastros[0].regime_apuracao }}</template></span>
          <span v-else-if="analise?.precisa_ie" class="ajuda">Atividade de comércio/indústria/transporte: a IE é obrigatória para NF-e.</span></div>
        <div class="ct-field"><label>CRT (NF-e)</label><select v-model="form.crt" class="ct-select"><option value="">—</option>
          <option value="1">1 — Simples Nacional</option><option value="2">2 — SN excesso de sublimite</option><option value="3">3 — Regime normal</option><option value="4">4 — MEI</option></select></div>
        <div class="ct-field"><label>CNAE</label><input v-model="form.cnae" class="ct-input" pattern="\d{7}" title="7 dígitos, sem pontuação"></div>
        <div class="ct-field"><label>CEP</label><input v-model="form.cep" class="ct-input" pattern="\d{8}" title="8 números, sem traço" placeholder="somente números"></div>
        <div class="ct-field"><label>Logradouro</label><input v-model="form.logradouro" class="ct-input"></div>
        <div class="ct-field"><label>Número</label><input v-model="form.numero" class="ct-input"></div>
        <div class="ct-field"><label>Bairro</label><input v-model="form.bairro" class="ct-input"></div>
        <div class="ct-field"><label>Telefone</label><input v-model="form.telefone" class="ct-input"></div>
        <div class="ct-field"><label>E-mail</label><input v-model="form.email" class="ct-input" type="email"></div>
        <div class="ct-field"><label>Opção pelo Simples Nacional (opSimpNac)</label>
          <select v-model="form.op_simples_nacional" class="ct-select" required>
            <option value="">Selecione…</option><option value="1">1 — Não optante</option>
            <option value="2">2 — Optante MEI</option><option value="3">3 — Optante ME/EPP</option></select></div>
        <div v-if="form.op_simples_nacional === '3'" class="ct-field"><label>Regime de apuração SN (regApTribSN)</label>
          <select v-model="form.reg_ap_trib_sn" class="ct-select" required><option value="">Selecione…</option>
            <option value="1">1 — Federais e ISSQN pelo Simples</option><option value="2">2 — Federais pelo Simples, ISSQN por fora</option>
            <option value="3">3 — Federais e ISSQN por fora do Simples</option></select>
          <span class="ajuda">Obrigatório para ME/EPP (opSimpNac 3). Não vai na DPS de MEI nem de não optante.</span></div>
        <div v-if="form.op_simples_nacional === '2'" class="ct-field"><span class="ajuda">MEI: a DPS sai sem código de tributação municipal (a SEFIN rejeita com E0313) e sem regime de apuração.</span></div>
        <div v-if="form.op_simples_nacional === '3'" class="ct-field"><label>% aproximado dos tributos do Simples (pTotTribSN)</label>
          <input v-model="form.p_tot_trib_sn" class="ct-input num" inputmode="decimal" placeholder="ex.: 6,00" required>
          <span class="ajuda">Obrigatório para ME/EPP: a SEFIN recusa a DPS sem ele. Informe o percentual indicado pelo contador.</span></div>
        <div v-if="form.op_simples_nacional === '1'" class="ct-field span-2"><label>% aproximado dos tributos por esfera (pTotTrib)</label>
          <div class="grid-esferas">
            <input v-model="form.p_tot_trib_fed" class="ct-input num" inputmode="decimal" placeholder="Federal, ex.: 13,45" aria-label="% federal" required>
            <input v-model="form.p_tot_trib_est" class="ct-input num" inputmode="decimal" placeholder="Estadual, ex.: 0,00" aria-label="% estadual" required>
            <input v-model="form.p_tot_trib_mun" class="ct-input num" inputmode="decimal" placeholder="Municipal, ex.: 5,00" aria-label="% municipal" required>
          </div>
          <span class="ajuda">Não optante do Simples: a SEFIN recusa a DPS sem os três percentuais (E0713). Use os indicados pelo contador (ex.: tabela IBPT do serviço).</span></div>
        <div class="ct-field"><label>Regime especial (regEspTrib)</label><input v-model="form.reg_especial_trib" class="ct-input" maxlength="1"></div>
        <div class="ct-field"><label>Enquadramento (descrição)</label><input v-model="form.enquadramento" class="ct-input"></div>
        <div class="ct-field"><label>Série da DPS</label><input v-model="form.serie_dps" class="ct-input" required pattern="[0-9]{1,4}|[0-8][0-9]{4}" title="1 a 89999 (90000 a 99999 são reservadas)"></div>
        <div class="ct-field"><label>Ambiente</label>
          <select v-model="form.ambiente" class="ct-select">
            <option value="simulado">Simulado (sem rede)</option><option value="homologacao">Homologação (produção restrita)</option>
            <option v-if="form.ambiente === 'producao' || (!form.id && liberada.nfse)" value="producao">Produção</option></select>
          <span v-if="!form.id && form.ambiente === 'producao'" class="ajuda">O emissor já nasce autorizado em produção, por você. Depois de salvar, envie o certificado A1 e as notas já podem ser emitidas.</span></div>
        <label class="ct-check span-2"><input v-model="form.emissao_api_confirmada" type="checkbox">
          Confirmei que o município, o contribuinte, o regime e a competência permitem emissão via API do Emissor Nacional</label>
        <label class="ct-check"><input v-model="form.ativo" type="checkbox"> Ativo</label>
        <ServicosPrestados v-if="modelos.includes('NFSE') || form.id" :key="servKey" v-model:pendentes="servPendentes" :issuer-id="form.id" />
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary">Salvar</button><button type="button" class="ct-btn" @click="aberto = false">Cancelar</button></div>
    </form>
  </Modal>

  <Modal v-if="cert.emissor" titulo="Certificado A1" @fechar="cert.emissor = null">
    <p class="mb-3">Emissor: <b>{{ cert.emissor.razao_social }}</b></p>
    <Aviso v-if="cert.aposCadastro" class="mb-3">Emissor cadastrado. Agora importe o certificado A1: ele assina as notas<template v-if="!cert.emissor.inscricao_estadual && ['MS', 'SP'].includes(cert.emissor.uf)">
      e, logo após o envio, a inscrição estadual é buscada na SEFAZ-{{ cert.emissor.uf }} e preenchida no cadastro</template>. Se não tiver o arquivo agora, feche e envie depois pelo ícone de certificado na lista.</Aviso>
    <form @submit.prevent="enviarCert">
      <div class="ct-fields" style="grid-template-columns:1fr">
        <div class="ct-field"><label>Arquivo .pfx / .p12</label>
          <input class="ct-input" type="file" accept=".pfx,.p12" required @change="cert.arquivo = ($event.target as HTMLInputElement).files?.[0] || null"></div>
        <div class="ct-field"><label>Senha do certificado</label><CampoSenha v-model="cert.senha" autocomplete="off" required /></div>
      </div>
      <Aviso>O certificado e a senha são criptografados no servidor com a chave mestra e só são abertos pelo worker no momento da assinatura. Eles nunca voltam para o navegador.</Aviso>
      <div class="ct-actions mt-4"><button class="ct-btn ct-btn--primary">Enviar certificado</button></div>
    </form>
  </Modal>

  <Modal v-if="prod.emissor" titulo="Autorização de produção" @fechar="prod.emissor = null">
    <Aviso tipo="warn">Produção emite NFS-e com validade jurídica. Só autorize após o aceite fiscal e técnico da homologação e a validação municipal.</Aviso>
    <p class="my-4">Emissor <b>{{ prod.emissor.razao_social }}</b> — situação atual: <span class="selo-amb" :class="prod.emissor.ambiente">{{ AMBIENTE[prod.emissor.ambiente] }}</span></p>
    <div class="ct-field mb-4"><label>Para confirmar, digite o CNPJ (somente números)</label><input v-model="prod.confirmacao" class="ct-input" autocomplete="off"></div>
    <div class="ct-actions">
      <button class="ct-btn ct-btn--primary" :disabled="somenteCnpj(prod.confirmacao) !== prod.emissor.cnpj" @click="producao(true)">Autorizar produção</button>
      <button class="ct-btn perigo" @click="producao(false)">Desativar produção</button>
    </div>
    <p v-if="!prod.emissor.emissao_api_confirmada" class="text-sm mt-3" style="color:var(--ct-warn)">Antes, marque no cadastro do emissor a confirmação de emissão via API do Emissor Nacional no município.</p>
    <p class="text-sm mt-3" style="color:var(--ct-muted)">Programações criadas por administrador para emissor em produção já saem autorizadas; as antigas se autorizam em Cadastros › Programações.</p>
  </Modal>

  <Modal v-if="hab.emissor" :titulo="`Habilitações NF-e/NFC-e — ${hab.emissor.razao_social}`" largo @fechar="hab.emissor = null">
    <div class="ct-table-wrap mb-4"><table class="ct-table">
      <thead><tr><th>Modelo</th><th>Ambiente</th><th>Série</th><th>Credenciamento</th><th>CSC</th><th>Contingência</th><th>Produção</th></tr></thead>
      <tbody><tr v-for="h in hab.lista" :key="h.id"><td>{{ h.modelo }}</td><td>{{ AMBIENTE[h.ambiente] }}</td><td>{{ h.serie }}</td>
        <td>{{ h.credenciamento_confirmado ? 'confirmado' : 'pendente' }}</td><td>{{ h.modelo === '65' ? (h.csc_configurado ? 'configurado' : 'pendente') : '—' }}</td>
        <td>{{ h.contingencia_autorizada ? 'autorizada' : '—' }}</td><td>{{ h.ambiente === 'producao' ? (h.autorizado ? 'AUTORIZADA' : 'não') : '—' }}</td></tr>
        <tr v-if="!hab.lista.length"><td colspan="7" class="vazio">Nenhuma habilitação. No ambiente simulado a série padrão é 1.</td></tr></tbody></table></div>
    <form @submit.prevent="salvarHab"><div class="ct-fields">
      <div class="ct-field"><label>Modelo</label><select v-model="hab.modelo" class="ct-select"><option value="55">NF-e 55</option><option value="65">NFC-e 65</option></select></div>
      <div class="ct-field"><label>Ambiente</label><select v-model="hab.ambiente" class="ct-select"><option value="simulado">Simulado</option><option value="homologacao">Homologação</option></select></div>
      <div class="ct-field"><label>Série</label><input v-model="hab.serie" class="ct-input" pattern="\d{1,3}"></div>
      <label class="ct-check span-2"><input v-model="hab.credenciamento_confirmado" type="checkbox"> Credenciamento na SEFAZ da UF do emissor confirmado para este modelo/ambiente</label>
      <template v-if="hab.modelo === '65'">
        <div class="ct-field"><label>ID do CSC</label><input v-model="hab.csc_id" class="ct-input" pattern="\d{1,6}"></div>
        <div class="ct-field"><label>CSC (não é exibido depois)</label><input v-model="hab.csc" class="ct-input" type="password" autocomplete="off"></div>
        <div class="ct-field"><label>Versão do QR Code</label><select v-model="hab.qrcode_versao" class="ct-select"><option value="2">2</option></select></div>
        <label class="ct-check"><input v-model="hab.contingencia_autorizada" type="checkbox"> Contingência offline autorizada</label>
      </template>
    </div><div class="ct-actions"><button class="ct-btn ct-btn--primary">Salvar habilitação</button></div></form>
    <h3 class="font-extrabold mt-5 mb-2" style="color:var(--ct-bad)">Produção ({{ hab.modelo === '55' ? 'NF-e' : 'NFC-e' }})</h3>
    <Aviso tipo="warn">Exige: homologação comprovada na matriz de capacidades, homologação do emissor confirmada, APP_ENV=producao e DFE_PRODUCAO_HABILITADA=true.</Aviso>
    <div class="ct-fields mt-3"><div class="ct-field"><label>Série de produção</label><input v-model="hab.prodSerie" class="ct-input"></div>
      <div class="ct-field"><label>Digite o CNPJ para confirmar</label><input v-model="hab.confirmacao" class="ct-input" autocomplete="off"></div></div>
    <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="somenteCnpj(hab.confirmacao) !== hab.emissor.cnpj" @click="prodDfe(true)">Autorizar produção</button>
      <button class="ct-btn perigo" @click="prodDfe(false)">Desautorizar</button></div>
  </Modal>
</template>

<style scoped>
.grid-esferas { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px }
.lista-ativ { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px }
.lista-ativ li { display: flex; gap: 10px; align-items: center; padding: 6px 10px; border: 1px solid var(--ct-line, #e2e8e4); border-radius: 10px; font-size: 14px }
.lista-ativ .mono { flex: none; font-weight: 700 }
.lista-ativ .d { flex: 1 }
.atividades { border-top: 1px solid var(--ct-line, #e2e8e4); padding-top: 12px }
</style>

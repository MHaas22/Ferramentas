<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Modal from '../../components/Modal.vue'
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
  emissao_api_confirmada: false, enviar_im_prestador: false, ativo: true })
const form = reactive<any>(vazio())
const aberto = ref(false)
const cert = reactive({ emissor: null as any, arquivo: null as File | null, senha: '' })
const prod = reactive({ emissor: null as any, confirmacao: '' })

function editar(e?: any) {
  Object.assign(form, vazio(), e ? Object.fromEntries(Object.entries(e).map(([k, v]) => [k, v ?? ''])) : {})
  cartao.dados = null; cartao.erro = ''; cartao.ultimo = ''; servPendentes.value = []
  aberto.value = true
}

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
    cartao.dados = d
    avisar(n ? `Dados do cartão CNPJ preenchidos (${n} campos). Confira antes de salvar.` : 'Cartão CNPJ consultado: nada a alterar.')
  } catch (e: any) {
    cartao.dados = null; cartao.erro = e?.message || 'Não foi possível consultar o CNPJ.'
  } finally { cartao.carregando = false }
}
function aoDigitarCnpj() {
  if (!form.id && somenteCnpj(form.cnpj).length === 14) consultarCnpj()
}
// Numeração da DPS: só avança (ex.: a empresa já emitiu pelo Emissor Nacional e o nº 1 dá E0014)
const numer = reactive<Record<string, string>>({ producao: '', homologacao: '' })
async function avancarNumeracao(ambiente: string) {
  try {
    const r = await api.post(`/api/emissores/${form.id}/numeracao`, { ambiente, proximo_numero: Number(numer[ambiente]) })
    const item = (form.numeracao_dps || []).find((n: any) => n.ambiente === ambiente)
    if (item) item.proximo = r.proximo
    numer[ambiente] = ''
    avisar(`Próximo número da DPS (${AMBIENTE[ambiente]}, série ${r.serie}): ${r.proximo}.`)
    carregarEmissores()
  } catch (e) { falha(e) }
}

async function salvar() {
  const body: any = { ...form }
  for (const k of ['nome_fantasia', 'inscricao_municipal', 'cep', 'logradouro', 'numero', 'complemento', 'bairro', 'telefone', 'email', 'reg_ap_trib_sn', 'enquadramento', 'municipio_nome', 'inscricao_estadual', 'crt', 'cnae', 'p_tot_trib_sn'])
    if (body[k] === '') body[k] = null
  if (body.p_tot_trib_sn) body.p_tot_trib_sn = String(body.p_tot_trib_sn).replace(',', '.')
  delete body.id; delete body.certificado; delete body.numeracao_dps
  try {
    if (form.id) await api.put(`/api/emissores/${form.id}`, body)
    else {
      const novo = await api.post('/api/emissores', body)
      if (servPendentes.value.length)
        await api.post('/api/lista-nacional/servicos/carregar', { issuer_id: novo.id, codigos: servPendentes.value.map(p => p.codigo) })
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
    avisar(`Certificado aceito. Validade até ${dataBR(r.validade)}.`)
    cert.emissor = null; cert.senha = ''; cert.arquivo = null; carregarEmissores()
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
watch([emissores, () => rota.query.editar], () => {
  const id = rota.query.editar
  const alvo = id && emissores.value.find((x: any) => x.id === id)
  if (alvo) { editar(alvo); roteador.replace({ query: {} }) }
})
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
        <div class="ct-field"><label>Inscrição municipal</label><input v-model="form.inscricao_municipal" class="ct-input">
          <label class="ct-check mt-1"><input v-model="form.enviar_im_prestador" type="checkbox" :disabled="!form.inscricao_municipal">
            Enviar a IM na nota</label>
          <span class="ajuda">Marque só se a IM estiver nas informações complementares do CNC NFS-e do município. Sem isso a SEFIN rejeita com E0120.</span></div>
        <div class="ct-field"><label>Município (código IBGE)</label><input v-model="form.municipio_ibge" class="ct-input" required pattern="\d{7}" title="7 dígitos" placeholder="5002704"></div>
        <div class="ct-field"><label>Nome do município</label><input v-model="form.municipio_nome" class="ct-input" placeholder="CAMPO GRANDE"></div>
        <div class="ct-field"><label>UF</label><input v-model="form.uf" class="ct-input" required maxlength="2"></div>
        <div class="ct-field"><label>Inscrição estadual (NF-e/NFC-e)</label><input v-model="form.inscricao_estadual" class="ct-input"></div>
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
          <select v-model="form.reg_ap_trib_sn" class="ct-select"><option value="">Não se aplica</option>
            <option value="1">1 — Federais e ISSQN pelo Simples</option><option value="2">2 — Federais pelo Simples, ISSQN por fora</option>
            <option value="3">3 — Federais e ISSQN por fora do Simples</option></select>
          <span class="ajuda">Obrigatório para ME/EPP (opSimpNac 3). Não vai na DPS de MEI nem de não optante.</span></div>
        <div v-if="form.op_simples_nacional === '2'" class="ct-field"><span class="ajuda">MEI: a DPS sai sem código de tributação municipal (a SEFIN rejeita com E0313) e sem regime de apuração.</span></div>
        <div v-if="form.op_simples_nacional === '3'" class="ct-field"><label>% aproximado dos tributos do Simples (pTotTribSN)</label>
          <input v-model="form.p_tot_trib_sn" class="ct-input num" inputmode="decimal" placeholder="ex.: 6,00" required>
          <span class="ajuda">Obrigatório para ME/EPP: a SEFIN recusa a DPS sem ele. Informe o percentual indicado pelo contador.</span></div>
        <div class="ct-field"><label>Regime especial (regEspTrib)</label><input v-model="form.reg_especial_trib" class="ct-input" maxlength="1"></div>
        <div class="ct-field"><label>Enquadramento (descrição)</label><input v-model="form.enquadramento" class="ct-input"></div>
        <div class="ct-field"><label>Série da DPS</label><input v-model="form.serie_dps" class="ct-input" required pattern="[0-9]{1,4}|[0-8][0-9]{4}" title="1 a 89999 (90000 a 99999 são reservadas)"></div>
        <div class="ct-field"><label>Ambiente</label>
          <select v-model="form.ambiente" class="ct-select">
            <option value="simulado">Simulado (sem rede)</option><option value="homologacao">Homologação (produção restrita)</option>
            <option v-if="form.ambiente === 'producao'" value="producao">Produção</option></select></div>
        <label class="ct-check span-2"><input v-model="form.emissao_api_confirmada" type="checkbox">
          Confirmei que o município, o contribuinte, o regime e a competência permitem emissão via API do Emissor Nacional</label>
        <label class="ct-check"><input v-model="form.ativo" type="checkbox"> Ativo</label>
        <div v-if="form.id && form.numeracao_dps" class="span-2 numeracao">
          <b>Numeração da DPS</b>
          <p class="ajuda">Se a empresa já emitiu notas por outro sistema (por exemplo, o Emissor Nacional) nesta série, informe o próximo número livre. Senão a SEFIN recusa com E0014. A numeração só avança e fica registrada na auditoria.</p>
          <div v-for="n in form.numeracao_dps" :key="n.ambiente" class="numeracao-linha">
            <span>{{ AMBIENTE[n.ambiente] }} · série {{ n.serie }}: próximo nº <b>{{ n.proximo }}</b></span>
            <input v-model="numer[n.ambiente]" class="ct-input num" inputmode="numeric" :placeholder="`maior que ${n.proximo - 1}`" style="max-width:160px">
            <button type="button" class="ct-btn sm" :disabled="!numer[n.ambiente] || Number(numer[n.ambiente]) <= n.proximo" @click="avancarNumeracao(n.ambiente)">Avançar</button>
          </div>
          <p class="ajuda">Para trocar a série, altere o campo "Série da DPS" acima e salve: a nova série começa no nº 1.</p>
        </div>
        <ServicosPrestados v-model:pendentes="servPendentes" :issuer-id="form.id" />
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary">Salvar</button><button type="button" class="ct-btn" @click="aberto = false">Cancelar</button></div>
    </form>
  </Modal>

  <Modal v-if="cert.emissor" titulo="Certificado A1" @fechar="cert.emissor = null">
    <p class="mb-3">Emissor: <b>{{ cert.emissor.razao_social }}</b></p>
    <form @submit.prevent="enviarCert">
      <div class="ct-fields" style="grid-template-columns:1fr">
        <div class="ct-field"><label>Arquivo .pfx / .p12</label>
          <input class="ct-input" type="file" accept=".pfx,.p12" required @change="cert.arquivo = ($event.target as HTMLInputElement).files?.[0] || null"></div>
        <div class="ct-field"><label>Senha do certificado</label><input v-model="cert.senha" class="ct-input" type="password" autocomplete="off" required></div>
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
      <button class="ct-btn ct-btn--primary" :disabled="prod.confirmacao !== prod.emissor.cnpj" @click="producao(true)">Autorizar produção</button>
      <button class="ct-btn perigo" @click="producao(false)">Desativar produção</button>
    </div>
    <p class="text-sm mt-3" style="color:var(--ct-muted)">Cada programação também precisa de autorização própria em Recorrências. O servidor precisa estar com APP_ENV=producao e NFSE_PRODUCAO_HABILITADA=true.</p>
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
      <label class="ct-check span-2"><input v-model="hab.credenciamento_confirmado" type="checkbox"> Credenciamento na SEFAZ-MS confirmado para este modelo/ambiente</label>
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
    <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="hab.confirmacao !== hab.emissor.cnpj" @click="prodDfe(true)">Autorizar produção</button>
      <button class="ct-btn perigo" @click="prodDfe(false)">Desautorizar</button></div>
  </Modal>
</template>

<style scoped>
.numeracao { border: 1px solid var(--ct-line); border-radius: 10px; padding: 10px 12px }
.numeracao-linha { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 6px }
</style>

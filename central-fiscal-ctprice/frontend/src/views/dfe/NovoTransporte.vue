<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import { useEmissores } from '../../comum'
import { AMBIENTE, UFS, brl, lerNumero } from '../../format'
import { avisar, falha } from '../../store'

/* CT-e (57), CT-e OS (67) e MDF-e (58), modal rodoviário. Os campos seguem fiscal/transporte/xml.py. */
const router = useRouter()
const { emissores } = useEmissores()
const issuer_id = ref(''), modelo = ref('57'), info = ref('')
watch(emissores, v => { if (!issuer_id.value && v.length) issuer_id.value = v[0].id }, { immediate: true })
const emissor = computed(() => emissores.value.find(e => e.id === issuer_id.value))

const endereco = () => ({ logradouro: '', numero: '', bairro: '', municipio_ibge: '', municipio_nome: '', uf: 'MS', cep: '' })
const pessoa = () => ({ documento: '', ie: '', nome: '', endereco: endereco() })
const cte = reactive<any>({
  cfop: '', toma: '0', natureza: '', mun_ini: { cod: '', nome: '', uf: 'MS' }, mun_fim: { cod: '', nome: '', uf: 'MS' },
  remetente: pessoa(), destinatario: pessoa(), tomador: pessoa(), valor_prestacao: '',
  icms: { cst: '00', base: '', aliquota: '' }, carga: { valor: '', produto: '', unid: '01', tipo: 'PESO BRUTO', qtd: '' },
  nfes: '', rntrc: '', descricao_servico: '', placa: '', taf: '',
})
const md = reactive<any>({
  tp_emit: '1', uf_ini: 'MS', uf_fim: 'MS', percurso: '', mun_carrega: { cod: '', nome: '' },
  descarga: { cod: '', nome: '', ctes: '', nfes: '' }, rntrc: '',
  veiculo: { placa: '', tara: '', cap_kg: '', tp_rod: '02', tp_car: '02', uf: 'MS', renavam: '' },
  condutor: { nome: '', cpf: '' }, carga: { valor: '', unid: '01', qtd: '' },
  produto: { tipo_carga: '05', descricao: '', ncm: '' },
})
const partes = computed(() => modelo.value === '57'
  ? [['remetente', 'Remetente'], ['destinatario', 'Destinatário']] : [['tomador', 'Tomador do serviço']])

const so = (t: string) => (t || '').replace(/\D/g, '')
const chaves = (t: string) => (t || '').split(/[\s,;]+/).map(so).filter(Boolean)
const dec = (t: string, campo: string, casas = 2) => lerNumero(t, campo, casas) ?? ''
const limpaPessoa = (p: any) => ({ ...p, documento: so(p.documento), ie: so(p.ie) || undefined,
  endereco: { ...p.endereco, cep: so(p.endereco.cep) } })

function corpo(): any {
  if (modelo.value === '58') {
    return {
      tp_emit: md.tp_emit, uf_ini: md.uf_ini, uf_fim: md.uf_fim, rntrc: so(md.rntrc) || undefined,
      percurso: md.percurso.split(/[\s,;]+/).map((u: string) => u.trim().toUpperCase()).filter(Boolean),
      mun_carrega: [{ ...md.mun_carrega }],
      descarga: [{ cod: md.descarga.cod, nome: md.descarga.nome, ctes: chaves(md.descarga.ctes), nfes: chaves(md.descarga.nfes) }],
      veiculo: { ...md.veiculo, placa: md.veiculo.placa.toUpperCase(), renavam: md.veiculo.renavam || undefined },
      condutores: [{ nome: md.condutor.nome, cpf: so(md.condutor.cpf) }],
      carga: { valor: dec(md.carga.valor, 'Valor da carga'), unid: md.carga.unid, qtd: dec(md.carga.qtd, 'Quantidade da carga', 4) },
      produto_predominante: { ...md.produto, ncm: so(md.produto.ncm) || undefined },
    }
  }
  const base: any = {
    cfop: so(cte.cfop), natureza: cte.natureza || undefined, mun_ini: { ...cte.mun_ini }, mun_fim: { ...cte.mun_fim },
    valor_prestacao: dec(cte.valor_prestacao, 'Valor da prestação'), rntrc: so(cte.rntrc),
    icms: cte.icms.cst === '00' ? { cst: '00', base: dec(cte.icms.base, 'Base do ICMS'), aliquota: dec(cte.icms.aliquota, 'Alíquota do ICMS') } : { cst: cte.icms.cst },
  }
  if (modelo.value === '67') {
    return { ...base, tomador: limpaPessoa(cte.tomador), descricao_servico: cte.descricao_servico,
      placa: cte.placa.toUpperCase(), taf: so(cte.taf) || undefined }
  }
  return { ...base, toma: cte.toma, remetente: limpaPessoa(cte.remetente), destinatario: limpaPessoa(cte.destinatario),
    carga: { valor: dec(cte.carga.valor, 'Valor da carga'), produto: cte.carga.produto,
      quantidades: cte.carga.qtd ? [{ unid: cte.carga.unid, tipo: cte.carga.tipo, qtd: dec(cte.carga.qtd, 'Quantidade da carga', 4) }] : [] },
    nfes: chaves(cte.nfes) }
}

const res = ref<any>(null)
async function criar() {
  try {
    res.value = await api.post('/api/transporte', { issuer_id: issuer_id.value, modelo: modelo.value,
      info_adicional: info.value || null, transporte: corpo() })
    avisar('Rascunho criado. Revise e envie para aprovação.')
  } catch (e) { falha(e) }
}
async function enviar() {
  try { await api.post(`/api/dfe/${res.value.id}/enviar-aprovacao`); avisar('Enviado para aprovação.'); router.push('/dfe/documentos') }
  catch (e) { falha(e) }
}
</script>

<template>
  <section class="ct-grid ct-grid--wide">
    <CtCard titulo="Novo CT-e, CT-e OS ou MDF-e" sub="Modal rodoviário. Rascunho → aprovação → transmissão pelo worker, com as mesmas travas da NF-e." icone="emissao">
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label><select v-model="issuer_id" class="ct-select">
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }} ({{ AMBIENTE[e.ambiente] }})</option></select></div>
        <div class="ct-field"><label>Documento</label><select v-model="modelo" class="ct-select">
          <option value="57">CT-e (57) — carga</option><option value="67">CT-e OS (67) — outros serviços</option>
          <option value="58">MDF-e (58) — manifesto</option></select></div>
      </div>

      <!-- ===================== CT-e / CT-e OS -->
      <template v-if="modelo !== '58'">
        <h3 class="secao">Prestação</h3>
        <div class="ct-fields">
          <div class="ct-field"><label>CFOP</label><input v-model="cte.cfop" class="ct-input num" maxlength="4" inputmode="numeric" placeholder="6353"></div>
          <div v-if="modelo === '57'" class="ct-field"><label>Tomador do serviço</label><select v-model="cte.toma" class="ct-select">
            <option value="0">Remetente</option><option value="3">Destinatário</option></select></div>
          <div class="ct-field"><label>Valor da prestação (R$)</label><input v-model="cte.valor_prestacao" class="ct-input num" inputmode="decimal" placeholder="0,00"></div>
          <div class="ct-field"><label>RNTRC (8 dígitos)</label><input v-model="cte.rntrc" class="ct-input num" maxlength="8" inputmode="numeric"></div>
          <div class="ct-field span-2"><label>Natureza (opcional)</label><input v-model="cte.natureza" class="ct-input" maxlength="60" placeholder="PRESTACAO DE SERVICO DE TRANSPORTE"></div>
        </div>
        <div class="ct-fields">
          <template v-for="k in ['mun_ini', 'mun_fim']" :key="k">
            <div class="ct-field"><label>{{ k === 'mun_ini' ? 'Início' : 'Fim' }}: município IBGE</label><input v-model="cte[k].cod" class="ct-input num" maxlength="7" inputmode="numeric"></div>
            <div class="ct-field"><label>Nome do município</label><input v-model="cte[k].nome" class="ct-input"></div>
            <div class="ct-field"><label>UF</label><select v-model="cte[k].uf" class="ct-select"><option v-for="u in UFS" :key="u">{{ u }}</option></select></div>
          </template>
        </div>
        <h3 class="secao">ICMS</h3>
        <div class="ct-fields">
          <div class="ct-field"><label>Situação tributária</label><select v-model="cte.icms.cst" class="ct-select">
            <option value="00">00 — Tributação normal</option><option value="40">40 — Isenta</option><option value="41">41 — Não tributada</option>
            <option value="51">51 — Diferimento</option><option value="SN">Simples Nacional</option></select></div>
          <template v-if="cte.icms.cst === '00'">
            <div class="ct-field"><label>Base de cálculo (R$)</label><input v-model="cte.icms.base" class="ct-input num" inputmode="decimal"></div>
            <div class="ct-field"><label>Alíquota (%)</label><input v-model="cte.icms.aliquota" class="ct-input num" inputmode="decimal"></div>
          </template>
        </div>
        <Aviso tipo="warn">Informe CST, base e alíquota conforme a orientação do responsável fiscal. A Central não presume tributação de frete.</Aviso>

        <template v-for="[k, rot] in partes" :key="k">
          <h3 class="secao">{{ rot }}</h3>
          <div class="ct-fields">
            <div class="ct-field"><label>CPF/CNPJ</label><input v-model="cte[k].documento" class="ct-input num"></div>
            <div class="ct-field"><label>Inscrição estadual</label><input v-model="cte[k].ie" class="ct-input num"></div>
            <div class="ct-field span-2"><label>Nome / razão social</label><input v-model="cte[k].nome" class="ct-input" maxlength="60"></div>
            <div class="ct-field span-2"><label>Logradouro</label><input v-model="cte[k].endereco.logradouro" class="ct-input"></div>
            <div class="ct-field"><label>Número</label><input v-model="cte[k].endereco.numero" class="ct-input"></div>
            <div class="ct-field"><label>Bairro</label><input v-model="cte[k].endereco.bairro" class="ct-input"></div>
            <div class="ct-field"><label>Município IBGE</label><input v-model="cte[k].endereco.municipio_ibge" class="ct-input num" maxlength="7"></div>
            <div class="ct-field"><label>Município</label><input v-model="cte[k].endereco.municipio_nome" class="ct-input"></div>
            <div class="ct-field"><label>UF</label><select v-model="cte[k].endereco.uf" class="ct-select"><option v-for="u in UFS" :key="u">{{ u }}</option></select></div>
            <div class="ct-field"><label>CEP</label><input v-model="cte[k].endereco.cep" class="ct-input num" maxlength="9"></div>
          </div>
        </template>

        <template v-if="modelo === '57'">
          <h3 class="secao">Carga e documentos</h3>
          <div class="ct-fields">
            <div class="ct-field span-2"><label>Produto predominante</label><input v-model="cte.carga.produto" class="ct-input" maxlength="60"></div>
            <div class="ct-field"><label>Valor da carga (R$)</label><input v-model="cte.carga.valor" class="ct-input num" inputmode="decimal"></div>
            <div class="ct-field"><label>Unidade</label><select v-model="cte.carga.unid" class="ct-select">
              <option value="00">M3</option><option value="01">KG</option><option value="02">TON</option><option value="03">UNIDADE</option>
              <option value="04">LITROS</option><option value="05">MMBTU</option></select></div>
            <div class="ct-field"><label>Tipo de medida</label><input v-model="cte.carga.tipo" class="ct-input" maxlength="20"></div>
            <div class="ct-field"><label>Quantidade</label><input v-model="cte.carga.qtd" class="ct-input num" inputmode="decimal"></div>
            <div class="ct-field span-2"><label>Chaves das NF-e transportadas (uma por linha)</label>
              <textarea v-model="cte.nfes" class="ct-input mono" rows="3"></textarea></div>
          </div>
        </template>
        <template v-else>
          <h3 class="secao">Serviço</h3>
          <div class="ct-fields">
            <div class="ct-field span-2"><label>Descrição do serviço</label><input v-model="cte.descricao_servico" class="ct-input" maxlength="30"></div>
            <div class="ct-field"><label>Placa do veículo</label><input v-model="cte.placa" class="ct-input" maxlength="7"></div>
            <div class="ct-field"><label>TAF (fretamento, opcional)</label><input v-model="cte.taf" class="ct-input num" maxlength="12"></div>
          </div>
        </template>
      </template>

      <!-- ===================== MDF-e -->
      <template v-else>
        <h3 class="secao">Percurso</h3>
        <div class="ct-fields">
          <div class="ct-field"><label>Emitente</label><select v-model="md.tp_emit" class="ct-select">
            <option value="1">1 — Prestador de serviço de transporte</option><option value="2">2 — Carga própria</option></select></div>
          <div class="ct-field"><label>UF início</label><select v-model="md.uf_ini" class="ct-select"><option v-for="u in UFS" :key="u">{{ u }}</option></select></div>
          <div class="ct-field"><label>UF fim</label><select v-model="md.uf_fim" class="ct-select"><option v-for="u in UFS" :key="u">{{ u }}</option></select></div>
          <div class="ct-field"><label>UFs de percurso (opcional)</label><input v-model="md.percurso" class="ct-input" placeholder="PR, SP"></div>
          <div class="ct-field"><label>Carregamento: município IBGE</label><input v-model="md.mun_carrega.cod" class="ct-input num" maxlength="7"></div>
          <div class="ct-field"><label>Município de carregamento</label><input v-model="md.mun_carrega.nome" class="ct-input"></div>
          <div class="ct-field"><label>Descarga: município IBGE</label><input v-model="md.descarga.cod" class="ct-input num" maxlength="7"></div>
          <div class="ct-field"><label>Município de descarga</label><input v-model="md.descarga.nome" class="ct-input"></div>
          <div class="ct-field span-2"><label>Chaves de CT-e (uma por linha)</label><textarea v-model="md.descarga.ctes" class="ct-input mono" rows="2"></textarea></div>
          <div class="ct-field span-2"><label>Chaves de NF-e (carga própria)</label><textarea v-model="md.descarga.nfes" class="ct-input mono" rows="2"></textarea></div>
        </div>
        <h3 class="secao">Veículo e condutor</h3>
        <div class="ct-fields">
          <div class="ct-field"><label>Placa</label><input v-model="md.veiculo.placa" class="ct-input" maxlength="7"></div>
          <div class="ct-field"><label>Tara (kg)</label><input v-model="md.veiculo.tara" class="ct-input num" inputmode="numeric"></div>
          <div class="ct-field"><label>Capacidade (kg)</label><input v-model="md.veiculo.cap_kg" class="ct-input num" inputmode="numeric"></div>
          <div class="ct-field"><label>UF do veículo</label><select v-model="md.veiculo.uf" class="ct-select"><option v-for="u in UFS" :key="u">{{ u }}</option></select></div>
          <div class="ct-field"><label>Rodado</label><select v-model="md.veiculo.tp_rod" class="ct-select">
            <option value="01">Truck</option><option value="02">Toco</option><option value="03">Cavalo mecânico</option><option value="04">VAN</option>
            <option value="05">Utilitário</option><option value="06">Outros</option></select></div>
          <div class="ct-field"><label>Carroceria</label><select v-model="md.veiculo.tp_car" class="ct-select">
            <option value="00">Não aplicável</option><option value="01">Aberta</option><option value="02">Fechada/Baú</option>
            <option value="03">Granelera</option><option value="04">Porta container</option><option value="05">Sider</option></select></div>
          <div class="ct-field"><label>RNTRC</label><input v-model="md.rntrc" class="ct-input num" maxlength="8"></div>
          <div class="ct-field"><label>Condutor</label><input v-model="md.condutor.nome" class="ct-input" maxlength="60"></div>
          <div class="ct-field"><label>CPF do condutor</label><input v-model="md.condutor.cpf" class="ct-input num" maxlength="14"></div>
        </div>
        <h3 class="secao">Carga</h3>
        <div class="ct-fields">
          <div class="ct-field"><label>Valor total (R$)</label><input v-model="md.carga.valor" class="ct-input num" inputmode="decimal"></div>
          <div class="ct-field"><label>Unidade</label><select v-model="md.carga.unid" class="ct-select"><option value="01">KG</option><option value="02">TON</option></select></div>
          <div class="ct-field"><label>Peso bruto</label><input v-model="md.carga.qtd" class="ct-input num" inputmode="decimal"></div>
          <div class="ct-field"><label>Tipo de carga</label><select v-model="md.produto.tipo_carga" class="ct-select">
            <option value="01">Granel sólido</option><option value="02">Granel líquido</option><option value="03">Frigorificada</option>
            <option value="04">Conteinerizada</option><option value="05">Carga geral</option><option value="06">Neogranel</option>
            <option value="07">Perigosa (granel sólido)</option><option value="08">Perigosa (granel líquido)</option>
            <option value="09">Perigosa (frigorificada)</option><option value="10">Perigosa (conteinerizada)</option><option value="11">Perigosa (carga geral)</option></select></div>
          <div class="ct-field"><label>Produto predominante</label><input v-model="md.produto.descricao" class="ct-input" maxlength="120"></div>
          <div class="ct-field"><label>NCM (opcional)</label><input v-model="md.produto.ncm" class="ct-input num" maxlength="8"></div>
        </div>
      </template>

      <div class="ct-field mt-3 mb-4"><label>Observações</label><textarea v-model="info" class="ct-input" rows="2" maxlength="2000"></textarea></div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="!issuer_id" @click="criar"><Icon nome="check" />Criar rascunho</button></div>
      <Aviso v-if="emissor && (!emissor.inscricao_estadual || !emissor.municipio_nome)" tipo="warn">
        O emissor precisa de inscrição estadual, município e endereço completo (Cadastros › Emissores).</Aviso>
    </CtCard>

    <CtCard v-if="res" titulo="Rascunho criado" :sub="`${res.natureza_operacao}`" icone="check">
      <div class="ct-total"><span>{{ modelo === '58' ? 'Valor da carga' : 'Valor da prestação' }}</span><b>{{ brl(res.valor_total) }}</b></div>
      <div class="ct-actions mt-4"><button class="ct-btn ct-btn--primary" @click="enviar">Enviar para aprovação</button></div>
      <Aviso>DACTE e DAMDFE ainda não são gerados pela Central: após a autorização, baixe o XML autorizado.</Aviso>
    </CtCard>
  </section>
</template>

<style scoped>
.secao { font-weight: 800; color: var(--ct-green-900); margin: 18px 0 8px; }
</style>

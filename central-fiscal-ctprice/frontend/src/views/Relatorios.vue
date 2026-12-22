<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { api, baixar, qs } from '../api'
import CtCard from '../components/CtCard.vue'
import Icon from '../components/Icon.vue'
import StatusChip from '../components/StatusChip.vue'
import VerNota from '../components/VerNota.vue'
import { useEmissores } from '../comum'
import { AMBIENTE, brl, competenciaBR, dataHoraBR, documentoBR, temNotaParaVer } from '../format'
import { falha, moduloDfe, pode } from '../store'
import RelatoriosDfe from './RelatoriosDfe.vue'
const aba = ref<'nfse' | 'dfe'>('nfse')

const { emissores } = useEmissores()
const hoje = new Date()
const mes = `${hoje.getFullYear()}-${String(hoje.getMonth() + 1).padStart(2, '0')}`
const f = reactive({ issuer_id: '', competencia_de: mes, competencia_ate: mes, cliente: '', status: '', ambiente: '' })
const r = ref<any>(null)
const verNota = ref<any>(null)
const params = () => qs({ ...f, competencia_de: f.competencia_de ? f.competencia_de + '-01' : '', competencia_ate: f.competencia_ate ? f.competencia_ate + '-01' : '' })
let t: number | undefined
watch(f, () => { clearTimeout(t); t = window.setTimeout(async () => { try { r.value = await api.get('/api/relatorios/documentos' + params()) } catch (e) { falha(e) } }, 250) }, { deep: true, immediate: true })
const exp = (fmt: string) => baixar(`/api/relatorios/documentos.${fmt}` + params(), `relatorio-nfse.${fmt}`).catch(falha)
const zip = () => baixar('/api/relatorios/documentos-zip' + params(), 'documentos-nfse.zip').catch(falha)
</script>

<template>
  <div class="sub-abas" role="tablist"><button class="sub-aba" role="tab" :aria-selected="aba === 'nfse'" @click="aba = 'nfse'"><Icon nome="recorrencia" />NFS-e</button>
    <button v-if="moduloDfe()" class="sub-aba" role="tab" :aria-selected="aba === 'dfe'" @click="aba = 'dfe'"><Icon nome="emissao" />NF-e / NFC-e e contábil</button></div>
  <RelatoriosDfe v-if="aba === 'dfe'" />
  <template v-else>
  <section class="ct-grid ct-grid--wide">
    <CtCard titulo="Filtros" sub="Empresa, competência, cliente e situação." icone="busca">
      <div class="ct-fields">
        <div class="ct-field span-2"><label>Emissor</label><select v-model="f.issuer_id" class="ct-select"><option value="">Todos</option>
          <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Competência de</label><input v-model="f.competencia_de" class="ct-input" type="month"></div>
        <div class="ct-field"><label>até</label><input v-model="f.competencia_ate" class="ct-input" type="month"></div>
        <div class="ct-field"><label>Cliente (nome ou CPF/CNPJ)</label><input v-model="f.cliente" class="ct-input"></div>
        <div class="ct-field"><label>Situação</label><select v-model="f.status" class="ct-select"><option value="">Todas</option>
          <option value="autorizado">Autorizadas</option><option value="cancelado">Canceladas</option>
          <option value="pendente,transmitindo,resultado_incerto,bloqueado">Pendentes/bloqueadas</option><option value="rejeitado">Rejeitadas</option></select></div>
        <div class="ct-field"><label>Ambiente</label><select v-model="f.ambiente" class="ct-select"><option value="">Todos</option>
          <option value="simulado">Simulado</option><option value="homologacao">Homologação</option><option value="producao">Produção</option></select></div>
      </div>
      <div class="ct-actions">
        <button class="ct-btn sm" @click="exp('xlsx')"><Icon nome="importar" />Excel</button>
        <button class="ct-btn sm" @click="exp('csv')"><Icon nome="importar" />CSV</button>
        <button v-if="pode.editar()" class="ct-btn sm" @click="zip"><Icon nome="importar" />ZIP dos XML</button>
      </div>
    </CtCard>
    <CtCard titulo="Totais" sub="Autorizado separado de cancelado e pendente." icone="dinheiro">
      <template v-if="r">
        <div class="ct-total"><span>Total autorizado</span><b>{{ brl(r.totais.autorizado) }}</b></div>
        <div class="ct-kv">
          <div><span>Cancelado</span><b>{{ brl(r.totais.cancelado) }}</b></div>
          <div><span>Pendente / bloqueado</span><b>{{ brl(r.totais.pendente) }}</b></div>
          <div><span>Rejeitado</span><b>{{ brl(r.totais.rejeitado) }}</b></div>
          <div><span>Documentos</span><b>{{ r.quantidade }}</b></div>
        </div>
      </template>
    </CtCard>
  </section>
  <section v-if="r" class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Documentos" sub="Somente quem tem acesso à empresa consegue baixar os arquivos." icone="emissao">
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Competência</th><th>Emissor</th><th>DPS</th><th>NFS-e</th><th>Tomador</th><th class="n">Valor</th><th>Ambiente</th><th>Situação</th><th>Autorizada</th><th></th></tr></thead>
          <tbody>
            <tr v-for="d in r.itens" :key="d.id">
              <td>{{ competenciaBR(d.competencia) }}</td><td>{{ d.emissor }}</td><td>{{ d.serie }}/{{ d.numero_dps }}</td><td>{{ d.numero_nfse || '—' }}</td>
              <td>{{ d.tomador_nome }}<br><small class="mono" style="color:var(--ct-muted)">{{ documentoBR(d.tomador_documento) }}</small></td>
              <td class="n">{{ brl(d.valor_servico) }}</td><td><span class="selo-amb" :class="d.ambiente">{{ AMBIENTE[d.ambiente] }}</span></td>
              <td><StatusChip :status="d.status" /></td><td>{{ dataHoraBR(d.autorizado_em) }}</td>
              <td class="acoes"><button v-if="temNotaParaVer(d)" class="ct-btn sm" @click="verNota = d"><Icon nome="olho" />Ver nota</button></td>
            </tr>
            <tr v-if="!r.itens.length"><td colspan="10" class="vazio">Nenhum documento no filtro.</td></tr>
          </tbody>
        </table>
      </div>
    </CtCard>
  </section>
  <VerNota v-if="verNota" :doc="verNota" @fechar="verNota = null" />
  </template>
</template>

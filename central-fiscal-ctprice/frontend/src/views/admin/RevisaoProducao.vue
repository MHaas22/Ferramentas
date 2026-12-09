<script setup lang="ts">
// Revisão das empresas: o que falta para emitir em produção e o botão que habilita tudo de uma vez.
import { computed, reactive, ref } from 'vue'
import { api } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Modal from '../../components/Modal.vue'
import Aviso from '../../components/Aviso.vue'
import Icon from '../../components/Icon.vue'
import { AMBIENTE, dataBR, documentoBR } from '../../format'
import { avisar, falha } from '../../store'

const lista = ref<any[]>([])
const carregando = ref(false)
async function carregar() {
  carregando.value = true
  try { lista.value = await api.get('/api/revisao-producao') } catch (e) { falha(e) } finally { carregando.value = false }
}
carregar()

const SIT: Record<string, [string, string]> = { producao: ['Em produção', 'st-ok'], pronta: ['Pronta para habilitar', 'st-info'],
  pendente: ['Com pendências', 'st-aviso'] }
const MOD: Record<string, string> = { '55': 'NF-e', '65': 'NFC-e', '57': 'CT-e', '67': 'CT-e OS', '58': 'MDF-e' }
const prontas = computed(() => lista.value.filter(e => e.situacao === 'pronta'))

const conf = reactive({ alvos: [] as any[], api: true, executando: false, resultado: [] as string[] })
function abrir(alvos: any[]) { Object.assign(conf, { alvos, api: true, executando: false, resultado: [] }) }
async function habilitar() {
  conf.executando = true; conf.resultado = []
  for (const e of conf.alvos) {
    try {
      const r = await api.post(`/api/revisao-producao/${e.id}/habilitar`, { confirmar_emissao_api: conf.api })
      conf.resultado.push(`${e.razao_social}: ${r.feito.length ? r.feito.join('; ') : 'já estava em produção'}`
        + (r.sefaz_erro ? ` (SEFAZ: ${r.sefaz_erro})` : ''))
    } catch (er: any) { conf.resultado.push(`${e.razao_social}: NÃO habilitada — ${er?.message || er}`) }
  }
  conf.executando = false
  avisar('Revisão concluída.'); carregar()
}
</script>

<template>
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Revisão das empresas para produção" icone="cadeado"
            sub="Confere certificado, regime, IE, credenciamento SEFAZ e cada serviço (com uma NFS-e de teste, sem gravar). Habilitar deixa a empresa pronta para emitir.">
      <template #acoes>
        <button class="ct-btn sm" :disabled="carregando" @click="carregar"><Icon nome="busca" />{{ carregando ? 'Revisando…' : 'Revisar de novo' }}</button>
        <button class="ct-btn ct-btn--primary sm ml-1" :disabled="!prontas.length" @click="abrir(prontas)">Habilitar as {{ prontas.length }} prontas</button>
      </template>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Empresa</th><th>Ambiente</th><th>Certificado</th><th>NFS-e</th><th>DF-e</th><th>Pendências</th><th>Situação</th><th></th></tr></thead>
          <tbody>
            <tr v-for="e in lista" :key="e.id">
              <td><b>{{ e.razao_social }}</b><br><small class="mono" style="color:var(--ct-muted)">{{ documentoBR(e.cnpj) }}</small></td>
              <td><span class="selo-amb" :class="e.ambiente">{{ AMBIENTE[e.ambiente] }}</span></td>
              <td>{{ e.certificado_validade ? 'até ' + dataBR(e.certificado_validade) : '—' }}</td>
              <td>{{ e.servicos_prontos }} serviço(s) pronto(s)<br>
                <small v-if="e.programacoes_sem_autorizacao" style="color:var(--ct-warn)">{{ e.programacoes_sem_autorizacao }} programação(ões) sem autorização</small></td>
              <td><span v-for="d in e.dfe" :key="d.modelo" class="ct-chip st ml-1" :class="d.autorizado && d.credenciado ? 'st-ok' : d.liberado_matriz ? 'st-aviso' : 'st-neutro'"
                        :title="!d.liberado_matriz ? 'Produção do modelo ainda não liberada na matriz de capacidades' : d.credenciado ? 'Credenciado na SEFAZ' : 'Credenciamento a confirmar na SEFAZ'">
                  {{ MOD[d.modelo] || d.modelo }}{{ d.autorizado && d.credenciado ? ' ✓' : !d.liberado_matriz ? ' (matriz)' : '' }}</span>
                <span v-if="!e.dfe.length" style="color:var(--ct-muted)">—</span></td>
              <td><ul v-if="e.pendencias.length" class="pend">
                  <li v-for="(p, n) in e.pendencias" :key="n" :class="{ bloq: p.bloqueia }">{{ p.mensagem }} <small>({{ p.onde }})</small></li></ul>
                <span v-else style="color:var(--ct-ok)">Nenhuma</span></td>
              <td><span class="ct-chip st" :class="SIT[e.situacao][1]">{{ SIT[e.situacao][0] }}</span></td>
              <td><button class="ct-btn sm" :class="{ 'ct-btn--primary': e.situacao === 'pronta' }" :disabled="!e.pode_habilitar || e.situacao === 'producao'"
                          @click="abrir([e])">Habilitar produção</button></td>
            </tr>
            <tr v-if="!lista.length && !carregando"><td colspan="8" class="vazio">Nenhuma empresa ativa.</td></tr>
          </tbody>
        </table>
      </div>
      <Aviso>Pendências em <b style="color:var(--ct-bad)">vermelho</b> impedem a habilitação. As demais não impedem, mas a nota do serviço indicado será recusada até a correção.
        NFC-e, CT-e e MDF-e só vão para produção depois de liberados na Matriz de capacidades.</Aviso>
    </CtCard>
  </section>

  <Modal v-if="conf.alvos.length" titulo="Habilitar em produção" largo @fechar="conf.alvos = []">
    <Aviso tipo="warn">Produção emite notas com validade jurídica. Para cada empresa, em seu nome: emissor em produção, modelos DF-e liberados
      autorizados, IE e credenciamento conferidos na SEFAZ com o certificado da empresa e programações ativas autorizadas.</Aviso>
    <ul class="mt-3 mb-3"><li v-for="e in conf.alvos" :key="e.id"><b>{{ e.razao_social }}</b> — {{ documentoBR(e.cnpj) }}</li></ul>
    <label class="ct-check"><input v-model="conf.api" type="checkbox"> Confirmo que o município e o contribuinte permitem emissão via API do Emissor Nacional</label>
    <ul v-if="conf.resultado.length" class="mt-3"><li v-for="(r, n) in conf.resultado" :key="n">{{ r }}</li></ul>
    <div class="ct-actions mt-4">
      <button v-if="!conf.resultado.length" class="ct-btn ct-btn--primary" :disabled="conf.executando || !conf.api" @click="habilitar">{{ conf.executando ? 'Habilitando…' : 'Habilitar em produção' }}</button>
      <button class="ct-btn" @click="conf.alvos = []">{{ conf.resultado.length ? 'Fechar' : 'Cancelar' }}</button>
    </div>
  </Modal>
</template>

<style scoped>
.pend { margin: 0; padding-left: 16px; font-size: 13px }
.pend li.bloq { color: var(--ct-bad); font-weight: 600 }
</style>

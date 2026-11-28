<script setup lang="ts">
import { reactive, ref } from 'vue'
import { api } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Modal from '../../components/Modal.vue'
import Aviso from '../../components/Aviso.vue'
import { dataHoraBR } from '../../format'
import { avisar, falha, sessao } from '../../store'

const m = ref<any>(null)
const carregar = async () => { try { m.value = await api.get('/api/capacidades') } catch (e) { falha(e) } }
carregar()
const hom = reactive<any>({ cap: null, comprovada: true, evidencia: '' })
const prod = reactive<any>({ cap: null, confirmacao: '' })
async function salvarHom() {
  try { await api.post(`/api/capacidades/${hom.cap.id}/homologacao`, { comprovada: hom.comprovada, evidencia: hom.evidencia }); avisar('Registro salvo.'); hom.cap = null; carregar() }
  catch (e) { falha(e) }
}
async function salvarProd(habilitar: boolean) {
  try { await api.post(`/api/capacidades/${prod.cap.id}/producao`, { habilitar, confirmacao: prod.confirmacao }); avisar('Registro salvo.'); prod.cap = null; carregar() }
  catch (e) { falha(e) }
}
const sim = (b: boolean) => (b ? 'Sim' : 'Não')
</script>
<template>
  <section v-if="m" class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Matriz de capacidades" sub="Situação real de cada modelo fiscal. Catálogo não significa autorização disponível." icone="fila">
      <div class="ct-kv" style="margin-top:0">
        <div><span>Servidor</span><b>{{ m.servidor.app_env }}</b></div>
        <div><span>Homologação NFS-e / DF-e</span><b>{{ sim(m.servidor.nfse_homologacao) }} / {{ sim(m.servidor.dfe_homologacao) }}</b></div>
        <div><span>Produção NFS-e / DF-e</span><b :style="{ color: m.servidor.nfse_producao || m.servidor.dfe_producao ? 'var(--ct-bad)' : 'var(--ct-ok)' }">{{ sim(m.servidor.nfse_producao) }} / {{ sim(m.servidor.dfe_producao) }}</b></div>
      </div>
      <div class="ct-table-wrap mt-4"><table class="ct-table">
        <thead><tr><th>Modelo</th><th>Versão</th><th>UF</th><th>Adaptador</th><th>Testes locais</th><th>Homologação comprovada</th><th>Produção habilitada</th><th>Fonte</th><th>Pendência</th><th></th></tr></thead>
        <tbody><tr v-for="c in m.itens" :key="c.id">
          <td><b>{{ c.nome }}</b><br><small class="mono" style="color:var(--ct-muted)">{{ c.modelo }}</small></td>
          <td>{{ c.versao_leiaute || '—' }}</td><td>{{ c.uf }}</td>
          <td><span class="ct-chip st" :class="c.adaptador ? 'st-info' : 'st-neutro'">{{ c.adaptador || 'não implementado' }}</span></td>
          <td><span class="ct-chip st" :class="c.testes_locais ? 'st-ok' : 'st-neutro'">{{ sim(c.testes_locais) }}</span></td>
          <td><span class="ct-chip st" :class="c.homologacao_comprovada ? 'st-ok' : 'st-aviso'">{{ sim(c.homologacao_comprovada) }}</span>
            <div v-if="c.homologacao_registrada_em" class="text-xs">{{ dataHoraBR(c.homologacao_registrada_em) }}</div></td>
          <td><span class="ct-chip st" :class="c.producao_habilitada ? 'st-erro' : 'st-neutro'">{{ sim(c.producao_habilitada) }}</span></td>
          <td class="text-xs" style="min-width:200px;max-width:260px;overflow-wrap:anywhere">{{ c.fonte }}</td>
          <td class="text-xs" style="min-width:260px;max-width:360px">{{ c.pendencia }}</td>
          <td class="acoes"><template v-if="sessao.usuario?.is_superadmin && c.adaptador">
            <button class="ct-btn sm" @click="Object.assign(hom, { cap: c, comprovada: !c.homologacao_comprovada, evidencia: c.homologacao_evidencia || '' })">Homologação</button>
            <button class="ct-btn sm perigo ml-1" @click="Object.assign(prod, { cap: c, confirmacao: '' })">Produção</button></template></td>
        </tr></tbody>
      </table></div>
      <h3 class="font-extrabold mt-5 mb-2" style="color:var(--ct-green-900)">Esquemas (XSD) registrados</h3>
      <div class="ct-table-wrap"><table class="ct-table"><thead><tr><th>Modelo</th><th>Versão</th><th>Arquivo</th><th>SHA-256</th><th>Fonte</th></tr></thead>
        <tbody><tr v-for="s in m.esquemas" :key="s.id"><td>{{ s.modelo }}</td><td>{{ s.versao }}</td><td>{{ s.arquivo }}</td><td class="mono text-xs">{{ s.sha256.slice(0, 16) }}…</td><td class="text-xs">{{ s.fonte }}</td></tr>
          <tr v-if="!m.esquemas.length"><td colspan="5" class="vazio">Nenhum XSD oficial registrado. Use: python -m app.cli registrar-xsd</td></tr></tbody></table></div>
      <Aviso>Homologação e produção são registradas somente pelo superadministrador, com evidências, e ficam na auditoria. Produção por modelo exige homologação comprovada (regra também imposta no banco).</Aviso>
    </CtCard>
  </section>
  <Modal v-if="hom.cap" :titulo="`Homologação — ${hom.cap.nome} (${hom.cap.uf})`" @fechar="hom.cap = null">
    <label class="ct-check"><input v-model="hom.comprovada" type="checkbox"> Homologação comprovada</label>
    <div class="ct-field mt-2"><label>Evidências (Ids/chaves, protocolos, datas, responsável)</label><textarea v-model="hom.evidencia" class="ct-input" rows="5"></textarea></div>
    <div class="ct-actions mt-3"><button class="ct-btn ct-btn--primary" @click="salvarHom">Salvar</button></div>
  </Modal>
  <Modal v-if="prod.cap" :titulo="`Produção — ${prod.cap.nome} (${prod.cap.uf})`" @fechar="prod.cap = null">
    <Aviso tipo="warn">Somente após aceite fiscal e técnico. Digite {{ prod.cap.modelo }}/{{ prod.cap.uf }} para confirmar.</Aviso>
    <div class="ct-field mt-3"><input v-model="prod.confirmacao" class="ct-input" autocomplete="off"></div>
    <div class="ct-actions mt-3"><button class="ct-btn ct-btn--primary" :disabled="prod.confirmacao !== `${prod.cap.modelo}/${prod.cap.uf}`" @click="salvarProd(true)">Habilitar produção</button>
      <button class="ct-btn perigo" @click="salvarProd(false)">Desabilitar</button></div>
  </Modal>
</template>

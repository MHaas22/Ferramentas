<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { api, qs } from '../../api'
import CtCard from '../../components/CtCard.vue'
import Modal from '../../components/Modal.vue'
import Icon from '../../components/Icon.vue'
import { useEmissores } from '../../comum'
import { documentoBR } from '../../format'
import { avisar, falha, pode } from '../../store'

const { emissores } = useEmissores()
const filtro = reactive({ issuer_id: '', q: '' })
const lista = ref<any[]>([]), total = ref(0)
const campos = ['external_id', 'documento', 'nif', 'cod_pais', 'razao_social', 'email', 'emails_copia', 'telefone', 'cep',
  'logradouro', 'numero', 'complemento', 'bairro', 'municipio_ibge', 'municipio_nome', 'uf', 'cidade_exterior', 'inscricao_estadual', 'ind_ie_dest']
const vazio = () => ({ id: '', issuer_id: filtro.issuer_id || emissores.value[0]?.id || '', exterior: false, ativo: true,
  ...Object.fromEntries(campos.map(c => [c, ''])) })
const form = reactive<any>({})
const aberto = ref(false)

let t: number | undefined
async function carregar() {
  try { const r = await api.get('/api/tomadores' + qs({ ...filtro, limit: 500 })); lista.value = r.itens; total.value = r.total }
  catch (e) { falha(e) }
}
watch(filtro, () => { clearTimeout(t); t = window.setTimeout(carregar, 250) }, { deep: true, immediate: true })

function editar(c?: any) {
  Object.assign(form, vazio(), c ? { ...Object.fromEntries(Object.entries(c).map(([k, v]) => [k, v ?? ''])), exterior: c.tipo_documento === 'EXTERIOR' } : {})
  aberto.value = true
}
async function salvar() {
  const body: any = { ...form }
  for (const c of campos) if (body[c] === '') body[c] = null
  delete body.id; delete body.tipo_documento
  try {
    if (form.id) await api.put(`/api/tomadores/${form.id}`, body)
    else await api.post('/api/tomadores', body)
    avisar('Tomador salvo.'); aberto.value = false; carregar()
  } catch (e) { falha(e) }
}
const nomeEmissor = (id: string) => emissores.value.find(e => e.id === id)?.razao_social || ''
</script>

<template>
  <section class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Clientes e destinatários" :sub="`${total} cadastro(s) por emissor: tomadores de NFS-e e destinatários de NF-e/NFC-e.`" icone="usuario">
      <template #acoes><button v-if="pode.editar()" class="ct-btn ct-btn--primary sm" :disabled="!emissores.length" @click="editar()"><Icon nome="mais" />Novo tomador</button></template>
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label>
          <select v-model="filtro.issuer_id" class="ct-select"><option value="">Todos</option>
            <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Buscar</label>
          <div class="ct-search"><input v-model="filtro.q" class="ct-input" placeholder="Nome, CPF/CNPJ, e-mail ou id externo"><Icon nome="busca" /></div></div>
      </div>
      <div class="ct-table-wrap">
        <table class="ct-table">
          <thead><tr><th>Id externo</th><th>Tomador</th><th>CPF/CNPJ/NIF</th><th>E-mail</th><th>Município</th><th></th></tr></thead>
          <tbody>
            <tr v-for="c in lista" :key="c.id">
              <td class="mono">{{ c.external_id }}</td>
              <td><b>{{ c.razao_social }}</b><br><small style="color:var(--ct-muted)">{{ nomeEmissor(c.issuer_id) }}</small></td>
              <td class="mono">{{ c.tipo_documento === 'EXTERIOR' ? 'NIF ' + c.nif : documentoBR(c.documento) }}</td>
              <td>{{ c.email || '—' }}</td>
              <td>{{ c.municipio_ibge || c.cidade_exterior || '—' }} {{ c.uf || '' }}</td>
              <td class="acoes"><button v-if="pode.editar()" class="icone-btn" title="Editar" @click="editar(c)"><Icon nome="editar" /></button></td>
            </tr>
            <tr v-if="!lista.length"><td colspan="6" class="vazio">Nenhum tomador encontrado.</td></tr>
          </tbody>
        </table>
      </div>
    </CtCard>
  </section>

  <Modal v-if="aberto" :titulo="form.id ? 'Editar tomador' : 'Novo tomador'" largo @fechar="aberto = false">
    <form @submit.prevent="salvar">
      <div class="ct-fields">
        <div class="ct-field"><label>Emissor</label>
          <select v-model="form.issuer_id" class="ct-select" required :disabled="!!form.id">
            <option v-for="e in emissores" :key="e.id" :value="e.id">{{ e.razao_social }}</option></select></div>
        <div class="ct-field"><label>Id externo</label><input v-model="form.external_id" class="ct-input" required></div>
        <label class="ct-check"><input v-model="form.exterior" type="checkbox"> Tomador no exterior</label>
        <div v-if="!form.exterior" class="ct-field"><label>CPF ou CNPJ</label><input v-model="form.documento" class="ct-input" required inputmode="text"></div>
        <template v-else>
          <div class="ct-field"><label>NIF (identificação fiscal)</label><input v-model="form.nif" class="ct-input" required></div>
          <div class="ct-field"><label>País (ISO, 2 letras)</label><input v-model="form.cod_pais" class="ct-input" maxlength="2"></div>
          <div class="ct-field"><label>Cidade</label><input v-model="form.cidade_exterior" class="ct-input"></div>
        </template>
        <div class="ct-field span-2"><label>Nome / razão social</label><input v-model="form.razao_social" class="ct-input" required></div>
        <div class="ct-field"><label>E-mail</label><input v-model="form.email" class="ct-input" type="email"></div>
        <div class="ct-field"><label>Cópias (separadas por vírgula)</label><input v-model="form.emails_copia" class="ct-input"></div>
        <div class="ct-field"><label>Telefone</label><input v-model="form.telefone" class="ct-input"></div>
        <div class="ct-field"><label>{{ form.exterior ? 'Código postal' : 'CEP' }}</label><input v-model="form.cep" class="ct-input"></div>
        <div class="ct-field"><label>Logradouro</label><input v-model="form.logradouro" class="ct-input"></div>
        <div class="ct-field"><label>Número</label><input v-model="form.numero" class="ct-input"></div>
        <div class="ct-field"><label>Complemento</label><input v-model="form.complemento" class="ct-input"></div>
        <div class="ct-field"><label>Bairro</label><input v-model="form.bairro" class="ct-input"></div>
        <div v-if="!form.exterior" class="ct-field"><label>Município (IBGE)</label><input v-model="form.municipio_ibge" class="ct-input" pattern="\d{7}"></div>
        <div v-if="!form.exterior" class="ct-field"><label>Nome do município</label><input v-model="form.municipio_nome" class="ct-input"></div>
        <div class="ct-field"><label>{{ form.exterior ? 'Estado/província' : 'UF' }}</label><input v-model="form.uf" class="ct-input"></div>
        <div v-if="!form.exterior" class="ct-field"><label>Indicador IE (NF-e)</label><select v-model="form.ind_ie_dest" class="ct-select">
          <option value="">—</option><option value="1">1 — Contribuinte</option><option value="2">2 — Isento</option><option value="9">9 — Não contribuinte</option></select></div>
        <div v-if="!form.exterior" class="ct-field"><label>Inscrição estadual</label><input v-model="form.inscricao_estadual" class="ct-input"></div>
        <label class="ct-check"><input v-model="form.ativo" type="checkbox"> Ativo</label>
      </div>
      <div class="ct-actions"><button class="ct-btn ct-btn--primary">Salvar</button><button type="button" class="ct-btn" @click="aberto = false">Cancelar</button></div>
    </form>
  </Modal>
</template>

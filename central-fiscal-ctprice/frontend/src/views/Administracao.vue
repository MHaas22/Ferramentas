<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import CtCard from '../components/CtCard.vue'
import Aviso from '../components/Aviso.vue'
import Icon from '../components/Icon.vue'
import { dataHoraBR } from '../format'
import Capacidades from './admin/Capacidades.vue'
import { avisar, falha, moduloDfe, sessao } from '../store'

const route = useRoute(), router = useRouter()
const TODAS = [{ id: 'capacidades', rotulo: 'Matriz de capacidades', icone: 'fila', dfe: true }, { id: 'usuarios', rotulo: 'Usuários', icone: 'usuario' }, { id: 'auditoria', rotulo: 'Auditoria', icone: 'fila' },
  { id: 'sistema', rotulo: 'Sistema', icone: 'info' }, { id: 'conta', rotulo: 'Minha conta', icone: 'cadeado' }]
const SUBS = computed(() => TODAS.filter(s => !('dfe' in s) || moduloDfe()))
const sub = computed(() => SUBS.value.find(s => s.id === route.params.sub)?.id || SUBS.value[0].id)

const usuarios = ref<any[]>([]), auditoria = ref<any[]>([]), sistema = ref<any>(null)
const novo = reactive({ email: '', nome: '', role: 'fiscal', senha_inicial: '' })
const filtroAud = ref('')
async function carregar() {
  try {
    if (sub.value === 'usuarios') usuarios.value = await api.get('/api/usuarios')
    if (sub.value === 'auditoria') auditoria.value = await api.get('/api/auditoria?limit=300' + (filtroAud.value ? '&acao=' + encodeURIComponent(filtroAud.value) : ''))
    if (sub.value === 'sistema') { sistema.value = await api.get('/api/sistema/status'); pausa.value = await api.get('/api/sistema/pausa') }
  } catch (e) { falha(e) }
}
watch([sub, filtroAud], carregar, { immediate: true })
async function criar() {
  try { await api.post('/api/usuarios', { ...novo, senha_inicial: novo.senha_inicial || null }); avisar('Usuário vinculado.'); Object.assign(novo, { email: '', nome: '', role: 'fiscal', senha_inicial: '' }); carregar() }
  catch (e) { falha(e) }
}
async function mudarRole(u: any, role: string) { try { await api.put(`/api/usuarios/${u.membership_id}`, { role }); avisar('Perfil alterado.'); carregar() } catch (e) { falha(e) } }
async function remover(u: any) { try { await api.del(`/api/usuarios/${u.membership_id}`); avisar('Acesso removido.'); carregar() } catch (e) { falha(e) } }

const pausa = ref<any>(null)
const motivoPausa = ref('')
async function mudarPausa(ativa: boolean) {
  try { pausa.value = await api.post('/api/sistema/pausa', { ativa, motivo: motivoPausa.value || null }); avisar(ativa ? 'Pausa geral ativada.' : 'Transmissões retomadas.'); motivoPausa.value = '' }
  catch (e) { falha(e) }
}
const senha = reactive({ atual: '', nova: '' })
async function trocarSenha() { try { await api.post('/api/auth/senha', senha); avisar('Senha alterada.'); senha.atual = senha.nova = '' } catch (e) { falha(e) } }
const mfa = reactive({ segredo: '', uri: '', codigo: '' })
async function iniciarMfa() { try { Object.assign(mfa, await api.post('/api/auth/mfa/iniciar')) } catch (e) { falha(e) } }
async function ativarMfa() {
  try { await api.post('/api/auth/mfa/ativar', { segredo: mfa.segredo, codigo: mfa.codigo }); avisar('MFA ativado.'); if (sessao.usuario) sessao.usuario.mfa_ativo = true; mfa.segredo = '' }
  catch (e) { falha(e) }
}
</script>

<template>
  <div class="sub-abas" role="tablist">
    <button v-for="s in SUBS" :key="s.id" class="sub-aba" role="tab" :aria-selected="sub === s.id" @click="router.push('/administracao/' + s.id)"><Icon :nome="s.icone" />{{ s.rotulo }}</button>
  </div>

  <Capacidades v-if="sub === 'capacidades'" />

  <section v-else-if="sub === 'usuarios'" class="ct-grid ct-grid--wide">
    <CtCard titulo="Vincular usuário" sub="Perfis: administrador, fiscal e consulta." icone="usuario">
      <form @submit.prevent="criar">
        <div class="ct-fields" style="grid-template-columns:1fr">
          <div class="ct-field"><label>E-mail</label><input v-model="novo.email" class="ct-input" type="email" required></div>
          <div class="ct-field"><label>Nome</label><input v-model="novo.nome" class="ct-input" required></div>
          <div class="ct-field"><label>Perfil</label><select v-model="novo.role" class="ct-select"><option value="admin">Administrador</option><option value="fiscal">Fiscal</option><option value="consulta">Consulta</option></select></div>
          <div class="ct-field"><label>Senha inicial (novos usuários)</label><input v-model="novo.senha_inicial" class="ct-input" type="password" minlength="10" autocomplete="new-password"></div>
        </div>
        <div class="ct-actions"><button class="ct-btn ct-btn--primary"><Icon nome="mais" />Vincular</button></div>
      </form>
      <Aviso>Administrador: emissores, certificados, produção e usuários. Fiscal: cadastros, programações, aprovação e cancelamento. Consulta: somente leitura.</Aviso>
    </CtCard>
    <CtCard titulo="Usuários da empresa" sub="Acessos atuais." icone="cadastros">
      <div class="ct-table-wrap"><table class="ct-table">
        <thead><tr><th>Usuário</th><th>Perfil</th><th>MFA</th><th></th></tr></thead>
        <tbody><tr v-for="u in usuarios" :key="u.membership_id">
          <td><b>{{ u.nome }}</b><br><small style="color:var(--ct-muted)">{{ u.email }}</small></td>
          <td><select class="ct-select" style="min-height:38px" :value="u.role" @change="mudarRole(u, ($event.target as HTMLSelectElement).value)">
            <option value="admin">Administrador</option><option value="fiscal">Fiscal</option><option value="consulta">Consulta</option></select></td>
          <td><span class="ct-chip st" :class="u.mfa ? 'st-ok' : 'st-aviso'">{{ u.mfa ? 'ativo' : 'não' }}</span></td>
          <td class="acoes"><button v-if="u.user_id !== sessao.usuario?.id" class="icone-btn" title="Remover acesso" @click="remover(u)"><Icon nome="x" /></button></td>
        </tr></tbody>
      </table></div>
    </CtCard>
  </section>

  <section v-else-if="sub === 'auditoria'" class="ct-grid" style="grid-template-columns:minmax(0,1fr)">
    <CtCard titulo="Trilha de auditoria" sub="Acessos, alterações, aprovações, transmissões e downloads." icone="fila">
      <div class="ct-fields"><div class="ct-field"><label>Filtrar ação</label><input v-model.lazy="filtroAud" class="ct-input" placeholder="ex.: job, emissor, login"></div></div>
      <div class="ct-table-wrap"><table class="ct-table">
        <thead><tr><th>Data</th><th>Usuário</th><th>Ação</th><th>Entidade</th><th>Detalhes</th></tr></thead>
        <tbody><tr v-for="a in auditoria" :key="a.id"><td>{{ dataHoraBR(a.created_at) }}</td><td>{{ a.usuario || 'sistema' }}</td>
          <td class="mono">{{ a.acao }}</td><td>{{ a.entidade }}</td><td class="mono" style="max-width:420px">{{ JSON.stringify(a.detalhes) }}</td></tr>
          <tr v-if="!auditoria.length"><td colspan="5" class="vazio">Sem registros.</td></tr></tbody>
      </table></div>
    </CtCard>
  </section>

  <section v-else-if="sub === 'sistema'" class="ct-grid">
    <CtCard v-if="sistema" titulo="Situação do servidor" sub="Travas de ambiente e serviços." icone="info">
      <div class="ct-kv" style="margin-top:0">
        <div><span>APP_ENV</span><b>{{ sistema.app_env }}</b></div>
        <div><span>Fuso</span><b style="font-size:15px">{{ sistema.fuso }}</b></div>
        <div><span>Homologação</span><b>{{ sistema.homologacao_habilitada ? 'habilitada' : 'bloqueada' }}</b></div>
        <div><span>Produção</span><b :style="{ color: sistema.producao_habilitada ? 'var(--ct-bad)' : 'var(--ct-ok)' }">{{ sistema.producao_habilitada ? 'HABILITADA' : 'bloqueada' }}</b></div>
        <div><span>XSD oficial</span><b>{{ sistema.xsd_disponivel ? 'carregado' : 'ausente' }}</b></div>
        <div><span>SMTP</span><b>{{ sistema.smtp_configurado ? 'configurado' : 'não configurado' }}</b></div>
      </div>
      <Aviso>Essas travas são definidas no arquivo <b>.env</b> do servidor e não podem ser alteradas pela interface.</Aviso>
    </CtCard>
    <CtCard v-if="pausa" titulo="Pausa geral" :sub="pausa.ativa ? 'ATIVA — nenhuma transmissão, evento ou inutilização está sendo feita.' : 'Transmissões normais.'" icone="pausa">
      <div v-if="pausa.ativa" class="ct-alert mb-3">Pausa ativa{{ pausa.motivo ? ': ' + pausa.motivo : '' }} · desde {{ dataHoraBR(pausa.atualizado_em) }}</div>
      <div class="ct-field mb-3"><label>Motivo</label><input v-model="motivoPausa" class="ct-input" maxlength="300"></div>
      <div class="ct-actions">
        <button v-if="!pausa.ativa" class="ct-btn perigo" @click="mudarPausa(true)"><Icon nome="pausa" />Pausar todas as transmissões</button>
        <button v-else class="ct-btn ct-btn--primary" :disabled="!sessao.usuario?.is_superadmin" @click="mudarPausa(false)"><Icon nome="play" />Retomar (superadministrador)</button>
      </div>
      <Aviso>A pausa não cancela nem altera documentos já autorizados. Emissões programadas continuam sendo criadas na fila e serão transmitidas após a retomada (atrasos exigem aprovação).</Aviso>
    </CtCard>
    <CtCard v-if="sistema" titulo="Workers" sub="Processos que emitem de forma autônoma no servidor." icone="relogio">
      <div class="ct-table-wrap"><table class="ct-table"><thead><tr><th>Worker</th><th>Último sinal</th><th>Último ciclo</th></tr></thead>
        <tbody><tr v-for="w in sistema.workers" :key="w.worker_id"><td class="mono">{{ w.worker_id }}</td><td>{{ dataHoraBR(w.visto_em) }}</td><td class="mono">{{ JSON.stringify(w.info) }}</td></tr>
          <tr v-if="!sistema.workers.length"><td colspan="3" class="vazio">Nenhum worker registrado. Inicie o serviço “worker”.</td></tr></tbody></table></div>
    </CtCard>
  </section>

  <section v-else class="ct-grid">
    <CtCard titulo="Trocar senha" sub="Mínimo de 10 caracteres." icone="cadeado">
      <form @submit.prevent="trocarSenha">
        <div class="ct-fields" style="grid-template-columns:1fr">
          <div class="ct-field"><label>Senha atual</label><input v-model="senha.atual" class="ct-input" type="password" autocomplete="current-password" required></div>
          <div class="ct-field"><label>Nova senha</label><input v-model="senha.nova" class="ct-input" type="password" minlength="10" autocomplete="new-password" required></div>
        </div>
        <div class="ct-actions"><button class="ct-btn ct-btn--primary">Alterar senha</button></div>
      </form>
    </CtCard>
    <CtCard titulo="Autenticação em dois fatores" :sub="sessao.usuario?.mfa_ativo ? 'MFA ativo nesta conta.' : 'Recomendado para todos os usuários.'" icone="admin">
      <template v-if="!sessao.usuario?.mfa_ativo">
        <button v-if="!mfa.segredo" class="ct-btn ct-btn--primary" @click="iniciarMfa">Configurar MFA</button>
        <template v-else>
          <p class="mb-2">Adicione no app autenticador (Google Authenticator, Microsoft Authenticator etc.) usando a chave:</p>
          <p class="mono text-lg font-bold break-all mb-3">{{ mfa.segredo }}</p>
          <div class="ct-inline"><div class="ct-field"><label>Código de 6 dígitos</label><input v-model="mfa.codigo" class="ct-input" inputmode="numeric" maxlength="6"></div>
            <button class="ct-btn ct-btn--primary ct-btn--fit" @click="ativarMfa">Ativar</button></div>
        </template>
      </template>
      <Aviso v-else>O código do autenticador será solicitado a cada login.</Aviso>
    </CtCard>
  </section>
</template>

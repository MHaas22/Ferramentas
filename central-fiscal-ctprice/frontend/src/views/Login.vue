<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../api'
import CtCard from '../components/CtCard.vue'
import CampoSenha from '../components/CampoSenha.vue'
import Aviso from '../components/Aviso.vue'
import { definirUsuario } from '../store'

const email = ref(''), senha = ref(''), codigo = ref(''), pedeMfa = ref(false), erro = ref(''), enviando = ref(false)
const router = useRouter(), route = useRoute()

async function entrar() {
  erro.value = ''
  enviando.value = true
  try {
    const u = await api.post('/api/auth/login', { email: email.value, senha: senha.value, codigo_mfa: codigo.value || null })
    definirUsuario(u)
    router.replace((route.query.volta as string) || '/painel')
  } catch (e) {
    if (e instanceof ApiError && e.message === 'MFA_REQUERIDO') { pedeMfa.value = true; erro.value = '' }
    else erro.value = e instanceof Error ? e.message : String(e)
  } finally { enviando.value = false }
}
</script>
<template>
  <section class="ct-grid ct-grid--wide">
    <CtCard titulo="Acesso ao emissor" sub="Central de Documentos Fiscais Eletrônicos da CT Price." icone="cadeado">
      <form @submit.prevent="entrar">
        <div class="ct-fields" style="grid-template-columns:1fr">
          <div class="ct-field"><label for="em">Usuário ou e-mail</label>
            <input id="em" v-model="email" class="ct-input" type="text" autocomplete="username" autocapitalize="off" spellcheck="false" required></div>
          <div class="ct-field"><label for="se">Senha</label>
            <CampoSenha id="se" v-model="senha" autocomplete="current-password" required /></div>
          <div v-if="pedeMfa" class="ct-field"><label for="mf">Código do autenticador (MFA)</label>
            <input id="mf" v-model="codigo" class="ct-input" inputmode="numeric" autocomplete="one-time-code" maxlength="6" required></div>
        </div>
        <div v-if="erro" class="ct-alert mb-4">{{ erro }}</div>
        <div class="ct-actions"><button class="ct-btn ct-btn--primary" :disabled="enviando">{{ enviando ? 'Entrando…' : 'Entrar' }}</button></div>
      </form>
    </CtCard>
    <CtCard titulo="Como funciona" sub="Emissão programada direto no servidor." icone="info">
      <ul class="list-disc pl-5 space-y-2 text-[15px]">
        <li>NFS-e Nacional com carteira recorrente, NF-e e NFC-e de Mato Grosso do Sul, em um só lugar e por empresa.</li>
        <li>Cadastre emissores, clientes, serviços, produtos e regras fiscais versionadas, ou importe a carteira por planilha.</li>
        <li>Programe recorrências mensais: o servidor emite nas datas definidas, mesmo com seu computador desligado.</li>
        <li>Cada emissão passa por validação, assinatura e controle de duplicidade antes da transmissão.</li>
      </ul>
      <Aviso>Ambiente inicial <b>simulado</b>: nenhuma nota é enviada ao governo até a liberação formal da homologação e, depois, da produção.</Aviso>
    </CtCard>
  </section>
</template>

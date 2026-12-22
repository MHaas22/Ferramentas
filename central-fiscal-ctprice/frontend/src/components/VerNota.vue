<script setup lang="ts">
// Mostra a nota (DANFSe guardado no servidor) dentro da Central. O PDF vem autenticado, sem URL pública.
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { urlPdf } from '../api'
import { consultaPublicaUrl } from '../format'
import Aviso from './Aviso.vue'
import Icon from './Icon.vue'
import Modal from './Modal.vue'
const props = defineProps<{ doc: { id: string; numero_nfse?: string | null; chave_acesso?: string | null } }>()
const emit = defineEmits<{ fechar: [] }>()
const url = ref(''), erro = ref('')
let fechado = false
onMounted(async () => {
  try {
    const u = await urlPdf(`/api/documentos/${props.doc.id}/danfse`)
    if (fechado) URL.revokeObjectURL(u)
    else url.value = u
  } catch (e) { erro.value = (e as Error).message || 'Não foi possível abrir a nota.' }
})
onBeforeUnmount(() => { fechado = true; if (url.value) URL.revokeObjectURL(url.value) })
</script>
<template>
  <Modal :titulo="`NFS-e nº ${doc.numero_nfse || '—'}`" largo @fechar="emit('fechar')">
    <template v-if="erro">
      <Aviso tipo="warn">{{ erro }}</Aviso>
      <div class="ct-actions mt-3"><a class="ct-btn ct-btn--primary sm" :href="consultaPublicaUrl(doc.chave_acesso)" target="_blank" rel="noopener noreferrer"><Icon nome="olho" />Abrir na Consulta Pública</a></div>
    </template>
    <p v-else-if="!url" role="status">Abrindo a nota…</p>
    <template v-else>
      <iframe :src="`${url}#navpanes=0&view=FitH`" title="Nota fiscal em PDF" style="width:100%;height:70vh;border:1px solid var(--ct-line, #d9dee5);border-radius:10px"></iframe>
      <div class="ct-actions mt-3">
        <a class="ct-btn sm" :href="url" :download="`DANFSe-${doc.chave_acesso}.pdf`"><Icon nome="importar" />Baixar PDF</a>
        <a class="ct-btn sm" :href="url" target="_blank" rel="noopener"><Icon nome="olho" />Abrir em nova aba</a>
      </div>
    </template>
  </Modal>
</template>

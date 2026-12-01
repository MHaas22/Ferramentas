<script setup lang="ts">
import { onMounted, onBeforeUnmount } from 'vue'
import Icon from './Icon.vue'
const props = defineProps<{ titulo: string; largo?: boolean }>()
const emit = defineEmits<{ fechar: [] }>()
const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') emit('fechar') }
onMounted(() => document.addEventListener('keydown', esc))
onBeforeUnmount(() => document.removeEventListener('keydown', esc))
void props
</script>
<template>
  <div class="modal-fundo" @mousedown.self="emit('fechar')">
    <div class="modal ct-card" :class="{ 'modal-largo': largo }" role="dialog" aria-modal="true" :aria-label="titulo">
      <div class="flex items-center justify-between gap-4 mb-4">
        <h2 class="ct-card-title" style="font-size:19px">{{ titulo }}</h2>
        <button class="icone-btn" type="button" aria-label="Fechar" @click="emit('fechar')"><Icon nome="x" /></button>
      </div>
      <slot />
    </div>
  </div>
</template>

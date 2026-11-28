<script setup lang="ts">
import Icon from './Icon.vue'
defineProps<{ tipo?: 'info' | 'warn' | 'alert' }>()
</script>
<template>
  <div v-if="!tipo || tipo === 'info'" class="ct-info"><Icon nome="info" /><span><slot /></span></div>
  <div v-else-if="tipo === 'warn'" class="ct-warn flex gap-2 items-start"><Icon nome="alerta" class="w-5 h-5 flex-none mt-0.5" /><span><slot /></span></div>
  <div v-else class="ct-alert"><slot /></div>
</template>

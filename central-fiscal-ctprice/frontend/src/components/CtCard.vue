<script setup lang="ts">
import Icon from './Icon.vue'
defineProps<{ titulo: string; sub?: string; icone?: string }>()
</script>
<template>
  <article class="ct-card">
    <div class="ct-card-head">
      <span v-if="icone" class="ct-ic"><Icon :nome="icone" /></span>
      <div class="flex-1"><h2 class="ct-card-title">{{ titulo }}</h2><p v-if="sub" class="ct-card-sub">{{ sub }}</p></div>
      <div class="flex gap-2 flex-wrap justify-end"><slot name="acoes" /></div>
    </div>
    <slot />
  </article>
</template>

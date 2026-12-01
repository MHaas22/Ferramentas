<script setup lang="ts">
import { STATUS, STATUS_DFE } from '../format'
const p = defineProps<{ status: string; dfe?: boolean }>()
</script>
<template>
  <span class="ct-chip st" :class="(p.dfe ? STATUS_DFE : STATUS)[status]?.classe || 'st-neutro'">{{ (p.dfe ? STATUS_DFE : STATUS)[status]?.rotulo || status }}</span>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import Icon from './Icon.vue'

// Campo de senha com o olhinho para conferir o que foi digitado. id, autocomplete, minlength etc. vão para o input.
defineOptions({ inheritAttrs: false })
const valor = defineModel<string>({ required: true })
const visivel = ref(false)
</script>
<template>
  <div class="campo-senha">
    <input v-bind="$attrs" v-model="valor" class="ct-input" :type="visivel ? 'text' : 'password'" autocapitalize="off" spellcheck="false">
    <button type="button" :title="visivel ? 'Ocultar senha' : 'Mostrar senha'" :aria-label="visivel ? 'Ocultar senha' : 'Mostrar senha'"
            :aria-pressed="visivel" @click="visivel = !visivel"><Icon :nome="visivel ? 'olhoFechado' : 'olho'" /></button>
  </div>
</template>

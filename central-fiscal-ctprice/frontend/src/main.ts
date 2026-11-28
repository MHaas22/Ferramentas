import { createApp } from 'vue'
import App from './App.vue'
import { router } from './router'
import { api } from './api'
import { definirUsuario, sessao } from './store'
import './style.css'

async function iniciar() {
  try { definirUsuario(await api.get('/api/auth/me')) } catch { /* não autenticado */ }
  sessao.carregado = true
  createApp(App).use(router).mount('#app')
}
iniciar()

import { ref } from 'vue'
import { api } from './api'
import { falha } from './store'

export function useEmissores() {
  const emissores = ref<any[]>([])
  const carregar = async () => { try { emissores.value = await api.get('/api/emissores') } catch (e) { falha(e) } }
  carregar()
  return { emissores, carregarEmissores: carregar }
}

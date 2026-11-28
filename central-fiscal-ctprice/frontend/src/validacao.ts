import { mensagemCampoInvalido } from './cnpj'
import { avisar } from './store'

let ultimo = 0
/** Use em <form @invalid.capture="avisarInvalido">: mostra qual campo barrou o envio e leva até ele. */
export function avisarInvalido(ev: Event) {
  const el = ev.target as HTMLInputElement
  if (Date.now() - ultimo < 400) return // o navegador dispara um evento por campo; mostra só o primeiro
  ultimo = Date.now()
  avisar(mensagemCampoInvalido(el), 'erro')
  el.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
}

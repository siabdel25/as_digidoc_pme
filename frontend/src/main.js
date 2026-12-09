/**
 * Point d'entrée de la PWA.
 *
 * Import implicite de Bootstrap 5 :
 *   - CSS complet (grille, composants, utilitaires) ;
 *   - JS bundle (modales, toasts, collapse...) : `bootstrap` auto-initialisera
 *     les composants via les attributs data-bs-*.
 * Bootstrap Icons fournit les pictogrammes utilisés dans toute l'interface.
 */
import 'bootstrap/dist/css/bootstrap.min.css'
// Bundle JS exposé aussi sur `window.bootstrap` : nécessaire pour piloter les
// modales depuis Vue (ex. AboutModal, qui n'utilise pas data-bs-toggle).
import * as bootstrap from 'bootstrap'
window.bootstrap = bootstrap
import 'bootstrap-icons/font/bootstrap-icons.css'
import './assets/main.css'

import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import { registerServiceWorker } from './registerServiceWorker'

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.mount('#app')

// Enregistrement du Service Worker généré par vite-plugin-pwa (Workbox).
registerServiceWorker()

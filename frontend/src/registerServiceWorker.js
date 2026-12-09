/**
 * Enregistrement du Service Worker généré par vite-plugin-pwa.
 *
 * - `virtual:pwa-register` est fourni par le plugin ; en mode "autoUpdate"
 *   le SW s'active automatiquement après téléchargement de la nouvelle version.
 * - `onOfflineReady` / `onNeedRefresh` alimentent des CustomEvents que
 *   App.vue affiche dans un bandeau/toast.
 */
import { registerSW } from 'virtual:pwa-register'

export function registerServiceWorker() {
  if (!('serviceWorker' in navigator)) {
    return
  }

  const updateSW = registerSW({
    immediate: true,
    onOfflineReady() {
      window.dispatchEvent(
        new CustomEvent('digidoc:sw', { detail: { type: 'offline-ready' } })
      )
    },
    onNeedRefresh() {
      window.dispatchEvent(
        new CustomEvent('digidoc:sw', { detail: { type: 'update-available', updateSW } })
      )
    },
    onRegisteredSW(_swUrl, registration) {
      // Vérifie une mise à jour toutes les heures (utile pour une PWA
      // installée qui reste ouverte plusieurs jours).
      if (registration) {
        setInterval(() => registration.update(), 60 * 60 * 1000)
      }
    },
    onRegisterError(error) {
      console.error('[PWA] Échec de l’enregistrement du Service Worker', error)
    }
  })
}

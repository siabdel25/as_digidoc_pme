/**
 * Version applicative (« À propos »).
 *
 * Source de vérité : l'API `GET /api/version/` (backend `documents/version.py`).
 * En cas d'échec (hors ligne, API arrêtée), on retombe sur les constantes de
 * build injectées par Vite (`__APP_VERSION__`, `__APP_RELEASE_DATE__`) :
 * l'onglet « À propos » reste donc TOUJOURS renseigné, même sans réseau.
 */
import { api } from './api'

export const FALLBACK = {
  product: 'Digidoc PME',
  version: typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : '1.0.2',
  label: `v${typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : '1.0.2'}`,
  release_date: typeof __APP_RELEASE_DATE__ !== 'undefined' ? __APP_RELEASE_DATE__ : '2026-12-09',
  commit: typeof __APP_COMMIT__ !== 'undefined' ? __APP_COMMIT__ : '',
  frontend: { vue: 'Vue 3', http_client: 'Axios', ui: 'Bootstrap 5', pwa: 'PWA — vite-plugin-pwa (Workbox)' },
  backend: {},
  pipeline: {},
  source: 'build',
}

let cached = null
let pending = null

/** Charge (une fois) les informations de version. */
export function loadVersion({ force = false } = {}) {
  if (cached && !force) return Promise.resolve(cached)
  pending ??= api
    .get('/version/', { timeout: 5000 })
    .then(({ data }) => {
      cached = { ...FALLBACK, ...data, source: 'api' }
      return cached
    })
    .catch(() => {
      cached = cached || FALLBACK
      return cached
    })
    .finally(() => {
      pending = null
    })
  return pending
}

/** Version déjà connue (ou le fallback) : utilisable dans un template sans await. */
export function currentVersion() {
  return cached || FALLBACK
}

/** « 09/12/2026 » */
export function formatReleaseDate(iso) {
  if (!iso) return '—'
  const d = new Date(`${iso}T12:00:00`)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit', year: 'numeric' })
}

/**
 * Session JWT (djangorestframework-simplejwt).
 *
 *   POST /api/token/          { username, password } -> { access, refresh }
 *   POST /api/token/refresh/  { refresh } -> { access }   (cf. intercepteur api.js)
 *   GET  /api/me/             utilisateur + organisation affichés dans l'en-tête
 *
 * Les tokens sont gardés dans localStorage : la PWA doit pouvoir rejouer les
 * uploads hors ligne après un rechargement. L'état `session` est réactif pour
 * que la navbar se mette à jour à la connexion / déconnexion.
 *
 * `logout()` émet l'événement `digidoc:logout` : App.vue redirige alors vers
 * /login (ce module ne dépend pas du routeur, pour éviter un import circulaire).
 */
import { reactive } from 'vue'

const ACCESS_KEY = 'digidoc.access_token'
const REFRESH_KEY = 'digidoc.refresh_token'
const USER_KEY = 'digidoc.user'
// Caches runtime Workbox (vite.config.js) contenant des données privées.
const PRIVATE_CACHES = ['digidoc-api', 'digidoc-media']

function readUser() {
  try {
    const raw = localStorage.getItem(USER_KEY)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

export const session = reactive({
  user: readUser(),
  authenticated: Boolean(localStorage.getItem(REFRESH_KEY))
})

export function getAccessToken() {
  return localStorage.getItem(ACCESS_KEY)
}

export function getRefreshToken() {
  return localStorage.getItem(REFRESH_KEY)
}

export function setTokens({ access, refresh } = {}) {
  if (access) localStorage.setItem(ACCESS_KEY, access)
  if (refresh) localStorage.setItem(REFRESH_KEY, refresh)
  session.authenticated = Boolean(getRefreshToken())
}

export function isAuthenticated() {
  return Boolean(getRefreshToken())
}

export function getUser() {
  return session.user
}

export function setUser(user) {
  session.user = user
  localStorage.setItem(USER_KEY, JSON.stringify(user))
}

/** Initiales pour l'avatar : « Alice Martin » -> AM, « alice » -> AL. */
export function userInitials(user) {
  const name = (user?.full_name || user?.username || '?').trim()
  const parts = name.split(/\s+/)
  const initials = parts.length > 1 ? parts[0][0] + parts[1][0] : name.slice(0, 2)
  return initials.toUpperCase()
}

export function logout({ reason = '' } = {}) {
  localStorage.removeItem(ACCESS_KEY)
  localStorage.removeItem(REFRESH_KEY)
  localStorage.removeItem(USER_KEY)
  session.user = null
  session.authenticated = false
  // Données d'organisation mises en cache par le Service Worker : à ne pas
  // laisser à l'utilisateur suivant d'un appareil partagé.
  if (typeof caches !== 'undefined') {
    for (const name of PRIVATE_CACHES) caches.delete(name).catch(() => {})
  }
  window.dispatchEvent(new CustomEvent('digidoc:logout', { detail: { reason } }))
}

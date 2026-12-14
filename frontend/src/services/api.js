/**
 * Service API central (Axios).
 *
 * ▸ baseURL "/api" : en dev, Vite proxifie vers Django (vite.config.js) ; en
 *   production, Nginx renvoie /api/* vers le conteneur Django. Les mêmes
 *   chemins fonctionnent donc dans les deux environnements (et le Service
 *   Worker les intercepte sans configuration supplémentaire).
 * ▸ Intercepteur REQUEST : ajoute l'en-tête `Authorization: Bearer <JWT>`.
 * ▸ Intercepteur RESPONSE : dénormalise les erreurs DRF ({"field": ["msg"]})
 *   en un message lisible, et tente un refresh automatique sur 401.
 */
import axios from 'axios'
import { getAccessToken, getRefreshToken, logout, setTokens, setUser } from './auth'

/* eslint-disable no-undef */
// __API_BASE_URL__ est remplacé au build par Vite (`define` dans vite.config.js).
const API_BASE_URL = typeof __API_BASE_URL__ !== 'undefined' ? __API_BASE_URL__ : ''

export const api = axios.create({
  baseURL: API_BASE_URL ? `${API_BASE_URL.replace(/\/$/, '')}/api` : '/api',
  timeout: 60_000, // les uploads depuis un réseau mobile lent peuvent durer
  headers: { Accept: 'application/json' }
})

// ---------------------------------------------------------------------------
// Intercepteur de requête : injection du JWT
// ---------------------------------------------------------------------------
api.interceptors.request.use(
  (config) => {
    const token = getAccessToken()
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  },
  (error) => Promise.reject(error)
)

// ---------------------------------------------------------------------------
// Outils d'erreur
// ---------------------------------------------------------------------------
/**
 * Transforme une réponse d'erreur DRF en message unique.
 * ex. {"file": ["Extension non supportée."]} -> "file : Extension non supportée."
 */
export function extractErrorMessage(error) {
  if (!error) return 'Erreur inconnue.'
  if (error.code === 'ECONNABORTED') return 'Délai dépassé. Vérifiez votre connexion.'
  if (!error.response) {
    return "Impossible de joindre le serveur. Vous êtes peut-être hors ligne : le document sera réenvoyé dès que le réseau reviendra."
  }
  const data = error.response.data
  if (typeof data === 'string') return data
  if (data?.detail) return data.detail
  if (data && typeof data === 'object') {
    return Object.entries(data)
      .map(([field, messages]) => {
        const text = Array.isArray(messages) ? messages.join(' ') : messages
        return field === 'non_field_errors' ? text : `${field} : ${text}`
      })
      .join('\n')
  }
  return `Erreur HTTP ${error.response.status}.`
}

// ---------------------------------------------------------------------------
// Intercepteur de réponse : refresh JWT sur 401 + messages lisibles
// ---------------------------------------------------------------------------
let refreshing = null

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const { response, config } = error

    // Les endpoints de token gèrent eux-mêmes leurs 401 (mauvais identifiants).
    const isTokenCall = config?.url?.startsWith('/token/')

    // 401 -> un SEUL refresh en cours, les autres requêtes attendent sa fin.
    const refresh = getRefreshToken()
    if (response?.status === 401 && !isTokenCall && refresh && config && !config._retried) {
      config._retried = true
      refreshing ??= axios
        .post(`${api.defaults.baseURL}/token/refresh/`, { refresh })
        .then(({ data }) => {
          setTokens({ access: data.access })
          return data.access
        })
        .catch((refreshError) => {
          logout({ reason: 'Session expirée : reconnectez-vous.' })
          throw refreshError
        })
        .finally(() => {
          refreshing = null
        })
      await refreshing
      return api(config) // rejoue la requête avec le nouveau token
    }

    // 401 sans refresh possible (jamais connecté, ou refresh déjà rejoué).
    if (response?.status === 401 && !isTokenCall) {
      logout({ reason: 'Veuillez vous connecter.' })
    }

    error.userMessage = extractErrorMessage(error)
    return Promise.reject(error)
  }
)

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------
export const authApi = {
  /** POST /api/token/ puis GET /api/me/ : ouvre la session et charge le profil. */
  async login(username, password) {
    const { data } = await api.post('/token/', { username, password })
    setTokens(data)
    const { data: me } = await api.get('/me/')
    setUser(me)
    return me
  },

  /** GET /api/me/ — rafraîchit le profil (organisation) affiché dans l'en-tête. */
  async me() {
    const { data } = await api.get('/me/')
    setUser(data)
    return data
  }
}

export const documentsApi = {
  /** POST /api/documents/upload/ — formData : { file, source, document_type } */
  upload(formData, { onUploadProgress, signal } = {}) {
    return api.post('/documents/upload/', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress,
      signal
    })
  },

  /** GET /api/documents/ — liste paginée filtrée */
  list(params = {}) {
    return api.get('/documents/', { params })
  },

  /** GET /api/documents/<uuid>/ (ou /<slug>/<id>/ pour un ancien lien) */
  detail(ref) {
    return api.get(documentPath(ref))
  },

  /** POST …/transition/ — { action: "verify" | "reject" | "reprocess", reason } */
  transition(ref, action, reason = '') {
    return api.post(`${documentPath(ref)}transition/`, { action, reason })
  },

  /** PATCH — corrections HITL : { fields: {...}, lines: [...] (optionnel) } */
  update(ref, payload) {
    return api.patch(documentPath(ref), payload)
  },

  /** DELETE — mise à la corbeille (restaurable pendant TRASH_RETENTION_DAYS) */
  trash(ref) {
    return api.delete(documentPath(ref))
  },

  /** POST …/restore/ — sortie de corbeille */
  restore(ref) {
    return api.post(`${documentPath(ref)}restore/`)
  },

  /** GET /api/documents/stats/ — cartes du dashboard */
  stats() {
    return api.get('/documents/stats/')
  },

  /** GET /api/documents/choices/ — libellés des statuts / types */
  choices() {
    return api.get('/documents/choices/')
  }
}

export const pushApi = {
  /** GET /api/push/config/ — { enabled, public_key } */
  config() {
    return api.get('/push/config/')
  },
  subscribe(subscription) {
    return api.post('/push/subscriptions/', subscription)
  },
  unsubscribe(endpoint) {
    return api.delete('/push/subscriptions/', { data: { endpoint } })
  }
}

/**
 * Chemin API d'un document : `{ uuid }` (identifiant global, préféré) ou
 * `{ slug, id }` (anciens liens /documents/<type>/<id>).
 */
export function documentPath(ref) {
  return ref.uuid ? `/documents/${ref.uuid}/` : `/documents/${ref.slug}/${ref.id}/`
}

/**
 * Convertit la clé `document_type` de l'API (invoice | quote | delivery_note)
 * en "slug" d'URL (invoice | quote | delivery-note).
 */
export function typeSlug(documentType) {
  return documentType === 'delivery_note' ? 'delivery-note' : documentType
}

export default api

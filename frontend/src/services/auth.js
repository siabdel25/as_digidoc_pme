/**
 * Gestion (simulée) du token JWT.
 *
 * Le MVP n'a pas de backend d'authentification : l'intercepteur Axios
 * (services/api.js) ajoute `Authorization: Bearer <token>` à chaque requête.
 * Par défaut, on utilise le token de démonstration accepté en DEBUG par
 * `documents.middleware.JWTBearerMiddleware`.
 *
 * Migration vers un vrai SSO (djangorestframework-simplejwt) :
 *   1. `login()` appelle POST /api/token/ et stocke access + refresh ;
 *   2. l'intercepteur de réponse fait un POST /api/token/refresh/ sur 401 ;
 *   3. `logout()` supprime les tokens et redirige vers /login.
 */

const ACCESS_KEY = 'digidoc.access_token'
const REFRESH_KEY = 'digidoc.refresh_token'
const USER_KEY = 'digidoc.user'

const DEMO_TOKEN = 'dev-mvp-token'

export function getAccessToken() {
  // En dev, on garantit un token présent pour que l'en-tête soit toujours envoyé.
  const token = localStorage.getItem(ACCESS_KEY)
  if (token) return token
  localStorage.setItem(ACCESS_KEY, DEMO_TOKEN)
  return DEMO_TOKEN
}

export function setTokens({ access, refresh } = {}) {
  if (access) localStorage.setItem(ACCESS_KEY, access)
  if (refresh) localStorage.setItem(REFRESH_KEY, refresh)
}

export function getRefreshToken() {
  return localStorage.getItem(REFRESH_KEY)
}

export function getUser() {
  try {
    const raw = localStorage.getItem(USER_KEY)
    return raw ? JSON.parse(raw) : { username: 'Opérateur PWA', initials: 'OP' }
  } catch {
    return null
  }
}

export function setUser(user) {
  localStorage.setItem(USER_KEY, JSON.stringify(user))
}

export function logout() {
  localStorage.removeItem(ACCESS_KEY)
  localStorage.removeItem(REFRESH_KEY)
  localStorage.removeItem(USER_KEY)
}

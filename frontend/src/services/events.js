/**
 * Temps réel : flux Server-Sent Events `GET /api/events/`.
 *
 * `EventSource` ne permet pas d'envoyer l'en-tête `Authorization` : le flux est
 * donc lu avec `fetch()` + ReadableStream et découpé à la main (format SSE).
 *
 *   const stop = onDocumentEvent((event) => { ... })   // event.kind, uuid, status…
 *   stop()                                              // à l'unmount du composant
 *
 * Une seule connexion est partagée par tous les abonnés. Le serveur la ferme
 * toutes les ~25 s ; on se reconnecte aussitôt, puis on émet un événement
 * `{ kind: 'resync' }` : les vues rechargent leurs données pour ne rien rater
 * pendant la (courte) coupure. En cas d'échec, reconnexion avec backoff, et
 * `realtime.connected` passe à false : les vues reprennent alors leur polling.
 */
import { reactive } from 'vue'
import api, { authApi } from './api'
import { getAccessToken, getRefreshToken } from './auth'

export const realtime = reactive({ connected: false })

const listeners = new Set()
let running = false
let controller = null

export function onDocumentEvent(listener) {
  listeners.add(listener)
  if (!running) run()
  return () => {
    listeners.delete(listener)
    if (!listeners.size) stop()
  }
}

function stop() {
  running = false
  controller?.abort()
  realtime.connected = false
}

function emit(event) {
  for (const listener of listeners) {
    try {
      listener(event)
    } catch (error) {
      console.error('[events] abonné en erreur', error)
    }
  }
}

const sleep = (ms) => new Promise((resolve) => window.setTimeout(resolve, ms))

async function run() {
  running = true
  let delay = 1000
  while (running && listeners.size && getRefreshToken()) {
    try {
      controller = new AbortController()
      const response = await fetch(`${api.defaults.baseURL}/events/`, {
        headers: { Accept: 'text/event-stream', Authorization: `Bearer ${getAccessToken()}` },
        cache: 'no-store',
        signal: controller.signal
      })
      if (response.status === 401) {
        // Access token expiré : un appel Axios déclenche le refresh (ou la déconnexion).
        await authApi.me().catch(() => {})
        continue
      }
      if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`)
      realtime.connected = true
      delay = 1000
      emit({ kind: 'resync' })
      await readStream(response.body)
      // Fin normale (durée max du flux) : reconnexion quasi immédiate.
      await sleep(250)
      continue
    } catch (error) {
      if (error.name === 'AbortError') break
    }
    realtime.connected = false
    await sleep(delay)
    delay = Math.min(delay * 2, 30_000)
  }
  running = false
  realtime.connected = false
}

async function readStream(body) {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) return
    buffer += decoder.decode(value, { stream: true })
    let boundary
    while ((boundary = buffer.indexOf('\n\n')) >= 0) {
      const chunk = buffer.slice(0, boundary)
      buffer = buffer.slice(boundary + 2)
      const event = parseChunk(chunk)
      if (event) emit(event)
    }
  }
}

/** Un bloc SSE -> objet (seuls les blocs `event: document` nous intéressent). */
function parseChunk(chunk) {
  let type = 'message'
  const data = []
  for (const line of chunk.split('\n')) {
    if (line.startsWith(':')) continue // commentaire / heartbeat
    if (line.startsWith('event:')) type = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
  }
  if (type !== 'document' || !data.length) return null
  try {
    return JSON.parse(data.join('\n'))
  } catch {
    return null
  }
}

window.addEventListener('digidoc:logout', stop)

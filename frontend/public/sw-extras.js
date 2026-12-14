/* eslint-disable no-restricted-globals */
/**
 * Extensions du Service Worker Workbox (chargé par `importScripts`, voir
 * vite.config.js) :
 *
 *   1. Web Push        : affiche les notifications « Document prêt à vérifier »
 *                        / « Document rejeté » envoyées par le backend ;
 *   2. notificationclick : ouvre (ou focalise) la PWA sur le document ;
 *   3. Background Sync : rejoue la file d'uploads hors ligne (tag
 *                        `digidoc-upload`) même si aucun onglet n'est ouvert.
 *
 * Script CLASSIQUE (pas de modules ES) : le schéma IndexedDB est dupliqué de
 * src/services/offlineStore.js — les garder identiques.
 */
const DIGIDOC_DB = 'digidoc'
const DIGIDOC_DB_VERSION = 2
const UPLOADS_STORE = 'pending-uploads'
const SESSION_STORE = 'session'
const UPLOAD_LOCK = 'digidoc-upload'

// ---------------------------------------------------------------------------
// IndexedDB
// ---------------------------------------------------------------------------
function digidocDb() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DIGIDOC_DB, DIGIDOC_DB_VERSION)
    request.onupgradeneeded = () => {
      const db = request.result
      if (!db.objectStoreNames.contains(UPLOADS_STORE)) {
        db.createObjectStore(UPLOADS_STORE, { keyPath: 'id', autoIncrement: true })
      }
      if (!db.objectStoreNames.contains(SESSION_STORE)) db.createObjectStore(SESSION_STORE)
    }
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

async function withDigidocStore(name, mode, callback) {
  const db = await digidocDb()
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(name, mode)
      const request = callback(tx.objectStore(name))
      tx.oncomplete = () => resolve(request && request.result)
      tx.onerror = () => reject(tx.error)
    })
  } finally {
    db.close()
  }
}

// ---------------------------------------------------------------------------
// Background Sync : envoi de la file d'uploads
// ---------------------------------------------------------------------------
function apiUrl(path) {
  return new URL(`/api/${path}`, self.location.origin).href
}

async function refreshAccess(session) {
  const response = await fetch(apiUrl('token/refresh/'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refresh: session.refresh })
  })
  if (!response.ok) return null
  const { access } = await response.json()
  await withDigidocStore(SESSION_STORE, 'readwrite', (store) =>
    store.put({ ...session, access }, 'current')
  )
  return access
}

function postUpload(item, access) {
  const form = new FormData()
  form.append('file', item.blob, item.filename)
  form.append('source', item.source)
  form.append('document_type', item.documentType)
  return fetch(apiUrl('documents/upload/'), {
    method: 'POST',
    headers: { Authorization: `Bearer ${access}`, Accept: 'application/json' },
    body: form
  })
}

async function flushUploads() {
  const session = await withDigidocStore(SESSION_STORE, 'readonly', (s) => s.get('current'))
  // Pas de session (déconnecté) : les fichiers attendent la reconnexion de leur propriétaire.
  if (!session || !session.refresh || !session.username) return

  const items = await withDigidocStore(UPLOADS_STORE, 'readonly', (s) => s.getAll())
  let access = session.access
  let sent = 0
  const failed = []
  for (const item of items || []) {
    if (item.owner && item.owner !== session.username) continue // jamais sous un autre compte
    // Erreur réseau : `fetch` lève -> la promesse de `sync` échoue -> le navigateur réessaiera.
    let response = await postUpload(item, access)
    if (response.status === 401) {
      access = await refreshAccess(session)
      if (!access) break // session expirée : on attend la reconnexion de l'utilisateur
      response = await postUpload(item, access)
    }
    if (response.ok) {
      await withDigidocStore(UPLOADS_STORE, 'readwrite', (s) => s.delete(item.id))
      sent += 1
    } else if (response.status >= 400 && response.status < 500 && response.status !== 401) {
      await withDigidocStore(UPLOADS_STORE, 'readwrite', (s) => s.delete(item.id))
      failed.push({ filename: item.filename, message: `Refusé par le serveur (HTTP ${response.status}).` })
    } else {
      throw new Error(`HTTP ${response.status}`) // 5xx : nouvel essai plus tard
    }
  }

  if (sent || failed.length) {
    const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    for (const client of clients) client.postMessage({ type: 'digidoc:uploads', sent, failed })
  }
}

function withUploadLock(task) {
  // Même verrou que la page (uploadQueue.js) : pas d'envoi en double.
  return self.navigator.locks ? self.navigator.locks.request(UPLOAD_LOCK, task) : task()
}

self.addEventListener('sync', (event) => {
  if (event.tag === 'digidoc-upload') event.waitUntil(withUploadLock(flushUploads))
})

// ---------------------------------------------------------------------------
// Web Push
// ---------------------------------------------------------------------------
self.addEventListener('push', (event) => {
  let data = {}
  try {
    data = event.data ? event.data.json() : {}
  } catch {
    data = { body: event.data ? event.data.text() : '' }
  }
  const icon = new URL('icons/icon-192.png', self.registration.scope).href
  event.waitUntil(
    self.registration.showNotification(data.title || 'Digidoc PME', {
      body: data.body || '',
      icon,
      badge: icon,
      tag: data.tag,
      data: { url: data.url || '/' }
    })
  )
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const target = new URL((event.notification.data && event.notification.data.url) || '/', self.location.origin).href
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((windows) => {
      for (const client of windows) {
        if (client.url.startsWith(self.location.origin) && 'focus' in client) {
          return client.navigate(target).then((c) => (c || client).focus())
        }
      }
      return self.clients.openWindow(target)
    })
  )
})

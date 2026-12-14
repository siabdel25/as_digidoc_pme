/**
 * Base IndexedDB « digidoc », partagée entre la page et le Service Worker.
 *
 *   pending-uploads  (keyPath id, auto)  file d'uploads hors ligne (uploadQueue.js)
 *   session          (clé "current")     { access, refresh, username } : permet au
 *                                        Service Worker de rejouer les uploads
 *                                        (Background Sync) onglet fermé.
 *
 * ⚠ Le schéma (nom, version, stores) est DUPLIQUÉ dans public/sw-extras.js
 *   (script classique, sans import possible) : les garder identiques.
 */
export const DB_NAME = 'digidoc'
export const DB_VERSION = 2
export const UPLOADS = 'pending-uploads'
export const SESSION = 'session'

let dbPromise = null

export function openDb() {
  dbPromise ??= new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION)
    request.onupgradeneeded = () => {
      const db = request.result
      if (!db.objectStoreNames.contains(UPLOADS)) {
        db.createObjectStore(UPLOADS, { keyPath: 'id', autoIncrement: true })
      }
      if (!db.objectStoreNames.contains(SESSION)) {
        db.createObjectStore(SESSION)
      }
    }
    request.onsuccess = () => {
      const db = request.result
      // Une version plus récente (autre onglet, Service Worker) veut migrer : on libère.
      db.onversionchange = () => {
        db.close()
        dbPromise = null
      }
      resolve(db)
    }
    request.onerror = () => {
      dbPromise = null
      reject(request.error)
    }
  })
  return dbPromise
}

/** Exécute `callback(store)` dans une transaction ; résout avec `request.result` éventuel. */
export async function withStore(storeName, mode, callback) {
  const db = await openDb()
  return new Promise((resolve, reject) => {
    const transaction = db.transaction(storeName, mode)
    let request
    try {
      request = callback(transaction.objectStore(storeName))
    } catch (error) {
      reject(error)
      return
    }
    transaction.oncomplete = () => resolve(request?.result)
    transaction.onerror = () => reject(transaction.error)
  })
}

/** Copie de la session pour le Service Worker (best effort : IndexedDB peut être indisponible). */
export function saveSessionMirror(value) {
  if (typeof indexedDB === 'undefined') return Promise.resolve()
  return withStore(SESSION, 'readwrite', (store) =>
    value ? store.put(value, 'current') : store.delete('current')
  ).catch(() => {})
}

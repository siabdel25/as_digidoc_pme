/**
 * File d'attente d'uploads « offline-first » (MVP).
 *
 * Problème : un opérateur photographie une facture dans une zone sans réseau.
 * Solution :
 *   1. le fichier est stocké dans IndexedDB (les Blob ne tiennent pas dans
 *      localStorage) ;
 *   2. dès que `navigator.onLine` repasse à true (événement "online" ou
 *      vérification périodique), les fichiers sont envoyés un par un ;
 *   3. les uploads en échec réseau restent en file, les erreurs métier (400)
 *      marquent l'entrée en échec définitif.
 *
 * Alternative plus robuste en production : Background Sync API (Workbox
 * `backgroundSync`), qui rejoue la requête même si l'onglet est fermé. Elle
 * n'est supportée que par Chromium ; cette file JS fonctionne partout.
 */
import { documentsApi } from './api'

const DB_NAME = 'digidoc'
const DB_VERSION = 1
const STORE = 'pending-uploads'
const SYNC_INTERVAL_MS = 30_000

let dbPromise = null
let syncing = false

function openDb() {
  dbPromise ??= new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION)
    request.onupgradeneeded = () => {
      const db = request.result
      if (!db.objectStoreNames.contains(STORE)) {
        db.createObjectStore(STORE, { keyPath: 'id', autoIncrement: true })
      }
    }
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
  return dbPromise
}

async function tx(mode, callback) {
  const db = await openDb()
  return new Promise((resolve, reject) => {
    const transaction = db.transaction(STORE, mode)
    const store = transaction.objectStore(STORE)
    let result
    try {
      result = callback(store)
    } catch (error) {
      reject(error)
      return
    }
    transaction.oncomplete = () => resolve(result)
    transaction.onerror = () => reject(transaction.error)
  })
}

export async function enqueue({ blob, filename, source = 'PWA', documentType = 'invoice' }) {
  await tx('readwrite', (store) =>
    store.add({ blob, filename, source, documentType, queuedAt: Date.now() })
  )
  // On tente immédiatement : si le réseau est là, le fichier part tout de suite.
  if (typeof navigator === 'undefined' || navigator.onLine) {
    syncPending()
  }
}

export async function pendingItems() {
  return tx('readonly', (store) => new Promise((resolve) => {
    const request = store.getAll()
    request.onsuccess = () => resolve(request.result || [])
  }))
}

async function remove(id) {
  await tx('readwrite', (store) => store.delete(id))
}

/**
 * Envoie les éléments en attente. Renvoie { sent, remaining }.
 * Verrou `syncing` : empêche deux synchronisations simultanées.
 */
export async function syncPending() {
  if (syncing) return { sent: 0, remaining: (await pendingItems()).length }
  syncing = true
  let sent = 0
  try {
    const items = await pendingItems()
    for (const item of items) {
      const form = new FormData()
      form.append('file', item.blob, item.filename)
      form.append('source', item.source)
      form.append('document_type', item.documentType)
      try {
        await documentsApi.upload(form)
        await remove(item.id)
        sent += 1
      } catch (error) {
        // 4xx : le fichier ne sera jamais accepté -> on le retire de la file.
        if (error.response && error.response.status >= 400 && error.response.status < 500) {
          await remove(item.id)
          window.dispatchEvent(
            new CustomEvent('digidoc:upload-failed', {
              detail: { filename: item.filename, message: error.userMessage || 'Rejeté par le serveur.' }
            })
          )
        } else {
          // Erreur réseau / 5xx : on s'arrête, on réessaiera plus tard.
          break
        }
      }
    }
    return { sent, remaining: (await pendingItems()).length }
  } finally {
    syncing = false
  }
}

/** Branche les écouteurs de reconnexion. À appeler une fois au démarrage. */
export function startSyncWatcher() {
  window.addEventListener('online', () => syncPending())
  setInterval(() => {
    if (navigator.onLine) syncPending()
  }, SYNC_INTERVAL_MS)
}

/**
 * File d'attente d'uploads « offline-first ».
 *
 * Problème : un opérateur photographie une facture dans une zone sans réseau.
 * Solution :
 *   1. le fichier est stocké dans IndexedDB (les Blob ne tiennent pas dans
 *      localStorage), étiqueté avec son PROPRIÉTAIRE (`owner` = utilisateur
 *      connecté) : il ne partira jamais sous le compte d'un autre utilisateur
 *      du même appareil (ni donc dans une autre organisation) ;
 *   2. Background Sync (Chromium) : le Service Worker (public/sw-extras.js)
 *      rejoue la file dès le retour du réseau, MÊME ONGLET FERMÉ ;
 *   3. partout ailleurs (Firefox, Safari) et en complément : la page envoie la
 *      file à l'événement "online" et toutes les 30 s ;
 *   4. un verrou Web Locks (`digidoc-upload`) partagé avec le Service Worker
 *      empêche deux envois simultanés du même fichier ;
 *   5. erreurs réseau / 5xx : le fichier reste en file ; 4xx : retiré (il ne
 *      sera jamais accepté) et signalé à l'utilisateur.
 */
import { documentsApi } from './api'
import { session } from './auth'
import { UPLOADS, withStore } from './offlineStore'

const SYNC_TAG = 'digidoc-upload'
const LOCK_NAME = 'digidoc-upload'
const SYNC_INTERVAL_MS = 30_000

function currentOwner() {
  return session.user?.username || null
}

/** Fichiers de l'utilisateur courant (les entrées sans `owner` datent d'avant le multi-compte). */
function ownedBy(owner) {
  return (item) => !item.owner || item.owner === owner
}

export async function enqueue({ blob, filename, source = 'PWA', documentType = 'invoice' }) {
  await withStore(UPLOADS, 'readwrite', (store) =>
    store.add({ blob, filename, source, documentType, owner: currentOwner(), queuedAt: Date.now() })
  )
  await registerBackgroundSync()
  // On tente immédiatement : si le réseau est là, le fichier part tout de suite.
  if (typeof navigator === 'undefined' || navigator.onLine) {
    syncPending()
  }
}

async function registerBackgroundSync() {
  try {
    const registration = await navigator.serviceWorker?.ready
    await registration?.sync?.register(SYNC_TAG)
  } catch {
    /* Background Sync non supporté : la synchronisation côté page prend le relais. */
  }
}

async function allItems() {
  return (await withStore(UPLOADS, 'readonly', (store) => store.getAll())) || []
}

/** Éléments en attente de l'utilisateur connecté. */
export async function pendingItems() {
  return (await allItems()).filter(ownedBy(currentOwner()))
}

async function remove(id) {
  await withStore(UPLOADS, 'readwrite', (store) => store.delete(id))
}

/** Exécute `task` sous le verrou partagé avec le Service Worker (si disponible). */
async function withUploadLock(task) {
  if (!navigator.locks) return task()
  // ifAvailable : si le Service Worker envoie déjà la file, on ne l'attend pas.
  return navigator.locks.request(LOCK_NAME, { ifAvailable: true }, (lock) =>
    lock ? task() : null
  )
}

/**
 * Envoie les éléments en attente de l'utilisateur connecté.
 * Renvoie { sent, remaining } (ou null si un autre contexte envoie déjà).
 */
export async function syncPending() {
  const owner = currentOwner()
  if (!owner) return { sent: 0, remaining: 0 } // pas de session : on attend la connexion

  const result = await withUploadLock(async () => {
    let sent = 0
    for (const item of (await allItems()).filter(ownedBy(owner))) {
      const form = new FormData()
      form.append('file', item.blob, item.filename)
      form.append('source', item.source)
      form.append('document_type', item.documentType)
      try {
        await documentsApi.upload(form)
        await remove(item.id)
        sent += 1
      } catch (error) {
        const status = error.response?.status
        // 4xx (hors 401, géré par le refresh / la reconnexion) : jamais accepté.
        if (status >= 400 && status < 500 && status !== 401) {
          await remove(item.id)
          window.dispatchEvent(
            new CustomEvent('digidoc:upload-failed', {
              detail: { filename: item.filename, message: error.userMessage || 'Rejeté par le serveur.' }
            })
          )
        } else {
          break // réseau / 5xx / session expirée : on réessaiera plus tard
        }
      }
    }
    return { sent, remaining: (await pendingItems()).length }
  })
  if (result?.sent) {
    window.dispatchEvent(new CustomEvent('digidoc:uploads-synced', { detail: result }))
  }
  return result
}

/** Messages du Service Worker après une synchronisation en arrière-plan. */
function onServiceWorkerMessage(event) {
  const data = event.data || {}
  if (data.type !== 'digidoc:uploads') return
  for (const failure of data.failed || []) {
    window.dispatchEvent(new CustomEvent('digidoc:upload-failed', { detail: failure }))
  }
  if (data.sent) {
    window.dispatchEvent(new CustomEvent('digidoc:uploads-synced', { detail: data }))
  }
}

/** Branche les écouteurs de reconnexion. À appeler une fois au démarrage. */
export function startSyncWatcher() {
  window.addEventListener('online', () => syncPending())
  navigator.serviceWorker?.addEventListener('message', onServiceWorkerMessage)
  setInterval(() => {
    if (navigator.onLine) syncPending()
  }, SYNC_INTERVAL_MS)
}

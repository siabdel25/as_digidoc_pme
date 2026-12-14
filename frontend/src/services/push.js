/**
 * Notifications Web Push (« Document prêt à vérifier », « Document rejeté »).
 *
 * Prérequis : Service Worker actif, HTTPS (ou localhost), et clés VAPID
 * configurées côté serveur (`GET /api/push/config/` -> enabled).
 * L'abonnement est rattaché à l'utilisateur connecté ; la déconnexion le
 * révoque (voir auth.logout).
 */
import { pushApi } from './api'

export function pushSupported() {
  return 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
}

async function currentSubscription() {
  const registration = await navigator.serviceWorker.ready
  return registration.pushManager.getSubscription()
}

/** { supported, serverEnabled, subscribed, permission } */
export async function pushStatus() {
  if (!pushSupported()) return { supported: false, serverEnabled: false, subscribed: false }
  const { data } = await pushApi.config()
  const subscription = data.enabled ? await currentSubscription() : null
  return {
    supported: true,
    serverEnabled: data.enabled,
    subscribed: Boolean(subscription),
    permission: Notification.permission
  }
}

function urlBase64ToUint8Array(base64) {
  const padding = '='.repeat((4 - (base64.length % 4)) % 4)
  const raw = atob((base64 + padding).replace(/-/g, '+').replace(/_/g, '/'))
  return Uint8Array.from(raw, (char) => char.charCodeAt(0))
}

export async function enablePush() {
  const { data } = await pushApi.config()
  if (!data.enabled) throw new Error("Les notifications push ne sont pas activées sur ce serveur.")
  const permission = await Notification.requestPermission()
  if (permission !== 'granted') throw new Error('Notifications refusées par le navigateur.')
  const registration = await navigator.serviceWorker.ready
  const subscription =
    (await registration.pushManager.getSubscription()) ||
    (await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(data.public_key)
    }))
  await pushApi.subscribe(subscription.toJSON())
}

export async function disablePush() {
  const subscription = await currentSubscription()
  if (!subscription) return
  await pushApi.unsubscribe(subscription.endpoint).catch(() => {})
  await subscription.unsubscribe()
}

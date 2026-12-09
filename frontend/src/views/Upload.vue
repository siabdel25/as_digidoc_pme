<script setup>
/**
 * Upload — capture photo (caméra arrière) OU sélection de fichier.
 *
 * ▸ Capture : `navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } })`
 *   - différé en PWA installée iOS : Safari ne redirige pas vers sa caméra
 *     native, on utilise donc la même API partout ;
 *   - le flux est dessiné dans un <canvas> puis exporté en JPEG
 *     (`toBlob`) avec un redimensionnement côté client (économie de bande
 *     passante sur réseau mobile) ;
 *   - ERRORS gérées : NotAllowedError (permission), NotFoundError (pas de
 *     caméra), NotReadableError (caméra occupée) …
 * ▸ Fichier : input type=file avec `capture="environment"` : le navigateur
 *   ouvre directement l'appareil photo natif sur mobile (fallback idéal).
 * ▸ Envoi : Axios (multipart) vers POST /api/documents/upload/ avec
 *   onUploadProgress ; hors ligne ou erreur réseau -> file IndexedDB.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { documentsApi, typeSlug } from '@/services/api'
import { enqueue } from '@/services/uploadQueue'

const route = useRoute()
const router = useRouter()

// ---------------------------------------------------------------------------
// État du formulaire
// ---------------------------------------------------------------------------
const source = ref(route.query.source === 'WATCHER' ? 'WATCHER' : 'PWA')
const documentType = ref('invoice')

const file = ref(null) // File prêt à envoyer
const previewUrl = ref('') // URL objet pour l'aperçu
const fileInput = ref(null)

const uploading = ref(false)
const progress = ref(0)
const error = ref('')
const result = ref(null) // Réponse 201 de l'API
const queuedOffline = ref(false)

// Caméra
const cameraOpen = ref(false)
const cameraError = ref('')
const videoEl = ref(null)
const canvasEl = ref(null)
let mediaStream = null
let facingMode = 'environment'

// ---------------------------------------------------------------------------
// Gestion du fichier
// ---------------------------------------------------------------------------
function setFile(blob, filename) {
  revokePreview()
  const ext = filename.split('.').pop()?.toLowerCase()
  const type = blob.type || (ext === 'pdf' ? 'application/pdf' : 'image/jpeg')
  file.value = new File([blob], filename, { type })
  previewUrl.value = URL.createObjectURL(file.value)
  error.value = ''
  result.value = null
  queuedOffline.value = false
}

function revokePreview() {
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value)
  previewUrl.value = ''
}

function onDrop(event) {
  event.currentTarget.classList.remove('dragover')
  const dropped = event.dataTransfer?.files?.[0]
  if (dropped) setFile(dropped, dropped.name)
}

function onFileSelected(event) {
  const selected = event.target.files?.[0]
  if (selected) setFile(selected, selected.name)
  // permet de re-sélectionner le même fichier
  event.target.value = ''
}

const isPdf = computed(() => file.value?.type === 'application/pdf')

// `onLine` est réactif (contrairement à `navigator.onLine`) : mis à jour par
// les événements navigateur, branchés dans onMounted / onBeforeUnmount.
const onLine = ref(navigator.onLine)
const syncOnline = () => (onLine.value = navigator.onLine)

/** Retire le fichier sélectionné (et libère l'URL d'aperçu). */
function clearFile() {
  revokePreview()
  file.value = null
  progress.value = 0
}
const fileSize = computed(() =>
  file.value ? `${(file.value.size / 1024 / 1024).toFixed(2)} Mo` : ''
)

// ---------------------------------------------------------------------------
// Caméra : getUserMedia
// ---------------------------------------------------------------------------
async function openCamera() {
  cameraError.value = ''
  if (!navigator.mediaDevices?.getUserMedia) {
    cameraError.value =
      "Votre navigateur ne supporte pas l'accès à la caméra (ou la page n'est pas servie en HTTPS). Utilisez le bouton « Choisir un fichier »."
    return
  }
  try {
    // `facingMode: "environment"` = caméra ARRIÈRE du smartphone.
    // `ideal` plutôt qu'`exact` : un ordinateur portable n'a qu'une webcam
    // frontale et refuserait `exact`.
    mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {
        facingMode: { ideal: facingMode },
        width: { ideal: 1920 },
        height: { ideal: 1080 }
      }
    })
    cameraOpen.value = true
    await nextTick()
    videoEl.value.srcObject = mediaStream
    await videoEl.value.play()
  } catch (err) {
    cameraError.value = explainCameraError(err)
    stopCamera()
  }
}

function explainCameraError(err) {
  switch (err.name) {
    case 'NotAllowedError':
    case 'SecurityError':
      return 'Accès à la caméra refusé. Autorisez la caméra dans les réglages du navigateur, ou choisissez un fichier.'
    case 'NotFoundError':
    case 'OverconstrainedError':
      return 'Aucune caméra détectée sur cet appareil. Utilisez la sélection de fichier.'
    case 'NotReadableError':
      return "La caméra est déjà utilisée par une autre application. Fermez-la puis réessayez."
    default:
      return `Impossible d'ouvrir la caméra (${err.name || 'erreur inconnue'}).`
  }
}

/**
 * Capture : on dessine la frame courante de la vidéo dans un canvas, puis on
 * exporte en JPEG (qualité 0.9). La largeur est limitée à 2000 px pour rester
 * lisibles par l'OCR tout en gardant un fichier < 1 Mo.
 */
function capturePhoto() {
  const video = videoEl.value
  const canvas = canvasEl.value
  if (!video || !canvas) return

  const MAX_WIDTH = 2000
  const scale = Math.min(1, MAX_WIDTH / video.videoWidth)
  canvas.width = Math.round(video.videoWidth * scale)
  canvas.height = Math.round(video.videoHeight * scale)

  const ctx = canvas.getContext('2d')
  ctx.drawImage(video, 0, 0, canvas.width, canvas.height)

  canvas.toBlob(
    (blob) => {
      if (!blob) {
        cameraError.value = 'La capture a échoué. Réessayez.'
        return
      }
      const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
      setFile(blob, `photo_${stamp}.jpg`)
      stopCamera()
    },
    'image/jpeg',
    0.9
  )
}

async function switchCamera() {
  facingMode = facingMode === 'environment' ? 'user' : 'environment'
  stopCamera()
  await openCamera()
}

function stopCamera() {
  mediaStream?.getTracks().forEach((track) => track.stop())
  mediaStream = null
  cameraOpen.value = false
}

// ---------------------------------------------------------------------------
// Envoi
// ---------------------------------------------------------------------------
function buildFormData() {
  const form = new FormData()
  form.append('file', file.value, file.value.name)
  form.append('source', source.value)
  form.append('document_type', documentType.value)
  return form
}

async function submit() {
  if (!file.value || uploading.value) return
  error.value = ''
  result.value = null
  uploading.value = true
  progress.value = 0

  // Hors ligne : on met directement en file d'attente (IndexedDB).
  if (!onLine.value) {
    await queueForLater()
    return
  }

  try {
    const { data } = await documentsApi.upload(buildFormData(), {
      onUploadProgress: (event) => {
        if (event.total) progress.value = Math.round((event.loaded / event.total) * 100)
      }
    })
    progress.value = 100
    result.value = data
    revokePreview()
    file.value = null
  } catch (err) {
    // Échec réseau (pas de réponse) : on garde le document pour plus tard.
    if (!err.response) {
      await queueForLater()
    } else {
      error.value = err.userMessage || "L'envoi a été refusé par le serveur."
    }
  } finally {
    uploading.value = false
  }
}

async function queueForLater() {
  try {
    await enqueue({
      blob: file.value,
      filename: file.value.name,
      source: source.value,
      documentType: documentType.value
    })
    queuedOffline.value = true
    revokePreview()
    file.value = null
    window.dispatchEvent(new Event('online'))
  } catch {
    error.value = "Impossible de mettre le document en file d'attente locale (stockage plein ?)."
  } finally {
    uploading.value = false
  }
}

function resetForm() {
  result.value = null
  queuedOffline.value = false
  error.value = ''
  progress.value = 0
}

function openResult() {
  router.push({
    name: 'document-detail',
    params: { slug: typeSlug(result.value.document.document_type), id: result.value.document.id }
  })
}

// ---------------------------------------------------------------------------
// Cycle de vie
// ---------------------------------------------------------------------------
onMounted(() => {
  window.addEventListener('online', syncOnline)
  window.addEventListener('offline', syncOnline)
  // Le manifest expose un raccourci « Scanner » (/upload?camera=1) : ouverture
  // directe de la caméra dans ce cas.
  if (route.query.camera === '1') openCamera()
})

onBeforeUnmount(() => {
  window.removeEventListener('online', syncOnline)
  window.removeEventListener('offline', syncOnline)
  stopCamera()
  revokePreview()
})
</script>

<template>
  <div class="row justify-content-center">
    <div class="col-12 col-lg-8 col-xl-7">
      <h1 class="h4 mb-1">Nouveau document</h1>
      <p class="text-secondary small mb-3">
        Photographiez votre document ou importez un fichier (JPEG, PNG, PDF — 20 Mo max).
      </p>

      <!-- ============================ Caméra ============================ -->
      <div v-if="cameraOpen" class="card mb-3 border-primary">
        <div class="card-body">
          <video ref="videoEl" class="camera-view" playsinline muted autoplay></video>
          <div class="d-flex gap-2 mt-3">
            <button class="btn btn-primary flex-fill touch-target" @click="capturePhoto">
              <i class="bi bi-camera-fill"></i> Capturer
            </button>
            <button class="btn btn-outline-secondary touch-target" title="Changer de caméra" @click="switchCamera">
              <i class="bi bi-arrow-repeat"></i>
            </button>
            <button class="btn btn-outline-danger touch-target" title="Fermer la caméra" @click="stopCamera">
              <i class="bi bi-x-lg"></i>
            </button>
          </div>
          <canvas ref="canvasEl" class="d-none"></canvas>
        </div>
      </div>

      <!-- ============================ Sélections ============================ -->
      <div v-if="!cameraOpen" class="card mb-3">
        <div class="card-body">
          <div class="row g-2 mb-3">
            <div class="col-6">
              <button class="btn btn-primary w-100 touch-target" type="button" @click="openCamera">
                <i class="bi bi-camera-fill"></i> Prendre une photo
              </button>
            </div>
            <div class="col-6">
              <button class="btn btn-outline-primary w-100 touch-target" type="button" @click="fileInput.click()">
                <i class="bi bi-folder2-open"></i> Choisir un fichier
              </button>
            </div>
          </div>

          <div
            class="drop-zone"
            @dragover.prevent="$event.currentTarget.classList.add('dragover')"
            @dragleave="$event.currentTarget.classList.remove('dragover')"
            @drop.prevent="onDrop"
          >
            <i class="bi bi-cloud-arrow-up fs-2 text-secondary d-block mb-1"></i>
            <span class="small text-secondary">…ou déposez un fichier ici (ordinateur)</span>
            <div class="mt-2">
              <label class="btn btn-sm btn-outline-secondary" for="file-input">Parcourir</label>
            </div>
          </div>

          <input
            id="file-input"
            ref="fileInput"
            type="file"
            class="visually-hidden"
            accept="image/jpeg,image/png,image/webp,application/pdf"
            capture="environment"
            @change="onFileSelected"
          />

          <div v-if="cameraError" class="alert alert-warning mt-3 mb-0 small">
            <i class="bi bi-exclamation-triangle"></i> {{ cameraError }}
          </div>
        </div>
      </div>

      <!-- ============================ Aperçu ============================ -->
      <div v-if="file && !cameraOpen" class="card mb-3">
        <div class="card-body">
          <div class="d-flex gap-3 align-items-start">
            <div class="flex-shrink-0">
              <img v-if="!isPdf" :src="previewUrl" alt="Aperçu du document" class="rounded shadow-sm" style="width: 96px; height: 96px; object-fit: cover" />
              <div v-else class="bg-light rounded d-flex align-items-center justify-content-center" style="width: 96px; height: 96px">
                <i class="bi bi-file-earmark-pdf text-danger fs-2"></i>
              </div>
            </div>
            <div class="flex-grow-1 min-w-0">
              <div class="fw-semibold text-truncate">{{ file.name }}</div>
              <div class="small text-secondary mb-2">{{ fileSize }} · {{ file.type || 'type inconnu' }}</div>

              <div class="row g-2">
                <div class="col-12 col-sm-6">
                  <label class="form-label small fw-semibold mb-1" for="document_type">Type de document</label>
                  <select id="document_type" v-model="documentType" class="form-select form-select-sm" :disabled="uploading">
                    <option value="invoice">Facture</option>
                    <option value="quote">Devis</option>
                    <option value="delivery_note">Bon de livraison</option>
                  </select>
                </div>
                <div class="col-12 col-sm-6">
                  <label class="form-label small fw-semibold mb-1" for="source">Source</label>
                  <select id="source" v-model="source" class="form-select form-select-sm" :disabled="uploading">
                    <option value="PWA">Application mobile (priorité haute)</option>
                    <option value="WATCHER">Répertoire surveillé (priorité normale)</option>
                  </select>
                </div>
              </div>
            </div>
          </div>

          <div v-if="uploading" class="mt-3">
            <div class="progress" style="height: 8px">
              <div class="progress-bar progress-bar-striped progress-bar-animated" :style="{ width: `${progress}%` }"></div>
            </div>
            <div class="small text-secondary mt-1">Envoi… {{ progress }} %</div>
          </div>

          <div class="d-flex gap-2 mt-3">
            <button class="btn btn-success flex-fill touch-target" :disabled="uploading" @click="submit">
              <span v-if="uploading" class="spinner-border spinner-border-sm me-1"></span>
              <i v-else class="bi bi-send"></i> Envoyer
            </button>
            <button class="btn btn-outline-secondary touch-target" :disabled="uploading" title="Supprimer" @click="clearFile">
              <i class="bi bi-trash"></i>
            </button>
          </div>
          <div v-if="!onLine" class="small text-warning-emphasis mt-2">
            <i class="bi bi-wifi-off"></i> Hors ligne : le document sera envoyé dès le retour du réseau.
            <button v-if="!uploading" class="btn btn-sm btn-link p-0 align-baseline" @click="submit">Mettre en file maintenant</button>
          </div>
        </div>
      </div>

      <!-- ============================ Erreur ============================ -->
      <div v-if="error" class="alert alert-danger text-pre-wrap">
        <i class="bi bi-exclamation-octagon"></i> {{ error }}
      </div>

      <!-- ============================ Mise en file hors ligne ============================ -->
      <div v-if="queuedOffline" class="alert alert-warning d-flex align-items-center justify-content-between">
        <span><i class="bi bi-cloud-check"></i> Document mis en file : il sera envoyé automatiquement.</span>
        <button class="btn btn-sm btn-warning" @click="resetForm">OK</button>
      </div>

      <!-- ============================ Succès ============================ -->
      <div v-if="result" class="card border-success mb-3">
        <div class="card-body text-center py-4">
          <i class="bi bi-check-circle-fill text-success display-5"></i>
          <h2 class="h5 mt-2">Document reçu</h2>
          <p class="text-secondary small mb-3">
            {{ result.document.document_type_label }} #{{ result.document.id }} placé(e) dans la file
            <span class="badge text-bg-primary">{{ result.queue }}</span>.
            Le traitement OCR + IA a démarré.
          </p>
          <div class="d-flex gap-2 justify-content-center">
            <button class="btn btn-outline-primary" @click="resetForm">Scanner un autre</button>
            <button class="btn btn-primary" @click="openResult">Suivre le traitement</button>
          </div>
        </div>
      </div>

      <p class="small text-secondary text-center mt-4 mb-0">
        <i class="bi bi-shield-check"></i>
        Vos documents sont transmis via une connexion authentifiée (JWT).
      </p>
    </div>
  </div>
</template>

<style scoped>
.text-pre-wrap {
  white-space: pre-wrap;
}
.min-w-0 {
  min-width: 0;
}
</style>

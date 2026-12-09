<script setup>
/**
 * Coquille de l'application.
 *
 * - Navbar Bootstrap (desktop) + barre de navigation basse (mobile) ;
 * - indicateur de connexion réseau (online / offline) ;
 * - bandeau PWA "prêt hors ligne" et "mise à jour disponible" ;
 * - toast global pour les erreurs réseau / uploads différés.
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { getAccessToken } from '@/services/auth'
import { currentVersion, formatReleaseDate, loadVersion } from '@/services/version'
import { pendingItems, startSyncWatcher } from '@/services/uploadQueue'
import AboutModal from '@/components/AboutModal.vue'

const route = useRoute()

// ---------------------------------------------------------------------------
// Réseau
// ---------------------------------------------------------------------------
const online = ref(navigator.onLine)
const pendingCount = ref(0)
const swBanner = ref(null) // 'offline-ready' | 'update-available' | null
const swUpdate = ref(null)
const toast = ref(null)

function updateOnline() {
  online.value = navigator.onLine
}

async function refreshPendingCount() {
  try {
    pendingCount.value = (await pendingItems()).length
  } catch {
    pendingCount.value = 0
  }
}

function showToast(message, variant = 'warning') {
  toast.value = { message, variant }
  window.clearTimeout(showToast._timer)
  showToast._timer = window.setTimeout(() => (toast.value = null), 6000)
}

function onSwEvent(event) {
  swBanner.value = event.detail.type
  swUpdate.value = event.detail.updateSW || null
}

function onUploadFailed(event) {
  showToast(`« ${event.detail.filename} » n'a pas pu être envoyé : ${event.detail.message}`, 'danger')
}

function onUploadsSynced() {
  refreshPendingCount()
  showToast('Les documents en attente ont été envoyés.', 'success')
}

onMounted(() => {
  loadVersion().then((info) => (version.value = info))
  window.addEventListener('online', updateOnline)
  window.addEventListener('offline', updateOnline)
  window.addEventListener('digidoc:sw', onSwEvent)
  window.addEventListener('digidoc:upload-failed', onUploadFailed)
  window.addEventListener('digidoc:uploads-synced', onUploadsSynced)
  startSyncWatcher()
  refreshPendingCount()
})

onBeforeUnmount(() => {
  window.removeEventListener('online', updateOnline)
  window.removeEventListener('offline', updateOnline)
  window.removeEventListener('digidoc:sw', onSwEvent)
  window.removeEventListener('digidoc:upload-failed', onUploadFailed)
  window.removeEventListener('digidoc:uploads-synced', onUploadsSynced)
})

// ---------------------------------------------------------------------------
// Navigation
// ---------------------------------------------------------------------------
const links = [
  { to: '/', label: 'Documents', icon: 'bi-collection' },
  { to: '/upload', label: 'Scanner', icon: 'bi-camera' }
]

// Version affichée dans les menus (navbar, barre mobile, pied de page, modale)
const aboutRef = ref(null)
function openAbout() {
  aboutRef.value?.show()
}

const version = ref(currentVersion())
const versionLabel = computed(() => version.value.label || 'v?')
const releaseLabel = computed(() => formatReleaseDate(version.value.release_date))

const isUpload = computed(() => route.path.startsWith('/upload'))
const hasToken = computed(() => Boolean(getAccessToken()))

function applyUpdate() {
  swUpdate.value?.(true)
  swBanner.value = null
}
</script>

<template>
  <!-- ======================= Navbar (≥ md) ======================= -->
  <nav class="navbar navbar-expand-md bg-primary shadow-sm sticky-top" data-bs-theme="dark">
    <div class="container">
      <RouterLink class="navbar-brand d-flex align-items-center gap-2 fw-semibold" to="/">
        <i class="bi bi-file-earmark-check fs-4"></i>
        <span>Digidoc <span class="fw-light">PME</span></span>
      </RouterLink>

      <div class="d-none d-md-flex gap-2">
        <RouterLink
          v-for="link in links"
          :key="link.to"
          :to="link.to"
          class="btn btn-sm"
          :class="route.path === link.to ? 'btn-light' : 'btn-outline-light'"
        >
          <i class="bi" :class="link.icon"></i> {{ link.label }}
        </RouterLink>
      </div>

      <div class="d-flex align-items-center gap-2">
        <button
          type="button"
          class="btn btn-sm btn-outline-light d-none d-md-inline-flex"
          title="Version et informations"
          @click="openAbout"
        >
          <i class="bi bi-info-circle"></i> À propos
          <span class="badge text-bg-light ms-1">{{ versionLabel }}</span>
        </button>
        <span
          class="badge user-select-none"
          :class="hasToken ? 'text-bg-light' : 'text-bg-warning'"
          :title="hasToken ? 'JWT présent dans les en-têtes Axios' : 'Aucun token JWT'"
        >
          <i class="bi bi-shield-lock"></i>
          <span class="d-none d-sm-inline ms-1">JWT</span>
        </span>
        <span v-if="pendingCount" class="badge text-bg-warning" title="Uploads en attente de réseau">
          <i class="bi bi-cloud-arrow-up"></i> {{ pendingCount }}
        </span>
      </div>
    </div>
  </nav>

  <!-- ======================= Bandeaux ======================= -->
  <div v-if="!online" class="alert alert-warning rounded-0 mb-0 py-2 text-center small">
    <i class="bi bi-wifi-off"></i>
    Hors ligne — vous pouvez continuer à scanner : les envois reprendront automatiquement.
  </div>

  <div v-if="swBanner" class="alert alert-info rounded-0 mb-0 py-2 small d-flex justify-content-between align-items-center">
    <span>
      <i class="bi bi-download"></i>
      <template v-if="swBanner === 'offline-ready'">
        Application prête au fonctionnement hors ligne.
      </template>
      <template v-else>
        Une nouvelle version de Digidoc est disponible.
      </template>
    </span>
    <button
      v-if="swBanner === 'update-available'"
      class="btn btn-sm btn-primary"
      @click="applyUpdate"
    >
      Mettre à jour
    </button>
    <button v-else class="btn-close btn-sm" aria-label="Fermer" @click="swBanner = null"></button>
  </div>

  <!-- ======================= Contenu ======================= -->
  <main class="container py-3 py-md-4">
    <RouterView />
  </main>

  <!-- ======================= Pied de page (desktop) ======================= -->
  <footer class="d-none d-md-block border-top bg-white mt-4 py-3">
    <div class="container d-flex flex-wrap justify-content-between align-items-center gap-2 small text-secondary">
      <span>
        <strong class="text-body">Digidoc PME</strong> — version
        <span class="badge text-bg-light border">{{ versionLabel }}</span>
        · sortie le {{ releaseLabel }}
      </span>
      <span class="d-flex align-items-center gap-3">
        <a href="/api/version/" target="_blank" rel="noopener" class="link-secondary text-decoration-none">
          <i class="bi bi-braces"></i> API
        </a>
        <button type="button" class="btn btn-link btn-sm p-0 link-secondary text-decoration-none" @click="openAbout">
          <i class="bi bi-info-circle"></i> À propos
        </button>
      </span>
    </div>
  </footer>

  <!-- ======================= Barre basse (mobile) ======================= -->
  <nav class="d-md-none fixed-bottom bg-white border-top shadow-sm d-flex" style="padding-bottom: var(--safe-bottom)">
    <RouterLink
      to="/"
      class="flex-fill text-center text-decoration-none py-2 touch-target"
      :class="!isUpload ? 'text-primary' : 'text-secondary'"
    >
      <i class="bi bi-collection fs-5 d-block"></i>
      <small>Documents</small>
    </RouterLink>
    <RouterLink
      to="/upload"
      class="flex-fill text-center text-decoration-none py-2 touch-target"
      :class="isUpload ? 'text-primary' : 'text-secondary'"
    >
      <i class="bi bi-camera fs-5 d-block"></i>
      <small>Scanner</small>
    </RouterLink>
    <button
      type="button"
      class="flex-fill text-center bg-transparent border-0 py-2 touch-target text-secondary"
      @click="openAbout"
    >
      <i class="bi bi-info-circle fs-5 d-block"></i>
      <small>À propos</small>
    </button>
  </nav>

  <!-- ======================= Modale « À propos » ======================= -->
  <AboutModal ref="aboutRef" />

  <!-- ======================= Toast global ======================= -->
  <div class="toast-container position-fixed bottom-0 start-50 translate-middle-x p-3 mb-5">
    <div v-if="toast" class="toast show align-items-center border-0" :class="`text-bg-${toast.variant}`" role="alert">
      <div class="d-flex">
        <div class="toast-body">{{ toast.message }}</div>
        <button type="button" class="btn-close btn-close-white me-2 m-auto" @click="toast = null"></button>
      </div>
    </div>
  </div>
</template>

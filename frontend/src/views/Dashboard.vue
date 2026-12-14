<script setup>
/**
 * Dashboard — liste paginée des documents.
 *
 *   GET /api/documents/?status=&type=&date_from=&date_to=&search=&page=
 *
 * Fonctionnalités :
 *  - cartes d'agrégats (GET /api/documents/stats/) ;
 *  - recherche (debounce 350 ms), filtres statut / type / dates ;
 *  - pagination serveur (count / page / num_pages renvoyés par l'API) ;
 *  - tableau Bootstrap responsive (cartes empilées sur mobile) ;
 *  - mise à jour en temps réel (SSE, services/events.js) ; polling 5 s de secours
 *    si le flux est coupé et que des documents sont en cours ;
 *  - corbeille : bascule « Corbeille », restauration d'un document.
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { documentsApi } from '@/services/api'
import { onDocumentEvent, realtime } from '@/services/events'
import StatusBadge from '@/components/StatusBadge.vue'
import TypeIcon from '@/components/TypeIcon.vue'

const route = useRoute()
const router = useRouter()

// ---------------------------------------------------------------------------
// État
// ---------------------------------------------------------------------------
const documents = ref([])
const loading = ref(false)
const error = ref('')
const pageInfo = reactive({ count: 0, page: 1, num_pages: 1, page_size: 20 })
const stats = ref(null)
const showTrash = ref(route.query.trash === '1')
const restoring = ref('')

const filters = reactive({
  status: '', // '' = tous
  type: '',
  search: '',
  date_from: '',
  date_to: ''
})

const STATUSES = [
  { value: '', label: 'Tous les statuts' },
  { value: 'PENDING', label: 'En attente' },
  { value: 'PROCESSING', label: 'En cours' },
  { value: 'SUBMITTED', label: 'À vérifier' },
  { value: 'VERIFIED', label: 'Validé' },
  { value: 'REJECTED', label: 'Rejeté' }
]

const TYPES = [
  { value: '', label: 'Tous les types' },
  { value: 'invoice', label: 'Factures' },
  { value: 'quote', label: 'Devis' },
  { value: 'delivery_note', label: 'Bons de livraison' }
]

// ---------------------------------------------------------------------------
// Chargement
// ---------------------------------------------------------------------------
async function loadDocuments() {
  loading.value = true
  error.value = ''
  const params = { page: pageInfo.page }
  Object.entries(filters).forEach(([key, value]) => {
    if (value) params[key] = value
  })
  if (showTrash.value) params.trash = '1'
  try {
    const { data } = await documentsApi.list(params)
    documents.value = data.results
    Object.assign(pageInfo, {
      count: data.count,
      page: data.page,
      num_pages: data.num_pages,
      page_size: data.page_size
    })
  } catch (err) {
    error.value = err.userMessage || 'Impossible de charger les documents.'
  } finally {
    loading.value = false
  }
}

async function loadStats() {
  try {
    stats.value = (await documentsApi.stats()).data
  } catch {
    /* Les cartes sont décoratives : un échec ne bloque pas la liste. */
  }
}

/** Polling de secours : seulement sans temps réel, et s'il reste des documents en cours. */
async function pollIfProcessing() {
  if (realtime.connected) return
  if (!(stats.value?.by_status?.PROCESSING || stats.value?.by_status?.PENDING)) return
  await Promise.all([loadDocuments(), loadStats()])
}

/** Événement temps réel : rechargement groupé (plusieurs événements -> un appel). */
let refreshTimer = null
function onEvent() {
  window.clearTimeout(refreshTimer)
  refreshTimer = window.setTimeout(() => {
    loadDocuments()
    loadStats()
  }, 300)
}

let pollTimer = null
let searchTimer = null
let stopEvents = null

function toggleTrash() {
  showTrash.value = !showTrash.value
  const query = { ...route.query }
  if (showTrash.value) query.trash = '1'
  else delete query.trash
  router.replace({ query })
  goToPage(1)
}

async function restoreDocument(doc) {
  restoring.value = doc.uuid
  try {
    await documentsApi.restore({ uuid: doc.uuid })
    await Promise.all([loadDocuments(), loadStats()])
  } catch (err) {
    error.value = err.userMessage || 'Restauration impossible.'
  } finally {
    restoring.value = ''
  }
}

// ---------------------------------------------------------------------------
// Interactions
// ---------------------------------------------------------------------------
/** Recherche : synchronise l'URL (?search=) et attend 350 ms avant d'appeler l'API. */
watch(
  () => filters.search,
  (value) => {
    window.clearTimeout(searchTimer)
    searchTimer = window.setTimeout(() => {
      if (value.trim()) router.replace({ query: { ...route.query, search: value.trim() } })
      else {
        const query = { ...route.query }
        delete query.search
        router.replace({ query })
      }
      goToPage(1)
    }, 350)
  }
)

/** Filtres instantanés (select / dates) : on revient à la page 1. */
watch(
  () => [filters.status, filters.type, filters.date_from, filters.date_to],
  () => goToPage(1)
)

function goToPage(page) {
  pageInfo.page = Math.min(Math.max(page, 1), Math.max(pageInfo.num_pages, 1))
  loadDocuments()
}

function resetFilters() {
  Object.assign(filters, { status: '', type: '', source: '', search: '', date_from: '', date_to: '' })
  router.replace({ query: showTrash.value ? { trash: '1' } : {} })
  goToPage(1)
}

const hasFilters = computed(
  () => Boolean(filters.status || filters.type || filters.search || filters.date_from || filters.date_to)
)

/** Pages affichées dans la pagination (fenêtre glissante de 5). */
const visiblePages = computed(() => {
  const total = pageInfo.num_pages
  const current = pageInfo.page
  const start = Math.max(1, Math.min(current - 2, total - 4))
  return Array.from({ length: Math.min(5, total) }, (_, i) => start + i)
})

function formatDate(value) {
  if (!value) return '—'
  const date = new Date(value)
  return date.toLocaleDateString('fr-FR', { day: '2-digit', month: 'short', year: 'numeric' })
}

function formatAmount(meta) {
  if (meta?.amount == null) return '—'
  const value = Number(meta.amount)
  if (Number.isNaN(value)) return meta.amount
  try {
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency: meta.currency || 'EUR'
    }).format(value)
  } catch {
    return `${meta.amount} ${meta.currency || ''}`
  }
}

function openDocument(doc) {
  router.push({ name: 'document', params: { uuid: doc.uuid } })
}

function percent(value) {
  return value == null ? '—' : `${Math.round(value * 100)} %`
}

const cards = computed(() => [
  { key: 'total', label: 'Documents', value: stats.value?.total ?? pageInfo.count, icon: 'bi-collection', color: 'primary' },
  { key: 'submitted', label: 'À vérifier', value: stats.value?.by_status?.SUBMITTED ?? 0, icon: 'bi-clipboard-check', color: 'warning' },
  { key: 'processing', label: 'En cours', value: (stats.value?.by_status?.PROCESSING ?? 0) + (stats.value?.by_status?.PENDING ?? 0), icon: 'bi-gear', color: 'info' },
  { key: 'verified', label: 'Validés', value: stats.value?.by_status?.VERIFIED ?? 0, icon: 'bi-check2-circle', color: 'success' }
])

// ---------------------------------------------------------------------------
// Cycle de vie
// ---------------------------------------------------------------------------
onMounted(async () => {
  if (route.query.search) filters.search = String(route.query.search)
  await Promise.all([loadDocuments(), loadStats()])
  stopEvents = onDocumentEvent(onEvent)
  pollTimer = window.setInterval(pollIfProcessing, 5000)
})

onBeforeUnmount(() => {
  window.clearInterval(pollTimer)
  window.clearTimeout(searchTimer)
  window.clearTimeout(refreshTimer)
  stopEvents?.()
})
</script>

<template>
  <div>
    <!-- En-tête -->
    <div class="d-flex flex-wrap align-items-center justify-content-between gap-2 mb-3">
      <div>
        <h1 class="h4 mb-0">{{ showTrash ? 'Corbeille' : 'Documents' }}</h1>
        <p class="text-secondary small mb-0">
          {{ pageInfo.count }} document<span v-if="pageInfo.count > 1">s</span>
          <span v-if="stats"> · moteur IA : {{ stats.processing_mode }}</span>
          <span v-if="realtime.connected" class="text-success"> · <i class="bi bi-broadcast"></i> temps réel</span>
        </p>
      </div>
      <div class="d-flex gap-2">
        <button
          type="button"
          class="btn"
          :class="showTrash ? 'btn-secondary' : 'btn-outline-secondary'"
          :aria-pressed="showTrash"
          @click="toggleTrash"
        >
          <i class="bi" :class="showTrash ? 'bi-arrow-left' : 'bi-trash3'"></i>
          {{ showTrash ? 'Retour aux documents' : 'Corbeille' }}
          <span v-if="!showTrash && stats?.trash" class="badge text-bg-light ms-1">{{ stats.trash }}</span>
        </button>
        <RouterLink v-if="!showTrash" to="/upload" class="btn btn-primary">
          <i class="bi bi-plus-lg"></i> Nouveau document
        </RouterLink>
      </div>
    </div>

    <div v-if="showTrash" class="alert alert-secondary small">
      <i class="bi bi-info-circle"></i>
      Les documents de la corbeille sont supprimés définitivement (fichier compris) à l'issue du délai de conservation.
    </div>

    <!-- Cartes d'agrégats -->
    <div v-if="!showTrash" class="row g-2 g-md-3 mb-3">
      <div v-for="card in cards" :key="card.key" class="col-6 col-md-3">
        <div class="card stat-card h-100">
          <div class="card-body d-flex align-items-center gap-3 py-3">
            <span class="rounded-circle d-flex align-items-center justify-content-center bg-opacity-10 flex-shrink-0" :class="`bg-${card.color}`" style="width: 44px; height: 44px">
              <i class="bi fs-5" :class="[card.icon, `text-${card.color}`]"></i>
            </span>
            <div>
              <div class="fs-4 fw-semibold lh-1">{{ card.value }}</div>
              <div class="text-secondary small">{{ card.label }}</div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Filtres -->
    <div class="card mb-3">
      <div class="card-body py-3">
        <div class="row g-2 align-items-end">
          <div class="col-12 col-lg-4">
            <label for="search" class="form-label small fw-semibold">Recherche</label>
            <div class="input-group">
              <span class="input-group-text"><i class="bi bi-search"></i></span>
              <input
                id="search"
                v-model="filters.search"
                type="search"
                class="form-control"
                placeholder="Numéro, fournisseur, client…"
                autocomplete="off"
              />
            </div>
          </div>
          <div class="col-6 col-lg-2">
            <label for="status" class="form-label small fw-semibold">Statut</label>
            <select id="status" v-model="filters.status" class="form-select">
              <option v-for="s in STATUSES" :key="s.value" :value="s.value">{{ s.label }}</option>
            </select>
          </div>
          <div class="col-6 col-lg-2">
            <label for="type" class="form-label small fw-semibold">Type</label>
            <select id="type" v-model="filters.type" class="form-select">
              <option v-for="t in TYPES" :key="t.value" :value="t.value">{{ t.label }}</option>
            </select>
          </div>
          <div class="col-6 col-lg-2">
            <label for="date_from" class="form-label small fw-semibold">Du</label>
            <input id="date_from" v-model="filters.date_from" type="date" class="form-control" />
          </div>
          <div class="col-6 col-lg-2">
            <label for="date_to" class="form-label small fw-semibold">Au</label>
            <input id="date_to" v-model="filters.date_to" type="date" class="form-control" />
          </div>
        </div>
        <div v-if="hasFilters" class="mt-2">
          <button class="btn btn-sm btn-link text-decoration-none px-0" @click="resetFilters">
            <i class="bi bi-x-circle"></i> Réinitialiser les filtres
          </button>
        </div>
      </div>
    </div>

    <!-- Erreur -->
    <div v-if="error" class="alert alert-danger d-flex justify-content-between align-items-center">
      <span class="text-pre-wrap"><i class="bi bi-exclamation-triangle"></i> {{ error }}</span>
      <button class="btn btn-sm btn-outline-danger" @click="loadDocuments">Réessayer</button>
    </div>

    <!-- Tableau -->
    <div class="card">
      <div class="table-responsive">
        <table class="table table-hover align-middle mb-0 table-mobile">
          <thead class="table-light">
            <tr>
              <th scope="col">Type</th>
              <th scope="col">Document</th>
              <th scope="col">Tiers</th>
              <th scope="col">Statut</th>
              <th scope="col">Confiance</th>
              <th scope="col">Reçu le</th>
              <th scope="col" class="text-end">Actions</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading && !documents.length">
              <td colspan="7" class="text-center py-5 text-secondary">
                <span class="spinner-border spinner-border-sm me-2" role="status"></span>
                Chargement…
              </td>
            </tr>
            <tr v-else-if="!documents.length">
              <td colspan="7" class="text-center py-5 text-secondary">
                <i class="bi fs-2 d-block mb-2" :class="showTrash ? 'bi-trash3' : 'bi-inbox'"></i>
                {{ showTrash ? 'La corbeille est vide.' : 'Aucun document ne correspond aux filtres.' }}
                <div v-if="!showTrash" class="mt-2">
                  <RouterLink to="/upload" class="btn btn-sm btn-primary">Scanner un document</RouterLink>
                </div>
              </td>
            </tr>
            <tr
              v-for="doc in documents"
              :key="doc.uuid"
              role="button"
              @click="openDocument(doc)"
            >
              <td data-label="Type"><TypeIcon :type="doc.document_type" /></td>
              <td data-label="Document">
                <div class="fw-semibold">{{ doc.metadata.number || `#${doc.id}` }}</div>
                <div class="small text-secondary">{{ doc.document_type_label }}</div>
              </td>
              <td data-label="Tiers">
                <template v-if="doc.metadata.counterparty">
                  {{ doc.metadata.counterparty }}
                </template>
                <template v-else-if="doc.metadata.tracking_number">
                  <span class="mono">{{ doc.metadata.tracking_number }}</span>
                </template>
                <span v-else class="text-secondary">—</span>
                <div v-if="doc.metadata.amount" class="small text-secondary">{{ formatAmount(doc.metadata) }}</div>
              </td>
              <td data-label="Statut"><StatusBadge :status="doc.status" :label="doc.status_label" /></td>
              <td data-label="Confiance">
                <div class="d-flex align-items-center gap-2" style="min-width: 90px">
                  <div class="progress flex-grow-1" style="height: 6px">
                    <div
                      class="progress-bar"
                      :class="(doc.confidence_score ?? 0) >= 0.8 ? 'bg-success' : 'bg-warning'"
                      :style="{ width: `${Math.round((doc.confidence_score ?? 0) * 100)}%` }"
                    ></div>
                  </div>
                  <span class="small text-secondary">{{ percent(doc.confidence_score) }}</span>
                </div>
              </td>
              <td data-label="Reçu le" class="small">{{ formatDate(doc.uploaded_at) }}</td>
              <td data-label="Détail" class="text-end">
                <button
                  v-if="showTrash"
                  type="button"
                  class="btn btn-sm btn-outline-secondary me-1"
                  :disabled="restoring === doc.uuid"
                  @click.stop="restoreDocument(doc)"
                >
                  <i class="bi bi-arrow-counterclockwise"></i>
                  <span class="d-none d-lg-inline ms-1">Restaurer</span>
                </button>
                <RouterLink
                  class="btn btn-sm btn-outline-primary"
                  :to="{ name: 'document', params: { uuid: doc.uuid } }"
                  @click.stop
                >
                  <i class="bi bi-arrow-right-circle"></i>
                  <span class="d-none d-lg-inline ms-1">Ouvrir</span>
                </RouterLink>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Pagination -->
      <div v-if="pageInfo.num_pages > 1" class="card-footer bg-white d-flex flex-wrap justify-content-between align-items-center gap-2">
        <small class="text-secondary">
          Page {{ pageInfo.page }} / {{ pageInfo.num_pages }} — {{ pageInfo.count }} résultats
        </small>
        <nav aria-label="Pagination des documents">
          <ul class="pagination pagination-sm mb-0">
            <li class="page-item" :class="{ disabled: pageInfo.page <= 1 }">
              <button class="page-link" aria-label="Précédent" @click="goToPage(pageInfo.page - 1)">
                <i class="bi bi-chevron-left"></i>
              </button>
            </li>
            <li
              v-for="p in visiblePages"
              :key="p"
              class="page-item"
              :class="{ active: p === pageInfo.page }"
            >
              <button class="page-link" @click="goToPage(p)">{{ p }}</button>
            </li>
            <li class="page-item" :class="{ disabled: pageInfo.page >= pageInfo.num_pages }">
              <button class="page-link" aria-label="Suivant" @click="goToPage(pageInfo.page + 1)">
                <i class="bi bi-chevron-right"></i>
              </button>
            </li>
          </ul>
        </nav>
      </div>
    </div>

    <p class="text-secondary small text-center mt-3 mb-0">
      <i class="bi bi-arrow-repeat"></i> La liste se met à jour automatiquement à chaque changement de statut.
    </p>
  </div>
</template>

<style scoped>
.text-pre-wrap {
  white-space: pre-wrap;
}
tbody tr {
  cursor: pointer;
}
</style>

<script setup>
/**
 * Détail / vérification d'un document (Human-in-the-Loop).
 *
 *   GET    /api/documents/<uuid>/              document + JSON IA + lignes + historique
 *   PATCH  /api/documents/<uuid>/              corrections (statut « À vérifier »)
 *   POST   /api/documents/<uuid>/transition/   verify | reject | reprocess
 *   DELETE /api/documents/<uuid>/              corbeille  ·  POST …/restore/
 *
 * Mise à jour en temps réel (SSE, services/events.js) ; si le flux est coupé,
 * polling toutes les 3 s tant que le document est en file / en cours.
 * Un ancien lien /documents/<type>/<id> est réécrit vers /documents/<uuid>.
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { documentsApi } from '@/services/api'
import { onDocumentEvent, realtime } from '@/services/events'
import StatusBadge from '@/components/StatusBadge.vue'
import TypeIcon from '@/components/TypeIcon.vue'

const props = defineProps({
  uuid: { type: String, default: '' },
  slug: { type: String, default: '' },
  id: { type: [String, Number], default: '' }
})

const router = useRouter()
const doc = ref(null)
const loading = ref(true)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const showRaw = ref(false)
const rejectReason = ref('')

const docRef = computed(() =>
  doc.value?.uuid ? { uuid: doc.value.uuid }
    : props.uuid ? { uuid: props.uuid } : { slug: props.slug, id: props.id }
)

const ACTIVE_STATUSES = ['PENDING', 'PROCESSING']
const isActive = computed(() => ACTIVE_STATUSES.includes(doc.value?.status))
const transitions = computed(() => doc.value?.available_transitions || [])
const canDecide = computed(() => transitions.value.includes('verify') || transitions.value.includes('reject'))
const canReprocess = computed(() => transitions.value.includes('reprocess'))
const canTrash = computed(() => doc.value && !doc.value.is_deleted && doc.value.status !== 'PROCESSING')

async function load({ silent = false } = {}) {
  if (!silent) loading.value = true
  try {
    doc.value = (await documentsApi.detail(docRef.value)).data
    error.value = ''
    // Ancien lien (type + id) : on réécrit l'URL avec l'identifiant global.
    if (!props.uuid && doc.value?.uuid) {
      router.replace({ name: 'document', params: { uuid: doc.value.uuid } })
    }
  } catch (err) {
    error.value = err.userMessage || 'Document introuvable.'
  } finally {
    loading.value = false
  }
}

async function run(request, message = '') {
  if (busy.value) return false
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    doc.value = (await request()).data
    notice.value = message
    return true
  } catch (err) {
    error.value = err.userMessage || 'Action impossible.'
    return false
  } finally {
    busy.value = false
  }
}

async function transition(action) {
  const messages = {
    verify: 'Document validé.',
    reject: 'Document rejeté.',
    reprocess: 'Analyse relancée : le document repasse en file de traitement.'
  }
  const ok = await run(() => documentsApi.transition(docRef.value, action, rejectReason.value), messages[action])
  if (ok) rejectReason.value = ''
}

async function trash() {
  if (!window.confirm('Mettre ce document à la corbeille ? Il restera restaurable pendant le délai de conservation.')) return
  await run(() => documentsApi.trash(docRef.value), 'Document placé dans la corbeille.')
}

async function restore() {
  await run(() => documentsApi.restore(docRef.value), 'Document restauré.')
}

// ---------------------------------------------------------------------------
// Correction des données extraites (HITL)
// ---------------------------------------------------------------------------
const FIELD_LABELS = {
  number: 'Numéro',
  supplier_name: 'Fournisseur',
  client_name: 'Client',
  carrier: 'Transporteur',
  tracking_number: 'Numéro de suivi',
  amount_ht: 'Montant HT',
  tax_amount: 'TVA',
  total_amount: 'Total TTC',
  currency: 'Devise',
  issue_date: "Date d'émission",
  due_date: "Date d'échéance",
  valid_until: 'Valide jusqu’au',
  delivered_at: 'Livré le',
  is_expired: 'Expiré'
}
const AMOUNT_FIELDS = ['amount_ht', 'tax_amount', 'total_amount']
const DATE_FIELDS = ['issue_date', 'due_date', 'valid_until']

const editing = ref(false)
const form = reactive({ fields: {}, lines: [] })
const formErrors = ref({})

function inputType(key) {
  if (AMOUNT_FIELDS.includes(key)) return 'number'
  if (DATE_FIELDS.includes(key)) return 'date'
  if (key === 'delivered_at') return 'datetime-local'
  return 'text'
}

/** Valeur API -> valeur de champ de formulaire. */
function toInput(key, value) {
  if (value == null) return ''
  if (key === 'delivered_at') {
    const date = new Date(value)
    const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000)
    return local.toISOString().slice(0, 16)
  }
  return String(value)
}

/** Valeur de formulaire -> valeur API (null pour un champ facultatif vidé). */
function fromInput(key, value) {
  if (value === '' || value == null) return ['number', 'currency'].includes(key) ? '' : null
  if (key === 'delivered_at') return new Date(value).toISOString()
  if (key === 'currency') return String(value).toUpperCase()
  return value
}

function lineSignature(lines) {
  return JSON.stringify(
    lines.map((l) => [
      String(l.description).trim(),
      Number(l.quantity ?? 1),
      l.unit_price === '' || l.unit_price == null ? null : Number(l.unit_price),
      Number(l.tax_rate ?? 0)
    ])
  )
}

function startEditing() {
  const values = doc.value.document_fields || {}
  form.fields = Object.fromEntries(
    doc.value.editable_fields.map((key) => [key, toInput(key, values[key])])
  )
  form.lines = (doc.value.lines || []).map((line) => ({
    description: line.description,
    quantity: String(line.quantity ?? '1'),
    unit_price: line.unit_price == null ? '' : String(line.unit_price),
    tax_rate: String(line.tax_rate ?? '20')
  }))
  formErrors.value = {}
  editing.value = true
}

function addLine() {
  form.lines.push({ description: '', quantity: '1', unit_price: '', tax_rate: '20' })
}

async function saveCorrections() {
  const original = doc.value.document_fields || {}
  const fields = {}
  for (const [key, value] of Object.entries(form.fields)) {
    if (value !== toInput(key, original[key])) fields[key] = fromInput(key, value)
  }
  const keptLines = form.lines.filter((line) => line.description.trim())
  const payload = { fields }
  if (lineSignature(keptLines) !== lineSignature(doc.value.lines || [])) {
    payload.lines = keptLines.map((line) => ({
      description: line.description.trim(),
      quantity: line.quantity || '1',
      unit_price: line.unit_price === '' ? null : line.unit_price,
      tax_rate: line.tax_rate || '0'
    }))
  }

  if (!Object.keys(fields).length && !payload.lines) {
    editing.value = false
    return
  }
  busy.value = true
  formErrors.value = {}
  error.value = ''
  try {
    doc.value = (await documentsApi.update(docRef.value, payload)).data
    editing.value = false
    notice.value = 'Corrections enregistrées. Vérifiez puis validez le document.'
  } catch (err) {
    const data = err.response?.data
    if (data?.fields && typeof data.fields === 'object') formErrors.value = data.fields
    if (data?.lines) formErrors.value = { ...formErrors.value, lines: data.lines }
    error.value = err.userMessage || 'Corrections refusées.'
  } finally {
    busy.value = false
  }
}

function fieldError(key) {
  const value = formErrors.value?.[key]
  return Array.isArray(value) ? value.join(' ') : value
}

// ---------------------------------------------------------------------------
// Affichage
// ---------------------------------------------------------------------------
const STATUS_STEPS = ['PENDING', 'PROCESSING', 'SUBMITTED', 'VERIFIED']
const currentStep = computed(() => {
  if (!doc.value) return 0
  if (doc.value.status === 'REJECTED') return 2
  return STATUS_STEPS.indexOf(doc.value.status)
})

const fields = computed(() => {
  const f = doc.value?.document_fields || {}
  return Object.entries(f)
    .filter(([key]) => key in FIELD_LABELS)
    .map(([key, value]) => ({ key, label: FIELD_LABELS[key], value }))
})

const HISTORY_LABELS = {
  process: 'traitement',
  submit: 'extraction terminée',
  verify: 'validation',
  reject: 'rejet',
  reprocess: 'relance',
  edit: 'correction',
  trash: 'corbeille',
  restore: 'restauration'
}

function money(value, currency = 'EUR') {
  if (value == null || value === '') return '—'
  const number = Number(value)
  if (Number.isNaN(number)) return value
  try {
    return new Intl.NumberFormat('fr-FR', { style: 'currency', currency: currency || 'EUR' }).format(number)
  } catch {
    return `${value} ${currency}`
  }
}

function formatDateTime(value) {
  if (!value) return '—'
  return new Date(value).toLocaleString('fr-FR', { dateStyle: 'medium', timeStyle: 'short' })
}

function percent(value) {
  return value == null ? '—' : `${Math.round(value * 100)} %`
}

// ---------------------------------------------------------------------------
// Cycle de vie : temps réel (SSE) + polling de secours
// ---------------------------------------------------------------------------
let pollTimer = null
let stopEvents = null

function onEvent(event) {
  if (editing.value || busy.value) return // ne pas écraser une saisie en cours
  if (event.kind === 'resync' || event.uuid === doc.value?.uuid) load({ silent: true })
}

onMounted(async () => {
  await load()
  stopEvents = onDocumentEvent(onEvent)
  pollTimer = window.setInterval(() => {
    if (!realtime.connected && isActive.value && !editing.value) load({ silent: true })
  }, 3000)
})

// Navigation d'un document à l'autre (même composant réutilisé par le routeur).
watch(() => props.uuid, (value, previous) => {
  if (value && previous && value !== doc.value?.uuid) {
    editing.value = false
    doc.value = null
    load()
  }
})

onBeforeUnmount(() => {
  window.clearInterval(pollTimer)
  stopEvents?.()
})
</script>

<template>
  <div>
    <button class="btn btn-sm btn-link px-0 text-decoration-none mb-2" @click="router.push('/')">
      <i class="bi bi-arrow-left"></i> Retour aux documents
    </button>

    <div v-if="loading" class="text-center py-5 text-secondary">
      <span class="spinner-border spinner-border-sm me-2"></span> Chargement…
    </div>

    <div v-else-if="error && !doc" class="alert alert-danger">{{ error }}</div>

    <template v-else-if="doc">
      <!-- Corbeille -->
      <div v-if="doc.is_deleted" class="alert alert-secondary d-flex flex-wrap justify-content-between align-items-center gap-2">
        <span>
          <i class="bi bi-trash3"></i>
          Ce document est dans la corbeille depuis le {{ formatDateTime(doc.deleted_at) }}.
          Il sera supprimé définitivement à l'issue du délai de conservation.
        </span>
        <button class="btn btn-sm btn-primary" :disabled="busy" @click="restore">
          <i class="bi bi-arrow-counterclockwise"></i> Restaurer
        </button>
      </div>

      <!-- En-tête -->
      <div class="card mb-3">
        <div class="card-body">
          <div class="d-flex flex-wrap justify-content-between align-items-start gap-2">
            <div class="d-flex gap-3 align-items-center">
              <TypeIcon :type="doc.document_type" />
              <div>
                <h1 class="h5 mb-0">{{ doc.metadata.number || `Document #${doc.id}` }}</h1>
                <div class="small text-secondary">
                  {{ doc.document_type_label }} · {{ doc.source_label }} · reçu le {{ formatDateTime(doc.uploaded_at) }}
                </div>
              </div>
            </div>
            <div class="d-flex align-items-center gap-2">
              <span v-if="realtime.connected" class="small text-success" title="Mises à jour en temps réel">
                <i class="bi bi-broadcast"></i><span class="visually-hidden">Temps réel actif</span>
              </span>
              <StatusBadge :status="doc.status" :label="doc.status_label" />
            </div>
          </div>

          <!-- Stepper du cycle de vie -->
          <div class="d-flex align-items-center mt-3 small">
            <template v-for="(step, index) in ['Reçu', 'Traitement IA', 'À vérifier', 'Validé']" :key="step">
              <span
                class="d-flex align-items-center gap-1"
                :class="doc.status === 'REJECTED' && index === 2 ? 'text-danger fw-semibold'
                  : index <= currentStep ? 'text-primary' : 'text-secondary'"
              >
                <i
                  class="bi"
                  :class="index < currentStep ? 'bi-check-circle-fill'
                    : index === currentStep ? 'bi-record-circle' : 'bi-circle'"
                ></i>
                <span class="d-none d-sm-inline">{{ step }}</span>
              </span>
              <div
                v-if="index < 3"
                class="flex-grow-1 border-top mx-2"
                :class="index < currentStep ? 'border-primary' : 'border-secondary-subtle'"
              ></div>
            </template>
          </div>

          <div v-if="isActive" class="alert alert-info mt-3 mb-0 small py-2">
            <span class="spinner-grow spinner-grow-sm me-1"></span>
            Traitement OCR + IA en cours — la page se met à jour automatiquement.
          </div>
          <div v-if="doc.error_message" class="alert alert-danger mt-3 mb-0 small py-2 text-pre-wrap">
            <i class="bi bi-exclamation-triangle"></i> {{ doc.error_message }}
          </div>
        </div>
      </div>

      <div v-if="notice" class="alert alert-success small py-2 d-flex justify-content-between align-items-center" role="status">
        <span><i class="bi bi-check2"></i> {{ notice }}</span>
        <button class="btn-close btn-sm" aria-label="Fermer" @click="notice = ''"></button>
      </div>

      <div class="row g-3">
        <!-- Colonne gauche : fichier + actions -->
        <div class="col-12 col-lg-5">
          <div class="card mb-3">
            <div class="card-header bg-white fw-semibold small">Fichier original</div>
            <div class="card-body text-center">
              <img
                v-if="doc.file_url && !doc.file_url.toLowerCase().endsWith('.pdf')"
                :src="doc.file_url"
                alt="Document"
                class="img-fluid rounded shadow-sm"
                style="max-height: 360px"
              />
              <i v-else class="bi bi-file-earmark-pdf text-danger display-3"></i>
              <div class="mt-2">
                <a :href="doc.file_url" target="_blank" rel="noopener" class="btn btn-sm btn-outline-secondary">
                  <i class="bi bi-box-arrow-up-right"></i> Ouvrir le fichier
                </a>
              </div>
            </div>
          </div>

          <div class="card mb-3">
            <div class="card-header bg-white fw-semibold small">Qualité d'extraction</div>
            <div class="card-body">
              <div class="d-flex justify-content-between small mb-1">
                <span>Confiance du modèle</span>
                <span class="fw-semibold">{{ percent(doc.confidence_score) }}</span>
              </div>
              <div class="progress mb-2" style="height: 8px">
                <div
                  class="progress-bar"
                  :class="(doc.confidence_score ?? 0) >= 0.8 ? 'bg-success' : 'bg-warning'"
                  :style="{ width: `${Math.round((doc.confidence_score ?? 0) * 100)}%` }"
                ></div>
              </div>
              <div v-if="doc.confidence_score != null && doc.confidence_score < 0.8" class="small text-warning-emphasis">
                <i class="bi bi-info-circle"></i> Confiance inférieure à 80 % : vérifiez attentivement les champs.
              </div>
              <div v-if="doc.retry_count" class="small text-secondary mt-1">
                Tentatives : {{ doc.retry_count }}
              </div>
            </div>
          </div>

          <!-- Actions HITL -->
          <div v-if="canDecide" class="card border-primary mb-3">
            <div class="card-body">
              <h2 class="h6">Validation</h2>
              <p class="small text-secondary">
                Vérifiez les données extraites, corrigez-les si besoin, puis validez ou rejetez le document.
              </p>
              <button
                class="btn btn-success w-100 mb-2 touch-target"
                :disabled="busy || editing"
                :title="editing ? 'Enregistrez ou annulez vos corrections avant de valider' : ''"
                @click="transition('verify')"
              >
                <span v-if="busy" class="spinner-border spinner-border-sm me-1"></span>
                <i v-else class="bi bi-check2-circle"></i> Valider le document
              </button>
              <div class="input-group input-group-sm mb-1">
                <input v-model="rejectReason" class="form-control" placeholder="Motif du rejet (optionnel)" aria-label="Motif du rejet" />
                <button class="btn btn-outline-danger" :disabled="busy || editing" @click="transition('reject')">
                  <i class="bi bi-x-circle"></i> Rejeter
                </button>
              </div>
            </div>
          </div>

          <div v-if="canReprocess" class="card border-warning mb-3">
            <div class="card-body">
              <h2 class="h6">Document rejeté</h2>
              <p class="small text-secondary mb-2">
                Relancez l'analyse IA (par exemple après une erreur temporaire du moteur). Les données extraites seront recalculées.
              </p>
              <button class="btn btn-warning w-100 touch-target" :disabled="busy" @click="transition('reprocess')">
                <i class="bi bi-arrow-repeat"></i> Relancer l'analyse
              </button>
            </div>
          </div>

          <button v-if="canTrash" class="btn btn-sm btn-outline-secondary w-100" :disabled="busy || editing" @click="trash">
            <i class="bi bi-trash3"></i> Mettre à la corbeille
          </button>

          <div v-if="error" class="alert alert-danger mt-3 mb-0 small text-pre-wrap" role="alert">{{ error }}</div>
        </div>

        <!-- Colonne droite : champs + lignes + historique -->
        <div class="col-12 col-lg-7">
          <!-- Données extraites : lecture -->
          <div v-if="!editing" class="card mb-3">
            <div class="card-header bg-white d-flex justify-content-between align-items-center">
              <span class="fw-semibold small">Données extraites</span>
              <button v-if="doc.is_editable" class="btn btn-sm btn-outline-primary" :disabled="busy" @click="startEditing">
                <i class="bi bi-pencil"></i> Corriger
              </button>
            </div>
            <div class="table-responsive">
              <table class="table table-sm mb-0">
                <tbody>
                  <tr v-for="field in fields" :key="field.key">
                    <th class="text-secondary fw-normal small" style="width: 45%">{{ field.label }}</th>
                    <td class="small">
                      <template v-if="AMOUNT_FIELDS.includes(field.key)">
                        {{ money(field.value, doc.document_fields.currency) }}
                      </template>
                      <template v-else-if="field.key === 'delivered_at'">{{ formatDateTime(field.value) }}</template>
                      <template v-else-if="field.key === 'is_expired'">{{ field.value ? 'Oui' : 'Non' }}</template>
                      <template v-else>{{ field.value || '—' }}</template>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- Données extraites : correction -->
          <form v-else class="card border-primary mb-3" @submit.prevent="saveCorrections">
            <div class="card-header bg-white fw-semibold small">Corriger les données extraites</div>
            <div class="card-body">
              <div class="row g-2">
                <div v-for="key in doc.editable_fields" :key="key" class="col-12 col-sm-6">
                  <label :for="`field-${key}`" class="form-label small mb-1">{{ FIELD_LABELS[key] || key }}</label>
                  <input
                    :id="`field-${key}`"
                    v-model="form.fields[key]"
                    :type="inputType(key)"
                    :step="AMOUNT_FIELDS.includes(key) ? '0.01' : undefined"
                    :maxlength="key === 'currency' ? 3 : undefined"
                    :required="key === 'number'"
                    class="form-control form-control-sm"
                    :class="{ 'is-invalid': fieldError(key) }"
                  />
                  <div v-if="fieldError(key)" class="invalid-feedback">{{ fieldError(key) }}</div>
                </div>
              </div>

              <h3 class="h6 mt-3">Lignes</h3>
              <div class="table-responsive">
                <table class="table table-sm align-middle mb-2">
                  <thead class="table-light">
                    <tr>
                      <th>Désignation</th>
                      <th style="width: 5.5rem">Qté</th>
                      <th style="width: 7rem">P.U. HT</th>
                      <th style="width: 5rem">TVA %</th>
                      <th style="width: 2.5rem"><span class="visually-hidden">Supprimer</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(line, index) in form.lines" :key="index">
                      <td><input v-model="line.description" class="form-control form-control-sm" :aria-label="`Désignation ligne ${index + 1}`" /></td>
                      <td><input v-model="line.quantity" type="number" step="0.001" min="0" class="form-control form-control-sm" :aria-label="`Quantité ligne ${index + 1}`" /></td>
                      <td><input v-model="line.unit_price" type="number" step="0.01" class="form-control form-control-sm" :aria-label="`Prix unitaire ligne ${index + 1}`" /></td>
                      <td><input v-model="line.tax_rate" type="number" step="0.01" min="0" max="100" class="form-control form-control-sm" :aria-label="`TVA ligne ${index + 1}`" /></td>
                      <td>
                        <button type="button" class="btn btn-sm btn-link text-danger p-0" :aria-label="`Supprimer la ligne ${index + 1}`" @click="form.lines.splice(index, 1)">
                          <i class="bi bi-x-lg"></i>
                        </button>
                      </td>
                    </tr>
                    <tr v-if="!form.lines.length">
                      <td colspan="5" class="small text-secondary">Aucune ligne.</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div v-if="formErrors.lines" class="small text-danger mb-2">Lignes : vérifiez les valeurs saisies.</div>
              <button type="button" class="btn btn-sm btn-outline-secondary" @click="addLine">
                <i class="bi bi-plus-lg"></i> Ajouter une ligne
              </button>
            </div>
            <div class="card-footer bg-white d-flex justify-content-end gap-2">
              <button type="button" class="btn btn-sm btn-outline-secondary" :disabled="busy" @click="editing = false">
                Annuler
              </button>
              <button type="submit" class="btn btn-sm btn-primary" :disabled="busy">
                <span v-if="busy" class="spinner-border spinner-border-sm me-1"></span>
                Enregistrer les corrections
              </button>
            </div>
          </form>

          <div v-if="doc.lines?.length && !editing" class="card mb-3">
            <div class="card-header bg-white fw-semibold small">Lignes ({{ doc.lines.length }})</div>
            <div class="table-responsive">
              <table class="table table-sm mb-0 align-middle">
                <thead class="table-light">
                  <tr>
                    <th>Désignation</th>
                    <th class="text-end">Qté</th>
                    <th class="text-end">P.U. HT</th>
                    <th class="text-end">TVA</th>
                    <th class="text-end">Total HT</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="line in doc.lines" :key="line.id">
                    <td class="small">{{ line.description }}</td>
                    <td class="text-end small">{{ line.quantity }}</td>
                    <td class="text-end small">{{ money(line.unit_price, doc.document_fields.currency) }}</td>
                    <td class="text-end small">{{ line.tax_rate }}%</td>
                    <td class="text-end small fw-semibold">{{ money(line.total_amount, doc.document_fields.currency) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- JSON brut (transparence de l'IA) -->
          <div v-if="doc.raw_json_data && Object.keys(doc.raw_json_data).length" class="card mb-3">
            <div class="card-header bg-white d-flex justify-content-between align-items-center">
              <span class="fw-semibold small">JSON extrait par l'IA</span>
              <button class="btn btn-sm btn-outline-secondary" @click="showRaw = !showRaw">
                <i class="bi" :class="showRaw ? 'bi-chevron-up' : 'bi-chevron-down'"></i>
                {{ showRaw ? 'Masquer' : 'Afficher' }}
              </button>
            </div>
            <div v-if="showRaw" class="card-body bg-light">
              <pre class="mono mb-0" style="max-height: 420px; overflow: auto">{{ JSON.stringify(doc.raw_json_data, null, 2) }}</pre>
            </div>
          </div>

          <!-- Historique -->
          <div class="card">
            <div class="card-header bg-white fw-semibold small">Historique</div>
            <ul class="list-group list-group-flush">
              <li v-for="entry in doc.history" :key="entry.id" class="list-group-item small">
                <div class="d-flex justify-content-between gap-2">
                  <span>
                    <i class="bi bi-arrow-right-short"></i>
                    <template v-if="entry.old_status !== entry.new_status">
                      {{ entry.old_status || '∅' }} → <strong>{{ entry.new_status }}</strong>
                      <span class="text-secondary">· {{ HISTORY_LABELS[entry.transition] || entry.transition }}</span>
                    </template>
                    <strong v-else>{{ HISTORY_LABELS[entry.transition] || entry.transition }}</strong>
                  </span>
                  <span class="text-secondary text-nowrap">
                    {{ entry.actor }} · {{ formatDateTime(entry.created_at) }}
                  </span>
                </div>
                <div v-if="entry.message" class="text-secondary ms-3">{{ entry.message }}</div>
              </li>
              <li v-if="!doc.history?.length" class="list-group-item small text-secondary">Aucune transition.</li>
            </ul>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.text-pre-wrap {
  white-space: pre-wrap;
}
</style>

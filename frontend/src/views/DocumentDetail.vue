<script setup>
/**
 * Détail / vérification d'un document (Human-in-the-Loop).
 *
 *   GET  /api/documents/<slug>/<id>/             -> document + JSON IA + lignes + historique
 *   POST /api/documents/<slug>/<id>/transition/  -> { action: "verify" | "reject" }
 *
 * Tant que le document est SUBMITTED (ou PROCESSING), on interroge l'API toutes
 * les 3 secondes pour suivre l'avancement du pipeline Celery.
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { documentsApi } from '@/services/api'
import StatusBadge from '@/components/StatusBadge.vue'
import TypeIcon from '@/components/TypeIcon.vue'

const props = defineProps({
  slug: { type: String, required: true },
  id: { type: [String, Number], required: true }
})

const router = useRouter()
const doc = ref(null)
const loading = ref(true)
const error = ref('')
const busy = ref(false)
const showRaw = ref(false)
const rejectReason = ref('')

let pollTimer = null

const ACTIVE_STATUSES = ['PENDING', 'PROCESSING']
const isActive = computed(() => ACTIVE_STATUSES.includes(doc.value?.status))
const canDecide = computed(() => (doc.value?.available_transitions || []).length > 0)

async function load({ silent = false } = {}) {
  if (!silent) loading.value = true
  try {
    doc.value = (await documentsApi.detail(props.slug, props.id)).data
    error.value = ''
  } catch (err) {
    error.value = err.userMessage || 'Document introuvable.'
  } finally {
    loading.value = false
  }
}

async function transition(action) {
  if (busy.value) return
  busy.value = true
  try {
    doc.value = (await documentsApi.transition(props.slug, props.id, action, rejectReason.value)).data
    rejectReason.value = ''
  } catch (err) {
    error.value = err.userMessage || 'Action impossible.'
  } finally {
    busy.value = false
  }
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
  const labels = {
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
    valid_until: 'Valide jusqu\u2019au',
    delivered_at: 'Livré le',
    is_expired: 'Expiré'
  }
  return Object.entries(f)
    .filter(([key]) => key in labels)
    .map(([key, value]) => ({ key, label: labels[key], value }))
})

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
// Cycle de vie : polling tant que le document est en file / en cours
// ---------------------------------------------------------------------------
onMounted(async () => {
  await load()
  pollTimer = window.setInterval(() => {
    if (isActive.value) load({ silent: true })
  }, 3000)
})

onBeforeUnmount(() => window.clearInterval(pollTimer))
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
            <StatusBadge :status="doc.status" :label="doc.status_label" />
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
          <div v-if="canDecide" class="card border-primary">
            <div class="card-body">
              <h2 class="h6">Validation</h2>
              <p class="small text-secondary">Vérifiez les données extraites puis validez ou rejetez le document.</p>
              <button class="btn btn-success w-100 mb-2 touch-target" :disabled="busy" @click="transition('verify')">
                <span v-if="busy" class="spinner-border spinner-border-sm me-1"></span>
                <i v-else class="bi bi-check2-circle"></i> Valider le document
              </button>
              <div class="input-group input-group-sm mb-1">
                <input v-model="rejectReason" class="form-control" placeholder="Motif du rejet (optionnel)" />
                <button class="btn btn-outline-danger" :disabled="busy" @click="transition('reject')">
                  <i class="bi bi-x-circle"></i> Rejeter
                </button>
              </div>
            </div>
          </div>

          <div v-if="error" class="alert alert-danger mt-3 mb-0 small text-pre-wrap">{{ error }}</div>
        </div>

        <!-- Colonne droite : champs + lignes + historique -->
        <div class="col-12 col-lg-7">
          <div class="card mb-3">
            <div class="card-header bg-white fw-semibold small">Données extraites</div>
            <div class="table-responsive">
              <table class="table table-sm mb-0">
                <tbody>
                  <tr v-for="field in fields" :key="field.key">
                    <th class="text-secondary fw-normal small" style="width: 45%">{{ field.label }}</th>
                    <td class="small">
                      <template v-if="['amount_ht', 'tax_amount', 'total_amount'].includes(field.key)">
                        {{ money(field.value, doc.document_fields.currency) }}
                      </template>
                      <template v-else-if="field.key === 'delivered_at'">{{ formatDateTime(field.value) }}</template>
                      <template v-else>{{ field.value ?? '—' }}</template>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <div v-if="doc.lines?.length" class="card mb-3">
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
              <span class="fw-semibold small">JSON extrait par Qwen 2.5-VL</span>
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
              <li v-for="(entry, index) in doc.history" :key="`${entry.created_at}-${index}`" class="list-group-item small d-flex justify-content-between gap-2">
                <span>
                  <i class="bi bi-arrow-right-short"></i>
                  {{ entry.old_status || '∅' }} → <strong>{{ entry.new_status }}</strong>
                  <span class="text-secondary">· {{ entry.transition }}</span>
                </span>
                <span class="text-secondary text-nowrap">
                  {{ entry.actor }} · {{ formatDateTime(entry.created_at) }}
                </span>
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

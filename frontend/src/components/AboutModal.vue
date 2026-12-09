<script setup>
/**
 * Modale « À propos » — version, date de sortie, composants backend/frontend.
 *
 * Ouverte depuis les MENUS :
 *   - navbar desktops (bouton « À propos » à droite) ;
 *   - barre de navigation mobile (3e onglet « À propos ») ;
 *   - pied de page (lien « À propos »).
 * Bootstrap 5 fournit la modale (data-bs-toggle) ; le contenu vient de
 * `GET /api/version/` avec repli sur les constantes de build.
 */
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { currentVersion, formatReleaseDate, loadVersion } from '@/services/version'

const version = ref(currentVersion())
const loading = ref(true)
const modalEl = ref(null)
let modalInstance = null

function show() {
  loadVersion().then((info) => (version.value = info))
  modalInstance?.show()
}

function onOpening() {
  loadVersion().then((info) => (version.value = info))
}

onMounted(() => {
  // Bootstrap est exposé sur window par main.js (bundle complet).
  modalInstance = window.bootstrap?.Modal.getOrCreateInstance(modalEl.value)
  modalEl.value?.addEventListener('show.bs.modal', onOpening)
  loadVersion().then((info) => {
    version.value = info
    loading.value = false
  })
})

onBeforeUnmount(() => {
  modalEl.value?.removeEventListener('show.bs.modal', onOpening)
  modalInstance?.dispose()
})

defineExpose({ show })
</script>

<template>
  <div ref="modalEl" class="modal fade" id="aboutModal" tabindex="-1" aria-labelledby="aboutModalLabel" aria-modal="true" role="dialog">
    <div class="modal-dialog modal-dialog-centered modal-dialog-scrollable">
      <div class="modal-content">
        <div class="modal-header border-0 pb-0">
          <h2 class="modal-title h5 d-flex align-items-center gap-2" id="aboutModalLabel">
            <i class="bi bi-info-circle text-primary"></i>
            À propos de {{ version.product || 'Digidoc PME' }}
          </h2>
          <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Fermer"></button>
        </div>

        <div class="modal-body">
          <!-- Version et date de sortie : l'information principale -->
          <div class="card bg-primary-subtle border-0 mb-3">
            <div class="card-body text-center py-3">
              <div class="display-6 fw-semibold lh-1">{{ version.label }}</div>
              <div class="small text-secondary mt-1">
                Version sortie le <strong>{{ formatReleaseDate(version.release_date) }}</strong>
              </div>
              <div v-if="version.commit" class="small text-secondary mono mt-1">
                commit {{ version.commit }}
              </div>
            </div>
          </div>

          <table class="table table-sm align-middle mb-0">
            <tbody>
              <tr v-if="version.backend?.framework">
                <th class="text-secondary fw-normal" style="width: 42%">Backend</th>
                <td class="small">
                  {{ version.backend.framework }}<br />
                  <span class="text-secondary">{{ version.backend.api }}</span><br />
                  <span class="text-secondary">{{ version.backend.async }}</span><br />
                  <span class="text-secondary">Python {{ version.backend.python }}</span>
                </td>
              </tr>
              <tr v-if="version.frontend?.vue">
                <th class="text-secondary fw-normal">Frontend</th>
                <td class="small">
                  Vue {{ version.frontend.vue }}<br />
                  <span class="text-secondary">{{ version.frontend.http_client }} · {{ version.frontend.ui }}</span><br />
                  <span class="text-secondary">{{ version.frontend.pwa }}</span>
                </td>
              </tr>
              <tr v-if="version.pipeline?.vlm">
                <th class="text-secondary fw-normal">Pipeline IA</th>
                <td class="small">
                  {{ version.pipeline.ocr }}<br />
                  <span class="text-secondary">{{ version.pipeline.vlm }}</span><br />
                  <span class="text-secondary">mode : {{ version.pipeline.mode }}</span>
                </td>
              </tr>
              <tr v-if="version.demo !== undefined">
                <th class="text-secondary fw-normal">Démo</th>
                <td class="small">
                  <span v-if="version.demo" class="badge text-bg-warning">Jeu fictif activé</span>
                  <span v-else class="badge text-bg-secondary">désactivé</span>
                </td>
              </tr>
            </tbody>
          </table>

          <p v-if="loading" class="small text-secondary mt-3 mb-0">
            <span class="spinner-border spinner-border-sm me-1"></span> Chargement…
          </p>
          <p v-else-if="version.source === 'build'" class="small text-secondary mt-3 mb-0">
            <i class="bi bi-wifi-off"></i> API indisponible : informations issues du build de l'application.
          </p>
        </div>

        <div class="modal-footer border-0 pt-0">
          <a href="/api/version/" target="_blank" rel="noopener" class="btn btn-sm btn-outline-secondary me-auto">
            <i class="bi bi-braces"></i> JSON
          </a>
          <button type="button" class="btn btn-sm btn-primary" data-bs-dismiss="modal">Fermer</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.8rem;
}
</style>

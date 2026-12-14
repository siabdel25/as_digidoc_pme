<script setup>
/**
 * Écran de connexion (JWT).
 *
 * Après succès : redirection vers `?next=` (page demandée avant la
 * redirection par le garde du routeur), sinon vers le tableau de bord.
 */
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { authApi } from '@/services/api'

const route = useRoute()
const router = useRouter()

const username = ref('')
const password = ref('')
const loading = ref(false)
const error = ref(route.query.reason ? String(route.query.reason) : '')

function safeNext() {
  const next = String(route.query.next || '/')
  // Uniquement un chemin interne : pas de redirection ouverte vers un autre site.
  return next.startsWith('/') && !next.startsWith('//') ? next : '/'
}

async function submit() {
  if (loading.value) return
  error.value = ''
  loading.value = true
  try {
    await authApi.login(username.value.trim(), password.value)
    router.replace(safeNext())
  } catch (err) {
    const status = err.response?.status
    if (status === 401) {
      error.value = 'Identifiant ou mot de passe incorrect.'
    } else if (status === 403) {
      error.value = err.response.data?.detail || 'Accès refusé.'
    } else {
      error.value = err.userMessage || 'Connexion impossible.'
    }
    password.value = ''
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <main class="container py-5">
    <div class="row justify-content-center">
      <div class="col-12 col-sm-9 col-md-6 col-lg-4">
        <div class="card shadow-sm border-0">
          <div class="card-body p-4">
            <h1 class="h4 mb-1 d-flex align-items-center gap-2">
              <i class="bi bi-file-earmark-check text-primary"></i>
              Connexion
            </h1>
            <p class="text-body-secondary small mb-4">
              Accédez aux documents de votre organisation.
            </p>

            <div v-if="error" class="alert alert-danger py-2 small" role="alert">
              {{ error }}
            </div>

            <form novalidate @submit.prevent="submit">
              <div class="mb-3">
                <label for="login-username" class="form-label">Identifiant</label>
                <input
                  id="login-username"
                  v-model="username"
                  type="text"
                  class="form-control"
                  autocomplete="username"
                  autocapitalize="none"
                  required
                  autofocus
                />
              </div>
              <div class="mb-4">
                <label for="login-password" class="form-label">Mot de passe</label>
                <input
                  id="login-password"
                  v-model="password"
                  type="password"
                  class="form-control"
                  autocomplete="current-password"
                  required
                />
              </div>
              <button
                type="submit"
                class="btn btn-primary w-100"
                :disabled="loading || !username || !password"
              >
                <span v-if="loading" class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span>
                Se connecter
              </button>
            </form>
          </div>
        </div>
      </div>
    </div>
  </main>
</template>

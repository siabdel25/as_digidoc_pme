/**
 * Routage (vue-router 4, mode history).
 *
 * Nginx doit servir index.html pour toute route inconnue (`try_files ... /index.html`)
 * afin qu'un rafraîchissement sur /upload ou /documents/invoice/12 fonctionne.
 */
import { createRouter, createWebHistory } from 'vue-router'
import { isAuthenticated } from '@/services/auth'

const routes = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/Login.vue'),
    meta: { title: 'Connexion', public: true }
  },
  {
    path: '/',
    name: 'dashboard',
    component: () => import('@/views/Dashboard.vue'),
    meta: { title: 'Tableau de bord' }
  },
  {
    path: '/upload',
    name: 'upload',
    component: () => import('@/views/Upload.vue'),
    meta: { title: 'Nouveau document' }
  },
  {
    path: '/documents/:slug/:id',
    name: 'document-detail',
    component: () => import('@/views/DocumentDetail.vue'),
    props: true,
    meta: { title: 'Vérification' }
  },
  // Filet de sécurité : toute URL inconnue revient au dashboard.
  { path: '/:pathMatch(.*)*', redirect: '/' }
]

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
  scrollBehavior: () => ({ top: 0 })
})

// Garde d'authentification : toute page non `public` exige une session JWT.
router.beforeEach((to) => {
  if (!to.meta?.public && !isAuthenticated()) {
    return { name: 'login', query: to.fullPath !== '/' ? { next: to.fullPath } : {} }
  }
  if (to.name === 'login' && isAuthenticated()) {
    return { path: '/' }
  }
  return true
})

router.afterEach((to) => {
  document.title = to.meta?.title
    ? `${to.meta.title} — Digidoc PME`
    : 'Digidoc PME'
})

export default router

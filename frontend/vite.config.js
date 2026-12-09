/**
 * Configuration Vite + PWA (vite-plugin-pwa / Workbox).
 *
 * Points clés :
 *  - proxy `/api` et `/media` vers Django (8000) en dev : pas de CORS, mêmes
 *    URLs que derrière Nginx en production ;
 *  - base path par défaut "/" (surchargée par VITE_BASE_PATH pour un
 *    déploiement sous /app/).
 */
import { fileURLToPath, URL } from 'node:url'

import vue from '@vitejs/plugin-vue'
import { defineConfig, loadEnv } from 'vite'
import { VitePWA } from 'vite-plugin-pwa'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const apiTarget = env.VITE_DEV_API_TARGET || 'http://127.0.0.1:8000'

  return {
    base: env.VITE_BASE_PATH || '/',

    // URL absolue de l'API (frontière de déploiement différente du frontend).
    // Vide = chemins relatifs /api/... (même origine, cas recommandé).
    define: {
      __API_BASE_URL__: JSON.stringify(env.VITE_API_BASE_URL || '')
    },

    plugins: [
      vue(),
      VitePWA({
        // "autoUpdate" : le SW télécharge la nouvelle version en arrière-plan
        // et l'active au prochain rechargement (pas de bouton "Mettre à jour").
        registerType: 'autoUpdate',
        // Vérifie les mises à jour quand l'application revient au premier plan.
        injectRegister: 'auto',
        // Le manifest est écrit dans public/manifest.webmanifest et référencé
        // dans index.html (contrôle total : icônes, couleur, catégories).
        manifest: false,
        includeAssets: [
          'icons/apple-touch-icon.png',
          'icons/favicon.svg',
          'icons/icon-192.png',
          'icons/icon-512.png',
          'icons/maskable-512.png'
        ],
        workbox: {
          // Précache l'application : le shell (HTML + JS + CSS + polices)
          // s'ouvre sans réseau.
          globPatterns: ['**/*.{js,css,html,svg,png,ico,webmanifest,woff2}'],
          // Bootstrap Icons embarque des polices de ~130 Ko : on les inclut.
          maximumFileSizeToCacheInBytes: 4 * 1024 * 1024,
          cleanupOutdatedCaches: true,
          navigationPreload: false,
          // Toute navigation (route Vue) hors ligne -> index.html : SPA complète.
          navigateFallback: 'index.html',
          // Ne JAMAIS servir index.html pour une requête API ou un fichier média.
          navigateFallbackDenylist: [/^\/admin/, /^\/api\//, /^\/media\//],
          runtimeCaching: [
            {
              // Les données du dashboard : on privilégie la fraîcheur, mais on
              // retombe sur le dernier cache si le réseau est indisponible.
              urlPattern: ({ url }) => url.pathname.startsWith('/api/documents'),
              handler: 'NetworkFirst',
              options: {
                cacheName: 'digidoc-api',
                networkTimeoutSeconds: 5,
                expiration: { maxEntries: 60, maxAgeSeconds: 24 * 60 * 60 },
                cacheableResponse: { statuses: [0, 200] }
              }
            },
            {
              // Images / PDF des documents : cache-first (immuables par nature).
              urlPattern: ({ url }) => url.pathname.startsWith('/media/'),
              handler: 'CacheFirst',
              options: {
                cacheName: 'digidoc-media',
                expiration: { maxEntries: 50, maxAgeSeconds: 7 * 24 * 60 * 60 },
                cacheableResponse: { statuses: [0, 200] }
              }
            }
          ]
        },
        devOptions: {
          // En `npm run dev`, le SW est désactivé par défaut : passer
          // VITE_PWA_DEV=true pour tester l'offline avec HMR.
          enabled: env.VITE_PWA_DEV === 'true',
          type: 'module'
        }
      })
    ],

    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url))
      }
    },

    server: {
      host: '0.0.0.0',
      port: 5173,
      // Test caméra sur téléphone : HTTP n'est autorisé que sur localhost.
      // Pour tester getUserMedia depuis un vrai téléphone en LAN, utiliser
      // HTTPS (mkcert) ou un tunnel (ngrok / Cloudflare Tunnel) — voir README.
      proxy: {
        '/api': { target: apiTarget, changeOrigin: true },
        '/media': { target: apiTarget, changeOrigin: true },
        '/admin': { target: apiTarget, changeOrigin: true }
      }
    },

    build: {
      outDir: 'dist',
      sourcemap: false,
      chunkSizeWarningLimit: 900
    }
  }
})

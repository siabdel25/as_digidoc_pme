# Frontend — Digidoc PME (Vue 3 + PWA)

```bash
npm install
npm run dev        # http://localhost:5173 — proxy /api -> http://127.0.0.1:8000
npm run build      # dist/ (+ sw.js généré par vite-plugin-pwa)
npm run preview    # sert dist/ en local
node scripts/generate-icons.mjs   # régénère les icônes PNG (aucune dépendance)
```

## Variables de build

| Variable | Défaut | Rôle |
|---|---|---|
| `VITE_BASE_PATH` | `/` | chemin de déploiement (ex. `/app/`) |
| `VITE_API_BASE_URL` | *(vide)* | URL absolue de l'API si autre domaine ; vide = même origine |
| `VITE_PWA_DEV` | `false` | active le Service Worker en `npm run dev` |
| `VITE_DEV_API_TARGET` | `http://127.0.0.1:8000` | cible du proxy Vite |

La caméra (`getUserMedia`) requiert **HTTPS** (ou `localhost`) : voir la section
« Caméra » du README principal.

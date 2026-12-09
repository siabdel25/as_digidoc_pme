/**
 * Génère les icônes PNG de la PWA (sans dépendance : PNG encodé à la main).
 *
 *   node scripts/generate-icons.mjs
 *
 * Produit dans public/icons/ :
 *   icon-192.png, icon-512.png        -> icônes "any"
 *   maskable-512.png                  -> icône "maskable" (zone sûre 80 %)
 *   apple-touch-icon.png (180×180)    -> iOS
 *
 * Design : fond dégradé bleu (#4dabf7 -> #0d6efd), feuille blanche stylisée
 * et pastille verte avec une coche (le "document validé" de la marque).
 */
import { deflateSync } from 'node:zlib'
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const OUT_DIR = join(dirname(fileURLToPath(import.meta.url)), '..', 'public', 'icons')

// ---------------------------------------------------------------------------
// Encodage PNG (RGBA 8 bits, filtre 0 par ligne)
// ---------------------------------------------------------------------------
const CRC_TABLE = new Uint32Array(256).map((_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c >>> 0
})

function crc32(buffer) {
  let c = 0xffffffff
  for (const byte of buffer) c = CRC_TABLE[(c ^ byte) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}

function chunk(type, data) {
  const length = Buffer.alloc(4)
  length.writeUInt32BE(data.length)
  const typeBuf = Buffer.from(type, 'ascii')
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])))
  return Buffer.concat([length, typeBuf, data, crc])
}

function encodePng(size, rgba) {
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(size, 0)
  ihdr.writeUInt32BE(size, 4)
  ihdr[8] = 8 // bit depth
  ihdr[9] = 6 // color type RGBA
  const raw = Buffer.alloc((size * 4 + 1) * size)
  for (let y = 0; y < size; y++) {
    raw[y * (size * 4 + 1)] = 0
    rgba.copy(raw, y * (size * 4 + 1) + 1, y * size * 4, (y + 1) * size * 4)
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw, { level: 9 })),
    chunk('IEND', Buffer.alloc(0))
  ])
}

// ---------------------------------------------------------------------------
// Rendu vectoriel simplifié (fonctions de distance sur coordonnées normalisées)
// ---------------------------------------------------------------------------
const clamp = (v, min = 0, max = 1) => Math.min(max, Math.max(min, v))

/** Distance approximative d'un point à un segment (coordonnées normalisées). */
function segmentDistance(px, py, x1, y1, x2, y2) {
  const dx = x2 - x1
  const dy = y2 - y1
  const t = clamp(((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy))
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))
}

/** Distance signée à un rectangle arrondi. */
function roundedRectSdf(px, py, x, y, w, h, r) {
  const cx = Math.abs(px - (x + w / 2)) - (w / 2 - r)
  const cy = Math.abs(py - (y + h / 2)) - (h / 2 - r)
  return Math.hypot(Math.max(cx, 0), Math.max(cy, 0)) + Math.min(Math.max(cx, cy), 0) - r
}

/**
 * Rend l'icône en coordonnées normalisées [0,1].
 * `maskable` : l'icône est réduite (contenu dans les 80 % centraux) et le
 * fond remplit tout le carré, pour respecter la zone de sécurité Android.
 */
function renderIcon(size, { maskable = false } = {}) {
  const rgba = Buffer.alloc(size * size * 4)
  const scale = maskable ? 0.78 : 0.94 // taille relative du symbole
  const offset = (1 - scale) / 2

  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      // Coordonnées normalisées (centre d'un pixel)
      const u = (x + 0.5) / size
      const v = (y + 0.5) / size
      const i = (y * size + x) * 4

      // 1. Fond : dégradé diagonal bleu + coins arrondis (sauf maskable)
      const t = clamp((u + v) / 2)
      let r = Math.round(0x4d + (0x0d - 0x4d) * t)
      let g = Math.round(0xab + (0x6e - 0xab) * t)
      let b = Math.round(0xf7 + (0xfd - 0xf7) * t)
      let a = 255

      if (!maskable) {
        // masque de coin arrondi (~22 %) avec anti-aliasing 1 px
        const sdf = roundedRectSdf(u, v, 0, 0, 1, 1, 0.22)
        if (sdf > 0) a = Math.round(255 * clamp(1 - sdf / (1.5 / size)))
      }

      // 2. Symbole placé dans la zone [offset, offset + scale]
      const sx = (u - offset) / scale
      const sy = (v - offset) / scale
      if (sx >= -0.02 && sx <= 1.02 && sy >= -0.02 && sy <= 1.02) {
        const px = 1.5 / (size * scale) // demi-pixel pour l'anti-aliasing

        // Feuille blanche : rectangle arrondi x∈[0.14,0.78], y∈[0.08,0.92]
        const paper = roundedRectSdf(sx, sy, 0.14, 0.08, 0.64, 0.84, 0.07)
        if (paper < px) {
          const alpha = clamp((px - paper) / px)
          r = Math.round(r + (255 - r) * alpha)
          g = Math.round(g + (255 - g) * alpha)
          b = Math.round(b + (255 - b) * alpha)
        }

        // Lignes de texte bleu dans la partie HAUTE de la feuille (y < 0.55).
        {
          const rows = [0.26, 0.38, 0.50]
          const widths = [0.34, 0.30, 0.20]
          let barDist = Infinity
          rows.forEach((rowY, index) => {
            barDist = Math.min(
              barDist,
              roundedRectSdf(sx, sy, 0.24, rowY, widths[index], 0.06, 0.03)
            )
          })
          if (barDist < px) {
            const alpha = clamp((px - barDist) / px) * 0.95
            r = Math.round(r + (0x0d - r) * alpha)
            g = Math.round(g + (0x6e - g) * alpha)
            b = Math.round(b + (0xfd - b) * alpha)
          }
        }

        // Pastille verte validée (bas droite de la feuille)
        const badge = Math.hypot(sx - 0.76, sy - 0.76) - 0.2
        const ring = Math.abs(badge) < 0.035 // liseré blanc
        if (badge < px) {
          const alpha = clamp((px - badge) / px)
          const target = ring ? [255, 255, 255] : [0x19, 0x87, 0x54]
          r = Math.round(r + (target[0] - r) * alpha)
          g = Math.round(g + (target[1] - g) * alpha)
          b = Math.round(b + (target[2] - b) * alpha)
        }

        // Coche blanche dans la pastille
        const d1 = segmentDistance(sx, sy, 0.68, 0.76, 0.735, 0.815)
        const d2 = segmentDistance(sx, sy, 0.735, 0.815, 0.845, 0.705)
        const check = Math.min(d1, d2)
        if (check < 0.022 && badge < 0.2) {
          const alpha = clamp((0.022 - check) / (2 / (size * scale)))
          r = Math.round(r + (255 - r) * alpha)
          g = Math.round(g + (255 - g) * alpha)
          b = Math.round(b + (255 - b) * alpha)
        }
      }

      rgba[i] = r
      rgba[i + 1] = g
      rgba[i + 2] = b
      rgba[i + 3] = a
    }
  }
  return encodePng(size, rgba)
}

// ---------------------------------------------------------------------------
mkdirSync(OUT_DIR, { recursive: true })
const outputs = [
  ['icon-192.png', 192, {}],
  ['icon-512.png', 512, {}],
  ['maskable-512.png', 512, { maskable: true }],
  ['apple-touch-icon.png', 180, {}]
]
for (const [name, size, options] of outputs) {
  writeFileSync(join(OUT_DIR, name), renderIcon(size, options))
  console.log(`✔ ${name} (${size}×${size})`)
}

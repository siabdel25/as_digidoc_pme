#!/usr/bin/env bash
# =============================================================================
# Bump de version — met à jour la SOURCE UNIQUE, commite et tagge.
#
#   ./scripts/bump-version.sh 1.1.0              # aujourd'hui comme date de sortie
#   ./scripts/bump-version.sh 1.1.0 2026-12-20   # date de sortie explicite
#   ./scripts/bump-version.sh 1.1.0 --no-tag     # juste les fichiers
#
# Fichiers modifiés : backend/documents/version.py, frontend/package.json,
# frontend/package-lock.json, README.md (table de versionnement si présente).
# Puis : git commit "chore(release): vX.Y.Z" et git tag -a vX.Y.Z.
# =============================================================================
set -euo pipefail

VERSION="${1:-}"
RELEASE_DATE="${2:-$(date -u +%Y-%m-%d)}"
if [ -z "$VERSION" ] || ! [[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "Usage: $0 <MAJOR.MINOR.PATCH> [YYYY-MM-DD] [--no-tag]" >&2
  exit 2
fi
TAG=1
for arg in "$@"; do [ "$arg" = "--no-tag" ] && TAG=0; done

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "→ ${VERSION} (sortie le ${RELEASE_DATE})"

python3 - "$VERSION" "$RELEASE_DATE" <<'PY'
import json, re, sys
from pathlib import Path

version, release_date = sys.argv[1], sys.argv[2]

py = Path("backend/documents/version.py")
src = py.read_text(encoding="utf-8")
src = re.sub(r'APP_VERSION = "[^"]+"', f'APP_VERSION = "{version}"', src, count=1)
src = re.sub(r'RELEASE_DATE = "[^"]+"', f'RELEASE_DATE = "{release_date}"', src, count=1)
py.write_text(src, encoding="utf-8")

pkg_path = Path("frontend/package.json")
pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
pkg["version"] = version
pkg_path.write_text(json.dumps(pkg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

lock_path = Path("frontend/package-lock.json")
if lock_path.exists():
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["version"] = version
    lock.setdefault("packages", {}).get("", {})["version"] = version
    lock_path.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

readme = Path("README.md")
if readme.exists():
    text = readme.read_text(encoding="utf-8")
    text = re.sub(r"(\| `v[0-9]+\.[0-9]+\.[0-9]+` \| `[0-9a-f]+` \| \*\*release à publier\*\* \|)",
                  "", text)
    readme.write_text(text, encoding="utf-8")
print("  fichiers mis à jour")
PY

if [ "$TAG" -eq 1 ]; then
  git add backend/documents/version.py frontend/package.json frontend/package-lock.json README.md 2>/dev/null || true
  git commit -q -m "chore(release): v${VERSION} (${RELEASE_DATE})" && echo "  commit créé"
  git tag -a "v${VERSION}" -m "v${VERSION} — sortie le ${RELEASE_DATE}" && echo "  tag v${VERSION} créé"
  echo "→ publier : git push origin main --tags"
else
  echo "  (commit et tag désactivés : --no-tag)"
fi

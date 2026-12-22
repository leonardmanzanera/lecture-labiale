#!/usr/bin/env bash
# Envoie la dernière version enregistrée (commit) vers le Space Hugging Face.
# Usage : scripts/deployer_space.sh compte/nom-du-space
# Prérequis : s'être connecté une fois avec « .venv/bin/hf auth login ».
set -euo pipefail
SPACE="${1:?Usage : scripts/deployer_space.sh compte/nom-du-space}"
RACINE="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
# git archive ne prend que les fichiers suivis par Git : ni vidéos, ni modèles, ni secrets
git -C "$RACINE" archive HEAD | tar -x -C "$TMP"
cp "$TMP/deploiement/README-space.md" "$TMP/README.md"
cd "$TMP"
"$RACINE/.venv/bin/hf" upload "$SPACE" . . --repo-type space --commit-message "Version $(git -C "$RACINE" rev-parse --short HEAD)"

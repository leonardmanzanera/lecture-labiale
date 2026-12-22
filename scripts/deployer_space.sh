#!/usr/bin/env bash
# Envoie la dernière version enregistrée (commit) vers le Space Hugging Face.
# Usage : scripts/deployer_space.sh compte/nom-du-space [--creer | --essai]
#   --creer : première fois, crée le Space public et demande le code d'accès
#   --essai : prépare et liste les fichiers sans rien envoyer
# Prérequis : s'être connecté une fois avec « .venv/bin/hf auth login ».
set -euo pipefail
SPACE="${1:?Usage : scripts/deployer_space.sh compte/nom-du-space [--creer | --essai]}"
OPTION="${2:-}"
RACINE="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
# git archive ne prend que les fichiers suivis par Git : ni vidéos, ni modèles, ni secrets
git -C "$RACINE" archive HEAD | tar -x -C "$TMP"
cp "$TMP/deploiement/README-space.md" "$TMP/README.md"
cp "$TMP/deploiement/requirements.txt" "$TMP/deploiement/packages.txt" "$TMP/"
rm -rf "$TMP/deploiement" "$TMP/tests"
if [ "$OPTION" = "--essai" ]; then (cd "$TMP" && find . -type f | sort); exit 0; fi
if [ "$OPTION" = "--creer" ]; then
  read -r -s -p "Choisissez le code d'accès (10 caractères minimum, invisible à la saisie) : " LECTURE_LABIALE_CODE; echo
  [ "${#LECTURE_LABIALE_CODE}" -ge 10 ] || { echo "Code trop court : 10 caractères minimum."; exit 1; }
  export LECTURE_LABIALE_CODE
  # --secrets NOM lit la valeur dans l'environnement : le code n'apparaît ni à l'écran ni dans l'historique
  "$RACINE/.venv/bin/hf" repos create "$SPACE" --type space --sdk gradio --flavor zero-a10g --public \
    --secrets LECTURE_LABIALE_CODE
fi
"$RACINE/.venv/bin/hf" upload "$SPACE" "$TMP" . --repo-type space \
  --commit-message "Version $(git -C "$RACINE" rev-parse --short HEAD)"

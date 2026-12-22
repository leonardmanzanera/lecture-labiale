#!/usr/bin/env bash
# Met l'application en ligne gratuitement depuis cet ordinateur, via un tunnel Cloudflare.
# Usage : scripts/mettre_en_ligne.sh     (Ctrl+C pour tout arrêter)
# L'adresse change à chaque lancement et l'app n'est joignable que tant que ce script tourne.
set -euo pipefail
RACINE="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${LECTURE_LABIALE_PORT:-8765}"

command -v cloudflared >/dev/null || { echo "cloudflared manque : brew install cloudflared"; exit 1; }
if curl -s -o /dev/null "http://127.0.0.1:$PORT/"; then
  echo "Le port $PORT est déjà utilisé : l'application est peut-être déjà en ligne."; exit 1
fi

if [ -z "${LECTURE_LABIALE_CODE:-}" ]; then
  read -r -s -p "Choisissez le code d'accès (10 caractères minimum, invisible à la saisie) : " LECTURE_LABIALE_CODE; echo
fi
[ "${#LECTURE_LABIALE_CODE}" -ge 10 ] || { echo "Code trop court : 10 caractères minimum."; exit 1; }
export LECTURE_LABIALE_CODE

# Dossier à part, effacé à l'arrêt : les vidéos des visiteurs ne se mélangent pas aux vôtres
DONNEES="$(mktemp -d)"
APP_PID=""; TUNNEL_PID=""; EVEIL_PID=""
arreter() {
  trap - EXIT INT TERM
  for p in $TUNNEL_PID $EVEIL_PID $APP_PID; do kill "$p" 2>/dev/null || true; done
  wait 2>/dev/null || true
  rm -rf "$DONNEES"
  echo "Application hors ligne, vidéos des visiteurs effacées."
}
trap arreter EXIT
trap 'exit 0' INT TERM

echo "Démarrage de l'application…"
LECTURE_LABIALE_HOST=127.0.0.1 LECTURE_LABIALE_PORT="$PORT" LECTURE_LABIALE_DATA="$DONNEES/analyses" \
LECTURE_LABIALE_EN_LIGNE=1 LECTURE_LABIALE_RETENTION_MIN=60 LECTURE_LABIALE_MAX_MO=95 \
LECTURE_LABIALE_MAX_S=120 LECTURE_LABIALE_FILE_MAX=5 \
  "$RACINE/.venv/bin/python" "$RACINE/app/server.py" >"$DONNEES/app.log" 2>&1 &
APP_PID=$!
pret=""
for _ in $(seq 60); do
  kill -0 "$APP_PID" 2>/dev/null || break
  if curl -s "http://127.0.0.1:$PORT/connexion" | grep -q "Code d’accès"; then pret=1; break; fi
  sleep 1
done
[ -n "$pret" ] || { echo "L'application n'a pas démarré :"; tail -20 "$DONNEES/app.log"; exit 1; }

# Empêche la mise en veille tant que l'app est en ligne (macOS)
if command -v caffeinate >/dev/null; then caffeinate -i -w "$APP_PID" & EVEIL_PID=$!; fi

# --config /dev/null : ignore un éventuel tunnel déjà configuré sur cet ordinateur
cloudflared tunnel --config /dev/null --no-autoupdate --url "http://127.0.0.1:$PORT" >"$DONNEES/tunnel.log" 2>&1 &
TUNNEL_PID=$!
ADRESSE=""
for _ in $(seq 45); do
  ADRESSE="$(grep -oE 'https://[a-z0-9]+(-[a-z0-9]+)+\.trycloudflare\.com' "$DONNEES/tunnel.log" | head -1 || true)"
  if [ -n "$ADRESSE" ] || ! kill -0 "$TUNNEL_PID" 2>/dev/null; then break; fi
  sleep 1
done
[ -n "$ADRESSE" ] || { echo "Le tunnel n'a pas démarré :"; tail -20 "$DONNEES/tunnel.log"; exit 1; }

echo
echo "  En ligne : $ADRESSE"
echo "  (comptez quelques secondes avant que l'adresse réponde)"
echo "  Laissez cette fenêtre ouverte et le Mac allumé, capot ouvert. Ctrl+C pour arrêter."
echo
while kill -0 "$APP_PID" 2>/dev/null && kill -0 "$TUNNEL_PID" 2>/dev/null; do sleep 2; done
echo "Arrêt inattendu :"; tail -5 "$DONNEES/app.log" "$DONNEES/tunnel.log"
exit 1

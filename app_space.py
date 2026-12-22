"""Point d'entrée pour Hugging Face Spaces gratuit (ZeroGPU). En local, utiliser app/server.py.

Le visage et le recadrage sont calculés sur processeur ; seule la lecture des lèvres prend le GPU partagé.
"""

import os
import sys
from pathlib import Path

import spaces  # doit précéder torch : prépare le GPU partagé

RACINE = Path(__file__).resolve().parent
REGLAGES = {
    "LECTURE_LABIALE_GPU_PARTAGE": "1",
    "LECTURE_LABIALE_EN_LIGNE": "1",
    "LECTURE_LABIALE_CADRE": "1",
    "LECTURE_LABIALE_DATA": "/tmp/analyses",
    "LECTURE_LABIALE_RETENTION_MIN": "60",
    "LECTURE_LABIALE_MAX_MO": "200",
    "LECTURE_LABIALE_MAX_S": "120",
    "LECTURE_LABIALE_FILE_MAX": "5",
}
if os.environ.get("SPACES_ZERO_GPU"):
    REGLAGES["LECTURE_LABIALE_DEVICE"] = "cuda"
for nom, valeur in REGLAGES.items():
    os.environ.setdefault(nom, valeur)
if not os.environ.get("LECTURE_LABIALE_CODE", "").strip():
    sys.exit("Secret LECTURE_LABIALE_CODE manquant : ajoutez-le dans Settings > Variables and secrets.")

sys.path[:0] = [str(RACINE / "app"), str(RACINE / "scripts")]

from telecharger_modeles import installer  # noqa: E402

for langue in ("en", "fr"):
    try:
        installer(langue, miroir=True)
    except (Exception, SystemExit) as exc:  # une langue manquante ne doit pas bloquer l'autre
        print(f"Modèle {langue} indisponible : {exc}", flush=True)

import server  # noqa: E402
from engine.lipreader import LANGUAGES, LipReader, beam_for, language_available  # noqa: E402

# ZeroGPU demande de charger les modèles au démarrage, pas pendant le calcul
LECTEURS = {c: LipReader.get(c, beam_for("rapide", c)) for c in LANGUAGES if language_available(c)}
if not LECTEURS:
    sys.exit("Aucun modèle n'a pu être téléchargé.")


def duree_max(langue: str, faisceau: int, passages: list) -> int:
    """Temps GPU réservé, en secondes. Estimation prudente, à ajuster avec les temps réels."""
    video_s = sum(len(p) for p in passages) / 25
    return int(min(120, 15 + video_s * (0.4 if faisceau <= 8 else 0.9)))


@spaces.GPU(duration=duree_max)
def lire_passages(langue: str, faisceau: int, passages: list):
    lecteur = LECTEURS[langue]
    lecteur.set_beam(faisceau)
    for passage in passages:
        yield lecteur.recognise(passage)


@server.app.api(name="lire", concurrency_limit=1)
def lire(job_id: str) -> str:
    return server.lire_sur_gpu(job_id, lire_passages)


if __name__ == "__main__":
    server.app.launch(server_name="0.0.0.0", server_port=int(os.environ.get("PORT", "7860")), ssr_mode=False)

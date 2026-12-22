"""Télécharge les modèles de lecture labiale (environ 1,6 Go) dans le dossier models/.

Usage : python scripts/telecharger_modeles.py [--langues en fr]

Sources : dépôts publics des auteurs (P. Ma et al., Imperial College London), hébergés sur Google Drive.
Les poids sont distribués pour un usage non commercial (voir README).
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"

# identifiant Google Drive -> dossier attendu après extraction
FILES = {
    "en": [
        ("1t8RHhzDTTvOQkLQhmK1LZGnXRRXOXGi6", "en", "LRS3_V_WER19.1"),  # lecture labiale, 891 Mo
        ("1g31HGxJnnOwYl17b70ObFQZ1TSnPvRQv", "en", "lm_en_subword"),  # modèle de langue, 191 Mo
    ],
    "fr": [
        ("1XOrFsQqF2ea-sf-SydsYaeMLw_Q7RME1", "fr", "CMUMOSEAS_V_FR_WER58.6"),  # lecture labiale, 186 Mo
        ("1EhRWuKIQspYMm0ViJBix-KUTk4pMOw0h", "fr", "lm_fr"),  # modèle de langue, 179 Mo
    ],
}


def download(file_id: str, dest_dir: Path, expected: str) -> None:
    target = dest_dir / expected
    if (target / "model.pth").is_file() and (target / "model.json").is_file():
        print(f"  déjà présent : {target.relative_to(ROOT)}")
        return
    try:
        import gdown
    except ImportError:
        sys.exit("Le paquet gdown manque : pip install gdown")
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "modele.zip"
        print(f"  téléchargement de {expected}…")
        gdown.download(id=file_id, output=str(archive), quiet=False)
        if not archive.exists():
            sys.exit(
                "Téléchargement impossible (quota Google Drive ou réseau). Réessayez plus tard, "
                "ou téléchargez le fichier à la main depuis https://drive.google.com/file/d/" + file_id
            )
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(tmp)
        found = next((p for p in Path(tmp).rglob("model.pth") if p.parent.name == expected), None)
        if found is None:
            sys.exit(f"Archive inattendue pour {expected}")
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(found.parent), str(target))
    print(f"  prêt : {target.relative_to(ROOT)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--langues", nargs="+", choices=sorted(FILES), default=sorted(FILES))
    args = ap.parse_args()
    for lang in args.langues:
        print(f"Modèles {lang} :")
        for file_id, sub, expected in FILES[lang]:
            download(file_id, MODELS / sub, expected)
    print("Terminé. Lancez : python app/server.py")


if __name__ == "__main__":
    main()

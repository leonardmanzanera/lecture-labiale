"""Banc d'essai : mesure le taux de réussite de la lecture labiale sur un dossier de vidéos.

Pour chaque vidéo (avec piste audio) :
1. Whisper transcrit l'audio : c'est la référence ;
2. la lecture labiale tourne sur l'image seule (le son n'est jamais lu par le modèle) ;
3. on compare les deux (taux d'erreur de mots, mots retrouvés).

Usage :
    python scripts/banc_essai.py DOSSIER --langue fr [--qualite rapide|approfondi] [--sortie rapport.json]
Un fichier texte « nom_video.txt » à côté d'une vidéo remplace la référence Whisper.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from engine.evaluation import evaluate, whisper_reference  # noqa: E402
from engine.lipreader import LANGUAGES, QUALITIES, LipReader, beam_for  # noqa: E402

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dossier", type=Path)
    ap.add_argument("--langue", choices=sorted(LANGUAGES), required=True)
    ap.add_argument("--qualite", choices=QUALITIES, default="rapide")
    ap.add_argument("--sortie", type=Path, default=None)
    args = ap.parse_args()

    videos = sorted(p for p in args.dossier.iterdir() if p.suffix.lower() in VIDEO_EXT)
    if not videos:
        sys.exit(f"Aucune vidéo dans {args.dossier}")
    reader = LipReader.get(args.langue, beam_for(args.qualite, args.langue))

    rows, tot = [], {"hits": 0, "ref_words": 0, "sub": 0, "dele": 0, "ins": 0, "duration": 0.0, "compute": 0.0}
    for v in videos:
        txt = v.with_suffix(".txt")
        if txt.exists():
            ref, source = txt.read_text(encoding="utf-8").strip(), "fichier"
        else:
            ref, source = whisper_reference(str(v), args.langue)["text"], "whisper"
        t = time.perf_counter()
        res = reader.transcribe(v)
        compute = time.perf_counter() - t
        if not ref:
            print(f"{v.name} : pas de parole dans l'audio, ignorée")
            continue
        ev = evaluate(ref, res.text, args.langue)
        rows.append(
            {
                "video": v.name,
                "duree_s": round(res.duration, 1),
                "calcul_s": round(compute, 1),
                "reference": ref,
                "source_reference": source,
                "lecture": res.text,
                "wer": ev["wer"],
                "mots_retrouves": ev["word_accuracy"],
                "mots_reference": ev["ref_words"],
            }
        )
        tot["hits"] += ev["hits"]
        tot["ref_words"] += ev["ref_words"]
        tot["sub"] += ev["substitutions"]
        tot["dele"] += ev["deletions"]
        tot["ins"] += ev["insertions"]
        tot["duration"] += res.duration
        tot["compute"] += compute
        print(f"{v.name:60s} WER {ev['wer']:6.1%}  mots retrouvés {ev['word_accuracy']:6.1%}")
        print(f"   réf.   : {ref}")
        print(f"   lecture: {res.text}")

    n = max(1, tot["ref_words"])
    summary = {
        "langue": args.langue,
        "qualite": args.qualite,
        "videos": len(rows),
        "duree_totale_s": round(tot["duration"], 1),
        "calcul_total_s": round(tot["compute"], 1),
        "wer_global": round((tot["sub"] + tot["dele"] + tot["ins"]) / n, 4),
        "mots_retrouves_global": round(tot["hits"] / n, 4),
        "mots_reference": tot["ref_words"],
    }
    print("\nSynthèse :", json.dumps(summary, ensure_ascii=False))
    if args.sortie:
        args.sortie.write_text(json.dumps({"synthese": summary, "videos": rows}, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

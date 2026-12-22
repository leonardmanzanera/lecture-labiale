"""Mesure du taux de réussite : comparaison du texte lu sur les lèvres avec un texte de référence.

La référence vient soit de l'utilisateur (texte collé), soit de Whisper appliqué à la piste audio
de la vidéo, quand elle existe. L'audio ne sert qu'à ça : la lecture labiale ne l'utilise jamais.
"""

from __future__ import annotations

import os
import re
import threading
import unicodedata

import jiwer
from num2words import num2words

_EN_SPOKEN = {"gonna": "going to", "wanna": "want to", "gotta": "got to", "okay": "ok", "o k": "ok", "alright": "all right"}
_PHONE_LIKE = re.compile(r"\d+(?:[-.\s]\d+){2,}")
_DECIMAL = re.compile(r"(\d+)[.,](\d+)")
_NUMBER = re.compile(r"\d+")


def _digits_to_words(digits: str, lang: str) -> str:
    return " ".join(num2words(int(d), lang=lang) for d in digits if d.isdigit())


def _number_to_words(token: str, lang: str) -> str:
    n = int(token)
    if lang == "en" and len(token) == 4 and 1100 <= n <= 2099:
        return num2words(n, lang="en", to="year")
    if len(token) > 7 or (token.startswith("0") and len(token) > 1):
        return _digits_to_words(token, lang)
    return num2words(n, lang=lang)


def normalise(text: str, lang: str) -> str:
    """Minuscules, nombres en toutes lettres, ponctuation retirée, espaces simplifiés."""
    t = unicodedata.normalize("NFC", text or "").lower()
    t = t.replace("’", "'").replace("œ", "oe").replace("æ", "ae")
    t = re.sub(r"(\d)[\u202f\u00a0 ](\d{3})\b", r"\1\2", t)  # 1 000 -> 1000
    t = _PHONE_LIKE.sub(lambda m: " " + _digits_to_words(m.group(0), lang) + " ", t)
    point = "point" if lang == "en" else "virgule"
    t = _DECIMAL.sub(lambda m: f" {num2words(int(m.group(1)), lang=lang)} {point} {_digits_to_words(m.group(2), lang)} ", t)
    t = t.replace("%", " percent " if lang == "en" else " pour cent ")
    t = _NUMBER.sub(lambda m: " " + _number_to_words(m.group(0), lang) + " ", t)
    if lang == "fr":
        # Le modèle français n'a pas d'apostrophe dans son vocabulaire (« cest », « quil ») :
        # on retire l'apostrophe des deux côtés pour ne pas compter chaque élision comme une erreur.
        t = t.replace("'", "")
    else:
        t = re.sub(r"(?<![a-z])'|'(?![a-z])", " ", t)
    t = re.sub(r"[^\w' ]+", " ", t)  # tirets, points, virgules...
    if lang == "en":
        t = " " + t + " "
        for a, b in _EN_SPOKEN.items():
            t = t.replace(f" {a} ", f" {b} ")
    t = t.replace("_", " ")
    return " ".join(t.split())


def evaluate(reference: str, hypothesis: str, lang: str) -> dict:
    ref = normalise(reference, lang)
    hyp = normalise(hypothesis, lang)
    if not ref:
        raise ValueError("Le texte de référence est vide.")
    if not hyp:
        hyp_for_metrics = "∅"
    else:
        hyp_for_metrics = hyp
    words = jiwer.process_words(ref, hyp_for_metrics)
    chars = jiwer.process_characters(ref, hyp_for_metrics)
    ref_tokens = ref.split()
    hyp_tokens = hyp_for_metrics.split()

    ops = []
    for chunk in words.alignments[0]:
        ops.append(
            {
                "type": {"equal": "ok", "substitute": "sub", "delete": "del", "insert": "ins"}[chunk.type],
                "ref": ref_tokens[chunk.ref_start_idx: chunk.ref_end_idx],
                "hyp": hyp_tokens[chunk.hyp_start_idx: chunk.hyp_end_idx],
            }
        )
    n_ref = len(ref_tokens)
    return {
        "wer": round(words.wer, 4),
        "cer": round(chars.cer, 4),
        "word_accuracy": round(words.hits / n_ref, 4) if n_ref else 0.0,
        "hits": words.hits,
        "substitutions": words.substitutions,
        "deletions": words.deletions,
        "insertions": words.insertions,
        "ref_words": n_ref,
        "hyp_words": len(hyp.split()) if hyp else 0,
        "reference_normalised": ref,
        "hypothesis_normalised": hyp,
        "alignment": ops,
    }


# --------------------------------------------------------------------------------------
# Référence automatique (Whisper sur la piste audio)
# --------------------------------------------------------------------------------------

_whisper = None
_whisper_lock = threading.Lock()
WHISPER_MODEL = os.environ.get("LECTURE_LABIALE_WHISPER", "small")


def whisper_reference(video_path: str, lang: str) -> dict:
    """Transcrit la piste audio avec Whisper ; renvoie le texte et les segments horodatés."""
    global _whisper
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from faster_whisper import WhisperModel

    with _whisper_lock:
        if _whisper is None:
            _whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
        segments, _info = _whisper.transcribe(video_path, language=lang, beam_size=5, vad_filter=True)
        segs = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segments]
    return {"text": " ".join(s["text"] for s in segs).strip(), "segments": segs, "model": f"whisper-{WHISPER_MODEL}"}

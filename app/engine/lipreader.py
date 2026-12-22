"""Moteur de lecture labiale : vidéo MP4 muette -> texte horodaté.

Chaîne de traitement
1. Décodage en flux avec ffmpeg, rééchantillonné à 25 images/s (cadence des modèles).
2. Détection du visage image par image (MediaPipe) : yeux, nez, centre de la bouche.
3. Lissage des repères, alignement sur un visage moyen, découpe d'un carré 96 x 96 centré sur la bouche.
4. Découpage en segments de 3 à 9 s aux moments où les lèvres bougent le moins (pauses probables).
5. Reconnaissance segment par segment : encodeur Conformer + décodage en faisceau avec modèle de langue.

Les modèles viennent des travaux de P. Ma et al. (Imperial College London) :
- anglais : Auto-AVSR, entraîné sur LRS3 (19,1 % d'erreur de mots publiée sur LRS3) ;
- français : VSR multilingue, entraîné sur CMU-MOSEAS (58,6 % d'erreur de mots publiée).
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import torch

ENGINE_DIR = Path(__file__).resolve().parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from pipelines.data.transforms import VideoTransform  # noqa: E402
from pipelines.detectors.mediapipe.video_process import VideoProcess, cut_patch  # noqa: E402
from pipelines.model import AVSR  # noqa: E402

MODEL_FPS = 25
MAX_DECODE_WIDTH = 960

ProgressFn = Callable[[str, float, str], None]


# --------------------------------------------------------------------------------------
# Configuration des modèles
# --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class LanguageModelSpec:
    code: str
    label: str
    model_dir: str
    lm_dir: str
    beam_size: int
    published_wer: float
    benchmark: str


LANGUAGES: dict[str, LanguageModelSpec] = {
    "en": LanguageModelSpec(
        code="en",
        label="Anglais",
        model_dir="en/LRS3_V_WER19.1",
        lm_dir="en/lm_en_subword",
        beam_size=40,
        published_wer=19.1,
        benchmark="LRS3 (conférences TED)",
    ),
    "fr": LanguageModelSpec(
        code="fr",
        label="Français",
        model_dir="fr/CMUMOSEAS_V_FR_WER58.6",
        lm_dir="fr/lm_fr",
        beam_size=30,
        published_wer=58.6,
        benchmark="CMU-MOSEAS (vidéos YouTube)",
    ),
}

QUALITIES = ("rapide", "approfondi")


def beam_for(quality: str, language: str) -> int:
    """Rapide : faisceau de 8, environ 4 fois plus court, quasi sans perte mesurée.
    Approfondi : faisceau publié par les auteurs (40 en anglais, 30 en français)."""
    return 8 if quality == "rapide" else LANGUAGES[language].beam_size


def models_root() -> Path:
    return Path(os.environ.get("LECTURE_LABIALE_MODELS", ENGINE_DIR.parent.parent / "models"))


def language_available(code: str) -> bool:
    spec = LANGUAGES[code]
    root = models_root()
    return all((root / d / f).is_file() for d in (spec.model_dir, spec.lm_dir) for f in ("model.pth", "model.json"))


def pick_device() -> str:
    forced = os.environ.get("LECTURE_LABIALE_DEVICE")
    if forced:
        return forced
    return "cuda:0" if torch.cuda.is_available() else "cpu"


# --------------------------------------------------------------------------------------
# Résultats
# --------------------------------------------------------------------------------------

@dataclass
class Segment:
    index: int
    start: float
    end: float
    text: str
    face_ratio: float
    score_per_token: float | None = None


@dataclass
class Transcription:
    language: str
    duration: float
    fps_source: float
    width: int
    height: int
    face_ratio: float
    segments: list[Segment]
    timings: dict[str, float] = field(default_factory=dict)
    beam_size: int = 0
    device: str = "cpu"
    warnings: list[str] = field(default_factory=list)
    patches: np.ndarray | None = field(default=None, repr=False)

    @property
    def text(self) -> str:
        return " ".join(s.text for s in self.segments if s.text).strip()

    def to_dict(self) -> dict:
        return {
            "language": self.language,
            "duration": round(self.duration, 2),
            "fps_source": round(self.fps_source, 2),
            "width": self.width,
            "height": self.height,
            "face_ratio": round(self.face_ratio, 3),
            "text": self.text,
            "segments": [
                {
                    "index": s.index,
                    "start": round(s.start, 2),
                    "end": round(s.end, 2),
                    "text": s.text,
                    "face_ratio": round(s.face_ratio, 3),
                    "score_per_token": None if s.score_per_token is None else round(s.score_per_token, 3),
                }
                for s in self.segments
            ],
            "timings": {k: round(v, 2) for k, v in self.timings.items()},
            "beam_size": self.beam_size,
            "device": self.device,
            "warnings": self.warnings,
        }


@dataclass
class Preparation:
    """Tout ce qu'il faut pour lire les lèvres, sans la vidéo d'origine."""

    patches: np.ndarray
    detected: np.ndarray
    info: dict
    bounds: list[tuple[int, int]]
    seconds: float

    def face_ratio(self, k: int) -> float:
        a, b = self.bounds[k]
        return float(self.detected[a:b].mean())

    def readable(self, k: int) -> bool:
        return self.face_ratio(k) >= 0.3

    def passages(self) -> list[np.ndarray | None]:
        """Images de chaque passage ; None quand le visage est absent."""
        return [self.patches[a:b] if self.readable(k) else None for k, (a, b) in enumerate(self.bounds)]


class LipReadingError(RuntimeError):
    """Erreur présentable à l'utilisateur (message en français)."""


# --------------------------------------------------------------------------------------
# Lecture vidéo
# --------------------------------------------------------------------------------------

def probe_video(path: str | Path) -> dict:
    cmd = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate:stream_side_data=rotation:format=duration",
        "-of", "json", str(path),
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        raise LipReadingError("Impossible de lire ce fichier : vérifiez qu'il s'agit bien d'une vidéo (MP4, MOV, WebM).") from exc
    info = json.loads(out)
    if not info.get("streams"):
        raise LipReadingError("Ce fichier ne contient pas de piste vidéo.")
    st = info["streams"][0]
    width, height = int(st["width"]), int(st["height"])
    rotation = 0
    for sd in st.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(float(sd["rotation"]))
    if abs(rotation) in (90, 270):
        width, height = height, width

    def _rate(r: str) -> float:
        try:
            num, den = r.split("/")
            return float(num) / float(den) if float(den) else 0.0
        except Exception:
            return 0.0

    fps = _rate(st.get("avg_frame_rate", "0/0")) or _rate(st.get("r_frame_rate", "0/0"))
    duration = float(info.get("format", {}).get("duration") or 0.0)
    return {"width": width, "height": height, "fps": fps, "duration": duration}


def has_audio_track(path: str | Path) -> bool:
    cmd = ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except Exception:
        return False
    return bool(out.strip())


def iter_frames(path: str | Path, width: int, height: int):
    """Décode la vidéo à 25 images/s en RGB, image par image, sans tout charger en mémoire."""
    cmd = [
        "ffmpeg", "-v", "error", "-i", str(path), "-an",
        "-vf", f"fps={MODEL_FPS},scale={width}:{height}:flags=area",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=10**7)
    frame_bytes = width * height * 3
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            yield np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 3)
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


def decode_size(width: int, height: int) -> tuple[int, int]:
    scale = min(1.0, MAX_DECODE_WIDTH / max(width, height))
    w = max(2, int(round(width * scale / 2)) * 2)
    h = max(2, int(round(height * scale / 2)) * 2)
    return w, h


# --------------------------------------------------------------------------------------
# Détection du visage
# --------------------------------------------------------------------------------------

class FaceKeypointDetector:
    """Quatre repères par image (œil droit, œil gauche, nez, centre de la bouche) sur le plus grand visage."""

    def __init__(self) -> None:
        import mediapipe as mp

        fd = mp.solutions.face_detection
        self._full = fd.FaceDetection(min_detection_confidence=0.5, model_selection=1)
        self._short = fd.FaceDetection(min_detection_confidence=0.5, model_selection=0)

    def close(self) -> None:
        self._full.close()
        self._short.close()

    def __call__(self, frame: np.ndarray) -> np.ndarray | None:
        res = self._short.process(frame)
        if not res.detections:
            res = self._full.process(frame)
        if not res.detections:
            return None
        h, w = frame.shape[:2]
        best, best_area = None, -1.0
        for det in res.detections:
            box = det.location_data.relative_bounding_box
            area = box.width * box.height
            if area > best_area:
                best, best_area = det, area
        kps = best.location_data.relative_keypoints
        return np.array([[kps[i].x * w, kps[i].y * h] for i in range(4)], dtype=np.float64)


def fill_missing(landmarks: list[np.ndarray | None]) -> list[np.ndarray] | None:
    """Interpole linéairement les repères manquants ; prolonge aux extrémités."""
    valid = [i for i, lm in enumerate(landmarks) if lm is not None]
    if not valid:
        return None
    out = list(landmarks)
    for a, b in zip(valid, valid[1:]):
        if b - a > 1:
            for k in range(1, b - a):
                out[a + k] = out[a] + (k / (b - a)) * (out[b] - out[a])
    for i in range(valid[0]):
        out[i] = out[valid[0]]
    for i in range(valid[-1] + 1, len(out)):
        out[i] = out[valid[-1]]
    return out


# --------------------------------------------------------------------------------------
# Segmentation sur les pauses des lèvres
# --------------------------------------------------------------------------------------

def mouth_motion(patches: np.ndarray) -> np.ndarray:
    """Énergie de mouvement des lèvres par image (différence absolue moyenne, zone centrale)."""
    if len(patches) < 2:
        return np.zeros(len(patches))
    c = patches[:, 24:72, 16:80].astype(np.float32)
    diff = np.abs(np.diff(c, axis=0)).mean(axis=(1, 2))
    energy = np.concatenate([[diff[0]], diff])
    k = 9  # lissage sur ~0,36 s
    kernel = np.ones(k) / k
    return np.convolve(np.pad(energy, (k // 2, k // 2), mode="edge"), kernel, mode="valid")


def split_points(energy: np.ndarray, fps: int = MODEL_FPS, target: float = 6.0, min_len: float = 3.0, max_len: float = 9.0) -> list[tuple[int, int]]:
    n = len(energy)
    lo, hi, tgt = int(min_len * fps), int(max_len * fps), int(target * fps)
    bounds, start = [], 0
    while n - start > hi:
        window = energy[start + lo: start + hi]
        # préfère une coupe proche de la cible, à énergie équivalente
        idx = np.arange(start + lo, start + hi)
        penalty = 0.15 * np.abs(idx - (start + tgt)) / (hi - lo) * (np.median(energy) + 1e-6)
        cut = int(idx[np.argmin(window + penalty)])
        bounds.append((start, cut))
        start = cut
    if n - start > 0:
        if bounds and n - start < lo:
            # dernier morceau trop court : on le rattache au précédent
            s, _ = bounds.pop()
            bounds.append((s, n))
        else:
            bounds.append((start, n))
    return bounds


# --------------------------------------------------------------------------------------
# Lecteur
# --------------------------------------------------------------------------------------

class LipReader:
    _cache: dict[tuple[str, int, str], "LipReader"] = {}
    _cache_lock = threading.Lock()

    @classmethod
    def get(cls, language: str, beam_size: int | None = None) -> "LipReader":
        spec = LANGUAGES[language]
        beam = beam_size or spec.beam_size
        device = pick_device()
        key = (language, beam, device)
        with cls._cache_lock:
            if key not in cls._cache:
                # Un seul jeu de poids par langue en mémoire : on libère les variantes de faisceau inutilisées.
                for k in [k for k in cls._cache if k[0] == language]:
                    del cls._cache[k]
                cls._cache[key] = cls(language, beam, device)
            return cls._cache[key]

    def __init__(self, language: str, beam_size: int, device: str) -> None:
        if language not in LANGUAGES:
            raise LipReadingError(f"Langue non prise en charge : {language}")
        if not language_available(language):
            raise LipReadingError(
                f"Le modèle {LANGUAGES[language].label.lower()} n'est pas installé. Lancez : python scripts/telecharger_modeles.py"
            )
        spec = LANGUAGES[language]
        root = models_root()
        torch.set_num_threads(max(1, os.cpu_count() or 1))
        self.spec = spec
        self.device = device
        self.beam_size = beam_size
        cwd = os.getcwd()
        try:
            os.chdir(ENGINE_DIR)  # le code d'origine résout certains chemins relatifs
            self.model = AVSR(
                "video",
                str(root / spec.model_dir / "model.pth"),
                str(root / spec.model_dir / "model.json"),
                str(root / spec.lm_dir / "model.pth"),
                str(root / spec.lm_dir / "model.json"),
                penalty=0.0,
                ctc_weight=0.1,
                lm_weight=0.3,
                beam_size=beam_size,
                device=device,
            )
        finally:
            os.chdir(cwd)
        self.video_process = VideoProcess(convert_gray=True)
        self.video_transform = VideoTransform(speed_rate=1)
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- étapes

    def extract_mouth(self, path: str | Path, progress: ProgressFn | None = None) -> tuple[np.ndarray, np.ndarray, dict]:
        info = probe_video(path)
        if info["duration"] <= 0.3:
            raise LipReadingError("La vidéo est trop courte pour être analysée.")
        w, h = decode_size(info["width"], info["height"])
        expected = max(1, int(info["duration"] * MODEL_FPS))

        detector = FaceKeypointDetector()
        landmarks: list[np.ndarray | None] = []
        try:
            for i, frame in enumerate(iter_frames(path, w, h)):
                landmarks.append(detector(frame))
                if progress and i % 10 == 0:
                    progress("visage", min(1.0, i / expected), f"Repérage du visage : image {i + 1} sur {expected}")
        finally:
            detector.close()
        if not landmarks:
            raise LipReadingError("Aucune image n'a pu être lue dans cette vidéo.")
        detected = np.array([lm is not None for lm in landmarks])
        if detected.mean() < 0.2:
            raise LipReadingError(
                "Visage introuvable sur la plupart des images. Il faut un visage de face ou de trois quarts, bien éclairé, bouche visible."
            )
        filled = fill_missing(landmarks)

        # Lissage temporel des repères (fenêtre de 12 images, comme dans le code d'origine)
        n = len(filled)
        margin = self.video_process.window_margin // 2
        patches = np.zeros((n, 96, 96), dtype=np.uint8)
        last_ok = None
        for i, frame in enumerate(iter_frames(path, w, h)):
            if i >= n:
                break
            m = min(margin, i, n - 1 - i)
            smoothed = np.mean(filled[i - m: i + m + 1], axis=0)
            smoothed = smoothed + filled[i].mean(axis=0) - smoothed.mean(axis=0)
            tf_frame, tf_lms = self.video_process.affine_transform(frame, smoothed, self.video_process.reference, grayscale=True)
            try:
                patch = cut_patch(tf_frame, tf_lms[3:4], 48, 48)
                if patch.shape != (96, 96):
                    raise ValueError
                last_ok = patch
            except Exception:
                patch = last_ok if last_ok is not None else np.zeros((96, 96), dtype=np.uint8)
            patches[i] = patch
            if progress and i % 10 == 0:
                progress("bouche", i / n, f"Recadrage des lèvres : image {i + 1} sur {n}")
        return patches, detected, info

    def recognise(self, patches: np.ndarray) -> tuple[str, float | None]:
        data = self.video_transform(torch.from_numpy(patches))
        with self._lock, torch.no_grad():
            enc = self.model.model.encode(data.to(self.device))
            hyps = self.model.beam_search(enc)
        if not hyps:
            return "", None
        best = hyps[0]
        from espnet.asr.asr_utils import add_results_to_json

        text = add_results_to_json([best.asdict()], self.model.token_list)
        text = text.replace("▁", " ").replace("<eos>", "").strip()
        text = " ".join(text.split())
        if self.spec.code == "fr":
            text = restore_french_elisions(text)
        n_tok = max(1, len(best.yseq) - 2)
        dec = best.scores.get("decoder") if hasattr(best, "scores") else None
        score = float(dec) / n_tok if dec is not None else None
        return text, score

    def set_beam(self, beam_size: int) -> None:
        """Change la largeur du faisceau sans recharger les poids."""
        search = self.model.beam_search
        ratio = search.pre_beam_size / search.beam_size
        search.beam_size = beam_size
        search.pre_beam_size = int(ratio * beam_size)
        self.beam_size = beam_size

    def prepare(self, path: str | Path, progress: ProgressFn | None = None) -> Preparation:
        """Étape 1, processeur : visage, recadrage des lèvres, découpage en passages."""
        t0 = time.perf_counter()
        patches, detected, info = self.extract_mouth(path, progress)
        t1 = time.perf_counter()
        return Preparation(patches, detected, info, split_points(mouth_motion(patches)), t1 - t0)

    def assemble(self, prep: Preparation, readings: list[tuple[str, float | None]], seconds: float, beam_size: int | None = None) -> Transcription:
        """Étape 3 : réunit les passages lus."""
        info = prep.info
        segments: list[Segment] = []
        warnings: list[str] = []
        for k, ((a, b), (text, score)) in enumerate(zip(prep.bounds, readings, strict=True)):
            if not prep.readable(k):
                warnings.append(f"Visage absent entre {a / MODEL_FPS:.0f} s et {b / MODEL_FPS:.0f} s : passage ignoré.")
            segments.append(Segment(k, a / MODEL_FPS, b / MODEL_FPS, text, prep.face_ratio(k), score))

        if info["duration"] > 120:
            warnings.append("Vidéo de plus de 2 minutes : le traitement fonctionne mais il est long sur processeur.")
        if min(info["width"], info["height"]) < 240:
            warnings.append("Résolution faible : la bouche est petite, la lecture risque d'être moins fiable.")

        return Transcription(
            language=self.spec.code,
            duration=len(prep.patches) / MODEL_FPS,
            fps_source=info["fps"],
            width=info["width"],
            height=info["height"],
            face_ratio=float(prep.detected.mean()),
            segments=segments,
            timings={"preparation": prep.seconds, "lecture": seconds, "total": prep.seconds + seconds},
            beam_size=beam_size or self.beam_size,
            device=self.device,
            warnings=warnings,
            patches=prep.patches,
        )

    def transcribe(self, path: str | Path, progress: ProgressFn | None = None) -> Transcription:
        prep = self.prepare(path, progress)
        t1 = time.perf_counter()
        readings: list[tuple[str, float | None]] = []
        for k, passage in enumerate(prep.passages()):
            if progress:
                progress("lecture", k / len(prep.bounds), f"Lecture des lèvres : passage {k + 1} sur {len(prep.bounds)}")
            readings.append(("", None) if passage is None else self.recognise(passage))  # étape 2
        if progress:
            progress("lecture", 1.0, "Lecture terminée")
        return self.assemble(prep, readings, time.perf_counter() - t1)


# Le modèle français écrit sans apostrophe : on rétablit les élisions les plus fréquentes, sans ambiguïté.
_FR_ELISIONS = {
    "cest": "c'est", "cétait": "c'était", "sest": "s'est", "sil": "s'il", "sils": "s'ils", "nest": "n'est",
    "nétait": "n'était", "nai": "n'ai", "nont": "n'ont", "ny": "n'y", "quil": "qu'il", "quils": "qu'ils",
    "quon": "qu'on", "quun": "qu'un", "quune": "qu'une", "quelquun": "quelqu'un", "jai": "j'ai",
    "javais": "j'avais", "jétais": "j'étais", "jaime": "j'aime", "jen": "j'en", "jy": "j'y", "jusquà": "jusqu'à",
    "lon": "l'on", "lun": "l'un", "dun": "d'un", "dune": "d'une", "dautres": "d'autres", "daccord": "d'accord",
    "aujourdhui": "aujourd'hui", "lautre": "l'autre", "lannée": "l'année", "leau": "l'eau", "lhomme": "l'homme",
    "mappelle": "m'appelle", "mavait": "m'avait", "quest": "qu'est", "questce": "qu'est-ce",
    "darriver": "d'arriver", "davoir": "d'avoir", "dêtre": "d'être", "dabord": "d'abord", "lenfant": "l'enfant",
    "lidée": "l'idée", "lécole": "l'école", "lentreprise": "l'entreprise", "lhistoire": "l'histoire",
}


def restore_french_elisions(text: str) -> str:
    return " ".join(_FR_ELISIONS.get(w, w) for w in text.split())


def write_mouth_video(patches: np.ndarray, out_path: str | Path) -> None:
    """Exporte ce que « voit » le modèle : la bouche recadrée, en niveaux de gris, à 25 images/s."""
    n, h, w = patches.shape
    cmd = [
        "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}",
        "-r", str(MODEL_FPS), "-i", "-", "-vf", "scale=192:192:flags=neighbor,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(out_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    proc.stdin.write(np.ascontiguousarray(patches).tobytes())
    proc.stdin.close()
    proc.wait()

"""Serveur web de l'application de lecture labiale.

Lancement : python app/server.py   (puis ouvrir http://127.0.0.1:8000)
"""

from __future__ import annotations

import asyncio
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))

from fastapi import FastAPI, File, Form, HTTPException, UploadFile  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from acces import proteger  # noqa: E402
from engine.evaluation import evaluate, whisper_reference  # noqa: E402
from engine.lipreader import (  # noqa: E402
    LANGUAGES,
    QUALITIES,
    LipReader,
    LipReadingError,
    beam_for,
    has_audio_track,
    language_available,
    pick_device,
    probe_video,
    write_mouth_video,
)

DATA_DIR = Path(os.environ.get("LECTURE_LABIALE_DATA", APP_DIR.parent / "out" / "analyses"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
MAX_UPLOAD_MB = int(os.environ.get("LECTURE_LABIALE_MAX_MO", "500"))
MAX_DURATION_S = int(os.environ.get("LECTURE_LABIALE_MAX_S", "300"))
# Version en ligne : 0 = pas de limite (comportement local)
FILE_MAX = int(os.environ.get("LECTURE_LABIALE_FILE_MAX", "0"))
RETENTION_MIN = int(os.environ.get("LECTURE_LABIALE_RETENTION_MIN", "0"))
EN_LIGNE = os.environ.get("LECTURE_LABIALE_EN_LIGNE", "") == "1"
ALLOWED_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}

# Poids de chaque étape dans la barre de progression
STAGES = {
    "attente": (0.0, 0.0),
    "chargement": (0.0, 0.05),
    "visage": (0.05, 0.35),
    "bouche": (0.35, 0.45),
    "lecture": (0.45, 0.93),
    "reference": (0.93, 1.0),
}
STAGE_LABELS = {
    "attente": "En file d'attente",
    "chargement": "Chargement du modèle",
    "visage": "Repérage du visage",
    "bouche": "Recadrage des lèvres",
    "lecture": "Lecture des lèvres",
    "reference": "Calcul du taux de réussite",
}


@dataclass
class Job:
    id: str
    filename: str
    video_path: Path
    language: str
    quality: str
    reference_text: str | None
    reference_auto: bool
    has_audio: bool
    duration: float
    status: str = "en_attente"  # en_attente | en_cours | termine | erreur
    stage: str = "attente"
    progress: float = 0.0
    message: str = "En file d'attente"
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    result: dict | None = None
    reference: dict | None = None
    evaluation: dict | None = None
    error: str | None = None

    def public(self, position: int | None = None) -> dict:
        return {
            "id": self.id,
            "fichier": self.filename,
            "langue": self.language,
            "qualite": self.quality,
            "statut": self.status,
            "etape": self.stage,
            "etape_libelle": STAGE_LABELS.get(self.stage, self.stage),
            "progression": round(self.progress, 4),
            "message": self.message,
            "position_file": position,
            "duree_video": round(self.duration, 2),
            "audio_present": self.has_audio,
            "debut": self.started,
            "fin": self.finished,
            "maintenant": time.time(),
            "resultat": self.result,
            "reference": self.reference,
            "evaluation": self.evaluation,
            "erreur": self.error,
        }


JOBS: dict[str, Job] = {}
QUEUE: "queue.Queue[str]" = queue.Queue()
WAITING: list[str] = []
LOCK = threading.Lock()


def _set_progress(job: Job, stage: str, frac: float, message: str) -> None:
    a, b = STAGES[stage]
    job.stage = stage
    job.progress = max(job.progress, a + (b - a) * max(0.0, min(1.0, frac)))
    job.message = message


def _compute_reference(job: Job) -> None:
    if job.reference_text:
        job.reference = {"text": job.reference_text, "source": "saisie", "segments": []}
    elif job.reference_auto and job.has_audio:
        _set_progress(job, "reference", 0.1, "Transcription de l'audio par Whisper (référence)")
        ref = whisper_reference(str(job.video_path), job.language)
        job.reference = {"text": ref["text"], "source": ref["model"], "segments": ref["segments"]}
    if job.reference and job.reference["text"].strip() and job.result is not None:
        job.evaluation = evaluate(job.reference["text"], job.result["text"], job.language)


def _run(job: Job) -> None:
    job.status = "en_cours"
    job.started = time.time()
    _set_progress(job, "chargement", 0.2, "Chargement du modèle de lecture labiale")
    reader = LipReader.get(job.language, beam_for(job.quality, job.language))
    _set_progress(job, "chargement", 1.0, "Modèle prêt")

    res = reader.transcribe(job.video_path, lambda s, f, m: _set_progress(job, s, f, m))
    if res.patches is not None:
        write_mouth_video(res.patches, job.video_path.parent / "bouche.mp4")
    job.result = res.to_dict()
    try:
        _compute_reference(job)
    except Exception as exc:  # la lecture reste valable même si l'évaluation échoue
        job.result.setdefault("warnings", []).append(f"Évaluation automatique impossible : {exc}")
    job.progress = 1.0
    job.stage = "reference"
    job.status = "termine"
    job.message = "Analyse terminée"
    job.finished = time.time()


def _worker() -> None:
    while True:
        job_id = QUEUE.get()
        with LOCK:
            if job_id in WAITING:
                WAITING.remove(job_id)
        job = JOBS.get(job_id)
        if job is None:
            continue
        try:
            _run(job)
        except LipReadingError as exc:
            job.status, job.error, job.finished = "erreur", str(exc), time.time()
        except Exception as exc:  # pragma: no cover - remonté tel quel à l'interface
            traceback.print_exc()
            job.status, job.finished = "erreur", time.time()
            job.error = f"Erreur inattendue pendant l'analyse : {exc}"
        finally:
            QUEUE.task_done()


threading.Thread(target=_worker, daemon=True, name="lecture-labiale").start()


def purger(maintenant: float | None = None) -> int:
    """Efface les vidéos et résultats terminés depuis plus de RETENTION_MIN minutes."""
    limite = (maintenant or time.time()) - RETENTION_MIN * 60
    with LOCK:
        perimes = [j for j in JOBS.values() if j.finished is not None and j.finished < limite]
        for job in perimes:
            del JOBS[job.id]
    for job in perimes:
        shutil.rmtree(job.video_path.parent, ignore_errors=True)
    return len(perimes)


def _menage() -> None:
    while True:
        time.sleep(60)
        try:
            purger()
        except Exception:  # pragma: no cover - le ménage doit continuer quoi qu'il arrive
            traceback.print_exc()


if RETENTION_MIN > 0:
    threading.Thread(target=_menage, daemon=True, name="menage").start()

# --------------------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------------------

app = FastAPI(title="Lecture labiale", docs_url="/api/docs", redoc_url=None)
proteger(app)


def _job(job_id: str) -> Job:
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(404, "Analyse introuvable (le serveur a peut-être redémarré).")
    return job


@app.get("/api/etat")
def etat() -> dict:
    return {
        "langues": [
            {
                "code": s.code,
                "libelle": s.label,
                "disponible": language_available(s.code),
                "wer_publie": s.published_wer,
                "jeu_reference": s.benchmark,
            }
            for s in LANGUAGES.values()
        ],
        "qualites": list(QUALITIES),
        "processeur": "GPU (CUDA)" if pick_device().startswith("cuda") else "Processeur (CPU)",
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "file_attente": len(WAITING),
        "en_ligne": EN_LIGNE,
        "conservation_min": RETENTION_MIN,
        "max_mo": MAX_UPLOAD_MB,
        "max_s": MAX_DURATION_S,
    }


@app.post("/api/analyses")
async def creer_analyse(
    video: UploadFile = File(...),
    langue: str = Form("en"),
    qualite: str = Form("rapide"),
    reference: str = Form(""),
    reference_auto: bool = Form(True),
) -> dict:
    if langue not in LANGUAGES:
        raise HTTPException(400, "Langue inconnue.")
    if not language_available(langue):
        raise HTTPException(400, f"Le modèle {LANGUAGES[langue].label.lower()} n'est pas installé.")
    if qualite not in QUALITIES:
        raise HTTPException(400, "Qualité inconnue.")
    if FILE_MAX and len(WAITING) >= FILE_MAX:
        raise HTTPException(429, "Trop de vidéos en attente. Réessayez dans quelques minutes.")
    name = Path(video.filename or "video.mp4").name
    ext = Path(name).suffix.lower() or ".mp4"
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, "Format non pris en charge : utilisez une vidéo MP4, MOV, WebM, MKV ou AVI.")

    job_id = uuid.uuid4().hex[:12]
    folder = DATA_DIR / job_id
    folder.mkdir(parents=True)
    dest = folder / f"source{ext}"
    size = 0
    with dest.open("wb") as fh:
        while chunk := await video.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_MB << 20:
                fh.close()
                shutil.rmtree(folder, ignore_errors=True)
                raise HTTPException(413, f"Fichier trop lourd (plus de {MAX_UPLOAD_MB} Mo).")
            fh.write(chunk)
    try:
        info = probe_video(dest)
    except LipReadingError as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(400, str(exc))
    if info["duration"] > MAX_DURATION_S:
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(400, f"Vidéo trop longue ({info['duration']:.0f} s) : la limite est de {MAX_DURATION_S // 60} minutes.")

    # Copie lisible par tous les navigateurs pour la relecture (H.264, sans le son).
    playable = folder / "lecture.mp4"
    await asyncio.to_thread(  # hors de la boucle : la conversion ne bloque pas les autres visiteurs
        subprocess.run,
        ["ffmpeg", "-v", "error", "-y", "-i", str(dest), "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-vf", "scale='min(1280,iw)':-2,format=yuv420p", "-movflags", "+faststart", str(playable)],
        check=False,
    )

    job = Job(
        id=job_id,
        filename=name,
        video_path=dest,
        language=langue,
        quality=qualite,
        reference_text=reference.strip() or None,
        reference_auto=reference_auto,
        has_audio=has_audio_track(dest),
        duration=info["duration"],
    )
    with LOCK:
        JOBS[job_id] = job
        WAITING.append(job_id)
    QUEUE.put(job_id)
    return {"id": job_id}


@app.get("/api/analyses/{job_id}")
def lire_analyse(job_id: str) -> dict:
    job = _job(job_id)
    with LOCK:
        pos = WAITING.index(job_id) + 1 if job_id in WAITING else None
    return job.public(pos)


class EvaluationIn(BaseModel):
    reference: str | None = None
    auto: bool = False


@app.post("/api/analyses/{job_id}/evaluation")
def evaluer(job_id: str, body: EvaluationIn) -> dict:
    job = _job(job_id)
    if job.status != "termine" or job.result is None:
        raise HTTPException(409, "L'analyse n'est pas terminée.")
    if body.auto:
        if not job.has_audio:
            raise HTTPException(400, "Cette vidéo n'a pas de piste audio : collez le texte prononcé à la place.")
        ref = whisper_reference(str(job.video_path), job.language)
        job.reference = {"text": ref["text"], "source": ref["model"], "segments": ref["segments"]}
    else:
        text = (body.reference or "").strip()
        if not text:
            raise HTTPException(400, "Le texte de référence est vide.")
        job.reference = {"text": text, "source": "saisie", "segments": []}
    if not job.reference["text"].strip():
        job.evaluation = None
        raise HTTPException(400, "Whisper n'a détecté aucune parole dans l'audio.")
    job.evaluation = evaluate(job.reference["text"], job.result["text"], job.language)
    return job.public()


@app.get("/api/analyses/{job_id}/video")
def video(job_id: str):
    job = _job(job_id)
    playable = job.video_path.parent / "lecture.mp4"
    return FileResponse(playable if playable.exists() else job.video_path, media_type="video/mp4")


@app.get("/api/analyses/{job_id}/bouche")
def bouche(job_id: str):
    path = _job(job_id).video_path.parent / "bouche.mp4"
    if not path.exists():
        raise HTTPException(404, "Pas encore disponible.")
    return FileResponse(path, media_type="video/mp4")


def _ts(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


@app.get("/api/analyses/{job_id}/export.srt")
def export_srt(job_id: str):
    job = _job(job_id)
    if not job.result:
        raise HTTPException(409, "L'analyse n'est pas terminée.")
    lines, n = [], 0
    for seg in job.result["segments"]:
        if not seg["text"]:
            continue
        n += 1
        lines += [str(n), f"{_ts(seg['start'])} --> {_ts(seg['end'])}", seg["text"].lower().capitalize(), ""]
    stem = Path(job.filename).stem
    return PlainTextResponse(
        "\n".join(lines), media_type="application/x-subrip",
        headers={"Content-Disposition": f'attachment; filename="{stem}-lecture-labiale.srt"'},
    )


@app.get("/api/analyses/{job_id}/export.txt")
def export_txt(job_id: str):
    job = _job(job_id)
    if not job.result:
        raise HTTPException(409, "L'analyse n'est pas terminée.")
    out = [f"Lecture labiale : {job.filename}", f"Langue : {LANGUAGES[job.language].label}", ""]
    for seg in job.result["segments"]:
        out.append(f"[{seg['start']:6.1f} s] {seg['text'].lower()}")
    if job.evaluation:
        ev = job.evaluation
        out += ["", f"Mots retrouvés : {ev['word_accuracy']:.0%}", f"Taux d'erreur de mots (WER) : {ev['wer']:.0%}",
                f"Référence ({job.reference['source']}) : {job.reference['text']}"]
    stem = Path(job.filename).stem
    return PlainTextResponse(
        "\n".join(out), headers={"Content-Disposition": f'attachment; filename="{stem}-lecture-labiale.txt"'}
    )


@app.exception_handler(HTTPException)
async def http_error(_req, exc: HTTPException):
    return JSONResponse({"erreur": exc.detail}, status_code=exc.status_code)


app.mount("/", StaticFiles(directory=APP_DIR / "static", html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("LECTURE_LABIALE_HOST", "127.0.0.1")
    port = int(os.environ.get("LECTURE_LABIALE_PORT", "8000"))
    print(f"\n  Lecture labiale prête : http://{host}:{port}\n")
    uvicorn.run(app, host=host, port=port, log_level="warning")

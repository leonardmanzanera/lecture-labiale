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
    Preparation,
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
# Hugging Face gratuit (ZeroGPU) : la lecture est demandée par le navigateur du visiteur, voir app_space.py
GPU_PARTAGE = os.environ.get("LECTURE_LABIALE_GPU_PARTAGE", "") == "1"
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
    status: str = "en_attente"  # en_attente | en_cours | a_lire (GPU partagé) | termine | erreur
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
    prep: Preparation | None = None
    ready: float | None = None  # préparation finie, lecture GPU pas encore demandée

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


def _finish(job: Job) -> None:
    try:
        _compute_reference(job)
    except Exception as exc:  # la lecture reste valable même si l'évaluation échoue
        job.result.setdefault("warnings", []).append(f"Évaluation automatique impossible : {exc}")
    job.progress = 1.0
    job.stage = "reference"
    job.status = "termine"
    job.message = "Analyse terminée"
    job.finished = time.time()


def _run(job: Job) -> None:
    if job.result is not None:  # retour du GPU partagé : il ne reste que le taux de réussite
        _finish(job)
        return
    job.status = "en_cours"
    job.started = time.time()
    _set_progress(job, "chargement", 0.2, "Chargement du modèle de lecture labiale")
    # GPU partagé : un seul lecteur par langue, chargé au démarrage ; le faisceau est réglé au moment de lire
    reader = LipReader.get(job.language, beam_for("rapide" if GPU_PARTAGE else job.quality, job.language))
    _set_progress(job, "chargement", 1.0, "Modèle prêt")

    if GPU_PARTAGE:
        job.prep = reader.prepare(job.video_path, lambda s, f, m: _set_progress(job, s, f, m))
        write_mouth_video(job.prep.patches, job.video_path.parent / "bouche.mp4")
        _set_progress(job, "lecture", 0.0, "En attente d'un processeur graphique partagé")
        job.ready = time.time()
        job.status = "a_lire"
        return

    res = reader.transcribe(job.video_path, lambda s, f, m: _set_progress(job, s, f, m))
    if res.patches is not None:
        write_mouth_video(res.patches, job.video_path.parent / "bouche.mp4")
    job.result = res.to_dict()
    _finish(job)


def _gpu_error(exc: Exception) -> str:
    """Traduit les refus de ZeroGPU, dont les messages d'origine sont en anglais et en HTML."""
    kind = type(exc).__name__
    if "Quota" in kind or "Credits" in kind or "quota" in str(exc).lower():
        return (
            "Votre temps de calcul gratuit du jour est épuisé. Connectez-vous à un compte Hugging Face gratuit "
            "pour en avoir davantage, ou réessayez demain."
        )
    if "QueueTimeout" in kind or "No GPU" in str(exc):
        return "Aucun processeur graphique n'est disponible pour le moment. Réessayez dans quelques minutes."
    return "La lecture sur le processeur graphique a échoué. Réessayez dans quelques minutes."


def lire_sur_gpu(job_id: str, reader_fn) -> str:
    """Étape de lecture, lancée par la requête du visiteur pour utiliser son propre quota GPU.

    reader_fn(langue, faisceau, passages) produit un (texte, score) par passage lisible.
    """
    job = JOBS.get(job_id)
    if job is None:
        return "introuvable"
    with LOCK:  # une seule lecture, même si la page est ouverte deux fois
        if job.status != "a_lire" or job.prep is None:
            return job.status
        job.status = "en_cours"
        prep, job.prep = job.prep, None
    try:
        beam = beam_for(job.quality, job.language)
        passages = prep.passages()
        kept = [k for k, p in enumerate(passages) if p is not None]
        readings: list[tuple[str, float | None]] = [("", None)] * len(passages)
        t0 = time.perf_counter()
        done = 0
        if kept:
            # Parcourir le générateur jusqu'au bout : c'est sa fin qui libère le GPU
            for reading in reader_fn(job.language, beam, [passages[k] for k in kept]):
                readings[kept[done]] = reading
                done += 1
                _set_progress(job, "lecture", done / len(kept), f"Lecture des lèvres : passage {done} sur {len(kept)}")
        if done != len(kept):
            raise RuntimeError(f"lecture interrompue : {done} passages sur {len(kept)}")
        reader = LipReader.get(job.language, beam_for("rapide", job.language))
        job.result = reader.assemble(prep, readings, time.perf_counter() - t0, beam).to_dict()
    except Exception as exc:
        traceback.print_exc()
        job.error, job.finished, job.status = _gpu_error(exc), time.time(), "erreur"
        return job.status
    QUEUE.put(job.id)  # taux de réussite par Whisper : processeur, hors du temps GPU
    return "lu"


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
        # « a_lire » : page fermée avant la lecture, l'analyse ne finira jamais
        perimes = [
            j for j in JOBS.values()
            if (j.finished is not None and j.finished < limite)
            or (j.status == "a_lire" and j.ready is not None and j.ready < limite)
        ]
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

if GPU_PARTAGE:
    from gradio import Server as FastAPIServer  # FastAPI + file d'attente Gradio, exigée par ZeroGPU
else:
    FastAPIServer = FastAPI
app = FastAPIServer(title="Lecture labiale", docs_url="/api/docs", redoc_url=None)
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
        "gpu_partage": GPU_PARTAGE,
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


if GPU_PARTAGE:
    # Pas de montage sur « / » : il masquerait les adresses internes de Gradio
    @app.get("/", include_in_schema=False)
    def accueil():
        return FileResponse(APP_DIR / "static" / "index.html")

    def _servir(chemin: Path):
        return lambda: FileResponse(chemin)

    for _f in (APP_DIR / "static").iterdir():
        if _f.is_dir():
            app.mount(f"/{_f.name}", StaticFiles(directory=_f), name=_f.name)
        elif _f.name != "index.html":
            app.get(f"/{_f.name}", include_in_schema=False)(_servir(_f))
else:
    app.mount("/", StaticFiles(directory=APP_DIR / "static", html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("LECTURE_LABIALE_HOST", "127.0.0.1")
    port = int(os.environ.get("LECTURE_LABIALE_PORT", "8000"))
    print(f"\n  Lecture labiale prête : http://{host}:{port}\n")
    uvicorn.run(app, host=host, port=port, log_level="warning")

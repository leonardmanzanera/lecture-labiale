"""Protections de la version en ligne : code d'accès, file limitée, suppression automatique."""

import importlib
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))


def charger(monkeypatch, tmp_path, **env):
    monkeypatch.setenv("LECTURE_LABIALE_DATA", str(tmp_path))
    for nom in ("CODE", "EN_LIGNE", "RETENTION_MIN", "FILE_MAX"):
        monkeypatch.delenv(f"LECTURE_LABIALE_{nom}", raising=False)
    for nom, valeur in env.items():
        monkeypatch.setenv(f"LECTURE_LABIALE_{nom}", valeur)
    for module in ("acces", "server"):
        sys.modules.pop(module, None)
    return importlib.import_module("server")


def test_local_sans_code(monkeypatch, tmp_path):
    client = TestClient(charger(monkeypatch, tmp_path).app)
    assert client.get("/").status_code == 200
    assert client.get("/api/etat").json()["en_ligne"] is False


def test_code_exige(monkeypatch, tmp_path):
    client = TestClient(charger(monkeypatch, tmp_path, CODE="été-2026", EN_LIGNE="1").app)
    for url in ("/", "/app.js"):
        assert client.get(url, follow_redirects=False).headers["location"] == "/connexion"
    assert client.get("/api/etat").status_code == 401
    assert client.post("/api/analyses", files={"video": ("a.mp4", b"x")}).status_code == 401
    client.cookies.set("lecture_labiale_acces", "faux")
    assert client.get("/api/etat").status_code == 401
    client.cookies.clear()
    assert client.post("/connexion", data={"code": "faux"}).status_code == 401
    assert client.post("/connexion", data={"code": "été-2026"}).status_code == 200
    assert client.get("/api/etat").json()["en_ligne"] is True


def test_cookie_securise_en_https(monkeypatch, tmp_path):
    client = TestClient(charger(monkeypatch, tmp_path, CODE="abc").app)
    r = client.post("/connexion", data={"code": "abc"}, headers={"x-forwarded-proto": "https"}, follow_redirects=False)
    assert "secure" in r.headers["set-cookie"].lower() and "httponly" in r.headers["set-cookie"].lower()


def test_essais_limites(monkeypatch, tmp_path):
    client = TestClient(charger(monkeypatch, tmp_path, CODE="abc").app)
    for _ in range(20):
        client.post("/connexion", data={"code": "faux"})
    assert client.post("/connexion", data={"code": "abc"}).status_code == 429


def test_file_pleine(monkeypatch, tmp_path):
    s = charger(monkeypatch, tmp_path, FILE_MAX="1")
    s.WAITING.append("x")
    monkeypatch.setattr(s, "language_available", lambda _c: True)
    assert TestClient(s.app).post("/api/analyses", files={"video": ("a.mp4", b"x")}).status_code == 429


@pytest.mark.parametrize("age_min,efface", [(61, True), (59, False), (None, False)])
def test_purge(monkeypatch, tmp_path, age_min, efface):
    s = charger(monkeypatch, tmp_path, RETENTION_MIN="60")
    dossier = tmp_path / "abc"
    dossier.mkdir()
    (dossier / "source.mp4").write_bytes(b"x")
    job = s.Job("abc", "a.mp4", dossier / "source.mp4", "en", "rapide", None, False, False, 1.0)
    job.finished = None if age_min is None else time.time() - age_min * 60
    s.JOBS["abc"] = job
    s.purger()
    assert dossier.exists() is not efface
    assert ("abc" in s.JOBS) is not efface


# ---------------------------------------------------------------- GPU partagé (Hugging Face gratuit)

def test_cookie_dans_un_cadre(monkeypatch, tmp_path):
    monkeypatch.setenv("LECTURE_LABIALE_CADRE", "1")
    client = TestClient(charger(monkeypatch, tmp_path, CODE="abc").app)
    r = client.post("/connexion", data={"code": "abc"}, headers={"x-forwarded-proto": "https"}, follow_redirects=False)
    cookie = r.headers["set-cookie"].lower()
    assert "samesite=none" in cookie and "secure" in cookie and "partitioned" in cookie


class LecteurFactice:
    @staticmethod
    def assemble(prep, readings, _seconds, _beam):
        class R:
            @staticmethod
            def to_dict():
                return {"text": " ".join(t for t, _ in readings if t)}
        return R


def travail(s, tmp_path):
    import numpy as np

    detected = np.ones(300, dtype=bool)
    detected[100:200] = False  # visage absent au milieu
    job = s.Job("abc", "a.mp4", tmp_path / "abc" / "source.mp4", "en", "rapide", None, False, False, 12.0)
    job.prep = s.Preparation(np.zeros((300, 96, 96), np.uint8), detected, {}, [(0, 100), (100, 200), (200, 300)], 1.0)
    job.status, job.ready = "a_lire", time.time()
    s.JOBS["abc"] = job
    return job


def test_lecture_gpu(monkeypatch, tmp_path):
    s = charger(monkeypatch, tmp_path)
    monkeypatch.setattr(s.LipReader, "get", lambda *_: LecteurFactice)
    job = travail(s, tmp_path)
    assert s.lire_sur_gpu("abc", lambda _l, _b, ps: ((f"p{len(p)}", -1.0) for p in ps)) == "lu"
    assert job.result["text"] == "p100 p100" and job.prep is None  # passage sans visage ignoré
    s.QUEUE.join()
    assert job.status == "termine"
    assert s.lire_sur_gpu("abc", None) == "termine"  # deuxième demande sans effet
    assert s.lire_sur_gpu("inconnu", None) == "introuvable"


def test_quota_gpu_epuise(monkeypatch, tmp_path):
    s = charger(monkeypatch, tmp_path)
    job = travail(s, tmp_path)

    class ZeroGPUQuotaExceeded(Exception):
        pass

    def refus(*_):
        raise ZeroGPUQuotaExceeded("<a>quota</a>")

    s.lire_sur_gpu("abc", refus)
    assert job.status == "erreur" and "épuisé" in job.error


def test_purge_page_fermee(monkeypatch, tmp_path):
    s = charger(monkeypatch, tmp_path, RETENTION_MIN="60")
    job = travail(s, tmp_path)
    s.purger()
    assert "abc" in s.JOBS
    job.ready -= 3700
    s.purger()
    assert "abc" not in s.JOBS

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

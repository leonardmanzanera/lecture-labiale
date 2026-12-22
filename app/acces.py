"""Protections de la version en ligne : code d'accès partagé et limite d'essais.

Inactif tant que LECTURE_LABIALE_CODE n'est pas défini : la version locale reste sans mot de passe.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import threading
import time
from html import escape
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

CODE = os.environ.get("LECTURE_LABIALE_CODE", "").strip()
COOKIE = "lecture_labiale_acces"
# Sur huggingface.co l'app s'affiche dans un cadre : le cookie doit y être autorisé, isolé par site.
DANS_UN_CADRE = os.environ.get("LECTURE_LABIALE_CADRE", "") == "1"
DUREE_COOKIE_S = 30 * 24 * 3600
# Limite globale et non par adresse : derrière un hébergeur, l'adresse du visiteur peut être falsifiée.
MAX_ECHECS = 20
FENETRE_S = 600

_echecs: list[float] = []
_verrou = threading.Lock()


def _jeton() -> str:
    """Valeur du cookie : dérivée du code, donc changer le code déconnecte tout le monde."""
    return hmac.new(CODE.encode(), b"lecture-labiale-acces-v1", hashlib.sha256).hexdigest()


def _trop_d_echecs() -> bool:
    limite = time.time() - FENETRE_S
    with _verrou:
        _echecs[:] = [t for t in _echecs if t > limite]
        return len(_echecs) >= MAX_ECHECS


def _page(message: str = "", status: int = 200) -> HTMLResponse:
    erreur = f'<p class="err" role="alert">{escape(message)}</p>' if message else ""
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Lecture labiale : accès</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:16px;background:#fafafa;color:#171717;font-family:Inter,system-ui,-apple-system,"Segoe UI",sans-serif}}
form{{width:100%;max-width:380px;background:#fff;padding:32px;border-radius:12px;box-shadow:0 0 0 1px #00000014,0 8px 16px -4px #0000000a}}
h1{{font-size:24px;font-weight:600;letter-spacing:-.96px;margin:0 0 8px}}
p{{color:#4d4d4d;font-size:14px;line-height:20px;margin:0 0 20px}}
label{{display:block;font-size:14px;font-weight:500;margin-bottom:8px}}
input,button{{width:100%;height:40px;border-radius:6px;font:inherit;font-size:16px}}
input{{border:1px solid #a1a1a1;padding:0 12px}}
button{{margin-top:16px;border:0;background:#171717;color:#fff;font-size:14px;font-weight:500;cursor:pointer}}
.err{{color:#c50000;margin:12px 0 0}}
</style></head><body>
<form method="post" action="/connexion">
<h1>Lecture labiale.</h1><p>Cette démonstration est réservée aux personnes qui ont le code d’accès.</p>
<label for="code">Code d’accès</label>
<input id="code" name="code" type="password" autocomplete="current-password" required autofocus>
{erreur}<button type="submit">Entrer</button></form></body></html>""",
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def proteger(app: FastAPI) -> None:
    if not CODE:
        return

    @app.get("/connexion", include_in_schema=False)
    def formulaire() -> HTMLResponse:
        return _page()

    @app.post("/connexion", include_in_schema=False)
    async def connexion(request: Request):
        if _trop_d_echecs():
            return _page("Trop d’essais. Réessayez dans quelques minutes.", 429)
        corps = b""
        async for morceau in request.stream():
            corps += morceau
            if len(corps) > 4096:
                return _page("Code incorrect.", 401)
        saisi = parse_qs(corps.decode("utf-8", "ignore")).get("code", [""])[0].strip()
        if not hmac.compare_digest(saisi.encode(), CODE.encode()):
            with _verrou:
                _echecs.append(time.time())
            return _page("Code incorrect.", 401)
        https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        reponse = RedirectResponse("/", status_code=303)
        cadre = DANS_UN_CADRE and https
        reponse.set_cookie(
            COOKIE, _jeton(), max_age=DUREE_COOKIE_S, httponly=True, secure=https, samesite="none" if cadre else "lax"
        )
        if cadre:
            reponse.headers["set-cookie"] += "; Partitioned"
        return reponse

    @app.middleware("http")
    async def verifier(request: Request, suite):
        chemin = request.url.path
        jeton = request.cookies.get(COOKIE, "")
        # startup-events : Gradio s'appelle lui-même au démarrage, sans cookie ; cette adresse ne révèle rien.
        if chemin in ("/connexion", "/gradio_api/startup-events") or hmac.compare_digest(jeton.encode(), _jeton().encode()):
            return await suite(request)
        if chemin.startswith(("/api/", "/gradio_api/")):
            return JSONResponse({"erreur": "Accès expiré : rechargez la page et saisissez le code."}, status_code=401)
        return RedirectResponse("/connexion", status_code=303)

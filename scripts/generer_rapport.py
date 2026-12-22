"""Génère livrables/rapport-tests.html : un seul fichier, polices et captures embarquées, partageable tel quel.

Usage : python scripts/generer_rapport.py
"""

from __future__ import annotations

import base64
import io
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "app" / "static" / "fonts"
CAPT = ROOT / "livrables" / "captures"
OUT = ROOT / "livrables" / "rapport-tests.html"


def b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode()


def jpeg(path: Path, width: int = 1400, crop_h: int | None = None) -> str:
    im = Image.open(path).convert("RGB")
    if crop_h:
        im = im.crop((0, 0, im.width, min(im.height, crop_h)))
    ratio = width / im.width
    im = im.resize((width, int(im.height * ratio)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80, optimize=True, progressive=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


JEUX = [
    ("Anglais, discours face caméra", "3 vidéos (20 s, 52 s, 91 s), 375 mots", 0.80, 0.30),
    ("Anglais, extraits YouTube variés", "15 extraits de 5 s, 221 mots", 0.68, 0.45),
    ("Français, extraits YouTube variés", "12 extraits de 5 s, 186 mots", 0.32, 0.85),
]


def pct(x: float) -> str:
    return f"{round(x * 100)}\u00a0%"


def main() -> None:
    rows = "\n".join(
        f"""<tr><td><strong>{t}</strong><br><span class="mute">{d}</span></td>
        <td class="num">{pct(a)}<div class="meter"><i style="width:{a * 100:.0f}%"></i></div></td>
        <td class="num">{pct(w)}</td></tr>"""
        for t, d, a, w in JEUX
    )
    html = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light only">
<title>Lecture labiale : résultats des tests</title>
<style>
@font-face {{ font-family: "Inter"; src: url(data:font/woff2;base64,{b64(FONTS / "inter-latin-wght-normal.woff2")}) format("woff2"); font-weight: 100 900; }}
@font-face {{ font-family: "JetBrains Mono"; src: url(data:font/woff2;base64,{b64(FONTS / "jetbrains-mono-latin-400-normal.woff2")}) format("woff2"); }}
:root {{ color-scheme: light; --ink:#171717; --body:#4d4d4d; --mute:#888; --hair:#ebebeb; --soft:#fafafa; --soft2:#f5f5f5; --warn:#f5a623; --warn-soft:#ffefcf; --warn-deep:#ab570a; --err:#ee0000; --err-soft:#f7d4d6; --err-deep:#c50000; }}
* {{ box-sizing: border-box; }}
body {{ margin:0; background:var(--soft); color:var(--ink); font:400 16px/26px Inter, system-ui, sans-serif; -webkit-font-smoothing:antialiased; }}
main {{ max-width: 960px; margin: 0 auto; padding: 64px 24px 96px; }}
.eyebrow {{ font:400 12px/16px "JetBrains Mono", ui-monospace, monospace; text-transform:uppercase; letter-spacing:.04em; color:var(--body); margin:0 0 8px; }}
h1 {{ font-size:44px; line-height:48px; letter-spacing:-2.2px; font-weight:600; margin:0; }}
h2 {{ font-size:24px; line-height:32px; letter-spacing:-0.96px; font-weight:600; margin:0 0 12px; }}
.lead {{ font-size:18px; line-height:28px; color:var(--body); margin:16px 0 0; max-width:720px; }}
section {{ margin-top:48px; }}
.card {{ background:#fff; border-radius:12px; padding:32px; box-shadow:0 0 0 1px #00000014, 0 2px 2px #0000000a, 0 8px 16px -4px #0000000a; }}
.key {{ background:var(--ink); color:#fff; border-radius:12px; padding:32px; margin-top:32px; }}
.key p {{ margin:0; font-size:20px; line-height:30px; letter-spacing:-0.4px; }}
.key .mono {{ color:#a1a1a1; }}
ul.points {{ margin:0; padding-left:20px; display:flex; flex-direction:column; gap:8px; color:var(--body); }}
ul.points strong {{ color:var(--ink); font-weight:500; }}
table {{ width:100%; border-collapse:collapse; font-size:15px; line-height:22px; }}
th {{ text-align:left; font:400 12px/16px "JetBrains Mono", monospace; text-transform:uppercase; color:var(--body); padding:8px 12px; background:var(--soft); border-bottom:1px solid var(--hair); }}
td {{ padding:14px 12px; border-bottom:1px solid var(--hair); vertical-align:top; }}
td.num {{ font-size:22px; line-height:28px; font-weight:600; letter-spacing:-0.6px; white-space:nowrap; width:150px; }}
.meter {{ height:4px; background:var(--soft2); border-radius:9px; margin-top:8px; overflow:hidden; }}
.meter i {{ display:block; height:100%; background:var(--ink); }}
.mute {{ color:var(--mute); font-size:13px; }}
.mono {{ font-family:"JetBrains Mono", monospace; font-size:12px; }}
.cmp {{ display:grid; grid-template-columns: 1fr 1fr; gap:16px; margin-top:16px; }}
.cmp div {{ padding:16px; border-radius:8px; background:var(--soft); box-shadow: inset 0 0 0 1px var(--hair); font-size:15px; line-height:23px; }}
.cmp .lbl {{ display:block; font:400 12px/16px "JetBrains Mono", monospace; color:var(--body); text-transform:uppercase; margin-bottom:6px; }}
.sub {{ background:var(--warn-soft); color:var(--warn-deep); border-radius:3px; padding:1px 3px; }}
figure {{ margin:24px 0 0; }}
figure img {{ width:100%; display:block; border-radius:8px; box-shadow:0 0 0 1px #00000014, 0 8px 16px -4px #0000000a; }}
figcaption {{ font-size:13px; color:var(--body); margin-top:8px; }}
.grid2 {{ display:grid; grid-template-columns:1fr 1fr; gap:24px; }}
footer {{ margin-top:64px; font-size:13px; color:var(--mute); line-height:20px; }}
@media (max-width: 700px) {{
  main {{ padding:40px 16px 64px; }} h1 {{ font-size:32px; line-height:38px; letter-spacing:-1.3px; }}
  .card, .key {{ padding:20px; }} .cmp, .grid2 {{ grid-template-columns:1fr; }} td.num {{ width:auto; font-size:18px; }}
}}
</style>
</head>
<body>
<main>
  <p class="eyebrow">Lecture labiale · rapport de tests · décembre 2026</p>
  <h1>Lire les lèvres d’une vidéo muette : fiable en anglais, fragile en français.</h1>
  <p class="lead">Une application locale lit les lèvres d’une vidéo sans le son, avec des modèles de recherche publics. Nous avons mesuré son taux de réussite sur 30 vidéos réelles, en comparant le texte lu à ce qui a vraiment été dit.</p>

  <div class="key">
    <p class="mono">Message clé</p>
    <p>En anglais, sur une personne filmée de face, 8 mots sur 10 sont retrouvés : le texte est exploitable après relecture. En français, 3 mots sur 10 seulement : de quoi faire une démonstration, pas une transcription.</p>
  </div>

  <section class="card">
    <h2>Taux de réussite mesurés.</h2>
    <table>
      <thead><tr><th>Jeu de test</th><th>Mots retrouvés</th><th>Erreur de mots</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>
    <p class="mute" style="margin-top:12px">Image seule, son ignoré ; référence = transcription de l’audio par Whisper « small » ; mode rapide ; processeur 4 cœurs sans GPU. Erreur de mots (WER) = (mots remplacés + oubliés + ajoutés) ÷ mots prononcés. Échantillons modestes : ce sont des ordres de grandeur.</p>
  </section>

  <section>
    <h2>Ce que cela donne concrètement.</h2>
    <div class="cmp">
      <div><span class="lbl">Dit (anglais)</span>Since 2009, there have been more than 30 infant deaths involving the Rock and Play after infants rolled over.</div>
      <div><span class="lbl">Lu sur les lèvres</span>Since two thousand and nine there have been more than thirty infant deaths involving the Rock and Play after infants rolled over.</div>
      <div><span class="lbl">Dit (anglais)</span>Contact Fisher-Price for a refund or a voucher.</div>
      <div><span class="lbl">Lu sur les lèvres</span>Contact <span class="sub">official press</span> for a refund or a voucher.</div>
      <div><span class="lbl">Dit (français)</span>… puis de rincer une première fois pour les évacuer.</div>
      <div><span class="lbl">Lu sur les lèvres</span>… <span class="sub">puissent rester</span> une première fois pour les évacuer.</div>
    </div>
    <p class="mute" style="margin-top:12px">Extraits de vidéos publiques utilisées pour la recherche (jeux HDTF et TalkVid-Bench).</p>
  </section>

  <section class="card">
    <h2>Enseignements.</h2>
    <ul class="points">
      <li><strong>Les phrases courantes passent, les noms propres non.</strong> Marques, noms de personnes, adresses web : le modèle de langue les remplace par des mots plausibles (« Fisher-Price » devient « official press »).</li>
      <li><strong>La vidéo compte autant que le modèle.</strong> Sur les extraits anglais, le taux va de 5 % à 94 % selon le cadrage, la lumière et le débit.</li>
      <li><strong>Le français souffre d’un manque de données.</strong> Le modèle public a été entraîné sur un corpus bien plus petit que l’anglais ; un second modèle testé (AV-HuBERT MuAViC) fait moins bien encore (19 %).</li>
      <li><strong>Le modèle peut inventer.</strong> Quand la personne se tait, il complète parfois par une fin de phrase plausible ; un indicateur de fiabilité par passage aide à repérer ces cas.</li>
      <li><strong>Le coût reste raisonnable.</strong> Sur un processeur 4 cœurs sans GPU : environ 1 minute de calcul par minute de vidéo en anglais, 3 minutes en français. Tout reste en local.</li>
    </ul>
  </section>

  <section>
    <h2>L’application.</h2>
    <figure><img src="{jpeg(CAPT / 'resultat-anglais.png', 1400, 2600)}" alt="Écran de résultat : vidéo, transcription par passage et taux de réussite"><figcaption>Vidéo muette de 52 s en anglais : transcription horodatée, vue de la bouche recadrée, 82 % des mots retrouvés face au texte de référence collé.</figcaption></figure>
    <div class="grid2">
      <figure><img src="{jpeg(CAPT / 'accueil.png', 900)}" alt="Écran d’accueil : dépôt de la vidéo et options"><figcaption>Dépôt d’une vidéo, choix de la langue, de la qualité et de la référence.</figcaption></figure>
      <figure><img src="{jpeg(CAPT / 'resultat-francais.png', 900, 2700)}" alt="Résultat en français, visages floutés"><figcaption>Montage français de 60 s (visages floutés) : 28 % des mots retrouvés.</figcaption></figure>
    </div>
  </section>

  <section class="card">
    <h2>Pour aller plus loin.</h2>
    <ul class="points">
      <li><strong>Usage :</strong> les poids des modèles sont publiés pour la recherche et un usage non commercial ; toute utilisation en mission ou dans un produit demande une vérification juridique.</li>
      <li><strong>Éthique :</strong> lire les lèvres de personnes filmées à leur insu pose un problème de vie privée ; réserver l’outil à des vidéos dont on maîtrise les droits.</li>
      <li><strong>Pistes d’amélioration :</strong> relecture du texte par un grand modèle de langue (au risque d’inventer davantage), meilleure détection des silences, recherche d’un modèle français entraîné sur plus de données.</li>
    </ul>
  </section>

  <footer>Modèles : Auto-AVSR et VSR multilingue (P. Ma, S. Petridis, M. Pantic, Imperial College London). Vidéos de test : HDTF et TalkVid-Bench (Hugging Face), non redistribuées. Référence automatique : Whisper « small ».</footer>
</main>
</body>
</html>
"""
    OUT.write_text(html, encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)} : {OUT.stat().st_size / 1024:.0f} Ko")


if __name__ == "__main__":
    main()

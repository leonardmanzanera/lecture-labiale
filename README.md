# Lecture labiale

> Application locale qui retrouve les paroles d'une vidéo muette en lisant les lèvres, et qui mesure son propre taux de réussite. Anglais et français.

## Objectif

- Demande initiale (résumée) : une application qui prend en entrée une vidéo MP4 sans son (30 s à 1 min 30), retrouve les paroles à partir des lèvres avec des modèles publics de Hugging Face, interface intuitive et finie, et permet de voir le taux de réussite ; langues anglais et français.
- Livrable : application web locale (serveur Python + page web), script de banc d'essai, mesures réelles.

## En bref

| | Anglais | Français |
|---|---|---|
| Modèle | Auto-AVSR, LRS3 (P. Ma et al.) | VSR multilingue, CMU-MOSEAS (P. Ma et al.) |
| Erreur publiée par les auteurs | 19,1 % | 58,6 % |
| **Mots retrouvés, mesurés ici** (discours face caméra) | **80 %** | non mesuré sur ce type de vidéo |
| **Mots retrouvés, mesurés ici** (extraits YouTube de 5 s) | **68 %** | **32 %** |
| Temps de calcul, mode rapide, processeur 4 cœurs | environ 1 × la durée de la vidéo | environ 3 × la durée |

Message clé : en anglais, sur une personne filmée de face, le texte est exploitable (8 mots sur 10). En français, le modèle public disponible ne restitue que des fragments : utile pour une démonstration, pas pour une transcription.

## Lancer le projet

Prérequis : Python 3.10, 3.11 ou 3.12 (pas 3.13 : MediaPipe 0.10.21 n'existe pas pour 3.13), FFmpeg, 4 Go de RAM libre, 2 Go de disque.

```bash
# 1. FFmpeg (une fois) : Windows « winget install ffmpeg », macOS « brew install ffmpeg », Linux « apt install ffmpeg »
# 2. Environnement Python
python -m venv .venv
source .venv/bin/activate          # Windows : .venv\Scripts\activate
pip install -r requirements.txt
# 3. Modèles (1,6 Go, depuis le Google Drive des auteurs)
python scripts/telecharger_modeles.py
# 4. Application
python app/server.py               # puis ouvrir http://127.0.0.1:8000
```

Au premier calcul de taux de réussite depuis l'audio, Whisper « small » (environ 470 Mo) se télécharge depuis Hugging Face.

Variables utiles : `LECTURE_LABIALE_PORT` (8000), `LECTURE_LABIALE_DEVICE` (`cpu` ou `cuda:0`, détecté sinon), `LECTURE_LABIALE_WHISPER` (`small`), `LECTURE_LABIALE_MODELS` (dossier des modèles).

### Mettre en ligne

- **Tout de suite, depuis son ordinateur** : `scripts/mettre_en_ligne.sh` ouvre une adresse publique temporaire (tunnel Cloudflare), protégée par un code.
- **Hugging Face Spaces gratuit (ZeroGPU)** : voir [deploiement/MODE_EMPLOI.md](deploiement/MODE_EMPLOI.md).

Dans les deux cas : code d'accès obligatoire, vidéos effacées 60 minutes après l'analyse, 2 minutes maximum par vidéo.

### Mesurer le taux de réussite sur ses propres vidéos

```bash
python scripts/banc_essai.py chemin/vers/dossier --langue fr --sortie rapport.json
```

Pour chaque vidéo : référence = Whisper sur l'audio (ou un fichier `nom_video.txt` posé à côté, prioritaire), lecture labiale sur l'image seule, puis comparaison.

### Tests

```bash
python -m pytest tests -q
```

## Fonctionnement

1. **Décodage** de la vidéo à 25 images/s avec FFmpeg, en flux (une vidéo de 5 min ne sature pas la mémoire). Le son est ignoré.
2. **Repérage du visage** image par image (MediaPipe) : yeux, nez, centre de la bouche ; le plus grand visage est retenu.
3. **Recadrage des lèvres** : alignement sur un visage moyen, carré de 96 × 96 pixels en niveaux de gris centré sur la bouche. L'interface montre ce carré (« Ce que voit le modèle »).
4. **Découpage en passages** de 3 à 9 s aux moments où les lèvres bougent le moins. Les modèles sont entraînés sur des phrases courtes : lire 90 s d'un bloc dégrade le résultat et coûte cher en mémoire.
5. **Lecture** de chaque passage : encodeur Conformer, décodage en faisceau avec modèle de langue. Un score de fiabilité par passage vient du décodeur.
6. **Taux de réussite** (optionnel) : comparaison mot à mot avec une référence (texte collé, ou transcription de l'audio par Whisper), après normalisation (minuscules, ponctuation, nombres en lettres, apostrophes).

### Choix de modèles

| Modèle testé | Source | Résultat sur les 12 extraits français | Décision |
|---|---|---|---|
| VSR multilingue CMU-MOSEAS (fr) | Google Drive des auteurs | 32 % de mots retrouvés | **retenu** |
| AV-HuBERT MuAViC (fr), en image seule | Hugging Face `nguyenvulebinh/AV-HuBERT-MuAViC-fr` | 19 % de mots retrouvés, répétitions en boucle | écarté |
| Auto-AVSR LRS3 (en) | Google Drive des auteurs (miroir Hugging Face `Amanvir/LRS3_V_WER19.1`) | 80 % sur discours | **retenu** |

Qualité « rapide » (faisceau de 8) contre « approfondie » (faisceau de 40) sur un discours anglais de 90 s : texte quasi identique, calcul de 51 s contre 3 min 13. Le mode rapide est donc le mode par défaut.

## Taux de réussite mesurés

Protocole : vidéos avec son ; le son est retiré pour la lecture labiale et transcrit par Whisper « small » pour servir de référence ; mode rapide ; processeur 4 cœurs, sans GPU. Le taux « mots retrouvés » = mots corrects ÷ mots de la référence ; le WER = (remplacés + oubliés + ajoutés) ÷ mots de la référence.

| Jeu de test | Vidéos | Durée totale | Mots de référence | Mots retrouvés | WER |
|---|---|---|---|---|---|
| Anglais, discours face caméra (HDTF) | 3 (20 s, 52 s, 91 s) | 2 min 43 | 375 | 80 % | 30 % |
| Anglais, extraits YouTube (TalkVid-Bench) | 15 × 5 s | 1 min 15 | 221 | 68 % | 45 % |
| Français, extraits YouTube (TalkVid-Bench) | 12 × 5 s | 1 min | 186 | 32 % | 85 % |

Lecture des résultats :
- Les erreurs anglaises portent surtout sur les noms propres (« Ann Marie Buerkle » lu « Edinburgh »), les marques et les adresses web ; les phrases courantes passent bien.
- Variabilité forte d'une vidéo à l'autre : de 5 % à 94 % de mots retrouvés sur les extraits anglais. Cadrage, lumière et débit comptent autant que le modèle.
- Le modèle invente parfois une fin de phrase plausible quand la personne s'arrête de parler (« thank you very much for your time ») : le score de fiabilité signale ces passages.
- Limites de la mesure : référence Whisper imparfaite (quelques erreurs sur les noms propres), petits échantillons (186 à 375 mots par jeu), vidéos publiques de recherche. Ce sont des ordres de grandeur, pas une certification.

Sources des vidéos de test (non versionnées, usage recherche) : `mortal9826/HDTF_videos` et `FreedomIntelligence/TalkVid` (TalkVid-Bench, licence CC BY-NC 4.0) sur Hugging Face.

## Structure

- `app/server.py` : serveur web (FastAPI), file d'attente, exports SRT et texte, API sous `/api`.
- `app/engine/lipreader.py` : chaîne vidéo → texte (détection, recadrage, découpage, lecture).
- `app/engine/evaluation.py` : normalisation des textes, taux d'erreur, alignement mot à mot, référence Whisper.
- `app/engine/espnet`, `app/engine/pipelines` : code d'inférence d'origine (Imperial College London, Apache 2.0, via le projet Chaplin sous licence MIT), adapté pour Python 3.12.
- `app/static/` : interface (HTML, CSS, JS sans dépendance, polices Inter et JetBrains Mono embarquées).
- `scripts/telecharger_modeles.py`, `scripts/banc_essai.py` : téléchargement des modèles, mesure du taux de réussite.
- `app/acces.py` : code d'accès de la version en ligne (inactif en local).
- `app_space.py`, `deploiement/`, `scripts/deployer_space.sh` : version Hugging Face, lecture sur GPU partagé.
- `scripts/mettre_en_ligne.sh` : mise en ligne temporaire depuis son ordinateur.
- `tests/` : tests unitaires (normalisation, calcul d'erreur, découpage, protections en ligne, GPU partagé).
- `DESIGN.md` : style appliqué à l'interface (inspiration vercel, voir plus bas).
- `models/` (ignoré par Git) : poids téléchargés. `out/` (ignoré) : analyses et vidéos de test.
- `livrables/` : `lecture-labiale-sources.zip` (sources sans les modèles), `rapport-tests.html` (rapport autonome, à partager tel quel), `captures/` (visages des vidéos françaises floutés).
- `scripts/generer_rapport.py` : régénère le rapport de tests.

## Licences et usage

- Poids des modèles de lecture labiale : distribués par leurs auteurs **pour un usage non commercial et de recherche**. Une utilisation en mission client ou dans un produit demande une vérification juridique ou un autre modèle.
- Code d'inférence : Apache 2.0 (Imperial College London) et MIT (Chaplin). Polices : SIL OFL.
- Sujet sensible : la lecture labiale peut servir à surveiller des personnes à leur insu. À réserver à des vidéos dont on a le droit d'exploiter le contenu.

## Style de l'interface (DESIGN.md, contrôle de conformité)

| Règle du fichier | Respectée | Où |
|---|---|---|
| Bouton principal = `primary` #171717 | oui | « Lancer la lecture labiale », « Nouvelle analyse », « Calculer » |
| Une seule forme de bouton par écran | oui, rayon 6 px partout | règle « ne pas mélanger pilule 100 px et 6 px » |
| Ombres empilées légères + filet, pas d'ombre lourde | oui | cartes (niveaux 2 et 4), fenêtre (niveau 5) |
| Titres en casse de phrase, graisse 600 max, interlettrage négatif, point final | oui | titres des trois écrans |
| Police à chasse fixe réservée aux libellés techniques | oui | sur-titres, horodatages, badges |
| Pas de sixième couleur d'accent | oui | encre, gris, orange (à vérifier / remplacé), rouge (douteux / oublié), bleu (liens) |

Adaptations : Inter à la place de Geist (préférence utilisateur) et JetBrains Mono à la place de Geist Mono (substitut conseillé par le fichier) ; boutons à 6 px et non en pilule (application, pas vitrine) ; dégradé décoratif non utilisé (outil de travail) ; fond clair forcé.

## État

- **Fait** : moteur anglais et français ; interface complète (dépôt, progression avec étapes et temps restant, lecteur synchronisé avec sous-titres, vue de la bouche, transcription par passage avec fiabilité, taux de réussite avec alignement mot à mot, exports SRT et TXT, historique local) ; banc d'essai ; 10 tests unitaires ; mesures sur 30 vidéos réelles ; vérification visuelle en 1440 px et 360 px ; cas d'erreur (pas de visage, fichier invalide).
- **Reste à faire** : modèle français plus performant (aucun modèle public meilleur trouvé à ce jour) ; correction du texte par un modèle de langue (au prix d'un risque d'invention) ; découpage plus fin des silences pour éviter les fins de phrase inventées ; prise en charge de plusieurs visages.
- **Testé aussi** : macOS (Apple M1, Python 3.11) et vidéos d'iPhone en portrait ; installation neuve depuis `requirements.txt` sous Python 3.12 (Linux) et lecture complète d'une vidéo.
- **Non testé** : installation sous Windows ; exécution sur GPU, dont le GPU partagé de Hugging Face ; vidéos de plus de 2 min ; navigateurs Safari et Firefox (testé sous Chromium).

## Journal des sessions

| Date | Ce qui a été fait |
|---|---|
| 2026-12-21 | Création : choix et test des modèles (3 candidats), moteur, interface, banc d'essai, mesures anglais et français |
| 2026-12-22 | Version en ligne : code d'accès, effacement automatique, limites ; mise en ligne temporaire par tunnel ; version Hugging Face gratuite (ZeroGPU), testée en local sur processeur |

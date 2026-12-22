"""Tests du calcul de taux de réussite et du découpage en passages.

Lancement : python -m pytest tests -q   (depuis le dossier du projet)
"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

from engine.evaluation import evaluate, normalise  # noqa: E402
from engine.lipreader import restore_french_elisions, split_points  # noqa: E402


def test_nombres_anglais_en_lettres():
    assert normalise("Since 2009, 30 deaths and 4.7 million", "en") == (
        "since two thousand and nine thirty deaths and four point seven million"
    )


def test_numero_de_telephone_chiffre_par_chiffre():
    assert normalise("call 866-812-6518", "en") == "call eight six six eight one two six five one eight"


def test_francais_apostrophes_et_nombres():
    assert normalise("C'est l'enfant : 12 % de 1 000 €", "fr") == "cest lenfant douze pour cent de mille"


def test_formes_orales_anglaises():
    assert normalise("I'm gonna go, okay?", "en") == "i'm going to go ok"


def test_evaluation_identique():
    ev = evaluate("Hello world", "HELLO WORLD", "en")
    assert ev["wer"] == 0 and ev["word_accuracy"] == 1 and ev["hits"] == 2


def test_evaluation_erreurs():
    ev = evaluate("le chat dort sur le canapé", "le chien dort le canapé rouge", "fr")
    assert ev["ref_words"] == 6
    assert ev["substitutions"] == 1 and ev["deletions"] == 1 and ev["insertions"] == 1
    assert abs(ev["wer"] - 0.5) < 1e-6
    types = [op["type"] for op in ev["alignment"]]
    assert {"ok", "sub", "del", "ins"} <= set(types)


def test_evaluation_hypothese_vide():
    ev = evaluate("bonjour à tous", "", "fr")
    assert ev["word_accuracy"] == 0


def test_elisions_francaises():
    assert restore_french_elisions("cest quil a dit jai faim") == "c'est qu'il a dit j'ai faim"


def test_decoupage_respecte_les_bornes():
    rng = np.random.default_rng(0)
    energy = rng.uniform(5, 10, size=25 * 90)  # 90 s
    energy[25 * 20] = 0.1  # pause nette à 20 s
    bounds = split_points(energy)
    assert bounds[0][0] == 0 and bounds[-1][1] == len(energy)
    for (a, b), (c, _d) in zip(bounds, bounds[1:]):
        assert b == c
    for a, b in bounds:
        assert 25 * 3 <= b - a <= 25 * 12
    assert any(b == 25 * 20 for _, b in bounds)


def test_video_courte_un_seul_passage():
    assert split_points(np.ones(25 * 4)) == [(0, 100)]

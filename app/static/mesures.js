// Taux de réussite mesurés pendant la mise au point : image seule (son ignoré), mode rapide,
// référence = transcription de l'audio par Whisper « small ». Protocole : README.md.
window.MESURES_LECTURE_LABIALE = [
  {
    titre: "Anglais, discours face caméra",
    mots_retrouves: 0.80,
    detail: "3 vidéos de 20 s à 1 min 30 (2 min 43 au total, 375 mots) · 30 % d’erreur de mots",
  },
  {
    titre: "Anglais, extraits YouTube variés",
    mots_retrouves: 0.68,
    detail: "15 extraits de 5 s, éclairages et cadrages variés (221 mots) · 45 % d’erreur de mots",
  },
  {
    titre: "Français, extraits YouTube variés",
    mots_retrouves: 0.32,
    detail: "12 extraits de 5 s (186 mots) · 85 % d’erreur : quelques fragments justes, sens rarement conservé",
  },
];

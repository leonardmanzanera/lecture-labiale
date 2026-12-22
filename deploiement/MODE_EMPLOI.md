# Publier sur Hugging Face gratuitement

**À partir du 22 janvier 2027.** Hugging Face exige un compte de plus de 30 jours avec une adresse email vérifiée. Le compte `LordLemon72783` date du 22 décembre 2026.

## Avant

1. Vérifier l'adresse email du compte : https://huggingface.co/settings/account
2. Relire les conditions, elles peuvent changer : https://huggingface.co/docs/hub/spaces-zerogpu

## Le jour J

Se connecter (jeton avec le droit « Write » si demandé) :

```bash
~/Projets-Claude/lecture-labiale/.venv/bin/hf auth login
```

Créer l'app et envoyer le code. Le script demande le code d'accès :

```bash
~/Projets-Claude/lecture-labiale/scripts/deployer_space.sh LordLemon72783/lecture-labiale --creer
```

L'installation prend plusieurs minutes. La suivre sur https://huggingface.co/spaces/LordLemon72783/lecture-labiale, puis essayer une vidéo courte.

## Mettre à jour ensuite

Enregistrer les changements dans Git (commit), puis lancer la même commande sans `--creer`.

## À vérifier au premier lancement

- Le modèle français vient du Google Drive de ses auteurs. Si Drive refuse, l'app démarre en anglais seulement : relancer le Space plus tard.
- Le temps GPU réservé (`duree_max` dans `app_space.py`) est une estimation. Le comparer aux temps réels : trop long, il épuise le quota des visiteurs ; trop court, il coupe la lecture.

## Limites de l'offre gratuite

- Temps de calcul par visiteur et par jour : 2 minutes sans compte Hugging Face, 5 minutes avec un compte gratuit (décembre 2026).
- Pour utiliser le quota de son compte, le visiteur doit ouvrir l'app depuis huggingface.co, pas depuis l'adresse directe en `.hf.space`.
- L'app s'endort sans visite : le premier chargement est lent.
- Pas de nom de domaine personnel sans abonnement PRO. Une redirection chez le vendeur du domaine vers la page de l'app fonctionne.
- Usage non commercial uniquement (licence des modèles).

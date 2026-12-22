# Chantier 18 — compléter ma bibliothèque

## Constat

TorrSearch ne s'occupe que des œuvres ajoutées à la main. Il ne dit jamais qu'il manque un film
d'une saga présente dans Jellyfin, ni qu'une nouvelle saison d'une série non suivie est sortie.

## Ce que voit l'utilisateur

Découvrir → « Completer » (`/discover/complete`, admin) :

- **Sagas incomplètes** : films déjà sortis qui manquent, « Surveiller » par film ou pour toute la
  saga. Les sagas les plus avancées d'abord.
- **Séries incomplètes** (non suivies) : « Suivre la suite » (après le dernier épisode possédé) ;
  s'il y a aussi des trous avant, second bouton « Tout completer ». « La suite » range les
  trous dans `WantedSeries.skipped`, que la surveillance ne cherche jamais (`grabbed` ne suffit pas :
  l'historique ou la purge d'un pack le corrigent) ; décocher l'épisode dans la fiche le relance.
- **Ignorer** une saga ou une série, et la remettre.

Rien n'est téléchargé sans clic. Un clic ajoute à la surveillance, qui garde tous ses garde-fous
(profil, disque, anti-doublon Jellyfin et Transmission).

## Analyse

`library/completion.py`, en tâche de fond (la page n'attend jamais) : à l'ouverture de la page si
la dernière analyse a plus de 24 h, ou par le bouton « Analyser ». Résultat gardé en base
(collection `completion`) ; la saga de chaque film est retenue 30 jours (`movie_sagas`), sinon
chaque analyse coûterait une requête TMDB par film.

Prudence :

- Jellyfin injoignable, ou TMDB muet sur tout : l'ancien résultat est gardé, l'erreur affichée.
- Une œuvre dont TMDB ou Jellyfin ne répond pas est comptée « non verifiee », jamais « manquante ».
- Une série dont Jellyfin a un épisode inconnu de TMDB est numérotée autrement (animés) : elle est
  signalée, sans bouton, sinon tout serait téléchargé en double.
- Un film de Jellyfin sans id TMDB est reconnu par titre et année (±1 an).
- Deux dossiers Jellyfin de la même série : leurs épisodes s'additionnent.
- Un fichier double (`IndexNumberEnd`) couvre tous ses épisodes ; cela corrige aussi la surveillance.
- Un dossier de série sans id TMDB au nom d'une série connue : signalée aussi, sans bouton.
- La surveillance additionne désormais tous les dossiers Jellyfin d'une série (elle n'en lisait qu'un).
- Au clic : titres pris dans le résultat en base, pas dans le formulaire ; trous recalculés ; un film
  déjà dans Jellyfin ou Transmission n'est pas ajouté ; un service muet ⇒ rien n'est ajouté.

## Limites

Hors épisodes spéciaux (saison 0) et films pas encore sortis. Pas de notification.

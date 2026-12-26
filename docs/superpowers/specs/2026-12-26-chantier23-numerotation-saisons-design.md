# Chantier 23 — compter les saisons comme les trackers

## Constat

*Dan Da Dan* : TMDB range 24 épisodes dans une seule saison, les trackers (et le rangement Jellyfin) en
comptent deux de 12. Le pack « S01 » passait pour la série entière : elle était dite complète avec la
moitié des épisodes, et la S02, inconnue de TMDB, était refusée (« episodes deja la »).

Mesuré sur les 150 séries de la bibliothèque : 4 sont concernées, toutes des animés, et deux d'entre
elles sont déjà rangées en S01 + S02.

## Approches envisagées

1. **Reprendre le découpage « saisons » publié par TMDB** (`episode_groups`, type 6), confirmé par une
   coupure de diffusion (retenue par Clément le 2026-12-26).
2. **Découper d'après les dates seules** : se trompe sur une saison diffusée en deux parties.
3. **Un réglage par série** : du travail pour l'utilisateur, contraire au principe de simplicité.

## Règle

`TmdbClient.seasons` renvoie les saisons découpées ; surveillance, fiche, calendrier et « Completer »
suivent sans changement. Une série est découpée seulement si :

- TMDB n'a qu'une saison (hors spéciaux) ;
- un groupe de type 6 la partage en parties qui se suivent depuis l'épisode 1 ;
- chaque partie commence au moins 60 jours après l'épisode précédent.

Après le dernier épisode du groupe, une nouvelle coupure de 60 jours ouvre une saison de plus (TMDB met
le groupe à jour après la diffusion).

## Pas de doublon

- **Découpage illisible (panne)** : dernier découpage connu, sinon aucune saison, comme quand TMDB est
  injoignable. Jamais le retour silencieux à une seule saison.
- **Fichiers numérotés comme TMDB** (`S01E13` dans Jellyfin ou Transmission) : comptés comme `S02E01`
  (`TmdbClient.moved_episodes`). Même chose pour un épisode écarté avant le découpage.
- `WantedSeries.grabbed` n'est **pas** traduit : c'est lui qui contenait les épisodes comptés à tort.

## Limite

Jellyfin suit la numérotation TMDB : il peut afficher la S02 sans titres ni résumés.

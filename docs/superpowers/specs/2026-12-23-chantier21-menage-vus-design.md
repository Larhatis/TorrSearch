# Chantier 21 — ménage des films et séries vus

## Constat

Rien n'aide à libérer de la place : pour savoir quoi supprimer, il faut ouvrir Jellyfin, chercher ce
qui est vu, puis retrouver le bon torrent dans Transmission.

## Règle

La page Ménage liste ce qui a été vu dans Jellyfin, du plus gros au plus petit :

- **un film** vu par au moins une personne ;
- **une saison** dont la même personne a vu tous les épisodes présents.

Jellyfin est partagé : chaque ligne dit **qui** l'a vu, quand, et **qui ne l'a pas fini**. Rien n'est
coché d'avance, rien n'est supprimé automatiquement.

La suppression passe par Transmission (torrent et fichiers) : TorrSearch ne monte pas les disques.

## Prudence

- Le torrent d'un fichier est retrouvé par son **chemin** (nom du torrent et dossiers parents, sans la
  racine du montage), jamais par le titre.
- Une ligne n'est pas supprimable ici si un de ses fichiers n'a pas de torrent, ou si un de ses torrents
  contient aussi un autre film ou une autre saison. Elle reste affichée, avec la raison.
- Exception : un torrent « intégrale » ou « trilogie » dont **tout** a été vu par une même personne fait
  une seule ligne (« Saisons 1, 2, 3 »), supprimée d'un bloc.
- Tout est relu (Jellyfin et Transmission) au moment de supprimer. Un compte illisible = liste refusée.
- **Pas de retéléchargement** : avant la suppression, le film quitte la surveillance et les épisodes
  sont ajoutés aux épisodes écartés de la série suivie (`skipped`). Les épisodes à venir restent suivis.
  Un épisode écarté n'est plus remplacé non plus (VF, PROPER).

## Hors sujet

Suppression automatique ; suppression par l'API Jellyfin ; recherche libre qui reprendrait un film
supprimé sous une autre release.

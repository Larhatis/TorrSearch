# Chantier 19 — choisir quoi suivre dans une série

## Constat

« Suivre » veut dire « télécharger tout ce qui existe » : pour *Supernatural*, plus de 280 épisodes
d'un clic. Pour éviter les vieilles saisons, il fallait les marquer « acquises » une à une.

## Règle

Tous les boutons « Suivre » ouvrent la même fenêtre (`GET /series/{id}/follow`) :

- **Toute la série** ;
- **Seulement les prochains épisodes** : ce qui a été diffusé avant aujourd'hui est écarté ;
- **Certaines saisons** : les autres sont écartées. Une saison annoncée plus tard est toujours suivie.

Les épisodes écartés vont dans `WantedSeries.skipped` (chantier 18). Une saison écartée y est par son
étiquette (`S03`) **et** ses épisodes : un épisode ajouté plus tard par TMDB reste écarté.

La fiche d'une série suivie a un bouton « Choisir les saisons » : le choix remplace le précédent.
Aucun choix n'est alors présélectionné (« prochains épisodes » écarterait un épisode sorti hier et pas
encore pris). Les épisodes marqués acquis (`grabbed`) ne changent pas.

## Prudence

Un pack qui contient plus d'épisodes écartés que d'épisodes voulus est ignoré (« S01-S15 » pour la
saison 15) : attendre un pack de la saison vaut mieux que tout télécharger.

Saisons TMDB absentes ou incomplètes : « prochains épisodes » et « certaines saisons » sont refusés
(rien n'est ajouté), sinon ce qui n'a pas pu être lu serait téléchargé.

Une saison en partie écartée n'est jamais cochée d'avance : l'enregistrer relancerait ses épisodes.
Une recherche libre du même nom respecte aussi les épisodes écartés. Limite : « prochains épisodes »
ne peut pas écarter un vieil épisode que TMDB n'ajouterait que plus tard.

## Hors sujet

Claude (`suivre_serie`) et la validation d'une demande suivent toujours toute la série.

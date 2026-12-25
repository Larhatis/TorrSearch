# Chantier 22 — choisir la qualité au moment de suivre

## Constat

La qualité d'image se règle une seule fois, pour toute la surveillance (`LibraryConfig.qualities`).
En cliquant sur « Suivre », on ne voit pas ce que les trackers proposent, et on ne peut pas vouloir
ce film en 4K et cette série en 1080p.

## Approches envisagées

1. **Un menu « Qualité » sans recherche** : le plus simple, mais on choisit sans savoir ce qui existe.
2. **Une ligne par qualité, après recherche** (retenue par Clément le 2026-12-25) : lisible, et le choix
   d'une série vaut aussi pour ses épisodes futurs.
3. **La liste de tous les torrents** : plus précise, mais longue, déjà offerte par la page Recherche, et
   muette sur les prochains épisodes d'une série.

## Règle

« Surveiller » un film et « Suivre » une série ouvrent une fenêtre qui interroge les trackers. Elle
s'affiche tout de suite ; les disponibilités arrivent ensuite.

    Dune (2021)
    (o) Laisser l'app choisir   reglage general
    ( ) 4K       MULTI   18 Go    42 seeders
    ( ) 1080p    MULTI    8 Go   130 seeders
    ( ) 720p     pas encore disponible, sera attendue
    [ Suivre ]

- 4K, 1080p et 720p sont toujours proposés ; 480p seulement s'il est trouvé.
- « Laisser l'app choisir » est coché d'avance et utilisable sans attendre la recherche : c'est le
  comportement actuel.
- **Film, qualité disponible** : la release affichée part aussitôt dans Transmission.
- **Film, qualité indisponible** : le film est surveillé dans cette seule qualité.
- **Série** : la qualité s'ajoute au choix des saisons. La ligne donne la meilleure langue, le poids
  moyen par épisode et le nombre d'épisodes trouvés sur toute la série, à titre indicatif. La surveillance envoie ensuite les épisodes.
- **Qualité choisie = qualité stricte** : un épisode absent dans cette qualité est attendu, jamais
  remplacé par une autre. On peut revenir à « Laisser l'app choisir » à tout moment.

Le choix se modifie depuis la fiche : bouton « Choisir la qualite » pour un film pas encore obtenu,
fenêtre « Choisir saisons et qualite » pour une série (« Garder les saisons actuelles » y est coché
d'avance). Il ne retélécharge pas ce qui est déjà obtenu.

## Fonctionnement

- `WantedMovie.quality` et `WantedSeries.quality` : `None` = réglage général. Rien à migrer.
- Pendant un cycle, une œuvre qui a une qualité est jugée avec une copie du profil réduite à celle-ci.
  Les autres règles (langue, seeders, taille, mots exclus, liste noire) ne changent pas. Conséquence :
  pas d'upgrade vers une autre qualité pour cette œuvre.
- La qualité entre dans la signature de recherche seulement si elle est choisie : la changer relance une
  recherche, et la mise à jour de l'app n'en relance aucune.
- Les lignes sortent de `evaluate_release` : même tri que la surveillance (langue, puis seeders).
- Le navigateur ne reçoit que l'identifiant opaque du `ResultCache`, jamais l'URL du tracker.
- L'envoi d'un film passe par `send_release` : c'est un choix à la main, donc jamais purgé
  automatiquement. Le film est marqué obtenu avant l'envoi (et remis en recherche s'il échoue), pour
  qu'un cycle en cours ne l'envoie pas une seconde fois.

## Prudence

- Une release au-dessus de la taille max n'est pas proposée ; la ligne dit « trop lourde » avec la limite.
- Aucun tracker joignable : la fenêtre le dit, au lieu d'annoncer « pas disponible ». Suivre reste possible.
- Identifiant expiré ou Transmission en panne : le film reste surveillé dans la qualité choisie et le
  message le dit.
- La qualité reçue du formulaire doit faire partie des quatre connues, sinon elle est refusée.

## Tests

Regroupement par qualité, trop lourd, trackers en panne ; film disponible, indisponible, envoi raté ;
série avec épisode absent dans la qualité ; œuvre sans qualité inchangée ; signature ; membre sans URL
de tracker ; aucun JS inline.

## Hors sujet

Choix par saison, HDR et codec, choix de la langue, recherches libres. Claude et la validation d'une
demande gardent le réglage général.

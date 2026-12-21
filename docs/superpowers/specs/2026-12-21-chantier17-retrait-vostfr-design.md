# Chantier 17 — retrait automatique de l'ancienne VOSTFR

## Constat

Depuis v0.16.0, une VF remplace une release VOSTFR : la VOSTFR reste dans Transmission et sur
le disque (dès le premier jour : *L'Odyssée*). Il fallait passer par la page Ménage.

## Règle

À chaque cycle de surveillance (surveillance active), une copie VOSTFR est supprimée de
Transmission **avec ses fichiers** quand :

- elle est inscrite `auto` au registre des envois (jamais un torrent ajouté à la main) ;
- une release **française** (VF/VFF/VFQ/MULTi) de la **même œuvre**, inscrite `auto` elle aussi,
  envoyée **après** elle, est **terminée** (100 %, sans erreur) depuis au moins **2 h**
  (`RETIRE_AFTER`, `doneDate` de Transmission : le scan Jellyfin de chaque cycle l'a vue) ;
  sans `doneDate` connu : jamais ;
- film : n'importe quelle VF terminée suffit ; série : la VF terminée couvre **tous** les
  épisodes (`SxxEyy`) de la VOSTFR (un pack sans épisode n'est jamais retiré) ;
- les deux torrents n'ont pas le même nom (fichiers partagés) ;
- au-delà de 5 candidats dans un cycle : **aucun** retrait et notification « Retrait des VOSTFR
  suspendu » une fois par jour (une attribution fausse en série ressemble à un bug) ;
- les deux copies ont été ajoutées à Transmission au moment inscrit au registre (±15 min,
  `stalled._sent_by_surveillance`) : un torrent ajouté à la main puis « renvoyé » par la
  surveillance (inscrit `auto`) n'est jamais touché.

**Même œuvre** : la cible du registre (`movie:N`, `tv:N`) ; pour une entrée sans cible (registre
antérieur à v0.12.0, la moitié des entrées en production, dont la VOSTFR de *L'Odyssée*), l'œuvre
surveillée dont le titre (français ou original, année pour un film) correspond, si elle est
**seule** à correspondre, strictement : un film exige une release sans épisode portant son
année ; une série, une release avec épisodes et la même année (±1) si elle en porte une (sinon
`Fargo.S05E01` serait rattaché au film *Fargo*, `Shogun.1980.S01E01` à la série de 2024).

## Constaté au dry run en production

*L'Odyssée* avait déjà une copie MULTi ajoutée hors TorrSearch : la chasse VF de v0.16.0 en a
téléchargé une seconde. Désormais la chasse VF regarde d'abord Transmission : une copie
française vivante (année du film, ni à 0 %, ni en erreur) arrête la chasse et devient la release
acquise ; pour une série, les épisodes couverts par un torrent français sortent de la chasse.

Après un retrait : entrée oubliée du registre, ligne au journal. L'historique ne change pas
(la VF y est plus récente : la chasse VF ne reprend pas).

## Limites

Un pack VF de saison (`S01`) ne couvre pas des épisodes VOSTFR isolés : ils restent (sans
danger). « Terminé » se lit sur Transmission (100 %, `doneDate`), pas dans Jellyfin.

## Pourquoi c'est sûr

Seule la surveillance a choisi les deux copies ; la VF est complète depuis 2 h ; les copies de
même nom ne sont jamais touchées. Une VF purgée avant d'être terminée ne déclenche rien (et
rend le film à sa VOSTFR, chantier 16).

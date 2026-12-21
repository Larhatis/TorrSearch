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
- au plus 5 retraits par cycle.

**Même œuvre** : la cible du registre (`movie:N`, `tv:N`) ; pour une entrée sans cible (registre
antérieur à v0.12.0, la moitié des entrées en production, dont la VOSTFR de *L'Odyssée*), l'œuvre
surveillée dont le titre (français ou original, année pour un film) correspond, si elle est
**seule** à correspondre.

Après un retrait : entrée oubliée du registre, ligne au journal. L'historique ne change pas
(la VF y est plus récente : la chasse VF ne reprend pas).

## Pourquoi c'est sûr

Seule la surveillance a choisi les deux copies ; la VF est complète depuis 2 h ; les copies de
même nom ne sont jamais touchées. Une VF purgée avant d'être terminée ne déclenche rien (et
rend le film à sa VOSTFR, chantier 16).

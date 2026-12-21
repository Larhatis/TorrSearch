# Chantier 16 — la VF remplace la VOSTFR

## Constat

En production (2026-12-21), 81 envois : 72 MULTi, 5 VFF, 1 VF, **2 VOSTFR** (deux films,
*The Odyssey* et *Digger*) et 1 sans langue (*MobLand*, avant v0.14.1). Une œuvre prise en
VOSTFR (profil `accept_vostfr`, vrai par défaut) le reste pour toujours : les remplacements
existants ne regardent que la qualité d'image (PROPER/REPACK, upgrades — coupés en production),
et un film acquis n'est plus jamais cherché. La VF d'un film sort souvent des semaines après la
VOSTFR : le flux RSS (nouveautés seulement) ne la verrait pas si elle est déjà en ligne.

## Règle

Une release prise en **VOSTFR** est remplacée
par une release **VF, VFF, VFQ ou MULTi** du profil (qualités, sources, plafonds, mots exclus,
liste noire), pendant **un an** après l'envoi (`LANGUAGE_WINDOW`). Toujours actif, sans réglage
(simplicité) ; indépendant du réglage « upgrades ». La langue passe avant la résolution : une
VF 1080p remplace une VOSTFR 2160p.

- `decision.replacement_reason` rend `"language"` ; `decision.wants_better_language(titre, date, now)`.
- **Films** : un film acquis dont la release mérite mieux reçoit une recherche ciblée au rythme
  habituel des films (24 h pour un film ancien), comme pour un upgrade ; le meilleur candidat
  n'est envoyé que si `replacement_reason == "language"`.
- **Séries** : une série complète dont un épisode (historique, toujours gardé) mérite mieux
  reçoit une recherche ciblée toutes les 24 h ; `select_series_replacements` fait le reste
  (même dossier, mêmes garde-fous).

## Ancienne copie

Pas de suppression automatique (règle §6.9 : la purge ne supprime que des torrents morts).
La page Ménage regroupe déjà les doublons d'un même film ou d'épisodes qui se recouvrent et
propose de garder la meilleure langue. Le journal le signale à l'envoi.

## Revue

- Une VF purgée (morte) rend le film à sa copie VOSTFR encore dans l'historique au lieu de le
  remettre « voulu » (sinon une seconde VOSTFR partait).
- Pas de chasse pour une release sans langue ou en VO : depuis v0.14.1 la surveillance ne les
  prend plus, c'était donc le choix d'une personne (peut-être une VF mal nommée).
- Les trackers sans RSS ne sont pas interrogés à chaque cycle pour la chasse : la recherche
  ciblée quotidienne suffit.

## Hors périmètre

Packs de saison : seules les clés `SxxEyy` de l'historique sont suivies ; un pack VOSTFR n'est
ni chassé ni remplacé, et un pack VF ne remplace pas des épisodes isolés.

Recherches libres (pas d'identité d'œuvre) ; envois manuels (choix d'une personne) — sauf s'ils
sont rattachés à une œuvre surveillée, comme aujourd'hui.

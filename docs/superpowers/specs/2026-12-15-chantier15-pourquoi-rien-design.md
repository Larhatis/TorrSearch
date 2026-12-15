# Chantier 15 — « pourquoi rien n'est téléchargé » (design)

Validé par Clément le 2026-12-15 : ligne sur la carte **et** liste dans la fiche.

## Intention

Une œuvre surveillée « En attente » affiche toujours « Recherche active trackers », qu'aucun
tracker n'ait rien, que tout soit en VO, trop gros ou que le disque soit plein. Tous les
constats récents (doublons, purges, dossiers) ont été faits en lisant les journaux du NAS.
Le moteur connaît déjà la raison de chaque refus (`evaluate_release` → `rejection_reason`) mais
la jette. Le but : voir dans l'interface, pour chaque film ou série, ce que le dernier passage a
trouvé et pourquoi rien n'est parti.

## Objectifs

- Après chaque **recherche ciblée** d'un film voulu ou d'une série incomplète, garder un
  résumé : date, nombre de résultats, ce qui a été envoyé, décompte des raisons de refus, et
  jusqu'à 10 releases refusées avec leur raison.
- Garder aussi pourquoi le dernier passage a été **reporté** : disque plein, Jellyfin ou
  Transmission injoignable.
- Carte de la page Surveillance : une ligne de résumé à la place de « Recherche active
  trackers » (films en attente, séries suivies).
- Fiche du film / de la série : section « Derniere recherche » avec la liste des refus.
- Gardé en base (le NAS redémarre chaque jour).

## Non-objectifs

- Recherches libres (filtres simples à part, pas de profil).
- Passages sur le seul flux RSS : partiels, ils n'écrasent pas le résumé de la dernière
  recherche ciblée.
- Historique des passages : seul le dernier compte.
- Upgrades et PROPER/REPACK (le film est déjà acquis).

## Anti-objectifs

- Changer ce que le moteur choisit : l'explication ne modifie aucune sélection.
- Une écriture en base par release ou par cycle sans raison : une par œuvre cherchée, et le
  report n'écrit que s'il change.
- Un texte qui ment : un résumé d'avant une panne ne doit pas faire croire que tout va bien,
  et une panne réglée ne doit pas rester affichée.

## Approches envisagées

1. **Résumé sur la carte seulement** : décompte des raisons, ~1 h de moins, mais on ne sait pas
   quelle release a été refusée. Écarté par Clément.
2. **Carte + liste dans la fiche** (retenue) : même résumé, plus 10 releases refusées.
3. **Faire renvoyer les raisons par les fonctions de sélection** (`select_best_movie_release`,
   `select_series_releases`) : une seule passe, mais mêle explication et choix et touche du code
   sensible. Écarté au profit d'une fonction d'explication à part qui rejoue `evaluate_release`.

## Conception

- `search/decision.py` : `explain_rejections(results, …mêmes critères…)` → liste de
  `(release, code)` pour les releases non retenues. Films : le code de `evaluate_release`.
  Séries, en plus : `not_episode` (aucun SxxEyy), `too_large_episode` (poids par épisode au-delà
  du plafond), `already_have` (ne couvre aucun épisode manquant).
- `monitor/verdicts.py` : `SearchVerdicts` (collection `search_verdicts`, clé `movie:N` /
  `tv:N`). Enregistrement = `{at, results, sent: [titres], reasons: {libellé: n},
  refused: [[titre, libellé]…]}` + `blocked` (`disk`, `jellyfin`, `transmission` ou rien) et
  `blocked_at`. `record(key, …)` remplace la recherche ; `block(key, raison, now)` et
  `unblock(key)` ne touchent que le report et n'écrivent que s'il change.
- Libellés (sans accents, comme les templates) : `low_seeders` « pas assez de sources »,
  `too_large` « trop gros », `too_large_episode` « trop gros par episode », `blacklisted`
  « liste noire », `excluded_word:x` « mot exclu x », `vostfr_refused` « VOSTFR refuse »,
  `banned_source:x` « source X », `title_mismatch` « autre titre », `unsupported_quality:x`
  « qualite x hors profil », `unsupported_language:vo` « VO seule », `not_episode`
  « pas un episode », `already_have` « episodes deja la ».
- Moteur (`monitor/runner.py`) :
  - film voulu : début du traitement ⇒ `unblock` ; recherche ciblée faite **ou** release
    envoyée (passage RSS compris) ⇒ `record` ; envoi refusé faute de place ⇒ `block(disk)`.
    L'enregistrement distingue `chosen` (releases choisies) de `sent` (réellement parties) :
    choisie mais pas partie sans report ⇒ « envoi a Transmission echoue ».
    `_grab_movie` renvoie désormais un booléen, comme `_grab_series_release`.
  - série incomplète : même règle (`record` si recherche ciblée ou envoi) ; Jellyfin
    injoignable (global ou pour la série) ⇒ `block(jellyfin)` ; Transmission injoignable ⇒
    `block(transmission)` ; disque ⇒ `block(disk)` ; série traitée normalement ⇒ `unblock` en
    début de traitement ; série complète ⇒ résumé effacé (`forget`, rien à expliquer).
  - `MonitorRunner(verdicts=…)`, construit dans `main.py`, exposé dans `app.state.verdicts`.
- Affichage :
  - carte : si `blocked` ⇒ « Reporte : disque plein » (ambre) ; puis « Il y a 3 h :
    14 resultats, aucun retenu » et les 3 raisons les plus fréquentes (« 9 VO seule · 3 trop
    gros · 2 autre titre ») ; « aucun resultat sur les trackers » si 0 ; envoyés ⇒ « 2 releases
    envoyees ». Sans résumé : texte actuel.
  - fiche : section « Derniere recherche » : même résumé + liste (titre en police fixe,
    raison à droite).

## Laissé au constructeur

- Ordre des 10 releases listées : les « autre titre » en dernier (bruit : autres œuvres),
  sinon par sources décroissantes — choix de Claude.
- Format de « Il y a » : minutes < 1 h, heures < 48 h, puis jours (filtre Jinja).
- Résumés d'œuvres retirées de la surveillance : laissés en base (inoffensifs, jamais affichés).

# Chantier 15 — « pourquoi rien n'est téléchargé » : plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** chaque film voulu et chaque série incomplète montre ce que le dernier passage a trouvé et pourquoi rien n'est parti.

**Architecture:** `explain_rejections` (décision, sans rien changer aux choix) → `SearchVerdicts` (collection `search_verdicts`) écrit par les cycles films/séries → carte Surveillance et fiches détail.

**Tech Stack:** Python 3.12, FastAPI + Jinja2 + HTMX, SQLite (doc-store maison), pytest.

**Spec:** `docs/superpowers/specs/2026-12-15-chantier15-pourquoi-rien-design.md`

## Global Constraints

- Aucune sélection modifiée : les tests existants des cycles passent sans retouche.
- Résumé écrit seulement après une recherche ciblée **ou** un envoi ; `block`/`unblock` n'écrivent que si le report change.
- Libellés et textes affichés sans accents (convention des templates) ; aucun JS inline.
- Au plus 10 releases refusées gardées ; « autre titre » en dernier, sinon sources décroissantes.
- Faux objets des tests : le moteur tolère `verdicts=None` (comportement actuel).

## Review Focus

- Série complète après un envoi ⇒ résumé effacé, la carte ne garde pas « aucun retenu ».
- Panne Jellyfin puis retour ⇒ le premier passage normal efface « Reporte » même sans recherche ciblée.
- Release choisie, `transmission.add` en échec ⇒ « envoi a Transmission echoue », pas « aucun retenu ».
- Titre de release avec `<script>` ⇒ échappé dans la fiche (Jinja autoescape).
- 0 résultat ⇒ « aucun resultat sur les trackers », pas « 0 resultats, aucun retenu ».

---

### Task 1 : `explain_rejections`

**Files:** `torsearch/search/decision.py` · Test `tests/test_explain_rejections.py`

**Interfaces — Produces:** `explain_rejections(results, *, target_title, target_original_title=None, target_year=None, is_series=False, qualities=None, min_seeders=1, blacklist=None, max_size=None, rules=None, missing_episodes=None, have_episodes=None, max_episode_size=None) -> list[tuple[SearchResult, str]]` — releases non retenues et leur code (`evaluate_release`, plus `not_episode`, `too_large_episode`, `already_have` pour les séries).

- [ ] Tests : VO seule ⇒ `unsupported_language:vo` ; trop gros ⇒ `too_large` ; release acceptable ⇒ absente ; série : `Show.2024.1080p` ⇒ `not_episode` ; pack 40 Go sur 10 épisodes avec plafond 2 Go ⇒ `too_large_episode` ; `S01E01` déjà acquis (`missing={"S01E02"}`) ⇒ `already_have`.
- [ ] Rouge → code (rejoue `evaluate_release` et les deux contrôles de `select_series_releases`) → vert → commit `feat(decision): expliquer pourquoi une release n'est pas retenue`.

### Task 2 : `SearchVerdicts`

**Files:** `torsearch/monitor/verdicts.py` · Test `tests/test_verdicts.py`

**Interfaces — Produces:** `REASON_LABELS` ; `reason_label(code) -> str` ; `Verdict` (dataclass : `at`, `results`, `chosen`, `sent`, `reasons: dict[str, int]`, `refused: list[tuple[str, str]]`, `blocked: str | None`, `blocked_at`) ; `SearchVerdicts(collection=None)` avec `record(key, at, results, rejections, chosen, sent)`, `block(key, reason, now)`, `unblock(key)`, `forget(key)`, `get(key) -> Verdict | None`, `all() -> dict[str, Verdict]` ; propriétés d'affichage `Verdict.summary` et `Verdict.top_reasons` (3 premières).

- [ ] Tests : libellés de la spec (`excluded_word:stv` ⇒ « mot exclu stv », `unsupported_quality:720p` ⇒ « qualite 720p hors profil », `banned_source:cam` ⇒ « source CAM ») ; `record` compte par libellé, garde 10 refus triés (autre titre en dernier, sources décroissantes) ; `record` conserve `blocked` ; `block` deux fois = une écriture ; `unblock` sans report = aucune écriture ; relu depuis la base ; `summary` : 0 résultat, aucun retenu, envoyés, choisie non envoyée.
- [ ] Rouge → code → vert → commit `feat(monitor): garder le resultat du dernier passage par oeuvre`.

### Task 3 : le moteur écrit les résumés

**Files:** `torsearch/monitor/runner.py`, `torsearch/main.py` · Test `tests/test_verdicts_runner.py`

**Interfaces — Consumes:** Task 1, Task 2. **Produces:** `run_movie_cycle(..., verdicts=None)`, `run_series_cycle(..., verdicts=None)`, `MonitorRunner(..., verdicts=None)`, `app.state.verdicts`. `_grab_movie` renvoie `bool`.

- [ ] Tests : film, ciblée, tout en VO ⇒ résumé `results=1`, raisons `{"VO seule": 1}` ; film envoyé ⇒ `sent` ; disque plein ⇒ `blocked == "disk"` ; `add` en échec ⇒ `chosen` sans `sent` ; passage RSS sans envoi ⇒ résumé précédent inchangé ; série Jellyfin injoignable ⇒ `blocked == "jellyfin"`, puis retour ⇒ `blocked is None` ; Transmission injoignable ⇒ `"transmission"` ; série complète ⇒ résumé effacé ; `build_app` expose `app.state.verdicts` relu depuis la base.
- [ ] Rouge → code → vert → commit `feat(monitor): les cycles films et series notent leur resultat`.

### Task 4 : carte et fiches

**Files:** `torsearch/web/templating.py` (ou là où vivent les filtres Jinja), `torsearch/web/surveillance_routes.py`, `torsearch/web/series_routes.py`, route de la fiche film, `partials/surveillance_body.html`, `partials/movie_detail_content.html`, `partials/series_detail_content.html`, nouveau `partials/last_search.html` · Test `tests/test_verdicts_web.py`

**Interfaces — Consumes:** `app.state.verdicts`, `Verdict.summary`, `Verdict.top_reasons`, `Verdict.refused`.

- [ ] Tests : filtre `ago` (5 min ⇒ « il y a 5 min », 3 h ⇒ « il y a 3 h », 3 j ⇒ « il y a 3 j ») ; `/surveillance` affiche « 9 VO seule » et « Reporte : disque plein » pour un film voulu, rien pour un film acquis ; fiche film et fiche série affichent « Derniere recherche » et la release refusée avec sa raison, titre `<script>` échappé.
- [ ] Rouge → code → vert → commit `feat(web): pourquoi rien n'est telecharge sur la carte et la fiche`.

### Fin de chantier

- [ ] AGENTS.md §2 et tableau des modules, version 0.15.0, suite complète + ruff + mypy, revue indépendante du diff, PR squash, CI verte, release si demandée.

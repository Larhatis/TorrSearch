# Plan — chantier 16 (VF remplace VOSTFR)

1. `decision.py` : `LANGUAGE_WINDOW`, `wants_better_language`, branche `"language"` de
   `replacement_reason` (tests : VOSTFR→MULTi oui, VOSTFR→VOSTFR non, MULTi→VF non, au-delà
   d'un an non, sans langue → VF oui, indépendant de `upgrades`).
2. Films (`run_movie_cycle`) : film acquis en VOSTFR ⇒ recherche ciblée, envoi de la VF ;
   rien si seule la VOSTFR est là ; rien pour un film acquis en MULTi (pas de recherche).
3. Séries (`run_series_cycle`) : série complète avec un épisode VOSTFR ⇒ recherche ciblée
   (24 h) et remplacement ; série complète en MULTi ⇒ flux seul, comme avant.
4. Version 0.16.0, AGENTS.md, ruff, mypy, pytest, PR.

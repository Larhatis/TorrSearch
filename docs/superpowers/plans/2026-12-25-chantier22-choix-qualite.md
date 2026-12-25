# Plan — chantier 22, choisir la qualité au moment de suivre

Spec : `docs/superpowers/specs/2026-12-25-chantier22-choix-qualite-design.md`. Exécution directe dans la
session, test rouge d'abord, une revue finale.

1. `config.py` : `QUALITIES` et `LibraryConfig.for_quality(quality)` (une seule qualité, sans upgrade).
   `WantedMovie.quality`, `WantedSeries.quality`, `set_quality` dans les deux bibliothèques, signatures.
2. `runner.py` : chaque œuvre est jugée avec `for_quality` ; un film est relu avant d'être traité (un cycle
   est long). `search_all` et `title_queries` passent dans `search/service.py`.
3. `search/availability.py` : `movie_options` et `series_options`, une `QualityOption` par qualité.
4. Films : `GET /movies/{id}/follow` (fenêtre), `GET …/availability` (lignes), `POST …/follow`. Les boutons
   « Surveiller » ouvrent la fenêtre ; `/library/add` disparaît. `send_release(movie=…)`.
5. Séries : mêmes lignes dans la fenêtre existante ; « Garder les saisons actuelles » pour une série suivie.
6. Tests, ruff, mypy, navigateur, CHANGELOG, AGENTS, README, version.

Cas à surveiller : résultat expiré, Transmission en panne, cycle en cours pendant l'envoi, formulaire
refusé qui oublierait la qualité, série déjà téléchargée dans une autre qualité avec les upgrades actifs.

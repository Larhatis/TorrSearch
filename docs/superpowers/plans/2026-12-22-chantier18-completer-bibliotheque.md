# Plan — chantier 18 (compléter ma bibliothèque)

1. `JellyfinClient` : `items_or_none()` ; `episodes_or_none` lit `IndexNumberEnd`.
2. `TmdbClient` : `saga_id(movie_id)` (0 = aucune, `None` = inconnu) et `saga(id)`.
3. `library/completion.py` : `scan()` (sagas, séries, prudence) puis `LibraryCompletion`
   (tâche de fond, résultat, films ignorés).
4. `web/completion_routes.py`, templates, lien dans Découvrir, branchement `main.py`/`create_app`.
5. Version 0.18.0, AGENTS.md, vérification dans le navigateur, revue.

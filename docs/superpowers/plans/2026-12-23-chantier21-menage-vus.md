# Plan — chantier 21, ménage des films et séries vus

1. `JellyfinClient.watched()` : bibliothèque (chemins, tailles) puis, par compte, vus et commencés.
2. `library/watched.py` : lignes films / saisons, torrents par chemin, raisons de refus.
3. `runner.py` : un épisode écarté n'est plus remplacé.
4. Routes `GET` et `POST /downloads/cleanup/watched`, chargées après la page (Jellyfin met quelques secondes).
5. Vérification dans le navigateur, CHANGELOG, AGENTS, README.

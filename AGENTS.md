# AGENTS.md — reprendre TorrSearch

Document de passation pour un agent IA (ou un humain) qui reprend le projet. À lire en entier
avant de toucher au code. Le README s'adresse aux utilisateurs ; ce fichier aux contributeurs.

---

## 1. Le projet en une minute

**TorrSearch** est une app web auto-hébergée (Docker) qui cherche des films/séries sur
plusieurs trackers **Torznab** en parallèle et envoie le résultat choisi à **Transmission**.

**Cap (« étoile polaire »)** : devenir un **tout-en-un simple qui remplace** la pile
Prowlarr/Jackett + Radarr + Sonarr + Jellyseerr — *sans* piloter leurs API. **Jellyfin est
conservé** (lecture) et **Transmission est conservé** (téléchargement).

**Principe directeur : la simplicité.** Tout se configure au clic dans l'interface. Ne pas
réintroduire la complexité que l'utilisateur fuit (pas de profils à rallonge, pas de
dépendances lourdes, pas de build front).

L'utilisateur (propriétaire du dépôt) est francophone : **parler français**, donner une
recommandation claire plutôt qu'un catalogue d'options.

## 2. État actuel (v0.28.0)

Fonctionnel et en production chez l'utilisateur (OpenMediaVault, Docker). Ce qui existe : recherche
multi-trackers, Découvrir (TMDB), Surveillance des films, séries et recherches libres avec envoi
automatique, purge des torrents morts, remplacement VOSTFR → VF et VFQ → VFF, calendrier, ménage, demandes et
comptes, notifications, panneau d'état, connecteur Claude (éteint par défaut).

**L'historique détaillé est dans [CHANGELOG.md](CHANGELOG.md)** : pour chaque version, ce qui a changé
et surtout *pourquoi* (souvent un incident de production). Y chercher le nom du module avant de le
modifier ; y ajouter une entrée à chaque version, pas ici.

Qualité : **1346 tests**, ruff et mypy propres, CI GitHub Actions sur chaque push/PR.

## 3. Démarrer

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -c requirements.txt -e ".[dev]"   # versions exactes (CI et image)

ruff check torsearch tests    # lint
mypy                          # typage
pytest -q                     # tests (~5 s)

uvicorn torsearch.main:get_app --factory --reload   # http://localhost:8000
```

Sans `TORSEARCH_USERNAME`/`TORSEARCH_PASSWORD`, l'auth est désactivée (tout le monde est
admin) : pratique en dev. Les données vont dans `data/torsearch.db` (SQLite, gitignoré).

## 4. Architecture

Python 3.12+, **FastAPI + Jinja2 + HTMX**, Tailwind (servi localement), **SQLite**.

| Module | Rôle |
|---|---|
| `main.py` | `build_app()` : assemble la base, les stores, le contexte, le moteur de surveillance. |
| `context.py` | `AppContext` : config courante + clients (recherche, Transmission, TMDB, Jellyfin), reconstruits à chaque changement de réglages. Repli `TMDB_API_KEY` si aucune clé en base. |
| `config.py` | Modèles pydantic **gelés** de la config (trackers, Transmission, profil, chemins…). |
| `db/database.py` | Mini document-store sur SQLite (WAL) : `collection(name)` → `get/upsert/delete/all`. |
| `settings/` | `backup.py` (contrôle d'une sauvegarde avant restauration) ; `autobackup.py` (copie de chaque nuit, 7 gardées) ; `store.py` (config persistée en base, amorcée une fois depuis un YAML) ; `mutations.py` (fonctions pures qui renvoient une nouvelle `Config`, valident les noms). |
| `indexers/torznab.py` | Client Torznab : recherche, `test()` (`t=caps`), suivi **sûr** des redirections, `RateLimited` sur HTTP 429. |
| `indexers/throttle.py` | `TrackerThrottle` : une requête à la fois par tracker, délai minimal, pause. |
| `parser/release.py` | Parseur de nom de release (titre, année, SxxEyy, résolution, source, flag `is_banned_source`, langue, codec). |
| `search/` | `service.py` (recherche parallèle, dédoublonnage) ; `matcher.py` (vérification stricte du titre/année, rejet des suites et faux-positifs) ; `decision.py` (ranking langues/qualité, sélection optimale, couverture gloutonne des saisons) ; `filters.py` (filtres basiques) ; `outages.py` (depuis quand chaque tracker échoue, gardé en base). |
| `transmission/client.py` | Façade **async** sur `transmission-rpc` (bloquant) : pool de threads dédié, délais 10 s / 60 s pour l'ajout. |
| `metadata/tmdb.py` | Client TMDB (httpx) avec support `original_title`. |
| `jellyfin/client.py` | Client Jellyfin (httpx) avec cache mémoire des items (30s) et détection de présence (`find_matching()`). |
| `library/` | Films, séries, analyse `SxxEyy` (`episodes.py`), liste noire persistante (`blacklist.py`). |
| `monitor/runner.py` | Boucle de surveillance : flux RSS, auto-grab avec double titre (VF+VO), moteur de décision, PROPER/REPACK, liste noire, demandes disponibles. |
| `monitor/schedule.py` | `SearchSchedule` : quand relancer une recherche ciblée (par film / série / recherche libre). |
| `monitor/grabs.py` | `GrabRegistry` : torrents envoyés par l'app (infohash → origine `auto`/`manual`). |
| `monitor/stalled.py` | Purge des torrents morts envoyés par la surveillance (règles + disjoncteur). |
| `monitor/diskspace.py` | Espace libre des disques (via Transmission) : garde-fou avant envoi, panneau, alerte. |
| `monitor/verdicts.py` | Dernier passage par œuvre (`SearchVerdicts`, collection `search_verdicts`) : résultats, raisons de refus, report. |
| `search/availability.py` | Ce que les trackers proposent pour une œuvre, une ligne par qualité (fenêtres « Suivre », avec `web/quality.py`). |
| `claude/` | Connecteur MCP pour Claude : outils (`server.py`), fiches de release (`cards.py`), OAuth (`oauth.py`), plafonds (`limits.py`). |
| `library/sending.py` | `send_release` : envoi d'une release choisie par une personne (interface ou Claude). |
| `library/completion.py` | Ce qui manque à Jellyfin : films d'une saga, épisodes d'une série non suivie. |
| `library/watched.py` | Films et saisons vus dans Jellyfin, joints aux torrents **par chemin**, supprimables depuis la page Ménage. |
| `library/following.py` | Ce que « suivre » une série veut dire : épisodes à écarter selon le choix. |
| `library/calendar.py` | Construction du calendrier « A venir » (épisodes TMDB + dates de sortie des films). |
| `logbuffer.py` | Journal en mémoire (page Réglages → Maintenance → Journal). |
| `upkeep.py` | Tâche de fond indépendante de la surveillance : sauvegarde du jour, analyse hebdomadaire de « Compléter ». |
| `health.py` | Panneau d'état : `check_all()` lance tous les `test()` en parallèle. |
| `redact.py` | Masque les secrets dans les messages d'erreur affichés. |
| `users/`, `requests/` | Comptes (PBKDF2) et demandes. |
| `web/` | Routes par domaine (`*_routes.py`), auth (`auth.py`, `authz.py`), `forms.py`, templates, `static/app.js`. |

Flux typique : route HTMX → `request.app.state.ctx` (AppContext) → client/service → template
partiel renvoyé et injecté par HTMX. La surveillance tourne dans la même boucle asyncio
(lifespan FastAPI), désactivée par défaut (opt-in dans l'UI).

## 5. Méthode de travail (à suivre)

- **Un chantier = une spec + un plan + une PR.** Specs et plans dans
  `docs/superpowers/specs/` et `docs/superpowers/plans/` (format daté, en français) : lire les
  plus récents pour le style.
- **TDD** : chaque correctif commence par un test qui échoue ; un commit par correctif.
- **Commits** : `type(portée): description` en français (`fix(auth): …`, `feat(settings): …`).
- **PR** fusionnées en **squash**, sujet suffixé `(#N)`. CI verte obligatoire (jobs `test` et
  `docker`).
- **Dépendances** : versions exactes dans `requirements.txt`. Toute modification des
  dépendances de `pyproject.toml` s'accompagne de
  `uv pip compile pyproject.toml --extra dev --universal --python-version 3.12 -o requirements.txt`
  (uv 0.11.8, la version de la CI : une autre version peut formater différemment et faire échouer
  le contrôle). PR Dependabot : lire le changelog des paquets sensibles (`transmission-rpc`, `mcp`, `fastapi`,
  `starlette`) avant de fusionner — la CI ne couvre pas le comportement réel de Transmission.
- **Release** : ajouter l'entrée de la version dans `CHANGELOG.md`, puis taguer : l'image `ghcr.io/larhatis/torrsearch` (amd64 + arm64) n'est reconstruite que
  sur un **tag `v*`** (`gh release create vX.Y.Z --target <sha de main>`). L'utilisateur met à
  jour avec *Pull* puis *Up* dans son plugin Compose.
- **Langue** : docstrings et commentaires en **anglais** ; textes affichés en **français** ;
  les **templates HTML s'écrivent sans accents** (`Reglages`, `inchange si vide`) — garder
  cette convention.
- Tests : `respx` pour les appels HTTP, faux objets (fakes) pour Transmission/Jellyfin/TMDB ;
  les faux clients Transmission sont `async`.

## 6. Règles de sécurité (ne pas régresser)

1. **Aucun JS inline** dans les templates (`onclick=`, `onerror=`, `hx-on`…) : tout passe par
   des attributs `data-*` lus par `static/app.js`. Un test (`tests/test_no_inline_js.py`) le
   vérifie.
2. **Aucun secret renvoyé au navigateur** : champs secrets toujours vides, « vide = valeur
   conservée » **seulement si la destination (hôte/URL) ne change pas**, sinon ressaisie.
3. **Aucun secret dans un message d'erreur affiché** : code HTTP seul ou `redact()`.
4. Le **rôle** est relu en base à chaque requête ; la session contient une empreinte du hash
   du mot de passe (compte recréé = anciennes sessions invalides).
5. Requêtes non sûres marquées **cross-site / same-site** par le navigateur → 403
   (`CrossSiteGuardMiddleware`, actif même sans auth).
6. Redirections de tracker suivies **uniquement vers le même hôte**, jamais `https` → `http`.
7. Appels Transmission **jamais** directement dans la boucle async (toujours via la façade).
8. **Aucune URL de tracker côté navigateur pour les membres** : la recherche renvoie un
   identifiant opaque (`search/result_cache.py`, 6 h) que `/download` résout côté serveur ;
   une URL brute n'est acceptée que d'un admin (copie de lien comprise).
9. **La purge automatique supprime des données** : elle ne touche qu'un torrent inscrit `auto`
   dans le registre des envois, surveillance active, mort de façon certaine, et s'arrête
   au-delà de 3 suspects par cycle — puis reste arrêtée jusqu'à un cycle sans aucun suspect.
   Un torrent à 0 % dont le tracker annonce des sources attend 24 h avant d'être purgé, mais
   compte comme suspect pour le disjoncteur. Jamais un torrent ajouté à la main.
10. **Claude ne supprime rien et ne voit aucune clé** : aucun outil MCP destructif ni de
    réglage ; les fiches ne contiennent jamais `download_url` (id opaque du `ResultCache`).
    Seuls les chemins MCP/OAuth sont publics (`_CLAUDE_PATHS`, préfixe `/.well-known/oauth-`
    dans `web/auth.py`) ; seul un admin accorde l'accès.

## 7. Pièges connus

- **Collections Jellyfin** : `/Items` répond par la collection *à la place* de ses films, sauf avec
  `CollapseBoxSetItems=false`. Toute liste de films ou de séries passe par `_LISTING` (`jellyfin/client.py`).
- **Jellyfin 12** n'accepte plus `?api_key=` : utiliser l'en-tête
  `Authorization: MediaBrowser Token="…"` (déjà fait, ne pas revenir en arrière).
- Beaucoup de trackers attendent leur **clé API** (page de profil), **pas la passkey** ; l'URL
  doit être l'**adresse complète de l'API Torznab** (souvent `…/api/`).
- La config YAML d'amorçage (`TORSEARCH_CONFIG`) n'est lue qu'**au premier démarrage** ;
  ensuite la vérité est en base.
- En Docker, **`TORSEARCH_DB=/data/torsearch.db` est indispensable** (sinon la base reste
  dans le conteneur). Sans `TORSEARCH_SECRET_KEY`, la clé de session est générée à côté de
  la base (`dirname(TORSEARCH_DB)`), donc dans le volume `/data`.
- Les **faux services** des tests héritent de `tests/fakes.py` (bases qui répondent « rien ») : une
  méthode ajoutée à un client s'y ajoute aussi. Pas de `hasattr` dans l'app pour ménager un test.
- `transmission-rpc` est synchrone et fait un appel réseau dès la création du client.
- Les noms (trackers, recherches, canaux) servent d'identifiants dans les URL : caractères
  `/ \ ? # %`, `.`/`..` et espaces en bordure refusés.
- Attention aux **imports circulaires** : `torsearch.monitor.runner` et `torsearch.search.decision`
  ne doivent pas s'importer mutuellement à la racine. Les utilitaires d'épisodes sont dans `torsearch.library.episodes`.
- **Fakes de test & dédoublonnage** : ne pas fabriquer d'infohash fictif en tronquant le titre (`title[:12]`)
  car des releases partageant un préfixe (ex. `Avatar.2009.`) entreraient en collision et seraient dédoublonnées.
- `.gitignore` : règles **ancrées** à la racine (`/data/`, `/config.yaml`, `/transmission/`).
- **Dépôt public** : ne pas y écrire de noms de trackers privés, d'infos personnelles
  (chemins de disques, IP) ni de secrets.
- **Infohash** : `MonitorRecord.infohash` garde celui **du tracker** ; celui de Transmission va
  dans le registre des envois. Les recopier casserait l'anti-doublon de l'historique
  (`infohash or download_url`, calculé de la même façon sur les résultats du tracker).

- **Lock universel** : ne jamais générer `requirements.txt` sans `--universal` (sinon il ne vaut
  que pour la machine qui l'a produit, et l'image arm64/amd64 peut ne plus s'installer).
  uv garde les versions déjà présentes dans le fichier : pour monter une version, passer par
  Dependabot ou `--upgrade-package <nom>`. Le fichier doit garder un nom en `.txt` : Dependabot
  ignore tout autre nom (un `requirements.lock` n'était jamais mis à jour). Dependabot monte
  chaque `==` sans résoudre l'ensemble : une montée qui exige une autre version d'un paquet
  transitif fait échouer `pip install` en CI — régénérer alors avec `--upgrade-package`.

- **htmx : attributs hérités**. Un élément `hx-get` placé dans un formulaire reprend son `hx-disabled-elt` ;
  « find button » n'y trouve rien et htmx n'envoie aucune requête. Remettre `hx-disabled-elt="this"`.

- **Saisons TMDB** : `TmdbClient.seasons` peut découper une saison unique (animés) comme le font les
  trackers. Les codes d'épisode de l'app ne sont donc pas toujours ceux de TMDB : ne pas appeler l'API
  TMDB des saisons ailleurs, et passer par `moved_episodes` pour lire des fichiers numérotés comme TMDB.

- **SDK `mcp` 2.x** : `FastMCP` s'appelle `MCPServer` (`mcp.server.mcpserver`). Son app
  Starlette (routes OAuth + `/mcp`) est montée sur `/` **après** toutes les routes FastAPI et
  `/static` ; son `session_manager.run()` tourne dans le `lifespan` de l'app. Protection
  DNS-rebinding désactivée (l'hôte public est celui du tunnel). Tests d'outils en mémoire avec
  `mcp.Client(server)`.

## 8. Feuille de route (ordre recommandé)

Chantiers terminés : voir CHANGELOG.md.

**Chantier 4 — interface & expérience utilisateur (terminé)** :
- Assets servis localement (Zéro CDN : Tailwind, Tabler Icons, HTMX) : terminé en v0.3.7.
- Pages détail film et série avec synopsis, statut Jellyfin et recherche 1-clic : terminé en v0.3.7.
- Interface tactile entièrement responsive mobile (Bottom bar, cartes adaptatives, menus tactiles) : terminé en v0.3.8.
- Réglages en onglets : terminé en v0.4.0.
- Icône sur l'écran d'accueil du téléphone et favicon : terminé en v0.21.0.
- Menu simplifié (4 pages + « Menu », identique sur ordinateur et téléphone) : terminé en v0.26.0.

**Petits chantiers** : notification personnelle
du demandeur (canal par utilisateur) ; retrait de l'ancienne copie après un upgrade/PROPER
terminé (peu utile tant que les upgrades sont désactivés).

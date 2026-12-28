# TorrSearch

[![CI](https://github.com/Larhatis/TorrSearch/actions/workflows/ci.yml/badge.svg)](https://github.com/Larhatis/TorrSearch/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12+-blue)
[![Lint: Ruff](https://img.shields.io/badge/lint-ruff-261230)](https://github.com/astral-sh/ruff)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Recherche un film ou une série sur **plusieurs trackers Torznab à la fois** et envoie le
résultat choisi à **Transmission**, depuis une interface web. Une alternative légère,
auto-hébergée et tout-en-un à la pile Prowlarr/Jackett + Radarr/Sonarr + Jellyseerr — qui
se configure entièrement au clic et s'intègre à ton serveur Jellyfin.

---

## Sommaire

- [Fonctionnalités](#fonctionnalités)
- [Démarrage rapide](#démarrage-rapide-docker)
- [Configuration](#configuration)
- [Rôles & demandes](#rôles--demandes)
- [Claude](#claude)
- [Sécurité & exposition](#sécurité--exposition)
- [Données](#données)
- [Développement](#développement)
- [Avertissement](#avertissement)
- [Contribuer](#contribuer) · [Licence](#licence)

## Fonctionnalités

| Domaine | Détail |
| --- | --- |
| Recherche | Multi-trackers **Torznab** en parallèle, résultats fusionnés et dédoublonnés, avec filtres et tri (seeders, taille, qualité, exclusion de mots). |
| Découverte | **TMDB** : tendances au chargement et recherche par vrai titre (affiches), note, durée, bande-annonce et plateformes françaises, puis les torrents en un clic. Chaque semaine, l'app compare ta bibliothèque Jellyfin à TMDB et signale les nouvelles saisons et les suites sorties. |
| Bibliothèque | **Films & Séries** (Radarr-lite + Sonarr-lite) : marque un titre « voulu », l'app récupère automatiquement le film ou chaque nouvel épisode dès qu'une release conforme au profil de qualité apparaît. Au moment de suivre, l'app montre ce que les trackers proposent en 4K, 1080p ou 720p et te laisse choisir. |
| Jellyfin | Marque ce que tu possèdes déjà (« Dans Jellyfin ») et ouvre la lecture d'un clic ; Jellyfin reste ton serveur média. |
| Surveillance | Recherches sauvegardées qui tournent en tâche de fond et grabbent (ou signalent) les nouveautés. Le flux **RSS** de chaque tracker est lu une fois par cycle ; les recherches ciblées ne sont relancées que lorsqu'elles sont utiles (plus souvent juste après la diffusion d'un épisode). Les **PROPER/REPACK** et, en option, les meilleures qualités remplacent automatiquement une release récente. |
| Rangement | Chaque film dans `Titre (Année) [tmdbid-N]/`, chaque épisode dans `Série/Saison XX/` — une série que Jellyfin (ou Transmission) connaît déjà garde **son dossier existant**, quel que soit son nom ; une nouvelle série reçoit `Titre (Année) [tmdbid-N]/` —, y compris pour les téléchargements lancés à la main (qui sont alors marqués acquis dans la surveillance). Plafonds de taille par film et par épisode. **Espace disque** : la surveillance n'envoie rien qui laisserait moins de 50 Go libres (réglable, `0` = sans contrôle) sur le disque de destination — en comptant ce que les téléchargements en cours doivent encore écrire —, affiche l'espace libre dans le panneau d'état et prévient une fois par jour quand un disque est presque plein (le dossier « incomplet » de Transmission, s'il est activé, n'est pas mesuré). |
| Trackers ménagés | Une seule requête à la fois par tracker, délai minimal réglable entre deux requêtes, pause automatique en cas de limite atteinte (HTTP 429). |
| Calendrier | Page **A venir** : épisodes des séries suivies et sorties (numérique / cinéma) des films surveillés, jour par jour. |
| Multi-utilisateur | Comptes **admin / membre / invité** avec mots de passe hachés (changeables dans **Mon compte**), et une **file de demandes** validée par l'admin ; une demande passe « Disponible » (avec notification) dès que Jellyfin a l'œuvre. |
| Notifications | Discord, ntfy, Telegram ou webhook sur les grabs et les trouvailles. |
| Téléchargements | Envoi à Transmission en un clic et page de suivi en direct (pause / reprise / suppression). |
| Fiabilité | Un torrent bloqué n'est purgé (et remplacé par la release suivante) que s'il est vraiment mort : si le tracker annonce des sources, l'app patiente 24 h. Le panneau d'état signale un **port entrant fermé**, cause fréquente des téléchargements qui ne démarrent pas. |
| Configuration | Tout depuis l'interface (page **Réglages**, en onglets) : trackers, Transmission, profil de qualité, Jellyfin, dossiers, comptes. |
| Ménage | Films et saisons **déjà vus** dans Jellyfin (par qui, quand, quelle taille), doublons et torrents en erreur : tu coches, TorrSearch supprime le torrent et ses fichiers. |
| Claude | Connecteur **MCP** : depuis l'app Claude (web ou mobile), demande « trouve-moi la meilleure version de… » ; Claude cherche sur tes trackers, compare codec, HDR/Dolby Vision, poids et langue, lance le téléchargement et suit la série. Il ne peut rien supprimer et ne voit aucune clé de tracker. |
| Maintenance | Sauvegarde de la base chaque nuit (7 copies gardées) ou en un clic, **journal** des événements (secrets masqués), route `/healthz` utilisée par le `HEALTHCHECK` Docker. |

## Démarrage rapide (Docker)

Prérequis : Docker et Docker Compose.

```bash
git clone https://github.com/Larhatis/TorrSearch.git
cd TorrSearch
cp .env.example .env        # identifiants admin + clé TMDB (facultatif)
docker compose up -d
```

Le compose tire l'image publiée `ghcr.io/larhatis/torrsearch` et démarre un Transmission
déjà branché. Ouvre ensuite **http://localhost:8080**.

L'application démarre vide : va dans **Réglages** pour ajouter tes trackers (URL de l'API
Torznab + clé API).

> **Déjà ton propre Transmission ?** Dans **Réglages → Transmission**, remplace l'hôte
> `transmission` par l'adresse de ton instance, et retire le service `transmission` du
> `docker-compose.yml` si tu n'en veux pas.

### Sur ton téléphone

Ouvre TorrSearch dans le navigateur, puis **Partager → Sur l'écran d'accueil** (iPhone, Safari) ou
**menu ⋮ → Ajouter à l'écran d'accueil** (Android, Chrome). L'app s'ouvre alors en plein écran ;
sur Android, il faut une adresse en `https://`, sinon c'est un simple raccourci.

## Configuration

Tout se règle dans l'interface ; quelques options passent par l'environnement (voir
[`.env.example`](.env.example)).

| Réglage | Où | Détail |
| --- | --- | --- |
| Trackers | Réglages → Trackers | Nom, URL de l'API Torznab (voir la doc du tracker), **clé API** — souvent différente de la passkey. Le bouton **Tester** et le panneau d'état vérifient la connexion ; les redirections vers le même site sont suivies. |
| Transmission | Réglages → Transmission | Hôte, port, identifiants. |
| Découverte | Réglages → Découverte (TMDB), ou `TMDB_API_KEY` | Clé gratuite sur [themoviedb.org](https://www.themoviedb.org/) (Paramètres → API du site TMDB). La clé saisie dans Réglages est prioritaire. Active la page **Découvrir** et la bibliothèque. |
| Jellyfin | Réglages → Jellyfin | URL + clé API, pour marquer les médias déjà présents et proposer la lecture. |
| Authentification | `TORSEARCH_USERNAME` / `TORSEARCH_PASSWORD` | Active la connexion ; ce compte devient l'**administrateur** au premier démarrage. Désactivée si l'une manque. |
| Dossier des sauvegardes | `TORSEARCH_BACKUP_DIR` | `sauvegardes/` à côté de la base par défaut ; à placer de préférence sur un autre disque. |
| Fuseau horaire | `TZ` | `Europe/Paris` par défaut dans l'image Docker. |

## Rôles & demandes

L'authentification activée, l'admin gère les comptes dans **Réglages → Utilisateurs**.

| Rôle | Réglages & comptes | Valider les demandes | Recherche manuelle + ajout direct | Découvrir & demander |
| --- | :---: | :---: | :---: | :---: |
| **Admin** | oui | oui | oui | oui |
| **Membre** | — | — | oui | oui |
| **Invité** | — | — | — | oui |

Les demandes des invités arrivent dans l'écran **Demandes**, où l'admin approuve (le titre
rejoint alors la bibliothèque et la surveillance le récupère) ou refuse. Chaque utilisateur
suit l'état de ses propres demandes dans **Mes demandes**.

## Claude

TorrSearch peut servir de **connecteur** à Claude (protocole MCP) : tu lui parles depuis
claude.ai ou l'app mobile, il cherche, compare les releases (codec, HDR/Dolby Vision, poids
par épisode, langue, groupe), télécharge et met en surveillance. Ce qu'il peut faire : chercher
une œuvre, chercher et comparer ses releases, télécharger, suivre une série ou surveiller un
film, consulter téléchargements, surveillance et profil de qualité. Ce qu'il ne peut **pas**
faire : supprimer quoi que ce soit, toucher aux réglages, voir l'adresse ou la clé d'un tracker.
Garde-fous : 10 téléchargements et 30 recherches par heure au plus.

Prérequis :

1. **Authentification activée** (`TORSEARCH_USERNAME` / `TORSEARCH_PASSWORD`) : Claude obtient
   son accès quand un **administrateur** se connecte sur la page d'autorisation.
2. Une **adresse publique en HTTPS**, car Claude appelle le connecteur depuis les serveurs
   d'Anthropic. Le plus simple : un tunnel Cloudflare sur un sous-domaine, qui ne laisse passer
   **que** les chemins du connecteur (l'interface reste privée).
3. `TORSEARCH_PUBLIC_URL=https://torrsearch.example.com` dans l'environnement de TorrSearch
   (sans `/` final), puis redémarrage.

Exemple de tunnel (`docker-compose.yml`, à côté du service TorrSearch) :

```yaml
  cloudflared:
    image: cloudflare/cloudflared:latest
    command: tunnel --no-autoupdate run
    environment:
      - TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN}
    restart: unless-stopped
```

Dans le tableau de bord Cloudflare (Zero Trust → Networks → Tunnels), ajoute un *public
hostname* `torrsearch.example.com` vers `http://torsearch:8000` avec ce **chemin** (regex) :

```text
^/(mcp|authorize|token|register|revoke|claude/autoriser|\.well-known/oauth-.*)$
```

et une seconde règle pour le même hôte, sans chemin, vers `http_status:404`. Garde
l'interface en HTTP sur ton réseau local (ne mets pas `TORSEARCH_HTTPS`, réservé à une
interface servie en HTTPS).

Enfin, sur claude.ai : **Customize → Connectors → Add custom connector**, adresse
`https://torrsearch.example.com/mcp`. Claude ouvre la page d'autorisation de TorrSearch :
connecte-toi avec un compte administrateur. Le connecteur est ensuite disponible dans l'app
mobile. Les accès accordés se voient et se **révoquent** dans **Réglages → Maintenance →
Accès Claude**.

## Sécurité & exposition

- TorrSearch **ne gère pas le TLS**. Pour une exposition hors réseau local, place-le
  **derrière un reverse proxy HTTPS** (Caddy, Traefik, Nginx Proxy Manager…) et mets
  `TORSEARCH_HTTPS=1` pour que le cookie de session soit `Secure`.
- Derrière un reverse proxy, renseigne aussi `FORWARDED_ALLOW_IPS` avec l'**IP exacte** du
  proxy : sinon tous les clients partagent l'IP du proxy et quelques échecs de connexion
  bloquent tout le monde. Évite les plages larges et `*`, qui laisseraient un client direct
  usurper son IP ; si le proxy est sur la même machine, publie le port en local
  (`127.0.0.1:8080:8000`).
- **Active l'authentification** et choisis un **mot de passe fort** : l'app prévient au
  démarrage si le mot de passe administrateur est trivial.
- Le login est protégé contre la force brute (blocage temporaire après plusieurs échecs),
  l'app envoie des en-têtes de sécurité de base, et le conteneur tourne en **non-root**.
- Les requêtes de modification que le navigateur signale comme venant d'un autre site
  (en-têtes Fetch Metadata) sont refusées, même sans authentification : une page web
  malveillante ne peut pas piloter ton instance à ton insu.
- Les secrets (clés API des trackers, mot de passe Transmission, clés Jellyfin/TMDB) ne sont jamais renvoyés au
  navigateur ; pour changer l'URL ou l'hôte d'un service, il faut ressaisir son secret.

## Données

Toutes les données (configuration, comptes, bibliothèques, demandes, historique) sont
persistées dans une base **SQLite** `data/torsearch.db` (volume, jamais versionné). Une
installation d'avant SQLite (fichiers `data/*.json`) doit d'abord démarrer une fois avec la
version 0.20.1, la dernière à les importer. La clé de session (`.session_secret`) est rangée
à côté de la base : avec `TORSEARCH_DB=/data/torsearch.db`, elle survit aux recréations du
conteneur.

**Sauvegarde** : une copie est faite chaque nuit dans `sauvegardes/`, à côté de la base, et les 7 dernières
sont gardées. Pour qu'elle survive à une panne du disque, monte un dossier d'un **autre disque** dans le conteneur
(accessible en écriture à l'utilisateur 1000) et indique-le dans `TORSEARCH_BACKUP_DIR`. Réglages → Maintenance liste
ces copies et permet aussi de télécharger l'état actuel. Pour revenir en arrière, clique sur « Restaurer » à
côté d'une copie, ou choisis un fichier au même endroit : l'état précédent est copié à côté de la base
(`torsearch-avant-restauration-….db`) et la surveillance reste en pause jusqu'à ce que tu la réactives.

## Développement

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -c requirements.txt -e ".[dev]"   # versions exactes, comme la CI et l'image

ruff check torsearch tests     # style
mypy                           # typage
pytest                         # tests

uvicorn torsearch.main:get_app --factory --reload   # http://localhost:8000
```

Stack : FastAPI, HTMX, Tailwind, Jinja2, SQLite — sans build front. La CI lance lint,
typage et la suite de tests à chaque push, puis construit l'image Docker et vérifie qu'elle
démarre.

Les versions de toutes les dépendances sont figées dans `requirements.txt` (utilisé par la CI
et l'image). Après une modification des dépendances de `pyproject.toml`, régénérer le fichier
avec [uv](https://docs.astral.sh/uv/) (version 0.11.8, comme la CI) :

```bash
uv pip compile pyproject.toml --extra dev --universal --python-version 3.12 -o requirements.txt
```

Dependabot propose les montées de version en PR (paquets Python chaque semaine, actions GitHub
chaque mois ; l'image de base reste en Python 3.12, un changement de version mineure de Python
se fait à la main).

## Avertissement

TorrSearch est un outil de **recherche et d'agrégation** (comme Prowlarr/Jackett) : il ne
fournit aucun contenu. L'usage que tu en fais, le respect du droit d'auteur et des règles
des trackers relèvent de **ta** responsabilité et des lois de ton pays.

## Contribuer

Les contributions sont bienvenues — voir [CONTRIBUTING.md](CONTRIBUTING.md) pour la mise en
place et les conventions. Pour une faille de sécurité, suis [SECURITY.md](SECURITY.md)
(signalement privé, jamais d'issue publique).

## Licence

Distribué sous licence [MIT](LICENSE).

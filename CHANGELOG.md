# Historique de TorrSearch

Ce qui a changé et pourquoi, du plus récent au plus ancien. Les « règles §6 » renvoient à AGENTS.md.

- Chantier 27 — sauvegarder et chercher les suites sans y penser (v0.28.0, spec
  `docs/superpowers/specs/2026-12-29-chantier27-taches-de-fond-design.md`) : en production, les seules sauvegardes
  étaient faites à la main, et la page « Compléter » n'avait jamais été ouverte.
  - `upkeep.py` : une boucle à part de la surveillance (toutes les 10 min), qui tourne même quand elle est en pause.
  - `settings/autobackup.py` : une copie par jour, 7 gardées, dans `sauvegardes/` à côté de la base ou dans
    `TORSEARCH_BACKUP_DIR`. Relue comme le ferait « Restaurer » avant de compter ; en cas d'échec, aucune ancienne
    copie n'est supprimée et une notification part. Réglages → Maintenance les liste, les télécharge, les restaure.
  - L'analyse de « Compléter » se relance seule au bout de 7 jours. Découvrir et Surveillance affichent « La suite
    est sortie : … » : épisodes après le dernier possédé, films de saga plus récents que ceux possédés
    (`SagaGap.sequels`), sortis depuis moins d'un an (64 suites en production sans cette limite). Le reste est
    sur la page. Rien n'est ajouté sans clic.
- v0.27.2 — doublons sous deux titres : le Ménage comparait les noms de fichiers et ratait un film présent sous
  son titre français et son titre original. Il les réunit par l'identifiant TMDB que Jellyfin donne à chaque
  fichier (même montage, un an d'écart au plus). Jellyfin peut se tromper de film : ces copies sont montrées
  mais jamais cochées d'avance. Sans réponse de Jellyfin, la page compare les titres comme avant.
- v0.27.1 — films rangés dans une collection Jellyfin : Jellyfin répondait par la collection à la place de ses
  films, et l'app les croyait absents (125 films sur 470 en production). Découvrir, « Compléter », la
  surveillance et la page « déjà vus » du Ménage les voient maintenant (`CollapseBoxSetItems=false`).
- Chantier 26 — la VFF avant la VFQ (v0.27.0, spec
  `docs/superpowers/specs/2026-12-27-chantier26-vff-avant-vfq-design.md`) : « MULTi.VFQ » était lu « multi »,
  donc à égalité avec la VFF et jamais remplacé ; 17 films en production étaient en VFQ.
  - Le parseur lit « MULTi » + « VFQ »/« CA » comme `vfq`, et `ParsedRelease.vff` dit si la VFF est annoncée.
  - `is_better_language` est la seule règle « meilleure langue » (recherche, copie déjà là, purge). Un « MULTi »
    sans précision ne remplace pas une VFQ, ni une VFF à l'image moins bonne.
  - L'ancienne VFQ reste (page Ménage) : le retrait automatique ne concerne que les VOSTFR.
  - Un PROPER/REPACK ne fait plus passer à une langue moins bonne.
- Chantier 25 — menu simplifié (v0.26.0, spec
  `docs/superpowers/specs/2026-12-27-chantier25-menu-simplifie-design.md`) : l'ordinateur alignait 7 pages,
  le compte et la déconnexion, quand le téléphone en montrait 4.
  - 4 pages (Recherche, Découvrir, Surveillance, Activité) et un bouton « Menu », partout pareil. Les deux
    barres lisent les mêmes listes (`main_links`, `menu_links` dans `base.html`) : une page s'ajoute là.
  - Le nombre de demandes en attente est sur « Menu », qui s'allume quand la page ouverte est dedans ;
    le raccourci en haut du téléphone, en double, est retiré.
  - L'en-tête passe en `z-40` : ouvert, le menu doit couvrir le bandeau de la Surveillance (`z-30`).
- Chantier 24 — restaurer une sauvegarde depuis Réglages (v0.25.0, spec
  `docs/superpowers/specs/2026-12-27-chantier24-restaurer-sauvegarde-design.md`) : il fallait arrêter le
  conteneur et remplacer `torsearch.db` à la main.
  - `settings/backup.py` relit chaque document avec son modèle avant d'écrire ; `Database.replace_all`
    remplace tout en une transaction, sans redémarrage ; la base précédente est copiée à côté.
  - Jamais pendant un cycle (`MonitorRunner.hold`), et la surveillance reste en pause ensuite : une
    vieille sauvegarde ferait retélécharger ce qui a été supprimé depuis.
  - `NOT_RESTORED` : les accès Claude (un accès révoqué revivrait) et les pannes de trackers (gardées
    aussi en mémoire). Un store qui garde un état en mémoire doit y figurer ou être relu dans
    `AppContext.reload`.
- Chantier 23 — compter les saisons comme les trackers (v0.24.0, spec
  `docs/superpowers/specs/2026-12-26-chantier23-numerotation-saisons-design.md`) : *Dan Da Dan* était dit
  complet avec 12 épisodes sur 24. TMDB n'a qu'une saison, les trackers deux : le pack « S01 » couvrait
  tout et la S02, inconnue, était refusée.
  - `TmdbClient.seasons` découpe une saison unique selon le groupe « saisons » de TMDB (`episode_groups`,
    type 6), si chaque partie suit une coupure de 60 jours. 4 séries sur 150 en production, toutes des
    animés. Aucune requête de plus pour les autres.
  - Groupe illisible ⇒ dernier découpage connu, sinon saisons inconnues : revenir à une seule saison
    ferait passer la S02 pour absente ou inutile.
  - `moved_episodes` : un fichier `S01E13` compte comme `S02E01`, donc pas de second téléchargement.
    `WantedSeries.grabbed` n'est pas traduit : il contenait les épisodes comptés à tort.
- v0.23.2 — page Activité et heures :
  - Supprimer un torrent demande confirmation : « + Donnees » effaçait les fichiers au premier appui, sur
    une liste redessinée toutes les 3 s, donc des boutons qui bougent sous le doigt.
  - La page s'ouvre sur « En cours », montre 30 torrents (les plus récents d'abord, « Voir plus ») et a une
    recherche par nom. Avec 583 torrents en production, elle renvoyait 1,7 Mo toutes les 3 s. L'état
    (`filter`, `limit`, `q`) est dans l'URL de chaque requête. Pas de `hx-sync` sur la liste : htmx le
    transmet aux boutons, un clic pendant un rafraîchissement serait ignoré.
  - Heures affichées dans le fuseau du serveur (filtre `local`) au lieu d'UTC ; l'image Docker est à
    l'heure de Paris par défaut (`TZ`). Les dates restent stockées en UTC.
- v0.23.1 — scan Jellyfin dans la minute qui suit la fin d'un téléchargement :
  - Il était lancé à la fin d'un cycle de surveillance, donc jusqu'à 30 min plus tard (l'intervalle réglé).
    `MonitorRunner._completion_loop` regarde Transmission toutes les 60 s, à part du cycle, qui peut
    durer plusieurs minutes. Le cycle ne lance plus de scan, sinon il y en aurait deux.
- Chantier 22 — choisir la qualité au moment de suivre (v0.23.0, spec
  `docs/superpowers/specs/2026-12-25-chantier22-choix-qualite-design.md`) : « Surveiller » un film et
  « Suivre » une série ouvrent une fenêtre qui interroge les trackers et montre une ligne par qualité
  (`search/availability.py`). Un film disponible part aussitôt ; sinon il est attendu dans cette qualité.
  - `WantedMovie.quality` / `WantedSeries.quality` (`None` = réglage général) : l'œuvre est jugée avec
    `LibraryConfig.for_quality`, une seule qualité et sans upgrade, sinon passer une série de 4K à 1080p
    retéléchargerait les épisodes récents.
  - Le film choisi est marqué obtenu **avant** l'envoi, et la surveillance relit chaque film avant et après
    sa recherche : un cycle en cours l'aurait envoyé une seconde fois.
  - `/library/add` est remplacé par `/movies/{id}/follow`. `search_all` et `title_queries` sont dans
    `search/service.py`, communs à la surveillance et à la fenêtre.
- Chantier 21 — ménage des films et séries vus (v0.22.0, spec
  `docs/superpowers/specs/2026-12-23-chantier21-menage-vus-design.md`) : la page Ménage liste ce qui a été
  vu dans Jellyfin (`JellyfinClient.watched`, tous les comptes), avec qui l'a vu et qui ne l'a pas fini.
  - `library/watched.py` : une saison compte si une même personne a tout vu ; le torrent est retrouvé par
    chemin ; un torrent « intégrale » ou « trilogie » entièrement vu fait une seule ligne.
  - Avant de supprimer, le film quitte la surveillance et les épisodes passent dans `skipped`, sinon la
    surveillance les retéléchargerait. Un épisode écarté n'est plus remplacé (VF, PROPER).
  - Liste chargée après la page : lire la bibliothèque prend plusieurs secondes à Jellyfin.
- v0.21.0 — icône d'application sur le téléphone :
  - `static/icons/` (icônes tirées du logo, `app.webmanifest`) et `partials/app_icon.html`, inclus dans
    les trois pages complètes : TorrSearch s'ajoute à l'écran d'accueil et s'ouvre en plein écran.
    L'onglet du navigateur a aussi son icône. Tout est sous `/static/`, donc lisible sans session :
    le téléphone charge le manifeste sans cookie.
  - `/` renvoie un invité vers Découvrir : l'icône ouvre toujours l'accueil, où il ne peut pas chercher.
  - Pas de service worker : l'app ne sert à rien hors ligne, et un cache montrerait d'anciennes pages.
- v0.20.2 — nettoyage et vitesse, sans changement de comportement :
  - `monitor/runner.py` : un seul chemin d'envoi (`_Sender`) pour films, séries et recherches libres,
    au lieu de trois copies. `send` inscrit et journalise ; l'appelant marque l'œuvre, puis `announce`.
  - TMDB et Jellyfin gardent leur connexion ouverte (avant : une nouvelle à chaque appel).
  - La liste noire est lue après la vérification du titre (elle ouvrait la base pour chaque release).
  - Règles communes : `episodes.missing_from` (étiquettes de saison), `models.as_utc`.
  - Retirés : anciennes pages Bibliothèque, import des fichiers JSON d'avant SQLite (une installation
    restée en JSON doit passer par la v0.20.1), `hasattr` qui ne servaient qu'aux tests
    (`tests/fakes.py` : bases neutres des faux services).
- v0.20.1 — correctifs d'un audit complet :
  - `TorznabIndexer.search` **lève** `IndexerError` (message sans URL ni clé) au lieu de rendre `[]` :
    l'erreur avalée comptait comme un succès et l'alerte « tracker injoignable » (v0.14.0) ne
    partait presque jamais. `<error>` 2xx/3xx/5xx = requête refusée ou quota, pas une panne.
  - Parseur : `find_year` (de deux années qui se suivent, la seconde ; jamais celle qui ouvre le nom),
    étiquettes cherchées d'abord après la fin du titre (`Blade.Runner.2049.2017`, `Cam.2018`,
    `The.French.Dispatch.2021`). `normalize_title` : « œ », « & » = « et » = « and ».
  - `match_media_title(is_series=True)` applique `target_year` : une release datée de plus d'un an
    avant la série est une autre œuvre (Shogun 1980 / 2024), partout.
  - Demande approuvée : titre original lu sur TMDB, `start_watching`. Purge annoncée « supprimé (bloqué) ».
- Chantier 20 — Découvrir enrichi (v0.20.0, spec
  `docs/superpowers/specs/2026-12-22-chantier20-decouvrir-enrichi-design.md`) : note TMDB sur les
  cartes (dès 10 votes) ; note, durée, bande-annonce et plateformes françaises (JustWatch, mention
  obligatoire) dans les trois fiches (`partials/media_facts.html`, `MediaResult`, un seul appel TMDB) ;
  « Voir plus » (`GET /discover/more`, cartes seules ; `app.js` retire les titres que TMDB répète d'une
  page à l'autre). Découvrir cherche films et séries séparément (`TmdbClient.search_type`).
- Chantier 19 — choix des saisons (v0.19.0, spec
  `docs/superpowers/specs/2026-12-22-chantier19-choix-saisons-design.md`) : tous les boutons
  « Suivre » ouvrent `GET /series/{id}/follow` (toute la série, prochains épisodes, certaines
  saisons ; `library/following.py`) ; le `POST` ajoute la série ou remplace son choix
  (`WantedSeries.skipped`, étiquette de saison et épisodes). `/series/add` n'existe plus. La page
  derrière la fenêtre se redessine sur l'événement htmx `series-followed`. Le cycle écarte un pack
  contenant plus d'épisodes écartés que voulus (`_mostly_skipped`).
- v0.18.1 — Jellyfin renvoie aussi ses collections (`BoxSet`) malgré `IncludeItemTypes` ; elles
  passaient pour des séries (37 « non verifiees » en production), avec l'id TMDB d'une saga.
  `_MEDIA_TYPES` ne garde que `Movie` et `Series`.
- Chantier 18 — compléter ma bibliothèque (v0.18.0, spec
  `docs/superpowers/specs/2026-12-22-chantier18-completer-bibliotheque-design.md`) :
  `/discover/complete` (admin, lien « Completer » de Découvrir) liste les films manquants des sagas
  commencées et les épisodes manquants des séries **non suivies** de Jellyfin. `library/completion.py` :
  `scan()` (tâche de fond `LibraryCompletion`, résultat en base `completion`, périmé après 24 h ;
  saga de chaque film dans `movie_sagas`, 30 jours). Une réponse absente ⇒ « non verifiee », jamais
  « manquant » ; une série numérotée autrement que TMDB est signalée sans bouton. « Suivre la suite »
  range les trous plus anciens dans `WantedSeries.skipped` : jamais cherchés, quoi que disent
  l'historique ou une purge. La surveillance additionne tous les dossiers Jellyfin d'une série. Rien n'est envoyé sans clic.
  `JellyfinClient.episodes_or_none` lit `IndexNumberEnd` (fichier double), surveillance comprise.
- Chantier 17 — retrait de l'ancienne VOSTFR (v0.17.0, spec
  `docs/superpowers/specs/2026-12-21-chantier17-retrait-vostfr-design.md`) :
  `monitor/retire.py` `retire_replaced_copies`, appelé après la purge à chaque cycle (erreurs
  absorbées) : supprime **avec les fichiers** une VOSTFR quand une release française de la même
  œuvre, envoyée après elle, est terminée depuis 2 h (`TorrentInfo.done_date`, champ `doneDate`),
  toutes deux `auto` **et** ajoutées à Transmission à l'heure du registre
  (`_sent_by_surveillance`), noms différents, épisodes tous couverts pour une série. Entrées du
  registre sans cible (avant v0.12.0) attribuées par titre, strictement (film : sans épisode et
  avec l'année ; série : épisodes et année ±1). Plus de 5 candidats ⇒ rien et notification
  quotidienne. `GrabRegistry.all()`. Aussi (dry run en production : *L'Odyssée* téléchargée
  deux fois en VF) : la chasse VF s'arrête si Transmission a déjà une copie française vivante
  (`_french_movie_copy`, qui devient la release acquise ; épisodes français ôtés de la chasse).
- Chantier 16 — la VF remplace la VOSTFR (v0.16.0, spec
  `docs/superpowers/specs/2026-12-21-chantier16-vf-remplace-vostfr-design.md`) : constat en
  production, 2 films sur 81 envois pris en VOSTFR restaient en VOSTFR. `decision.wants_better_language`
  (release **VOSTFR** prise il y a moins d'un an, `LANGUAGE_WINDOW`) et `replacement_reason` →
  `"language"` pour un candidat VF/VFF/VFQ/MULTi du profil, quelle que soit la résolution et sans
  réglage (indépendant de `upgrades`). Films : un film acquis en VOSTFR reçoit sa recherche ciblée
  habituelle (`_grab_movie_in_french`) ; séries : une série complète dont un épisode de
  l'historique est en VOSTFR est cherchée toutes les 24 h, `select_series_replacements` fait le
  reste. Trackers sans RSS : pas de recherche à chaque cycle pour cette chasse. L'ancienne copie
  reste (page Ménage) ; une VF purgée rend le film à sa copie VOSTFR de l'historique
  (`stalled._earlier_movie_grab`) au lieu de le remettre « voulu ». Pas de chasse pour une release
  sans langue ou en VO (choix d'une personne depuis v0.14.1) ni pour les packs de saison.
- v0.15.1 — finitions du chantier 15 : `SearchService.all_down()` (tous les trackers actifs en
  panne d'après `TrackerOutages`) ⇒ une recherche ciblée vide note le report `trackers`
  (« trackers injoignables », daté du début de la panne, levé par `record` dès qu'une recherche
  ciblée obtient une réponse) ; « N envoyees, M en echec » (« reportee » si le disque est
  plein) quand un envoi n'aboutit pas à côté d'un autre ; `unblock` oublie une œuvre jamais cherchée
  (plus de section « Derniere recherche » vide) ; report daté (« il y a 3 h ») et masqué quand la
  surveillance est coupée (`monitor_on` du context processor) ; `explain_rejections` n'est
  calculé que si le passage est enregistré, sur une copie figée des épisodes acquis (sinon la
  release tout juste envoyée expliquait les autres par « episodes deja la »).
- Chantier 15 — « pourquoi rien n'est téléchargé » (v0.15.0, spec
  `docs/superpowers/specs/2026-12-15-chantier15-pourquoi-rien-design.md`) : une carte « En
  attente » disait toujours « Recherche active trackers ». `decision.explain_rejections` rejoue les
  critères de sélection (sans rien choisir) et rend le code de refus de chaque release
  (`evaluate_release`, plus `not_episode`, `too_large_episode`, `already_have` pour les séries).
  `monitor/verdicts.py` : `SearchVerdicts` (collection `search_verdicts`, clé `movie:N`/`tv:N`)
  garde le dernier passage : résultats, releases choisies/envoyées, décompte des raisons
  (libellés sans accents), 10 refus (« autre titre » en dernier, sinon sources décroissantes) et
  un report (`disk`, `jellyfin`, `transmission`). Écrit après une recherche ciblée **ou** un
  envoi (un passage RSS sans envoi n'écrase rien ; un envoi sur le flux ne compte pas les autres
  œuvres du flux) ; `unblock` au début du traitement efface une panne Jellyfin/Transmission, mais
  « disque plein » tient jusqu'au prochain `record` sans refus de place ; série complète ⇒ `forget`. Affiché sur la carte Surveillance (`partials/verdict_line.html`) et
  dans les fiches (`partials/last_search.html`, section « Derniere recherche ») via le context
  processor `_monitor_context` ; filtre Jinja `ago`. `_grab_movie` renvoie un booléen.
- v0.14.1 — constaté en production : *MobLand* S02E08 récupéré en anglais seul. Le nom de la
  release n'indiquait aucune langue, et une langue inconnue était acceptée en dernier choix ;
  l'épisode étant acquis, rien ne le remplaçait quand la VF sortait. `evaluate_release` refuse
  désormais `language == "unknown"` (motif `unknown_language`) : films, séries et PROPER/REPACK
  attendent une release étiquetée. Recherche manuelle et recherches libres inchangées. Le parseur
  lit aussi `VFI`, `VF2` et `FR` (majuscules, hors `SUB.FR`/`FR.SUBS`) : un marqueur français non
  reconnu fait maintenant refuser la release. Dans les tests, les noms de releases fictifs doivent
  donc porter une langue.
- v0.14.0 — alerte « tracker injoignable » (constaté : un tracker en échec DNS plusieurs jours,
  visible seulement dans le panneau d'état). `search/outages.py` : `TrackerOutages` retient,
  par tracker, le début de la panne en cours (premier échec sans aucun succès depuis) ;
  `SearchService._query` l'alimente (toute recherche, flux RSS compris ; HTTP 429 neutre). Gardé
  en base (collection `tracker_outages`, écrite seulement au début et à la fin d'une panne) :
  le NAS redémarre chaque jour, en mémoire 24 h ne seraient jamais atteintes. Partagé par
  `AppContext` comme les throttles. Au-delà de 24 h (`OUTAGE_ALERT_AFTER`), notification
  « TorrSearch - tracker injoignable » une fois par jour (`DailyNotice`), surveillance active
  seulement, dernière erreur passée par `redact()`.
- v0.13.4 — même famille que v0.13.2, côté Transmission : `_transmission_series_episodes`
  avalait l'erreur de listage et rendait un ensemble vide, donc un épisode en cours de
  téléchargement (absent de Jellyfin et de l'historique récent) passait pour manquant.
  `_list_torrents_or_none` distingue « injoignable » (`None`) de « vide » ; le cycle des séries
  liste Transmission une fois par cycle (avant : une fois par série) et n'envoie rien s'il ne
  répond pas ; une recherche libre de série est reportée au cycle suivant. Les films le
  faisaient déjà (`listing_failed`).
- v0.13.3 — correctifs d'un audit du dépôt (#54) : un invité ne peut plus surveiller une œuvre
  (route `/discover/library/add` retirée) ; seul l'admin supprime des fichiers, par infohash
  (`/downloads/{info_hash}/delete`, les ids Transmission changent au redémarrage) ;
  `list_torrents` ne demande que les champs lus (`_LIST_FIELDS`) ; scan du disque des séries
  retiré (le conteneur ne monte pas les disques) ; l'historique ne pousse plus dehors les envois
  (`Collection.trim(keep_if=…)`, seule mémoire « déjà envoyé » d'une recherche libre) ;
  `web/watching.py` + `watched_badge.html` pour « ajouté à la surveillance » (titre échappé).
- v0.13.2 — constaté en production : saison 1 de *Dexter: Resurrection* téléchargée en double.
  Elle était déjà là avant le suivi (jamais dans `grabbed`), seul Jellyfin le savait ; au
  redémarrage du NAS, Jellyfin répondait 503, `owned()` (résilient) rendait `{}` et la saison
  passait pour manquante. `JellyfinClient.owned_or_none` / `episodes_or_none` distinguent
  « injoignable » (`None`) de « vide » ; Jellyfin activé mais injoignable ⇒ le cycle des séries
  n'envoie rien (série par série si seuls ses épisodes échouent) et aucun film déjà envoyé n'est
  relancé. `owned()` reste résilient pour les pages web.
- v0.13.1 — constaté en production sur 4 recherches réelles : le repli « mots collés » ne vaut
  plus que pour une requête de plusieurs mots (« dune » trouvait « D'une ») ; en catégorie
  « Tout », les résultats `Category.OTHER` (musique, livres, jeux, X) comptent comme hors sujet.
- v0.13.0 — recherche manuelle plus propre : `relevance.is_on_topic` masque par défaut les
  releases dont le nom ne contient pas tous les mots de la recherche (accents, articles,
  `SxxEyy` et résolution ignorés, synonymes de chiffres, « Spider-Man » = « Spiderman ») ou
  datées à plus d'un an de l'année demandée ; bandeau « N résultats hors sujet masqués —
  Afficher » (`show_all=1`). Filtres → cases « Trackers » (`tracker=…`, aucune case = tous) :
  seuls les trackers cochés sont interrogés (`search(..., only=...)`).
- v0.12.4 — dossier d'une série **non suivie** (envoi manuel, recherche libre auto) :
  `series_folder.find_release_folder` cherche la série par nom dans Jellyfin
  (`JellyfinClient.series_list` : nom, titre original, année, dossier, épisodes ; `_series_matches`),
  copie la plus fournie, puis Transmission (listé une fois par recherche) ; une release datée
  n'entre jamais dans une série d'une autre année (±1 an) ; deux homonymes ⇒ l'année exacte
  tranche, sinon dossier par défaut (Transmission compris, jamais de pari). Rien n'est retenu.
  Une recherche libre d'une série **suivie** passe par `choose_series_folder`. Limites : release
  sans année d'un remake absent de Jellyfin (rejoint l'original), intégrales sans SxxEyy.
  Vérifié sur la production : 314/314 releases simulées dans le bon dossier.
- v0.12.3 — `JellyfinClient.series_paths` interroge `/Users/{id}/Items` d'un utilisateur actif
  qui voit **toutes** les bibliothèques (un admin d'abord ; sinon une série invisible lirait
  « aucun dossier » et un dossier inventé serait retenu), id oublié sur erreur, repli sur
  `/Items` (comptes à 0) : sans utilisateur, Jellyfin omet `RecursiveItemCount`, les deux dossiers
  de *Tulsa King* comptaient 0 et le plus petit (premier par nom) était choisi.
- v0.12.2 — dossier des séries (`library/series_folder.py`) : constat en production, la saison 9
  de *Rick et Morty* rangée dans `Rick et Morty/` (titre TMDB français) à côté de
  `Rick.and.Morty/` ⇒ deux séries dans Jellyfin (un dossier = une série). Une série suivie va
  désormais dans le dossier où elle vit déjà : celui que Jellyfin connaît pour son id TMDB
  (`JellyfinClient.series_paths`, chemin traduit par la fin comme la ligne « Dossiers », le plus
  fourni s'il y en a deux ; requête à part `series_paths`, `None` si injoignable), qui prime sur
  le dossier retenu (`WantedSeries.folder`) ; puis un torrent de la série dont le dossier porte
  aussi son nom (non retenu) ; sinon `Titre/` pour une série déjà servie (ancien code) ou
  `Titre (Année) [tmdbid-N]`. Un dossier n'est retenu qu'**après un envoi réussi**, et un dossier
  inventé seulement si Jellyfin a vraiment répondu : une panne ne doit jamais figer un doublon.
  Surveillance et envois manuels rattachés à une série suivie ; pas les recherches libres (pas
  d'id TMDB) ni une bibliothèque Anime à dossier distinct (seul le dossier Séries est consulté).
- v0.12.1 — Découvrir : le menu des genres (rechargé au chargement) héritait du `hx-target`
  du formulaire et remplaçait la zone des résultats ; tout `hx-get` dans un formulaire htmx doit
  avoir son propre `hx-target` (test dans `test_discover_more.py`).
- Chantier 14 — purge patiente (v0.12.0, spec
  `docs/superpowers/specs/2026-11-15-chantier14-purge-patiente-design.md`) : constat en
  production, 6 releases de *Primetime* brûlées en 6 jours (port entrant fermé + purge à 2 h).
  - `TorrentInfo.tracker_seeders` (max des `seederCount >= 0` des trackers, `None` si inconnu).
    Un torrent à 0 % dont le tracker annonce des sources n'est purgé qu'après
    `max(stalled_hours, 24 h)` (`SOURCES_PATIENCE`) : le problème vient alors de chez nous.
    Le disjoncteur compte ces torrents quand même (« suspects », patience ignorée) : une panne
    VPN laisse en place les sources du dernier scrape.
  - Après une purge, l'œuvre est démarquée via la **cible du registre des envois**
    (`movie:N`, `tv:N`) — le titre du tracker et le nom Transmission diffèrent souvent, et le
    film restait « acquis » 48 h (`regrab_hours`) puis repartait en double liste noire. Les titres
    restent en repli. Le film n'est démarqué que s'il est encore acquis par **cette** release
    (`grabbed_title` = titre du registre) ; la liste noire reçoit aussi le titre du tracker
    (trackers sans infohash).
  - Panneau d'état : ligne « Port entrant » (`TransmissionClient.port_open`, RPC `port-test`).
- Chantier 13 — espace disque (v0.11.0, spec
  `docs/superpowers/specs/2026-11-15-chantier13-espace-disque-design.md`) :
  - `TransmissionClient.free_space(path)` (RPC `free-space`) : dossier de session si `None`,
    remonte au parent existant (dossier de série pas encore créé), `None` si inconnu, jamais
    d'exception ni d'attente par parent quand Transmission est injoignable. TorrSearch ne monte
    pas les disques : seul Transmission les mesure.
  - `monitor/diskspace.py` : `DiskBudget` (un par passage du runner, partagé par les trois
    cycles : espace libre − envois du passage − reste à écrire des torrents non terminés, par
    dossier des réglages ; espace inconnu ⇒ on envoie), `folder_usage`, `low_folders`,
    `format_bytes`. Transmission ne réserve pas la place à l'ajout : ne jamais revenir à une
    simple mesure avant chaque envoi. Seuil `LibraryConfig.min_free_gb` (**50 Go par défaut**,
    `0` = désactivé), réglable dans le profil.
  - Films, épisodes et recherches libres auto : envoi reporté (journal « Espace disque
    insuffisant… ») si `libre − taille < seuil` ; **rien dans l'historique** (sinon `seen_keys`
    ne retenterait jamais la release). Ligne « Disques » du panneau d'état, notification
    « Disque presque plein » une fois par jour (`DailyNotice` du runner), avertissement dans le
    message d'un envoi manuel (jamais bloqué). Pas de repli sur une release plus petite ; une
    œuvre refusée attend sa prochaine recherche ciblée (ou « Vérifier maintenant »).
  - Retrait automatique de l'ancienne copie après PROPER/upgrade : écarté (upgrades désactivés en
    production, aucun PROPER/REPACK jamais pris).
- Chantier 12 — mises à jour sûres (v0.10.2, spec
  `docs/superpowers/specs/2026-11-15-chantier12-mises-a-jour-sures-design.md`) : toutes les
  dépendances figées dans `requirements.txt` (`uv pip compile --universal`, contraintes de la CI
  et du Dockerfile ; la CI échoue si le lock ne suit plus `pyproject.toml`), job CI `docker` qui
  construit et démarre l'image (`/healthz`) sur chaque PR, Dependabot (pip, actions, Docker).
- v0.10.1 — la page Activité ne lance plus de scan Jellyfin : elle en déclenchait un par torrent
  terminé après chaque redémarrage de l'app ou de Transmission (ids gardés en mémoire). Le moteur
  de surveillance, qui tourne toujours, fait un seul scan par cycle (`run_jellyfin_refresh`).
- Chantier 11 — Claude branché sur TorrSearch (v0.10.0, spec
  `docs/superpowers/specs/2026-11-02-chantier11-claude-mcp-design.md`) :
  - Serveur MCP distant (`torsearch/claude/`) sur le SDK officiel `mcp` 2.x (`MCPServer`),
    Streamable HTTP en JSON, sans état. Actif seulement si `TORSEARCH_PUBLIC_URL` est défini
    **et** l'authentification activée (sinon `/mcp` répond 503).
  - 8 outils en français (`server.py`) : `chercher_oeuvre`, `chercher_releases` (fiches
    `cards.py` : codec, HDR/DV, 10 bits, groupe, poids par épisode, verdict du profil, id opaque
    du `ResultCache`), `telecharger` (`library/sending.py`, même chemin que `/download`, inscrit
    `manual`), `suivre_serie`, `surveiller_film`, `etat_telechargements`, `etat_surveillance`,
    `profil_qualite`. Consignes de choix tirées du profil (`claude_instructions`). Plafonds :
    10 téléchargements et 30 recherches par heure (`limits.py`). Aucun outil destructif.
  - OAuth 2.1 + DCR (`oauth.py`, collection `oauth`) : consentement sur `/claude/autoriser`
    (connexion **admin**, `LoginThrottle`), jetons stockés par empreinte SHA-256, liés à
    l'empreinte du mot de passe (changement de mot de passe, rétrogradation ou suppression du
    compte = jetons morts). Réglages → Maintenance → « Acces Claude » : adresse du connecteur
    et révocation.
  - Parseur : `ParsedRelease.hdr` (`DV`, `HDR10+`, `HDR`), `bit_depth`, `group`.
  - Exposition documentée (README) : tunnel Cloudflare limité aux chemins MCP/OAuth.
- v0.9.1 — finitions de la revue du chantier 10 : le tri par pertinence retire les épisodes à
  3-4 chiffres de la requête (`S01E1089`) ; `/download` ne tombe plus en 500 si l'inscription au
  registre échoue et retombe sur l'infohash du résultat en cache ; un `transmission.remove` en
  échec ne blackliste, ne démarque ni n'oublie rien ; le disjoncteur de purge (`PurgeBreaker`)
  reste enclenché jusqu'à un cycle sans candidat, avec un rappel quotidien ; tests du repli
  `hashString` et du refus cross-site de `POST /settings/blacklist/remove`.
- Chantier 10 — purge sûre (v0.9.0, spec `docs/superpowers/specs/2026-11-01-chantier10-purge-sure-design.md`) :
  - Constat en production : la purge des torrents « bloqués » supprimait (données comprises) des
    torrents ajoutés à la main, même surveillance désactivée, et sur de simples avertissements
    du tracker. Voir règle §6.9.
  - Registre des envois `monitor/grabs.py` (collection `grabs`, clé = infohash Transmission en
    minuscules, `origin` `auto`/`manual`) : écrit par les trois cycles (`auto`) et `/download`
    (`manual`, jamais purgé) ; une entrée `manual` ne redevient jamais `auto`. Amorcé une fois
    depuis l'historique (grabs non manuels avec infohash).
  - `TransmissionClient.add()` renvoie `AddedTorrent(id, info_hash)`.
  - Purge dans `monitor/stalled.py` : surveillance active, entrée `auto` du registre dont la
    date colle (±15 min) à l'ajout Transmission (un doublon renvoie le torrent existant, plus
    ancien), statut `downloading` seulement, âge ≥ `stalled_hours`, plus aucune donnée reçue,
    puis 0 % **ou** `tracker_forgot_torrent()` (« unregistered », « not registered »…, jamais
    `error_code == 3`). Plus de 3 candidats
    (`MAX_PURGES_PER_CYCLE`) → aucune purge + notification « Purge suspendue » (`DailyNotice`,
    une fois par jour) ; le disjoncteur (`PurgeBreaker`, tenu par `MonitorRunner`, en mémoire)
    reste enclenché tant qu'un cycle trouve des candidats et ne se réarme qu'après un cycle
    sans aucun candidat. Si `transmission.remove` échoue, rien d'autre ne change.
  - Réglages → Maintenance → « Liste noire » : liste + « Retirer » (`POST /settings/blacklist/remove`).
  - `parse_episodes` et le marqueur de `parse_release` lisent les épisodes à 3-4 chiffres (`S01E1089`).
- Chantier 9 (v0.8.0) :
  - Découvrir : raccourcis Tendances / Bientôt au cinéma (`TmdbClient.upcoming`, région FR) /
    Pour toi (`recommendations` des 3 derniers ajouts, sans ce qui est déjà surveillé, demandé
    ou dans Jellyfin) et filtres type + genre (`genres`, mis en cache) + année (`discover`).
    Cartes partagées dans `partials/media_cards.html`.
  - Abonnement iCal : `/calendar.ics?token=…` (route publique de l'auth, protégée par un jeton
    gardé en base, collection `app_secrets`, régénérable par l'admin) → `library.calendar.build_ics`.
    Lien affiché à l'admin seulement, en `https://` si `X-Forwarded-Proto: https` (proxy TLS).
  - Clés des trackers masquées aux membres : voir règle §6.8.
  - Tests de contrat `tests/test_transmission_contract.py` sur de **vrais** `transmission_rpc.Torrent`
    (champ absent = `KeyError` géré par `_field`, `hash_string` au lieu de `hashString` obsolète).
- v0.7.1 — affichage téléphone : `html, body { overflow-x: clip }` + `overflow-wrap: anywhere`
  sur `main` (un nom de release ne peut plus élargir la page ni repousser la barre du bas hors
  écran), historique et canaux de notification sur plusieurs lignes, menus déroulants opaques
  (les opacités Tailwind hors palier de 5, ex. `/98`, ne génèrent aucun CSS — testé), bandeau
  Surveillance en `z-30`, marges `safe-area-inset-bottom` pour l'iPhone.
- Chantier 8 — ménage (v0.7.0), page `/downloads/cleanup` (admin, lien « Menage » sur
  Activité ; `library/cleanup.py`, `web/cleanup_routes.py`) :
  - Doublons dans Transmission : même film (titre **et** année) ou épisodes qui se recouvrent
    (pack de saison inclus). Copie gardée proposée : terminée, meilleure langue, meilleure
    résolution, plus gros fichier ; un pack plutôt que ses épisodes. Suppression **avec les
    fichiers**, après confirmation ; le serveur refuse de vider un groupe.
  - Torrents en erreur regroupés par message (masqué par `redact()`) : « Arrêter » ou
    « Retirer » de Transmission en gardant les fichiers.
  - Prudence (revue) : sélection par `info_hash` (les ids Transmission changent au
    redémarrage), seules les copies terminées sans erreur justifient une suppression, jamais
    de regroupement pour parties de saison/intégrales/trilogies/bonus/versions longues ni
    entre années différentes (séries comprises), copies de même nom jamais supprimables
    (fichiers partagés), et `removal_is_safe` vérifie côté serveur que tout reste couvert.
    Les avertissements tracker (`error_code == 1`) ne sont pas listés comme erreurs.
  - `4KLight` reconnu comme 2160p par le parseur.
- Chantier 7 — qualité des choix (v0.6.0) :
  - Profil : `accept_vostfr` (vrai par défaut) et `exclude_words` (mots/expressions entiers,
    ex. « stv ») → `decision.ReleaseRules`, appliqué aux films, séries et remplacements.
  - Packs multi-saisons lus par `parse_episodes` (`S01-S05`, `S01 a S28`, `Saison 1 a 6`,
    `S01.S02`) : couverture et poids par épisode corrects.
  - Panneau d'état : ligne « Dossiers » (`health.folder_covered`, `JellyfinClient.library_folders`)
    qui signale un dossier de téléchargement hors des bibliothèques Jellyfin ; les chemins sont
    comparés par la fin (montages différents selon le conteneur).
- v0.5.1 : « Vérifier maintenant » ne bloque plus la page — la route appelle
  `MonitorRunner.run_soon(force=True)` et répond tout de suite (la boucle de fond fait le
  cycle, l'historique se rafraîchit seul) ; `_loop` efface l'événement de réveil **avant**
  le cycle, sinon un réveil reçu pendant un cycle était perdu. Bouton `hx-disabled-elt`.
- Chantier 6 — rangement et garde-fous (v0.5.0) :
  - Chaque film va dans `Titre (Année) [tmdbid-N]/` sous le dossier Films
    (`episodes.build_movie_download_dir`, « : » → « - »), reconnu tel quel par Jellyfin.
  - Téléchargement manuel (`/download`) : `library/linking.py` range la release comme la
    surveillance (dossier film ou `Série/Saison XX`) et, si elle correspond à une œuvre
    surveillée, la marque acquise + entrée d'historique (source « manuel »).
  - Plafonds de taille du profil : `max_movie_gb` et `max_episode_gb`, **0 par défaut = sans
    limite** (opt-in) ; un pack de saison est jugé au poids moyen par épisode
    (`decision._episode_count`, saison de 10 épisodes par défaut sans TMDB).
  - Dossiers : sans dossier configuré, `None` (dossier par défaut de Transmission, qui refuse
    les chemins relatifs) ; l'année d'un film n'est gardée que si c'est `AAAA` et le nom
    entier est re-nettoyé (pas de traversée via une année saisie par un utilisateur).
- Correctifs v0.4.1 (constatés en production) :
  - `transmission-rpc` 7 expose `added_date` (pas `date_added`) : la date d'ajout était
    toujours vide, donc la purge des torrents « bloqués » supprimait (données comprises) et
    mettait en liste noire des torrents tout juste ajoutés. Désormais un torrent d'âge inconnu
    ou plus jeune que `stalled_hours` n'est jamais purgé, erreurs comprises.
  - Film « absent de Jellyfin » après `regrab_hours` : relancé seulement s'il n'est plus dans
    Transmission (gros téléchargement en cours, fichier hors bibliothèque Jellyfin).
  - Couverture des saisons au coût par épisode + retrait des releases redondantes (plus de
    pack + épisodes isolés pour les mêmes épisodes).
  - Logs de l'app de nouveau dans `docker logs` (handler console avec `redact()`).
  - v0.4.2 : une purge retire aussi la release de l'historique (`MonitorHistory.remove_where`,
    `_same_release`) — sinon elle comptait comme « en cours » pendant `regrab_hours` — et
    démarque tous les épisodes d'un pack de saison purgé.
- Chantier 5 — surveillance sobre, calendrier et exploitation (v0.4.0, spec
  `docs/superpowers/specs/2026-10-29-chantier5-surveillance-sobre-et-confort-design.md`) :
  - Limite de fréquence par tracker (`indexers/throttle.py`) : une requête à la fois, délai
    minimal `search.min_interval_seconds` (2 s), pause après HTTP 429 (`RateLimited`). Les
    throttles vivent dans `AppContext` et survivent aux changements de réglages.
  - Synchro RSS : `SearchService.recent()` lit le flux de chaque tracker une fois par cycle ;
    les œuvres dont la recherche ciblée n'est pas due sont comparées au flux.
  - Planification (`monitor/schedule.py`, collection `search_schedule`) : film 6 h puis 24 h,
    série 1 h / 6 h / 24 h selon l'âge de l'épisode manquant (`TmdbClient.air_dates`),
    recherche libre 6 h. Chaque passage enregistre une **signature d'état** (statut, épisodes
    acquis, requête) : Regrab, ré-ajout ou démarquage rendent l'œuvre due tout de suite.
    Flux vide ⇒ tout est dû ; un tracker absent du flux (pas de RSS) garde une recherche
    ciblée à chaque cycle (`rss_less_trackers`, `search(..., only=...)`). « Vérifier
    maintenant » = `run_once(force=True)`.
  - PROPER/REPACK (même résolution, même groupe, ≤ 14 j) et upgrades d'épisodes pris il y a
    ≤ 30 j, meilleur candidat d'abord (`decision.replacement_reason`, `select_series_replacements`).
  - Calendrier `/calendar` (`library/calendar.py`, `TmdbClient.release_date`).
  - Demandes « Disponible » (`RequestStatus.AVAILABLE`) + notification, via `owned()` Jellyfin.
  - Réglages en onglets (`data-settings-tab` / `data-settings-panel`, ancre d'URL), page
    `/account` (changement de mot de passe, empreinte de session renouvelée).
  - Sauvegarde `/settings/backup` (`Database.backup_to`), journal `/settings/journal`
    (`logbuffer.MemoryLogHandler`, 500 lignes INFO+, `redact()`), `/healthz` public +
    `HEALTHCHECK` Docker, `.session_secret` rangé à côté de la base (`/data`).
- Diagnostic et validation stricte de l'authentification Torznab (v0.3.21) :
  - Détection précoce des clés API invalides, expirées ou erronées : validation systématique par une requête authentifiée (`t=search&limit=1`) dans le test de connexion, évitant le faux positif « OK » sur les trackers (comme C411) qui répondent 200 à `t=caps` de manière publique sans authentification.
  - Message clair et explicite dans l'interface Réglages et la page d'état : `Clé API refusée (Invalid API Key) : vérifiez votre clé API dans votre profil`.
  - Gestion améliorée des erreurs XML d'API Torznab (`<error code="..." description="...">`) et logs préventifs en cas de refus d'authentification lors des recherches.
- Classement intelligent par pertinence et entrelacement multi-trackers (v0.3.20) :
  - Tri par pertinence (« Pertinence ») actif par défaut lors d'une recherche, combinant correspondance exacte ou partielle du titre, correspondance de l'année (ex. 2024), saison/épisode (ex. S01), synonymes numériques (ex. 2 / Part Two / II), langue (MULTI/VFF > VF > VOSTFR) et pénalisation sévère des sources dégradées (CAM/TS/TC/SCR).
  - Entrelacement automatique des résultats de tous les trackers : évite d'afficher en bloc tous les torrents du premier tracker puis ceux du second (particulièrement quand les seeders valent 0 ou sont égaux).
  - Préservation des options de tri classiques dans l'UI (Seeders, Taille, Date, Nom).
- Remplacement complet de « Bibliothèque » par le tableau unifié « Surveillance » :
  - Suppression de tout onglet ou référence à « Bibliothèque » dans la navigation (desktop & bottom bar mobile tactile).
  - Redirection automatique et fluide de `/library` vers `/surveillance`.
  - Liens de retour sur les fiches de détail (Films et Séries) pointant directement vers `/surveillance` (« Retour à la surveillance »).
  - Profil de qualité des téléchargements automatiques renommé « Surveillance (profil de qualité) » dans les réglages.
- Tableau de bord Surveillance unifié et visuel :
  - Centralisation de toutes les œuvres sous surveillance (Films en attente ou téléchargés, Séries suivies avec compteur d'épisodes acquis, Recherches libres par mot-clé).
  - Affichage direct des affiches (posters TMDB), badges dynamiques d'état (« En attente », « Téléchargé » avec nom de release, « Suivi actif » avec progression), intégration Jellyfin en direct.
  - Filtres fluides instantanés (Tous, Films, Séries, Recherches, Historique).
  - Bandeau de contrôle du robot avec indicateur en direct (pulsé), bouton « Vérifier maintenant », réglage de l'intervalle et ajout rapide de recherche libre.
  - Dans l'onglet Découvrir et les fiches détail, remplacement du libellé ambigu « Bibliothèque » par un bouton clair « Surveiller la sortie » avec badge dynamique « En surveillance ».
  - Activation automatique de la surveillance globale et réveil immédiat du runner d'auto-grab dès l'ajout d'un film ou d'une recherche surveillée.
- Indicateur en direct de dernière vérification avec badge pulsé et rafraîchissement automatique silencieux de l'historique sur l'onglet Surveillance.
- Protection anti-doublon d'épisodes multi-couches :
  - Détection Transmission en direct (interrogation temps réel des torrents actifs ou terminés pour ne jamais renvoyer un épisode déjà en cours ou fini).
  - (Le scan du dossier de destination a été retiré : TorrSearch ne monte pas les disques, c'est Jellyfin qui dit ce qui est présent.)
  - Verrouillage asynchrone strict (`asyncio.Lock` dans `MonitorRunner`) empêchant les exécutions concurrentes entre la boucle automatique et le clic « Vérifier maintenant ».
  - Synchronisation bidirectionnelle entre « Recherches surveillées » et la « Bibliothèque Séries ».
  - Reconnaissance des épisodes déjà vus dans l'historique même en cas de renommage de recherche (ex. `Lanterns 2026` vs `Lanterns`).
- Dédoublonnage d'épisodes et envoi groupé dans les recherches surveillées : récupération de tous les épisodes disponibles en un seul cycle sans attente minute par minute, et élimination des releases doublons (ex. pas de 1080p + 2160p pour le même épisode).
- Paramètre Torznab `limit=100` pour indexer jusqu'à 100 torrents par requête au lieu des 20 par défaut.
- Gestion fine des séries & saisons acquises : possibilité de marquer des saisons ou épisodes entiers comme déjà acquis (« Marquer saison acquise », « Tout marquer acquis », « Démarquer » ou coche par épisode) afin de ne surveiller et télécharger que les saisons suivantes (ex. reprendre à la saison 6) sans re-télécharger l'existant.
- Bouton « Ne plus suivre » présent directement sur les fiches séries pour désabonner en 1 clic.
- Bouton « Vider l'historique » dans l'onglet Surveillance.
- Arborescence automatique des séries (Chantier 4) : classement automatique dans `Dossier_TV / Nom_Série / Saison XX /` directement à la racine ou dans le dossier Transmission, création récursive des dossiers, idéal pour Jellyfin / Plex.
- Surveillance avec déclenchement immédiat (bouton « Vérifier maintenant »), case d'activation stylée et réveil instantané du timer (`runner.wake()`).
- Diagnostic intelligent des indexeurs Torznab (détection des réponses HTML au lieu de XML, avec recommandation d'ajouter `/api/` ou `/api/torznab`).
- Interface entièrement responsive mobile (Barre de navigation tactile basse "Bottom Bar" avec menu popover pour les réglages/demandes, cartes de résultats fluides sans débordement horizontal, défilement d'onglets au doigt, affiches adaptées).
- Recherche multi-trackers Torznab (parallèle, dédoublonnage, filtres, tri).
- Découverte TMDB (tendances films & séries séparées, recherche par titre, affiches, redirection vers recherche tracker, ajout direct en bibliothèque avec feedback instantané, fiche détail modal avec synopsis complet).
- Fiches détaillées **Films** (`/movies/{tmdb_id}`) et **Séries** (`/series/{tmdb_id}`) : vue modale ou pleine page, synopsis, casting, genres, statut Jellyfin, release téléchargée, boutons de recherche 1-clic par qualité (Tous, 1080p, 4K, Remux) ou par épisode/saison, bouton de remplacement (« Regrab »).
- Bibliothèque **Films** (≈ Radarr-lite) et **Séries** (≈ Sonarr-lite) avec surveillance en tâche de fond et téléchargement automatique.
- Suivi des téléchargements & Vue **Activité** (Chantier 3) : débits globaux, filtres par statut (Tous, En cours, Terminés, Actifs, En pause) avec compteurs en direct, barres de progression par release, ETA restant, nombre de pairs, statuts en français, pause/reprise, suppression avec ou sans données, scan Jellyfin immédiat ou automatique à 100%.
- Détection d'échec & Bascule automatique (Torrent Stalled Fallback) : détection des torrents bloqués (0% et 0 pairs après délai configurable `stalled_hours`, ou erreur Transmission), purge du torrent, mise en liste noire (`Blacklist`) SQLite, démarquage bibliothèque et relance automatique de la surveillance pour saisir la release candidate suivante.
- Moteur de décision intelligent (chantier 2) : analyseur de release, classement MULTI/VFF/VOSTFR,
  rejet des sources dégradées (CAM/TS/TC), double recherche titre français + original TMDB,
  minimisation du nombre de releases pour couvrir les saisons/séries, liste noire SQLite.
- Intégration Jellyfin (alerte de disponibilité unitaire ou multi-titres/franchises dès la recherche manuelle, badge « Dans Jellyfin »,
  bouton Lire direct, scan après téléchargement).
- Autonomie locale complète des assets (Zéro CDN) : Tailwind, Tabler Icons et HTMX servis localement depuis `/static/`, sans dépendance externe.
- Multi-utilisateur (admin / membre / invité) + file de demandes validée par l'admin.
- Notifications (Discord, ntfy, Telegram, webhook).
- Réglages entièrement dans l'UI, dont un **panneau « État des connexions »**.
- Durcissement sécurité (chantier 1, voir §7).

## Premiers chantiers

**Chantier 2 — moteur de décision (terminé en v0.3.0)** : auto-grab fiable.
- Analyse des noms de release (`parser/release.py` : titre, année, SxxEyy, résolution, source, langue, codec).
- Vérification que la release correspond au titre (`search/matcher.py` : rejet des faux-positifs et des suites).
- Double recherche TMDB avec titre français + titre original.
- Profil qualité avec priorités linguistiques (MULTI/VFF > VF/VFQ > VOSTFR, rejet VO pure) et rejet automatique des sources dégradées (CAM/TS/TC/SCR).
- Minimisation gloutonne du nombre de releases pour couvrir les saisons de séries (`search/decision.py`).
- Liste noire SQLite persistante (`library/blacklist.py`) pour éviter de re-télécharger des releases mortes ou échouées.
- Détection et alerte visuelle de disponibilité Jellyfin dans la recherche manuelle.

**Chantier 3 — suivi des téléchargements (terminé en v0.3.7)** :
1. **Mémorisation de l'infohash** : stockage du hash Transmission (`info_hash`) lors du grab (films et épisodes).
2. **Statuts en direct / Vue Activité** : polling HTMX avec onglet Activité interrogeant Transmission (statuts en français, filtres avec compteurs, %, débits, ETA, pairs).
3. **Détection d'échec & bascule** : détection des torrents bloqués (0% / 0 pairs après `stalled_hours` ou erreur) → suppression du torrent, ajout à la `Blacklist` SQLite, démarquage bibliothèque et relance automatique de l'auto-grab.
4. **Rafraîchissement Jellyfin ciblé** : scan Jellyfin manuel ou automatique dès qu'un torrent atteint 100%.

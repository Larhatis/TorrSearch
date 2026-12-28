# Plan — chantier 27, sauvegarder et chercher les suites sans y penser

Spec : `docs/superpowers/specs/2026-12-29-chantier27-taches-de-fond-design.md`. Exécution directe dans la session,
test rouge d'abord, une revue finale.

1. `settings/autobackup.py` : `AutoBackup` (copie du jour, contrôle, rotation, liste des copies).
2. `upkeep.py` : `Upkeep`, boucle démarrée par le `lifespan` ; sauvegarde du jour, notification d'échec, analyse
   hebdomadaire. `TORSEARCH_BACKUP_DIR` dans `main.py`.
3. Réglages → Maintenance : liste des copies, téléchargement, restauration par nom (`_restore` prend un chemin).
4. `library/completion.py` : `SagaGap.sequels`, `newest`, suites récentes en tête ; `GET /discover/complete/summary` et la
   ligne « La suite est sortie » dans Découvrir et Surveillance.
5. Tests, ruff, mypy, navigateur, CHANGELOG, AGENTS, README, `.env.example`, version 0.28.0.

Cas à surveiller : dossier non accessible en écriture, app jamais configurée (rien à sauvegarder), nom de copie
forgé dans l'URL, ancien rapport sans ces dates, Jellyfin qui démarre après l'app.

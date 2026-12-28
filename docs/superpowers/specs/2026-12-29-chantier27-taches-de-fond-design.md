# Chantier 27 — sauvegarder et chercher les suites sans y penser

## Constat

- **Sauvegarde** : elle ne se fait qu'en cliquant sur « Télécharger ». En production, les seules copies sont
  celles faites à la main avant chaque mise à jour, dans le dossier de la base elle-même.
- **Suites** : la page « Compléter » (chantier 18) trouve les nouvelles saisons des séries non suivies et les films
  manquants des sagas, mais seulement si on l'ouvre. En production, elle ne l'a jamais été.

## Approches envisagées

1. **Une tâche de fond commune** (`upkeep.py`), à part de la surveillance (retenue) : elle tourne même quand la
   surveillance est en pause, et un cycle de recherche long ou en échec ne la retarde pas.
2. **Dans le cycle de surveillance** : rien à ajouter, mais surveillance coupée = plus de sauvegarde.
3. **Une tâche cron sur la machine** : à installer à la main, contraire au « tout se règle dans l'interface ».

## Règles

**Sauvegarde automatique**

- Une copie par jour, à la première vérification après minuit (toutes les 10 min), 7 gardées :
  `torsearch-auto-AAAAMMJJ.db` dans `sauvegardes/`, à côté de la base, ou dans `TORSEARCH_BACKUP_DIR`
  (un autre disque : une copie sur le même disque disparaît avec lui).
- La copie est relue comme le ferait « Restaurer » avant de compter. Illisible ou impossible à écrire : elle est
  jetée, **aucune ancienne copie n'est supprimée**, et une notification part une fois par jour.
- Seuls les fichiers à ce nom exact sont supprimés, jamais une autre sauvegarde du dossier.
- Réglages → Maintenance liste les copies ; chacune se télécharge ou se restaure, avec les mêmes contrôles
  qu'un fichier envoyé (chantier 24). Administrateur seulement : une copie contient les clés API.

**Suites**

- L'analyse de « Compléter » se relance seule quand la dernière a 7 jours (1 jour si des œuvres
  n'ont pas pu être vérifiées). En cas d'échec, le résultat précédent reste et un nouvel essai a lieu après 6 h.
- Découvrir et Surveillance affichent une ligne « La suite est sortie : … » (admin) qui mène à la page. N'y
  figurent que les épisodes **après** le dernier possédé et les films de saga sortis **après** le plus récent
  possédé, s'ils ont **moins d'un an**, du plus récent au plus ancien. Essai sur la production : 64 suites en tout,
  dont des films de 1983 ; les citer toutes cacherait la nouvelle. Le reste est sur la page.
- La page classe les suites de la plus récente à la plus ancienne. « Ignorer » les retire aussi de la ligne.
- Rien n'est jamais ajouté sans clic, et aucune notification n'est envoyée.

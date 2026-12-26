# Chantier 24 — restaurer une sauvegarde depuis Réglages

## Constat

Réglages → Maintenance télécharge une copie de la base, mais la remettre en place demandait d'arrêter le
conteneur et de remplacer `torsearch.db` à la main.

## Approches envisagées

1. **Remplacer le contenu de la base, app en marche** (retenue) : une seule transaction, pas de
   redémarrage ; les stores lisent la base à chaque appel, seule la config est à recharger.
2. **Remplacer le fichier et redémarrer** : l'app ne peut pas relancer son conteneur elle-même de façon
   sûre, et le fichier WAL ouvert rend l'échange fragile.
3. **Fusionner sauvegarde et base actuelle** : résultat difficile à prévoir.

## Règle

Réglages → Maintenance : choisir un fichier, « Restaurer », confirmer. Administrateur seulement.

- **Contrôle avant d'écrire** : base SQLite intacte, table `documents`, chaque document relu avec son
  modèle, au moins un administrateur s'il y a des comptes, 50 Mo au plus. Un refus ne change rien.
- **Copie de sécurité** de la base actuelle à côté d'elle : `torsearch-avant-restauration-<date>.db`.
  Si elle échoue, rien n'est restauré.
- **Jamais pendant un cycle de surveillance** : l'app demande de réessayer. Le cycle suivant attend.
- **Surveillance en pause ensuite** : une vieille sauvegarde ne connaît pas les œuvres supprimées depuis
  et les retéléchargerait. Un bandeau le dit et renvoie vers la page Surveillance.
- **Non restaurés** : les accès Claude (`oauth`, un accès révoqué redeviendrait valable) et l'état des
  trackers en panne, qui décrit le présent.
- Les comptes sont ceux de la sauvegarde : une session dont le mot de passe diffère est déconnectée.
  Sauvegarde sans compte alors que la connexion est active : le compte de l'environnement est recréé,
  comme au premier démarrage.

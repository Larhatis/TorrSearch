# Chantier 20 — Découvrir aide à choisir

## Constat

Une carte de Découvrir n'a qu'une affiche, un titre et une année ; la fiche, un synopsis. Il faut
sortir de l'app pour savoir si l'œuvre est bonne, et chaque liste s'arrête à 20 titres.

## Ajouts (tout vient de TMDB)

- **Note** sur les cartes et les fiches, à partir de 10 votes (en dessous, elle ne veut rien dire).
- Sur les fiches (fenêtre de Découvrir, film, série) : **durée** (par épisode pour une série),
  **bande-annonce** (lien YouTube, française d'abord) et **plateformes françaises** incluses dans un
  abonnement ou gratuites ; ni location ni achat. « Aucune plateforme » n'est affiché que si TMDB a
  répondu. Mention « JustWatch » exigée par TMDB. Un seul appel (`append_to_response`).
- **« Voir plus »** sous les tendances, les sorties, les filtres et la recherche :
  `GET /discover/more` ajoute 20 cartes à la grille. « Pour toi » reste limité.

La durée et les plateformes ne sont pas dans les listes TMDB : une carte demanderait un appel de plus
chacune, elles restent donc sur la fiche.

## Recherche

Découvrir cherche films et séries séparément (`search_type`), sinon la page 2 mélangerait les deux.
La section dont le premier titre a le plus de votes passe devant (« Breaking Bad » : les séries).

## Sécurité

La clé vidéo n'est acceptée que si elle a la forme d'un identifiant YouTube. Aucun lecteur intégré.

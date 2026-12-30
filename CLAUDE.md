# STBL : repères pour Claude

Lu au démarrage par Claude Code et par les fils du projet Claude « stbl » : c'est la mémoire commune aux deux.
Il ne contient que ce que le code et la doc ne disent pas d'eux-mêmes. Dépôt **public** : ni nom de manager,
ni donnée personnelle, ni secret ici.

## Le projet

Aide à la décision pour une ligue Yahoo NBA en Rotisserie (15 équipes). Python fait les calculs, Google Sheets
sert de réglages et d'affichage, le menu STBL du classeur lance les commandes sur GitHub Actions.

    menu STBL (apps_script/stbl_menu.gs) -> stbl-run.yml -> python -m scripts.run <code>
      -> onglet settings relu, base SQLite prise sur Drive -> calcul -> onglets du classeur + ligne dans runs

Où lire la suite :

- [README.md](README.md) : commandes, configuration, sources, menu, structure du dépôt
- [docs/calculs.md](docs/calculs.md) : données, z-scores, photos des sources, pertinence
- [docs/saison.md](docs/saison.md) : projection de saison, « Ce soir », dvp, mouvements, simulations, analyse
- [docs/draft.md](docs/draft.md) : assistant de draft et accès Yahoo

Vocabulaire : phases `draft`, `lt` (reste de la saison), `st` (horizon court) et `season` (stats réelles) ;
étapes d'import `draft` et `ros`. « Commish » est l'équipe de l'utilisateur.

## Travailler avec l'utilisateur

- Répondre en français, simplement. Il se sert du classeur et du menu : donner les noms de menus et d'onglets.
- Pour un changement de calcul : analyser ou simuler sur des cas réels, proposer, attendre l'accord, puis coder.
- Ne fusionner une pull request que s'il le demande, et après des tests au vert.
- Après une fusion, dire quoi relancer. Si `stbl_menu.gs` a changé, rappeler de le recoller dans
  Extensions > Apps Script ; si `doGet` ou une fonction `web*` a changé, aussi Déployer > Gérer les déploiements >
  Modifier > Nouvelle version, sinon la page garde l'ancien script.
- Ne jamais lui demander de coller un secret dans la discussion.

## Contrôles

    pip install -r requirements-dev.txt
    python -m pytest -q
    ruff check .

Les tests tournent sans réseau et sans classeur, avec `config/defaults.json`. Mettre à jour `docs/` ou le README
dans la même pull request que le comportement.

## Pièges

- **Des formules du classeur lisent des positions fixes**, notamment dans `board`. Un déplacement les casse sans
  erreur visible : ajouter les nouvelles colonnes en fin de tableau et garder les repères suivants.
  - `moves_reco` : recherches lignes 1 à 39 (en-tête ligne 9, `HEADER_ROW`, colonnes `FIXED_COLUMNS`),
    simulation à partir de la ligne 40 (`SIM_ROW`), contre-propales dessous, numérotées C1 à C5 : `board` cherche
    les numéros 1, 2, 3... dans toute la colonne A.
  - `season_reco` : « Ce soir » en ligne 6, hauteur fixe de 22 lignes (`BLOCK_ROWS`).
  - `bdd` : colonnes A et B (équipes) conservées, formules à droite des projections non touchées.
  - `board` : bloc « Moves (manual) », managers B257 / U257, effectifs B258:B270 / U258:U270, joueurs B271:B274 /
    U271:U274. La page web y écrit (`BOARD` dans `stbl_menu.gs`) ; `settings` (`Moves | Team 1` / `Team 2`) les lit
    **par formule** : ne jamais y écrire de valeur.
- **Nouvelle commande du menu** : la déclarer dans `scripts/run.py`, `stbl-run.yml` et `stbl_menu.gs`, avec le
  même libellé et dans le même ordre (un test le vérifie).
- **La base n'est renvoyée sur Drive que si la commande a `write=True`.** `season_update` ne l'a pas : ce qu'elle
  doit conserver va dans un onglet, lu puis complété à chaque lancement (`dvp_games`, `game_logs`).
- **Code retour 3 (`WARNING_RC`)** : terminé avec avertissement. Une source en panne garde ses données
  précédentes et ne bloque pas le reste.
- **Page web** : `scripts/web.py` retrouve les blocs de `season_reco` et `moves_reco` par leurs titres et en-têtes.
  En renommer un vide le bloc de la page ou la laisse sur sa version précédente (avertissement) : adapter `web.py`.
- **Nouveau réglage** : l'ajouter dans `scripts/config_sheet.py` (et `ADVANCED` s'il est rarement modifié), pour
  que « Compléter settings » le propose. L'onglet `settings` fait foi, pas les JSON locaux.
- **Accès réseau** : ESPN répond depuis GitHub Actions ; stats.nba.com et cdn.nba.com y sont bloqués. Une session
  Claude dans le cloud peut n'atteindre aucun de ces sites : vérifier alors sur un vrai lancement et dire
  ce qui n'a pas été testé.

## Décisions prises

- **Pas de phase moyen terme** : `mt` ajoutée (PR 78) puis retirée (PR 79), car aucun calcul ne l'utilisait.
- **Projections `lt` et `st` inchangées pour les joueurs libres.** Un « lt selon le rôle récent » a été écarté pour
  ne pas bousculer le système. À la place : nombre de matchs nécessaires pour être rentable (PR 98) et simulation
  à un temps de jeu supposé (`fa_sim`, PR 99 et 100).
- **Équilibre d'un échange jugé sur la valeur perçue** par les managers (stats réelles) ; mon gain reste calculé
  sur les projections (PR 81).
- **« Ce soir » se juge en points roto**, avec la mesure de l'optimiseur (`roto_scorer`). Les z-scores donnaient
  des conseils contradictoires avec les projections (PR 97).
- **DvP calculée depuis les feuilles de match ESPN** (PR 95). FantasyPros exige une connexion protégée contre les
  robots : ne pas y revenir.
- **Analyse draft / à date** : part de la rotation `GP draft` de `bdd`, pour retrouver le total de `board` (PR 85).

- **Un seul lancement « Tout rafraîchir »** pour tout ce que lit `board`, et rafraîchissement du matin vers 10 h
  (Paris), à activer dans le menu (PR 101). Déclencheur Google : la planification GitHub a des heures de retard.
- **`board` en page web, hébergée par Google** : application web Apps Script du classeur, accès « Moi uniquement ».
  Python fabrique la page (PR 104), `doGet` l'affiche ; ses boutons lancent les mêmes commandes que le menu. Écartés :
  Streamlit (veille après 12 h, publique par défaut avec un dépôt public) et Cloudflare (compte et boutons à part).
- **Page web : 9 catégories partout**, ordre FG%, 3P, FT%, REB, AST, STL, BLK, TO, PTS, pondérées par les matchs
  lt / st pour mon équipe et les joueurs reçus. La simulation part de `board`, pas de `settings`.
- **Contre-propales sous « Simuler »** : l'offre reçue d'abord, puis 5 variantes au total, mêlant l'offre complétée de
  1 ou 2 joueurs de chaque côté et l'offre avec un joueur remplacé. L'autre manager ne doit pas perdre de points, sauf
  pour compléter la liste jusqu'à 5 (signalé). Le crible sous-estime mon gain : il classe, il n'écarte pas.

## En discussion, rien de décidé

État au 29 décembre 2026. Ne pas coder ces points sans accord ; retirer d'ici ceux qui sont tranchés.

Constat de l'utilisateur : `board` contient toutes les informations utiles, mais il y a trop d'onglets et de
calculs à lancer. Le lancement unique est fait (PR 101) et la page web est décidée ; reste à trancher : ne laisser
visibles que `board` et `settings`, en masquant les autres onglets sans les supprimer.

Autres idées proposées, restées sans réponse :

- « Chercher des mouvements » avec un seul manager visé : montrer les meilleurs échanges au lieu de « aucun » ;
- décote des joueurs qui reviennent d'une longue blessure dans la valeur d'échange ;
- liste « Opportunités » : joueurs libres dont le temps de jeu vient de monter, avec le retour prévu du blessé
  qu'ils remplacent.

## Tenir ce fichier à jour

Une décision prise ou une piste écartée s'ajoute ici, dans la pull request concernée, en une ou deux lignes.
Le détail des calculs va dans `docs/`.

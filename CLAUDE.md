# Quêtes Tarkov : notes pour Claude

Réponds en français, avec des mots simples : Tuhiva n'est pas développeur.

## Le projet

Aide pour Escape from Tarkov (demande de Tuhiva le 03/12/2026) : suivi des quêtes en cours, préparation d'un raid par carte, objets « trouvés en raid » (FIR) à garder.
Faite sur le modèle de Tuhiva/budget et Tuhiva/pret-maman (écran de connexion, déploiement, design « Lagon ») : en cas de doute, regarder comment c'est fait là-bas.

Choix de Tuhiva (03/12/2026) :
- Nom « Quêtes Tarkov » (court « Tarkov »), adresses tarkov.tuhiva.fr / tarkov-test.tuhiva.fr, dépôt Tuhiva/tarkov, tuile kaki sur le portail.
- Avec des amis (groupe `tarkov` du portail) : chacun a sa progression et voit celle des autres.
- Données de tarkov.dev, mode **PvE**.
- Ses quêtes en cours arrivent par captures d'écran. Il veut les trouver déjà dans l'appli (04/12/2026) : `DEPART_QUETES` / `DEPART_FACTION` dans `server.py`, envoyées (`depart` de `GET /api/data`) à un compte admin qui n'a encore aucune quête ; la page (`mettreDepart`) les marque en cours une seule fois. Sinon : « Ajouter mes quêtes en cours » (coller les noms). Reconnaissance (`chercherQuete`) : nom exact, début, morceau, puis fautes de frappe (`procheQuete` : paires de lettres, ressemblance ≥ 0,6 et nettement devant la suivante, même numéro de partie) ; la page affiche alors « tu as écrit … vérifie ».
- Onglet Raid : liste ET plan de la carte.
- Quête terminée (07/12/2026) : la fiche montre les quêtes qui viennent de se débloquer (`state.debloquees`), avec le niveau joueur et le niveau de marchand demandés (`q.tl` = `[[marchand, 'l'|'r', valeur]]`, tiré de `traderRequirements`). Le niveau des marchands n'est pas suivi dans l'appli : on l'affiche seulement.
- Onglet Objets = liste d'achats (07/12/2026) : résumé (pièces à trouver, dont FIR, pour les quêtes en cours), puce « Cacher ce que j'ai déjà », compteur + / − par objet (`p.st`).
- Objets FIR : pour les quêtes en cours, à venir et la planque (pas le Kappa).
- Noms en français, avec le nom anglais à côté.

## Données du jeu (`app/jeu.py`)

- Source : fichiers publics `https://json.tarkov.dev/pve/{tasks,hideout,maps,traders,items}` + `_fr` / `_en` (traductions). L'API GraphQL api.tarkov.dev était en panne le 03/12/2026, d'où ces fichiers.
- Calage des plans : `maps.json` de the-hideout/tarkov-dev ; plans SVG : the-hideout/tarkov-dev-svg-maps (nettoyés par `preparer_plan` : pas de script, pas de lien externe). Pas de plan pour Lab, Icebreaker, Labyrinth.
- `construire()` fait un `jeu.json` compact (quêtes, objets utiles, cartes, marchands, planque). Le serveur le relit toutes les 12 h (`TARKOV_MAJ_HEURES`) dans un fil à part et garde l'ancien en cas d'échec. Un admin peut forcer : onglet Équipe, « Relire tarkov.dev maintenant ».
- Projection des positions sur le plan : comme le code de tarkov-dev (rotation `coordinateRotation`, `transform`, `svgBounds`).
- **Tout en français, l'anglais en sous-titre** (demande de Tuhiva, 04/12/2026) : quand tarkov.dev n'a pas de français (ou l'a laissé en anglais), `jeu.py` traduit avec `TRADUCTIONS` (texte anglais exact → français, écrit à la main) puis les règles de `traduire()` (« Hand over the found in raid item: X » avec le nom français de l'objet, « - Part N », « [PVE ZONE] »…). Nouveau texte resté en anglais : l'ajouter à `TRADUCTIONS`. Quand `jeu.py` change, le serveur refait `jeu.json` tout seul au démarrage (`jeu_plus_ancien_que_le_code`).
- **Comparé au wiki français** (escapefromtarkov.fandom.com/fr, 04/12/2026) : noms français des quêtes repris du wiki quand tarkov.dev n'en a pas (Boulot tranquille, Clé de la ville, Jusqu'au bout…). Le wiki est souvent en retard sur le jeu (objectifs d'avant la 1.0) : on garde les objectifs et les objets de tarkov.dev. Depuis le conteneur, fandom est bloqué : passer par le navigateur de Tuhiva (API `/fr/api.php`).
- `tests/exemple/` : quelques quêtes et la carte Factory, pour que `tests/check.py` ne dépende pas d'internet.

## Progression des joueurs

- Un fichier par joueur `donnees/joueurs/j<empreinte>.json` (`id_joueur` = sha256 de « tarkov: » + e-mail), `{rev, nom, maj, env, data}`, copies dans `sauvegardes/` (une par 10 min au plus, 100 gardées).
- `data` : `{version:1, niveau, faction:''|'BEAR'|'USEC', q:{idQuête:{e:'a'(en cours)|'t'(terminée), o:{idObjectif:nombre}}}, pl:{idStation:niveau}, st:{idObjet:nombre en stock}}`, vérifié par `valide()`.
- `PUT /api/progression` avec `rev` (409 si modifié ailleurs : la page rejoue ses modifications). Chacun n'écrit que la sienne ; `GET /api/data` renvoie celles de tous (sans e-mail).
- Marquer une quête en cours ou terminée marque terminées toutes celles qu'il fallait finir avant.

## Connexion (comme le budget)

- Mode « appli » sur le VPS : `TARKOV_PORTAIL` dans les services écrits par `tarkov.sh`. Cookie `tq`, 90 jours, `donnees/sessions.json` (600). En-tête `X-Tarkov: 1` exigé pour toute écriture. Les en-têtes `Remote-*` ne sont jamais crus dans ce mode.
- **Sans `TARKOV_PORTAIL` ni `TARKOV_LOCAL=1`, le serveur refuse de démarrer.**

## Design « Lagon »

Couleurs et polices de Tuhiva/pret-maman (`--mer #0a4d68`, `--bg #EDF3F5`, `--accent #0B6E66`, `--lagon #6FD9CB`, Barlow). Téléphone : barre d'onglets blanche flottante en bas. Grand écran (≥ 900 px) : onglets dans l'en-tête, vues en deux colonnes. Icônes : viseur blanc sur bleu mer (jaunes en test).

Onglets : Quêtes, Raid, Objets, Planque, Équipe.

Onglet Quêtes (demande de Tuhiva, 04/12/2026) : rangée de têtes de marchands (`#q-marchands`, pastille = nombre de quêtes pour le filtre choisi) ; on ne voit que les quêtes du marchand touché (retenu dans le navigateur, `tq-marchand`). Pendant une recherche, tous les marchands sont montrés.

Sous le plan, bouton « Carte « … » du wiki » (demande de Tuhiva, 04/12/2026 : les cartes du wiki français gardées dans l'appli, pas un lien). Le serveur (`maj_wiki` → `jeu.wiki_cartes`) les télécharge au démarrage puis chaque semaine (`TARKOV_WIKI_JOURS`, nouvel essai 6 h après un échec) par l'API MediaWiki du wiki fandom FR : page de la carte (nom français, sinon anglais), grandes images (≥ 1000 px, « map »/« carte » d'abord), 4 par carte au plus, 200 Mo en tout, dans `donnees/jeu/wiki/` (`index.json` + images), servies par `/api/wiki` et `/api/wiki/<carte>-<n>.png`. Fenêtre `#dlg-wiki` (plein écran sur grand écran ; molette = zoom autour de la souris, clic maintenu = déplacer, double-clic = zoom ; au doigt : défilement et pincement), choix de l'image, crédit CC BY-SA avec le lien de chaque image. Si le wiki français n'a rien pour une carte : wiki anglais (`WIKI_API_EN`, nom anglais). Onglet Équipe : état des cartes du wiki, ce qui n'a pas été trouvé et pourquoi, bouton « Relire le wiki maintenant » (admin, `POST /api/admin/wiki`). En essai (`TARKOV_SOURCE_DIR`), seulement avec `TARKOV_WIKI_API` (faux wiki dans `tests/check.py`). Depuis le conteneur de Claude, fandom n'est pas joignable : le choix des images n'a pas pu être essayé sur le vrai wiki.

**Cartes du wiki mises dans le dépôt** (04/12/2026 : le serveur de test n'arrivait pas à les télécharger, Tuhiva les a envoyées) : `app/cartes/` (11 images WebP réduites à 4096 px, `cartes.json` avec titre, auteur et lien de la source). Elles passent devant celles téléchargées. Servies par `/api/cartes/<carte>-1.webp`. La mise à jour automatique n'installe que `FICHIERS` : sur le VPS, `server.py` les lit dans la copie du dépôt (`…/repo/app/cartes`, `CARTES_DIR`). Pas de carte pour Brise-glace et Terminal.

Onglet Raid, « Plan conseillé » (demande de Tuhiva, 04/12/2026), par défaut ; « Toutes les quêtes de la carte » à côté. `planRaid()` : note chaque quête en cours sur la carte (étapes ici, finie dans ce raid +3, débloque d'autres quêtes, beaucoup de tirs −2), en prend 3 ou 4 en préférant celles dont les objectifs sont proches (`PROCHE` = 60 m) ; trajet le plus court entre les étapes qui ont un point (on essaie chaque départ, puis le plus proche), étapes à moins de 60 m regroupées (« à faire en même temps »), sortie PMC la plus proche à la fin (pas les sorties Co-op). Le plan montre les numéros et le trajet en pointillés.

## Version de test : https://tarkov-test.tuhiva.fr (branche `test`)

- **tarkov.tuhiva.fr** suit `main` (service `tarkov`, port 8101, `/srv/apps/tarkov`), **tarkov-test.tuhiva.fr** suit `test` (service `tarkov-test`, port 8102, `/srv/apps/tarkov-test`).
- **Façon de travailler** : chaque changement part d'abord sur `test`. On ne met sur `main` que quand Tuhiva le demande (« mets en prod »).

## Déploiement : chaque push sur `main` part en ligne

Le VPS vérifie le dépôt chaque minute (`tarkov-update.timer`, `tarkov-test-update.timer`, clé `/root/.ssh/tarkov_deploy`). Avant l'installation : `python3 tests/check.py` (utilisateur `tarkov`) ; échec = version refusée. Serveur muet après la mise à jour = retour à la version précédente. Historique : `sudo tail /srv/apps/tarkov(-test)/deploy.log`. Seuls les fichiers de `app/` listés dans `FICHIERS` sont installés (même liste dans `tarkov.sh`, `deploy/tarkov-update.sh` et `tests/check.py`, vérifié).

Avant chaque push :
1. `python3 tests/check.py` doit afficher « Vérifications OK ».
2. Tester l'interface dans un navigateur, en largeur mobile (390 px) et sur grand écran.
3. Message de commit court, en français, qui dit ce qui change pour l'utilisateur.

`deploy/tarkov-update.sh` et `tarkov.sh` ne sont pas relancés automatiquement : dis-le à Tuhiva si tu les modifies.

## Portail

Ligne `tarkov` dans `applis.json` du dépôt Tuhiva/portail (`acces: appli`, ports 8101/8102). Changement du portail = avec l'accord de Tuhiva (pas de version de test du portail).

## Fichiers

- `app/index.html` : toute la page (HTML, CSS, un seul `<script>`).
- `app/server.py` : serveur Python sans dépendance. `app/jeu.py` : lecture des données de tarkov.dev.
- `tests/check.py`, `tests/exemple/`, `deploy/`, `tarkov.sh` (installation : services, Caddy `/etc/caddy/tarkov.caddy`, `copier-donnees`).
- **Jamais dans Git** : les données (`/srv/apps/tarkov*/donnees`).

## Polices

**Polices dans la page, plus rien chez Google** (demande de Tuhiva, 09/12/2026) : `<style id="polices">` en tête de la page, polices en `data:` (paquets npm @fontsource, licence SIL OFL, caractères latins), CSP `font-src data:`. Pas en fichiers à part, parce que la mise à jour automatique n'installe que sa liste de fichiers. La page porte un `ETag` : un téléphone qui l'a déjà reçoit 304.

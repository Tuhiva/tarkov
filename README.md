# Quêtes Tarkov

L'aide de Tuhiva et de ses amis pour Escape from Tarkov (mode **PvE**) : suivi des quêtes en cours, préparation d'un raid
(choisir la carte : quêtes faisables dans le même raid, objets à emporter comme les balises ou les objets à poser, plan),
objets « trouvés en raid » à garder pour les quêtes et la planque. Chacun a sa progression et voit celle des autres.
Noms en français, avec le nom anglais à côté.

Les données du jeu viennent de tarkov.dev (fichiers publics json.tarkov.dev, relus toutes les 12 heures par le serveur).

- Prod : https://tarkov.tuhiva.fr (branche `main`)
- Test : https://tarkov-test.tuhiva.fr (branche `test`, bandeau jaune, données séparées)
- Comptes : ceux du portail tuhiva.fr (groupe « tarkov »), avec l'écran de connexion de l'appli, comme le ferry et « Prêt de maman ».

## Comment se font les mises à jour

Le VPS regarde GitHub chaque minute.

1. Un changement est envoyé sur la branche `test` : il arrive sur tarkov-test.tuhiva.fr.
2. Quand c'est bon, `test` est fusionnée dans `main` : le changement arrive sur tarkov.tuhiva.fr.

Avant d'installer, le VPS lance `python3 tests/check.py`. Si les vérifications échouent, ou si l'appli ne répond plus, l'ancienne version reste en ligne.
Les données (sur le VPS) ne sont jamais dans ce dépôt et ne bougent pas pendant une mise à jour.

## Première installation (une seule fois, sur le VPS)

Avant : l'appli doit être dans la liste du portail (ligne `tarkov` dans `applis.json` du dépôt Tuhiva/portail, déjà installée),
et les adresses tarkov.tuhiva.fr et tarkov-test.tuhiva.fr doivent pointer vers le VPS chez OVH.

1. Créer la clé de déploiement et l'afficher :

   ```
   sudo ssh-keygen -t ed25519 -N "" -C tarkov-vps -f /root/.ssh/tarkov_deploy && sudo cat /root/.ssh/tarkov_deploy.pub
   ```

2. Sur GitHub, dans le dépôt : **Settings**, **Deploy keys**, **Add deploy key**. Coller la ligne affichée, titre « VPS », sans cocher « Allow write access ».

3. Copier le dépôt sur le VPS, installer l'appli, puis activer la mise à jour automatique :

   ```
   sudo git clone -c core.sshCommand="ssh -i /root/.ssh/tarkov_deploy -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new" git@github.com:Tuhiva/tarkov.git /srv/apps/tarkov/repo
   sudo bash /srv/apps/tarkov/repo/tarkov.sh installer
   sudo bash /srv/apps/tarkov/repo/deploy/setup-autodeploy.sh
   ```

4. Donner l'accès aux proches : onglet Administration de https://apps.tuhiva.fr (interrupteur « Quêtes Tarkov »).

## Commandes utiles sur le VPS

```
sudo tail /srv/apps/tarkov/deploy.log                     # historique des mises à jour (prod)
sudo tail /srv/apps/tarkov-test/deploy.log                # historique des mises à jour (test)
sudo bash /srv/apps/tarkov/repo/tarkov.sh etat            # tout répond ?
sudo bash /srv/apps/tarkov/repo/tarkov.sh copier-donnees  # le test repart d'une copie de la prod
```

## Essayer sur un ordinateur

```
TARKOV_LOCAL=1 TARKOV_ENV=test TARKOV_PORT=8718 TARKOV_DATA_DIR=/tmp/tarkov-donnees python3 app/server.py   # http://127.0.0.1:8718 (lit tarkov.dev au démarrage)
```

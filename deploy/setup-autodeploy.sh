#!/usr/bin/env bash
# Active la mise à jour automatique depuis GitHub, pour tarkov (branche main) et tarkov-test (branche test).
# À lancer une seule fois, après avoir cloné le dépôt dans /srv/apps/tarkov/repo :
#   sudo bash /srv/apps/tarkov/repo/deploy/setup-autodeploy.sh
# À relancer seulement si deploy/tarkov-update.sh change.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Lance ce script avec sudo"; exit 1; }
CLE=/root/.ssh/tarkov_deploy
SSHCMD="ssh -i $CLE -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
PROD=/srv/apps/tarkov TEST=/srv/apps/tarkov-test
[ -d "$PROD/repo/.git" ] || { echo "Le dépôt n'est pas dans $PROD/repo"; exit 1; }
[ -f "$PROD/app/server.py" ] && [ -f "$TEST/app/server.py" ] || { echo "Installe d'abord l'appli : sudo bash $PROD/repo/tarkov.sh installer"; exit 1; }
command -v node >/dev/null || echo "Remarque : node n'est pas installé, la vérification du JavaScript sera sautée."

git -C "$PROD/repo" config core.sshCommand "$SSHCMD"
git -C "$PROD/repo" fetch -q origin main test || { echo "Le serveur n'arrive pas à lire le dépôt GitHub : vérifie la clé de déploiement."; exit 1; }

# Une deuxième copie du dépôt pour la version de test (branche test)
if [ ! -d "$TEST/repo/.git" ]; then
  git -c core.sshCommand="$SSHCMD" clone -q --branch test "$(git -C "$PROD/repo" remote get-url origin)" "$TEST/repo"
  git -C "$TEST/repo" config core.sshCommand "$SSHCMD"
fi

install -m 755 "$PROD/repo/deploy/tarkov-update.sh" /usr/local/bin/tarkov-update

unite() {   # $1 = nom, $2 = dossier, $3 = branche, $4 = service, $5 = port, $6 = adresse
  cat > "/etc/systemd/system/$1.service" <<UNIT
[Unit]
Description=Mise à jour de Quêtes Tarkov ($6) depuis GitHub
After=network-online.target

[Service]
Type=oneshot
Environment=TARKOV_APP=$2 TARKOV_BRANCH=$3 TARKOV_SERVICE=$4 TARKOV_PORT=$5
ExecStart=/usr/local/bin/tarkov-update
UNIT
  cat > "/etc/systemd/system/$1.timer" <<UNIT
[Unit]
Description=Vérifie chaque minute s'il y a une nouvelle version de Quêtes Tarkov ($6)

[Timer]
OnBootSec=1min
OnUnitActiveSec=1min
AccuracySec=5s

[Install]
WantedBy=timers.target
UNIT
}
unite tarkov-update      "$PROD" main tarkov      8101 tarkov.tuhiva.fr
unite tarkov-test-update "$TEST" test tarkov-test 8102 tarkov-test.tuhiva.fr
systemctl daemon-reload
systemctl enable --now tarkov-update.timer tarkov-test-update.timer >/dev/null 2>&1

echo "Première installation depuis GitHub…"
TARKOV_APP=$PROD TARKOV_BRANCH=main TARKOV_SERVICE=tarkov TARKOV_PORT=8101 /usr/local/bin/tarkov-update --force
TARKOV_APP=$TEST TARKOV_BRANCH=test TARKOV_SERVICE=tarkov-test TARKOV_PORT=8102 /usr/local/bin/tarkov-update --force
echo
echo "Mise à jour automatique activée :"
echo "  branche test → https://tarkov-test.tuhiva.fr   (historique : sudo tail $TEST/deploy.log)"
echo "  branche main → https://tarkov.tuhiva.fr        (historique : sudo tail $PROD/deploy.log)"

#!/bin/bash
# Enregistre la clé GitHub du dépôt privé (réglages et état du lecteur). Sur le Mac, dans le
# dossier du dépôt, ou sur le Pi, avec le compte « lecteur » et sans sudo :
#     installation/cle-depot.sh
# La clé se colle dans une invite cachée. Elle n'est jamais dans une commande, donc jamais
# visible dans la liste des programmes ni dans l'historique. Elle est vérifiée par des lectures
# seulement, puis rangée dans local/cle_depot.json (sur le Pi : /donnees/lecteur), que seul ce
# compte peut lire. Pour changer de clé : relancer ce script.
set -euo pipefail
umask 077

[ "$(id -u)" != 0 ] || { echo "Lance ce script sans sudo." >&2; exit 1; }
if [ -d /opt/lecteur/lecteur ]; then
    [ "$(id -un)" = lecteur ] || { echo "Sur le Pi, lance ce script avec le compte « lecteur »." >&2; exit 1; }
    cd /opt/lecteur
else
    cd "$(dirname "$0")/.."
fi
for python in python3.14 python3.13 python3; do
    if command -v "$python" >/dev/null && "$python" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
        exec "$python" -m lecteur.cle_depot
    fi
done
echo "Python 3.10 ou plus récent est nécessaire." >&2
exit 1

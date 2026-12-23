#!/bin/bash
# Enregistre la clé API de Soloist, une seule fois. À lancer avec le compte « lecteur » :
#     installation/cle-soloist.sh
# La clé se colle dans une invite cachée. Elle n'est jamais dans une commande, donc jamais
# visible dans la liste des programmes ni dans l'historique. Soloist la garde dans
# /donnees/soloist, un dossier que seul le compte « lecteur » peut lire.
set -euo pipefail
umask 077
DOSSIER=/donnees/soloist

[ "$(id -un)" = lecteur ] || { echo "Lance ce script avec le compte « lecteur », sans sudo." >&2; exit 1; }
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}

systemctl --user stop soloist.service       # Soloist ne doit pas tourner pendant l'enregistrement
trap 'systemctl --user start soloist.service' EXIT
echo "Colle la clé API de Soloist, puis Entrée. Rien ne s'affiche : c'est normal."
soloist setup-api-key --data-dir "$DOSSIER"

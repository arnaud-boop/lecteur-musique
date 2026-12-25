#!/bin/bash
# Installe le lecteur sur le Raspberry Pi (Raspberry Pi OS Lite Trixie, 64 bits).
#
# À lancer sur le Pi, depuis une copie du dépôt :
#     sudo installation/installer.sh
# Il faut avant cela : le compte « lecteur » et la partition /donnees (étape 4).
#
# Le script peut être relancé sans risque : il met le lecteur à jour et ne touche jamais aux
# réglages, à la musique ni à la session Spotify, qui sont dans /donnees.
#
# Options :
#     --sans-soloist   n'installe pas Soloist (essais sans Spotify)
#     --maj-soloist    télécharge de nouveau Soloist (une version expire après 90 jours)
set -euo pipefail

COMPTE=lecteur
DONNEES=/donnees
CODE=/opt/lecteur
SOLOIST=/usr/local/bin/soloist
SOLOIST_URL=https://soloist-builds.spotifycdn.com/soloist_release_arm64.tar.gz   # adresse officielle de Spotify
CONFIG_PI=/boot/firmware/config.txt              # lu par le Pi au démarrage
REDEMARRER=/run/lecteur-redemarrer               # /run se vide à chaque démarrage
SOURCE=$(cd "$(dirname "$0")/.." && pwd)

# Sans les paquets « recommandés » : le Pi Zero 2 W a 512 Mo de mémoire.
PAQUETS=(
    ca-certificates curl
    python3 python3-pil fonts-dejavu-core      # le lecteur et le dessin de son écran
    python3-spidev python3-libgpiod            # l'écran et les boutons du Pirate Audio
    mpv                                        # lecture des fichiers
    pipewire pipewire-bin wireplumber          # le son
    dbus-user-session libpam-systemd           # session du compte, sans personne de connecté
    network-manager wpasupplicant              # le Wi-Fi (déjà là sur Raspberry Pi OS)
    dnsmasq-base polkitd python3-jeepney       # mode configuration : adresses, droits, D-Bus
)

avec_soloist=oui
maj_soloist=non
for option in "$@"; do
    case $option in
        --sans-soloist) avec_soloist=non ;;
        --maj-soloist) maj_soloist=oui ;;
        *) echo "Option inconnue : $option" >&2; exit 2 ;;
    esac
done

etape() { printf '\n== %s\n' "$1"; }
arret() { printf 'ARRÊT : %s\n' "$1" >&2; exit 1; }

# Commande lancée dans la session du compte lecteur
session() {
    runuser -u "$COMPTE" -- env XDG_RUNTIME_DIR="/run/user/$UID_COMPTE" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$UID_COMPTE/bus" "$@"
}


etape "Vérifications"
[ "$(id -u)" = 0 ] || arret "lance ce script avec sudo"
. /etc/os-release
[ "${VERSION_ID:-}" = 13 ] || arret "Debian 13 (Trixie) attendu, trouvé : ${PRETTY_NAME:-inconnu}"
[ "$(uname -m)" = aarch64 ] || arret "système 64 bits (aarch64) attendu, trouvé : $(uname -m)"
UID_COMPTE=$(id -u "$COMPTE" 2>/dev/null) || arret "le compte « $COMPTE » n'existe pas (étape 4)"
findmnt -rn "$DONNEES" >/dev/null || arret "$DONNEES n'est pas une partition montée (étape 4)"
[ -f "$SOURCE/lecteur/__main__.py" ] || arret "le code du lecteur n'est pas dans $SOURCE"
echo "${PRETTY_NAME}, $(uname -m), $(free -m | awk '/^Mem/{print $2}') Mo de mémoire"


etape "Paquets Debian"
manquants=()
for paquet in "${PAQUETS[@]}"; do
    dpkg-query -W -f='${Status}' "$paquet" 2>/dev/null | grep -q "ok installed" || manquants+=("$paquet")
done
if [ ${#manquants[@]} -gt 0 ]; then
    apt-get update -q
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends "${manquants[@]}"
    apt-get clean
else
    echo "Déjà installés."
fi


etape "Dossiers de données"
# Tout ce que le lecteur écrit est dans /donnees : le reste du système sera en lecture seule (étape 7).
install -d -o "$COMPTE" -g "$COMPTE" -m 755 "$DONNEES/musique"
install -d -o "$COMPTE" -g "$COMPTE" -m 700 "$DONNEES/lecteur" "$DONNEES/soloist" "$DONNEES/soloist-cache"
if [ ! -e "$DONNEES/lecteur/lecteur.json" ]; then
    runuser -u "$COMPTE" -- tee "$DONNEES/lecteur/lecteur.json" >/dev/null <<EOF
{
  "nom_appareil": "Lecteur",
  "dossier_musique": "$DONNEES/musique"
}
EOF
    echo "Réglages de départ : $DONNEES/lecteur/lecteur.json"
else
    echo "Réglages gardés : $DONNEES/lecteur/lecteur.json"
fi


etape "Lecteur"
nouveau=$(mktemp -d "$(dirname "$CODE")/.lecteur-nouveau.XXXXXX")
trap 'rm -r "$nouveau" 2>/dev/null || true' EXIT
install -d -m 755 "$nouveau/lecteur"
install -m 644 "$SOURCE"/lecteur/*.py "$SOURCE"/lecteur/*.js "$SOURCE"/lecteur/version.txt "$nouveau/lecteur/"
ln -s "$DONNEES/lecteur" "$nouveau/local"        # le dossier local/ du lecteur
python3 -m compileall -q "$nouveau/lecteur"      # fait ici : le lecteur ne pourra pas écrire dans son dossier
chmod 755 "$nouveau"
if [ -e "$CODE" ]; then
    mv "$CODE" "$nouveau.ancien"
fi
mv "$nouveau" "$CODE"
if [ -e "$nouveau.ancien" ]; then
    rm -r "$nouveau.ancien"
fi
echo "Installé dans $CODE"


if [ $avec_soloist = oui ]; then
    etape "Soloist"
    if [ ! -x "$SOLOIST" ] || [ $maj_soloist = oui ]; then
        archive=$(mktemp -d)
        curl --fail --silent --show-error --location -o "$archive/soloist.tar.gz" "$SOLOIST_URL"
        tar -xzf "$archive/soloist.tar.gz" -C "$archive"
        install -m 755 "$archive/soloist" "$SOLOIST"
        rm -r "$archive"
    fi
    "$SOLOIST" --version
fi


etape "Mode configuration Wi-Fi"
# Les droits du compte lecteur auprès de NetworkManager (expliqués dans le fichier)
install -d -m 755 /etc/polkit-1/rules.d /etc/NetworkManager/dnsmasq-shared.d
install -m 644 "$SOURCE/installation/50-lecteur-wifi.rules" /etc/polkit-1/rules.d/
# Sur le Wi-Fi du lecteur, tous les noms de sites mènent à sa page : le téléphone l'ouvre seul.
# Ce fichier ne sert que lorsque le lecteur crée son propre Wi-Fi.
printf "address=/#/10.42.0.1\nfilter-AAAA\n" > /etc/NetworkManager/dnsmasq-shared.d/lecteur.conf
# Les téléphones cherchent cette page sur le port 80, d'habitude réservé à l'administrateur.
echo "net.ipv4.ip_unprivileged_port_start = 80" > /etc/sysctl.d/90-lecteur.conf
sysctl -q -p /etc/sysctl.d/90-lecteur.conf
echo "Prêt."


etape "Écran, boutons et son du Pirate Audio"
if [ -f "$CONFIG_PI" ]; then
    resultat=$(python3 -I "$SOURCE/installation/config_txt.py" "$CONFIG_PI")
    echo "$CONFIG_PI : $resultat"
    [ "$resultat" = "inchangé" ] || touch "$REDEMARRER"
else
    echo "Pas de $CONFIG_PI : ce n'est pas un Raspberry Pi, rien à régler."
fi


etape "Démarrage automatique"
# audio : accès à la carte son ; pipewire : priorité pour le son ; systemd-journal : lire les messages
# gpio : boutons ; spi : écran (ces deux groupes existent seulement sur Raspberry Pi OS)
avant=$(id -nG "$COMPTE")
usermod -aG audio,pipewire,systemd-journal "$COMPTE"
for groupe in gpio spi; do
    if getent group "$groupe" >/dev/null; then
        usermod -aG "$groupe" "$COMPTE"
    fi
done
install -m 644 "$SOURCE/installation/lecteur.service" "$SOURCE/installation/soloist.service" /etc/systemd/user/
systemctl --global enable --quiet pipewire.socket pipewire.service wireplumber.service lecteur.service
if [ $avec_soloist = oui ]; then
    systemctl --global enable --quiet soloist.service
fi
loginctl enable-linger "$COMPTE"                 # la session démarre avec le Pi, sans connexion
if [ "$avant" != "$(id -nG "$COMPTE")" ]; then
    systemctl restart "user@$UID_COMPTE.service"  # la session prend ses nouveaux droits
fi
for _ in $(seq 50); do
    [ -S "/run/user/$UID_COMPTE/bus" ] && break
    sleep 0.2
done
session systemctl --user daemon-reload
session systemctl --user restart pipewire.service wireplumber.service
if [ $avec_soloist = oui ]; then
    session systemctl --user restart soloist.service
fi
session systemctl --user restart lecteur.service
sleep 3
session systemctl --user --no-pager --plain list-units pipewire.service wireplumber.service lecteur.service soloist.service


etape "Terminé"
if [ $avec_soloist = oui ] && [ ! -e "$DONNEES/soloist/credentials/api_key" ]; then
    echo "Il reste à enregistrer la clé API de Soloist, une seule fois, sans sudo : installation/cle-soloist.sh"
fi
if [ -e "$REDEMARRER" ]; then
    echo "REDÉMARRER LE PI : sudo reboot (avant cela, l'écran, les boutons et le son ne marchent pas)"
fi

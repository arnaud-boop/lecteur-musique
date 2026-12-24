# Installer le lecteur sur le Raspberry Pi

Pour un Raspberry Pi Zero 2 W avec Raspberry Pi OS Lite Trixie (64 bits). Essayé dans une
machine virtuelle Debian 13 avec 512 Mo de mémoire, pas encore sur un vrai Pi.

## Avant

- Le compte `lecteur`, avec `sudo` sans mot de passe.
- Une partition montée sur `/donnees` à chaque démarrage.
- Le Wi-Fi géré par NetworkManager (c'est le cas de Raspberry Pi OS).
- Le Pi a Internet.

## Installer

1. Sur le Mac, dans le dossier du dépôt, copier le code sur le Pi (`local/` n'est jamais
   copié) :

       git archive HEAD | ssh lecteur@ADRESSE_DU_PI 'mkdir -p depot && tar -x -C depot'

2. Sur le Pi :

       cd depot && sudo installation/installer.sh

   Résultat attendu : `== Terminé`, et les services `pipewire`, `wireplumber` et `lecteur` en
   `running`. `soloist` redémarre en boucle tant que sa clé n'est pas enregistrée : c'est normal.

3. Enregistrer la clé API de Soloist, une seule fois. Dans Terminal, sur le Pi, sans `sudo` :

       installation/cle-soloist.sh

   La clé se colle dans une invite cachée.

4. Dans l'application Spotify, sur le même Wi-Fi, choisir l'appareil « Lecteur ». Soloist
   garde ensuite la session.
5. Enregistrer la clé GitHub du dépôt privé (réglages et état), sans `sudo` :

       installation/cle-depot.sh

   Créer la clé : voir « Réglages à distance et état » dans le README du dépôt. Résultat attendu :
   le nom du dépôt trouvé, puis « Clé enregistrée ». Le lecteur la prend seul.
6. Redémarrer le Pi : `sudo reboot`. Tout démarre seul, sans connexion.

## Mettre à jour

Refaire les étapes 1 et 2. Le script ne touche jamais aux réglages, à la musique ni à la
session Spotify.

Une version de Soloist expire 90 jours après sa fabrication. Pour prendre la dernière :

    sudo installation/installer.sh --maj-soloist

## Vérifier

    systemctl --user status lecteur soloist pipewire
    journalctl --user -u lecteur -u soloist -n 50
    wpctl status                  # la sortie audio choisie a une étoile

## Où sont les choses

- `/opt/lecteur` : le code. Le lecteur n'y écrit rien.
- `/donnees/lecteur` : réglages, avis, signaux, positions et clé GitHub (le dossier `local/` du
  lecteur), lisible par le seul compte `lecteur`.
- `/donnees/musique` : les fichiers audio et les podcasts.
- `/donnees/soloist` : clé et session Spotify, lisibles par le seul compte `lecteur`.
- `/donnees/soloist-cache` : tampon de lecture de Soloist, 500 Mo au plus.
- `/etc/polkit-1/rules.d/50-lecteur-wifi.rules` : ce que NetworkManager permet au compte
  `lecteur`, qui n'est pas administrateur : chercher des réseaux, se connecter, enregistrer un
  réseau, créer son propre Wi-Fi et couper le Wi-Fi. Chaque droit est expliqué dans le fichier.
- `/etc/NetworkManager/dnsmasq-shared.d/lecteur.conf` et `/etc/sysctl.d/90-lecteur.conf` :
  pour que la page du mode configuration s'ouvre seule sur le téléphone.
- `/etc/systemd/user/` : les services `lecteur` et `soloist`. Ils tournent dans la session du
  compte `lecteur`, comme PipeWire, et sont relancés après une panne.

## Ce qui écrit ailleurs (pour le système en lecture seule)

- PipeWire (WirePlumber) : `/home/lecteur/.local/state/wireplumber`, le volume des sorties.
- Le lecteur et mpv : une prise dans `/tmp`, en mémoire.
- NetworkManager : les réseaux ajoutés, avec leur mot de passe, dans
  `/etc/NetworkManager/system-connections/` (lisible par l'administrateur seulement), et son état
  dans `/var/lib/NetworkManager/`. Ces réseaux doivent survivre à un redémarrage.
- Le système : `/var/log` (dont le journal), `/var/lib/systemd` (dont l'heure gardée à
  l'arrêt, `timesync/clock`), `/var/lib/cloud`, et les mises à jour automatiques d'APT.

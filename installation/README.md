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

   La première fois, la dernière ligne dit `REDÉMARRER LE PI`. Le script a réglé la carte Pirate
   Audio dans `/boot/firmware/config.txt`. Redémarrer avec `sudo reboot`, attendre 1 min, puis se
   reconnecter. L'écran reste noir pendant le démarrage du système, puis montre « Chargement ».

   Contrôler la carte (écran, boutons, son très faible, vitesse), sans Spotify ni Internet :

       systemctl --user stop lecteur
       python3 ~/depot/outils/controle_materiel.py
       systemctl --user start lecteur

3. Enregistrer la clé API de Soloist, une seule fois. Dans Terminal, sur le Pi, sans `sudo` :

       installation/cle-soloist.sh

   La clé se colle dans une invite cachée.

4. Dans l'application Spotify, sur le même Wi-Fi, choisir l'appareil « Lecteur ». Soloist
   garde ensuite la session.
5. Autoriser le lecteur à lire les playlists. Sur le Mac, dans le dossier du dépôt, copier
   l'identifiant de l'application Spotify, puis lancer la connexion par un tunnel :

       scp local/config.json lecteur@ADRESSE_DU_PI:/donnees/lecteur/config.json
       ssh -t -L 8888:127.0.0.1:8888 lecteur@ADRESSE_DU_PI 'cd /opt/lecteur && python3 lecteur/spotify_web.py'

   Le Pi affiche une adresse : l'ouvrir dans le navigateur du Mac, dans les 5 min. Résultat attendu :
   « Connexion réussie ». Les playlists arrivent seules en quelques secondes, sans redémarrer.
   Quand l'autorisation expire, le site des parents le dit : refaire seulement la deuxième commande.
6. Enregistrer la clé GitHub du dépôt privé (réglages et état), sans `sudo` :

       installation/cle-depot.sh

   Créer la clé : voir « Réglages à distance et état » dans le README du dépôt. Résultat attendu :
   le nom du dépôt trouvé, puis « Clé enregistrée ». Le lecteur la prend seul.
7. Redémarrer le Pi : `sudo reboot`. Tout démarre seul, sans connexion.

## Mettre à jour

Refaire les étapes 1 et 2. Le script ne touche jamais aux réglages, à la musique ni à la
session Spotify.

Une version de Soloist expire 90 jours après sa fabrication. Pour prendre la dernière :

    sudo installation/installer.sh --maj-soloist

## Vérifier

    systemctl --user status lecteur soloist pipewire
    journalctl -b _SYSTEMD_USER_UNIT=lecteur.service      # le lecteur, depuis le démarrage
    journalctl -b _SYSTEMD_USER_UNIT=soloist.service      # Soloist
    wpctl status                  # la sortie audio choisie a une étoile

`journalctl --user -u lecteur` ne donne rien sur le Pi.

Dans le journal du lecteur, attendu : `Pirate Audio, écran : prêt` et `Pirate Audio, boutons : prêt`.
Sinon, la ligne dit ce qui manque et quoi faire. « écran : prêt » veut dire que le système a ouvert
l'écran, pas que l'image se voit : seul l'outil de contrôle le montre.

## Où sont les choses

- `/boot/firmware/config.txt` : réglages de démarrage du Pirate Audio, entre « Lecteur, début » et
  « Lecteur, fin ». Le script met en commentaire les lignes qui diraient autre chose, et coupe le son
  de la prise HDMI. L'ancien fichier est gardé à côté (`config.txt.avant-` et la date). Si le Pi ne
  démarre plus : mettre la carte SD dans le Mac, et remettre cette copie à la place de `config.txt`.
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

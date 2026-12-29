# lecteur-musique

Lecteur de musique et d'histoires sur Raspberry Pi.

Ce dépôt est public. Il ne contient aucune donnée personnelle, aucune clé et
aucun jeton. Les réglages et l'état du lecteur sont dans un dépôt privé séparé.

## Lancer le simulateur sur le Mac

1. Lancer Soloist dans Terminal (voir les notes du projet).
2. Dans le dossier du dépôt : `python3 -m lecteur`
3. Ouvrir http://127.0.0.1:8090 dans le navigateur.

Les boutons se cliquent à la souris, ou avec les touches A, B, X et Y du clavier.

## Écran et boutons du Pi

L'écran et les quatre boutons sont ceux d'une carte Pirate Audio (écran ST7789, 240 x 240). Pas
encore essayé sur la vraie carte.

- Le lecteur les prend avec la variable `LECTEUR_ECRAN=pirate-audio`. Sans elle, il lance le
  simulateur, comme sur le Mac.
- Pour voir le simulateur du Pi depuis le Mac : arrêter le simulateur du Mac, ouvrir un tunnel avec
  `ssh -L 8090:127.0.0.1:8090 lecteur@ADRESSE_DU_PI`, puis, dans cette fenêtre :
  1. `systemctl --user stop lecteur`
  2. `cd /opt/lecteur && python3 -m lecteur`, et ouvrir http://127.0.0.1:8090 sur le Mac.
  3. Pour finir : Ctrl+C, puis `systemctl --user start lecteur`
- Écran éteint ou veille : la lumière de l'écran est coupée. À l'arrêt du lecteur aussi.
- Écran ou boutons absents : le lecteur continue. Une ligne dans son journal dit pourquoi, l'état le
  dit aux parents, et il réessaie toutes les 30 s. L'écran ne répond jamais au Pi : un écran mal
  enfoncé reste noir sans message. L'outil de contrôle sert à le voir.

Contrôler la carte, sans Spotify ni Internet, lecteur arrêté :

    systemctl --user stop lecteur
    python3 outils/controle_materiel.py
    systemctl --user start lecteur

L'outil montre une image d'essai, puis du noir, demande chaque bouton, joue un son très faible
(-30 dB) à gauche puis à droite, et mesure la vitesse du dessin et la part du processeur. Une seule
partie : ajouter `ecran`, `boutons`, `son` ou `vitesse`.

## Les boutons

A en haut à gauche, B en bas à gauche, X en haut à droite, Y en bas à droite.

| Bouton | Partout | Liste des titres | Écran Lecture |
|---|---|---|---|
| A | Monter | Monter. Maintenu 1 s : j'aime | Plus fort. Maintenu 1 s : titre précédent |
| B | Descendre | Descendre. Maintenu 1 s : je n'aime pas | Moins fort. Maintenu 1 s : titre suivant |
| X | Ouvrir, choisir | Jouer le titre | Pause ou lecture |
| Y | Retour | Retour aux playlists | Retour à la liste des titres |

- Liste des titres : B sur le dernier titre revient au premier, A sur le premier va
  au dernier. « J'aime » affiche un cœur, « je n'aime pas » un visage triste. Sur le
  titre qui joue, « je n'aime pas » passe au titre suivant, et la sélection passe sur
  lui (si elle n'a pas bougé entre-temps) ; sur un autre titre, ou en pause, l'avis est
  seulement noté.
- Retirer un avis : le même geste sur un titre qui a déjà cet avis le retire (A maintenu
  sur un titre qui a un cœur, B maintenu sur un titre qui a un visage triste). Le
  symbole s'affiche en gris, le badge disparaît, et le titre continue. Une troisième
  fois, l'avis revient.
- Écran des playlists : A ou B maintenu fait défiler la liste.
- L'écran s'éteint après 20 s de musique, ou 5 min sans appui. Le premier appui le
  rallume seulement. Exception sur l'écran Lecture : un appui court sur A ou B rallume
  l'écran et change le volume tout de suite (maintenu 1 s, il rallume seulement).
- Y maintenu 3 s : veille. En veille, Y maintenu 2 s : rallumage (même titre, en pause).
- X et Y maintenus 5 s : mode configuration, pour ajouter un Wi-Fi (voir plus bas).

## Volume

- Elle règle le volume avec A et B sur l'écran Lecture, par pas de 10 %. Une barre
  de volume s'affiche 2 s. Si l'écran est éteint, le premier appui court règle déjà
  le volume.
- De 0 au volume maximum (`volume_max` dans `local/lecteur.json`, 100 % par défaut).
- Le même volume vaut pour Spotify, les fichiers et la radio, avec la même courbe. Sur
  le Pi, WirePlumber garde le volume du flux de Soloist : le flux de mpv est réglé pour
  ne pas le reprendre.
- Le lecteur retient son dernier volume dans `local/volume.json`, et le retrouve au
  redémarrage. Avant son premier réglage, il part du réglage `volume` de
  `local/lecteur.json`.

## Veille

- Veille automatique après 30 min sans musique et sans aucun appui, ou après 2 h de
  musique sans aucun appui (elle peut s'endormir avec une histoire en boucle). Tout appui
  remet les deux durées à zéro, même s'il rallume seulement l'écran. Une pause ne compte
  pas comme de la musique.
- La veille automatique est la même que la veille manuelle (Y 3 s) : écran noir, son
  arrêté (la position des longues histoires est gardée), Wi-Fi coupé. En veille, rien ne
  joue, même une playlist lancée depuis le téléphone d'un parent.
- Si des podcasts se téléchargent, le Wi-Fi est coupé à la fin du téléchargement, ou
  après 30 min au plus. Le téléchargement est alors arrêté proprement et reprendra après
  le réveil. En veille, aucune nouvelle vérification de podcast ne commence.
- Au réveil, le Wi-Fi revient : les playlists Spotify restent grises jusqu'à la
  connexion, les fichiers hors ligne marchent tout de suite.
- Durées réglables dans `local/lecteur.json`, en minutes : `veille_sans_musique` (30),
  `veille_avec_musique` (120) et `attente_podcasts` (30).
- Sur le Mac, le Wi-Fi est simulé : celui du Mac n'est jamais touché. Le simulateur
  affiche sous l'écran l'état de la veille et du Wi-Fi. L'arrêt complet n'est pas encore codé.

## Ajouter un Wi-Fi en voyage

Avec un téléphone, sans ordinateur :

1. Maintenir X et Y 5 s. La musique se met en pause, le lecteur cherche les réseaux, puis il
   crée son propre Wi-Fi et affiche un code QR.
2. Scanner le code avec le téléphone et rejoindre ce Wi-Fi. Une page s'ouvre. Sinon, X
   affiche un deuxième code QR qui y mène (il vient aussi seul après 12 s).
3. Choisir le réseau et taper son mot de passe. Le lecteur l'essaie. Une coche : c'est
   réussi, retour aux playlists. Une croix : le code QR revient.

- Partage de connexion du même téléphone : il ne peut pas être dans la liste. Taper son nom
  dans la page, envoyer, puis activer le partage. Le lecteur le cherche pendant 2 min.
  Majuscules, accents et apostrophes n'ont pas besoin d'être exacts. Sur un iPhone 12 ou plus
  récent, si le lecteur ne trouve pas le partage, activer « Maximiser la compatibilité » dans
  Réglages > Partage de connexion.
- Y quitte à tout moment, et l'écran d'avant revient. Sans action pendant 10 min, le mode se
  termine seul, même si un téléphone reste relié. Le lecteur revient alors à son Wi-Fi habituel.
- Les réseaux déjà connus sont gardés. Un essai raté n'en change aucun.
- Réseau accepté mais sans Internet : une coche, avec « Pas d'Internet ». Il est gardé, et le
  lecteur joue ses fichiers hors ligne.
- Limites : 2.4 GHz seulement, pas de Wi-Fi avec page de connexion, ni d'entreprise.
- Le Wi-Fi du lecteur a un nom et un mot de passe nouveaux à chaque fois. La page répond
  seulement sur ce Wi-Fi, et seulement dans ce mode. Le mot de passe tapé reste dans le
  lecteur : ni affiché, ni écrit dans un message.
- Dans le simulateur, le Wi-Fi est simulé (celui du Mac n'est jamais touché). « Scanner avec le
  téléphone » montre la page du téléphone à côté du lecteur, et une liste choisit le résultat de
  l'essai.

## Signaux d'écoute

Pour savoir quels titres ne lui plaisent plus, même si elle ne le dit pas avec « je n'aime
pas ». Le lecteur ne retire jamais rien tout seul, et rien ne change sur son écran : les
suggestions sont montrées aux parents dans le site.

- Titre passé : elle change de titre elle-même (boutons du lecteur) après 3 à 30 s
  d'écoute. En dessous de 3 s, rien n'est compté. Ne comptent pas : la fin normale d'un
  titre, le saut après « je n'aime pas », la veille, le passage aux fichiers hors ligne, un
  changement fait depuis un téléphone, un retour à sa musique décidé par les protections.
  La veille compte comme une pause : au réveil, l'écoute continue (si le lecteur s'éteint
  pendant la veille, elle se termine sans signal).
- Écoute complète : au moins 90 % du titre entendu, en comptant les parties différentes
  (une pause ne compte pas). Pour une longue histoire (6 min et plus), les morceaux
  s'additionnent d'une fois sur l'autre, même après un redémarrage.
- Réécoute : elle relance elle-même (X sur le titre, ou A maintenu) un titre déjà écouté
  en entier le même jour. Une playlist qui tourne en boucle ne compte pas.
- Suggestion à retirer : un titre dont le dernier avis est « je n'aime pas », ou passé
  3 fois sur au moins 2 jours différents sans écoute complète entre-temps. Jamais un titre
  qui a un cœur, et seulement des titres encore présents dans ses playlists.
- Fichiers : `local/signaux.jsonl` (une ligne par signal) et `local/avancement.json`
  (morceaux entendus des longues histoires). Le simulateur montre les derniers signaux et
  les suggestions sous l'écran, et dans `/etat`.

## Protections

- Seules les playlists de `local/lecteur.json` peuvent jouer. Tout autre contenu
  (par exemple lancé par erreur depuis le téléphone d'un parent) est arrêté, et
  le lecteur revient à la musique de l'enfant.
- Si un autre appareil change le volume, le lecteur remet celui qu'elle a choisi.
- Lecture dans l'ordre, en boucle sur la playlist.

## Écoute hors ligne

Les fichiers audio du lecteur sont dans `local/musique/` (réglage `dossier_musique`) :

```
musique/
  Histoires/
    cover.jpg            pochette (aussi : cover.png, folder.jpg, pochette.jpg)
    01 - Le petit ours.mp3
    02 - La grande aventure.m4a
  Chansons/
    ...
```

- Un dossier = une playlist, affichée après les playlists Spotify.
- Fichiers joués dans l'ordre de leur nom, en boucle. Le numéro au début du nom
  n'est pas affiché. Formats : MP3, M4A, AAC, FLAC, OGG, Opus, WAV, AIFF.
- Pour les fichiers de plus de 6 minutes (histoires), le lecteur retient où elle
  s'est arrêtée, et reprend 5 secondes avant.
- Sans Internet, ou si Soloist n'est pas connecté au compte Spotify, les playlists
  Spotify sont grisées. Si Spotify s'arrête faute d'Internet, le lecteur affiche la
  première playlist hors ligne.
- Sur le Pi, Soloist démarré sans Internet ne se connecte pas seul au compte Spotify quand Internet
  revient. Le lecteur lui laisse 20 s, puis relance son service, puis encore 1, 5, 15 et 30 min plus
  tard s'il le faut. Jamais en veille ni en mode configuration, et la musique hors ligne continue. À la
  3e relance, l'état le dit aux parents. Variable du service : `LECTEUR_SOLOIST=systemd`. Sans elle
  (sur le Mac), le lecteur ne relance jamais Soloist.
- Les playlists Spotify sont relues toutes les 10 min. Si la dernière lecture a échoué, elles le sont
  aussi dès qu'Internet revient, au plus une fois par minute.
- Lecture : mpv sur le Pi ; AVFoundation (macOS) dans le simulateur, sans rien
  installer. Le simulateur a une case « Simuler une coupure d'Internet », et affiche
  sous l'écran le titre en cours, sa position, sa durée et le volume (pour les essais :
  l'écran du lecteur n'affiche pas ces chiffres).

## Podcasts

Le lecteur télécharge seul les derniers épisodes des podcasts choisis par les parents.
Chaque podcast devient une playlist hors ligne, par exemple pour l'avion.

- Réglages dans `local/lecteur.json` : `podcasts` (adresses des flux RSS) et
  `episodes_par_podcast` (20 par défaut). Un podcast peut aussi s'écrire
  `{"flux": "https://...", "nom": "Nom affiché"}`.
- Quand le lecteur a Internet, il lit chaque flux au plus toutes les 6 heures (après un
  échec : 1 h, puis 2 h, puis 4 h). Les téléchargements se font en arrière-plan.
- Un dossier par podcast dans le dossier de musique, avec la pochette du podcast et
  l'image de chaque épisode. Les épisodes vont du plus récent au plus ancien.
- Il garde les N derniers épisodes. Un épisode qui a un cœur, ou l'épisode en cours, est
  gardé en plus. Il n'efface que les fichiers qu'il a téléchargés lui-même.
- Ignorés : les épisodes de moins de 3 min, les doublons (même titre) et les épisodes
  sans vrai titre (« Podcasts natifs du... »).
- Un épisode n'apparaît qu'une fois complet. Sans Internet, avec un flux illisible ou
  s'il reste moins de 200 Mo de place, le lecteur garde ce qu'il a.
- Le nom d'un fichier téléchargé ne change jamais (les avis et les reprises l'utilisent).
  Le fichier caché `.podcast.json` du dossier garde la liste des épisodes téléchargés.
- Ordre des playlists à l'écran : celles de Spotify, puis les podcasts, dans l'ordre choisi par les
  parents, puis les autres dossiers de musique.
- Podcast retiré par les parents : voir « Réglages à distance ». Le retirer de `local/lecteur.json`
  ne suffit pas : ses fichiers restent, et son dossier reste visible.
- Deux adresses du même podcast (l'une mène à l'autre par une redirection) : une seule est
  téléchargée, et l'état dit « même podcast que... ».

## Radios

Une radio est un direct par Internet, par exemple « Mon petit France Inter ». Rien n'est enregistré.

- Réglage `radios`, dans `local/lecteur.json` ou dans `reglages.json` : une liste vide au départ.
  Pour « Mon petit France Inter » :
  `{"adresse": "https://icecast.radiofrance.fr/monpetitfranceinter-midfi.aac", "nom": "Mon petit France Inter"}`
- L'adresse est celle du son (MP3, AAC, Ogg ou FLAC), pas celle d'une page ni d'une liste (`.m3u`, `.pls`).
  Sur le Pi, une adresse qui renvoie vers une autre ne marche pas : donner la dernière.
- Internet utilisé par cette adresse : 43 Mo par heure (96 kbit/s). La même en `midfi.mp3` : 58 Mo
  (128 kbit/s), et en `hifi.aac` : 86 Mo (192 kbit/s).
- Dans la liste, les radios viennent après les podcasts et avant les autres dossiers. Leur image est
  dessinée par le lecteur : la couleur vient du nom.
- X lance le direct, sans liste de titres. X encore le ferme, et X le reprend au direct. A et B règlent le
  volume. Maintenus, ils ne font rien. Pas d'avis, et rien dans les signaux ni les suggestions.
- En veille et en mode configuration, le direct est fermé.
- Sans Internet, la radio est grisée. Si le son ne vient pas ou se coupe, le lecteur réessaie après 2 s,
  5 s et 10 s. Un arc tourne sur l'image pendant ce temps. Ensuite, il montre sa première playlist hors
  ligne. Durées : `RADIO_SILENCE` et `RADIO_ESSAIS`, dans `lecteur/app.py`.

## Réglages à distance et état (dépôt privé)

Les parents changent les réglages dans un dépôt GitHub privé, et le lecteur y dépose son état.
Sans clé enregistrée, rien de tout cela ne marche, et le lecteur garde `local/lecteur.json`.

Réglages : fichier `reglages.json`, branche `main`, écrit par les parents, jamais par le lecteur.

```json
{
  "playlists": ["spotify:playlist:...", {"adresse": "spotify:playlist:...", "nom": "Nom affiché"}],
  "podcasts": ["https://...", {"flux": "https://...", "nom": "Nom affiché"}],
  "radios": [{"adresse": "https://...", "nom": "Nom affiché"}],
  "episodes_par_podcast": 20,
  "volume": 30,
  "volume_max": 100,
  "veille_sans_musique": 30,
  "veille_avec_musique": 120,
  "attente_podcasts": 30
}
```

- Le lecteur le lit toutes les minutes quand il a Internet. Un réglage absent ne change rien.
- Limites : 1 à 50 playlists, 30 podcasts et 10 radios au plus (adresses `https://`), 1 à 100
  épisodes, volumes de 0 à 100, veilles de 5 à 720 min, attente des podcasts de 0 à 240 min.
- Nom affiché d'une playlist ou d'un podcast : facultatif, 60 caractères au plus. Sans lui, la
  playlist garde son nom de Spotify, et le podcast le sien. Nom de playlist faux : seul le nom est
  ignoré. Nom de podcast faux : la nouvelle liste des podcasts est refusée. Le nom d'une radio est
  obligatoire : un direct ne donne pas le sien.
- Un mot inconnu à côté de `adresse`, `flux` ou `nom` est ignoré et signalé dans l'état. La playlist,
  le podcast ou la radio marche quand même.
- Changer le nom ou l'ordre des playlists ne touche ni à la musique, ni aux cœurs, ni aux signaux.
  L'état donne le nom affiché, jamais celui de Spotify.
- La même adresse de podcast en `http://` et en `https://` est le même podcast : son dossier et ses
  épisodes sont gardés.
- Un réglage faux est ignoré seul : l'ancien reste, et l'état dit pourquoi. Les réglages
  techniques (nom de l'appareil, adresse de Soloist, dossier de musique) sont refusés.
- Les réglages reçus sont gardés dans `local/reglages_recus.json` et passent avant
  `local/lecteur.json`, même sans Internet et après un redémarrage. Pour revenir au fichier
  local : écrire `{}` dans `reglages.json`, arrêter le lecteur, effacer `reglages_recus.json`.
- Un nouveau réglage ne coupe jamais le titre en cours. Exception : un volume maximum plus bas
  s'applique tout de suite. `volume` est le volume de départ : il ne sert plus dès qu'elle a
  réglé le volume elle-même.
- Playlist retirée pendant l'écoute : elle disparaît de la liste, le titre en cours va jusqu'au
  bout (même après une pause ou une veille), puis la musique s'arrête et l'écran des playlists
  revient. Un court début du titre suivant peut s'entendre : il ne compte dans aucun signal.
- Podcast retiré pendant l'écoute : pareil, l'épisode en cours va jusqu'au bout, puis la musique
  s'arrête. « Retiré » veut dire absent d'une liste de podcasts valide, reçue du dépôt : un fichier
  illisible, une liste refusée ou absente ne retirent rien.
- Radio retirée pendant l'écoute : elle disparaît de la liste, et continue jusqu'à son arrêt (X, veille,
  autre musique). Ensuite, elle ne reprend pas.
- Les fichiers d'un podcast retiré sont effacés après 30 jours, même avec un cœur. Le cœur reste dans le journal. Les
  30 jours se comptent avec l'heure donnée par GitHub, si deux lectures de suite s'accordent :
  l'horloge du Pi peut être fausse, et ne fait rien effacer. Remis avant, le podcast revient avec
  ses fichiers et ses cœurs. Les fichiers, les dossiers et la pochette ajoutés par les parents ne sont
  jamais effacés, et restent visibles.
- Moins d'épisodes par podcast : les plus anciens sont effacés à la prochaine vérification du
  podcast (6 h au plus), sauf ceux qui ont un cœur.

État : fichier `etat-lecteur.json` (le Pi) ou `etat-simulateur.json` (le Mac), sur la branche
`etat`, qui n'a aucun lien avec `main`. On peut l'effacer sans risque : le lecteur la recrée.

- Contenu : date (l'heure de GitHub : celle du Pi peut être fausse), titre et playlist en cours,
  lecture ou pause, veille, volume, réglages appliqués et refusés, version de `reglages.json` lue
  (`reglages.version`, son empreinte Git), playlists et podcasts avec leur nom, leur nombre de
  titres et l'erreur s'ils ne se lisent pas (`contenu`), 100 derniers avis, 30 derniers signaux,
  suggestions, connexion Spotify (« non » seulement après 1 min sans connexion), versions du code et
  de Soloist, place libre, dernière erreur. 60 Ko au plus.
- Jamais : nom de réseau, mot de passe, clé, nom de compte, ni ce qui suit « ? » dans l'adresse
  d'un podcast ou d'une radio (écrit `?…`, pour dire que l'adresse n'est pas entière).
- Déposé seulement si quelque chose change (la date et la place libre seules ne comptent pas), au
  plus toutes les 5 min. Trois exceptions :
  - une fois par nouvelle version de `reglages.json`, dès que les réglages sont en place, même si
    l'un d'eux est refusé. Il attend 15 s au plus les titres d'une nouvelle playlist. Les 5 min
    repartent de ce dépôt ;
  - une fois au début de la veille : le Wi-Fi attend ce dépôt 8 s au plus ;
  - après 30 min sans dépôt, même si rien n'a changé : le site sait ainsi que le lecteur est allumé
    et connecté. Le temps se compte avec l'heure de GitHub, seulement si elle est sûre. Un lecteur
    rallumé dans le même état donne donc vite de ses nouvelles. Durée : `RAPPEL`, dans
    `lecteur/echange.py` (0 : jamais).
- Rien pendant la veille ni pendant le mode configuration. Après une panne ou un refus de GitHub,
  les attentes passent avant tout dépôt.
- Le lecteur vérifie avant chaque dépôt que le dépôt GitHub est privé. Sinon, il ne dépose rien.
- Dans le simulateur, http://127.0.0.1:8090/etat-parents montre l'état tel qu'il serait déposé.

La clé GitHub, une fois par appareil :

1. Sur github.com : photo de profil > Settings > Developer settings > Personal access tokens >
   Fine-grained tokens > Generate new token.
2. Resource owner : le compte du dépôt. Repository access : Only select repositories, puis
   seulement le dépôt privé. Permissions, Repository permissions : Contents, « Read and write »
   (Metadata, « Read-only », s'ajoute seul). Rien d'autre.
3. Generate token, copier la clé, puis dans Terminal : `installation/cle-depot.sh`

- La clé est rangée dans `local/cle_depot.json`, lisible par ce seul compte. Elle part seulement
  vers api.github.com, en https. Une redirection n'est jamais suivie.
- Clé refusée ou expirée : le lecteur continue avec ses réglages, essaie de moins en moins souvent
  (5 min, puis 10 min, jusqu'à 6 h) et le dit dans son journal. Relancer le script avec une
  nouvelle clé suffit, sans redémarrer.
- Appareil perdu : supprimer sa clé sur GitHub, dans la même page.

## Site des parents

Le dossier `docs/` est un site pour téléphone : GitHub Pages le sert tel quel. Il lit et écrit le
dépôt privé avec une clé GitHub, une par appareil, créée comme celle du lecteur, avec le compte à
qui est le dépôt : GitHub refuse les clés « fine-grained » d'un compte seulement invité.

Cinq onglets. Le site s'ouvre sur Maintenant :

- Maintenant : titre en cours ou en pause, playlist et volume, ou « En veille », et l'heure des
  dernières nouvelles (jusqu'à 5 min de retard). Pas de commande à distance.
- Écoute : titres à retirer peut-être, avec la raison et un bouton qui ouvre le titre dans Spotify
  (c'est là-bas que le parent le retire), cœurs, visages tristes et 30 derniers signaux. Pas de
  bouton pour un épisode de podcast ou un fichier du lecteur. Pas de temps d'écoute.
- Contenu : ajouter, retirer, ranger et renommer les playlists, les podcasts et les radios, et
  remettre ce qui a été retiré depuis 30 jours.
- Réglages : volumes, épisodes gardés, durées de veille.
- Santé : Spotify connecté ou non, place libre, dernière erreur, playlists et podcasts qui ne se
  chargent pas, versions du lecteur et de Soloist. Une version de Soloist marche 90 jours : alerte
  14 jours avant la fin. Un point sur l'onglet dit qu'il y a quelque chose à regarder.

Comment il marche :

- « Éteint ou sans Internet » : après 45 min sans nouvelles, hors veille. Un lecteur allumé et
  connecté donne des nouvelles au moins toutes les 30 min. Les 15 min de plus laissent passer un envoi
  raté et les essais suivants. Durée : `SILENCE`, dans `docs/etat.js`, à garder plus longue que
  `RAPPEL`. Un téléphone sans Internet n'accuse pas le lecteur : le temps se compte jusqu'à la
  dernière lecture réussie. Si la batterie se vide pendant la veille, le site reste sur « En veille ».
- « Retirés récemment » : la liste vient de l'historique de `reglages.json`, que GitHub garde. Elle
  est donc la même pour les deux parents, elle voit aussi un retrait fait à la main, et le format du
  fichier ne change pas. Le droit Contents de la clé suffit. « Remettre » rend l'adresse et le nom
  choisi, puis attend « Enregistrer ». Une adresse dont le lecteur a caché une partie n'a pas de
  bouton.
- Un champ absent, vide ou inconnu dans l'état ne bloque rien : le site montre ce qu'il a.
- Rien ne change avant « Enregistrer ». Le site écrit seulement `reglages.json`, sur `main`, et
  seulement les réglages changés. Il garde ce qu'il ne connaît pas, et `attente_podcasts`, qu'il ne
  montre pas. Un travail pas enregistré reste sur l'appareil.
- Reçu, en attente ou refusé : le site compare `reglages.json` et l'état. Il lit l'état du lecteur,
  sinon celui du simulateur. La réponse du lecteur arrive en 1 à 2 min : après « Enregistrer », le
  site relit toutes les 15 s tant qu'un réglage est en attente, 3 min au plus, puis toutes les 60 s.
- « À mettre à jour » : le lecteur a une version sans les radios. Il garde tous ses autres réglages, et
  relit `reglages.json` en entier après sa mise à jour. Le site le voit à l'état : il donne tous les
  réglages que ce lecteur connaît.
- Spotify pas connecté sur le lecteur : une ligne le dit dans la carte « Le lecteur ».
- Deux parents en même temps : le site montre ce qui est différent et demande quoi garder.
- La clé et l'adresse du dépôt privé sont dans la mémoire du navigateur (noms qui commencent par
  `lecteur-musique.`). La clé part seulement vers api.github.com. « Oublier la clé sur cet
  appareil » efface tout. Un dépôt public est refusé, à la connexion et avant chaque enregistrement.
- Les autres sites de la même adresse github.io peuvent lire cette mémoire : n'y mettre que des
  sites de confiance.
- Podcasts et radios proposés : deux courtes listes, `docs/podcasts.js` et `docs/radios.js`, faciles à
  compléter. Une radio ajoutée n'est plus proposée. Avant d'en proposer une autre, l'essayer avec le
  lecteur, et compter ses Mo par heure.
- Après un changement du site : augmenter le numéro `?v=` partout dans `docs/index.html` et dans
  `docs/site.webmanifest`, pour que les téléphones prennent les nouveaux fichiers.

Sur l'écran d'accueil, le site s'ouvre comme une app :

- iPhone : ouvrir le site dans Safari, bouton Partager, « Sur l'écran d'accueil ». Ouvrir ensuite
  l'app, et coller la clé dans l'app, pas dans Safari : leurs mémoires sont séparées, et Safari peut
  effacer la sienne après 7 jours sans visite du site.
- Android : menu du navigateur, « Installer l'application » ou « Ajouter à l'écran d'accueil ». Une
  clé déjà enregistrée dans ce navigateur reste.

Essayer à la main avec un faux dépôt : `node outils/essai_site.mjs --serveur`

Mise en ligne, une seule fois, sur github.com, dans ce dépôt : Settings > Pages (partie « Code,
planning, and automation ») > Build and deployment > Source : Deploy from a branch > Branch : `main`,
dossier `/docs` > Save. L'adresse apparaît sur la même page, après 10 min au plus.

## Contenu

- `lecteur/app.py` : écrans, boutons et protections.
- `lecteur/rendu.py` : dessin des écrans (240 x 240 pixels).
- `lecteur/simulateur.py` : écran et boutons dans le navigateur.
- `lecteur/pirate_audio.py` : écran et boutons du Pi (carte Pirate Audio).
- `lecteur/soloist.py` : connexion à l'API WebSocket de Soloist, et sa relance sur le Pi.
- `lecteur/bibliotheque.py` : playlists, titres et images (API Web de Spotify,
  et dossiers de fichiers hors ligne).
- `lecteur/joueur_local.py` et `lecteur/joueur_mac.js` : lecture des fichiers et des radios
  (mpv sur le Pi, AVFoundation sur le Mac).
- `lecteur/podcasts.py` : téléchargement automatique des podcasts.
- `lecteur/reseau.py` : le lecteur a-t-il Internet ?
- `lecteur/signaux.py` : signaux d'écoute et suggestions pour les parents.
- `lecteur/wifi.py` : Wi-Fi coupé en veille et mode configuration (simulé sur le Mac).
- `lecteur/wifi_nm.py` : le même, sur le Pi, avec NetworkManager.
- `lecteur/configuration.py`, `lecteur/page_wifi.py`, `lecteur/codeqr.py` : déroulement du mode
  configuration, page du téléphone et codes QR.
- `lecteur/echange.py` : échange avec le dépôt privé, dans un fil à part.
- `lecteur/depot.py` : demandes à GitHub et rangement de la clé.
- `lecteur/reglages.py` : contrôle des réglages reçus.
- `lecteur/etat.py` : contenu de l'état déposé.
- `lecteur/cle_depot.py` : vérification et enregistrement de la clé, lancé par
  `installation/cle-depot.sh`.
- `lecteur/version.txt` : rempli par `git archive` avec le numéro et la date du commit.
- `lecteur/spotify_web.py` : connexion à l'API Web de Spotify (méthode PKCE,
  sans secret). Première connexion : `python3 lecteur/spotify_web.py`. Sans navigateur (le Pi), il
  affiche l'adresse à ouvrir sur le Mac. Sans autorisation, ou quand elle a expiré, le lecteur montre
  les fichiers et les podcasts, l'état dit pourquoi les playlists manquent, et elles reviennent
  seules dès que la connexion est faite.
- `installation/` : script d'installation sur le Pi, services et mode d'emploi.
- `docs/` : le site des parents. `index.html` et `style.css` : la page. `site.js` : connexion, onglets,
  enregistrement, Contenu et Réglages. `vues.js` : Maintenant, Écoute et Santé. `etat.js` : lecture
  de l'état. `retires.js` : ce qui a été retiré, d'après l'historique. `regles.js` : contrôle des
  réglages (les mêmes que `lecteur/reglages.py`), liens collés, changements de deux parents.
  `github.js` : demandes à GitHub. `outils.js` : textes, dates et boutons. `podcasts.js` et
  `radios.js` : podcasts et radios proposés. `site.webmanifest` et `icone-*.png` : l'app de l'écran
  d'accueil.
- `outils/essai_3a.py` : essais de l'étape 3a.
- `outils/essai_3g.py` : essais automatiques du volume, des boutons et des avis
  (étape 3g), sans Soloist, sans son et sans toucher au dossier `local/`.
- `outils/essai_3h.py` : essais automatiques des podcasts (étape 3h), avec de faux flux
  sur un petit serveur local, sans Internet et sans toucher au dossier `local/`.
- `outils/essai_3f.py` : essais automatiques de la veille (étape 3f), avec des durées
  raccourcies.
- `outils/essai_3d.py` : essais automatiques des signaux d'écoute (étape 3d), avec une
  date simulée et une lecture accélérée.
- `outils/essai_wifi.py` : essais automatiques du mode configuration Wi-Fi, avec de faux
  réseaux.
- `outils/controle_materiel.py` : contrôle de l'écran, des boutons, du son et de la vitesse sur le Pi.
- `outils/essai_ecran.py` : essais automatiques de l'écran et des boutons du Pi, avec une fausse
  carte, de l'outil de contrôle et de la connexion à Spotify.
- `outils/essai_demarrage.py` : essais automatiques du démarrage : Internet ou horloge en retard,
  coupure de courant pendant l'écriture d'une playlist, d'une image ou du jeton. Avec un faux Spotify
  sur ce Mac.
- `outils/essai_soloist.py` : essais automatiques de la relance de Soloist, avec un faux Soloist et une
  fausse commande `systemctl`.
- `outils/essai_radio.py` : essais automatiques de la radio, avec un faux moteur audio, puis avec celui de
  la machine et un faux direct muet sur ce Mac : aucun essai n'appelle une vraie radio.
- `outils/essai_volume.py` : essais du niveau réel des fichiers et de la radio, comparé à celui d'un faux
  Soloist, à une sortie muette. Sur le Pi ou dans la machine virtuelle seulement (mpv et PipeWire).
- `outils/essai_3e.py` : essais automatiques de l'échange avec le dépôt privé et des podcasts
  retirés, avec un faux GitHub sur ce Mac : aucun essai n'appelle le vrai.
- `outils/essai_site.mjs` : essais automatiques du site, avec un faux GitHub et un Chrome caché
  (Node 22 ou plus récent, Google Chrome).
- `outils/etat_du_lecteur.py` : l'état que le vrai lecteur dépose après avoir lu un `reglages.json`, pour
  les essais du site. Il marche aussi avec le code d'une ancienne version.
- `outils/cas_reglages.json` : réglages justes et faux, avec la réponse attendue. La même liste sert
  aux essais du lecteur et du site.
- `outils/essais_communs.py` : faux Soloist, faux lecteur de fichiers, faux serveur de
  podcasts et lancement des groupes d'essais en même temps, pour les essais.

## Fichiers locaux (jamais dans Git)

Le dossier `local/` est ignoré par Git. Il contient :

- `config.json` : `{"spotify_client_id": "..."}`
- `spotify_token.json` : le jeton Spotify
- `lecteur.json` : nom de Soloist, volume de départ, volume maximum, playlists autorisées,
  podcasts, durées de la veille
- `cle_depot.json` : l'adresse du dépôt privé et la clé GitHub, lisible par ce seul compte
- `reglages_recus.json` : les derniers bons réglages reçus du dépôt privé
- `echange.json` : la date et l'empreinte du dernier état déposé
- `volume.json` : le dernier volume qu'elle a choisi
- `journal.jsonl` : les « j'aime », les « je n'aime pas » et les avis retirés (le
  dernier avis d'un titre compte)
- `signaux.jsonl` : les signaux d'écoute (titre passé, écoute complète, réécoute)
- `avancement.json` : les morceaux déjà entendus des longues histoires
- `positions.json` : où elle en est dans les longues histoires
- `musique/` : les fichiers audio hors ligne, dont les podcasts téléchargés
- `cache/` : playlists et images gardées pour aller plus vite. Sans Internet, le lecteur montre la
  dernière copie de chaque playlist. Une copie abîmée est refaite à la lecture suivante, une image
  abîmée est téléchargée à nouveau

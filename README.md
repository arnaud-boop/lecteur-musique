# lecteur-musique

Lecteur de musique et d'histoires sur Raspberry Pi.

Ce dépôt est public. Il ne contient aucune donnée personnelle, aucune clé et
aucun jeton. Les réglages et l'état du lecteur sont dans un dépôt privé séparé.

## Lancer le simulateur sur le Mac

1. Lancer Soloist dans Terminal (voir les notes du projet).
2. Dans le dossier du dépôt : `python3 -m lecteur`
3. Ouvrir http://127.0.0.1:8090 dans le navigateur.

Les boutons se cliquent à la souris, ou avec les touches A, B, X et Y du clavier.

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
- Le même volume vaut pour Spotify et pour les fichiers. Le lecteur retient son
  dernier volume dans `local/volume.json`, et le retrouve au redémarrage. Avant son
  premier réglage, il part du réglage `volume` de `local/lecteur.json`.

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
suggestions seront montrées aux parents dans le site.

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

## Réglages à distance et état (dépôt privé)

Les parents changent les réglages dans un dépôt GitHub privé, et le lecteur y dépose son état.
Sans clé enregistrée, rien de tout cela ne marche, et le lecteur garde `local/lecteur.json`.

Réglages : fichier `reglages.json`, branche `main`, écrit par les parents, jamais par le lecteur.

```json
{
  "playlists": ["spotify:playlist:...", {"adresse": "spotify:playlist:...", "nom": "Nom affiché"}],
  "podcasts": ["https://...", {"flux": "https://...", "nom": "Nom affiché"}],
  "episodes_par_podcast": 20,
  "volume": 30,
  "volume_max": 100,
  "veille_sans_musique": 30,
  "veille_avec_musique": 120,
  "attente_podcasts": 30
}
```

- Le lecteur le lit toutes les minutes quand il a Internet. Un réglage absent ne change rien.
- Limites : 1 à 50 playlists, 30 podcasts au plus (adresses `https://`), 1 à 100 épisodes, volumes
  de 0 à 100, veilles de 5 à 720 min, attente des podcasts de 0 à 240 min.
- Nom affiché d'une playlist ou d'un podcast : facultatif, 60 caractères au plus. Sans lui, la
  playlist garde son nom de Spotify. Nom de playlist faux : seul le nom est
  ignoré. Nom de podcast faux : la nouvelle liste des podcasts est refusée.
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
- Podcast retiré : il n'est plus mis à jour, mais ses épisodes restent. Moins d'épisodes par
  podcast : les plus anciens sont effacés à la prochaine vérification du podcast (6 h au plus),
  sauf ceux qui ont un cœur.

État : fichier `etat-lecteur.json` (le Pi) ou `etat-simulateur.json` (le Mac), sur la branche
`etat`, qui n'a aucun lien avec `main`. On peut l'effacer sans risque : le lecteur la recrée.

- Contenu : date, titre et playlist en cours, lecture ou pause, veille, volume, réglages appliqués
  et refusés, 100 derniers avis, 30 derniers signaux, suggestions, connexion Spotify, versions du
  code et de Soloist, place libre, dernière erreur. 60 Ko au plus.
- Jamais : nom de réseau, mot de passe, clé, nom de compte, ni ce qui suit « ? » dans l'adresse
  d'un podcast.
- Déposé seulement si quelque chose change (la date et la place libre seules ne comptent pas), au plus toutes les
  5 min, plus une fois au début de la veille : le Wi-Fi attend ce dépôt 8 s au plus. Rien pendant
  la veille ni pendant le mode configuration.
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

## Contenu

- `lecteur/app.py` : écrans, boutons et protections.
- `lecteur/rendu.py` : dessin des écrans (240 x 240 pixels).
- `lecteur/simulateur.py` : écran et boutons dans le navigateur.
- `lecteur/soloist.py` : connexion à l'API WebSocket de Soloist.
- `lecteur/bibliotheque.py` : playlists, titres et images (API Web de Spotify,
  et dossiers de fichiers hors ligne).
- `lecteur/joueur_local.py` et `lecteur/joueur_mac.js` : lecture des fichiers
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
  sans secret). Première connexion : `python3 lecteur/spotify_web.py`
- `installation/` : script d'installation sur le Pi, services et mode d'emploi.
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
- `outils/essai_3e.py` : essais automatiques de l'échange avec le dépôt privé, avec un faux GitHub
  sur ce Mac : aucun essai n'appelle le vrai.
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
- `cache/` : playlists et images gardées pour aller plus vite

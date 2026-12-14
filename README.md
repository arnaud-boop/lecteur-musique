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

| Bouton | Partout | Écran Lecture |
|---|---|---|
| A | Monter | Titre précédent. Maintenu 1 s : j'aime |
| B | Descendre | Titre suivant. Maintenu 1 s : je n'aime pas |
| X | Ouvrir, choisir | Pause ou lecture |
| Y | Retour | Retour à la liste des titres |

- Y maintenu 3 s : veille. En veille, Y maintenu 2 s : rallumage.
- X et Y maintenus 5 s : mode configuration.

## Protections

- Seules les playlists de `local/lecteur.json` peuvent jouer. Tout autre contenu
  (par exemple lancé par erreur depuis le téléphone d'un parent) est arrêté, et
  le lecteur revient à la musique de l'enfant.
- Le volume reste celui choisi par les parents.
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
  sous l'écran le titre en cours, sa position et sa durée (pour les essais : l'écran
  du lecteur n'affiche pas le temps).

## Contenu

- `lecteur/app.py` : écrans, boutons et protections.
- `lecteur/rendu.py` : dessin des écrans (240 x 240 pixels).
- `lecteur/simulateur.py` : écran et boutons dans le navigateur.
- `lecteur/soloist.py` : connexion à l'API WebSocket de Soloist.
- `lecteur/bibliotheque.py` : playlists, titres et images (API Web de Spotify,
  et dossiers de fichiers hors ligne).
- `lecteur/joueur_local.py` et `lecteur/joueur_mac.js` : lecture des fichiers
  (mpv sur le Pi, AVFoundation sur le Mac).
- `lecteur/reseau.py` : le lecteur a-t-il Internet ?
- `lecteur/spotify_web.py` : connexion à l'API Web de Spotify (méthode PKCE,
  sans secret). Première connexion : `python3 lecteur/spotify_web.py`
- `outils/essai_3a.py` : essais de l'étape 3a.

## Fichiers locaux (jamais dans Git)

Le dossier `local/` est ignoré par Git. Il contient :

- `config.json` : `{"spotify_client_id": "..."}`
- `spotify_token.json` : le jeton Spotify
- `lecteur.json` : nom de Soloist, volume, playlists autorisées
- `journal.jsonl` : les « j'aime » et « je n'aime pas »
- `positions.json` : où elle en est dans les longues histoires
- `musique/` : les fichiers audio hors ligne
- `cache/` : playlists et images gardées pour aller plus vite

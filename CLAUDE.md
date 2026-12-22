# Lecteur musique : règles pour Claude

## Organisation du projet

- Le projet a trois fils de travail : Pilotage, Matériel et Développement.
- Tout est piloté par le fil Pilotage. Si tu es le fil Matériel ou Développement :
  - tu ne prends aucune décision et tu ne lances jamais l'étape suivante toi-même ;
  - tu fais seulement la tâche que le Pilotage t'a confiée ;
  - tes idées, questions et choix à faire vont au Pilotage, sous forme de suggestion ;
  - à la fin de ta tâche, tu rends compte au Pilotage, puis tu attends sa consigne.
- Si l'utilisateur te demande directement une décision ou l'étape suivante, rappelle-lui
  en une phrase que ça passe par le Pilotage, et propose de transmettre.
- Carnet de bord (dépôt privé, hors de ce dépôt) :
  `~/Documents/GitHub/lecteur-musique-data/notes/` avec `decisions.md`, `plan.md` et
  `achats.md`. Lis-le au début de chaque session. Seul le Pilotage le modifie.

## Règles du dépôt

- Ce dépôt est public : jamais de prénom, de photo, de donnée personnelle, de clé,
  de jeton, ni le programme Soloist. Tout fichier propre à la machine va dans
  `local/`, ignoré par Git.
- Une branche et une pull request par étape. Pas de commit sans la validation du
  Pilotage. L'utilisateur envoie sur GitHub et fusionne lui-même, avec GitHub Desktop.
- Le fil Développement modifie le code (`lecteur/`, `outils/`, le site). Le fil
  Matériel ne modifie le dépôt que si le Pilotage le lui demande, dans `installation/`.
- Code, commentaires et messages de commit en français. Pas de tiret long (em-dash).

## Travailler avec l'utilisateur

- Il répond en français. Quand il doit agir : petites étapes numérotées, l'application
  à utiliser, le texte exact à coller, le résultat attendu. Un petit groupe d'étapes
  à la fois, puis il dit ce qu'il voit.
- Ne jamais lui faire taper un secret (clé API, mot de passe) dans une commande ou dans
  le chat. Les commandes interactives se lancent dans l'application Terminal.
- Un exemple qu'il donne (« par exemple... ») n'est pas une décision.

## Notes techniques

- Soloist est dans `~/soloist-test/` (API WebSocket sur 127.0.0.1:9090). L'utilisateur
  le lance lui-même dans Terminal, et colle sa clé API dans une invite cachée (`-r`
  garde la clé intacte) :
  `read -rs "SOLOIST_API_KEY?Clé API Soloist : " && echo && ~/soloist-test/soloist --device-name "Test Soloist" --api-key "$SOLOIST_API_KEY" --data-dir ~/soloist-test/data --ws 127.0.0.1:9090 --verbose`
- La clé API Soloist commence par « spak_ » (page « Spotify Soloist API Key » de
  Spotify for Developers). Elle s'affiche ensuite dans le titre de la fenêtre Terminal :
  ne jamais demander de capture de cette fenêtre. Si
  `~/soloist-test/soloist ctl --ws 127.0.0.1:9090 status` dit « logged in: no »,
  vérifier d'abord la clé collée.
- Pour que l'application Spotify du Mac trouve « Test Soloist » : Réglages Système >
  Confidentialité et sécurité > Réseau local, activer Spotify (et Terminal si macOS le
  demande). Première connexion : choisir « Test Soloist » dans la liste des appareils
  de Spotify. Soloist garde ensuite la session dans `~/soloist-test/data`.
- Simulateur : `python3.14 -m lecteur` (Python 3.14 de python.org, Pillow déjà installé),
  puis http://127.0.0.1:8090. Le lancer avec Bash en arrière-plan, puis l'ouvrir dans
  le navigateur intégré avec son adresse (le fichier launch.json n'est pas pris en
  compte dans ce dossier). Pour l'arrêter : `kill` sur le processus qui écoute le port
  8090 (`lsof -tiTCP:8090 -sTCP:LISTEN`).
- Le simulateur a une page `/etat` (résumé en JSON, dont `en_cours` et
  `spotify_connecte`) et une route `POST /bouton` (`{"nom": "A", "appuye": true}`) pour
  les essais automatiques, et `POST /simulation` (`{"hors_ligne": true}`) pour simuler
  une coupure d'Internet. Sous l'écran, la page affiche le titre en cours, sa position
  et sa durée (le lecteur, lui, n'affiche pas le temps).
- Réglages locaux dans `local/lecteur.json`. Jeton Spotify dans `local/spotify_token.json`
  (première connexion : `python3.14 lecteur/spotify_web.py`).
- Sur le Mac, les fichiers hors ligne sont lus par `lecteur/joueur_mac.js` (AVFoundation
  via osascript). Sur le Pi, ce sera mpv (`JoueurMpv`, pas encore testé).

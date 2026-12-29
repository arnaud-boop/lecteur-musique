"""Réglages du lecteur.

Les réglages de départ sont dans local/lecteur.json (hors de Git), que le lecteur ne réécrit
jamais. Ceux que les parents changent dans le dépôt privé passent avant (voir reglages.py).
"""
import json
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
LOCAL = RACINE / "local"
CACHE = LOCAL / "cache"
FICHIER = LOCAL / "lecteur.json"

DEFAUT = {
    "nom_appareil": "Test Soloist",   # nom de Soloist dans la liste des appareils Spotify
    "soloist_ws": "127.0.0.1:9090",   # adresse de l'API WebSocket de Soloist
    "volume": 30,                     # volume de départ, avant son premier réglage (0 à 100)
    "volume_max": 100,                # elle règle le volume de 0 à ce maximum (0 à 100)
    "playlists": [],                  # adresses spotify:playlist:... autorisées, dans l'ordre
    "dossier_musique": "",            # fichiers hors ligne ; vide = local/musique
    "podcasts": [],                   # adresses des flux RSS des podcasts à télécharger
    "radios": [],                     # radios en direct : {"adresse": "https://...", "nom": "..."}
    "episodes_par_podcast": 20,       # nombre d'épisodes gardés pour chaque podcast
    "veille_sans_musique": 30,        # minutes sans musique ni appui avant la veille automatique
    "veille_avec_musique": 120,       # minutes de musique sans appui avant la veille automatique
    "attente_podcasts": 30,           # en veille, minutes d'attente des podcasts avant de couper le Wi-Fi
}


def charger():
    LOCAL.mkdir(exist_ok=True)
    if not FICHIER.exists():
        FICHIER.write_text(json.dumps(DEFAUT, indent=2, ensure_ascii=False) + "\n")
    cfg = dict(DEFAUT)
    cfg.update(json.loads(FICHIER.read_text()))
    if not cfg["dossier_musique"]:
        cfg["dossier_musique"] = str(LOCAL / "musique")
    return cfg

"""Playlists, titres et images.

- Playlists Spotify : lues avec l'API Web, gardées dans local/cache/. Si Internet
  manque, le lecteur affiche la dernière version connue.
- Playlists du lecteur (hors ligne) : un dossier par playlist dans le dossier de
  musique. Le nom du dossier est le nom affiché, cover.jpg sert de pochette, et
  les fichiers sont joués dans l'ordre de leur nom. Un podcast affiche son titre.
"""
import hashlib
import http.client
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from . import config
from .spotify_web import SansAutorisation, api

ATTENTE_APRES_ECHEC = 30  # secondes avant de réessayer une image
EXTENSIONS_AUDIO = {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wav", ".aif", ".aiff"}
POCHETTES = ("cover.jpg", "cover.jpeg", "cover.png", "folder.jpg", "folder.png", "pochette.jpg", "pochette.png")
DOSSIERS_IGNORES = {"retirés", "retires"}
RAISON_AUTORISATION = "le lecteur n'a pas l'autorisation de Spotify, ou elle a expiré : refaire sa connexion à Spotify"


def _id(uri):
    return uri.rsplit(":", 1)[-1]


def _ordre_naturel(nom):
    """« 2 - Titre » avant « 10 - Titre »."""
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", nom)]


def _nom_affiche(nom_fichier):
    """« 03 - Le_petit_ours.mp3 » devient « Le petit ours » ; « 2026-08-28 - Le panda.m4a »
    devient « Le panda »."""
    base = Path(nom_fichier).stem
    sans_date = re.sub(r"^\s*\d{4}-\d{2}-\d{2}\s*[-._)]*\s*", "", base)
    if sans_date != base:
        base = sans_date or base
    else:
        base = re.sub(r"^\s*\d+\s*[-._)]*\s*", "", base) or base
    return base.replace("_", " ").strip()


def _podcast(sous):
    """Ce que le lecteur a téléchargé dans ce dossier (fichier .podcast.json, voir podcasts.py) :
    ({"flux", "retire", "titre"}, {nom du fichier -> infos, du plus récent au plus ancien}).
    Vides pour un dossier des parents."""
    try:
        manif = json.loads((sous / ".podcast.json").read_text(encoding="utf-8"))
        episodes = sorted(manif["episodes"].values(), key=lambda ep: -(ep.get("date") or 0))
        infos = {"flux": manif["flux"], "retire": manif.get("retire") is not None, "titre": manif.get("titre")}
        return infos, {ep["fichier"]: ep for ep in episodes}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, {}


def charger_locales(dossier):
    """Lit les playlists du lecteur : un sous-dossier = une playlist.

    Dossier de podcast : les épisodes du plus récent au plus ancien, avec leur vrai titre et
    leur image, puis les fichiers ajoutés par les parents. Autre dossier : l'ordre des noms.
    """
    dossier = Path(dossier)
    if not dossier.is_dir():
        return []
    playlists = []
    for sous in sorted(dossier.iterdir(), key=lambda p: _ordre_naturel(p.name)):
        if not sous.is_dir() or sous.name.startswith(".") or sous.name.lower() in DOSSIERS_IGNORES:
            continue
        # Les noms qui commencent par un point sont cachés : fichiers en cours de téléchargement,
        # .podcast.json, images des épisodes.
        contenu = {f.name.lower(): f for f in sous.iterdir() if not f.name.startswith(".")}
        fichiers = sorted((f for f in contenu.values() if f.suffix.lower() in EXTENSIONS_AUDIO),
                          key=lambda f: _ordre_naturel(f.name))
        if not fichiers:
            continue
        pochette = next((str(contenu[n]) for n in POCHETTES if n in contenu), None)
        podcast, episodes = _podcast(sous)
        if episodes:
            rang = {nom: i for i, nom in enumerate(episodes)}
            fichiers.sort(key=lambda f: (0, rang[f.name]) if f.name in rang else (1, 0))

        def image_de(ep):
            image = ep.get("image")
            return str(sous / image) if image and (sous / image).is_file() else pochette

        titres = []
        for f in fichiers:
            ep = episodes.get(f.name, {})
            titres.append({
                "uri": "local:" + f.relative_to(dossier).as_posix(),
                "nom": ep.get("titre") or _nom_affiche(f.name),
                "artistes": sous.name,
                "image": image_de(ep),
                "vignette": image_de(ep),
                "duree_ms": int((ep.get("duree") or 0) * 1000),
                "jouable": True,
                "chemin": str(f),
                "episode": f.name in episodes,
            })
        playlists.append({"uri": "local:" + sous.name, "nom": sous.name, "image": pochette,
                          "titres": titres, "source": "local", **({"podcast": podcast} if podcast else {})})
    return playlists


def _image_adaptee(images, largeur_min):
    """Choisit la plus petite image d'au moins `largeur_min` pixels."""
    images = sorted((i for i in images or [] if i.get("url")), key=lambda i: i.get("width") or 0)
    for i in images:
        if (i.get("width") or 0) >= largeur_min:
            return i["url"]
    return images[-1]["url"] if images else None


class SpotifyRefuse(RuntimeError):
    def __init__(self, quoi, code):
        super().__init__(f"{quoi} : réponse {code}")
        self.code = code


def raison_spotify(erreur):
    """Pourquoi une playlist n'a pas été lue, pour les parents."""
    if isinstance(erreur, SansAutorisation):
        return RAISON_AUTORISATION
    if getattr(erreur, "code", None) in (400, 403, 404):
        return "Spotify refuse cette playlist : elle n'existe plus, ou elle n'est ni à toi ni collaborative"
    return "Spotify n'a pas donné cette playlist au dernier essai"


def _ecrire_d_un_coup(fichier, octets):
    """À côté, puis d'un coup : une coupure de courant laisse l'ancien fichier ou le nouveau."""
    tmp = fichier.with_suffix(".tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(octets)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(fichier)
    except OSError:
        tmp.unlink(missing_ok=True)     # disque plein : une moitié de fichier ne doit pas prendre la place
        raise


def _decoder(octets):
    """L'image entière. Une image abîmée ou coupée donne une erreur."""
    return Image.open(io.BytesIO(octets)).convert("RGB")


def nature_echec(erreur):
    """« refus » : Spotify a répondu non, relire ne changerait rien. « coupure » : pas de réponse,
    sans doute pas d'Internet. « panne » : une autre erreur, qui peut passer."""
    if isinstance(erreur, SansAutorisation) or (isinstance(erreur, SpotifyRefuse) and erreur.code in (400, 403, 404)):
        return "refus"
    if isinstance(erreur, (OSError, http.client.HTTPException)) and not isinstance(erreur, urllib.error.HTTPError):
        return "coupure"
    return "panne"


class Bibliotheque:
    def __init__(self, sur_change):
        self.sur_change = sur_change  # appelé quand une image vient d'arriver
        self.dossier = config.CACHE
        (self.dossier / "playlists").mkdir(parents=True, exist_ok=True)
        (self.dossier / "images").mkdir(parents=True, exist_ok=True)
        self._images = {}
        self._en_cours = set()
        self._echecs = {}
        self._verrou = threading.Lock()
        self._verrou_copies = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="image")
        self._appareil = None

    # Playlists

    def charger_playlist(self, uri):
        """La playlist lue chez Spotify. Sinon sa dernière copie, avec « echec » (voir nature_echec)."""
        pid = _id(uri)
        fichier = self.dossier / "playlists" / f"{pid}.json"
        try:
            code, meta = api("GET", f"/playlists/{pid}", params={"fields": "name,images"})
            if code != 200:
                raise SpotifyRefuse("playlist", code)
            titres = []
            chemin, params = f"/playlists/{pid}/items", {"limit": 50}
            while chemin:
                code, page = api("GET", chemin, params=params)
                if code != 200:
                    raise SpotifyRefuse("titres", code)
                for x in page.get("items", []):
                    t = x.get("item") or x.get("track") or {}
                    if not t.get("uri"):
                        continue
                    images = (t.get("album") or {}).get("images") or t.get("images") or []
                    # Un fichier local ajouté à une playlist peut avoir un artiste sans nom.
                    artistes = ", ".join(n for n in (a.get("name") for a in t.get("artists") or []) if n)
                    # Épisode de podcast (histoires) : l'« album » est le nom de l'émission.
                    emission = (t.get("show") or {}).get("name") or (t.get("album") or {}).get("name") or ""
                    titres.append({
                        "uri": t["uri"],
                        "nom": t.get("name") or "?",
                        "artistes": artistes or emission,
                        "image": _image_adaptee(images, 300),
                        "vignette": _image_adaptee(images, 60),
                        "duree_ms": t.get("duration_ms") or 0,
                        "jouable": t.get("is_playable", True) is not False,
                    })
                chemin, params = page.get("next"), None
            playlist = {
                "uri": uri,
                "nom": meta.get("name") or "?",
                "image": _image_adaptee(meta.get("images"), 300),
                "titres": titres,
            }
        except Exception as e:
            playlist = self._lire_copie(fichier)
            if not playlist:
                raise
            playlist["echec"] = nature_echec(e)
            if playlist["echec"] == "refus":
                playlist["erreur"] = raison_spotify(e)  # pas une simple coupure : les parents doivent le savoir
            return playlist
        try:
            self._ecrire_copie(fichier, playlist)
        except OSError as e:
            print("Copie de la playlist non gardée :", e, flush=True)
        return playlist

    def _ecrire_copie(self, fichier, playlist):
        with self._verrou_copies:       # deux lectures peuvent finir en même temps
            _ecrire_d_un_coup(fichier, json.dumps(playlist, ensure_ascii=False).encode())

    def _lire_copie(self, fichier):
        """La dernière version connue. None si elle n'existe pas, ou si elle est abîmée : elle sera
        refaite à la prochaine lecture réussie."""
        try:
            playlist = json.loads(fichier.read_text(encoding="utf-8"))
            if playlist["uri"] and playlist["nom"] and isinstance(playlist["titres"], list):
                return playlist
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError):
            pass
        print("Copie de playlist abîmée, pas utilisée :", fichier.name, flush=True)
        return None

    # Images (téléchargées en arrière-plan)

    def image(self, url, taille):
        """Renvoie l'image redimensionnée, ou None si elle n'est pas encore prête."""
        if not url:
            return None
        cle = (url, taille)
        with self._verrou:
            if cle in self._images:
                return self._images[cle]
            # Une adresse à la fois, même en deux tailles : un seul téléchargement, une seule écriture.
            # La deuxième taille est redemandée quand la première arrive (sur_change).
            if url in self._en_cours or time.time() - self._echecs.get(url, 0) < ATTENTE_APRES_ECHEC:
                return None
            self._en_cours.add(url)
        self._pool.submit(self._preparer, url, taille)
        return None

    def _preparer(self, url, taille):
        try:
            if url.startswith("http"):
                img = self._image_internet(url)
            else:
                img = _decoder(Path(url).read_bytes())      # pochette d'une playlist du lecteur : jamais effacée
            img = img.resize((taille, taille), Image.LANCZOS)
        except Exception:
            img = None
        with self._verrou:
            self._en_cours.discard(url)
            if img is None:
                self._echecs[url] = time.time()
            else:
                self._images[(url, taille)] = img
        if img is not None:
            self.sur_change()

    def _image_internet(self, url):
        """L'image gardée dans cache/images, sinon téléchargée. Une image gardée abîmée est retirée :
        elle sera téléchargée à nouveau après l'attente habituelle."""
        fichier = self.dossier / "images" / (hashlib.sha1(url.encode()).hexdigest() + ".jpg")
        if fichier.exists():
            octets = fichier.read_bytes()       # lecture impossible : l'image n'est pas forcément abîmée
            try:
                return _decoder(octets)
            except MemoryError:
                raise
            except Exception:
                print("Image abîmée, retirée du cache :", fichier.name, flush=True)
                fichier.unlink()
                raise
        req = urllib.request.Request(url, headers={"User-Agent": "lecteur-musique"})
        with urllib.request.urlopen(req, timeout=15) as r:
            octets = r.read()
        img = _decoder(octets)                  # illisible : elle n'est pas gardée
        try:
            _ecrire_d_un_coup(fichier, octets)
        except OSError as e:
            print("Image non gardée :", e, flush=True)
        return img

    # Lecture à un titre précis, avec l'API Web

    def demarrer(self, nom_appareil, contexte, titre_uri=None):
        """Démarre `contexte` sur Soloist, au titre `titre_uri`. Renvoie True si accepté."""
        appareil = self._trouver_appareil(nom_appareil)
        if not appareil:
            return False
        corps = {"context_uri": contexte}
        if titre_uri:
            corps["offset"] = {"uri": titre_uri}
        code, _ = api("PUT", "/me/player/play", params={"device_id": appareil}, corps=corps)
        if code == 404:
            self._appareil = None  # l'identifiant a changé : on le recherchera
        return code in (200, 202, 204)

    def _trouver_appareil(self, nom):
        if self._appareil:
            return self._appareil
        code, d = api("GET", "/me/player/devices")
        if code == 200:
            for a in d.get("devices", []):
                if a.get("name") == nom:
                    self._appareil = a.get("id")
        return self._appareil

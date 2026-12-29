"""Outils communs aux essais automatiques (essai_3g.py, essai_3h.py, essai_3f.py).

- FauxSoloist : remplace Soloist, sans réseau, avec les mêmes messages ;
- FauxJoueur : lecteur de fichiers sans son ;
- Groupe : un groupe d'essais indépendant, avec son dossier temporaire (local/ et musique/)
  et, si besoin, son lecteur ;
- Serveur et FauxPodcast : petit serveur local de faux podcasts ;
- lancer() : lance les groupes en même temps, puis affiche les résultats dans l'ordre.
Rien n'est lu ni écrit dans le vrai dossier local/, et rien ne passe par Internet.
"""
import io
import json
import os
import sys
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lecteur import app, bibliotheque, config, configuration, podcasts, spotify_web, wifi  # noqa: E402
from lecteur.bibliotheque import Bibliotheque, charger_locales  # noqa: E402

SPOTIFY = "spotify:playlist:essai"
TITRES_SPOTIFY = [f"spotify:track:essai{k}" for k in range(1, 5)]
DOSSIERS = ["Fichiers 1", "Fichiers 2", "Fichiers 3"]
FICHIERS = ["01 - Premier.m4a", "02 - Deuxième.m4a", "03 - Troisième.m4a"]
DEBUT = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)
HEURE = 3600

ERREURS = []                    # erreurs attrapées dans les boucles des lecteurs
_creation = threading.Lock()    # config.LOCAL est commun : on crée un lecteur à la fois


# Faux Soloist, faux lecteur de fichiers, fausse sortie

class FauxSoloist:
    """Remplace lecteur.soloist.Soloist : pas de réseau, mêmes messages que le vrai."""
    DUREE_MS = 200000   # durée de chaque titre
    VITESSE = 1.0       # lecture accélérée (essais des signaux d'écoute)

    def __init__(self, adresse, sur_evenement):
        self.sur_evenement = sur_evenement
        self.commandes = []
        self.connecte = True
        self.volume = 30
        self.status = "paused"
        self.contexte = None
        self.index = 0
        self.position_ms, self.horodatage = 0.0, time.time() * 1000
        threading.Timer(0.05, self._connexion).start()

    # Position : elle avance quand le titre joue, comme dans les messages du vrai Soloist

    def _pos(self):
        avance = (time.time() * 1000 - self.horodatage) * self.VITESSE if self.status == "playing" else 0
        return min(self.DUREE_MS, self.position_ms + avance)

    def _caler(self, position_ms=None):
        self.position_ms = self._pos() if position_ms is None else position_ms
        self.horodatage = time.time() * 1000

    def _position(self):
        return {"position_ms": int(self._pos()), "timestamp_ms": int(time.time() * 1000),
                "speed": self.VITESSE if self.status == "playing" else 0}

    def _envoyer_position(self):
        self.sur_evenement({"type": "position_sync", "position": self._position()})

    def _item(self):
        return {"uri": TITRES_SPOTIFY[self.index],
                "decorations": {"identity": {"name": f"Titre {self.index + 1}"},
                                "playback": {"duration_ms": self.DUREE_MS}}}

    def _etat(self):
        ev = {"type": "playback_state", "status": self.status, "volume": self.volume,
              "is_active": True, "options": {"shuffle": False, "repeat": "context"},
              "position": self._position()}
        if self.contexte:
            ev["context"] = {"uri": self.contexte}
            ev["item"] = self._item()
        return ev

    def _connexion(self):
        self.sur_evenement({"type": "_connecte"})
        self.sur_evenement({"type": "auth_state", "logged_in": True})
        self.sur_evenement(self._etat())

    def commande(self, nom, **champs):
        self.commandes.append((nom, champs))
        threading.Timer(0.05, self._repondre, (nom, champs)).start()
        return True

    def _repondre(self, nom, champs):
        if nom == "set_volume":
            self.volume = champs["volume"]
            self.sur_evenement({"type": "volume_changed", "volume": self.volume})
        elif nom in ("pause", "play"):
            self._caler()
            self.status = "paused" if nom == "pause" else "playing"
            self.sur_evenement({"type": "playback_changed", "status": self.status})
            self._envoyer_position()
        elif nom == "skip_prev" and self._pos() > 3000:
            self._caler(0)                 # comme Spotify : d'abord le début du titre
            self._envoyer_position()
        elif nom in ("skip_next", "skip_prev"):
            self.index = (self.index + (1 if nom == "skip_next" else -1)) % len(TITRES_SPOTIFY)
            self._caler(0)
            self.sur_evenement({"type": "track_changed", "item": self._item()})
            self._envoyer_position()
        elif nom == "activate":
            self.sur_evenement({"type": "device_changed", "is_active": True})

    def demarrer(self, contexte, titre_uri):
        """Appelé par la fausse API Web : la playlist démarre au titre demandé, après les
        commandes déjà envoyées (comme le vrai Soloist, qui les traite dans l'ordre)."""
        threading.Timer(0.1, self._demarrer, (contexte, titre_uri)).start()

    def _demarrer(self, contexte, titre_uri):
        self.contexte = contexte
        self.index = TITRES_SPOTIFY.index(titre_uri) if titre_uri in TITRES_SPOTIFY else 0
        self._caler(0)
        self.status = "playing"
        self.sur_evenement(self._etat())

    def volume_change_ailleurs(self, volume):
        """Le téléphone d'un parent change le volume de Soloist."""
        self.volume = volume
        self.sur_evenement({"type": "volume_changed", "volume": volume})

    def jouer_ailleurs(self, contexte, index=0):
        """Le téléphone d'un parent lance une playlist sur le lecteur."""
        self._caler(0)
        self.contexte, self.index, self.status = contexte, index, "playing"
        self.sur_evenement(self._etat())

    def pause_ailleurs(self):
        """Spotify s'arrête sans que le lecteur l'ait demandé (téléphone, coupure)."""
        self._caler()
        self.status = "paused"
        self.sur_evenement({"type": "playback_changed", "status": "paused"})
        self._envoyer_position()

    def fin_du_titre(self):
        """Le titre se termine normalement : Spotify passe au suivant tout seul."""
        self.index = (self.index + 1) % len(TITRES_SPOTIFY)
        self._caler(0)
        self.status = "playing"
        self.sur_evenement({"type": "track_changed", "item": self._item()})
        self._envoyer_position()


class FauxJoueur:
    """Lecteur de fichiers sans son : la position avance avec l'horloge, puis il s'arrête à la fin."""
    DUREE = 600.0
    DUREES = {}         # chemin -> durée, pour les essais qui en ont besoin
    VITESSE = 1.0       # lecture accélérée (essais des signaux d'écoute)

    def __init__(self):
        self.chemin, self.position, self.debut, self.joue, self.niveau = None, 0.0, 0.0, False, None
        self.duree = self.DUREE
        self.en_panne = self.definitive = False

    def _position(self):
        avance = (time.monotonic() - self.debut) * self.VITESSE if self.joue else 0.0
        return min(self.duree, self.position + avance)

    def ouvrir(self, chemin, position=0.0, volume=1.0):
        if self.definitive:
            return None
        self.en_panne = False
        self.chemin, self.position, self.joue, self.niveau = chemin, position, False, volume
        self.duree = self.DUREES.get(str(chemin), self.DUREE)
        return self.duree

    def jouer(self):
        if not self.joue:
            self.debut, self.joue = time.monotonic(), True

    def pause(self):
        self.position, self.joue = self._position(), False

    def arreter(self):
        self.pause()

    def aller(self, position):
        self.position, self.debut = position, time.monotonic()

    def volume(self, v):
        self.niveau = v

    def panne(self, definitive=False):
        """Le lecteur audio s'arrête tout seul : il ne répond plus avant d'être rouvert."""
        self.en_panne, self.definitive = True, definitive

    def etat(self):
        if self.en_panne:
            return None
        if self.joue and self._position() >= self.duree:
            self.position, self.joue = 0.0, False       # fin du fichier : position 0, comme le vrai lecteur du Mac
        return {"position": self._position(), "duree": self.duree, "joue": self.joue}


class Sortie:
    def __init__(self):
        self.image, self.allume = None, None

    def afficher(self, image, allume):
        self.image, self.allume = image, allume


def playlist_spotify(uri):
    return {"uri": uri, "nom": "Spotify (essai)", "image": None, "titres": [
        {"uri": u, "nom": f"Titre {k + 1}", "artistes": "Essai", "image": None, "vignette": None,
         "duree_ms": 200000, "jouable": True} for k, u in enumerate(TITRES_SPOTIFY)]}


def preparer(bavard=False):
    """Le faux Soloist, le faux lecteur de fichiers, Internet toujours là (sauf Wi-Fi coupé)."""
    app.Soloist = FauxSoloist
    app.creer_joueur = FauxJoueur
    app.reseau.internet_disponible = lambda delai=3.0: True
    app.traceback.print_exc = lambda: ERREURS.append(repr(sys.exc_info()[1]))
    if not bavard:
        for module in (app, bibliotheque, configuration, podcasts, spotify_web, wifi):
            module.print = lambda *a, **k: None


def attendre(condition, delai=3.0):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


# Connexion à Spotify

P1, P2 = "spotify:playlist:un", "spotify:playlist:deux"
un_spotify = threading.Lock()


@contextmanager
def spotify_web_du_groupe(g, base):
    """Le vrai code de spotify_web.py, avec les fichiers du groupe et un serveur sur ce Mac (base).
    Un seul groupe à la fois : ces réglages sont communs."""
    noms = ("LOCAL", "JETON", "CONFIG", "API", "TOKEN_URL", "_post_token")
    with un_spotify:
        avant = {nom: getattr(spotify_web, nom) for nom in noms}
        spotify_web.LOCAL, spotify_web.API, spotify_web.TOKEN_URL = g.local, base, base + "/api/token"
        spotify_web.JETON, spotify_web.CONFIG = g.local / "spotify_token.json", g.local / "config.json"
        spotify_web.CONFIG.write_text('{"spotify_client_id": "identifiant"}')
        try:
            yield
        finally:
            # Le lecteur s'arrête avant le retour des vraies adresses : il n'appelle jamais le vrai Spotify.
            for L in g._lecteurs:
                L.arreter()
            time.sleep(0.15)
            for L in g._lecteurs:
                L.taches.shutdown(wait=True, cancel_futures=True)
            for nom, valeur in avant.items():
                setattr(spotify_web, nom, valeur)


def vraies_playlists(L):
    L.biblio.charger_playlist = lambda uri: Bibliotheque.charger_playlist(L.biblio, uri)


def erreurs_vues(L):
    return [p["erreur"] for p in L.etat_pour_parents()["contenu"]["playlists"]]


# Groupe d'essais

class Horloge:
    """Horloge réglable pour le fil des podcasts."""

    def __init__(self):
        self.t = DEBUT.timestamp() + 400 * 86400

    def __call__(self):
        return self.t


class Groupe:
    """Un groupe d'essais indépendant : son dossier temporaire, ses vérifications et, si
    besoin, son lecteur (self.L)."""

    def __init__(self, nom, images=None):
        self.nom, self.resultats, self.images = nom, [], images
        self._tmp = tempfile.TemporaryDirectory()
        racine = Path(self._tmp.name)
        self.local, self.musique = racine / "local", racine / "musique"
        (self.local / "cache").mkdir(parents=True)
        self.musique.mkdir()
        self.L, self._lecteurs = None, []
        # Pour les essais des podcasts sans lecteur
        self.proteges, self.place, self.horloge, self.en_ligne = set(), 10 ** 12, Horloge(), True

    # Vérifications

    def verifier(self, nom, condition, detail=""):
        self.resultats.append((nom, bool(condition), detail))

    # Musique et lecteur

    def creer_musique(self, dossiers=DOSSIERS, fichiers=FICHIERS):
        for dossier in dossiers:
            (self.musique / dossier).mkdir(parents=True, exist_ok=True)
            for fichier in fichiers:
                (self.musique / dossier / fichier).touch()

    def cfg(self, **plus):
        cfg = {"nom_appareil": "Essai", "soloist_ws": "127.0.0.1:1", "volume": 30, "volume_max": 100,
               "playlists": [SPOTIFY], "dossier_musique": str(self.musique), "podcasts": []}
        cfg.update(plus)
        return cfg

    def lecteur(self, cfg=None, wifi_simule=None, avant_demarrage=None, manquent=0, compte=True):
        """Crée et démarre un lecteur dans le dossier local/ du groupe, et attend qu'il soit prêt.
        manquent : nombre de playlists que l'essai empêche d'arriver ; compte : Soloist est connecté à Spotify."""
        cfg = cfg or self.cfg()
        with _creation:
            config.LOCAL, config.CACHE = self.local, self.local / "cache"
            config.FICHIER = self.local / "lecteur.json"
            L = app.Lecteur(Sortie(), dict(cfg), wifi=wifi_simule or wifi.WifiSimule(delai_connexion=1.0))
        L.demarrages = []
        L.biblio.charger_playlist = playlist_spotify
        L.biblio.image = lambda url, taille: None

        def demarrer(nom, contexte, titre=None):
            L.demarrages.append((contexte, titre))
            L.soloist.demarrer(contexte, titre)
            return True
        L.biblio.demarrer = demarrer
        if avant_demarrage:
            avant_demarrage(L)
        L.demarrer()
        attendu = len(cfg.get("playlists") or []) + len(charger_locales(self.musique)) - manquent
        attendre(lambda: L.ecran != "chargement" and len(L.playlists) == attendu
                 and (not compte or L.soloist_ok and L.spotify_connecte), 5)
        self.L = L
        self._lecteurs.append(L)
        return L

    def fermer(self):
        for L in self._lecteurs:
            L.arreter()
        time.sleep(0.15)
        self._tmp.cleanup()

    # Boutons et état

    def appui(self, nom, duree=0.1, apres=0.3, image=None):
        self.L.evenement_bouton(nom, True)
        time.sleep(duree)
        if image:
            self.garder_image(image)
        self.L.evenement_bouton(nom, False)
        time.sleep(apres)

    def garder_image(self, nom):
        if self.images and self.L.sortie.image is not None:
            self.L.sortie.image.save(Path(self.images) / f"{nom}.png")

    def dans_la_boucle(self, fonction):
        """Exécute `fonction` dans le fil du lecteur, comme un événement."""
        fait = threading.Event()
        self.L.q.put(("appel", lambda: (fonction(), fait.set())))
        fait.wait(2)

    def eteindre(self):
        self.dans_la_boucle(lambda: setattr(self.L, "allume", False))

    def journal(self):
        try:
            return [json.loads(ligne) for ligne in (self.local / "journal.jsonl").read_text().splitlines()]
        except FileNotFoundError:
            return []

    def volume_fichier(self):
        return json.loads((self.local / "volume.json").read_text())["volume"]

    def positions(self):
        try:
            return json.loads((self.local / "positions.json").read_text())
        except FileNotFoundError:
            return {}

    def avis_ajoute(self, avant, avis, titre):
        lignes = self.journal()
        return len(lignes) == avant + 1 and lignes[-1]["avis"] == avis and lignes[-1]["titre"] == titre

    def index_local(self):
        return (self.L.local or {}).get("index")

    def joue_local(self):
        return bool((self.L.local or {}).get("joue"))

    def titre_spotify(self):
        return (self.L.etat.get("item") or {}).get("uri")

    def aller_aux_playlists(self):
        for _ in range(4):
            if self.L.ecran == "playlists":
                return
            self.appui("Y")

    def ouvrir_playlist(self, idx):
        self.aller_aux_playlists()
        while self.L.sel_playlist > idx:
            self.appui("A")
        while self.L.sel_playlist < idx:
            self.appui("B")
        self.appui("X")

    def choisir_titre(self, i):
        for _ in range(6):
            if self.L.sel_titre == i:
                return
            self.appui("B")

    # Podcasts sans lecteur

    def podcasts(self):
        return podcasts.Podcasts(self.musique, lambda: ([], 20), en_ligne=lambda: self.en_ligne,
                                 proteges=lambda: set(self.proteges), horloge=self.horloge,
                                 place_libre=lambda dossier: self.place)

    def liste(self):
        return charger_locales(self.musique)


# Faux serveur de podcasts

class ServeurHTTP(ThreadingHTTPServer):
    """Les groupes démarrent tous ensemble : avec les 5 connexions en attente permises par
    défaut, une demande pouvait être rejetée et un essai échouer par hasard."""
    request_queue_size = 128
    daemon_threads = True


class Serveur:
    """Petit serveur HTTP local. routes : chemin -> {"corps", "type", "lent", "coupure",
    "redirection"}. Il note chaque requête (chemin, User-Agent)."""

    def __init__(self):
        self.routes, self.requetes, self.verrou = {}, [], threading.Lock()
        serveur = self

        class Requete(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                chemin = self.path.split("?", 1)[0]
                with serveur.verrou:
                    serveur.requetes.append((chemin, self.headers.get("User-Agent")))
                    route = serveur.routes.get(chemin)
                if route is None:
                    self.send_error(404)
                    return
                if "redirection" in route:
                    self.send_response(301)
                    self.send_header("Location", route["redirection"])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                corps = route["corps"]
                self.send_response(200)
                self.send_header("Content-Type", route.get("type", "application/octet-stream"))
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                envoi = corps[:route["coupure"]] if route.get("coupure") is not None else corps
                morceaux = 20 if route.get("lent") else 1
                pas = max(1, -(-len(envoi) // morceaux))
                try:
                    for i in range(0, len(envoi), pas):
                        self.wfile.write(envoi[i:i + pas])
                        self.wfile.flush()
                        if route.get("lent"):
                            time.sleep(route["lent"] / morceaux)
                except OSError:
                    pass
                self.close_connection = True

        self.http = ServeurHTTP(("127.0.0.1", 0), Requete)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.http.server_port}"

    def route(self, chemin, **route):
        with self.verrou:
            self.routes[chemin] = route

    def retirer(self, chemin):
        with self.verrou:
            self.routes.pop(chemin, None)

    def compte(self, chemin):
        with self.verrou:
            return sum(1 for c, _ in self.requetes if c == chemin)


_serveur = None
_verrou_serveur = threading.Lock()


def serveur():
    global _serveur
    with _verrou_serveur:
        if _serveur is None:
            _serveur = Serveur()
        return _serveur


def image_png(couleur, cote=600):
    tampon = io.BytesIO()
    Image.new("RGB", (cote, cote), couleur).save(tampon, "PNG")
    return tampon.getvalue()


class FauxPodcast:
    """Un faux podcast sur le serveur : son flux, ses épisodes, leurs images."""

    def __init__(self, prefixe, titre="Histoires essai"):
        self.serveur = serveur()
        self.prefixe, self.titre, self.episodes = prefixe, titre, []
        self.chemin_flux = f"/{prefixe}/flux.xml"
        self.url = self.serveur.base + self.chemin_flux
        self.serveur.route(f"/{prefixe}/podcast.png", corps=image_png((40, 90, 200)), type="image/png")

    def ajouter(self, k, titre=None, jours=None, duree="00:10:00", taille=40000, image_unique=False, **route):
        ep = {"k": k, "titre": f"Histoire {k}" if titre is None else titre, "guid": f"{self.prefixe}-{k}",
              "date": DEBUT + timedelta(days=k if jours is None else jours), "duree": duree,
              "chemin": f"/{self.prefixe}/ep{k}.mp3",
              "image": f"/{self.prefixe}/img-{k}.png" if image_unique else f"/{self.prefixe}/img{k % 3}.png",
              "corps": os.urandom(taille)}
        self.serveur.route(ep["chemin"], corps=ep["corps"], type="audio/mpeg", **route)
        self.serveur.route(ep["image"], corps=image_png((k * 30 % 255, 120, 60)), type="image/png")
        self.episodes.append(ep)
        return ep

    def publier(self, corps=None):
        base = self.serveur.base
        if corps is None:
            items = "".join(
                f"<item><title>{escape(e['titre'])}</title><guid>{e['guid']}</guid>"
                f"<pubDate>{format_datetime(e['date'])}</pubDate>"
                f"<itunes:duration>{e['duree']}</itunes:duration>"
                f"<enclosure url={quoteattr(base + e['chemin'])} length=\"{len(e['corps'])}\" "
                f"type=\"audio/mpeg\"/><itunes:image href={quoteattr(base + e['image'])}/></item>"
                for e in reversed(self.episodes))
            corps = (f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" '
                     f'xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>'
                     f"<title>{escape(self.titre)}</title>"
                     f"<itunes:image href={quoteattr(base + '/' + self.prefixe + '/podcast.png')}/>"
                     f"{items}</channel></rss>").encode()
        self.serveur.route(self.chemin_flux, corps=corps, type="application/rss+xml")


# Lancement des groupes

def lancer(fonctions, images=None):
    """Lance les groupes d'essais en même temps, affiche les résultats dans l'ordre et
    renvoie le code de sortie (0 si tout a réussi)."""
    debut = time.monotonic()

    def un_groupe(fonction):
        g = Groupe(fonction.__name__.replace("essai_", ""), images)
        try:
            fonction(g)
        except Exception:
            g.resultats.append((f"{g.nom} : erreur dans l'essai", False, traceback.format_exc(limit=4)))
        finally:
            g.fermer()
        return g

    with ThreadPoolExecutor(max_workers=len(fonctions)) as pool:
        groupes = list(pool.map(un_groupe, fonctions))
    total = ok = 0
    for g in groupes:
        print(f"\n-- {g.nom}")
        for nom, reussi, detail in g.resultats:
            total += 1
            ok += reussi
            print(("OK     " if reussi else "ECHEC  ") + nom + (f"  ({detail})" if detail else ""))
    total += 1
    ok += not ERREURS
    print(("\nOK     " if not ERREURS else "\nECHEC  ") + f"Aucune erreur dans le lecteur ({len(ERREURS)})"
          + (f"  {ERREURS[:3]}" if ERREURS else ""))
    print(f"\nRésultat : {ok} sur {total} réussis ({time.monotonic() - debut:.0f} s)")
    return 0 if ok == total else 1

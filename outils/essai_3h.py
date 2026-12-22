"""Étape 3h : essais automatiques des podcasts téléchargés.

Tout se passe sur le Mac, sans Internet :
- un petit serveur local sert de faux flux RSS, de faux épisodes et de fausses images ;
- chaque essai a son dossier temporaire, effacé à la fin ;
- l'essai avec le lecteur utilise le faux Soloist et le faux lecteur de fichiers de
  essai_3g.py, et un dossier local/ temporaire.
Rien n'est lu ni écrit dans le vrai dossier local/. Les essais indépendants tournent en
même temps.

Usage : python3 outils/essai_3h.py   (Python avec Pillow, environ 1 min)
Option : --bavard affiche les messages du fil des podcasts.
"""
import argparse
import io
import json
import os
import sys
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from PIL import Image

OUTILS = Path(__file__).resolve().parent
sys.path.insert(0, str(OUTILS.parent))
sys.path.insert(0, str(OUTILS))
from lecteur import app, config, podcasts  # noqa: E402
from lecteur.bibliotheque import charger_locales  # noqa: E402
import essai_3g  # noqa: E402  (faux Soloist, faux lecteur de fichiers)

DEBUT = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)
HEURE = 3600


# Faux serveur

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

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Requete)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.http.server_port}"

    def route(self, chemin, **route):
        with self.verrou:
            self.routes[chemin] = route

    def compte(self, chemin):
        with self.verrou:
            return sum(1 for c, _ in self.requetes if c == chemin)


SERVEUR = None


def image_png(couleur, cote=600):
    tampon = io.BytesIO()
    Image.new("RGB", (cote, cote), couleur).save(tampon, "PNG")
    return tampon.getvalue()


class FauxPodcast:
    """Un faux podcast sur le serveur : son flux, ses épisodes, leurs images."""

    def __init__(self, prefixe, titre="Histoires essai"):
        self.prefixe, self.titre, self.episodes = prefixe, titre, []
        self.chemin_flux = f"/{prefixe}/flux.xml"
        self.url = SERVEUR.base + self.chemin_flux
        SERVEUR.route(f"/{prefixe}/podcast.png", corps=image_png((40, 90, 200)), type="image/png")

    def ajouter(self, k, titre=None, jours=None, duree="00:10:00", taille=40000, image_unique=False, **route):
        ep = {"k": k, "titre": f"Histoire {k}" if titre is None else titre, "guid": f"{self.prefixe}-{k}",
              "date": DEBUT + timedelta(days=k if jours is None else jours), "duree": duree,
              "chemin": f"/{self.prefixe}/ep{k}.mp3",
              "image": f"/{self.prefixe}/img-{k}.png" if image_unique else f"/{self.prefixe}/img{k % 3}.png",
              "corps": os.urandom(taille)}
        SERVEUR.route(ep["chemin"], corps=ep["corps"], type="audio/mpeg", **route)
        SERVEUR.route(ep["image"], corps=image_png((k * 30 % 255, 120, 60)), type="image/png")
        self.episodes.append(ep)
        return ep

    def publier(self, corps=None):
        if corps is None:
            items = "".join(
                f"<item><title>{escape(e['titre'])}</title><guid>{e['guid']}</guid>"
                f"<pubDate>{format_datetime(e['date'])}</pubDate>"
                f"<itunes:duration>{e['duree']}</itunes:duration>"
                f"<enclosure url={quoteattr(SERVEUR.base + e['chemin'])} length=\"{len(e['corps'])}\" "
                f"type=\"audio/mpeg\"/><itunes:image href={quoteattr(SERVEUR.base + e['image'])}/></item>"
                for e in reversed(self.episodes))
            corps = (f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" '
                     f'xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>'
                     f"<title>{escape(self.titre)}</title>"
                     f"<itunes:image href={quoteattr(SERVEUR.base + '/' + self.prefixe + '/podcast.png')}/>"
                     f"{items}</channel></rss>").encode()
        SERVEUR.route(self.chemin_flux, corps=corps, type="application/rss+xml")


class Horloge:
    def __init__(self):
        self.t = DEBUT.timestamp() + 400 * 86400

    def __call__(self):
        return self.t


# Petites aides

class Essai:
    """Un groupe d'essais indépendant : ses vérifications et son dossier temporaire."""

    def __init__(self, nom):
        self.nom, self.resultats = nom, []
        self._tmp = tempfile.TemporaryDirectory()
        self.musique = Path(self._tmp.name) / "musique"
        self.musique.mkdir()
        self.proteges = set()
        self.place = 10 ** 12
        self.horloge = Horloge()
        self.en_ligne = True

    def podcasts(self):
        return podcasts.Podcasts(self.musique, lambda: ([], 20), en_ligne=lambda: self.en_ligne,
                                 proteges=lambda: set(self.proteges), horloge=self.horloge,
                                 place_libre=lambda dossier: self.place)

    def verifier(self, nom, condition, detail=""):
        self.resultats.append((nom, bool(condition), detail))

    def liste(self):
        return charger_locales(self.musique)

    def fermer(self):
        self._tmp.cleanup()


def dossier_de(essai, flux):
    trouve = essai.podcasts()._trouver(flux)
    return trouve[0] if trouve else None


def manifeste(dossier):
    return json.loads((dossier / ".podcast.json").read_text())


def noms(playlist):
    return [t["nom"] for t in playlist["titres"]]


def uris(playlist):
    return [t["uri"] for t in playlist["titres"]]


# Les essais indépendants

def essai_regles(e):
    p = FauxPodcast("regles", "Histoires : essai")
    for k in range(1, 31):
        p.ajouter(k)
    p.ajouter(31, duree="00:02:30")                         # trop court
    p.ajouter(32, duree="00:00:53")                         # trop court
    p.ajouter(33, titre="Podcasts natifs du jeudi 20 août 2026")
    p.ajouter(34, titre="podcast natif du vendredi")
    p.ajouter(35, titre="Histoire 28")                      # doublon (plus récent que l'original)
    p.ajouter(36, titre="Histoire\xa029 ")                  # doublon, espace insécable
    p.ajouter(37, titre="  ")                               # sans titre
    p.publier()
    change = e.podcasts().mettre_a_jour(p.url, None, 20)
    dossier = dossier_de(e, p.url)
    playlist = next((pl for pl in e.liste() if pl["uri"] == "local:" + (dossier.name if dossier else "?")), None)
    attendus = ["Histoire 29", "Histoire 28"] + [f"Histoire {k}" for k in range(30, 10, -1) if k not in (28, 29)]
    e.verifier("Règles : 20 épisodes, du plus récent au plus ancien", change and playlist and noms(playlist) == attendus,
               f"{noms(playlist)[:4] if playlist else None}...")
    e.verifier("Règles : moins de 3 min, « Podcasts natifs », doublons et titres vides ignorés",
               playlist and not any(n in noms(playlist) for n in ("Histoire 31", "Histoire 32"))
               and not any("natif" in n.lower() for n in noms(playlist)) and len(set(noms(playlist))) == 20)
    m = manifeste(dossier)
    gardes = {ep["titre"]: g for g, ep in m["episodes"].items()}
    e.verifier("Règles : entre deux doublons, le plus récent est gardé",
               gardes.get("Histoire 28") == "regles-35" and gardes.get("Histoire 29") == "regles-36")
    e.verifier("Règles : le dossier porte le nom du podcast, avec sa pochette (300 px au plus)",
               dossier.name == "Histoires essai" and (dossier / "cover.jpg").is_file()
               and max(Image.open(dossier / "cover.jpg").size) <= 300, dossier.name)
    images = {t["image"] for t in playlist["titres"]}
    e.verifier("Règles : chaque épisode a son image (partagée si c'est la même), en 300 px au plus",
               len(images) == 3 and all(Path(i).is_file() and "/.images/" in i and max(Image.open(i).size) <= 300
                                        for i in images))
    agents = {ua for c, ua in SERVEUR.requetes if c.startswith("/regles/")}
    e.verifier("Règles : User-Agent générique, sans donnée personnelle", agents == {podcasts.AGENT}, str(agents))
    fichiers = sorted(f.name for f in dossier.iterdir() if f.is_file() and not f.name.startswith("."))
    e.verifier("Règles : noms de fichiers « date - titre », sans accents", all(
        f.isascii() and f[:4] == "2026" for f in fichiers if f != "cover.jpg"), fichiers[0])
    e.verifier("Règles : la durée de chaque épisode vient du flux", playlist["titres"][0]["duree_ms"] == 600000)


def essai_effacement(e):
    p = FauxPodcast("effacement")
    for k in range(1, 6):
        p.ajouter(k, image_unique=True)
    p.publier()
    pc = e.podcasts()
    pc.mettre_a_jour(p.url, None, 3)
    dossier = dossier_de(e, p.url)
    avant = {t["nom"]: t["uri"] for t in e.liste()[0]["titres"]}
    e.verifier("Effacement : les 3 derniers sont téléchargés", list(avant) == ["Histoire 5", "Histoire 4", "Histoire 3"])
    e.proteges = {avant["Histoire 3"], avant["Histoire 4"]}       # cœur sur 3, 4 en cours
    p.ajouter(6, image_unique=True)
    p.ajouter(7, image_unique=True)
    p.publier()
    e.horloge.t += 7 * HEURE
    pc.mettre_a_jour(p.url, None, 3)
    apres = {t["nom"]: t["uri"] for t in e.liste()[0]["titres"]}
    e.verifier("Effacement : un épisode avec un cœur et l'épisode en cours sont gardés en plus des 3",
               list(apres) == ["Histoire 7", "Histoire 6", "Histoire 5", "Histoire 4", "Histoire 3"], str(list(apres)))
    e.verifier("Effacement : le nom des épisodes déjà téléchargés ne change pas",
               all(apres[n] == avant[n] for n in avant))
    e.proteges = {avant["Histoire 3"]}
    e.horloge.t += 7 * HEURE
    pc.mettre_a_jour(p.url, None, 3)
    fin = [t["nom"] for t in e.liste()[0]["titres"]]
    e.verifier("Effacement : sans protection, l'ancien épisode est effacé (le cœur reste)",
               fin == ["Histoire 7", "Histoire 6", "Histoire 5", "Histoire 3"], str(fin))
    restants = {f.name for f in (dossier / ".images").iterdir()}
    utilisees = {Path(ep["image"]).name for ep in manifeste(dossier)["episodes"].values()}
    e.verifier("Effacement : les images qui ne servent plus sont effacées",
               restants == utilisees and len(restants) == 4, f"{len(restants)} images")
    e.horloge.t += 7 * HEURE
    p.ajouter(8, image_unique=True)
    p.publier()
    pc2 = podcasts.Podcasts(e.musique, lambda: ([], 3), proteges=lambda: None, horloge=e.horloge,
                            place_libre=lambda d: e.place)
    pc2.mettre_a_jour(p.url, None, 3)
    fin = [t["nom"] for t in e.liste()[0]["titres"]]
    e.verifier("Effacement : si le lecteur ne répond pas, rien n'est effacé",
               fin == ["Histoire 8", "Histoire 7", "Histoire 6", "Histoire 5", "Histoire 3"], str(fin))


def essai_parents(e):
    # Un dossier des parents porte déjà le nom du podcast : il n'est jamais utilisé.
    parents = e.musique / "Histoires essai"
    parents.mkdir()
    (parents / "01 - Chanson des parents.mp3").write_bytes(b"x" * 100)
    (parents / "cover.jpg").write_bytes(b"pochette des parents")
    p = FauxPodcast("parents")
    for k in range(1, 3):
        p.ajouter(k)
    p.publier()
    pc = e.podcasts()
    pc.mettre_a_jour(p.url, None, 1)
    dossier = dossier_de(e, p.url)
    e.verifier("Parents : le podcast va dans un autre dossier que celui des parents",
               dossier.name == "Histoires essai (2)" and sorted(f.name for f in parents.iterdir())
               == ["01 - Chanson des parents.mp3", "cover.jpg"], dossier.name)
    # Les parents ajoutent un fichier et leur pochette dans le dossier du podcast.
    (dossier / "Chanson ajoutée.mp3").write_bytes(b"y" * 100)
    (dossier / "cover.jpg").unlink()
    m = manifeste(dossier)
    m["pochette"] = None
    (dossier / ".podcast.json").write_text(json.dumps(m))
    (dossier / "cover.jpg").write_bytes(b"pochette des parents")
    p.ajouter(3)
    p.publier()
    e.horloge.t += 7 * HEURE
    pc.mettre_a_jour(p.url, None, 1)
    playlist = next(pl for pl in e.liste() if pl["nom"] == dossier.name)
    e.verifier("Parents : leur fichier n'est jamais effacé, et vient après les épisodes",
               noms(playlist) == ["Histoire 3", "Chanson ajoutée"], str(noms(playlist)))
    e.verifier("Parents : leur pochette n'est pas remplacée",
               (dossier / "cover.jpg").read_bytes() == b"pochette des parents")


def essai_coupure(e):
    p = FauxPodcast("coupure")
    p.ajouter(1)
    p.ajouter(2, coupure=15000)                  # la connexion tombe à 15 000 octets sur 40 000
    p.publier()
    pc = e.podcasts()
    pc.mettre_a_jour(p.url, None, 5)
    dossier = dossier_de(e, p.url)
    e.verifier("Coupure : l'épisode coupé n'apparaît pas, l'autre est là",
               noms(e.liste()[0]) == ["Histoire 1"] and "coupure-2" not in manifeste(dossier)["episodes"])
    e.verifier("Coupure : aucun fichier partiel ne reste", not list(dossier.glob(".*.part")))
    e.verifier("Coupure : nouvel essai dans 1 h", abs(manifeste(dossier)["prochaine"] - e.horloge.t - HEURE) < 1)
    SERVEUR.route(p.episodes[1]["chemin"], corps=p.episodes[1]["corps"], type="audio/mpeg")
    pc.reglages = lambda: ([p.url], 5)
    e.horloge.t += HEURE - 60
    pc.verifier()
    trop_tot = noms(e.liste()[0]) == ["Histoire 1"]
    e.horloge.t += 60
    pc.verifier()
    fichier = dossier / next(ep["fichier"] for g, ep in manifeste(dossier)["episodes"].items() if g == "coupure-2")
    e.verifier("Coupure : pas avant 1 h ; 1 h après, l'épisode est téléchargé en entier",
               trop_tot and noms(e.liste()[0]) == ["Histoire 2", "Histoire 1"]
               and fichier.read_bytes() == p.episodes[1]["corps"])


def essai_lent(e):
    p = FauxPodcast("lent")
    p.ajouter(1)
    p.publier()
    pc = e.podcasts()
    pc.mettre_a_jour(p.url, None, 5)
    p.ajouter(2, taille=200000, lent=2.0)
    p.publier()
    e.horloge.t += 7 * HEURE
    fil = threading.Thread(target=pc.mettre_a_jour, args=(p.url, None, 5))
    fil.start()
    vus, partiel = set(), False
    dossier = dossier_de(e, p.url)
    while fil.is_alive():
        vus.add(tuple(noms(e.liste()[0])))
        partiel = partiel or bool(list(dossier.glob(".*.part")))
        time.sleep(0.05)
    e.verifier("Pendant un téléchargement lent, l'épisode incomplet n'apparaît jamais",
               vus == {("Histoire 1",)} and partiel, str(vus))
    e.verifier("Une fois complet, il apparaît en haut de la liste",
               noms(e.liste()[0]) == ["Histoire 2", "Histoire 1"])


def essai_flux_illisible(e):
    p = FauxPodcast("illisible")
    for k in range(1, 3):
        p.ajouter(k)
    p.publier()
    pc = e.podcasts()
    pc.mettre_a_jour(p.url, None, 1)                 # garde seulement l'épisode 2
    dossier = dossier_de(e, p.url)
    avant = sorted(f.name for f in dossier.iterdir())
    resultats = []
    for corps in (b"<rss><channel><item>pas fini", b"pas du XML du tout", b"<html>Erreur</html>"):
        e.horloge.t += 7 * HEURE
        p.publier(corps)
        resultats.append(pc.mettre_a_jour(p.url, None, 0))
    e.verifier("Flux illisible : rien n'est effacé, même avec 0 épisode demandé",
               resultats == [False] * 3 and sorted(f.name for f in dossier.iterdir()) == avant)
    m = manifeste(dossier)
    e.verifier("Flux illisible : les essais s'espacent (1 h, 2 h, puis 4 h)",
               abs(m["prochaine"] - e.horloge.t - 4 * HEURE) < 1)
    with SERVEUR.verrou:
        del SERVEUR.routes[p.chemin_flux]           # 404
    e.horloge.t += 7 * HEURE
    pas_trouve = pc.mettre_a_jour(p.url, None, 0)
    e.horloge.t += 7 * HEURE
    injoignable = pc.mettre_a_jour("http://127.0.0.1:9/flux.xml", None, 0)
    e.verifier("Flux absent (404) ou serveur injoignable : on garde ce qu'on a",
               not pas_trouve and not injoignable and sorted(f.name for f in dossier.iterdir()) == avant)


def essai_place(e):
    p = FauxPodcast("place")
    for k in range(1, 3):
        p.ajouter(k)
    p.publier()
    pc = e.podcasts()
    pc.mettre_a_jour(p.url, None, 2)
    p.ajouter(3)
    p.ajouter(4)
    p.publier()
    e.place = podcasts.MARGE + 1000                  # moins que la taille d'un épisode
    e.horloge.t += 7 * HEURE
    pc.mettre_a_jour(p.url, None, 2)
    e.verifier("Sans place : aucun téléchargement, les anciens épisodes restent",
               noms(e.liste()[0]) == ["Histoire 2", "Histoire 1"])
    e.place = 10 ** 12
    e.horloge.t += 7 * HEURE
    pc.mettre_a_jour(p.url, None, 2)
    e.verifier("Avec de la place : les nouveaux arrivent, les anciens partent",
               noms(e.liste()[0]) == ["Histoire 4", "Histoire 3"])


def essai_redirection(e):
    p = FauxPodcast("redirection")
    p.ajouter(1)
    p.publier()
    SERVEUR.route("/redirection/ancien.xml", redirection=SERVEUR.base + p.chemin_flux)
    ancien = SERVEUR.base + "/redirection/ancien.xml"
    e.podcasts().mettre_a_jour(ancien, None, 5)
    dossier = dossier_de(e, ancien)
    e.verifier("Redirection (301) suivie, le dossier garde l'adresse réglée",
               dossier is not None and noms(e.liste()[0]) == ["Histoire 1"])


def essai_frequence(e):
    p = FauxPodcast("frequence")
    p.ajouter(1)
    p.publier()
    reglages = lambda: ([{"flux": p.url, "nom": "Nom choisi"}], 5)   # noqa: E731
    pc = e.podcasts()
    pc.reglages = reglages
    lectures = []
    for decalage in (0, 5 * HEURE, HEURE):           # départ, +5 h, +6 h
        e.horloge.t += decalage
        pc.verifier()
        lectures.append(SERVEUR.compte(p.chemin_flux))
    e.verifier("Fréquence : un flux est lu au plus toutes les 6 h", lectures == [1, 1, 2], str(lectures))
    redemarre = e.podcasts()
    redemarre.reglages = reglages
    e.horloge.t += 60
    redemarre.verifier()
    e.verifier("Fréquence : après un redémarrage, l'heure de la prochaine lecture est gardée",
               SERVEUR.compte(p.chemin_flux) == 2)
    e.en_ligne = False
    e.horloge.t += 7 * HEURE
    redemarre.verifier()
    e.verifier("Sans Internet : aucun accès au serveur", SERVEUR.compte(p.chemin_flux) == 2)
    e.en_ligne = True
    e.horloge.t -= 10 * 86400                       # l'horloge du Pi a reculé
    redemarre.verifier()
    e.verifier("Si l'horloge recule, le flux est quand même lu", SERVEUR.compte(p.chemin_flux) == 3)
    e.verifier("Le nom choisi dans les réglages devient le nom du dossier",
               [pl["nom"] for pl in e.liste()] == ["Nom choisi"])


# L'essai avec le lecteur

def essai_lecteur(e):
    p = FauxPodcast("lecteur")
    for k in range(3, 6):
        p.ajouter(k)
    p.publier()
    tmp = Path(e.musique).parent
    config.LOCAL = tmp / "local"
    config.CACHE = config.LOCAL / "cache"
    config.FICHIER = config.LOCAL / "lecteur.json"
    config.CACHE.mkdir(parents=True)
    app.Soloist = essai_3g.FauxSoloist
    app.creer_joueur = essai_3g.FauxJoueur
    app.reseau.internet_disponible = lambda delai=3.0: True
    cfg = {"nom_appareil": "Essai", "soloist_ws": "127.0.0.1:1", "volume": 30, "volume_max": 100,
           "playlists": [], "dossier_musique": str(e.musique), "podcasts": [p.url], "episodes_par_podcast": 3}
    L = essai_3g.L = app.Lecteur(essai_3g.Sortie(), cfg)
    L.biblio.image = lambda url, taille: None
    L.podcasts.horloge = e.horloge
    L.podcasts.demarrer = lambda: None                # l'essai fait lui-même les vérifications
    L.demarrer()
    essai_3g.attendre(lambda: L.ecran == "playlists", 5)
    L.podcasts.verifier()
    essai_3g.attendre(lambda: L.playlists and len(L.playlists[0]["titres"]) == 3, 3)
    e.verifier("Lecteur : la playlist du podcast apparaît après le téléchargement",
               L.playlists and noms(L.playlists[0]) == ["Histoire 5", "Histoire 4", "Histoire 3"])
    appui = essai_3g.appui
    appui("X")                                        # ouvre la playlist
    appui("A")                                        # sélection sur Histoire 3 (boucle)
    appui("A", duree=1.3)                             # cœur sur Histoire 3
    appui("A")                                        # Histoire 4
    appui("X", apres=0.5)                             # joue Histoire 4
    appui("Y")                                        # retour à la liste, sur Histoire 4
    uri4 = L.local["uri"]
    e.verifier("Lecteur : Histoire 4 joue, cœur sur Histoire 3",
               L.ecran == "titres" and L.local["index"] == 1 and L.avis.get(L.playlists[0]["titres"][2]["uri"]) == "aime")
    # Nouvel épisode, lent à télécharger : les boutons doivent répondre pendant ce temps.
    p.ajouter(6, taille=300000, lent=2.5)
    p.publier()
    e.horloge.t += 7 * HEURE
    fil = threading.Thread(target=L.podcasts.verifier)
    fil.start()
    time.sleep(0.6)
    delais = []
    for nom in ("B", "A", "B"):
        avant = L.sel_titre
        L.evenement_bouton(nom, True)
        time.sleep(0.05)
        t0 = time.monotonic()
        L.evenement_bouton(nom, False)
        essai_3g.attendre(lambda: L.sel_titre != avant, 2)
        delais.append(time.monotonic() - t0)
        time.sleep(0.2)
    pendant = noms(L.playlists[0])
    sel_uri = L.playlists[0]["titres"][L.sel_titre]["uri"]
    fil.join()
    essai_3g.attendre(lambda: len(L.playlists[0]["titres"]) == 4, 3)
    e.verifier("Lecteur : pendant le téléchargement, les boutons répondent en moins de 0.3 s",
               max(delais) < 0.3, f"{max(delais) * 1000:.0f} ms au plus")
    e.verifier("Lecteur : l'épisode incomplet n'apparaît pas pendant le téléchargement",
               pendant == ["Histoire 5", "Histoire 4", "Histoire 3"])
    e.verifier("Lecteur : le nouvel épisode arrive en haut ; le cœur reste en plus des 3",
               noms(L.playlists[0]) == ["Histoire 6", "Histoire 5", "Histoire 4", "Histoire 3"])
    e.verifier("Lecteur : la sélection et le titre en cours restent les mêmes après l'arrivée",
               L.playlists[0]["titres"][L.sel_titre]["uri"] == sel_uri and L.local["uri"] == uri4
               and L.local["index"] == 2 and L.resume()["en_cours"]["nom"] == "Histoire 4")
    p.ajouter(7)
    p.publier()
    e.horloge.t += 7 * HEURE
    appui("Y")                                        # écran des playlists
    appui("Y")                                        # écran Lecture, Histoire 4 continue
    appui("X")                                        # pause : Histoire 4 reste l'épisode en cours
    L.podcasts.verifier()
    essai_3g.attendre(lambda: len(L.playlists[0]["titres"]) == 5, 3)
    e.verifier("Lecteur : l'épisode en cours (en pause) n'est pas effacé",
               noms(L.playlists[0]) == ["Histoire 7", "Histoire 6", "Histoire 5", "Histoire 4", "Histoire 3"])
    appui("Y")                                        # liste
    for _ in range(4):
        if L.sel_titre == 0:
            break
        appui("A")
    appui("X", apres=0.5)                             # joue Histoire 7
    e.horloge.t += 7 * HEURE
    L.podcasts.verifier()
    essai_3g.attendre(lambda: len(L.playlists[0]["titres"]) == 4, 3)
    e.verifier("Lecteur : quand elle écoute un autre épisode, l'ancien est effacé (le cœur reste)",
               noms(L.playlists[0]) == ["Histoire 7", "Histoire 6", "Histoire 5", "Histoire 3"]
               and L.resume()["en_cours"]["nom"] == "Histoire 7")


def lancer(fonction):
    e = Essai(fonction.__name__.replace("essai_", ""))
    try:
        fonction(e)
    except Exception:
        e.resultats.append((f"{e.nom} : erreur dans l'essai", False, traceback.format_exc(limit=3)))
    finally:
        e.fermer()
    return e


def main():
    global SERVEUR
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bavard", action="store_true", help="afficher les messages des podcasts")
    args = parser.parse_args()
    if not args.bavard:
        podcasts.print = app.print = lambda *a, **k: None
    erreurs = []
    app.traceback.print_exc = lambda: erreurs.append(repr(sys.exc_info()[1]))
    SERVEUR = Serveur()
    debut = time.monotonic()
    essais = [essai_lecteur, essai_regles, essai_effacement, essai_parents, essai_coupure, essai_lent,
              essai_flux_illisible, essai_place, essai_redirection, essai_frequence]
    with ThreadPoolExecutor(max_workers=len(essais)) as pool:
        termines = list(pool.map(lancer, essais))
    total = ok = 0
    for e in termines:
        print(f"\n-- {e.nom}")
        for nom, reussi, detail in e.resultats:
            total += 1
            ok += reussi
            print(("OK     " if reussi else "ECHEC  ") + nom + (f"  ({detail})" if detail and not reussi else ""))
    total += 1
    ok += not erreurs
    print(("\nOK     " if not erreurs else "\nECHEC  ") + f"Aucune erreur dans le lecteur ({len(erreurs)})")
    print(f"\nRésultat : {ok} sur {total} réussis ({time.monotonic() - debut:.0f} s)")
    sys.exit(0 if ok == total else 1)


if __name__ == "__main__":
    main()

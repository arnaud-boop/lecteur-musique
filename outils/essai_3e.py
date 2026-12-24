"""Étape 3e, partie 1 : essais automatiques de l'échange avec le dépôt privé.

Un faux GitHub tourne sur 127.0.0.1 : aucun essai n'appelle le vrai, ni en lecture ni en
écriture. Les durées sont raccourcies. Faux Soloist, faux lecteur de fichiers, fausse clé et
dossier local/ temporaire (voir essais_communs.py). Les groupes tournent en même temps.

Usage : python3 outils/essai_3e.py   (Python avec Pillow, environ 40 s)
Option : --bavard affiche les messages du lecteur.
"""
import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import shutil
import ssl
import stat
import subprocess
import sys
import threading
import time
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import essais_communs as communs
from essais_communs import TITRES_SPOTIFY, FauxPodcast, attendre
from lecteur import app, cle_depot, configuration, depot, echange, podcasts, reglages, wifi
from lecteur.etat import SIGNAUX_MAX, TAILLE_MAX, Etat, en_texte, version_code

CLE = "github_pat_" + "FAUSSE0CLE" * 8
CLE2 = "github_pat_" + "AUTRE0CLE0" * 8
DEPOT = "compte-essai/depot-essai"
P1, P2, P3 = ("spotify:playlist:" + lettre * 22 for lettre in "ABC")
FLUX = "https://exemple.test/flux.xml"
MESSAGES = []           # tout ce que le lecteur affiche pendant les essais
FAUX = []               # tous les faux GitHub, pour les contrôles de la fin


# Faux GitHub

class FauxGitHub:
    """Imite les demandes utilisées par depot.py. `action(methode, chemin)` peut renvoyer :
    (code, en-têtes), « couper » (réponse à moitié), « muet » (aucune réponse) ou
    « couper après » (la demande est faite, mais la réponse se perd)."""

    def __init__(self, prive=True, fichiers=None):
        self.prive, self.cle = prive, CLE
        self.branches = {"main": {"README.md": b"essai"}}
        self.branches["main"].update(fichiers or {})
        self.parents = {"main": ["initial"]}
        self.objets, self.demandes, self.depots = {}, [], []
        self.action = lambda methode, chemin: None
        self.verrou = threading.Lock()
        faux = self

        class Requete(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _repondre(self, code, corps=b"", entetes=(), couper=False):
                self.send_response(code)
                for k, v in dict(entetes).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                self.wfile.write(corps[:len(corps) // 2] if couper else corps)
                self.close_connection = True

            def _traiter(self):
                corps = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                faux.demandes.append({"t": time.monotonic(), "methode": self.command, "chemin": self.path,
                                      "cle": self.headers.get("Authorization"), "corps": corps,
                                      "etag": self.headers.get("If-None-Match"), "agent": self.headers.get("User-Agent")})
                action = faux.action(self.command, self.path)
                if action == "muet":
                    time.sleep(3)
                    self.close_connection = True
                    return
                if isinstance(action, tuple):
                    self._repondre(action[0], b'{"message": "essai"}', action[1])
                    return
                with faux.verrou:
                    code, reponse, entetes = faux.repondre(self.command, self.path, corps, self.headers)
                if action == "couper après":
                    self.close_connection = True
                    return
                self._repondre(code, reponse, entetes, couper=action == "couper")

            do_GET = do_PUT = do_POST = do_DELETE = do_PATCH = _traiter

        self.serveur = ThreadingHTTPServer(("127.0.0.1", 0), Requete)
        self.serveur.daemon_threads = True
        self.port = self.serveur.server_address[1]
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        FAUX.append(self)

    def connexion(self):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=1.0)

    @staticmethod
    def sha(octets):
        return hashlib.sha1(b"blob %d\0" % len(octets) + octets).hexdigest()

    def repondre(self, methode, chemin, corps, entetes):
        def rendre(code, objet, plus=()):
            return code, objet if isinstance(objet, bytes) else json.dumps(objet).encode(), plus
        if entetes.get("Authorization") != "Bearer " + self.cle:
            return rendre(401, {"message": "Bad credentials"})
        url = urlsplit(chemin)
        base = f"/repos/{DEPOT}"
        if not url.path.startswith(base):
            return rendre(404, {})
        reste, q = unquote(url.path[len(base):]), parse_qs(url.query)
        if reste == "":
            return rendre(200, {"full_name": DEPOT, "private": self.prive})
        if reste.startswith("/contents/"):
            nom = reste[len("/contents/"):]
            branche = corps.get("branch") if methode == "PUT" else q.get("ref", ["main"])[0]
            if branche not in self.branches:
                return rendre(404, {"message": f"Branch {branche} not found"})
            fichiers = self.branches[branche]
            if methode == "GET" and not nom:
                return rendre(200, [{"name": n} for n in fichiers])
            actuel = fichiers.get(nom)
            if methode == "GET":
                if actuel is None:
                    return rendre(404, {"message": "Not Found"})
                etag = f'W/"{self.sha(actuel)}"'
                if entetes.get("If-None-Match") == etag:
                    return rendre(304, b"", {"ETag": etag})
                if "raw" in entetes.get("Accept", ""):
                    return rendre(200, actuel, {"ETag": etag})
                return rendre(200, {"sha": self.sha(actuel)}, {"ETag": etag})
            if methode == "PUT":
                if actuel is not None and not corps.get("sha"):
                    return rendre(422, {"message": "sha wasn't supplied"})
                if actuel is not None and corps["sha"] != self.sha(actuel):
                    return rendre(409, {"message": "does not match"})
                fichiers[nom] = base64.b64decode(corps["content"])
                self.depots.append((time.monotonic(), branche, nom, fichiers[nom]))
                return rendre(200 if actuel is not None else 201, {"content": {"sha": self.sha(fichiers[nom])}})
        if methode == "GET" and reste.startswith("/git/ref/heads/"):
            return rendre(200 if reste[15:] in self.branches else 404, {})
        if methode == "POST" and reste in ("/git/trees", "/git/commits"):
            cle = f"{len(self.objets):040x}"
            self.objets[cle] = corps
            return rendre(201, {"sha": cle})
        if methode == "POST" and reste == "/git/refs":
            branche = corps["ref"].removeprefix("refs/heads/")
            if branche in self.branches:
                return rendre(422, {"message": "Reference already exists"})
            commit = self.objets[corps["sha"]]
            self.branches[branche] = {x["path"]: x["content"].encode() for x in self.objets[commit["tree"]]["tree"]}
            self.parents[branche] = commit["parents"]
            for nom, contenu in self.branches[branche].items():
                self.depots.append((time.monotonic(), branche, nom, contenu))
            return rendre(201, {})
        return rendre(404, {})

    def regler(self, **valeurs):
        """Les parents changent reglages.json."""
        self.branches["main"]["reglages.json"] = json.dumps(valeurs).encode()

    def etat(self, appareil="simulateur"):
        octets = self.branches.get("etat", {}).get(f"etat-{appareil}.json")
        return json.loads(octets) if octets else None

    def nombre(self, methode=None, bout=""):
        return sum(1 for d in list(self.demandes) if (methode in (None, d["methode"])) and bout in d["chemin"])


class Parent:
    """Un Echange sans lecteur : l'état est un dictionnaire, les réglages reçus une liste."""

    def __init__(self, g, faux, appareil="simulateur", cle=CLE):
        self.faux, self.contenu, self.recus, self.en_ligne = faux, {"volume": 30}, [], True
        if cle:
            depot.ecrire_cle(g.local, DEPOT, cle)
        self.e = echange.Echange(g.local, appareil, lambda: dict(self.contenu), self.recus.append,
                                 lambda: self.en_ligne, connexion=faux.connexion)

    def lire(self):
        """Fait la lecture comme si une minute était passée, sans dépôt."""
        self.e._prochaine_lecture, self.e._prochain_examen = 0.0, time.monotonic() + 99
        self.e.tour()

    def deposer(self, attendre_5_min=True):
        """Regarde l'état comme si c'était l'heure, sans lecture."""
        self.e._prochaine_lecture, self.e._prochain_examen = time.monotonic() + 99, 0.0
        if attendre_5_min:
            self.e._prochain_depot = 0.0
        self.e.tour()


# Contrôle des réglages

def essai_reglages(g):
    tout = {"playlists": [P1, P2, P1], "podcasts": [FLUX, {"flux": FLUX + "?a=1", "nom": "Les histoires"}],
            "episodes_par_podcast": 5, "volume": 0, "volume_max": 80, "veille_sans_musique": 20,
            "veille_avec_musique": 90.0, "attente_podcasts": 0}
    bons, refuses = reglages.controler(tout)
    g.verifier("Les 8 réglages permis sont acceptés, une playlist en double est gardée une fois",
               not refuses and bons == {**tout, "playlists": [P1, P2], "veille_avec_musique": 90}, str(refuses))
    bons, refuses = reglages.controler({"nom_appareil": "SECRET", "soloist_ws": "SECRET:1", "dossier_musique": "/SECRET",
                                        "cle": "SECRET", "SECRET <b>": 1, "volume_max": 70})
    g.verifier("Nom de l'appareil, adresse de Soloist, dossier et noms inconnus : refusés, le reste est gardé",
               bons == {"volume_max": 70} and len(refuses) == 5, str(refuses))
    textes = json.dumps(refuses, ensure_ascii=False)
    faux = {
        "playlists": [[], "SECRET", ["SECRET"], [P1, "spotify:album:" + "A" * 22], [P1 + "?si=SECRET"], [P1, 3], None,
                      [{"nom": "SECRET"}], [{"adresse": "SECRET"}], [[P1]], ["https://open.spotify.com/playlist/" + "A" * 22], [f"spotify:playlist:{k:022d}" for k in range(51)]],
        "podcasts": ["SECRET", ["http://exemple.test/f"], ["https://SECRET:mot@exemple.test/f"], ["https://"], [{}],
                     ["file:///SECRET"], [{"flux": FLUX, "nom": 3}], [{"flux": FLUX, "nom": "SECRET\n"}], [None],
                     ["https://exemple.test:abc/f"], ["https://exemple.test/SECRET é"], ["https://localhost/f"]],
        "episodes_par_podcast": [0, -1, 101, "5", 2.5, True, None, [], 1e400],
        "volume": [-1, 101, "30", True, None], "volume_max": [-1, 101, {}, False],
        "veille_sans_musique": [0, 4, 721, "30"], "veille_avec_musique": [0, 4, 721, None], "attente_podcasts": [-1, 241, "0"]}
    rates = []
    for cle, valeurs in faux.items():
        for valeur in valeurs:
            bons, refuses = reglages.controler({cle: valeur, "attente_podcasts" if cle != "attente_podcasts" else "volume": 10})
            textes += json.dumps(refuses, ensure_ascii=False)
            if len(bons) != 1 or cle in bons or [r["reglage"] for r in refuses] != [cle] or not refuses[0]["raison"]:
                rates.append((cle, valeur))
    g.verifier(f"{sum(map(len, faux.values()))} valeurs fausses : chacune est refusée seule, avec sa raison (dont la liste vide)",
               not rates, str(rates[:3]))
    bons, refuses = reglages.controler({"playlists": [
        {"adresse": P1, "nom": " Mes\u00a0chansons "}, P2, {"adresse": P1, "nom": "Autre"}, {"adresse": P3, "nom": ""}, P2]})
    g.verifier("Nom affiché d'une playlist : accepté ; vide : nom de Spotify ; en double : première place gardée",
               bons == {"playlists": [{"adresse": P1, "nom": "Mes chansons"}, P2, P3]} and not refuses, str(bons))
    rates = []
    for nom in (3, True, [], {"SECRET": 1}, "SECRET\n", "SECRET\x00", "SECRET\u202e", "SECRET" * 11):
        bons, refuses = reglages.controler({"playlists": [P2, {"adresse": P1, "nom": nom}], "volume": 10})
        textes += json.dumps(refuses, ensure_ascii=False)
        if bons != {"playlists": [P2, P1], "volume": 10} or len(refuses) != 1 or "n° 2" not in refuses[0]["raison"]:
            rates.append(nom)
    g.verifier("Nom affiché faux (8 formes) : seul le nom est ignoré et signalé, la playlist reste", not rates, str(rates))
    g.verifier("Une raison ne répète jamais la valeur reçue", "SECRET" not in textes)
    rates = [o[:20] for o in (b"", b"{", b'{"volume": 30,}', b"[]", b"3", b"\xff\xfe", b'{"volume": NaN}', b"[" * 100000,
                              b"null", b'"SECRET"')
             if reglages.lire_octets(o)[0] or len(reglages.lire_octets(o)[1]) != 1]
    g.verifier("Fichier abîmé (10 formes) : aucun réglage pris, une raison", not rates, str(rates))
    g.verifier("La ligne de la faute de JSON est donnée",
               "ligne 3" in reglages.lire_octets(b'{\n "volume": 30\n "volume_max": 3}')[1][0]["raison"])
    g.verifier("Un fichier enregistré avec une marque invisible au début (BOM) est accepté",
               reglages.lire_octets(b'\xef\xbb\xbf{"volume": 10}') == ({"volume": 10}, []))

    reglages.garder(g.local, {"volume_max": 60}, [{"reglage": "volume", "raison": "essai"}], '"e"')
    lu = reglages.charger(g.local)
    reglages.garder(g.local, {"volume_max": 60}, [], '"e"')
    g.verifier("Copie locale : relue telle quelle, sans l'etag s'il y avait un refus",
               lu == {"valeurs": {"volume_max": 60}, "refuses": [{"reglage": "volume", "raison": "essai"}], "etag": None}
               and reglages.charger(g.local) == {"valeurs": {"volume_max": 60}, "refuses": [], "etag": '"e"'})
    fichier = g.local / reglages.FICHIER_RECUS
    rates = []
    for texte in ("", "{", "[]", '{"valeurs": 3, "refuses": [], "etag": null}', '{"valeurs": {}, "refuses": 3, "etag": null}'):
        fichier.write_text(texte)
        if reglages.charger(g.local)["valeurs"]:
            rates.append(texte)
    fichier.write_text(json.dumps({"valeurs": {"volume_max": 60, "soloist_ws": "ailleurs:1", "volume": 900},
                                   "refuses": [], "etag": "x"}))
    lu = reglages.charger(g.local)
    g.verifier("Copie locale abîmée ou modifiée : contrôlée de nouveau, et relue en entier sur GitHub",
               not rates and lu["valeurs"] == {"volume_max": 60} and lu["etag"] is None, str(lu))


# Lecture des réglages

def essai_lecture(g):
    faux = FauxGitHub()
    p = Parent(g, faux)
    p.lire()
    g.verifier("Pas encore de reglages.json : rien ne change, rien n'est refusé",
               p.recus == [] and p.e.refuses == [] and "introuvable" in p.e.resume()["probleme"])
    faux.regler(volume_max=80, playlists=[P1])
    p.lire()
    g.verifier("Réglages lus sur la branche main et donnés au lecteur",
               p.recus == [{"volume_max": 80, "playlists": [P1]}] and "ref=main" in faux.demandes[-1]["chemin"])
    p.lire()
    p.lire()
    g.verifier("Rien n'a changé : GitHub répond 304 (demande gratuite), rien n'est appliqué de nouveau",
               faux.demandes[-1]["etag"] and len(p.recus) == 1 and p.e.resume()["probleme"] is None)
    faux.regler(volume_max=70)
    p.lire()
    g.verifier("Un réglage absent du fichier ne change rien", p.recus[-1] == {"volume_max": 70, "playlists": [P1]})
    faux.regler(volume_max=999, playlists=[], volume=20)
    p.lire()
    g.verifier("Deux réglages faux : les anciens restent, le troisième est pris, les deux sont signalés",
               p.recus[-1] == {"volume_max": 70, "playlists": [P1], "volume": 20}
               and {r["reglage"] for r in p.e.refuses} == {"volume_max", "playlists"}, str(p.e.refuses))
    faux.branches["main"]["reglages.json"] = b'{"volume_max": 10'
    p.lire()
    g.verifier("Fichier abîmé : les derniers bons réglages restent, et c'est signalé",
               p.recus[-1]["volume_max"] == 70 and p.e.refuses[0]["reglage"] == "reglages.json")
    n = len(p.recus)
    faux.regler(volume_max=50)
    faux.action = lambda methode, chemin: "couper"
    p.lire()
    coupe = len(p.recus) == n and p.e.recus["volume_max"] == 70 and "lecture" in p.e.resume()["probleme"]
    faux.action = lambda methode, chemin: "muet"
    t = time.monotonic()
    p.lire()
    muet = len(p.recus) == n and time.monotonic() - t < 2
    faux.action = lambda methode, chemin: None
    p.lire()
    g.verifier("Coupure au milieu d'une lecture, ou GitHub muet : rien n'est pris, la lecture suivante réussit",
               coupe and muet and p.recus[-1]["volume_max"] == 50 and not p.e.refuses and p.e.resume()["probleme"] is None)
    faux.branches["main"]["reglages.json"] = b'{"volume": 1}' + b" " * depot.TAILLE_MAX
    p.lire()
    g.verifier("Fichier énorme : refusé", p.e.recus["volume"] == 20 and "grosse" in p.e.resume()["probleme"])

    n = len(faux.demandes)
    p2 = Parent(g, faux, cle=None)
    p2.en_ligne = False
    p2.lire()
    g.verifier("Redémarrage sans Internet : les derniers bons réglages sont là, aucune demande n'est faite",
               p2.e.recus == {"volume_max": 50, "playlists": [P1], "volume": 20} and len(faux.demandes) == n, str(p2.e.recus))
    faux.regler(volume_max=50)
    p2.en_ligne = True
    p2.lire()
    p3 = Parent(g, faux, cle=None)
    p3.lire()
    g.verifier("Redémarrage avec Internet : la première lecture est déjà une demande gratuite (304)",
               faux.demandes[-1]["etag"] and p3.recus == [])

    # Un réglage que cette version ne connaît pas, puis une mise à jour du lecteur qui le connaît.
    faux.regler(volume_max=60, nouveau=5)
    p3.lire()
    p3.lire()
    refuse = [r["reglage"] for r in p3.e.refuses] == ["nouveau"] and faux.demandes[-1]["etag"]
    p4 = Parent(g, faux, cle=None)
    p4.lire()
    pareil = [r["reglage"] for r in p4.e.refuses] == ["nouveau"] and "nouveau" not in p4.e.recus
    reglages.ACCEPTES["nouveau"] = lambda valeur, signaler: valeur
    try:
        p5 = Parent(g, faux, cle=None)
        p5.lire()
        p5.lire()
    finally:
        del reglages.ACCEPTES["nouveau"]
    g.verifier("Réglage inconnu refusé, puis lecteur mis à jour : il est appliqué au démarrage, sans toucher au fichier",
               refuse and pareil and len(p5.recus) == 1 and p5.recus[0]["nouveau"] == 5 and p5.recus[0]["volume_max"] == 60
               and not p5.e.refuses and faux.demandes[-1]["etag"], f"{p5.recus} {p5.e.refuses}")


# Dépôt de l'état

def essai_depot(g):
    faux = FauxGitHub()
    p = Parent(g, faux)
    p.deposer()
    commit = faux.parents.get("etat")
    g.verifier("Premier dépôt : la branche « etat » est créée, sans lien avec main, avec ce seul fichier",
               commit == [] and list(faux.branches["etat"]) == ["etat-simulateur.json"] and faux.etat()["volume"] == 30,
               str(list(faux.branches)))
    g.verifier("La branche main n'a pas changé", list(faux.branches["main"]) == ["README.md"])
    p.deposer()
    p.deposer()
    p.contenu["place_libre_go"] = 31.2
    p.deposer()
    p.contenu["place_libre_go"] = 31.0
    p.deposer()
    g.verifier("L'état n'a pas changé : aucun dépôt (la date et la place libre seules ne comptent pas)", len(faux.depots) == 1)
    p.contenu["volume"] = 35
    p.deposer()
    p.contenu["volume"] = 40
    p.deposer(attendre_5_min=False)
    tot = len(faux.depots)
    p.deposer()
    g.verifier("L'état change : pas de dépôt avant 5 min, puis un seul", tot == 2 and len(faux.depots) == 3 and faux.etat()["volume"] == 40
               and faux.etat()["place_libre_go"] == 31.0)
    faux.branches["etat"]["etat-simulateur.json"] = b"change ailleurs"
    p.contenu["volume"] = 50
    p.deposer()
    g.verifier("Conflit (réponse 409) : le lecteur relit la version, puis dépose",
               faux.etat()["volume"] == 50 and len(faux.depots) == 4)

    p.contenu["volume"] = 60
    faux.action = lambda methode, chemin: "couper après" if methode == "PUT" else None
    p.deposer()
    faux.action = lambda methode, chemin: None
    p.contenu["volume"] = 70
    p.deposer()
    coupe = len(faux.depots) == 5 and faux.etat()["volume"] == 60
    p.deposer(attendre_5_min=False)
    attend = len(faux.depots) == 5
    p.deposer()
    g.verifier("Dépôt reçu mais réponse perdue : reconnu au tour suivant, et les 5 min sont respectées",
               coupe and attend and faux.etat()["volume"] == 70 and len(faux.depots) == 6, str(len(faux.depots)))
    p.contenu["volume"] = 80
    faux.action = lambda methode, chemin: "muet" if methode == "PUT" else None
    p.deposer()
    faux.action = lambda methode, chemin: None
    g.verifier("Coupure avant l'écriture : rien n'est déposé, le problème est noté",
               faux.etat()["volume"] == 70 and "dépôt" in p.e.resume()["probleme"])
    p.deposer()
    g.verifier("Au retour d'Internet, l'état est déposé", faux.etat()["volume"] == 80 and p.e.resume()["probleme"] is None)

    n = len(faux.depots)
    p2 = Parent(g, faux)
    p2.contenu = dict(p.contenu)
    p2.deposer()
    meme = len(faux.depots) == n
    p2.contenu["volume"] = 5
    p3 = Parent(g, faux)
    p3.contenu["volume"] = 5
    p3.deposer(attendre_5_min=False)
    g.verifier("Redémarrage : le même état n'est pas déposé deux fois, et les 5 min continuent", meme and len(faux.depots) == n)
    pi = Parent(g, faux, appareil="lecteur")
    pi.contenu["volume"] = 11
    pi.deposer()
    g.verifier("Le Pi et le simulateur ont chacun leur fichier",
               faux.etat("lecteur")["volume"] == 11 and faux.etat()["volume"] == 80
               and echange.nom_etat({}) == "simulateur" and echange.nom_etat({"LECTEUR_WIFI": "networkmanager"}) == "lecteur")
    service = Path(__file__).resolve().parent.parent / "installation" / "lecteur.service"
    g.verifier("Le service du Pi demande bien le nom « lecteur »", "Environment=LECTEUR_WIFI=networkmanager" in service.read_text())

    public = FauxGitHub(prive=False)
    p4 = Parent(g, public)
    p4.contenu["volume"] = 99
    p4.deposer()
    p4.e.veille()
    p4.e.tour()
    g.verifier("Dépôt public : jamais aucun état déposé, même avant la veille",
               not public.depots and public.nombre("PUT") + public.nombre("POST") == 0 and "privé" in p4.e.resume()["probleme"])
    public.prive = True
    p4.e.reprendre()
    p4.deposer()
    public.prive = False
    p4.contenu["volume"] = 98
    p4.deposer()
    g.verifier("Dépôt privé qui devient public : les dépôts s'arrêtent", len(public.depots) == 1)


# Clé refusée, attente demandée, redirection

def essai_refus(g):
    faux = FauxGitHub()
    faux.regler(volume_max=80)
    p = Parent(g, faux)
    p.lire()
    faux.cle = "autre"
    attentes = []
    for _ in range(4):
        p.e._attendre_jusqua = 0.0
        t = time.monotonic()
        p.lire()
        attentes.append(p.e._attendre_jusqua - t)
    n = len(faux.demandes)
    p.lire()
    p.deposer()
    g.verifier("Clé refusée (401) : les réglages restent, essais de plus en plus espacés, rien entre-temps",
               p.e.recus == {"volume_max": 80} and len(faux.demandes) == n
               and all(b > 1.8 * a for a, b in zip(attentes, attentes[1:])), str([round(a, 1) for a in attentes]))
    g.verifier("C'est dit une seule fois dans le journal, avec quoi faire",
               "cle-depot.sh" in p.e.resume()["probleme"]
               and echange._espacer((300.0, 6 * 3600.0), 50) == 6 * 3600.0)
    faux.cle = CLE2
    depot.ecrire_cle(g.local, DEPOT, CLE2)
    faux.regler(volume_max=75)
    p.lire()
    g.verifier("Nouvelle clé enregistrée : le lecteur allumé la prend tout de suite, sans redémarrer",
               p.e.recus == {"volume_max": 75} and p.e.resume()["probleme"] is None)
    (g.local / depot.FICHIER_CLE).unlink()
    n = len(faux.demandes)
    p.lire()
    g.verifier("Clé effacée : plus aucune demande", len(faux.demandes) == n and not p.e.resume()["cle"])

    depot.ecrire_cle(g.local, DEPOT, CLE2)
    p.e._message = None
    faux.action = lambda methode, chemin: (403, {"Retry-After": "2"})
    t = time.monotonic()
    p.lire()
    n = len(faux.demandes)
    faux.action = lambda methode, chemin: None
    p.lire()
    p.deposer()
    rien = len(faux.demandes) == n and 1.5 < p.e._attendre_jusqua - t < 2.6
    time.sleep(max(0, p.e._attendre_jusqua - time.monotonic()) + 0.05)
    p.lire()
    g.verifier("403 avec « Retry-After » : aucune demande avant la fin de l'attente, puis tout reprend",
               rien and len(faux.demandes) == n + 1 and p.e.resume()["probleme"] is None)
    # L'heure du Pi peut être fausse : la durée se calcule depuis l'heure de GitHub.
    calculs = [depot._attente({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1000900", "date": formatdate(1000000, usegmt=True)}),
               depot._attente({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "abc"}), depot._attente({"retry-after": "abc"}),
               depot._attente({"retry-after": "999999"}), depot._attente({"x-ratelimit-remaining": "12"})]
    g.verifier("Limite atteinte : attente jusqu'à l'heure donnée par GitHub, 2 h au plus", calculs == [900.0, 60.0, 60.0, 7200.0, None], str(calculs))

    faux.action = lambda methode, chemin: (403, {}) if methode in ("PUT", "POST") else None
    p.deposer()
    p.lire()
    faux.regler(volume_max=65)
    p.lire()
    g.verifier("Clé sans droit d'écrire (403) : les réglages sont toujours lus, le problème est clair",
               p.e.recus == {"volume_max": 65} and "Contents" in p.e.resume()["probleme"] and not faux.depots)

    ailleurs = FauxGitHub()
    ailleurs.cle = CLE2
    ailleurs.regler(volume_max=1)
    suivies = []
    for code in (301, 302, 303, 307, 308):
        for hote in ("127.0.0.1", "localhost"):
            faux.action = lambda methode, chemin: (code, {"Location": f"http://{hote}:{ailleurs.port}{chemin}"})
            p.lire()
            p.contenu["volume"] = code
            p.deposer()
            if ailleurs.demandes or p.e.recus["volume_max"] != 65:
                suivies.append(code)
    g.verifier("Redirections vers un autre site (301, 302, 303, 307, 308) : jamais suivies, la clé ne part pas",
               not suivies and not ailleurs.demandes and "redirection" in p.e.resume()["probleme"], str(suivies))


def essai_certificat(g):
    c = depot.connexion_github()
    g.verifier("Vraie connexion : api.github.com en https, certificat et nom contrôlés",
               isinstance(c, http.client.HTTPSConnection) and c.host == "api.github.com" and c.port == 443
               and c._context.verify_mode == ssl.CERT_REQUIRED and c._context.check_hostname and c.timeout == 10)
    openssl = shutil.which("openssl")
    if not openssl:
        g.verifier("Certificat inconnu : openssl absent, essai impossible ici", False)
        return
    dossier = g.local
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=127.0.0.1",
                    "-keyout", dossier / "k.pem", "-out", dossier / "c.pem"], check=True, capture_output=True)
    faux = FauxGitHub()
    contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexte.load_cert_chain(dossier / "c.pem", dossier / "k.pem")
    faux.serveur.handle_error = lambda *a: None
    faux.serveur.socket = contexte.wrap_socket(faux.serveur.socket, server_side=True)
    p = Parent(g, faux)
    p.e.connexion = lambda: http.client.HTTPSConnection("127.0.0.1", faux.port, timeout=2, context=ssl.create_default_context())
    p.lire()
    g.verifier("Certificat inconnu : la connexion est refusée avant l'envoi de la clé",
               not faux.demandes and "certificat" in (p.e.resume()["probleme"] or ""), str(p.e.resume()["probleme"]))


# La clé

def essai_cle(g):
    dossier = g.local / "neuf"
    depot.ecrire_cle(dossier, DEPOT, CLE)
    fichier = dossier / depot.FICHIER_CLE
    g.verifier("Fichier de la clé lisible par ce compte seulement (600)", stat.S_IMODE(fichier.stat().st_mode) == 0o600)
    fichier.chmod(0o644)
    depot.ecrire_cle(dossier, DEPOT, CLE2)
    g.verifier("Clé remplacée : droits remis, ancienne clé partie, aucun fichier temporaire",
               stat.S_IMODE(fichier.stat().st_mode) == 0o600 and depot.lire_cle(dossier) == (DEPOT, CLE2)
               and os.listdir(dossier) == [depot.FICHIER_CLE])
    rates = []
    for texte in ("", "{", "[]", '{"depot": "a/b"}', json.dumps({"depot": DEPOT, "cle": CLE + "\nX: 1"}),
                  json.dumps({"depot": "a/b/../c", "cle": CLE}), json.dumps({"depot": DEPOT, "cle": 3})):
        fichier.write_text(texte)
        if depot.lire_cle(dossier) is not None:
            rates.append(texte[:20])
    g.verifier("Fichier de la clé abîmé : ignoré sans erreur", not rates, str(rates))

    faux = FauxGitHub()
    lignes = cle_depot.verifier(DEPOT, CLE, faux.connexion)
    sans = "Dépôt trouvé : " + DEPOT in lignes[0] and "normal" in lignes[1]
    faux.regler(volume=200, volume_max=50)
    lignes = cle_depot.verifier(DEPOT, CLE, faux.connexion)
    g.verifier("Script de la clé : affiche le dépôt trouvé, et ce que contient reglages.json",
               sans and "1 réglage(s) accepté(s), 1 refusé(s)" in lignes[1], str(lignes))
    g.verifier("Le script ne fait que des lectures", {d["methode"] for d in faux.demandes} == {"GET"})

    def refus(adresse=DEPOT, cle=CLE, f=faux):
        try:
            cle_depot.verifier(cle_depot.propre(adresse), cle, f.connexion)
        except cle_depot.Arret as e:
            MESSAGES.append(str(e))
            return str(e)
        return ""
    g.verifier("Dépôt public : refusé", "public" in refus(f=FauxGitHub(prive=False)))
    n = len(faux.demandes)
    g.verifier("Adresse mal écrite, clé d'un autre type ou coupée : refusées sans rien envoyer",
               all(refus(a) for a in ("", "depot", "a/b/c", "compte/dépôt", "http://exemple.test/a/b"))
               and all(refus(cle=c) for c in ("", "ghp_" + "a" * 36, "github_pat_court", CLE + " x")) and len(faux.demandes) == n)
    g.verifier("Adresse copiée du navigateur : acceptée",
               {cle_depot.propre(a) for a in (f"https://github.com/{DEPOT}", f" https://github.com/{DEPOT}.git ", DEPOT + "/")} == {DEPOT})
    g.verifier("Clé refusée, dépôt inconnu, pas de réponse : un message clair pour chacun",
               "expirée" in refus(cle=CLE2) and "introuvable" in refus("compte-essai/autre"))
    script = Path(__file__).resolve().parent.parent / "installation" / "cle-depot.sh"
    texte, code = dans_un_terminal([str(script)], [("Adresse", DEPOT), ("Clé :", "ghp_NE_PAS_MONTRER")])
    g.verifier("Vrai script dans un terminal : la clé collée ne s'affiche pas, une clé fausse n'est pas enregistrée",
               code == 1 and "Rien n'a été enregistré" in texte and "NE_PAS" not in texte, repr(texte[-300:]) if code != 1 else "")


def dans_un_terminal(commande, reponses, delai=20):
    """Lance une commande dans un vrai terminal (pty) et répond à ses questions."""
    import pty
    import select
    pid, fd = pty.fork()
    if pid == 0:
        os.execv(commande[0], commande)
    texte, reponses, fin = "", list(reponses), time.monotonic() + delai
    vu = 0
    while time.monotonic() < fin:
        if select.select([fd], [], [], 0.2)[0]:
            try:
                morceau = os.read(fd, 4096)
            except OSError:
                break
            if not morceau:
                break
            texte += morceau.decode(errors="replace")
        if reponses and reponses[0][0] in texte[vu:]:
            time.sleep(0.3)             # laisser l'invite cachée se mettre en place
            vu = len(texte)
            os.write(fd, (reponses.pop(0)[1] + "\n").encode())
    os.close(fd)
    return texte, os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


# Avec le lecteur

def lecteur(g, faux, wifi_simule=None, musique=False, **plus):
    """Un lecteur relié au faux GitHub, avec la clé et des playlists de la bonne forme."""
    if musique:
        g.creer_musique()
    depot.ecrire_cle(g.local, DEPOT, CLE)
    return g.lecteur(g.cfg(**{"playlists": [P1, P2], **plus}), wifi_simule,
                     avant_demarrage=lambda L: setattr(L.echange, "connexion", faux.connexion))


def uris(L):
    return [p["uri"] for p in L.playlists if p["source"] == "spotify"]


def jouer(g, faux, L, position_ms=0):
    """Elle ouvre la première playlist et lance le premier titre ; attend la fin du lancement."""
    g.ouvrir_playlist(0)
    g.appui("X")
    attendre(lambda: L._joue() and L._contexte() == P1)
    g.dans_la_boucle(lambda: setattr(L, "transition_jusqua", 0.0))
    if position_ms:
        L.soloist._caler(position_ms)
        L.soloist._envoyer_position()
        time.sleep(0.1)


def essai_reglages_en_direct(g):
    faux = FauxGitHub()
    faux.regler(playlists=[P1, P2])
    L = lecteur(g, faux, musique=True)
    avant = (g.local / "lecteur.json").exists()
    jouer(g, faux, L)
    L.volume = 80
    g.dans_la_boucle(L._ecrire_volume)
    faux.regler(playlists=[P1, P2, P3], volume_max=50, veille_sans_musique=45, episodes_par_podcast=3, podcasts=[])
    ok = attendre(lambda: L.volume == 50 and P3 in uris(L), 5)
    g.verifier("Réglages changés dans le dépôt : appliqués seuls, la nouvelle playlist apparaît",
               ok and L.cfg["veille_sans_musique"] == 45 and L.cfg["episodes_par_podcast"] == 3, str(uris(L)))
    g.verifier("Volume maximum baissé : appliqué tout de suite à la musique, et retenu ; le titre continue",
               attendre(lambda: L.soloist.volume == 50) and g.volume_fichier() == 50 and L._joue()
               and L._item_uri() == TITRES_SPOTIFY[0] and L.ecran == "lecture")
    g.verifier("local/lecteur.json n'est jamais écrit", (g.local / "lecteur.json").exists() == avant)
    ok = attendre(lambda: (faux.etat() or {}).get("volume") == 50, 5)
    etat = faux.etat() or {}
    g.verifier("L'état déposé montre le titre en cours et les réglages appliqués",
               ok and etat["lecture"]["titre"] == TITRES_SPOTIFY[0] and etat["lecture"]["etat"] == "lecture"
               and etat["reglages"]["appliques"]["playlists"] == [P1, P2, P3], str(etat.get("lecture")))
    n = len(faux.depots)
    time.sleep(2.5)
    g.verifier("La musique avance sans autre changement : aucun nouveau dépôt", len(faux.depots) == n and L._joue())

    faux.action = lambda methode, chemin: "muet"
    time.sleep(0.6)
    t = time.monotonic()
    g.appui("Y", apres=0)
    vite = attendre(lambda: L.ecran == "titres", 1) and time.monotonic() - t < 0.4
    g.verifier("GitHub ne répond plus : les boutons répondent toujours tout de suite", vite, f"{time.monotonic() - t:.2f} s")
    # Playlist ouverte puis retirée
    faux.action = lambda methode, chemin: None
    g.ouvrir_playlist(1)
    ouverte = L.playlists[L.ouverte]["uri"]
    faux.regler(playlists=[P1, P3])
    g.verifier("Playlist ouverte à l'écran puis retirée : retour aux playlists, la musique continue",
               ouverte == P2 and attendre(lambda: uris(L) == [P1, P3], 5) and L.ecran == "playlists" and L._joue())
    L.arreter()
    faux.action = lambda methode, chemin: (500, {})
    L2 = lecteur(g, faux, playlists=[P1, P3])
    g.verifier("Redémarrage sans GitHub : les réglages reçus passent avant le fichier local",
               L2.cfg["playlists"] == [P1, P3] and L2.cfg["volume_max"] == 50 and L2.volume == 50)


def essai_playlist_retiree(g):
    faux = FauxGitHub()
    faux.regler(playlists=[P1, P2])
    L = lecteur(g, faux)
    jouer(g, faux, L, 150000)
    faux.regler(playlists=[P2])
    parti = attendre(lambda: uris(L) == [P2], 5)
    time.sleep(0.8)
    g.verifier("Playlist retirée pendant l'écoute : elle disparaît, le titre continue à l'écran",
               parti and L._joue() and L.ecran == "lecture" and L.resume()["en_cours"]["nom"] == "Titre 1"
               and "pause" not in [nom for nom, _ in L.soloist.commandes])
    g.eteindre()
    L.soloist._caler(199000)
    L.soloist._envoyer_position()
    time.sleep(0.6)
    signaux = len(L.signaux.evenements)
    L.soloist.fin_du_titre()
    arret = attendre(lambda: not L._joue(), 2)
    time.sleep(0.8)
    g.verifier("À la fin du titre : la musique s'arrête, écran des playlists, écran éteint s'il l'était",
               arret and L.ecran == "playlists" and not L.allume and L.sursis is None)
    # L'état peut être déposé une dernière fois avec le titre fini : on attend le suivant.
    ok = attendre(lambda: faux.etat() and faux.etat()["lecture"] is None, 5)
    g.verifier("Le court début du titre suivant ne laisse aucune trace (signal, avis, suggestion, état)",
               len(L.signaux.evenements) == signaux and not L.avis and L.signaux.ecoute is None and ok
               and "Titre 2" not in json.dumps(faux.etat()))
    demarrages = len(L.demarrages)
    time.sleep(max(0, L.dernier_retour + 3.1 - time.monotonic()))   # le lecteur corrige au plus toutes les 3 s
    L.soloist.jouer_ailleurs(P1)
    attendre(lambda: ("pause", {}) in L.soloist.commandes[-2:], 1)
    pause = attendre(lambda: not L._joue(), 2)
    time.sleep(0.8)
    g.verifier("Playlist retirée relancée depuis un téléphone : mise en pause, sans retour vers elle",
               pause and not L._joue() and len(L.demarrages) == demarrages)
    L.soloist.jouer_ailleurs(P2)
    time.sleep(0.5)
    g.verifier("Les autres playlists marchent comme avant", L._joue() and L.resume()["en_cours"] is not None)


def essai_retiree_en_pause(g):
    faux = FauxGitHub()
    faux.regler(playlists=[P1, P2])
    L = lecteur(g, faux, wifi_simule=wifi.WifiSimule(delai_connexion=0.3))
    jouer(g, faux, L, 100000)
    g.appui("X")
    attendre(lambda: not L._joue())
    faux.regler(playlists=[P2])
    attendre(lambda: uris(L) == [P2], 5)
    g.dans_la_boucle(L._mettre_en_veille)
    attendre(lambda: not L.wifi.allume, 5)
    g.dans_la_boucle(L._reveiller)
    attendre(lambda: L.wifi.connecte(), 3)
    ecran = L.ecran
    g.appui("X")
    reprend = attendre(lambda: L._joue(), 2)
    time.sleep(0.8)
    g.verifier("Titre en pause, playlist retirée, puis veille : au réveil, X le reprend",
               ecran == "lecture" and reprend and L._joue() and L._item_uri() == TITRES_SPOTIFY[0])
    L.soloist.fin_du_titre()
    g.verifier("Il va jusqu'au bout, puis la musique s'arrête (écran allumé : il le reste)",
               attendre(lambda: not L._joue(), 2) and L.ecran == "playlists" and L.allume)
    L.arreter()
    L.soloist.sur_evenement = lambda ev: None
    L2 = lecteur(g, faux, playlists=[P1, P2])
    L2.soloist.contexte = P1
    L2.soloist.sur_evenement(L2.soloist._etat())
    time.sleep(0.4)
    g.verifier("Après un redémarrage du lecteur, la playlist a simplement disparu",
               attendre(lambda: uris(L2) == [P2], 3) and L2.sursis is None and L2.resume()["en_cours"] is None)


def essai_retiree_puis_remise(g):
    faux = FauxGitHub()
    faux.regler(playlists=[P1, P2])
    L = lecteur(g, faux)
    jouer(g, faux, L, 150000)
    faux.regler(playlists=[P2])
    attendre(lambda: L.sursis is not None, 5)
    faux.regler(playlists=[P2, P1])
    remise = attendre(lambda: uris(L) == [P2, P1], 5)
    L.soloist.fin_du_titre()
    time.sleep(1.0)
    g.verifier("Playlist remise avant la fin du titre : rien ne s'arrête, le titre suivant joue",
               remise and L.sursis is None and L._joue() and L._item_uri() == TITRES_SPOTIFY[1] and L.ecran == "lecture")
    # Elle passe elle-même au titre suivant
    faux.regler(playlists=[P2])
    attendre(lambda: L.sursis is not None, 5)
    g.appui("B", duree=1.2)
    g.verifier("Playlist retirée, puis B maintenu (titre suivant) : la musique s'arrête, écran des playlists",
               attendre(lambda: not L._joue(), 2) and L.ecran == "playlists")
    # Elle choisit une autre playlist pendant la fin du titre
    faux.regler(playlists=[P1, P2])
    attendre(lambda: uris(L) == [P1, P2], 5)
    jouer(g, faux, L)
    faux.regler(playlists=[P2])
    attendre(lambda: L.sursis is not None, 5)
    g.ouvrir_playlist(0)
    g.appui("X")
    ok = attendre(lambda: L._contexte() == P2 and L._joue(), 3)
    g.dans_la_boucle(lambda: setattr(L, "transition_jusqua", 0.0))
    L.soloist.fin_du_titre()
    time.sleep(0.6)
    g.verifier("Elle choisit une autre playlist pendant la fin du titre : elle joue, et continue",
               ok and L._joue() and L.sursis is None and L._item_uri() == TITRES_SPOTIFY[1])


def essai_retiree_cas_rares(g):
    faux = FauxGitHub()
    faux.regler(playlists=[P1, P2])
    L = lecteur(g, faux)
    jouer(g, faux, L, 198500)
    faux.regler(playlists=[P2])
    attendre(lambda: L.sursis is not None, 5)
    L.soloist._caler(198500)
    L.soloist._envoyer_position()
    time.sleep(0.8)
    joue = L._joue()
    L.soloist._caler(0)                 # une playlist d'un seul titre recommence, sans changer de titre
    L.soloist._envoyer_position()
    g.verifier("Playlist retirée qui n'a qu'un titre : il ne recommence pas sans fin",
               joue and attendre(lambda: not L._joue(), 3) and L.ecran == "playlists")
    # Réglage reçu pendant le lancement d'un titre de la playlist retirée
    faux.regler(playlists=[P1, P2])
    attendre(lambda: uris(L) == [P1, P2], 5)
    g.ouvrir_playlist(1)
    g.appui("X")
    attendre(lambda: L._contexte() == P2 and L._joue())
    g.ouvrir_playlist(0)
    g.appui("X", apres=0)
    g.dans_la_boucle(lambda: L._nouveaux_reglages({"playlists": [P2]}))
    faux.regler(playlists=[P2])
    ok = attendre(lambda: L.sursis is not None, 7)
    time.sleep(0.5)
    g.verifier("Playlist retirée pendant que le titre démarre : il est joué quand même jusqu'au bout",
               ok and L._joue() and L._contexte() == P1 and L.ecran == "lecture")


# Nom affiché des playlists

def essai_nom_affiche(g):
    faux = FauxGitHub()
    # Le vrai nom Spotify de toutes les playlists d'essai est « Spotify (essai) ».
    (g.local / "signaux.jsonl").write_text("".join(json.dumps(
        {"moment": "2026-12-20T10:00:00", "jour": "2026-12-20", "signal": "complete", "titre": titre, "nom": "x",
         "playlist": playlist}) + "\n" for titre, playlist in (
             (TITRES_SPOTIFY[3], "Spotify (essai)"), ("spotify:track:parti", "Spotify (essai)"),
             (TITRES_SPOTIFY[2], "Ancien nom"), ("spotify:track:parti", "Playlist partie"), ("spotify:track:parti", None))))
    faux.regler(playlists=[P1, P2, P3])
    L = lecteur(g, faux, playlists=[P1, P2, P3])
    jouer(g, faux, L, 20000)
    g.dans_la_boucle(lambda: L._aime(True, TITRES_SPOTIFY[1], "Titre 2", P1))
    g.appui("Y")
    g.choisir_titre(2)
    avis, signaux, commandes = dict(L.avis), len(L.signaux.evenements), len(L.soloist.commandes)

    def noms():
        return [p["nom"] for p in L.playlists]
    faux.regler(playlists=[P3, {"adresse": P2, "nom": "Deux"}, {"adresse": P1, "nom": "Mes chansons"}])
    ok = attendre(lambda: uris(L) == [P3, P2, P1] and noms() == ["Spotify (essai)", "Deux", "Mes chansons"], 5)
    time.sleep(1.0)
    g.verifier("Nom et ordre changés pendant l'écoute : affichés seuls, la musique n'est pas touchée",
               ok and L._joue() and L._item_uri() == TITRES_SPOTIFY[0] and L.sursis is None
               and len(L.soloist.commandes) == commandes and not L.demarrages[1:], str(noms()))
    g.verifier("Elle reste sur la même playlist et le même titre, même si la playlist a changé de place",
               L.ecran == "titres" and L.playlists[L.ouverte]["uri"] == P1 and L.sel_titre == 2)
    g.verifier("Ni les cœurs ni les signaux ne changent", L.avis == avis and len(L.signaux.evenements) == signaux)
    g.appui("Y")
    faux.regler(playlists=[{"adresse": P1, "nom": "Un"}, {"adresse": P3, "nom": "Trois"}, {"adresse": P2, "nom": "Deux"}])
    ok = attendre(lambda: noms() == ["Un", "Trois", "Deux"], 5)
    g.verifier("Écran des playlists : sa sélection suit la playlist, pas la place", ok and L.playlists[L.sel_playlist]["uri"] == P1)
    etat = L.etat_pour_parents()
    texte = en_texte(etat)
    g.verifier("L'état donne le nom affiché partout (lecture, avis, anciens signaux), jamais celui de Spotify",
               "Spotify (essai)" not in texte and etat["lecture"]["playlist"] == "Un" and etat["avis"][0]["playlist"] in ("Un", "Deux", "Trois")
               and etat["reglages"]["appliques"]["playlists"][0] == {"adresse": P1, "nom": "Un"})
    g.verifier("Playlist qui n'existe plus : son ancien nom n'est pas dans l'état",
               "Ancien nom" not in texte and "Playlist partie" not in texte
               and [ev.get("playlist") for ev in etat["signaux"]][:2] == [None, None], str([ev.get("playlist") for ev in etat["signaux"]]))
    faux.regler(playlists=[{"adresse": P1, "nom": "x" * 61}, P3, {"adresse": P2, "nom": "Deux"}])
    ok = attendre(lambda: noms() == ["Spotify (essai)", "Spotify (essai)", "Deux"], 5)
    refuses = (L.etat_pour_parents() or {})["reglages"]["refuses"]
    g.verifier("Nom faux ou enlevé : le nom de Spotify revient, la playlist reste, le nom faux est signalé",
               ok and uris(L) == [P1, P3, P2] and len(refuses) == 1 and "n° 1" in refuses[0]["raison"] and L._joue(), str(refuses))
    vite = L.biblio.charger_playlist
    L.biblio.charger_playlist = lambda uri: (time.sleep(2), vite(uri))[1]
    faux.regler(playlists=[P1, {"adresse": P3, "nom": "Trois"}, P2])
    ok = attendre(lambda: noms() == ["Spotify (essai)", "Trois", "Spotify (essai)"], 1.5)
    faux.regler(playlists=[P1, P3, {"adresse": P2, "nom": "Deux"}])
    g.verifier("Spotify lent : le nom change quand même tout de suite, sans attendre la relecture",
               ok and attendre(lambda: noms() == ["Spotify (essai)", "Spotify (essai)", "Deux"], 1.5), str(noms()))
    L.arreter()
    faux.action = lambda methode, chemin: (500, {})
    L2 = lecteur(g, faux, playlists=[P1, P2, P3])
    g.verifier("Redémarrage sans GitHub : le nom affiché est toujours là", [p["nom"] for p in L2.playlists][2] == "Deux")


# Un podcast en http, puis en https

def essai_podcast_https(g):
    faux = FauxPodcast("https3e", "Histoires en http")
    for k in (1, 2):
        faux.ajouter(k)
    faux.publier()
    http_, https = faux.url, faux.url.replace("http://", "https://")
    pod = g.podcasts()
    pod._ouvrir = lambda url: podcasts.Podcasts._ouvrir(pod, url.replace("https://", "http://"))    # le serveur d'essai n'a pas https
    pod.reglages = lambda: ([http_], 5)
    pod.verifier()
    avant = g.liste()
    coeur = avant[0]["titres"][1]["uri"]
    telecharges = sum(faux.serveur.compte(ep["chemin"]) for ep in faux.episodes)
    pod.reglages = lambda: ([https], 5)
    trop_tot = pod.verifier()
    g.horloge.t += podcasts.VERIFIER + 60
    faux.ajouter(3)
    faux.publier()
    pod.verifier()
    apres = g.liste()
    manif = json.loads((g.musique / "Histoires en http" / ".podcast.json").read_text())
    g.verifier("Podcast passé de http à https : même dossier, aucun double, aucun épisode téléchargé deux fois",
               len(avant) == len(apres) == 1 and avant[0]["uri"] == apres[0]["uri"] and len(apres[0]["titres"]) == 3
               and sum(faux.serveur.compte(ep["chemin"]) for ep in faux.episodes[:2]) == telecharges, str([p["nom"] for p in apres]))
    g.verifier("Ses épisodes gardent leur adresse (donc leurs cœurs), et celle du podcast est mise à jour",
               coeur in [t["uri"] for t in apres[0]["titres"]] and manif["flux"] == https and trop_tot == 0)
    # Deux dossiers déjà créés par une ancienne version : chacun garde le sien.
    double = g.musique / "Histoires en http (2)"
    double.mkdir()
    (double / ".podcast.json").write_text(json.dumps({"flux": http_, "episodes": {}}))
    g.verifier("Deux dossiers déjà là (http et https) : l'adresse exacte passe avant",
               pod._trouver(http_)[0] == double and pod._trouver(https)[0].name == "Histoires en http"
               and pod._trouver(https + "?autre") is None)


# Veille et mode configuration

def essai_veille(g):
    faux = FauxGitHub()
    faux.regler(playlists=[P1, P2])
    w = wifi.WifiSimule(delai_connexion=0.3)
    coupures = []
    vraie = w.couper
    w.couper = lambda: (coupures.append(time.monotonic()), vraie())[1]
    L = lecteur(g, faux, wifi_simule=w)
    attendre(lambda: faux.etat() is not None, 5)
    n = len(faux.depots)
    g.dans_la_boucle(L._mettre_en_veille)
    attendre(lambda: coupures, 5)
    g.verifier("Veille : un dernier dépôt, puis le Wi-Fi est coupé juste après",
               len(faux.depots) == n + 1 and faux.etat()["veille"] is True and faux.depots[-1][0] <= coupures[0] < faux.depots[-1][0] + 0.5)
    n = len(faux.demandes)
    time.sleep(1.5)
    g.verifier("Pendant la veille : aucune demande", len(faux.demandes) == n and L.ecran == "veille")
    faux.regler(playlists=[P2])
    g.dans_la_boucle(L._reveiller)
    g.verifier("Au réveil, les réglages sont relus dès que le Wi-Fi revient", attendre(lambda: uris(L) == [P2], 4))
    attendre(lambda: faux.etat()["veille"] is False, 6)

    coupures.clear()
    L.echange._depot._connexion = lambda: http.client.HTTPConnection("127.0.0.1", faux.port, timeout=2.5)
    faux.action = lambda methode, chemin: "muet"
    t = time.monotonic()
    g.dans_la_boucle(L._mettre_en_veille)
    noir = time.monotonic() - t
    attendre(lambda: coupures, 5)
    g.verifier("GitHub muet : la veille est immédiate, et le Wi-Fi est coupé après l'attente maximale (1 s ici, 8 s en vrai)",
               noir < 0.3 and L.ecran == "veille" and not L.allume and coupures and coupures[0] - t < 1.4, f"{coupures[0] - t:.2f} s" if coupures else "")
    faux.action = lambda methode, chemin: None
    time.sleep(3)
    g.dans_la_boucle(L._reveiller)
    attendre(lambda: L.wifi.connecte() and L.ecran == "playlists", 3)
    time.sleep(0.5)
    g.dans_la_boucle(L._entrer_configuration)
    time.sleep(1.2)                     # une demande déjà partie peut se terminer
    n = len(faux.demandes)
    time.sleep(1.5)
    g.verifier("Mode configuration : aucune demande", len(faux.demandes) == n and L.ecran == "config")
    g.appui("Y")
    g.verifier("Mode configuration terminé : les lectures reprennent", attendre(lambda: len(faux.demandes) > n, 4) and L.ecran != "config")
    g.dans_la_boucle(lambda: setattr(L, "hors_ligne_force", True))
    time.sleep(1.2)
    n = len(faux.demandes)
    g.dans_la_boucle(L._mettre_en_veille)
    g.verifier("Sans Internet : aucune demande, et la veille n'attend pas",
               attendre(lambda: not L.wifi.allume, 0.6) and len(faux.demandes) == n)


# Contenu de l'état

def essai_etat(g):
    g.creer_musique()
    faux = FauxGitHub()
    (g.local / "journal.jsonl").write_text("".join(json.dumps(
        {"moment": f"2026-12-{1 + k // 60:02d}T10:{k % 60:02d}:00", "avis": "aime", "titre": f"spotify:track:avis{k}",
         "nom": f"Avis {k} " + "é" * 60, "playlist": P1}) + "\n" for k in range(300)))
    (g.local / "signaux.jsonl").write_text("".join(json.dumps(
        {"moment": f"2026-12-20T10:{k % 60:02d}:00", "jour": "2026-12-20", "signal": "passe", "titre": f"spotify:track:s{k}",
         "nom": f"Signal {k} " + "é" * 60, "playlist": "Essai", "entendu_s": 5.0}) + "\n" for k in range(3000)))
    depot.ecrire_cle(g.local, DEPOT, CLE)
    L = g.lecteur(g.cfg(playlists=[P1], podcasts=["https://exemple.test/flux?code=PERSONNEL"], nom_appareil="NOM_APPAREIL"),
                  avant_demarrage=lambda L: (setattr(L.echange, "connexion", faux.connexion), setattr(L.podcasts, "demarrer", lambda: None)))
    etat = L.etat_pour_parents()
    texte = en_texte(etat)
    attendu = {"format", "appareil", "veille", "lecture", "volume", "spotify", "reglages", "avis", "signaux", "suggestions",
               "place_libre_go", "versions", "derniere_erreur"}
    g.verifier("L'état contient ce qui est prévu, et rien d'autre", set(etat) == attendu and "date" in json.loads(texte), str(set(etat) ^ attendu))
    g.verifier(f"L'état reste petit : {SIGNAUX_MAX} signaux, 100 avis, les plus récents d'abord",
               len(etat["signaux"]) == SIGNAUX_MAX and etat["signaux"][0]["titre"] == "spotify:track:s2999" and len(etat["avis"]) == 100
               and etat["avis"][0]["titre"] == "spotify:track:avis299" and len(texte.encode()) <= TAILLE_MAX, f"{len(texte.encode())} octets")
    gros = Etat("simulateur", g.local, g.musique).construire(
        {"veille": False, "lecture": None, "volume": 1, "spotify": {}, "reglages": {"podcasts": []}, "erreur": None,
         "avis": [{"nom": "x" * 3000}] * 100, "signaux": [{"nom": "x" * 3000}] * 30}, [{"nom": "x" * 3000}] * 30, [])
    g.verifier("Même avec des noms très longs, il ne dépasse pas 60 Ko", len(en_texte(gros).encode()) <= TAILLE_MAX and gros["avis"])
    interdits = [CLE, "github_pat", DEPOT, "NOM_APPAREIL", "PERSONNEL", str(g.local), str(Path.home()), "Hôtel de la Plage"]
    resume = json.dumps(L.resume(), ensure_ascii=False)
    g.verifier("Jamais de clé, d'adresse du dépôt, de réseau, de dossier du compte ni de code personnel d'un podcast",
               not [x for x in interdits if x in texte], str([x[:12] for x in interdits if x in texte]))
    g.verifier("La clé et l'adresse du dépôt ne sont pas non plus dans /etat", CLE not in resume and DEPOT not in resume)
    g.dans_la_boucle(lambda: L._jouer_local(1, 0))
    a = L.etat_pour_parents()
    time.sleep(1.2)
    b = L.etat_pour_parents()
    g.verifier("Fichier hors ligne en cours : son titre et sa playlist ; l'état ne bouge pas pendant l'écoute",
               a["lecture"] == {"titre": "local:Fichiers 1/01 - Premier.m4a", "nom": "Premier", "playlist": "Fichiers 1",
                                "etat": "lecture", "source": "local"} and a == b, str(a["lecture"]))
    L._noter_erreur("essai")
    premiere = dict(L.derniere_erreur, depuis="avant")
    L.derniere_erreur = dict(premiere)
    L._noter_erreur("essai")
    g.verifier("La même erreur qui revient ne crée pas un nouveau dépôt", L.derniere_erreur == premiere)
    g.dans_la_boucle(lambda: L._aime(True, "spotify:track:avis299", "Avis 299", P1))
    g.dans_la_boucle(lambda: L._aime(False, "spotify:track:neuf", "Neuf", P1))
    avis = L.etat_pour_parents()["avis"]
    g.verifier("Un avis retiré disparaît de l'état, un nouveau arrive en premier",
               avis[0]["titre"] == "spotify:track:neuf" and avis[0]["avis"] == "naime_pas"
               and all(x["titre"] != "spotify:track:avis299" for x in avis))
    racine = g.local / "code"
    (racine / "lecteur").mkdir(parents=True)
    (racine / "lecteur" / "version.txt").write_text("1a2b3c4 2026-12-23\n")
    archive = version_code(racine)
    (racine / "lecteur" / "version.txt").write_text("$Format:%h %cs$\n")
    vide = version_code(racine)
    (racine / ".git").mkdir()
    (racine / ".git" / "HEAD").write_text("ref: refs/heads/essai\n")
    (racine / ".git" / "packed-refs").write_text("# pack\n1234567890abcdef refs/heads/essai\n")
    g.verifier("Version du code : celle de l'archive sur le Pi, celle de Git sur le Mac",
               (archive, vide, version_code(racine)) == ("1a2b3c4 2026-12-23", None, "1234567"), str((archive, vide, version_code(racine))))


ESSAIS = [essai_reglages, essai_lecture, essai_depot, essai_refus, essai_certificat, essai_cle, essai_reglages_en_direct,
          essai_nom_affiche, essai_podcast_https, essai_playlist_retiree, essai_retiree_en_pause, essai_retiree_puis_remise, essai_retiree_cas_rares, essai_veille, essai_etat]


def controles_de_fin():
    """Sur toutes les demandes de tous les groupes, et sur tout ce qui a été affiché."""
    demandes = [d for f in FAUX for d in f.demandes]
    ecrites = [d for d in demandes if d["methode"] != "GET"]
    mauvaises = [d["chemin"] for d in ecrites
                 if not (d["methode"] == "PUT" and re.fullmatch(rf"/repos/{DEPOT}/contents/etat-(lecteur|simulateur)\.json", d["chemin"])
                         and d["corps"]["branch"] == "etat")
                 and not (d["methode"] == "POST" and re.search(r"/git/(trees|commits|refs)$", d["chemin"]))]
    affiche = "\n".join(MESSAGES)
    controles = [
        (f"{len(ecrites)} écritures : seulement l'état, sur la branche « etat », jamais main ni reglages.json",
         ecrites and not mauvaises and all(d["corps"]["ref"] == "refs/heads/etat" for d in ecrites if d["chemin"].endswith("/git/refs"))),
        (f"{len(demandes)} demandes : la clé seulement dans l'en-tête prévu, jamais dans l'adresse ni le contenu",
         all("github_pat" not in d["chemin"] + json.dumps(d["corps"]) and (d["cle"] or "").startswith("Bearer github_pat_")
             and d["agent"] == "lecteur-musique" for d in demandes)),
        (f"{len(MESSAGES)} messages affichés : la clé et l'adresse du dépôt dans aucun",
         MESSAGES and "github_pat_F" not in affiche and "github_pat_A" not in affiche and DEPOT not in affiche)]
    print("\n-- ensemble")
    for nom, ok in controles:
        print(("OK     " if ok else "ECHEC  ") + nom)
    return all(ok for _, ok in controles)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bavard", action="store_true")
    parser.add_argument("--seul", help="nom d'un groupe d'essais")
    args = parser.parse_args()

    def garder(*morceaux, **options):
        MESSAGES.append(" ".join(map(str, morceaux)))
        if args.bavard:
            print(*morceaux, **options)
    communs.preparer(bavard=True)
    for module in (app, echange, podcasts, wifi, configuration):
        module.print = garder
    echange.traceback.print_exc = lambda: communs.ERREURS.append(repr(sys.exc_info()[1]))
    # Durées raccourcies : une minute devient 0,3 s, cinq minutes 2 s.
    echange.PAS, echange.LECTURE, echange.DEPOT, echange.EXAMEN, echange.DEMARRAGE = 0.05, 0.3, 2.0, 0.2, 0.3
    app.DERNIER_DEPOT = 1.0
    wifi.WifiSimule.PORT_PAGE = 0       # un port libre : plusieurs séries peuvent tourner en même temps
    echange.ESPACER_PANNE = (0.5, 4.0)
    code = communs.lancer([e for e in ESSAIS if args.seul in (None, e.__name__.removeprefix("essai_"))])
    if args.seul:
        return code
    return code if controles_de_fin() else 1


if __name__ == "__main__":
    sys.exit(main())

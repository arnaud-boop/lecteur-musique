"""Étape 3e : essais automatiques de l'échange avec le dépôt privé et des podcasts retirés.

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
from datetime import datetime
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import essais_communs as communs
from essais_communs import TITRES_SPOTIFY, FauxPodcast, ServeurHTTP, attendre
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
        self.decalage = 0       # secondes ajoutées à l'heure donnée par GitHub. None : pas d'heure
        faux = self

        class Requete(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def date_time_string(self, timestamp=None):
                return "" if faux.decalage is None else formatdate(time.time() + faux.decalage, usegmt=True)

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

        self.serveur = ServeurHTTP(("127.0.0.1", 0), Requete)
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


class Temps:
    """Le module time, avec une avance propre à chaque fil : des heures passent pour un seul groupe
    d'essais. L'horloge du lecteur (time.time) n'avance pas avec : elle est fausse, comme sur un Pi."""

    def __init__(self):
        self.fil = threading.local()

    def monotonic(self):
        return time.monotonic() + getattr(self.fil, "avance", 0)

    def __getattr__(self, nom):
        return getattr(time, nom)


class Parent:
    """Un Echange sans lecteur : l'état est un dictionnaire, les réglages reçus une liste."""

    def __init__(self, g, faux, appareil="simulateur", cle=CLE):
        self.faux, self.contenu, self.recus, self.en_ligne = faux, {"volume": 30}, [], True
        self.place = (True, True)       # réglages appliqués, playlists relues
        if cle:
            depot.ecrire_cle(g.local, DEPOT, cle)
        self.e = echange.Echange(g.local, appareil, self.etat, self.recus.append,
                                 lambda: self.en_ligne, lambda: self.place, connexion=faux.connexion)

    def etat(self):
        """Comme le lecteur : la version de reglages.json et les refus sont dans l'état."""
        lue = {"version": self.e.version, "refuses": self.e.refuses}
        return {**self.contenu, **({"reglages": lue} if self.e.version else {})}

    def lire(self):
        """Fait la lecture comme si une minute était passée, sans dépôt : le lecteur n'a encore rien appliqué."""
        self.e._prochaine_lecture, self.e._prochain_examen = 0.0, time.monotonic() + 99
        place, self.place = self.place, (False, False)
        self.e.tour()
        self.place = place

    def deposer(self, attendre_5_min=True):
        """Regarde l'état comme si c'était l'heure, sans lecture. Sinon, seulement ce qui est permis avant l'heure."""
        self.e._prochaine_lecture, self.e._prochain_examen = time.monotonic() + 99, 0.0
        if attendre_5_min:
            self.e._prochain_depot = self.e._pause_depot = 0.0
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

    version = "0a" * 20
    reglages.garder(g.local, {"volume_max": 60}, [{"reglage": "volume", "raison": "essai"}], '"e"', version)
    lu = reglages.charger(g.local)
    reglages.garder(g.local, {"volume_max": 60}, [], '"e"', version)
    lu2 = reglages.charger(g.local)
    reglages.garder(g.local, {"volume_max": 60}, [], '"e"', None)       # gardé par une ancienne version du lecteur
    g.verifier("Copie locale : relue telle quelle, sans l'etag s'il y avait un refus ou si l'empreinte manque",
               lu == {"valeurs": {"volume_max": 60}, "refuses": [{"reglage": "volume", "raison": "essai"}], "etag": None,
                      "version": version}
               and lu2 == {"valeurs": {"volume_max": 60}, "refuses": [], "etag": '"e"', "version": version}
               and reglages.charger(g.local)["etag"] is None)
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


def essai_cas_communs(g):
    """La même liste sert à outils/essai_site.mjs : le site et le lecteur ont les mêmes contrôles."""
    cas = json.loads((Path(__file__).parent / "cas_reglages.json").read_text(encoding="utf-8"))
    rates = []
    for c in cas:
        bons, refuses = reglages.controler(c["valeurs"])
        if [bons, [[r["reglage"], r["raison"]] for r in refuses]] != [c["bons"], c["refuses"]]:
            rates.append(c["nom"])
    g.verifier(f"Liste commune avec le site : {len(cas)} cas, mêmes réglages acceptés, mêmes raisons", len(cas) > 100 and not rates, str(rates))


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
    faux.decalage = 5 * 3600                # l'horloge du lecteur a 5 h de retard
    p.contenu["volume"] = 45
    p.deposer()
    faux.decalage = 0
    ecart = datetime.fromisoformat(faux.etat()["date"]).timestamp() - time.time()
    g.verifier("La date de l'état vient de GitHub, même si l'horloge du lecteur est fausse", abs(ecart - 5 * 3600) < 5, str(ecart))
    p.contenu["volume"] = 40
    p.deposer()
    del faux.depots[-2:]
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


# Rien ne change : l'état est déposé quand même après 30 min

def essai_rappel(g):
    faux = FauxGitHub()
    faux.regler(volume_max=80)
    fil = echange.time.fil
    fil.avance = 0

    def passer(p, minutes, saut=0):
        """Le lecteur regarde toutes les 30 s. Renvoie le nombre de dépôts."""
        n = len(faux.depots)
        for _ in range(round(minutes * 2)):
            fil.avance += 30
            if faux.decalage is not None:
                faux.decalage += 30 + saut
            p.e.tour()
        return len(faux.depots) - n

    def rallumer(p, eteint):
        """Le lecteur est resté éteint. Au démarrage, son compteur repart et son horloge est fausse."""
        faux.decalage += eteint * 60
        fil.avance = 0
        p2 = Parent(g, faux)
        p2.contenu = dict(p.contenu)
        return p2

    def age():
        """Minutes depuis la date du dernier état, à l'heure de GitHub."""
        return (time.time() + faux.decalage - datetime.fromisoformat(faux.etat()["date"]).timestamp()) / 60

    p = Parent(g, faux)
    premier = passer(p, 2)
    n, ages = len(faux.depots), []
    for _ in range(185 * 2):
        passer(p, 0.5)
        ages.append(age())
    lus = [json.loads(d[3]) for d in faux.depots[n - 1:]]
    dates = [datetime.fromisoformat(x.pop("date")).timestamp() for x in lus]
    ecarts = [round((b - a) / 60, 1) for a, b in zip(dates, dates[1:])]
    g.verifier("Éveillé 3 h sans rien changer : le même état est déposé toutes les 30 min, pas plus",
               premier == 1 and len(ecarts) == 6 and all(30 <= e <= 31 for e in ecarts) and all(x == lus[0] for x in lus), str(ecarts))
    g.verifier("Son âge reste loin des 45 min du site", max(ages) < 31.5, f"{max(ages):.1f} min")

    passer(p, 30 - age() + 1)
    passer(p, 15)
    p.contenu["volume"] = 35
    change = passer(p, 1)
    calme = passer(p, 28)
    g.verifier("Un changement dépose l'état, et les 30 min repartent de là", (change, calme, passer(p, 3)) == (1, 0, 1))

    p.contenu["veille"] = True
    p.e.veille()
    p.e.tour()
    n, d = len(faux.depots), len(faux.demandes)
    passer(p, 10 * 60)
    g.verifier("Veille de 10 h : aucun dépôt ni aucune demande, le dernier état dit « veille »",
               len(faux.depots) == n and len(faux.demandes) == d and faux.etat()["veille"] is True)
    p.contenu["veille"] = False
    p.e.reprendre()
    g.verifier("Au réveil : un seul dépôt", passer(p, 5) == 1 and faux.etat()["veille"] is False)

    p = rallumer(p, eteint=10)
    court = passer(p, 10), passer(p, 12)
    p = rallumer(p, eteint=180)
    long = passer(p, 3), age() < 3, passer(p, 20)
    g.verifier("Rallumé dans le même état : après 10 min, rien avant les 30 min ; après 3 h, un seul dépôt tout de suite",
               court == (0, 1) and long == (1, True, 0), f"{court} {long}")
    suivi = g.local / echange.FICHIER_SUIVI
    suivi.write_text(json.dumps({k: v for k, v in json.loads(suivi.read_text()).items() if k != "heure"}))
    p = rallumer(p, eteint=0)
    g.verifier("Suivi écrit par une version d'avant, sans l'heure : un dépôt, puis toutes les 30 min", (passer(p, 5), passer(p, 20)) == (1, 0))

    passer(p, 30 - age() + 1)
    saute = passer(p, 40, saut=3600)
    ensuite = passer(p, 3)
    garde, faux.decalage = faux.decalage, None
    sans = passer(p, 40)
    faux.decalage = garde + 40 * 60
    g.verifier("Heure pas sûre, ou pas donnée par GitHub : rien ; dès qu'elle est sûre : un dépôt",
               (saute, ensuite, sans, passer(p, 3)) == (0, 1, 0, 1), f"{saute} {ensuite} {sans}")

    passer(p, 29 - age())
    n, puts = len(faux.depots), faux.nombre("PUT")
    faux.action = lambda methode, chemin: (503, {}) if methode == "PUT" else None
    passer(p, 1.5)
    for _ in range(20):
        p.e.tour()
    essais = faux.nombre("PUT") - puts
    pause = p.e._pause_depot > echange.time.monotonic()
    faux.action = lambda methode, chemin: "couper après" if methode == "PUT" else None
    passer(p, 0.5)
    recu = len(faux.depots) - n
    faux.action = lambda methode, chemin: None
    g.verifier("Dépôt raté : l'attente prévue, sans essai en plus. Reçu mais réponse perdue : reconnu, pas déposé deux fois",
               essais in (1, 2) and pause and recu == 1 and passer(p, 28) == 0 and passer(p, 3) == 1, f"{essais} {pause} {recu}")
    p.en_ligne = False
    d = len(faux.demandes)
    g.verifier("Sans Internet : aucune demande", passer(p, 60) == 0 and len(faux.demandes) == d)


# Dépôt de l'état juste après de nouveaux réglages

def essai_reponse_rapide(g):
    faux = FauxGitHub()
    faux.regler(volume_max=80)
    p = Parent(g, faux)
    p.lire()
    p.deposer()

    def vite(fois=1):
        for _ in range(fois):
            p.deposer(attendre_5_min=False)

    def dit(nombre):
        """Autant de dépôts depuis le début, et le dernier parle bien du fichier d'aujourd'hui."""
        reglages_dits = faux.etat()["reglages"]
        return len(faux.depots) == nombre and reglages_dits["version"] == faux.sha(faux.branches["main"]["reglages.json"])
    premier = dit(1)
    p.contenu["volume"] = 31
    vite(3)
    calme = len(faux.depots) == 1
    faux.regler(volume_max=70)
    p.lire()
    avant = len(faux.depots)
    vite(4)
    g.verifier("Nouveaux réglages : un dépôt tout de suite, sans attendre les 5 min, et un seul",
               premier and calme and avant == 1 and dit(2) and faux.etat()["volume"] == 31)
    p.contenu["volume"] = 32
    reste = p.e._prochain_depot - time.monotonic()
    vite(3)
    pas = len(faux.depots) == 2
    p.deposer()
    g.verifier("Les 5 min comptent depuis ce dépôt : un autre changement attend",
               pas and echange.DEPOT - 0.5 < reste <= echange.DEPOT and len(faux.depots) == 3)
    faux.regler(volume_max=999, volume=20)
    p.lire()
    vite(3)
    refuse = dit(4) and [r["reglage"] for r in faux.etat()["reglages"]["refuses"]] == ["volume_max"]
    faux.branches["main"]["reglages.json"] = b'{"volume": '
    p.lire()
    vite(3)
    g.verifier("Réglage refusé, ou fichier abîmé : dit aussi vite, une seule fois",
               refuse and dit(5) and faux.etat()["reglages"]["refuses"][0]["reglage"] == "reglages.json")
    for k in range(5):
        faux.regler(volume_max=50 + k)
        p.lire()
        vite(3)
    un_par_un = dit(10)
    for k in range(5):
        faux.regler(volume_max=60 + k)
    p.lire()
    vite(3)
    g.verifier("Cinq enregistrements de suite : un dépôt par version lue ; cinq dans la même minute : un seul", un_par_un and dit(11))
    faux.regler(volume_max=64)          # la même version : GitHub peut oublier de répondre 304
    p.e._etag = None
    p.contenu["volume"] = 33
    p.lire()
    vite(3)
    g.verifier("Fichier relu sans changement : aucun dépôt en plus", len(faux.depots) == 11 and faux.demandes[-1]["etag"] is None)

    # Pas encore appliqué, ou titres pas encore lus
    faux.regler(volume_max=70)
    p.lire()
    p.place = (False, False)
    p.e._prochain_depot = 0.0           # même si les 5 min sont passées : un seul dépôt, quand tout est en place
    vite(3)
    p.place = (False, True)
    vite(3)
    attend = len(faux.depots) == 11
    p.place = (True, False)
    vite(3)
    titres = len(faux.depots) == 11 and 0 < p.e._patience - time.monotonic() <= echange.RELECTURE
    p.e._patience = time.monotonic()
    vite(3)
    g.verifier("Il part après l'application, puis attend les titres un court moment seulement", attend and titres and dit(12))
    faux.regler(volume_max=71)
    p.lire()
    p.place = (False, False)
    p.contenu["volume"] = 34
    p.e._nouveaux -= 2 * echange.LECTURE
    p.deposer()
    normal = len(faux.depots) == 13 and p.e._nouveaux is not None
    p.place = (True, True)
    p.contenu["volume"] = 35
    vite(3)
    g.verifier("Réglages jamais appliqués : l'état normal n'est pas bloqué, et ils sont dits plus tard", normal and dit(14))

    # Panne juste après l'application
    faux.regler(volume_max=72)
    p.lire()
    faux.action = lambda methode, chemin: (500, {}) if methode == "PUT" else None
    vite()
    faux.action = lambda methode, chemin: None
    n = faux.nombre()
    vite(3)
    attend = faux.nombre() == n and len(faux.depots) == 14 and p.e._pause_depot > time.monotonic()
    p.e._pause_depot = 0.0
    vite(3)
    panne = attend and dit(15)
    faux.regler(volume_max=73)
    p.lire()
    faux.action = lambda methode, chemin: (403, {"Retry-After": "90"}) if methode == "PUT" else None
    vite()
    faux.action = lambda methode, chemin: None
    n = faux.nombre()
    vite(3)
    limite = faux.nombre() == n and p.e._attendre_jusqua - time.monotonic() > 80
    p.e._attendre_jusqua = p.e._prochaine_lecture = 0.0
    faux.action = lambda methode, chemin: (403, {"Retry-After": "90"}) if "reglages.json" in chemin else None
    p.e.tour()                          # la limite est dite à la lecture : pas de dépôt dans le même tour
    faux.action = lambda methode, chemin: None
    limite = limite and faux.nombre() == n + 1 and len(faux.depots) == 15
    p.e._attendre_jusqua = 0.0
    vite(3)
    limite = limite and dit(16)
    faux.regler(volume_max=74)
    p.lire()
    faux.action = lambda methode, chemin: (403, {}) if methode == "PUT" else None
    vite()
    faux.action = lambda methode, chemin: None
    vite(3)
    refus = len(faux.depots) == 16 and p.e._pause_depot - time.monotonic() > 290
    p.e._pause_depot = 0.0
    vite(3)
    g.verifier("GitHub en panne, limite ou refus juste après l'application : les attentes habituelles passent avant, puis un seul dépôt",
               panne and limite and refus and dit(17), str((panne, limite, refus, len(faux.depots))))
    faux.regler(volume_max=75)
    p.lire()
    faux.action = lambda methode, chemin: "couper après" if methode == "PUT" else None
    vite()
    faux.action = lambda methode, chemin: None
    p.e._pause_depot = 0.0
    p.contenu["volume"] = 36
    vite(4)
    g.verifier("Réponse perdue : le dépôt est reconnu, pas envoyé deux fois", dit(18) and faux.etat()["volume"] == 35 and p.e._nouveaux is None)

    # Redémarrage
    def redemarrer():
        q = Parent(g, faux)
        q.contenu = {"volume": 50 + len(faux.depots)}
        return q
    p = redemarrer()
    p.lire()
    vite(3)
    rien = len(faux.depots) == 18
    faux.regler(volume_max=76)
    p.lire()
    p = redemarrer()                    # arrêt entre la lecture et le dépôt
    vite(3)
    coupe = dit(19)
    p = redemarrer()
    p.lire()
    vite(3)
    suivi = json.loads((g.local / echange.FICHIER_SUIVI).read_text())
    del suivi["version"]                # fichier écrit par la version d'avant
    (g.local / echange.FICHIER_SUIVI).write_text(json.dumps(suivi))
    p = redemarrer()
    vite(3)
    g.verifier("Redémarrage, même version : aucun dépôt en plus. Arrêt juste avant de répondre : il répond après, une fois",
               rien and coupe and dit(19))

    # Veille et mode configuration
    faux.regler(volume_max=77)
    p.lire()
    p.e.veille()
    p.e.tour()
    dernier = dit(20)
    vite(3)
    p.e.reprendre()
    p.lire()
    p.contenu["volume"] = 1
    vite(3)
    veille = dernier and dit(20)
    faux.regler(volume_max=78)
    p.lire()
    p.e.suspendre()
    n = faux.nombre()
    vite(3)
    config = faux.nombre() == n
    p.e.reprendre()
    p.lire()
    vite(3)
    config = config and dit(21)
    faux.regler(volume_max=79)
    p.lire()
    p.place = (False, False)            # veille avant l'application : dit au réveil
    p.e.veille()
    p.e.tour()
    pas_encore = len(faux.depots) == 22 and p.e._nouveaux is not None
    p.e.reprendre()
    p.place = (True, True)
    p.contenu["volume"] = 2
    vite(3)
    g.verifier("Veille : le dernier dépôt suffit. Mode configuration : rien, puis la réponse ensuite",
               veille and config and pas_encore and dit(23), str((veille, config, pas_encore, len(faux.depots))))

    # Une clé réparée après un refus : essayée tout de suite
    faux.regler(volume_max=81)
    p.lire()
    faux.action = lambda methode, chemin: (403, {}) if methode == "PUT" else None
    vite()
    faux.action = lambda methode, chemin: None
    faux.cle = CLE2
    depot.ecrire_cle(g.local, DEPOT, CLE2)
    vite(3)
    g.verifier("Nouvelle clé après un refus d'écrire : l'état part sans attendre la fin de la pause", dit(24))


def essai_reponse_du_lecteur(g):
    """Un vrai lecteur, avec le faux GitHub. Les dépôts normaux sont arrêtés : seule la réponse aux réglages compte."""
    faux = FauxGitHub()
    faux.regler(playlists=[P1, P2])
    L = lecteur(g, faux, wifi_simule=wifi.WifiSimule(delai_connexion=0.3))
    attendre(lambda: faux.etat() is not None and L.echange._nouveaux is None, 5)
    L.echange._prochain_examen = float("inf")
    time.sleep(0.5)

    def reponse(n, delai=3):
        """Attend le dépôt n° n, puis vérifie qu'aucun autre ne suit."""
        vu = attendre(lambda: len(faux.depots) >= n, delai)
        time.sleep(0.8)
        return vu and len(faux.depots) == n and faux.etat()["reglages"]["version"] == faux.sha(faux.branches["main"]["reglages.json"])
    n = len(faux.depots)
    lente = L.biblio.charger_playlist
    L.biblio.charger_playlist = lambda uri: (time.sleep(0.15), lente(uri))[1]
    faux.regler(playlists=[P1, P2, P3], volume_max=60, veille_sans_musique=2)
    ok = reponse(n + 1)
    etat = faux.etat()
    g.verifier("Nouvelle playlist, volume, et un réglage refusé : une seule réponse, avec les titres de la playlist et le refus",
               ok and etat["reglages"]["appliques"]["playlists"] == [P1, P2, P3] and etat["reglages"]["appliques"]["volume_max"] == 60
               and etat["contenu"]["playlists"][2]["titres"] and [r["reglage"] for r in etat["reglages"]["refuses"]] == ["veille_sans_musique"],
               str(etat["contenu"]["playlists"][-1:]))
    L.biblio.charger_playlist = lente
    # Elle lance un titre : les playlists attendent la fin du lancement, la réponse aussi
    g.dans_la_boucle(lambda: setattr(L, "transition_jusqua", time.monotonic() + 1.5))
    faux.regler(playlists=[P1, P2], volume_max=60)
    time.sleep(1.2)
    attend = len(faux.depots) == n + 1 and L.cfg["playlists"] == [P1, P2, P3]
    g.verifier("Titre en train de démarrer : la réponse attend que les playlists soient vraiment changées",
               attend and reponse(n + 2) and faux.etat()["reglages"]["appliques"]["playlists"] == [P1, P2])
    faux.action = lambda methode, chemin: (500, {}) if methode == "PUT" else None
    faux.regler(playlists=[P1, P2], volume_max=70)
    attendre(lambda: L.cfg["volume_max"] == 70)
    time.sleep(0.3)
    faux.action = lambda methode, chemin: None
    g.verifier("GitHub en panne juste après l'application : le lecteur garde ses réglages, et répond au retour",
               L.cfg["volume_max"] == 70 and len(faux.depots) == n + 2 and reponse(n + 3, 5))
    g.dans_la_boucle(L._mettre_en_veille)
    attendre(lambda: not L.wifi.allume, 5)
    m = len(faux.depots)
    faux.regler(playlists=[P1, P2], volume_max=75)
    time.sleep(1.0)
    silence = m == n + 4 and len(faux.depots) == m and L.cfg["volume_max"] == 70
    g.dans_la_boucle(L._reveiller)
    g.verifier("Enregistré pendant la veille : rien avant le réveil, puis une seule réponse", silence and reponse(m + 1, 5) and L.cfg["volume_max"] == 75)
    L.arreter()
    m = len(faux.depots)
    L2 = lecteur(g, faux, playlists=[P1, P2])
    L2.echange._prochain_examen = float("inf")
    time.sleep(1.2)
    g.verifier("Lecteur redémarré, même fichier : aucun dépôt en plus", len(faux.depots) == m and L2.cfg["volume_max"] == 75)


def essai_spotify_pour_parents(g):
    """« Pas connecté » seulement quand le lecteur en est sûr, sinon rien (None)."""
    L = g.lecteur(g.cfg(playlists=[P1]), wifi.WifiSimule(delai_connexion=0.1))

    def dit(depuis=0):
        """Ce qu'il dirait si `depuis` secondes avaient passé."""
        def lire():
            L.sans_spotify_depuis -= depuis
            return L._instantane()[0]["spotify"]
        return L._demander(lire)
    long = app.SPOTIFY_SUR + 1

    def message(**ev):
        L.q.put(("soloist", ev))
        time.sleep(0.15)
    connecte = dit(long) == {"soloist": True, "connecte": True}
    message(type="auth_state", logged_in=False)
    juste_apres = dit()["connecte"]
    sur = dit(long)
    message(type="auth_state", logged_in=True)
    revenu = dit()["connecte"]
    message(type="_deconnecte")
    perdu, perdu_sur = dit()["connecte"], dit(long)
    g.verifier("Compte Spotify pas connecté, ou Soloist arrêté : dit après une minute seulement, retiré dès la connexion",
               connecte and juste_apres is None and sur == {"soloist": True, "connecte": False} and revenu is True
               and perdu is None and perdu_sur == {"soloist": False, "connecte": False}, str((juste_apres, sur, revenu, perdu, perdu_sur)))
    g.dans_la_boucle(L._mettre_en_veille)
    veille = dit()["connecte"]
    g.dans_la_boucle(L._reveiller)
    reveil, plus_tard = dit()["connecte"], dit(long)["connecte"]
    L.q.put(("reseau", False))
    L.q.put(("reseau", True))
    time.sleep(0.15)
    internet = dit()["connecte"]
    g.verifier("Réveil ou retour d'Internet : pas de fausse alerte, une nouvelle minute d'abord",
               veille is False and reveil is None and plus_tard is False and internet is None, str((veille, reveil, plus_tard, internet)))
    L.arreter()
    L2 = g.lecteur(g.cfg(playlists=[P1]), avant_demarrage=lambda L: setattr(L.soloist, "sur_evenement", lambda ev: None))
    debut = L2._demander(lambda: L2._instantane()[0]["spotify"])
    L2.sans_spotify_depuis -= long
    ensuite = L2._demander(lambda: L2._instantane()[0]["spotify"])
    g.verifier("Démarrage sans Soloist : il ne dit rien au début, puis « pas connecté »",
               debut == {"soloist": False, "connecte": None} and ensuite == {"soloist": False, "connecte": False}, str((debut, ensuite)))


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


# Podcast retiré, remis, renommé, déplacé

def en_https(pod):
    """Le serveur d'essai n'a pas https : les adresses https:// des réglages y mènent en http."""
    pod._ouvrir = lambda url: podcasts.Podcasts._ouvrir(pod, url.replace("https://", "http://"))


def faux_podcast(prefixe, titre, episodes=3):
    p = FauxPodcast(prefixe, titre)
    for k in range(1, episodes + 1):
        p.ajouter(k)
    p.publier()
    p.https = p.url.replace("http://", "https://")
    p.telecharges = lambda: sum(p.serveur.compte(ep["chemin"]) for ep in p.episodes)
    return p


def lecteur_podcasts(g, faux, **plus):
    g.creer_musique(["Fichiers 1"])
    depot.ecrire_cle(g.local, DEPOT, CLE)

    def avant_demarrage(L):
        L.echange.connexion = faux.connexion
        L.podcasts.demarrer = lambda: None      # l'essai fait lui-même les vérifications
        en_https(L.podcasts)
    return g.lecteur(g.cfg(playlists=[P1], **plus), avant_demarrage=avant_demarrage)


def noms(L):
    return [p["nom"] for p in L.playlists]


def essai_podcast_retire(g):
    faux = FauxGitHub()
    h, c = faux_podcast("retire-h", "Histoires"), faux_podcast("retire-c", "Contes")
    h.serveur.route("/retire-h/ancienne.xml", redirection=h.url)
    ancienne = h.https.replace("flux.xml", "ancienne.xml")
    faux.regler(playlists=[P1], podcasts=[h.https, c.https])
    L = lecteur_podcasts(g, faux)
    attendre(lambda: L.podcasts_recus)
    L.podcasts.verifier()
    ok = attendre(lambda: len(L.playlists) == 4)
    g.verifier("Ordre : playlists Spotify, podcasts dans l'ordre des parents, puis les autres dossiers",
               ok and noms(L) == ["Spotify (essai)", "Histoires", "Contes", "Fichiers 1"], str(noms(L)))
    g.ouvrir_playlist(1)
    g.appui("A", duree=1.2)                     # cœur sur le premier épisode
    g.appui("X")
    joue, coeur = L.local["uri"], dict(L.avis)
    faux.regler(playlists=[P1], podcasts=[c.https, {"flux": h.https, "nom": "Nos histoires"}, ancienne])
    ok = attendre(lambda: noms(L) == ["Spotify (essai)", "Contes", "Nos histoires", "Fichiers 1"])
    g.verifier("Podcast renommé et déplacé pendant l'écoute : visible tout de suite, l'épisode et le cœur restent",
               ok and g.joue_local() and L.local["uri"] == joue and L.avis == coeur
               and L.resume()["en_cours"]["nom"] == "Histoire 3" and L._vue_lecture_locale()["artistes"] == "Nos histoires", str(noms(L)))
    L.podcasts.verifier()
    etat = L.etat_pour_parents()
    contenu = etat["contenu"]
    g.verifier("L'état donne le nom et le nombre de titres de chaque playlist et podcast",
               contenu["playlists"] == [{"adresse": P1, "nom": "Spotify (essai)", "titres": 4, "erreur": None}]
               and contenu["podcasts"][:2] == [{"flux": c.https, "nom": "Contes", "episodes": 3, "erreur": None},
                                               {"flux": h.https, "nom": "Nos histoires", "episodes": 3, "erreur": None}], str(contenu))
    g.verifier("Deuxième adresse du même podcast (redirection) : non téléchargé, l'état dit lequel c'est",
               contenu["podcasts"][2] == {"flux": ancienne, "nom": None, "episodes": None, "erreur": "même podcast que « Nos histoires »"}
               and h.telecharges() == 3 and len(list(g.musique.iterdir())) == 3, str(contenu["podcasts"][2]))
    version = depot.empreinte_git(faux.branches["main"]["reglages.json"])
    g.verifier("L'état dit quelle version de reglages.json le lecteur a lue", etat["reglages"]["version"] == version)

    # Une liste refusée, un fichier abîmé ou absent ne retirent rien.
    rates = []
    for contenu in (b'{"podcasts": "x"}', b'{"podcasts": [3]}', b'{"podcasts": [', b"", b"[]", b"{}", None):
        if contenu is None:
            faux.branches["main"].pop("reglages.json")
        else:
            faux.branches["main"]["reglages.json"] = contenu
        n = faux.nombre("GET", "reglages.json")
        attendre(lambda: faux.nombre("GET", "reglages.json") >= n + 2)
        L.podcasts.verifier()
        if noms(L) != ["Spotify (essai)", "Contes", "Nos histoires", "Fichiers 1"] or L.sursis_local:
            rates.append(contenu)
    marques = [f for f in g.musique.glob("*/.podcast.json") if "retire" in json.loads(f.read_text())]
    g.verifier("Liste refusée, fichier abîmé, vide ou absent (7 cas) : aucun podcast n'est retiré", not rates and not marques, str(rates))

    # Retiré pendant l'écoute
    (g.musique / "Contes" / "Ajouté par les parents.m4a").touch()
    chemin = L.joueur.chemin
    faux.regler(playlists=[P1], podcasts=[])
    ok = attendre(lambda: noms(L) == ["Spotify (essai)", "Fichiers 1"])
    time.sleep(0.6)
    g.verifier("Podcast retiré pendant l'écoute : il disparaît, l'épisode continue avec son titre à l'écran",
               ok and g.joue_local() and L.local["uri"] == joue and L.ecran == "lecture" and L.sursis_local
               and L.resume()["en_cours"]["nom"] == "Histoire 3" and L.joueur.joue and L.joueur.chemin == chemin, str(noms(L)))
    L.podcasts.verifier()
    g.dans_la_boucle(L._recharger_playlists)
    ok = attendre(lambda: noms(L) == ["Spotify (essai)", "Contes", "Fichiers 1"])
    g.verifier("Fichier ajouté à la main dans le dossier d'un podcast retiré : il reste visible, seul",
               ok and [t["nom"] for t in L.playlists[1]["titres"]] == ["Ajouté par les parents"], str(noms(L)))
    g.dans_la_boucle(L._mettre_en_veille)
    g.dans_la_boucle(L._reveiller)
    pause = not g.joue_local() and L.ecran == "lecture"
    g.appui("X")
    g.verifier("Après une veille, X reprend l'épisode du podcast retiré", pause and g.joue_local() and L.local["uri"] == joue)
    g.eteindre()
    g.dans_la_boucle(lambda: L.joueur.aller(599.8))
    ok = attendre(lambda: L.local is None)
    time.sleep(0.6)
    g.verifier("À la fin de l'épisode : la musique s'arrête, écran des playlists, écran éteint s'il l'était",
               ok and not L._joue() and not L.joueur.joue and L.ecran == "playlists" and not L.allume and not L.sursis_local)
    g.dans_la_boucle(lambda: setattr(L, "allume", True))

    # Remis à temps
    faux.regler(playlists=[P1], podcasts=[{"flux": h.https, "nom": "Nos histoires"}, c.https])
    ok = attendre(lambda: noms(L) == ["Spotify (essai)", "Nos histoires", "Contes", "Fichiers 1"])
    L.podcasts.verifier()
    g.verifier("Remis avant 30 jours : il revient tout de suite avec ses fichiers et son cœur, sans rien télécharger",
               ok and h.telecharges() == c.telecharges() == 3 and len(L.playlists[1]["titres"]) == 3
               and L.avis.get(joue) == "aime" and not any("retire" in json.loads(f.read_text()) for f in g.musique.glob("*/.podcast.json")),
               f"{noms(L)} {h.telecharges()}")
    g.ouvrir_playlist(1)
    g.appui("X")
    faux.regler(playlists=[P1], podcasts=[c.https])
    attendre(lambda: L.sursis_local)
    faux.regler(playlists=[P1], podcasts=[c.https, h.https])
    ok = attendre(lambda: not L.sursis_local and noms(L)[2:3] == ["Histoires"])
    suivant = L.playlists[2]["titres"][1]["uri"]
    g.appui("B", duree=1.2)
    g.verifier("Remis avant la fin de l'épisode : rien ne s'arrête, l'épisode suivant se joue",
               ok and g.joue_local() and L.local["uri"] == suivant, str(noms(L)))
    faux.regler(playlists=[P1], podcasts=[c.https])
    attendre(lambda: L.sursis_local)
    g.appui("A", duree=1.2)
    debut = g.joue_local() and L.local["uri"] == suivant
    g.appui("B", duree=1.2)
    g.verifier("Podcast retiré : « suivant » arrête la musique, « précédent » revient au début de l'épisode",
               debut and L.local is None and not L.joueur.joue and L.ecran == "playlists")
    L.arreter()
    L2 = lecteur_podcasts(g, faux, podcasts=[h.https])
    g.verifier("Après un redémarrage, le podcast retiré reste caché, même s'il est dans le fichier local",
               noms(L2) == ["Spotify (essai)", "Contes", "Fichiers 1"], str(noms(L2)))


def essai_retire_30_jours(g):
    JOUR, t0 = 86400, 1_800_000_000.0
    a, b = faux_podcast("mois-a", "Podcast A"), faux_podcast("mois-b", "Podcast B")
    pod, heure, recue, liste, changements = g.podcasts(), [None], [None], [[a.https, b.https]], []
    en_https(pod)
    pod.reglages, pod.heure_sure, pod.liste_recue = lambda: (liste[0], 5), lambda: heure[0], lambda: recue[0]
    pod.apres_changement = lambda: changements.append(1)
    pod.verifier()
    A, B = g.musique / "Podcast A", g.musique / "Podcast B"
    episodes = sorted(A.glob("*.mp3"))
    g.proteges = {f"local:Podcast A/{episodes[0].name}"}      # un cœur

    def marque(dossier):
        return json.loads((dossier / ".podcast.json").read_text()).get("retire")
    liste[0] = [b.https]
    pod.verifier()
    sans_liste = marque(A)
    recue[0] = [b.https]
    pod.verifier()
    g.horloge.t += 400 * JOUR               # l'horloge du Pi saute en avant
    pod.verifier()
    g.verifier("Sans liste reçue des parents, rien n'est retiré ; sans heure sûre, les jours ne comptent pas",
               sans_liste is None and marque(A) == {"depuis": None} and marque(B) is None and sorted(A.glob("*.mp3")) == episodes)
    heure[0] = t0
    pod.verifier()
    heure[0] = t0 + 29.9 * JOUR
    g.horloge.t += 400 * JOUR
    pod.verifier()
    avant = marque(A) == {"depuis": t0} and sorted(A.glob("*.mp3")) == episodes
    heure[0] = None
    pod.verifier()
    g.verifier("Les 30 jours comptent depuis la première heure sûre ; une date fausse n'efface rien",
               avant and sorted(A.glob("*.mp3")) == episodes)
    liste[0] = recue[0] = [b.https, a.https]
    heure[0] = t0 + 29.95 * JOUR
    pod.verifier()
    remis = marque(A) is None
    g.verifier("Remis au bout de 29 jours : tous ses épisodes sont là, rien n'est téléchargé de nouveau",
               remis and sorted(A.glob("*.mp3")) == episodes and a.telecharges() == 3)
    liste[0] = recue[0] = [b.https]
    pod.verifier()
    heure[0] += 29 * JOUR
    pod.verifier()
    g.verifier("Remis puis retiré : les 30 jours repartent de zéro", remis and marque(A) == {"depuis": t0 + 29.95 * JOUR} and A.exists())
    # Le jour venu : ce que les parents ont ajouté reste.
    (A / "Ajouté.m4a").write_bytes(b"parents")
    (A / "cover.jpg").write_bytes(b"pochette des parents")
    dehors = g.musique / "dehors.mp3"
    dehors.write_bytes(b"dehors")
    manif = json.loads((A / ".podcast.json").read_text())
    manif["episodes"]["faux"] = {"fichier": "../dehors.mp3", "titre": "x"}
    (A / ".podcast.json").write_text(json.dumps(manif))
    heure[0] += 2 * JOUR
    pod.en_cours = lambda: f"local:Podcast A/{episodes[1].name}"
    pod.verifier()
    ecoute = sorted(A.glob("*.mp3")) == episodes
    pod.en_cours = lambda: None
    pod.verifier()
    g.verifier("L'épisode en cours est de ce podcast, ou le lecteur ne répond pas : rien n'est effacé encore",
               ecoute and sorted(A.glob("*.mp3")) == episodes)
    pod.en_cours, avant = lambda: "", len(changements)
    pod.verifier()
    g.verifier("Après 30 jours : épisodes effacés, même avec un cœur, et les listes sont relues",
               not list(A.glob("*.mp3")) and not (A / ".podcast.json").exists() and not (A / ".images").exists() and len(changements) == avant + 1)
    g.verifier("Le fichier et la pochette des parents restent, visibles ; rien n'est effacé hors du dossier",
               sorted(f.name for f in A.iterdir()) == ["Ajouté.m4a", "cover.jpg"] and dehors.exists()
               and [p["nom"] for p in g.liste()] == ["Podcast A", "Podcast B"] and "podcast" not in g.liste()[0])
    liste[0] = recue[0] = []
    pod.verifier()
    heure[0] += 31 * JOUR
    pod.verifier()
    g.verifier("Tous les podcasts retirés : un dossier sans fichier des parents disparaît en entier", not B.exists() and A.exists())
    ancien = g.musique / "Ancien"               # créé par une version du lecteur sans l'empreinte de la pochette
    ancien.mkdir()
    (ancien / "cover.jpg").write_bytes(b"peut-etre des parents")
    (ancien / ".podcast.json").write_text(json.dumps({"flux": "https://exemple.test/ancien", "pochette": "cover.jpg", "episodes": {},
                                                      "retire": {"depuis": heure[0] - 31 * JOUR}}))
    pod.verifier()
    g.verifier("Pochette d'origine inconnue : gardée", [f.name for f in ancien.iterdir()] == ["cover.jpg"])
    liste[0] = recue[0] = [b.https]
    pod.verifier()
    g.verifier("Remis après 30 jours : téléchargé de nouveau, sous les mêmes noms",
               len(list(B.glob("*.mp3"))) == 3 and b.telecharges() == 6)


def essai_heure_sure(g):
    faux = FauxGitHub()
    faux.regler(volume=30)
    p = Parent(g, faux)
    p.lire()
    une = p.e.heure_sure()
    p.lire()
    deux = p.e.heure_sure()
    faux.decalage = 60 * 86400
    p.lire()
    saut = p.e.heure_sure()
    faux.decalage = 0
    p.lire()
    retour = p.e.heure_sure()
    p.lire()
    g.verifier("Heure sûre : deux réponses de GitHub qui s'accordent ; un saut de 60 jours n'est pas cru",
               une is None and abs(deux - time.time()) < 5 and saut is None and retour is None and abs(p.e.heure_sure() - time.time()) < 5)
    p.en_ligne = False
    time.sleep(5 * echange.LECTURE + 0.2)
    p.lire()
    g.verifier("Sans réponse récente de GitHub, l'heure n'est plus sûre", p.e.heure_sure() is None)


def essai_meme_podcast(g):
    a, autre = faux_podcast("double-a", "Podcast A"), faux_podcast("double-b", "Podcast B")
    a.serveur.route("/double-a/ancienne.xml", redirection=a.url)
    ancienne = a.https.replace("flux.xml", "ancienne.xml")
    pod, liste = g.podcasts(), [[ancienne, a.https, autre.https]]
    en_https(pod)
    pod.reglages = lambda: (liste[0], 5)
    pod.verifier()
    g.verifier("Deux adresses pour un podcast : seule l'adresse finale est téléchargée, quel que soit l'ordre",
               a.telecharges() == 3 and pod.doublons == {podcasts.cle_flux(ancienne): podcasts.cle_flux(a.https)}
               and sorted(p["nom"] for p in g.liste()) == ["Podcast A", "Podcast B"], str(pod.doublons))
    liste[0] = [ancienne, autre.https]
    lus = pod.verifier()
    g.verifier("L'autre adresse n'est plus dans la liste : celle-ci est lue tout de suite", lus == 1 and not pod.doublons)
    # La première a déjà un dossier : elle le garde, même quand l'adresse finale est ajoutée ensuite.
    b = faux_podcast("double-c", "Podcast C")
    b.serveur.route("/double-c/ancienne.xml", redirection=b.url)
    vieille = b.https.replace("flux.xml", "ancienne.xml")
    liste[0] = [vieille]
    pod.verifier()
    liste[0] = [b.https, vieille]
    pod.verifier()
    g.verifier("Podcast déjà téléchargé, puis ajouté avec son autre adresse : pas de deuxième dossier",
               b.telecharges() == 3 and pod.doublons == {podcasts.cle_flux(b.https): podcasts.cle_flux(vieille)}, str(pod.doublons))
    pod.erreurs.clear()
    vide = FauxPodcast("double-d", "Trop court")
    vide.ajouter(1, duree="00:01:00")
    vide.publier()
    b.serveur.route("/double-c/page.html", corps=b"<html>bonjour", type="text/html")
    liste[0] = [vide.url, b.serveur.base + "/double-c/page.html", b.serveur.base + "/double-c/absent.xml", "http://127.0.0.1:1/flux.xml"]
    pod.verifier()
    raisons = [pod.erreurs.get(podcasts.cle_flux(f), "") for f in liste[0]]
    g.verifier("Podcast non lu : une raison simple pour les parents, sans l'adresse",
               ["3 minutes" in raisons[0], "ne donne pas un podcast" in raisons[1], "404" in raisons[2], "ne répond pas" in raisons[3]] == [True] * 4
               and not any("127.0.0.1" in r for r in raisons), str(raisons))


def essai_playlist_refusee(g):
    faux = FauxGitHub()
    faux.regler(playlists=[P1, P2, {"adresse": P3, "nom": "Trois"}])
    L = lecteur(g, faux, playlists=[P1])
    from lecteur.bibliotheque import Bibliotheque, api as vraie_api
    import lecteur.bibliotheque as module
    codes = {P1[17:]: 200, P2[17:]: 404, P3[17:]: 500}
    (L.biblio.dossier / "playlists" / f"{P2[17:]}.json").write_text(json.dumps(communs.playlist_spotify(P2)))
    module.api = lambda methode, chemin, params=None: (
        codes[chemin.split("/")[2]], {"name": "Vraie", "items": [{"item": {"uri": "spotify:track:x", "name": "X"}}], "next": None})
    try:
        L.biblio.charger_playlist = lambda uri: Bibliotheque.charger_playlist(L.biblio, uri)
        g.dans_la_boucle(L._recharger_playlists)
        attendre(lambda: len(L.erreurs_playlists) == 2)
        contenu = L.etat_pour_parents()["contenu"]["playlists"]
    finally:
        module.api = vraie_api
    g.verifier("Playlist que Spotify refuse ou ne donne pas : l'état dit pourquoi, la dernière liste connue reste",
               contenu[0]["erreur"] is None and contenu[0]["titres"] == 1 and "refuse" in contenu[1]["erreur"] and contenu[1]["titres"] == 4
               and contenu[2] == {"adresse": P3, "nom": "Trois", "titres": None, "erreur": "Spotify n'a pas donné cette playlist au dernier essai"},
               str(contenu))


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
               "place_libre_go", "versions", "derniere_erreur", "contenu"}
    g.verifier("L'état contient ce qui est prévu, et rien d'autre", set(etat) == attendu and "date" in json.loads(texte), str(set(etat) ^ attendu))
    g.verifier(f"L'état reste petit : {SIGNAUX_MAX} signaux, 100 avis, les plus récents d'abord",
               len(etat["signaux"]) == SIGNAUX_MAX and etat["signaux"][0]["titre"] == "spotify:track:s2999" and len(etat["avis"]) == 100
               and etat["avis"][0]["titre"] == "spotify:track:avis299" and len(texte.encode()) <= TAILLE_MAX, f"{len(texte.encode())} octets")
    gros = Etat("simulateur", g.local, g.musique).construire(
        {"veille": False, "lecture": None, "volume": 1, "spotify": {}, "reglages": {"podcasts": []}, "erreur": None,
         "contenu": {"playlists": [], "podcasts": []}, "avis": [{"nom": "x" * 3000}] * 100, "signaux": [{"nom": "x" * 3000}] * 30}, [{"nom": "x" * 3000}] * 30, [])
    g.verifier("Même avec des noms très longs, il ne dépasse pas 60 Ko", len(en_texte(gros).encode()) <= TAILLE_MAX and gros["avis"])
    interdits = [CLE, "github_pat", DEPOT, "NOM_APPAREIL", "PERSONNEL", str(g.local), str(Path.home()), "Hôtel de la Plage"]
    resume = json.dumps(L.resume(), ensure_ascii=False)
    g.verifier("Jamais de clé, d'adresse du dépôt, de réseau, de dossier du compte ni de code personnel d'un podcast",
               not [x for x in interdits if x in texte], str([x[:12] for x in interdits if x in texte]))
    g.verifier("La clé et l'adresse du dépôt ne sont pas non plus dans /etat", CLE not in resume and DEPOT not in resume)
    g.dans_la_boucle(lambda: L._jouer_local(1, 0))
    a = L.etat_pour_parents()
    time.sleep(1.2)
    b = dict(L.etat_pour_parents(), place_libre_go=a["place_libre_go"])      # le disque du Mac bouge tout seul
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


ESSAIS = [essai_reglages, essai_cas_communs, essai_podcast_retire, essai_retire_30_jours, essai_heure_sure, essai_meme_podcast,
          essai_playlist_refusee, essai_lecture, essai_depot, essai_rappel, essai_reponse_rapide,
          essai_reponse_du_lecteur, essai_spotify_pour_parents, essai_refus, essai_certificat, essai_cle, essai_reglages_en_direct,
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
    echange.RELECTURE = 1.0
    echange.time = depot.time = Temps()
    app.DERNIER_DEPOT = 1.0
    wifi.WifiSimule.PORT_PAGE = 0       # un port libre : plusieurs séries peuvent tourner en même temps
    echange.ESPACER_PANNE = (0.5, 4.0)
    code = communs.lancer([e for e in ESSAIS if args.seul in (None, e.__name__.removeprefix("essai_"))])
    if args.seul:
        return code
    return code if controles_de_fin() else 1


if __name__ == "__main__":
    sys.exit(main())

"""Essais automatiques du démarrage : Internet qui arrive en retard, horloge du Pi en retard, coupure de
courant pendant l'écriture d'une playlist, d'une image ou du jeton Spotify.

Avec un faux Spotify sur ce Mac : aucun essai n'appelle le vrai, et le dossier local/ n'est pas touché.

    python3 outils/essai_demarrage.py
"""
import argparse
import functools
import hashlib
import io
import json
import os
import sys
import threading
import time
import types
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import essais_communs as communs  # noqa: E402
from essais_communs import P1, P2, attendre, erreurs_vues, vraies_playlists  # noqa: E402
from PIL import Image  # noqa: E402

from lecteur import app, bibliotheque, config, spotify_web, wifi  # noqa: E402
from lecteur.bibliotheque import RAISON_AUTORISATION, Bibliotheque  # noqa: E402

ESPACE = 2.0            # au lieu d'une minute entre deux relectures
ATTENTE = 0.5           # au lieu de 30 s avant de redemander une image
FERMEE = "http://127.0.0.1:1"       # personne n'écoute : comme sans Internet
HORS_LIGNE = "Spotify n'a pas donné cette playlist au dernier essai"


class FauxSpotify:
    """Un seul jeton d'accès est bon à la fois, et chaque renouvellement change aussi le jeton de
    renouvellement : l'ancien est refusé, comme Spotify peut le faire."""

    def __init__(self):
        self.verrou = threading.Lock()
        self.numero, self.renouvellements, self.demandes = 1, 0, []
        self.toujours_401 = self.refuser_renouvellement = False
        self.codes = {}                 # playlist -> code de réponse forcé
        self.lenteur = 0.0              # durée d'un renouvellement
        self.noms = {"un": "Une", "deux": "Deux"}
        faux = self

        class Requete(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def repondre(self, code, contenu):
                corps = json.dumps(contenu).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                self.wfile.write(corps)

            def do_POST(self):
                q = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                time.sleep(faux.lenteur)
                with faux.verrou:
                    faux.renouvellements += 1
                    if faux.refuser_renouvellement or q["refresh_token"] != [f"R{faux.numero}"]:
                        return self.repondre(400, {"error": "invalid_grant"})
                    faux.numero += 1
                    self.repondre(200, {"access_token": f"A{faux.numero}", "refresh_token": f"R{faux.numero}",
                                        "expires_in": 3600})

            def do_GET(self):
                chemin = urlparse(self.path).path
                corps = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with faux.verrou:
                    faux.demandes.append((self.command, chemin, corps.decode()))
                    bon = self.headers["Authorization"] == f"Bearer A{faux.numero}" and not faux.toujours_401
                if not bon:
                    return self.repondre(401, {"error": {"status": 401, "message": "The access token expired"}})
                if chemin == "/me/player/devices":
                    return self.repondre(200, {"devices": [{"name": "Essai", "id": "appareil"}]})
                if chemin == "/me/player/play":
                    return self.repondre(202, None)
                pid = chemin.split("/")[2]
                if pid in faux.codes:
                    return self.repondre(faux.codes[pid], {})
                self.repondre(200, {"items": [{"item": {"uri": "spotify:track:x", "name": "X"}}], "next": None}
                              if chemin.endswith("/items") else {"name": faux.noms[pid], "images": []})
            do_PUT = do_GET

        self.http = communs.ServeurHTTP(("127.0.0.1", 0), Requete)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.http.server_port}"
        self.internet = True            # réponse de la vérification d'Internet du lecteur

    def couper(self, vu=True):
        """vu : la vérification d'Internet le voit aussi."""
        spotify_web.API, spotify_web.TOKEN_URL, self.internet = FERMEE, FERMEE, not vu

    def retablir(self):
        spotify_web.API, spotify_web.TOKEN_URL, self.internet = self.base, self.base + "/api/token", True

    def lectures(self):
        """Nombre de fois où la première playlist a été demandée."""
        with self.verrou:
            return sum(chemin == "/playlists/un" for _, chemin, _ in self.demandes)


@contextmanager
def faux_spotify(g):
    faux = FauxSpotify()
    with communs.spotify_web_du_groupe(g, faux.base):
        avant = app.reseau.internet_disponible
        app.reseau.internet_disponible = lambda delai=3.0: faux.internet
        ecrire_jeton(1)
        try:
            yield faux
        finally:
            app.reseau.internet_disponible = avant


def ecrire_jeton(numero, expire=3600):
    spotify_web._ecrire_jeton({"access_token": f"A{numero}", "refresh_token": f"R{numero}", "expires_in": expire})


def jeton_garde():
    return json.loads(spotify_web.JETON.read_text())


def copie(g, pid):
    return g.local / "cache" / "playlists" / f"{pid}.json"


def noms(L):
    return [p["nom"] for p in L.playlists if p["source"] == "spotify"]


def lecteur(g, manquent=0, **plus):
    return g.lecteur(cfg=g.cfg(playlists=[P1, P2]), avant_demarrage=vraies_playlists, manquent=manquent, **plus)


def relire(g):
    """Une lecture des playlists, comme toutes les 10 min, jusqu'à sa réponse."""
    numero = g.L.chargement_demande + 1
    g.dans_la_boucle(g.L._recharger_playlists)
    return attendre(lambda: g.L.chargement_recu >= numero)


# Playlists relues au retour d'Internet

def essai_demarrage_sans_internet(g):
    g.creer_musique()
    with faux_spotify(g) as faux:
        faux.couper()
        L = lecteur(g, manquent=2)
        attendre(lambda: L._hors_ligne())
        g.verifier("Démarrage sans Internet, sans copie : ses fichiers sont là, l'état dit ce qui manque",
                   L.ecran == "playlists" and not noms(L) and erreurs_vues(L) == [HORS_LIGNE] * 2, str(erreurs_vues(L)))
        g.appui("B")
        choisie, demandes = L.playlists[L.sel_playlist]["uri"], L.chargement_demande
        time.sleep(1)
        attente = L.chargement_demande == demandes
        faux.retablir()
        debut = time.monotonic()
        ok = attendre(lambda: noms(L) == ["Une", "Deux"], 5)
        g.verifier("Internet revient : les playlists arrivent tout de suite, pas 10 min plus tard",
                   attente and ok and erreurs_vues(L) == [None, None] and L.chargement_demande == demandes + 1,
                   f"{time.monotonic() - debut:.1f} s")
        g.verifier("Sa sélection et son écran ne changent pas",
                   L.playlists[L.sel_playlist]["uri"] == choisie and L.ecran == "playlists")


def essai_wifi_en_retard(g):
    """Le démarrage du Pi : la vérification d'Internet n'a jamais échoué, c'est le Wi-Fi qui manque."""
    with faux_spotify(g) as faux:
        faux.couper(vu=False)
        w = wifi.WifiSimule(delai_connexion=1.5)
        w._rallume_a = time.monotonic()
        L = lecteur(g, manquent=2, wifi_simule=w)
        avant = L._hors_ligne() and L.en_ligne and not noms(L)
        faux.retablir()
        g.verifier("Wi-Fi connecté après le démarrage : les playlists arrivent dès qu'il est là",
                   avant and attendre(lambda: noms(L) == ["Une", "Deux"], 4) and L.chargement_demande == 2)


def essai_coupures_courtes(g):
    with faux_spotify(g) as faux:
        L = lecteur(g)
        demandes = L.chargement_demande
        vues = 0
        for _ in range(4):
            faux.couper()
            vues += attendre(lambda: L._hors_ligne())
            faux.retablir()
            attendre(lambda: not L._hors_ligne())
        time.sleep(0.5)
        g.verifier("Quatre coupures entre deux lectures réussies : aucune relecture",
                   vues == 4 and L.chargement_demande == demandes, f"{L.chargement_demande - demandes} relecture(s)")

        # La vérification dit « Internet est là », mais Spotify ne répond pas : retours répétés
        faux.couper(vu=False)
        relire(g)
        demandes, debut = L.chargement_demande, time.monotonic()
        time.sleep(ESPACE * 2.5)
        relues = L.chargement_demande - demandes
        g.verifier("Coupures répétées pendant les lectures : pas une relecture à chaque retour, au plus une par "
                   "minute (ici 2 s)", 2 <= relues <= 3, f"{relues} en {time.monotonic() - debut:.0f} s")
        g.verifier("Pendant ce temps, les dernières playlists connues restent", noms(L) == ["Une", "Deux"])
        faux.noms["un"] = "Une, changée"
        faux.retablir()
        ok = attendre(lambda: noms(L) == ["Une, changée", "Deux"], ESPACE + 2)
        demandes = L.chargement_demande
        time.sleep(ESPACE + 0.5)
        g.verifier("Coupure finie : une relecture réussie, puis plus aucune", ok and L.chargement_demande == demandes)


def essai_lecture_en_cours(g):
    """Internet revient pendant une lecture lente : on attend sa réponse avant d'en demander une autre."""
    with faux_spotify(g) as faux:
        L = lecteur(g)
        faux.couper()
        relire(g)
        attendre(lambda: L._hors_ligne())
        demandes, vite = L.chargement_demande, L.biblio.charger_playlist

        def lente(uri):
            time.sleep(0.6)
            return vite(uri)
        L.biblio.charger_playlist = lente
        g.dans_la_boucle(L._recharger_playlists)
        attendre(lambda: L.chargement_demande == demandes + 1)
        faux.retablir()
        attendre(lambda: L.chargement_recu == demandes + 1, 4)
        reussie = not L.lecture_ratee
        time.sleep(ESPACE)
        g.verifier("Internet revient pendant une lecture, qui réussit : pas de deuxième lecture",
                   reussie and L.chargement_demande == demandes + 1, f"{L.chargement_demande - demandes} lecture(s)")


def essai_refus_et_pannes(g):
    with faux_spotify(g) as faux:
        faux.codes = {"deux": 404}
        L = lecteur(g, manquent=1)

        def relues_au_retour():
            demandes = L.chargement_demande
            time.sleep(1)
            sans_coupure = L.chargement_demande - demandes
            faux.couper()
            attendre(lambda: L._hors_ligne())
            faux.retablir()
            attendre(lambda: L.chargement_demande > demandes, 1.5)
            attendre(lambda: L.chargement_recu == L.chargement_demande)
            return sans_coupure, L.chargement_demande - demandes
        r = relues_au_retour()
        g.verifier("Playlist refusée par Spotify (404) : un retour d'Internet ne la fait pas relire", r == (0, 0), str(r))
        faux.codes = {"deux": 503}
        relire(g)
        r = relues_au_retour()
        g.verifier("Spotify en panne (503) : pas de relecture tant qu'Internet est là, une au retour d'une coupure",
                   r == (0, 1), str(r))
        time.sleep(ESPACE)
        demandes = L.chargement_demande
        g.dans_la_boucle(L.wifi.couper)
        time.sleep(0.3)
        eteint = L.chargement_demande - demandes
        g.dans_la_boucle(L.wifi.rallumer)
        g.verifier("Après une veille (Wi-Fi coupé, puis rallumé) : une relecture aussi, si la dernière était ratée",
                   eteint == 0 and attendre(lambda: L.chargement_demande == demandes + 1, 4))
        faux.codes, faux.refuser_renouvellement = {}, True
        ecrire_jeton(1, expire=0)
        relire(g)
        r = relues_au_retour()
        g.verifier("Autorisation expirée : un retour d'Internet ne fait pas relire, l'état dit pourquoi",
                   r == (0, 0) and erreurs_vues(L)[0] == RAISON_AUTORISATION, str(r))


# Jeton refusé par Spotify

def en_meme_temps(nombre, fonction):
    depart = threading.Barrier(nombre)

    def un(_):
        depart.wait()
        try:
            return fonction()
        except Exception as e:
            return repr(e)
    with ThreadPoolExecutor(nombre) as pool:
        return list(pool.map(un, range(nombre)))


def essai_jeton_refuse(g):
    lire = "/playlists/un"
    with faux_spotify(g) as faux:
        faux.numero = 2                 # A1 est périmé, mais l'horloge en retard le croit bon
        ecrire_jeton(2)
        spotify_web.JETON.write_text(json.dumps({**jeton_garde(), "access_token": "A1"}))
        code, d = spotify_web.api("GET", lire)
        garde = jeton_garde()
        g.verifier("Jeton refusé (401) : renouvelé une fois, puis la demande est refaite",
                   code == 200 and d["name"] == "Une" and faux.renouvellements == 1 and len(faux.demandes) == 2)
        g.verifier("Le nouveau jeton et le nouveau jeton de renouvellement sont gardés, pour ce seul compte",
                   (garde["access_token"], garde["refresh_token"]) == ("A3", "R3")
                   and spotify_web.JETON.stat().st_mode & 0o777 == 0o600)
        spotify_web.api("GET", lire)
        g.verifier("Demande suivante : le jeton gardé sert, sans renouvellement",
                   faux.renouvellements == 1 and len(faux.demandes) == 3)

        faux.toujours_401, faux.renouvellements, faux.demandes = True, 0, []
        code, _ = spotify_web.api("GET", lire)
        g.verifier("Encore 401 avec un jeton neuf : échec normal, sans boucle",
                   code == 401 and faux.renouvellements == 1 and len(faux.demandes) == 2, f"{len(faux.demandes)} demandes")
        faux.toujours_401 = False

        # A1 et A2 ne sont plus bons : le lecteur a le bon jeton de renouvellement, et un accès périmé
        for quoi, champs in (("refusé", {"access_token": "A1"}), ("expiré", {"expires_at": 0})):
            spotify_web.JETON.write_text(json.dumps({**jeton_garde(), **champs}))
            faux.renouvellements, faux.lenteur = 0, 0.3
            r = en_meme_temps(6, lambda: spotify_web.api("GET", lire)[0])
            g.verifier(f"Six demandes au même moment avec un jeton {quoi} : un seul renouvellement, toutes réussissent",
                       r == [200] * 6 and faux.renouvellements == 1, f"{faux.renouvellements} renouvellement(s), {r}")
        faux.lenteur = 0.0

        # Choisir un titre
        spotify_web.JETON.write_text(json.dumps({**jeton_garde(), "access_token": "A1"}))
        faux.demandes = []
        b = types.SimpleNamespace(_appareil="appareil")
        b._trouver_appareil = lambda nom: Bibliotheque._trouver_appareil(b, nom)
        ok = Bibliotheque.demarrer(b, "Essai", P1, "spotify:track:x")
        corps = [json.loads(c) for m, _, c in faux.demandes if m == "PUT"]
        g.verifier("Titre choisi avec un jeton refusé : la même demande est refaite, le titre part",
                   ok and corps == [{"context_uri": P1, "offset": {"uri": "spotify:track:x"}}] * 2, str(corps))

        # Le renouvellement échoue
        spotify_web.JETON.write_text(json.dumps({**jeton_garde(), "access_token": "A1"}))
        avant = spotify_web.JETON.read_text()
        spotify_web.TOKEN_URL = FERMEE
        try:
            r = spotify_web.api("GET", lire)
        except Exception as e:
            r = bibliotheque.nature_echec(e)
        g.verifier("Internet coupé pendant le renouvellement : une coupure, et le jeton gardé ne change pas",
                   r == "coupure" and spotify_web.JETON.read_text() == avant, str(r))
        faux.retablir()
        faux.refuser_renouvellement = True
        try:
            r = spotify_web.api("GET", lire)
        except spotify_web.SansAutorisation as e:
            r = str(e)
        g.verifier("Renouvellement refusé : il faut refaire la connexion, le message ne montre aucun jeton",
                   "relancer" in r and "A1" not in r and "R" + str(faux.numero) not in r, str(r))


def essai_horloge_en_retard(g):
    """Tout le lecteur : au démarrage, le jeton semble bon, et Spotify le refuse."""
    with faux_spotify(g) as faux:
        spotify_web.JETON.write_text(json.dumps({**jeton_garde(), "access_token": "A0"}))
        L = lecteur(g)
        g.verifier("Démarrage avec une horloge en retard : les playlists arrivent, sans erreur pour les parents",
                   noms(L) == ["Une", "Deux"] and erreurs_vues(L) == [None, None] and faux.renouvellements == 1
                   and L.chargement_demande == 1)


def essai_jeton_ecrit(g):
    with faux_spotify(g) as faux:
        ancien, tmp, vus = spotify_web.JETON.read_text(), spotify_web.JETON.with_suffix(".tmp"), []
        tmp.write_text("reste d'une coupure")
        tmp.chmod(0o644)

        def coupure(numero):
            """Juste avant le remplacement : l'ancien jeton est encore là, le nouveau est complet."""
            vus.append((spotify_web.JETON.read_text() == ancien, json.loads(tmp.read_text())["refresh_token"],
                        tmp.stat().st_mode & 0o777))
            raise OSError("coupure")
        with fsync_remplace(spotify_web, coupure):
            try:
                spotify_web.jeton(refuse="A1")
                r = "pas d'erreur"
            except OSError as e:
                r = str(e)
        g.verifier("Jeton écrit sur la carte avant de remplacer l'ancien, lisible par ce seul compte dès le début",
                   vus == [(True, "R2", 0o600)] and r == "coupure" and spotify_web.JETON.read_text() == ancien, str(vus))
        faux.numero = 1
        spotify_web.jeton(refuse="A1")
        g.verifier("Écriture suivante : le nouveau jeton est gardé, droits 0600, sans reste à côté",
                   jeton_garde()["refresh_token"] == "R2" and spotify_web.JETON.stat().st_mode & 0o777 == 0o600
                   and not tmp.exists())


# Fichiers gardés

def un_a_la_fois(essai):
    """Pour un groupe qui écrit des fichiers : fsync_remplace vaut pour tous les groupes en cours."""
    @functools.wraps(essai)
    def seul(g):
        with communs.un_spotify:
            essai(g)
    return seul


@contextmanager
def fsync_remplace(module, fonction):
    """fonction(numéro) est appelée à la place de l'écriture forcée sur la carte."""
    vrai = module.os
    module.os = types.SimpleNamespace(**{**vars(os), "fsync": fonction})
    try:
        yield
    finally:
        module.os = vrai


# Copie locale d'une playlist

ABIMEES = {"vide": b"", "moitié": b'{"uri": "spotify:playlist:un", "nom": "Une", "titres": [{"uri": "spo',
           "zéros": b"\0" * 300, "liste": b"[]", "sans titres": b'{"uri": "x", "nom": "Une"}', "pas du texte": b"\xff\xfe\x00"}


def essai_copie_abimee(g):
    with faux_spotify(g) as faux:
        L = lecteur(g)
        bonne = copie(g, "un").read_text()
        faux.couper()
        for quoi, contenu in ABIMEES.items():
            copie(g, "un").write_bytes(contenu)
            relire(g)
            g.verifier(f"Copie abîmée ({quoi}), sans Internet : l'autre playlist reste, l'état dit ce qui manque",
                       noms(L) == ["Deux"] and erreurs_vues(L) == [HORS_LIGNE, None], str(noms(L)))
        faux.retablir()
        g.verifier("Internet revient : la playlist aussi, et sa copie est refaite",
                   attendre(lambda: noms(L) == ["Une", "Deux"], ESPACE + 3) and copie(g, "un").read_text() == bonne)
        copie(g, "un").write_bytes(b"")
        faux.refuser_renouvellement = True
        ecrire_jeton(1, expire=0)
        relire(g)
        g.verifier("Copie abîmée et autorisation expirée : l'état donne la vraie raison",
                   erreurs_vues(L) == [RAISON_AUTORISATION] * 2 and L.sans_autorisation is not None, str(erreurs_vues(L)))


def essai_copie_ecrite(g):
    with faux_spotify(g) as faux:
        L = lecteur(g)
        fichier = copie(g, "un")
        ancienne = fichier.read_text()
        faux.noms["un"] = "Une, nouvelle"
        vus = []

        def panne(numero):
            """Juste avant le remplacement : la copie en place est encore l'ancienne, l'autre est complète."""
            vus.append((fichier.read_text(), json.loads(fichier.with_suffix(".tmp").read_text())["nom"]))
            raise OSError("disque plein")
        with fsync_remplace(bibliotheque, panne):
            p = L.biblio.charger_playlist(P1)
        g.verifier("Écriture arrêtée avant la fin : l'ancienne copie est entière",
                   vus == [(ancienne, "Une, nouvelle")] and fichier.read_text() == ancienne)
        g.verifier("Copie impossible à écrire (disque plein) : la playlist lue sert quand même",
                   p["nom"] == "Une, nouvelle" and "echec" not in p)
        ensemble, les_plus = [], []

        def lent(numero):
            ensemble.append(numero)
            les_plus.append(len(ensemble))
            time.sleep(0.02)
            ensemble.pop()
        with fsync_remplace(bibliotheque, lent):
            r = en_meme_temps(8, lambda: L.biblio.charger_playlist(P1)["nom"])
        g.verifier("Huit lectures au même moment : une écriture à la fois, la copie est entière, sans reste à côté",
                   r == ["Une, nouvelle"] * 8 and les_plus == [1] * 8 and json.loads(fichier.read_text())["nom"] == "Une, nouvelle"
                   and sorted(f.name for f in fichier.parent.iterdir()) == ["deux.json", "un.json"], str(r))
        g.verifier("La copie ne garde pas la trace d'un échec",
                   "echec" not in fichier.read_text() and not any("echec" in p for p in L.playlists))


# Images

def jpeg(graine, cote=400):
    """Une image avec du détail : la moitié du fichier ne suffit pas à la lire."""
    bruit = Image.frombytes("L", (cote, cote), hashlib.shake_128(bytes([graine])).digest(cote * cote))
    tampon = io.BytesIO()
    bruit.convert("RGB").save(tampon, "JPEG")
    return tampon.getvalue()


class Images:
    """Une bibliothèque sans lecteur, un serveur d'images, et ce qu'il y a dans cache/images."""

    def __init__(self, g):
        with communs._creation:
            config.CACHE = g.local / "cache"
            self.biblio = Bibliotheque(self.changer)
        self.dossier, self.serveur, self.changements = g.local / "cache" / "images", communs.Serveur(), 0

    def changer(self):
        self.changements += 1

    def adresse(self, nom, **route):
        self.serveur.route(f"/{nom}", **route)
        return f"{self.serveur.base}/{nom}"

    def fichier(self, adresse):
        return self.dossier / (hashlib.sha1(adresse.encode()).hexdigest() + ".jpg")

    def visible(self, adresse, delai=3.0, taille=100):
        """Demandée sans cesse, comme par l'écran."""
        return attendre(lambda: self.biblio.image(adresse, taille) is not None, delai)

    def noms(self):
        return sorted(f.name for f in self.dossier.iterdir())


@un_a_la_fois
def essai_images(g):
    i, bonne = Images(g), jpeg(1)
    a = i.adresse("a.jpg", corps=bonne)
    vus = []

    def disque_plein(numero):
        vus.append((i.fichier(a).exists(), i.fichier(a).with_suffix(".tmp").read_bytes() == bonne))
        raise OSError("disque plein")
    with fsync_remplace(bibliotheque, disque_plein):
        ok = i.visible(a)
    g.verifier("Image écrite à côté d'abord. Si l'écriture échoue : elle s'affiche quand même, sans reste sur le disque",
               ok and vus == [(False, True)] and i.noms() == [], f"{vus} {i.noms()}")

    for n, (quoi, contenu) in enumerate({"vide": b"", "moitié": bonne[:len(bonne) // 2], "zéros": bytes(500),
                                         "sans la fin": bonne[:len(bonne) * 9 // 10], "pas une image": b"<html>"}.items()):
        a = i.adresse(f"abimee{n}.jpg", corps=bonne)
        i.fichier(a).write_bytes(contenu)
        debut = time.monotonic()
        ok = i.visible(a)
        attente = time.monotonic() - debut
        g.verifier(f"Image abîmée ({quoi}) : retirée, puis téléchargée à nouveau une fois, après l'attente habituelle",
                   ok and attente >= ATTENTE * 0.9 and i.serveur.compte(f"/abimee{n}.jpg") == 1
                   and i.fichier(a).read_bytes() == bonne, f"{attente:.1f} s")

    a = i.adresse("illisible.jpg", corps=b"<html>erreur</html>")
    ok = i.visible(a, ATTENTE * 4.5)
    n = i.serveur.compte("/illisible.jpg")
    g.verifier("Le serveur donne une image illisible : jamais gardée, redemandée seulement après chaque attente",
               not ok and 3 <= n <= 5 and not i.fichier(a).exists(), f"{n} demandes en {ATTENTE * 4.5:.1f} s")
    i.adresse("illisible.jpg", corps=bonne)
    g.verifier("Le serveur donne enfin la bonne : elle s'affiche", i.visible(a) and i.fichier(a).read_bytes() == bonne)


@un_a_la_fois
def essai_images_ensemble(g):
    i = Images(g)
    corps = {n: jpeg(n) for n in range(6)}
    adresses = {n: i.adresse(f"{n}.jpg", corps=c, lent=0.2) for n, c in corps.items()}
    ecritures = []

    def lent(numero):
        ecritures.append(numero)
        time.sleep(0.05)
    with fsync_remplace(bibliotheque, lent):
        # L'écran redemande toutes ses images à chaque arrivée, et pas entre deux.
        faits = -1
        fin = time.monotonic() + 8
        while time.monotonic() < fin:
            if i.changements != faits:
                faits = i.changements
                pretes = [i.biblio.image(a, t) is not None for a in adresses.values() for t in (60, 240)]
                if all(pretes):
                    break
            time.sleep(0.005)
    g.verifier("Six images en deux tailles, trois à la fois : toutes arrivent, chacune téléchargée une seule fois",
               all(pretes) and [i.serveur.compte(f"/{n}.jpg") for n in corps] == [1] * 6
               and len(ecritures) == 6, f"{sum(pretes)} sur 12, {len(ecritures)} écritures")
    g.verifier("Les fichiers gardés sont entiers, sans reste à côté",
               all(i.fichier(a).read_bytes() == corps[n] for n, a in adresses.items()) and len(i.noms()) == 6)


def essai_images_gardees(g):
    """Ce qui ne doit jamais être effacé."""
    i, bonne = Images(g), jpeg(2)
    pochette = g.musique / "cover.jpg"
    pochette.write_bytes(bonne[:3000])
    vue = i.visible(str(pochette), ATTENTE * 2.5)
    g.verifier("Pochette abîmée dans le dossier musique : jamais effacée ni changée",
               not vue and pochette.read_bytes() == bonne[:3000] and i.noms() == [])
    pochette.write_bytes(bonne)
    g.verifier("Pochette remplacée par les parents : elle s'affiche", i.visible(str(pochette)))

    a = i.adresse("bonne.jpg", corps=bonne)
    i.fichier(a).write_bytes(bonne)
    i.fichier(a).chmod(0)
    vue = i.visible(a, ATTENTE * 2.5)
    presente = i.fichier(a).exists()
    i.fichier(a).chmod(0o644)
    g.verifier("Bonne image que le système ne peut pas lire à ce moment : pas effacée, elle s'affiche ensuite",
               not vue and presente and i.visible(a) and i.serveur.compte("/bonne.jpg") == 0)


GROUPES = [essai_demarrage_sans_internet, essai_wifi_en_retard, essai_coupures_courtes, essai_lecture_en_cours,
           essai_refus_et_pannes, essai_jeton_refuse, essai_horloge_en_retard, essai_jeton_ecrit, essai_copie_abimee,
           essai_copie_ecrite, essai_images, essai_images_ensemble, essai_images_gardees]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bavard", action="store_true", help="afficher les messages du lecteur")
    args = parser.parse_args()
    communs.preparer(args.bavard)
    app.VERIFIER_INTERNET, app.RELIRE_AU_RETOUR = 0.2, ESPACE
    bibliotheque.ATTENTE_APRES_ECHEC = ATTENTE
    sys.exit(communs.lancer(GROUPES))


if __name__ == "__main__":
    main()

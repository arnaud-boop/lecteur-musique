"""Essais automatiques de la radio en direct.

D'abord avec un faux moteur audio, sans son ni réseau. Puis avec le vrai moteur de cette machine
(AVFoundation sur le Mac, mpv sur le Pi) et un faux direct muet, servi par ce programme. Le vrai direct
n'est jamais appelé, ni le dossier local/ touché. Les attentes sont raccourcies.

    python3 outils/essai_radio.py
"""
import argparse
import json
import socket
import struct
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import essais_communs as communs  # noqa: E402
from essais_communs import SPOTIFY, TITRES_SPOTIFY, attendre  # noqa: E402

from lecteur import app, joueur_local, reglages, rendu, wifi  # noqa: E402

VRAIES = app.RADIO_SILENCE, app.RADIO_FINI, app.RADIO_ESSAIS, app.RADIO_STABLE
# SILENCE reste assez long pour un vrai moteur, qui met 1 à 2 s à donner le premier son
SILENCE, FINI, ESSAIS, STABLE = 3.0, 0.2, (0.3, 0.6, 0.9), 1.5
RADIO = {"adresse": "https://radio.exemple/direct.aac", "nom": "Radio essai"}
AUTRE = {"adresse": "https://radio.exemple/autre.mp3?code=SECRET", "nom": "Autre radio"}


# Faux moteur, et faux direct

class JoueurRadio(communs.FauxJoueur):
    """Le faux lecteur de fichiers, avec une radio. reponse : « son », « silence » (la radio ne donne rien)
    ou « refus » (pas de réseau, erreur, coupure)."""

    def __init__(self):
        super().__init__()
        self.direct, self.reponse, self.directs, self.fermetures = None, "son", [], []

    def ouvrir(self, chemin, position=0.0, volume=1.0):
        self.direct = None
        return super().ouvrir(chemin, position, volume)

    def arreter(self):
        if self.direct:
            self.direct = None
            self.fermetures.append(time.monotonic())
        super().arreter()

    def ouvrir_direct(self, adresse, volume=1.0):
        self.pause()
        self.chemin, self.direct, self.niveau = None, adresse, volume
        self.directs.append(time.monotonic())
        return True

    def etat_direct(self):
        if self.en_panne:
            return None
        fini = self.direct is None or self.reponse == "refus"
        return {"joue": not fini and self.reponse == "son", "fini": fini}


def trame_aac():
    """Une trame ADTS muette (AAC-LC, 44100 Hz, stéréo), et sa durée."""
    corps = bytes([0x21, 0x00, 0x49, 0x90, 0x02, 0x19, 0x00, 0x23, 0x80])
    n = len(corps) + 7
    return bytes([0xFF, 0xF1, 0x50, 0x80 | n >> 11, n >> 3 & 0xFF, (n & 7) << 5 | 0x1F, 0xFC]) + corps, 1024 / 44100


def trame_mp3():
    """Une trame MP3 muette (128 kbit/s, 44100 Hz), et sa durée."""
    return bytes([0xFF, 0xFB, 0x90, 0x64]) + bytes(413), 1152 / 44100


class FauxDirect:
    """Une radio sur ce Mac : des trames muettes, à la vitesse du son. Pas de longueur, pas de fin.
    mode : « son », « silence » (la connexion s'ouvre, rien ne vient), « absent » (erreur 404), « liste »
    (une liste d'adresses à la place du son) ou « renvoi » (vers une autre adresse)."""

    def __init__(self):
        self.mode, self.demandes, self.clients, self.verrou = "son", [], set(), threading.Lock()
        radio = self

        class Requete(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                radio.demandes.append(self.path)
                if radio.mode == "absent":
                    self.send_error(404)
                    return
                if radio.mode == "renvoi" and "cible" not in self.path:
                    self.send_response(302)
                    self.send_header("Location", radio.base + "/cible.mp3")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg" if "mp3" in self.path else "audio/aac")
                self.end_headers()
                if radio.mode == "liste" and "cible" not in self.path:
                    self.wfile.write(f"#EXTM3U\n#EXTINF:-1,x\n{radio.base}/cible.mp3\n".encode())
                    return
                trame, duree = trame_mp3() if "mp3" in self.path else trame_aac()
                with radio.verrou:
                    radio.clients.add(self.connection)
                debut, envoyees = time.monotonic(), 0
                try:
                    while True:
                        voulues = int((time.monotonic() - debut + 4) / duree) if radio.mode != "silence" else 0
                        self.wfile.write(trame * (voulues - envoyees))
                        envoyees = max(envoyees, voulues)
                        if radio.mode == "silence" and self._parti():
                            return
                        time.sleep(0.05)
                except OSError:
                    pass
                finally:
                    with radio.verrou:
                        radio.clients.discard(self.connection)

            def _parti(self):
                self.connection.settimeout(0.01)
                try:
                    return self.connection.recv(1) == b""
                except TimeoutError:
                    return False

        self.http = communs.ServeurHTTP(("127.0.0.1", 0), Requete)
        self.base = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def couper(self):
        """La radio tombe : les connexions en cours se ferment."""
        with self.verrou:
            for client in list(self.clients):
                try:
                    client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


# Aides

def lecteur(g, radios=(RADIO,), musique=True, joueur=None, **plus):
    """Un lecteur avec des radios. Les vérifications d'Internet sont celles du faux réseau, toujours là."""
    if musique:
        g.creer_musique()
    cfg = plus.pop("cfg", {})

    def avant(L):
        if joueur:
            L.joueur = joueur
    w = plus.pop("wifi_simule", None) or wifi.WifiSimule(delai_connexion=0)
    L = g.lecteur(cfg=g.cfg(radios=list(radios), **cfg), wifi_simule=w, avant_demarrage=avant, manquent=-len(radios), **plus)
    return L


def ouvrir_radio(g, idx=1):
    """X sur la radio, dans la liste."""
    g.aller_aux_playlists()
    while g.L.sel_playlist > idx:
        g.appui("A", apres=0.1)
    while g.L.sel_playlist < idx:
        g.appui("B", apres=0.1)
    g.appui("X")


def en_direct(L):
    return bool(L.source == "radio" and L.radio and L.radio["son"])


def noms(L):
    return [p["nom"] for p in L.playlists]


def ecarts(moments):
    return [b - a for a, b in zip(moments, moments[1:])]


def lisible(durees):
    return " ".join(f"{d:.2f}" for d in durees) + " s"


# Liste, écrans et boutons

def essai_liste(g):
    flux = "http://127.0.0.1:9/flux.xml"
    dossier = g.musique / "Contes"
    dossier.mkdir()
    (dossier / "ep.m4a").touch()
    (dossier / ".podcast.json").write_text(json.dumps(
        {"flux": flux, "titre": "Contes", "episodes": {"a": {"fichier": "ep.m4a", "titre": "Un conte", "date": 1}}}))
    L = lecteur(g, radios=[RADIO, AUTRE], cfg={"podcasts": [flux]})
    g.verifier("Ordre : Spotify, podcasts, radios, puis les autres dossiers",
               noms(L) == ["Spotify (essai)", "Contes", "Radio essai", "Autre radio", *communs.DOSSIERS], str(noms(L)))
    v = L._vue()
    a, b = (rendu.image_radio(x["nom"]).tobytes() for x in (RADIO, AUTRE))
    g.verifier("Son image est dessinée par le lecteur, sans fichier ni Internet",
               v["disponibles"][2] and rendu._pochette(L.playlists[2], lambda *x: 1 / 0).size == (150, 150) and a and b)
    g.aller_aux_playlists()
    g.appui("B")
    g.appui("B")
    g.garder_image("radio_liste")


def essai_boutons(g):
    L = lecteur(g)
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    lecture = L._vue()["lecture"]
    g.verifier("Le direct s'ouvre au volume du lecteur", (L.volume, L.joueur.niveau) == (30, 0.3), str(L.joueur.niveau))
    g.verifier("X sur la radio : le direct démarre, sans liste de titres",
               L.ecran == "lecture" and en_direct(L) and L.joueur.direct == RADIO["adresse"] and len(L.joueur.directs) == 1)
    g.verifier("Écran Lecture : son nom et « En direct », sans durée",
               (lecture["nom"], lecture["artistes"], lecture["duree_ms"], lecture["attend"]) == ("Radio essai", "En direct", 0, False))
    g.appui("A")
    plus = L.volume, L.joueur.niveau
    g.appui("B")
    g.appui("B")
    g.verifier("A et B : le volume, celui du reste", plus == (40, 0.4) and (L.volume, L.joueur.niveau) == (20, 0.2)
               and g.volume_fichier() == 20, f"{plus} puis {(L.volume, L.joueur.niveau)}")
    commandes = list(L.soloist.commandes)
    for nom in ("A", "B"):
        g.appui(nom, duree=1.3)
    g.verifier("A ou B maintenu : rien ne change", len(L.joueur.directs) == 1 and L.volume == 20 and en_direct(L)
               and L.superposition is None and L.soloist.commandes == commandes and not g.journal())
    g.appui("X")
    arret = L.joueur.direct is None and len(L.joueur.fermetures) == 1 and not L._joue() and L._vue()["lecture"]["en_pause"]
    time.sleep(1)
    g.verifier("X : le direct est fermé, et ne revient pas seul", arret and len(L.joueur.directs) == 1 and L.ecran == "lecture")
    g.appui("X")
    g.verifier("X encore : une nouvelle connexion, donc au direct, au même volume",
               attendre(lambda: en_direct(L)) and len(L.joueur.directs) == 2 and L.joueur.niveau == 0.2)
    g.appui("Y")
    liste = L.ecran == "playlists" and L.sel_playlist == 1 and en_direct(L)
    g.appui("X")
    g.verifier("Y : retour à la liste, la radio continue. X dessus : elle n'est pas coupée",
               liste and L.ecran == "lecture" and len(L.joueur.directs) == 2 and not L.joueur.fermetures[1:])
    g.appui("Y")
    g.appui("Y")
    g.verifier("Y dans la liste : retour à l'écran Lecture", L.ecran == "lecture" and en_direct(L))


def essai_volume_max(g):
    L = lecteur(g, cfg={"volume_max": 50})
    ouvrir_radio(g)
    for _ in range(4):
        g.appui("A", apres=0.1)
    haut = L.volume, L.joueur.niveau
    g.dans_la_boucle(lambda: L._nouveaux_reglages({"volume_max": 20}))
    g.verifier("Le volume maximum des parents vaut aussi pour la radio, tout de suite",
               haut == (50, 0.5) and (L.volume, L.joueur.niveau) == (20, 0.2) and L.radio["joue"], f"{haut} puis {L.volume}")


def essai_une_seule_source(g):
    L = lecteur(g)
    g.ouvrir_playlist(0)
    g.appui("X")
    attendre(L._en_lecture)
    ouvrir_radio(g)
    ok = attendre(lambda: en_direct(L) and L.soloist.status == "paused")
    g.verifier("Spotify joue, puis la radio : Spotify s'arrête", ok and ("pause", {}) in L.soloist.commandes)
    time.sleep(4)                               # fin du lancement de Spotify (transition_jusqua)
    L.soloist.jouer_ailleurs(SPOTIFY)
    g.verifier("Spotify lancé depuis un téléphone pendant la radio : il s'arrête, la radio continue",
               attendre(lambda: L.soloist.status == "paused") and en_direct(L) and len(L.joueur.directs) == 1)
    g.ouvrir_playlist(0)
    g.appui("X")
    g.verifier("La radio joue, puis Spotify : le direct est fermé",
               attendre(L._en_lecture) and L.joueur.direct is None and L.source == "spotify" and L.radio is None)
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    g.ouvrir_playlist(2)
    g.appui("X")
    g.verifier("La radio joue, puis un fichier : le direct est fermé, le fichier joue",
               g.joue_local() and L.source == "local" and L.joueur.direct is None and L.joueur.joue and L.radio is None)
    g.dans_la_boucle(lambda: L.joueur.aller(100))
    ouvrir_radio(g)
    positions = g.positions()
    g.verifier("Un fichier joue, puis la radio : le fichier s'arrête, sa position est gardée",
               attendre(lambda: en_direct(L)) and not L.joueur.joue and L.local is None
               and 99 < positions.get("local:Fichiers 1/" + communs.FICHIERS[0], 0) < 104, str(positions))
    g.ouvrir_playlist(2)
    g.appui("X")
    g.verifier("Retour au fichier : il reprend 5 s avant", g.joue_local() and 93 < L.joueur._position() < 101,
               f"{L.joueur._position():.0f} s")


# Internet

def essai_coupure(g):
    L = lecteur(g)
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    g.eteindre()
    L.joueur.directs.clear()
    debut = time.monotonic()
    L.joueur.reponse = "refus"
    pendant = attendre(lambda: L._vue()["lecture"] and L._vue()["lecture"].get("attend"))
    ok = attendre(lambda: L.ecran == "playlists", 8)
    essais = ecarts([debut] + L.joueur.directs)
    g.verifier("Le direct se coupe : trois essais, de plus en plus espacés",
               pendant and len(essais) == 3 and all(e >= v for e, v in zip(essais, ESSAIS)) and essais == sorted(essais), lisible(essais))
    g.verifier("Ensuite, comme Spotify sans Internet : la liste, sur la première playlist hors ligne, écran allumé",
               ok and L.sel_playlist == 2 and L.allume and L.joueur.direct is None and not L._joue())
    time.sleep(2)
    g.verifier("Plus aucun essai après", len(L.joueur.directs) == 3)
    g.verifier("Internet est là, mais pas la radio : les parents le voient",
               L.derniere_erreur and L.derniere_erreur["texte"] == "une radio ne répond pas", str(L.derniere_erreur))
    L.joueur.reponse = "son"
    g.appui("Y")
    g.appui("X")
    g.verifier("Y puis X : elle peut relancer la radio", attendre(lambda: en_direct(L)) and L.radio["essais"] == 0)


def essai_coupure_courte(g):
    L = lecteur(g)
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    L.joueur.reponse = "refus"
    attendre(lambda: len(L.joueur.directs) == 2)
    g.garder_image("radio_attend")
    L.joueur.reponse = "son"
    ok = attendre(lambda: en_direct(L), 4)
    essais = L.radio["essais"]
    g.verifier("Coupure courte : le direct reprend seul, l'écran ne change pas",
               ok and 1 <= essais <= 2 and L.ecran == "lecture" and L.derniere_erreur is None, f"{essais} essai(s)")
    g.verifier("Après un moment stable, le compte des essais repart de zéro", attendre(lambda: L.radio["essais"] == 0, 4))


def essai_jamais_de_boucle(g):
    """Une radio qui répond un instant, puis se coupe, à chaque fois."""
    L = lecteur(g)
    ouvrir_radio(g)
    fin = time.monotonic() + 9
    while time.monotonic() < fin and L.ecran == "lecture":
        attendre(lambda: en_direct(L) or L.ecran != "lecture", 2)
        L.joueur.reponse = "refus"
        attendre(lambda: not en_direct(L), 2)
        L.joueur.reponse = "son"
    g.verifier("Radio qui se coupe à chaque fois : quatre connexions en tout, puis la liste",
               L.ecran == "playlists" and len(L.joueur.directs) == 4 and min(ecarts(L.joueur.directs)) >= ESSAIS[0],
               lisible(ecarts(L.joueur.directs)))


def essai_sans_son(g):
    L = lecteur(g, musique=False)
    L.joueur.reponse = "silence"
    ouvrir_radio(g)
    debut = L.joueur.directs[0]
    attendre(lambda: L.radio["essais"] == 1, SILENCE + 2)
    apres = time.monotonic() - debut
    g.verifier("La radio se connecte, mais aucun son ne vient : c'est une coupure, après le délai prévu",
               SILENCE - 0.1 <= apres <= SILENCE + 0.5, f"{apres:.2f} s")
    g.appui("X")
    n = len(L.joueur.directs)
    time.sleep(1.5)
    g.verifier("X pendant les essais : ils s'arrêtent", len(L.joueur.directs) == n and not L._joue() and L.ecran == "lecture")
    L.joueur.panne(definitive=True)
    g.appui("X")
    g.verifier("Le moteur audio ne répond plus : essais, puis la liste, même sans playlist hors ligne",
               attendre(lambda: L.ecran == "playlists" and not L._joue(), 8))


def essai_sans_internet(g):
    L = lecteur(g)
    L.simuler_hors_ligne(True)
    attendre(L._hors_ligne)
    g.aller_aux_playlists()
    g.appui("B")
    g.garder_image("radio_grise")
    g.appui("X")
    g.verifier("Sans Internet : la radio est grisée, X ne fait rien",
               L.sel_playlist == 1 and not L._disponible(L.playlists[1]) and L.ecran == "playlists" and not L.joueur.directs)
    L.simuler_hors_ligne(False)
    attendre(lambda: not L._hors_ligne())
    g.appui("X")
    attendre(lambda: en_direct(L))
    n = len(L.joueur.directs)
    L.simuler_hors_ligne(True)
    ok = attendre(lambda: L.ecran == "playlists", 6)
    g.verifier("Internet coupé pendant l'écoute : la liste, sur la première playlist hors ligne",
               ok and L.sel_playlist == 2 and L.joueur.direct is None)
    g.verifier("Sans réseau, la radio n'est pas appelée. Ce n'est pas une erreur pour les parents",
               len(L.joueur.directs) == n and L.derniere_erreur is None, str(L.derniere_erreur))
    g.appui("Y")
    lecture = L._vue()["lecture"]
    g.garder_image("radio_lecture_hors_ligne")
    g.appui("X")
    g.verifier("Écran Lecture sans Internet : nuage barré, X ne fait rien",
               L.ecran == "lecture" and lecture["indisponible"] and len(L.joueur.directs) == n and not L._joue())


def essai_soloist_absent(g):
    L = lecteur(g, musique=False)
    L.soloist.sur_evenement({"type": "_deconnecte"})
    attendre(lambda: not L.soloist_ok)
    ouvrir_radio(g)
    g.verifier("Soloist ne répond pas : la radio marche quand même",
               attendre(lambda: en_direct(L)) and L._vue()["soloist_ok"] and not L._vue()["autre_appareil"])


# Veille et mode configuration

def essai_veille(g):
    L = lecteur(g)
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    g.appui("Y", duree=3.3)
    n = len(L.joueur.directs)
    ferme = L.ecran == "veille" and L.joueur.direct is None and not L._joue()
    time.sleep(1.5)
    g.verifier("Veille : le direct est fermé, et aucun essai pendant la veille", ferme and len(L.joueur.directs) == n)
    g.appui("Y", duree=2.3)
    g.verifier("Réveil : l'écran Lecture, la radio est arrêtée", L.ecran == "lecture" and L.source == "radio" and not L._joue())
    g.appui("X")
    g.verifier("X : elle reprend au direct", attendre(lambda: en_direct(L)) and len(L.joueur.directs) == n + 1)
    L.joueur.reponse = "refus"
    attendre(lambda: L.radio["essais"] == 1)
    g.dans_la_boucle(L._mettre_en_veille)
    n = len(L.joueur.directs)
    time.sleep(2)
    g.verifier("Veille pendant les essais de reprise : ils s'arrêtent", len(L.joueur.directs) == n and L.ecran == "veille")


def essai_veille_automatique(g):
    L = lecteur(g, cfg={"veille_avec_musique": 2 / 60, "veille_sans_musique": 1 / 60})
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    debut = L.dernier_appui
    ok = attendre(lambda: L.ecran == "veille", 5)
    apres = time.monotonic() - debut
    g.verifier("Veille automatique : la radio compte comme de la musique, puis le direct est fermé",
               ok and 1.9 <= apres <= 2.6 and L.joueur.direct is None, f"{apres:.2f} s")


def essai_configuration(g):
    L = lecteur(g)
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    g.dans_la_boucle(L._entrer_configuration)
    n, ferme = len(L.joueur.directs), L.joueur.direct is None and L.ecran == "config"
    time.sleep(1)
    g.appui("Y")
    g.verifier("Mode configuration : le direct est fermé. Ensuite, l'écran Lecture, sans reprise seule",
               ferme and L.ecran == "lecture" and len(L.joueur.directs) == n and not L._joue())


# Parents

def essai_reglages(g):
    L = lecteur(g)
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    g.dans_la_boucle(lambda: L._nouveaux_reglages({"radios": [AUTRE, {**RADIO, "nom": "Nouveau nom"}]}))
    g.verifier("Radio ajoutée, déplacée et renommée par les parents : visible tout de suite, sans coupure",
               noms(L)[1:3] == ["Autre radio", "Nouveau nom"] and L._vue()["lecture"]["nom"] == "Nouveau nom"
               and L._vue()["playlist_en_cours"] == 2 and len(L.joueur.directs) == 1 and en_direct(L), str(noms(L)))
    g.dans_la_boucle(lambda: L._nouveaux_reglages({"radios": []}))
    time.sleep(0.5)
    g.verifier("Radio retirée pendant l'écoute : elle disparaît de la liste, et continue",
               "Nouveau nom" not in noms(L) and L.ecran == "lecture" and en_direct(L) and L._vue()["lecture"]["nom"] == "Radio essai")
    g.appui("X")
    g.appui("Y")
    g.verifier("Puis X : elle s'arrête pour de bon, et la liste revient",
               L.ecran == "playlists" and L.radio is None and L.joueur.direct is None and len(L.joueur.directs) == 1)
    g.dans_la_boucle(lambda: L._nouveaux_reglages({"radios": [RADIO]}))
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    g.appui("X")
    g.dans_la_boucle(lambda: L._nouveaux_reglages({"radios": []}))
    time.sleep(0.3)
    n = len(L.joueur.directs)
    ecran = L.ecran
    g.appui("Y")
    g.verifier("Radio arrêtée avec X, puis retirée par les parents : la liste revient, X ne la relance pas",
               ecran == "playlists" and L.radio is None and L.source == "spotify" and len(L.joueur.directs) == n)
    g.dans_la_boucle(lambda: L._nouveaux_reglages({"radios": [RADIO]}))
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    g.dans_la_boucle(L._entrer_configuration)
    g.dans_la_boucle(lambda: L._nouveaux_reglages({"radios": []}))
    time.sleep(0.8)
    g.appui("Y")
    g.verifier("Retirée pendant le mode configuration : ensuite, la liste", L.ecran == "playlists" and L.radio is None)
    g.dans_la_boucle(lambda: L._nouveaux_reglages({"volume": 40}))
    g.verifier("Un réglage reçu sans radios : les playlists restent", len(noms(L)) == 4, str(noms(L)))


def essai_controle(g):
    A, N = RADIO["adresse"], "Radio"

    def lire(radios):
        bons, refuses = reglages.controler({"radios": radios, "volume": 40})
        return bons.get("radios"), [r["raison"] for r in refuses], bons.get("volume")
    g.verifier("Réglage « radios » : une adresse https et un nom, sans doublon",
               lire([RADIO, {"adresse": A, "nom": "Encore"}, AUTRE]) == ([RADIO, AUTRE], [], 40) and lire([]) == ([], [], 40))
    faux = {
        "une liste est attendue": "x", "radio n° 1 : une adresse et un nom sont attendus": [A],
        "radio n° 1 : une adresse https:// est attendue": [{"adresse": "http://radio.exemple/a", "nom": N}],
        "radio n° 1 : adresse illisible": [{"adresse": "file:///etc/passwd", "nom": N}],
        "radio n° 2 : un nom est attendu": [RADIO, {"adresse": A + "2", "nom": "  "}],
        "radio n° 1 : nom illisible (60 caractères au plus)": [{"adresse": A, "nom": "x" * 61}],
        "10 au plus": [{"adresse": f"{A}{k}", "nom": N} for k in range(11)]}
    vues = {raison: lire(valeur) for raison, valeur in faux.items()}
    g.verifier("Radio fausse : la liste est refusée avec sa raison, les autres réglages restent",
               all(v == (None, [raison], 40) for raison, v in vues.items()), str([v for r, v in vues.items() if v[1] != [r]]))
    for adresse in (None, 3, "https://", "https://a b.fr/x", "https://moi:mot@exemple.fr/x", "https://x.fr/\n--script=y"):
        if lire([{"adresse": adresse, "nom": N}])[0] is not None:
            g.verifier(f"Adresse refusée : {adresse!r}", False)
    g.verifier("Mot inconnu dans une radio : ignoré seul, et signalé",
               lire([{**RADIO, "Nom": "x"}]) == ([RADIO], ["radio n° 1 : mot inconnu ignoré (mots possibles : adresse et nom)"], 40))
    reglages.garder(g.local, {"radios": [RADIO]}, [], None, None)
    g.verifier("Gardées pour un redémarrage sans Internet", reglages.charger(g.local)["valeurs"] == {"radios": [RADIO]})


def essai_etat_et_signaux(g):
    L = lecteur(g, radios=[AUTRE])
    g.ouvrir_playlist(0)
    g.appui("X")
    attendre(L._en_lecture)
    time.sleep(3.5)                             # assez pour un titre passé
    ouvrir_radio(g)
    attendre(lambda: en_direct(L))
    time.sleep(1.2)
    etat = L.etat_pour_parents()
    g.verifier("État pour les parents : le nom de la radio et « En direct »", etat["lecture"] == {
        "titre": None, "nom": "Autre radio", "playlist": "En direct", "etat": "lecture", "source": "radio"}, str(etat["lecture"]))
    tout = json.dumps(etat) + json.dumps(L.resume(), default=str)
    g.verifier("Le code personnel d'une adresse n'est jamais dans l'état", "SECRET" not in tout
               and etat["reglages"]["appliques"]["radios"] == [{**AUTRE, "adresse": AUTRE["adresse"].split("?")[0] + "?…"}])
    g.appui("X")
    arret = L.etat_pour_parents()["lecture"]["etat"]
    g.ouvrir_playlist(0)
    g.appui("X")
    time.sleep(1)
    g.verifier("Rien dans les signaux ni les suggestions, même pour le titre quitté",
               arret == "pause" and not L.signaux.evenements and not (g.local / "signaux.jsonl").exists() and not etat["suggestions"],
               str(L.signaux.evenements))
    g.verifier("La page du simulateur : « direct », sans position", L.resume()["radio"] is None and L._item_uri() in TITRES_SPOTIFY)


# Vrais moteurs

class CommandesMpv(joueur_local.JoueurMpv):
    """Le vrai pilote de mpv, sans mpv : il note les commandes."""

    def __init__(self):
        self.envoyees = []

    def _commande(self, *args):
        self.envoyees.append(args if not isinstance(args[0], dict) else args[0])
        return {"error": "success", "data": 12.5}


def essai_commandes_mpv(g):
    m = CommandesMpv()
    duree = m.ouvrir("/musique/a.mp3", 7.25, 0.3)
    m.jouer()
    g.verifier("Fichiers avec mpv : exactement les mêmes commandes qu'avant", duree == 12.5 and m.envoyees == [
        ("set_property", "pause", True), ("set_property", "volume", 30), ("set_property", "start", "7.2"),
        ("loadfile", "/musique/a.mp3", "replace"), ("get_property", "duration"), ("set_property", "pause", False)], str(m.envoyees))
    m.envoyees.clear()
    m.ouvrir_direct(RADIO["adresse"], 0.3)
    options = m.envoyees[-1]["options"]
    g.verifier("Direct avec mpv : certificat contrôlé, seulement du son, peu de mémoire",
               m.envoyees[-1]["url"] == RADIO["adresse"] and options["tls-verify"] == "yes" and "format_whitelist" in options["demuxer-lavf-o"]
               and options["demuxer-max-back-bytes"] == "0" and ("get_property", "duration") not in m.envoyees
               and ("set_property", "start", "none") in m.envoyees)
    code = Path(joueur_local.__file__).read_text()
    g.verifier("mpv est lancé sans script extérieur", '"--ytdl=no"' in code and '"--load-scripts=no"' in code)
    g.verifier("mpv ne reprend pas le volume gardé pour Soloist, et n'y touche pas (niveau réel : essai_volume.py)",
               'env={**os.environ, "PIPEWIRE_PROPS": self.FLUX}' in code and joueur_local.JoueurMpv.FLUX == "{ state.restore-props = false }")


def fichier_wav(g, secondes):
    chemin = g.musique / "essai.wav"
    with wave.open(str(chemin), "wb") as w:
        w.setparams((1, 2, 8000, 0, "NONE", ""))
        w.writeframes(struct.pack("<h", 0) * int(8000 * secondes))
    return chemin


def vrai_joueur(g):
    joueur = joueur_local.creer_joueur()
    if isinstance(joueur, joueur_local.JoueurMpv):
        joueur._prise = str(g.local / "mpv.sock")       # deux groupes en même temps : chacun son mpv
    return joueur


def essai_vrai_moteur(g):
    joueur, radio = vrai_joueur(g), FauxDirect()

    def son():
        return (joueur.etat_direct() or {}).get("joue")

    def fini():
        return (joueur.etat_direct() or {"fini": True})["fini"]
    try:
        moteur = type(joueur).__name__
        for forme in ("aac", "mp3"):
            debut = time.monotonic()
            joueur.ouvrir_direct(f"{radio.base}/direct.{forme}", 0.0)
            demande = time.monotonic() - debut
            ok = attendre(son, 8)
            apres = time.monotonic() - debut
            time.sleep(1.5)
            g.verifier(f"{moteur}, {forme.upper()} : le direct joue, sans attendre pendant l'ouverture",
                       ok and son() and not fini() and demande < 2 and len(radio.clients) == 1, f"rendu en {demande:.2f} s, son après {apres:.2f} s")
        joueur.arreter()
        g.verifier(f"{moteur} : arrêté, la connexion est fermée", attendre(lambda: not radio.clients, 3) and not son() and fini())
        chemin = fichier_wav(g, 60)
        duree = joueur.ouvrir(chemin, 40.0, 0.0)      # une histoire reprise au milieu
        etat = joueur.etat()
        joueur.jouer()
        time.sleep(0.8)
        suite = joueur.etat()
        g.verifier(f"{moteur} : un fichier après la radio, comme d'habitude", duree and abs(duree - 60) < 0.1 and not etat["joue"]
                   and abs(etat["position"] - 40) < 0.2 and suite["joue"] and 40.3 < suite["position"] < 41.2, f"{duree} {etat} {suite}")
        debut = time.monotonic()
        joueur.ouvrir_direct(f"{radio.base}/direct.aac", 0.0)
        g.verifier(f"{moteur} : la radio après un fichier, sans chercher sa position", attendre(son, 4),
                   f"son après {time.monotonic() - debut:.2f} s")
        radio.mode = "absent"
        radio.couper()
        debut = time.monotonic()
        ok = attendre(lambda: not son(), 15)
        g.verifier(f"{moteur} : la radio tombe, le son s'arrête et c'est vu", ok, f"après {time.monotonic() - debut:.1f} s")
        joueur.ouvrir_direct(f"{radio.base}/direct.aac", 0.0)
        g.verifier(f"{moteur} : adresse absente (404), c'est fini", attendre(fini, 5) and not son())
        radio.mode = "silence"
        joueur.ouvrir_direct(f"{radio.base}/direct.aac", 0.0)
        time.sleep(3)
        g.verifier(f"{moteur} : connexion sans son, il ne dit pas qu'il joue", not son())
        if isinstance(joueur, joueur_local.JoueurMpv):
            for radio.mode, adresse in (("liste", "liste.mp3"), ("liste", "liste.m3u"), ("renvoi", "renvoi.mp3")):
                joueur.ouvrir_direct(f"{radio.base}/{adresse}", 0.0)
                attendre(lambda: son() or fini(), 5)
                time.sleep(0.5)
            g.verifier("mpv : ni une liste d'adresses, ni un renvoi vers une autre ne sont suivis",
                       not any("cible" in d for d in radio.demandes) and "/renvoi.mp3" in radio.demandes, str(radio.demandes[-4:]))
    finally:
        joueur._fermer()


def essai_bout_en_bout(g):
    """Du bouton X au son, avec le vrai moteur et le faux direct. Puis la radio tombe."""
    joueur, radio = vrai_joueur(g), FauxDirect()
    try:
        L = lecteur(g, radios=[{"adresse": radio.base + "/direct.aac", "nom": "Radio essai"}], joueur=joueur, cfg={"volume": 0})
        ouvrir_radio(g)
        ok = attendre(lambda: en_direct(L), 8)
        g.verifier("Du bouton au son, avec le vrai moteur", ok and L.ecran == "lecture" and len(radio.clients) == 1)
        g.appui("X")
        ferme = attendre(lambda: not radio.clients, 3)
        g.appui("X")
        g.verifier("X ferme la connexion, X la rouvre au direct", ferme and attendre(lambda: en_direct(L), 8) and len(radio.clients) == 1)
        radio.mode = "absent"
        radio.couper()
        g.verifier("La radio tombe : quelques essais, puis la liste",
                   attendre(lambda: L.ecran == "playlists", 25) and L.sel_playlist == 2 and not L._joue())
        n = len(radio.demandes)
        time.sleep(1.5)
        g.verifier("Puis plus aucune demande", len(radio.demandes) == n)
    finally:
        joueur._fermer()


GROUPES = [essai_liste, essai_boutons, essai_volume_max, essai_une_seule_source, essai_coupure, essai_coupure_courte,
           essai_jamais_de_boucle, essai_sans_son, essai_sans_internet, essai_soloist_absent, essai_veille,
           essai_veille_automatique, essai_configuration, essai_reglages, essai_controle, essai_etat_et_signaux,
           essai_commandes_mpv, essai_vrai_moteur, essai_bout_en_bout]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--images", help="dossier où garder des images de l'écran")
    parser.add_argument("--bavard", action="store_true", help="afficher les messages du lecteur")
    args = parser.parse_args()
    communs.preparer(args.bavard)
    app.creer_joueur = JoueurRadio
    app.RADIO_SILENCE, app.RADIO_FINI, app.RADIO_ESSAIS, app.RADIO_STABLE = SILENCE, FINI, ESSAIS, STABLE
    app.SUIVI_LOCAL = 0.1
    sys.exit(communs.lancer(GROUPES, args.images))


if __name__ == "__main__":
    main()

"""Essais automatiques de la relance de Soloist, quand Internet est là et que Soloist reste sans compte
Spotify.

Avec un faux Soloist et une fausse commande systemctl. Le vrai Soloist n'est jamais touché, ni le dossier
local/. Les attentes sont raccourcies.

    python3 outils/essai_soloist.py
"""
import argparse
import base64
import hashlib
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import essais_communs as communs  # noqa: E402
from essais_communs import attendre  # noqa: E402

from lecteur import app, soloist, wifi  # noqa: E402

VRAIES = app.SOLOIST_SEUL, app.RELANCES
SEUL, RELANCES = 0.6, (0.4, 0.8, 1.2, 1.6)      # au lieu de 20 s, puis 1, 5, 15 et 30 min
AVIS = "Spotify ne se connecte pas, même après plusieurs relances"
SERVICE = Path(__file__).resolve().parent.parent / "installation" / "lecteur.service"


class SoloistSansCompte(communs.FauxSoloist):
    """Il répond, mais il n'est pas connecté au compte Spotify, comme après un démarrage sans Internet."""
    compte = False
    redemarrage = 0.1       # secondes

    def _connexion(self):
        self.sur_evenement({"type": "_connecte"})
        self.sur_evenement({"type": "auth_state", "logged_in": self.compte})
        if self.compte:
            self.sur_evenement(self._etat())

    def compte_connecte(self, connecte):
        self.compte = connecte
        self.sur_evenement({"type": "auth_state", "logged_in": connecte})

    def arret(self):
        self.sur_evenement({"type": "_deconnecte"})

    def relance(self, reussit):
        self.arret()
        self.compte = reussit
        threading.Timer(self.redemarrage, self._connexion).start()


class Essai:
    """Un lecteur du Pi, sans Internet au départ. Les vérifications d'Internet sont données à la main."""

    def __init__(self, g, reussit=lambda n: False, verifie=None, relancer=True, **plus):
        self.relances, self.reussit = [], reussit

        def avant(L):
            L.prochaine_verification = float("inf")
            L.relancer_soloist = self.relancer if relancer else None
        self.L = g.lecteur(avant_demarrage=avant, compte=False, **plus)
        self.g = g
        attendre(lambda: self.L.spotify_connecte is False)
        if verifie is not None:
            self.internet(verifie)

    def relancer(self):
        self.relances.append(time.monotonic())
        self.L.soloist.relance(self.reussit(len(self.relances)))

    def internet(self, la):
        self.debut = time.monotonic()
        self.L.q.put(("reseau", la))

    def attentes(self):
        """Durées entre le retour d'Internet et la 1re relance, puis entre les relances."""
        return [b - a for a, b in zip([self.debut] + self.relances, self.relances)]


def proches(mesurees, voulues, marge=0.3):
    """La boucle du lecteur tourne toutes les 0.05 s : une relance peut venir un tour plus tôt."""
    return len(mesurees) >= len(voulues) and all(v - 0.06 <= m <= v + marge for m, v in zip(mesurees, voulues))


def arrondies(durees):
    return " ".join(f"{d:.2f}" for d in durees) + " s"


# Quand relancer

def essai_retour_internet(g):
    e = Essai(g, reussit=lambda n: True, verifie=False)
    time.sleep(SEUL * 2)
    avant = len(e.relances)
    e.internet(True)
    ok = attendre(lambda: e.L.spotify_connecte, 4)
    g.verifier("Démarré sans Internet : relancé une fois, 20 s (ici 0.6 s) après le retour, puis connecté",
               avant == 0 and ok and proches(e.attentes(), [SEUL]) and len(e.relances) == 1, arrondies(e.attentes()))
    g.verifier("Les playlists Spotify ne sont plus grises", e.L._disponible(e.L.playlists[0]))
    time.sleep(SEUL + sum(RELANCES[:2]))
    g.verifier("Une fois connecté : plus aucune relance, aucun avis pour les parents",
               len(e.relances) == 1 and e.L.derniere_erreur is None, str(e.L.derniere_erreur))


def essai_se_connecte_seul(g):
    e = Essai(g, verifie=True)
    time.sleep(SEUL / 2)
    e.L.soloist.compte_connecte(True)
    time.sleep(SEUL * 2)
    g.verifier("Soloist se connecte seul pendant les 20 s : pas de relance", not e.relances)
    e.L.soloist.compte_connecte(False)
    e.debut = time.monotonic()
    attendre(lambda: e.relances)
    g.verifier("Compte perdu plus tard, avec Internet : relancé après 20 s", proches(e.attentes(), [SEUL]), arrondies(e.attentes()))


def essai_internet_pas_verifie(g):
    e = Essai(g)
    time.sleep(SEUL * 2.5)
    g.verifier("Internet jamais vérifié : pas de relance, même si le lecteur le croit là au départ",
               e.L.en_ligne and not e.L._hors_ligne() and not e.relances)
    e.internet(True)
    attendre(lambda: e.relances)
    g.verifier("Internet vérifié : relancé", proches(e.attentes(), [SEUL]), arrondies(e.attentes()))


def essai_wifi_absent(g):
    w = wifi.WifiSimule(delai_connexion=1000)
    w._rallume_a = time.monotonic()
    e = Essai(g, wifi_simule=w, verifie=True)
    time.sleep(SEUL * 2.5)
    g.verifier("Wi-Fi pas connecté : pas de relance", not e.relances)
    w.delai_connexion = 0
    time.sleep(SEUL * 2)
    g.verifier("Wi-Fi connecté : on attend une vraie vérification d'Internet", not e.relances)
    e.internet(True)
    g.verifier("Wi-Fi connecté et Internet vérifié : relancé", attendre(lambda: e.relances))


def essai_wifi_perdu(g):
    """Internet est vérifié, puis le Wi-Fi se perd. Aucune nouvelle vérification ne le dit au lecteur."""
    w = wifi.WifiSimule(delai_connexion=0)
    e = Essai(g, wifi_simule=w, verifie=True)
    vu = attendre(lambda: e.L.internet_vu)
    w._rallume_a, w.delai_connexion = time.monotonic(), 1000
    time.sleep(SEUL * 2.5)
    g.verifier("Wi-Fi perdu après une vérification réussie : pas de relance", vu and not e.relances)
    w.delai_connexion = 0
    time.sleep(SEUL * 2)
    g.verifier("Wi-Fi revenu : pas de relance sans nouvelle vérification d'Internet", not e.relances)
    e.internet(True)
    attendre(lambda: e.relances)
    g.verifier("Internet vérifié de nouveau : Soloist a encore ses 20 s, puis il est relancé",
               proches(e.attentes(), [SEUL]), arrondies(e.attentes()))


def essai_soloist_absent(g):
    """Version expirée (code 10), ou panne : systemd s'en occupe."""
    e = Essai(g, verifie=True)
    e.L.soloist.arret()
    time.sleep(SEUL * 3)
    g.verifier("Soloist ne répond pas : le lecteur ne le relance jamais", not e.relances and not e.L.soloist_ok)
    e.L.soloist._connexion()
    e.debut = time.monotonic()
    attendre(lambda: e.relances)
    g.verifier("Il répond à nouveau, sans compte : il a encore ses 20 s, puis il est relancé",
               proches(e.attentes(), [SEUL]), arrondies(e.attentes()))


def essai_attentes(g):
    e = Essai(g, verifie=True)
    avis = []

    def suivre():
        fin = time.monotonic() + 12
        while len(e.relances) < 6 and time.monotonic() < fin:
            if len(e.relances) == 5:
                e.L.soloist.redemarrage = 0.5       # le temps de voir la déconnexion
            if e.L.derniere_erreur and not avis:
                avis.append((len(e.relances), e.L.derniere_erreur["texte"]))
            time.sleep(0.01)
    suivre()
    coupe = attendre(lambda: not e.L.soloist_ok, 2)     # la 6e relance : il s'arrête, puis répond
    repond = attendre(lambda: e.L.soloist_ok, 3)
    # Après une relance, Soloist redémarre et retrouve ses 20 s : les attentes plus courtes n'existent pas en vrai.
    voulues = [SEUL] + [max(a, SEUL + 0.1) for a in RELANCES] + [RELANCES[-1]]
    g.verifier("Il ne se connecte jamais : attentes de plus en plus longues, puis toujours la dernière",
               proches(e.attentes(), voulues, 0.35), arrondies(e.attentes()))
    g.verifier("Un seul avis pour les parents, à la 3e relance", avis == [(3, AVIS)] or avis == [(2, AVIS)], str(avis))
    etat = e.L.etat_pour_parents()
    g.verifier("Les parents le voient dans l'état, et Soloist répond",
               coupe and repond and (etat["derniere_erreur"] or {}).get("texte") == AVIS and etat["spotify"]["soloist"],
               f"arrêt vu : {coupe}, réponse vue : {repond}, {etat['spotify']}")
    g.verifier("Vraies attentes : 20 s, puis 1, 5, 15 et 30 min", VRAIES == (20, (60, 300, 900, 1800)), str(VRAIES))


def essai_remise_a_zero(g):
    e = Essai(g, verifie=True, reussit=lambda n: n == 3)
    attendre(lambda: e.L.spotify_connecte, 6)
    trois = len(e.relances)
    e.relances.clear()
    e.reussit = lambda n: False
    e.L.soloist.compte_connecte(False)
    e.debut = time.monotonic()
    attendre(lambda: len(e.relances) >= 2, 4)
    g.verifier("Connecté, puis perdu : les attentes repartent du début",
               trois == 3 and proches(e.attentes(), [SEUL, SEUL + 0.1]), arrondies(e.attentes()))
    attendre(lambda: len(e.relances) >= 3, 4)
    e.relances.clear()
    e.internet(False)
    time.sleep(SEUL * 2.5)
    pendant = len(e.relances)
    e.internet(True)
    attendre(lambda: len(e.relances) >= 2, 4)
    g.verifier("Nouvelle coupure : aucune relance sans Internet, puis les attentes repartent du début",
               pendant == 0 and proches(e.attentes(), [SEUL, SEUL + 0.1]), arrondies(e.attentes()))


def essai_mac(g):
    e = Essai(g, verifie=True, relancer=False)
    time.sleep(SEUL * 3)
    g.verifier("Sur le Mac : jamais de relance", not e.relances and e.L.relances == 0 and e.L.derniere_erreur is None)
    avant = soloist.sys
    try:
        choix = {}
        for systeme in ("darwin", "linux"):
            soloist.sys = types.SimpleNamespace(platform=systeme)
            for valeur in (None, "systemd", "autre"):
                choix[systeme, valeur] = soloist.creer_relance({"LECTEUR_SOLOIST": valeur} if valeur else {})
    finally:
        soloist.sys = avant
    g.verifier("La relance existe seulement sur Linux, avec la variable du service",
               [k for k, v in choix.items() if v] == [("linux", "systemd")]
               and choix["linux", "systemd"] is soloist.relancer, str([k for k, v in choix.items() if v]))
    g.verifier("Le service du Pi la demande", "\nEnvironment=LECTEUR_SOLOIST=systemd\n" in SERVICE.read_text())


# Ce qu'elle voit et entend

def essai_repos(g):
    e = Essai(g, verifie=True)
    g.dans_la_boucle(e.L._mettre_en_veille)
    e.L.wifi.rallumer()             # le pire cas : la veille attend un podcast, le Wi-Fi est encore là
    e.L.wifi.delai_connexion = 0
    time.sleep(0.1)
    e.internet(True)
    time.sleep(SEUL * 3)
    vu = e.L.internet_vu
    g.verifier("En veille, même avec Internet : pas de relance", vu and e.L.ecran == "veille" and not e.relances)
    g.dans_la_boucle(e.L._reveiller)
    e.debut = time.monotonic()
    attendre(lambda: e.relances)
    g.verifier("Au réveil : Soloist a ses 20 s, puis il est relancé", proches(e.attentes(), [SEUL]), arrondies(e.attentes()))
    g.dans_la_boucle(lambda: setattr(e.L, "ecran", "config"))
    n = len(e.relances)
    time.sleep(SEUL * 3)
    g.verifier("En mode configuration : pas de relance", len(e.relances) == n)


def essai_reveil(g):
    """Le Wi-Fi est coupé en veille. Au réveil, Soloist ne retrouve pas son compte."""
    e = Essai(g, reussit=lambda n: True, verifie=True)
    e.L.soloist.compte_connecte(True)
    g.dans_la_boucle(e.L._mettre_en_veille)
    attendre(lambda: not e.L.wifi.allume)
    e.L.soloist.compte_connecte(False)
    time.sleep(SEUL * 2)
    pendant = len(e.relances)
    g.dans_la_boucle(e.L._reveiller)
    ok = attendre(lambda: e.L.spotify_connecte, 5)
    g.verifier("Réveil après une veille sans Wi-Fi : le compte revient, avec une seule relance",
               pendant == 0 and ok and len(e.relances) == 1, f"{len(e.relances)} relance(s)")


def essai_histoire_en_cours(g):
    g.creer_musique()
    e = Essai(g, verifie=False)
    g.dans_la_boucle(lambda: e.L._jouer_local(1, 1))
    g.dans_la_boucle(lambda: setattr(e.L, "ecran", "lecture"))
    chemin, commandes = e.L.joueur.chemin, len(e.L.soloist.commandes)
    ecrans, arrets, debut, position = set(), 0, time.monotonic(), e.L.joueur.etat()["position"]
    e.internet(True)
    while time.monotonic() - debut < SEUL + 2.2:
        vue = e.L._vue()
        ecrans.add((e.L.ecran, vue["soloist_ok"], e.L.allume))
        arrets += not e.L.joueur.etat()["joue"]
        time.sleep(0.02)
    avance = e.L.joueur.etat()["position"] - position
    g.verifier("Histoire hors ligne pendant deux relances : elle continue, sans arrêt ni saut",
               len(e.relances) >= 2 and not arrets and e.L.joueur.chemin == chemin
               and abs(avance - (time.monotonic() - debut)) < 0.1, f"{len(e.relances)} relances, {avance:.1f} s jouées")
    g.verifier("L'écran ne change pas, et rien n'est demandé à Soloist",
               ecrans == {("lecture", True, True)} and len(e.L.soloist.commandes) == commandes, str(ecrans))


# La commande, et le vrai client du lecteur

class ServeurSoloist:
    """L'API de Soloist sur le réseau : poignée de main WebSocket, puis auth_state."""

    def __init__(self):
        self.compte, self.clients = False, []
        self.ecoute = socket.create_server(("127.0.0.1", 0))
        self.adresse = f"127.0.0.1:{self.ecoute.getsockname()[1]}"
        threading.Thread(target=self._accepter, daemon=True).start()

    def _accepter(self):
        while True:
            try:
                client, _ = self.ecoute.accept()
            except OSError:
                return
            demande = b""
            while b"\r\n\r\n" not in demande:
                demande += client.recv(4096)
            cle = next(x.split(b": ")[1] for x in demande.split(b"\r\n") if x.lower().startswith(b"sec-websocket-key"))
            accord = base64.b64encode(hashlib.sha1(cle + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
            corps = json.dumps({"type": "auth_state", "logged_in": self.compte, "is_active": False}).encode()
            client.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           b"Sec-WebSocket-Accept: " + accord + b"\r\n\r\n" + struct.pack("BB", 0x81, len(corps)) + corps)
            self.clients.append(client)

    def redemarrer(self, compte):
        self.compte = compte
        while self.clients:
            client = self.clients.pop()
            client.shutdown(socket.SHUT_RDWR)
            client.close()


_un_systemctl = threading.Lock()


class FauxSystemctl:
    """Une commande systemctl dans un dossier temporaire, en tête du PATH."""

    def __init__(self, script):
        self.script = script

    def __enter__(self):
        _un_systemctl.acquire()
        self._tmp = tempfile.TemporaryDirectory()
        self.dossier, self.path = Path(self._tmp.name), os.environ["PATH"]
        commande = self.dossier / "systemctl"
        commande.write_text(f'#!/bin/sh\necho "$@" >> "{self.dossier}/appels"\n{self.script}\n')
        commande.chmod(0o755)
        os.environ["PATH"] = f"{self.dossier}:{self.path}"
        return self

    def appels(self):
        try:
            return (self.dossier / "appels").read_text().splitlines()
        except FileNotFoundError:
            return []

    def __exit__(self, *_):
        os.environ["PATH"] = self.path
        self._tmp.cleanup()
        _un_systemctl.release()


def essai_commande(g):
    with FauxSystemctl("exit 0") as s:
        r = soloist.relancer()
        g.verifier("La commande : systemctl --user restart soloist.service, sans sudo",
                   r is None and s.appels() == ["--user restart soloist.service"], f"{r} {s.appels()}")
    with FauxSystemctl("echo secret >&2; exit 5"):
        r = soloist.relancer()
        g.verifier("Commande refusée : la raison est courte, sans le texte du système", r == "code 5", str(r))
    with FauxSystemctl("exec sleep 20"):
        soloist.RELANCE_MAX, avant = 0.5, soloist.RELANCE_MAX
        debut = time.monotonic()
        try:
            r = soloist.relancer()
        finally:
            soloist.RELANCE_MAX = avant
        g.verifier("Commande bloquée : arrêtée après le délai maximum",
                   r == "TimeoutExpired" and time.monotonic() - debut < 2 and avant <= 30, str(r))
    path = os.environ["PATH"]
    with _un_systemctl:
        os.environ["PATH"] = "/nulle-part"
        try:
            r = soloist.relancer()
        finally:
            os.environ["PATH"] = path
    g.verifier("Commande absente : pas d'erreur dans le lecteur", r == "FileNotFoundError", str(r))


def essai_commande_lente(g):
    e = Essai(g, verifie=False)
    fini = threading.Event()

    def lente():
        e.relances.append(time.monotonic())
        fini.wait(3)
        return "code 1"
    e.L.relancer_soloist = lente
    e.internet(True)
    attendre(lambda: e.relances)
    debut = time.monotonic()
    g.dans_la_boucle(lambda: None)
    reponse = time.monotonic() - debut
    ensemble = threading.Barrier(2)       # passe seulement si les deux tâches du lecteur tournent en même temps
    libres = [e.L.taches.submit(ensemble.wait, 1) for _ in range(2)]
    g.verifier("Pendant une commande lente, le lecteur répond, et ses autres tâches continuent",
               reponse < 0.3 and all(x.exception(3) is None for x in libres) and not fini.is_set(), f"{reponse:.2f} s")
    fini.set()
    g.verifier("La relance échoue : le lecteur continue et réessaiera", attendre(lambda: len(e.relances) >= 2, 3))


def essai_commande_longue(g):
    """La commande dure plus longtemps que l'attente avant la relance suivante."""
    e = Essai(g, verifie=False)
    fins = []

    def longue():
        e.relances.append(time.monotonic())
        time.sleep(RELANCES[0] * 3)
        fins.append(time.monotonic())
    e.L.relancer_soloist = longue
    e.internet(True)
    attendre(lambda: fins, 4)
    pendant = len(e.relances)
    attendre(lambda: len(e.relances) >= 2, 3)
    apres = [e.relances[1] - fins[0]] if len(e.relances) >= 2 else []
    g.verifier("Commande plus longue que l'attente : une seule relance, puis 20 s après sa fin",
               pendant == 1 and proches(apres, [SEUL]), f"{pendant} pendant, puis {arrondies(apres)}")


def essai_commande_en_erreur(g):
    e = Essai(g, verifie=False)

    def erreur():
        e.relances.append(time.monotonic())
        raise RuntimeError("essai")
    e.L.relancer_soloist = erreur
    e.internet(True)
    attendre(lambda: len(e.relances) >= 3, 5)
    g.verifier("Commande qui lève une erreur : les relances suivantes ont lieu",
               proches(e.attentes(), [SEUL, *RELANCES[:2]]), arrondies(e.attentes()))


def essai_vrai_client(g):
    """Du retour d'Internet au compte connecté : le vrai client WebSocket et une commande systemctl."""
    faux, commandes = ServeurSoloist(), []

    def relancer():
        with FauxSystemctl("exit 0") as s:
            r = soloist.relancer()
            commandes.extend(s.appels())
        faux.redemarrer(compte=True)
        return r

    def avant(L):
        L.soloist.sur_evenement = lambda ev: None
        L.soloist = soloist.Soloist(faux.adresse, lambda ev: L.q.put(("soloist", ev)))
        L.prochaine_verification = float("inf")
        L.relancer_soloist = relancer
    L = g.lecteur(avant_demarrage=avant, compte=False)
    sans_compte = attendre(lambda: L.soloist_ok and L.spotify_connecte is False and faux.clients)
    L.q.put(("reseau", True))
    ok = attendre(lambda: L.spotify_connecte, 8)
    g.verifier("Avec le vrai client du lecteur : Soloist sans compte, une commande, puis compte connecté",
               sans_compte and ok and commandes == ["--user restart soloist.service"], str(commandes))
    faux.ecoute.close()


GROUPES = [essai_retour_internet, essai_se_connecte_seul, essai_internet_pas_verifie, essai_wifi_absent,
           essai_wifi_perdu, essai_soloist_absent, essai_attentes, essai_remise_a_zero, essai_mac, essai_repos, essai_reveil,
           essai_histoire_en_cours, essai_commande, essai_commande_lente, essai_commande_longue,
           essai_commande_en_erreur, essai_vrai_client]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bavard", action="store_true", help="afficher les messages du lecteur")
    args = parser.parse_args()
    communs.preparer(args.bavard)
    app.Soloist = SoloistSansCompte
    app.SOLOIST_SEUL, app.RELANCES = SEUL, RELANCES
    sys.exit(communs.lancer(GROUPES))


if __name__ == "__main__":
    main()

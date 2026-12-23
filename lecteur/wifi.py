"""Wi-Fi du lecteur : coupé en veille, et mode configuration (ajouter un réseau en voyage).

Toutes les versions ont les mêmes fonctions.

En veille :
    couper(), rallumer()
    allume : le Wi-Fi est-il allumé ?
    connecte() : est-il allumé et relié à un réseau (pas son propre Wi-Fi) ?

Mode configuration (appelées par configuration.py, dans son propre fil : elles attendent) :
    chercher() -> liste de Reseau, du plus fort au plus faible
    ouvrir_point(nom, mot_de_passe) -> Point : le lecteur crée son propre Wi-Fi
    fermer_point()
    telephone_present() : un téléphone est-il relié au Wi-Fi du lecteur ?
    essayer(reseau, mot_de_passe, delai, annule) -> ACCEPTE, REFUSE, ABSENT ou SANS_ADRESSE.
        Un réseau accepté est gardé. Un essai raté ne change aucun réseau connu.
    un_seul_mode : verrou, tenu par le mode configuration du début à la fin

- WifiSimule : sur le Mac (simulateur et essais). Il ne touche jamais au vrai Wi-Fi.
- WifiNM (wifi_nm.py) : sur le Pi, avec NetworkManager. Utilisée seulement si le service
  du lecteur le demande (variable LECTEUR_WIFI=networkmanager), donc jamais sur un autre
  ordinateur.
"""
import os
import sys
import threading
import time
import unicodedata
from collections import namedtuple

ACCEPTE, REFUSE, ABSENT, SANS_ADRESSE = "accepté", "refusé", "absent", "sans adresse"

# Sécurité d'un réseau : « entreprise » (identifiant et mot de passe) et « ancien » (WEP) ne
# sont pas pris en charge.
WPA, WPA3, OUVERT, ENTREPRISE, ANCIEN = "wpa", "wpa3", "ouvert", "entreprise", "ancien"

# Où la page du téléphone doit répondre. `cadre` : qui peut l'afficher dans sa propre page
# (personne sur le lecteur, le simulateur seulement sur le Mac).
Point = namedtuple("Point", "adresse port interface cadre", defaults=("'none'",))


class ErreurWifi(Exception):
    pass


class Reseau:
    """Un réseau. `ssid` : les octets exacts de son nom, qui vient de l'extérieur et peut
    contenir n'importe quoi. `nom` : le même, sans danger à afficher (mais à protéger dans une
    page). `tape` : un nom tapé par le parent, peut-être caché ou pas encore allumé."""

    def __init__(self, ssid, force=0, securite=WPA, tape=False):
        self.ssid, self.force, self.securite, self.tape = bytes(ssid), force, securite, tape

    @property
    def nom(self):
        texte = unicodedata.normalize("NFC", self.ssid.decode("utf-8", "replace"))
        # Caractères de contrôle, sauts de ligne et inversions du sens de lecture : remplacés
        return "".join("\ufffd" if unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") and c != "\u200d"
                       else c for c in texte)

    @property
    def possible(self):
        return self.securite in (WPA, WPA3, OUVERT)


def meilleurs(reseaux):
    """Un seul par nom (le plus fort), sans les noms cachés, du plus fort au plus faible."""
    garde = {}
    for r in reseaux:
        if r.ssid.strip(b"\0") and (r.ssid not in garde or r.force > garde[r.ssid].force):
            garde[r.ssid] = r
    return sorted(garde.values(), key=lambda r: -r.force)


def _cle(nom):
    """Nom simplifié : sans majuscules, accents, ni différence entre ' et ’ (les téléphones
    écrivent l'un ou l'autre)."""
    t = unicodedata.normalize("NFKD", nom.replace("’", "'").replace("‘", "'")).casefold()
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


def retrouver(tape, reseaux):
    """Le réseau visible qui correspond à un nom tapé : le même nom exact, sinon le même nom à
    peu près s'il a un mot de passe (il devra être le bon). None si aucun ne correspond."""
    exact = next((r for r in reseaux if r.ssid == tape.ssid and r.possible), None)
    if exact or tape.securite == OUVERT:
        return exact
    return next((r for r in reseaux if r.possible and r.securite != OUVERT and _cle(r.nom) == _cle(tape.nom)), None)


class WifiSimule:
    """Wi-Fi fictif. Après rallumer(), il faut `delai_connexion` secondes pour retrouver
    le réseau, comme un vrai Wi-Fi."""

    PORT_PAGE = 8091        # la page du téléphone, sur le Mac seulement (127.0.0.1)

    def __init__(self, delai_connexion=5.0):
        self.delai_connexion = delai_connexion
        self.allume = True
        self._rallume_a = float("-inf")
        # Mode configuration
        self.resultat = ACCEPTE     # résultat du prochain essai, choisi dans le simulateur
        self.duree_recherche, self.duree_essai = 1.5, 2.0
        self.apparait_apres = 0.0   # « absent » pendant ce temps, puis `resultat` (partage de connexion)
        self.reseaux = [
            Reseau("Hôtel de la Plage".encode(), 82), Reseau("Café & Thé <Gare>".encode(), 64),
            Reseau("Camping 🏕️".encode(), 55), Reseau(b"Invites", 47, OUVERT),
            Reseau(b"Bureau", 40, ENTREPRISE), Reseau(b"\xff\xfe pas du texte", 22)]
        self.connus = {b"Maison": "mot de passe de la maison"}
        self.un_seul_mode = threading.Lock()
        self.point = None           # (nom, mot de passe) quand le Wi-Fi du lecteur est allumé
        self.telephone = False

    # Veille

    def couper(self):
        if self.allume:
            self.allume = False
            print("Wi-Fi (simulé) : coupé", flush=True)

    def rallumer(self):
        if not self.allume:
            self.allume = True
            self._rallume_a = time.monotonic()
            print("Wi-Fi (simulé) : rallumé", flush=True)

    def connecte(self):
        return self.allume and self.point is None and time.monotonic() - self._rallume_a >= self.delai_connexion

    # Mode configuration

    def chercher(self):
        time.sleep(self.duree_recherche)
        return meilleurs(self.reseaux)

    def ouvrir_point(self, nom, mot_de_passe):
        self.point, self.telephone = (nom, mot_de_passe), False
        print("Wi-Fi (simulé) : le lecteur crée son propre Wi-Fi", flush=True)
        return Point("127.0.0.1", self.PORT_PAGE, None, "http://127.0.0.1:* http://localhost:*")

    def fermer_point(self):
        if self.point:
            self.point, self._rallume_a = None, time.monotonic()
            print("Wi-Fi (simulé) : Wi-Fi du lecteur éteint", flush=True)

    def telephone_present(self):
        return self.telephone

    def essayer(self, reseau, mot_de_passe, delai, annule=lambda: False):
        debut = time.monotonic()
        while time.monotonic() - debut < max(self.duree_essai, min(self.apparait_apres, delai)):
            if annule():
                return ABSENT
            time.sleep(0.05)
        resultat = ABSENT if self.apparait_apres > delai else self.resultat
        if resultat == ACCEPTE:
            self.connus[reseau.ssid] = mot_de_passe
        return resultat


def creer_wifi():
    if sys.platform == "linux" and os.environ.get("LECTEUR_WIFI") == "networkmanager":
        from .wifi_nm import WifiNM
        return WifiNM()
    return WifiSimule()

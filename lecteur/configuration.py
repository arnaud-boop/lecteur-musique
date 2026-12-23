"""Mode configuration : ajouter un réseau Wi-Fi au lecteur avec un téléphone (X et Y 5 s).

Déroulement, dans son propre fil (les boutons et l'écran ne ralentissent jamais) :
1. « recherche » : le lecteur lit la liste des réseaux. Il a une seule radio : il doit le
   faire avant de créer son propre Wi-Fi.
2. « code » : le lecteur crée son Wi-Fi, avec un nom et un mot de passe nouveaux à chaque
   fois. Le code QR y connecte le téléphone. « page » : un deuxième code QR ouvre la page,
   si elle ne s'est pas ouverte seule.
3. « essai » : le parent a choisi. Le Wi-Fi du lecteur s'éteint et le réseau est essayé.
4. « accepte » : une coche, puis c'est fini. « refuse » : une croix, puis retour au code QR.
Y quitte à tout moment. Sans action pendant 10 min, le mode se termine seul. Comptent comme
une action : un bouton, le premier téléphone relié, la première ouverture de la page et un
formulaire envoyé. Un téléphone relié fait aussi des demandes tout seul : elles ne comptent pas.

Un seul mode à la fois se sert du Wi-Fi : si le parent quitte puis revient aussitôt, le
nouveau attend que l'ancien ait tout éteint.

Quoi qu'il arrive, le Wi-Fi du lecteur est éteint à la fin, et le Wi-Fi habituel revient.
Le mot de passe tapé reste en mémoire le temps de l'essai : il n'est jamais affiché.
"""
import secrets
import threading
import time
import traceback

from . import codeqr
from .page_wifi import PageWifi
from .wifi import ACCEPTE, REFUSE, SANS_ADRESSE, ErreurWifi

INACTIF = 600.0         # sans action pendant 10 min : fin du mode
ESSAI = 45.0            # réseau de la liste : essayé pendant 45 s au plus
ESSAI_TAPE = 120.0      # nom tapé : 2 min, le temps d'activer le partage de connexion
AFFICHER_ACCEPTE = 4.0
AFFICHER_REFUSE = 5.0
AVANT_COUPURE = 1.5     # le téléphone finit de recevoir la page avant que le Wi-Fi s'éteigne
PAGE_SEULE = 12.0       # téléphone relié mais page pas ouverte après 12 s : deuxième code QR
# Lettres et chiffres qu'on ne confond pas (ni 0 et O, ni 1, l et I)
SIGNES = "abcdefghijkmnpqrstuvwxyz23456789"


class Configuration:
    def __init__(self, wifi, a_internet, sur_fin):
        self.wifi = wifi
        self.a_internet = a_internet        # () -> bool, après une connexion réussie
        self.sur_fin = sur_fin              # (accepté ou non) : appelé dans notre fil, une seule fois
        self.etape = "recherche"
        self.debut_etape = time.monotonic()
        self.message, self.detail = "", ""
        self.adresse_page = None            # pour le simulateur
        self._qr = {}                       # étape -> code QR
        self._page_vue = False
        self._derniere_action = time.monotonic()
        self.inactif = INACTIF
        self._quitter = threading.Event()
        self._choix = threading.Event()
        self._demande = None                # (Reseau, mot de passe)
        nom = "".join(secrets.choice(SIGNES) for _ in range(4)).upper()
        self._nom, self._mot_de_passe = "Lecteur-" + nom, "".join(secrets.choice(SIGNES) for _ in range(12))

    def demarrer(self):
        threading.Thread(target=self._derouler, name="configuration", daemon=True).start()

    # Appelé par le lecteur

    def quitter(self):
        self._quitter.set()

    def action(self):
        self._derniere_action = time.monotonic()

    def changer_code(self):
        """X : passe d'un code QR à l'autre."""
        if self.etape in ("code", "page"):
            self._etape("page" if self.etape == "code" else "code")

    def vue(self):
        return {"etape": self.etape, "debut": self.debut_etape, "qr": self._qr.get(self.etape),
                "message": self.message, "detail": self.detail}

    # Déroulement

    def _etape(self, etape, message="", detail=""):
        self.message, self.detail = message, detail
        self.etape, self.debut_etape = etape, time.monotonic()

    def _attendre(self, duree):
        self._quitter.wait(duree)

    def _fini(self):
        return self._quitter.is_set() or time.monotonic() - self._derniere_action > self.inactif

    def _derouler(self):
        # Notre tour : un mode quitté finit d'abord sa recherche, puis éteint son Wi-Fi.
        while not self.wifi.un_seul_mode.acquire(timeout=0.1):
            if self._fini():
                self.sur_fin(False)         # rien n'a commencé : le Wi-Fi est encore à l'ancien
                return
        accepte = False
        try:
            while not self._fini() and not accepte:
                self._etape("recherche")
                reseaux = self.wifi.chercher()
                if self._fini():
                    break
                demande = self._attendre_choix(reseaux)
                if demande:
                    accepte = self._essayer(*demande)
                    del demande             # le mot de passe ne reste pas en mémoire
        except ErreurWifi as e:
            print("Mode configuration :", e, flush=True)
            self._etape("refuse", "Wi-Fi indisponible")
            self._attendre(AFFICHER_REFUSE)
        except Exception:
            traceback.print_exc()
        finally:
            self._demande = None
            try:
                self.wifi.fermer_point()
            except Exception:
                traceback.print_exc()
            self.wifi.un_seul_mode.release()
            self.sur_fin(accepte)

    def _attendre_choix(self, reseaux):
        """Wi-Fi du lecteur et page ouverts, jusqu'au choix du parent. Renvoie (Reseau, mot de
        passe), ou None s'il faut quitter."""
        self._choix.clear()
        self._demande, self._page_vue = None, False
        page = PageWifi(reseaux, self._choisi, self._page_ouverte, self.action)
        point = self.wifi.ouvrir_point(self._nom, self._mot_de_passe)
        try:
            page.ouvrir(point)
            self.adresse_page = page.adresse
            self._qr = {"code": codeqr.code_qr(codeqr.texte_wifi(self._nom, self._mot_de_passe)),
                        "page": codeqr.code_qr(page.adresse)}
            self._etape("code")
            relie_depuis = None
            while not self._fini() and not self._choix.wait(0.2):
                if relie_depuis is None and self.wifi.telephone_present():
                    relie_depuis = time.monotonic()
                    self.action()
                if relie_depuis and self.etape == "code" and not self._page_vue \
                        and time.monotonic() - relie_depuis > PAGE_SEULE:
                    relie_depuis = float("inf")     # une seule fois : X garde la main ensuite
                    self._etape("page")
            if self._choix.is_set():
                self._attendre(AVANT_COUPURE)
            return self._demande
        finally:
            self.adresse_page, self._qr = None, {}
            page.fermer()
            self.wifi.fermer_point()

    def _page_ouverte(self):
        if not self._page_vue:              # ensuite, un téléphone peut la redemander tout seul
            self._page_vue = True
            self.action()

    def _choisi(self, reseau, mot_de_passe):
        self._demande = (reseau, mot_de_passe)
        self._choix.set()

    def _essayer(self, reseau, mot_de_passe):
        self._demande = None
        self._etape("essai", reseau.nom, "Active le partage" if reseau.tape else "")
        resultat = self.wifi.essayer(reseau, mot_de_passe, ESSAI_TAPE if reseau.tape else ESSAI, self._quitter.is_set)
        self.action()
        if self._quitter.is_set() and resultat != ACCEPTE:
            return False
        print("Mode configuration : réseau", resultat, flush=True)      # jamais son nom ni son mot de passe
        if resultat == ACCEPTE:
            self._etape("accepte", "Connecté", "" if self.a_internet() else "Pas d'Internet")
            self._attendre(AFFICHER_ACCEPTE)
            return True
        self._etape("refuse", {REFUSE: "Mot de passe refusé", SANS_ADRESSE: "Le réseau ne répond pas"}.get(
            resultat, "Réseau introuvable"))
        self._attendre(AFFICHER_REFUSE)
        return False

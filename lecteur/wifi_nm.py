"""Wi-Fi du Pi, avec NetworkManager (mêmes fonctions que WifiSimule, voir wifi.py).

On parle à NetworkManager par D-Bus, jamais avec la commande nmcli : un mot de passe donné
dans une commande serait visible dans la liste des programmes. Rien de ce qui est secret
n'est affiché ni écrit par ce programme ; NetworkManager garde les mots de passe dans ses
propres fichiers, lisibles par l'administrateur seulement.

Sécurités :
- Le Wi-Fi du lecteur est lié à ce programme : s'il s'arrête brutalement, NetworkManager
  l'éteint aussitôt et revient seul au Wi-Fi habituel. Il n'est jamais enregistré.
- Un réseau à l'essai a son propre profil, qui n'est enregistré que s'il est accepté. Les
  réseaux connus ne sont jamais modifiés. Seul un ancien ajout du lecteur pour ce même nom
  est remplacé, une fois le nouveau accepté.
- Au démarrage, les restes d'une panne sont effacés et le Wi-Fi est rallumé.

Le compte « lecteur » n'est pas administrateur : installation/installer.sh lui donne les
droits nécessaires, et eux seuls (règle polkit).
"""
import threading
import time
import uuid

from jeepney import DBusAddress, HeaderFields, MatchRule, MessageType, new_method_call
from jeepney.io.blocking import open_dbus_connection

from .wifi import (ABSENT, ACCEPTE, ANCIEN, ENTREPRISE, OUVERT, REFUSE, SANS_ADRESSE, WPA, WPA3, ErreurWifi, Point,
                   Reseau, meilleurs, retrouver)

NM = "org.freedesktop.NetworkManager"
RACINE = "/org/freedesktop/NetworkManager"
PERIPHERIQUE, ACTIVE, PROFIL = NM + ".Device", NM + ".Connection.Active", NM + ".Settings.Connection"
PROPRIETES = "org.freedesktop.DBus.Properties"

ID_POINT, ID_ESSAI, ID_AJOUT = "Lecteur configuration", "Lecteur essai", "Lecteur ajout"
ADRESSE = "10.42.0.1"           # le lecteur sur son propre Wi-Fi
SUIVI = 1.0                     # état du Wi-Fi relu toutes les secondes
PAUSE_ABSENT = 2.0              # réseau pas encore visible : on réessaie après 2 s
DUREE_ESSAI = 30.0              # une tentative, au plus

# États et raisons de NetworkManager (NMDeviceState, NMDeviceStateReason)
CONNECTE, ECHEC = 100, 120              # la carte
ACTIVEE, TERMINEE = 2, 4                # une connexion active
RAISONS_REFUS = (7, 8, 9, 10, 11)       # pas de mot de passe valable, refusé par la borne
RAISONS_ADRESSE = (5, 6, 15, 16, 17)    # relié, mais la borne ne donne pas d'adresse


class Lien:
    """Une connexion D-Bus à NetworkManager. Un seul fil à la fois."""

    def __init__(self):
        self.d = open_dbus_connection(bus="SYSTEM")

    def fermer(self):
        self.d.close()

    def appeler(self, chemin, interface, methode, signature=None, *valeurs, delai=15):
        message = new_method_call(DBusAddress(chemin, bus_name=NM, interface=interface), methode, signature, valeurs)
        reponse = self.d.send_and_get_reply(message, timeout=delai)
        if reponse.header.message_type == MessageType.error:
            # Le texte de l'erreur ne contient pas de secret, mais on garde seulement son nom.
            nom = next((v for k, v in reponse.header.fields.items() if k.name == "error_name"), "inconnue")
            raise ErreurWifi(str(nom).rsplit(".", 1)[-1])
        return reponse.body

    def lire(self, chemin, interface, propriete):
        return self.appeler(chemin, PROPRIETES, "Get", "ss", interface, propriete)[0][1]

    def ecrire(self, chemin, interface, propriete, signature, valeur):
        self.appeler(chemin, PROPRIETES, "Set", "ssv", interface, propriete, (signature, valeur))

    def carte(self):
        """La première carte Wi-Fi que NetworkManager gère : (chemin, nom)."""
        for chemin in self.appeler(RACINE, NM, "GetDevices")[0]:
            if self.lire(chemin, PERIPHERIQUE, "DeviceType") == 2 and self.lire(chemin, PERIPHERIQUE, "Managed"):
                return chemin, self.lire(chemin, PERIPHERIQUE, "Interface")
        raise ErreurWifi("pas de carte Wi-Fi")

    def profils(self):
        for chemin in self.appeler(RACINE + "/Settings", NM + ".Settings", "ListConnections")[0]:
            try:
                yield chemin, self.appeler(chemin, PROFIL, "GetSettings")[0]
            except ErreurWifi:
                continue                    # effacé entre-temps


def _profil(identifiant, ssid, mot_de_passe, securite=WPA):
    profil = {
        "connection": {"id": ("s", identifiant), "uuid": ("s", str(uuid.uuid4())), "type": ("s", "802-11-wireless")},
        "802-11-wireless": {"ssid": ("ay", ssid), "mode": ("s", "infrastructure")},
        "ipv4": {"method": ("s", "auto")},
        "ipv6": {"method": ("s", "auto")},
    }
    if securite != OUVERT:
        profil["802-11-wireless-security"] = {"key-mgmt": ("s", "sae" if securite == WPA3 else "wpa-psk"),
                                              "psk": ("s", mot_de_passe)}
    return profil


class WifiNM:
    def __init__(self):
        self.allume = True              # ce que le lecteur a demandé
        self._connecte = False
        self._reveil = threading.Event()
        self._lien = None               # connexion du mode configuration : le Wi-Fi du lecteur y est lié
        self._point = None              # (connexion active, carte, nom de la carte)
        self.un_seul_mode = threading.Lock()    # tenu par le mode configuration du début à la fin
        threading.Thread(target=self._suivre, name="wifi", daemon=True).start()

    # Veille. Le fil du lecteur n'attend jamais NetworkManager : il lit le dernier état connu.

    def couper(self):
        self.allume, self._connecte = False, False
        self._reveil.set()

    def rallumer(self):
        self.allume = True
        self._reveil.set()

    def connecte(self):
        return self.allume and self._connecte and self._lien is None

    def _suivre(self):
        lien, applique = None, None
        while True:
            try:
                if lien is None:
                    lien = Lien()
                    self._effacer(lien, (ID_POINT, ID_ESSAI))
                voulu = self.allume
                if applique != voulu:
                    lien.ecrire(RACINE, NM, "WirelessEnabled", "b", voulu)
                    applique = voulu
                    print("Wi-Fi :", "rallumé" if voulu else "coupé", flush=True)
                etat = lien.lire(lien.carte()[0], PERIPHERIQUE, "State")
                self._connecte = voulu and etat == CONNECTE
            except Exception as e:      # NetworkManager absent ou redémarré : on réessaie
                self._connecte = False
                if lien is not None or applique is not None:
                    print("Wi-Fi :", type(e).__name__, e, flush=True)
                try:
                    if lien and not isinstance(e, ErreurWifi):
                        lien.fermer()
                        lien = None
                except Exception:
                    lien = None
                self._reveil.wait(5)
            self._reveil.wait(SUIVI)
            self._reveil.clear()

    # Mode configuration

    def _ouvrir_lien(self):
        if self._lien is None:
            self._lien = Lien()
        return self._lien

    def _fermer_lien(self):
        lien, self._lien = self._lien, None
        if lien:
            lien.fermer()

    def _effacer(self, lien, identifiants, ssid=None, sauf=None):
        for chemin, reglages in list(lien.profils()):
            if (reglages["connection"]["id"][1] in identifiants and chemin != sauf
                    and (ssid is None or bytes(reglages["802-11-wireless"]["ssid"][1]) == ssid)):
                try:
                    lien.appeler(chemin, PROFIL, "Delete")
                except ErreurWifi:
                    pass

    def chercher(self):
        lien = self._ouvrir_lien()
        return self._lister(lien, lien.carte()[0])

    def _lister(self, lien, carte):
        sans_fil = PERIPHERIQUE + ".Wireless"
        avant = lien.lire(carte, sans_fil, "LastScan")
        try:
            lien.appeler(carte, sans_fil, "RequestScan", "a{sv}", {})
        except ErreurWifi:
            pass                        # une recherche vient de se terminer : elle suffit
        fin = time.monotonic() + 8
        while time.monotonic() < fin and lien.lire(carte, sans_fil, "LastScan") == avant:
            time.sleep(0.3)
        trouves = []
        for borne in lien.appeler(carte, sans_fil, "GetAllAccessPoints")[0]:
            try:
                p = {k: v[1] for k, v in lien.appeler(borne, PROPRIETES, "GetAll", "s", NM + ".AccessPoint")[0].items()}
            except ErreurWifi:
                continue                # la borne a disparu
            if p["Mode"] == 2 and p["Frequency"] < 2500:    # le Pi Zero 2 W ne voit que le 2.4 GHz
                trouves.append(Reseau(bytes(p["Ssid"]), p["Strength"], self._securite(p)))
        return meilleurs(trouves)

    @staticmethod
    def _securite(p):
        cles = p["WpaFlags"] | p["RsnFlags"]
        if cles & 0x100:
            return WPA
        if cles & 0x400:
            return WPA3
        if cles & (0x200 | 0x2000):
            return ENTREPRISE
        return ANCIEN if p["Flags"] & 1 else OUVERT

    def ouvrir_point(self, nom, mot_de_passe):
        lien = self._ouvrir_lien()
        carte, interface = lien.carte()
        profil = _profil(ID_POINT, nom.encode(), mot_de_passe)
        profil["connection"]["autoconnect"] = ("b", False)
        profil["802-11-wireless"].update({"mode": ("s", "ap"), "band": ("s", "bg")})
        # WPA2 seulement, sans protection des trames : ce que tous les téléphones acceptent
        profil["802-11-wireless-security"].update({"proto": ("as", ["rsn"]), "pairwise": ("as", ["ccmp"]),
                                                   "group": ("as", ["ccmp"]), "pmf": ("i", 1)})
        profil["ipv4"] = {"method": ("s", "shared"),
                          "address-data": ("aa{sv}", [{"address": ("s", ADRESSE), "prefix": ("u", 24)}])}
        profil["ipv6"] = {"method": ("s", "disabled")}
        # « volatile » : jamais enregistré ; « dbus-client » : éteint si ce programme s'arrête
        _, active, _ = lien.appeler(RACINE, NM, "AddAndActivateConnection2", "a{sa{sv}}ooa{sv}", profil, carte, "/",
                                    {"persist": ("s", "volatile"), "bind-activation": ("s", "dbus-client")})
        self._point = (active, carte, interface)
        fin = time.monotonic() + 20
        while time.monotonic() < fin:
            try:
                etat = lien.lire(active, ACTIVE, "State")
            except ErreurWifi:
                break
            if etat == ACTIVEE:
                return Point(ADRESSE, 80, interface)
            if etat == TERMINEE:
                break
            time.sleep(0.2)
        self.fermer_point()
        raise ErreurWifi("le Wi-Fi du lecteur ne démarre pas")

    def fermer_point(self):
        """Éteint le Wi-Fi du lecteur. Fermer la connexion D-Bus suffirait ; on le demande aussi."""
        point, self._point = self._point, None
        try:
            if point and self._lien:
                self._lien.appeler(RACINE, NM, "DeactivateConnection", "o", point[0])
        except Exception:
            pass
        finally:
            self._fermer_lien()

    def telephone_present(self):
        """Un téléphone a une adresse sur notre Wi-Fi (table des voisins du système)."""
        if not self._point:
            return False
        try:
            with open("/proc/net/arp", encoding="ascii") as f:
                return any(c[5] == self._point[2] and int(c[2], 16) & 2 for c in (ligne.split() for ligne in list(f)[1:]))
        except (OSError, IndexError, ValueError):
            return False

    def essayer(self, reseau, mot_de_passe, delai, annule=lambda: False):
        lien = Lien()
        try:
            fin, resultat, tour = time.monotonic() + delai, ABSENT, 0
            while time.monotonic() < fin and not annule():
                tour += 1
                visible = reseau
                if reseau.tape:
                    # Le partage de connexion d'un téléphone s'allume pendant qu'on le cherche. On
                    # prend son vrai nom : majuscules et apostrophes du nom tapé peuvent différer.
                    visible = retrouver(reseau, self._lister(lien, lien.carte()[0]))
                    if visible is None and tour % 2 == 0:
                        visible = reseau            # peut-être un réseau caché : appelé par son nom
                if visible is not None:
                    limite = min(fin, time.monotonic() + DUREE_ESSAI)
                    resultat = self._un_essai(lien, visible, mot_de_passe, limite, annule)
                if resultat != ABSENT:
                    break
                attente = min(fin, time.monotonic() + PAUSE_ABSENT)
                while time.monotonic() < attente and not annule():
                    time.sleep(0.1)
            return resultat
        finally:
            lien.fermer()

    def _un_essai(self, lien, reseau, mot_de_passe, fin, annule):
        carte, _ = lien.carte()
        profil = _profil(ID_ESSAI, reseau.ssid, mot_de_passe, reseau.securite)
        if reseau.tape:
            profil["802-11-wireless"]["hidden"] = ("b", True)   # cherché par son nom, même s'il est caché
        # Deux signaux « StateChanged » : celui de la carte donne la raison d'un échec, celui de
        # la connexion active dit que c'est bien notre essai (et pas le Wi-Fi habituel).
        regle = {"type": "signal", "member": "StateChanged"}
        lien.d.send_and_get_reply(new_method_call(
            DBusAddress("/org/freedesktop/DBus", "org.freedesktop.DBus", "org.freedesktop.DBus"),
            "AddMatch", "s", (MatchRule(sender=NM, **regle).serialise(),)), timeout=5)
        # Sans l'expéditeur ici : les messages portent son numéro, pas son nom.
        with lien.d.filter(MatchRule(**regle), bufsize=100) as signaux:
            chemin, active, _ = lien.appeler(RACINE, NM, "AddAndActivateConnection2", "a{sa{sv}}ooa{sv}", profil,
                                             carte, "/", {"persist": ("s", "volatile")})
            resultat, raison = ABSENT, None
            while time.monotonic() < fin and not annule():
                try:
                    signal = lien.d.recv_until_filtered(signaux, timeout=0.3)
                except TimeoutError:
                    continue
                source = signal.header.fields[HeaderFields.path]
                if source == carte and signal.body[0] == ECHEC:
                    raison = signal.body[2]
                elif source == active and signal.body[0] == ACTIVEE:
                    resultat = ACCEPTE
                    break
                elif source == active and signal.body[0] == TERMINEE:
                    resultat = REFUSE if raison in RAISONS_REFUS else SANS_ADRESSE if raison in RAISONS_ADRESSE else ABSENT
                    break
        if resultat == ACCEPTE:
            # Accepté : on l'enregistre, puis on enlève l'ancien ajout du lecteur pour ce même nom.
            profil["connection"]["id"] = ("s", ID_AJOUT)
            lien.appeler(chemin, PROFIL, "Update2", "a{sa{sv}}ua{sv}", profil, 1, {})
            self._effacer(lien, (ID_AJOUT,), reseau.ssid, sauf=chemin)
        else:
            try:
                lien.appeler(chemin, PROFIL, "Delete")
            except ErreurWifi:
                pass                    # NetworkManager l'a déjà effacé
        return resultat

"""Écran et boutons du Pirate Audio, sur le Pi (mêmes appels que le simulateur).

Le service du Pi le demande avec LECTEUR_ECRAN=pirate-audio (installation/lecteur.service). Le lecteur
donne ses images avec `afficher(image, allume)` ; les boutons vont à `evenement_bouton(nom, appuye)`.

- Écran ST7789, 240 x 240, sur le bus SPI 0, sélection CE1. Les images partent dans un fil à part :
  l'écran ne ralentit jamais le lecteur, et seule la dernière image compte.
- Écran éteint : le rétroéclairage est coupé, rien n'est envoyé. Il se rallume après la nouvelle image.
- Boutons : reliés à la masse quand on appuie. Le noyau filtre les rebonds et date les changements.

Rien n'arrête le lecteur : si l'écran ou les boutons ne s'ouvrent pas, une ligne dans le journal dit
pourquoi et quoi faire, puis on réessaie toutes les 30 s. L'écran ne répond jamais : un écran absent
ou mal enfiché ne se voit pas d'ici. Seul l'outil d'essai (outils/controle_materiel.py) le montre.
"""
import errno
import signal
import threading
import time
import traceback
from datetime import timedelta

from PIL import Image, ImageChops

# Broches (numéros GPIO), d'après https://github.com/pimoroni/pirate-audio
PUCE = "/dev/gpiochip0"
SPI_BUS, SPI_SELECTION = 0, 1           # /dev/spidev0.1 (CE1, GPIO 7)
SPI_VITESSE = 80_000_000                # celle de Pimoroni ; le noyau prend la vitesse possible juste en dessous
DONNEES, LUMIERE = 9, 13                # commande ou données ; rétroéclairage
BOUTONS = {5: "A", 6: "B", 16: "X", 24: "Y"}    # cartes d'avant le 23/01/2020 : Y sur 20
REBONDS = 0.02                          # un changement compte quand il a tenu 20 ms

REESSAYER = 30.0                        # secondes entre deux essais quand le matériel ne s'ouvre pas
CONTROLE = 1.0                          # boutons relus après 1 s de calme, si un changement s'est perdu

TAILLE = 240
# Commandes du ST7789
COLONNES, LIGNES, IMAGE = 0x2A, 0x2B, 0x2C
ECRAN_COUPE, SOMMEIL = 0x28, 0x10
# (commande, valeurs, attente en secondes). Valeurs de la bibliothèque st7789 de Pimoroni pour cet écran
# (https://github.com/pimoroni/st7789-python, licence MIT).
DEMARRAGE = (
    (0x01, "", 0.150),                  # remise à zéro
    (0x36, "70", 0),                    # sens de lecture : l'image est donc tournée d'un quart de tour
    (0xB2, "0c 0c 00 33 33", 0),
    (0x3A, "05", 0),                    # 16 bits par pixel
    (0xB7, "14", 0),
    (0xBB, "37", 0),
    (0xC0, "2c", 0),
    (0xC2, "01", 0),
    (0xC3, "12", 0),
    (0xC4, "20", 0),
    (0xD0, "a4 a1", 0),
    (0xC6, "0f", 0),
    (0xE0, "d0 04 0d 11 13 2b 3f 54 4c 18 0d 0b 1f 23", 0),     # nuances
    (0xE1, "d0 04 0c 11 13 2c 3f 44 51 2f 1f 1f 20 23", 0),
    (0x21, "", 0),                      # couleurs inversées : c'est le sens normal de cet écran
    (0x11, "", 0.120),                  # fin du sommeil
    (0x29, "", 0.100),                  # affichage
)

# RVB vers 16 bits (5, 6 et 5 bits), en deux octets par pixel : rrrrrvvv vvvbbbbb
_ROUGE = [v & 0xF8 for v in range(256)]
_VERT_HAUT = [v >> 5 for v in range(256)]
_VERT_BAS = [(v & 0x1C) << 3 for v in range(256)]
_BLEU = [v >> 3 for v in range(256)]


def en_16_bits(image):
    """Les octets à envoyer à l'écran. Tout est fait par Pillow : pas besoin de numpy."""
    r, v, b = image.transpose(Image.Transpose.ROTATE_90).split()
    haut = ImageChops.add(r.point(_ROUGE), v.point(_VERT_HAUT))
    bas = ImageChops.add(v.point(_VERT_BAS), b.point(_BLEU))
    return Image.merge("LA", (haut, bas)).tobytes()


def expliquer(erreur):
    """Ce qui empêche d'ouvrir l'écran ou les boutons, et quoi faire."""
    code = getattr(erreur, "errno", None)
    if isinstance(erreur, ImportError):
        return f"bibliothèque absente ({erreur.name}) : relancer installation/installer.sh"
    if code in (errno.ENOENT, errno.ENODEV, errno.ENXIO):
        return "le système ne le voit pas : lancer installation/installer.sh, puis redémarrer le Pi"
    if code in (errno.EACCES, errno.EPERM):
        return "pas le droit de l'utiliser : le compte doit être dans les groupes spi et gpio (installer.sh)"
    if code == errno.EBUSY:
        return "déjà utilisé : arrêter l'autre programme (lecteur ou outil d'essai)"
    if code == errno.EINVAL:        # réponse du noyau quand le bus SPI a gardé la broche 9
        return ("une broche est prise par le système : lancer installation/installer.sh, puis redémarrer "
                "le Pi")
    return f"ne répond pas ({type(erreur).__name__}{f' {code}' if code else ''})"


class Ecran:
    """L'écran ST7789. Lumière éteinte à l'ouverture : on ne voit jamais une ancienne image."""

    def __init__(self):
        import gpiod
        import spidev
        from gpiod.line import Direction, Value
        self._valeurs = {True: Value.ACTIVE, False: Value.INACTIVE}
        self._spi, self._broches = spidev.SpiDev(), None
        try:
            self._spi.open(SPI_BUS, SPI_SELECTION)
            self._spi.mode = 0
            self._spi.max_speed_hz = SPI_VITESSE
            sortie = gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.INACTIVE)
            self._broches = gpiod.request_lines(PUCE, consumer="lecteur-ecran", config={(DONNEES, LUMIERE): sortie})
            for commande, valeurs, attente in DEMARRAGE:
                self._envoyer(commande, bytes.fromhex(valeurs))
                time.sleep(attente)
        except BaseException:
            self._liberer()
            raise

    def _envoyer(self, commande, donnees=b""):
        self._broches.set_value(DONNEES, self._valeurs[False])
        self._spi.writebytes2(bytes([commande]))
        if donnees:
            self._broches.set_value(DONNEES, self._valeurs[True])
            self._spi.writebytes2(donnees)

    def dessiner(self, octets):
        """octets : une image entière, préparée par en_16_bits."""
        bornes = (0).to_bytes(2) + (TAILLE - 1).to_bytes(2)
        self._envoyer(COLONNES, bornes)
        self._envoyer(LIGNES, bornes)
        self._envoyer(IMAGE, octets)

    def lumiere(self, allumee):
        self._broches.set_value(LUMIERE, self._valeurs[bool(allumee)])

    def fermer(self):
        """Écran noir, même si le programme s'arrête ensuite."""
        try:
            self.lumiere(False)
            self._envoyer(ECRAN_COUPE)
            self._envoyer(SOMMEIL)
        except (OSError, ValueError):
            pass
        self._liberer()

    def _liberer(self):
        if self._broches:
            self._broches.release()
        self._spi.close()


class Boutons:
    """Les quatre boutons. `sur_changement(nom, appuye)` est appelé à chaque appui et à chaque relâchement."""

    def __init__(self, sur_changement):
        import gpiod
        from gpiod.line import Bias, Direction, Edge
        self.sur_changement = sur_changement
        self._appui = gpiod.EdgeEvent.Type.RISING_EDGE      # « active_low » : actif quand on appuie
        entree = gpiod.LineSettings(direction=Direction.INPUT, bias=Bias.PULL_UP, active_low=True,
                                    edge_detection=Edge.BOTH, debounce_period=timedelta(seconds=REBONDS))
        self._broches = gpiod.request_lines(PUCE, consumer="lecteur-boutons", config={tuple(BOUTONS): entree})
        # Déjà appuyé : on ne sait pas depuis quand. Il comptera au prochain appui.
        self.etat = self._lire()
        self.bloques = [nom for nom, appuye in self.etat.items() if appuye]

    def _lire(self):
        return {nom: bool(v) for nom, v in zip(BOUTONS.values(), self._broches.get_values(list(BOUTONS)))}

    def attendre(self, delai):
        """Attend au plus `delai` secondes, et signale les changements."""
        if self._broches.wait_edge_events(delai):
            for ev in self._broches.read_edge_events():
                self._changer(BOUTONS[ev.line_offset], ev.event_type == self._appui)
        else:
            for nom, appuye in self._lire().items():
                self._changer(nom, appuye)

    def _changer(self, nom, appuye):
        if self.etat[nom] != appuye:
            self.etat[nom] = appuye
            self.sur_changement(nom, appuye)

    def fermer(self):
        """Un bouton encore appuyé est relâché : le lecteur ne doit pas croire à un appui long."""
        for nom in self.etat:
            self._changer(nom, False)
        self._broches.release()


class PirateAudio:
    """La sortie du lecteur sur le Pi, à la place du simulateur."""

    def __init__(self):
        self.lecteur = None
        self.fin = threading.Event()
        self._condition = threading.Condition()
        self._demande = None            # dernière image du lecteur : (image, allumé)
        self._messages = {}             # « écran » ou « boutons » -> dernier problème affiché
        self._fils = [threading.Thread(target=self._boucle, args=x, name=x[0], daemon=True)
                      for x in (("écran", self._suivre_ecran), ("boutons", self._suivre_boutons))]

    def afficher(self, image, allume):
        with self._condition:
            self._demande = (image, allume)
            self._condition.notify()

    def demarrer(self):
        for fil in self._fils:
            fil.start()

    def servir(self):
        """Tourne jusqu'à l'arrêt demandé par le système, puis éteint l'écran."""
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: self.fin.set())
        self.demarrer()
        self.fin.wait()
        self.arreter()

    def arreter(self):
        self.fin.set()
        with self._condition:
            self._condition.notify()
        for fil in self._fils:
            fil.join(CONTROLE + 1)

    # Un fil pour l'écran, un pour les boutons : l'un marche même si l'autre est en panne

    def _boucle(self, quoi, suivre):
        while not self.fin.is_set():
            try:
                suivre()
            except Exception as e:
                if self._dire(quoi, expliquer(e)) and not isinstance(e, (OSError, ImportError)):
                    traceback.print_exc()
                self.fin.wait(REESSAYER)

    def _dire(self, quoi, probleme):
        """Une ligne quand la situation change, pas à chaque essai. Renvoie True si elle est nouvelle.
        Les parents voient aussi le problème sur leur site."""
        if probleme == self._messages.get(quoi, ""):
            return False
        self._messages[quoi] = probleme
        print(f"Pirate Audio, {quoi} : {probleme or 'prêt'}", flush=True)
        if probleme and self.lecteur:
            self.lecteur.signaler_erreur(f"{quoi} du lecteur en panne")
        return True

    def _suivre_ecran(self):
        ecran = Ecran()
        self._dire("écran", None)
        vue = envoyee = None
        try:
            while not self.fin.is_set():
                with self._condition:
                    self._condition.wait_for(lambda: self.fin.is_set() or self._demande is not vue)
                    vue = self._demande
                if self.fin.is_set() or vue is None:
                    continue
                image, allume = vue
                if allume:
                    brute = image.tobytes()
                    if brute != envoyee:            # l'image animée est souvent la même
                        ecran.dessiner(en_16_bits(image))
                        envoyee = brute
                ecran.lumiere(allume)
        finally:
            ecran.fermer()

    def _suivre_boutons(self):
        boutons = Boutons(self._bouton)
        self._dire("boutons", None)
        if boutons.bloques:
            print(f"Pirate Audio, boutons : {', '.join(boutons.bloques)} déjà appuyé au démarrage. Si personne "
                  "n'appuie, il est coincé, ou la carte est mal enfichée", flush=True)
        try:
            while not self.fin.is_set():
                boutons.attendre(CONTROLE)
        finally:
            boutons.fermer()

    def _bouton(self, nom, appuye):
        if self.lecteur:
            self.lecteur.evenement_bouton(nom, appuye)

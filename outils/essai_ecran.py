"""Essais automatiques de l'écran et des boutons du Pi, de config.txt, de l'outil de contrôle
et de la connexion à Spotify.

Sans Pi, sans son, sans Internet et sans toucher au dossier local/. Une fausse carte comprend les
commandes de l'écran ST7789 et garde l'image « vue », et de faux boutons passent par les mêmes appels
que les vrais (spidev et gpiod).

    python3 outils/essai_ecran.py
"""
import argparse
import errno
import importlib.util
import io
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.parse
import urllib.request
import wave
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import controle_materiel as controle  # noqa: E402
import essais_communs as communs  # noqa: E402
from essais_communs import attendre  # noqa: E402
from PIL import Image  # noqa: E402

from lecteur import pirate_audio, rendu, spotify_web  # noqa: E402
from lecteur.__main__ import creer_sortie  # noqa: E402
from lecteur.bibliotheque import RAISON_AUTORISATION, Bibliotheque  # noqa: E402
from lecteur.simulateur import Simulateur  # noqa: E402

INSTALLATION = Path(__file__).resolve().parent.parent / "installation"
BROCHE = {nom: broche for broche, nom in pirate_audio.BOUTONS.items()}


# Fausse carte

class Direction(Enum):
    INPUT, OUTPUT = 1, 2


class Bias(Enum):
    AS_IS, PULL_UP = 1, 2


class Edge(Enum):
    NONE, BOTH = 1, 2


class Value(Enum):
    INACTIVE, ACTIVE = 0, 1

    def __bool__(self):
        return self is Value.ACTIVE


class TypeEvenement(Enum):
    RISING_EDGE, FALLING_EDGE = 1, 2


@dataclass
class LineSettings:
    direction: Direction = None
    bias: Bias = Bias.AS_IS
    active_low: bool = False
    edge_detection: Edge = Edge.NONE
    debounce_period: timedelta = timedelta()
    output_value: Value = Value.INACTIVE


class Carte:
    """Écran ST7789 et quatre boutons, vus par le bus SPI et les broches."""

    def __init__(self):
        self.panne = {}                 # « spi », « ecran » ou « boutons » -> erreur à l'ouverture
        self.prises = {}                # broche -> réglage demandé
        self.niveaux = {}               # sorties
        self.appuyes = set()
        self.evenements = queue.Queue()
        self.perdre = False             # les changements ne sont pas annoncés
        self.memoire = bytearray(240 * 240 * 2)
        self.eveille = self.affiche = self.inverse = False
        self.commande, self.parametres, self.envois = None, {}, 0
        self.lumieres = []              # chaque changement : (allumée, copie de l'image à ce moment)

    # Écran

    def recevoir(self, octets):
        if not self.niveaux[pirate_audio.DONNEES]:
            for c in octets:
                self.commande = c
                self.parametres[c] = b""
                if c == 0x01:
                    self.eveille = self.affiche = self.inverse = False
                self.eveille = {0x11: True, 0x10: False}.get(c, self.eveille)
                self.affiche = {0x29: True, 0x28: False}.get(c, self.affiche)
                self.inverse = {0x21: True, 0x20: False}.get(c, self.inverse)
            return
        self.parametres[self.commande] += bytes(octets)
        if self.commande == 0x2C and len(self.parametres[0x2C]) == len(self.memoire):
            assert self.parametres[0x2A] == self.parametres[0x2B] == bytes([0, 0, 0, 239])
            self.memoire[:] = self.parametres[0x2C]
            self.envois += 1

    @property
    def lumiere(self):
        return self.niveaux.get(pirate_audio.LUMIERE, False)

    def vue(self):
        """Ce que l'on voit : du noir si l'écran ou la lumière est éteint."""
        if not (self.lumiere and self.eveille and self.affiche and self.inverse):
            return Image.new("RGB", (240, 240))
        points = bytearray()
        for i in range(0, len(self.memoire), 2):
            v = self.memoire[i] << 8 | self.memoire[i + 1]
            points += bytes(((v >> 11) << 3, (v >> 5 & 63) << 2, (v & 31) << 3))
        return Image.frombytes("RGB", (240, 240), bytes(points)).transpose(Image.Transpose.ROTATE_270)

    # Boutons

    def bouton(self, nom, appuye):
        (self.appuyes.add if appuye else self.appuyes.discard)(BROCHE[nom])
        if not self.perdre and BROCHE[nom] in self.prises:
            genre = TypeEvenement.RISING_EDGE if appuye else TypeEvenement.FALLING_EDGE
            self.evenements.put(types.SimpleNamespace(line_offset=BROCHE[nom], event_type=genre))

    def appui(self, nom, duree=0.1, apres=0.3):
        self.bouton(nom, True)
        time.sleep(duree)
        self.bouton(nom, False)
        time.sleep(apres)

    # Modules spidev et gpiod

    def ouvrir(self, quoi):
        if quoi in self.panne:
            raise self.panne[quoi]

    def modules(self):
        carte = self

        class SpiDev:
            mode = max_speed_hz = None

            def open(self, bus, selection):
                carte.ouvrir("spi")
                assert (bus, selection) == (0, 1)

            def writebytes2(self, octets):
                assert self.mode == 0 and self.max_speed_hz == 80_000_000
                carte.recevoir(octets)

            def close(self):
                pass

        class Demande:
            def __init__(self, config):
                self.lignes = {n: r for lignes, r in config.items() for n in lignes}
                if set(self.lignes) & set(carte.prises):
                    raise OSError(errno.EBUSY, "occupé")
                carte.prises.update(self.lignes)
                for n, r in self.lignes.items():
                    if r.direction is Direction.OUTPUT:
                        carte.niveaux[n] = bool(r.output_value)

            def set_value(self, n, valeur):
                assert isinstance(valeur, Value) and self.lignes[n].direction is Direction.OUTPUT
                if n == pirate_audio.LUMIERE and carte.niveaux[n] != bool(valeur):
                    carte.lumieres.append((bool(valeur), bytes(carte.memoire)))
                carte.niveaux[n] = bool(valeur)

            def get_values(self, lignes):
                assert all(self.lignes[n].bias is Bias.PULL_UP and self.lignes[n].active_low for n in lignes)
                return [Value.ACTIVE if n in carte.appuyes else Value.INACTIVE for n in lignes]

            def wait_edge_events(self, delai):
                try:
                    self.lu = carte.evenements.get(timeout=delai)
                    return True
                except queue.Empty:
                    return False

            def read_edge_events(self):
                lus = [self.lu]
                while not carte.evenements.empty():
                    lus.append(carte.evenements.get())
                return lus

            def release(self):
                for n in self.lignes:
                    del carte.prises[n]

        def request_lines(puce, consumer, config):
            carte.ouvrir("ecran" if "ecran" in consumer else "boutons")
            assert puce == "/dev/gpiochip0"
            return Demande(config)

        gpiod = types.ModuleType("gpiod")
        gpiod.line = types.ModuleType("gpiod.line")
        gpiod.line.Direction, gpiod.line.Bias, gpiod.line.Edge, gpiod.line.Value = Direction, Bias, Edge, Value
        gpiod.LineSettings, gpiod.request_lines = LineSettings, request_lines
        gpiod.EdgeEvent = types.SimpleNamespace(Type=TypeEvenement)
        spidev = types.ModuleType("spidev")
        spidev.SpiDev = SpiDev
        return {"gpiod": gpiod, "gpiod.line": gpiod.line, "spidev": spidev}


_une_carte = threading.Lock()       # les groupes tournent en même temps, mais il n'y a qu'une carte


@contextmanager
def carte_branchee():
    with _une_carte:
        carte = Carte()
        sys.modules.update(carte.modules())
        try:
            yield carte
        finally:
            for nom in ("gpiod", "gpiod.line", "spidev"):
                sys.modules.pop(nom, None)


class Messages:
    """Remplace print dans un module."""

    def __init__(self):
        self.lignes = []

    def __call__(self, *mots, **_):
        self.lignes.append(" ".join(str(m) for m in mots))

    def compte(self, morceau):
        return sum(morceau in x for x in self.lignes)


def sur_ecran(image):
    """L'image avec les couleurs que l'écran peut montrer (16 bits)."""
    r, v, b = image.split()
    return Image.merge("RGB", (r.point(lambda x: x & 0xF8), v.point(lambda x: x & 0xFC), b.point(lambda x: x & 0xF8)))


@contextmanager
def lecteur_sur_carte(g, carte, **cfg):
    """Un lecteur entier, avec la fausse carte à la place du simulateur."""
    sortie = pirate_audio.PirateAudio()
    sortie.images = []
    vraie = sortie.afficher
    sortie.afficher = lambda image, allume: (sortie.images.append((image, allume)), vraie(image, allume))[1]

    def brancher(L):
        L.sortie, sortie.lecteur = sortie, L
        sortie.demarrer()
    L = g.lecteur(cfg=g.cfg(**cfg), avant_demarrage=brancher)
    try:
        yield L, sortie
    finally:
        sortie.arreter()


# Écran

def essai_affichage(g):
    g.creer_musique()
    with carte_branchee() as carte, lecteur_sur_carte(g, carte) as (L, sortie):
        attendre(lambda: carte.lumiere)
        g.verifier("Démarrage : la lumière ne s'allume qu'avec une image du lecteur déjà en place",
                   carte.lumieres[0][0] and any(carte.lumieres[0][1]) and carte.lumieres[0][1] in
                   [pirate_audio.en_16_bits(image) for image, _ in list(sortie.images)])
        g.verifier("Réglages de l'écran : 16 bits par pixel, sens de lecture et couleurs de Pimoroni",
                   carte.parametres[0x3A] == b"\x05" and carte.parametres[0x36] == b"\x70" and carte.inverse
                   and carte.eveille and carte.affiche)

        def identique():
            image, allume = sortie.images[-1]
            return allume and carte.vue().tobytes() == sur_ecran(image).tobytes()
        g.verifier("L'écran montre exactement l'image du lecteur", attendre(identique))
        time.sleep(0.5)
        avant, donnees = carte.envois, len(sortie.images)
        time.sleep(1.0)
        g.verifier("Image inchangée : le lecteur la redonne sans arrêt, rien ne part vers l'écran",
                   carte.envois == avant and len(sortie.images) > donnees + 2, f"{len(sortie.images) - donnees} images")

        # Écran éteint, puis rallumé par un appui
        g.dans_la_boucle(lambda: setattr(L, "allume", False))
        g.dans_la_boucle(lambda: setattr(L, "_sale", True))
        eteint = attendre(lambda: not carte.lumiere)
        avant = carte.envois
        time.sleep(0.5)
        g.verifier("Écran éteint : lumière coupée, rien n'est envoyé", eteint and carte.envois == avant
                   and not any(carte.vue().tobytes()))
        L.sel_playlist = 1
        carte.appui("B")
        attendre(lambda: carte.lumiere)
        g.verifier("Rallumé : la nouvelle image est là avant la lumière, jamais l'ancienne",
                   carte.lumieres[-1][0] and carte.lumieres[-1][1] != carte.lumieres[-2][1] and L.sel_playlist == 1)

        # Veille
        carte.appui("Y", duree=3.3)
        g.verifier("Veille : écran noir, lumière coupée", attendre(lambda: L.ecran == "veille" and not carte.lumiere))
        carte.appui("Y", duree=2.4)
        g.verifier("Réveil : l'écran revient", attendre(lambda: L.ecran != "veille" and carte.lumiere))
    g.verifier("Arrêt : lumière coupée, écran endormi, broches rendues",
               not carte.lumiere and not carte.eveille and not carte.affiche and not carte.prises)


def essai_boutons(g):
    g.creer_musique()
    with carte_branchee() as carte, lecteur_sur_carte(g, carte) as (L, sortie):
        attendre(lambda: BROCHE["A"] in carte.prises)
        r = carte.prises[BROCHE["A"]]
        g.verifier("Boutons : résistance de rappel, actif à la masse, les deux sens, rebonds filtrés 20 ms",
                   {5: "A", 6: "B", 16: "X", 24: "Y"} == pirate_audio.BOUTONS and r.direction is Direction.INPUT
                   and r.bias is Bias.PULL_UP and r.active_low and r.edge_detection is Edge.BOTH
                   and r.debounce_period == timedelta(milliseconds=20))
        L.sel_playlist = 0
        carte.appui("B")
        descendu = L.sel_playlist == 1
        carte.appui("A")
        g.verifier("B descend, A monte", descendu and L.sel_playlist == 0)
        carte.appui("B")
        carte.appui("X")
        ouvert = L.ecran == "titres"
        carte.appui("Y")
        g.verifier("X ouvre, Y revient", ouvert and L.ecran == "playlists")
        # Appui et relâchement lus d'un seul coup
        L.sel_playlist = 0
        carte.bouton("B", True)
        carte.bouton("B", False)
        g.verifier("Appui très bref : compté une fois", attendre(lambda: L.sel_playlist == 1))
        # Relâchement perdu : retrouvé en relisant les broches
        L.sel_playlist = 0
        carte.bouton("B", True)
        time.sleep(0.1)
        carte.perdre = True
        carte.bouton("B", False)
        carte.perdre = False
        g.verifier("Relâchement perdu : retrouvé en moins de 1,5 s", attendre(lambda: not L.appuis, 1.5))
        # X et Y ensemble
        carte.bouton("X", True)
        carte.bouton("Y", True)
        config = attendre(lambda: L.ecran == "config", 6.5)
        carte.bouton("X", False)
        carte.bouton("Y", False)
        g.verifier("X et Y maintenus 5 s : mode configuration", config)
        carte.appui("Y")
        attendre(lambda: L.ecran == "playlists")
        # Arrêt des boutons pendant un appui
        carte.bouton("A", True)
        attendre(lambda: "A" in L.appuis)
        sortie.arreter()
        g.verifier("Arrêt pendant un appui : le bouton est relâché pour le lecteur", attendre(lambda: not L.appuis))


def essai_bouton_coince(g):
    messages = Messages()
    with carte_branchee() as carte:
        carte.appuyes.add(BROCHE["Y"])
        recus = []
        sortie = pirate_audio.PirateAudio()
        sortie.lecteur = types.SimpleNamespace(evenement_bouton=lambda *x: recus.append(x),
                                               signaler_erreur=lambda x: recus.append(x))
        pirate_audio.print = messages
        try:
            sortie.demarrer()
            attendre(lambda: messages.compte("déjà appuyé"))
            time.sleep(1.2)
            g.verifier("Bouton déjà appuyé au démarrage : dit dans le journal, pas compté, pas d'alerte aux parents",
                       messages.compte("Y déjà appuyé") == 1 and recus == [], str(messages.lignes))
            carte.bouton("Y", False)
            carte.appui("Y")
            g.verifier("Il remarche dès qu'il est relâché", recus == [("Y", False), ("Y", True), ("Y", False)], str(recus))
        finally:
            sortie.arreter()
            del pirate_audio.print


# Matériel absent

def essai_pannes(g):
    cas = (("spi", ImportError("x", name="spidev"), "bibliothèque absente (spidev)"),
           ("spi", OSError(errno.ENOENT, ""), "redémarrer le Pi"),
           ("ecran", OSError(errno.EINVAL, ""), "une broche est prise"),
           ("boutons", OSError(errno.EBUSY, ""), "déjà utilisé"),
           ("boutons", OSError(errno.EACCES, ""), "groupes spi et gpio"),
           ("boutons", OSError(errno.EIO, ""), "ne répond pas (OSError 5)"))
    for quoi, erreur, attendu in cas:
        g.verifier(f"Panne {type(erreur).__name__} {getattr(erreur, 'errno', '') or ''} : message clair",
                   attendu in pirate_audio.expliquer(erreur), pirate_audio.expliquer(erreur))
    messages, traces = Messages(), []
    with carte_branchee() as carte:
        pirate_audio.print = messages
        pirate_audio.traceback = types.SimpleNamespace(print_exc=lambda: traces.append(1))
        pirate_audio.REESSAYER = 0.2
        carte.panne = {"spi": OSError(errno.ENOENT, ""), "boutons": ValueError("inattendu")}
        try:
            g.creer_musique()
            with lecteur_sur_carte(g, carte) as (L, sortie):
                time.sleep(1.0)
                g.verifier("Écran et boutons absents : le lecteur tourne, une ligne chacun malgré les nouveaux essais",
                           L.ecran == "playlists" and messages.compte("écran :") == 1 and messages.compte("boutons :") == 1,
                           str(messages.lignes))
                g.verifier("Erreur inattendue : sa trace une seule fois dans le journal", len(traces) == 1, str(len(traces)))
                erreur = (L.derniere_erreur or {}).get("texte", "")
                g.verifier("Les parents le voient dans l'état", erreur in ("écran du lecteur en panne",
                                                                           "boutons du lecteur en panne"), erreur)
                del carte.panne["boutons"]
                attendre(lambda: BROCHE["B"] in carte.prises)
                L.sel_playlist = 0
                carte.appui("B")
                g.verifier("Les boutons marchent même si l'écran est en panne", L.sel_playlist == 1 and not carte.lumiere)
                del carte.panne["spi"]
                g.verifier("L'écran revenu s'allume seul, avec la dernière image",
                           attendre(lambda: carte.lumiere) and messages.compte("écran : prêt") == 1)
        finally:
            del pirate_audio.print
            pirate_audio.traceback, pirate_audio.REESSAYER = __import__("traceback"), 30.0


def essai_choix_et_arret(g):
    g.verifier("Sans la variable : le simulateur", isinstance(creer_sortie(8090, {}), Simulateur))
    g.verifier("LECTEUR_ECRAN=pirate-audio : le vrai écran",
               isinstance(creer_sortie(8090, {"LECTEUR_ECRAN": "pirate-audio"}), pirate_audio.PirateAudio))
    # Un vrai programme, arrêté comme le fait le système
    programme = ("import sys; sys.path.insert(0, sys.argv[1]); import essai_ecran as e\n"
                 "carte = e.Carte(); sys.modules.update(carte.modules()); s = e.pirate_audio.PirateAudio()\n"
                 "s.afficher(e.controle.mire(), True)\n"
                 "e.threading.Thread(target=lambda: (e.attendre(lambda: carte.lumiere), print('vu', flush=True))).start()\n"
                 "s.servir(); print('lumière', carte.lumiere, 'écran', carte.affiche, flush=True)")
    for nom in (signal.SIGTERM, signal.SIGINT):
        p = subprocess.Popen([sys.executable, "-c", programme, str(Path(__file__).resolve().parent)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        while (ligne := p.stdout.readline()) and ligne != "vu\n":
            pass
        debut = time.monotonic()
        p.send_signal(nom)
        sortie, erreurs = p.communicate(timeout=10)
        g.verifier(f"{nom.name} : l'écran s'éteint, puis le programme finit en moins de 3 s",
                   p.returncode == 0 and "lumière False écran False" in sortie and time.monotonic() - debut < 3,
                   sortie.strip() + erreurs[-300:])


# Installation : config.txt et service

# D'après le fichier de Raspberry Pi OS (pi-gen, stage1/00-boot-files/files/config.txt)
CONFIG_PI = """# For more options and information see
#dtparam=spi=on

# Enable audio (loads snd_bcm2835)
dtparam=audio=on
camera_auto_detect=1
dtoverlay=vc4-kms-v3d
max_framebuffers=2
arm_64bit=1

[cm4]
otg_mode=1

[pi5]
dtoverlay=nospi10
"""
ATTENDU = ["dtparam=audio=off", "dtoverlay=hifiberry-dac", "gpio=25=op,dh", "dtparam=spi=on",
           "dtoverlay=spi0-2cs,no_miso", "gpio=13=op,dl"]


def actives(texte, modele="pi02"):
    """Les lignes que lirait un Pi Zero 2 W, avec le « dtoverlay » auquel se rattache chaque « dtparam »."""
    lignes, filtre, dernier = [], "all", ""
    for ligne in texte.splitlines():
        if ligne.startswith("["):
            filtre = ligne.strip("[]")
        elif ligne and not ligne.startswith("#") and filtre in ("all", modele):
            if ligne.startswith("dtoverlay="):
                dernier = ligne[10:]
            lignes.append((ligne, dernier if ligne.startswith("dtparam=") else ""))
    return lignes


def essai_config_txt(g):
    plan = importlib.util.spec_from_file_location("config_txt", INSTALLATION / "config_txt.py")
    module = importlib.util.module_from_spec(plan)
    plan.loader.exec_module(module)
    neuf = module.transformer(CONFIG_PI)
    lues = [ligne for ligne, _ in actives(neuf) if ligne != "dtoverlay="]
    g.verifier("config.txt : les six lignes du Pirate Audio, actives même après une partie [pi5]", lues[-6:] == ATTENDU, str(lues))
    g.verifier("Chaque dtparam va bien au Pi, et pas au réglage d'écran placé avant",
               all(rattache == "" for ligne, rattache in actives(neuf) if ligne in ATTENDU))
    g.verifier("Son du Pi et de la prise HDMI coupés, le reste du fichier gardé",
               "dtparam=audio=on" not in lues and "dtoverlay=vc4-kms-v3d,noaudio" in lues
               and {"camera_auto_detect=1", "max_framebuffers=2", "arm_64bit=1"} <= set(lues) and "[cm4]\notg_mode=1" in neuf)
    cas = {"standard": CONFIG_PI, "vide": "", "fins de ligne Windows": CONFIG_PI.replace("\n", "\r\n"),
           "sans dernière fin de ligne": CONFIG_PI.rstrip("\n"),
           "lignes déjà mises à la main": CONFIG_PI + "[all]\ndtparam=spi=on\ndtoverlay=hifiberry-dac\ngpio=25=op,dh\n",
           "ancien bloc": neuf.replace("gpio=13=op,dl", "gpio=13=op,dh"),
           "ligne ajoutée après": neuf + "dtoverlay=disable-bt\n",
           "repère de fin effacé": neuf.replace(module.FIN + "\n", ""),
           "repère de début effacé": neuf.replace(module.DEBUT + "\n", "")}
    for nom, texte in cas.items():
        une = module.transformer(texte)
        lues = [ligne for ligne, _ in actives(une)]
        g.verifier(f"config.txt ({nom}) : pas de doublon, et relancer ne change rien",
                   module.transformer(une) == une and all(lues.count(x) == 1 for x in ATTENDU) and "gpio=13=op,dh" not in lues
                   and une.count(module.DEBUT) == une.count(module.FIN) == 1
                   and ("dtoverlay=disable-bt" in lues) == (nom == "ligne ajoutée après"), str(lues))
    fichier = g.local / "config.txt"
    fichier.write_text(CONFIG_PI)
    commande = [sys.executable, "-I", str(INSTALLATION / "config_txt.py"), str(fichier)]
    dit = [subprocess.run(commande, capture_output=True, text=True).stdout.strip() for _ in range(2)]
    copies = list(g.local.glob("config.txt.*"))
    g.verifier("Lancé deux fois : une seule copie, identique à l'ancien fichier, puis « inchangé »",
               dit[0].startswith("modifié") and dit[1] == "inchangé" and len(copies) == 1 and copies[0].name in dit[0]
               and copies[0].read_text() == CONFIG_PI and fichier.read_text() == neuf, str(dit))
    service = (INSTALLATION / "lecteur.service").read_text()
    demande = dict(x.split("=", 1) for ligne in service.splitlines() if ligne.startswith("Environment=")
                   for x in ligne[12:].split())
    g.verifier("Le service du Pi choisit le vrai écran", isinstance(creer_sortie(8090, demande), pirate_audio.PirateAudio))


# Outil de contrôle

def lancer_controle(*arguments, entree=lambda texte: ""):
    """Lance outils/controle_materiel.py dans ce programme. Renvoie (code, texte affiché)."""
    texte, avant = io.StringIO(), sys.argv
    controle.input = entree
    sys.argv = ["controle_materiel.py", *arguments]
    try:
        with redirect_stdout(texte), redirect_stderr(texte):
            try:
                code = controle.main()
            except SystemExit as e:
                code = e.code
    finally:
        sys.argv = avant
        del controle.input
    return code, texte.getvalue()


def lire_son(chemin):
    with wave.open(str(chemin)) as f:
        valeurs = memoryview(f.readframes(f.getnframes())).cast("h")
        return f.getframerate(), f.getnframes(), max(map(abs, valeurs[0::2])), max(map(abs, valeurs[1::2]))


def essai_controle(g):
    with carte_branchee() as carte:
        vues = []
        code, texte = lancer_controle("ecran", entree=lambda t: vues.append(carte.vue()) or "")
        g.verifier("Contrôle de l'écran : l'image d'essai, puis du noir sans lumière",
                   code == 0 and vues[0].tobytes() == sur_ecran(controle.mire()).tobytes() and not any(vues[1].tobytes()))

        def doigts(gestes):
            attendre(lambda: BROCHE["A"] in carte.prises)
            for nom, appuye in gestes:
                carte.bouton(nom, appuye)
                time.sleep(0.05)
        tous = [(n, a) for n in "ABXY" for a in (True, False)] + [("X", True), ("Y", True), ("Y", False), ("X", False)]
        fil = threading.Thread(target=doigts, args=(tous,))
        fil.start()
        code, texte = lancer_controle("boutons")
        fil.join()
        g.verifier("Contrôle des boutons : les quatre, et X et Y ensemble",
                   code == 0 and "X et Y ensemble aussi" in texte and "A relâché après 0." in texte, texte)
        controle.DELAI_BOUTONS = 1.0
        fil = threading.Thread(target=doigts, args=(tous[:-4],))
        fil.start()
        code, texte = lancer_controle("boutons")
        fil.join()
        controle.DELAI_BOUTONS = 120.0
        g.verifier("X et Y ensemble pas vus : l'outil le dit", code == 1 and "Pas vu : X et Y" in texte, texte)

        carte.panne = {"spi": OSError(errno.ENOENT, "")}
        fil = threading.Thread(target=doigts, args=(tous,))
        fil.start()
        code, texte = lancer_controle("boutons")
        fil.join()
        g.verifier("Écran en panne : l'outil le dit, et essaie quand même les boutons",
                   code == 0 and "Écran : le système ne le voit pas" in texte and "X et Y ensemble aussi" in texte, texte)
        code, texte = lancer_controle("vitesse")
        g.verifier("Vitesse sans écran : pas essayée", code == 1 and "l'écran ne s'ouvre pas" in texte, texte)
        carte.panne = {}

        controle.DUREE_VITESSE = 0.5
        code, texte = lancer_controle("vitesse")
        g.verifier("Contrôle de la vitesse : temps par image et part du processeur",
                   code == 0 and texte.count("dessin ") == 2 and texte.count("Processeur : ") == 2, texte)
        g.verifier("À la fin : écran éteint, broches rendues", not carte.lumiere and not carte.prises)

        def interrompre(texte):
            raise KeyboardInterrupt
        code, texte = lancer_controle("ecran", entree=interrompre)
        g.verifier("Ctrl+C : l'écran s'éteint aussi", code == 1 and not carte.lumiere and not carte.prises)

        occupe = pirate_audio.Ecran()
        code, texte = lancer_controle("ecran")
        occupe.fermer()
        g.verifier("Lecteur pas arrêté : l'outil le dit", code == 1 and "arrêter l'autre programme" in texte, texte)
        code, texte = lancer_controle("son")
    g.verifier("Pas de carte son : rien n'est joué, l'outil le dit", code == 1 and "ne voit pas la carte son" in texte, texte)


def essai_son(g):
    gauche, droite = g.local / "gauche.wav", g.local / "droite.wav"
    controle.creer_son(gauche, True, False, -30.0)
    controle.creer_son(droite, False, True, -30.0)
    cadence, n, a, b = lire_son(gauche)
    c, d = lire_son(droite)[2:]
    attendu = round(32767 * 10 ** (-30 / 20))
    g.verifier("Son d'essai : 1 s, à -30 dB, à gauche seulement puis à droite seulement",
               n == cadence == 48000 and abs(a - attendu) <= 2 and b == 0 and c == 0 and abs(d - attendu) <= 2,
               f"{a} sur 32767")
    with _une_carte:
        codes = [lancer_controle("son", "--niveau", x)[0] for x in ("0", "-5", "-61")]
    g.verifier("Son trop fort refusé : -12 dB au plus", codes == [2, 2, 2] and controle.NIVEAU == -30.0)


# Connexion à Spotify

P1, P2 = "spotify:playlist:un", "spotify:playlist:deux"
_un_spotify = threading.Lock()


@contextmanager
def faux_spotify(g):
    """Le vrai code de spotify_web.py, avec les fichiers du groupe et un serveur sur ce Mac."""
    with _un_spotify:
        serveur = communs.Serveur()
        for p, nom in ((P1, "Une"), (P2, "Deux")):
            pid = p.rsplit(":", 1)[1]
            serveur.route(f"/playlists/{pid}", corps=json.dumps({"name": nom, "images": []}).encode())
            serveur.route(f"/playlists/{pid}/items", corps=json.dumps(
                {"items": [{"item": {"uri": "spotify:track:x", "name": "X"}}], "next": None}).encode())
        avant = spotify_web.JETON, spotify_web.CONFIG, spotify_web.LOCAL, spotify_web.API, spotify_web._post_token
        spotify_web.LOCAL, spotify_web.API = g.local, serveur.base
        spotify_web.JETON, spotify_web.CONFIG = g.local / "spotify_token.json", g.local / "config.json"
        spotify_web.CONFIG.write_text('{"spotify_client_id": "identifiant"}')
        try:
            yield serveur
        finally:
            spotify_web.JETON, spotify_web.CONFIG, spotify_web.LOCAL, spotify_web.API, spotify_web._post_token = avant


def vraies_playlists(L):
    L.biblio.charger_playlist = lambda uri: Bibliotheque.charger_playlist(L.biblio, uri)


def ecrire_jeton(expire=3600):
    spotify_web._ecrire_jeton({"access_token": "essai", "refresh_token": "essai", "expires_in": expire})


def erreurs_vues(L):
    return [p["erreur"] for p in L.etat_pour_parents()["contenu"]["playlists"]]


def essai_sans_jeton(g):
    g.creer_musique()
    with faux_spotify(g) as serveur:
        L = g.lecteur(cfg=g.cfg(playlists=[P1, P2]), avant_demarrage=vraies_playlists)
        g.verifier("Sans autorisation de Spotify : pas bloqué sur le chargement, les fichiers sont là",
                   L.ecran == "playlists" and [p["source"] for p in L.playlists] == ["local"] * len(communs.DOSSIERS)
                   and not serveur.requetes)
        etat = L.etat_pour_parents()
        g.verifier("L'état dit pourquoi les playlists manquent",
                   erreurs_vues(L) == [RAISON_AUTORISATION] * 2
                   and etat["derniere_erreur"]["texte"] == "pas d'autorisation de Spotify", str(etat["contenu"]["playlists"]))
        ecrire_jeton()
        g.verifier("L'autorisation arrive : les playlists viennent seules, en moins de 4 s, l'erreur disparaît",
                   attendre(lambda: [p["nom"] for p in L.playlists][:2] == ["Une", "Deux"], 4)
                   and erreurs_vues(L) == [None, None])


def essai_jeton_expire(g):
    refus = {"code": 400}

    def poster(params):
        if refus["code"]:
            raise urllib.error.HTTPError("x", refus["code"], "refusé", {}, None)
        return {"access_token": "neuf", "expires_in": 3600}
    with faux_spotify(g) as serveur:
        spotify_web._post_token = poster
        ecrire_jeton(expire=0)
        (g.local / "cache" / "playlists").mkdir(exist_ok=True)
        (g.local / "cache" / "playlists" / "un.json").write_text(json.dumps(communs.playlist_spotify(P1)))
        L = g.lecteur(cfg=g.cfg(playlists=[P1, P2]), avant_demarrage=vraies_playlists)
        g.verifier("Autorisation expirée : la dernière playlist connue reste, l'état dit de refaire la connexion",
                   [p["uri"] for p in L.playlists] == [P1] and erreurs_vues(L) == [RAISON_AUTORISATION] * 2
                   and not serveur.requetes, str(erreurs_vues(L)))
        demandes = L.chargement_demande
        time.sleep(2.5)
        g.verifier("En attendant, Spotify n'est pas redemandé sans cesse", L.chargement_demande == demandes)
        refus["code"] = None
        ecrire_jeton()
        g.verifier("Connexion refaite : les playlists reviennent seules",
                   attendre(lambda: [p["nom"] for p in L.playlists] == ["Une", "Deux"], 4) and erreurs_vues(L) == [None, None])
        # Spotify en panne : ce n'est pas un problème d'autorisation
        refus["code"] = 503
        ecrire_jeton(expire=0)
        g.dans_la_boucle(L._recharger_playlists)
        attendre(lambda: L.chargement_recu >= demandes + 2)
        g.verifier("Spotify en panne (503) : pas confondu avec une autorisation expirée",
                   L.sans_autorisation is None and erreurs_vues(L) == [None, None])


def essai_lancer_sans_jeton(g):
    """Choisir un titre sans autorisation : le contournement par Soloist prend le relais."""
    with faux_spotify(g):
        L = g.lecteur(cfg=g.cfg(playlists=[P1]))
        L.biblio.demarrer = lambda *x: Bibliotheque.demarrer(L.biblio, *x)
        secours = []
        L._jouer_secours = lambda *x: secours.append(x)
        g.dans_la_boucle(lambda: L._jouer(P1, communs.TITRES_SPOTIFY[1]))
        g.verifier("Titre choisi sans autorisation : le lecteur passe par Soloist",
                   attendre(lambda: secours == [(P1, communs.TITRES_SPOTIFY[1])]))


def essai_connexion(g):
    """La connexion complète, avec une fausse réponse de Spotify sur le port 8888."""
    ouverts, vus, resultat = [], [], {}
    with faux_spotify(g):
        spotify_web._post_token = lambda params: vus.append(params) or {
            "access_token": "a", "refresh_token": "r", "expires_in": 3600}
        messages = Messages()
        avant = spotify_web.webbrowser, spotify_web.sys
        spotify_web.print = messages
        spotify_web.webbrowser = types.SimpleNamespace(open=lambda url: ouverts.append(url) or True)

        def connecter():
            try:
                spotify_web.connexion(delai_s=10)
                resultat["fin"] = "réussie"
            except BaseException as e:
                resultat["fin"] = repr(e)
        environnement = {k: os.environ.pop(k) for k in ("DISPLAY", "WAYLAND_DISPLAY") if k in os.environ}
        try:
            spotify_web.sys = types.SimpleNamespace(platform="linux")
            fil = threading.Thread(target=connecter)
            fil.start()
            attendre(lambda: messages.compte("https://"))
            adresse = next((x for bloc in messages.lignes for x in bloc.splitlines() if x.startswith("https://")), "")
            q = urllib.parse.parse_qs(urllib.parse.urlparse(adresse).query)
            g.verifier("Sans navigateur (le Pi) : l'adresse complète est affichée, seule sur sa ligne",
                       adresse.startswith(spotify_web.AUTH_URL) and q["redirect_uri"] == [spotify_web.REDIRECT_URI]
                       and q["client_id"] == ["identifiant"] and not ouverts, str(messages.lignes)[:200])
            urllib.request.urlopen(spotify_web.REDIRECT_URI + "?" + urllib.parse.urlencode(
                {"code": "code-essai", "state": q["state"][0]}), timeout=5).read()
            fil.join(5)
            g.verifier("Réponse de Spotify reçue : autorisation enregistrée, lisible par ce seul compte",
                       resultat["fin"] == "réussie" and vus[0]["code"] == "code-essai"
                       and json.loads(spotify_web.JETON.read_text())["refresh_token"] == "r"
                       and spotify_web.JETON.stat().st_mode & 0o777 == 0o600, resultat["fin"])
            messages.lignes.clear()
            spotify_web.sys = types.SimpleNamespace(platform="darwin")
            spotify_web._ouvrir("https://essai", 300)
            avec = ouverts == ["https://essai"] and not messages.compte("https://essai")
            spotify_web.webbrowser = types.SimpleNamespace(open=lambda url: False)
            spotify_web._ouvrir("https://essai", 300)
            g.verifier("Sur le Mac : le navigateur s'ouvre. S'il ne s'ouvre pas, l'adresse est affichée",
                       avec and messages.compte("https://essai") == 1)
            spotify_web.CONFIG.unlink()
            connecter()
            g.verifier("Sans config.json : un message clair", "config.json absent" in resultat["fin"], resultat["fin"])
        finally:
            spotify_web.webbrowser, spotify_web.sys = avant
            del spotify_web.print
            os.environ.update(environnement)


GROUPES = [essai_affichage, essai_boutons, essai_bouton_coince, essai_pannes, essai_choix_et_arret,
           essai_config_txt, essai_controle, essai_son, essai_sans_jeton, essai_jeton_expire, essai_lancer_sans_jeton, essai_connexion]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bavard", action="store_true", help="afficher les messages du lecteur")
    args = parser.parse_args()
    communs.preparer(args.bavard)
    sys.exit(communs.lancer(GROUPES))


if __name__ == "__main__":
    main()

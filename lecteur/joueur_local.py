"""Lecture des fichiers audio du lecteur (écoute hors ligne), et des radios en direct.

Deux moteurs, avec les mêmes fonctions :
- sur le Pi : mpv, piloté par sa prise de commande JSON ;
- sur le Mac (simulateur) : AVFoundation, le moteur audio de macOS, par un petit
  script lancé avec osascript. Rien à installer.

Fonctions communes :
    ouvrir(chemin, position, volume) -> durée en secondes, ou None si illisible
    jouer(), pause(), arreter(), aller(position), volume(v)
    etat() -> {"position": s, "duree": s, "joue": bool}, ou None
Le volume va de 0 à 1.

Une radio n'a ni durée ni position, et le réseau peut être lent : rien n'attend.
    ouvrir_direct(adresse, volume) -> True si la demande est partie ; le son vient plus tard
    etat_direct() -> {"joue": le son sort, "fini": coupé ou refusé}, ou None si le moteur ne répond pas
    arreter() ferme le direct, et la connexion avec lui ; volume(v) vaut aussi pour lui
"""
import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path


def creer_joueur():
    if shutil.which("mpv"):
        return JoueurMpv()
    if sys.platform == "darwin":
        return JoueurMac()
    print("Aucun lecteur audio local : installer mpv.", flush=True)
    return None


class JoueurMac:
    SCRIPT = Path(__file__).with_name("joueur_mac.js")

    def __init__(self):
        self._verrou = threading.Lock()
        self._proc = None
        atexit.register(self._fermer)

    def _demarrer(self):
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                ["osascript", "-l", "JavaScript", str(self.SCRIPT)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)

    def _commande(self, **c):
        with self._verrou:
            for _ in range(2):  # si le petit lecteur s'est arrêté, on le relance une fois
                self._demarrer()
                try:
                    self._proc.stdin.write(json.dumps(c) + "\n")
                    self._proc.stdin.flush()
                    ligne = self._proc.stdout.readline()
                    if ligne:
                        return json.loads(ligne)
                except (BrokenPipeError, OSError, ValueError):
                    pass
                self._proc = None
            return {"erreur": "lecteur audio indisponible"}

    def ouvrir(self, chemin, position=0.0, volume=1.0):
        r = self._commande(c="ouvrir", chemin=str(chemin), position=float(position), volume=float(volume))
        return r.get("duree") if "erreur" not in r else None

    def jouer(self):
        self._commande(c="jouer")

    def pause(self):
        self._commande(c="pause")

    def arreter(self):
        self._commande(c="arreter")

    def aller(self, position):
        self._commande(c="aller", position=float(position))

    def volume(self, v):
        self._commande(c="volume", volume=float(v))

    def etat(self):
        r = self._commande(c="etat")
        if "erreur" in r or r.get("vide"):
            return None
        return r

    def ouvrir_direct(self, adresse, volume=1.0):
        return "erreur" not in self._commande(c="direct", adresse=adresse, volume=float(volume))

    def etat_direct(self):
        r = self._commande(c="etat_direct")
        return None if "erreur" in r else r

    def _fermer(self):
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.stdin.write('{"c": "quitter"}\n')
                self._proc.stdin.flush()
                self._proc.wait(timeout=2)
            except Exception:
                self._proc.kill()


class JoueurMpv:
    """mpv en arrière-plan, piloté par une prise locale (IPC JSON).

    À la fin d'un fichier, mpv s'arrête sur la dernière image (keep-open) : il ne joue plus, et
    annonce une position un peu avant la durée. Le son, lui, va jusqu'au bout.
    """
    # Pour une radio seulement. mpv n'ouvre que l'adresse donnée : pas de renvoi vers une autre, et du son,
    # pas une liste d'autres adresses. Rien n'est gardé du passé : au débit d'une radio, 50 Mo de mémoire en 1 h.
    DIRECT = {
        "demuxer": "+lavf", "demuxer-lavf-o": "format_whitelist=[mp3,aac,ogg,flac]", "access-references": "no",
        "stream-lavf-o": "max_redirects=0", "tls-verify": "yes", "network-timeout": "10",
        "demuxer-max-bytes": "2MiB", "demuxer-max-back-bytes": "0",
    }

    # WirePlumber garde le volume de chaque flux, et le redonne au suivant du même rôle. mpv et Soloist ont le
    # même rôle, « Music » : sans cette ligne, le volume de Soloist s'ajoute à celui de mpv, et tout sort trop
    # faible. Avec elle, le flux de mpv reste à 100 %, et il ne change pas non plus le volume gardé pour Soloist.
    FLUX = "{ state.restore-props = false }"

    def __init__(self):
        self._prise = os.path.join(tempfile.gettempdir(), f"lecteur-mpv-{os.getpid()}.sock")
        self._verrou = threading.Lock()
        self._proc = None
        self._sock = None
        self._fichier = None
        self._requete = 0
        atexit.register(self._fermer)

    def _demarrer(self):
        if self._proc is None or self._proc.poll() is not None:
            self._sock = None
            self._proc = subprocess.Popen(
                ["mpv", "--no-config", "--ytdl=no", "--load-scripts=no", "--idle=yes", "--no-video",
                 "--no-terminal", "--keep-open=yes", f"--input-ipc-server={self._prise}"],
                env={**os.environ, "PIPEWIRE_PROPS": self.FLUX},
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if self._sock is None:
            for _ in range(50):
                try:
                    self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self._sock.connect(self._prise)
                    self._sock.settimeout(3)
                    self._fichier = self._sock.makefile("r", encoding="utf-8")
                    return
                except OSError:
                    self._sock = None
                    time.sleep(0.1)
            raise OSError("mpv ne répond pas")

    def _commande(self, *args):
        with self._verrou:
            try:
                self._demarrer()
                self._requete += 1
                n = self._requete
                commande = args[0] if isinstance(args[0], dict) else list(args)
                self._sock.sendall((json.dumps({"command": commande, "request_id": n}) + "\n").encode())
                while True:  # mpv envoie aussi des événements : on attend notre réponse
                    reponse = json.loads(self._fichier.readline())
                    if reponse.get("request_id") == n:
                        return reponse
            except (OSError, ValueError):
                self._sock = None
                return {"error": "mpv indisponible"}

    def _propriete(self, nom):
        r = self._commande("get_property", nom)
        return r.get("data") if r.get("error") == "success" else None

    def ouvrir(self, chemin, position=0.0, volume=1.0):
        self._commande("set_property", "pause", True)
        self._commande("set_property", "volume", round(volume * 100))
        self._commande("set_property", "start", f"{float(position):.1f}")
        self._commande("loadfile", str(chemin), "replace")
        inactif = 0
        for _ in range(30):  # attendre que la durée soit connue
            duree = self._propriete("duration")
            if duree:
                return duree
            # mpv n'a plus rien à jouer : fichier illisible, inutile d'attendre 3 s
            inactif = inactif + 1 if self._propriete("idle-active") else 0
            if inactif >= 4:
                return None
            time.sleep(0.1)
        return None

    def jouer(self):
        self._commande("set_property", "pause", False)

    def pause(self):
        self._commande("set_property", "pause", True)

    def arreter(self):
        self._commande("stop")

    def aller(self, position):
        self._commande("seek", float(position), "absolute")

    def volume(self, v):
        self._commande("set_property", "volume", round(v * 100))

    def etat(self):
        position = self._propriete("time-pos")
        duree = self._propriete("duration")
        if position is None or not duree:
            return None
        fini = bool(self._propriete("eof-reached"))
        joue = not self._propriete("pause") and not fini
        return {"position": position, "duree": duree, "joue": joue}

    def ouvrir_direct(self, adresse, volume=1.0):
        self._commande("stop")
        self._commande("set_property", "volume", round(volume * 100))
        self._commande("set_property", "start", "none")     # la position du dernier fichier
        self._commande("set_property", "pause", False)
        r = self._commande({"name": "loadfile", "url": adresse, "flags": "replace", "options": self.DIRECT})
        return r.get("error") == "success"

    def etat_direct(self):
        vide, attend = self._propriete("idle-active"), self._propriete("core-idle")
        if vide is None or attend is None:
            return None
        return {"joue": not attend, "fini": bool(vide or self._propriete("eof-reached"))}

    def _fermer(self):
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()

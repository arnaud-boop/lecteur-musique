"""L'état du lecteur pour les parents : ce qui est déposé dans le dépôt privé.

Ne contient jamais : nom de réseau Wi-Fi, mot de passe, clé, nom de compte. Il reste petit :
les listes sont limitées, et raccourcies si le fichier dépasse TAILLE_MAX.
"""
import hashlib
import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

FORMAT = 1                  # à augmenter si la forme de l'état change
SIGNAUX_MAX = 30            # les derniers signaux d'écoute
AVIS_MAX = 100              # les derniers avis
SUGGESTIONS_MAX = 30
TAILLE_MAX = 60_000         # octets
SANS_DEPOT = ("place_libre_go",)    # bouge tout le temps : comme la date, ne suffit pas pour un dépôt


def version_code(racine):
    """« 1a2b3c4 2026-12-23 », écrit par git archive (mode d'emploi du Pi) dans version.txt.
    Dans une copie de travail (Mac), le numéro du commit en cours."""
    try:
        texte = (Path(racine) / "lecteur" / "version.txt").read_text(encoding="utf-8").strip()
        if texte and "$" not in texte:
            return texte[:40]
        git = Path(racine) / ".git"
        tete = (git / "HEAD").read_text(encoding="utf-8").strip()
        if tete.startswith("ref: "):
            ref = tete[5:]
            if (git / ref).is_file():
                tete = (git / ref).read_text(encoding="utf-8").strip()
            else:
                lignes = (git / "packed-refs").read_text(encoding="utf-8").splitlines()
                tete = next(ligne.split()[0] for ligne in lignes if ligne.endswith(" " + ref))
        return tete[:7]
    except (OSError, StopIteration, IndexError):
        return None


def version_soloist():
    """Seulement sur le Pi, où installer.sh met Soloist à sa place. None ailleurs."""
    programme = shutil.which("soloist")
    if not programme:
        return None
    try:
        r = subprocess.run([programme, "--version"], capture_output=True, text=True, timeout=15,
                           stdin=subprocess.DEVNULL)
        texte = (r.stdout.strip().splitlines() or [""])[0]
        # « soloist 2.1.1.7 build 1798005672 (20261223) » : la date compte, une version expire après 90 jours.
        court = re.match(r".*?\(\d{8}\)", texte)
        return (court.group() if court else texte)[:80] or None
    except (OSError, subprocess.SubprocessError):
        return None


class Etat:
    """Construit l'état à partir de ce que le lecteur donne (voir Lecteur._instantane)."""

    def __init__(self, appareil, racine, dossier_musique):
        self.appareil = appareil
        self.dossier_musique = Path(dossier_musique)
        self._racine = racine
        self._versions = None

    def _place_libre(self):
        try:
            return round(shutil.disk_usage(self.dossier_musique).free / 1e9, 1)
        except OSError:
            return None

    @staticmethod
    def _sans_parametres(podcast, cle="flux"):
        """L'adresse d'un podcast payant (ou d'une radio) peut contenir un code personnel après « ? ». Le site sait
        ainsi que l'adresse n'est pas entière, et ne la recopie pas dans les réglages."""
        if isinstance(podcast, dict):
            return {**podcast, cle: Etat._sans_parametres(podcast.get(cle))}
        debut, code, _ = str(podcast).partition("?")
        return debut + ("?…" if code else "")

    def construire(self, vu, suggestions, refuses, version=None):
        if self._versions is None:
            self._versions = {"lecteur": version_code(self._racine), "soloist": version_soloist()}
        etat = {
            "format": FORMAT,
            "appareil": self.appareil,
            "veille": vu["veille"],
            "lecture": vu["lecture"],
            "volume": vu["volume"],
            "spotify": vu["spotify"],
            "reglages": {"appliques": {**vu["reglages"], "podcasts": [
                self._sans_parametres(p) for p in vu["reglages"]["podcasts"] or []], "radios": [
                self._sans_parametres(r, "adresse") for r in vu["reglages"].get("radios") or []]}, "refuses": refuses,
                "version": version},
            "contenu": {"playlists": vu["contenu"]["playlists"],
                        "podcasts": [self._sans_parametres(p) for p in vu["contenu"]["podcasts"]]},
            "avis": vu["avis"][:AVIS_MAX],
            "signaux": [{k: ev.get(k) for k in ("moment", "signal", "titre", "nom", "playlist", "entendu_s")
                         if ev.get(k) is not None} for ev in reversed(vu["signaux"][-SIGNAUX_MAX:])],
            "suggestions": suggestions[:SUGGESTIONS_MAX],
            "place_libre_go": self._place_libre(),
            "versions": self._versions,
            "derniere_erreur": vu["erreur"],
        }
        while len(en_texte(etat).encode("utf-8")) > TAILLE_MAX:
            longue = max(("avis", "signaux", "suggestions"), key=lambda k: len(etat[k]))
            if not etat[longue]:
                break
            etat[longue] = etat[longue][:len(etat[longue]) // 2]
        return etat


def empreinte(etat):
    """Change seulement si l'état mérite un nouveau dépôt."""
    utile = {cle: valeur for cle, valeur in etat.items() if cle not in SANS_DEPOT}
    return hashlib.sha256(json.dumps(utile, sort_keys=True).encode()).hexdigest()


def en_texte(etat, date=None):
    """Le fichier déposé. La date est ajoutée ici : seule, elle n'est pas un changement."""
    date = date or datetime.now().astimezone().isoformat(timespec="seconds")
    return json.dumps({"date": date, **etat}, ensure_ascii=False, indent=1) + "\n"

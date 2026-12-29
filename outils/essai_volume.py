"""Essais du niveau réel du son : les fichiers et la radio (mpv) aussi forts que Spotify (Soloist), à volume égal.

À lancer sur le Pi ou dans la machine virtuelle : il faut mpv, PipeWire et WirePlumber. Le niveau est mesuré à une
sortie muette créée pour l'essai : on n'entend rien. Un faux Soloist (pw-cat) ouvre un flux de rôle « Music » et règle
le volume sur ce flux, comme le vrai. Ni Spotify, ni Internet, ni dossier local/.

    python3 outils/essai_volume.py
"""
import array
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import essais_communs as communs  # noqa: E402
from essais_communs import attendre  # noqa: E402

from lecteur import joueur_local  # noqa: E402

PROGRAMMES = "mpv", "pw-cat", "pw-cli", "pw-dump", "pw-record", "wpctl"
SORTIE = f"essai-volume-{os.getpid()}"
TON = 20 * math.log10(8000 / 32768 / math.sqrt(2))      # niveau du son d'essai, en dBFS
ECART = 0.5                                             # dB


def baisse(volume):
    """En dB, pour un volume de 0 à 1 : la courbe de Soloist, le cube."""
    return 60 * math.log10(volume)


def fichier_ton(chemin, secondes=40):
    un = array.array("h", (int(8000 * math.sin(2 * math.pi * i / 48)) for i in range(48) for _ in (0, 1)))
    with wave.open(str(chemin), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(48000)
        f.writeframes(un.tobytes() * 1000 * secondes)
    return chemin


def sortie_muette():
    """Existe tant que pw-cli est ouvert."""
    p = subprocess.Popen(["pw-cli"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
    p.stdin.write("create-node adapter { factory.name=support.null-audio-sink node.name=" + SORTIE
                  + " media.class=Audio/Sink audio.position=[FL FR] monitor.channel-volumes=true priority.session=1 }\n")
    p.stdin.flush()
    return p


def noeuds(classe):
    """[{"id", "nom", "role", "volumes"}] des éléments de PipeWire de cette classe."""
    resultat = []
    for o in json.loads(subprocess.run(["pw-dump"], capture_output=True, text=True, check=True).stdout):
        info = o.get("info") or {}
        p = info.get("props") or {}
        if p.get("media.class") == classe:
            v = next((x["channelVolumes"] for x in (info.get("params") or {}).get("Props", []) if "channelVolumes" in x), [])
            resultat.append({"id": o["id"], "nom": p.get("node.name"), "role": p.get("media.role"), "volumes": [round(x, 3) for x in v]})
    return resultat


def flux(nom):
    return next((n for n in noeuds("Stream/Output/Audio") if n["nom"] == nom), None)


def niveau(chemin):
    """Le niveau à la sortie, en dBFS, sur une seconde."""
    p = subprocess.Popen(["pw-record", "--target", SORTIE, "-P", "{ stream.capture.sink=true }", "--format", "f32",
                          "--rate", "48000", "--channels", "2", str(chemin)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.8)
    p.terminate()
    p.wait()
    octets = chemin.read_bytes()
    debut = octets.index(b"data") + 8
    son = array.array("f", octets[debut:debut + (len(octets) - debut) // 8 * 8])[-96000:]      # la dernière seconde
    moyenne = math.sqrt(sum(x * x for x in son) / max(1, len(son)))
    return 20 * math.log10(moyenne) if moyenne else -999.0


class FauxSoloist:
    """volume None : il ne le règle pas, il garde celui que WirePlumber lui donne."""

    def __init__(self, ton, volume):
        self._p = subprocess.Popen(["pw-cat", "--playback", "--media-role", "Music", str(ton)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not attendre(lambda: (flux("pw-cat") or {}).get("volumes"), 5):
            raise RuntimeError("le faux Soloist ne joue pas")
        time.sleep(0.3)
        self.au_debut = flux("pw-cat")["volumes"][0]
        if volume is not None:
            subprocess.run(["wpctl", "set-volume", str(flux("pw-cat")["id"]), str(volume)], check=True)
            time.sleep(0.3)

    def fermer(self):
        self._p.terminate()
        self._p.wait()
        attendre(lambda: flux("pw-cat") is None, 3)


def serveur(fichier):
    class Requete(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "audio/flac")
            self.end_headers()
            try:
                self.wfile.write(fichier.read_bytes())
            except OSError:
                pass            # mpv a fermé
    s = ThreadingHTTPServer(("127.0.0.1", 0), Requete)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def essai_niveau(g):
    ton, prise = fichier_ton(g.local / "ton.wav"), g.local / "prise.wav"
    flac = g.local / "ton.flac"
    subprocess.run(["mpv", "--no-config", "--no-terminal", "--no-video", str(ton), f"--o={flac}", "--of=flac", "--oac=flac"], check=True)
    web, sortie = serveur(flac), sortie_muette()
    os.environ["PIPEWIRE_NODE"] = SORTIE                # tous les flux de l'essai vont là
    joueur = joueur_local.JoueurMpv()
    joueur._prise = str(g.local / "mpv.sock")

    def spotify(volume):
        s = FauxSoloist(ton, volume)
        n = niveau(prise)
        s.fermer()
        return s.au_debut, n

    def fichier(volume):
        joueur.ouvrir(ton, 0, volume)
        joueur.jouer()

    def radio(volume):
        joueur.ouvrir_direct(f"http://127.0.0.1:{web.server_address[1]}/direct.flac", volume)
        attendre(lambda: (joueur.etat_direct() or {}).get("joue"), 8)

    def mesurer(ouvrir, volume):
        ouvrir(volume)
        attendre(lambda: flux("mpv"), 5)
        n, f = niveau(prise), flux("mpv")
        return n, f

    depart = None
    try:
        if not attendre(lambda: any(n["nom"] == SORTIE for n in noeuds("Audio/Sink")), 5):
            raise RuntimeError("la sortie muette n'est pas créée")
        depart, fort = spotify(1.0)
        g.verifier("La mesure est juste : le faux Soloist à 100 % donne le niveau du fichier", abs(fort - TON) < ECART, f"{fort:.1f} dBFS, attendu {TON:.1f}")

        # Le défaut du vrai Pi : le volume de Soloist, gardé par WirePlumber, s'ajoutait à celui de mpv.
        for nom, ouvrir in (("Fichier", fichier), ("Radio", radio)):
            mesures = {}
            for avant in (0.4, 1.0):
                spotify(avant)
                n, f = mesurer(ouvrir, 0.4)
                joueur.arreter()
                attendre(lambda: flux("mpv") is None, 3)
                mesures[avant] = n
                g.verifier(f"{nom} à 40 %, après Spotify à {avant:.0%} : le niveau attendu, une seule baisse",
                           abs(n - TON - baisse(0.4)) < ECART and f["volumes"] == [1.0, 1.0], f"{n:.1f} dBFS, attendu {TON + baisse(0.4):.1f}, flux de mpv {f}")

        # L'inverse : mpv ne laisse rien à Soloist.
        spotify(0.4)
        fichier(1.0)
        joueur.volume(0.7)
        time.sleep(1.5)
        radio(1.0)
        time.sleep(1.5)
        joueur.arreter()
        repris, n = spotify(None)
        g.verifier("Après un fichier et la radio à 100 %, le flux de Soloist retrouve son volume de 40 %", repris == 0.064 and abs(n - TON - baisse(0.4)) < ECART, f"{repris}, {n:.1f} dBFS")

        # La même courbe, et les boutons A et B pendant l'écoute
        spotify(0.2)
        fichier(1.0)
        lignes, ecarts = [], []
        for v in (0.2, 0.4, 0.6, 1.0):
            joueur.volume(v)
            time.sleep(0.3)
            mpv = niveau(prise)
            joueur.pause()
            soloist = spotify(v)[1]
            joueur.jouer()
            ecarts.append(mpv - soloist)
            lignes.append(f"{v:.0%} : mpv {mpv - TON:.1f}, Soloist {soloist - TON:.1f}, écart {mpv - soloist:+.2f} dB")
        g.verifier("mpv et Soloist suivent la même courbe à 20, 40, 60 et 100 %", max(map(abs, ecarts)) < ECART, " ; ".join(lignes))
    finally:
        joueur._fermer()
        if depart:
            spotify(depart ** (1 / 3))                  # le volume gardé avant l'essai
        sortie.terminate()
        web.shutdown()


def main():
    manquent = [p for p in PROGRAMMES if not shutil.which(p)]
    if manquent:
        sys.exit(f"Rien n'est essayé ici : il manque {', '.join(manquent)}. À lancer sur le Pi ou dans la machine virtuelle.")
    communs.preparer(False)
    sys.exit(communs.lancer([essai_niveau]))


if __name__ == "__main__":
    main()

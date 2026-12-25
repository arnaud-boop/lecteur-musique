"""Contrôle du Pirate Audio sur le Pi : écran, boutons, son et vitesse. Sans Spotify ni Internet.

Le lecteur doit être arrêté pendant l'essai : il utilise le même écran.

    systemctl --user stop lecteur
    python3 outils/controle_materiel.py             tout, dans l'ordre
    python3 outils/controle_materiel.py boutons     une seule partie : ecran, boutons, son ou vitesse
    systemctl --user start lecteur

Son : très faible (-30 dB), à gauche puis à droite. Poser le casque sur la table au premier essai, puis
l'approcher de l'oreille. Pas assez fort : --niveau -20 (le plus fort permis : -12).

Ctrl+C arrête l'essai. L'écran s'éteint toujours à la fin.
"""
import argparse
import array
import math
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image, ImageDraw  # noqa: E402

from lecteur import pirate_audio, rendu  # noqa: E402
from lecteur.app import IMAGES_PAR_SECONDE  # noqa: E402

PARTIES = ("ecran", "boutons", "son", "vitesse")
CARTES_SON = Path("/proc/asound/cards")
NIVEAU, NIVEAU_MAX = -30.0, -12.0       # dB, 0 étant le plus fort possible
DELAI_BOUTONS = 120.0
DUREE_VITESSE = 5.0                     # secondes par écran mesuré
ATTENDUS = [{"A"}, {"B"}, {"X"}, {"Y"}, {"X", "Y"}]


def pause(texte):
    input(f"{texte}\n  Entrée pour continuer. ")


class SansEcran:
    """L'écran ne s'ouvre pas : les boutons s'essaient quand même, avec les messages du terminal."""

    def dessiner(self, octets):
        pass

    lumiere = dessiner


# Images de contrôle

def mire(appuyes=()):
    """Haut de l'écran, couleurs, et place des quatre boutons. Un bouton appuyé devient jaune."""
    img = Image.new("RGB", (rendu.TAILLE, rendu.TAILLE), rendu.NOIR)
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 239, 239), outline=rendu.BLANC)      # un bord manquant : image décalée
    d.polygon([(120, 6), (106, 24), (134, 24)], fill=rendu.BLANC)
    d.text((120, 36), "HAUT", font=rendu.police(18), fill=rendu.BLANC, anchor="mm")
    couleurs = (("ROUGE", (255, 0, 0)), ("VERT", (0, 255, 0)), ("BLEU", (0, 0, 255)), ("BLANC", rendu.BLANC))
    for i, (nom, couleur) in enumerate(couleurs):
        y = 56 + 30 * i
        d.rectangle((56, y, 183, y + 27), fill=couleur)
        d.text((120, y + 14), nom, font=rendu.police(16), anchor="mm",
               fill=rendu.BLANC if nom == "BLEU" else rendu.NOIR)
    for x in range(128):                                    # nuances : un dégradé sans marche ni couleur
        d.line((56 + x, 184, 56 + x, 206), fill=(2 * x,) * 3)
    for nom, (x, y) in {"A": (28, 40), "B": (28, 200), "X": (211, 40), "Y": (211, 200)}.items():
        appuye = nom in appuyes
        d.ellipse((x - 20, y - 20, x + 20, y + 20), fill=rendu.ACCENT if appuye else rendu.PASTILLE)
        d.text((x, y), nom, font=rendu.police(24), fill=rendu.NOIR if appuye else rendu.BLANC, anchor="mm")
    return img


def vues_mesurees():
    """Deux écrans du lecteur, chargés comme en vrai : un titre long qui défile, et quatre vignettes."""
    titres = [{"uri": f"t{i}", "nom": "Un titre assez long pour défiler sur l'écran", "artistes": "Artiste",
               "image": "x", "vignette": "x", "jouable": True} for i in range(20)]
    playlist = {"uri": "p", "nom": "Playlist", "image": "x", "titres": titres}
    vue = {"allume": True, "soloist_ok": True, "autre_appareil": False, "playlists": [playlist],
           "disponibles": [True], "sel_playlist": 0, "playlist_en_cours": 0, "peut_revenir": True,
           "ouverte": playlist, "ouverte_en_cours": True, "sel_titre": 1, "titre_en_cours": "t1",
           "en_lecture": True, "avis": {"t1": "aime"},
           "volume": 50, "volume_max": 100, "pas_volume": 10, "superposition": None,
           "lecture": {"nom": titres[0]["nom"], "artistes": "Artiste", "image": "x", "duree_ms": 200000,
                       "position_ms": 60000, "en_pause": False, "avis": "aime"}}
    return {"écran Lecture": {**vue, "ecran": "lecture"}, "liste des titres": {**vue, "ecran": "titres"}}


# Parties de l'essai. Chacune renvoie True si rien ne manque.

def verifier():
    """Ce que le système voit, avant d'ouvrir quoi que ce soit."""
    cartes = CARTES_SON.read_text() if CARTES_SON.exists() else ""
    points = (("bus de l'écran", os.path.exists(f"/dev/spidev{pirate_audio.SPI_BUS}.{pirate_audio.SPI_SELECTION}")),
              ("broches", os.path.exists(pirate_audio.PUCE)),
              ("carte son", "hifiberry" in cartes.lower()))
    print("Vu par le système :", ", ".join(f"{nom} {'oui' if vu else 'NON'}" for nom, vu in points))
    tout = all(vu for _, vu in points)
    if not tout:
        print("Il manque un réglage de démarrage : lancer installation/installer.sh, puis redémarrer le Pi.")
    return tout


def essai_ecran(ecran):
    ecran.dessiner(pirate_audio.en_16_bits(mire()))
    ecran.lumiere(True)
    pause("Écran : le mot HAUT est en haut et se lit normalement, un trait blanc fait tout le tour, le nom de\n"
          "  chaque couleur est juste, le dégradé va du noir au blanc.\n"
          "  Rien à l'écran : éteindre le Pi, débrancher, et enfoncer mieux la carte.")
    ecran.lumiere(False)
    pause("Lumière : l'écran est tout noir, sans lueur, même dans une pièce sombre.")
    return True


def essai_boutons(ecran):
    faits, appuyes, debuts = [], set(), {}

    def changement(nom, appuye):
        t = time.monotonic()
        if appuye:
            appuyes.add(nom)
            debuts[nom] = t
            print(f"  {nom} appuyé")
            if appuyes in ATTENDUS and appuyes not in faits:
                faits.append(set(appuyes))
        else:
            appuyes.discard(nom)
            if nom in debuts:
                print(f"  {nom} relâché après {t - debuts.pop(nom):.2f} s")

    boutons = pirate_audio.Boutons(changement)
    print("Boutons : appuyer sur A, B, X, Y, puis sur X et Y ensemble. La lettre appuyée devient jaune,\n"
          "  à l'écran, du côté du bouton.")
    if boutons.bloques:
        print("  Déjà appuyé sans y toucher :", ", ".join(boutons.bloques))
    fin, vus = time.monotonic() + DELAI_BOUTONS, None
    try:
        while (len(faits) < len(ATTENDUS) or appuyes) and time.monotonic() < fin:
            if appuyes != vus:
                vus = set(appuyes)
                ecran.dessiner(pirate_audio.en_16_bits(mire(vus)))
                ecran.lumiere(True)
            boutons.attendre(0.2)
    finally:
        boutons.fermer()
    manquants = [" et ".join(sorted(x)) for x in ATTENDUS if x not in faits]
    print("  Pas vu : " + ", ".join(manquants) if manquants else "  Les quatre boutons marchent, X et Y ensemble aussi.")
    return not manquants


def creer_son(chemin, gauche, droite, niveau, duree=1.0, frequence=440, cadence=48000):
    """Un son pur, avec un début et une fin adoucis."""
    n, force = int(duree * cadence), 32767 * 10 ** (niveau / 20)
    valeurs = array.array("h")
    for i in range(n):
        v = force * min(1.0, i / 2400, (n - 1 - i) / 2400) * math.sin(2 * math.pi * frequence * i / cadence)
        valeurs.extend((round(v) if gauche else 0, round(v) if droite else 0))
    if sys.byteorder == "big":
        valeurs.byteswap()
    with wave.open(str(chemin), "wb") as f:
        f.setparams((2, 2, cadence, n, "NONE", ""))
        f.writeframes(valeurs.tobytes())


def _reponse(*commande):
    try:
        return subprocess.run(commande, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def essai_son(niveau):
    if "hifiberry" not in (CARTES_SON.read_text().lower() if CARTES_SON.exists() else ""):
        print("Son : pas essayé, le système ne voit pas la carte son du Pirate Audio.")
        return False
    sortie = next((x.split("=", 1)[1].strip().strip('"') for x in _reponse(
        "wpctl", "inspect", "@DEFAULT_AUDIO_SINK@").splitlines() if "node.description" in x), "inconnue")
    volume = _reponse("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@").strip() or "volume inconnu"
    print(f"Son : sortie « {sortie} », {volume}. Son d'essai à {niveau:.0f} dB.")
    pause("  Casque branché, posé sur la table.")
    with tempfile.TemporaryDirectory() as dossier:
        for cote in ("gauche", "droite"):
            fichier = Path(dossier) / f"{cote}.wav"
            creer_son(fichier, cote == "gauche", cote == "droite", niveau)
            print(f"  {cote}...", flush=True)
            try:
                subprocess.run(["pw-play", str(fichier)], check=True, timeout=10)
            except (OSError, subprocess.SubprocessError) as e:
                print(f"  Le son n'est pas parti ({type(e).__name__}).")
                return False
            time.sleep(0.5)
    return True


def essai_vitesse(ecran):
    """Le même travail que le lecteur : dessiner, convertir et envoyer IMAGES_PAR_SECONDE images par seconde."""
    pochettes = {}

    def image_de(adresse, taille):
        if taille not in pochettes:
            pochettes[taille] = Image.radial_gradient("L").resize((taille, taille)).convert("RGB")
        return pochettes[taille]

    pas, coeurs, bon = 1.0 / IMAGES_PAR_SECONDE, os.cpu_count() or 1, True
    print(f"Vitesse : {IMAGES_PAR_SECONDE} images par seconde, {DUREE_VITESSE:.0f} s par écran.")
    ecran.lumiere(True)
    for nom, vue in vues_mesurees().items():
        rendu.dessiner(vue, image_de, 0.0)          # polices et pochettes chargées avant de mesurer
        temps, debut, processeur = [], time.perf_counter(), time.process_time()
        while (t0 := time.perf_counter()) - debut < DUREE_VITESSE:
            image = rendu.dessiner(vue, image_de, t0)
            t1 = time.perf_counter()
            octets = pirate_audio.en_16_bits(image)
            t2 = time.perf_counter()
            ecran.dessiner(octets)
            t3 = time.perf_counter()
            temps.append((t1 - t0, t2 - t1, t3 - t2, t3 - t0))
            time.sleep(max(0.0, pas - (t3 - t0)))
        part = 100 * (time.process_time() - processeur) / (time.perf_counter() - debut)
        dessin, conversion, envoi, total = (1000 * sum(x) / len(temps) for x in zip(*temps))
        pire = 1000 * max(x[3] for x in temps)
        print(f"  {nom} : dessin {dessin:.1f} ms, conversion {conversion:.1f} ms, envoi {envoi:.1f} ms. "
              f"Total {total:.1f} ms, au pire {pire:.1f} ms, pour {1000 * pas:.0f} ms permises.\n"
              f"    Processeur : {part:.0f} % d'un cœur, {part / coeurs:.0f} % de l'ensemble ({coeurs} cœurs).")
        bon = bon and total < 1000 * pas
    return bon


def main():
    parser = argparse.ArgumentParser(description="Contrôle de l'écran, des boutons et du son du Pirate Audio")
    parser.add_argument("partie", nargs="?", choices=PARTIES, help="une seule partie (sinon, tout)")
    parser.add_argument("--niveau", type=float, default=NIVEAU, help="force du son en dB (-30 par défaut, -12 au plus)")
    args = parser.parse_args()
    if not -60 <= args.niveau <= NIVEAU_MAX:
        parser.error(f"--niveau : entre -60 et {NIVEAU_MAX:.0f}")
    parties = [args.partie] if args.partie else list(PARTIES)
    verifier()
    bilan, ecran = {}, None
    try:
        if parties != ["son"]:
            try:
                ecran = pirate_audio.Ecran()
            except (OSError, ImportError) as e:
                print(f"\nÉcran : {pirate_audio.expliquer(e)}")
        for partie in parties:
            print()
            if partie == "son":
                bilan[partie] = essai_son(args.niveau)
                continue
            if not ecran and partie != "boutons":
                print(f"{partie.capitalize()} : pas essayé, l'écran ne s'ouvre pas.")
                bilan[partie] = False
                continue
            essai = {"ecran": essai_ecran, "boutons": essai_boutons, "vitesse": essai_vitesse}[partie]
            try:
                bilan[partie] = essai(ecran or SansEcran())
            except (OSError, ImportError) as e:
                print(f"{partie.capitalize()} : {pirate_audio.expliquer(e)}")
                bilan[partie] = False
    except (KeyboardInterrupt, EOFError):
        print("\nEssai arrêté.")
        return 1
    finally:
        if ecran:
            ecran.fermer()
    print("\nBilan :", ", ".join(f"{x} {'fait' if ok else 'EN PANNE'}" for x, ok in bilan.items()))
    return 0 if all(bilan.values()) else 1


if __name__ == "__main__":
    sys.exit(main())

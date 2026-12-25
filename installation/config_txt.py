"""Écrit les réglages du Pirate Audio dans config.txt, le fichier lu par le Pi au démarrage.

Lancé par installer.sh : python3 installation/config_txt.py /boot/firmware/config.txt
Affiche « inchangé », ou « modifié » et le nom de la copie de l'ancien fichier, gardée à côté
(config.txt.avant-AAAAMMJJ-HHMMSS). Relancer ne crée ni doublon ni nouvelle copie.
"""
import os
import re
import sys
import time
from pathlib import Path

DEBUT = "# Lecteur, début (écrit par installation/installer.sh : changer ces lignes là-bas)"
FIN = "# Lecteur, fin"
# Broches et réglages : https://github.com/pimoroni/pirate-audio
# « dtoverlay= » seul termine la liste d'avant : les « dtparam » qui suivent vont au Pi, et pas au
# dernier « dtoverlay » (vc4-kms-v3d a lui aussi un réglage « audio »).
BLOC = f"""{DEBUT}
[all]
dtoverlay=
# Son : le Pirate Audio seulement. GPIO 25 allume son amplificateur.
dtparam=audio=off
dtoverlay=hifiberry-dac
gpio=25=op,dh
# Écran : bus SPI sans la broche 9, dont l'écran a besoin pour autre chose.
# GPIO 13 est sa lumière : éteinte jusqu'à la première image du lecteur.
dtoverlay=
dtparam=spi=on
dtoverlay=spi0-2cs,no_miso
gpio=13=op,dl
{FIN}
"""
# Lignes actives ailleurs dans le fichier, qui diraient autre chose, ou la même chose deux fois
REMPLACEES = re.compile(r"\s*(dtparam=audio=|dtparam=spi=|dtoverlay=hifiberry-dac\b|dtoverlay=spi0-|gpio=(13|25)=)")
RETIREE = "# (remplacé par le lecteur) "
HDMI = re.compile(r"\s*dtoverlay=vc4-kms-v3d(,|\s*$)")


def transformer(texte):
    """Le nouveau contenu de config.txt. Appliqué deux fois, il donne le même résultat."""
    avant, apres = texte.replace("\r\n", "\n"), ""
    if DEBUT in avant and FIN in avant.split(DEBUT, 1)[1]:
        avant, reste = avant.split(DEBUT, 1)
        apres = reste.split(FIN, 1)[1].removeprefix("\n")
    elif avant.strip():
        avant = avant.rstrip("\n") + "\n\n"
    return _nettoyer(avant) + BLOC + _nettoyer(apres)


def _nettoyer(texte):
    lignes = []
    for ligne in texte.splitlines():
        if ligne in (DEBUT, FIN):       # repère resté seul : l'autre a été effacé à la main
            continue
        if REMPLACEES.match(ligne):
            ligne = RETIREE + ligne.strip()
        elif HDMI.match(ligne) and "audio" not in ligne:
            ligne = ligne.rstrip() + ",noaudio"     # sinon, la prise HDMI est une deuxième carte son
        lignes.append(ligne + "\n")
    return "".join(lignes)


def _ecrire(chemin, contenu):
    """Un config.txt à moitié écrit empêcherait le Pi de démarrer : fichier neuf, puis remplacement."""
    neuf = chemin.with_name(chemin.name + ".nouveau")
    with open(neuf, "wb") as f:
        f.write(contenu)
        f.flush()
        os.fsync(f.fileno())
    os.replace(neuf, chemin)
    dossier = os.open(chemin.parent, os.O_RDONLY)
    try:
        os.fsync(dossier)
    finally:
        os.close(dossier)


def installer(chemin):
    """Renvoie le nom de la copie de l'ancien fichier, ou None si rien ne change."""
    ancien = chemin.read_bytes()
    texte = ancien.decode("utf-8", "surrogateescape")
    nouveau = transformer(texte)
    if nouveau == texte:
        return None
    copie = chemin.with_name(f"{chemin.name}.avant-{time.strftime('%Y%m%d-%H%M%S')}")
    _ecrire(copie, ancien)
    _ecrire(chemin, nouveau.encode("utf-8", "surrogateescape"))
    return copie.name


if __name__ == "__main__":
    copie = installer(Path(sys.argv[1]))
    print(f"modifié (ancien fichier gardé : {copie})" if copie else "inchangé")

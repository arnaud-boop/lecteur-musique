"""Lancer le lecteur : python3 -m lecteur

Par défaut, l'écran et les boutons sont ceux du simulateur, dans le navigateur. Sur le Pi, le service
demande les vrais avec LECTEUR_ECRAN=pirate-audio (installation/lecteur.service).
"""
import argparse
import os

from .app import Lecteur
from .pirate_audio import PirateAudio
from .simulateur import Simulateur


def creer_sortie(port, environ=os.environ):
    return PirateAudio() if environ.get("LECTEUR_ECRAN") == "pirate-audio" else Simulateur(port)


def main():
    parser = argparse.ArgumentParser(description="Lecteur de musique")
    parser.add_argument("--port", type=int, default=8090, help="port de la page du simulateur")
    args = parser.parse_args()
    sortie = creer_sortie(args.port)
    lecteur = Lecteur(sortie)
    sortie.lecteur = lecteur
    lecteur.demarrer()
    if isinstance(sortie, Simulateur):
        print(f"Simulateur : http://127.0.0.1:{args.port}", flush=True)
    sortie.servir()


if __name__ == "__main__":
    main()

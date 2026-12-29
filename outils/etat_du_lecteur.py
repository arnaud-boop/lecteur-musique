"""L'état que le vrai lecteur dépose après avoir lu un reglages.json, pour les essais du site.

Le code du lecteur est dans le dossier donné : celui de ce dépôt, ou une ancienne version. Faux GitHub, faux
Soloist et faux moteur audio, sur cette machine : ni son, ni Internet, ni dossier local/.

    python3 outils/etat_du_lecteur.py DOSSIER [--radio] < reglages.json

Affiche une liste d'états en JSON : après la lecture des réglages, puis, avec --radio, pendant l'écoute de la
première radio et après son arrêt.
"""
import json
import sys
import time
from pathlib import Path

RACINE = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(RACINE / "outils"), str(RACINE)]
import essai_3e  # noqa: E402
import essais_communs as communs  # noqa: E402

from lecteur import app, echange  # noqa: E402

assert Path(app.__file__).is_relative_to(RACINE), "ce n'est pas le code du dossier donné"


def main():
    octets, radio = sys.stdin.buffer.read(), "--radio" in sys.argv
    communs.preparer()
    for module in (app, echange):
        module.print = lambda *a, **k: None
    # Durées raccourcies, comme dans essai_3e.py
    echange.PAS, echange.LECTURE, echange.DEPOT, echange.EXAMEN, echange.DEMARRAGE = 0.05, 0.3, 0.5, 0.2, 0.3
    if radio:
        import essai_radio
        app.creer_joueur = essai_radio.JoueurRadio
    g, faux, etats = communs.Groupe("etat"), essai_3e.FauxGitHub(fichiers={"reglages.json": octets}), []

    def depose(condition):
        """Le premier état déposé qui remplit la condition."""
        fin = time.monotonic() + 8
        while time.monotonic() < fin:
            texte = faux.branches.get("etat", {}).get("etat-simulateur.json")
            etat = json.loads(texte) if texte else None
            if etat and condition(etat):
                etats.append(etat)
                return
            time.sleep(0.05)
        raise SystemExit("le lecteur n'a pas déposé l'état attendu")
    try:
        L = essai_3e.lecteur(g, faux)
        depose(lambda e: e["reglages"]["version"] == faux.sha(octets) and L.playlists_attente is None)
        if radio:
            essai_radio.ouvrir_radio(g, next(i for i, p in enumerate(L.playlists) if p["source"] == "radio"))
            depose(lambda e: e["lecture"] and e["lecture"]["etat"] == "lecture")
            g.appui("X")
            depose(lambda e: e["lecture"] and e["lecture"]["etat"] == "pause")
    finally:
        g.fermer()
    print(json.dumps(etats, ensure_ascii=False))


if __name__ == "__main__":
    main()

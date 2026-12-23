"""Étape 3g : essais automatiques du volume, des boutons et des avis.

Le lecteur tourne ici sans simulateur et sans son (voir essais_communs.py) : faux Soloist,
faux lecteur de fichiers, playlists inventées, dossier local/ temporaire. Rien n'est lu ni
écrit dans le vrai dossier local/, et rien ne passe par Internet. Les groupes d'essais
indépendants tournent en même temps, chacun avec son lecteur. Les attentes mesurées
(appuis longs, défilement) gardent leur vraie durée.

Usage : python3 outils/essai_3g.py   (Python avec Pillow, environ 40 s)
Options : --images DOSSIER garde quelques images de l'écran ; --bavard affiche les
messages du lecteur.
"""
import argparse
import sys
import time
from pathlib import Path

import essais_communs as c
from essais_communs import DOSSIERS, FICHIERS, TITRES_SPOTIFY, attendre

FICHIERS_1 = [f"local:{DOSSIERS[0]}/{f}" for f in FICHIERS]


def ouvrir_et_jouer(g):
    """Lecteur neuf, playlist de fichiers ouverte, premier titre en lecture (volume 30)."""
    g.creer_musique()
    g.lecteur()
    g.ouvrir_playlist(1)
    g.appui("X", apres=0.5)


def essai_depart_et_listes(g):
    g.creer_musique()
    L = g.lecteur()
    g.verifier("Départ : écran des playlists, 4 playlists, volume de départ 30",
               L.ecran == "playlists" and len(L.playlists) == 4 and L.volume == 30)
    g.appui("B", duree=1.7)
    g.verifier("B maintenu 1.7 s fait défiler jusqu'à la dernière playlist", L.sel_playlist == 3,
               f"sel_playlist={L.sel_playlist}")
    for _ in range(3):
        g.appui("A")
    g.ouvrir_playlist(1)
    g.verifier("La playlist de fichiers s'ouvre sur le premier titre", L.ecran == "titres" and L.sel_titre == 0)
    g.appui("A")
    g.verifier("A sur le premier titre va au dernier", L.sel_titre == 2)
    g.appui("B")
    g.verifier("B sur le dernier titre revient au premier", L.sel_titre == 0)
    avant = len(g.journal())
    g.appui("B", duree=0.8)
    g.verifier("B tenu 0.8 s : un seul pas, aucun avis", L.sel_titre == 1 and len(g.journal()) == avant)


def essai_volume_et_lecture(g):
    ouvrir_et_jouer(g)
    L = g.L
    g.verifier("X joue le premier titre, écran Lecture", L.ecran == "lecture" and g.index_local() == 0 and g.joue_local())
    g.appui("A")
    g.verifier("A : 30 -> 40, gardé dans volume.json, appliqué aux fichiers, barre affichée",
               L.volume == 40 and g.volume_fichier() == 40 and abs(L.joueur.niveau - 0.4) < 1e-9
               and L.superposition and L.superposition[0] == "volume")
    for _ in range(6):
        g.appui("B", apres=0.15)
    g.verifier("B jusqu'en bas : le volume s'arrête à 0", L.volume == 0 and L.joueur.niveau == 0)
    for _ in range(12):
        g.appui("A", apres=0.15)
    g.verifier("A jusqu'en haut : le volume s'arrête à 100", L.volume == 100)
    for _ in range(5):
        g.appui("B", apres=0.15)
    L.cfg["volume_max"] = 60
    for _ in range(3):
        g.appui("A", apres=0.15)
    g.verifier("Volume maximum à 60 : A s'arrête à 60", L.volume == 60)
    L.cfg["volume_max"] = 100
    g.dans_la_boucle(lambda: setattr(L, "volume", 35))
    g.appui("A")
    v_haut = L.volume
    g.dans_la_boucle(lambda: setattr(L, "volume", 35))
    g.appui("B")
    g.verifier("Depuis 35 : A donne 40, B donne 30 (calé sur les pas)", v_haut == 40 and L.volume == 30,
               f"A={v_haut}, B={L.volume}")
    g.appui("B", duree=1.3)
    g.verifier("B maintenu 1 s : titre suivant, volume inchangé",
               g.index_local() == 1 and L.ecran == "lecture" and L.volume == 30)
    g.appui("A", duree=1.3)
    g.verifier("A maintenu 1 s : titre précédent", g.index_local() == 0 and L.volume == 30)
    g.appui("X")
    en_pause = not g.joue_local()
    g.appui("X")
    g.verifier("X : pause, puis lecture", en_pause and g.joue_local())


def essai_ecran_eteint(g):
    ouvrir_et_jouer(g)
    L = g.L
    g.eteindre()
    g.appui("A")
    g.verifier("Lecture éteint, A court : l'écran se rallume et le volume passe à 40",
               L.allume and L.volume == 40 and g.volume_fichier() == 40)
    g.eteindre()
    g.appui("B")
    g.verifier("Lecture éteint, B court : l'écran se rallume et le volume passe à 30", L.allume and L.volume == 30)
    g.eteindre()
    g.appui("X")
    g.verifier("Lecture éteint, X : l'écran se rallume seulement (la musique continue)",
               L.allume and g.joue_local() and L.ecran == "lecture")
    g.eteindre()
    g.appui("Y")
    g.verifier("Lecture éteint, Y : l'écran se rallume seulement", L.allume and L.ecran == "lecture")
    for nom in ("B", "A"):
        g.eteindre()
        g.appui(nom, duree=1.4)
        g.verifier(f"Lecture éteint, {nom} maintenu 1.4 s : l'écran se rallume seulement",
                   L.allume and g.index_local() == 0 and L.volume == 30,
                   f"titre={g.index_local()}, volume={L.volume}")
    g.appui("Y")
    g.eteindre()
    g.appui("B")
    g.verifier("Liste éteinte, B : l'écran se rallume seulement", L.allume and L.ecran == "titres" and L.sel_titre == 0)
    g.appui("Y")
    sel = L.sel_playlist
    g.eteindre()
    g.appui("A")
    g.verifier("Playlists éteint, A : l'écran se rallume seulement", L.allume and L.sel_playlist == sel)
    g.appui("Y")                       # retour à l'écran Lecture
    g.appui("Y", duree=3.3)
    veille = L.ecran == "veille" and not L.allume
    g.appui("A")
    reste = L.ecran == "veille" and not L.allume
    g.appui("Y", duree=2.3)
    g.verifier("Veille inchangée : Y 3 s éteint, A ne fait rien, Y 2 s rallume sur Lecture, en pause",
               veille and reste and L.ecran == "lecture" and L.allume and not g.joue_local())


def essai_avis(g):
    ouvrir_et_jouer(g)
    L = g.L
    fichiers = FICHIERS_1
    g.appui("Y")
    g.verifier("Liste ouverte sur le titre qui joue", L.ecran == "titres" and L.sel_titre == 0 and g.joue_local())
    avant = len(g.journal())
    g.appui("A", duree=1.3)
    g.verifier("Titre qui joue, j'aime : avis noté, la musique continue",
               g.avis_ajoute(avant, "aime", fichiers[0]) and L.avis.get(fichiers[0]) == "aime"
               and g.index_local() == 0 and g.joue_local())
    avant = len(g.journal())
    g.appui("A", duree=1.4, image="coeur-retire")
    g.verifier("Même geste une 2e fois : avis retiré, symbole gris, badge effacé, pas de saut",
               g.avis_ajoute(avant, "retire", fichiers[0]) and fichiers[0] not in L.avis
               and L.superposition and L.superposition[0] == "coeur_retire" and g.index_local() == 0)
    time.sleep(1.6)
    avant = len(g.journal())
    g.appui("A", duree=1.3)
    g.verifier("Même geste une 3e fois : l'avis revient", g.avis_ajoute(avant, "aime", fichiers[0])
               and L.avis.get(fichiers[0]) == "aime")
    avant = len(g.journal())
    g.appui("B", duree=1.3, apres=0.1)
    triste = L.superposition and L.superposition[0] == "triste"
    saute = attendre(lambda: g.index_local() == 1, 2.5)
    time.sleep(0.3)
    g.garder_image("liste-apres-saut")
    g.verifier("Titre qui joue, je n'aime pas : remplace le cœur, titre suivant, la sélection le suit (point 3)",
               g.avis_ajoute(avant, "naime_pas", fichiers[0]) and triste and saute and L.sel_titre == 1,
               f"titre={g.index_local()}, sel_titre={L.sel_titre}")
    g.appui("A")
    g.appui("X", apres=0.5)
    g.appui("Y")
    avant = len(g.journal())
    g.appui("B", duree=1.4, image="triste-retire")
    time.sleep(1.8)
    g.verifier("Retirer « je n'aime pas » sur le titre qui joue : avis retiré, pas de saut",
               g.avis_ajoute(avant, "retire", fichiers[0]) and fichiers[0] not in L.avis
               and g.index_local() == 0 and g.joue_local() and L.sel_titre == 0)
    avant = len(g.journal())
    g.appui("B", duree=1.1, apres=0.05)
    g.appui("A", apres=0.05)           # elle bouge la sélection avant le saut
    attendre(lambda: g.index_local() == 1, 2.5)
    time.sleep(0.4)
    g.verifier("Sélection bougée avant le saut : elle n'est pas déplacée (point 3)",
               g.avis_ajoute(avant, "naime_pas", fichiers[0]) and g.index_local() == 1 and L.sel_titre == 2,
               f"titre={g.index_local()}, sel_titre={L.sel_titre}")
    for nom, avis in (("A", "aime"), ("B", "naime_pas")):
        avant = len(g.journal())
        g.appui(nom, duree=2.5)
        g.verifier(f"Autre titre, {nom} tenu 2.5 s : un seul avis, sélection immobile, pas de saut",
                   g.avis_ajoute(avant, avis, fichiers[2]) and L.sel_titre == 2 and g.index_local() == 1
                   and g.joue_local())
    g.appui("A")
    g.appui("X", apres=0.5)
    g.appui("X")
    g.appui("Y")
    g.verifier("En pause, liste ouverte sur le titre", not g.joue_local() and L.sel_titre == 1 and L.ecran == "titres")
    for nom, avis in (("B", "naime_pas"), ("A", "aime"), ("A", "retire")):
        avant = len(g.journal())
        g.appui(nom, duree=1.3)
        time.sleep(1.4)
        g.verifier(f"En pause, {nom} maintenu : « {avis} », pas de saut, toujours en pause",
                   g.avis_ajoute(avant, avis, fichiers[1]) and g.index_local() == 1 and not g.joue_local())

    # Redémarrage : un nouveau lecteur relit le journal et le volume du même dossier local/
    avis_avant, volume_avant = dict(L.avis), L.volume
    L.arreter()
    L = g.lecteur()
    g.verifier("Après redémarrage : mêmes avis, avis retirés toujours absents, même volume",
               L.avis == avis_avant and fichiers[1] not in L.avis
               and L.avis.get(fichiers[0]) == "naime_pas" and L.volume == volume_avant == 30,
               f"avis={len(L.avis)}, volume={L.volume}")


def essai_spotify(g):
    g.creer_musique()
    L = g.lecteur()
    g.ouvrir_playlist(0)
    g.appui("B")
    g.appui("X")
    attendre(lambda: g.titre_spotify() == TITRES_SPOTIFY[1] and L.etat.get("status") == "playing")
    g.verifier("X sur le titre 2 : Spotify joue ce titre, écran Lecture",
               L.ecran == "lecture" and L.source == "spotify" and g.titre_spotify() == TITRES_SPOTIFY[1])
    g.appui("A")
    attendre(lambda: L.soloist.volume == 40)
    g.verifier("A : le volume de Soloist passe à 40", ("set_volume", {"volume": 40}) in L.soloist.commandes
               and L.soloist.volume == 40)
    g.appui("B")
    attendre(lambda: L.soloist.volume == 30)
    L.soloist.volume_change_ailleurs(80)
    attendre(lambda: L.soloist.volume == 30 and L.etat.get("volume") == 30)
    g.verifier("Un autre appareil met 80 : le lecteur remet 30", L.soloist.volume == 30 and L.volume == 30)
    g.appui("B", duree=1.3)
    attendre(lambda: g.titre_spotify() == TITRES_SPOTIFY[2])
    suivant = g.titre_spotify() == TITRES_SPOTIFY[2]
    g.appui("A", duree=1.3)
    attendre(lambda: g.titre_spotify() == TITRES_SPOTIFY[1])
    g.verifier("B maintenu : titre suivant ; A maintenu : titre précédent",
               suivant and g.titre_spotify() == TITRES_SPOTIFY[1] and L.volume == 30)
    g.eteindre()
    g.appui("A")
    attendre(lambda: L.soloist.volume == 40)
    g.verifier("Lecture éteint, A court : écran rallumé, Soloist à 40", L.allume and L.soloist.volume == 40)
    g.appui("B")
    attendre(lambda: L.soloist.volume == 30)
    g.appui("Y")
    avant = len(g.journal())
    g.appui("B", duree=1.3, apres=0.1)
    attendre(lambda: g.titre_spotify() == TITRES_SPOTIFY[2], 3)
    attendre(lambda: L.sel_titre == 2, 1)
    g.verifier("Je n'aime pas sur le titre qui joue : titre suivant, la sélection le suit (point 3)",
               g.avis_ajoute(avant, "naime_pas", TITRES_SPOTIFY[1]) and g.titre_spotify() == TITRES_SPOTIFY[2]
               and L.sel_titre == 2, f"sel_titre={L.sel_titre}")
    time.sleep(0.5)
    for avis in ("aime", "retire"):
        avant = len(g.journal())
        g.appui("A", duree=1.3)
        time.sleep(1.4)
        g.verifier(f"Titre qui joue, A maintenu : « {avis} », pas de saut",
                   g.avis_ajoute(avant, avis, TITRES_SPOTIFY[2]) and g.titre_spotify() == TITRES_SPOTIFY[2])
    avis_avant = dict(L.avis)
    L.arreter()
    L = g.lecteur()
    g.verifier("Spotify, après redémarrage : l'avis retiré reste retiré, l'autre avis reste",
               L.avis == avis_avant and TITRES_SPOTIFY[2] not in L.avis
               and L.avis.get(TITRES_SPOTIFY[1]) == "naime_pas")


def essai_panne_audio(g):
    ouvrir_et_jouer(g)
    L = g.L
    g.dans_la_boucle(lambda: L.joueur.aller(200.0))
    time.sleep(0.7)
    L.joueur.panne()
    repris = attendre(lambda: not L.joueur.en_panne and L.joueur.joue, 4)
    position = L.joueur.etat()["position"] if repris else None
    g.verifier("Lecteur audio arrêté tout seul : il est relancé au même endroit",
               repris and g.joue_local() and g.index_local() == 0 and 199 <= position <= 204, f"position {position}")
    L.joueur.panne(definitive=True)
    g.verifier("S'il ne repart pas : l'écran passe en pause, sans rester bloqué",
               attendre(lambda: not g.joue_local(), 6) and g.index_local() == 0)


GROUPES = [essai_panne_audio, essai_depart_et_listes, essai_volume_et_lecture, essai_ecran_eteint, essai_avis, essai_spotify]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--images", help="dossier où garder quelques images de l'écran")
    parser.add_argument("--bavard", action="store_true", help="afficher les messages du lecteur")
    args = parser.parse_args()
    if args.images:
        Path(args.images).mkdir(parents=True, exist_ok=True)
    c.preparer(args.bavard)
    sys.exit(c.lancer(GROUPES, images=args.images))


if __name__ == "__main__":
    main()

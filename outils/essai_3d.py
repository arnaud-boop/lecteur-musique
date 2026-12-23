"""Étape 3d : essais automatiques des signaux d'écoute et des suggestions pour les parents.

La lecture est accélérée (5 s de musique par seconde) et la date est simulée. Les longues
histoires commencent ici à 60 s au lieu de 6 min, pour les deux règles qui en dépendent
(reprise et morceaux qui s'additionnent). Faux Soloist, faux lecteur de fichiers, titres
inventés et dossier local/ temporaire (voir essais_communs.py). Les groupes tournent en
même temps.

Usage : python3 outils/essai_3d.py   (Python avec Pillow, environ 45 s)
Option : --bavard affiche les messages du lecteur.
"""
import argparse
import json
import sys
import time

import essais_communs as communs
from essais_communs import SPOTIFY, TITRES_SPOTIFY, FauxJoueur, FauxSoloist, attendre
from lecteur import app, signaux
from lecteur.signaux import RAISON_NAIME_PAS, RAISON_PASSE, calculer_suggestions

VITESSE = 5.0       # secondes de musique par seconde réelle
JOUR = 86400


def ecouter(secondes_de_musique):
    time.sleep(secondes_de_musique / VITESSE)


def musique(g, dossiers):
    """dossiers : nom -> [(fichier, durée en secondes)]. Fichiers vides, durées pour le faux lecteur."""
    for dossier, fichiers in dossiers.items():
        (g.musique / dossier).mkdir(parents=True, exist_ok=True)
        for fichier, duree in fichiers:
            chemin = g.musique / dossier / fichier
            chemin.touch()
            FauxJoueur.DUREES[str(chemin)] = duree


def lecteur(g, **plus):
    """Lecteur dont les signaux suivent la date simulée du groupe."""
    return g.lecteur(g.cfg(**plus), avant_demarrage=lambda L: setattr(L.signaux, "horloge", g.horloge))


def uri(dossier, fichier):
    return f"local:{dossier}/{fichier}"


def signaux_de(g, titre=None, signal=None):
    return [ev for ev in g.L.signaux.evenements
            if (titre is None or ev["titre"] == titre) and (signal is None or ev["signal"] == signal)]


def lignes_fichier(g):
    try:
        return (g.local / "signaux.jsonl").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []


def suggestions(g):
    return {s["nom"]: s["raison"] for s in g.L.resume()["suggestions"]}


def jouer(g, idx_playlist, idx_titre):
    """Ouvre la playlist, choisit le titre et appuie sur X (« choix »)."""
    g.ouvrir_playlist(idx_playlist)
    g.choisir_titre(idx_titre)
    g.appui("X", apres=0.1)


# Fichiers

def essai_titre_passe(g):
    musique(g, {"Chansons": [("01 - Chanson un.m4a", 60), ("02 - Chanson deux.m4a", 60),
                             ("03 - Chanson trois.m4a", 60)]})
    L = lecteur(g)
    t1, t2, t3 = (uri("Chansons", f) for f in ("01 - Chanson un.m4a", "02 - Chanson deux.m4a",
                                               "03 - Chanson trois.m4a"))
    jouer(g, 1, 0)
    ecouter(8)
    g.appui("B", duree=1.1, apres=0)               # titre suivant, environ 15 s après le début
    g.appui("X", apres=0.1)                         # pause tout de suite sur le titre 2
    passe = signaux_de(g, t1, "passe")
    g.verifier("Titre passé avec B maintenu entre 3 et 30 s : un signal, avec le temps entendu",
               len(passe) == 1 and 3 <= passe[0]["entendu_s"] <= 30, str(passe[0].get("entendu_s") if passe else None))
    g.appui("Y")
    g.choisir_titre(2)
    g.appui("X", apres=0.1)                         # elle choisit le titre 3
    g.verifier("Moins de 3 s entendues (pause comprise) : rien n'est compté", not signaux_de(g, t2))
    ecouter(40)
    g.appui("Y")
    g.choisir_titre(0)
    g.appui("X", apres=0.3)                         # elle quitte le titre 3 après plus de 30 s
    g.verifier("Plus de 30 s entendues : pas un titre passé, ni une écoute complète (pas 90 %)",
               not signaux_de(g, t3))
    g.verifier("Une ligne par signal dans signaux.jsonl (journal.jsonl ne change pas)",
               len(lignes_fichier(g)) == len(L.signaux.evenements) == 1 and not g.journal())
    titre = L._titre_pour_signaux()
    (g.local / "mesure").mkdir()
    mesure = signaux.Signaux(g.local / "mesure")   # à part, pour ne pas toucher l'écoute du lecteur
    debut = time.perf_counter()
    for k in range(200):
        titre = dict(titre, position=titre["position"] + 0.1)
        mesure.suivre(titre, time.monotonic())
    duree = (time.perf_counter() - debut) / 200 * 1000
    g.verifier("Suivi des signaux : moins de 1 ms par passage (rien ne ralentit)", duree < 1.0, f"{duree:.3f} ms")


def essai_fin_normale_et_boucle(g):
    # Le deuxième titre est très court : le suivi ne le voit jamais à plus de 90 % avant sa fin.
    musique(g, {"Courtes": [("01 - Courte un.m4a", 15), ("02 - Courte deux.m4a", 4)]})
    L = lecteur(g)
    t1, t2 = uri("Courtes", "01 - Courte un.m4a"), uri("Courtes", "02 - Courte deux.m4a")
    jouer(g, 1, 0)
    attendre(lambda: g.index_local() == 1, 6)
    attendre(lambda: g.index_local() == 0, 6)       # fin du titre 2 : la playlist recommence
    time.sleep(0.5)
    g.verifier("Fin normale des titres : écoute complète, pas de titre passé",
               len(signaux_de(g, t1, "complete")) == 1 and len(signaux_de(g, t2, "complete")) == 1
               and not signaux_de(g, signal="passe"))
    g.verifier("La playlist qui tourne en boucle ne compte pas comme réécoute", not signaux_de(g, signal="reecoute"))


def essai_reecoute(g):
    musique(g, {"Une seule": [("01 - Refrain.m4a", 20)]})
    L = lecteur(g)
    t = uri("Une seule", "01 - Refrain.m4a")
    jouer(g, 1, 0)
    attendre(lambda: signaux_de(g, t, "complete"), 6)
    ecouter(4)                                      # la playlist d'un seul titre recommence seule
    boucle = not signaux_de(g, signal="reecoute")
    g.appui("A", duree=1.3)                         # A maintenu après 3 s : retour au début
    g.verifier("Écoute complète, puis boucle sans réécoute",
               len(signaux_de(g, t, "complete")) >= 1 and boucle)
    g.verifier("A maintenu sur un titre écouté en entier aujourd'hui : réécoute, pas de titre passé",
               len(signaux_de(g, t, "reecoute")) == 1 and not signaux_de(g, signal="passe"))
    g.appui("Y")
    g.appui("X", apres=0.3)                         # X sur ce même titre dans la liste
    g.verifier("X sur ce titre dans la liste : nouvelle réécoute", len(signaux_de(g, t, "reecoute")) == 2)
    g.horloge.t += JOUR
    g.appui("Y")
    g.appui("X", apres=0.3)
    g.verifier("Le lendemain, relancer ce titre n'est pas une réécoute (pas écouté en entier ce jour-là)",
               len(signaux_de(g, t, "reecoute")) == 2)


def essai_pas_passe(g):
    musique(g, {"Chansons": [("01 - Chanson un.m4a", 60), ("02 - Chanson deux.m4a", 60),
                             ("03 - Chanson trois.m4a", 60)]})
    L = lecteur(g)
    t1, t2 = uri("Chansons", "01 - Chanson un.m4a"), uri("Chansons", "02 - Chanson deux.m4a")
    jouer(g, 1, 0)
    ecouter(10)
    g.appui("Y")                                    # liste, sur le titre qui joue
    g.appui("B", duree=1.3)                         # je n'aime pas : le lecteur passe au suivant
    attendre(lambda: g.index_local() == 1, 3)
    g.verifier("Saut après « je n'aime pas » : pas un titre passé",
               g.index_local() == 1 and not signaux_de(g, t1, "passe"))
    ecouter(10)
    g.dans_la_boucle(L._mettre_en_veille)
    g.verifier("Mise en veille : pas un titre passé", not signaux_de(g, t2, "passe"))
    g.dans_la_boucle(L._reveiller)
    g.appui("X", apres=0.1)                         # la musique reprend
    ecouter(10)
    g.appui("A", duree=1.3)                         # A maintenu : retour au début du même titre
    time.sleep(0.4)
    g.verifier("A maintenu, retour au début du même titre : pas un titre passé",
               g.index_local() == 1 and not signaux_de(g, t2, "passe"))


def essai_veille_comme_pause(g):
    musique(g, {"Chansons": [("01 - Chanson un.m4a", 180), ("02 - Chanson deux.m4a", 180),
                             ("03 - Chanson trois.m4a", 180)]})
    # Veille automatique 3 s après la pause (au lieu de 30 min). Des chansons de 3 min : pas
    # des longues histoires dans ce groupe (seuil remis à 6 min).
    L = g.lecteur(g.cfg(veille_sans_musique=3 / 60), avant_demarrage=lambda L: (
        setattr(L.signaux, "horloge", g.horloge), setattr(L.signaux, "long", 360.0)))
    t1, t2 = uri("Chansons", "01 - Chanson un.m4a"), uri("Chansons", "02 - Chanson deux.m4a")
    jouer(g, 1, 0)
    ecouter(120)                                    # 2 min
    if not L.allume:
        g.appui("X")                                # l'écran s'est éteint : ce X le rallume seulement
    g.appui("X", apres=0)                           # pause
    veille_1 = attendre(lambda: L.ecran == "veille", 5)
    g.appui("Y", duree=2.3)                         # réveil : même titre, en pause
    g.appui("X", apres=0)                           # la musique reprend
    ecouter(5)
    g.appui("B", duree=1.1)                         # elle change de titre
    g.verifier("2 min, pause, veille automatique, réveil, 5 s, changement : pas un titre passé",
               veille_1 and g.index_local() == 1 and not signaux_de(g, t1, "passe"))
    ecouter(12)
    g.appui("X", apres=0)                           # pause vers 13 s
    veille_2 = attendre(lambda: L.ecran == "veille", 5)
    g.appui("Y", duree=2.3)
    g.appui("X", apres=0)
    ecouter(3)
    g.appui("B", duree=1.1)                         # changement vers 21 s d'écoute en tout
    passe = signaux_de(g, t2, "passe")
    g.verifier("Environ 13 s, veille, réveil, 8 s, changement : passé, le temps avant la veille compte",
               veille_2 and len(passe) == 1 and 15 <= passe[0]["entendu_s"] <= 30,
               str(passe[0]["entendu_s"]) if passe else "aucun")


def essai_longue_histoire(g):
    musique(g, {"Histoires": [("01 - Grande histoire.m4a", 100), ("02 - Petite chanson.m4a", 20)]})
    L = lecteur(g)
    h = uri("Histoires", "01 - Grande histoire.m4a")
    avancement = g.local / "avancement.json"
    jouer(g, 1, 0)
    ecouter(35)
    ecrit_pendant = avancement.exists()
    g.dans_la_boucle(L._mettre_en_veille)
    apres_veille = json.loads(avancement.read_text()).get(h) if avancement.exists() else None
    g.verifier("Pendant l'écoute, rien n'est écrit chaque seconde ; à la veille, l'avancement est gardé",
               not ecrit_pendant and apres_veille and 30 <= signaux.longueur(apres_veille) <= 42, str(apres_veille))
    L.arreter()
    L = lecteur(g)                                  # redémarrage
    g.verifier("Après un redémarrage, l'avancement de l'histoire est relu",
               30 <= signaux.longueur(L.signaux.avancement.get(h, [])) <= 42)
    jouer(g, 1, 0)                                  # reprise 5 s avant l'arrêt
    ecouter(8)
    g.appui("B", duree=1.3)                         # elle passe à la chanson après 10 s environ
    parties = L.signaux.avancement.get(h, [])
    position = (json.loads((g.local / "positions.json").read_text()) or {}).get(h, 0)
    g.verifier("Histoire reprise au milieu puis quittée après 10 s : pas un titre passé (déjà plus de 30 s)",
               not signaux_de(g, h, "passe"))
    g.verifier("Le recul de 5 s à la reprise ne compte pas deux fois (morceaux réunis)",
               len(parties) == 1 and parties[0][0] == 0 and abs(signaux.longueur(parties) - parties[0][1]) < 0.01
               and 38 <= parties[0][1] <= 55 and abs(parties[0][1] - position) < 1.5, f"{parties} ; position {position}")
    g.appui("Y")
    g.choisir_titre(0)
    g.appui("X", apres=0.1)                         # elle reprend l'histoire jusqu'à la fin
    # Le signal est écrit juste avant que l'avancement soit effacé : on attend les deux.
    fini = attendre(lambda: signaux_de(g, h, "complete") and h not in L.signaux.avancement, 15)
    g.verifier("Écoutée en plusieurs fois jusqu'au bout : écoute complète, avancement effacé", fini)


def essai_moitie_deux_fois(g):
    musique(g, {"Histoires": [("01 - Grande histoire.m4a", 100)]})
    L = lecteur(g)
    h = uri("Histoires", "01 - Grande histoire.m4a")
    jouer(g, 1, 0)
    ecouter(45)
    g.appui("A", duree=1.3, apres=0)                # retour au début, vers 50 s
    ecouter(45)                                     # comptée deux fois, la moitié ferait plus de 90 %
    g.dans_la_boucle(L._mettre_en_veille)
    parties = L.signaux.avancement.get(h, [])
    g.verifier("Deux fois la première moitié : la même partie compte une fois, pas d'écoute complète",
               not signaux_de(g, h, "complete") and 42 <= signaux.longueur(parties) <= 56, str(parties))


def essai_suggestions(g):
    musique(g, {"Chansons": [("01 - Chanson un.m4a", 60), ("02 - Chanson deux.m4a", 60)]})
    L = lecteur(g)
    jouer(g, 1, 0)
    for _ in range(3):                              # jour 1 : un, deux, un passés
        g.appui("B", duree=1.3, apres=0.2)
    jour_1 = g.L.signaux._jour()
    g.horloge.t += JOUR
    for _ in range(2):                              # jour 2 : deux, un passés
        g.appui("B", duree=1.3, apres=0.2)
    jours = {ev["jour"] for ev in signaux_de(g, signal="passe")}
    g.verifier("Les signaux portent la date (simulée) du jour", len(jours) == 2 and jour_1 in jours)
    g.verifier("Passé 3 fois sur 2 jours : suggéré ; passé 2 fois : pas suggéré (aussi dans /etat)",
               suggestions(g) == {"Chanson un": RAISON_PASSE}, str(suggestions(g)))
    g.appui("X")                                    # pause
    g.appui("Y")
    g.choisir_titre(0)
    g.appui("A", duree=1.3)                         # cœur sur « Chanson un »
    coeur = suggestions(g)
    g.appui("A", duree=1.3)                         # cœur retiré
    retire = suggestions(g)
    g.verifier("Un titre avec un cœur n'est jamais suggéré ; cœur retiré : il revient",
               coeur == {} and retire == {"Chanson un": RAISON_PASSE}, f"{coeur} / {retire}")
    g.choisir_titre(1)
    g.appui("B", duree=1.3)                         # je n'aime pas sur « Chanson deux » (en pause)
    naime_pas = suggestions(g)
    g.appui("B", duree=1.3)                         # avis retiré
    g.verifier("« Je n'aime pas » : suggéré ; avis retiré : ne compte plus",
               naime_pas.get("Chanson deux") == RAISON_NAIME_PAS and "Chanson deux" not in suggestions(g),
               str(naime_pas))


def essai_calcul(g):
    def ev(signal, titre, jour):
        return {"signal": signal, "titre": titre, "jour": jour}
    presents = {t: {"nom": t, "playlist": "P"} for t in "ABCDEF"}
    evenements = ([ev("passe", "A", "j1")] * 3                                   # même jour
                  + [ev("passe", "B", "j1"), ev("passe", "B", "j1"), ev("passe", "B", "j2")]
                  + [ev("passe", "C", "j1"), ev("complete", "C", "j1"), ev("passe", "C", "j2"), ev("passe", "C", "j2")]
                  + [ev("passe", "D", "j1")] * 2 + [ev("complete", "D", "j1")]
                  + [ev("passe", "D", "j2"), ev("passe", "D", "j2"), ev("passe", "D", "j3")]
                  + [ev("passe", "E", "j1"), ev("passe", "E", "j2"), ev("passe", "E", "j3")]
                  + [ev("passe", "Z", "j1"), ev("passe", "Z", "j2"), ev("passe", "Z", "j3")])
    resultat = {s["titre"]: s["raison"] for s in calculer_suggestions(evenements, {"E": "aime", "F": "naime_pas"},
                                                                       presents)}
    g.verifier("Règle 4 : 3 fois le même jour, non ; sur 2 jours, oui ; écoute complète entre-temps, non",
               "A" not in resultat and resultat.get("B") == RAISON_PASSE and "C" not in resultat
               and resultat.get("D") == RAISON_PASSE, str(resultat))
    g.verifier("Règle 4 : cœur jamais suggéré, « je n'aime pas » suggéré, titre absent (épisode effacé) jamais",
               "E" not in resultat and resultat.get("F") == RAISON_NAIME_PAS and "Z" not in resultat)
    (g.local / "signaux.jsonl").write_text(
        json.dumps(ev("passe", "A", "j1")) + "\n" + '{"signal": "passe", "titre": "B", "jo' + "\n"
        + "pas du JSON\n" + json.dumps(ev("complete", "A", "j1")) + "\n", encoding="utf-8")
    lu = signaux.Signaux(g.local).evenements
    g.verifier("Une ligne abîmée n'empêche pas de lire les autres", [e["signal"] for e in lu] == ["passe", "complete"])


# Spotify

def essai_spotify(g):
    g.creer_musique(["Fichiers"], ["01 - Fichier.m4a"])
    L = lecteur(g)
    jouer(g, 0, 1)                                  # titre 2
    attendre(lambda: g.titre_spotify() == TITRES_SPOTIFY[1] and L.etat.get("status") == "playing")
    ecouter(8)
    g.appui("B", duree=1.3)
    attendre(lambda: g.titre_spotify() == TITRES_SPOTIFY[2])
    passe = signaux_de(g, TITRES_SPOTIFY[1], "passe")
    g.verifier("Spotify, B maintenu entre 3 et 30 s : titre passé",
               len(passe) == 1 and 3 <= passe[0]["entendu_s"] <= 30, str(passe))
    ecouter(37)                                     # le titre 3 (40 s) presque jusqu'au bout
    L.soloist.fin_du_titre()
    attendre(lambda: g.titre_spotify() == TITRES_SPOTIFY[3])
    time.sleep(0.4)
    g.verifier("Spotify, fin normale : écoute complète, pas de titre passé",
               signaux_de(g, TITRES_SPOTIFY[2], "complete") and not signaux_de(g, TITRES_SPOTIFY[2], "passe"))
    ecouter(10)
    g.appui("A", duree=1.3, apres=0)                # après 3 s : Spotify revient au début du titre
    g.appui("X", apres=0.1)                         # pause
    g.verifier("Spotify, A maintenu : retour au début du même titre, pas un titre passé",
               g.titre_spotify() == TITRES_SPOTIFY[3] and not signaux_de(g, TITRES_SPOTIFY[3]))
    g.appui("Y")
    g.choisir_titre(2)
    g.appui("X", apres=0.1)                         # elle relance le titre 3, écouté en entier aujourd'hui
    attendre(lambda: g.titre_spotify() == TITRES_SPOTIFY[2])
    time.sleep(0.4)
    g.verifier("Spotify, X sur un titre écouté en entier aujourd'hui : réécoute",
               len(signaux_de(g, TITRES_SPOTIFY[2], "reecoute")) == 1)
    ecouter(10)
    L.soloist.jouer_ailleurs(SPOTIFY, 0)            # un parent change de titre depuis son téléphone
    attendre(lambda: g.titre_spotify() == TITRES_SPOTIFY[0])
    ecouter(20)                                     # au-delà des 4 s de transition après son choix
    L.soloist.jouer_ailleurs("spotify:playlist:autre", 1)   # autre contenu : retour à sa musique
    attendre(lambda: L._contexte() == SPOTIFY and g.titre_spotify() == TITRES_SPOTIFY[0], 6)
    ecouter(10)
    g.dans_la_boucle(lambda: L.simuler_hors_ligne(True))     # coupure : passage aux fichiers
    attendre(lambda: L.ecran == "playlists", 4)
    time.sleep(0.4)
    g.verifier("Spotify : téléphone, retour à sa musique et passage hors ligne ne sont pas des titres passés",
               not [ev for ev in signaux_de(g, signal="passe") if ev["titre"] != TITRES_SPOTIFY[1]]
               and L.ecran == "playlists", str([(e["signal"], e["titre"]) for e in signaux_de(g)]))


GROUPES = [essai_veille_comme_pause, essai_titre_passe, essai_fin_normale_et_boucle, essai_reecoute, essai_pas_passe,
           essai_longue_histoire, essai_moitie_deux_fois, essai_suggestions, essai_calcul, essai_spotify]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bavard", action="store_true", help="afficher les messages du lecteur")
    args = parser.parse_args()
    communs.preparer(args.bavard)
    FauxJoueur.VITESSE = FauxSoloist.VITESSE = signaux.VITESSE = VITESSE
    FauxSoloist.DUREE_MS = 40000
    signaux.LONG = app.REPRISE_MIN = 60.0          # longues histoires à partir de 60 s pour l'essai
    app.SUIVI_LOCAL = app.SUIVI_SIGNAUX = 0.2
    sys.exit(communs.lancer(GROUPES))


if __name__ == "__main__":
    main()

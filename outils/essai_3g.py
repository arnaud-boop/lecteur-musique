"""Étape 3g : essais automatiques du volume, des boutons et des avis.

Le lecteur tourne ici sans simulateur et sans son, avec :
- un faux Soloist, sans réseau, qui note les commandes et répond comme le vrai ;
- un faux lecteur de fichiers, sans son ;
- une playlist Spotify et des playlists de fichiers inventées ;
- un dossier local/ temporaire (journal, volume, positions), effacé à la fin.
Rien n'est lu ni écrit dans le vrai dossier local/, et rien ne passe par Internet.

Usage : python3 outils/essai_3g.py   (Python avec Pillow, environ 2 min)
Option : --images DOSSIER garde quelques images de l'écran.
"""
import argparse
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lecteur import app, config  # noqa: E402

SPOTIFY = "spotify:playlist:essai"
TITRES_SPOTIFY = [f"spotify:track:essai{k}" for k in range(1, 5)]
DOSSIERS = ["Fichiers 1", "Fichiers 2", "Fichiers 3"]
FICHIERS = ["01 - Premier.m4a", "02 - Deuxième.m4a", "03 - Troisième.m4a"]

resultats = []
erreurs = []
L = None            # le lecteur en cours d'essai
images = None       # dossier des images, si demandé


# Faux Soloist, faux lecteur de fichiers, fausse sortie

class FauxSoloist:
    """Remplace lecteur.soloist.Soloist : pas de réseau, mêmes messages que le vrai."""

    def __init__(self, adresse, sur_evenement):
        self.sur_evenement = sur_evenement
        self.commandes = []
        self.connecte = True
        self.volume = 30
        self.status = "paused"
        self.contexte = None
        self.index = 0
        threading.Timer(0.05, self._connexion).start()

    def _item(self):
        return {"uri": TITRES_SPOTIFY[self.index],
                "decorations": {"identity": {"name": f"Titre {self.index + 1}"},
                                "playback": {"duration_ms": 200000}}}

    def _etat(self):
        ev = {"type": "playback_state", "status": self.status, "volume": self.volume,
              "is_active": True, "options": {"shuffle": False, "repeat": "context"},
              "position": {"position_ms": 0}}
        if self.contexte:
            ev["context"] = {"uri": self.contexte}
            ev["item"] = self._item()
        return ev

    def _connexion(self):
        self.sur_evenement({"type": "_connecte"})
        self.sur_evenement({"type": "auth_state", "logged_in": True})
        self.sur_evenement(self._etat())

    def commande(self, nom, **champs):
        self.commandes.append((nom, champs))
        threading.Timer(0.05, self._repondre, (nom, champs)).start()
        return True

    def _repondre(self, nom, champs):
        if nom == "set_volume":
            self.volume = champs["volume"]
            self.sur_evenement({"type": "volume_changed", "volume": self.volume})
        elif nom in ("pause", "play"):
            self.status = "paused" if nom == "pause" else "playing"
            self.sur_evenement({"type": "playback_changed", "status": self.status})
        elif nom in ("skip_next", "skip_prev"):
            self.index = (self.index + (1 if nom == "skip_next" else -1)) % len(TITRES_SPOTIFY)
            self.sur_evenement({"type": "track_changed", "item": self._item()})
        elif nom == "activate":
            self.sur_evenement({"type": "device_changed", "is_active": True})

    def demarrer(self, contexte, titre_uri):
        """Appelé par la fausse API Web : la playlist démarre au titre demandé."""
        self.contexte = contexte
        self.index = TITRES_SPOTIFY.index(titre_uri) if titre_uri in TITRES_SPOTIFY else 0
        self.status = "playing"
        self.sur_evenement(self._etat())

    def volume_change_ailleurs(self, volume):
        """Le téléphone d'un parent change le volume de Soloist."""
        self.volume = volume
        self.sur_evenement({"type": "volume_changed", "volume": volume})


class FauxJoueur:
    """Lecteur de fichiers sans son : la position avance avec l'horloge."""
    DUREE = 600.0

    def __init__(self):
        self.chemin, self.position, self.debut, self.joue, self.niveau = None, 0.0, 0.0, False, None

    def _position(self):
        return self.position + (time.monotonic() - self.debut if self.joue else 0.0)

    def ouvrir(self, chemin, position=0.0, volume=1.0):
        self.chemin, self.position, self.joue, self.niveau = chemin, position, False, volume
        return self.DUREE

    def jouer(self):
        if not self.joue:
            self.debut, self.joue = time.monotonic(), True

    def pause(self):
        self.position, self.joue = self._position(), False

    def arreter(self):
        self.pause()

    def aller(self, position):
        self.position, self.debut = position, time.monotonic()

    def volume(self, v):
        self.niveau = v

    def etat(self):
        return {"position": self._position(), "duree": self.DUREE, "joue": self.joue}


class Sortie:
    def __init__(self):
        self.image, self.allume = None, None

    def afficher(self, image, allume):
        self.image, self.allume = image, allume


def playlist_spotify(uri):
    return {"uri": uri, "nom": "Spotify (essai)", "image": None, "titres": [
        {"uri": u, "nom": f"Titre {k + 1}", "artistes": "Essai", "image": None, "vignette": None,
         "duree_ms": 200000, "jouable": True} for k, u in enumerate(TITRES_SPOTIFY)]}


def nouveau_lecteur(cfg):
    lecteur = app.Lecteur(Sortie(), dict(cfg))
    lecteur.biblio.charger_playlist = playlist_spotify
    lecteur.biblio.image = lambda url, taille: None
    lecteur.biblio.demarrer = lambda nom, contexte, titre=None: (
        lecteur.soloist.demarrer(contexte, titre), True)[1]
    lecteur.demarrer()
    attendre(lambda: lecteur.ecran != "chargement" and len(lecteur.playlists) == 1 + len(DOSSIERS)
             and lecteur.soloist_ok and lecteur.spotify_connecte, 5)
    return lecteur


# Aides

def attendre(condition, delai=3.0):
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if condition():
            return True
        time.sleep(0.05)
    return bool(condition())


def dans_la_boucle(fonction):
    """Exécute `fonction` dans le fil du lecteur, comme un événement."""
    fait = threading.Event()
    L.q.put(("appel", lambda: (fonction(), fait.set())))
    fait.wait(2)


def appui(nom, duree=0.1, apres=0.3, image=None):
    L.evenement_bouton(nom, True)
    time.sleep(duree)
    if image:
        garder_image(image)
    L.evenement_bouton(nom, False)
    time.sleep(apres)


def garder_image(nom):
    if images and L.sortie.image is not None:
        L.sortie.image.save(images / f"{nom}.png")


def eteindre():
    dans_la_boucle(lambda: setattr(L, "allume", False))


def journal():
    try:
        return [json.loads(ligne) for ligne in config.LOCAL.joinpath("journal.jsonl").read_text().splitlines()]
    except FileNotFoundError:
        return []


def volume_fichier():
    return json.loads(config.LOCAL.joinpath("volume.json").read_text())["volume"]


def verifier(nom, condition, detail=""):
    resultats.append((nom, bool(condition)))
    print(("OK     " if condition else "ECHEC  ") + nom + (f"  ({detail})" if detail else ""), flush=True)


def index_local():
    return (L.local or {}).get("index")


def joue_local():
    return bool((L.local or {}).get("joue"))


def titre_spotify():
    return (L.etat.get("item") or {}).get("uri")


def aller_aux_playlists():
    for _ in range(4):
        if L.ecran == "playlists":
            return
        appui("Y")


def ouvrir_playlist(idx):
    aller_aux_playlists()
    while L.sel_playlist > idx:
        appui("A")
    while L.sel_playlist < idx:
        appui("B")
    appui("X")


def choisir_titre(i):
    for _ in range(6):
        if L.sel_titre == i:
            return
        appui("B")


def avis_ajoute(avant, avis, titre):
    lignes = journal()
    return len(lignes) == avant + 1 and lignes[-1]["avis"] == avis and lignes[-1]["titre"] == titre


# Les essais

def essais(cfg):
    global L
    L = nouveau_lecteur(cfg)
    fichiers = [f"local:{DOSSIERS[0]}/{f}" for f in FICHIERS]
    verifier("Départ : écran des playlists, 4 playlists, volume de départ 30",
             L.ecran == "playlists" and len(L.playlists) == 4 and L.volume == 30)

    print("\n-- Écran des playlists")
    appui("B", duree=1.7)
    verifier("B maintenu 1.7 s fait défiler jusqu'à la dernière playlist", L.sel_playlist == 3,
             f"sel_playlist={L.sel_playlist}")
    for _ in range(3):
        appui("A")

    print("\n-- Liste des titres (fichiers)")
    ouvrir_playlist(1)
    verifier("La playlist de fichiers s'ouvre sur le premier titre", L.ecran == "titres" and L.sel_titre == 0)
    appui("A")
    verifier("A sur le premier titre va au dernier", L.sel_titre == 2)
    appui("B")
    verifier("B sur le dernier titre revient au premier", L.sel_titre == 0)
    avant = len(journal())
    appui("B", duree=0.8)
    verifier("B tenu 0.8 s : un seul pas, aucun avis", L.sel_titre == 1 and len(journal()) == avant)
    appui("A")

    print("\n-- Volume (fichiers)")
    appui("X", apres=0.5)
    verifier("X joue le premier titre, écran Lecture", L.ecran == "lecture" and index_local() == 0 and joue_local())
    appui("A")
    verifier("A : 30 -> 40, gardé dans volume.json, appliqué aux fichiers, barre affichée",
             L.volume == 40 and volume_fichier() == 40 and abs(L.joueur.niveau - 0.4) < 1e-9
             and L.superposition and L.superposition[0] == "volume")
    for _ in range(6):
        appui("B", apres=0.15)
    verifier("B jusqu'en bas : le volume s'arrête à 0", L.volume == 0 and L.joueur.niveau == 0)
    for _ in range(12):
        appui("A", apres=0.15)
    verifier("A jusqu'en haut : le volume s'arrête à 100", L.volume == 100)
    for _ in range(5):
        appui("B", apres=0.15)
    L.cfg["volume_max"] = 60
    for _ in range(3):
        appui("A", apres=0.15)
    verifier("Volume maximum à 60 : A s'arrête à 60", L.volume == 60)
    L.cfg["volume_max"] = 100
    dans_la_boucle(lambda: setattr(L, "volume", 35))
    appui("A")
    v_haut = L.volume
    dans_la_boucle(lambda: setattr(L, "volume", 35))
    appui("B")
    verifier("Depuis 35 : A donne 40, B donne 30 (calé sur les pas)", v_haut == 40 and L.volume == 30,
             f"A={v_haut}, B={L.volume}")

    print("\n-- Écran Lecture (fichiers)")
    appui("B", duree=1.3)
    verifier("B maintenu 1 s : titre suivant, volume inchangé",
             index_local() == 1 and L.ecran == "lecture" and L.volume == 30)
    appui("A", duree=1.3)
    verifier("A maintenu 1 s : titre précédent", index_local() == 0 and L.volume == 30)
    appui("X")
    en_pause = not joue_local()
    appui("X")
    verifier("X : pause, puis lecture", en_pause and joue_local())

    print("\n-- Écran éteint (point 2)")
    eteindre()
    appui("A")
    verifier("Lecture éteint, A court : l'écran se rallume et le volume passe à 40",
             L.allume and L.volume == 40 and volume_fichier() == 40)
    eteindre()
    appui("B")
    verifier("Lecture éteint, B court : l'écran se rallume et le volume passe à 30", L.allume and L.volume == 30)
    eteindre()
    appui("X")
    verifier("Lecture éteint, X : l'écran se rallume seulement (la musique continue)",
             L.allume and joue_local() and L.ecran == "lecture")
    eteindre()
    appui("Y")
    verifier("Lecture éteint, Y : l'écran se rallume seulement", L.allume and L.ecran == "lecture")
    for nom in ("B", "A"):
        eteindre()
        appui(nom, duree=1.4)
        verifier(f"Lecture éteint, {nom} maintenu 1.4 s : l'écran se rallume seulement",
                 L.allume and index_local() == 0 and L.volume == 30,
                 f"titre={index_local()}, volume={L.volume}")
    appui("Y")
    eteindre()
    appui("B")
    verifier("Liste éteinte, B : l'écran se rallume seulement", L.allume and L.ecran == "titres" and L.sel_titre == 0)
    appui("Y")
    sel = L.sel_playlist
    eteindre()
    appui("A")
    verifier("Playlists éteint, A : l'écran se rallume seulement", L.allume and L.sel_playlist == sel)
    appui("Y")                       # retour à l'écran Lecture
    appui("Y", duree=3.3)
    veille = L.ecran == "veille" and not L.allume
    appui("A")
    reste = L.ecran == "veille" and not L.allume
    appui("Y", duree=2.3)
    verifier("Veille inchangée : Y 3 s éteint, A ne fait rien, Y 2 s rallume sur Lecture, en pause",
             veille and reste and L.ecran == "lecture" and L.allume and not joue_local())
    appui("X")

    print("\n-- Avis sur la liste (fichiers)")
    appui("Y")
    verifier("Liste ouverte sur le titre qui joue", L.ecran == "titres" and L.sel_titre == 0 and joue_local())
    avant = len(journal())
    appui("A", duree=1.3)
    verifier("Titre qui joue, j'aime : avis noté, la musique continue",
             avis_ajoute(avant, "aime", fichiers[0]) and L.avis.get(fichiers[0]) == "aime"
             and index_local() == 0 and joue_local())
    avant = len(journal())
    appui("A", duree=1.4, image="coeur-retire")
    verifier("Même geste une 2e fois : avis retiré, symbole gris, badge effacé, pas de saut",
             avis_ajoute(avant, "retire", fichiers[0]) and fichiers[0] not in L.avis
             and L.superposition and L.superposition[0] == "coeur_retire" and index_local() == 0)
    time.sleep(1.6)
    avant = len(journal())
    appui("A", duree=1.3)
    verifier("Même geste une 3e fois : l'avis revient", avis_ajoute(avant, "aime", fichiers[0])
             and L.avis.get(fichiers[0]) == "aime")
    avant = len(journal())
    appui("B", duree=1.3, apres=0.1)
    triste = L.superposition and L.superposition[0] == "triste"
    saute = attendre(lambda: index_local() == 1, 2.5)
    time.sleep(0.3)
    garder_image("liste-apres-saut")
    verifier("Titre qui joue, je n'aime pas : remplace le cœur, titre suivant, la sélection le suit (point 3)",
             avis_ajoute(avant, "naime_pas", fichiers[0]) and triste and saute and L.sel_titre == 1,
             f"titre={index_local()}, sel_titre={L.sel_titre}")
    appui("A")
    appui("X", apres=0.5)
    appui("Y")
    avant = len(journal())
    appui("B", duree=1.4, image="triste-retire")
    time.sleep(1.8)
    verifier("Retirer « je n'aime pas » sur le titre qui joue : avis retiré, pas de saut",
             avis_ajoute(avant, "retire", fichiers[0]) and fichiers[0] not in L.avis
             and index_local() == 0 and joue_local() and L.sel_titre == 0)
    avant = len(journal())
    appui("B", duree=1.1, apres=0.05)
    appui("A", apres=0.05)           # elle bouge la sélection avant le saut
    attendre(lambda: index_local() == 1, 2.5)
    time.sleep(0.4)
    verifier("Sélection bougée avant le saut : elle n'est pas déplacée (point 3)",
             avis_ajoute(avant, "naime_pas", fichiers[0]) and index_local() == 1 and L.sel_titre == 2,
             f"titre={index_local()}, sel_titre={L.sel_titre}")
    for nom, avis in (("A", "aime"), ("B", "naime_pas")):
        avant = len(journal())
        appui(nom, duree=2.5)
        verifier(f"Autre titre, {nom} tenu 2.5 s : un seul avis, sélection immobile, pas de saut",
                 avis_ajoute(avant, avis, fichiers[2]) and L.sel_titre == 2 and index_local() == 1 and joue_local())
    appui("A")
    appui("X", apres=0.5)
    appui("X")
    appui("Y")
    verifier("En pause, liste ouverte sur le titre", not joue_local() and L.sel_titre == 1 and L.ecran == "titres")
    for nom, avis in (("B", "naime_pas"), ("A", "aime"), ("A", "retire")):
        avant = len(journal())
        appui(nom, duree=1.3)
        time.sleep(1.4)
        verifier(f"En pause, {nom} maintenu : « {avis} », pas de saut, toujours en pause",
                 avis_ajoute(avant, avis, fichiers[1]) and index_local() == 1 and not joue_local())

    print("\n-- Spotify")
    ouvrir_playlist(0)
    appui("B")
    appui("X")
    attendre(lambda: titre_spotify() == TITRES_SPOTIFY[1] and L.etat.get("status") == "playing")
    verifier("X sur le titre 2 : Spotify joue ce titre, écran Lecture",
             L.ecran == "lecture" and L.source == "spotify" and titre_spotify() == TITRES_SPOTIFY[1])
    appui("A")
    attendre(lambda: L.soloist.volume == 40)
    verifier("A : le volume de Soloist passe à 40", ("set_volume", {"volume": 40}) in L.soloist.commandes
             and L.soloist.volume == 40)
    appui("B")
    attendre(lambda: L.soloist.volume == 30)
    L.soloist.volume_change_ailleurs(80)
    attendre(lambda: L.soloist.volume == 30 and L.etat.get("volume") == 30)
    verifier("Un autre appareil met 80 : le lecteur remet 30", L.soloist.volume == 30 and L.volume == 30)
    appui("B", duree=1.3)
    attendre(lambda: titre_spotify() == TITRES_SPOTIFY[2])
    suivant = titre_spotify() == TITRES_SPOTIFY[2]
    appui("A", duree=1.3)
    attendre(lambda: titre_spotify() == TITRES_SPOTIFY[1])
    verifier("B maintenu : titre suivant ; A maintenu : titre précédent",
             suivant and titre_spotify() == TITRES_SPOTIFY[1] and L.volume == 30)
    eteindre()
    appui("A")
    attendre(lambda: L.soloist.volume == 40)
    verifier("Lecture éteint, A court : écran rallumé, Soloist à 40", L.allume and L.soloist.volume == 40)
    appui("B")
    attendre(lambda: L.soloist.volume == 30)
    appui("Y")
    avant = len(journal())
    appui("B", duree=1.3, apres=0.1)
    attendre(lambda: titre_spotify() == TITRES_SPOTIFY[2], 3)
    attendre(lambda: L.sel_titre == 2, 1)
    verifier("Je n'aime pas sur le titre qui joue : titre suivant, la sélection le suit (point 3)",
             avis_ajoute(avant, "naime_pas", TITRES_SPOTIFY[1]) and titre_spotify() == TITRES_SPOTIFY[2]
             and L.sel_titre == 2, f"sel_titre={L.sel_titre}")
    time.sleep(0.5)
    for avis in ("aime", "retire"):
        avant = len(journal())
        appui("A", duree=1.3)
        time.sleep(1.4)
        verifier(f"Titre qui joue, A maintenu : « {avis} », pas de saut",
                 avis_ajoute(avant, avis, TITRES_SPOTIFY[2]) and titre_spotify() == TITRES_SPOTIFY[2])

    print("\n-- Redémarrage")
    avis_avant, volume_avant = dict(L.avis), L.volume
    L = nouveau_lecteur(cfg)
    verifier("Après redémarrage : mêmes avis, avis retirés toujours absents, même volume",
             L.avis == avis_avant and fichiers[1] not in L.avis and TITRES_SPOTIFY[2] not in L.avis
             and L.avis.get(fichiers[0]) == "naime_pas" and L.volume == volume_avant == 30,
             f"avis={len(L.avis)}, volume={L.volume}")


def main():
    global images
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--images", help="dossier où garder quelques images de l'écran")
    args = parser.parse_args()
    if args.images:
        images = Path(args.images)
        images.mkdir(parents=True, exist_ok=True)

    # Le faux Soloist, le faux lecteur de fichiers et Internet toujours là
    app.Soloist = FauxSoloist
    app.creer_joueur = FauxJoueur
    app.reseau.internet_disponible = lambda delai=3.0: True
    app.traceback.print_exc = lambda: erreurs.append(sys.exc_info()[1]) or print(
        "Erreur dans le lecteur :", repr(sys.exc_info()[1]), flush=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        config.LOCAL = tmp / "local"
        config.CACHE = config.LOCAL / "cache"
        config.FICHIER = config.LOCAL / "lecteur.json"
        config.CACHE.mkdir(parents=True)
        for dossier in DOSSIERS:
            (tmp / "musique" / dossier).mkdir(parents=True)
            for fichier in FICHIERS:
                (tmp / "musique" / dossier / fichier).touch()
        cfg = {"nom_appareil": "Essai", "soloist_ws": "127.0.0.1:1", "volume": 30, "volume_max": 100,
               "playlists": [SPOTIFY], "dossier_musique": str(tmp / "musique")}
        debut = time.monotonic()
        try:
            essais(cfg)
        finally:
            verifier("Aucune erreur dans le lecteur", not erreurs, f"{len(erreurs)} erreur(s)")
            print(f"\nRésultat : {sum(ok for _, ok in resultats)} sur {len(resultats)} réussis "
                  f"({time.monotonic() - debut:.0f} s)")
    sys.exit(0 if all(ok for _, ok in resultats) else 1)


if __name__ == "__main__":
    main()

"""Étape 3f : essais automatiques de la veille automatique et du Wi-Fi coupé en veille.

Les durées sont raccourcies (quelques secondes au lieu de 30 min et 2 h), par les mêmes
réglages que local/lecteur.json, en minutes. Le Wi-Fi est simulé : celui du Mac n'est
jamais touché. Faux Soloist, faux lecteur de fichiers, faux serveur de podcasts et
dossier local/ temporaire (voir essais_communs.py). Les groupes tournent en même temps.

Usage : python3 outils/essai_3f.py   (Python avec Pillow, environ 30 s)
Option : --bavard affiche les messages du lecteur.
"""
import argparse
import sys
import time

import essais_communs as communs
from essais_communs import SPOTIFY, FauxPodcast, attendre, podcasts
from lecteur import app
from lecteur.wifi import WifiSimule

MARGE = 0.6     # retard accepté (en secondes) entre l'heure prévue de la veille et l'heure vue


def cfg_veille(g, sans=30.0, avec=60.0, attente=30.0, **plus):
    """Réglages de l'essai ; durées données en secondes, écrites en minutes comme dans lecteur.json."""
    return g.cfg(veille_sans_musique=sans / 60, veille_avec_musique=avec / 60,
                 attente_podcasts=attente / 60, **plus)


def jusqua(t):
    time.sleep(max(0.0, t - time.monotonic()))


def veille_vue(g, delai):
    """Attend la veille ; renvoie le moment où elle est vue, ou None."""
    return time.monotonic() if attendre(lambda: g.L.ecran == "veille", delai) else None


def ecart(t, depuis):
    return f"{t - depuis:.2f} s" if t else "pas de veille"


def dans(t, depuis, duree):
    return t is not None and duree <= t - depuis + 0.06 <= duree + MARGE


# Règle 1 : 30 min sans musique ni appui

def essai_sans_musique(g):
    g.creer_musique()
    L = g.lecteur(cfg_veille(g, sans=2.0))
    depuis = max(L.dernier_appui, L.derniere_musique)
    jusqua(depuis + 1.5)
    pas_encore = L.ecran != "veille"
    t = veille_vue(g, 3)
    e = L.resume()
    g.verifier("Sans musique ni appui : veille après la durée réglée (2 s pour l'essai), pas avant",
               pas_encore and dans(t, depuis, 2.0), ecart(t, depuis))
    g.verifier("Veille automatique : écran noir, Wi-Fi coupé, état visible dans /etat",
               not L.allume and e["veille"] is True and e["wifi"] == "coupé" and not L.wifi.allume, str(e["wifi"]))


def essai_appui_remet(g):
    g.creer_musique()
    L = g.lecteur(cfg_veille(g, sans=2.0))
    g.eteindre()
    jusqua(L.dernier_appui + 1.4)
    g.appui("A", apres=0)              # écran éteint : cet appui le rallume seulement
    depuis = L.dernier_appui
    rallume = L.allume and L.sel_playlist == 0
    jusqua(depuis + 1.5)
    pas_encore = L.ecran != "veille"
    t = veille_vue(g, 3)
    g.verifier("Un appui qui rallume seulement l'écran remet la durée à zéro",
               rallume and pas_encore and dans(t, depuis, 2.0), ecart(t, depuis))


def essai_pause(g):
    g.creer_musique()
    L = g.lecteur(cfg_veille(g, sans=2.0, avec=30.0))
    g.ouvrir_playlist(1)
    g.appui("X", apres=0)
    time.sleep(3.0)
    musique = L.ecran != "veille" and g.joue_local()
    g.appui("X", apres=0)              # pause
    depuis = L.dernier_appui
    jusqua(depuis + 1.5)
    pas_encore = L.ecran != "veille"
    t = veille_vue(g, 3)
    g.verifier("Pendant la musique, la règle « sans musique » ne s'applique pas", musique)
    g.verifier("Une pause ne compte pas comme de la musique : veille après la durée sans musique",
               pas_encore and dans(t, depuis, 2.0), ecart(t, depuis))


def essai_musique_arretee(g):
    g.creer_musique()
    L = g.lecteur(cfg_veille(g, sans=2.0, avec=30.0))
    g.ouvrir_playlist(0)
    g.appui("X", apres=0)              # Spotify joue
    attendre(lambda: L.etat.get("status") == "playing")
    jusqua(L.dernier_appui + 3.0)
    L.soloist.pause_ailleurs()         # le téléphone d'un parent met en pause
    depuis = time.monotonic()
    jusqua(depuis + 1.5)
    pas_encore = L.ecran != "veille"
    t = veille_vue(g, 3)
    g.verifier("Musique arrêtée sans appui : la durée compte depuis la fin de la musique",
               pas_encore and dans(t, depuis, 2.0), ecart(t, depuis))


# Règle 2 : 2 h de musique sans appui

def essai_avec_musique(g):
    g.creer_musique()
    L = g.lecteur(cfg_veille(g, sans=1.5, avec=4.0))
    g.ouvrir_playlist(1)
    g.appui("X", apres=0)
    g.dans_la_boucle(lambda: L.joueur.aller(120.0))   # 2 min dans une longue histoire
    depuis = L.dernier_appui
    jusqua(depuis + 3.4)
    pas_encore = L.ecran != "veille" and g.joue_local()
    t = veille_vue(g, 3)
    position = L.local["position"]
    gardee = g.positions().get(L.local["uri"])
    g.verifier("Musique sans appui : veille après la durée réglée (4 s pour l'essai), musique arrêtée",
               pas_encore and dans(t, depuis, 4.0) and not g.joue_local() and not L.joueur.joue, ecart(t, depuis))
    g.verifier("La position de l'histoire est gardée à la mise en veille",
               gardee is not None and position > 120 and abs(gardee - position) < 0.11, f"{gardee} / {position:.1f}")


def essai_appui_avec_musique(g):
    g.creer_musique()
    L = g.lecteur(cfg_veille(g, sans=1.5, avec=4.0))
    g.ouvrir_playlist(1)
    g.appui("X", apres=0)
    jusqua(L.dernier_appui + 2.5)
    g.appui("A", apres=0)              # plus fort
    depuis = L.dernier_appui
    jusqua(depuis + 3.4)
    pas_encore = L.ecran != "veille"
    t = veille_vue(g, 3)
    g.verifier("Un appui pendant la musique remet la durée de 2 h à zéro",
               pas_encore and dans(t, depuis, 4.0), ecart(t, depuis))


# Veille manuelle, réveil, Wi-Fi

def essai_reveil(g):
    g.creer_musique()
    L = g.lecteur(cfg_veille(g), wifi_simule=WifiSimule(delai_connexion=2.0))
    g.ouvrir_playlist(1)
    g.appui("X", apres=0.3)
    titre = L.local["uri"]
    g.appui("Y", duree=3.3)
    g.verifier("Veille manuelle (Y 3 s) : la même que l'automatique, son arrêté, Wi-Fi coupé",
               L.ecran == "veille" and not L.wifi.allume and not g.joue_local())
    g.appui("Y", duree=2.3, apres=0)
    e = L.resume()
    spotify_grise = not L._disponible(L.playlists[0])
    g.verifier("Réveil (Y 2 s) : même titre, en pause, écran Lecture",
               L.ecran == "lecture" and L.local["uri"] == titre and not g.joue_local())
    g.appui("X", apres=0.1)
    g.verifier("Juste après le réveil : Wi-Fi en connexion, Spotify grisé, les fichiers jouent tout de suite",
               e["wifi"] == "connexion" and spotify_grise and g.joue_local(), str(e["wifi"]))
    ok = attendre(lambda: L._disponible(L.playlists[0]), 4)
    g.verifier("Wi-Fi reconnecté : Spotify n'est plus grisé", ok and L.resume()["wifi"] == "allumé")


def essai_rien_ne_joue(g):
    g.creer_musique()
    L = g.lecteur(cfg_veille(g))
    g.ouvrir_playlist(0)
    g.appui("X", apres=0)
    attendre(lambda: L.etat.get("status") == "playing")
    g.appui("Y", duree=3.3)            # veille : sa musique est mise en pause
    attendre(lambda: L.soloist.status == "paused")
    demarrages, commandes = len(L.demarrages), len(L.soloist.commandes)
    L.soloist.jouer_ailleurs(SPOTIFY, 2)                  # sa playlist, lancée depuis un téléphone
    pause_1 = attendre(lambda: L.soloist.status == "paused", 2)
    time.sleep(app.PAUSE_EN_VEILLE + 0.2)
    L.soloist.jouer_ailleurs("spotify:playlist:autre", 0)  # un autre contenu, elle écoutait il y a peu
    pause_2 = attendre(lambda: L.soloist.status == "paused", 2)
    time.sleep(0.5)
    relance = len(L.demarrages) > demarrages or any(n == "play" for n, _ in L.soloist.commandes[commandes:])
    g.verifier("En veille, sa playlist lancée depuis un téléphone est mise en pause", pause_1 and L.ecran == "veille")
    g.verifier("En veille, un autre contenu est mis en pause, sans relancer sa musique",
               pause_2 and not relance and L.ecran == "veille")


def essai_pas_de_bascule(g):
    g.creer_musique()
    L = g.lecteur(cfg_veille(g, sans=1.5, avec=3.0))
    g.ouvrir_playlist(0)
    g.appui("X", apres=0)              # Spotify joue, playlist 0 sélectionnée
    attendre(lambda: L.etat.get("status") == "playing")
    t = veille_vue(g, 5)
    attendre(lambda: not L.wifi.allume, 1)
    # Sur le Pi, Soloist annoncerait l'arrêt faute de réseau : on le reproduit.
    g.dans_la_boucle(lambda: (L.etat.__setitem__("status", "playing"), setattr(L, "pause_demandee", False)))
    L.soloist.pause_ailleurs()
    time.sleep(0.4)
    g.verifier("Wi-Fi coupé en veille : pas de passage aux fichiers hors ligne, l'écran reste en veille",
               t and L.ecran == "veille" and L.sel_playlist == 0 and L.source == "spotify" and L._hors_ligne())
    g.appui("Y", duree=2.3)
    g.verifier("Au réveil : écran Lecture et playlist Spotify comme avant la veille",
               L.ecran == "lecture" and L.sel_playlist == 0 and L.source == "spotify" and L._contexte() == SPOTIFY)


# Règle 3 : podcasts en cours de téléchargement

def fichier_complet(g, dossier, taille):
    d = g.musique / dossier
    return d.is_dir() and any(f.stat().st_size == taille for f in d.glob("*.mp3"))


def essai_podcasts_attente(g):
    p1 = FauxPodcast("attente1", "Podcast lent")
    p1.ajouter(1, taille=200000, lent=7.0)
    p1.publier()
    p2 = FauxPodcast("attente2", "Podcast suivant")
    p2.ajouter(1)
    p2.publier()
    L = g.lecteur(cfg_veille(g, attente=30.0, playlists=[], podcasts=[p1.url, p2.url], episodes_par_podcast=3))
    attendre(lambda: L.podcasts.occupe, 2)
    g.appui("Y", duree=3.3)            # veille pendant le téléchargement
    e = L.resume()
    g.verifier("Veille pendant un téléchargement : le Wi-Fi attend la fin",
               e["veille"] and e["wifi"] == "en attente des podcasts" and e["podcasts_en_cours"] and L.wifi.allume,
               str(e["wifi"]))
    coupe = attendre(lambda: not L.wifi.allume, 7)
    g.verifier("Téléchargement fini : l'épisode est complet, puis le Wi-Fi est coupé",
               coupe and fichier_complet(g, "Podcast lent", 200000))
    time.sleep(1.0)                    # le fil des podcasts regarde toutes les 0.3 s pendant l'essai
    g.verifier("En veille, aucune nouvelle vérification de podcast ne commence",
               p2.serveur.compte(p2.chemin_flux) == 0)
    g.appui("Y", duree=2.3)
    lu = attendre(lambda: p2.serveur.compte(p2.chemin_flux) == 1, 4)
    g.verifier("Après le réveil, les vérifications reprennent", lu)


def essai_podcasts_maximum(g):
    p = FauxPodcast("maximum", "Podcast tres lent")
    p.ajouter(1, taille=400000, lent=30.0)
    p.publier()
    L = g.lecteur(cfg_veille(g, sans=1.0, avec=60.0, attente=2.0, playlists=[], podcasts=[p.url],
                             episodes_par_podcast=3))
    attendre(lambda: L.ecran == "veille", 3)
    en_attente = L.resume()["wifi"] == "en attente des podcasts"
    depuis = time.monotonic()
    coupe = attendre(lambda: not L.wifi.allume, 6)
    duree = time.monotonic() - depuis
    dossier = g.musique / "Podcast tres lent"
    partiels = list(dossier.glob(".*.part")) + list(dossier.glob("*.mp3"))
    g.verifier("Attente maximale (2 s pour l'essai) : téléchargement arrêté, puis Wi-Fi coupé",
               en_attente and coupe and duree < 4.5, f"{duree:.1f} s")
    g.verifier("Aucun fichier partiel ne reste, rien n'apparaît dans la liste",
               not partiels and "Podcast tres lent" not in [pl["nom"] for pl in g.liste()] and not L.podcasts.occupe)
    p.serveur.route(p.episodes[0]["chemin"], corps=p.episodes[0]["corps"], type="audio/mpeg")   # plus rapide
    L.cfg["veille_sans_musique"] = 30 / 60   # pour que le lecteur ne se rendorme pas pendant l'essai
    g.appui("Y", duree=2.3)
    fini = attendre(lambda: fichier_complet(g, "Podcast tres lent", 400000), 6)
    g.verifier("Après le réveil, le téléchargement reprend et se termine", fini)


def essai_podcasts_reveil(g):
    p = FauxPodcast("annule", "Podcast annule")
    p.ajouter(1, taille=200000, lent=9.0)
    p.publier()
    L = g.lecteur(cfg_veille(g, attente=30.0, playlists=[], podcasts=[p.url], episodes_par_podcast=3))
    attendre(lambda: L.podcasts.occupe, 2)
    g.appui("Y", duree=3.3)
    en_attente = L.resume()["wifi"] == "en attente des podcasts"
    g.appui("Y", duree=2.3)
    coupe_vu = False
    while L.podcasts.occupe:
        coupe_vu = coupe_vu or not L.wifi.allume
        time.sleep(0.05)
    g.verifier("Réveil pendant l'attente : le Wi-Fi n'est jamais coupé, le téléchargement se termine",
               en_attente and not coupe_vu and L.wifi.allume and L.ecran != "veille"
               and fichier_complet(g, "Podcast annule", 200000))


GROUPES = [essai_sans_musique, essai_appui_remet, essai_pause, essai_musique_arretee, essai_avec_musique,
           essai_appui_avec_musique, essai_reveil, essai_rien_ne_joue, essai_pas_de_bascule,
           essai_podcasts_attente, essai_podcasts_maximum, essai_podcasts_reveil]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bavard", action="store_true", help="afficher les messages du lecteur")
    args = parser.parse_args()
    communs.preparer(args.bavard)
    podcasts.ATTENTE = 0.3      # le fil des podcasts regarde plus souvent pendant l'essai
    communs.serveur()
    sys.exit(communs.lancer(GROUPES))


if __name__ == "__main__":
    main()

"""Mode configuration Wi-Fi : essais automatiques des écrans, de la page et de la sécurité.

Le Wi-Fi est simulé : celui du Mac n'est jamais touché. Réseaux et mots de passe inventés.
Faux Soloist, faux lecteur de fichiers et dossier local/ temporaire (voir essais_communs.py).
La page du téléphone répond sur cet ordinateur seulement (127.0.0.1). Les groupes tournent en
même temps. La version NetworkManager (wifi_nm.py) s'essaie sur un système Linux.

Usage : python3 outils/essai_wifi.py   (Python avec Pillow, environ 30 s)
"""
import hashlib
import http.client
import re
import subprocess
import sys
import threading
import time
import urllib.parse

import essais_communs as communs
from essais_communs import DOSSIERS, SPOTIFY, FauxPodcast, attendre
from lecteur import app, codeqr, configuration, page_wifi, podcasts, simulateur, wifi
from lecteur.wifi import (ENTREPRISE, OUVERT, REFUSE, SANS_ADRESSE, ErreurWifi, Reseau, WifiSimule, meilleurs,
                          retrouver)

SECRET = "motdepasse-invente-42"
MESSAGES = []           # tout ce que le lecteur affiche pendant les essais


class Wifi(WifiSimule):
    """Wi-Fi simulé qui note l'ordre des opérations. Un port libre pour chaque groupe."""
    PORT_PAGE = 0

    def __init__(self):
        super().__init__(delai_connexion=0.5)
        self.duree_recherche, self.duree_essai, self.ordre, self.points = 0.4, 0.8, [], []
        self.recus = []     # (octets du nom, mot de passe, tapé)
        self.duree_ouverture = 0.0

    def chercher(self):
        self.ordre.append("chercher")
        return super().chercher()

    def ouvrir_point(self, nom, mot_de_passe):
        self.ordre.append("ouvrir")
        time.sleep(self.duree_ouverture)
        self.points.append((nom, mot_de_passe))
        return super().ouvrir_point(nom, mot_de_passe)

    def fermer_point(self):
        if self.point:
            self.ordre.append("fermer")
        super().fermer_point()

    def essayer(self, reseau, mot_de_passe, delai, annule=lambda: False):
        self.ordre.append("essayer")
        self.recus.append((reseau.ssid, mot_de_passe, reseau.tape))
        return super().essayer(reseau, mot_de_passe, delai, annule)


def demander(g, methode="GET", chemin="/", corps=None, entetes=None):
    """Une demande du téléphone. Renvoie (code, en-têtes, texte)."""
    hote = urllib.parse.urlsplit(g.L.configuration.adresse_page).netloc
    c = http.client.HTTPConnection(hote, timeout=5)
    c.request(methode, chemin, corps, entetes or {})
    r = c.getresponse()
    texte = r.read().decode("utf-8")
    c.close()
    return r.status, dict(r.getheaders()), texte


def envoyer(g, jeton=None, **champs):
    if jeton is None:
        jeton = re.search(r'name="jeton" value="([^"]+)"', demander(g)[2]).group(1)
    return demander(g, "POST", "/", urllib.parse.urlencode(dict(champs, jeton=jeton)),
                    {"Content-Type": "application/x-www-form-urlencoded"})


def etape(g):
    c = g.L.configuration
    return c.etape if c else None


def entrer(g, attendre_code=True):
    """X et Y maintenus 5 s."""
    for nom in ("X", "Y"):
        g.L.evenement_bouton(nom, True)
    debut = time.monotonic()
    vu = attendre(lambda: g.L.ecran == "config", 7)
    duree = time.monotonic() - debut
    for nom in ("X", "Y"):
        g.L.evenement_bouton(nom, False)
    if attendre_code:
        attendre(lambda: etape(g) == "code", 5)
    return vu and duree


def recommencer(g):
    """Quitte le mode s'il est encore ouvert, puis y revient."""
    if g.L.configuration:
        g.appui("Y")
    entrer(g)


def preparer_lecteur(g, jouer=True, **cfg):
    g.creer_musique()
    g.wifi = Wifi()
    L = g.lecteur(g.cfg(**cfg), wifi_simule=g.wifi)
    if jouer:
        g.ouvrir_playlist(1)
        g.appui("X", apres=0.4)
    return L


def numero(g, nom):
    return str(next(i for i, r in enumerate(meilleurs(g.wifi.reseaux)) if r.nom.startswith(nom)))


# Le parcours

def essai_accepte(g):
    L = preparer_lecteur(g)
    avant = dict(g.wifi.connus)
    duree = entrer(g)
    g.verifier("X et Y 5 s : mode configuration, la musique se met en pause", duree and 4.8 < duree < 6 and not g.joue_local(),
               f"{duree:.1f} s")
    g.verifier("Les réseaux sont lus avant de créer le Wi-Fi du lecteur", g.wifi.ordre == ["chercher", "ouvrir"], g.wifi.ordre)
    vue = L.configuration.vue()
    g.verifier("Le premier code QR contient le nom et le mot de passe du Wi-Fi du lecteur",
               etape(g) == "code" and vue["qr"] == codeqr.code_qr(codeqr.texte_wifi(*g.wifi.points[0])))
    g.appui("X")
    page = L.configuration.vue()
    g.verifier("X : le deuxième code QR mène à la page", etape(g) == "page"
               and page["qr"] == codeqr.code_qr(L.configuration.adresse_page))
    code, _, texte = demander(g)
    g.verifier("La page liste les réseaux et explique le 2.4 GHz et le partage de connexion",
               code == 200 and "Hôtel de la Plage" in texte and "2.4 GHz" in texte and "partage" in texte
               and "Maximiser la\ncompatibilité" in texte)
    code, _, texte = envoyer(g, reseau=numero(g, "Hôtel"), mdp=SECRET)
    g.verifier("Choix envoyé : la page demande de regarder l'écran du lecteur", code == 200 and "Regarde l'écran" in texte.replace("&#x27;", "'"))
    vu = attendre(lambda: etape(g) == "essai", 4)
    eteint = g.wifi.point is None
    ok = attendre(lambda: etape(g) == "accepte", 4)
    g.verifier("Le Wi-Fi du lecteur s'éteint, le réseau est essayé, puis une coche", vu and eteint and ok)
    attendre(lambda: L.ecran == "playlists", 4)
    g.verifier("Accepté : retour aux playlists, la musique reste en pause", L.ecran == "playlists" and not g.joue_local()
               and L.configuration is None)
    g.verifier("Le réseau est gardé avec les réseaux connus", g.wifi.connus == {**avant, "Hôtel de la Plage".encode(): SECRET})
    g.verifier("Ce qui est envoyé au Wi-Fi est exact", g.wifi.recus == [("Hôtel de la Plage".encode(), SECRET, False)])
    attendre(lambda: not L._hors_ligne(), 3)
    g.verifier("Le Wi-Fi est revenu, Spotify n'est plus grisé", L._disponible(L.playlists[0]) and g.wifi.point is None)
    entrer(g)
    g.verifier("Le nom et le mot de passe du Wi-Fi du lecteur changent à chaque fois",
               g.wifi.points[0][0] != g.wifi.points[1][0] and g.wifi.points[0][1] != g.wifi.points[1][1]
               and all(len(m) == 12 for _, m in g.wifi.points))


def essai_ecran(g):
    """Chaque changement d'étape doit arriver à l'écran, même juste après une image de l'animation."""
    L = preparer_lecteur(g, jouer=False)
    entrer(g)
    conf, rates = L.configuration, []
    for i in range(12):
        conf._etape("recherche")
        time.sleep(0.3 + i * 0.011)
        conf._etape("code")
        if not attendre(lambda: L.sortie.image.getpixel((2, 2)) == (255, 255, 255), 0.6):
            rates.append(i)
    g.verifier("Le code QR s'affiche à chaque fois après l'animation (12 passages)", not rates, rates)
    g.appui("Y")


def essai_refuse(g):
    L = preparer_lecteur(g)
    g.appui("Y")                                    # liste des titres
    g.wifi.connus["Hôtel de la Plage".encode()] = "ancien mot de passe"
    avant = dict(g.wifi.connus)
    g.wifi.resultat = REFUSE
    entrer(g)
    envoyer(g, reseau=numero(g, "Hôtel"), mdp=SECRET)
    refus = attendre(lambda: etape(g) == "refuse", 5) and L.configuration.message
    g.verifier("Refusé : une croix et la raison", refus == "Mot de passe refusé", refus)
    retour = attendre(lambda: etape(g) == "code", 5)
    g.verifier("Puis le même code QR revient (même nom, même mot de passe : le téléphone se reconnecte)",
               retour and len(g.wifi.points) == 2 and g.wifi.points[0] == g.wifi.points[1])
    g.verifier("Un essai raté ne change aucun réseau connu, même s'il a le même nom", g.wifi.connus == avant)
    g.wifi.resultat = SANS_ADRESSE
    envoyer(g, reseau=numero(g, "Invites"))
    attendre(lambda: etape(g) == "refuse", 5)
    g.verifier("Réseau sans adresse : la raison est différente", L.configuration.message == "Le réseau ne répond pas"
               and g.wifi.recus[-1] == (b"Invites", "", False))
    g.appui("Y")
    g.verifier("Y : retour à l'écran d'avant (liste des titres), en pause", L.ecran == "titres" and not g.joue_local())


def essai_partage(g):
    L = preparer_lecteur(g)
    g.wifi.apparait_apres = 3.0                     # le partage s'allume après 3 s (2 min au plus en vrai)
    entrer(g)
    envoyer(g, reseau="autre", nom="  Téléphone de Zoé ", mdp=SECRET)
    attendre(lambda: etape(g) == "essai", 4)
    g.verifier("Nom tapé : l'écran demande d'activer le partage", L.configuration.vue()["detail"] == "Active le partage"
               and L.configuration.message == "Téléphone de Zoé")
    debut = time.monotonic()
    ok = attendre(lambda: etape(g) == "accepte", 6)
    g.verifier("Le lecteur attend que le partage de connexion apparaisse", ok and time.monotonic() - debut > 1.5
               and g.wifi.recus == [("Téléphone de Zoé".encode(), SECRET, True)], g.wifi.recus)
    attendre(lambda: L.ecran == "playlists", 5)
    entrer(g)
    envoyer(g, reseau=numero(g, "Camping"), mdp=SECRET)
    attendre(lambda: etape(g) == "refuse", 6)
    g.verifier("Réseau de la liste disparu : « Réseau introuvable », sans attendre 2 min",
               L.configuration.message == "Réseau introuvable")


def essai_sans_internet(g):
    L = preparer_lecteur(g, jouer=False)
    entrer(g)
    L.configuration.a_internet = lambda: False
    envoyer(g, reseau=numero(g, "Café"), mdp=SECRET)
    attendre(lambda: etape(g) == "accepte", 5)
    g.verifier("Réseau accepté sans Internet : une coche, avec « Pas d'Internet »", L.configuration.detail == "Pas d'Internet"
               and "Café & Thé <Gare>".encode() in g.wifi.connus)


# Sorties et pannes

def essai_quitter(g):
    L = preparer_lecteur(g)
    entrer(g, attendre_code=False)
    ici = etape(g)
    g.appui("Y")
    g.verifier("Y pendant la recherche : retour à l'écran Lecture, en pause", ici == "recherche" and L.ecran == "lecture"
               and not g.joue_local())
    time.sleep(0.6)
    g.verifier("Le Wi-Fi du lecteur ne s'est pas allumé après coup", g.wifi.point is None and "ouvrir" not in g.wifi.ordre)
    entrer(g)
    adresse = L.configuration.adresse_page
    g.appui("Y", duree=3.4)
    g.verifier("Y, même maintenu 3 s : le mode se termine, sans mise en veille", L.ecran == "lecture" and L.configuration is None)
    attendre(lambda: g.wifi.point is None, 2)
    try:
        http.client.HTTPConnection(urllib.parse.urlsplit(adresse).netloc, timeout=1).request("GET", "/")
        ferme = False
    except OSError:
        ferme = True
    g.verifier("Après la sortie : Wi-Fi du lecteur éteint, la page ne répond plus", ferme and g.wifi.point is None)
    g.wifi.duree_essai = 8.0
    entrer(g)
    envoyer(g, reseau=numero(g, "Hôtel"), mdp=SECRET)
    attendre(lambda: etape(g) == "essai", 4)
    g.appui("Y")
    time.sleep(0.4)
    g.verifier("Y pendant un essai : il s'arrête, rien n'est gardé", L.ecran == "lecture" and g.wifi.point is None
               and "Hôtel de la Plage".encode() not in g.wifi.connus)


def essai_inactif(g):
    L = preparer_lecteur(g)
    entrer(g)
    L.configuration.inactif = 2.0
    debut = time.monotonic()
    time.sleep(1.4)
    demander(g)                                     # le téléphone ouvre la page : le temps repart
    time.sleep(1.4)
    encore = L.ecran == "config"
    fini = attendre(lambda: L.ecran != "config", 3)
    g.verifier("Sans action (10 min, 2 s pour l'essai) : le mode se termine seul ; la page compte comme une action",
               encore and fini and 3.2 < time.monotonic() - debut < 4.5 and L.ecran == "lecture")
    attendre(lambda: g.wifi.point is None, 1)
    g.verifier("Le Wi-Fi habituel revient", g.wifi.point is None and attendre(g.wifi.connecte, 2))


def essai_telephone_relie(g):
    """Un vrai téléphone relié demande tout seul des adresses à lui, sans que personne ouvre la page."""
    L = preparer_lecteur(g, jouer=False)
    entrer(g)
    g.wifi.telephone = True
    for methode, chemin in (("GET", "/generate_204"), ("GET", "/hotspot-detect.html"), ("HEAD", "/")):
        demander(g, methode, chemin)
    vu = attendre(lambda: etape(g) == "page", 4)
    g.verifier("Téléphone relié, page pas ouverte : le deuxième code QR vient seul, malgré ses demandes automatiques", vu)
    recommencer(g)
    g.wifi.telephone = True
    demander(g)
    passe = attendre(lambda: etape(g) != "code", 2.5)
    g.verifier("Page ouverte : le premier code QR reste", not passe, etape(g))


def essai_telephone_oublie(g):
    """Sans action, le mode se termine, même si un téléphone reste relié."""
    L = preparer_lecteur(g, jouer=False)
    entrer(g)
    conf = L.configuration
    g.wifi.telephone = True
    demander(g)
    conf.inactif = 1.5
    conf.action()
    debut, i = time.monotonic(), 0
    while L.configuration is conf and time.monotonic() - debut < 5:
        try:
            if i % 4 == 3:                          # une application du téléphone, pas notre formulaire
                demander(g, "POST", "/", "a=1", {"Content-Type": "application/x-www-form-urlencoded"})
            else:
                demander(g, chemin=("/generate_204", "/", "/hotspot-detect.html")[i % 4])
        except (OSError, http.client.HTTPException, AttributeError, TypeError, ValueError):
            pass                                    # le mode vient de se terminer
        i += 1
        time.sleep(0.15)
    duree = time.monotonic() - debut
    g.verifier("Sans action : le mode se termine, même si un téléphone relié continue ses demandes", 1.3 < duree < 3 and i > 4,
               f"{duree:.1f} s pour une limite de 1.5 s, {i} demandes")
    recommencer(g)
    conf = L.configuration
    demander(g)
    conf.inactif = 2.0
    conf.action()
    time.sleep(1.4)
    envoyer(g, reseau=numero(g, "Hôtel"), mdp="court")
    time.sleep(1.2)
    g.verifier("Un formulaire envoyé, même faux, compte comme une action", L.configuration is conf and etape(g) == "code")


def essai_retour_rapide(g):
    """Y pendant la recherche, puis retour avant qu'elle soit finie : l'ancien mode n'éteint pas le nouveau Wi-Fi."""
    L = preparer_lecteur(g, jouer=False)
    g.wifi.duree_recherche = 7.5
    entrer(g, attendre_code=False)
    attendre(lambda: g.wifi.ordre == ["chercher"], 2)
    time.sleep(0.1)
    g.wifi.duree_recherche = 0.1
    g.appui("Y")
    revenu = L.ecran == "playlists"
    entrer(g, attendre_code=False)
    libre = threading.Event()
    L.q.put(("appel", libre.set))
    g.verifier("Y pendant la recherche, puis retour : le lecteur répond tout de suite", revenu and libre.wait(0.5) and L.ecran == "config")
    vu = attendre(lambda: etape(g) == "code", 6)
    time.sleep(2.6)                                 # l'ancienne recherche est finie depuis longtemps
    g.verifier("Y pendant la recherche, puis retour : le Wi-Fi du nouveau mode reste allumé", vu and etape(g) == "code"
               and g.wifi.point and g.wifi.ordre == ["chercher", "chercher", "ouvrir"], list(g.wifi.ordre))
    g.appui("Y")


def essai_modes_enchaines(g):
    """Le mode seul, sans le lecteur : un seul à la fois se sert du Wi-Fi."""
    w, fins, modes = Wifi(), [], []

    def nouveau():
        modes.append(configuration.Configuration(w, lambda: True, fins.append))
        modes[-1].demarrer()
        return modes[-1]

    w.duree_recherche = 1.5
    a = nouveau()
    attendre(lambda: "chercher" in w.ordre, 2)
    time.sleep(0.1)
    w.duree_recherche = 0.1
    a.quitter()
    b = nouveau()
    b.quitter()                                     # quitté pendant qu'il attend la fin du premier
    c = nouveau()
    attendre(lambda: c.etape == "code", 4)
    time.sleep(1.6)
    g.verifier("Trois entrées rapides : seule la dernière garde le Wi-Fi", c.etape == "code" and w.point
               and w.point[0] == c._nom and fins == [False, False] and w.ordre.count("ouvrir") == 1, list(w.ordre))
    c.quitter()
    attendre(lambda: len(fins) == 3, 2)
    w.ordre, w.duree_ouverture = [], 1.0            # sur le Pi, le Wi-Fi peut mettre 20 s à s'allumer
    a = nouveau()
    attendre(lambda: "ouvrir" in w.ordre, 2)
    time.sleep(0.1)
    w.duree_ouverture = 0.1
    a.quitter()
    b = nouveau()
    attendre(lambda: b.etape == "code", 4)
    time.sleep(1.2)
    g.verifier("Y pendant que le Wi-Fi s'allume, puis retour : le nouveau Wi-Fi reste allumé", b.etape == "code" and w.point
               and w.point[0] == b._nom, list(w.ordre))
    b.quitter()
    g.verifier("À la fin, le Wi-Fi du lecteur est éteint", attendre(lambda: len(fins) == 5, 2) and w.point is None)


def essai_erreurs(g):
    L = preparer_lecteur(g)
    for nom, message in (("chercher", "la recherche"), ("ouvrir_point", "la création du Wi-Fi du lecteur"), ("essayer", "l'essai")):
        original = getattr(g.wifi, nom)

        def panne(*a, **k):
            raise ErreurWifi("panne inventée")
        entrer(g, attendre_code=False) if nom != "essayer" else entrer(g)
        setattr(g.wifi, nom, panne)
        if nom == "chercher":                       # la première recherche a déjà commencé : on recommence
            g.appui("Y")
            entrer(g, attendre_code=False)
        if nom == "essayer":
            envoyer(g, reseau=numero(g, "Hôtel"), mdp=SECRET)
        croix = attendre(lambda: etape(g) == "refuse", 5) and L.configuration.message
        sorti = attendre(lambda: L.ecran == "lecture", 4)
        g.verifier(f"Panne pendant {message} : une croix, puis l'écran d'avant, Wi-Fi du lecteur éteint",
                   croix == "Wi-Fi indisponible" and sorti and g.wifi.point is None, croix)
        setattr(g.wifi, nom, original)


def essai_au_repos(g):
    p = FauxPodcast("wifi", "Podcast lent")
    p.ajouter(1, taille=200000, lent=12.0)
    p.publier()
    L = preparer_lecteur(g, jouer=False, veille_sans_musique=6.5 / 60, podcasts=[p.url], episodes_par_podcast=3)
    attendre(lambda: L.podcasts.occupe, 2)
    g.ouvrir_playlist(0)
    g.appui("X", apres=0)                           # Spotify joue
    attendre(lambda: L.etat.get("status") == "playing")
    titre = g.titre_spotify()
    entrer(g)
    g.verifier("Spotify se met en pause, le téléchargement de podcast s'arrête",
               L.soloist.status == "paused" and attendre(lambda: not L.podcasts.occupe, 3))
    L.soloist.jouer_ailleurs(SPOTIFY, 2)            # un parent lance la musique depuis son téléphone
    pause = attendre(lambda: L.soloist.status == "paused", 3)
    g.dans_la_boucle(lambda: (L.etat.__setitem__("status", "playing"), setattr(L, "pause_demandee", False)))
    L.soloist.pause_ailleurs()                      # Spotify s'arrête faute de réseau
    g.dans_la_boucle(lambda: setattr(L, "dernier_appui", time.monotonic() - 3000))
    time.sleep(1.0)
    g.verifier("Rien ne joue, pas de passage aux fichiers hors ligne, pas de veille, écran toujours allumé",
               pause and L.ecran == "config" and L.allume and L.sel_playlist == 0)
    lus = p.serveur.compte(p.chemin_flux)
    p.serveur.route(p.episodes[0]["chemin"], corps=p.episodes[0]["corps"], type="audio/mpeg")
    L.cfg["veille_sans_musique"] = 30
    time.sleep(0.8)
    suspendu = p.serveur.compte(p.chemin_flux) == lus
    g.appui("Y")
    fini = attendre(lambda: any(pl["nom"] == "Podcast lent" for pl in g.liste()), 8)
    g.verifier("Podcasts suspendus pendant le mode, repris après", suspendu and fini)
    g.verifier("Aucun titre passé", titre and not [e for e in L.signaux.evenements if e["signal"] == "passe"])
    g.verifier("À la sortie : l'écran d'avant (Lecture), la musique en pause", L.ecran == "lecture" and L.soloist.status == "paused")


def essai_veille(g):
    L = preparer_lecteur(g)
    g.dans_la_boucle(L._mettre_en_veille)
    for nom in ("X", "Y"):
        L.evenement_bouton(nom, True)
    time.sleep(5.6)
    for nom in ("X", "Y"):
        L.evenement_bouton(nom, False)
    time.sleep(0.3)
    g.verifier("X et Y pendant la veille : réveil seulement (Y 2 s), pas de mode configuration",
               L.ecran == "lecture" and L.configuration is None and "chercher" not in g.wifi.ordre)


# Sécurité

def essai_page(g):
    L = preparer_lecteur(g, jouer=False)
    g.wifi.reseaux += [Reseau(b'"><script>alert(1)</script>', 90), Reseau(b"ligne\r\nX: 1", 80), Reseau(b"@NONCE@", 70)]
    entrer(g)
    code, entetes, texte = demander(g)
    g.verifier("Noms de réseaux toujours protégés dans la page", "<script>alert" not in texte and "&lt;script&gt;alert" in texte
               and "Café &amp; Thé &lt;Gare&gt;" in texte and texte.count("<script") == 1)
    csp = entetes.get("Content-Security-Policy", "")
    g.verifier("La page n'accepte aucun autre script et n'est pas gardée en mémoire", "default-src 'none'" in csp
               and "unsafe" not in csp and entetes["Cache-Control"] == "no-store" and csp.count("nonce-") == 2)
    g.verifier("Aucun autre site ne peut afficher la page (sauf le simulateur, sur le Mac)",
               wifi.Point("10.42.0.1", 80, "wlan0").cadre == "'none'"
               and csp.endswith("frame-ancestors http://127.0.0.1:* http://localhost:*"), csp)
    code, entetes, _ = demander(g, chemin="/generate_204?x=1")
    g.verifier("Toute autre adresse renvoie à la page (elle s'ouvre seule sur le téléphone)",
               code == 302 and entetes["Location"] == L.configuration.adresse_page)
    erreurs = {
        "sans choix": dict(mdp=SECRET), "numéro inconnu": dict(reseau="99", mdp=SECRET), "numéro abîmé": dict(reseau="²", mdp=SECRET),
        "réseau d'entreprise": dict(reseau=numero(g, "Bureau"), mdp=SECRET), "mot de passe absent": dict(reseau=numero(g, "Hôtel")),
        "mot de passe court": dict(reseau=numero(g, "Hôtel"), mdp="court7!"), "mot de passe long": dict(reseau=numero(g, "Hôtel"), mdp="a" * 64),
        "accent": dict(reseau=numero(g, "Hôtel"), mdp="mot de passé"), "retour à la ligne": dict(reseau=numero(g, "Hôtel"), mdp="abcdefgh\nij"),
        "nom vide": dict(reseau="autre", nom="  ", mdp=SECRET), "nom trop long": dict(reseau="autre", nom="é" * 17, mdp=SECRET)}
    rates = []
    for nom, champs in erreurs.items():
        code, _, texte = envoyer(g, **champs)
        if code != 200 or 'class="erreur"' not in texte or SECRET in texte or etape(g) != "code":
            rates.append(nom)
    g.verifier(f"Formulaire faux : un message clair, rien n'est essayé ({len(erreurs)} cas)", not rates and not g.wifi.recus, rates)
    _, _, texte = envoyer(g, jeton="faux", reseau=numero(g, "Hôtel"), mdp=SECRET)
    code, _, _ = demander(g, "POST", "/", "a" * 5000)
    g.verifier("Formulaire venu d'ailleurs ou trop gros : refusé", "a expiré" in texte and code == 413 and not g.wifi.recus)
    _, _, texte = envoyer(g, reseau="autre", nom='<b>"piège', mdp="court")
    g.verifier("Nom tapé réaffiché sans danger", '<b>"piège' not in texte and "&lt;b&gt;&quot;piège" in texte)
    _, _, texte = envoyer(g, reseau="autre", nom="<i>Zoé</i> 🏕️", mdp=SECRET)
    attendre(lambda: etape(g) == "accepte", 5)
    g.verifier("Accents, emojis et signes : le nom exact est essayé, et protégé dans la page",
               g.wifi.recus == [("<i>Zoé</i> 🏕️".encode(), SECRET, True)] and "&lt;i&gt;Zoé" in texte and "<i>Zoé" not in texte)
    etat = str(L.resume())
    point = g.wifi.points[0]
    g.verifier("/etat ne contient ni mot de passe, ni nom de réseau", SECRET not in etat and "Zoé" not in etat
               and point[1] not in etat and point[0] not in etat)
    tout = "\n".join(MESSAGES)
    secrets_vus = [s for s in (SECRET, point[1], "Zoé", "Hôtel de la Plage") if s in tout]
    g.verifier("Aucun message n'écrit un mot de passe ou un nom de réseau", not secrets_vus and "réseau accepté" in tout, secrets_vus)


def essai_noms_et_codes(g):
    noms = [Reseau(b).nom for b in (b"\xff\xfe", b"a\r\nb\x00\x1b[2J", "x\u202egnp".encode(), "Tente 🏕️".encode())]
    g.verifier("Noms abîmés ou piégés : sans caractère de contrôle ni sens inversé", noms[0] == "\ufffd\ufffd"
               and not any(ord(c) < 32 or c == "\u202e" for n in noms for c in n) and "🏕️" in noms[3], noms)
    vus = [Reseau(b"", 90), Reseau(b"\0\0", 80), Reseau(b"A", 20), Reseau(b"A", 60), Reseau(b"B", 40)]
    g.verifier("Liste : noms cachés retirés, un seul par nom, le plus fort d'abord",
               [(r.ssid, r.force) for r in meilleurs(vus)] == [(b"A", 60), (b"B", 40)])
    visibles = [Reseau("iPhone d\u2019Élodie".encode(), 50), Reseau(b"Libre", 40, OUVERT), Reseau(b"Pro", 30, ENTREPRISE)]
    trouve = retrouver(Reseau(b"iphone d'elodie", tape=True), visibles)
    g.verifier("Nom tapé à peu près (majuscules, accents, apostrophe) : le vrai réseau est retrouvé", trouve is visibles[0])
    g.verifier("Un réseau sans mot de passe doit être tapé exactement ; un réseau d'entreprise n'est jamais choisi",
               retrouver(Reseau(b"libre", 0, OUVERT, tape=True), visibles) is None and retrouver(Reseau(b"libre", tape=True), visibles) is None
               and retrouver(Reseau(b"Pro", tape=True), visibles) is None)
    # Empreintes de codes identiques à ceux de la bibliothèque segno 1.6.6 (vérifiés le 23/12/2026)
    faux = []
    for texte, attendu in EMPREINTES.items():
        code = codeqr.code_qr(texte)
        if hashlib.sha256("".join("01"[m] for ligne in code for m in ligne).encode()).hexdigest()[:16] != attendu:
            faux.append(len(texte))
    g.verifier("Codes QR identiques à ceux d'une bibliothèque de référence (6 tailles)", not faux and len(EMPREINTES) == 6, faux)
    if sys.platform == "darwin":                    # macOS sait lire un script sans rien installer
        scripts = {"simulateur": re.search(r"<script>(.*)</script>", simulateur.PAGE, re.S).group(1),
                   "téléphone": page_wifi.SCRIPT}
        abimes = [nom for nom, script in scripts.items() if subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", "function jamais() {" + script + "}"], capture_output=True).returncode]
        g.verifier("Les scripts des deux pages (simulateur, téléphone) sont lisibles", not abimes, abimes)
    g.verifier("Code QR du Wi-Fi : signes spéciaux protégés", codeqr.texte_wifi('a;b', 'c:d\\"') == 'WIFI:T:WPA;S:a\\;b;P:c\\:d\\\\\\";;')


_TEXTE = "WIFI:T:WPA;S:Lecteur-ABCD;P:abcdefgh2345;;http://10.42.0.1/ histoires et chansons du soir, 0123456789 abcdefghij"
EMPREINTES = {_TEXTE[:14]: "4382bc21f70cc521", _TEXTE[:26]: "b606966eb559e4fe", _TEXTE[:42]: "b2e13876fab42144",
              _TEXTE[:62]: "0694d41cc6b4a83b", _TEXTE[:84]: "8f6a888d231fb85e", _TEXTE[:106]: "a45bdd53bb03127b"}

GROUPES = [essai_accepte, essai_ecran, essai_refuse, essai_partage, essai_sans_internet, essai_quitter, essai_inactif,
           essai_telephone_relie, essai_telephone_oublie, essai_retour_rapide, essai_modes_enchaines,
           essai_erreurs, essai_au_repos, essai_veille, essai_page, essai_noms_et_codes]


def main():
    communs.preparer()
    noter = lambda *a, **k: MESSAGES.append(" ".join(map(str, a)))   # noqa: E731
    app.print = podcasts.print = wifi.print = configuration.print = page_wifi.print = noter
    podcasts.ATTENTE = 0.3
    configuration.ESSAI, configuration.ESSAI_TAPE = 2.0, 5.0        # 45 s et 2 min en vrai
    configuration.AFFICHER_ACCEPTE, configuration.AFFICHER_REFUSE = 1.2, 1.2
    configuration.AVANT_COUPURE = 0.4
    configuration.PAGE_SEULE = 1.5
    communs.serveur()
    sys.exit(communs.lancer(GROUPES))


if __name__ == "__main__":
    main()

"""Cœur du lecteur : écrans, boutons, protections et écoute hors ligne.

Le même code tourne sur le Mac (simulateur.py) et sur le Pi (pirate_audio.py). Seule la
« sortie » change : elle reçoit les images à afficher avec `afficher(image, allume)`.
Les boutons arrivent par `evenement_bouton(nom, appuye)`.

Boutons : A en haut à gauche, B en bas à gauche, X en haut à droite,
Y en bas à droite.
- Partout : A monte, B descend, X ouvre ou choisit, Y revient en arrière.
- Liste des titres : A ou B maintenu 1 s : j'aime ou je n'aime pas sur le titre
  sélectionné. Le même geste sur un titre qui a déjà cet avis le retire.
  B sur le dernier titre revient au premier, A sur le premier va au dernier.
- Écran Lecture : A plus fort, B moins fort (une barre de volume s'affiche 2 s),
  A maintenu 1 s : titre précédent, B maintenu 1 s : titre suivant,
  X pause ou lecture, Y retour à la liste.
- Écran éteint : le premier appui rallume seulement l'écran. Sur l'écran Lecture,
  un appui court sur A ou B rallume l'écran et change aussi le volume.
- Volume : elle le règle elle-même, de 0 au volume maximum des parents (100 % par
  défaut). Le même volume vaut pour Spotify et pour les fichiers.
- Y maintenu 3 s : veille. En veille, Y maintenu 2 s : rallumage.
- Veille automatique : 30 min sans musique ni appui, ou 2 h de musique sans appui
  (durées réglables). En veille : écran noir, son arrêté, Wi-Fi coupé (après la fin des
  téléchargements de podcasts, 30 min au plus).
- X et Y maintenus 5 s : mode configuration, pour ajouter un réseau Wi-Fi avec un téléphone
  (configuration.py). Y quitte, X change de code QR. La musique se met en pause.

Trois sources :
- « spotify » : les playlists autorisées, jouées par Soloist ;
- « local » : les fichiers du lecteur, joués sans Internet (joueur_local.py), dont les
  podcasts téléchargés automatiquement (podcasts.py) ;
- « radio » : un direct par Internet, joué par le même moteur que les fichiers. Pas de liste de titres, pas
  d'avis, pas de signaux. X l'arrête, et le reprend au direct. Un direct n'est jamais en pause : il est fermé.

Les parents changent les réglages dans un dépôt privé, et le lecteur y dépose son état
(echange.py). Un nouveau réglage ne coupe jamais le titre en cours ; seul un volume maximum
plus bas s'applique tout de suite. Ordre des playlists : celles de Spotify, les podcasts et les
radios, dans l'ordre des parents, puis les autres dossiers.
"""
import json
import queue
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config, reglages, rendu, reseau, spotify_web
from .bibliotheque import RAISON_AUTORISATION, Bibliotheque, charger_locales, nature_echec, raison_spotify
from .configuration import Configuration
from .echange import DERNIER_DEPOT, Echange, nom_etat
from .etat import AVIS_MAX, SIGNAUX_MAX, Etat
from .joueur_local import creer_joueur
from .podcasts import Podcasts, cle_flux
from .signaux import Signaux, calculer_suggestions
from .soloist import Soloist, creer_relance
from .wifi import creer_wifi

# Durées, en secondes
APPUI_LONG = 1.0          # écran Lecture : titre précédent ou suivant ; liste des titres : j'aime
REPETITION_DEBUT = 0.6    # A ou B maintenu sur l'écran des playlists : défilement
REPETITION_PAS = 0.25
LUNE_DEBUT = 0.8          # Y maintenu : la lune apparaît
LUNE_FIN = 3.0            # Y maintenu : veille
SOLEIL_DEBUT = 0.3        # en veille, Y maintenu : le soleil apparaît
REVEIL = 2.0              # en veille, Y maintenu : rallumage
CONFIGURATION = 5.0       # X et Y maintenus : mode configuration
AU_REPOS = ("veille", "config")   # sur ces écrans, rien ne joue et rien ne change tout seul
ECRAN_LECTURE = 20.0      # écran éteint après 20 s de musique sans appui
ECRAN_MENU = 300.0        # écran éteint après 5 min sans appui
DUREE_COEUR = 1.8
DUREE_TRISTE = 1.5
DUREE_VOLUME = 2.0        # la barre de volume reste 2 s après le dernier appui
PAS_VOLUME = 10           # un appui sur A ou B change le volume de 10 %
SUIVI_SELECTION = 10.0    # après « je n'aime pas », la sélection attend le titre suivant au plus 10 s
# Superpositions qui disparaissent seules, et leur durée (« _retire » : avis retiré, en gris)
DUREES_SUPERPOSITION = {"coeur": DUREE_COEUR, "coeur_retire": DUREE_COEUR,
                        "triste": DUREE_TRISTE, "triste_retire": DUREE_TRISTE,
                        "volume": DUREE_VOLUME}
RECHARGER_PLAYLISTS = 600.0
RELIRE_AU_RETOUR = 60.0       # quand Internet revient : playlists relues au plus une fois par minute
VERIFIER_AUTORISATION = 2.0   # sans autorisation de Spotify : on regarde si elle vient d'arriver
VERIFIER_INTERNET = 30.0
ARRET_PODCASTS = 60.0     # en veille, après l'attente maximale : temps laissé au téléchargement pour s'arrêter
PAUSE_EN_VEILLE = 1.0     # en veille, on redemande la pause à Soloist au plus une fois par seconde
# Veille automatique, en minutes (réglables dans local/lecteur.json)
VEILLE_SANS_MUSIQUE = 30
VEILLE_AVEC_MUSIQUE = 120
ATTENTE_PODCASTS = 30     # en veille, attente maximale de la fin des téléchargements avant de couper le Wi-Fi
SUIVI_LOCAL = 0.5         # on lit la position du fichier en cours toutes les 0,5 s
SUIVI_SIGNAUX = 0.5       # signaux d'écoute : on regarde le titre en cours toutes les 0,5 s
REPRISE_MIN = 360.0       # on retient la position des fichiers de plus de 6 min (histoires)
REPRISE_RECUL = 5.0       # à la reprise, on recule de 5 s pour retrouver le fil
SAUVER_POSITION = 10.0
# Radio : le direct ne vient pas, ou se coupe
RADIO_SILENCE = 10.0      # pas de son depuis ce temps : il est coupé
RADIO_FINI = 1.0          # le moteur dit que le direct est fini : on lui laisse au moins ce temps après l'ouverture
RADIO_ESSAIS = (2.0, 5.0, 10.0)     # attente avant chaque nouvel essai ; après le dernier, on renonce
RADIO_STABLE = 60.0       # après 1 min de son, le compte des essais repart de zéro
SPOTIFY_SUR = 60.0        # sans Spotify depuis 1 min : on le dit aux parents. Avant, il se connecte peut-être
# Internet est là, Soloist répond, mais il n'est pas connecté au compte Spotify : on le relance (Pi seulement)
SOLOIST_SEUL = 20.0       # il a d'abord ce temps pour se connecter seul
RELANCES = (60.0, 300.0, 900.0, 1800.0)     # attente après la 1re relance, la 2e, la 3e, puis toutes les autres
RELANCE_AVIS = 3          # à la 3e relance, on le dit aux parents, une seule fois
MEME_ERREUR = 3600.0      # la même erreur revenue dans l'heure n'est pas une nouvelle erreur
IMAGES_PAR_SECONDE = 8


class Lecteur:
    def __init__(self, sortie, cfg=None, wifi=None):
        # Réglages du fichier local, puis ceux reçus du dépôt privé (gardés pour les redémarrages)
        recus = reglages.charger(config.LOCAL)["valeurs"]
        self.cfg = {**(cfg or config.charger()), **recus}
        self.podcasts_recus = recus.get("podcasts")     # liste valide reçue des parents, ou None
        self._retenir_playlists(self.cfg["playlists"])
        self.sortie = sortie
        self.wifi = wifi or creer_wifi()
        self.q = queue.Queue()
        self._fin = threading.Event()
        self.taches = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tache")
        self.biblio = Bibliotheque(lambda: self.q.put(("redessiner",)))
        self.journal = config.LOCAL / "journal.jsonl"
        self.details_avis = {}          # titre -> {"nom", "moment"} de son dernier avis, pour les parents
        self.avis = self._lire_avis()   # titre -> "aime" ou "naime_pas" (le dernier avis compte)

        # Écran et navigation
        self.ecran = "chargement"
        self.allume = True
        self.dernier_appui = time.monotonic()
        self.derniere_musique = time.monotonic()  # dernier moment où la musique jouait (veille automatique)
        self.wifi_attente = None    # en veille : échéance de l'attente des podcasts avant de couper le Wi-Fi
        self.derniere_pause_veille = 0.0
        self.configuration = None   # mode configuration en cours
        self.ecran_avant = None     # écran à retrouver quand il se termine
        self.playlists = []
        self.dossiers = []          # tous les dossiers de musique, avec les podcasts retirés (cachés)
        self.erreurs_playlists = {} # playlist -> pourquoi elle n'a pas été lue, pour les parents
        self.sel_playlist = 0
        self.ouverte = 0
        self.sel_titre = 0
        # ("coeur", début), ("triste", début), avec « _retire » quand l'avis est retiré,
        # ("volume", début), ("lune", part), ("soleil", part)
        self.superposition = None
        self.suivi_selection = None # après « je n'aime pas » : (titre rejeté, playlist, échéance)

        # Boutons
        self.appuis = {}            # bouton -> moment de l'appui
        self.consommes = set()      # boutons dont l'action longue a déjà eu lieu
        self.reveil_ecran = set()   # boutons dont l'appui a seulement rallumé l'écran
        self.reveil_volume = set()  # A ou B sur l'écran Lecture éteint : rallume, et règle le volume si l'appui est court
        self.repetitions = {}       # bouton -> nombre de pas de défilement

        # Volume : le dernier qu'elle a choisi, gardé pour le redémarrage
        self.fichier_volume = config.LOCAL / "volume.json"
        self.volume = self._lire_volume()

        # Source en cours
        self.source = "spotify"
        self.pause_demandee = False # elle a mis Spotify en pause elle-même

        # Fichiers du lecteur (hors ligne)
        self.joueur = creer_joueur()
        self.local = None           # {"playlist", "index", "uri", "duree", "position", "joue"}
        self.sursis_local = None    # podcast retiré pendant l'écoute : une playlist avec ce seul épisode
        # Radio choisie : {"uri", "nom", "adresse", "joue": elle l'écoute, "son": le son sort, "essais",
        # "prochain": moment du prochain essai, "ouvert", "entendu", "depuis": moments}
        self.radio = None
        self.fichier_positions = config.LOCAL / "positions.json"
        self.positions = self._lire_positions()
        self.prochain_suivi = 0.0
        self.pannes_joueur = 0      # suivis de suite sans réponse du lecteur audio
        self.prochain_signal = 0.0

        # Signaux d'écoute (titres passés, écoutes complètes) : pour les parents seulement
        self.signaux = Signaux(config.LOCAL)
        self.derniere_sauvegarde = 0.0

        # Internet
        self.en_ligne = True
        self.hors_ligne_force = False   # simulateur : « couper Internet »
        self.prochaine_verification = 0.0
        self.internet_vu = False        # une vérification a réussi depuis la dernière coupure

        # Soloist et protections
        self.soloist_ok = False
        self.spotify_connecte = None    # Soloist connecté au compte Spotify (message auth_state) ; None : pas encore su
        self.sans_spotify_depuis = time.monotonic()     # dernier moment connecté, ou début d'une connexion
        self.relancer_soloist = creer_relance()     # None sur le Mac
        self.relances = 0               # relances de suite, sans connexion au compte
        self.prochaine_relance = 0.0
        self.relance_en_cours = False   # la commande de relance n'est pas finie
        self.etat = {}
        self.dernier_ok = None      # (playlist autorisée, titre) joués en dernier
        self.derniere_ecoute = -1e9 # dernier moment où sa musique Spotify jouait
        self.dernier_retour = 0.0
        self.silence_jusqua = 0.0   # pendant le contournement, on ne corrige pas le volume
        self.transition_jusqua = 0.0  # juste après un lancement, on ne juge pas la playlist
        self.prochain_chargement = 0.0
        self.sans_autorisation = None   # playlists pas lues faute d'autorisation : empreinte du jeton à ce moment
        self.prochaine_autorisation = 0.0
        self.lecture_ratee = False      # dernière lecture : une playlist au moins manque ou vient de sa copie
        self.retour_internet = None     # après une coupure : « attendu », puis « vu » jusqu'à la relecture
        self.prochaine_relecture = 0.0
        self.chargement_demande = 0     # numéro de la dernière lecture des playlists demandée
        self.chargement_recu = 0        # numéro de la dernière reçue
        self.playlists_attente = None   # nouvelles playlists des parents, pas encore appliquées
        self.sursis = None              # (playlist retirée, titre) : ce titre peut aller jusqu'au bout
        self.sursis_position = 0.0
        self.derniere_erreur = None     # {"texte", "depuis"}, pour les parents
        self.erreur_vue = 0.0

        self._sale = True
        self._derniere_image = 0.0
        self._etape_dessinee = None
        self.soloist = Soloist(self.cfg["soloist_ws"], lambda ev: self.q.put(("soloist", ev)))

        # Podcasts : téléchargés dans leur propre fil, pour ne jamais ralentir la lecture
        self.podcasts = Podcasts(
            self.cfg["dossier_musique"],
            lambda: (self.cfg.get("podcasts") or [], self.cfg.get("episodes_par_podcast", 20)),
            en_ligne=lambda: not self._hors_ligne(),
            proteges=self._proteges,
            apres_changement=lambda: self.q.put(("appel", self._recharger_playlists)),
            liste_recue=lambda: self.podcasts_recus,
            heure_sure=lambda: self.echange.heure_sure(),
            en_cours=lambda: self._demander(lambda: self.local["uri"] if self.local else ""))

        # Échange avec le dépôt privé, dans son propre fil. Sans clé, il ne fait rien.
        self.resume_parents = Etat(nom_etat(), config.RACINE, self.cfg["dossier_musique"])
        self.echange = Echange(
            config.LOCAL, nom_etat(), self.etat_pour_parents,
            appliquer=lambda recus: self.q.put(("appel", lambda: self._nouveaux_reglages(recus))),
            en_ligne=lambda: not self._hors_ligne(), en_place=self._reglages_en_place)
        self.depot_attente = None       # en veille : échéance du dernier dépôt avant de couper le Wi-Fi

    # Entrées

    def demarrer(self):
        threading.Thread(target=self._boucle, name="lecteur", daemon=True).start()
        self.podcasts.demarrer()
        self.echange.demarrer()

    def arreter(self):
        """Arrête la boucle, le fil des podcasts et celui du dépôt (fin d'un essai automatique)."""
        self._fin.set()
        self.podcasts.arreter()
        self.echange.arreter()

    def evenement_bouton(self, nom, appuye):
        self.q.put(("bouton", nom, appuye, time.monotonic()))

    def simuler_hors_ligne(self, hors_ligne):
        self.q.put(("simulation", bool(hors_ligne)))

    def signaler_erreur(self, texte):
        """Appelé par la sortie (écran ou boutons en panne) : pour les parents, texte fixe seulement."""
        self.q.put(("appel", lambda: self._noter_erreur(texte)))

    def resume(self):
        """Petit résumé de l'état, pour les essais automatiques et le simulateur."""
        try:
            lecture = self._vue_lecture()
        except Exception:   # l'état change dans l'autre fil : on réessaiera au prochain appel
            lecture = None
        en_cours = None
        if lecture:
            en_cours = {
                "nom": lecture["nom"],
                "position_s": round(lecture["position_ms"] / 1000, 1),
                "duree_s": round(lecture["duree_ms"] / 1000, 1),
                "en_pause": lecture["en_pause"],
                "direct": bool(lecture.get("direct")),
            }
        return {
            "ecran": self.ecran,
            "allume": self.allume,
            "source": self.source,
            "hors_ligne": self._hors_ligne(),
            "hors_ligne_simule": self.hors_ligne_force,
            "spotify_connecte": self.spotify_connecte,
            "playlists": [p["nom"] for p in self.playlists],
            "sel_playlist": self.sel_playlist,
            "ouverte": self.ouverte,
            "sel_titre": self.sel_titre,
            "local": self.local,
            "radio": {cle: self.radio[cle] for cle in ("nom", "joue", "son", "essais")} if self.radio else None,
            "en_cours": en_cours,
            "volume": self.volume,
            "veille": self.ecran == "veille",
            "wifi": self._etat_wifi(),
            "podcasts_en_cours": self.podcasts.occupe,
            "signaux": self._signaux_recents(),
            "suggestions": self._suggestions(),
            "configuration": self._etat_configuration(),
            "depot": self.echange.resume(),
        }

    def _etat_configuration(self):
        """Jamais de nom de réseau ni de mot de passe ici."""
        c = self.configuration
        return {"etape": c.etape, "page": c.adresse_page} if c else None

    def _etat_wifi(self):
        if not self.wifi.allume:
            return "coupé"
        if self.wifi_attente is not None:
            return "en attente des podcasts"
        if self.configuration:
            return "mode configuration"
        return "allumé" if self.wifi.connecte() else "connexion"

    # Boucle principale : tout l'état est modifié ici, dans un seul fil

    def _boucle(self):
        while not self._fin.is_set():
            try:
                ev = self.q.get(timeout=0.05)
            except queue.Empty:
                ev = None
            try:
                if ev:
                    self._traiter(ev)
                maintenant = time.monotonic()
                if maintenant >= self.prochain_chargement:
                    self.prochain_chargement = maintenant + RECHARGER_PLAYLISTS
                    self.chargement_demande += 1
                    self.taches.submit(self._charger_playlists, self.chargement_demande)
                if self.sans_autorisation and maintenant >= self.prochaine_autorisation:
                    self.prochaine_autorisation = maintenant + VERIFIER_AUTORISATION
                    if spotify_web.empreinte() != self.sans_autorisation:
                        self.sans_autorisation = None
                        self._recharger_playlists()
                self._relire_au_retour(maintenant)
                self._surveiller_soloist(maintenant)
                # Wi-Fi coupé (veille) ou pas encore reconnecté : inutile de chercher Internet.
                # Au réveil, on regarde dès que le Wi-Fi est revenu.
                if maintenant >= self.prochaine_verification and self.wifi.connecte():
                    self.prochaine_verification = maintenant + VERIFIER_INTERNET
                    self.taches.submit(lambda: self.q.put(("reseau", reseau.internet_disponible())))
                self._tick(maintenant)
                self._dessiner_si_besoin()
            except Exception as e:
                traceback.print_exc()
                self._noter_erreur(f"erreur interne ({type(e).__name__})")

    def _traiter(self, ev):
        genre = ev[0]
        if genre == "bouton":
            self._bouton(ev[1], ev[2], ev[3])
        elif genre == "soloist":
            self._soloist(ev[1])
        elif genre == "playlists":
            # Deux lectures peuvent finir dans le désordre : une plus ancienne ne remplace
            # jamais une plus récente (elle a lu les dossiers avant).
            if ev[2] > self.chargement_recu:
                self.chargement_recu = ev[2]
                self.erreurs_playlists, self.sans_autorisation = ev[3], ev[4]
                self.lecture_ratee = bool(ev[5] & {"coupure", "panne"})
                if "coupure" in ev[5] and not self.retour_internet:
                    self.retour_internet = "attendu"    # coupure trop courte pour la vérification
                self.dossiers = [p for p in ev[1] if p.get("source") == "local"]
                self._playlists_chargees([p for p in ev[1] if p.get("source") != "local"])
        elif genre == "reseau":
            if ev[1] != self.en_ligne:
                print("Internet :", "disponible" if ev[1] else "indisponible", flush=True)
                self.sans_spotify_depuis = time.monotonic()
            self.en_ligne = ev[1]
            self.internet_vu = not self._hors_ligne()
            if self.retour_internet == "attendu" and not self._hors_ligne():
                self.retour_internet = "vu"
        elif genre == "simulation":
            self._simulation_hors_ligne(ev[1])
        elif genre == "appel":
            ev[1]()
        elif genre == "lire":
            ev[1]()
            return                      # lecture seule : rien à redessiner
        self._sale = True

    def _charger_playlists(self, numero=0):
        resultat, erreurs, echecs = [], {}, set()
        empreinte = spotify_web.empreinte()
        for i, uri in enumerate(self.autorisees, 1):
            try:
                playlist = self.biblio.charger_playlist(uri)
                playlist["source"] = "spotify"
                echecs.add(playlist.pop("echec", None))
                resultat.append(playlist)
                if playlist.get("erreur"):
                    erreurs[uri] = playlist["erreur"]
            except Exception as e:
                print("Playlist non chargée :", uri, e, flush=True)
                erreurs[uri] = raison_spotify(e)
                echecs.add(nature_echec(e))
                self._noter_erreur(f"playlist n° {i} non chargée")
        # Autorisation absente ou expirée : le lecteur continue avec ce qu'il a, et guette la nouvelle.
        sans_autorisation = empreinte if RAISON_AUTORISATION in erreurs.values() else None
        if sans_autorisation:
            print("Pas d'autorisation de Spotify : lancer lecteur/spotify_web.py", flush=True)
            self._noter_erreur("pas d'autorisation de Spotify")
        try:
            resultat += charger_locales(Path(self.cfg["dossier_musique"]))
        except Exception as e:
            print("Musique du lecteur non lue :", e, flush=True)
        self.q.put(("playlists", resultat, numero, erreurs, sans_autorisation, echecs))

    def _recharger_playlists(self):
        """Les fichiers ont changé (nouvel épisode de podcast) : on relit les playlists."""
        self.prochain_chargement = 0.0

    def _relire_au_retour(self, t):
        """Internet revient après une lecture ratée des playlists : on les relit sans attendre
        l'heure. Si la dernière lecture était bonne, une coupure ne change rien."""
        if self._hors_ligne():
            self.retour_internet = "attendu"
        elif self.retour_internet == "vu" and self.chargement_recu >= self.chargement_demande:
            if not self.lecture_ratee:
                self.retour_internet = None
            elif t >= self.prochaine_relecture:
                print("Internet est revenu : playlists relues", flush=True)
                self.retour_internet, self.prochaine_relecture = None, t + RELIRE_AU_RETOUR
                self._recharger_playlists()

    def _playlists_chargees(self, spotify):
        """spotify : ses playlists Spotify. Les dossiers viennent de self.dossiers."""
        # Les listes peuvent changer pendant qu'elle écoute (nouvel épisode en haut de la liste,
        # nouveau dossier) : on garde la même playlist, le même titre sélectionné et le même
        # titre en cours, retrouvés par leur adresse.
        def uri(liste, i):
            return liste[i]["uri"] if 0 <= i < len(liste) else None
        ancienne = self.playlists[self.ouverte] if 0 <= self.ouverte < len(self.playlists) else None
        sel_uri = uri(self.playlists, self.sel_playlist)
        titre_sel = uri(ancienne["titres"], self.sel_titre) if ancienne else None
        ecoutee = self._playlist_par_uri(self.local["playlist"]) if self.local else None
        self.playlists = playlists = [self._nommer(p) for p in spotify] + self._ranger_dossiers()
        n = len(playlists)
        idx = self._index_playlist(sel_uri)
        self.sel_playlist = idx if idx is not None else min(self.sel_playlist, max(0, n - 1))
        self._oublier_radio_retiree()
        idx = self._index_playlist(ancienne["uri"]) if ancienne else None
        self.ouverte = idx if idx is not None else min(self.ouverte, max(0, n - 1))
        if ancienne and idx is None:
            # La playlist ouverte n'existe plus : retour aux playlists, pas aux titres d'une autre.
            if self.ecran == "titres":
                self.ecran = "playlists"
            elif self.ecran == "config" and self.ecran_avant == "titres":
                self.ecran_avant = "playlists"
        if self.ecran == "titres" and n:
            titres = playlists[self.ouverte]["titres"]
            idx = next((i for i, t in enumerate(titres) if t["uri"] == titre_sel), None)
            self.sel_titre = idx if idx is not None else min(self.sel_titre, max(0, len(titres) - 1))
        if self.local:
            playlist = self._playlist_par_uri(self.local["playlist"])
            idx = next((i for i, t in enumerate(playlist["titres"]) if t["uri"] == self.local["uri"]),
                       None) if playlist else None
            if idx is not None:
                self.local["index"] = idx
                self.sursis_local = None        # podcast remis à temps : rien ne s'arrête
            elif not self.sursis_local and ecoutee and self._episode_cache(self.local["uri"]):
                print("Podcast retiré pendant l'écoute : l'épisode va jusqu'au bout", flush=True)
                self.sursis_local = {**ecoutee, "titres": [
                    t for t in ecoutee["titres"] if t["uri"] == self.local["uri"]]}
                self.local["index"] = 0
        if self.ecran == "chargement":
            idx = self._index_playlist(self._uri_en_cours())
            if idx is not None:
                self.sel_playlist = idx
            self.ecran = "lecture" if idx is not None and self._joue() else "playlists"

    # Réglages reçus des parents (dépôt privé)

    def _nouveaux_reglages(self, recus):
        """Appelé dans le fil du lecteur. Les playlists attendent la fin d'un lancement en
        cours : Spotify n'a pas encore dit quel titre joue."""
        change = sorted(cle for cle, valeur in recus.items() if self.cfg.get(cle) != valeur)
        if change:
            print("Nouveaux réglages :", ", ".join(change), flush=True)
        self.playlists_attente = recus.get("playlists")
        self.cfg.update({cle: valeur for cle, valeur in recus.items() if cle != "playlists"})
        self.podcasts_recus = recus.get("podcasts")
        if {"podcasts", "radios"} & set(change) and self.ecran != "chargement":
            # Retiré, remis, renommé ou déplacé : visible tout de suite. Un nouveau podcast arrive après
            # son téléchargement.
            self._playlists_chargees([p for p in self.playlists if p.get("source") not in ("local", "radio")])
        if self.volume > self._volume_max():
            self.volume = self._volume_max()
            if self.fichier_volume.exists():
                self._ecrire_volume()
            self._appliquer_volume()

    def _retenir_playlists(self, playlists):
        """playlists : des adresses, ou {"adresse", "nom"} avec un nom choisi par les parents."""
        self.cfg["playlists"] = playlists
        self.autorisees = [p.get("adresse") if isinstance(p, dict) else p for p in playlists]
        self.noms = {p["adresse"]: p["nom"] for p in playlists if isinstance(p, dict) and p.get("nom")}

    def _nommer(self, playlist):
        """Le nom affiché : celui des parents, sinon celui de Spotify."""
        nom = playlist.get("nom_origine", playlist["nom"])
        return {**playlist, "nom_origine": nom, "nom": self.noms.get(playlist["uri"]) or nom}

    def _ranger_dossiers(self):
        """Les podcasts dans l'ordre des parents et avec leur nom, les radios, puis les autres dossiers. Un
        podcast retiré disparaît, mais les fichiers ajoutés par les parents dans son dossier restent."""
        podcasts = self.cfg.get("podcasts") or []
        rangs = {cle_flux(p): i for i, p in reversed(list(enumerate(podcasts)))}
        noms = {cle_flux(p): p["nom"] for p in podcasts if isinstance(p, dict) and p.get("nom")}
        choisis, autres = [], []
        for dossier in self.dossiers:
            infos = dossier.get("podcast")
            cle = cle_flux(infos["flux"]) if infos else None
            if cle in rangs:
                nom = noms.get(cle) or infos["titre"] or dossier["nom"]
                titres = [{**t, "artistes": nom} for t in dossier["titres"]]
                choisis.append((rangs[cle], {**dossier, "nom_origine": dossier["nom"], "nom": nom, "titres": titres}))
            elif infos and (self.podcasts_recus is not None or infos["retire"]):
                titres = [t for t in dossier["titres"] if not t["episode"]]
                if titres:
                    autres.append({**dossier, "titres": titres})
            else:
                autres.append(dossier)
        return [p for _, p in sorted(choisis, key=lambda x: x[0])] + self._radios() + autres

    def _radios(self):
        """Les radios des parents : des lignes de la liste, sans titres."""
        return [{"uri": "radio:" + r["adresse"], "nom": r["nom"], "adresse": r["adresse"], "titres": [],
                 "source": "radio"} for r in self.cfg.get("radios") or []]

    def _episode_cache(self, uri):
        """Ce fichier est encore là, mais son podcast a été retiré."""
        return any(t["uri"] == uri and t["episode"] for d in self.dossiers for t in d["titres"])

    def _appliquer_playlists(self, t):
        if self.playlists_attente is None or t < self.transition_jusqua:
            return
        demandees, self.playlists_attente = self.playlists_attente, None
        if demandees == self.cfg["playlists"]:
            return
        anciennes = self.autorisees
        self._retenir_playlists(demandees)
        nouvelles = self.autorisees
        contexte, titre = self._contexte(), self._item_uri()
        if contexte in nouvelles:
            self.sursis = None              # playlist remise à temps : rien ne s'arrête
        elif contexte in anciennes and titre and self.source == "spotify":
            print("Playlist retirée pendant l'écoute : le titre va jusqu'au bout", flush=True)
            self.sursis, self.sursis_position = (contexte, titre), 0.0
        if self.dernier_ok and self.dernier_ok[0] not in nouvelles:
            self.dernier_ok = None
        # Les retirées disparaissent tout de suite ; les nouvelles arrivent avec la relecture.
        # Une lecture demandée avant ce changement ne compte plus.
        self.chargement_recu = self.chargement_demande
        self.prochain_chargement = 0.0
        if self.ecran != "chargement":
            gardees = [self._playlist_par_uri(uri) for uri in nouvelles]
            self._playlists_chargees([p for p in gardees if p])
        self._sale = True

    def _autorise(self, contexte, titre):
        """Une playlist des parents, ou la fin du titre en cours d'une playlist retirée."""
        return contexte in self.autorisees or (self.sursis is not None and (contexte, titre) == self.sursis)

    def _suivre_sursis(self):
        """Playlist d'un seul titre : Spotify le recommence, sans changer de titre."""
        if not self.sursis or self._item_uri() != self.sursis[1]:
            return
        lecture = self._vue_lecture_spotify()
        if not lecture:
            return
        position, avant = lecture["position_ms"], self.sursis_position
        self.sursis_position = position
        if avant > lecture["duree_ms"] - 5000 and position < avant - 5000 and not lecture["en_pause"]:
            self._fin_sursis()

    def _fin_sursis(self):
        """Le dernier titre d'une playlist retirée est fini : la musique s'arrête, l'écran des
        playlists revient. Un écran éteint reste éteint ; ailleurs dans les listes, elle y reste."""
        print("Playlist retirée : titre fini -> pause", flush=True)
        self.sursis = None
        self.dernier_retour = time.monotonic()      # cette pause est la nôtre, pas une correction
        self.pause_demandee = True
        self.soloist.commande("pause")
        if self.ecran == "lecture":
            self.superposition = None
            self.ecran = "playlists"
        self._sale = True

    def _liste_locale(self):
        """La playlist du fichier en cours ; pour un podcast retiré, l'épisode en cours seulement."""
        return self.sursis_local or self._playlist_par_uri(self.local["playlist"])

    def _fin_sursis_local(self):
        """L'épisode d'un podcast retiré est fini (ou elle passe au suivant) : la musique s'arrête et
        l'écran des playlists revient, comme pour une playlist retirée."""
        print("Podcast retiré : épisode fini -> arrêt", flush=True)
        self._pause_locale()
        self.sursis_local = self.local = None
        self.source = "spotify"
        if self.ecran == "lecture":
            self.superposition = None
            self.ecran = "playlists"
        self._sale = True

    # État pour les parents

    def _contenu(self):
        """Ce que le lecteur a lu pour chaque playlist et chaque podcast des parents. « titres » ou
        « episodes » vaut None tant qu'il ne l'a pas lu."""
        playlists = []
        for uri in self.autorisees:
            p = self._playlist_par_uri(uri)
            playlists.append({"adresse": uri, "nom": p["nom"] if p else self.noms.get(uri),
                              "titres": len(p["titres"]) if p else None, "erreur": self.erreurs_playlists.get(uri)})
        lus = {cle_flux(p["podcast"]["flux"]): p for p in reversed(self.playlists) if p.get("podcast")}
        reglages_podcasts = {cle_flux(p): p for p in self.cfg.get("podcasts") or []}

        def nom(cle):
            regle = reglages_podcasts.get(cle)
            return lus[cle]["nom"] if cle in lus else regle.get("nom") if isinstance(regle, dict) else None
        podcasts = []
        for cle, podcast in reglages_podcasts.items():
            autre = self.podcasts.doublons.get(cle)
            podcasts.append({
                "flux": podcast["flux"] if isinstance(podcast, dict) else podcast, "nom": nom(cle),
                "episodes": sum(t["episode"] for t in lus[cle]["titres"]) if cle in lus else None,
                "erreur": f"même podcast que « {nom(autre) or 'un autre de la liste'} »" if autre
                else self.podcasts.erreurs.get(cle)})
        return {"playlists": playlists, "podcasts": podcasts}

    def _noter_erreur(self, texte):
        """Dernière erreur, pour les parents. Texte fixe seulement : le détail d'une erreur peut
        contenir un nom de dossier ou de réseau."""
        t = time.monotonic()
        derniere = self.derniere_erreur
        if not derniere or derniere["texte"] != texte or t - self.erreur_vue > MEME_ERREUR:
            self.derniere_erreur = {"texte": texte, "depuis": time.strftime("%Y-%m-%dT%H:%M")}
        self.erreur_vue = t

    def _instantane(self):
        """Ce que les parents verront, lu dans le fil du lecteur. Rien de long ici."""
        titre = self._titre_pour_signaux()
        lecture = {"titre": titre["uri"], "nom": titre["nom"], "playlist": titre["playlist"],
                   "etat": "lecture" if titre["joue"] else "pause", "source": self.source} if titre else None
        if self.source == "radio" and self.radio:       # jamais son adresse : elle peut contenir un code personnel
            lecture = {"titre": None, "nom": self._nom_radio(), "playlist": "En direct",
                       "etat": "lecture" if self.radio["joue"] else "pause", "source": "radio"}
        presents = self._presents()
        avis = []
        for uri in reversed(self.details_avis):
            if len(avis) >= AVIS_MAX:
                break
            avis.append({"titre": uri, "avis": self.avis[uri], **self.details_avis[uri],
                         "playlist": presents.get(uri, {}).get("playlist")})
        regles = {cle: self.cfg.get(cle, config.DEFAUT[cle]) for cle in reglages.ACCEPTES}
        return {
            "veille": self.ecran == "veille",
            "lecture": lecture,
            "volume": self.volume,
            "spotify": {"soloist": self.soloist_ok, "connecte": self._spotify_pour_parents()},
            "reglages": regles,
            "avis": avis,
            "signaux": [{**ev, "playlist": self._nom_actuel(ev, presents)} for ev in self.signaux.recents(SIGNAUX_MAX)],
            "erreur": self.derniere_erreur,
            "contenu": self._contenu(),
            "pret": self.ecran != "chargement",
        }, (list(self.signaux.evenements), dict(self.avis), presents)

    def _spotify_pour_parents(self):
        """True, False, ou None quand il ne le sait pas encore : démarrage, réveil, retour d'Internet."""
        if self.soloist_ok and self.spotify_connecte:
            return True
        return False if time.monotonic() - self.sans_spotify_depuis >= SPOTIFY_SUR else None

    def _reglages_en_place(self):
        """Appelé par le fil du dépôt : les réglages reçus sont-ils appliqués, et les playlists relues ?"""
        return self._demander(lambda: (
            self.playlists_attente is None and self.ecran != "chargement",
            self.chargement_recu >= self.chargement_demande and self.prochain_chargement > 0)) or (False, False)

    def _nom_actuel(self, ev, presents):
        """Un ancien signal garde le nom de sa playlist à ce moment-là : on donne celui affiché
        aujourd'hui, ou aucun si la playlist n'est plus là."""
        nom = ev.get("playlist")
        for p in self.playlists if nom else []:
            if nom in (p["nom"], p.get("nom_origine")):
                return p["nom"]
        return presents.get(ev.get("titre"), {}).get("playlist")

    def etat_pour_parents(self):
        """Appelé par un autre fil : l'état à déposer, ou None si le lecteur n'est pas prêt."""
        lu = self._demander(self._instantane)
        if lu is None:
            return None
        vu, ecoute = lu
        if not vu["pret"]:
            return None
        return self.resume_parents.construire(vu, calculer_suggestions(*ecoute), self.echange.refuses,
                                              self.echange.version)

    # Internet

    def _hors_ligne(self):
        """Sans Internet : coupure simulée, échec de la dernière vérification, ou Wi-Fi coupé
        (veille) ou pas encore reconnecté (juste après le réveil)."""
        return self.hors_ligne_force or not self.en_ligne or not self.wifi.connecte()

    def _disponible(self, playlist):
        """Les fichiers du lecteur sont toujours disponibles ; une radio demande Internet ; Spotify
        demande aussi Soloist, joignable et connecté au compte Spotify."""
        return playlist.get("source") == "local" or (not self._hors_ligne() and (
            playlist.get("source") == "radio" or self.soloist_ok and bool(self.spotify_connecte)))

    def _simulation_hors_ligne(self, hors_ligne):
        self.hors_ligne_force = hors_ligne
        self.sans_spotify_depuis = time.monotonic()
        print("Simulation :", "Internet coupé" if hors_ligne else "Internet rétabli", flush=True)
        if hors_ligne and self.source == "spotify" and self._en_lecture():
            # Sans Internet, Spotify finit par s'arrêter : on reproduit cet arrêt. Le passage
            # aux fichiers se fait ensuite, une seule fois, quand Soloist annonce l'arrêt
            # (dans _soloist), comme lors d'une vraie coupure.
            self.soloist.commande("pause")
        elif hors_ligne and self.source == "radio" and self.radio["joue"]:
            self.joueur.arreter()       # le direct se coupe ; _suivre_radio le voit, comme une vraie coupure

    def _basculer_hors_ligne(self):
        """Spotify s'est arrêté faute d'Internet : on propose sa musique hors ligne."""
        print("Spotify arrêté sans Internet : passage aux playlists du lecteur", flush=True)
        self.signaux.fin("hors_ligne")
        self._proposer_hors_ligne()

    def _proposer_hors_ligne(self):
        idx = next((i for i, p in enumerate(self.playlists) if p.get("source") == "local"), None)
        if idx is not None:
            self.sel_playlist = idx
        self.ecran = "playlists"
        self.superposition = None
        self.allume = True
        self.dernier_appui = time.monotonic()

    # Soloist

    def _soloist(self, ev):
        t = ev.get("type")
        if t == "_connecte":
            self.soloist_ok = True
            return
        if t == "_deconnecte":
            self.soloist_ok = False
            self.spotify_connecte = None
            return
        if t == "auth_state":
            # Envoyé par Soloist à la connexion : est-il connecté au compte Spotify ?
            self._connexion_spotify(bool(ev.get("logged_in")))
            return
        avant = self.etat.get("status")
        if t == "playback_state":
            for cle in ("status", "item", "context", "position", "volume", "is_active", "options"):
                if cle in ev:
                    self.etat[cle] = ev[cle]
        elif t == "track_changed":
            self.etat["item"] = ev.get("item")
        elif t == "playback_changed":
            self.etat["status"] = ev.get("status")
        elif t == "volume_changed":
            self.etat["volume"] = ev.get("volume")
        elif t == "device_changed":
            self.etat["is_active"] = ev.get("is_active")
        elif t == "context_changed":
            self.etat["context"] = ev.get("context")
        elif t == "options_changed":
            self.etat["options"] = ev.get("options")
        elif t == "position_sync":
            self.etat["position"] = ev.get("position")
        elif t == "error":
            print("Soloist :", ev.get("message"), flush=True)
            self._noter_erreur("Soloist a signalé une erreur")
            if ev.get("message") == "command requires authentication":
                self._connexion_spotify(False)
            return
        else:
            return
        # En veille et en mode configuration, le Wi-Fi est coupé exprès : ce n'est pas une coupure d'Internet, on ne
        # change ni l'écran ni la playlist du réveil.
        if (avant == "playing" and self.etat.get("status") != "playing" and self.source == "spotify"
                and self._hors_ligne() and not self.pause_demandee and self.ecran not in AU_REPOS):
            self._basculer_hors_ligne()
        self._proteger()

    def _connexion_spotify(self, connecte):
        """Sans connexion au compte Spotify, les playlists Spotify sont grisées, comme sans Internet."""
        if connecte != self.spotify_connecte:
            print("Soloist :", "connecté au compte Spotify" if connecte else
                  f"pas connecté au compte Spotify (choisir « {self.cfg['nom_appareil']} » "
                  "dans l'application Spotify)", flush=True)
        self.spotify_connecte = connecte

    def _surveiller_soloist(self, t):
        """Relance Soloist quand Internet est là et qu'il reste sans compte Spotify, de moins en moins
        souvent. Soloist qui ne répond pas n'est pas relancé ici : systemd s'en occupe."""
        if not self.relancer_soloist:
            return
        if self._hors_ligne():
            self.internet_vu = False
        if self.spotify_connecte or not self.internet_vu:
            self.relances, self.prochaine_relance = 0, t + SOLOIST_SEUL
        elif self.spotify_connecte is None or not self.soloist_ok or self.relance_en_cours or self.ecran in AU_REPOS:
            # Il démarre, il ne répond pas, sa relance n'est pas finie, ou le lecteur est au repos : ensuite,
            # il aura encore son temps.
            self.prochaine_relance = max(self.prochaine_relance, t + SOLOIST_SEUL)
        elif t >= self.prochaine_relance:
            attente = RELANCES[min(self.relances, len(RELANCES) - 1)]
            self.relances += 1
            self.prochaine_relance = t + attente
            print("Soloist : toujours pas connecté au compte Spotify, avec Internet. Relance n° "
                  f"{self.relances}, la suivante dans {attente / 60:.0f} min s'il le faut", flush=True)
            if self.relances == RELANCE_AVIS:
                self._noter_erreur("Spotify ne se connecte pas, même après plusieurs relances")
            self.relance_en_cours = True    # avant de démarrer le fil : jamais deux relances à la fois
            threading.Thread(target=self._relancer_soloist, name="relance", daemon=True).start()

    def _relancer_soloist(self):
        try:
            probleme = self.relancer_soloist()
        except Exception as e:
            probleme = type(e).__name__
        finally:
            self.relance_en_cours = False   # toujours, sinon plus aucune relance
        if probleme:
            print("Soloist : relance impossible :", probleme, flush=True)

    def _proteger(self):
        """Seulement les playlists autorisées, au volume qu'elle a choisi. En veille et en mode
        configuration, rien."""
        if not self.etat.get("is_active"):
            return
        maintenant = time.monotonic()
        if self.ecran in AU_REPOS:
            # En veille, rien ne joue : ni sa playlist lancée depuis le téléphone d'un parent,
            # ni un autre contenu. On met en pause, sans jamais relancer sa musique.
            if self.etat.get("status") == "playing" and maintenant - self.derniere_pause_veille > PAUSE_EN_VEILLE:
                print("Lecteur au repos : Spotify a démarré -> pause", flush=True)
                self.derniere_pause_veille = maintenant
                self.pause_demandee = True
                self.soloist.commande("pause")
            return
        if maintenant > self.silence_jusqua:
            # Un autre appareil (le téléphone d'un parent) a changé le volume : on remet le sien.
            volume = self.etat.get("volume")
            if volume is not None and volume != self.volume:
                self.soloist.commande("set_volume", volume=self.volume)
        if self.source in ("local", "radio"):
            # Elle écoute les fichiers du lecteur ou la radio : Spotify ne doit pas jouer en même temps.
            if self.etat.get("status") == "playing" and maintenant > self.transition_jusqua:
                print("Spotify a démarré pendant l'écoute hors ligne ou la radio -> pause", flush=True)
                self.soloist.commande("pause")
            return
        contexte = self._contexte()
        titre = self._item_uri()
        if contexte in self.autorisees:
            # Le titre peut changer juste avant la playlist : on ne garde que les titres connus.
            if titre and self._titre_connu(contexte, titre):
                self.dernier_ok = (contexte, titre)
            if self.etat.get("status") == "playing":
                self.derniere_ecoute = maintenant
            options = self.etat.get("options") or {}
            if options.get("shuffle"):
                self.soloist.commande("set_shuffle", enabled=False)
            if options and options.get("repeat") != "context":
                self.soloist.commande("set_repeat_context", enabled=True)
        elif self.sursis and contexte == self.sursis[0]:
            # Playlist retirée pendant l'écoute : ce titre va jusqu'au bout, pas le suivant.
            if titre == self.sursis[1]:
                if self.etat.get("status") == "playing":
                    self.derniere_ecoute = maintenant
            elif titre:
                self._fin_sursis()
        elif maintenant < self.transition_jusqua:
            # Le lecteur vient de lancer sa musique : Spotify change le titre puis la playlist,
            # et l'état est mélangé pendant un instant. On attend la fin du changement.
            pass
        elif (contexte or titre) and maintenant - self.dernier_retour > 3:
            self.dernier_retour = maintenant
            self.sursis = None
            elle_ecoutait = maintenant - self.derniere_ecoute < 15
            print("Contenu non autorisé :", contexte or titre,
                  "-> retour à sa musique" if elle_ecoutait else "-> pause", flush=True)
            self.soloist.commande("pause")
            if self.dernier_ok and elle_ecoutait:
                self.signaux.action("protection")   # ce n'est pas elle qui change de titre
                self._jouer(*self.dernier_ok)

    def _titre_connu(self, contexte, titre):
        playlist = self._playlist_par_uri(contexte)
        return playlist is None or any(t["uri"] == titre for t in playlist["titres"])

    def _jouer(self, contexte, titre_uri=None):
        """Démarre une playlist Spotify à un titre précis : API Web d'abord, contournement sinon."""
        self._pause_locale()
        self._fermer_radio()
        self.radio = None
        self.sursis = None              # elle a choisi autre chose
        self.source = "spotify"
        self.pause_demandee = False
        self.transition_jusqua = time.monotonic() + 4.0

        def tache():
            ok = False
            try:
                ok = self.biblio.demarrer(self.cfg["nom_appareil"], contexte, titre_uri)
            except Exception as e:
                print("API Web :", e, flush=True)
            if not ok:
                print("API Web indisponible : contournement par sauts de titres", flush=True)
                self._jouer_secours(contexte, titre_uri)
        self.taches.submit(tache)

    def _jouer_secours(self, contexte, titre_uri):
        """Sans l'API Web : démarrer en silence, sauter jusqu'au titre, remettre le son."""
        playlist = self._playlist_par_uri(contexte)
        rang = 0
        if playlist and titre_uri:
            rang = next((i for i, t in enumerate(playlist["titres"]) if t["uri"] == titre_uri), 0)
        self.transition_jusqua = time.monotonic() + 3.0 + 0.2 * rang
        if rang:
            self.silence_jusqua = time.monotonic() + 2.0 + 0.2 * rang
            self.soloist.commande("set_volume", volume=0)
        self.soloist.commande("play", uri=contexte)
        if rang:
            time.sleep(1.0)
            for _ in range(rang):
                self.soloist.commande("skip_next")
                time.sleep(0.15)
            self.soloist.commande("set_volume", volume=self.volume)

    # Fichiers du lecteur (hors ligne)

    def _jouer_local(self, idx_playlist, idx_titre, reprendre=True):
        """Joue un fichier. Ne change pas d'écran : quand un titre en suit un autre tout
        seul, elle peut être en train de parcourir les listes. Renvoie False si rien ne joue."""
        if not self.joueur:
            print("Pas de lecteur audio pour les fichiers", flush=True)
            return False
        playlist = self.playlists[idx_playlist]
        titre = playlist["titres"][idx_titre]
        if self.etat.get("is_active") and self.etat.get("status") == "playing":
            self.soloist.commande("pause")
        self._sauver_position(forcer=True)
        self._fermer_radio()
        position = 0.0
        if reprendre:
            sauvee = self.positions.get(titre["uri"], 0.0)
            if sauvee > 2 * REPRISE_RECUL:
                position = sauvee - REPRISE_RECUL
        duree = self.joueur.ouvrir(titre["chemin"], position, self.volume / 100)
        if duree is None:
            print("Fichier illisible :", titre["chemin"], flush=True)
            self._noter_erreur(f"fichier illisible : {titre['nom']}")
            return False
        self.joueur.jouer()
        self.sursis = self.sursis_local = self.radio = None     # elle a choisi autre chose
        self.source = "local"
        self.local = {"playlist": playlist["uri"], "index": idx_titre, "uri": titre["uri"],
                      "duree": duree, "position": position, "joue": True}
        self.prochain_suivi = time.monotonic() + SUIVI_LOCAL
        return True

    def _pause_locale(self):
        if self.local and self.local["joue"] and self.joueur:
            self.joueur.pause()
            self.local["joue"] = False
            # Position exacte au moment de la pause (celle du suivi peut avoir 0,5 s de retard),
            # pour qu'une longue histoire reprenne au bon endroit.
            etat = self.joueur.etat()
            if etat and etat.get("position") is not None:
                self.local["position"] = etat["position"]
            self._sauver_position(forcer=True)

    def _basculer_pause_locale(self):
        if not self.local:
            return
        if self.local["joue"]:
            self._pause_locale()
        else:
            if self.etat.get("is_active") and self.etat.get("status") == "playing":
                self.soloist.commande("pause")
            self.joueur.jouer()
            self.local["joue"] = True
            self.prochain_suivi = time.monotonic() + SUIVI_LOCAL

    def _sauter_local(self, pas):
        if self.local and self.sursis_local:
            if pas > 0:
                self._fin_sursis_local()
            else:
                self.joueur.aller(0)
                self.local["position"] = 0.0
            return
        playlist = self._playlist_par_uri(self.local["playlist"]) if self.local else None
        if not playlist or not playlist["titres"]:
            return
        if pas < 0 and self.local["position"] > 3:
            self.joueur.aller(0)   # comme un lecteur CD : d'abord le début du titre
            self.local["position"] = 0.0
            return
        n = len(playlist["titres"])
        self._jouer_local(self.playlists.index(playlist), (self.local["index"] + pas) % n)

    def _suivre_local(self, t):
        if self.source != "local" or not self.local or not self.joueur or t < self.prochain_suivi:
            return
        self.prochain_suivi = t + SUIVI_LOCAL
        etat = self.joueur.etat()
        if etat is None:
            self._relancer_local()
            return
        self.pannes_joueur = 0
        self.local["position"] = etat["position"]
        self.local["duree"] = etat["duree"] or self.local["duree"]
        if self.local["joue"] and not etat["joue"]:
            # Il devait jouer et il s'est arrêté : le fichier est fini, on passe au suivant.
            # La fin du titre compte comme entendue. Le lecteur audio du Mac annonce la position 0
            # à la fin : on donne la durée. (Un arrêt au milieu du fichier serait vu comme un saut.)
            titre = self._titre_pour_signaux()
            self.signaux.suivre(dict(titre, position=titre["duree"]), t)
            self.positions.pop(self.local["uri"], None)
            self._ecrire_positions()
            self.local["position"] = 0.0
            self._sauter_local(1)
        elif etat["joue"]:
            self._sauver_position()
        self._sale = True

    def _relancer_local(self):
        """Le lecteur audio ne répond plus alors qu'il devait jouer (il s'est arrêté tout seul) :
        on rouvre le fichier au même endroit. Après 3 essais, on se met en pause."""
        if not self.local["joue"]:
            return
        self.pannes_joueur += 1
        if self.pannes_joueur < 3:          # un silence d'une seconde peut être normal
            return
        playlist = self._liste_locale()
        chemin = next((t["chemin"] for t in playlist["titres"] if t["uri"] == self.local["uri"]), None) \
            if playlist else None
        print("Lecteur audio arrêté : nouvelle tentative", flush=True)
        self._noter_erreur("le lecteur audio s'est arrêté")
        if chemin and self.joueur.ouvrir(chemin, self.local["position"], self.volume / 100) is not None:
            self.joueur.jouer()
            self.pannes_joueur = 0
        elif self.pannes_joueur >= 5:
            self.local["joue"] = False
            self._sauver_position(forcer=True)
        self._sale = True

    def _sauver_position(self, forcer=False):
        """Retient où elle en est dans les longues histoires."""
        if not self.local or (self.local["duree"] or 0) < REPRISE_MIN:
            return
        maintenant = time.monotonic()
        if not forcer and maintenant - self.derniere_sauvegarde < SAUVER_POSITION:
            return
        self.derniere_sauvegarde = maintenant
        position, uri = self.local["position"], self.local["uri"]
        if position < 2 * REPRISE_RECUL or position > self.local["duree"] - 10:
            self.positions.pop(uri, None)
        else:
            self.positions[uri] = round(position, 1)
        self._ecrire_positions()

    def _lire_positions(self):
        try:
            return json.loads(self.fichier_positions.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def _ecrire_positions(self):
        tmp = self.fichier_positions.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.positions, ensure_ascii=False))
        tmp.replace(self.fichier_positions)

    # Radio : un direct par Internet

    def _choisir_radio(self, idx):
        """X sur une radio de la liste. Celle qui joue déjà n'est pas coupée. Renvoie False si rien ne joue."""
        radio = self.playlists[idx]
        if self.source == "radio" and self.radio["uri"] == radio["uri"] and self.radio["joue"]:
            return True
        if not self.joueur:
            print("Pas de lecteur audio pour la radio", flush=True)
            return False
        self._pause_locale()
        self._fermer_radio()
        self.signaux.fin("radio")                   # la radio ne compte pas : ni titre passé, ni écoute
        self.sursis = self.sursis_local = self.local = None     # elle a choisi autre chose
        self.source = "radio"
        self.radio = {"uri": radio["uri"], "nom": radio["nom"], "adresse": radio["adresse"], "joue": False,
                      "son": False, "essais": 0, "prochain": None}
        self._lancer_radio()
        return True

    def _lancer_radio(self):
        """Elle veut l'écouter : toujours au direct, jamais à l'endroit de l'arrêt."""
        if self.etat.get("is_active") and self.etat.get("status") == "playing":
            self.soloist.commande("pause")
        self.radio.update(joue=True, essais=0)
        self._ouvrir_direct(time.monotonic())

    def _ouvrir_direct(self, t):
        self.radio.update(son=False, ouvert=t, entendu=t, depuis=t, prochain=None)
        self.prochain_suivi = t + SUIVI_LOCAL
        # La vérification d'Internet a jusqu'à 30 s de retard : on essaie même si elle a échoué.
        if self.hors_ligne_force or not self.wifi.connecte() \
                or not self.joueur.ouvrir_direct(self.radio["adresse"], self.volume / 100):
            self._radio_coupee(t)

    def _suivre_radio(self, t):
        r = self.radio
        if self.source != "radio" or not r or not r["joue"] or t < self.prochain_suivi:
            return
        self.prochain_suivi = t + SUIVI_LOCAL
        if r["prochain"] is not None:               # entre deux essais
            if t >= r["prochain"]:
                self._ouvrir_direct(t)
            return
        etat = self.joueur.etat_direct()
        if etat and etat["joue"]:
            if not r["son"]:
                print("Radio : en direct", flush=True)
                r["son"], r["depuis"], self._sale = True, t, True
            r["entendu"] = t
            if t - r["depuis"] >= RADIO_STABLE:
                r["essais"] = 0
        elif t - r["entendu"] >= (RADIO_FINI if etat is None or etat["fini"] else RADIO_SILENCE):
            self._radio_coupee(t)

    def _radio_coupee(self, t):
        """Quelques essais, de plus en plus espacés. Ensuite, comme Spotify sans Internet : la liste, sur sa
        première playlist hors ligne."""
        r = self.radio
        self.joueur.arreter()
        r["son"], self._sale = False, True
        if r["essais"] < len(RADIO_ESSAIS):
            attente = RADIO_ESSAIS[r["essais"]]
            r["essais"] += 1
            r["prochain"] = t + attente
            print(f"Radio : pas de son. Essai n° {r['essais']} dans {attente:.0f} s", flush=True)
            return
        print("Radio : toujours pas de son, passage aux playlists du lecteur", flush=True)
        if not self._hors_ligne():
            self._noter_erreur("une radio ne répond pas")
        self._fermer_radio()
        self._proposer_hors_ligne()

    def _fermer_radio(self):
        """Le direct est fermé, pas mis en pause : il n'utilise plus Internet."""
        r = self.radio
        if not r:
            return
        if r["joue"]:
            self.joueur.arreter()
            r.update(joue=False, son=False, prochain=None)
        self._oublier_radio_retiree()

    def _oublier_radio_retiree(self):
        """Retirée par les parents : elle joue jusqu'à son arrêt, puis elle ne reprend pas."""
        if not self.radio or self.radio["joue"] or self._index_playlist(self.radio["uri"]) is not None:
            return
        self.radio, self.source = None, "spotify"
        if self.ecran == "lecture":
            self.superposition, self.ecran = None, "playlists"
        elif self.ecran == "config" and self.ecran_avant == "lecture":
            self.ecran_avant = "playlists"

    def _basculer_radio(self):
        if self.radio["joue"]:
            self._fermer_radio()
        elif not self._hors_ligne():
            self._lancer_radio()

    def _nom_radio(self):
        """Le nom d'aujourd'hui : les parents peuvent le changer pendant l'écoute."""
        return (self._playlist_par_uri(self.radio["uri"]) or self.radio)["nom"]

    # Boutons

    def _bouton(self, nom, appuye, t):
        if appuye:
            if nom in self.appuis:
                return
            self.appuis[nom] = t
            self.dernier_appui = t
            if not self.allume and self.ecran != "veille":
                self.allume = True
                if self.ecran == "lecture" and nom in ("A", "B"):
                    # Écran Lecture : un appui court sur A ou B change aussi le volume tout de
                    # suite (au relâchement). Maintenu 1 s, il rallume seulement l'écran.
                    self.reveil_volume.add(nom)
                else:
                    self.reveil_ecran.add(nom)
            return
        t0 = self.appuis.pop(nom, None)
        if t0 is None:
            return
        duree = t - t0
        deja = nom in self.consommes or nom in self.reveil_ecran or self.repetitions.get(nom)
        self.consommes.discard(nom)
        self.reveil_ecran.discard(nom)
        self.reveil_volume.discard(nom)
        self.repetitions.pop(nom, None)
        if self.superposition and self.superposition[0] in ("lune", "soleil"):
            self.superposition = None   # relâché trop tôt : on annule
        if deja or self.ecran == "veille" or self.appuis:
            return
        if nom == "Y" and duree >= LUNE_DEBUT and self.ecran != "config":
            return
        if nom in ("A", "B") and self.ecran in ("lecture", "titres") and duree >= APPUI_LONG:
            return
        self._appui_court(nom)

    def _tick(self, t):
        self._suivre_local(t)
        self._suivre_radio(t)
        self._suivre_selection(t)
        self._appliquer_playlists(t)
        if self.soloist_ok and self.spotify_connecte:
            self.sans_spotify_depuis = t
        if t >= self.prochain_signal:
            self.prochain_signal = t + SUIVI_SIGNAUX
            self._suivre_sursis()
            self.signaux.suivre(self._titre_pour_signaux(), t)
        if "X" in self.appuis and "Y" in self.appuis and self.ecran not in AU_REPOS:
            debut = max(self.appuis["X"], self.appuis["Y"])
            if t - debut >= CONFIGURATION and not {"X", "Y"} & self.consommes:
                self.consommes.update(("X", "Y"))
                self._entrer_configuration()
            return
        for nom, t0 in list(self.appuis.items()):
            if nom in self.consommes:
                continue
            d = t - t0
            if self.ecran == "veille":
                if nom == "Y" and d >= REVEIL:
                    self.consommes.add("Y")
                    self._reveiller()
                elif nom == "Y" and d >= SOLEIL_DEBUT:
                    self.superposition = ("soleil", (d - SOLEIL_DEBUT) / (REVEIL - SOLEIL_DEBUT))
                    self._sale = True
                continue
            if self.ecran == "config":
                continue                    # pas de veille ici : Y quitte, quand elle le relâche
            if nom == "Y" and d >= LUNE_DEBUT:
                if d >= LUNE_FIN:
                    self.consommes.add("Y")
                    self._mettre_en_veille()
                else:
                    self.superposition = ("lune", (d - LUNE_DEBUT) / (LUNE_FIN - LUNE_DEBUT))
                    self._sale = True
            elif nom in self.reveil_ecran or nom in self.reveil_volume:
                continue
            elif nom in ("A", "B") and self.ecran == "lecture" and d >= APPUI_LONG:
                self.consommes.add(nom)
                if self.source != "radio":          # une radio n'a pas de titre suivant
                    self.signaux.action("precedent" if nom == "A" else "suivant")
                    self._sauter(-1 if nom == "A" else 1)
            elif nom in ("A", "B") and self.ecran == "titres" and d >= APPUI_LONG:
                self.consommes.add(nom)
                self._aime_selection(nom == "A")
            elif nom in ("A", "B") and self.ecran == "playlists" and d >= REPETITION_DEBUT:
                attendu = 1 + int((d - REPETITION_DEBUT) / REPETITION_PAS)
                while self.repetitions.get(nom, 0) < attendu:
                    self.repetitions[nom] = self.repetitions.get(nom, 0) + 1
                    self._appui_court(nom)
                    self._sale = True

        # Écran éteint après un moment sans appui
        if self.allume and self.ecran not in ("veille", "chargement", "config") and not self.appuis:
            delai = ECRAN_LECTURE if self.ecran == "lecture" and self._joue() else ECRAN_MENU
            if t - self.dernier_appui > delai:
                self.allume = False
                self._sale = True

        self._veille_automatique(t)
        self._wifi_en_veille(t)

        # Fin du cœur, du visage triste et de la barre de volume
        if self.superposition and self.superposition[0] in DUREES_SUPERPOSITION:
            if t - self.superposition[1] > DUREES_SUPERPOSITION[self.superposition[0]]:
                self.superposition = None
                self._sale = True

    def _appui_court(self, nom):
        e = self.ecran
        if self.superposition and self.superposition[0] == "volume" and nom not in ("A", "B"):
            self.superposition = None   # la barre de volume ne cache pas la pause
        if e == "playlists":
            if nom == "A":
                self.sel_playlist = max(0, self.sel_playlist - 1)
            elif nom == "B":
                self.sel_playlist = min(max(0, len(self.playlists) - 1), self.sel_playlist + 1)
            elif nom == "X" and self.playlists and self._disponible(self.playlists[self.sel_playlist]):
                if self.playlists[self.sel_playlist].get("source") != "radio":
                    self._ouvrir(self.sel_playlist)
                elif self._choisir_radio(self.sel_playlist):
                    self.ecran = "lecture"
            elif nom == "Y" and self._peut_revenir():
                self.ecran = "lecture"
        elif e == "titres":
            titres = self.playlists[self.ouverte]["titres"] if self.playlists else []
            # En boucle : B sur le dernier titre revient au premier, A sur le premier va au dernier.
            if nom == "A" and titres:
                self.sel_titre = (self.sel_titre - 1) % len(titres)
            elif nom == "B" and titres:
                self.sel_titre = (self.sel_titre + 1) % len(titres)
            elif nom == "X" and titres:
                playlist = self.playlists[self.ouverte]
                self.signaux.action("choix")
                if playlist.get("source") == "local":
                    if self._jouer_local(self.ouverte, self.sel_titre):
                        self.ecran = "lecture"
                elif self._disponible(playlist):
                    self._jouer(playlist["uri"], titres[self.sel_titre]["uri"])
                    self.ecran = "lecture"
            elif nom == "Y":
                self.sel_playlist = self.ouverte
                self.ecran = "playlists"
        elif e == "lecture":
            local = self.source == "local" and self.local
            if nom == "A":
                self._changer_volume(1)
            elif nom == "B":
                self._changer_volume(-1)
            elif nom == "X" and self.source == "radio":
                self._basculer_radio()
            elif nom == "X":
                self._basculer_pause_locale() if local else self._lecture_pause()
            elif nom == "Y":
                idx = self._index_playlist(self._uri_en_cours())
                if idx is not None and self.source == "radio":
                    self.sel_playlist, self.ecran = idx, "playlists"
                elif idx is not None:
                    self._ouvrir(idx)
                else:
                    self.ecran = "playlists"
        elif e == "config" and self.configuration:
            self.configuration.action()
            if nom == "Y":
                self.configuration.quitter()
                self._fin_configuration(self.configuration, False)
            elif nom == "X":
                self.configuration.changer_code()

    def _ouvrir(self, idx):
        self.ouverte = idx
        self.ecran = "titres"
        playlist = self.playlists[idx]
        self.sel_titre = 0
        if self._uri_en_cours() == playlist["uri"]:
            en_cours = self._titre_en_cours()
            self.sel_titre = next(
                (i for i, t in enumerate(playlist["titres"]) if t["uri"] == en_cours), 0)

    def _sauter(self, pas):
        """Titre suivant (pas = 1) ou précédent (pas = -1), quelle que soit la source."""
        if self.superposition and self.superposition[0] == "volume":
            self.superposition = None
        if self.source == "local" and self.local:
            self._sauter_local(pas)
        else:
            self._commande_lecture("skip_next" if pas > 0 else "skip_prev")

    # Volume

    def _volume_max(self):
        try:
            return max(0, min(100, int(self.cfg.get("volume_max", 100))))
        except (TypeError, ValueError):
            return 100

    def _changer_volume(self, sens):
        """A : plus fort, B : moins fort. Par pas de PAS_VOLUME, sans dépasser le volume maximum."""
        v, pas = self.volume, PAS_VOLUME
        v = (v // pas + 1) * pas if sens > 0 else (-(-v // pas) - 1) * pas   # on se cale sur les pas
        v = max(0, min(self._volume_max(), v))
        self.superposition = ("volume", time.monotonic())
        if v != self.volume:
            self.volume = v
            self._ecrire_volume()
            self._appliquer_volume()

    def _appliquer_volume(self):
        """Le même volume pour les fichiers, la radio et Spotify."""
        if (self.local or self.radio) and self.joueur:
            self.joueur.volume(self.volume / 100)
        # Soloist inactif ou contournement en cours : _proteger remettra le volume ensuite.
        if self.etat.get("is_active") and time.monotonic() > self.silence_jusqua:
            self.soloist.commande("set_volume", volume=self.volume)

    def _lire_volume(self):
        try:
            v = json.loads(self.fichier_volume.read_text())["volume"]
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            v = self.cfg.get("volume", 30)   # avant son premier réglage : le volume de départ
        try:
            return max(0, min(self._volume_max(), int(v)))
        except (TypeError, ValueError):
            return min(30, self._volume_max())

    def _ecrire_volume(self):
        tmp = self.fichier_volume.with_suffix(".tmp")
        tmp.write_text(json.dumps({"volume": self.volume}))
        tmp.replace(self.fichier_volume)

    def _commande_lecture(self, commande):
        if not self.etat.get("is_active"):
            self.soloist.commande("activate")
        self.soloist.commande(commande)

    def _lecture_pause(self):
        if not self.etat.get("is_active"):
            # Un autre appareil avait pris la main : on reprend au même endroit.
            self.pause_demandee = False
            self.soloist.commande("activate")
        elif self.etat.get("status") == "playing":
            self.pause_demandee = True
            self.soloist.commande("pause")
        else:
            self.pause_demandee = False
            self.soloist.commande("play")

    def _aime_selection(self, positif):
        """Liste des titres, A ou B maintenu 1 s : j'aime ou je n'aime pas sur le titre sélectionné."""
        if not self.playlists:
            return
        playlist = self.playlists[self.ouverte]
        if not playlist["titres"]:
            return
        titre = playlist["titres"][min(self.sel_titre, len(playlist["titres"]) - 1)]
        self._aime(positif, titre["uri"], titre.get("nom"), playlist["uri"])

    def _aime(self, positif, uri, nom, contexte):
        avis = "aime" if positif else "naime_pas"
        # Le même geste sur un titre qui a déjà cet avis le retire.
        retire = bool(uri) and self.avis.get(uri) == avis
        # Seulement si ce titre joue vraiment (pas en pause) : « je n'aime pas » passe au suivant.
        joue = (self._joue() and self._uri_en_cours() == contexte
                and self._titre_en_cours() == uri)
        entree = {
            "moment": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "avis": "retire" if retire else avis,
            "titre": uri,
            "nom": nom,
            "playlist": contexte,
        }
        with open(self.journal, "a", encoding="utf-8") as f:
            f.write(json.dumps(entree, ensure_ascii=False) + "\n")
        if uri:
            self._retenir_avis(self.avis, entree)
        genre = "coeur" if positif else "triste"
        self.superposition = (genre + "_retire" if retire else genre, time.monotonic())
        self._sale = True
        if not positif and joue and not retire:
            def suivant():
                # Elle n'a pas changé de titre entre-temps, et le lecteur n'est pas en veille.
                if self._titre_en_cours() == uri and self.ecran not in AU_REPOS:
                    self.suivi_selection = (uri, contexte, time.monotonic() + SUIVI_SELECTION)
                    self.signaux.action("naime_pas")   # pas un titre passé : l'avis est déjà noté
                    self._sauter(1)
            threading.Timer(1.2, lambda: self.q.put(("appel", suivant))).start()

    def _suivre_selection(self, t):
        """Après « je n'aime pas » sur le titre qui joue : quand le titre suivant démarre, la
        sélection de la liste passe sur lui, si elle est encore sur le titre rejeté."""
        if not self.suivi_selection:
            return
        rejete, contexte, echeance = self.suivi_selection
        en_cours = self._titre_en_cours()
        if t > echeance:
            self.suivi_selection = None
            return
        if not en_cours or en_cours == rejete:
            return   # Spotify n'a pas encore changé de titre : on attend
        self.suivi_selection = None
        if not self.playlists or self._uri_en_cours() != contexte:
            return
        playlist = self.playlists[self.ouverte]
        titres = playlist["titres"]
        if (playlist["uri"] != contexte or not 0 <= self.sel_titre < len(titres)
                or titres[self.sel_titre]["uri"] != rejete):
            return   # elle a bougé la sélection entre-temps : on n'y touche pas
        idx = next((i for i, titre in enumerate(titres) if titre["uri"] == en_cours), None)
        if idx is not None:
            self.sel_titre = idx
            self._sale = True

    # Veille

    def _minutes(self, cle, defaut):
        """Durée réglée dans local/lecteur.json, en minutes ; renvoyée en secondes."""
        try:
            return max(0.0, float(self.cfg.get(cle, defaut))) * 60
        except (TypeError, ValueError):
            return defaut * 60

    def _veille_automatique(self, t):
        """30 min sans musique ni appui, ou 2 h de musique sans appui : veille.
        Tout appui remet les durées à zéro ; une pause ne compte pas comme de la musique."""
        if self.ecran in AU_REPOS or self.appuis:
            return
        if self._joue():
            self.derniere_musique = t
            if t - self.dernier_appui >= self._minutes("veille_avec_musique", VEILLE_AVEC_MUSIQUE):
                print("Veille automatique : musique sans appui depuis longtemps", flush=True)
                self._mettre_en_veille()
        elif t - max(self.dernier_appui, self.derniere_musique) >= \
                self._minutes("veille_sans_musique", VEILLE_SANS_MUSIQUE):
            print("Veille automatique : ni musique ni appui depuis longtemps", flush=True)
            self._mettre_en_veille()

    def _mettre_en_veille(self):
        """Veille, manuelle (Y 3 s) ou automatique : écran noir, son arrêté (la position des
        longues histoires est gardée), Wi-Fi coupé après les téléchargements en cours."""
        self.superposition = None
        self._tout_mettre_en_pause()
        self.ecran = "veille"
        self.allume = False
        self._sale = True
        self.podcasts.suspendre()   # aucune nouvelle vérification de podcast en veille
        self.echange.veille()       # un dernier dépôt de l'état, puis plus rien
        self.depot_attente = time.monotonic() + DERNIER_DEPOT
        self.wifi_attente = time.monotonic() + self._minutes("attente_podcasts", ATTENTE_PODCASTS)
        self._wifi_en_veille(time.monotonic())

    def _tout_mettre_en_pause(self):
        self._pause_locale()
        self._fermer_radio()
        if self.etat.get("is_active") and self.etat.get("status") == "playing":
            self.pause_demandee = True
            self.soloist.commande("pause")
        self.signaux.garder()      # c'est une pause : l'écoute continue ensuite

    # Mode configuration

    def _entrer_configuration(self):
        """X et Y 5 s : la musique se met en pause, et le Wi-Fi sert à ajouter un réseau."""
        self.superposition = None
        self._tout_mettre_en_pause()
        self.ecran_avant = self.ecran
        self.podcasts.suspendre()
        self.podcasts.interrompre()     # le Wi-Fi va changer : le téléchargement reprendra après
        self.echange.suspendre()
        self.ecran, self.allume = "config", True
        conf = Configuration(self.wifi, reseau.internet_disponible,
                             lambda accepte: self.q.put(("appel", lambda: self._fin_configuration(conf, accepte))))
        self.configuration = conf
        conf.demarrer()
        self._sale = True

    def _fin_configuration(self, conf, accepte):
        """Réseau ajouté : écran des playlists. Sinon, l'écran d'avant. La musique reste en pause."""
        if self.configuration is not conf:
            return                      # déjà quitté avec Y
        self.configuration = None
        self.sans_spotify_depuis = time.monotonic()
        if accepte or self.ecran_avant == "chargement":
            self.ecran = "playlists"
        else:
            self.ecran = self.ecran_avant
        self.dernier_appui = time.monotonic()
        self.prochaine_verification = 0.0       # on cherche Internet dès que le Wi-Fi est revenu
        self.podcasts.reprendre()
        self.echange.reprendre()
        self._sale = True

    def _wifi_en_veille(self, t):
        """En veille : le Wi-Fi est coupé quand aucun podcast ne se télécharge. Après
        l'attente maximale, le téléchargement est arrêté proprement (il reprendra après le
        réveil), puis le Wi-Fi est coupé."""
        if self.ecran != "veille" or self.wifi_attente is None:
            return
        if self.echange.occupe and t < self.depot_attente:
            return
        if self.podcasts.occupe:
            if t < self.wifi_attente:
                return
            self.podcasts.interrompre()
            if t < self.wifi_attente + ARRET_PODCASTS:
                return
        self.wifi_attente = None
        self.wifi.couper()
        self._sale = True

    def _reveiller(self):
        self.superposition = None
        self.allume = True
        self.dernier_appui = self.sans_spotify_depuis = time.monotonic()
        self.ecran = "lecture" if self._peut_revenir() else "playlists"
        self._sale = True
        # Réveil pendant l'attente : le Wi-Fi n'est pas coupé. Sinon, on le rallume : les
        # playlists Spotify restent grises jusqu'à la connexion, les fichiers marchent tout de suite.
        self.wifi_attente = None
        if not self.wifi.allume:
            self.wifi.rallumer()
            self.prochaine_verification = 0.0   # on vérifie Internet dès que le Wi-Fi est revenu
        self.podcasts.reprendre()
        self.echange.reprendre()

    def _proteges(self):
        """Appelé par le fil des podcasts avant d'effacer : les titres à ne jamais effacer
        (ceux qui ont un cœur, et le titre en cours, même en pause). Lu dans le fil du
        lecteur pour avoir l'état exact ; None si le lecteur ne répond pas."""
        return self._demander(lambda: {uri for uri, avis in self.avis.items() if avis == "aime"}
                              | ({self.local["uri"]} if self.local else set()))

    def _demander(self, lire):
        """Appelé par un autre fil : lit l'état du lecteur dans son fil. None s'il ne répond pas."""
        lu, fait = [], threading.Event()
        self.q.put(("lire", lambda: (lu.append(lire()), fait.set())))
        return lu[0] if fait.wait(5) else None

    # Signaux d'écoute (pour les parents : rien ne change sur son écran)

    def _titre_pour_signaux(self):
        """Le titre en cours (en lecture ou en pause), pour les signaux ; None sinon."""
        if self.source == "local" and self.local:
            playlist = self._liste_locale()
            titres = playlist["titres"] if playlist else []
            nom = titres[self.local["index"]]["nom"] if self.local["index"] < len(titres) else None
            return {"uri": self.local["uri"], "nom": nom, "playlist": playlist["nom"] if playlist else None,
                    "position": self.local["position"] or 0.0, "duree": self.local["duree"] or 0.0,
                    "joue": self.local["joue"]}
        if self.source == "spotify" and self.etat.get("is_active"):
            lecture = self._vue_lecture_spotify()   # seulement sa musique (playlists autorisées)
            if lecture:
                playlist = self._playlist_par_uri(self._contexte())
                return {"uri": self._item_uri(), "nom": lecture["nom"],
                        "playlist": playlist["nom"] if playlist else None,
                        "position": lecture["position_ms"] / 1000, "duree": lecture["duree_ms"] / 1000,
                        "joue": not lecture["en_pause"]}
        return None

    def _presents(self):
        """Les titres encore dans ses playlists : titre -> {"nom", "playlist"}."""
        return {t["uri"]: {"nom": t["nom"], "playlist": p["nom"]} for p in list(self.playlists) for t in p["titres"]}

    def _suggestions(self):
        """Titres que les parents pourraient retirer, avec leur raison (site parents, étape 3e)."""
        try:
            return [{"nom": s["nom"], "playlist": s["playlist"], "raison": s["raison"]}
                    for s in self.signaux.suggestions(dict(self.avis), self._presents())]
        except RuntimeError:   # l'état change dans l'autre fil : on réessaiera au prochain appel
            return []

    def _signaux_recents(self):
        return [{"signal": ev["signal"], "nom": ev.get("nom"), "jour": ev.get("jour"),
                 "entendu_s": ev.get("entendu_s")} for ev in self.signaux.recents(5)]

    # Petites aides

    def _lire_avis(self):
        avis = {}
        try:
            with open(self.journal, encoding="utf-8") as f:
                for ligne in f:
                    try:
                        entree = json.loads(ligne)
                    except ValueError:
                        continue
                    if entree.get("titre"):
                        self._retenir_avis(avis, entree)
        except FileNotFoundError:
            pass
        return avis

    def _retenir_avis(self, avis, entree):
        uri = entree["titre"]
        self.details_avis.pop(uri, None)        # le plus récent est toujours à la fin
        if entree.get("avis") in ("aime", "naime_pas"):
            avis[uri] = entree["avis"]
            self.details_avis[uri] = {"nom": entree.get("nom"), "moment": entree.get("moment")}
        else:
            avis.pop(uri, None)

    def _contexte(self):
        return (self.etat.get("context") or {}).get("uri")

    def _item_uri(self):
        return (self.etat.get("item") or {}).get("uri")

    def _en_lecture(self):
        return bool(self.etat.get("is_active")) and self.etat.get("status") == "playing"

    def _uri_en_cours(self):
        """La playlist ou la radio en cours, quelle que soit la source."""
        if self.source == "radio":
            return self.radio["uri"] if self.radio else None
        if self.source == "local" and self.local:
            return self.local["playlist"]
        return self._contexte()

    def _titre_en_cours(self):
        if self.source == "radio":
            return None
        if self.source == "local" and self.local:
            return self.local["uri"]
        return self._item_uri()

    def _joue(self):
        if self.source == "radio":
            return bool(self.radio and self.radio["joue"])
        if self.source == "local" and self.local:
            return self.local["joue"]
        return self._en_lecture()

    def _peut_revenir(self):
        if self.source == "radio":
            return bool(self.radio)
        if self.source == "local":
            return bool(self.local)
        return self._autorise(self._contexte(), self._item_uri())

    def _playlist_par_uri(self, uri):
        return next((p for p in self.playlists if p["uri"] == uri), None)

    def _index_playlist(self, uri):
        return next((i for i, p in enumerate(self.playlists) if p["uri"] == uri), None)

    # Dessin

    def _dessiner_si_besoin(self):
        t = time.monotonic()
        anime = self.allume and self.ecran in ("chargement", "playlists", "titres", "lecture")
        if self.ecran == "config" and self.configuration:
            etape = self.configuration.etape
            anime = etape in ("recherche", "essai")
            if etape != self._etape_dessinee:
                self._etape_dessinee, self._sale = etape, True      # dessiner, même si une image vient de partir
        if not (self._sale or anime or self.superposition):
            return
        if t - self._derniere_image < 1.0 / IMAGES_PAR_SECONDE:
            return
        self._derniere_image = t
        self._sale = False
        image = rendu.dessiner(self._vue(), self.biblio.image, t)
        self.sortie.afficher(image, self.allume or bool(self.superposition))

    def _vue_lecture(self):
        if self.source == "radio":
            return self._vue_lecture_radio()
        return self._vue_lecture_locale() if self.source == "local" and self.local else self._vue_lecture_spotify()

    def _vue_lecture_radio(self):
        if not self.radio:
            return None
        joue = self.radio["joue"]
        return {
            "nom": self._nom_radio(), "artistes": "En direct", "source": "radio", "direct": True,
            "duree_ms": 0, "position_ms": 0, "en_pause": not joue, "avis": None,
            "attend": joue and not self.radio["son"],
            "indisponible": not joue and self._hors_ligne(),
        }

    def _vue_lecture_spotify(self):
        item = self.etat.get("item") or {}
        # On ne montre que sa musique : jamais la pochette d'un contenu non autorisé.
        if not item.get("uri") or not self._autorise(self._contexte(), item["uri"]):
            return None
        deco = item.get("decorations") or {}
        couvertures = (deco.get("visual_identity") or {}).get("cover") or []
        image = next((c["url"] for c in couvertures if c.get("size") == "default"),
                     couvertures[0]["url"] if couvertures else None)
        artistes = ", ".join(
            (((c.get("entity") or {}).get("decorations") or {}).get("identity") or {}).get("name", "")
            for c in deco.get("creators") or [])
        duree = (deco.get("playback") or {}).get("duration_ms") or 0
        pos = self.etat.get("position") or {}
        position = pos.get("position_ms") or 0
        if pos.get("timestamp_ms") and pos.get("speed"):
            position += (time.time() * 1000 - pos["timestamp_ms"]) * pos["speed"]
        return {
            "nom": (deco.get("identity") or {}).get("name") or "?",
            "artistes": artistes,
            "image": image,
            "duree_ms": duree,
            "position_ms": max(0, min(position, duree or position)),
            "en_pause": self.etat.get("status") != "playing",
            "avis": self.avis.get(item["uri"]),
        }

    def _vue_lecture_locale(self):
        playlist = self._liste_locale()
        if not playlist or self.local["index"] >= len(playlist["titres"]):
            return None
        titre = playlist["titres"][self.local["index"]]
        return {
            "nom": titre["nom"],
            "artistes": titre["artistes"],
            "image": titre["image"],
            "duree_ms": (self.local["duree"] or 0) * 1000,
            "position_ms": (self.local["position"] or 0) * 1000,
            "en_pause": not self.local["joue"],
            "avis": self.avis.get(self.local["uri"]),
        }

    def _vue(self):
        local = self.source == "local" and self.local
        en_cours = self._uri_en_cours()
        ouverte = self.playlists[self.ouverte] if self.playlists else None
        return {
            "ecran": self.ecran,
            "allume": self.allume,
            # Sans Soloist, le lecteur reste utilisable s'il a des fichiers hors ligne ou une radio.
            "soloist_ok": self.soloist_ok or any(p.get("source") in ("local", "radio") for p in self.playlists),
            "autre_appareil": (self.source != "radio" and not local and self.soloist_ok and bool(self.etat)
                               and not self.etat.get("is_active")),
            "hors_ligne": self._hors_ligne(),
            "playlists": self.playlists,
            "disponibles": [self._disponible(p) for p in self.playlists],
            "sel_playlist": self.sel_playlist,
            "playlist_en_cours": self._index_playlist(en_cours),
            "peut_revenir": self._peut_revenir(),
            "ouverte": ouverte,
            "ouverte_en_cours": bool(ouverte) and ouverte["uri"] == en_cours,
            "sel_titre": self.sel_titre,
            "titre_en_cours": self._titre_en_cours(),
            "en_lecture": self._joue(),
            "avis": self.avis,
            "volume": self.volume,
            "volume_max": self._volume_max(),
            "pas_volume": PAS_VOLUME,
            "lecture": self._vue_lecture(),
            "superposition": self.superposition,
            "configuration": self.configuration.vue() if self.configuration else None,
        }

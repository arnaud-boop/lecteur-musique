"""Échange avec le dépôt privé : le lecteur y lit ses réglages et y dépose son état.

- reglages.json, sur la branche main : écrit par les parents, jamais par le lecteur. Lu toutes
  les minutes quand il y a Internet. S'il n'a pas changé, GitHub répond « 304 » : c'est gratuit.
- etat-lecteur.json (le Pi) ou etat-simulateur.json (tout autre ordinateur), sur la branche
  etat : écrit par le lecteur, seulement si quelque chose change, au plus toutes les 5 min.
  Trois exceptions :
  - chaque nouvelle version de reglages.json donne un dépôt dès qu'elle est en place, pour que
    les parents voient vite « reçu » ou « refusé ». Les 5 min repartent de ce dépôt ;
  - un dernier dépôt est fait au début de la veille, avant la coupure du Wi-Fi ;
  - après 30 min sans dépôt, le même état est déposé avec une nouvelle date : le site sait ainsi
    que le lecteur est allumé et connecté. Jamais pendant la veille.

Tout se passe dans un fil à part. Il ne touche jamais à l'état du lecteur : il lui demande un
instantané, et lui donne les réglages reçus, que le lecteur applique dans son propre fil.
Sans clé (local/cle_depot.json), ce fil ne fait rien. En cas de problème, le lecteur continue
avec ses derniers bons réglages, et les essais sont de plus en plus espacés.
"""
import json
import os
import threading
import time
import traceback
from datetime import datetime

from . import depot, reglages
from .depot import Attente, Conflit, Depot, Panne, Refus
from .etat import empreinte as empreinte_etat
from .etat import en_texte

BRANCHE_REGLAGES = "main"
BRANCHE_ETAT = "etat"
FICHIER_SUIVI = "echange.json"

PAS = 1.0                   # le fil regarde toutes les secondes s'il a du travail
LECTURE = 60.0              # réglages lus toutes les minutes
DEPOT = 300.0               # état déposé au plus toutes les 5 min
RAPPEL = 1800.0             # lecteur éveillé, rien de changé : état déposé quand même après 30 min. 0 : jamais.
                            # Le site attend 45 min avant de le dire éteint (SILENCE, docs/etat.js)
RELECTURE = 15.0            # nouveaux réglages en place : l'état attend au plus 15 s les titres d'une nouvelle playlist
EXAMEN = 30.0               # l'état a-t-il changé ? regardé toutes les 30 s, quand un dépôt est permis
DEMARRAGE = 20.0            # premier examen : laisser le lecteur charger ses playlists
DERNIER_DEPOT = 8.0         # au début de la veille, le Wi-Fi attend au plus 8 s le dernier dépôt
ECART_HEURE = 120.0         # deux dates de GitHub se suivent, à 2 min près : l'heure est sûre
ESPACER_PANNE = (60.0, 900.0)       # dépôt raté : 1 min, 2 min, 4 min... 15 min au plus
ESPACER_REFUS = (300.0, 6 * 3600.0) # clé refusée : 5 min, 10 min, 20 min... 6 h au plus


def nom_etat(environ=os.environ):
    """Le Pi et le simulateur n'écrivent jamais dans le même fichier. Seul le service du Pi
    demande le vrai Wi-Fi (lecteur.service) : partout ailleurs, c'est un simulateur."""
    return "lecteur" if environ.get("LECTEUR_WIFI") == "networkmanager" else "simulateur"


def _espacer(bornes, echecs):
    return min(bornes[1], bornes[0] * 2 ** min(echecs, 20))


class DepotPublic(Exception):
    pass


class Echange:
    def __init__(self, dossier, appareil, etat, appliquer, en_ligne, en_place=lambda: (True, True),
                 connexion=depot.connexion_github):
        self.dossier = dossier              # local/
        self.fichier_etat = f"etat-{appareil}.json"
        self.etat = etat                    # () -> état (dict), ou None si le lecteur n'est pas prêt
        self.appliquer = appliquer          # (réglages) : donnés au fil du lecteur
        self.en_ligne = en_ligne            # () -> bool
        self.en_place = en_place            # () -> (réglages reçus appliqués, playlists relues)
        self.connexion = connexion
        recus = reglages.charger(dossier)
        self.recus, self.refuses, self._etag = recus["valeurs"], recus["refuses"], recus["etag"]
        self.version = recus["version"]     # empreinte du dernier reglages.json lu, pour le site
        self._heure = self._heure_sure = None   # (heure de GitHub, moment)

        self._depot = None                  # Depot, quand la clé est là
        self._signature_cle = None          # pour voir que le fichier de la clé a changé
        self._sha = None                    # version connue de notre fichier d'état
        self._empreinte = None              # état déposé en dernier, sans sa date
        self._depose_heure = None           # heure de GitHub au dernier dépôt, gardée après un redémarrage
        self._doute = None                  # (texte, empreinte, version dite, heure) d'un dépôt coupé : reçu ou non ?
        self._dite = self.version           # dernière version de reglages.json en place dans un état déposé
        self._nouveaux = None               # moment où une nouvelle version est arrivée, pas encore dite
        self._patience = 0.0                # en place : jusqu'à quand attendre les titres
        self._message = None                # dernier message affiché
        self._echecs_cle = self._echecs_depot = self._refus_lecture = 0
        self._lu = self._depose = None      # moments, pour le simulateur
        self._attendre_jusqua = 0.0         # clé refusée, ou GitHub demande d'attendre
        self._prochaine_lecture = 0.0
        self._pause_depot = 0.0             # dépôt raté ou refusé : rien avant ce moment
        self._prochain_examen = self._prochain_depot = time.monotonic() + DEMARRAGE
        self._lire_suivi()

        self._arret = threading.Event()
        self._reveil = threading.Event()
        self._suspendu = threading.Event()  # veille ou mode configuration
        self._dernier = threading.Event()   # dernier dépôt avant la veille : demandé, pas encore fini

    # Appelé par le lecteur (jamais bloquant)

    def demarrer(self):
        threading.Thread(target=self._boucle, name="echange", daemon=True).start()

    def arreter(self):
        self._arret.set()
        self._reveil.set()

    @property
    def occupe(self):
        """Le dernier dépôt avant la veille n'est pas fini."""
        return self._dernier.is_set()

    def veille(self):
        """La veille commence : un dernier dépôt, puis plus rien."""
        self._suspendu.set()
        if self._depot and self.en_ligne() and time.monotonic() >= self._attendre_jusqua:
            self._dernier.set()
            self._reveil.set()

    def suspendre(self):
        """Mode configuration : le Wi-Fi sert à autre chose."""
        self._suspendu.set()

    def reprendre(self):
        self._dernier.clear()
        self._prochaine_lecture = 0.0
        self._suspendu.clear()
        self._reveil.set()

    def heure_sure(self):
        """L'heure de GitHub, ou None. Le Pi n'a pas d'horloge à pile : la sienne peut être fausse.
        Sûre si deux lectures de suite s'accordent, et si la dernière est récente."""
        sure = self._heure_sure
        if sure is None or time.monotonic() - sure[1] > 5 * LECTURE:
            return None
        return sure[0] + time.monotonic() - sure[1]

    def _comparer_heures(self):
        avant, self._heure = self._heure, self._depot.heure
        accord = avant and self._heure and abs(
            (self._heure[0] - avant[0]) - (self._heure[1] - avant[1])) < ECART_HEURE
        self._heure_sure = self._heure if accord else None

    def resume(self):
        """Pour le simulateur. Jamais la clé ni l'adresse du dépôt."""
        t = time.monotonic()
        return {"cle": self._depot is not None,
                "lu_il_y_a_s": None if self._lu is None else round(t - self._lu),
                "depose_il_y_a_s": None if self._depose is None else round(t - self._depose),
                "probleme": self._message, "recus": self.recus, "refuses": self.refuses}

    # Le fil

    def _boucle(self):
        while not self._arret.is_set():
            try:
                self.tour()
            except Exception:
                traceback.print_exc()
            self._reveil.wait(PAS)
            self._reveil.clear()

    def tour(self):
        """Fait ce dont c'est l'heure."""
        if self._dernier.is_set():
            try:
                self._essayer(self._deposer_si_change, "dépôt")
            finally:
                self._dernier.clear()
            return
        if self._suspendu.is_set():
            return
        self._relire_cle()
        t = time.monotonic()
        if not self._depot or t < self._attendre_jusqua or not self.en_ligne():
            return
        if t >= self._prochaine_lecture:
            self._prochaine_lecture = t + LECTURE
            self._essayer(self._lire_reglages, "lecture")
        t = time.monotonic()
        if t < max(self._pause_depot, self._attendre_jusqua) or self._suspendu.is_set():
            return
        if self._nouveaux is not None:
            appliques, relues = self.en_place()
            t = time.monotonic()
            if not appliques:
                self._patience = t + RELECTURE
            if not appliques or not (relues or t >= self._patience):
                if t < self._nouveaux + LECTURE:
                    return                  # bientôt : un seul dépôt, quand tout est en place
            elif not self._suspendu.is_set():
                return self._essayer(self._deposer_si_change, "dépôt")
        if t >= max(self._prochain_examen, self._prochain_depot) and not self._suspendu.is_set():
            self._prochain_examen = t + EXAMEN
            self._essayer(self._deposer_si_change, "dépôt")

    def _arrivee(self):
        """Une nouvelle version de reglages.json est lue : l'état partira dès qu'elle est en place."""
        self._nouveaux = time.monotonic()
        self._patience = self._nouveaux + RELECTURE

    def _relire_cle(self):
        """La clé peut arriver ou changer pendant que le lecteur tourne."""
        try:
            s = os.stat(self.dossier / depot.FICHIER_CLE)
            signature = (s.st_mtime_ns, s.st_ino, s.st_size)
        except OSError:
            signature = None
        if signature == self._signature_cle:
            return
        self._signature_cle = signature
        lue = depot.lire_cle(self.dossier) if signature else None
        self._depot = Depot(*lue, connexion=self.connexion) if lue else None
        self._sha = self._doute = None
        self._echecs_cle = self._echecs_depot = self._refus_lecture = 0
        self._attendre_jusqua = self._pause_depot = self._prochaine_lecture = 0.0
        if lue:
            self._message = None
            print("Dépôt privé : clé trouvée", flush=True)
        elif signature:
            self._dire("fichier de la clé illisible : relancer cle-depot.sh")

    def _dire(self, probleme):
        """Une ligne dans le journal quand la situation change, pas à chaque essai."""
        if probleme != self._message:
            self._message = probleme
            print("Dépôt privé :", probleme or "tout va bien", flush=True)

    def _essayer(self, action, quoi):
        """Lance une demande. Les problèmes n'arrêtent jamais le lecteur : on espace les essais."""
        t = time.monotonic()
        try:
            action()
            self._echecs_cle = 0
            if quoi == "dépôt":
                self._echecs_depot = 0
            else:
                self._refus_lecture = 0
            if self._message and self._message.startswith((quoi, "clé", "GitHub")):
                self._dire(None)
        except Attente as e:
            self._attendre_jusqua = t + e.secondes
            self._dire("GitHub demande d'attendre")
        except DepotPublic:
            self._pause_depot = t + _espacer(ESPACER_REFUS, self._echecs_depot)
            self._echecs_depot += 1
            self._dire("dépôt refusé par le lecteur : ce dépôt GitHub n'est pas privé")
        except Refus as e:
            if e.code == 401:
                self._attendre_jusqua = t + _espacer(ESPACER_REFUS, self._echecs_cle)
                self._echecs_cle += 1
                self._dire("clé refusée ou expirée : relancer cle-depot.sh avec une nouvelle clé")
            elif quoi == "lecture":
                # 404 : pas encore de réglages dans le dépôt, on regarde à chaque fois. Sinon, on espace.
                if e.code != 404:
                    self._prochaine_lecture = t + _espacer(ESPACER_REFUS, self._refus_lecture)
                    self._refus_lecture += 1
                self._dire("lecture : reglages.json introuvable, ou dépôt interdit à cette clé" if e.code == 404
                           else f"lecture refusée (réponse {e.code})")
            else:
                self._pause_depot = t + _espacer(ESPACER_REFUS, self._echecs_depot)
                self._echecs_depot += 1
                self._dire(f"dépôt de l'état refusé (réponse {e.code}) : la clé doit pouvoir écrire (Contents)")
        except (Panne, Conflit) as e:
            if quoi == "dépôt":
                self._pause_depot = t + _espacer(ESPACER_PANNE, self._echecs_depot)
                self._echecs_depot += 1
            self._dire(f"{quoi} : {e or 'conflit'}")

    # Réglages

    def _lire_reglages(self):
        lu = self._depot.lire(reglages.FICHIER_DEPOT, BRANCHE_REGLAGES, self._etag)
        self._lu = time.monotonic()
        self._comparer_heures()
        if lu is None:
            return                          # pas changé
        octets, etag = lu
        version = depot.empreinte_git(octets)
        bons, refuses = reglages.lire_octets(octets)
        # Une valeur absente ou fausse ne change rien : la dernière bonne reste.
        recus = {**self.recus, **bons}
        for r in refuses:
            if r not in self.refuses:
                print("Dépôt privé : réglage ignoré,", r["reglage"], ":", r["raison"], flush=True)
        nouvelle = version != self.version
        self.recus, self.refuses, self.version = recus, refuses, version
        try:
            reglages.garder(self.dossier, recus, refuses, etag, version)
        except OSError as e:
            print("Dépôt privé : réglages non gardés :", type(e).__name__, flush=True)
        self._etag = etag
        self.appliquer(recus)
        if nouvelle:
            self._arrivee()

    # État

    def _deposer_si_change(self):
        # Demandé avant l'état : ce qui était en place à ce moment y est.
        dite = self.version if self._nouveaux is None or self.en_place()[0] else self._dite
        etat = self.etat()
        if etat is None:
            return
        empreinte = empreinte_etat(etat)
        if self._doute and self._deja_recu() and not self._dernier.is_set():
            return                          # le dépôt coupé était arrivé : les 5 min comptent depuis lui
        pareil = empreinte == self._empreinte
        if pareil:
            self._dire_version(dite)
            if not self._rappel():
                return
        # Vérifié à chaque dépôt : l'état ne doit jamais aller dans un dépôt devenu public.
        if self._depot.infos().get("private") is not True:
            raise DepotPublic()
        # La date de l'état est l'heure de GitHub, reçue à l'instant : celle du Pi peut être fausse, et
        # le site compte le temps sans nouvelles. Si GitHub ne la donne pas, c'est celle du lecteur.
        heure = date = None
        if self._depot.heure is not None:
            heure = self._depot.heure[0] + time.monotonic() - self._depot.heure[1]
            date = datetime.fromtimestamp(heure).astimezone().isoformat(timespec="seconds")
        elif pareil:
            return                          # une date fausse ne donnerait aucune nouvelle
        texte = en_texte(etat, date)
        self._doute = (texte, empreinte, dite, heure)       # si la réponse se perd, on saura vérifier
        self._ecrire(texte)
        self._depot_fait(texte, empreinte, dite, heure)

    def _rappel(self):
        """Rien n'a changé : faut-il déposer quand même, pour dire que le lecteur est allumé ? Compté
        avec l'heure sûre de GitHub : c'est juste aussi après un redémarrage, quand l'horloge du Pi
        ne sait pas combien de temps il est resté éteint."""
        heure = self.heure_sure()
        if not RAPPEL or heure is None or self._dernier.is_set():
            return False
        return self._depose_heure is None or abs(heure - self._depose_heure) >= RAPPEL

    def _deja_recu(self):
        """Un dépôt a été coupé avant la réponse de GitHub : le fichier est-il arrivé ?"""
        texte, empreinte, dite, heure = self._doute
        self._sha = self._depot.empreinte(self.fichier_etat, BRANCHE_ETAT)
        self._doute = None
        if self._sha != depot.empreinte_git(texte):
            return False
        self._depot_fait(texte, empreinte, dite, heure)
        return True

    def _ecrire(self, texte):
        for _ in range(3):
            try:
                if self._sha is None:
                    self._sha = self._depot.empreinte(self.fichier_etat, BRANCHE_ETAT)
                self._depot.ecrire(self.fichier_etat, BRANCHE_ETAT, texte, self._sha)
                return
            except Conflit:
                self._sha = None            # changé ailleurs, ou deux écritures en même temps : on relit
            except Refus as e:
                if e.code not in (404, 422):
                    raise
                if not self._depot.branche_existe(BRANCHE_ETAT) and self._creer_branche(texte):
                    return
                self._sha = None
        raise Conflit("le fichier d'état change sans arrêt")

    def _creer_branche(self, texte):
        """Premier dépôt : la branche n'existe pas. Renvoie False si elle vient d'être créée ailleurs."""
        try:
            self._depot.creer_branche(BRANCHE_ETAT, self.fichier_etat, texte)
            return True
        except Refus as e:
            if e.code != 422:
                raise
        except Conflit:
            pass
        return False

    def _dire_version(self, dite):
        self._dite = dite
        if dite == self.version:
            self._nouveaux = None

    def _depot_fait(self, texte, empreinte, dite, heure):
        self._sha, self._empreinte, self._doute = depot.empreinte_git(texte), empreinte, None
        self._depose_heure = heure
        self._depose = time.monotonic()
        self._prochain_depot = self._depose + DEPOT
        self._dire_version(dite)
        try:
            tmp = self.dossier / (FICHIER_SUIVI + ".tmp")
            tmp.write_text(json.dumps({"fichier": self.fichier_etat, "empreinte": empreinte, "moment": time.time(),
                                       "version": dite, "heure": heure}))
            tmp.replace(self.dossier / FICHIER_SUIVI)
        except OSError:
            pass                            # au pire, un dépôt de plus après un redémarrage

    def _lire_suivi(self):
        """Après un redémarrage : ne pas déposer deux fois le même état, et garder les 5 min. Une
        version de reglages.json reçue juste avant l'arrêt, et pas encore dite, le sera."""
        try:
            suivi = json.loads((self.dossier / FICHIER_SUIVI).read_text())
            if suivi["fichier"] != self.fichier_etat:
                return
            depuis = time.time() - float(suivi["moment"])
            self._empreinte = str(suivi["empreinte"])
            self._dite = suivi.get("version", self.version)
            heure = suivi.get("heure")
            self._depose_heure = None if heure is None else float(heure)
            if self._dite != self.version:
                self._arrivee()
            if 0 <= depuis < DEPOT:         # l'heure du Pi peut être fausse au démarrage
                self._prochain_depot = max(self._prochain_depot, time.monotonic() + DEPOT - depuis)
        except (OSError, ValueError, KeyError, TypeError):
            pass

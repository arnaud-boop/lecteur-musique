"""Podcasts d'histoires : téléchargement automatique des derniers épisodes.

Quand le lecteur a Internet, il lit le flux RSS de chaque podcast choisi par les parents
(réglage « podcasts » de local/lecteur.json), au plus toutes les 6 heures, et télécharge
les derniers épisodes dans le dossier de musique. Chaque podcast a son dossier, qui
devient une playlist hors ligne (voir bibliotheque.charger_locales).

Règles :
- on garde les N derniers épisodes (réglage « episodes_par_podcast », 20 par défaut) ;
- un épisode qui a un cœur n'est jamais effacé, ni l'épisode en cours : ils sont gardés
  en plus des N ;
- sont ignorés : les épisodes de moins de 3 min, les doublons (même titre) et les
  épisodes sans vrai titre (« Podcasts natifs du... ») ;
- le lecteur n'efface que les fichiers qu'il a téléchargés lui-même, jamais ceux des parents ;
- un fichier n'apparaît dans la liste qu'une fois complet : il est d'abord écrit sous un
  nom caché (qui commence par un point), puis renommé ;
- sans Internet, avec un flux illisible ou sans place, on garde ce qu'on a ;
- podcast retiré par les parents (absent d'une liste valide, reçue du dépôt privé) : il n'est plus
  mis à jour, et ses fichiers sont effacés après 30 jours, même ceux qui ont un cœur. Les 30 jours
  se comptent avec l'heure de GitHub, jamais avec celle du Pi, qui peut être fausse. Remis avant,
  il retrouve ses fichiers ;
- un podcast dont l'adresse mène, après redirection, à un autre podcast de la liste n'est pas
  téléchargé une deuxième fois.

Chaque dossier de podcast a un fichier caché `.podcast.json` : l'adresse du flux (et celle où elle
mène), le titre du podcast, les épisodes téléchargés (fichier, titre, date, durée, image), la date de
la prochaine vérification et, pour un podcast retiré, depuis quand. Le nom d'un fichier ne change jamais : les avis et les reprises l'utilisent.
Les images des épisodes sont dans le dossier caché `.images`.
"""
import contextlib
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

from PIL import Image

NS = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}
MANIFESTE = ".podcast.json"
IMAGES = ".images"
POCHETTE = "cover.jpg"
POCHETTES = ("cover.jpg", "cover.jpeg", "cover.png", "folder.jpg", "folder.png", "pochette.jpg", "pochette.png")
AGENT = "lecteur-musique/1.0"     # User-Agent générique, sans donnée personnelle

VERIFIER = 6 * 3600       # un flux est lu au plus toutes les 6 heures
REESSAI = 3600            # après un échec : 1 h, puis 2 h, 4 h, sans dépasser 6 h
ATTENTE = 60.0            # le fil des podcasts regarde toutes les minutes s'il a du travail
DELAI = 30                # secondes sans réponse avant d'abandonner
GARDER_RETIRE = 30 * 86400  # fichiers d'un podcast retiré : effacés après 30 jours
DUREE_MIN = 180           # épisodes de moins de 3 min ignorés (bandes-annonces)
MARGE = 200 * 1024 * 1024           # place toujours laissée libre
TAILLE_INCONNUE = 50 * 1024 * 1024  # taille supposée d'un épisode, si le flux ne la donne pas
TAILLE_FLUX_MAX = 20 * 1024 * 1024
TAILLE_IMAGE_MAX = 10 * 1024 * 1024
COTE_IMAGE = 300          # images gardées en 300 x 300 pixels au plus
BLOC = 256 * 1024

SANS_VRAI_TITRE = re.compile(r"^podcasts?\s+natifs?\b", re.IGNORECASE)
TYPES = {"audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/x-m4a": ".m4a", "audio/m4a": ".m4a",
         "audio/mp4": ".m4a", "audio/aac": ".aac", "audio/ogg": ".ogg", "audio/opus": ".opus",
         "audio/flac": ".flac", "audio/wav": ".wav", "audio/x-wav": ".wav"}
EXTENSIONS = set(TYPES.values()) | {".aif", ".aiff"}
ERREURS_RESEAU = (OSError, http.client.HTTPException, ValueError)   # URLError et délais sont des OSError


class PlusDePlace(Exception):
    pass


class Interrompu(Exception):
    """Téléchargement arrêté par le lecteur (veille) : ce n'est pas un échec."""


# Lecture du flux

def _propre(texte):
    """Titre propre : espaces insécables et doubles retirés, accents en un seul caractère."""
    texte = unicodedata.normalize("NFC", texte or "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", texte).strip()


def _duree(texte):
    """« 00:11:49 », « 11:49 » ou « 709 » -> secondes ; None si absente ou illisible."""
    if not texte or not texte.strip():
        return None
    try:
        secondes = 0.0
        for partie in texte.strip().split(":"):
            secondes = secondes * 60 + float(partie)
        return secondes
    except ValueError:
        return None


def _date(texte):
    try:
        return parsedate_to_datetime(texte.strip()).timestamp()
    except (TypeError, ValueError, AttributeError, IndexError):
        return 0.0


def _entier(texte):
    try:
        return max(0, int(texte))
    except (TypeError, ValueError):
        return 0


def lire_flux(donnees):
    """Lit un flux RSS. Renvoie {"titre", "image", "episodes"}. ValueError s'il est illisible."""
    try:
        racine = ET.fromstring(donnees)
    except ET.ParseError as e:
        raise ValueError(f"flux illisible ({e})") from None
    canal = racine.find("channel")
    if canal is None:
        raise ValueError("flux illisible (pas de <channel>)")
    image = canal.find("itunes:image", NS)
    episodes = []
    for rang, item in enumerate(canal.findall("item")):
        fichier = item.find("enclosure")
        if fichier is None or not (fichier.get("url") or "").strip():
            continue
        url = fichier.get("url").strip()
        image_ep = item.find("itunes:image", NS)
        episodes.append({
            "guid": (item.findtext("guid") or "").strip() or url,
            "titre": _propre(item.findtext("title")),
            "date": _date(item.findtext("pubDate")),
            "duree": _duree(item.findtext("itunes:duration", namespaces=NS)),
            "url": url,
            "type": (fichier.get("type") or "").lower().strip(),
            "longueur": _entier(fichier.get("length")),
            "image": (image_ep.get("href") or "").strip() or None if image_ep is not None else None,
            "rang": rang,
        })
    return {
        "titre": _propre(canal.findtext("title")),
        "image": ((image.get("href") or "").strip() if image is not None else "") or
                 (canal.findtext("image/url") or "").strip() or None,
        "episodes": episodes,
    }


def cle_titre(titre):
    """Deux titres qui ne diffèrent que par la ponctuation, les accents ou les majuscules
    sont le même épisode (doublon)."""
    t = unicodedata.normalize("NFKD", titre).casefold()
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", t).strip()


def choisir(episodes, n, presents=()):
    """Les n épisodes à garder, du plus récent au plus ancien.

    Ignorés : moins de 3 min, sans vrai titre, doublons. Entre deux doublons, on garde
    l'exemplaire déjà téléchargé (`presents` : ses guid), sinon le plus récent.
    """
    valides = [e for e in episodes
               if cle_titre(e["titre"]) and not SANS_VRAI_TITRE.match(e["titre"])
               and not (e["duree"] is not None and e["duree"] < DUREE_MIN)]
    valides.sort(key=lambda e: (-e["date"], e["rang"]))   # à date égale : l'ordre du flux
    retenu = {}
    for e in valides:
        if e["guid"] in presents:
            retenu.setdefault(cle_titre(e["titre"]), e["guid"])
    resultat, vus = [], set()
    for e in valides:
        if e["guid"] in vus or retenu.setdefault(cle_titre(e["titre"]), e["guid"]) != e["guid"]:
            continue
        vus.add(e["guid"])
        resultat.append(e)
    return resultat[:max(0, n)]


# Noms de fichiers et de dossiers

def _nom_fichier_propre(titre, longueur=80):
    """Nom de fichier sans accents ni caractères spéciaux : il ne change jamais ensuite."""
    t = titre.translate(str.maketrans({"\u2019": "'", "\u2018": "'", "\u201c": "", "\u201d": "",
                                       "\u00ab": "", "\u00bb": "", "\u2014": "-", "\u2013": "-"}))
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    t = re.sub(r'[/\\:*?"<>|\x00-\x1f]', " ", t)
    t = re.sub(r"\s+", " ", t).strip(" .")
    if len(t) > longueur:
        t = t[:longueur].rsplit(" ", 1)[0].strip(" .,;-")
    return t or "episode"


def _nom_dossier(nom):
    t = re.sub(r"[/\\:\x00-\x1f]", " ", unicodedata.normalize("NFC", nom or ""))
    t = re.sub(r"\s+", " ", t).strip(" .")
    return t[:60].strip(" .") or "Podcast"


def _extension(episode):
    ext = os.path.splitext(urllib.request.urlparse(episode["url"]).path)[1].lower()
    if ext in EXTENSIONS:
        return ext
    return TYPES.get(episode["type"].split(";")[0], ".mp3")


def cle_flux(podcast):
    """Ce qui identifie un podcast : son adresse, sans http:// ni https://.
    podcast : une adresse, ou {"flux", "nom"}."""
    flux = podcast.get("flux") if isinstance(podcast, dict) else podcast
    return re.sub(r"^https?://", "", flux if isinstance(flux, str) else "", flags=re.IGNORECASE)


def _raison(erreur):
    """Pourquoi un flux n'a pas été lu, pour les parents. Jamais l'adresse ni le détail."""
    if isinstance(erreur, urllib.error.HTTPError):
        return f"adresse refusée par le site du podcast (réponse {erreur.code})"
    if isinstance(erreur, ValueError):
        return "cette adresse ne donne pas un podcast"
    return "le site du podcast ne répond pas"


def _lire_json(fichier):
    try:
        donnees = json.loads(fichier.read_text(encoding="utf-8"))
        return donnees if isinstance(donnees, dict) else None
    except (OSError, ValueError):
        return None


def _sha(fichier):
    try:
        return hashlib.sha1(fichier.read_bytes()).hexdigest()
    except OSError:
        return None


def _ecrire_json(fichier, donnees):
    tmp = fichier.with_name(fichier.name + ".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(fichier)


# Téléchargements

class Podcasts:
    """Le fil des podcasts. Il ne touche jamais à l'état du lecteur : il lui demande ce qui
    est protégé (`proteges`) et le prévient quand les fichiers ont changé (`apres_changement`)."""

    def __init__(self, dossier_musique, reglages, en_ligne=lambda: True, proteges=lambda: set(),
                 apres_changement=lambda: None, horloge=time.time, place_libre=None,
                 liste_recue=lambda: None, heure_sure=lambda: None, en_cours=lambda: ""):
        self.dossier = Path(dossier_musique)
        self.reglages = reglages            # () -> (liste des podcasts, nombre d'épisodes)
        self.en_ligne = en_ligne            # () -> bool
        self.proteges = proteges            # () -> adresses « local:... » à ne pas effacer, ou None
        self.apres_changement = apres_changement
        self.liste_recue = liste_recue      # () -> liste valide reçue des parents, ou None
        self.heure_sure = heure_sure        # () -> l'heure de GitHub, ou None si elle n'est pas sûre
        self.en_cours = en_cours            # () -> adresse du fichier en cours, "" si aucun, None si pas de réponse
        self.horloge = horloge
        self.place_libre = place_libre or (lambda dossier: shutil.disk_usage(dossier).free)
        self._echecs = {}                   # flux -> nombre d'échecs de suite
        self._prochaine = {}                # flux -> prochain essai après un échec
        self._finales = {}                  # podcast -> adresse où il mène, après redirection
        self.erreurs = {}                   # podcast -> pourquoi il n'est pas à jour, pour les parents
        self.doublons = {}                  # podcast -> l'autre podcast de la liste qui est le même
        self._arret = threading.Event()
        self._suspendu = threading.Event()  # veille : aucune nouvelle vérification ne commence
        self._interrompu = threading.Event()  # veille, après l'attente : arrêter le téléchargement
        self.occupe = False                 # une vérification (lecture du flux, téléchargements) est en cours

    def demarrer(self):
        threading.Thread(target=self._boucle, name="podcasts", daemon=True).start()

    def arreter(self):
        self._arret.set()

    # Veille du lecteur

    def suspendre(self):
        """Plus de nouvelle vérification ; celle en cours continue."""
        self._suspendu.set()

    def interrompre(self):
        """Arrête proprement le téléchargement en cours : le fichier partiel est effacé, et
        l'épisode sera téléchargé à la prochaine vérification après reprendre()."""
        self._interrompu.set()

    def reprendre(self):
        self._interrompu.clear()
        self._suspendu.clear()

    def _stop(self):
        return self._arret.is_set() or self._interrompu.is_set()

    def _boucle(self):
        while not self._arret.is_set():
            try:
                self.verifier()
            except Exception:
                traceback.print_exc()
            self._arret.wait(ATTENTE)

    # Une vérification

    def verifier(self):
        """Met à jour chaque podcast dont c'est l'heure. Renvoie le nombre de podcasts lus."""
        liste, n = self.reglages()
        lus = 0
        if not self._suspendu.is_set():
            self._suivre_retraits(liste or [])
        self._oublier_doublons(liste or [])
        for podcast in liste or []:
            flux, nom = (podcast, None) if isinstance(podcast, str) else (podcast.get("flux"), podcast.get("nom"))
            if self._arret.is_set() or self._suspendu.is_set():
                break
            if not flux:
                continue
            if not self.en_ligne():
                break
            if self._a_verifier(flux):
                self.mettre_a_jour(flux, nom, n, liste)
                lus += 1
        return lus

    def _a_verifier(self, flux):
        maintenant = self.horloge()
        trouve = self._trouver(flux)
        prochaine = max(trouve[1].get("prochaine", 0) if trouve else 0, self._prochaine.get(flux, 0))
        # Le Pi n'a pas d'horloge à pile : si l'heure a reculé, on ne reste pas bloqué.
        return maintenant >= prochaine or prochaine - maintenant > VERIFIER

    def _echec(self, flux, maintenant):
        k = self._echecs.get(flux, 0)
        self._echecs[flux] = k + 1
        return maintenant + min(VERIFIER, REESSAI * 2 ** k)

    def mettre_a_jour(self, flux, nom=None, n=20, liste=()):
        """Lit le flux, télécharge les nouveaux épisodes et efface les anciens.
        Renvoie True si les fichiers ont changé."""
        self.occupe = True
        try:
            return self._mettre_a_jour(flux, nom, n, liste)
        finally:
            self.occupe = False

    def _mettre_a_jour(self, flux, nom, n, liste):
        maintenant, cle = self.horloge(), cle_flux(flux)
        try:
            donnees, finale = self._lire(flux, TAILLE_FLUX_MAX, avec_adresse=True)
            info = lire_flux(donnees)
        except ERREURS_RESEAU as e:
            print("Podcasts :", flux, "non lu :", e, flush=True)
            if self.en_ligne():
                self.erreurs[cle] = _raison(e)
            self._prochaine[flux] = self._echec(flux, maintenant)
            trouve = self._trouver(flux)
            if trouve:
                trouve[1]["prochaine"] = self._prochaine[flux]
                _ecrire_json(trouve[0] / MANIFESTE, trouve[1])
            return False
        self.erreurs.pop(cle, None)
        self._finales[cle] = cle_flux(finale)
        autre = self._meme_podcast(cle, liste)
        self.doublons.pop(cle, None)
        if autre:
            print("Podcasts : même podcast qu'un autre de la liste, non téléchargé :", flux, flush=True)
            self.doublons[cle] = autre
            self._prochaine[flux] = maintenant + VERIFIER
            return False
        dossier, manif = self._dossier_podcast(flux, nom or info["titre"])
        manif["titre"], manif["finale"] = info["titre"], cle_flux(finale)
        self._nettoyer(dossier)
        change = self._pochette(dossier, manif, info["image"])
        presents = {g for g, ep in manif["episodes"].items() if (dossier / ep["fichier"]).is_file()}
        complet, interrompu, echecs_de_suite = True, False, 0
        choisis = choisir(info["episodes"], n, presents)
        if not choisis and n > 0:
            self.erreurs[cle] = "aucun épisode de plus de 3 minutes dans ce podcast"
        for episode in choisis:
            if episode["guid"] in presents:
                continue
            if self._stop():
                complet, interrompu = False, True
                break
            if not self.en_ligne() or echecs_de_suite >= 2:
                complet = False   # Internet coupé : on s'arrête, on réessaiera plus tard
                break
            try:
                self._episode(dossier, manif, episode)
                change = True
                echecs_de_suite = 0
            except Interrompu:
                print("Podcasts : téléchargement arrêté (veille), il reprendra plus tard", flush=True)
                complet, interrompu = False, True
                break
            except PlusDePlace:
                print("Podcasts : plus assez de place, on garde ce qu'on a", flush=True)
                self.erreurs[cle] = "plus assez de place sur le lecteur"
                complet = False
                break
            except ERREURS_RESEAU as e:
                # Un seul épisode abîmé ne doit pas bloquer les autres.
                print("Podcasts : épisode non téléchargé :", episode["titre"], ":", e, flush=True)
                complet = False
                echecs_de_suite += 1
        if self._effacer_anciens(dossier, manif, n):
            change = True
        if complet:
            self._echecs.pop(flux, None)
            self._prochaine.pop(flux, None)
            manif["prochaine"] = maintenant + VERIFIER
        elif interrompu:
            # Arrêté par la veille : on reprendra à la première vérification après le réveil.
            self._prochaine.pop(flux, None)
            manif["prochaine"] = maintenant
        else:
            manif["prochaine"] = self._prochaine[flux] = self._echec(flux, maintenant)
        manif["verifie"] = maintenant
        _ecrire_json(dossier / MANIFESTE, manif)
        if change:
            self.apres_changement()
        return change

    # Même podcast avec deux adresses

    def _meme_podcast(self, cle, liste):
        """L'autre podcast de la liste qui mène à la même adresse, s'il passe avant celui-ci. Passe
        avant : celui qui a déjà un dossier, puis celui qui a l'adresse finale, puis l'ordre de la
        liste. Un seul des deux est donc téléchargé, et toujours le même."""
        cles = [cle_flux(p) for p in liste or []]
        finale = self._finale(cle)

        def rang(c):
            return (self._trouver(c) is not None, c == finale, -(cles.index(c) if c in cles else len(cles)))
        memes = [c for c in cles if c != cle and finale in (c, self._finale(c))]
        meilleur = max(memes, key=rang, default=None)
        return meilleur if meilleur and rang(meilleur) > rang(cle) else None

    def _finale(self, cle):
        if cle not in self._finales:
            trouve = self._trouver(cle)
            if not trouve or not trouve[1].get("finale"):
                return None
            self._finales[cle] = trouve[1]["finale"]
        return self._finales[cle]

    def _oublier_doublons(self, liste):
        """L'autre podcast n'est plus dans la liste : celui-ci peut être téléchargé tout de suite."""
        cles = {cle_flux(p): p for p in liste}
        for cle, autre in list(self.doublons.items()):
            if cle not in cles or autre not in cles:
                del self.doublons[cle]
                for flux in [f for f in self._prochaine if cle_flux(f) == cle]:
                    del self._prochaine[flux]
        for cle in [c for c in self.erreurs if c not in cles]:
            del self.erreurs[cle]

    # Podcast retiré par les parents

    def _suivre_retraits(self, liste):
        """« Retiré » : absent de la liste du lecteur ET d'une liste valide, reçue des parents. Sans
        liste reçue (fichier illisible, réglage refusé, pas de clé), rien ne change."""
        gardes = {cle_flux(p) for p in liste}
        recue = self.liste_recue()
        heure = self.heure_sure()
        for dossier, manif in self._dossiers():
            retire = manif.get("retire")
            if cle_flux(manif.get("flux")) in gardes:
                if retire is not None:
                    del manif["retire"]             # remis à temps : il a encore ses fichiers
                    _ecrire_json(dossier / MANIFESTE, manif)
                continue
            if recue is None or cle_flux(manif.get("flux")) in {cle_flux(p) for p in recue}:
                continue
            depuis = retire.get("depuis") if isinstance(retire, dict) else None
            if retire is None or (depuis is None and heure is not None):
                manif["retire"] = {"depuis": heure}  # None : l'heure n'est pas sûre, on ne compte pas encore
                _ecrire_json(dossier / MANIFESTE, manif)
            elif depuis is not None and heure is not None and heure - depuis >= GARDER_RETIRE:
                self._effacer_podcast(dossier, manif)

    def _effacer_podcast(self, dossier, manif):
        """Efface ce que le lecteur a téléchargé, et le dossier s'il est vide. Les fichiers ajoutés
        par les parents restent."""
        fichiers = [ep["fichier"] for ep in manif["episodes"].values()
                    if isinstance(ep.get("fichier"), str) and Path(ep["fichier"]).name == ep["fichier"]]
        en_cours = self.en_cours()
        if en_cours is None or en_cours in {self._uri(dossier, f) for f in fichiers}:
            return                              # elle l'écoute encore : au prochain passage
        for fichier in fichiers:
            (dossier / fichier).unlink(missing_ok=True)
        self._nettoyer(dossier)
        for image in dossier.joinpath(IMAGES).glob("*.jpg"):
            image.unlink(missing_ok=True)
        # Sans empreinte connue, la pochette est peut-être celle des parents : elle reste.
        if manif.get("pochette") == POCHETTE and manif.get("pochette_sha") and manif["pochette_sha"] == _sha(dossier / POCHETTE):
            (dossier / POCHETTE).unlink(missing_ok=True)
        # En dernier : après une coupure de courant, on finit au prochain passage.
        (dossier / MANIFESTE).unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            (dossier / IMAGES).rmdir()
        with contextlib.suppress(OSError):
            dossier.rmdir()                     # refusé s'il reste un fichier des parents
        print("Podcasts : retiré depuis 30 jours, fichiers effacés :", dossier.name, flush=True)
        self.apres_changement()

    # Dossiers

    def _dossiers(self):
        """Les dossiers de podcast : (dossier, .podcast.json)."""
        if not self.dossier.is_dir():
            return
        for sous in list(self.dossier.iterdir()):
            if sous.is_dir() and not sous.name.startswith("."):
                manif = _lire_json(sous / MANIFESTE)
                if manif:
                    if not isinstance(manif.get("episodes"), dict):
                        manif["episodes"] = {}
                    yield sous, manif

    def _trouver(self, flux):
        """Le dossier de ce podcast et son .podcast.json, ou None. La même adresse en http et en
        https est le même podcast ; si les deux dossiers existent, l'adresse exacte passe avant."""
        voisin = None
        for sous, manif in self._dossiers():
            if cle_flux(manif.get("flux")) == cle_flux(flux):
                if manif["flux"] == flux:
                    return sous, manif
                voisin = voisin or (sous, manif)
        return voisin

    def _dossier_podcast(self, flux, nom):
        """Dossier existant (même si le titre du podcast a changé), sinon un nouveau."""
        trouve = self._trouver(flux)
        if trouve:
            dossier, manif = trouve
            if manif["flux"] != flux:           # http devenu https : même dossier, nouvelle adresse
                manif["flux"] = flux
                _ecrire_json(dossier / MANIFESTE, manif)
            return trouve
        base = _nom_dossier(nom)
        dossier, k = self.dossier / base, 2
        while dossier.exists():                 # jamais dans un dossier des parents
            dossier, k = self.dossier / f"{base} ({k})", k + 1
        dossier.mkdir(parents=True)
        manif = {"flux": flux, "pochette": None, "episodes": {}}
        _ecrire_json(dossier / MANIFESTE, manif)
        print("Podcasts : nouveau dossier", dossier.name, flush=True)
        return dossier, manif

    def _nettoyer(self, dossier):
        """Fichiers partiels laissés par une coupure de courant : toujours les nôtres."""
        for f in dossier.glob(".*.part"):
            f.unlink(missing_ok=True)
        for f in dossier.joinpath(IMAGES).glob(".*.part"):
            f.unlink(missing_ok=True)

    def _uri(self, dossier, fichier):
        return "local:" + (dossier / fichier).relative_to(self.dossier).as_posix()

    # Réseau

    def _ouvrir(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": AGENT})
        return urllib.request.urlopen(req, timeout=DELAI)   # suit les redirections (301)

    def _lire(self, url, maximum, avec_adresse=False):
        with self._ouvrir(url) as r:
            donnees, finale = r.read(maximum + 1), r.geturl()
        if len(donnees) > maximum:
            raise ValueError("fichier trop gros")
        return (donnees, finale) if avec_adresse else donnees

    def _episode(self, dossier, manif, episode):
        """Télécharge un épisode sous un nom caché, puis le rend visible une fois complet."""
        if self.place_libre(dossier) < (episode["longueur"] or TAILLE_INCONNUE) + MARGE:
            raise PlusDePlace()
        fichier = self._nom_libre(dossier, manif, episode)
        partiel = dossier / f".{fichier}.part"
        try:
            with self._ouvrir(episode["url"]) as r:
                attendu = _entier(r.headers.get("Content-Length"))
                if attendu and self.place_libre(dossier) < attendu + MARGE:
                    raise PlusDePlace()
                recu = 0
                with open(partiel, "wb") as f:
                    while not self._stop():
                        bloc = r.read1(BLOC)   # ce qui est arrivé, sans attendre 256 Ko : l'arrêt est rapide
                        if not bloc:
                            break
                        f.write(bloc)
                        recu += len(bloc)
                    f.flush()
                    os.fsync(f.fileno())
            if self._stop():
                raise Interrompu()
            if not recu or (attendu and recu != attendu):
                raise ValueError(f"fichier incomplet ({recu} octets sur {attendu or '?'})")
            image = self._image(dossier, episode["image"])
            manif["episodes"][episode["guid"]] = {
                "fichier": fichier, "titre": episode["titre"], "date": episode["date"],
                "duree": episode["duree"], "image": image,
            }
            _ecrire_json(dossier / MANIFESTE, manif)
            partiel.replace(dossier / fichier)
        except BaseException:
            partiel.unlink(missing_ok=True)
            raise
        print("Podcasts : nouvel épisode", dossier.name, ":", episode["titre"], flush=True)

    def _nom_libre(self, dossier, manif, episode):
        date = time.strftime("%Y-%m-%d - ", time.localtime(episode["date"])) if episode["date"] else ""
        base = date + _nom_fichier_propre(episode["titre"])
        ext = _extension(episode)
        pris = {ep["fichier"] for ep in manif["episodes"].values()}
        nom = base + ext
        if nom in pris or (dossier / nom).exists():
            nom = f"{base} ({hashlib.sha1(episode['guid'].encode()).hexdigest()[:6]}){ext}"
        return nom

    # Images

    def _enregistrer_image(self, url, destination):
        """Télécharge une image et la garde en JPEG de 300 pixels au plus."""
        img = Image.open(io.BytesIO(self._lire(url, TAILLE_IMAGE_MAX)))
        img = img.convert("RGB")
        img.thumbnail((COTE_IMAGE, COTE_IMAGE))
        partiel = destination.with_name("." + destination.name + ".part")
        img.save(partiel, "JPEG", quality=88)
        partiel.replace(destination)

    def _image(self, dossier, url):
        """Image de l'épisode, dans .images (partagée s'il y en a plusieurs) ; None si absente."""
        if not url:
            return None
        nom = f"{IMAGES}/{hashlib.sha1(url.encode()).hexdigest()[:16]}.jpg"
        if not (dossier / nom).exists():
            try:
                (dossier / IMAGES).mkdir(exist_ok=True)
                self._enregistrer_image(url, dossier / nom)
            except Exception as e:   # image illisible ou réseau : on gardera celle du podcast
                print("Podcasts : image non lue :", e, flush=True)
                return None
        return nom

    def _pochette(self, dossier, manif, url):
        """Pochette du podcast (cover.jpg). Jamais à la place d'une pochette des parents."""
        if not url:
            return False
        a_nous = manif.get("pochette") == POCHETTE
        if (a_nous and (dossier / POCHETTE).exists()) or (not a_nous and any((dossier / p).exists() for p in POCHETTES)):
            if a_nous:
                manif.setdefault("pochette_sha", _sha(dossier / POCHETTE))
            return False
        try:
            self._enregistrer_image(url, dossier / POCHETTE)
        except Exception as e:
            print("Podcasts : pochette non lue :", e, flush=True)
            return False
        # L'empreinte dit plus tard si les parents ont mis la leur à la place.
        manif["pochette"], manif["pochette_sha"] = POCHETTE, _sha(dossier / POCHETTE)
        _ecrire_json(dossier / MANIFESTE, manif)
        return True

    # Effacement

    def _effacer_anciens(self, dossier, manif, n):
        """Garde les n épisodes les plus récents présents, plus ceux qui ont un cœur et
        l'épisode en cours. N'efface que des fichiers téléchargés par le lecteur."""
        for guid, ep in list(manif["episodes"].items()):
            if not (dossier / ep["fichier"]).is_file():   # effacé à la main : on l'oublie
                del manif["episodes"][guid]
        ordre = sorted(manif["episodes"].items(), key=lambda x: -(x[1].get("date") or 0))
        anciens = ordre[max(0, n):]
        change = False
        if anciens:
            proteges = self.proteges()
            if proteges is None:        # le lecteur ne répond pas : on n'efface rien cette fois
                return False
            for guid, ep in anciens:
                if self._uri(dossier, ep["fichier"]) in proteges:
                    continue
                (dossier / ep["fichier"]).unlink(missing_ok=True)
                del manif["episodes"][guid]
                change = True
                print("Podcasts : épisode effacé", dossier.name, ":", ep.get("titre"), flush=True)
        utilisees = {ep.get("image") for ep in manif["episodes"].values()}
        for image in dossier.joinpath(IMAGES).glob("*.jpg"):
            if f"{IMAGES}/{image.name}" not in utilisees:
                image.unlink(missing_ok=True)
        return change

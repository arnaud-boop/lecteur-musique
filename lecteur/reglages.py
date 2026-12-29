"""Réglages reçus du dépôt privé (reglages.json) : contrôle, et copie locale.

Règles :
- seuls les réglages de ACCEPTES peuvent venir du dépôt. Les réglages techniques (nom de
  l'appareil, adresse de Soloist, dossiers) restent dans local/lecteur.json ;
- chaque valeur est contrôlée. Un réglage faux est ignoré seul, avec sa raison : la dernière
  bonne valeur reste ;
- un réglage absent ne change rien ;
- une playlist peut avoir un nom affiché, choisi par les parents. Un nom faux est ignoré seul :
  la playlist reste, avec son nom de Spotify ;
- une radio a toujours un nom : un direct ne donne pas le sien ;
- un mot inconnu dans une playlist, un podcast ou une radio est ignoré seul, et signalé ;
- une raison ne répète jamais la valeur reçue ;
- les bons réglages sont gardés dans local/reglages_recus.json, pour les redémarrages sans
  Internet. local/lecteur.json n'est jamais réécrit.
"""
import json
import os
import re

FICHIER_RECUS = "reglages_recus.json"
FICHIER_DEPOT = "reglages.json"     # son nom dans le dépôt
FORME_PLAYLIST = re.compile(r"spotify:playlist:[A-Za-z0-9]{22}")
FORME_CLE = re.compile(r"[a-z0-9_]{1,40}")
FORME_VERSION = re.compile(r"[0-9a-f]{40}")
# La même forme que dans docs/regles.js : le site et le lecteur acceptent les mêmes adresses.
FORME_FLUX = re.compile(r"https://[a-z0-9_-]+(\.[a-z0-9_-]+)+(:\d{1,5})?([/?#][!-~]*)?", re.IGNORECASE | re.ASCII)
FORME_HTTP = re.compile(r"http://[!-~]*", re.IGNORECASE)
NOM_MAX = 60                        # caractères du nom affiché d'une playlist, d'un podcast ou d'une radio
PLAYLISTS_MAX = 50
PODCASTS_MAX = 30
RADIOS_MAX = 10
FLUX_MAX = 1000                     # caractères de l'adresse d'un podcast ou d'une radio
REFUS_MAX = 15                      # au plus 15 réglages refusés dans l'état


class Faux(Exception):
    """Valeur refusée ; le texte est la raison, pour les parents."""


def _entier(minimum, maximum, unite=""):
    def controler(valeur, signaler):
        # True est un nombre pour Python ; 30.0 est accepté comme 30.
        if isinstance(valeur, float) and valeur.is_integer():
            valeur = int(valeur)
        if isinstance(valeur, bool) or not isinstance(valeur, int):
            raise Faux("un nombre entier est attendu")
        if not minimum <= valeur <= maximum:
            raise Faux(f"attendu : de {minimum} à {maximum}{unite}")
        return valeur
    return controler


def _liste(valeur, maximum):
    if not isinstance(valeur, list):
        raise Faux("une liste est attendue")
    if len(valeur) > maximum:
        raise Faux(f"{maximum} au plus")
    return valeur


def _nom(valeur):
    """Le nom affiché, ou None s'il est absent ou vide. Faux s'il est illisible ou trop long."""
    if valeur is None:
        return None
    if not isinstance(valeur, str):
        raise Faux("nom illisible")
    nom = valeur.replace("\u00a0", " ").replace("\u202f", " ").strip(" ")    # espaces insécables : normales ici
    if len(nom) > NOM_MAX or not nom.isprintable():
        raise Faux(f"nom illisible ({NOM_MAX} caractères au plus)")
    return nom or None


def _mots_inconnus(element, connus, signaler, quoi):
    """Une faute de frappe (« Nom »), ou un mot d'une version plus récente du lecteur."""
    if any(mot not in connus for mot in element):
        signaler(f"{quoi} : mot inconnu ignoré (mots possibles : {' et '.join(connus)})")


def _playlists(valeur, signaler):
    """Une playlist : son adresse, ou {"adresse", "nom"} avec un nom affiché."""
    resultat = {}
    for i, playlist in enumerate(_liste(valeur, PLAYLISTS_MAX), 1):
        adresse, nom = (playlist.get("adresse"), playlist.get("nom")) if isinstance(playlist, dict) else (playlist, None)
        if not isinstance(adresse, str) or not FORME_PLAYLIST.fullmatch(adresse):
            raise Faux(f"adresse n° {i} : la forme attendue est spotify:playlist: suivi de 22 lettres et chiffres")
        if isinstance(playlist, dict):
            _mots_inconnus(playlist, ("adresse", "nom"), signaler, f"playlist n° {i}")
        if adresse in resultat:
            continue                        # déjà là : elle garde sa première place
        try:
            nom = _nom(nom)
        except Faux as e:
            signaler(f"playlist n° {i} : {e} ; son nom de Spotify est affiché")
            nom = None
        resultat[adresse] = {"adresse": adresse, "nom": nom} if nom else adresse
    if not resultat:
        raise Faux("la liste est vide")
    return list(resultat.values())


def _https(adresse, illisible):
    """illisible : la raison donnée pour une adresse illisible, qui commence par « podcast n° 1 : »."""
    if isinstance(adresse, str) and FORME_HTTP.fullmatch(adresse):
        raise Faux(f"{illisible.partition(' : ')[0]} : une adresse https:// est attendue")
    if not isinstance(adresse, str) or len(adresse) > FLUX_MAX or not FORME_FLUX.fullmatch(adresse):
        raise Faux(illisible)
    return adresse


def _flux(adresse, i):
    return _https(adresse, f"podcast n° {i} : adresse de flux illisible")


def _podcasts(valeur, signaler):
    resultat, vus = [], set()
    for i, podcast in enumerate(_liste(valeur, PODCASTS_MAX), 1):
        if isinstance(podcast, dict):
            flux = _flux(podcast.get("flux"), i)
            try:
                nom = _nom(podcast.get("nom"))
            except Faux as e:
                raise Faux(f"podcast n° {i} : {e}") from None
            _mots_inconnus(podcast, ("flux", "nom"), signaler, f"podcast n° {i}")
            podcast = {"flux": flux, "nom": nom} if nom else flux
        else:
            flux = podcast = _flux(podcast, i)
        if flux not in vus:
            vus.add(flux)
            resultat.append(podcast)
    return resultat


def _radios(valeur, signaler):
    resultat = {}
    for i, radio in enumerate(_liste(valeur, RADIOS_MAX), 1):
        if not isinstance(radio, dict):
            raise Faux(f"radio n° {i} : une adresse et un nom sont attendus")
        adresse = _https(radio.get("adresse"), f"radio n° {i} : adresse illisible")
        try:
            nom = _nom(radio.get("nom"))
        except Faux as e:
            raise Faux(f"radio n° {i} : {e}") from None
        if not nom:
            raise Faux(f"radio n° {i} : un nom est attendu")
        _mots_inconnus(radio, ("adresse", "nom"), signaler, f"radio n° {i}")
        resultat.setdefault(adresse, {"adresse": adresse, "nom": nom})      # deux fois la même : la première
    return list(resultat.values())


# Une veille de 0 min éteindrait le lecteur tout de suite, et 0 épisode effacerait tout : refusés.
ACCEPTES = {
    "playlists": _playlists,
    "podcasts": _podcasts,
    "radios": _radios,
    "episodes_par_podcast": _entier(1, 100),
    "volume": _entier(0, 100),
    "volume_max": _entier(0, 100),
    "veille_sans_musique": _entier(5, 720, " minutes"),
    "veille_avec_musique": _entier(5, 720, " minutes"),
    "attente_podcasts": _entier(0, 240, " minutes"),
}


def controler(donnees):
    """donnees : ce que contient reglages.json. Renvoie (bons réglages, refusés).
    Refusés : [{"reglage", "raison"}]."""
    if not isinstance(donnees, dict):
        return {}, [{"reglage": FICHIER_DEPOT, "raison": "des réglages entre { et } sont attendus"}]
    bons, refuses = {}, []
    for cle, valeur in donnees.items():
        if cle not in ACCEPTES:
            # Un nom inconnu vient de l'extérieur : on ne le répète que s'il ressemble à un réglage.
            refuses.append({"reglage": cle if FORME_CLE.fullmatch(cle) else "(nom illisible)",
                            "raison": "ce réglage n'existe pas, ou ne se change pas depuis le dépôt"})
            continue
        try:
            bons[cle] = ACCEPTES[cle](
                valeur, lambda raison, cle=cle: refuses.append({"reglage": cle, "raison": raison}))
        except Faux as e:
            refuses.append({"reglage": cle, "raison": str(e)})
    return bons, refuses[:REFUS_MAX]


def _constante(nom):
    raise ValueError(nom)           # NaN et Infinity ne sont pas du JSON


def lire_octets(octets):
    """Contrôle le contenu brut de reglages.json. Renvoie (bons réglages, refusés)."""
    try:
        donnees = json.loads(octets.decode("utf-8-sig"), parse_constant=_constante)
    except (ValueError, RecursionError) as e:
        ligne = f", ligne {e.lineno}" if isinstance(e, json.JSONDecodeError) else ""
        return {}, [{"reglage": FICHIER_DEPOT, "raison": f"fichier illisible (faute de JSON{ligne})"}]
    return controler(donnees)


# Copie locale

def charger(dossier):
    """Renvoie {"valeurs", "refuses", "etag", "version"} de la dernière lecture. Les valeurs sont contrôlées
    de nouveau : le fichier peut être abîmé, ou venir d'une ancienne version du lecteur.
    Sans etag, la première lecture est complète : une mise à jour du lecteur peut accepter
    un réglage que l'ancienne version refusait."""
    try:
        donnees = json.loads((dossier / FICHIER_RECUS).read_text(encoding="utf-8"))
        valeurs, faux = controler(donnees["valeurs"])
        refuses = [{"reglage": str(r["reglage"])[:40], "raison": str(r["raison"])[:200]} for r in donnees["refuses"]]
        version = donnees.get("version")
        if not isinstance(version, str) or not FORME_VERSION.fullmatch(version):
            version = None
        etag = donnees["etag"] if isinstance(donnees["etag"], str) and version and not faux and not refuses else None
        return {"valeurs": valeurs, "refuses": refuses[:REFUS_MAX], "etag": etag, "version": version}
    except (OSError, ValueError, KeyError, TypeError):
        return {"valeurs": {}, "refuses": [], "etag": None, "version": None}


def garder(dossier, valeurs, refuses, etag, version):
    """version : l'empreinte du fichier lu. Le site des parents la compare à celle du dépôt."""
    tmp = dossier / (FICHIER_RECUS + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"valeurs": valeurs, "refuses": refuses, "etag": etag, "version": version},
                  f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())        # une coupure de courant ne doit pas laisser un fichier vide
    tmp.replace(dossier / FICHIER_RECUS)

"""Le dépôt privé sur GitHub : lire un fichier de réglages, déposer un fichier d'état.

Bibliothèque standard seulement. La clé GitHub :
- est dans local/cle_depot.json, lisible par le seul compte du lecteur, avec l'adresse du
  dépôt (écrits par cle_depot.py) ;
- part seulement vers api.github.com, en https, avec contrôle du certificat. Une redirection
  n'est jamais suivie : c'est une erreur ;
- n'est jamais dans une adresse, un message ou une erreur. Les réponses d'erreur de GitHub ne
  sont pas affichées : seulement leur numéro.
"""
import base64
import hashlib
import http.client
import json
import os
import re
import ssl
import time
from email.utils import parsedate_to_datetime
from urllib.parse import quote

HOTE = "api.github.com"
VERSION_API = "2022-11-28"          # prise en charge par GitHub jusqu'au 10/03/2028
AGENT = "lecteur-musique"           # GitHub demande un nom ; sans donnée personnelle
DELAI = 10                          # secondes sans réponse avant d'abandonner
TAILLE_MAX = 512 * 1024             # une réponse plus grosse est refusée
FICHIER_CLE = "cle_depot.json"
MESSAGE = "État du lecteur"         # message des dépôts, toujours le même

# Seulement les clés « fine-grained » : les seules qu'on peut limiter à un dépôt.
FORME_CLE = re.compile(r"github_pat_[A-Za-z0-9_]{20,240}")
FORME_DEPOT = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")


class Panne(Exception):
    """Pas de réponse utilisable : on réessaiera."""


class Refus(Exception):
    """GitHub refuse : clé fausse ou expirée, permission absente, adresse inconnue."""

    def __init__(self, code):
        super().__init__(f"réponse {code}")
        self.code = code


class Attente(Exception):
    """GitHub demande d'attendre (trop de demandes)."""

    def __init__(self, secondes):
        super().__init__(f"attendre {secondes:.0f} s")
        self.secondes = secondes


class Conflit(Exception):
    """Le fichier a changé dans le dépôt depuis notre dernier dépôt."""


# La clé

def lire_cle(dossier):
    """Renvoie (adresse du dépôt, clé), ou None. Une clé mal écrite est refusée ici : elle ne
    doit pas arriver jusqu'à une erreur qui l'afficherait."""
    try:
        donnees = json.loads((dossier / FICHIER_CLE).read_text(encoding="utf-8"))
        depot, cle = donnees["depot"], donnees["cle"]
        if FORME_DEPOT.fullmatch(depot) and FORME_CLE.fullmatch(cle):
            return depot, cle
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def ecrire_cle(dossier, depot, cle):
    """Écrit la clé dans un fichier que seul ce compte peut lire, dès sa création."""
    dossier.mkdir(parents=True, exist_ok=True)
    tmp = dossier / (FICHIER_CLE + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with open(fd, "w", encoding="utf-8") as f:
        json.dump({"depot": depot, "cle": cle}, f)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(dossier / FICHIER_CLE)


# Les demandes

def connexion_github(delai=DELAI):
    return http.client.HTTPSConnection(HOTE, timeout=delai, context=ssl.create_default_context())


def empreinte_git(contenu):
    """Le « sha » que GitHub donne à un fichier qui contient ce texte ou ces octets."""
    octets = contenu.encode("utf-8") if isinstance(contenu, str) else contenu
    return hashlib.sha1(b"blob %d\0" % len(octets) + octets).hexdigest()


def _attente(entetes):
    """Secondes à attendre demandées par GitHub, ou None. L'heure du lecteur peut être fausse :
    on compte depuis l'heure de la réponse."""
    try:
        if entetes.get("retry-after"):
            return min(7200.0, max(1.0, float(entetes["retry-after"])))
        if entetes.get("x-ratelimit-remaining") == "0":
            try:
                maintenant = parsedate_to_datetime(entetes["date"]).timestamp()
            except (KeyError, TypeError, ValueError):
                maintenant = time.time()
            return min(7200.0, max(60.0, float(entetes["x-ratelimit-reset"]) - maintenant))
    except (KeyError, ValueError):
        return 60.0
    return None


class Depot:
    """Un dépôt et sa clé. Une connexion par demande, une seule demande à la fois."""

    def __init__(self, adresse, cle, connexion=connexion_github):
        self.adresse = adresse
        self._cle = cle
        self._connexion = connexion
        self.heure = None                   # (heure de GitHub, moment) à la dernière réponse

    def demander(self, methode, chemin="", corps=None, entetes=None, accepte=(200,)):
        """Renvoie (code, en-têtes en minuscules, octets). Lève Panne, Refus, Attente ou Conflit."""
        tous = {"Authorization": "Bearer " + self._cle, "User-Agent": AGENT, "X-GitHub-Api-Version": VERSION_API,
                "Accept": "application/vnd.github+json", **(entetes or {})}
        donnees = None
        if corps is not None:
            donnees = json.dumps(corps).encode()
            tous["Content-Type"] = "application/json"
        connexion = None
        try:
            connexion = self._connexion()
            connexion.request(methode, f"/repos/{self.adresse}{chemin}", body=donnees, headers=tous)
            reponse = connexion.getresponse()
            recus = {k.lower(): v for k, v in reponse.getheaders()}
            self._noter_heure(recus.get("date"))
            code = reponse.status
            octets = reponse.read(TAILLE_MAX + 1)
            # read(n) ne dit rien quand la connexion se coupe au milieu : on compte ce qui manque.
            if len(octets) <= TAILLE_MAX and reponse.length:
                raise Panne("réponse coupée")
        except ssl.SSLCertVerificationError:
            raise Panne("certificat de GitHub refusé (l'heure du lecteur est peut-être fausse)") from None
        except (OSError, http.client.HTTPException) as e:
            raise Panne(f"pas de réponse ({type(e).__name__})") from None
        finally:
            if connexion:
                connexion.close()
        if len(octets) > TAILLE_MAX:
            raise Panne("réponse trop grosse")
        if code in accepte:
            return code, recus, octets
        if code in (403, 429):
            attente = _attente(recus)
            if attente is not None or code == 429:
                raise Attente(attente or 60.0)
        if code == 409:
            raise Conflit()
        if 300 <= code < 400:
            raise Panne(f"redirection {code} refusée")
        if code >= 500:
            raise Panne(f"réponse {code}")
        raise Refus(code)

    def _noter_heure(self, date):
        try:
            self.heure = (parsedate_to_datetime(date).timestamp(), time.monotonic())
        except (TypeError, ValueError):
            self.heure = None

    def _json(self, *args, **options):
        code, _, octets = self.demander(*args, **options)
        try:
            donnees = json.loads(octets)
        except ValueError:
            raise Panne("réponse illisible") from None
        if not isinstance(donnees, dict):
            raise Panne("réponse inattendue")
        return code, donnees

    def branche_existe(self, branche):
        try:
            self.demander("GET", f"/git/ref/heads/{quote(branche)}")
            return True
        except Refus as e:
            if e.code == 404:
                return False
            raise

    def infos(self):
        """Ce que GitHub dit du dépôt (dont « private »)."""
        return self._json("GET")[1]

    def lire(self, fichier, branche, etag=None):
        """Lit un fichier. Renvoie (octets, etag), ou None s'il n'a pas changé depuis `etag`."""
        entetes = {"Accept": "application/vnd.github.raw+json"}
        if etag:
            entetes["If-None-Match"] = etag
        code, recus, octets = self.demander("GET", f"/contents/{quote(fichier)}?ref={quote(branche)}",
                                            entetes=entetes, accepte=(200, 304))
        return None if code == 304 else (octets, recus.get("etag"))

    def empreinte(self, fichier, branche):
        """Le « sha » du fichier dans le dépôt ; None s'il n'existe pas."""
        try:
            return self._json("GET", f"/contents/{quote(fichier)}?ref={quote(branche)}")[1].get("sha")
        except Refus as e:
            if e.code == 404:
                return None
            raise

    def ecrire(self, fichier, branche, texte, sha=None):
        """Remplace le fichier (`sha` : sa version connue), ou le crée. La branche doit exister."""
        corps = {"message": MESSAGE, "content": base64.b64encode(texte.encode("utf-8")).decode(), "branch": branche}
        if sha:
            corps["sha"] = sha
        self.demander("PUT", f"/contents/{quote(fichier)}", corps=corps, accepte=(200, 201))

    def creer_branche(self, branche, fichier, texte):
        """Crée une branche sans aucun lien avec main, qui contient seulement ce fichier."""
        _, arbre = self._json("POST", "/git/trees", accepte=(201,), corps={
            "tree": [{"path": fichier, "mode": "100644", "type": "blob", "content": texte}]})
        _, commit = self._json("POST", "/git/commits", accepte=(201,), corps={
            "message": MESSAGE, "tree": arbre.get("sha"), "parents": []})
        self.demander("POST", "/git/refs", accepte=(201,), corps={
            "ref": f"refs/heads/{branche}", "sha": commit.get("sha")})

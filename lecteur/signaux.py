"""Signaux d'écoute : savoir quels titres ne lui plaisent plus, même sans « je n'aime pas ».

Le lecteur ne retire jamais rien tout seul, et rien ne change sur son écran : les
suggestions sont pour les parents (site parents, étape 3e). Les données restent dans local/.

Signaux, une ligne par événement dans local/signaux.jsonl :
- « passe » : elle change de titre elle-même (boutons du lecteur), après 3 à 30 s
  d'écoute. En dessous de 3 s, rien : elle cherche un autre titre.
- « complete » : au moins 90 % du titre entendu, en comptant les parties différentes.
  Pour une longue histoire (6 min et plus), les morceaux s'additionnent d'une fois sur
  l'autre, même après un redémarrage (local/avancement.json).
- « reecoute » : elle relance elle-même un titre déjà écouté en entier le même jour.

Suggestion à retirer : un titre dont le dernier avis est « je n'aime pas », ou passé 3 fois
sur au moins 2 jours différents sans écoute complète entre-temps. Jamais un titre qui a un
cœur, et seulement des titres encore présents dans ses playlists.

Ne comptent pas comme titre passé : la fin normale d'un titre, le saut après « je n'aime
pas », la veille, le passage aux fichiers hors ligne, un changement fait depuis un
téléphone, un retour à sa musique décidé par les protections. Le lecteur dit ce qu'elle
vient de faire avec action() : un changement de titre sans geste récent d'elle vient
d'ailleurs. Une pause ne compte pas comme écoute. La veille est une pause : au réveil
(même titre, en pause), l'écoute continue.
"""
import json
import time
from pathlib import Path

PASSE_MIN = 3.0           # titre passé : au moins 3 s entendues...
PASSE_MAX = 30.0          # ... et au plus 30 s
COMPLETE = 0.9            # écoute complète : 90 % du titre
LONG = 360.0              # longue histoire (6 min et plus, comme la reprise) : les morceaux s'additionnent
ACTION_RECENTE = 5.0      # un changement de titre dans les 5 s qui suivent son geste vient d'elle
DEBUT_TITRE = 3.0         # retour au début du même titre : la position revient sous 3 s
VITESSE = 1.0             # une position qui avance de plus que le temps écoulé (+1 s) est un saut, pas une écoute
SAUVER_AVANCEMENT = 30.0  # avancement des longues histoires écrit au plus toutes les 30 s pendant l'écoute
RECENTS = 8
# Ses gestes. « relance » : elle choisit de réentendre ce titre ; « changement » : elle quitte le titre.
GESTES_RELANCE = ("choix", "precedent")
GESTES_CHANGEMENT = ("choix", "precedent", "suivant")
RAISON_NAIME_PAS = "je n'aime pas"
RAISON_PASSE = "passé 3 fois"


def fusionner(parties):
    """Réunit des morceaux [début, fin] qui se touchent ou se recouvrent."""
    resultat = []
    for debut, fin in sorted(parties):
        if resultat and debut <= resultat[-1][1] + 0.5:
            resultat[-1][1] = max(resultat[-1][1], fin)
        else:
            resultat.append([debut, fin])
    return resultat


def longueur(parties):
    return sum(fin - debut for debut, fin in fusionner(parties))


def calculer_suggestions(evenements, avis, presents):
    """Titres à proposer aux parents de retirer, avec leur raison.

    evenements : signaux lus dans signaux.jsonl, dans l'ordre ;
    avis : titre -> dernier avis (« aime » ou « naime_pas » ; un avis retiré n'y est plus) ;
    presents : titre -> {"nom", "playlist"}, les titres encore dans ses playlists.
    Renvoie [{"titre", "nom", "playlist", "raison", "jours"}].
    """
    passes = {}   # titre -> jours des passages depuis sa dernière écoute complète
    for ev in evenements:
        if ev.get("signal") == "complete":
            passes.pop(ev.get("titre"), None)
        elif ev.get("signal") == "passe":
            passes.setdefault(ev.get("titre"), []).append(ev.get("jour"))
    resultat = []
    for titre, info in presents.items():
        dernier = avis.get(titre)
        jours = passes.get(titre, [])
        if dernier == "aime":
            continue
        if dernier == "naime_pas":
            raison = RAISON_NAIME_PAS
        elif len(jours) >= 3 and len(set(jours)) >= 2:
            raison = RAISON_PASSE
        else:
            continue
        resultat.append({"titre": titre, "nom": info.get("nom"), "playlist": info.get("playlist"),
                         "raison": raison, "jours": sorted(set(j for j in jours if j))})
    return resultat


class Signaux:
    """Suit l'écoute en cours et écrit les signaux. Utilisé seulement dans le fil du lecteur."""

    def __init__(self, dossier, horloge=time.time):
        self.dossier = Path(dossier)
        self.fichier = self.dossier / "signaux.jsonl"
        self.fichier_avancement = self.dossier / "avancement.json"
        self.horloge = horloge              # heure de la journée (date des signaux)
        self.long = LONG                    # durée à partir de laquelle un titre est une longue histoire
        self.evenements = self._lire()
        self.avancement = self._lire_avancement()   # longue histoire -> morceaux déjà entendus
        self.ecoute = None
        self._geste = None                  # (geste, moment) : ce qu'elle vient de faire
        self._sauve = time.monotonic()

    # Ce que le lecteur lui dit

    def action(self, geste, t=None):
        """Elle vient d'appuyer : « choix » (X sur un titre), « precedent », « suivant » ; ou le
        lecteur change de titre pour elle : « naime_pas », « protection »."""
        self._geste = (geste, time.monotonic() if t is None else t)

    def fin(self, cause):
        """L'écoute s'arrête sans que ce soit un titre passé : passage hors ligne."""
        self._fermer(cause)

    def garder(self):
        """Veille : comme une pause, l'écoute continue au réveil (même titre, en pause). On
        garde seulement les morceaux d'une longue histoire, au cas où le lecteur s'éteindrait :
        après un redémarrage, l'écoute se termine sans signal, sauf ces morceaux."""
        if self.ecoute and self.ecoute["long"] and not self.ecoute["complete"]:
            self._garder_avancement(self.ecoute)

    def suivre(self, titre, t):
        """Appelé régulièrement. titre : None si rien n'est en cours, sinon {"uri", "nom",
        "playlist", "position", "duree", "joue"} (secondes)."""
        e = self.ecoute
        geste = self._geste_recent(t)
        if e and (titre is None or e["uri"] != titre["uri"]):
            self._fermer(geste)
            e = None
        if titre is None:
            return
        if e is None:
            self._ouvrir(titre, geste, t)
            return
        position = titre["position"] or 0.0
        if titre["duree"]:
            e["duree"] = titre["duree"]
        if geste in GESTES_RELANCE and position < DEBUT_TITRE and e["position"] - position > 1.0:
            # Elle relance le même titre depuis le début (A maintenu, ou X sur ce titre).
            self._fermer("relance")
            self._ouvrir(titre, geste, t)
            return
        avance = position - e["position"]
        if titre["joue"] and 0 < avance <= (t - e["t"]) * VITESSE + 1.0:
            e["parties"] = fusionner(e["parties"] + [[e["position"], position]])
            self._verifier_complete(e)
        e["position"], e["t"] = position, t
        if e["long"] and not e["complete"] and titre["joue"] and t - self._sauve >= SAUVER_AVANCEMENT:
            self._garder_avancement(e)

    # Écoute en cours

    def _geste_recent(self, t):
        if self._geste and t - self._geste[1] <= ACTION_RECENTE:
            return self._geste[0]
        return None

    def _ouvrir(self, titre, geste, t):
        duree = titre["duree"] or 0.0
        long = duree >= self.long
        position = titre["position"] or 0.0
        if position < DEBUT_TITRE:
            # Le titre vient de commencer : le suivi l'a vu un instant après. L'écoute part du
            # début du titre, au moment où il a commencé.
            t, position = t - position / VITESSE, 0.0
        e = {"uri": titre["uri"], "nom": titre.get("nom"), "playlist": titre.get("playlist"),
             "duree": duree, "long": long, "parties": [],
             "avant": [list(p) for p in self.avancement.get(titre["uri"], [])] if long else [],
             "position": position, "t": t, "complete": False}
        self.ecoute = e
        self._geste = None          # ce geste est utilisé : il ne servira pas une deuxième fois
        if geste in GESTES_RELANCE and self._complete_aujourdhui(e["uri"]):
            self._ecrire("reecoute", e)

    def _entendu(self, e):
        return longueur(e["avant"] + e["parties"])

    def _verifier_complete(self, e):
        if e["complete"] or not e["duree"] or self._entendu(e) < COMPLETE * e["duree"]:
            return
        e["complete"] = True
        self._ecrire("complete", e)
        if e["long"] and self.avancement.pop(e["uri"], None) is not None:
            self._sauver_avancement()

    def _fermer(self, cause):
        e, self.ecoute = self.ecoute, None
        if not e:
            return
        entendu = self._entendu(e)
        if cause in GESTES_CHANGEMENT and not e["complete"] and PASSE_MIN <= entendu <= PASSE_MAX:
            self._ecrire("passe", e, entendu)
        if e["long"] and not e["complete"]:
            self._garder_avancement(e)

    def _garder_avancement(self, e):
        parties = fusionner(e["avant"] + e["parties"])
        if parties and parties != self.avancement.get(e["uri"]):
            self.avancement[e["uri"]] = parties
            self._sauver_avancement()

    def _complete_aujourdhui(self, titre):
        jour = self._jour()
        return any(ev.get("signal") == "complete" and ev.get("titre") == titre and ev.get("jour") == jour
                   for ev in self.evenements)

    # Fichiers

    def _jour(self):
        return time.strftime("%Y-%m-%d", time.localtime(self.horloge()))

    def _ecrire(self, signal, e, entendu=None):
        ev = {"moment": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.horloge())),
              "jour": self._jour(), "signal": signal, "titre": e["uri"], "nom": e["nom"],
              "playlist": e["playlist"]}
        if entendu is not None:
            ev["entendu_s"] = round(entendu, 1)
        self.evenements.append(ev)
        try:
            with open(self.fichier, "a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except OSError as erreur:
            print("Signaux : non écrit :", erreur, flush=True)

    def _lire(self):
        evenements = []
        try:
            with open(self.fichier, encoding="utf-8") as f:
                for ligne in f:
                    try:
                        ev = json.loads(ligne)
                    except ValueError:
                        continue            # ligne abîmée (coupure de courant) : on passe
                    if isinstance(ev, dict) and ev.get("signal") and ev.get("titre"):
                        evenements.append(ev)
        except OSError:
            pass
        return evenements

    def _lire_avancement(self):
        try:
            donnees = json.loads(self.fichier_avancement.read_text(encoding="utf-8"))
            return {titre: fusionner([[float(a), float(b)] for a, b in parties])
                    for titre, parties in donnees.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def _sauver_avancement(self):
        self._sauve = time.monotonic()
        try:
            tmp = self.fichier_avancement.with_suffix(".tmp")
            tmp.write_text(json.dumps({t: [[round(a, 1), round(b, 1)] for a, b in p]
                                       for t, p in self.avancement.items()}, ensure_ascii=False))
            tmp.replace(self.fichier_avancement)
        except OSError as erreur:
            print("Signaux : avancement non écrit :", erreur, flush=True)

    # Pour les parents (et le simulateur)

    def suggestions(self, avis, presents):
        return calculer_suggestions(list(self.evenements), avis, presents)

    def recents(self, n=RECENTS):
        return [dict(ev) for ev in self.evenements[-n:]]

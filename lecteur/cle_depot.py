"""Enregistre la clé GitHub du dépôt privé : lancé par installation/cle-depot.sh.

La clé se colle dans une invite cachée. Elle n'est jamais dans une commande, une adresse ou un
message. Elle est vérifiée par des lectures seulement, puis rangée dans local/cle_depot.json,
que seul ce compte peut lire. Un dépôt public est refusé : l'état du lecteur est privé.
"""
import getpass
import re
import sys
import warnings

from . import config, depot, reglages
from .depot import Attente, Depot, Panne, Refus


class Arret(Exception):
    """Rien n'est enregistré ; le texte est affiché."""


def propre(adresse):
    """« compte/nom », même si elle a été copiée depuis la barre d'adresse du navigateur."""
    adresse = re.sub(r"^https://github\.com/", "", adresse.strip())
    adresse = re.sub(r"(\.git)?/?$", "", adresse)
    if not depot.FORME_DEPOT.fullmatch(adresse):
        raise Arret("Cette adresse n'a pas la forme attendue : compte/nom-du-depot")
    return adresse


def verifier(adresse, cle, connexion=depot.connexion_github):
    """Vérifie la clé avec des lectures. Renvoie les lignes à afficher, ou lève Arret."""
    if not depot.FORME_CLE.fullmatch(cle):
        raise Arret("Ce n'est pas une clé « fine-grained » de GitHub : elle commence par github_pat_ . "
                    "Copie-la de nouveau, en entier.")
    d = Depot(adresse, cle, connexion=connexion)
    try:
        infos = d.infos()
        if infos.get("private") is not True:
            raise Arret("Ce dépôt est public. Le lecteur n'y déposera jamais son état : choisis le dépôt privé.")
        lignes = [f"Dépôt trouvé : {infos.get('full_name')} (privé)"]
        try:
            bons, refuses = reglages.lire_octets(d.lire(reglages.FICHIER_DEPOT, "main")[0])
            lignes.append(f"{reglages.FICHIER_DEPOT} trouvé : {len(bons)} réglage(s) accepté(s), {len(refuses)} refusé(s)")
            lignes += [f"  refusé : {r['reglage']} : {r['raison']}" for r in refuses]
        except Refus as e:
            if e.code != 404:
                raise
            d.demander("GET", "/contents/?ref=main")    # la clé peut-elle lire les fichiers ?
            lignes.append(f"Pas encore de {reglages.FICHIER_DEPOT} dans ce dépôt : c'est normal la première fois.")
        return lignes
    except Refus as e:
        if e.code == 401:
            raise Arret("GitHub refuse cette clé : mal copiée, supprimée ou expirée.") from None
        if e.code == 404:
            raise Arret("Dépôt introuvable avec cette clé. Vérifie l'adresse, et que ce dépôt est choisi dans "
                        "« Only select repositories ».") from None
        raise Arret(f"La clé n'a pas le droit de lire ce dépôt (réponse {e.code}). Il faut la permission "
                    "« Contents : Read and write ».") from None
    except Attente:
        raise Arret("GitHub demande d'attendre. Recommence dans une heure.") from None
    except Panne as e:
        raise Arret(f"GitHub n'a pas répondu : {e}. Recommence plus tard.") from None


def main():
    ancienne = depot.lire_cle(config.LOCAL)
    try:
        if ancienne:
            print("Une clé est déjà enregistrée : la nouvelle la remplacera.")
        invite = f"Adresse du dépôt privé (Entrée pour garder {ancienne[0]}) : " if ancienne \
            else "Adresse du dépôt privé (compte/nom-du-depot) : "
        adresse = propre(input(invite) or (ancienne[0] if ancienne else ""))
        print("Colle la clé GitHub, puis Entrée. Rien ne s'affiche : c'est normal.")
        warnings.simplefilter("error", getpass.GetPassWarning)      # jamais d'invite qui montre la clé
        cle = getpass.getpass("Clé : ").strip()
        lignes = verifier(adresse, cle)
        depot.ecrire_cle(config.LOCAL, adresse, cle)
    except Arret as e:
        print(f"ARRÊT : {e}\nRien n'a été enregistré.", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nAnnulé. Rien n'a été enregistré.", file=sys.stderr)
        return 1
    except getpass.GetPassWarning:
        print("ARRÊT : lance ce script dans l'application Terminal.\nRien n'a été enregistré.", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"ARRÊT : clé non enregistrée ({type(e).__name__}).", file=sys.stderr)
        return 1
    print("\n".join(lignes))
    print("Clé enregistrée. Le droit d'écrire sera vérifié au premier dépôt de l'état.")
    print("Un lecteur déjà allumé la prend tout seul.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

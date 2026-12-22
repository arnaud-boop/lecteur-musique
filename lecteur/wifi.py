"""Wi-Fi du lecteur : coupé en veille, pour économiser la batterie.

Toutes les versions ont les mêmes fonctions :
    couper(), rallumer()
    allume : le Wi-Fi est-il allumé ?
    connecte() : est-il allumé et relié à un réseau ?

- WifiSimule : sur le Mac (simulateur et essais). Il ne touche jamais au vrai Wi-Fi :
  il fait seulement comme si le Wi-Fi était coupé.
- La version du Pi sera écrite à l'étape 6, quand on pourra l'essayer sur le Pi.
"""
import time


class WifiSimule:
    """Wi-Fi fictif. Après rallumer(), il faut `delai_connexion` secondes pour retrouver
    le réseau, comme un vrai Wi-Fi."""

    def __init__(self, delai_connexion=5.0):
        self.delai_connexion = delai_connexion
        self.allume = True
        self._rallume_a = float("-inf")

    def couper(self):
        if self.allume:
            self.allume = False
            print("Wi-Fi (simulé) : coupé", flush=True)

    def rallumer(self):
        if not self.allume:
            self.allume = True
            self._rallume_a = time.monotonic()
            print("Wi-Fi (simulé) : rallumé", flush=True)

    def connecte(self):
        return self.allume and time.monotonic() - self._rallume_a >= self.delai_connexion


def creer_wifi():
    return WifiSimule()

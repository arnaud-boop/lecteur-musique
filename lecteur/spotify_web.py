"""Accès à l'API Web de Spotify pour le lecteur.

Connexion avec la méthode PKCE : pas de « client secret ».
Le Client ID est lu dans local/config.json, et le jeton est gardé dans
local/spotify_token.json. Le dossier local/ n'est jamais envoyé sur GitHub.

Première connexion : python3 lecteur/spotify_web.py
Elle ouvre le navigateur. Sur le Pi, qui n'en a pas, elle affiche l'adresse à ouvrir sur le Mac,
relié par un tunnel (installation/README.md). L'autorisation est à refaire quand elle expire.
"""
import base64
import hashlib
import http.server
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
LOCAL = RACINE / "local"
CONFIG = LOCAL / "config.json"
JETON = LOCAL / "spotify_token.json"

REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = " ".join([
    "playlist-read-private",
    "playlist-read-collaborative",
    "user-read-playback-state",
    "user-modify-playback-state",
])
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"

# Spotify peut remplacer le jeton de renouvellement à chaque usage : jamais deux renouvellements à la fois.
_renouvellement = threading.Lock()


class SansAutorisation(RuntimeError):
    """Spotify n'a pas, ou n'a plus, autorisé ce lecteur : il faut refaire la connexion."""


def client_id():
    try:
        return json.loads(CONFIG.read_text())["spotify_client_id"]
    except (OSError, ValueError, KeyError, TypeError):
        raise SansAutorisation("local/config.json absent, ou sans spotify_client_id") from None


def empreinte():
    """Change quand le jeton ou l'identifiant de l'application arrive ou est remplacé."""
    def date(fichier):
        try:
            return fichier.stat().st_mtime_ns
        except OSError:
            return None
    return date(JETON), date(CONFIG)


def _ecrire_jeton(data):
    LOCAL.mkdir(exist_ok=True)
    data["expires_at"] = time.time() + data.get("expires_in", 3600) - 60
    tmp = JETON.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)     # lisible par ce seul compte, dès sa création
    with open(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())        # une coupure de courant ne doit pas perdre l'autorisation
    tmp.replace(JETON)


def _post_token(params):
    req = urllib.request.Request(
        TOKEN_URL,
        data=urllib.parse.urlencode(params).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def _ouvrir(url, delai_s):
    """Ouvre la page dans le navigateur. Sans navigateur (le Pi), affiche son adresse."""
    ecran = sys.platform != "linux" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    if ecran and webbrowser.open(url):
        print("Page de connexion Spotify ouverte dans le navigateur.", flush=True)
        return
    print("Pas de navigateur ici. Ouvrir cette adresse sur le Mac, dans les "
          f"{delai_s // 60} minutes :\n\n{url}\n", flush=True)


def connexion(delai_s=300):
    """Fait ouvrir la page de connexion Spotify et attend la réponse sur 127.0.0.1:8888."""
    identifiant = client_id()
    verifier = secrets.token_urlsafe(64)[:128]
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    etat = secrets.token_urlsafe(16)
    resultat = {}

    class Reponse(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            adresse = urllib.parse.urlparse(self.path)
            if adresse.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            q = urllib.parse.parse_qs(adresse.query)
            if q.get("state", [""])[0] != etat:
                resultat["erreur"] = "réponse inattendue (state)"
            elif "error" in q:
                resultat["erreur"] = q["error"][0]
            else:
                resultat["code"] = q.get("code", [""])[0]
            ok = "code" in resultat
            message = ("Connexion réussie. Tu peux fermer cet onglet." if ok
                       else "Échec de la connexion : " + resultat.get("erreur", "?"))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<p style='font:20px sans-serif'>{message}</p>".encode())

        def log_message(self, *args):
            pass

    serveur = http.server.HTTPServer(("127.0.0.1", 8888), Reponse)
    serveur.timeout = 1
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": identifiant,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
        "scope": SCOPES,
        "state": etat,
    })
    _ouvrir(url, delai_s)
    fin = time.time() + delai_s
    while not resultat and time.time() < fin:
        serveur.handle_request()
    serveur.server_close()
    if "code" not in resultat:
        raise SystemExit("Connexion non terminée : " + resultat.get("erreur", "délai dépassé"))
    data = _post_token({
        "grant_type": "authorization_code",
        "code": resultat["code"],
        "redirect_uri": REDIRECT_URI,
        "client_id": identifiant,
        "code_verifier": verifier,
    })
    _ecrire_jeton(data)
    print("Connexion réussie. Jeton enregistré dans local/ (hors de Git).")


def jeton(refuse=None):
    """Renvoie un jeton d'accès valide, renouvelé automatiquement si besoin.

    refuse : le jeton que Spotify vient de refuser. Il est renouvelé même s'il semble encore bon,
    sauf si une autre demande vient de le faire."""
    with _renouvellement:
        try:
            data = json.loads(JETON.read_text())
            renouveler = data["refresh_token"]
        except (OSError, ValueError, KeyError, TypeError):
            raise SansAutorisation("pas de jeton : lancer python3 lecteur/spotify_web.py") from None
        if data.get("access_token") == refuse or time.time() >= data.get("expires_at", 0):
            try:
                neuf = _post_token({
                    "grant_type": "refresh_token",
                    "refresh_token": renouveler,
                    "client_id": client_id(),
                })
            except urllib.error.HTTPError as e:
                if e.code in (400, 401):        # autorisation expirée ou retirée
                    raise SansAutorisation(
                        "jeton refusé par Spotify : relancer python3 lecteur/spotify_web.py") from None
                raise
            neuf.setdefault("refresh_token", renouveler)
            _ecrire_jeton(neuf)
            data = neuf
        return data["access_token"]


def api(methode, chemin, corps=None, params=None):
    """Appelle l'API Web. Renvoie (code HTTP, réponse JSON ou texte)."""
    url = chemin if chemin.startswith("http") else API + chemin
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(corps).encode() if corps is not None else None
    acces = jeton()
    code, reponse = _demander(methode, url, data, acces)
    if code == 401:
        # Le Pi n'a pas d'horloge à pile : au démarrage, un jeton périmé peut sembler bon.
        # Un seul nouvel essai : un deuxième 401 est un échec comme un autre.
        print("Spotify a refusé le jeton : renouvellement", flush=True)
        code, reponse = _demander(methode, url, data, jeton(refuse=acces))
    return code, reponse


def _demander(methode, url, data, acces):
    req = urllib.request.Request(url, data=data, method=methode, headers={
        "Authorization": "Bearer " + acces,
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            texte = r.read()
            return r.status, (json.loads(texte) if texte else None)
    except urllib.error.HTTPError as e:
        texte = e.read()
        try:
            return e.code, json.loads(texte)
        except ValueError:
            return e.code, texte.decode(errors="replace")[:300]


if __name__ == "__main__":
    try:
        connexion()
    except SansAutorisation as e:
        raise SystemExit(f"Connexion impossible : {e}") from None

"""Page du mode configuration : le parent choisit un réseau Wi-Fi avec son téléphone.

Elle n'existe que pendant ce mode, et répond seulement sur le Wi-Fi du lecteur (adresse et
carte réseau du Point). Les noms des réseaux viennent de l'extérieur : ils sont toujours
protégés avant d'entrer dans la page, et le téléphone renvoie un numéro, jamais un nom de la
liste. Le mot de passe n'est ni affiché, ni renvoyé, ni écrit dans un message.
"""
import hmac
import secrets
import socket
import threading
import urllib.parse
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .wifi import ANCIEN, ENTREPRISE, OUVERT, WPA, Reseau

TAILLE_MAX = 4096       # un formulaire plus gros est refusé
DELAI = 10              # secondes laissées au téléphone pour envoyer sa demande
SO_BINDTODEVICE = 25    # Linux : ne répondre que sur une carte réseau

STYLE = """
:root{color-scheme:light dark}
*{box-sizing:border-box}
body{font:17px/1.45 -apple-system,system-ui,Roboto,sans-serif;margin:0 auto;padding:18px;max-width:480px;
background:#f6f6fa;color:#12162a}
h1{font-size:23px;margin:4px 0 6px}
p{margin:8px 0}
.gris{color:#5a6180;font-size:15px}
.erreur{background:#ffe1e7;color:#8c1230;border-radius:12px;padding:12px;font-weight:600}
fieldset{border:0;padding:0;margin:14px 0}
legend{font-weight:700;padding:0;margin-bottom:6px}
.choix{display:flex;align-items:center;gap:12px;background:#fff;border-radius:12px;padding:13px;margin:6px 0;
overflow-wrap:anywhere}
.choix input{width:22px;height:22px;flex:none;margin:0}
.choix small{display:block;color:#5a6180}
.non{opacity:.55}
label.champ{display:block;font-weight:700;margin-top:14px}
input[type=text],input[type=password]{width:100%;font-size:18px;padding:12px;border-radius:12px;
border:1px solid #b9bed3;margin-top:5px;background:#fff;color:#12162a}
.voir{display:flex;gap:10px;align-items:center;margin:10px 0}
.voir input{width:20px;height:20px}
button{width:100%;font-size:19px;font-weight:700;padding:15px;border:0;border-radius:14px;background:#2f52d8;
color:#fff;margin-top:14px}
@media (prefers-color-scheme:dark){body{background:#12162a;color:#f6f6fa}
.choix,input[type=text],input[type=password]{background:#1f2644;color:#f6f6fa}
.gris,.choix small{color:#a9b1d1}}
"""

SCRIPT = """
const voir=document.getElementById('voir'),mdp=document.getElementById('mdp'),nom=document.getElementById('nom');
voir.addEventListener('change',()=>{mdp.type=voir.checked?'text':'password'});
nom.addEventListener('input',()=>{document.getElementById('autre').checked=true});
"""


def _force(force):
    return "signal fort" if force >= 60 else "signal moyen" if force >= 35 else "signal faible"


def verifier(champs, reseaux):
    """Lit le formulaire. Renvoie (Reseau, mot de passe, None), ou (None, None, message)."""
    choix, mdp = champs.get("reseau", ""), champs.get("mdp", "")
    if choix == "autre":
        ssid = champs.get("nom", "").strip().encode("utf-8")
        if not ssid:
            return None, None, "Tape le nom du réseau."
        if len(ssid) > 32 or b"\0" in ssid:
            return None, None, "Ce nom est trop long : un nom de réseau a 32 caractères au plus."
        reseau = Reseau(ssid, 0, WPA if mdp else OUVERT, tape=True)
    elif choix.isascii() and choix.isdigit() and int(choix) < len(reseaux):
        reseau = reseaux[int(choix)]
        if not reseau.possible:
            return None, None, "Ce réseau n'est pas compatible avec le lecteur."
    else:
        return None, None, "Choisis un réseau."
    if reseau.securite == OUVERT:
        return reseau, "", None
    if not mdp:
        return None, None, "Tape le mot de passe de ce réseau."
    if not all(32 <= ord(c) < 127 for c in mdp):
        return None, None, "Le mot de passe contient un caractère impossible (un accent, par exemple)."
    if not 8 <= len(mdp) <= 63:
        return None, None, "Un mot de passe Wi-Fi a entre 8 et 63 caractères."
    return reseau, mdp, None


class PageWifi:
    def __init__(self, reseaux, sur_choix, sur_ouverture=lambda: None, sur_formulaire=lambda: None):
        self.reseaux = reseaux
        self.sur_choix = sur_choix          # (Reseau, mot de passe) : appelé une seule fois
        self.sur_ouverture = sur_ouverture      # la page elle-même a été demandée
        self.sur_formulaire = sur_formulaire    # le parent a envoyé notre formulaire, même faux
        self.jeton = secrets.token_urlsafe(16)      # le formulaire doit venir de notre page
        self.adresse, self._serveur = None, None
        self._verrou, self._choisi = threading.Lock(), False

    def ouvrir(self, point):
        page = self

        class Serveur(ThreadingHTTPServer):
            daemon_threads, allow_reuse_address = True, True

            def server_bind(self):
                if point.interface:
                    self.socket.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, point.interface.encode() + b"\0")
                super().server_bind()

            def handle_error(self, request, client_address):
                pass        # téléphone parti au milieu : rien à dire, et rien de la demande dans un message

        class Requete(BaseHTTPRequestHandler):
            timeout, server_version, sys_version = DELAI, "lecteur", ""

            def log_message(self, *args):
                pass

            def do_GET(self):
                if urllib.parse.urlsplit(self.path).path == "/":
                    if self.command == "GET":
                        page.sur_ouverture()
                    self._page(page.accueil())
                else:
                    # Les téléphones demandent une adresse à eux pour savoir s'ils ont Internet :
                    # les renvoyer ici fait ouvrir la page toute seule. Personne n'a rien fait :
                    # cela ne compte ni comme une page ouverte, ni comme une action.
                    self.send_response(302)
                    self.send_header("Location", page.adresse)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

            do_HEAD = do_GET

            def do_POST(self):
                try:
                    taille = int(self.headers.get("Content-Length", ""))
                except ValueError:
                    taille = -1
                if not 0 <= taille <= TAILLE_MAX:
                    self.close_connection = True
                    self.send_error(413)
                    return
                corps = self.rfile.read(taille)
                try:
                    champs = dict(urllib.parse.parse_qsl(corps.decode("ascii"), keep_blank_values=True, max_num_fields=8,
                                                         encoding="utf-8", errors="strict"))
                except ValueError:
                    champs = {}
                if "jeton" in champs:       # sinon, c'est une application du téléphone
                    page.sur_formulaire()
                if not hmac.compare_digest(champs.get("jeton", "").encode(), page.jeton.encode()):
                    self._page(page.accueil("La page a expiré. Recommence."))
                    return
                reseau, mdp, erreur = verifier(champs, page.reseaux)
                if erreur:
                    self._page(page.accueil(erreur, champs.get("reseau", ""), champs.get("nom", "")))
                    return
                self._page(page.essai(reseau))
                page._choisir(reseau, mdp)

            def _page(self, contenu):
                nonce = secrets.token_urlsafe(12)
                corps = contenu.replace("@NONCE@", nonce).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(corps)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", f"default-src 'none'; style-src 'nonce-{nonce}'; "
                                 f"script-src 'nonce-{nonce}'; form-action 'self'; base-uri 'none'; frame-ancestors {point.cadre}")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(corps)

        self._serveur = Serveur((point.adresse, point.port), Requete)
        port = self._serveur.server_port
        self.adresse = f"http://{point.adresse}{'' if port == 80 else f':{port}'}/"
        threading.Thread(target=self._serveur.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()

    def fermer(self):
        serveur, self._serveur = self._serveur, None
        if serveur:
            serveur.shutdown()
            serveur.server_close()

    def _choisir(self, reseau, mdp):
        with self._verrou:
            if self._choisi:
                return
            self._choisi = True
        self.sur_choix(reseau, mdp)

    # Contenu

    @staticmethod
    def _html(titre, corps, script=""):
        script = f'<script nonce="@NONCE@">{script}</script>' if script else ""
        return (f'<!doctype html><html lang="fr"><head><meta charset="utf-8">'
                f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{titre}</title>'
                f'<style nonce="@NONCE@">{STYLE}</style></head><body>{corps}{script}</body></html>')

    def accueil(self, erreur=None, choisi="", nom=""):
        lignes = []
        for i, r in enumerate(self.reseaux):
            detail = {OUVERT: "sans mot de passe", ENTREPRISE: "réseau d'entreprise : pas compatible",
                      ANCIEN: "sécurité trop ancienne : pas compatible"}.get(r.securite, "")
            detail = ", ".join(t for t in (_force(r.force), detail) if t)
            lignes.append(
                f'<label class="choix{"" if r.possible else " non"}"><input type="radio" name="reseau" value="{i}"'
                f'{"" if r.possible else " disabled"}{" checked" if choisi == str(i) and r.possible else ""}>'
                f'<span>{escape(self._sans_marque(r.nom))}<small>{detail}</small></span></label>')
        liste = "".join(lignes) or '<p class="gris">Aucun réseau trouvé.</p>'
        message = f'<p class="erreur" role="alert">{escape(erreur)}</p>' if erreur else ""
        return self._html("Wi-Fi du lecteur", f"""
<h1>Ajouter un Wi-Fi au lecteur</h1>{message}
<p class="gris">Le lecteur voit seulement les réseaux en 2.4 GHz. Les Wi-Fi avec une page de connexion
(hôtel, train) ne marchent pas.</p>
<form method="post" action="/" autocomplete="off">
<input type="hidden" name="jeton" value="{self.jeton}">
<fieldset><legend>Choisis un réseau</legend>{liste}
<label class="choix"><input type="radio" name="reseau" value="autre" id="autre"{" checked" if choisi == "autre" else ""}>
<span>Un autre réseau<small>partage de connexion de ce téléphone, ou réseau caché</small></span></label>
<label class="champ" for="nom">Nom de l'autre réseau</label>
<input type="text" id="nom" name="nom" maxlength="64" value="{escape(self._sans_marque(nom))}" autocapitalize="off"
autocorrect="off" spellcheck="false">
<p class="gris">Partage de connexion de ce téléphone : tape son nom ici, appuie sur « Connecter le lecteur », puis
active le partage. Le lecteur le cherche pendant 2 minutes.</p>
<p class="gris">iPhone 12 ou plus récent : si le lecteur ne trouve pas le partage, active « Maximiser la
compatibilité » dans Réglages &gt; Partage de connexion.</p></fieldset>
<label class="champ" for="mdp">Mot de passe du réseau</label>
<input type="password" id="mdp" name="mdp" maxlength="64" autocapitalize="off" autocorrect="off" spellcheck="false">
<label class="voir"><input type="checkbox" id="voir"> Afficher le mot de passe</label>
<button>Connecter le lecteur</button>
</form>""", SCRIPT)

    def essai(self, reseau):
        partage = ("<p><strong>C'est le partage de connexion de ce téléphone ? Active-le maintenant.</strong> Sur un "
                   "iPhone, garde l'écran « Partage de connexion » ouvert.</p>") if reseau.tape else ""
        return self._html("Connexion en cours", f"""
<h1>Regarde l'écran du lecteur</h1>
<p>Il essaie de se connecter à « {escape(self._sans_marque(reseau.nom))} ».</p>{partage}
<p>Son propre Wi-Fi s'éteint pendant l'essai : c'est normal si le téléphone se déconnecte.</p>
<p class="gris">Une coche : c'est réussi. Une croix : le code QR revient, et tu peux recommencer.</p>""")

    @staticmethod
    def _sans_marque(texte):
        """Un nom de réseau ne peut pas imiter notre repère interne."""
        return texte.replace("@NONCE@", "@ NONCE @")

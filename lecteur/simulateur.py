"""Simulateur dans le navigateur : l'écran 240 x 240 et les 4 boutons.

Page locale sur http://127.0.0.1:8090. Les boutons se cliquent à la souris
ou avec les touches A, B, X et Y du clavier (maintenir pour un appui long).
"""
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

from .etat import en_texte

PAGE = """<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Simulateur du lecteur</title>
<style>
  :root { --fond: #0d1020; --boitier: #2a2f45; --bord: #3a4060; --texte: #e8eaf4; --gris: #9aa2c0; --accent: #ffc740; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; background: var(--fond); color: var(--texte);
         font: 15px/1.4 -apple-system, system-ui, sans-serif; display: flex; flex-direction: column;
         align-items: center; justify-content: center; gap: 18px; padding: 16px; }
  .boitier { display: grid; grid-template-columns: auto auto auto; gap: 14px; align-items: stretch;
             background: var(--boitier); border: 2px solid var(--bord); border-radius: 28px; padding: 18px; }
  .colonne { display: flex; flex-direction: column; justify-content: space-between; padding: 16px 0; }
  .ecran { width: min(480px, calc(100vw - 190px)); aspect-ratio: 1; border-radius: 10px; overflow: hidden;
           background: #000; box-shadow: inset 0 0 0 2px #000; }
  .ecran img { width: 100%; height: 100%; display: block; }
  button { width: 52px; height: 52px; border-radius: 50%; border: 2px solid var(--bord); background: #1b1f33;
           color: var(--texte); font-size: 18px; font-weight: 700; cursor: pointer; touch-action: none;
           user-select: none; -webkit-user-select: none; }
  button.appuye { background: var(--accent); color: #111; border-color: var(--accent); }
  .aide { color: var(--gris); max-width: 620px; text-align: center; }
  .aide b { color: var(--texte); }
  .etat { color: var(--gris); font-size: 13px; min-height: 18px; }
  .temps { color: var(--gris); font-size: 14px; min-height: 20px; font-variant-numeric: tabular-nums; }
  .essais { display: flex; gap: 10px; align-items: center; color: var(--gris); font-size: 14px; }
  .essais label { display: flex; gap: 8px; align-items: center; cursor: pointer; }
  .essais .deux { width: auto; height: auto; border-radius: 10px; padding: 8px 14px; font-size: 14px; }
  .essais select { font-size: 14px; }
  .scene { display: flex; flex-wrap: wrap; gap: 18px; align-items: center; justify-content: center; }
  .telephone { width: 320px; height: 520px; border: 10px solid #05070f; border-radius: 30px; background: #fff; }
  .telephone[hidden], .essais[hidden], button[hidden] { display: none; }
  .avec-telephone .ecran { width: 240px; }
  @media (max-width: 800px) {      /* panneau étroit : le téléphone sous le lecteur, les deux visibles */
    .avec-telephone { gap: 8px; }
    .telephone { width: 400px; max-width: 100%; height: clamp(300px, calc(100vh - 330px), 520px); }
  }
  .essais input { width: 18px; height: 18px; accent-color: var(--accent); }
</style>
</head>
<body>
  <div class="scene" id="scene"><div class="boitier">
    <div class="colonne"><button data-nom="A">A</button><button data-nom="B">B</button></div>
    <div class="ecran"><img id="ecran" alt="Écran du lecteur" src="/ecran.png"></div>
    <div class="colonne"><button data-nom="X">X</button><button data-nom="Y">Y</button></div>
  </div>
  <iframe class="telephone" id="telephone" title="Page vue sur le téléphone" hidden></iframe></div>
  <div class="essais"><label><input type="checkbox" id="hors-ligne"> Simuler une coupure d'Internet</label>
  <button class="deux" id="deux">Maintenir X et Y 5 s</button></div>
  <div class="essais" id="wifi" hidden><button class="deux" id="scanner">Scanner avec le téléphone</button>
  <label>Le réseau choisi sera <select id="resultat-wifi"><option>accepté</option><option>refusé</option>
  <option>absent</option></select></label></div>
  <div class="etat" id="etat"></div>
  <div class="temps" id="temps" title="Simulateur seulement : le lecteur n'affiche ni le temps ni le volume en chiffres"></div>
  <div class="temps" id="veille" title="Simulateur seulement : le Wi-Fi est simulé, celui du Mac ne change pas"></div>
  <div class="temps" id="signaux" title="Simulateur seulement : pour les parents, jamais sur l'écran du lecteur"></div>
  <div class="temps" id="suggestions"></div>
  <div class="temps" id="depot" title="Simulateur seulement : échange avec le dépôt privé des parents"></div>
  <p class="aide">Clique sur les boutons ou utilise les touches <b>A</b>, <b>B</b>, <b>X</b> et <b>Y</b> du clavier.
  Maintiens un bouton pour un appui long.<br>
  Liste des titres : <b>A</b> maintenu 1 s : j'aime, <b>B</b> maintenu 1 s : je n'aime pas
  (le même geste une deuxième fois retire l'avis). Après « je n'aime pas » sur le titre qui joue,
  la sélection suit le titre suivant.<br>
  Écran de lecture : <b>A</b> plus fort, <b>B</b> moins fort ; <b>A</b> maintenu 1 s : titre précédent,
  <b>B</b> maintenu 1 s : titre suivant. Écran éteint : <b>A</b> ou <b>B</b> rallume l'écran et règle
  le volume tout de suite.<br>
  Partout : <b>Y</b> 3 s pour éteindre, puis <b>Y</b> 2 s pour rallumer ; <b>X</b> et <b>Y</b> ensemble 5 s
  pour ajouter un Wi-Fi (avec le bouton « Maintenir X et Y 5 s », ou les deux touches du clavier). Dans ce mode, <b>X</b> change de code QR et
  <b>Y</b> quitte. « Scanner avec le téléphone » montre la page du téléphone à côté du lecteur.
  Le Wi-Fi est simulé : tape un faux mot de passe.<br>
  Veille automatique : 30 min sans musique ni appui, ou 2 h de musique sans appui. En veille, le Wi-Fi
  (simulé) est coupé, après la fin des téléchargements de podcasts.<br>
  Signaux d'écoute (titre passé, écoute complète, réécoute) et suggestions pour les parents : affichés
  ici seulement, jamais sur l'écran du lecteur.</p>
<script>
  const img = document.getElementById('ecran');
  const etat = document.getElementById('etat');
  const enfonces = new Set();
  const boutons = {};
  document.querySelectorAll('button[data-nom]').forEach(b => boutons[b.dataset.nom] = b);

  let enVeille = false, ecranAllume = true;
  const majEtat = () => {
    etat.textContent = enVeille ? 'En veille : maintiens Y 2 s pour rallumer.'
      : ecranAllume ? '' : 'Écran éteint : appuie sur un bouton pour le rallumer.';
  };
  const flux = new EventSource('/flux');
  flux.onmessage = e => {
    const [version, allume] = e.data.split(' ');
    img.src = '/ecran.png?v=' + version;
    ecranAllume = allume === '1';
    majEtat();
  };
  flux.onerror = () => { etat.textContent = 'Connexion au lecteur perdue. Il redémarre peut-être.'; };

  function envoyer(nom, appuye) {
    if (appuye ? enfonces.has(nom) : !enfonces.has(nom)) return;
    if (appuye) enfonces.add(nom); else enfonces.delete(nom);
    boutons[nom].classList.toggle('appuye', appuye);
    fetch('/bouton', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                       body: JSON.stringify({ nom, appuye }) });
  }
  const touches = { a: 'A', b: 'B', x: 'X', y: 'Y' };
  addEventListener('keydown', e => {
    const nom = touches[e.key.toLowerCase()];
    if (!nom || e.metaKey || e.ctrlKey) return;
    e.preventDefault();
    if (!e.repeat) envoyer(nom, true);
  });
  addEventListener('keyup', e => { const nom = touches[e.key.toLowerCase()]; if (nom) envoyer(nom, false); });
  addEventListener('blur', () => [...enfonces].forEach(nom => envoyer(nom, false)));
  // Simulateur seulement (pour les essais) : titre en cours, position, durée et volume,
  // veille et Wi-Fi (simulé).
  const temps = document.getElementById('temps');
  const veille = document.getElementById('veille');
  const signaux = document.getElementById('signaux');
  const suggestions = document.getElementById('suggestions');
  const depot = document.getElementById('depot');
  const noms = { passe: 'passé', complete: 'complet', reecoute: 'réécouté' };
  const mmss = s => { s = Math.max(0, Math.floor(s)); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
  setInterval(() => {
    fetch('/etat').then(r => r.json()).then(e => {
      const c = e.en_cours;
      temps.textContent = (c ? c.nom + ' : ' + (c.direct ? 'en direct' : mmss(c.position_s) + ' / ' + mmss(c.duree_s))
                               + (c.en_pause ? ' (pause)' : '') + ', ' : '') + 'volume ' + e.volume + ' %';
      veille.textContent = (e.veille ? 'En veille' : 'Allumé') + ', Wi-Fi (simulé) : ' + e.wifi
                           + (e.podcasts_en_cours ? ', podcasts en cours de téléchargement' : '');
      const mode = e.configuration;
      zoneWifi.hidden = !mode;
      adressePage = mode && mode.page;
      scanner.hidden = !adressePage || !telephone.hidden;
      // Comme un vrai téléphone : la page disparaît quand le lecteur a fini son essai.
      if (!mode || mode.etape === 'accepte' || mode.etape === 'refuse') montrerTelephone(null);
      enVeille = e.veille;
      majEtat();
      signaux.textContent = 'Signaux : ' + (e.signaux.length ? e.signaux.slice().reverse().map(x =>
        noms[x.signal] + ' « ' + x.nom + ' »' + (x.entendu_s != null ? ' (' + Math.round(x.entendu_s) + ' s)' : '')
      ).join(', ') : 'aucun');
      suggestions.textContent = 'Suggestions à retirer : ' + (e.suggestions.length ? e.suggestions.map(x =>
        '« ' + x.nom + ' » (' + x.raison + ')').join(', ') : 'aucune');
      const d = e.depot, ilYA = s => s === null ? 'pas encore' : s < 90 ? 'il y a ' + s + ' s' : 'il y a ' + Math.round(s / 60) + ' min';
      depot.textContent = 'Dépôt privé : ' + (!d.cle ? 'pas de clé' : 'réglages lus : ' + ilYA(d.lu_il_y_a_s)
        + ', état déposé : ' + ilYA(d.depose_il_y_a_s))
        + (d.refuses.length ? ', refusés : ' + d.refuses.map(r => r.reglage + ' (' + r.raison + ')').join(' ; ') : '')
        + (d.probleme ? ' (' + d.probleme + ')' : '');
    }).catch(() => { temps.textContent = ''; veille.textContent = ''; });
  }, 1000);
  const deux = document.getElementById('deux');     // une souris ne peut pas appuyer sur deux boutons
  deux.addEventListener('click', () => {
    if (deux.disabled) return;
    deux.disabled = true;
    ['X', 'Y'].forEach(nom => envoyer(nom, true));
    setTimeout(() => { ['X', 'Y'].forEach(nom => envoyer(nom, false)); deux.disabled = false; deux.blur(); }, 5300);
  });
  // Le téléphone du parent, à côté du lecteur : sa vraie page, dans un cadre.
  const zoneWifi = document.getElementById('wifi'), scanner = document.getElementById('scanner');
  const telephone = document.getElementById('telephone');
  let adressePage = null;
  function montrerTelephone(adresse) {
    if (telephone.hidden === !adresse) return;
    telephone.hidden = !adresse;
    telephone.src = adresse || 'about:blank';
    document.getElementById('scene').classList.toggle('avec-telephone', !!adresse);
    if (adresse) scrollTo(0, 0);
  }
  scanner.addEventListener('click', () => { if (adressePage) montrerTelephone(adressePage); scanner.hidden = true; });
  const resultatWifi = document.getElementById('resultat-wifi');
  resultatWifi.addEventListener('change', () => {
    fetch('/simulation', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ resultat_wifi: resultatWifi.value }) });
    resultatWifi.blur();
  });
  const caseHorsLigne = document.getElementById('hors-ligne');
  fetch('/etat').then(r => r.json()).then(e => { caseHorsLigne.checked = !!e.hors_ligne_simule; }).catch(() => {});
  caseHorsLigne.addEventListener('change', () => {
    fetch('/simulation', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify({ hors_ligne: caseHorsLigne.checked }) });
    caseHorsLigne.blur();
  });
  Object.entries(boutons).forEach(([nom, b]) => {
    b.addEventListener('pointerdown', e => { b.setPointerCapture(e.pointerId); envoyer(nom, true); });
    b.addEventListener('pointerup', () => envoyer(nom, false));
    b.addEventListener('pointercancel', () => envoyer(nom, false));
    b.addEventListener('contextmenu', e => e.preventDefault());
  });
</script>
</body>
</html>
"""

NOIR = Image.new("RGB", (240, 240), (0, 0, 0))


class Simulateur:
    def __init__(self, port=8090):
        self.port = port
        self.lecteur = None
        self.png = self._encoder(NOIR)
        self.allume = True
        self.version = 0
        self.condition = threading.Condition()

    @staticmethod
    def _encoder(image):
        tampon = io.BytesIO()
        image.save(tampon, "PNG")
        return tampon.getvalue()

    def afficher(self, image, allume):
        png = self._encoder(image if allume else NOIR)
        with self.condition:
            if png == self.png and allume == self.allume:
                return
            self.png = png
            self.allume = allume
            self.version += 1
            self.condition.notify_all()

    def servir(self):
        simulateur = self

        class Requete(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _envoyer(self, code, type_contenu, corps):
                self.send_response(code)
                self.send_header("Content-Type", type_contenu)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                self.wfile.write(corps)

            def do_GET(self):
                chemin = self.path.split("?", 1)[0]
                if chemin == "/":
                    self._envoyer(200, "text/html; charset=utf-8", PAGE.encode())
                elif chemin == "/ecran.png":
                    self._envoyer(200, "image/png", simulateur.png)
                elif chemin == "/flux":
                    self._flux()
                elif chemin == "/etat-parents" and simulateur.lecteur:
                    # Ce que le lecteur dépose dans le dépôt privé : pour le lire avant de l'envoyer.
                    etat = simulateur.lecteur.etat_pour_parents()
                    corps = en_texte(etat).encode() if etat else b"{}"
                    self._envoyer(200, "application/json; charset=utf-8", corps)
                elif chemin == "/etat" and simulateur.lecteur:
                    corps = json.dumps(simulateur.lecteur.resume(), ensure_ascii=False).encode()
                    self._envoyer(200, "application/json; charset=utf-8", corps)
                else:
                    self._envoyer(404, "text/plain", b"introuvable")

            def _flux(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                vue = -1
                try:
                    while True:
                        with simulateur.condition:
                            simulateur.condition.wait_for(lambda: simulateur.version != vue, timeout=15)
                            version, allume = simulateur.version, simulateur.allume
                        if version == vue:
                            self.wfile.write(b": rien de neuf\n\n")
                        else:
                            vue = version
                            self.wfile.write(f"data: {version} {1 if allume else 0}\n\n".encode())
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

            def do_POST(self):
                if self.path not in ("/bouton", "/simulation"):
                    self._envoyer(404, "text/plain", b"introuvable")
                    return
                try:
                    taille = int(self.headers.get("Content-Length", "0"))
                    donnees = json.loads(self.rfile.read(taille) or b"{}")
                    if simulateur.lecteur and self.path == "/bouton":
                        nom = donnees.get("nom")
                        if nom in ("A", "B", "X", "Y"):
                            simulateur.lecteur.evenement_bouton(nom, bool(donnees.get("appuye")))
                    elif simulateur.lecteur and self.path == "/simulation":
                        if "hors_ligne" in donnees:
                            simulateur.lecteur.simuler_hors_ligne(bool(donnees["hors_ligne"]))
                        if donnees.get("resultat_wifi") in ("accepté", "refusé", "absent"):
                            simulateur.lecteur.wifi.resultat = donnees["resultat_wifi"]
                    self._envoyer(204, "text/plain", b"")
                except (ValueError, OSError):
                    self._envoyer(400, "text/plain", b"requete invalide")

        serveur = ThreadingHTTPServer(("127.0.0.1", self.port), Requete)
        serveur.daemon_threads = True
        serveur.serve_forever()

// Étape 3e, parties 2 et 3 : essais automatiques du site des parents (docs/).
//
// Un faux GitHub tourne sur 127.0.0.1 : aucun essai n'appelle le vrai. Le site est servi sans changement,
// sauf l'adresse https://api.github.com, remplacée par celle du faux. Un Chrome caché ouvre les pages.
// Les groupes tournent en même temps, sauf un. À la fin, le lecteur (Python) contrôle tous les fichiers écrits.
//
// Usage : node outils/essai_site.mjs   (Node 22 ou plus récent, Google Chrome, environ 30 s)
// Options : --images dossier (captures d'écran), --seul groupe
// --serveur : pas d'essai, seulement le site et le faux GitHub, pour essayer à la main avec la fausse clé affichée
import { execFile, execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const RACINE = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SITE = join(RACINE, "docs");
const CHROME = process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PYTHON = process.env.PYTHON || "python3.14";
const option = nom => process.argv.includes(nom) ? process.argv[process.argv.indexOf(nom) + 1] : null;
const IMAGES = option("--images"), SEUL = option("--seul");
const CLE = "github_pat_" + "FAUSSE0CLE".repeat(8), DEPOT = "compte-essai/depot-essai";
const [P1, P2, P3, P4] = [..."ABCD"].map(x => "spotify:playlist:" + x.repeat(22));
const F1 = "https://exemple.test/un.xml", F2 = "https://exemple.test/deux.xml";
const RADIO = { adresse: "https://exemple.test/direct.mp3", nom: "Radio essai" };
const ANCIEN = "6bad428";          // le dernier lecteur sans radios
const attendre = ms => new Promise(r => setTimeout(r, ms));
const sha = texte => {
  const o = Buffer.from(texte);
  return createHash("sha1").update(`blob ${o.length}\0`).update(o).digest("hex");
};

for (const f of ["podcasts.js", "radios.js", "regles.js", "outils.js", "etat.js", "retires.js"]) (0, eval)(readFileSync(join(SITE, f), "utf8"));
const R = globalThis.Regles, E = globalThis.Etat;

// Résultats

const resultats = [], ecrits = [], demandes = [], consoles = [];
class Groupe {
  constructor(nom) {
    this.nom = nom;
    this.lignes = [];
  }
  verifier(quoi, bon, detail = "") {
    this.lignes.push([quoi, Boolean(bon), String(detail)]);
  }
}

// Faux GitHub, et serveur du site

const TYPES = { html: "text/html; charset=utf-8", js: "text/javascript; charset=utf-8", css: "text/css; charset=utf-8", svg: "image/svg+xml",
  png: "image/png", webmanifest: "application/manifest+json" };
const JOUR = 86400000;

class FauxGitHub {
  constructor(reglages, etat, options = {}) {
    Object.assign(this, { prive: true, cle: CLE, branches: { main: {} }, action: () => null, ecritures: [], commits: [], ...options });
    if (reglages !== undefined) this.regler(reglages);
    if (etat) this.deposer(etat);
  }
  /** depuis : ce changement a eu lieu il y a tant de jours. */
  regler(valeurs, depuis = 0) {
    this.noter("main", "reglages.json", typeof valeurs === "string" ? valeurs : JSON.stringify(valeurs, null, 2) + "\n", depuis);
  }
  noter(branche, fichier, texte, depuis = 0) {
    (this.branches[branche] ??= {})[fichier] = texte;
    this.commits.unshift({ sha: sha(`${this.commits.length} ${fichier} ${texte}`), branche, fichier, texte, date: new Date(Date.now() - depuis * JOUR).toISOString().replace(/\.\d+/, "") });
  }
  get reglages() {
    return JSON.parse(this.branches.main["reglages.json"]);
  }
  /** L'état du lecteur, comme s'il avait lu et accepté le fichier en cours. */
  deposer({ appareil = "simulateur", recu = true, appliques, refuses = [], version, date = new Date().toISOString(), veille = false, contenu = {}, depuis = 0, ...plus } = {}) {
    const texte = this.branches.main["reglages.json"] ?? "{}";
    const lus = appliques || (recu ? { volume: 30, volume_max: 100, episodes_par_podcast: 20, veille_sans_musique: 30, veille_avec_musique: 120, podcasts: [], radios: [], ...R.controler(JSON.parse(texte)).bons } : {});
    this.noter("etat", `etat-${appareil}.json`, JSON.stringify({ date, format: 1, appareil, veille,
      reglages: { appliques: lus, refuses, version: version ?? sha(texte) }, contenu: { playlists: [], podcasts: [], ...contenu }, ...plus }), depuis);
  }
  async demarrer() {
    const api = createServer((q, r) => {
      const morceaux = [];
      q.on("data", x => morceaux.push(x));
      q.on("end", () => this.repondre(q, r, Buffer.concat(morceaux).toString()));
    });
    this.api = await ecouter(api);
    const site = createServer((q, r) => {
      const nom = new URL(q.url, "http://x").pathname.slice(1) || "index.html";
      if (nom === "favicon.ico") return r.writeHead(204).end();
      if (nom === "cadre.html") return r.writeHead(200, { "Content-Type": TYPES.html }).end('<iframe src="/index.html"></iframe>');
      try {
        const octets = readFileSync(join(SITE, nom.replaceAll("..", ""))), sorte = nom.split(".").pop();
        r.writeHead(200, { "Content-Type": TYPES[sorte] }).end(sorte === "png" ? octets : octets.toString().replaceAll("https://api.github.com", this.api));
      } catch {
        r.writeHead(404).end();
      }
    });
    this.site = await ecouter(site);
    this.arreter = () => [api, site].forEach(x => {
      x.closeAllConnections();
      x.close();
    });
    return this;
  }
  repondre(q, r, corps) {
    const cors = { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Authorization, Content-Type, If-None-Match, X-GitHub-Api-Version",
      "Access-Control-Allow-Methods": "GET, POST, PATCH, PUT, DELETE", "Access-Control-Expose-Headers": "ETag, Retry-After, X-RateLimit-Remaining" };
    // Sans « close », Chrome renvoie lui-même une demande coupée (voir l'essai « coupure »).
    const rendre = (code, objet, plus = {}) => r.writeHead(code, { ...cors, ...(this.garder ? {} : { "Connection": "close" }), "Content-Type": "application/json", ...plus }).end(objet === null ? "" : JSON.stringify(objet));
    if (q.method === "OPTIONS") return rendre(204, null);
    demandes.push({ quand: Date.now(), api: this.api, methode: q.method, chemin: q.url, entetes: q.headers, corps });
    const action = this.action(q.method, q.url, this);
    if (action === "couper") return q.socket.destroy();
    if (Array.isArray(action)) return rendre(action[0], { message: "essai" }, action[1]);
    if (q.headers.authorization !== "Bearer " + this.cle) return rendre(401, { message: "Bad credentials" });
    const url = new URL(q.url, "http://x"), base = "/repos/" + DEPOT;
    if (!url.pathname.startsWith(base)) return rendre(404, {});
    const reste = decodeURIComponent(url.pathname.slice(base.length));
    if (!reste) return rendre(200, { full_name: DEPOT, private: this.prive });
    if (reste === "/commits") {
      const x = Object.fromEntries(url.searchParams);
      if (!this.branches[x.sha]) return rendre(404, {});
      return rendre(200, this.commits.filter(c => c.branche === x.sha && c.fichier === x.path && (!x.since || new Date(c.date) >= new Date(x.since)) && (!x.until || new Date(c.date) <= new Date(x.until)))
        .slice(0, Number(x.per_page ?? 30)).map(c => ({ sha: c.sha, commit: { message: "essai", committer: { date: c.date } } })));
    }
    const nom = reste.replace(/^\/contents\//, ""), donnees = corps ? JSON.parse(corps) : {}, ref = url.searchParams.get("ref");
    const ancien = this.commits.find(c => c.sha === ref);
    const fichiers = ancien ? { [ancien.fichier]: ancien.texte } : this.branches[q.method === "PUT" ? donnees.branch : ref];
    if (!fichiers) return rendre(404, {});
    if (!nom) return rendre(200, Object.keys(fichiers).map(name => ({ name })));
    const actuel = fichiers[nom];
    if (q.method === "GET") return actuel === undefined ? rendre(404, {})
      : rendre(200, { name: nom, sha: sha(actuel), encoding: "base64", content: Buffer.from(actuel).toString("base64").replace(/(.{60})/g, "$1\n") });
    if (q.method !== "PUT") return rendre(404, {});
    if (actuel !== undefined && !donnees.sha) return rendre(422, {});
    if (actuel !== undefined && donnees.sha !== sha(actuel)) return rendre(409, {});
    this.noter(donnees.branch, nom, Buffer.from(donnees.content, "base64").toString());
    this.ecritures.push(fichiers[nom]);
    ecrits.push(fichiers[nom]);
    if (action === "perdre la réponse") return q.socket.destroy();
    rendre(actuel === undefined ? 201 : 200, { content: { sha: sha(fichiers[nom]) } });
  }
}

const ecouter = serveur => new Promise(r => serveur.listen(0, "127.0.0.1", () => r(`http://127.0.0.1:${serveur.address().port}`)));

// Chrome caché

class Chrome {
  async demarrer() {
    this.dossier = mkdtempSync(join(tmpdir(), "essai-site-"));
    this.processus = spawn(CHROME, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${this.dossier}`, "--no-first-run",
      "--no-default-browser-check", "--disable-background-networking", "--disable-component-update", "--disable-sync", "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
    const adresse = await new Promise((oui, non) => {
      let texte = "";
      this.processus.stderr.on("data", x => {
        texte += x;
        const m = texte.match(/DevTools listening on (ws:\S+)/);
        if (m) oui(m[1]);
      });
      this.processus.on("exit", () => non(new Error("Chrome ne démarre pas")));
      setTimeout(() => non(new Error("Chrome ne répond pas")), 20000);
    });
    this.ws = new WebSocket(adresse);
    await new Promise((oui, non) => Object.assign(this.ws, { onopen: oui, onerror: non }));
    this.numero = 0;
    this.attentes = new Map();
    this.pages = new Map();
    this.ws.onmessage = ({ data }) => {
      const m = JSON.parse(data);
      if (m.id) {
        const [oui, non] = this.attentes.get(m.id) || [];
        this.attentes.delete(m.id);
        return m.error ? non?.(new Error(m.error.message)) : oui?.(m.result);
      }
      this.pages.get(m.sessionId)?.evenement(m.method, m.params);
    };
  }
  envoyer(method, params = {}, sessionId) {
    const id = ++this.numero;
    this.ws.send(JSON.stringify({ id, method, params, sessionId }));
    return new Promise((oui, non) => this.attentes.set(id, [oui, non]));
  }
  async arreter() {
    this.processus.kill();
    await attendre(300);
    rmSync(this.dossier, { recursive: true, force: true });      // notre dossier temporaire
  }
}
const chrome = new Chrome();

// Des fonctions ajoutées dans la page, pour agir comme un parent
const AIDES = `(() => {
  const visible = e => e.getClientRects().length > 0 && !e.closest("[inert]");
  const dans = () => document.querySelector("dialog") || document;
  globalThis.A = {
    bouton: t => [...dans().querySelectorAll("button")].find(b => visible(b) && (b.textContent === t || b.getAttribute("aria-label") === t)),
    clic: t => { const b = A.bouton(t); if (!b || b.disabled) return false; b.focus(); b.click(); return true; },
    champ: id => { const c = document.getElementById(id); c.focus(); c.select(); return true; },
    texte: () => dans() === document ? ["onglets", "page", "barre"].map(id => document.getElementById(id)?.innerText).join("\\n") : dans().innerText,
    liste: titre => { const c = [...document.querySelectorAll("section.carte")].find(x => x.querySelector("h2").textContent === titre);
      return [...c.querySelectorAll(".liste")][0]?.querySelectorAll(":scope > li .quoi") ? [...c.querySelector(".liste").querySelectorAll(".quoi")].map(q => (q.querySelector("b").textContent + " | " + q.querySelector("span").textContent).replaceAll("\\u00a0", " ")) : []; },
    pastille: titre => [...document.querySelectorAll(".tete")].find(x => x.firstChild.textContent === titre)?.querySelector(".suivi")?.textContent ?? null,
  };
})()`;

class Page {
  /** contexte : les pages du même contexte partagent leur mémoire (un appareil). */
  static async ouvrir(faux, { contexte, chemin = "/", largeur = 390, sombre = false, connecte = true, memoire = {}, vitesse = 1, onglet = "Contenu" } = {}) {
    const p = new Page();
    p.faux = faux;
    p.contexte = contexte || (await chrome.envoyer("Target.createBrowserContext")).browserContextId;
    const { targetId } = await chrome.envoyer("Target.createTarget", { url: "about:blank", browserContextId: p.contexte });
    p.session = (await chrome.envoyer("Target.attachToTarget", { targetId, flatten: true })).sessionId;
    p.erreurs = [];
    p.chargements = 0;
    chrome.pages.set(p.session, p);
    await Promise.all(["Page.enable", "Runtime.enable", "Log.enable"].map(x => p.envoyer(x)));
    await p.envoyer("Emulation.setFocusEmulationEnabled", { enabled: true });       // comme si chaque page était devant
    await p.envoyer("Emulation.setDeviceMetricsOverride", { width: largeur, height: 844, deviceScaleFactor: 2, mobile: true });
    await p.envoyer("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: sombre ? "dark" : "light" }] });
    const garde = { ...(connecte ? { "lecteur-musique.depot": JSON.stringify(DEPOT), "lecteur-musique.cle": JSON.stringify(CLE) } : {}), ...memoire };
    await p.envoyer("Page.addScriptToEvaluateOnNewDocument", { source: AIDES });
    // Le temps passe plus vite pour les relectures de la page : 15 s deviennent 0,3 s avec vitesse = 50.
    if (vitesse > 1) await p.envoyer("Page.addScriptToEvaluateOnNewDocument", { source: `(() => { const vrai = Date.now.bind(Date), depart = vrai(), compter = setInterval;
      globalThis.Date = class extends Date { constructor(...x) { super(...(x.length ? x : [Date.now()])); } static now() { return depart + (vrai() - depart) * ${vitesse}; } };
      globalThis.setInterval = (f, ms) => compter(f, ms / ${vitesse}); })()` });
    if (Object.keys(garde).length) {
      await p.aller("/style.css");
      await p.js(`Object.entries(${JSON.stringify(garde)}).forEach(([k, v]) => localStorage.setItem(k, v))`);
    }
    await p.aller(chemin);
    if (connecte && chemin === "/" && onglet) await p.clic(onglet);
    return p;
  }
  envoyer(methode, params) {
    return chrome.envoyer(methode, params, this.session);
  }
  evenement(methode, p) {
    if (methode === "Page.loadEventFired") this.chargements++;
    if (methode === "Runtime.exceptionThrown") this.erreurs.push(p.exceptionDetails.exception?.description || p.exceptionDetails.text);
    if (methode === "Runtime.consoleAPICalled") consoles.push(JSON.stringify(p.args)) && ["error", "warning"].includes(p.type) && this.erreurs.push(JSON.stringify(p.args));
    if (methode === "Log.entryAdded") {
      consoles.push(p.entry.text + (p.entry.url || ""));
      if (["error", "warning"].includes(p.entry.level)) this.erreurs.push(`${p.entry.source} ${p.entry.text}`);
    }
  }
  async aller(chemin) {
    const avant = this.chargements;
    await this.envoyer("Page.navigate", { url: this.faux.site + chemin });
    await jusqua(() => this.chargements > avant);
  }
  /** onglet : null si la page des onglets ne doit pas venir. */
  async recharger(onglet = "Contenu") {
    await this.aller("/");
    if (onglet) await this.clic(onglet);
  }
  async js(expression) {
    const r = await this.envoyer("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || "erreur dans la page");
    return r.result.value;
  }
  /** Le texte de la page. Un élément mal construit s'y voit : « [object ...] », « undefined ». */
  async texte() {
    const texte = (await this.js("A.texte()")).replace(/\s+/g, " "), faute = /.{0,40}(?:\[object |\bundefined\b|\bNaN\b).{0,20}/.exec(texte)?.[0];
    if (faute && !this.erreurs.includes(faute)) this.erreurs.push(faute);
    return texte;
  }
  async voir(texte, delai = 6000) {
    const vu = await jusqua(async () => (await this.texte()).includes(texte), delai);
    if (!vu) throw new Error(`« ${texte} » n'apparaît pas. Page : ${(await this.texte()).slice(0, 700)}`);
    return true;
  }
  async contient(texte) {
    return (await this.texte()).includes(texte);
  }
  async clic(texte) {
    if (!await jusqua(() => this.js(`A.clic(${JSON.stringify(texte)})`), 4000)) throw new Error(`Bouton « ${texte} » absent ou gris`);
  }
  async ecrire(id, texte) {
    await this.js(`A.champ(${JSON.stringify(id)})`);
    if (texte) await this.envoyer("Input.insertText", { text: texte });
    else await this.js(`(c => { c.value = ""; c.dispatchEvent(new Event("input", { bubbles: true })); })(document.getElementById(${JSON.stringify(id)}))`);
  }
  liste(titre) {
    return this.js(`A.liste(${JSON.stringify(titre)})`);
  }
  pastille(titre) {
    return this.js(`A.pastille(${JSON.stringify(titre)})`);
  }
  /** Comme si une minute était passée : la page relit. */
  relire() {
    return this.js('document.activeElement?.blur(), document.dispatchEvent(new Event("visibilitychange"))');
  }
  async enregistrer(attendu = "Enregistré.") {
    await this.clic("Enregistrer");
    if (attendu) await this.voir(attendu);
  }
  /** carte : le titre d'une carte, pour une image de cette carte seule. */
  async image(nom, carte = null) {
    if (!IMAGES) return;
    if (carte) {
      const clip = await this.js(`(r => ({ x: 0, y: r.top + scrollY - 12, width: innerWidth, height: r.height + 24, scale: 2 }))([...document.querySelectorAll("section.carte")].find(x => x.querySelector("h2").textContent === ${JSON.stringify(carte)}).getBoundingClientRect())`);
      writeFileSync(join(IMAGES, nom + ".png"), Buffer.from((await this.envoyer("Page.captureScreenshot", { captureBeyondViewport: true, clip })).data, "base64"));
      return;
    }
    const h = await this.js("Math.ceil(document.documentElement.scrollHeight)");
    const dialogue = await this.js("Boolean(document.querySelector('dialog'))");
    const { data } = await this.envoyer("Page.captureScreenshot", dialogue ? {} : { captureBeyondViewport: true, clip: { x: 0, y: 0, width: await this.js("innerWidth"), height: Math.min(h, 3000), scale: 1 } });
    writeFileSync(join(IMAGES, nom + ".png"), Buffer.from(data, "base64"));
  }
}

async function jusqua(f, delai = 6000) {
  const fin = Date.now() + delai;
  for (;;) {
    const r = await f();
    if (r) return r;
    if (Date.now() > fin) return false;
    await attendre(25);
  }
}

const CONTENU = {
  playlists: [{ adresse: P1, nom: "Chansons", titres: 36, erreur: null }, { adresse: P2, nom: "Calme", titres: 12, erreur: null }],
  podcasts: [{ flux: F1, nom: "Histoires", episodes: 20, erreur: null }],
};
const DEPARTS = { playlists: [P1, P2], podcasts: [F1], volume: 30, volume_max: 80 };
const json = JSON.stringify;

// Groupes d'essais

const GROUPES = {
  async fichiers(g) {
    const noms = readdirSync(SITE), textes = Object.fromEntries(noms.map(n => [n, readFileSync(join(SITE, n), "utf8")]));
    const versions = new Set([...(textes["index.html"] + textes["site.webmanifest"]).matchAll(/\?v=([\w.]+)/g)].map(m => m[1])), html = textes["index.html"];
    g.verifier("Même numéro de version pour tous les fichiers de la page", versions.size === 1 && !/(?:src|href)"?[=:] ?"(?!https:)[^"?]+"/.test(html + textes["site.webmanifest"]), [...versions].join());
    g.verifier("Aucun script ni style en ligne dans la page", !/<script(?![^>]*\bsrc=)|<style|\sstyle=|\son\w+=/i.test(html));
    g.verifier("La politique de sécurité permet seulement le site et api.github.com",
      /default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src https:\/\/api\.github\.com; manifest-src 'self'; base-uri 'none'; form-action 'none'; require-trusted-types-for 'script'/.test(html) && /noindex, nofollow/.test(html));
    const code = Object.values(textes).join("\n");
    g.verifier("Jamais de HTML écrit depuis le code", !/innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|srcdoc/.test(code));
    const ailleurs = [...new Set([...code.matchAll(/https?:\/\/([a-z0-9.-]+\.[a-z]+)/gi)].map(m => m[1]))].filter(x => !["api.github.com", "open.spotify.com", "radiofrance-podcast.net", "icecast.radiofrance.fr", "www.w3.org"].includes(x));
    g.verifier("Aucune adresse d'un autre site", !ailleurs.length, ailleurs.join());
    const depots = [...code.matchAll(/(?:repos|github\.com)\/([\w.-]+\/[\w.-]+)|["'`]([\w-]+\/[\w.-]+)["'`]|\b(lecteur-musique-\w+)/g)]
      .map(m => m[1] || m[2] || m[3]).filter(x => x !== "compte/nom-du-depot" && !/^(application|text|image)\//.test(x));
    g.verifier("Aucune clé, ni adresse de dépôt GitHub, dans les fichiers (seulement l'exemple compte/nom-du-depot)", !/github_pat_[A-Za-z0-9]{5}/.test(code) && !depots.length, depots.join());
    g.verifier("Podcasts proposés : quatre adresses acceptées par le lecteur, une ligne de texte chacun", globalThis.PODCASTS_PROPOSES.length === 4
      && globalThis.PODCASTS_PROPOSES.every(p => !R.controler({ podcasts: [p.adresse, ...p.autres] }).refuses.length && p.texte && p.texte.length < 80));
    g.verifier("Radio proposée : Mon petit France Inter, trois adresses acceptées par le lecteur, avec son débit", globalThis.RADIOS_PROPOSEES.length === 1
      && globalThis.RADIOS_PROPOSEES.every(p => !R.controler({ radios: [p.adresse, ...p.autres].map(adresse => ({ adresse, nom: p.nom })) }).refuses.length && p.texte.length < 80 && p.debit === 43 && p.autres.length === 2));
    g.verifier("GitHub Pages sert les fichiers tels quels (.nojekyll)", noms.includes(".nojekyll"));
  },

  async regles(g) {
    const cas = JSON.parse(readFileSync(join(RACINE, "outils", "cas_reglages.json"), "utf8"));
    const rates = cas.filter(c => {
      const r = R.controler(c.valeurs);
      return json([r.bons, r.refuses.map(x => [x.reglage, x.raison])]) !== json([c.bons, c.refuses]);
    });
    g.verifier(`Liste commune avec le lecteur : ${cas.length} cas, mêmes réglages acceptés, mêmes raisons`, cas.length > 100 && !rates.length, rates.map(c => c.nom).join());
    const id = "37i9dQZF1DX0abcdEFGH12", bon = "spotify:playlist:" + id;
    const liens = [`https://open.spotify.com/playlist/${id}`, `https://open.spotify.com/playlist/${id}?si=abc123&pt=xyz`, `http://open.spotify.com/playlist/${id}`,
      `open.spotify.com/playlist/${id}`, `https://open.spotify.com/intl-fr/playlist/${id}?si=1`, `https://open.spotify.com/intl-pt-BR/playlist/${id}`,
      `https://open.spotify.com/embed/playlist/${id}?utm_source=generator`, `https://open.spotify.com/user/spotify/playlist/${id}`, `https://play.spotify.com/playlist/${id}`,
      bon, `spotify:user:quelqu.un:playlist:${id}`, `  ${bon}\n`, `Écoute cette playlist : https://open.spotify.com/playlist/${id}?si=1 !`,
      `HTTPS://OPEN.SPOTIFY.COM/playlist/${id}`, `https://open.spotify.com/playlist/${id}/`, `<iframe src="https://open.spotify.com/embed/playlist/${id}">`,
      `https://open.spotify.com/playlist/${id} https://open.spotify.com/playlist/${id}?si=2`];
    const faux = liens.filter(l => R.lienSpotify(l).adresse !== bon);
    g.verifier(`Lien de playlist Spotify : ${liens.length} formes reconnues`, !faux.length, faux.join(" ; "));
    const refus = [["", "Colle d'abord"], [`https://open.spotify.com/album/${id}`, "un album"], [`https://open.spotify.com/intl-fr/track/${id}?si=1`, "un titre"], [`spotify:artist:${id}`, "un artiste"],
      [`https://open.spotify.com/show/${id}`, "un podcast de Spotify"], [`https://open.spotify.com/user/x`, "un profil"], ["https://open.spotify.com/collection/tracks", "likés"], ["https://spotify.link/AbCd", "lien court"], ["https://spotify.app.link/AbCd", "lien court"],
      ["https://open.spotify.com/playlist/", "pas entier"], [`https://open.spotify.com/playlist/${id.slice(1)}`, "pas entier"], [`${bon}X`, "pas entier"],
      [`https://open.spotify.com/playlist/${id} https://open.spotify.com/playlist/${"A".repeat(22)}`, "plusieurs liens"], [`https://exemple.test/playlist/${id}`, "pas un lien"],
      [`https://open.spotify.com.exemple.test/playlist/${id}`, "pas un lien"], [`https://faux-open.spotify.com/playlist/${id}`, "pas un lien"], [id, "pas un lien"], ["javascript:alert(1)", "pas un lien"]];
    const mal = refus.filter(([l, mot]) => !R.lienSpotify(l).erreur?.includes(mot));
    g.verifier(`Autres liens : ${refus.length} refusés, avec la bonne raison`, !mal.length, mal.map(x => x[0] + " -> " + json(R.lienSpotify(x[0]))).join(" ; "));
    const flux = [[F1, F1], [` ${F1}\n`, F1], ["http://exemple.test/un.xml", F1], ["feed://exemple.test/un.xml", F1], ["feed:https://exemple.test/un.xml", F1], ["exemple.test/un.xml", F1]];
    g.verifier("Adresse RSS : http, feed et sans début deviennent https", flux.every(([a, b]) => R.adressePodcast(a).adresse === b) && R.adressePodcast(flux[2][0]).note && !R.adressePodcast(F1).note);
    const pages = ["", "bonjour", "https://podcasts.apple.com/fr/podcast/x/id1", "https://open.spotify.com/show/x", "https://www.radiofrance.fr/franceinter/podcasts/oli", "ftp://exemple.test/a", "https://a b.test/x", "https://moi:secret@exemple.test/x", "javascript:alert(1)"];
    g.verifier("Page d'un podcast ou texte : refusés avec une explication", pages.every(x => R.adressePodcast(x).erreur));

    const son = RADIO.adresse, directs = [[son, son], [` ${son}\n`, son], [son.replace("https", "http"), son], [son.slice(8), son], ["https://exemple.test/direct?liste=a.m3u", "https://exemple.test/direct?liste=a.m3u"],
      ["https://exemple.test:8443/;stream.mp3", "https://exemple.test:8443/;stream.mp3"]];
    const pasDirects = [["", "Colle d'abord"], ["https://www.radiofrance.fr/franceinter/mon-petit-france-inter", "la page de la radio"], ["tunein.com/radio/x", "la page de la radio"], ["https://exemple.test/ecoute.m3u8?x=1", "une liste (.m3u8)"],
      ["https://exemple.test/a.PLS", "une liste (.pls)"], [F1, "l'adresse d'un podcast"], ["bonjour", "pas l'adresse d'un direct"], ["https://a b.test/x", "pas l'adresse d'un direct"], ["https://moi:secret@exemple.test/x", "pas l'adresse d'un direct"],
      ["javascript:alert(1)", "pas l'adresse d'un direct"], ["file:///etc/passwd", "pas l'adresse d'un direct"]];
    const malLus = [...directs.filter(([a, b]) => R.adresseRadio(a).adresse !== b), ...pasDirects.filter(([a, mot]) => !R.adresseRadio(a).erreur?.includes(mot))];
    g.verifier(`Adresse d'une radio : ${directs.length} formes acceptées, ${pasDirects.length} refusées avec la bonne raison`, !malLus.length && R.adresseRadio(directs[2][0]).note && !R.adresseRadio(son).note, json(malLus.map(([a]) => [a, R.adresseRadio(a)])));

    // Suivi des radios : ancien lecteur, lecteur à jour qui refuse, lecteur jamais vu
    const etatDe = (appliques, refuses = []) => ({ reglages: { appliques, refuses, version: "v" } }), fichier = { radios: [RADIO], volume: 40 }, raison = "10 au plus";
    const suivis = [etatDe({ volume: 40 }, [{ reglage: "radios", raison: "ce réglage n'existe pas" }]), etatDe({ volume: 40, radios: [] }, [{ reglage: "radios", raison }]), etatDe({ volume: 40, radios: [] }), etatDe({ volume: 40, radios: [RADIO] }), etatDe({}), null]
      .map(etat => R.suivre(fichier, "v", etat).radios);
    g.verifier("Radios : « à mettre à jour » seulement pour un lecteur qui ne les connaît pas ; un vrai refus reste un refus", json(suivis.map(x => x.suivi)) === json(["ancien", "refusé", "attente", "reçu", "attente", "attente"]) && suivis[0].raison === null && suivis[1].raison === raison
      && R.suivre({ radios: [{ adresse: "x", nom: "" }] }, "v", etatDe({ volume: 40 })).radios.suivi === "refusé", json(suivis));

    // Deux parents retirent chacun une des deux dernières radios : une liste vide est permise
    const radios = (...x) => ({ ...R.valeursDe({}, null).valeurs, radios: x.map(i => ({ adresse: `https://exemple.test/${i}`, nom: `Radio ${i}`, brut: null })) });
    g.verifier("Radios : deux retraits par deux parents peuvent vider la liste", json(R.comparer(radios(1, 2), radios(1), radios(2)).choix[0]?.deux) === "[]");

    // Écriture : le reste du fichier est gardé
    const donnees = { "remarque <b>": { a: [1, 2] }, playlists: [{ adresse: P1, nom: "Un", image: "x.png" }, P2, { adresse: P3 }], attente_podcasts: 45, volume: 30, podcasts: [F1], plus_tard: null };
    const v = R.valeursDe(donnees, null).valeurs, n = R.copie(v);
    g.verifier("Rien de changé : aucun réglage à enregistrer", !R.changes(v, n).length);
    n.playlists[1].nom = "  Deux ";
    n.playlists.reverse();
    n.volume_max = 60;
    const neuf = JSON.parse(R.ecrire(donnees, v, n));
    g.verifier("Seul ce qui a changé est réécrit : réglages et mots inconnus gardés, attente_podcasts aussi",
      json(neuf) === json({ ...donnees, playlists: [{ adresse: P3 }, { adresse: P2, nom: "Deux" }, { adresse: P1, nom: "Un", image: "x.png" }], volume_max: 60 }), json(neuf));
    n.playlists[2].nom = "";
    g.verifier("Nom effacé : le mot inconnu à côté reste", json(JSON.parse(R.ecrire(donnees, v, n)).playlists[2]) === json({ adresse: P1, image: "x.png" }));
    let refusee = false;
    try {
      R.ecrire(donnees, v, { ...n, volume: 300 });
    } catch {
      refusee = true;
    }
    g.verifier("Un réglage que le lecteur refuserait n'est jamais écrit", refusee);

    // Deux parents
    const l = (...x) => x.map(y => typeof y === "string" ? { adresse: y, nom: "" } : { adresse: y[0], nom: y[1] });
    const montrer = x => x && x.map(y => y.adresse.at(-1) + y.nom).join(" "), base = l(P1, P2, P3);
    const cas2 = [
      ["deux ajouts", l(P1, P2, P3, P4), l("Z", P1, P2, P3), "Z A B C D"], ["ajout et retrait", l(P1, P2, P3, P4), l(P2, P3), "B C D"],
      ["même ajout", l(P1, P2, P3, P4), l(P4, P1, P2, P3), "D A B C"], ["même ajout, deux noms", l(P1, P2, P3, [P4, "x"]), l(P1, P2, P3, [P4, "y"]), null],
      ["ordre et nom", l(P3, P1, P2), l([P1, "x"], P2, P3), "C Ax B"], ["ordre et ajout", l(P3, P2, P1), l(P1, P4, P2, P3), "C B A D"], ["deux ordres", l(P3, P1, P2), l(P2, P1, P3), null],
      ["deux noms, même playlist", l([P1, "x"], P2, P3), l([P1, "y"], P2, P3), null], ["deux noms, deux playlists", l([P1, "x"], P2, P3), l(P1, [P2, "y"], P3), "Ax By C"],
      ["retirée et renommée", l(P2, P3), l([P1, "y"], P2, P3), null], ["deux retraits", l(P2, P3), l(P1, P2), "B"], ["retrait et ordre", l(P2, P3), l(P3, P2, P1), "C B"],
    ];
    const ecarts = cas2.map(([nom, a, b, attendu]) => [nom, montrer(R.reunir(base, a, b)), attendu]).filter(([, a, b]) => a !== b);
    g.verifier(`Deux listes changées en même temps : ${cas2.length} cas, réunies ou à choisir`, !ecarts.length, json(ecarts));
    const c = R.comparer({ ...v, playlists: l(P1, P2) }, { ...v, playlists: l(P1) }, { ...v, playlists: l(P2) });
    g.verifier("Chacun retire une playlist, il n'en resterait aucune : à choisir, jamais « les deux »", c.choix.length === 1 && c.choix[0].deux === null);
  },

  async connexion(g) {
    const faux = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer();
    const p = await Page.ouvrir(faux, { connecte: false, memoire: { carnet_theme: "dark", "autre.cle": "secret d'un autre site" } });
    await p.voir("Connexion");
    const essayer = async (depot, cle, attendu) => {
      await p.ecrire("depot", depot);
      await p.ecrire("cle", cle);
      await p.clic("Se connecter");
      return p.voir(attendu);
    };
    const avant = demandes.length;
    await essayer("pas une adresse", CLE, "n'a pas la forme attendue");
    await essayer(DEPOT, "ghp_ancienne", "pas une clé entière");
    g.verifier("Adresse ou clé mal copiée : expliqué, rien n'est envoyé", demandes.slice(avant).every(d => !d.chemin.includes("pas une")) );
    await essayer(DEPOT, "github_pat_" + "X".repeat(60), "GitHub refuse cette clé");
    await essayer("compte-essai/autre", CLE, "Dépôt introuvable");
    faux.prive = false;
    await essayer(DEPOT, CLE, "Ce dépôt est public");
    g.verifier("Clé refusée, dépôt introuvable, dépôt public : refusés, et rien n'est gardé sur l'appareil", await p.js('Object.keys(localStorage).every(k => !k.startsWith("lecteur-musique."))'));
    faux.prive = true;
    faux.action = (m, u) => u.includes("/contents/") ? [403, {}] : null;
    await essayer(DEPOT, CLE, "pas assez de droits");
    faux.action = (m, u) => u.startsWith("/repos/") ? [301, { Location: faux.api + "/ailleurs" }] : null;
    const n = demandes.length;
    await essayer(DEPOT, CLE, "Dépôt introuvable");
    g.verifier("Dépôt renommé : la redirection n'est pas suivie", !demandes.slice(n).some(d => d.chemin.includes("ailleurs")));
    faux.action = () => null;
    p.erreurs = p.erreurs.filter(e => !/network Failed to load resource/.test(e));
    await essayer(`https://github.com/${DEPOT}/tree/main`, CLE, "Dernières nouvelles");
    g.verifier("Bonne clé, avec l'adresse copiée du navigateur : la page s'ouvre", true);
    await p.recharger();
    await p.voir("Chansons");
    g.verifier("La clé est gardée sur l'appareil : pas demandée une deuxième fois", true);
    await p.clic("Réglages");
    await p.ecrire("champ-volume_max", "70");
    faux.cle = "autre";
    await p.enregistrer("GitHub refuse cette clé");
    g.verifier("Clé supprimée sur GitHub : connexion demandée, le travail est gardé", await p.contient("Tes changements sont gardés") && (await p.js('localStorage.getItem("lecteur-musique.brouillon")')).includes("70"));
    faux.cle = CLE;
    await p.ecrire("cle", CLE);
    await p.clic("Se connecter");
    await p.voir("pas encore enregistré");
    await p.enregistrer();
    g.verifier("Avec une nouvelle clé, le travail reprend et s'enregistre", faux.reglages.volume_max === 70);
    await p.clic("Réglages");
    await p.clic("Oublier la clé sur cet appareil");
    await p.voir("Oublier la clé sur cet appareil ?");
    await p.clic("Oublier la clé");
    await p.voir("Connexion");
    const reste = await p.js("JSON.stringify(Object.fromEntries(Object.entries(localStorage)))");
    g.verifier("« Oublier la clé » efface tout ce qui est à nous, et rien de l'autre site", reste === json({ carnet_theme: "dark", "autre.cle": "secret d'un autre site" }) || (JSON.parse(reste).carnet_theme === "dark" && Object.keys(JSON.parse(reste)).length === 2), reste);
    await p.recharger(null);
    g.verifier("Après rechargement, la clé est de nouveau demandée", await p.voir("Connexion"));
    p.erreurs = p.erreurs.filter(e => !/network Failed to load resource/.test(e));
    const c = await Page.ouvrir(faux, { chemin: "/cadre.html", connecte: true });
    await attendre(300);
    g.verifier("Dans la page d'un autre site, le site ne démarre pas", (await c.js('frames[0].document.getElementById("page").innerText.trim()')) === "");
    return [p, c];
  },

  /** Les fonctions qui lisent l'état et l'historique, sans page. */
  async lecture(g) {
    const maintenant = new Date(2026, 11, 25, 15, 0), il_y_a = min => new Date(maintenant - min * 60000).toISOString();
    const etat = (min, plus = {}) => ({ date: il_y_a(min), veille: false, lecture: { titre: "local:a", nom: "Un titre", playlist: "Une playlist", etat: "lecture" }, reglages: { appliques: {} }, ...plus });
    const silences = [["44 min", etat(44), "lecture"], ["45 min juste", etat(45), "lecture"], ["45 min et 1 s", etat(45 + 1 / 60), "silence"], ["46 min, rien en cours", etat(46, { lecture: null }), "silence"],
      ["44 min, rien en cours", etat(44, { lecture: null }), "arret"], ["en veille depuis 1 h", etat(60, { veille: true }), "veille"], ["en veille depuis 3 jours", etat(4320, { veille: true }), "veille"],
      ["longues durées de veille : sans effet", etat(46, { reglages: { appliques: { veille_sans_musique: 720, veille_avec_musique: 720 } } }), "silence"],
      ["heure du lecteur en avance", etat(-600), "lecture"], ["sans date", { ...etat(0), date: undefined }, "lecture"], ["date illisible", { ...etat(0), date: "hier" }, "lecture"]];
    const rates = silences.filter(([, e, attendu]) => E.situation(e, maintenant) !== attendu);
    g.verifier(`« Éteint ou sans Internet » : ${silences.length} cas, après 45 min sans nouvelles, jamais en veille`, !rates.length, json(rates.map(x => [x[0], E.situation(x[1], maintenant)])));
    g.verifier("Le silence se compte jusqu'à la dernière lecture du site : un téléphone sans Internet n'accuse pas le lecteur", E.situation(etat(600), new Date(maintenant - 590 * 60000)) === "lecture" && E.situation(etat(600), null) === "lecture");
    const id = "0123456789ABCDEFabcdef", faux = [`spotify:playlist:${id}`, `spotify:track:${id}x`, `spotify:track:${id.slice(1)}`, `spotify:track:${id}\n`, ` spotify:track:${id}`, `spotify:track:${id}/../x`, `x spotify:track:${id}`,
      "spotify:track:../../evil.test", "javascript:alert(1)", "https://exemple.test/", "spotify:local:A:B:C:120", "local:Histoires/a.mp3", "", null, undefined, 3, {}, [`spotify:track:${id}`]];
    g.verifier(`Adresse vers Spotify : un titre ou un épisode valide seulement, ${faux.length} autres textes refusés`, E.adresseSpotify(`spotify:track:${id}`) === `https://open.spotify.com/track/${id}`
      && E.adresseSpotify(`spotify:episode:${id}`) === `https://open.spotify.com/episode/${id}` && faux.every(x => E.adresseSpotify(x) === null));
    const fin = (soloist, a, m, j) => E.finSoloist({ versions: { soloist } }, new Date(a, m - 1, j, 23, 50)), v = "soloist 2.1.1.7 build 1798005672 (20261223)";
    const f = fin(v, 2026, 12, 25);
    const reste = [[2027, 3, 8, 15, false], [2027, 3, 9, 14, true], [2027, 3, 23, 0, true], [2027, 3, 24, -1, true]].filter(([a, m, j, r, presse]) => fin(v, a, m, j).reste !== r || E.soloistPresse(fin(v, a, m, j)) !== presse);
    g.verifier("Soloist du 23/12/2026 : fini 90 jours après, le 23/03/2027. Alerte à partir du 09/03/2027, 14 jours avant", f.fin.toLocaleDateString("fr-FR") === "23/03/2027" && !E.soloistPresse(f) && !reste.length, json(reste));
    g.verifier("Version de Soloist vide, sans date ou avec une date impossible : pas d'alerte", [undefined, null, "", "soloist 2.1", "x (20261332)", "x (20260231)", 3].every(x => fin(x, 2030, 1, 1) === null && !E.alertes({ versions: { soloist: x } }, new Date(2030, 0, 1)).length));
    const vides = [{}, { lecture: 3, volume: "x", spotify: "x", avis: "x", signaux: {}, suggestions: null, versions: 4, derniere_erreur: "x", contenu: 3, reglages: [] }, { avis: [null, 3, {}], signaux: [null, {}], suggestions: [{}, "x"], contenu: { playlists: [null, { erreur: 3 }, { erreur: "x" }] } }];
    let erreur = "";
    try {
      for (const x of vides) for (const nom of ["titreEnCours", "volume", "suggestions", "signaux", "spotifyConnecte", "enPanne", "alertes", "finSoloist", "situation"]) E[nom](x, maintenant);
    } catch (e) {
      erreur = e.stack;
    }
    g.verifier("Champs absents, vides ou inconnus : aucune erreur", !erreur, erreur);

    // Retirés récemment
    const { calculer, listes } = globalThis.Retires, jour = n => new Date(2026, 11, n);
    const versions = (...l) => l.map(([n, contenu]) => ({ date: jour(n), listes: listes(typeof contenu === "string" ? contenu : json(contenu)) }));
    const montrer = l => l.map(x => `${x.cle[0] + x.cle[1]} ${x.adresse.at(-1) === "l" ? x.adresse.split("/").pop().split(".")[0] : x.adresse.at(-1)}${x.nom && " " + x.nom} ${x.date.getDate()}`).join(", ");
    const [A, B, C] = [P1, P2, P3], cas = [
      ["une playlist retirée", versions([1, { playlists: [A, B] }], [5, { playlists: [A] }]), "pl B 5"],
      ["retirée puis remise", versions([1, { playlists: [A, B] }], [5, { playlists: [A] }], [6, { playlists: [B, A] }]), ""],
      ["retirée, remise, retirée : la dernière date, le dernier nom", versions([1, { playlists: [A, B] }], [5, { playlists: [A] }], [6, { playlists: [A, { adresse: B, nom: "Calme" }] }], [9, { playlists: [A] }]), "pl B Calme 9"],
      ["fichier abîmé, liste absente ou refusée au milieu : ignorés", versions([1, { playlists: [A, B, C] }], [2, "{"], [3, { volume: 3 }], [4, { playlists: [] }], [5, { playlists: ["x"] }], [6, { playlists: [A, C] }]), "pl B 6"],
      ["ordre ou nom changé : rien", versions([1, { playlists: [A, B] }], [2, { playlists: [{ adresse: B, nom: "x" }, A] }]), ""],
      ["podcast passé de http à https : rien ; deux podcasts retirés, le plus récent d'abord", versions([1, { podcasts: [F1, F2, "https://exemple.test/trois.xml"] }], [2, { podcasts: [{ flux: F1, nom: "Un" }, F2] }], [3, { podcasts: [F2] }]), "po un Un 3, po trois 2"],
      ["première liste du fichier : comparée à celle du lecteur", versions([4, { playlists: [A] }]), "pl C 4, pl B 4", { playlists: [C, B, A].map(adresse => ({ adresse, nom: "" })) }],
    ];
    const ecarts = cas.filter(([, vs, attendu, depart]) => montrer(calculer(vs, depart)) !== attendu).map(([nom, vs, , depart]) => [nom, montrer(calculer(vs, depart))]);
    g.verifier(`Playlists et podcasts retirés, d'après l'historique : ${cas.length} cas`, !ecarts.length, json(ecarts));
  },

  async maintenant(g) {
    const pirate = '<img src=x onerror="window.pirate=1">', titre = { titre: "local:Histoires/a.mp3", nom: "Le petit ours", playlist: "Histoires", etat: "lecture", source: "local" };
    const faux = await new FauxGitHub(DEPARTS, { contenu: CONTENU, lecture: titre, volume: 40, spotify: { soloist: true, connecte: true } }).demarrer();
    const p = await Page.ouvrir(faux, { onglet: null, largeur: 360 }), vus = [];
    await p.voir("Le petit ours");
    g.verifier("Le site s'ouvre sur « Maintenant »", await p.js('document.querySelector("nav [aria-current]").textContent') === "Maintenant" && json(await p.js('[...document.querySelectorAll("nav button")].map(x => x.textContent)')) === json(["Maintenant", "Écoute", "Contenu", "Réglages", "Santé"]));
    g.verifier("Titre en cours, playlist, volume et heure des dernières nouvelles", await p.pastille("Maintenant") === "En lecture" && await p.contient("Le petit ours Histoires Volume : 40 % Dernières nouvelles : aujourd'hui à") && !await p.contient("Santé :"));
    await p.image("maintenant");
    const heure = min => new Date(Date.now() - min * 60000).toISOString();
    for (const [plus, pastille, dedans, dehors] of [
      [{ lecture: { ...titre, etat: "pause" }, date: heure(40) }, "En pause", "Le petit ours", "Éteint"],
      [{ lecture: null }, "Rien en cours", "Allumé, sans musique.", "Le petit ours"],
      [{ veille: true, date: heure(3000) }, "En veille", "Il n'envoie rien pendant la veille", "Volume"],
      [{ date: heure(50) }, "Éteint ou sans Internet", "Dernier titre connu Le petit ours", "Volume"],
      [{ lecture: { ...titre, nom: pirate, etat: "danse" }, volume: 999 }, null, pirate, "Volume"],
      [{ lecture: { ...titre, nom: null }, volume: undefined }, "En lecture", "Histoires", "Volume"],
      [{ spotify: { soloist: false, connecte: false } }, "En lecture", "À regarder dans l'onglet Santé : Spotify n'est pas connecté.", "xx"],
    ]) {
      faux.deposer({ contenu: CONTENU, lecture: titre, volume: 40, ...plus });
      await p.relire();
      const bon = await jusqua(async () => await p.pastille("Maintenant") === pastille && await p.contient(dedans), 3000) && !await p.contient(dehors);
      vus.push([pastille, bon]);
      if (pastille === "En veille" || pastille?.startsWith("Éteint")) await p.image("maintenant-" + (plus.veille ? "veille" : "eteint"));
    }
    g.verifier("Pause, rien en cours, veille, éteint, mot inconnu, champs absents, alerte : chaque cas a son texte", vus.every(x => x[1]) && !await p.js("window.pirate || document.querySelectorAll('img').length"), json(vus));
    g.verifier("Alerte : un point sur l'onglet Santé, dit aussi aux lecteurs d'écran", await p.js('A.bouton("Santé, à regarder")?.classList.contains("alerte")'));
    faux.branches.etat = {};
    await p.relire();
    g.verifier("Aucun état : « Le lecteur n'a encore rien envoyé », dans les trois onglets", await p.voir("Le lecteur n'a encore rien envoyé") && (await p.clic("Écoute"), await p.voir("Le lecteur n'a encore rien envoyé")) && (await p.clic("Santé"), await p.voir("Le lecteur n'a encore rien envoyé")));

    // Le temps passe, sans rien de nouveau dans le dépôt
    const lent = await new FauxGitHub(DEPARTS, { contenu: CONTENU, lecture: titre, date: heure(0) }).demarrer();
    const q = await Page.ouvrir(lent, { onglet: null, vitesse: 600 });
    await q.voir("Le petit ours");
    const avant = await q.pastille("Maintenant"), change = await jusqua(async () => await q.pastille("Maintenant") === "Éteint ou sans Internet", 8000);
    lent.action = () => "couper";
    lent.deposer({ contenu: CONTENU, lecture: titre });
    await q.voir("GitHub ne répond pas");
    g.verifier("Page laissée ouverte : elle passe seule à « Éteint ou sans Internet » après le délai", avant === "En lecture" && change);
    const seul = await new FauxGitHub(DEPARTS, { contenu: CONTENU, lecture: titre, date: heure(0) }).demarrer();
    const r = await Page.ouvrir(seul, { onglet: null, vitesse: 600 });
    await r.voir("Le petit ours");
    seul.action = () => "couper";
    await r.voir("GitHub ne répond pas");
    await attendre(6000);
    g.verifier("Téléphone sans Internet pendant 1 h : le lecteur n'est pas dit éteint", await r.pastille("Maintenant") === "En lecture", await r.pastille("Maintenant"));
    for (const x of [q, r]) x.erreurs = x.erreurs.filter(e => !/network Failed to load resource|CORS/.test(e));
    return [p, q, r];
  },

  async ecoute(g) {
    const t = n => "spotify:track:" + String(n).padStart(22, "0"), pirate = "<b onclick=x>Pirate</b>";
    const etat = { contenu: CONTENU,
      suggestions: [{ titre: t(1), nom: "Titre du matin", playlist: "Chansons", raison: "je n'aime pas", jours: ["2026-12-20"] },
        { titre: t(2), nom: pirate, playlist: "Calme", raison: "passé 3 fois", jours: ["2026-12-20", "2026-12-22"] },
        { titre: "local:Histoires/ours.mp3", nom: "L'ours", playlist: "Histoires", raison: "passé 3 fois", jours: ["2026-12-20", "2026-12-21", "2026-12-22"] },
        { titre: "spotify:track:court", nom: "Adresse fausse", raison: "raison inconnue" }],
      avis: [...Array.from({ length: 7 }, (_, i) => ({ titre: t(10 + i), avis: "aime", nom: `Cœur ${i + 1}`, moment: "2026-12-20T18:05:00", playlist: i ? "Chansons" : null })), { titre: t(1), avis: "naime_pas", nom: "Titre du matin", moment: "2026-12-21T09:00:00", playlist: "Chansons" }],
      signaux: [{ moment: "2026-12-22T08:01:00", signal: "passe", titre: t(2), nom: "Un", playlist: "Calme", entendu_s: 12.4 }, { moment: "2026-12-22T08:00:00", signal: "complete", titre: t(3), nom: "Deux", playlist: "Calme" },
        { moment: "2026-12-21T08:00:00", signal: "reecoute", titre: t(3), nom: "Trois" }, { signal: "nouveau_mot", nom: "Quatre" }, {}, ...Array.from({ length: 25 }, (_, i) => ({ moment: "2026-12-20T08:00:00", signal: "complete", nom: `S${i}` }))] };
    const faux = await new FauxGitHub(DEPARTS, etat).demarrer(), p = await Page.ouvrir(faux, { onglet: "Écoute", largeur: 360 });
    const liste = titre => p.js(`[...[...document.querySelectorAll("section.carte")].find(x => x.querySelector("h2").textContent.startsWith(${json(titre)})).querySelectorAll(".liste > li")].map(x => x.innerText.replace(/\\s+/g, " ").trim())`);
    const retirer = await liste("À retirer");
    g.verifier("Titres à retirer peut-être : nom, playlist, raison et jours ; un nom avec du HTML reste du texte", retirer.length === 4 && retirer[0] === "Titre du matin Chansons Raison : je n'aime pas Ouvrir dans Spotify"
      && retirer[1] === pirate + " Calme Raison : passé 3 fois, le 20/12/2026 et le 22/12/2026 Ouvrir dans Spotify", json(retirer));
    const liens = await p.js('[...document.querySelectorAll("#page a")].map(a => [a.getAttribute("href"), a.target, a.rel])');
    g.verifier("Bouton « Ouvrir dans Spotify » : l'adresse exacte du titre, dans une nouvelle page. Aucun pour un fichier du lecteur ou une adresse fausse",
      json(liens) === json([1, 2].map(n => ["https://open.spotify.com/track/" + String(n).padStart(22, "0"), "_blank", "noopener noreferrer"])) && retirer[2].endsWith("passé 3 fois, le 20/12/2026, le 21/12/2026 et le 22/12/2026 Épisode de podcast ou fichier du lecteur : il n'est pas dans Spotify.") && retirer[3].endsWith("Pas de lien vers Spotify pour ce titre."), json(liens));
    await p.image("ecoute");
    const court = (await liste("Ses cœurs")).length;
    await p.clic("Tout montrer (7)");
    const coeurs = await liste("Ses cœurs"), tristes = await liste("Ses visages tristes");
    faux.deposer({ ...etat, volume: 12 });
    await p.relire();
    await attendre(300);
    g.verifier("Cœurs et visages tristes : 5 d'abord, puis tout, et la liste reste ouverte à la relecture", court === 5 && coeurs.length === 7 && (await liste("Ses cœurs")).length === 7 && coeurs[0] === "Cœur 1 Plus dans ses playlists Le 20/12/2026 à 18:05" && json(tristes) === json(["Titre du matin Chansons Le 21/12/2026 à 09:00"]), json([coeurs[0], tristes]));
    await p.clic("Tout montrer (30)");
    const signaux = await liste("Ses derniers signaux");
    g.verifier("30 derniers signaux, avec des mots simples ; un signal inconnu ou vide ne gêne pas. Pas de temps d'écoute", signaux.length === 30 && signaux[0] === "Un Passé, Calme Le 22/12/2026 à 08:01" && signaux[1].includes("Écouté en entier") && signaux[2] === "Trois Réécouté Le 21/12/2026 à 08:00"
      && signaux[3] === "Quatre nouveau_mot" && signaux[4] === "Titre sans nom Signal inconnu" && !/12[.,]4|minute|seconde/.test(await p.js("document.getElementById('page').innerText")), json(signaux.slice(0, 5)));
    faux.deposer({ contenu: CONTENU, suggestions: [], avis: "x", signaux: null });
    await p.relire();
    g.verifier("Rien encore, ou listes illisibles : dit simplement", await p.voir("Rien à retirer pour le moment.") && await p.contient("Pas encore de cœur. ") && await p.contient("Pas encore de visage triste.") && await p.contient("Pas encore de signal."));
    return [p];
  },

  async sante(g) {
    const version = jours => {
      const d = new Date(Date.now() - jours * JOUR);
      return `soloist 2.1.1.7 build 1 (${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")})`;
    };
    const etat = (plus = {}) => ({ contenu: CONTENU, spotify: { soloist: true, connecte: true }, place_libre_go: 12.3, versions: { lecteur: "1a2b3c4 2026-12-23", soloist: version(10) }, derniere_erreur: null, ...plus });
    const faux = await new FauxGitHub(DEPARTS, etat()).demarrer(), p = await Page.ouvrir(faux, { onglet: "Santé", largeur: 360 });
    const rangs = () => p.js('Object.fromEntries([...document.querySelectorAll("dl > div")].map(x => [x.firstChild.textContent, x.lastChild.textContent.replaceAll("\\u00a0", " ")]))');
    const bien = await rangs(), jour = n => new Date(Date.now() + n * JOUR).toLocaleDateString("fr-FR");
    g.verifier("Tout va bien : Spotify, place, erreur et versions, sans alerte", json(bien) === json({ "Spotify": "Connecté", "Place libre": "12,3 Go", "Dernière erreur": "Aucune", "Version du lecteur": "1a2b3c4, du 23/12/2026", "Version de Soloist": `2.1.1.7, du ${jour(-10)}. Elle finit le ${jour(80)}.` })
      && await p.contient("Aucun problème connu.") && !await p.js('document.querySelector("nav .alerte, .avis")'), json(bien));
    await p.image("sante");
    const suivant = async (plus, attendu) => {
      faux.deposer(etat(plus));
      await p.relire();
      await p.voir(attendu);
      return rangs();
    };
    const bientot = await suivant({ versions: { lecteur: "1a2b3c4", soloist: version(76) } }, `La version de Soloist finit le ${jour(14)}. Après, Spotify ne marchera plus`);
    const point = await p.js('Boolean(document.querySelector("nav .alerte"))');
    await p.image("sante-soloist");
    await suivant({ versions: { soloist: version(75) } }, `Elle finit le ${jour(15)}`);
    const pas = !await p.js('document.querySelector("nav .alerte, .avis")');
    await suivant({ versions: { soloist: version(90) } }, "La version de Soloist finit aujourd'hui");
    await suivant({ versions: { soloist: version(91) } }, `La version de Soloist est finie depuis le ${jour(-1)} : Spotify ne marche plus`);
    g.verifier("Soloist : alerte à 14 jours, pas à 15, le dernier jour et après la fin", point && pas && bientot["Version du lecteur"] === "1a2b3c4");
    const mac = await suivant({ versions: { lecteur: "1a2b3c4", soloist: null }, place_libre_go: 1000 }, "1 000 Go");
    g.verifier("Sur le Mac, version de Soloist vide : « Pas connue », sans alerte", mac["Version de Soloist"] === "Pas connue" && !await p.js('document.querySelector("nav .alerte, .avis")'));
    const mal = await suivant({ spotify: { soloist: false, connecte: false }, derniere_erreur: { texte: "playlist n° 2 non chargée", depuis: "2026-12-20T08:05" }, contenu: {
      playlists: [CONTENU.playlists[0], { adresse: P2, nom: "Calme", titres: 12, erreur: "Spotify refuse cette playlist" }, { adresse: P3, nom: null, titres: null, erreur: "<i>x</i>" }],
      podcasts: [{ flux: F1, nom: "Histoires", episodes: 3, erreur: "le site du podcast ne répond pas" }] } }, "Soloist ne répond pas");
    const pannes = await p.js('[...document.querySelectorAll("#page .liste > li")].map(x => x.innerText.replace(/\\s+/g, " ").trim())');
    g.verifier("Spotify pas connecté, dernière erreur avec sa date, playlists et podcasts qui ne se chargent pas, avec la raison", mal["Spotify"] === "Pas connecté : Soloist ne répond pas" && mal["Dernière erreur"] === "Playlist n° 2 non chargée, le 20/12/2026 à 08:05"
      && json(pannes) === json(["Calme Spotify refuse cette playlist", "Playlist Spotify (...CCCC) <i>x</i>", "Histoires Le site du podcast ne répond pas"]), json([mal, pannes]));
    await p.image("sante-problemes");
    faux.deposer({ spotify: 3, versions: "x", place_libre_go: "x", derniere_erreur: 3, date: new Date(Date.now() - 5 * JOUR).toISOString() });
    await p.relire();
    await p.voir("Le lecteur est éteint ou sans Internet. Ces informations datent d'avant");
    g.verifier("Champs illisibles, et lecteur éteint : la page le dit, sans erreur", json(Object.values(await rangs())) === json(["Pas encore connu", "Pas connue", "Aucune", "Pas connue", "Pas connue"]), json(await rangs()));
    g.verifier("Rien sur la batterie : le lecteur ne la connaît pas", !/batterie/i.test(await p.js("A.texte()")));
    return [p];
  },

  async retires(g) {
    const liste = p => p.js('[...document.querySelectorAll("#retires .liste > li")].map(x => x.innerText.replace(/\\s+/g, " ").trim())');
    const attendue = (p, n) => jusqua(async () => (await liste(p)).length === n && !await p.js('document.getElementById("retires").innerText.includes("Lecture...")'));
    const jour = n => new Date(Date.now() - n * JOUR).toLocaleDateString("fr-FR"), P5 = "spotify:playlist:" + "E".repeat(22);
    const contenu = { playlists: [P1, P2, P3, P4, P5].map((adresse, i) => ({ adresse, nom: ["Chansons", "Calme", "Voyage", "Trop ancienne", "Matin"][i], titres: 3, erreur: null })), podcasts: [{ flux: F1, nom: "Histoires", episodes: 20, erreur: null }] };
    const faux = await new FauxGitHub().demarrer();
    faux.regler({ playlists: [P1, P2, P3, P4, { adresse: P5, nom: "Le matin", image: "x.png" }], podcasts: [{ flux: F1, nom: "Mes histoires" }, F2] }, 50);
    faux.regler({ playlists: [P1, P2, P3, { adresse: P5, nom: "Le matin", image: "x.png" }], podcasts: [{ flux: F1, nom: "Mes histoires" }, F2] }, 40);   // trop ancien
    faux.deposer({ contenu, depuis: 35 });
    faux.regler({ playlists: [P1, P2, P3], podcasts: [{ flux: F1, nom: "Mes histoires" }, F2] }, 29);
    faux.regler("{ fichier abîmé", 21);
    faux.deposer({ contenu, appliques: {}, depuis: 11 });
    faux.regler({ playlists: [P1, P2], podcasts: [F2], volume: 20 }, 10);
    faux.regler({ playlists: [P1], podcasts: [F2], volume: 20 }, 2);
    faux.deposer({ contenu: { playlists: [contenu.playlists[0]] } });
    const [p, autre] = await Promise.all([Page.ouvrir(faux, { largeur: 360 }), Page.ouvrir(faux)]);
    await attendue(p, 4);
    const vus = await liste(p);
    g.verifier("Retirés depuis moins de 30 jours, avec le nom choisi ou celui que le lecteur affichait ; le plus récent d'abord", json([...vus].sort()) === json([`Calme Playlist, retirée le ${jour(2)} Remettre`, `Voyage Playlist, retirée le ${jour(10)} Remettre`,
      `Mes histoires Podcast, retiré le ${jour(10)} Remettre`, `Le matin Playlist, retirée le ${jour(29)} Remettre`].sort()) && vus[0].startsWith("Calme") && vus[3].startsWith("Le matin"), json(vus));
    await attendue(autre, 4);
    g.verifier("La même liste sur le téléphone de l'autre parent", json(await liste(autre)) === json(vus) && !(await p.js("Object.keys(localStorage).join()")).includes("retir"));
    await p.image("retires");
    await p.clic("Remettre « Le matin »");
    await p.clic("Remettre « Mes histoires »");
    await p.clic("Remettre « Calme »");
    await p.voir("2 réglages changés");
    g.verifier("« Remettre » : de retour dans la liste, avec son nom, mais rien n'est écrit avant « Enregistrer »", (await liste(p)).length === 1 && json(await p.liste("Playlists")) === json(["Chansons | 3 titres", "Le matin | Pas encore enregistrée", "Calme | Pas encore enregistrée"]) && !faux.ecritures.length, json(await p.liste("Playlists")));
    await p.enregistrer();
    g.verifier("Enregistré : l'adresse, le nom et les mots inconnus du fichier sont revenus, le reste ne change pas", json(faux.reglages) === json({ playlists: [P1, { adresse: P5, nom: "Le matin", image: "x.png" }, P2], podcasts: [F2, { flux: F1, nom: "Mes histoires" }], volume: 20 }), json(faux.reglages));
    await autre.relire();
    g.verifier("L'autre parent voit la liste changer aussi", await attendue(autre, 1) && (await liste(autre))[0].startsWith("Voyage"), json(await liste(autre)));
    await p.clic("Renommer ou retirer « Calme »");
    await p.clic("Retirer...");
    await p.voir("« Retirés récemment » permet de la remettre pendant 30 jours");
    await p.clic("Retirer");
    await jusqua(async () => (await liste(p)).length === 2);
    const pasEncore = (await liste(p))[0];
    await p.enregistrer();
    await attendue(p, 2);
    g.verifier("Retirée à l'instant : visible tout de suite, avec sa date une fois enregistrée", pasEncore === "Calme Playlist, pas encore enregistrée Remettre" && (await liste(p))[0] === `Calme Playlist, retirée le ${jour(0)} Remettre`, json([pasEncore, await liste(p)]));
    // Chaque version est lue une seule fois
    const n = demandes.length;
    await p.clic("Santé");
    await p.clic("Contenu");
    await attendre(300);
    const lus = demandes.filter(d => d.api === faux.api && /contents\/reglages\.json\?ref=[0-9a-f]{40}/.test(d.chemin)).map(d => d.chemin);
    g.verifier("Chaque ancienne version est lue une fois par téléphone, et revenir sur l'onglet ne relit rien", !demandes.slice(n).some(d => d.api === faux.api && d.chemin.includes("/commits")) && lus.every(x => lus.filter(y => y === x).length <= 2), json(lus.length));

    // Fichier créé par le site : la première liste a retiré un podcast réglé seulement dans le lecteur
    const neuf = await new FauxGitHub().demarrer();
    neuf.regler({ volume: 20 }, 9);
    neuf.deposer({ appliques: { playlists: [P1], podcasts: [F1, F2, "https://exemple.test/prive.xml?…"] }, contenu, depuis: 8 });
    neuf.regler({ volume: 20, podcasts: [F2] }, 5);
    neuf.deposer({ contenu: {} });
    const q = await Page.ouvrir(neuf);
    await attendue(q, 2);
    const debut = await liste(q);
    g.verifier("Première liste écrite : ce qu'elle a retiré des réglages du lecteur est montré aussi ; une adresse avec un code caché n'a pas de bouton", debut.some(x => x === `Histoires Podcast, retiré le ${jour(5)} Remettre`)
      && debut.some(x => x.includes("Son adresse contient un code personnel") && !x.endsWith("Remettre")), json(debut));

    // Panne pendant la lecture de l'historique
    const casse = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer();
    casse.action = (m, u) => u.includes("/commits") ? "couper" : null;
    const r = await Page.ouvrir(casse);
    await r.voir("Liste pas lue. GitHub ne répond pas");
    const marche = (await r.liste("Playlists")).length === 2;
    casse.action = () => null;
    await r.clic("Recommencer");
    g.verifier("Historique pas lu : le reste de la page marche, et « Recommencer » suffit", marche && await r.voir("Rien n'a été retiré."));
    r.erreurs = r.erreurs.filter(e => !/network Failed to load resource|CORS/.test(e));
    return [p, autre, q, r];
  },

  /** Le site comme app sur l'écran d'accueil. */
  async application(g) {
    const m = JSON.parse(readFileSync(join(SITE, "site.webmanifest"), "utf8")), html = readFileSync(join(SITE, "index.html"), "utf8");
    const taille = nom => {
      const o = readFileSync(join(SITE, nom.split("?")[0]));
      return o.subarray(1, 4).toString() === "PNG" ? `${o.readUInt32BE(16)}x${o.readUInt32BE(20)} ${o[25]}` : "";       // 2 : sans transparence
    };
    g.verifier("Manifeste : adresses relatives, plein écran, icônes PNG aux bonnes tailles", m.start_url === "./" && m.scope === "./" && m.display === "standalone" && m.icons.length === 3 && m.icons.every(i => taille(i.src) === i.sizes + " 2") && m.icons.some(i => i.purpose === "maskable"));
    g.verifier("iPhone : icône PNG de 180 points sans transparence, nom court, plein écran", taille(/rel="apple-touch-icon" href="([^"]+)"/.exec(html)[1]) === "180x180 2" && /apple-mobile-web-app-capable" content="yes"/.test(html) && /apple-mobile-web-app-title" content="Lecteur"/.test(html));
    const faux = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer(), p = await Page.ouvrir(faux);
    const { url, errors, data } = await p.envoyer("Page.getAppManifest"), refus = await p.envoyer("Page.getInstallabilityErrors");
    g.verifier("Chrome lit le manifeste sans erreur, malgré la politique de sécurité, et propose l'installation", url.endsWith("site.webmanifest?v=3") && !errors.length && json(JSON.parse(data)) === json(m) && !refus.installabilityErrors.filter(x => x.errorId !== "in-incognito").length, json([url, errors, refus]));
    return [p];
  },

  async contenu(g) {
    const pirate = '<img src=x onerror="window.pirate=1">';
    const faux = await new FauxGitHub({ ...DEPARTS, note: "gardée", attente_podcasts: 45 },
      { contenu: { ...CONTENU, playlists: [{ adresse: P1, nom: pirate, titres: 36, erreur: null }, { adresse: P2, nom: "Calme", titres: 1, erreur: null }] } }).demarrer();
    const p = await Page.ouvrir(faux);
    await p.image("contenu-nom-html");
    g.verifier("Noms et nombres de titres donnés par le lecteur, un nom avec du HTML reste du texte",
      json(await p.liste("Playlists")) === json([pirate + " | 36 titres", "Calme | 1 titre"]) && !(await p.js("window.pirate || document.querySelectorAll('img').length")), json(await p.liste("Playlists")));
    g.verifier("Tout est reçu : la page le dit, avec la date et « Simulateur »", await p.contient("Le lecteur a reçu tous les réglages. Dernières nouvelles : aujourd'hui à") && await p.contient("(Simulateur)") && await p.pastille("Playlists") === "reçu");
    await p.ecrire("lien", "https://open.spotify.com/album/" + "C".repeat(22));
    await p.clic("Ajouter");
    await p.voir("Ce lien mène à un album");
    g.verifier("Mauvais lien : expliqué, et le texte collé reste dans le champ", (await p.js('document.getElementById("lien").value')).includes("/album/"));
    await p.ecrire("lien", `https://open.spotify.com/playlist/${"A".repeat(22)}?si=1`);
    await p.clic("Ajouter");
    g.verifier("Playlist déjà là : refusée", await p.voir("déjà dans la liste"));
    await p.ecrire("lien", `https://open.spotify.com/intl-fr/playlist/${"C".repeat(22)}?si=1`);
    await p.envoyer("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" });
    await p.voir("Playlist Spotify");
    g.verifier("Lien collé puis Entrée : ajoutée à la fin, pas encore enregistrée", (await p.liste("Playlists"))[2] === "Playlist Spotify (...CCCC) | Pas encore enregistrée" && await p.pastille("Playlists") === "pas enregistré"
      && (await p.js('document.getElementById("lien").value')) === "");
    await p.clic("Monter « Playlist Spotify (...CCCC) »");
    await p.clic("Monter « Playlist Spotify (...CCCC) »");
    g.verifier("Montée en premier : l'ordre change, le clavier reste sur cette playlist", (await p.liste("Playlists"))[0].startsWith("Playlist Spotify") && (await p.js("document.activeElement.getAttribute('aria-label')")).includes("Playlist Spotify"));
    await p.clic("Renommer ou retirer « Playlist Spotify (...CCCC) »");
    await p.ecrire("champ-nom", "x".repeat(61));
    await p.enregistrer("Ce nom est trop long");
    g.verifier("Nom trop long : rien n'est enregistré, le champ en cause est ouvert", !faux.ecritures.length && await p.contient("corrige d'abord ce qui est en rouge"));
    await p.ecrire("champ-nom", "  L'été « d'Oli » <i>1</i> ");
    await p.clic("Terminé");
    await p.clic("Renommer ou retirer « Calme »");
    await p.clic("Retirer...");
    await p.voir("Retirer « Calme » ?");
    await p.clic("Annuler");
    const garde = (await p.liste("Playlists")).length === 3;
    await p.clic("Retirer...");
    await p.voir("Un titre en cours ira jusqu'au bout");
    await p.image("retirer-playlist");
    await p.clic("Retirer");
    await p.voir("1 réglage changé");
    g.verifier("Retirer une playlist demande une confirmation", garde && (await p.liste("Playlists")).length === 2);
    g.verifier("Rien n'est écrit avant « Enregistrer »", !faux.ecritures.length && !demandes.some(d => d.methode === "PUT" && d.entetes.host === new URL(faux.api).host));
    await p.recharger();
    await p.voir("Tes changements pas encore enregistrés sont toujours là");
    await p.enregistrer();
    g.verifier("Page rechargée : le travail est encore là. Enregistré : seul « playlists » change dans le fichier",
      json(faux.reglages) === json({ ...DEPARTS, playlists: [{ adresse: P3, nom: "L'été « d'Oli » <i>1</i>" }, P1], note: "gardée", attente_podcasts: 45 }), json(faux.reglages));
    g.verifier("Playlist ajoutée : « Pas encore lue par le lecteur », et le réglage est en attente", (await p.liste("Playlists"))[0].endsWith("| Pas encore lue par le lecteur") && await p.pastille("Playlists") === "en attente");
    await p.clic(`Renommer ou retirer « ${pirate} »`);
    await p.clic("Retirer...");
    await p.clic("Retirer");
    await p.voir("1 réglage changé");
    await p.clic("Renommer ou retirer « L'été « d'Oli » <i>1</i> »");
    g.verifier("La dernière playlist ne peut pas être retirée", await p.js('A.bouton("Retirer...").disabled') && await p.contient("La dernière playlist ne peut pas être retirée"));
    await p.clic("Tout annuler");
    await p.voir("Annuler tes changements ?");
    await p.clic("Tout annuler");
    await jusqua(async () => (await p.liste("Playlists")).length === 2);
    g.verifier("« Tout annuler » revient au fichier enregistré", (await p.liste("Playlists")).length === 2 && !(await p.js('localStorage.getItem("lecteur-musique.brouillon")')) && faux.ecritures.length === 1);
    return [p];
  },

  async podcasts(g) {
    const [bestioles] = globalThis.PODCASTS_PROPOSES;
    const faux = await new FauxGitHub({ playlists: [P1], podcasts: [{ flux: F1, nom: "Histoires" }, bestioles.autres[0]] },
      { contenu: { podcasts: [{ flux: F1, nom: "Histoires", episodes: 20, erreur: null }, { flux: bestioles.autres[0], nom: "Bestioles", episodes: 20, erreur: null }] } }).demarrer();
    const p = await Page.ouvrir(faux, { sombre: true });
    await p.image("contenu-sombre");
    const proposes = () => p.js("[...document.querySelector('[data-f=titre-podcasts]').closest('section').querySelectorAll('h3 + .liste > li')].map(x => x.innerText.replace(/\\s+/g, ' '))");
    const debut = await proposes();
    g.verifier("Quatre podcasts proposés ; Bestioles, ajouté avec son autre adresse, est « Déjà ajouté »",
      debut.length === 4 && debut[0].endsWith("Déjà ajouté") && debut.slice(1).every(x => x.endsWith("Ajouter")) && debut[3].includes("Plutôt 7 à 12 ans"), json(debut));
    await p.clic("Ajouter « Les Odyssées »");
    await p.voir("Les Odyssées Pas encore enregistré");
    await p.ecrire("rss", "https://podcasts.apple.com/fr/podcast/x/id1");
    await p.js('document.querySelector("[data-f=ajouter-rss]").click()');
    const page = await p.voir("C'est la page du podcast");
    await p.ecrire("rss", F2.replace("https", "http"));
    await p.js('document.querySelector("[data-f=ajouter-rss]").click()');
    await p.voir("je l'ai changée");
    await p.enregistrer();
    g.verifier("Ajout d'un podcast proposé et d'une adresse RSS en http, changée en https",
      page && json(faux.reglages.podcasts) === json([{ flux: F1, nom: "Histoires" }, bestioles.autres[0], globalThis.PODCASTS_PROPOSES[3].adresse, F2]), json(faux.reglages.podcasts));
    faux.deposer({ contenu: { podcasts: [{ flux: F1, nom: "Histoires", episodes: 20, erreur: null }, { flux: bestioles.autres[0], nom: "Bestioles", episodes: 1, erreur: null },
      { flux: globalThis.PODCASTS_PROPOSES[3].adresse, nom: null, episodes: null, erreur: "même podcast que « Bestioles »" }, { flux: F2, nom: null, episodes: null, erreur: null }] } });
    await p.relire();
    await p.voir("Même podcast que « Bestioles »");
    const lignes = await p.liste("Podcasts");
    g.verifier("Même podcast avec une autre adresse, et podcast pas encore lu : la page le dit", lignes[1] === "Bestioles | 1 épisode" && lignes[2] === "Les Odyssées | Même podcast que « Bestioles »" && lignes[3] === "exemple.test | Pas encore lu par le lecteur", json(lignes));
    await p.clic("Renommer ou retirer « Histoires »");
    await p.clic("Retirer...");
    await p.voir("effacés du lecteur après 30 jours, même ceux qui ont un cœur");
    await p.image("retirer-podcast");
    await p.clic("Retirer");
    await p.voir("1 réglage changé");
    await p.ecrire("rss", F1);
    await p.js('document.querySelector("[data-f=ajouter-rss]").click()');
    await jusqua(async () => (await p.liste("Podcasts")).length === 4);
    g.verifier("Retiré puis remis avant d'enregistrer : il retrouve son nom", (await p.liste("Podcasts"))[3].startsWith("Histoires"));

    // Une adresse avec un code personnel, seulement dans le fichier local du lecteur
    const f2 = await new FauxGitHub({ playlists: [P1] }).demarrer();
    f2.deposer({ appliques: { playlists: [P1], podcasts: [F1 + "?…", F2] }, contenu: {} });
    const q = await Page.ouvrir(f2);
    g.verifier("Podcasts réglés seulement dans le lecteur : montrés, sans le code personnel", (await q.liste("Podcasts")).length === 2);
    await q.clic("Ajouter « Bestioles »");
    await q.enregistrer("Son adresse contient un code personnel");
    g.verifier("Une adresse incomplète n'est jamais recopiée dans les réglages", !f2.ecritures.length);
    return [p, q];
  },

  async radios(g) {
    const [france] = globalThis.RADIOS_PROPOSEES, france_ = { adresse: france.adresse, nom: france.nom };
    const brut = `{\n  "volume": 30,\n  "note": {"a": [1, 2]},\n  "playlists": [{"adresse": "${P1}", "nom": "Un", "image": "x.png"}, "${P2}"],\n  "podcasts": ["${F1}"],\n  "attente_podcasts": 45\n}\n`;
    const faux = await new FauxGitHub(brut, { contenu: CONTENU }).demarrer(), avant = faux.reglages;
    const p = await Page.ouvrir(faux, { largeur: 360 });
    const proposee = () => p.js(`Boolean(A.bouton("Ajouter « ${france.nom} »"))`), ajouter = () => p.js('document.querySelector("[data-f=ajouter-radio]").click()');
    const cartes = await p.js('[...document.querySelectorAll("section.carte h2")].map(x => x.textContent)');
    g.verifier("Section Radios, après les podcasts : la phrase sur Internet et les 43 Mo par heure, et rien de reçu ni d'attendu", json(cartes) === json(["Le lecteur", "Playlists", "Podcasts", "Radios", "Retirés récemment"])
      && await p.contient("Une radio demande Internet : « Mon petit France Inter » utilise 43 Mo par heure.") && await p.contient("Aucune radio.") && await p.pastille("Radios") === null && !await p.contient("mis à jour"), json(cartes));
    await p.image("radios-vide", "Radios");
    await p.clic("Réglages");
    await p.ecrire("champ-volume_max", "80");
    await p.enregistrer();
    g.verifier("Un fichier sans radios n'en reçoit pas quand un autre réglage change", json(faux.reglages) === json({ ...avant, volume_max: 80 }), json(faux.reglages));
    await p.clic("Contenu");
    const propose = await proposee();
    await p.clic(`Ajouter « ${france.nom} »`);
    await p.voir("1 réglage changé");
    g.verifier("« Mon petit France Inter » : ajoutée en un geste, avec son nom, puis elle n'est plus proposée", propose && !await proposee() && json(await p.liste("Radios")) === json([`${france.nom} | Pas encore enregistrée`])
      && !await p.contient("Radio proposée") && faux.ecritures.length === 1, json(await p.liste("Radios")));
    await p.enregistrer();
    g.verifier("Enregistrée : seule la liste des radios est ajoutée au fichier, tout le reste est gardé", json(faux.reglages) === json({ ...avant, volume_max: 80, radios: [france_] }), json(faux.reglages));
    g.verifier("En attente, puis reçue quand le lecteur répond", await p.pastille("Radios") === "en attente" && await p.contient("En attente : Radios, Volume maximum."));
    faux.deposer({ contenu: CONTENU });
    await p.relire();
    g.verifier("Radio reçue : « En direct, 43 Mo par heure »", await jusqua(async () => await p.pastille("Radios") === "reçu") && json(await p.liste("Radios")) === json([`${france.nom} | En direct, 43 Mo par heure`]), json(await p.liste("Radios")));

    // Une autre radio, avec son adresse et son nom
    await p.ecrire("radio", "https://exemple.test/ecoute.m3u");
    await ajouter();
    const fausse = await p.voir("C'est une liste (.m3u)") && await p.contient("Il faut un nom : un direct ne donne pas le sien.");
    await p.ecrire("radio", RADIO.adresse);
    await ajouter();
    await jusqua(async () => !await p.contient("C'est une liste (.m3u)"));
    g.verifier("Adresse ou nom qui manque : chaque champ dit pourquoi, et rien n'est ajouté", fausse && await p.contient("Il faut un nom") && (await p.liste("Radios")).length === 1 && await p.js("document.activeElement.id") === "radio-nom");
    const pirate = '<img src=x onerror="window.pirate=1">';
    await p.ecrire("radio-nom", ` ${pirate} `);
    await p.envoyer("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" });
    await p.voir("1 réglage changé");
    g.verifier("Adresse, nom, puis Entrée : ajoutée à la fin, les deux champs sont vides ; un nom avec du HTML reste du texte", (await p.liste("Radios"))[1] === `${pirate} | Pas encore enregistrée`
      && await p.js('document.getElementById("radio").value + document.getElementById("radio-nom").value') === "" && !await p.js("window.pirate || document.querySelectorAll('img').length"), json(await p.liste("Radios")));
    await p.ecrire("radio", france.adresse);
    await p.ecrire("radio-nom", "Encore");
    await ajouter();
    g.verifier("Radio déjà là : refusée", await p.voir("Cette radio est déjà dans la liste.") && (await p.liste("Radios")).length === 2);
    await p.enregistrer("L'adresse d'une radio est collée mais pas ajoutée. Appuie sur « Ajouter », ou efface-la.");
    await p.ecrire("radio", "");
    await p.enregistrer("Le nom d'une radio est écrit, mais elle n'est pas ajoutée. Appuie sur « Ajouter », ou efface-le.");
    await p.ecrire("radio-nom", "");
    g.verifier("Une adresse ou un nom tapés mais pas ajoutés : « Enregistrer » le dit, et n'écrit rien", faux.ecritures.length === 2);
    await p.clic(`Monter « ${pirate} »`);
    await p.clic(`Renommer ou retirer « ${pirate} »`);
    await p.ecrire("champ-nom", "");
    await p.enregistrer("Il faut un nom : un direct ne donne pas le sien.");
    const refus = faux.ecritures.length === 2;
    await p.image("radios-nom-vide", "Radios");
    await p.ecrire("champ-nom", "Radio essai");
    await p.enregistrer();
    g.verifier("Déplacée et renommée ; un nom vide n'est jamais enregistré", refus && json(faux.reglages.radios) === json([RADIO, france_]), json(faux.reglages.radios));

    // Retirée, puis remise
    await p.clic(`Renommer ou retirer « ${france.nom} »`);
    await p.clic("Retirer...");
    const question = await p.voir("Si elle joue, elle continue jusqu'à son arrêt.") && await p.contient("permet de la remettre pendant 30 jours") && !await p.contient("épisode");
    await p.clic("Retirer");
    await p.voir("1 réglage changé");
    const revient = await proposee();
    await p.enregistrer();
    await jusqua(() => p.contient(`${france.nom} Radio, retirée le`));
    g.verifier("Retirée après une question : elle est proposée de nouveau, et « Retirés récemment » la montre avec sa date", question && revient && json(faux.reglages.radios) === json([RADIO]) && await p.contient(`${france.nom} Radio, retirée le`));
    await p.clic(`Remettre « ${france.nom} »`);
    await p.voir("1 réglage changé");
    await p.enregistrer();
    g.verifier("« Remettre » : de retour avec son nom", json(faux.reglages.radios) === json([RADIO, france_]) && !await proposee());
    for (const nom of ["Radio essai", france.nom]) {
      await p.clic(`Renommer ou retirer « ${nom} »`);
      await p.clic("Retirer...");
      await p.clic("Retirer");
      await jusqua(async () => !(await p.liste("Radios") ?? []).some(x => x.startsWith(nom)));
    }
    await p.enregistrer();
    g.verifier("La dernière radio peut être retirée : la liste est vide dans le fichier", json(faux.reglages) === json({ ...avant, volume_max: 80, radios: [] }), json(faux.reglages));

    // Dix au plus, et une autre adresse de la même radio
    const dix = Array.from({ length: 10 }, (_, i) => ({ adresse: `https://exemple.test/${i}.mp3`, nom: `Radio ${i}` }));
    const plein = await new FauxGitHub({ ...DEPARTS, radios: dix }, { contenu: CONTENU }).demarrer(), q = await Page.ouvrir(plein);
    await q.clic(`Ajouter « ${france.nom} »`);
    const pleine = await q.voir("La liste est pleine : 10 au plus.") && (await q.liste("Radios")).length === 10;
    const encore = [];
    for (const adresse of france.autres) {
      plein.regler({ ...DEPARTS, radios: [{ adresse, nom: adresse.slice(-9) }] });
      await q.relire();
      await jusqua(async () => (await q.liste("Radios"))[0]?.startsWith(adresse.slice(-9)));
      if (await q.js(`Boolean(A.bouton("Ajouter « ${france.nom} »"))`)) encore.push(adresse);
    }
    g.verifier("Dix radios au plus. Ajoutée avec une autre de ses adresses, « Mon petit France Inter » n'est plus proposée", pleine && !encore.length, encore.join());

    // Une adresse avec un code personnel : l'état ne le donne pas
    const code = { adresse: "https://exemple.test/prive.mp3?code=SECRET", nom: "Privée" };
    plein.regler({ ...DEPARTS, radios: [code] });
    plein.deposer({ contenu: CONTENU, appliques: { ...DEPARTS, radios: [{ ...code, adresse: "https://exemple.test/prive.mp3?…" }] } });
    await q.relire();
    const recue = await jusqua(async () => await q.pastille("Radios") === "reçu");
    const local = await new FauxGitHub({ playlists: [P1] }).demarrer();
    local.deposer({ appliques: { playlists: [P1], podcasts: [], radios: [{ ...code, adresse: "https://exemple.test/prive.mp3?…" }] } });
    const t = await Page.ouvrir(local), montree = json(await t.liste("Radios")) === json(["Privée | En direct"]);
    await t.clic(`Ajouter « ${france.nom} »`);
    await t.enregistrer("Retire cette radio, puis ajoute-la avec son adresse entière.");
    g.verifier("Adresse avec un code personnel : reçue ; connue seulement par le lecteur, elle n'est jamais recopiée sans son code", recue && montree && !local.ecritures.length);

    // Deux parents, chacun une radio
    const deux = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer(), [a, b] = await Promise.all([Page.ouvrir(deux), Page.ouvrir(deux)]);
    await a.clic(`Ajouter « ${france.nom} »`);
    await a.enregistrer();
    await b.ecrire("radio", RADIO.adresse);
    await b.ecrire("radio-nom", RADIO.nom);
    await b.js('document.querySelector("[data-f=ajouter-radio]").click()');
    await b.enregistrer("Garder les deux");
    const phrases = await b.contient("Sur l'autre appareil : « Mon petit France Inter » ajoutée.") && await b.contient("Ici : « Radio essai » ajoutée.");
    await b.clic("Enregistrer");
    await b.voir("Enregistré.");
    g.verifier("Deux parents ajoutent chacun une radio : les deux sont gardées", phrases && deux.reglages.radios.length === 2 && json({ ...deux.reglages, radios: 0 }) === json({ ...DEPARTS, radios: 0 }), json(deux.reglages));

    // Un travail gardé par le site d'avant, qui ne connaissait pas les radios
    const base = { playlists: [P1, P2].map(adresse => ({ adresse, nom: "", brut: adresse })), podcasts: [{ adresse: F1, nom: "", brut: F1 }], volume_max: 80, volume: 30, episodes_par_podcast: 20, veille_sans_musique: 30, veille_avec_musique: 120 };
    const vieux = await new FauxGitHub({ ...DEPARTS, radios: [RADIO] }, { contenu: CONTENU }).demarrer();
    const v = await Page.ouvrir(vieux, { memoire: { "lecteur-musique.brouillon": json({ depot: DEPOT, sha: sha(vieux.branches.main["reglages.json"]), base, valeurs: { ...base, volume: 15 }, saisies: {} }) } });
    const repris = await v.voir("Tes changements pas encore enregistrés sont toujours là") && (await v.liste("Radios")).length === 1;
    await v.enregistrer();
    g.verifier("Travail gardé par l'ancien site : repris, et les radios du fichier restent", repris && json(vieux.reglages) === json({ ...DEPARTS, volume: 15, radios: [RADIO] }), json(vieux.reglages));
    return [p, q, t, a, b, v];
  },

  /** L'état vient du vrai lecteur, qui lit le fichier écrit par le site : le code de ce dépôt, puis l'ancien code du Pi. */
  async lecteurs(g) {
    const [france] = globalThis.RADIOS_PROPOSEES;
    const ancien = mkdtempSync(join(tmpdir(), "essai-site-ancien-")), etats = (dossier, texte, ...options) => new Promise((oui, non) => {
      const x = execFile(PYTHON, [join(RACINE, "outils", "etat_du_lecteur.py"), dossier, ...options], (e, sortie, erreurs) => e ? non(new Error(erreurs.slice(-600))) : oui(JSON.parse(sortie)));
      x.stdin.end(texte);
    });
    const poser = async (faux, p, etat, date = new Date()) => {
      faux.noter("etat", "etat-lecteur.json", json({ ...etat, date: date.toISOString() }));
      await p.relire();
    };
    try {
      const tar = join(ancien, "code.tar");
      execFileSync("git", ["archive", "-o", tar, ANCIEN, "lecteur", "outils"], { cwd: RACINE });
      execFileSync("tar", ["-xf", tar, "-C", ancien]);
      const faux = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer(), p = await Page.ouvrir(faux, { largeur: 360 });
      await p.clic(`Ajouter « ${france.nom} »`);
      await p.clic("Réglages");
      await p.ecrire("champ-volume_max", "60");
      await p.enregistrer();
      const texte = faux.branches.main["reglages.json"], [neufs, [vieux]] = await Promise.all([etats(RACINE, texte, "--radio"), etats(ancien, texte)]);

      // Le lecteur de ce dépôt
      const [lu, ecoute, arret] = neufs;
      await poser(faux, p, lu);
      await p.clic("Contenu");
      g.verifier("Le vrai lecteur a lu le fichier du site : tout est reçu", await jusqua(async () => await p.pastille("Radios") === "reçu") && await p.contient("Le lecteur a reçu tous les réglages.") && !await p.contient("mis à jour"));
      await p.image("radios", "Radios");
      await poser(faux, p, ecoute);
      await p.clic("Maintenant");
      await p.voir("En direct");
      const vue = (await p.js('document.querySelector("section.carte").innerText')).replace(/\s+/g, " ").trim();
      g.verifier("La radio joue : son nom, « En direct » et le volume, sans durée", /^Maintenant En lecture Mon petit France Inter En direct Volume : \d+ % Dernières nouvelles : aujourd'hui à \d\d:\d\d\. Jusqu'à 5 minutes de retard\.$/.test(vue), vue);
      await p.image("radio-maintenant");
      await p.clic("Écoute");
      g.verifier("Aucun avis, signal ni suggestion pour la radio", !await p.contient(france.nom) && await p.contient("Pas encore de cœur.") && await p.contient("Pas encore de signal.") && await p.contient("Rien à retirer pour le moment."));
      await p.clic("Maintenant");
      await poser(faux, p, arret);
      g.verifier("La radio est arrêtée : « En pause », toujours avec son nom", await jusqua(async () => await p.pastille("Maintenant") === "En pause") && await p.contient("Mon petit France Inter En direct"));

      // L'ancien lecteur
      const attendu = { ...DEPARTS, volume_max: 60 }, garde = Object.fromEntries(Object.keys(attendu).map(cle => [cle, vieux.reglages.appliques[cle]]));
      g.verifier(`L'ancien lecteur (${ANCIEN}) refuse seulement les radios, et applique tous les autres réglages`, json(vieux.reglages.refuses.map(x => x.reglage)) === json(["radios"]) && json(garde) === json(attendu), json(vieux.reglages));
      await poser(faux, p, vieux);
      await p.clic("Contenu");
      await jusqua(async () => await p.pastille("Radios") === "à mettre à jour");
      const page = await p.js('document.getElementById("page").innerText');
      g.verifier("Le site le dit simplement : le lecteur doit être mis à jour, le reste marche. Ni « refusé », ni « erreur », ni rouge", await p.pastille("Radios") === "à mettre à jour" && await p.pastille("Le lecteur") === "à mettre à jour" && await p.pastille("Playlists") === "reçu"
        && await p.contient("Le lecteur a reçu tous les autres réglages. Les radios arriveront quand le lecteur sera mis à jour.") && await p.contient("Le lecteur doit être mis à jour pour jouer une radio.")
        && !/refus|erreur|n'existe pas/i.test(page) && !await p.js('document.querySelector(".refuse, .erreur, .grave, nav .alerte")'), page.slice(0, 500));
      await p.image("radios-ancien-lecteur", "Radios");
      await p.image("lecteur-ancien-lecteur", "Le lecteur");
      const sans = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer(), q = await Page.ouvrir(sans);
      await poser(sans, q, { ...vieux, reglages: { ...vieux.reglages, refuses: [], version: sha(sans.branches.main["reglages.json"]) } });
      g.verifier("Ancien lecteur, aucune radio : seule la section des radios parle de la mise à jour", await q.voir("Le lecteur doit être mis à jour pour jouer une radio.") && await q.pastille("Radios") === null && !await q.contient("Les radios arriveront"));
      return [p, q];
    } finally {
      rmSync(ancien, { recursive: true, force: true });      // notre dossier temporaire
    }
  },

  async reglages(g) {
    const faux = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer();
    const p = await Page.ouvrir(faux);
    await p.clic("Réglages");
    await p.image("reglages-clair");
    const valeurs = () => p.js("Object.fromEntries([...document.querySelectorAll('.nombre input')].map(x => [x.id.slice(6), x.value]))");
    g.verifier("Cinq réglages, avec les valeurs du fichier ou celles du lecteur", json(await valeurs()) === json({ volume_max: "80", volume: "30", episodes_par_podcast: "20", veille_sans_musique: "30", veille_avec_musique: "120" }), json(await valeurs()));
    g.verifier("« Volume de départ » : la page dit quand il ne sert plus", await p.contient("Il ne sert plus dès qu'elle a réglé le volume elle-même"));
    for (const [texte, attendu] of [["", "0 à 100"], ["abc", "0 à 100"], ["101", "0 à 100"], ["-5", "0 à 100"], ["30,5", "0 à 100"]]) {
      await p.ecrire("champ-volume_max", texte);
      await p.enregistrer("Un nombre de " + attendu);
    }
    await p.recharger();
    await p.clic("Réglages");
    g.verifier("Nombres faux : refusés avec les limites, jamais écrits, et le texte tapé reste après un rechargement", !faux.ecritures.length && (await valeurs()).volume_max === "30,5", json(await valeurs()));
    await p.ecrire("champ-volume_max", "25");
    await p.js('document.querySelector("[data-f=plus-episodes_par_podcast]").click()');
    await p.voir("Plus haut que le maximum : le lecteur s'arrêtera à 25");
    for (let i = 0; i < 6; i++) await p.js('document.querySelector("[data-f=moins-veille_sans_musique]").click()');
    g.verifier("Boutons plus et moins : ils s'arrêtent aux limites", json(await valeurs()) === json({ volume_max: "25", volume: "30", episodes_par_podcast: "21", veille_sans_musique: "5", veille_avec_musique: "120" })
      && await p.js('document.querySelector("[data-f=moins-veille_sans_musique]").disabled'), json(await valeurs()));
    await p.enregistrer();
    g.verifier("Enregistré : seulement les trois réglages changés", json(faux.reglages) === json({ ...DEPARTS, volume_max: 25, episodes_par_podcast: 21, veille_sans_musique: 5 }), json(faux.reglages));
    return [p];
  },

  async suivi(g) {
    const faux = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer();
    const p = await Page.ouvrir(faux);
    await p.image("contenu");
    await p.clic("Réglages");
    await p.ecrire("champ-volume_max", "60");
    await p.enregistrer();
    g.verifier("Après « Enregistrer » : en attente, avec l'explication", await p.pastille("Volume maximum") === "en attente" && await p.pastille("Volume de départ") === "reçu" && await p.contient("En attente : Volume maximum.") && await p.contient("Il répond en 1 à 2 minutes"));
    await p.image("reglages-attente");
    await p.js('globalThis.temoin = document.querySelector("section")');
    const n = demandes.length;
    await p.relire();
    await jusqua(() => demandes.slice(n).filter(d => d.entetes.host === new URL(faux.api).host).length >= 3);
    await attendre(100);
    const memePage = await p.js("temoin.isConnected");
    faux.deposer({ contenu: CONTENU, veille: true });
    await p.js('globalThis.champ = document.getElementById("champ-volume"), champ.focus(), document.dispatchEvent(new Event("visibilitychange"))');
    await p.voir("Il est en veille");
    const attend = await p.js("champ.isConnected && document.activeElement === champ");
    await p.js("champ.blur()");
    const ensuite = await jusqua(() => p.js("!champ.isConnected"));
    g.verifier("Relecture : rien ne bouge sans nouveauté ; pendant que le parent écrit, seul le suivi change, le reste après", memePage && attend && ensuite);
    faux.deposer({ contenu: CONTENU, veille: true, appliques: { ...DEPARTS }, version: "0".repeat(40), refuses: [{ reglage: "volume_max", raison: "ancienne raison" }] });
    await p.relire();
    await jusqua(async () => await p.pastille("Volume maximum") === "en attente");
    g.verifier("En veille : la page le dit. Un refus d'un ancien fichier ne compte pas", await p.contient("Il est en veille") && await p.pastille("Volume maximum") === "en attente" && !await p.contient("ancienne raison"));
    faux.deposer({ contenu: CONTENU, appareil: "lecteur" });
    await p.relire();
    await jusqua(async () => await p.pastille("Volume maximum") === "reçu");
    g.verifier("Reçu par le lecteur : c'est son état qui compte, plus celui du simulateur", await p.pastille("Volume maximum") === "reçu" && !await p.contient("Simulateur") && await p.contient("Le lecteur a reçu tous les réglages"));
    faux.regler({ ...DEPARTS, playlists: [P1, { adresse: P2, nom: 3 }], volume_max: 60, veille_sans_musique: 2 });
    faux.deposer({ contenu: CONTENU, appareil: "lecteur", appliques: { ...DEPARTS, volume_max: 60, veille_sans_musique: 30 }, refuses: R.controler(faux.reglages).refuses, date: "2026-12-20T08:05:00+01:00" });
    await p.relire();
    await p.voir("Refusé : Veille sans musique");
    const refus = await p.contient("attendu : de 5 à 720 minutes") && await p.pastille("Veille sans musique") === "refusé";
    await p.image("reglages-refus");
    await p.clic("Contenu");
    g.verifier("Refusé : la page donne la raison ; un nom faux est signalé sans bloquer la liste", refus && await p.contient("Le lecteur dit : playlist n° 2 : nom illisible") && await p.pastille("Playlists") === "reçu", await p.pastille("Playlists"));
    g.verifier("La date des dernières nouvelles est écrite jour, mois, année", await p.contient("Dernières nouvelles : le 20/12/2026 à 08:05"));
    faux.branches.etat = { "etat-lecteur.json": '{"date": 3, "reglages": [1], "contenu": {"playlists": "x", "podcasts": [null, 3]}}' };
    await p.relire();
    await p.voir("date inconnue");
    faux.branches.etat = { "etat-lecteur.json": "pas du JSON" };
    await p.relire();
    g.verifier("État mal formé ou illisible : la page marche quand même", await p.voir("Le lecteur n'a encore rien envoyé") && (await p.liste("Playlists")).length === 2);
    faux.action = () => "couper";
    await p.relire();
    g.verifier("Plus d'Internet : la page reste, et dit de quand elle date", await p.voir("GitHub ne répond pas") && await p.contient("Dernière lecture : aujourd'hui à"));
    faux.action = () => [403, { "Retry-After": "60" }];
    await p.relire();
    g.verifier("GitHub demande d'attendre : dit simplement", await p.voir("GitHub demande d'attendre"));
    p.erreurs = p.erreurs.filter(e => !/network Failed to load resource|CORS/.test(e));
    return [p];
  },

  /** Le temps passe 50 fois plus vite dans la page : 15 s = 300 ms, 60 s = 1200 ms, 3 min = 3600 ms. */
  async relecture(g) {
    const essai = async f => {
      const faux = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer(), p = await Page.ouvrir(faux, { vitesse: 50 });
      await p.clic("Réglages");
      await f(faux, p, {
        lectures: (de, a = Infinity) => demandes.filter(d => d.api === faux.api && d.methode === "GET" && d.chemin.endsWith("/contents/reglages.json?ref=main") && d.quand >= de && d.quand < a).map(d => d.quand),
        enregistrer: async volume => {
          await p.ecrire("champ-volume_max", volume);
          await p.enregistrer();
          return Date.now();
        },
      });
      return p;
    };
    const ecarts = l => l.slice(1).map((x, i) => x - l[i]);
    const lent = l => l.length >= 2 && Math.min(...ecarts(l)) > 1000 && Math.max(...ecarts(l)) < 1900;
    return Promise.all([essai(async (faux, p, { lectures, enregistrer }) => {
      faux.regler({ ...DEPARTS, volume: 10 });                    // changé ailleurs : en attente, mais pas d'enregistrement ici
      await p.voir("En attente : Volume de départ");
      const t0 = Date.now();
      await attendre(3000);
      const calme = lectures(t0);
      const t1 = await enregistrer("60");
      await attendre(7600);
      const presse = lectures(t1, t1 + 3500), apres = lectures(t1 + 3900);
      g.verifier("Après « Enregistrer », en attente : relu toutes les 15 s pendant 3 min, puis toutes les 60 s ; sans enregistrement, toutes les 60 s",
        lent(calme) && presse.length >= 9 && presse.length <= 13 && Math.max(...ecarts(presse)) < 600 && lent(apres), json([ecarts(calme), ecarts(presse), ecarts(apres)]));
    }), essai(async (faux, p, { lectures, enregistrer }) => {
      const t2 = await enregistrer("55");
      await attendre(700);
      faux.deposer({ contenu: CONTENU });
      const vu = await jusqua(async () => await p.pastille("Volume maximum") === "reçu"), t3 = Date.now();
      await attendre(3000);
      g.verifier("Dès que le lecteur répond : « reçu » à la relecture suivante, puis de nouveau toutes les 60 s", vu && t3 - t2 < 1500 && lent(lectures(t3)), json([t3 - t2, ecarts(lectures(t3))]));
    }), essai(async (faux, p, { lectures, enregistrer }) => {
      await enregistrer("50");
      faux.action = () => [403, { "Retry-After": "60" }];
      await p.voir("GitHub demande d'attendre");
      const t4 = Date.now();
      await attendre(3000);
      g.verifier("GitHub demande d'attendre : la page ne relit plus vite", lent(lectures(t4)), json(ecarts(lectures(t4))));
      faux.action = () => null;
      await jusqua(async () => !await p.contient("GitHub demande d'attendre"));
      p.erreurs = p.erreurs.filter(e => !/network Failed to load resource/.test(e));
    }), essai(async (faux, p, { lectures }) => {
      // Spotify pas connecté : dit seulement quand le lecteur en est sûr
      const phrase = "Spotify n'est pas connecté sur le lecteur : seuls les podcasts, les radios et les autres fichiers du lecteur marchent", vus = [];
      for (const spotify of [{ soloist: false, connecte: false }, { soloist: false, connecte: null }, { soloist: true, connecte: false }, { soloist: true, connecte: true }, undefined, "x"]) {
        faux.deposer({ contenu: CONTENU, spotify, volume: vus.length });
        const n = lectures(0).length;
        await p.relire();
        await jusqua(() => lectures(0).length > n + 1);
        vus.push(await p.contient(phrase));
        if (vus.length === 1) await p.image("spotify-absent");
      }
      g.verifier("Spotify pas connecté : une ligne simple. Rien quand le lecteur ne le sait pas encore, ou ne le dit pas", json(vus) === json([true, false, true, false, false, false]), json(vus));
    })]);
  },

  async conflit(g) {
    const faux = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer();
    const [a, b] = await Promise.all([Page.ouvrir(faux), Page.ouvrir(faux)]);
    // Deux changements différents
    await a.clic("Réglages");
    await a.ecrire("champ-volume_max", "50");
    await b.clic("Réglages");
    await b.ecrire("champ-veille_avec_musique", "90");
    await a.enregistrer();
    await b.relire();
    const prevenu = await b.voir("Les réglages ont changé sur un autre appareil : Volume maximum : 80 devient 50. Ton travail est gardé");
    await b.enregistrer("Fait sur l'autre appareil, et gardé : Volume maximum : 80 devient 50");
    await b.image("deux-parents");
    await b.clic("Revenir sans enregistrer");
    await b.voir("Rien n'est enregistré");
    const garde = faux.ecritures.length === 1 && await b.js('document.getElementById("champ-veille_avec_musique").value') === "90";
    await b.enregistrer("Les réglages ont changé sur un autre appareil");
    await b.clic("Enregistrer");
    await b.voir("Enregistré.");
    g.verifier("Deux parents, deux réglages différents : prévenu, puis le travail des deux est gardé", prevenu && garde && faux.reglages.volume_max === 50 && faux.reglages.veille_avec_musique === 90, json(faux.reglages));
    // La même liste, sans contradiction, sans avoir vu l'autre changement
    await a.relire();
    await a.clic("Contenu");
    await b.clic("Contenu");
    await jusqua(async () => await a.pastille("Playlists") === "reçu");
    await a.ecrire("lien", P3);
    await a.clic("Ajouter");
    await b.ecrire("lien", P4);
    await b.clic("Ajouter");
    await a.enregistrer();
    await b.enregistrer("Garder les deux");
    await b.image("deux-parents-liste");
    await b.clic("Enregistrer");
    await b.voir("Enregistré.");
    g.verifier("Deux ajouts dans la même liste : « Garder les deux » est proposé, et les deux y sont", json(faux.reglages.playlists) === json([P1, P2, P3, P4]) || json(faux.reglages.playlists) === json([P1, P2, P4, P3]), json(faux.reglages.playlists));
    // Une contradiction
    await a.relire();
    await jusqua(async () => (await a.liste("Playlists")).length === 4);
    for (const [q, nom] of [[a, "Nom de A"], [b, "Nom de B"]]) {
      await q.clic("Renommer ou retirer « Calme »");
      await q.ecrire("champ-nom", nom);
    }
    await a.enregistrer();
    await b.enregistrer("Garder seulement ce que j'ai fait ici");
    const gris = await b.js('A.bouton("Enregistrer").disabled') && !await b.contient("Garder les deux");
    await b.js('document.querySelector("dialog input[type=radio]").click()');
    await b.clic("Enregistrer");
    await b.voir("Enregistré.");
    g.verifier("Même playlist, deux noms : il faut choisir avant d'enregistrer", gris && json(faux.reglages.playlists).includes("Nom de B") && !json(faux.reglages).includes("Nom de A"));
    // Le fichier change juste entre la lecture et l'écriture
    await b.clic("Réglages");
    await b.ecrire("champ-volume", "20");
    let une = true;
    faux.action = methode => {
      if (methode === "PUT" && une) {
        une = false;
        faux.regler({ ...faux.reglages, volume: 40, nouveau: "mot" });
      }
      return null;
    };
    await b.enregistrer("Sur l'autre appareil : Volume de départ : 30 devient 40");
    await b.js('document.querySelectorAll("dialog input[type=radio]")[1].click()');
    await b.clic("Enregistrer");
    await b.voir("Enregistré.");
    g.verifier("Changé juste avant l'écriture : vu aussi, et « l'autre » peut être gardé", faux.reglages.volume === 40 && faux.reglages.nouveau === "mot");
    // Seul un mot que le site ne montre pas a changé
    await b.ecrire("champ-volume", "10");
    faux.regler({ ...faux.reglages, attente_podcasts: 60 });
    await b.enregistrer();
    g.verifier("Autre changement que le site ne montre pas : gardé, sans question", faux.reglages.volume === 10 && faux.reglages.attente_podcasts === 60 && faux.reglages.nouveau === "mot");
    for (const q of [a, b]) q.erreurs = q.erreurs.filter(e => !/status of 409/.test(e));
    return [a, b];
  },

  async coupure(g) {
    const faux = await new FauxGitHub(DEPARTS, { contenu: CONTENU }).demarrer();
    const p = await Page.ouvrir(faux);
    await p.clic("Réglages");
    await p.ecrire("champ-volume", "15");
    faux.action = methode => methode === "PUT" ? "perdre la réponse" : null;
    await p.enregistrer();
    g.verifier("Écrit, mais la réponse se perd : la page relit et le voit", faux.ecritures.length === 1 && faux.reglages.volume === 15);
    await p.ecrire("champ-volume", "25");
    faux.action = methode => methode === "PUT" ? "couper" : null;
    await p.enregistrer("ce n'est pas enregistré. Recommence. Tes changements sont gardés");
    const pas = faux.reglages.volume === 15;
    let passe = 0;
    faux.action = methode => methode === "PUT" ? "perdre la réponse" : ++passe > 2 ? "couper" : null;
    await p.enregistrer("rien ne sera enregistré deux fois");
    const ecrit = faux.reglages.volume === 25;
    faux.action = () => null;
    await p.recharger();
    await p.voir("Le lecteur");
    await p.clic("Réglages");
    const repris = await p.js('document.getElementById("champ-volume").value') === "25" && !await p.contient("pas encore enregistré");
    g.verifier("Coupure avant l'écriture : rien d'écrit, le travail reste ; coupure sans savoir : la page s'y retrouve ensuite", pas && ecrit && repris && faux.ecritures.length === 2);
    // Chrome renvoie tout seul une écriture coupée : la deuxième est refusée, le fichier est déjà bon.
    faux.garder = true;
    await p.recharger();
    await p.voir("Le lecteur");
    await p.clic("Réglages");
    const n = demandes.length;
    faux.action = methode => methode === "PUT" ? "perdre la réponse" : null;
    await p.ecrire("champ-volume", "45");
    await p.enregistrer();
    g.verifier("Écriture envoyée deux fois par le navigateur : une seule compte", faux.reglages.volume === 45 && faux.ecritures.length === 3, `${demandes.slice(n).filter(d => d.methode === "PUT" && d.entetes.host === new URL(faux.api).host).length} envois`);
    faux.garder = false;
    faux.action = methode => methode === "PUT" ? [403, {}] : null;
    await p.ecrire("champ-volume", "35");
    await p.enregistrer("pas assez de droits");
    faux.prive = false;
    faux.action = () => null;
    await p.enregistrer("Ce dépôt est public");
    g.verifier("Clé en lecture seule, ou dépôt devenu public : rien d'écrit", faux.ecritures.length === 3 && await p.js('document.getElementById("champ-volume").value') === "35");
    faux.prive = true;
    await p.recharger();
    faux.action = () => "couper";
    await p.recharger(null);
    await p.voir("GitHub ne répond pas");
    faux.action = () => null;
    await p.clic("Recommencer");
    g.verifier("Pas d'Internet à l'ouverture : « Recommencer » suffit, la clé et le travail sont là", await p.voir("Tes changements pas encore enregistrés sont toujours là"));
    p.erreurs = p.erreurs.filter(e => !/network Failed to load resource|CORS/.test(e));
    return [p];
  },

  async absent(g) {
    const faux = await new FauxGitHub(undefined).demarrer();
    faux.deposer({ appliques: { playlists: [{ adresse: P1, nom: "Chansons" }, P2], podcasts: [F1], volume: 30, volume_max: 90, episodes_par_podcast: 3, veille_sans_musique: 30, veille_avec_musique: 120, attente_podcasts: 30 }, version: null, contenu: CONTENU });
    const p = await Page.ouvrir(faux);
    await p.clic("Réglages");
    const venu = await p.js('document.getElementById("champ-volume_max").value') === "90";
    await p.ecrire("champ-volume_max", "60");
    await p.enregistrer();
    g.verifier("Fichier absent : la page montre les réglages du lecteur, et crée le fichier avec le seul changement", venu && json(faux.reglages) === json({ volume_max: 60 }), json(faux.reglages));
    const vide = await new FauxGitHub(undefined).demarrer();
    const q = await Page.ouvrir(vide);
    const prevenu = await q.contient("Le lecteur n'a encore rien envoyé") && await q.contient("Ta liste remplacera la sienne");
    await q.ecrire("lien", P1);
    await q.clic("Ajouter");
    await q.enregistrer();
    g.verifier("Ni fichier ni état : la page prévient, et le premier enregistrement marche", prevenu && json(vide.reglages) === json({ playlists: [P1] }));
    const abimes = ['{"volume": 30,}', "[]", "", "NaN", '{"volume": NaN}'];
    let bons = 0;
    for (const texte of abimes) {
      const casse = await new FauxGitHub(texte).demarrer();
      casse.deposer({ appliques: { playlists: [P1], podcasts: [], volume: 30, volume_max: 80 }, contenu: CONTENU });
      const r = await Page.ouvrir(casse);
      await r.voir("Le fichier des réglages contient une faute");
      await r.clic("Réglages");
      await r.ecrire("champ-volume", "20");
      await r.enregistrer("Remplacer le fichier abîmé ?");
      await r.clic("Annuler");
      await r.voir("Rien n'est enregistré");
      const non = casse.branches.main["reglages.json"] === texte;
      await r.clic("Enregistrer");
      await r.clic("Remplacer");
      await r.voir("Enregistré.");
      if (non && json(casse.reglages) === json({ volume: 20 }) && !r.erreurs.length) bons++;
      casse.arreter();
    }
    g.verifier(`Fichier abîmé (${abimes.length} cas) : expliqué, remplacé seulement après confirmation`, bons === abimes.length, `${bons} bons`);
    for (const x of [p, q]) x.erreurs = x.erreurs.filter(e => !/status of 404/.test(e));
    return [p, q];
  },

  async apparence(g) {
    const longues = Array.from({ length: 12 }, (_, i) => "spotify:playlist:" + String(i).padStart(22, "0"));
    const directs = Array.from({ length: 9 }, (_, i) => ({ adresse: `https://exemple.test/${"x".repeat(80)}${i}.mp3`, nom: i ? "Une radio au nom assez long pour deux lignes" : "M".repeat(60) }));
    const faux = await new FauxGitHub({ ...DEPARTS, playlists: longues, radios: directs, volume_max: 300 }, { contenu: { playlists: longues.map((adresse, i) => ({ adresse, nom: i % 2 ? "M".repeat(60) : "Une playlist au nom assez long pour deux lignes", titres: 100 + i, erreur: i === 3 ? "Spotify refuse cette playlist : privée, supprimée, ou pas à ce compte" : null })) }, refuses: [{ reglage: "volume_max", raison: "attendu : de 0 à 100" }], recu: false, appliques: { playlists: longues },
      lecture: { nom: "M".repeat(120), playlist: "Une playlist au nom assez long pour deux lignes", etat: "pause" }, volume: 100, spotify: { connecte: false }, versions: { soloist: "soloist 2.1.1.7 build 1 (20250101)", lecteur: "x".repeat(40) },
      derniere_erreur: { texte: "playlist n° 2 non chargée", depuis: "2026-12-20T08:05" }, suggestions: [{ titre: "spotify:track:" + "A".repeat(22), nom: "M".repeat(100), playlist: "N".repeat(60), raison: "passé 3 fois", jours: ["2026-12-20", "2026-12-21", "2026-12-22"] }],
      avis: Array.from({ length: 9 }, (_, i) => ({ avis: i % 2 ? "aime" : "naime_pas", nom: "Un titre assez long pour passer sur deux lignes " + i, moment: "2026-12-20T08:05:00" })), signaux: [{ signal: "passe", nom: "Un titre", moment: "2026-12-20T08:05:00" }] }).demarrer();
    const mesure = `(() => {
      const lum = c => { const [r, v, b] = c.match(/[\\d.]+/g).map(Number).map(x => (x /= 255) <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * v + .0722 * b; };
      const fond = e => { for (; e; e = e.parentElement) { const f = getComputedStyle(e).backgroundColor; if (!/, 0\\)|transparent/.test(f)) return f; } return "rgb(255, 255, 255)"; };
      const faibles = [], petits = [];
      for (const e of document.querySelectorAll("body *")) {
        if (!e.getClientRects().length || e.closest(".invisible") || e.disabled) continue;
        if ([...e.childNodes].some(n => n.nodeType === 3 && n.data.trim())) {
          const a = lum(getComputedStyle(e).color), b = lum(fond(e)), c = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
          if (c < 4.5) faibles.push(e.textContent.slice(0, 30) + " " + c.toFixed(1));
        }
        const r = e.getBoundingClientRect();
        if (e.matches("button, a.bouton, input[type=text], input[type=password]") && (r.height < 43.5 || r.width < 43.5)) petits.push(e.textContent || e.id);
      }
      const sansNom = [...document.querySelectorAll("input")].filter(i => !i.labels.length).length;
      const hauts = new Set([...document.querySelectorAll("nav button")].filter(b => b.getClientRects().length).map(b => Math.round(b.getBoundingClientRect().top)));
      return { deborde: document.documentElement.scrollWidth - innerWidth, faibles, petits, sansNom, lignes: hauts.size };
    })()`;
    const pages = [];
    await Promise.all([[320, false], [360, false], [360, true], [390, true], [768, false], [1280, true]].map(async ([largeur, sombre]) => {
      const p = await Page.ouvrir(faux, { largeur, sombre });
      pages.push(p);
      const vues = [];
      await p.clic(`Renommer ou retirer « Une playlist au nom assez long pour deux lignes »`);
      vues.push(await p.js(mesure));
      if (largeur === 320) await p.image("etroit-320");
      await p.clic("Retirer...");
      vues.push(await p.js(mesure));
      await p.clic("Annuler");
      await p.ecrire("radio", "bonjour");
      await p.js('document.querySelector("[data-f=ajouter-radio]").click()');
      await p.voir("Ce n'est pas l'adresse d'un direct.");
      await p.clic(`Renommer ou retirer « ${directs[0].nom} »`);
      vues.push(await p.js(mesure));
      if (largeur === 320 || largeur === 1280) await p.image(`radios-longues-${largeur}`, "Radios");
      await p.ecrire("radio", "");
      await p.clic("Réglages");
      await p.ecrire("champ-volume", "x");
      await p.enregistrer("Un nombre de 0 à 100");
      vues.push(await p.js(mesure));
      if (sombre) await p.image(`reglages-sombre-${largeur}`);
      for (const onglet of ["Maintenant", "Écoute", "Santé, à regarder"]) {
        await p.clic(onglet);
        vues.push(await p.js(mesure));
        if (largeur <= 360) await p.image(`${onglet.slice(0, 5)}-${largeur}-${sombre ? "sombre" : "clair"}`);
      }
      const mal = vues.filter(v => v.lignes > (largeur < 360 ? 2 : 1) || v.deborde > 0 || v.faibles.length || v.petits.length || v.sansNom);
      g.verifier(`Largeur ${largeur}, ${sombre ? "sombre" : "clair"} : ${largeur < 360 ? "" : "cinq onglets sur une ligne, "}rien ne dépasse, textes lisibles (contraste 4,5), boutons d'au moins 44 points, champs nommés`, !mal.length, json(mal).slice(0, 600));
    }));
    const c = await Page.ouvrir(faux, { connecte: false });
    await c.voir("Connexion");
    await c.image("connexion");
    const m = await c.js(mesure);
    g.verifier("Page de connexion : mêmes contrôles", m.deborde <= 0 && !m.faibles.length && !m.petits.length && !m.sansNom, json(m));
    return [...pages, c];
  },
};

// Lancement

const debut = Date.now();
if (IMAGES) mkdirSync(IMAGES, { recursive: true });
const veritable = FauxGitHub.prototype.demarrer, fauxes = [];
FauxGitHub.prototype.demarrer = function () {
  fauxes.push(this);
  return veritable.call(this);
};
if (process.argv.includes("--serveur")) {
  const titre = "spotify:track:" + "1".repeat(22), hier = new Date(Date.now() - JOUR).toISOString();       // tout est inventé
  const montre = { contenu: CONTENU, lecture: { titre: "local:Histoires/ours.mp3", nom: "Le petit ours", playlist: "Histoires", etat: "lecture", source: "local" }, volume: 40,
    spotify: { soloist: true, connecte: true }, place_libre_go: 12.3, versions: { lecteur: "1a2b3c4 2026-12-23", soloist: "soloist 2.1.1.7 build 1 (20261223)" }, derniere_erreur: null,
    suggestions: [{ titre, nom: "Titre inventé", playlist: "Chansons", raison: "je n'aime pas", jours: [] }],
    avis: [{ titre, avis: "naime_pas", nom: "Titre inventé", moment: hier, playlist: "Chansons" }, { titre, avis: "aime", nom: "Autre titre inventé", moment: hier, playlist: "Calme" }],
    signaux: [{ moment: hier, signal: "passe", titre, nom: "Titre inventé", playlist: "Chansons" }] };
  const faux = await new FauxGitHub().demarrer();
  faux.regler({ ...DEPARTS, playlists: [P1, { adresse: P2, nom: "Calme" }, { adresse: P3, nom: "Voyage" }] }, 12);
  faux.regler({ ...DEPARTS, playlists: [P1, { adresse: P2, nom: "Calme" }] }, 3);
  faux.deposer(montre);
  console.log(`Site : ${faux.site}\nDépôt : ${DEPOT}\nFausse clé : ${CLE}\nCtrl+C pour arrêter.`);
  await new Promise(() => setInterval(() => faux.deposer(montre), 60000));      // le faux lecteur reçoit tout chaque minute
}
try {
  await chrome.demarrer();
  const lancer = groupes => Promise.all(groupes.filter(([nom]) => !SEUL || nom === SEUL).map(async ([nom, essai]) => {
    const g = new Groupe(nom);
    resultats.push(g);
    try {
      const pages = await essai(g) || [];
      const erreurs = pages.flatMap(p => p.erreurs);
      if (pages.length) g.verifier("Aucune erreur dans la console, ni élément mal construit dans la page", !erreurs.length, erreurs.join(" ; ").slice(0, 600));
    } catch (e) {
      g.verifier("Le groupe va jusqu'au bout", false, e.stack.split("\n").slice(0, 6).join("\n    "));
    }
  }));
  // « relecture » mesure des durées courtes : seul, après les autres
  const mesure = ([nom]) => nom === "relecture", tous = Object.entries(GROUPES);
  await lancer(tous.filter(x => !mesure(x)));
  await lancer(tous.filter(mesure));
  const fin = new Groupe("ensemble");
  resultats.push(fin);
  const ecritures = demandes.filter(d => d.methode !== "GET");
  fin.verifier(`${ecritures.length} écritures : seulement reglages.json, sur la branche main`,
    ecritures.every(d => d.methode === "PUT" && d.chemin === `/repos/${DEPOT}/contents/reglages.json` && JSON.parse(d.corps).branch === "main"));
  fin.verifier(`${demandes.length} demandes : la clé seulement dans l'en-tête prévu`, demandes.every(d => !/github_pat_/.test(d.chemin + d.corps + json({ ...d.entetes, authorization: "" }))));
  fin.verifier(`${consoles.length} messages de la console : la clé dans aucun`, !consoles.some(x => /github_pat_/.test(x)));
  if (ecrits.length) {
    const code = "import json, sys; from lecteur import reglages\nfor t in json.load(sys.stdin):\n bons, refuses = reglages.lire_octets(t.encode())\n print(json.dumps([r for r in refuses if r['raison'] != \"ce réglage n'existe pas, ou ne se change pas depuis le dépôt\" and 'mot inconnu ignoré' not in r['raison']]))";
    const lignes = execFileSync(PYTHON, ["-c", code], { cwd: RACINE, input: json(ecrits), encoding: "utf8" }).trim().split("\n");
    fin.verifier(`${ecrits.length} fichiers écrits par le site : le lecteur (Python) accepte tout`, lignes.length === ecrits.length && lignes.every(l => l === "[]"), [...new Set(lignes)].join().slice(0, 400));
  }
} finally {
  fauxes.forEach(f => f.arreter?.());
  await chrome.arreter();
}
let bons = 0, total = 0;
for (const g of resultats) {
  console.log("\n-- " + g.nom);
  for (const [quoi, bon, detail] of g.lignes) {
    total++;
    bons += bon;
    console.log(`${bon ? "OK    " : "ECHEC "} ${quoi}${bon || !detail ? "" : "\n    " + detail}`);
  }
}
console.log(`\nRésultat : ${bons} sur ${total} réussis (${Math.round((Date.now() - debut) / 1000)} s)`);
process.exit(bons === total ? 0 : 1);

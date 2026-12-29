"use strict";

// La page : connexion, onglets Contenu et Réglages, enregistrement. Les trois autres onglets sont dans vues.js.
(() => {
  if (window.top !== window.self) return;       // jamais dans la page d'un autre site
  const R = Regles, { Depot, Probleme, adresseDepot, FORME_CLE } = GitHub;
  const { el, bouton, texteCourt, majuscule, pluriel, jourSimple, dateSimple } = Outils;
  const ONGLETS = [["maintenant", "Maintenant"], ["ecoute", "Écoute"], ["contenu", "Contenu"], ["reglages", "Réglages"], ["sante", "Santé"]];
  const ACTUALISER = 60000;                     // relecture quand la page est visible
  const VITE = 15000, PRESSE = 180000;          // après « Enregistrer », tant qu'un réglage est en attente : 3 min au plus
  const FERMER = 10000;                         // « Enregistré » se ferme seul
  const $ = id => document.getElementById(id);

  // Mémoire de cet appareil. D'autres sites ont la même adresse github.io et partagent cette mémoire :
  // seuls les noms qui commencent par ce préfixe sont à nous.
  const PREFIXE = "lecteur-musique.";
  const memoire = {
    lire(nom) {
      try {
        return JSON.parse(localStorage.getItem(PREFIXE + nom));
      } catch {
        return null;
      }
    },
    garder(nom, valeur) {
      try {
        if (valeur === null) localStorage.removeItem(PREFIXE + nom);
        else localStorage.setItem(PREFIXE + nom, JSON.stringify(valeur));
        return true;
      } catch {
        return false;
      }
    },
  };

  const s = {
    depot: null,
    onglet: "maintenant",
    fichier: null,          // { donnees, sha, abime } : reglages.json, dernière lecture
    lecteur: null,          // { etat, simulateur }, ou null
    vues: null,             // les valeurs du fichier, complétées par l'état du lecteur
    base: null, sha: null,  // d'où part le travail en cours
    valeurs: null,          // le travail en cours
    saisies: {},            // textes tapés mais pas encore utilisables
    erreurs: {},            // sous un champ
    ouvert: null,           // l'élément en cours de modification
    message: null,          // { texte, grave }, dans la barre du bas
    souci: null,            // la dernière relecture a échoué
    lu: null,               // date de la dernière lecture réussie
    relu: 0, presse: 0,     // moments : dernière relecture demandée, fin de la relecture rapide
    occupe: false, serie: 0,
    retard: false,          // du nouveau est lu, mais pas encore montré
    retires: null,          // { sha, etape, liste, erreur } : « Retirés récemment », pour cette version du fichier
    noms: new Map(),        // identité -> nom d'origine d'un élément retiré
    deplies: new Set(),     // longues listes montrées en entier
  };

  const annoncer = texte => { $("annonce").textContent = texte; };

  /** Une question. Renvoie true si le parent dit oui. */
  function demander({ titre, contenu, oui, non = "Annuler", danger = false, pret = null }) {
    return new Promise(repondre => {
      const accepter = bouton(oui, () => dialogue.close("oui"), { class: danger ? "danger" : "fort" });
      const dialogue = el("dialog", { "aria-labelledby": "question" }, el("h2", { id: "question" }, titre), contenu,
        el("div", { class: "actions" }, bouton(non, () => dialogue.close(""), { autofocus: true }), accepter));
      dialogue.addEventListener("close", () => {
        dialogue.remove();
        repondre(dialogue.returnValue === "oui");
      });
      if (pret) {
        const verifier = () => { accepter.disabled = !pret(); };
        dialogue.addEventListener("change", verifier);
        verifier();
      }
      document.body.append(dialogue);
      dialogue.showModal();
    });
  }

  // Lecture

  function lireFichier(lu) {
    if (!lu) return { donnees: {}, sha: null, abime: false };
    try {
      const donnees = JSON.parse(lu.texte);
      if (lu.texte !== null && R.estObjet(donnees)) return { donnees, sha: lu.sha, abime: false };
    } catch { /* faute dans le fichier */ }
    return { donnees: {}, sha: lu.sha, abime: true };
  }

  const reglagesLecteur = () => R.estObjet(s.lecteur?.etat.reglages) ? s.lecteur.etat.reglages : {};
  const changes = () => R.changes(s.base, s.valeurs);

  function garderBrouillon() {
    const utile = changes().length || Object.values(s.saisies).some(Boolean);
    memoire.garder("brouillon", utile ? { depot: s.depot.nom, sha: s.sha, base: s.base, valeurs: s.valeurs, saisies: s.saisies } : null);
  }

  function reprendreBrouillon() {
    const b = memoire.lire("brouillon");
    const liste = l => Array.isArray(l) && l.every(x => R.estObjet(x) && typeof x.adresse === "string" && typeof x.nom === "string");
    // Un travail gardé par une ancienne version du site ne connaît pas les radios : il n'est pas perdu.
    if (R.estObjet(b)) for (const v of [b.base, b.valeurs]) if (R.estObjet(v)) v.radios ??= [];
    const entier = v => R.estObjet(v) && R.VUS.every(cle => R.LISTES.includes(cle) ? liste(v[cle]) : v[cle] === null || typeof v[cle] === "number");
    if (!R.estObjet(b) || b.depot !== s.depot.nom || !entier(b.base) || !entier(b.valeurs)) return false;
    s.sha = b.sha;
    s.base = b.base;
    s.valeurs = b.valeurs;
    s.saisies = R.estObjet(b.saisies) ? Object.fromEntries(Object.entries(b.saisies).filter(([, v]) => typeof v === "string")) : {};
    return changes().length > 0;
  }

  /** Range ce qui vient d'être lu, sans toucher au travail en cours. */
  function recevoir(fichier) {
    s.fichier = fichier;
    s.vues = R.valeursDe(fichier.donnees, reglagesLecteur().appliques);
    const neuves = R.copie(s.vues.valeurs);
    if (!s.base || !changes().length) {
      s.base = neuves;
      s.valeurs = R.copie(neuves);
      s.sha = fichier.sha;
      return;
    }
    if (s.sha === fichier.sha) {        // même fichier : seul l'état du lecteur a pu changer
      const miens = changes();
      for (const cle of R.VUS.filter(cle => !miens.includes(cle))) {
        s.base[cle] = neuves[cle];
        s.valeurs[cle] = R.copie(neuves)[cle];
      }
    } else {
      const c = R.comparer(s.base, s.valeurs, neuves);
      if (c.choix.length || c.autres.length) return;            // montré par avis(), réglé à l'enregistrement
      Object.assign(s, { base: neuves, valeurs: R.copie(c.valeurs), sha: fichier.sha });
    }
    garderBrouillon();
  }

  async function charger() {
    s.relu = Date.now();
    const [reglages, lecteur] = await Promise.all([s.depot.lireReglages(), s.depot.lireEtat()]);
    return () => {
      s.lecteur = lecteur;
      recevoir(lireFichier(reglages));
      s.lu = new Date();
      s.souci = null;
    };
  }

  /** Relecture de temps en temps. Redessine seulement s'il y a du nouveau. Pendant que le
   *  parent écrit, seul le suivi du lecteur change ; le reste attend qu'il quitte le champ. */
  async function actualiser() {
    if (!s.depot || s.occupe || document.hidden || document.querySelector("dialog")) return;
    const serie = ++s.serie;
    let ranger;
    try {
      ranger = await charger();
    } catch (e) {
      ranger = () => { s.souci = enProbleme(e); };
    }
    if (serie !== s.serie || s.occupe || !s.depot || document.querySelector("dialog")) return;
    // Le temps qui passe change aussi la page : « éteint ou sans Internet », « aujourd'hui » devient « hier ».
    const montre = () => JSON.stringify([s.fichier, s.lecteur, s.souci?.message, s.valeurs, s.lecteur && Etat.situation(s.lecteur.etat, s.lu)]), avant = montre();
    const jour = s.jour;
    ranger();
    if (montre() === avant && !s.retard && jour === new Date().toDateString()) return;
    if (s.souci?.type === "cle") return montrerConnexion(s.souci.message);
    if (!ecrit()) return dessiner();
    s.retard = true;
    $("suivi")?.replaceWith(carteLecteur(suivis()));
  }

  /** Toutes les 15 s : relire si une minute est passée, ou si le parent attend la réponse du lecteur
   *  (sauf si GitHub ne répond pas, ou demande d'attendre). */
  function battement() {
    if (!s.depot) return;
    const vite = Date.now() < s.presse && !s.souci && Object.values(suivis()).some(x => x.suivi === "attente");
    if (vite || Date.now() - s.relu > ACTUALISER - VITE / 2) actualiser();
  }

  const ecrit = () => document.activeElement?.type === "text";
  const suivis = () => R.suivre(s.fichier.donnees, s.fichier.sha, s.lecteur?.etat ?? null);

  /** Le parent quitte un champ : montrer ce qui attendait, après l'appui qui a peut-être fait quitter le champ. */
  function rattraper() {
    if (s.retard) setTimeout(() => {
      if (s.retard && s.depot && !s.occupe && !ecrit() && !document.querySelector("dialog")) dessiner();
    }, 500);
  }

  function enProbleme(e) {
    if (e instanceof Probleme) return e;
    console.error("Erreur du site :", e instanceof Error ? e.name : "inconnue");
    return new Probleme("site", "Le site a eu un problème. Recharge la page : tes changements sont gardés.");
  }

  // Connexion

  async function connecter(nom, cle, garder) {
    const depot = new Depot(nom, cle);
    await depot.verifier();
    if (s.depot?.nom !== nom && s.nomPrecedent !== nom) Object.assign(s, { base: null, valeurs: null, saisies: {}, sha: null, retires: null, noms: new Map() });
    s.depot = depot;
    s.serie++;
    const ranger = await charger();
    const repris = !s.base && reprendreBrouillon();
    ranger();
    s.message = repris && changes().length ? { texte: "Tes changements pas encore enregistrés sont toujours là." } : null;
    if (garder && !(memoire.garder("depot", nom) && memoire.garder("cle", cle)))
      s.message = { texte: "Ce navigateur ne garde rien : il faudra coller la clé à chaque visite." };
    dessiner();
  }

  function montrerConnexion(probleme) {
    s.nomPrecedent = s.depot?.nom ?? s.nomPrecedent;
    s.depot = null;
    s.serie++;
    s.ouvert = null;
    $("onglets").hidden = $("barre").hidden = true;
    const champDepot = el("input", { type: "text", id: "depot", value: memoire.lire("depot") || "", placeholder: "compte/nom-du-depot",
      autocomplete: "off", autocapitalize: "none", autocorrect: "off", spellcheck: "false" });
    const champCle = el("input", { type: "password", id: "cle", placeholder: "github_pat_...", autocomplete: "off", autocapitalize: "none", spellcheck: "false" });
    const erreur = el("p", { class: "erreur", role: "alert" }, probleme || "");
    const valider = bouton("Se connecter", async () => {
      const nom = adresseDepot(champDepot.value), cle = champCle.value.trim();
      erreur.textContent = !nom ? "Cette adresse n'a pas la forme attendue : compte/nom-du-depot."
        : !FORME_CLE.test(cle) ? "Ce n'est pas une clé entière : elle commence par github_pat_ . Copie-la de nouveau." : "";
      if (erreur.textContent || valider.disabled) return;
      valider.disabled = true;
      valider.textContent = "Connexion...";
      try {
        await connecter(nom, cle, true);
      } catch (e) {
        s.nomPrecedent = s.depot?.nom ?? s.nomPrecedent;
        s.depot = null;
        erreur.textContent = enProbleme(e).message;
        valider.disabled = false;
        valider.textContent = "Se connecter";
      }
    }, { class: "fort" });
    for (const champ of [champDepot, champCle]) champ.addEventListener("keydown", e => { if (e.key === "Enter") valider.click(); });
    $("page").replaceChildren(el("section", { class: "carte" }, el("h2", {}, "Connexion"),
      el("p", {}, "Une seule fois sur cet appareil. La clé reste ici, et part seulement vers GitHub."),
      el("label", { for: "depot" }, "Adresse du dépôt privé"), champDepot,
      el("label", { for: "cle" }, "Clé GitHub"), champCle, erreur, el("div", { class: "actions" }, valider)),
    el("section", { class: "carte" }, el("h2", {}, "Créer la clé"), el("p", { class: "doux" }, "Sur github.com, avec le compte à qui est le dépôt privé (la clé d'un autre compte ne marche pas). Une clé par appareil :"),
      el("ol", {},
        el("li", {}, "Photo de profil, Settings, Developer settings, Personal access tokens, Fine-grained tokens, Generate new token."),
        el("li", {}, "Token name : un nom pour cet appareil. Expiration : la durée voulue. Resource owner : ce même compte."),
        el("li", {}, "Repository access : Only select repositories, puis seulement le dépôt privé."),
        el("li", {}, "Permissions, Repository permissions : Contents, « Read and write ». Rien d'autre."),
        el("li", {}, "Generate token, puis copie la clé et colle-la ici.")),
      el("p", { class: "doux" }, "Appareil perdu : supprime sa clé dans la même page de GitHub.")));
  }

  async function oublier() {
    const travail = changes().length > 0;
    if (!await demander({ titre: "Oublier la clé sur cet appareil ?", oui: "Oublier la clé", danger: true, contenu: el("div", {},
      travail && el("p", {}, "Tes changements pas encore enregistrés seront perdus."),
      el("p", {}, "Il faudra coller une clé pour revenir. La clé existe toujours sur GitHub : supprime-la là-bas si l'appareil est perdu.")) })) return;
    for (const nom of ["cle", "depot", "brouillon"]) memoire.garder(nom, null);
    Object.assign(s, { depot: null, nomPrecedent: null, fichier: null, lecteur: null, vues: null, base: null, sha: null, valeurs: null, saisies: {}, erreurs: {}, message: null,
      retires: null, noms: new Map(), deplies: new Set() });
    montrerConnexion("");
    annoncer("Clé oubliée sur cet appareil.");
  }

  // Enregistrement

  async function enregistrer() {
    if (s.occupe) return;
    s.message = null;
    const attente = Object.entries({
      "lien": "Un lien de playlist est collé mais pas ajouté. Appuie sur « Ajouter », ou efface-le.",
      "rss": "Une adresse de podcast est collée mais pas ajoutée. Appuie sur « Ajouter », ou efface-la.",
      "radio": "L'adresse d'une radio est collée mais pas ajoutée. Appuie sur « Ajouter », ou efface-la.",
      "radio-nom": "Le nom d'une radio est écrit, mais elle n'est pas ajoutée. Appuie sur « Ajouter », ou efface-le.",
    }).find(([champ]) => (s.saisies[champ] || "").trim());
    s.erreurs = R.erreurs(s.base, s.valeurs);
    if (Object.keys(s.erreurs).length || attente) {
      const cle = Object.keys(s.erreurs)[0]?.split(":")[0];
      s.onglet = cle && !R.LISTES.includes(cle) ? "reglages" : "contenu";
      const long = Object.keys(s.erreurs).find(k => k.includes(":"));
      if (long) s.ouvert = long;
      s.message = { grave: true, texte: cle ? "Rien n'est enregistré : corrige d'abord ce qui est en rouge."
        : attente[1] };
      return dessiner();
    }
    s.occupe = true;
    s.serie++;
    annoncer("");
    dessinerBarre();
    $("page").inert = $("onglets").inert = true;
    try {
      s.message = await essayer();
    } catch (e) {
      const p = enProbleme(e);
      s.message = { grave: true, texte: p.message + (p.type === "site" ? "" : " Tes changements sont gardés sur cet appareil.") };
      if (p.type === "cle") s.cleRefusee = p.message;
    }
    s.occupe = false;
    $("page").inert = $("onglets").inert = false;
    annoncer(s.message.texte);
    garderBrouillon();
    if (s.cleRefusee) {
      montrerConnexion(s.cleRefusee + " Tes changements sont gardés sur cet appareil.");
      s.cleRefusee = null;
      return;
    }
    dessiner();
    const { message } = s;
    if (message.bien) setTimeout(() => {
      if (s.message !== message) return;
      s.message = null;
      dessinerBarre();
    }, FERMER);
  }

  async function essayer() {
    await s.depot.verifier();
    for (let essai = 0; essai < 5; essai++) {
      const fichier = lireFichier(await s.depot.lireReglages());
      if (fichier.sha !== s.sha) {
        const autre = R.copie(R.valeursDe(fichier.donnees, reglagesLecteur().appliques).valeurs);
        const c = R.comparer(s.base, s.valeurs, autre);
        const finales = c.choix.length || c.autres.length ? await choisir(c, autre) : c.valeurs;
        if (!finales) return { texte: "Rien n'est enregistré. Tes changements sont gardés sur cet appareil." };
        Object.assign(s, { base: autre, valeurs: R.copie(finales), sha: fichier.sha });
        garderBrouillon();
      }
      s.fichier = fichier;
      if (!changes().length) return fini(fichier);
      if (fichier.abime && !await demander({ titre: "Remplacer le fichier abîmé ?", oui: "Remplacer", contenu: el("p", {},
        "Le fichier des réglages contient une faute, et le lecteur ne peut pas le lire. Il sera remplacé par un fichier neuf, avec tes changements. Le lecteur garde ses autres réglages.") }))
        return { texte: "Rien n'est enregistré. Tes changements sont gardés sur cet appareil." };
      const texte = R.ecrire(fichier.donnees, s.base, s.valeurs);
      let sha;
      try {
        sha = await s.depot.ecrireReglages(texte, fichier.sha);
      } catch (e) {
        if (e instanceof Probleme && e.type === "conflit") continue;            // changé juste à l'instant
        if (!(e instanceof Probleme) || !["reseau", "reponse"].includes(e.type)) throw e;
        sha = await retrouver(texte);
      }
      return fini({ donnees: JSON.parse(texte), sha, abime: false });
    }
    throw new Probleme("conflit", "Les réglages changent sans arrêt en ce moment. Recommence dans une minute.");
  }

  /** La réponse s'est perdue : le fichier est-il enregistré ? */
  async function retrouver(texte) {
    let lu;
    try {
      lu = await s.depot.lireReglages();
    } catch {
      throw new Probleme("reseau", "La connexion s'est coupée pendant l'enregistrement. Recommence quand Internet est revenu : rien ne sera enregistré deux fois.");
    }
    if (lu?.texte === texte) return lu.sha;
    throw new Probleme("reseau", "La connexion s'est coupée : ce n'est pas enregistré. Recommence.");
  }

  function fini(fichier) {
    s.base = null;
    s.erreurs = {};
    s.ouvert = null;
    recevoir(fichier);
    s.presse = Date.now() + PRESSE;
    return { bien: true, texte: "Enregistré. Le lecteur répondra en 1 à 2 minutes, s'il est allumé et connecté à Internet." };
  }

  /** Un autre parent a enregistré entre-temps : montrer ce qui est différent, et laisser choisir. */
  async function choisir(c, autre) {
    const phrases = (cle, valeur) => R.decrire(cle, s.base[cle], valeur, nommer);
    const lignes = (cles, valeurs) => el("ul", {}, cles.flatMap(cle => phrases(cle, valeurs[cle])).map(t => el("li", {}, t)));
    const choisis = new Map(c.choix.filter(x => x.deux).map(x => [x.cle, "deux"]));
    const blocs = c.choix.map(x => {
      const option = (valeur, texte) => el("label", { class: "choix" }, el("input", { type: "radio", name: "choix-" + x.cle, checked: choisis.get(x.cle) === valeur,
        onchange: () => choisis.set(x.cle, valeur) }), el("span", {}, texte));
      return el("fieldset", {}, el("legend", {}, R.NOMS_REGLAGES[x.cle]),
        el("p", { class: "doux" }, "Sur l'autre appareil : " + phrases(x.cle, x.autre).join(" ; ") + "."),
        el("p", { class: "doux" }, "Ici : " + phrases(x.cle, x.moi).join(" ; ") + "."),
        x.deux && option("deux", "Garder les deux"), option("moi", "Garder seulement ce que j'ai fait ici"), option("autre", "Garder seulement ce qui a été fait sur l'autre appareil"));
    });
    const miens = changes().filter(cle => !c.choix.some(x => x.cle === cle));
    const oui = await demander({
      titre: "Les réglages ont changé sur un autre appareil", oui: "Enregistrer", non: "Revenir sans enregistrer",
      pret: () => c.choix.every(x => choisis.has(x.cle)),
      contenu: el("div", {}, el("p", {}, "Rien n'est encore enregistré."),
        c.autres.length > 0 && el("div", {}, el("p", {}, "Fait sur l'autre appareil, et gardé :"), lignes(c.autres, autre)),
        miens.length > 0 && el("div", {}, el("p", {}, "Fait ici, et gardé :"), lignes(miens, s.valeurs)), blocs),
    });
    if (!oui) return null;
    for (const x of c.choix) c.valeurs[x.cle] = x[choisis.get(x.cle)];
    return c.valeurs;
  }

  // Changements

  /** Le parent écrit dans un champ : gardé, sans redessiner la page. */
  function noter() {
    if (s.message && !s.message.grave) s.message = null;
    garderBrouillon();
    dessinerBarre();
  }

  /** Un changement fait par le parent : gardé tout de suite sur cet appareil, envoyé seulement avec « Enregistrer ». */
  function changer(f, focus) {
    f(s.valeurs);
    if (s.message && !s.message.grave) s.message = null;
    if (Object.keys(s.erreurs).length) s.erreurs = R.erreurs(s.base, s.valeurs);
    garderBrouillon();
    dessiner(focus);
  }

  /** Le contenu lu par le lecteur pour une playlist ou un podcast : { nom, nombre, erreur }, ou null. Une radio n'en a pas. */
  function lu(cle, x) {
    const mot = R.ADRESSE[cle], contenu = s.lecteur?.etat.contenu;
    const trouver = liste => Array.isArray(liste) ? liste.find(y => R.estObjet(y) && typeof y[mot] === "string" && R.identiteCourte(y[mot]) === R.identiteCourte(x.adresse)) : null;
    const trouve = trouver(contenu?.[cle]);
    if (!trouve) return null;
    const choisi = trouver(reglagesLecteur().appliques?.[cle])?.nom;        // un nom donné par un parent, pas le nom d'origine
    const nombre = trouve[cle === "playlists" ? "titres" : "episodes"];
    return { nom: choisi ? "" : texteCourt(trouve.nom), nombre: Number.isInteger(nombre) ? nombre : null, erreur: texteCourt(trouve.erreur) };
  }

  const PROPOSES = { playlists: [], podcasts: PODCASTS_PROPOSES, radios: RADIOS_PROPOSEES };
  const propose = (cle, x) => PROPOSES[cle].find(p => [p.adresse, ...p.autres].some(a => R.identiteCourte(a) === R.identiteCourte(x.adresse)));
  const nommer = (cle, x) => x.nom.trim() || lu(cle, x)?.nom || s.noms.get(R.identite(x.adresse)) || (cle === "playlists" ? `Playlist Spotify (...${x.adresse.slice(-4)})` : propose(cle, x)?.nom || R.identite(x.adresse).split("/")[0]);

  const COLLER = { playlists: R.lienSpotify, podcasts: R.adressePodcast, radios: R.adresseRadio };

  /** Ajoute ce que le parent a collé. Une radio a un deuxième champ, son nom. */
  function ajouter(cle, champ) {
    const r = COLLER[cle](s.saisies[champ] || ""), champNom = champ + "-nom", nom = (s.saisies[champNom] || "").trim();
    const erreurNom = R.erreurNom(cle, nom), erreur = r.erreur || !erreurNom && nouveau(cle, r.adresse, { nom });
    for (const [c, e] of [[champ, erreur], [champNom, erreurNom]]) {
      if (e) s.erreurs[c] = e;
      else delete s.erreurs[c];
    }
    if (erreur || erreurNom) return dessiner(erreur ? champ : champNom);
    s.saisies[champ] = s.saisies[champNom] = "";
    if (r.note) s.message = { texte: r.note };
    garderBrouillon();
    dessiner(champ);
  }

  const FEMININ = cle => cle !== "podcasts";

  /** Ajoute à la fin. avec : { nom, brut } d'une radio neuve, ou d'un élément retiré. Renvoie une erreur, ou null. */
  function nouveau(cle, adresse, avec = null) {
    const liste = s.valeurs[cle], maximum = R.MAXIMUMS[cle];
    if (liste.some(x => R.identite(x.adresse) === R.identite(adresse)))
      return { playlists: "Cette playlist", podcasts: "Ce podcast", radios: "Cette radio" }[cle] + " est déjà dans la liste.";
    if (liste.length >= maximum) return `La liste est pleine : ${maximum} au plus.`;
    const ancien = s.base[cle].find(x => R.identite(x.adresse) === R.identite(adresse));    // retiré, puis remis : avec son nom
    const x = ancien ? R.copie(ancien) : { adresse, nom: avec?.nom ?? "", brut: avec?.brut ?? null };
    changer(v => v[cle].push(x));
    annoncer(`« ${nommer(cle, x)} » : ajout à la liste. Pas encore enregistré.`);
    return null;
  }

  async function retirer(cle, x) {
    const nom = nommer(cle, x);
    const oui = await demander({ titre: `Retirer « ${nom} » ?`, oui: "Retirer", danger: true, contenu: el("div", {},
      el("p", {}, {
        playlists: "Elle disparaîtra de la liste du lecteur. Un titre en cours ira jusqu'au bout.",
        podcasts: "Il disparaîtra de la liste du lecteur. Un épisode en cours ira jusqu'au bout.",
        radios: "Elle disparaîtra de la liste du lecteur. Si elle joue, elle continue jusqu'à son arrêt.",
      }[cle]),
      cle === "podcasts" && el("p", {}, "Ses épisodes seront effacés du lecteur après 30 jours, même ceux qui ont un cœur. Remis avant, il revient tel quel."),
      el("p", { class: "doux" }, "Rien ne change avant « Enregistrer ». Ensuite, « Retirés récemment » permet de ", FEMININ(cle) ? "la" : "le", " remettre pendant 30 jours.")) });
    if (!oui) return;
    s.ouvert = null;
    changer(v => { v[cle] = v[cle].filter(y => y.adresse !== x.adresse); }, "titre-" + cle);
    annoncer(`« ${nom} » : retrait de la liste. Pas encore enregistré.`);
  }

  // Retirés récemment

  /** Lit l'historique du fichier, une fois par version, quand l'onglet Contenu est ouvert. */
  async function chargerRetires() {
    const { depot, fichier } = s;
    if (s.retires?.sha === fichier.sha) return;
    const travail = s.retires = { sha: fichier.sha, etape: "lecture", liste: s.retires?.liste ?? [] };
    try {
      const { liste, noms } = fichier.sha ? await Retires.lire(depot, fichier, new Date()) : { liste: [], noms: new Map() };
      if (s.retires !== travail) return;
      Object.assign(travail, { etape: "lu", liste });
      s.noms = new Map([...s.noms, ...noms]);
    } catch (e) {
      Object.assign(travail, { etape: "erreur", erreur: enProbleme(e).message });
    }
    if (s.retires === travail && s.depot === depot) $("retires")?.replaceWith(carteRetires());
  }

  /** Retirés dans le fichier, et retirés ici sans être encore enregistrés. */
  function retires() {
    const dans = (l, x) => l.some(y => R.identite(y.adresse) === R.identite(x.adresse));
    const ici = R.LISTES.flatMap(cle => s.base[cle].filter(x => !dans(s.valeurs[cle], x)).map(x => ({ cle, date: null, ...x })));
    return [...ici, ...s.retires.liste.filter(x => !dans(s.valeurs[x.cle], x) && !dans(s.base[x.cle], x))];
  }

  function remettre(x) {
    const erreur = nouveau(x.cle, x.adresse, x);
    if (erreur) s.message = { texte: erreur, grave: true };
    dessiner("titre-" + x.cle);
  }

  function carteRetires() {
    const { etape, erreur } = s.retires, liste = retires();
    return el("section", { class: "carte", id: "retires" }, el("h2", {}, "Retirés récemment"),
      el("p", { class: "doux" }, `Pendant ${Retires.GARDES} jours. Un podcast remis dans ce délai retrouve ses épisodes et ses cœurs.`),
      liste.length > 0 && el("ul", { class: "liste" }, liste.map(x => {
        const nom = nommer(x.cle, x), e = FEMININ(x.cle) ? "e" : "", id = `${x.cle}:${x.adresse}`;
        return el("li", {}, el("div", { class: "ligne" }, el("div", { class: "quoi" }, el("b", {}, nom), el("span", { class: "doux" },
          `${{ playlists: "Playlist", podcasts: "Podcast", radios: "Radio" }[x.cle]}, ${x.date ? `retiré${e} le ${jourSimple(x.date)}` : `pas encore enregistré${e}`}`,
          x.incomplete && ". Son adresse contient un code personnel : il faut l'ajouter de nouveau avec son adresse entière.")),
        !x.incomplete && bouton("Remettre", () => remettre(x), { "aria-label": `Remettre « ${nom} »`, "data-f": "remettre-" + id })));
      })),
      etape === "lecture" ? el("p", { class: "doux", role: "status" }, "Lecture...")
        : etape === "erreur" ? el("div", {}, el("p", { class: "erreur" }, "Liste pas lue. " + erreur), el("div", { class: "actions" }, bouton("Recommencer", () => {
          s.retires = null;
          dessiner();
        }, { "data-f": "relire-retires" }))) : !liste.length && el("p", {}, "Rien n'a été retiré."));
  }

  function deplacer(cle, i, pas, focus) {
    changer(v => { v[cle].splice(i + pas, 0, ...v[cle].splice(i, 1)); }, focus);
    annoncer(`Place ${i + pas + 1} sur ${s.valeurs[cle].length}.`);
  }

  // Dessin

  function dessiner(focus) {
    s.retard = false;
    const actif = document.activeElement, avant = focus || actif?.dataset?.f, curseur = actif?.dataset?.f === avant ? actif?.selectionStart : null;
    $("onglets").hidden = false;
    const aujourdhui = new Date(), alerte = s.lecteur !== null && Etat.alertes(s.lecteur.etat, aujourdhui).length > 0;
    s.jour = aujourdhui.toDateString();
    $("onglets").replaceChildren(...ONGLETS.map(([cle, texte]) => bouton(texte, () => {
      s.onglet = cle;
      dessiner();
      window.scrollTo(0, 0);
    }, { "aria-current": s.onglet === cle ? "page" : null, "data-f": "onglet-" + cle, ...(cle === "sante" && alerte ? { class: "alerte", "aria-label": "Santé, à regarder" } : {}) })));
    if (s.onglet === "contenu") chargerRetires();
    $("page").replaceChildren(...[...avis(), ...pageDe(s.onglet, aujourdhui)].filter(Boolean));
    dessinerBarre();
    if (!avant) return;
    const cible = document.querySelector(`[data-f="${CSS.escape(avant)}"]`);
    // Un bouton devenu gris (premier ou dernier de la liste) laisse la place à son voisin.
    (cible?.disabled ? cible.parentElement.querySelector("button:not(:disabled)") : cible)?.focus({ preventScroll: !focus });
    if (cible && curseur !== null && curseur !== undefined && cible.type === "text") cible.setSelectionRange(curseur, curseur);
  }

  function pageDe(onglet, aujourdhui) {
    if (Object.hasOwn(Vues, onglet)) return Vues[onglet](s.lecteur, { lu: s.lu, aujourdhui, deplies: s.deplies, nommer, basculer: cle => {
      if (!s.deplies.delete(cle)) s.deplies.add(cle);
      dessiner("montrer-" + cle);
    } });
    const x = suivis();
    return [carteLecteur(x), ...(onglet === "contenu" ? [listePlaylists(x), listePodcasts(x), listeRadios(x), carteRetires()] : [reglages(x), carteAppareil()])];
  }

  function dessinerBarre() {
    const n = changes().length;
    $("barre").hidden = !n && !s.message;
    $("barre").replaceChildren(el("div", {},
      s.message && el("p", { class: "avis" + (s.message.grave ? " grave" : s.message.bien ? " bien" : ""), role: s.message.grave ? "alert" : "status" }, s.message.texte),
      n > 0 && el("p", { class: "doux" }, s.occupe ? "Enregistrement en cours..." : `${pluriel(n, "réglage")} changé${n > 1 ? "s" : ""}, pas encore enregistré${n > 1 ? "s" : ""}.`),
      el("div", { class: "actions" }, n > 0
        ? [bouton("Tout annuler", annulerTout, { disabled: s.occupe, "data-f": "annuler" }), bouton("Enregistrer", enregistrer, { class: "fort", disabled: s.occupe, "data-f": "enregistrer" })]
        : bouton("Fermer", () => {
          s.message = null;
          dessinerBarre();
        }, { "data-f": "fermer" }))));
  }

  async function annulerTout() {
    if (!await demander({ titre: "Annuler tes changements ?", oui: "Tout annuler", non: "Les garder", danger: true,
      contenu: el("ul", {}, changes().flatMap(cle => R.decrire(cle, s.base[cle], s.valeurs[cle] ?? "vide", nommer)).map(t => el("li", {}, t))) })) return;
    Object.assign(s, { base: null, valeurs: null, saisies: {}, erreurs: {}, message: null, ouvert: null });
    recevoir(s.fichier);
    memoire.garder("brouillon", null);
    dessiner();
  }

  function avis() {
    const resultat = [], dire = (texte, grave) => resultat.push(el("p", { class: grave ? "avis grave" : "avis", role: "status" }, texte));
    if (s.souci) dire(`${s.souci.message} Dernière lecture : ${dateSimple(s.lu)}.`, true);
    if (s.fichier.abime) dire("Le fichier des réglages contient une faute, et le lecteur ne peut pas le lire. Il garde ses derniers réglages. Enregistrer un changement ici le remplacera.", true);
    if (changes().length && s.sha !== s.fichier.sha) {
      const c = R.comparer(s.base, s.valeurs, s.vues.valeurs), cles = [...c.autres, ...c.choix.map(x => x.cle)];
      dire("Les réglages ont changé sur un autre appareil : " + cles.flatMap(cle => R.decrire(cle, s.base[cle], s.vues.valeurs[cle], nommer)).join(" ; ")
        + ". Ton travail est gardé. Tu choisiras au moment d'enregistrer.");
    }
    return resultat;
  }

  function carteLecteur(suivis) {
    const noms = suivi => Object.keys(suivis).filter(cle => suivis[cle].suivi === suivi).map(cle => R.NOMS_REGLAGES[cle]);
    const attente = noms("attente"), refuses = noms("refusé"), anciens = noms("ancien"), etat = s.lecteur?.etat;
    const pastille = (classe, texte) => el("span", { class: "suivi " + classe }, texte);
    return el("section", { class: "carte", id: "suivi", "aria-label": "Suivi du lecteur" },
      el("div", { class: "tete" }, el("h2", {}, "Le lecteur"), refuses.length ? pastille("refuse", "refusé") : attente.length ? pastille("attente", "en attente")
        : anciens.length ? pastille("neutre", "à mettre à jour") : etat && Object.keys(suivis).length ? pastille("recu", "reçu") : null),
      refuses.length > 0 && el("p", {}, "Refusé : " + refuses.join(", ") + ". Le lecteur garde l'ancien réglage."),
      attente.length > 0 && el("p", {}, "En attente : " + attente.join(", ") + "."),
      !refuses.length && !attente.length && etat && Object.keys(suivis).length > anciens.length && el("p", {}, `Le lecteur a reçu tous les ${anciens.length ? "autres " : ""}réglages.`),
      anciens.length > 0 && el("p", {}, "Les radios arriveront quand le lecteur sera mis à jour. En attendant, tout le reste marche comme avant."),
      etat ? el("p", { class: "doux" }, Vues.nouvelles(s.lecteur))
        : el("p", { class: "doux" }, "Le lecteur n'a encore rien envoyé."),
      etat?.veille === true ? el("p", { class: "doux" }, "Il est en veille : il n'envoie rien, et lira les réglages à son réveil.")
        : attente.length > 0 && el("p", { class: "doux" }, "Il répond en 1 à 2 minutes. S'il est éteint, en veille ou sans Internet, il recevra les réglages plus tard."),
      etat?.spotify?.connecte === false && el("p", {}, "Spotify n'est pas connecté sur le lecteur : seuls les podcasts, les radios et les autres fichiers du lecteur marchent."));
  }

  /** Pastille et raison d'un réglage. */
  function suivi(cle, suivis) {
    if (!R.egal(cle, s.base[cle], s.valeurs[cle])) return [el("span", { class: "suivi attente" }, "pas enregistré"), null];
    const x = suivis[cle];
    if (!x) return [null, null];
    const [classe, texte] = { "reçu": ["recu", "reçu"], "attente": ["attente", "en attente"], "refusé": ["refuse", "refusé"], "ancien": ["neutre", "à mettre à jour"] }[x.suivi];
    return [el("span", { class: "suivi " + classe }, texte), x.raison ? el("p", { class: "erreur" }, "Le lecteur dit : " + texteCourt(x.raison)) : null];
  }

  function rangee(cle, x, i, total) {
    const id = `${cle}:${x.adresse}`, nom = nommer(cle, x), infos = lu(cle, x), feminin = FEMININ(cle), derniere = cle === "playlists" && total === 1, erreur = s.erreurs[id];
    const neuf = !s.base[cle].some(y => y.adresse === x.adresse);
    const debit = propose(cle, x)?.debit;
    const detail = neuf ? "Pas encore enregistré" + (feminin ? "e" : "")
      : cle === "radios" ? debit ? `En direct, ${debit} Mo par heure` : "En direct"
      : infos?.erreur ? (infos.nombre !== null ? pluriel(infos.nombre, feminin ? "titre" : "épisode") + ". " : "") + majuscule(infos.erreur)
        : infos && infos.nombre !== null ? pluriel(infos.nombre, feminin ? "titre" : "épisode") : `Pas encore lu${feminin ? "e" : ""} par le lecteur`;
    const ouvert = s.ouvert === id;
    return el("li", {}, el("div", { class: "ligne" },
      el("div", { class: "quoi" }, el("b", {}, nom), el("span", { class: !neuf && infos?.erreur ? "erreur" : "doux" }, detail)),
      bouton("↑", () => deplacer(cle, i, -1, "haut-" + id), { class: "carre", disabled: i === 0, "aria-label": `Monter « ${nom} »`, "data-f": "haut-" + id }),
      bouton("↓", () => deplacer(cle, i, 1, "bas-" + id), { class: "carre", disabled: i === total - 1, "aria-label": `Descendre « ${nom} »`, "data-f": "bas-" + id }),
      bouton("⋯", () => {
        s.ouvert = ouvert ? null : id;
        dessiner(ouvert ? "ouvrir-" + id : "nom-" + id);
      }, { class: "carre", "aria-expanded": String(ouvert), "aria-label": `Renommer ou retirer « ${nom} »`, "data-f": "ouvrir-" + id })),
    ouvert && el("div", { class: "modifier" }, el("label", { for: "champ-nom" }, "Nom affiché sur le lecteur"),
      el("input", { type: "text", id: "champ-nom", value: x.nom, placeholder: cle === "radios" ? "Nom de la radio" : infos?.nom || "Nom d'origine", "data-f": "nom-" + id, autocomplete: "off", "aria-invalid": erreur ? "true" : null,
        oninput: e => {
          s.valeurs[cle].find(y => y.adresse === x.adresse).nom = e.target.value;
          noter();
        } }),
      el("p", { class: "doux" }, { playlists: "Vide : son nom de Spotify.", podcasts: "Vide : le nom donné par le podcast.", radios: "Ce nom est obligatoire." }[cle]),
      erreur && el("p", { class: "erreur", role: "alert" }, erreur),
      derniere && el("p", { class: "doux" }, "La dernière playlist ne peut pas être retirée."),
      el("div", { class: "actions" }, bouton("Retirer...", () => retirer(cle, x), { class: "danger", disabled: derniere, "data-f": "retirer-" + id }),
        bouton("Terminé", () => {
          s.ouvert = null;
          dessiner("ouvrir-" + id);
        }))));
  }

  /** valider : l'action de la touche Entrée. */
  function champ(id, titre, exemple, valider, attributs) {
    return [el("label", { for: id }, titre),
      el("input", { type: "text", id, value: s.saisies[id] || "", placeholder: exemple, "data-f": id, autocomplete: "off", ...attributs,
        "aria-invalid": s.erreurs[id] ? "true" : null,
        oninput: e => {
          s.saisies[id] = e.target.value;
          noter();
        },
        onkeydown: e => { if (e.key === "Enter") valider(); } }),
      s.erreurs[id] && el("p", { class: "erreur", role: "alert" }, s.erreurs[id])];
  }

  const ADRESSE = { autocapitalize: "none", spellcheck: "false", inputmode: "url" };

  function champAjout(cle, id, titre, exemple, aide, ...suite) {
    return el("div", {}, champ(id, titre, exemple, () => ajouter(cle, id), ADRESSE), el("p", { class: "doux" }, aide), ...suite, el("div", { class: "actions" }, bouton("Ajouter", () => ajouter(cle, id), { "data-f": "ajouter-" + id })));
  }

  function liste(cle, suivis, ...suite) {
    const [pastille, raison] = suivi(cle, suivis), elements = s.valeurs[cle];
    const inconnue = s.vues.sources[cle] === "départ" && (cle === "playlists" || !s.lecteur);
    return el("section", { class: "carte" }, el("div", { class: "tete" }, el("h2", { tabindex: "-1", "data-f": "titre-" + cle }, R.NOMS_REGLAGES[cle]), pastille), raison,
      cle === "radios" && el("p", { class: "doux" }, "Une radio demande Internet : " + RADIOS_PROPOSEES.map(p => `« ${p.nom} » utilise ${p.debit} Mo par heure`).join(", ") + "."),
      cle === "radios" && R.sansRadios(s.lecteur?.etat) && el("p", {}, "Le lecteur doit être mis à jour pour jouer une radio. Une radio ajoutée ici arrivera avec la mise à jour."),
      s.erreurs[cle] && el("p", { class: "erreur", role: "alert" }, s.erreurs[cle]),
      inconnue && el("p", { class: "avis" }, `Le site ne connaît pas encore les ${cle} du lecteur. Ta liste remplacera la sienne.`),
      elements.length ? el("ul", { class: "liste" }, elements.map((x, i) => rangee(cle, x, i, elements.length))) : el("p", { class: "doux" }, { playlists: "Aucune playlist.", podcasts: "Aucun podcast.", radios: "Aucune radio." }[cle]),
      ...suite);
  }

  const listePlaylists = suivis => liste("playlists", suivis,
    champAjout("playlists", "lien", "Ajouter une playlist", "Lien de partage Spotify", "Dans Spotify, sur la playlist : Partager, puis Copier le lien. Colle-le ici."));

  const boutonPropose = (cle, p) => bouton("Ajouter", () => {
    const erreur = nouveau(cle, p.adresse, cle === "radios" ? { nom: p.nom } : null);
    if (erreur) s.message = { texte: erreur, grave: true };
    dessiner("titre-" + cle);
  }, { "aria-label": `Ajouter « ${p.nom} »`, "data-f": "propose-" + p.nom });

  function listePodcasts(suivis) {
    return liste("podcasts", suivis, el("h3", {}, "Podcasts proposés"), el("ul", { class: "liste" }, PODCASTS_PROPOSES.map(p => {
      const deja = s.valeurs.podcasts.some(x => propose("podcasts", x) === p);
      return el("li", {}, el("div", { class: "ligne" }, el("div", { class: "quoi" }, el("b", {}, p.nom), el("span", { class: "doux" }, p.texte)),
        deja ? el("span", { class: "doux" }, "Déjà ajouté") : boutonPropose("podcasts", p)));
    })), champAjout("podcasts", "rss", "Ajouter un autre podcast", "Adresse RSS : https://...", "L'adresse RSS se trouve souvent sur la page du podcast."));
  }

  /** Une radio proposée s'ajoute en un geste. Ajoutée, elle n'est plus proposée. */
  function listeRadios(suivis) {
    const libres = RADIOS_PROPOSEES.filter(p => !s.valeurs.radios.some(x => propose("radios", x) === p));
    return liste("radios", suivis, libres.length > 0 && el("h3", {}, libres.length > 1 ? "Radios proposées" : "Radio proposée"),
      libres.length > 0 && el("ul", { class: "liste" }, libres.map(p => el("li", {}, el("div", { class: "ligne" },
        el("div", { class: "quoi" }, el("b", {}, p.nom), el("span", { class: "doux" }, p.texte)), boutonPropose("radios", p))))),
      champAjout("radios", "radio", "Ajouter une autre radio", "Adresse du direct : https://...", "L'adresse du son (MP3 ou AAC), pas celle de la page de la radio.",
        champ("radio-nom", "Son nom", "Nom affiché sur le lecteur", () => ajouter("radios", "radio"))));
  }

  const NOMBRES = [
    ["volume_max", 5, "", "Elle règle le volume de 0 à ce maximum."],
    ["volume", 5, "", "Pour la première fois seulement. Il ne sert plus dès qu'elle a réglé le volume elle-même."],
    ["episodes_par_podcast", 1, "épisodes", "Les plus récents. Un épisode avec un cœur est gardé en plus."],
    ["veille_sans_musique", 5, "minutes", "Sans musique et sans appui, le lecteur se met en veille après ce temps."],
    ["veille_avec_musique", 5, "minutes", "Sans appui, le lecteur se met en veille après ce temps, même si la musique joue."],
  ];

  function reglages(suivis) {
    return el("section", { class: "carte" }, el("h2", {}, "Réglages"), NOMBRES.map(([cle, pas, unite, aide]) => {
      const [pastille, raison] = suivi(cle, suivis), [minimum, maximum] = R.NOMBRES[cle], valeur = s.valeurs[cle], erreur = s.erreurs[cle];
      const poser = v => changer(x => {
        delete s.saisies[cle];
        x[cle] = Math.min(maximum, Math.max(minimum, v));
      }, null);
      const vers = sens => Number.isInteger(valeur) ? poser(sens > 0 ? (Math.floor(valeur / pas) + 1) * pas : (Math.ceil(valeur / pas) - 1) * pas) : poser(s.base[cle]);
      return el("div", { class: "reglage" }, el("div", { class: "tete" }, el("label", { for: "champ-" + cle }, R.NOMS_REGLAGES[cle]), pastille),
        el("div", { class: "nombre" },
          bouton("−", () => vers(-1), { class: "carre", disabled: valeur === minimum, "aria-label": "Moins", "data-f": "moins-" + cle }),
          el("input", { type: "text", inputmode: "numeric", id: "champ-" + cle, value: s.saisies[cle] ?? (valeur === null ? "" : String(valeur)), "data-f": "champ-" + cle, autocomplete: "off", "aria-invalid": erreur ? "true" : null,
            oninput: e => {
              const t = e.target.value.trim(), nombre = /^\d{1,4}$/.test(t) ? Number(t) : null;
              s.valeurs[cle] = nombre;
              if (nombre === null) s.saisies[cle] = e.target.value;
              else delete s.saisies[cle];
              noter();
            } }),
          bouton("+", () => vers(1), { class: "carre", disabled: valeur === maximum, "aria-label": "Plus", "data-f": "plus-" + cle }), el("span", { class: "doux" }, unite)),
        erreur && el("p", { class: "erreur", role: "alert" }, erreur), raison, el("p", { class: "doux" }, aide),
        cle === "volume" && Number.isInteger(valeur) && valeur > s.valeurs.volume_max && el("p", { class: "doux" }, `Plus haut que le maximum : le lecteur s'arrêtera à ${s.valeurs.volume_max}.`),
        s.vues.sources[cle] === "départ" && R.egal(cle, s.base[cle], valeur) && el("p", { class: "doux" }, "Valeur habituelle : le lecteur n'a pas encore dit la sienne."));
    }));
  }

  const carteAppareil = () => el("section", { class: "carte" }, el("h2", {}, "Cet appareil"), el("p", { class: "doux" }, `Connecté à ${s.depot.nom}.`),
    el("div", { class: "actions" }, bouton("Oublier la clé sur cet appareil", oublier, { class: "danger", "data-f": "oublier" })));

  // Départ

  async function demarrer() {
    const nom = memoire.lire("depot"), cle = memoire.lire("cle");
    if (typeof nom !== "string" || typeof cle !== "string") return montrerConnexion("");
    $("page").replaceChildren(el("p", { class: "doux", role: "status" }, "Lecture..."));
    try {
      await connecter(nom, cle, false);
    } catch (e) {
      const p = enProbleme(e);
      s.depot = null;
      if (["cle", "depot", "public", "droit"].includes(p.type)) return montrerConnexion(p.message);
      $("page").replaceChildren(el("section", { class: "carte" }, el("p", { class: "erreur", role: "alert" }, p.message),
        el("div", { class: "actions" }, bouton("Recommencer", demarrer, { class: "fort" }))));
    }
  }

  document.addEventListener("visibilitychange", actualiser);
  document.addEventListener("focusout", rattraper);
  setInterval(battement, VITE);
  demarrer();
})();

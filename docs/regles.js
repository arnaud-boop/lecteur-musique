"use strict";

// Règles du site, sans page ni réseau : contrôle des réglages, liens collés, comparaison avec l'état du
// lecteur, changements de deux parents en même temps, écriture de reglages.json.
//
// controler() fait les mêmes contrôles que lecteur/reglages.py, avec les mêmes raisons. La liste
// outils/cas_reglages.json sert aux essais des deux.
globalThis.Regles = (() => {
  const NOM_MAX = 60, PLAYLISTS_MAX = 50, PODCASTS_MAX = 30, FLUX_MAX = 1000, REFUS_MAX = 15;
  const FORME_PLAYLIST = /^spotify:playlist:[A-Za-z0-9]{22}$/;
  const FORME_FLUX = /^https:\/\/[a-z0-9_-]+(\.[a-z0-9_-]+)+(:[0-9]{1,5})?([/?#][!-~]*)?$/i;
  const FORME_HTTP = /^http:\/\/[!-~]*$/i;
  const FORME_CLE = /^[a-z0-9_]{1,40}$/;
  // minimum, maximum, unité
  const NOMBRES = {
    "episodes_par_podcast": [1, 100, ""],
    "volume": [0, 100, ""],
    "volume_max": [0, 100, ""],
    "veille_sans_musique": [5, 720, " minutes"],
    "veille_avec_musique": [5, 720, " minutes"],
    "attente_podcasts": [0, 240, " minutes"]
  };
  // Les valeurs de départ du lecteur (lecteur/config.py), si rien d'autre n'est connu
  const DEPART = {
    "episodes_par_podcast": 20,
    "volume": 30,
    "volume_max": 100,
    "veille_sans_musique": 30,
    "veille_avec_musique": 120
  };
  const LISTES = ["playlists", "podcasts"];
  // Ce que le site montre et peut changer (attente_podcasts est gardé, mais pas montré)
  const VUS = [...LISTES, ...Object.keys(DEPART)];
  const ADRESSE = { playlists: "adresse", podcasts: "flux" };     // le mot utilisé dans reglages.json
  const NOMS_REGLAGES = {
    playlists: "Playlists", podcasts: "Podcasts", volume_max: "Volume maximum", volume: "Volume de départ",
    episodes_par_podcast: "Épisodes gardés par podcast", veille_sans_musique: "Veille sans musique",
    veille_avec_musique: "Veille avec musique",
  };

  // Contrôle (comme lecteur/reglages.py)

  class Faux extends Error {}

  const estObjet = x => x !== null && typeof x === "object" && !Array.isArray(x);

  function nombre(valeur, [minimum, maximum, unite]) {
    if (typeof valeur !== "number" || !Number.isInteger(valeur)) throw new Faux("un nombre entier est attendu");
    if (valeur < minimum || valeur > maximum) throw new Faux(`attendu : de ${minimum} à ${maximum}${unite}`);
    return valeur + 0;      // -0 devient 0
  }

  function liste(valeur, maximum) {
    if (!Array.isArray(valeur)) throw new Faux("une liste est attendue");
    if (valeur.length > maximum) throw new Faux(`${maximum} au plus`);
    return valeur;
  }

  /** Le nom affiché, ou null s'il est absent ou vide. */
  function lireNom(valeur) {
    if (valeur === null || valeur === undefined) return null;
    if (typeof valeur !== "string") throw new Faux("nom illisible");
    const nom = valeur.replace(/[\u00a0\u202f]/g, " ").replace(/^ +| +$/g, "");
    if ([...nom].length > NOM_MAX || /[\p{C}\p{Z}]/u.test(nom.replaceAll(" ", "")))
      throw new Faux(`nom illisible (${NOM_MAX} caractères au plus)`);
    return nom || null;
  }

  function motsInconnus(element, connus, signaler, quoi) {
    if (Object.keys(element).some(mot => !connus.includes(mot)))
      signaler(`${quoi} : mot inconnu ignoré (mots possibles : ${connus.join(" et ")})`);
  }

  function lirePlaylists(valeur, signaler) {
    const vues = new Map();
    liste(valeur, PLAYLISTS_MAX).forEach((playlist, i) => {
      const objet = estObjet(playlist), adresse = objet ? playlist.adresse : playlist;
      if (typeof adresse !== "string" || !FORME_PLAYLIST.test(adresse))
        throw new Faux(`adresse n° ${i + 1} : la forme attendue est spotify:playlist: suivi de 22 lettres et chiffres`);
      if (objet) motsInconnus(playlist, ["adresse", "nom"], signaler, `playlist n° ${i + 1}`);
      if (vues.has(adresse)) return;
      let nom = null;
      try {
        nom = lireNom(objet ? playlist.nom : null);
      } catch (e) {
        if (!(e instanceof Faux)) throw e;
        signaler(`playlist n° ${i + 1} : ${e.message} ; son nom de Spotify est affiché`);
      }
      vues.set(adresse, nom ? { adresse, nom } : adresse);
    });
    if (!vues.size) throw new Faux("la liste est vide");
    return [...vues.values()];
  }

  function lireFlux(adresse, i) {
    if (typeof adresse === "string" && FORME_HTTP.test(adresse))
      throw new Faux(`podcast n° ${i} : une adresse https:// est attendue`);
    if (typeof adresse !== "string" || adresse.length > FLUX_MAX || !FORME_FLUX.test(adresse))
      throw new Faux(`podcast n° ${i} : adresse de flux illisible`);
    return adresse;
  }

  function lirePodcasts(valeur, signaler) {
    const vus = new Map();
    liste(valeur, PODCASTS_MAX).forEach((podcast, k) => {
      const i = k + 1, objet = estObjet(podcast), flux = lireFlux(objet ? podcast.flux : podcast, i);
      let nom = null;
      if (objet) {
        try {
          nom = lireNom(podcast.nom);
        } catch (e) {
          throw e instanceof Faux ? new Faux(`podcast n° ${i} : ${e.message}`) : e;
        }
        motsInconnus(podcast, ["flux", "nom"], signaler, `podcast n° ${i}`);
      }
      if (!vus.has(flux)) vus.set(flux, nom ? { flux, nom } : flux);
    });
    return [...vus.values()];
  }

  /** Renvoie { bons, refuses } ; refuses : [{ reglage, raison }]. */
  function controler(donnees) {
    if (!estObjet(donnees))
      return { bons: {}, refuses: [{ reglage: "reglages.json", raison: "des réglages entre { et } sont attendus" }] };
    const bons = {}, refuses = [];
    for (const [cle, valeur] of Object.entries(donnees)) {
      if (!LISTES.includes(cle) && !Object.hasOwn(NOMBRES, cle)) {
        refuses.push({
          reglage: FORME_CLE.test(cle) ? cle : "(nom illisible)",
          raison: "ce réglage n'existe pas, ou ne se change pas depuis le dépôt",
        });
        continue;
      }
      const signaler = raison => refuses.push({ reglage: cle, raison });
      try {
        bons[cle] = cle === "playlists" ? lirePlaylists(valeur, signaler)
          : cle === "podcasts" ? lirePodcasts(valeur, signaler) : nombre(valeur, NOMBRES[cle]);
      } catch (e) {
        if (!(e instanceof Faux)) throw e;
        signaler(e.message);
      }
    }
    return { bons, refuses: refuses.slice(0, REFUS_MAX) };
  }

  // Ce que le parent colle

  const TYPES_SPOTIFY = {
    album: "un album", track: "un titre", artist: "un artiste", episode: "un épisode", show: "un podcast de Spotify",
    user: "un profil", collection: "les titres likés",
  };

  /** Un lien de partage Spotify, sous toutes ses formes -> { adresse } ou { erreur }. */
  function lienSpotify(texte) {
    const t = String(texte).trim();
    if (!t) return { erreur: "Colle d'abord le lien de la playlist." };
    const lien = /(?:^|[^a-z0-9.-])(?:https?:\/\/)?(?:open|play)\.spotify\.com\/(?:intl-[a-z-]+\/)?(?:embed\/)?(?:user\/[^/\s]+\/(?=playlist\/))?([a-z]+)(?:\/([A-Za-z0-9]*))?/gi;
    const code = /(?:^|[^a-z0-9])spotify:(?:user:[^:\s]+:(?=playlist:))?([a-z]+)(?::([A-Za-z0-9]*))?/gi;
    const trouves = [...t.matchAll(lien), ...t.matchAll(code)];
    const playlists = new Set(trouves.filter(m => m[1].toLowerCase() === "playlist").map(m => m[2] || ""));
    if (playlists.size > 1) return { erreur: "Il y a plusieurs liens. Colle-les un par un." };
    if (playlists.size === 1) {
      const adresse = "spotify:playlist:" + [...playlists][0];
      return FORME_PLAYLIST.test(adresse) ? { adresse }
        : { erreur: "Ce lien n'est pas entier. Copie-le de nouveau dans Spotify." };
    }
    if (/(?:spotify\.link|spotify\.app\.link|spoti\.fi)\//i.test(t))
      return { erreur: "Ce lien court ne dit pas quelle est la playlist. Ouvre-le dans un navigateur, puis copie l'adresse de la page." };
    if (trouves.length) {
      const type = TYPES_SPOTIFY[trouves[0][1].toLowerCase()];
      return { erreur: type ? `Ce lien mène à ${type}, pas à une playlist.` : "Ce lien ne mène pas à une playlist." };
    }
    return { erreur: "Ce n'est pas un lien de playlist Spotify. Dans Spotify : Partager, puis Copier le lien." };
  }

  /** Une adresse RSS -> { adresse, note } ou { erreur }. */
  function adressePodcast(texte) {
    let t = String(texte).trim(), note = null;
    if (!t) return { erreur: "Colle d'abord l'adresse RSS du podcast." };
    if (/^(?:https?:\/\/)?(?:[a-z0-9-]+\.)*(?:podcasts\.apple\.com|spotify\.com|spotify\.link|deezer\.com|radiofrance\.fr|youtube\.com|youtu\.be)(?:\/|$)/i.test(t))
      return { erreur: "C'est la page du podcast, pas son adresse RSS. Le lecteur a besoin de l'adresse RSS." };
    const avant = t;
    t = t.replace(/^(?:feed|podcast|pcast|itpc|rss):(?:\/\/)?(?=https?:\/\/)/i, "").replace(/^(?:feed|podcast|pcast|itpc|rss|http):\/\//i, "https://");
    if (!/^[a-z][a-z0-9+.-]*:/i.test(t) && /^[a-z0-9-]+(\.[a-z0-9-]+)+\//i.test(t)) t = "https://" + t;
    if (/^http:/i.test(avant) && t !== avant) note = "L'adresse commençait par http : le lecteur demande https, je l'ai changée.";
    if (controler({ podcasts: [t] }).refuses.length)
      return { erreur: "Ce n'est pas une adresse RSS. Elle commence par https:// et ne contient pas d'espace." };
    return { adresse: t, note };
  }

  /** Ce qui identifie un podcast (comme cle_flux dans lecteur/podcasts.py) ou une playlist. */
  const identite = adresse => String(adresse).replace(/^https?:\/\//i, "");
  /** La même chose sans ce qui suit « ? » : l'état du lecteur ne le donne pas. */
  const identiteCourte = adresse => identite(adresse).split("?")[0];

  // Ce que la page montre : { playlists: [{ adresse, nom, brut }], podcasts: [...], volume: 30... }

  /** Les éléments d'une liste, avec leur forme d'origine (brut), pour garder ce que le site ne connaît pas. */
  function elements(cle, bons, bruts) {
    const mot = ADRESSE[cle];
    const lire = x => estObjet(x) ? x[mot] : x;
    return bons.map(x => ({
      adresse: lire(x), nom: estObjet(x) ? x.nom || "" : "",
      brut: bruts ? bruts.find(b => lire(b) === lire(x)) ?? null : null,
    }));
  }

  /**
   * donnees : le contenu de reglages.json ({} s'il n'existe pas). appliques : les réglages que le lecteur
   * applique, d'après son état (ou null). Renvoie { valeurs, sources, refuses }.
   * sources : « fichier », « lecteur » (pas dans le fichier) ou « départ » (pas connu).
   */
  function valeursDe(donnees, appliques) {
    const lu = controler(donnees), duLecteur = controler(estObjet(appliques) ? sansPoints(appliques) : {}).bons;
    const valeurs = {}, sources = {};
    for (const cle of VUS) {
      const dansFichier = Object.hasOwn(lu.bons, cle);
      sources[cle] = dansFichier ? "fichier" : Object.hasOwn(duLecteur, cle) ? "lecteur" : "départ";
      if (LISTES.includes(cle))
        valeurs[cle] = dansFichier ? elements(cle, lu.bons[cle], donnees[cle])
          : cle === "podcasts" && estObjet(appliques) ? caches(elements(cle, duLecteur[cle] || [], null), appliques.podcasts)
            : elements(cle, duLecteur[cle] || [], null);
      else valeurs[cle] = dansFichier ? lu.bons[cle] : Object.hasOwn(duLecteur, cle) ? duLecteur[cle] : DEPART[cle];
    }
    return { valeurs, sources, refuses: lu.refuses };
  }

  // L'état écrit « ?… » à la fin d'une adresse de podcast qui contient un code personnel.
  const POINTS = "?…";
  function sansPoints(appliques) {
    const court = p => estObjet(p) ? { ...p, flux: court(p.flux) } : typeof p === "string" && p.endsWith(POINTS) ? p.slice(0, -POINTS.length) : p;
    return Array.isArray(appliques.podcasts) ? { ...appliques, podcasts: appliques.podcasts.map(court) } : appliques;
  }
  function caches(liste, podcasts) {
    const avecCode = new Set((Array.isArray(podcasts) ? podcasts : []).map(p => estObjet(p) ? p.flux : p)
      .filter(f => typeof f === "string" && f.endsWith(POINTS)).map(identiteCourte));
    return liste.map(x => avecCode.has(identiteCourte(x.adresse)) ? { ...x, incomplete: true } : x);
  }

  const resume = (cle, v) => LISTES.includes(cle) ? JSON.stringify(v.map(x => [x.adresse, x.nom])) : JSON.stringify(v);
  const egal = (cle, a, b) => resume(cle, a) === resume(cle, b);
  const copie = valeurs => JSON.parse(JSON.stringify(valeurs));

  /** Les réglages changés par rapport à la base. */
  const changes = (base, valeurs) => VUS.filter(cle => !egal(cle, base[cle], valeurs[cle]));

  /** Ce qui empêche d'enregistrer : { réglage: texte }, et { « playlists:adresse »: texte } pour un élément. */
  function erreurs(base, valeurs) {
    const resultat = {};
    for (const cle of changes(base, valeurs)) {
      if (LISTES.includes(cle)) {
        for (const x of valeurs[cle]) {
          if (x.incomplete) resultat[`${cle}:${x.adresse}`] = "Son adresse contient un code personnel, caché ici. Retire ce podcast, puis ajoute-le avec son adresse entière.";
          try {
            lireNom(x.nom);
          } catch {
            resultat[`${cle}:${x.adresse}`] = [...x.nom].length > NOM_MAX ? `Ce nom est trop long : ${NOM_MAX} caractères au plus.`
              : "Ce nom contient un caractère que le lecteur ne peut pas afficher.";
          }
        }
        if (cle === "playlists" && !valeurs[cle].length) resultat[cle] = "Il faut garder au moins une playlist.";
        const maximum = cle === "playlists" ? PLAYLISTS_MAX : PODCASTS_MAX;
        if (valeurs[cle].length > maximum) resultat[cle] = `${maximum} au plus.`;
      } else {
        const [minimum, maximum] = NOMBRES[cle];
        if (!Number.isInteger(valeurs[cle]) || valeurs[cle] < minimum || valeurs[cle] > maximum)
          resultat[cle] = `Un nombre de ${minimum} à ${maximum}.`;
      }
    }
    return resultat;
  }

  // Écriture de reglages.json

  function brutDe(cle, x) {
    const mot = ADRESSE[cle], nom = lireNom(x.nom), objet = estObjet(x.brut);
    let ancien = null;
    try {
      ancien = objet ? lireNom(x.brut.nom) : null;
    } catch { /* nom faux dans le fichier : il compte comme absent */ }
    if (x.brut && ancien === nom) return x.brut;                // pas changé : gardé tel quel
    if (!objet) return nom ? { [mot]: x.adresse, nom } : x.adresse;
    const neuf = { ...x.brut };
    if (nom) neuf.nom = nom;
    else delete neuf.nom;
    return Object.keys(neuf).length === 1 ? x.adresse : neuf;
  }

  function enLigne(v) {
    if (Array.isArray(v)) return "[" + v.map(enLigne).join(", ") + "]";
    if (estObjet(v)) return "{" + Object.entries(v).map(([k, x]) => `${JSON.stringify(k)}: ${enLigne(x)}`).join(", ") + "}";
    return JSON.stringify(v);
  }

  /** Le nouveau reglages.json : seulement les réglages changés sont remplacés, tout le reste est gardé. */
  function ecrire(donnees, base, valeurs) {
    const neuf = estObjet(donnees) ? { ...donnees } : {}, cles = changes(base, valeurs);
    for (const cle of cles) neuf[cle] = LISTES.includes(cle) ? valeurs[cle].map(x => brutDe(cle, x)) : valeurs[cle];
    const lignes = Object.entries(neuf).map(([cle, v]) => `  ${JSON.stringify(cle)}: ` + (Array.isArray(v) && v.length
      ? "[\n" + v.map(x => "    " + enLigne(x)).join(",\n") + "\n  ]" : enLigne(v)));
    const texte = lignes.length ? "{\n" + lignes.join(",\n") + "\n}\n" : "{}\n";
    const bons = controler(JSON.parse(texte)).bons;             // jamais un réglage que le lecteur refuserait
    if (cles.some(cle => !Object.hasOwn(bons, cle))) throw new Error("réglage refusé par le contrôle");
    return texte;
  }

  // Deux parents en même temps

  /**
   * Réunit deux listes changées à partir de la même base. Renvoie la liste avec le travail des deux,
   * ou null s'ils se contredisent (même élément renommé, ou retiré et renommé, ou deux ordres différents).
   */
  function reunir(base, moi, autre) {
    const index = l => new Map(l.map(x => [identite(x.adresse), x]));
    const b = index(base), m = index(moi), a = index(autre);
    const nom = (l, k) => l.get(k)?.nom, garde = new Map();
    for (const k of new Set([...a.keys(), ...m.keys()])) {
      if (!b.has(k)) {
        if (m.has(k) && a.has(k) && nom(m, k) !== nom(a, k)) return null;
        garde.set(k, a.get(k) || m.get(k));
        continue;
      }
      const renommeMoi = m.has(k) && nom(m, k) !== nom(b, k), renommeAutre = a.has(k) && nom(a, k) !== nom(b, k);
      if (!m.has(k) || !a.has(k)) {
        if (renommeMoi || renommeAutre) return null;            // retiré par l'un, renommé par l'autre
        continue;
      }
      if (renommeMoi && renommeAutre && nom(m, k) !== nom(a, k)) return null;
      garde.set(k, renommeMoi ? { ...a.get(k), nom: nom(m, k) } : a.get(k));
    }
    const ordre = (l, dans) => [...l.keys()].filter(k => dans.has(k)).join("\n");
    const deplace = l => ordre(l, b) !== ordre(new Map([...b].filter(([k]) => l.has(k))), b);
    const dMoi = deplace(m), dAutre = deplace(a);
    const memes = new Map([...m].filter(([k]) => a.has(k)));
    if (dMoi && dAutre && ordre(m, memes) !== ordre(a, memes)) return null;
    // L'ordre de celui qui a déplacé ; les ajouts de l'autre restent après le même voisin.
    const [premier, second] = dMoi && !dAutre ? [m, a] : [a, m];
    const cles = [...premier.keys()].filter(k => garde.has(k));
    let avant = null;
    for (const k of second.keys()) {
      if (garde.has(k) && !cles.includes(k)) cles.splice(avant === null ? 0 : cles.indexOf(avant) + 1, 0, k);
      if (cles.includes(k)) avant = k;
    }
    return cles.map(k => garde.get(k));
  }

  /**
   * base, moi, autre : trois jeux de valeurs. Renvoie { valeurs, choix, autres } :
   * valeurs : ce qui se réunit sans question ; autres : réglages changés seulement par l'autre ;
   * choix : [{ cle, moi, autre, deux }], réglages changés par les deux (deux : null s'ils se contredisent).
   */
  function comparer(base, moi, autre) {
    const valeurs = copie(autre), choix = [], autres = [];
    for (const cle of VUS) {
      const m = !egal(cle, base[cle], moi[cle]), a = !egal(cle, base[cle], autre[cle]);
      if (m && a && !egal(cle, moi[cle], autre[cle])) {
        const deux = LISTES.includes(cle) ? reunir(base[cle], moi[cle], autre[cle]) : null;
        const possible = deux && deux.length <= (cle === "playlists" ? PLAYLISTS_MAX : PODCASTS_MAX) && (deux.length || cle === "podcasts");
        choix.push({ cle, moi: LISTES.includes(cle) ? reprendreBruts(moi[cle], autre[cle]) : moi[cle], autre: autre[cle], deux: possible ? deux : null });
      }
      else if (m) valeurs[cle] = LISTES.includes(cle) ? reprendreBruts(moi[cle], autre[cle]) : moi[cle];
      else if (a) autres.push(cle);
    }
    return { valeurs, choix, autres };
  }

  /** Garde les formes d'origine du fichier le plus récent. */
  const reprendreBruts = (liste, recente) => liste.map(x => {
    const r = recente.find(y => y.adresse === x.adresse);
    return r ? { ...x, brut: r.brut } : x;
  });

  /** Ce qui a changé entre deux valeurs d'un réglage, en phrases courtes. nommer(cle, élément) -> texte. */
  function decrire(cle, avant, apres, nommer) {
    if (!LISTES.includes(cle)) return [`${NOMS_REGLAGES[cle]} : ${avant} devient ${apres}`];
    const phrases = [], index = l => new Map(l.map(x => [identite(x.adresse), x])), a = index(avant), b = index(apres);
    for (const [k, x] of b) if (!a.has(k)) phrases.push(`« ${nommer(cle, x)} » ajouté${cle === "playlists" ? "e" : ""}`);
    for (const [k, x] of a) if (!b.has(k)) phrases.push(`« ${nommer(cle, x)} » retiré${cle === "playlists" ? "e" : ""}`);
    for (const [k, x] of b)
      if (a.has(k) && a.get(k).nom !== x.nom)
        phrases.push(x.nom ? `« ${nommer(cle, a.get(k))} » devient « ${x.nom} »` : `« ${a.get(k).nom} » reprend son nom d'origine`);
    const communs = (l, autre) => [...l.keys()].filter(k => autre.has(k)).join("\n");
    if (communs(a, b) !== communs(b, a)) phrases.push(`ordre des ${cle} changé`);
    return phrases;
  }

  // Reçu ou non

  const reglageCourt = (cle, v) => cle === "podcasts" ? JSON.stringify(v.map(p => estObjet(p) ? [identiteCourte(p.flux), p.nom] : [identiteCourte(p)]))
    : JSON.stringify(v);

  /**
   * Pour chaque réglage du fichier : { cle: { suivi: « reçu », « attente » ou « refusé », raison } }.
   * sha : la version du fichier dans le dépôt ; etat : l'état du lecteur, ou null.
   */
  function suivre(donnees, sha, etat) {
    const resultat = {}, { bons, refuses } = controler(donnees);
    const du = estObjet(etat?.reglages) ? etat.reglages : null;
    const memeVersion = du !== null && typeof du.version === "string" && du.version === sha;
    const dits = Array.isArray(du?.refuses) ? du.refuses.filter(estObjet) : [];
    const raisonLecteur = cle => memeVersion ? dits.find(r => r.reglage === cle)?.raison : undefined;
    for (const cle of VUS) {
      if (!estObjet(donnees) || !Object.hasOwn(donnees, cle)) continue;
      const raison = refuses.find(r => r.reglage === cle)?.raison ?? raisonLecteur(cle);
      if (!Object.hasOwn(bons, cle)) {
        resultat[cle] = { suivi: "refusé", raison: String(raison) };
        continue;
      }
      const applique = estObjet(du?.appliques) ? du.appliques[cle] : undefined;
      let recu = false;
      try {
        recu = applique !== undefined && reglageCourt(cle, bons[cle]) === reglageCourt(cle, applique);
      } catch { /* état illisible : pas reçu */ }
      resultat[cle] = recu ? { suivi: "reçu", raison: raison === undefined ? null : String(raison) }
        : raisonLecteur(cle) !== undefined ? { suivi: "refusé", raison: String(raisonLecteur(cle)) } : { suivi: "attente", raison: null };
    }
    return resultat;
  }

  return {
    NOM_MAX, PLAYLISTS_MAX, PODCASTS_MAX, NOMBRES, DEPART, LISTES, VUS, NOMS_REGLAGES,
    controler, lienSpotify, adressePodcast, identite, identiteCourte, valeursDe, changes, erreurs, ecrire, reunir, comparer,
    decrire, suivre, copie, egal, estObjet, reprendreBruts,
  };
})();

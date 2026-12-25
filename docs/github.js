"use strict";

// Accès au dépôt privé. La clé part seulement vers api.github.com, dans l'en-tête prévu : jamais dans
// une adresse, un message ou une erreur. Le site écrit seulement reglages.json, sur la branche main.
globalThis.GitHub = (() => {
  const API = "https://api.github.com";
  const REGLAGES = "reglages.json", ETATS = ["etat-lecteur.json", "etat-simulateur.json"];
  const DELAI = 15000, TAILLE_MAX = 512 * 1024, LECTURES = 6;
  const FORME_CLE = /^github_pat_[A-Za-z0-9_]{20,240}$/;
  const FORME_COMMIT = /^[0-9a-f]{40}$/;
  const FORME_DEPOT = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\/[A-Za-z0-9._-]{1,100}$/;

  /** type : cle, depot, public, droit, attente, reseau, conflit ou reponse. Le texte est toujours à nous. */
  class Probleme extends Error {
    constructor(type, texte) {
      super(texte);
      this.type = type;
    }
  }

  const TEXTES = {
    cle: "GitHub refuse cette clé : mal copiée, supprimée ou expirée.",
    depot: "Dépôt introuvable avec cette clé. Vérifie son adresse, et que ce dépôt est choisi dans « Only select repositories ».",
    public: "Ce dépôt est public : tout le monde peut le lire. Choisis le dépôt privé.",
    droit: "Cette clé n'a pas assez de droits. Il faut « Contents : Read and write ».",
    attente: "GitHub demande d'attendre. Recommence dans quelques minutes.",
    reseau: "GitHub ne répond pas. Vérifie la connexion à Internet, puis recommence.",
    conflit: "Les réglages ont changé entre-temps.",
    reponse: "GitHub a donné une réponse inattendue. Recommence plus tard.",
  };
  const probleme = type => new Probleme(type, TEXTES[type]);

  /** « compte/nom », même si l'adresse vient de la barre du navigateur. null si elle est fausse. */
  function adresseDepot(texte) {
    const t = String(texte).trim().replace(/^(?:https?:\/\/)?(?:www\.)?github\.com\//i, "").replace(/[?#].*$/, "")
      .replace(/^([^/]+\/[^/]+)\/.*$/, "$1").replace(/(?:\.git)?\/?$/, "");
    return FORME_DEPOT.test(t) && !/\/\.{1,2}$/.test(t) ? t : null;
  }

  /** L'état dans un fichier lu, ou null s'il est absent ou illisible. */
  function enEtat(lu) {
    try {
      const etat = JSON.parse(lu.texte);
      return etat !== null && typeof etat === "object" && !Array.isArray(etat) ? etat : null;
    } catch {
      return null;
    }
  }

  class Depot {
    #cle;
    #versions = new Map();      // anciennes versions déjà lues : elles ne changent jamais

    constructor(nom, cle) {
      if (!FORME_DEPOT.test(nom) || !FORME_CLE.test(cle)) throw probleme("cle");
      this.nom = nom;
      this.#cle = cle;
    }

    async #demander(methode, chemin, corps) {
      let r, texte;
      try {
        r = await fetch(`${API}/repos/${this.nom}${chemin}`, {
          method: methode,
          headers: {
            "Accept": "application/vnd.github+json", "Authorization": "Bearer " + this.#cle, "X-GitHub-Api-Version": "2022-11-28",
            ...(corps ? { "Content-Type": "application/json" } : {}),
          },
          body: corps ? JSON.stringify(corps) : undefined,
          cache: "no-store", credentials: "omit", redirect: "manual", referrerPolicy: "no-referrer",
          signal: AbortSignal.timeout(DELAI),
        });
        if (r.type === "opaqueredirect") throw probleme("depot");       // dépôt renommé : jamais suivi
        texte = await r.text();
      } catch (e) {
        throw e instanceof Probleme ? e : probleme("reseau");           // le détail n'est jamais montré
      }
      if (r.status === 401) throw probleme("cle");
      if (r.status === 429 || (r.status === 403 && (r.headers.get("x-ratelimit-remaining") === "0" || r.headers.has("retry-after"))))
        throw probleme("attente");
      if (r.status === 403) throw probleme("droit");
      if (r.status === 404) return null;
      if (methode === "PUT" && (r.status === 409 || r.status === 422)) throw probleme("conflit");
      if (r.status >= 500) throw probleme("reseau");
      if (!r.ok || texte.length > TAILLE_MAX * 2) throw probleme("reponse");
      try {
        return JSON.parse(texte);
      } catch {
        throw probleme("reponse");
      }
    }

    /** Refuse un dépôt introuvable ou public. */
    async verifier() {
      const infos = await this.#demander("GET", "");
      if (infos === null) throw probleme("depot");
      if (infos.private !== true) throw probleme("public");
    }

    /** Renvoie { texte, sha }, ou null si le fichier n'existe pas. texte : null si ce n'est pas du texte. */
    async #lire(fichier, branche) {
      const r = await this.#demander("GET", `/contents/${fichier}?ref=${branche}`);
      if (r === null) return null;
      if (typeof r.sha !== "string" || typeof r.content !== "string" || r.encoding !== "base64") throw probleme("reponse");
      let texte = null;
      try {
        const octets = Uint8Array.from(atob(r.content.replace(/\s/g, "")), c => c.charCodeAt(0));
        texte = new TextDecoder("utf-8", { fatal: true }).decode(octets);
      } catch { /* pas du texte : fichier abîmé */ }
      return { texte, sha: r.sha };
    }

    lireReglages() {
      return this.#lire(REGLAGES, "main");
    }

    /** Les changements d'un fichier, du plus récent au plus ancien : [{ commit, date }]. La date est celle de GitHub. */
    async #historique(fichier, branche, bornes) {
      const r = await this.#demander("GET", "/commits?" + new URLSearchParams({ sha: branche, path: fichier, ...bornes }));
      if (r === null) return [];
      if (!Array.isArray(r)) throw probleme("reponse");
      return r.map(c => ({ commit: c?.sha, date: new Date(c?.commit?.committer?.date ?? NaN) }))
        .filter(c => FORME_COMMIT.test(c.commit) && !Number.isNaN(c.date.getTime()));
    }

    /** Un fichier tel qu'il était dans ce commit : { texte, sha }, ou null. */
    async #ancien(fichier, commit) {
      const nom = `${fichier} ${commit}`;
      if (!this.#versions.has(nom)) this.#versions.set(nom, await this.#lire(fichier, commit));
      return this.#versions.get(nom);
    }

    /**
     * reglages.json depuis cette date, du plus ancien au plus récent, avec la version d'avant pour comparer :
     * [{ date, texte, sha, avant }]. Au plus les 100 derniers changements.
     */
    async anciensReglages(depuis) {
      const recents = await this.#historique(REGLAGES, "main", { since: depuis.toISOString(), per_page: 100 });
      const avant = recents.length < 100 ? await this.#historique(REGLAGES, "main", { until: depuis.toISOString(), per_page: 1 }) : [];
      const versions = [...avant.map(c => ({ ...c, avant: true })), ...recents.map(c => ({ ...c, avant: false })).reverse()];
      for (let i = 0; i < versions.length; i += LECTURES)       // quelques demandes à la fois
        await Promise.all(versions.slice(i, i + LECTURES).map(async v => Object.assign(v, await this.#ancien(REGLAGES, v.commit) ?? { texte: null, sha: null })));
      return versions;
    }

    /** Le dernier état déposé avant cette date, ou null. */
    async etatAvant(date) {
      for (const fichier of ETATS) {
        const [dernier] = await this.#historique(fichier, "etat", { until: date.toISOString(), per_page: 1 });
        const etat = dernier && enEtat(await this.#ancien(fichier, dernier.commit));
        if (etat) return etat;
      }
      return null;
    }

    /** L'état du lecteur, sinon celui du simulateur, sinon null. */
    async lireEtat() {
      const dossier = await this.#demander("GET", "/contents/?ref=etat");
      const presents = Array.isArray(dossier) ? dossier.map(f => f?.name) : [];
      for (const fichier of ETATS.filter(f => presents.includes(f))) {
        const etat = enEtat(await this.#lire(fichier, "etat"));
        if (etat) return { etat, simulateur: fichier !== ETATS[0] };
      }
      return null;
    }

    /** sha : la version lue juste avant (null si le fichier n'existe pas). Renvoie la nouvelle version. */
    async ecrireReglages(texte, sha) {
      const octets = new TextEncoder().encode(texte);
      let binaire = "";
      for (const o of octets) binaire += String.fromCharCode(o);
      const r = await this.#demander("PUT", `/contents/${REGLAGES}`, {
        message: "Réglages changés depuis le site", content: btoa(binaire), branch: "main", ...(sha ? { sha } : {}),
      });
      if (r === null) throw probleme("droit");
      if (typeof r.content?.sha !== "string") throw probleme("reponse");
      return r.content.sha;
    }
  }

  return { Depot, Probleme, adresseDepot, FORME_CLE };
})();

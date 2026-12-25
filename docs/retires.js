"use strict";

// « Retirés récemment » : les playlists et les podcasts retirés depuis 30 jours. La liste n'est écrite nulle
// part : elle vient de l'historique de reglages.json, que GitHub garde. Elle est donc la même pour les deux
// parents, elle voit aussi un retrait fait à la main dans GitHub, et le fichier du lecteur ne change pas.
globalThis.Retires = (() => {
  const { LISTES, valeursDe, identite, identiteCourte, estObjet } = Regles, { texteCourt } = Outils;
  const GARDES = 30;            // jours, comme les fichiers d'un podcast retiré (lecteur/podcasts.py)

  /** Les deux listes d'une version du fichier ; null pour une liste absente ou fausse : le lecteur l'ignore aussi. */
  function listes(texte) {
    let donnees;
    try {
      donnees = JSON.parse(texte);
    } catch { /* fichier abîmé : ignoré */ }
    const { valeurs, sources } = valeursDe(estObjet(donnees) ? donnees : {}, null);
    return Object.fromEntries(LISTES.map(cle => [cle, sources[cle] === "fichier" ? valeurs[cle] : null]));
  }

  /**
   * versions : [{ date, listes }], de la plus ancienne à la plus récente. depart : { cle: liste }, ce que le lecteur
   * avait avant la première liste écrite dans le fichier. Renvoie [{ cle, date, adresse, nom, brut }], du plus récent
   * au plus ancien. Un élément remis n'y est plus.
   */
  function calculer(versions, depart = {}) {
    const resultat = [];
    for (const cle of LISTES) {
      const sortis = new Map();
      let avant = depart[cle] ?? null;
      for (const { date, listes } of versions) {
        const liste = listes[cle];
        if (!liste) continue;
        const presents = new Set(liste.map(x => identite(x.adresse)));
        for (const x of avant || []) if (!presents.has(identite(x.adresse))) sortis.set(identite(x.adresse), { cle, date, ...x });
        for (const k of presents) sortis.delete(k);
        avant = liste;
      }
      resultat.push(...sortis.values());
    }
    return resultat.sort((a, b) => b.date - a.date);
  }

  /** Lit l'historique. Renvoie { liste, noms } ; noms : identité -> nom d'origine, d'après les anciens états du lecteur. */
  async function lire(depot, fichier, maintenant) {
    const versions = (await depot.anciensReglages(new Date(maintenant - GARDES * 86400000))).map(v => ({ ...v, listes: listes(v.texte) }));
    // Le dernier changement n'est pas toujours tout de suite dans l'historique.
    if (versions.at(-1)?.sha !== fichier.sha) versions.push({ date: maintenant, sha: fichier.sha, listes: listes(JSON.stringify(fichier.donnees)) });

    const etats = new Map();
    const etatAvant = async date => {
      if (!etats.has(date.getTime())) etats.set(date.getTime(), await depot.etatAvant(date));
      return etats.get(date.getTime());
    };
    // Première liste écrite dans le fichier : ce qu'elle a retiré était seulement dans les réglages du lecteur.
    const depart = {};
    for (const cle of LISTES) {
      const premiere = versions.find(v => v.listes[cle]);
      if (!premiere || premiere.avant) continue;
      const etat = await etatAvant(premiere.date);
      depart[cle] = valeursDe({}, estObjet(etat?.reglages) ? etat.reglages.appliques : null).valeurs[cle];
    }
    const liste = calculer(versions, depart), noms = new Map();
    for (const x of liste.filter(x => !x.nom)) {
      const contenu = (await etatAvant(x.date))?.contenu?.[x.cle], mot = x.cle === "playlists" ? "adresse" : "flux";
      const vu = Array.isArray(contenu) ? contenu.find(y => estObjet(y) && identiteCourte(y[mot]) === identiteCourte(x.adresse)) : null;
      if (texteCourt(vu?.nom)) noms.set(identite(x.adresse), texteCourt(vu.nom));
    }
    return { liste, noms };
  }

  return { GARDES, listes, calculer, lire };
})();

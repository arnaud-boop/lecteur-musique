"use strict";

// Petits outils de la page. Tout texte venu du dépôt, de Spotify ou d'un podcast passe par el(), donc par
// textContent : jamais comme du HTML.
globalThis.Outils = (() => {
  /** el("p", { class: "doux", onclick: f }, "texte", autreElement) */
  function el(balise, attributs, ...enfants) {
    const e = document.createElement(balise);
    for (const [nom, valeur] of Object.entries(attributs || {})) {
      if (valeur === null || valeur === undefined || valeur === false) continue;
      if (nom.startsWith("on")) e.addEventListener(nom.slice(2), valeur);
      else if (nom === "value" || nom === "checked" || nom === "disabled") e[nom] = valeur;
      else e.setAttribute(nom, valeur === true ? "" : valeur);
    }
    e.append(...enfants.flat().filter(x => x !== null && x !== undefined && x !== false).map(x => typeof x === "string" ? insecable(x) : x));
    return e;
  }
  /** Pas de retour à la ligne avant « », : ; ? ! » ni après « « ». */
  const insecable = texte => texte.replace(/« /g, "«\u00a0").replace(/ ([»:;?!])/g, "\u00a0$1");
  const bouton = (texte, onclick, attributs) => el("button", { type: "button", onclick, ...attributs }, texte);
  const texteCourt = (x, longueur = 200) => typeof x === "string" ? x.slice(0, longueur) : "";
  const majuscule = texte => texte && texte[0].toUpperCase() + texte.slice(1);
  /** « a », « a et b », « a, b et c ». */
  const enumerer = l => l.length > 1 ? `${l.slice(0, -1).join(", ")} et ${l.at(-1)}` : l.join("");
  const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? "s" : ""}`;

  /** « 2026-12-24T10:05:00+01:00 », « 2026-12-24T10:05 », « 2026-12-24 » ou une Date -> une Date, ou null. */
  function moment(x) {
    if (typeof x === "string") x = /^\d{4}-\d\d-\d\d$/.test(x) ? new Date(x + "T12:00") : /^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(x) ? new Date(x) : null;
    return x instanceof Date && !Number.isNaN(x.getTime()) ? x : null;
  }
  /** Le nombre de jours du calendrier de a jusqu'à b. */
  const jours = (a, b) => {
    const midi = x => new Date(x.getFullYear(), x.getMonth(), x.getDate(), 12).getTime();
    return Math.round((midi(b) - midi(a)) / 86400000);
  };
  const jourSimple = x => moment(x)?.toLocaleDateString("fr-FR") ?? "date inconnue";
  function dateSimple(x) {
    const d = moment(x);
    if (!d) return "date inconnue";
    const heure = d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }), ecart = jours(d, new Date());
    return (ecart === 0 ? "aujourd'hui" : ecart === 1 ? "hier" : "le " + jourSimple(d)) + " à " + heure;
  }

  return { el, bouton, texteCourt, majuscule, enumerer, pluriel, moment, jours, jourSimple, dateSimple };
})();

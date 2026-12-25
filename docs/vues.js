"use strict";

// Les onglets qui montrent sans rien changer : Maintenant, Écoute et Santé.
globalThis.Vues = (() => {
  const { el, bouton, majuscule, dateSimple, jourSimple, enumerer } = Outils;
  const COURT = 5;              // au-delà, une liste se déplie avec un bouton
  const PASTILLES = {
    lecture: ["recu", "En lecture"], pause: ["attente", "En pause"], arret: ["neutre", "Rien en cours"],
    veille: ["neutre", "En veille"], silence: ["refuse", "Éteint ou sans Internet"],
  };
  const SIGNAUX = { passe: "Passé", complete: "Écouté en entier", reecoute: "Réécouté" };

  const doux = (...x) => el("p", { class: "doux" }, ...x);
  const carte = (titre, pastille, ...suite) => el("section", { class: "carte" },
    el("div", { class: "tete" }, el("h2", {}, titre), pastille && el("span", { class: "suivi " + pastille[0] }, pastille[1])), ...suite);
  const nouvelles = lecteur => `Dernières nouvelles : ${dateSimple(lecteur.etat.date)}${lecteur.simulateur ? " (Simulateur)" : ""}.`;
  const muet = titre => [carte(titre, null, doux("Le lecteur n'a encore rien envoyé."))];

  /** ctx : { lu, aujourdhui, deplies, basculer, nommer } */
  function maintenant(lecteur, ctx) {
    if (!lecteur) return muet("Maintenant");
    const { etat } = lecteur, situation = Etat.situation(etat, ctx.lu), titre = Etat.titreEnCours(etat), volume = Etat.volume(etat);
    const veille = situation === "veille", silence = situation === "silence", alertes = Etat.alertes(etat, ctx.aujourdhui);
    return [carte("Maintenant", PASTILLES[situation],
      silence && el("p", {}, "Pas de nouvelles depuis longtemps, et il n'était pas en veille."),
      !veille && titre && el("div", { class: "titre" }, silence && doux("Dernier titre connu"), titre.nom && el("b", {}, titre.nom), titre.playlist && doux(titre.playlist)),
      situation === "arret" && el("p", {}, "Allumé, sans musique."),
      !veille && !silence && volume !== null && el("p", {}, `Volume : ${volume} %`),
      doux(nouvelles(lecteur), " ", veille ? "Il n'envoie rien pendant la veille." : !silence && "Jusqu'à 5 minutes de retard.")),
    alertes.length > 0 && el("p", { class: "avis" }, `À regarder dans l'onglet Santé : ${alertes.join(" ; ")}.`)];
  }

  // Écoute

  const quoi = (x, ...suite) => el("div", { class: "quoi" }, el("b", {}, x.nom), ...suite.filter(Boolean).map(t => el("span", { class: "doux" }, t)));

  /** Une liste, courte d'abord. */
  function longue(cle, elements, ctx) {
    const tout = ctx.deplies.has(cle);
    return [el("ul", { class: "liste" }, (tout ? elements : elements.slice(0, COURT)).map(x => el("li", {}, x))),
      elements.length > COURT && bouton(tout ? "Montrer moins" : `Tout montrer (${elements.length})`, () => ctx.basculer(cle),
        { "aria-expanded": String(tout), "data-f": "montrer-" + cle })];
  }

  function suggestion(x) {
    const adresse = Etat.adresseSpotify(x.titre), passes = /^passé/i.test(x.raison) && x.jours.length > 0;
    return el("li", {}, quoi(x, x.playlist, x.raison && `Raison : ${x.raison}${passes ? ", " + enumerer(x.jours.map(j => "le " + jourSimple(j))) : ""}`,
      !adresse && (Etat.estFichier(x.titre) ? "Épisode de podcast ou fichier du lecteur : il n'est pas dans Spotify." : "Pas de lien vers Spotify pour ce titre.")),
    adresse && el("div", { class: "actions" }, el("a", { class: "bouton", href: adresse, target: "_blank", rel: "noopener noreferrer",
      "aria-label": `Ouvrir dans Spotify : ${x.nom}` }, "Ouvrir dans Spotify")));
  }

  function ecoute(lecteur, ctx) {
    if (!lecteur) return muet("Écoute");
    const { etat } = lecteur, suggestions = Etat.suggestions(etat), aime = Etat.avis(etat, "aime"), pas = Etat.avis(etat, "naime_pas"), signaux = Etat.signaux(etat);
    const date = x => x.moment && majuscule(dateSimple(x.moment));
    const avis = (cle, titre, l, vide) => carte(titre + (l.length ? ` (${l.length})` : ""), null,
      l.length ? longue(cle, l.map(x => quoi(x, x.playlist || "Plus dans ses playlists", date(x))), ctx) : doux(vide));
    return [
      carte("À retirer peut-être", null, doux("Le lecteur ne retire jamais rien tout seul. Pour retirer un titre : ouvre-le dans Spotify, puis enlève-le de la playlist là-bas."),
        suggestions.length ? el("ul", { class: "liste" }, suggestions.map(suggestion)) : el("p", {}, "Rien à retirer pour le moment.")),
      avis("coeurs", "Ses cœurs", aime, "Pas encore de cœur."),
      avis("tristes", "Ses visages tristes", pas, "Pas encore de visage triste."),
      carte("Ses derniers signaux", null, doux("Passé : elle a changé de titre elle-même, peu après le début."),
        signaux.length ? longue("signaux", signaux.map(x => quoi(x, [Object.hasOwn(SIGNAUX, x.signal) ? SIGNAUX[x.signal] : x.signal || "Signal inconnu", x.playlist].filter(Boolean).join(", "), date(x))), ctx)
          : doux("Pas encore de signal.")),
      doux(nouvelles(lecteur)),
    ];
  }

  // Santé

  function sante(lecteur, ctx) {
    if (!lecteur) return muet("Santé");
    const { etat } = lecteur, connecte = Etat.spotifyConnecte(etat), pannes = Etat.enPanne(etat), fin = Etat.finSoloist(etat, ctx.aujourdhui);
    const erreur = Etat.texte(etat.derniere_erreur?.texte), depuis = etat.derniere_erreur?.depuis, place = etat.place_libre_go;
    const code = /^([0-9a-f]{7,40})(?: (\d{4}-\d\d-\d\d))?$/.exec(Etat.texte(etat.versions?.lecteur)), soloist = Etat.texte(etat.versions?.soloist);
    const rang = (titre, ...x) => el("div", {}, el("dt", {}, titre), el("dd", {}, ...x));
    return [
      Etat.situation(etat, ctx.lu) === "silence" && el("p", { class: "avis" }, `Le lecteur est éteint ou sans Internet. Ces informations datent d'avant : ${dateSimple(etat.date)}.`),
      Etat.soloistPresse(fin) && el("p", { class: "avis grave" }, fin.reste < 0 ? `La version de Soloist est finie depuis le ${jourSimple(fin.fin)} : Spotify ne marche plus sur le lecteur.`
        : `La version de Soloist finit ${fin.reste === 0 ? "aujourd'hui" : `le ${jourSimple(fin.fin)}`}. Après, Spotify ne marchera plus sur le lecteur.`,
      " Il faut mettre Soloist à jour sur le lecteur. Les podcasts et les autres fichiers marchent toujours."),
      carte("Santé", null, el("dl", {},
        rang("Spotify", connecte === true ? "Connecté" : connecte === null ? "Pas encore connu" : el("span", { class: "erreur" }, etat.spotify.soloist === false ? "Pas connecté : Soloist ne répond pas" : "Pas connecté")),
        rang("Place libre", Number.isFinite(place) && place >= 0 ? `${place.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} Go` : "Pas connue"),
        rang("Dernière erreur", erreur ? `${majuscule(erreur)}, ${dateSimple(depuis)}` : "Aucune"),
        rang("Version du lecteur", code ? code[1].slice(0, 7) + (code[2] ? `, du ${jourSimple(code[2])}` : "") : Etat.texte(etat.versions?.lecteur) || "Pas connue"),
        rang("Version de Soloist", !soloist ? "Pas connue" : fin ? `${/\d+(?:\.\d+)+/.exec(soloist)?.[0] ?? soloist}, du ${jourSimple(fin.date)}. Elle finit le ${jourSimple(fin.fin)}.` : soloist)),
      doux(nouvelles(lecteur))),
      carte("Playlists et podcasts qui ne se chargent pas", null, pannes.length ? el("ul", { class: "liste" }, pannes.map(x => el("li", {}, el("div", { class: "quoi" },
        el("b", {}, ctx.nommer(x.cle, x)), el("span", { class: "erreur" }, majuscule(x.erreur)))))) : doux("Aucun problème connu.")),
    ];
  }

  return { maintenant, ecoute, sante, nouvelles };
})();

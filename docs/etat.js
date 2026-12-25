"use strict";

// L'état déposé par le lecteur, lu sans page ni réseau. Il peut venir d'une autre version du lecteur : un
// champ absent, vide ou inconnu ne donne jamais d'erreur, seulement moins d'informations.
globalThis.Etat = (() => {
  const { estObjet } = Regles, { texteCourt, moment, jours } = Outils;
  // Minutes sans nouvelles avant « silence ». Éveillé et connecté, le lecteur dépose son état au moins toutes les
  // 30 min (RAPPEL, lecteur/echange.py). Les 15 min de plus laissent passer un dépôt raté et les essais suivants.
  const SILENCE = 45;
  const DUREE_SOLOIST = 90, PREVENIR = 14;      // jours : une version de Soloist expire 90 jours après sa date

  const liste = x => Array.isArray(x) ? x.filter(estObjet) : [];
  const texte = x => texteCourt(x).trim();

  /**
   * « lecture », « pause », « arret » (allumé, aucun titre), « veille », « silence » (éteint ou sans Internet) ou
   * « inconnu ». lu : moment de la dernière lecture réussie par le site. On compte jusque-là : un téléphone sans
   * Internet ne dit rien sur le lecteur.
   */
  function situation(etat, lu) {
    if (etat.veille === true) return "veille";
    const date = moment(etat.date);
    if (date && lu && lu - date > SILENCE * 60000) return "silence";
    if (etat.lecture === null) return "arret";
    const mot = estObjet(etat.lecture) ? etat.lecture.etat : null;
    return mot === "lecture" || mot === "pause" ? mot : "inconnu";
  }

  /** { nom, playlist }, ou null. */
  function titreEnCours(etat) {
    const l = etat.lecture;
    return estObjet(l) && (texte(l.nom) || texte(l.playlist)) ? { nom: texte(l.nom), playlist: texte(l.playlist) } : null;
  }

  const volume = etat => Number.isFinite(etat.volume) && etat.volume >= 0 && etat.volume <= 100 ? Math.round(etat.volume) : null;

  /** L'adresse d'un titre dans Spotify, construite seulement avec un identifiant valide. null pour tout le reste. */
  function adresseSpotify(titre) {
    const m = typeof titre === "string" ? /^spotify:(track|episode):([A-Za-z0-9]{22})$/.exec(titre) : null;
    return m && `https://open.spotify.com/${m[1]}/${m[2]}`;
  }
  const estFichier = titre => typeof titre === "string" && titre.startsWith("local:");

  // Écoute : { titre, nom, playlist, ... }, avec des textes toujours utilisables

  const ligne = x => ({ titre: x.titre, nom: texte(x.nom) || "Titre sans nom", playlist: texte(x.playlist) });
  const suggestions = etat => liste(etat.suggestions).map(x => ({ ...ligne(x), raison: texte(x.raison),
    jours: Array.isArray(x.jours) ? x.jours.filter(j => moment(j)) : [] }));
  const avis = (etat, sorte) => liste(etat.avis).filter(x => x.avis === sorte).map(x => ({ ...ligne(x), moment: moment(x.moment) }));
  const signaux = etat => liste(etat.signaux).map(x => ({ ...ligne(x), signal: texte(x.signal), moment: moment(x.moment) }));

  // Santé

  /** true, false, ou null quand le lecteur ne le sait pas ou ne le dit pas. */
  const spotifyConnecte = etat => typeof etat.spotify?.connecte === "boolean" ? etat.spotify.connecte : null;

  /** Les playlists et les podcasts qui ne se chargent pas : [{ cle, adresse, nom, erreur }]. */
  const enPanne = etat => Regles.LISTES.flatMap(cle => liste(etat.contenu?.[cle]).filter(x => texte(x.erreur)).map(x => ({
    cle, adresse: texteCourt(x[cle === "playlists" ? "adresse" : "flux"], 1000), nom: texte(x.nom), erreur: texte(x.erreur),
  })));

  /** « soloist 2.1.1.7 build 1798005672 (20261223) » -> { date, fin, reste } (reste : jours), ou null sans date. */
  function finSoloist(etat, aujourdhui) {
    const m = /\((\d{4})(\d\d)(\d\d)\)/.exec(texte(etat.versions?.soloist));
    if (!m) return null;
    const [a, mois, j] = m.slice(1).map(Number), date = new Date(a, mois - 1, j, 12);
    if (date.getMonth() !== mois - 1 || date.getDate() !== j) return null;
    const fin = new Date(a, mois - 1, j + DUREE_SOLOIST, 12);
    return { date, fin, reste: jours(aujourdhui, fin) };
  }
  const soloistPresse = fin => fin !== null && fin.reste <= PREVENIR;

  /** Ce qui demande un geste des parents, en quelques mots chacun. */
  function alertes(etat, aujourdhui) {
    const n = enPanne(etat).length, fin = finSoloist(etat, aujourdhui);
    return [
      spotifyConnecte(etat) === false && "Spotify n'est pas connecté",
      n > 0 && (n > 1 ? `${n} playlists ou podcasts ne se chargent pas` : "une playlist ou un podcast ne se charge pas"),
      soloistPresse(fin) && (fin.reste < 0 ? "la version de Soloist est finie" : "la version de Soloist finit bientôt"),
    ].filter(Boolean);
  }

  return {
    situation, titreEnCours, volume, adresseSpotify, estFichier, suggestions, avis, signaux, spotifyConnecte,
    enPanne, finSoloist, soloistPresse, alertes, texte,
  };
})();

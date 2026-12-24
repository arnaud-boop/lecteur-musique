"use strict";

// Podcasts d'histoires proposés dans le site. Rien n'est ajouté d'avance : c'est un choix du parent.
//
// Pour en proposer un autre, ajouter un bloc ici, avec :
// - adresse : le flux RSS, en https, essayé avec le lecteur ;
// - autres : ses autres adresses connues (facultatif), pour le montrer « déjà ajouté » ;
// - texte : une ligne, avec nos mots.
// Adresses vérifiées le 24/12/2026.
globalThis.PODCASTS_PROPOSES = [
  {
    nom: "Bestioles",
    texte: "Un animal à découvrir à chaque épisode.",
    adresse: "https://radiofrance-podcast.net/podcast09/podcast_a80ecbd5-df3d-4c9d-bee7-4e3d9efc1974.xml",
    autres: ["https://radiofrance-podcast.net/podcast09/rss_22046.xml"],
  },
  {
    nom: "Une histoire et... Oli",
    texte: "Des histoires courtes, idéales avant de dormir.",
    adresse: "https://radiofrance-podcast.net/podcast09/rss_19721.xml",
    autres: ["https://radiofrance-podcast.net/podcast09/podcast_d555ed4e-dbe5-4908-912e-b3169f9ceede.xml"],
  },
  {
    nom: "Les Contes de la Maison Ronde",
    texte: "Des contes racontés en musique.",
    adresse: "https://radiofrance-podcast.net/podcast09/podcast_23f2bcb0-573c-4212-bfc4-28db078a0f44.xml",
    autres: [],
  },
  {
    nom: "Les Odyssées",
    texte: "Les grandes aventures de l'Histoire. Plutôt 7 à 12 ans.",
    adresse: "https://radiofrance-podcast.net/podcast09/podcast_c361798b-d6e3-4282-ba0a-ebb051b9e424.xml",
    autres: ["https://radiofrance-podcast.net/podcast09/rss_20108.xml"],
  },
];

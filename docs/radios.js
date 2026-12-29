"use strict";

// Radios proposées dans le site. Rien n'est ajouté d'avance : c'est un choix du parent.
//
// Pour en proposer une autre, ajouter un bloc ici, avec :
// - adresse : le direct, en https, essayé avec le lecteur. Pas de renvoi vers une autre adresse ;
// - autres : ses autres adresses connues (facultatif), pour ne plus la proposer si l'une d'elles est ajoutée ;
// - texte : une ligne, avec nos mots ;
// - debit : les Mo utilisés en une heure (96 kbit/s : 43 Mo).
// Adresse vérifiée le 29/12/2026.
globalThis.RADIOS_PROPOSEES = [
  {
    nom: "Mon petit France Inter",
    texte: "Des histoires et des émissions pour les enfants, en direct.",
    adresse: "https://icecast.radiofrance.fr/monpetitfranceinter-midfi.aac",
    autres: ["https://icecast.radiofrance.fr/monpetitfranceinter-midfi.mp3", "https://icecast.radiofrance.fr/monpetitfranceinter-hifi.aac"],
    debit: 43,
  },
];

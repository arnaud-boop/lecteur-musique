// Petit lecteur audio pour le simulateur sur Mac (AVFoundation, rien à installer).
// Lancé par joueur_local.py avec : osascript -l JavaScript joueur_mac.js
// Une commande JSON par ligne sur l'entrée, une réponse JSON par ligne en sortie.
ObjC.import('Foundation');
ObjC.import('AVFoundation');

function run() {
  const entree = $.NSFileHandle.fileHandleWithStandardInput;
  const sortie = $.NSFileHandle.fileHandleWithStandardOutput;
  const ecrire = o => sortie.writeData($(JSON.stringify(o) + '\n').dataUsingEncoding($.NSUTF8StringEncoding));
  let joueur = null;
  let tampon = '';
  while (true) {
    const donnees = entree.availableData;
    if (Number(donnees.length) === 0) break;  // le programme Python s'est arrêté
    tampon += $.NSString.alloc.initWithDataEncoding(donnees, $.NSUTF8StringEncoding).js;
    let i;
    while ((i = tampon.indexOf('\n')) >= 0) {
      const ligne = tampon.slice(0, i);
      tampon = tampon.slice(i + 1);
      let c;
      try { c = JSON.parse(ligne); } catch (e) { ecrire({erreur: 'json'}); continue; }
      try {
        if (c.c === 'ouvrir') {
          if (joueur) joueur.stop;
          joueur = $.AVAudioPlayer.alloc.initWithContentsOfURLError($.NSURL.fileURLWithPath(c.chemin), Ref());
          if (joueur.isNil()) { joueur = null; ecrire({erreur: 'ouverture'}); continue; }
          joueur.prepareToPlay;
          joueur.setVolume(c.volume === undefined ? 1 : c.volume);
          joueur.setCurrentTime(c.position || 0);
          ecrire({duree: Number(joueur.duration)});
        } else if (c.c === 'jouer') { if (joueur) joueur.play; ecrire({ok: true}); }
        else if (c.c === 'pause') { if (joueur) joueur.pause; ecrire({ok: true}); }
        else if (c.c === 'arreter') { if (joueur) joueur.stop; joueur = null; ecrire({ok: true}); }
        else if (c.c === 'aller') { if (joueur) joueur.setCurrentTime(c.position); ecrire({ok: true}); }
        else if (c.c === 'volume') { if (joueur) joueur.setVolume(c.volume); ecrire({ok: true}); }
        else if (c.c === 'etat') {
          ecrire(joueur ? {position: Number(joueur.currentTime), duree: Number(joueur.duration),
                           joue: Boolean(joueur.isPlaying)} : {vide: true});
        } else if (c.c === 'quitter') { if (joueur) joueur.stop; ecrire({ok: true}); return; }
        else ecrire({erreur: 'commande inconnue'});
      } catch (e) { ecrire({erreur: String(e)}); }
    }
  }
}

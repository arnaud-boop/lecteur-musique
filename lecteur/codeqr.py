"""Code QR, sans bibliothèque à installer.

`code_qr(texte)` renvoie une matrice carrée de booléens (True : module noir), sans la marge
blanche de 4 modules que le dessin doit ajouter. Textes de 106 octets au plus, correction
d'erreurs « M » (environ 15 % du code peut être abîmé).

Norme : ISO/IEC 18004, mode octets, versions 1 à 6.
"""

# Par version (1 à 6), niveau M : codes de correction par bloc, nombre de blocs, total de codes
CORRECTION = (10, 16, 26, 18, 24, 16)
BLOCS = (1, 1, 1, 2, 2, 4)
TOTAL = (26, 44, 70, 100, 134, 172)
MARGE = 4       # modules blancs à laisser autour du code


# Correction d'erreurs (Reed-Solomon dans GF(256))

def _multiplier(x, y):
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _diviseur(degre):
    resultat = [0] * (degre - 1) + [1]
    racine = 1
    for _ in range(degre):
        for j in range(degre):
            resultat[j] = _multiplier(resultat[j], racine)
            if j + 1 < degre:
                resultat[j] ^= resultat[j + 1]
        racine = _multiplier(racine, 2)
    return resultat


def _reste(donnees, diviseur):
    resultat = [0] * len(diviseur)
    for octet in donnees:
        facteur = octet ^ resultat.pop(0)
        resultat.append(0)
        for i, coef in enumerate(diviseur):
            resultat[i] ^= _multiplier(coef, facteur)
    return resultat


def _codes(octets, version):
    """Données et correction, entrelacées dans l'ordre où elles sont dessinées."""
    correction, blocs, total = CORRECTION[version - 1], BLOCS[version - 1], TOTAL[version - 1]
    capacite = total - correction * blocs
    bits = [0, 1, 0, 0] + [(len(octets) >> i) & 1 for i in range(7, -1, -1)]
    for octet in octets:
        bits += [(octet >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, capacite * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    donnees = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    for k in range(capacite - len(donnees)):
        donnees.append(0x11 if k % 2 else 0xEC)

    courts = blocs - total % blocs          # les premiers blocs peuvent avoir un code de moins
    longueur = total // blocs - correction
    diviseur, morceaux, debut = _diviseur(correction), [], 0
    for b in range(blocs):
        n = longueur + (0 if b < courts else 1)
        morceaux.append(donnees[debut:debut + n])
        debut += n
    corrections = [_reste(m, diviseur) for m in morceaux]
    resultat = [m[i] for i in range(longueur + 1) for m in morceaux if i < len(m)]
    return resultat + [c[i] for i in range(correction) for c in corrections]


# Dessin de la matrice

def _motifs(version):
    """Motifs fixes : repères des coins, alignement, pointillés. Renvoie (matrice, réservé)."""
    cote = 17 + 4 * version
    noir = [[False] * cote for _ in range(cote)]
    fixe = [[False] * cote for _ in range(cote)]

    def poser(x, y, valeur):
        if 0 <= x < cote and 0 <= y < cote:
            noir[y][x], fixe[y][x] = valeur, True

    for i in range(cote):
        poser(6, i, i % 2 == 0)
        poser(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (cote - 4, 3), (3, cote - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                poser(cx + dx, cy + dy, max(abs(dx), abs(dy)) not in (2, 4))
    if version > 1:
        c = cote - 7
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                poser(c + dx, c + dy, max(abs(dx), abs(dy)) != 1)
    for i in range(9):                      # place de l'information de format
        for x, y in ((8, i), (i, 8)):
            if not fixe[y][x]:
                poser(x, y, False)
    for i in range(8):
        poser(cote - 1 - i, 8, False)
        poser(8, cote - 1 - i, False)
    poser(8, cote - 8, True)
    return noir, fixe


def _format(noir, masque):
    cote = len(noir)
    donnees = masque                        # niveau M : 00, puis le numéro du masque
    reste = donnees
    for _ in range(10):
        reste = (reste << 1) ^ ((reste >> 9) * 0x537)
    bits = ((donnees << 10) | reste) ^ 0x5412

    def bit(i):
        return bool((bits >> i) & 1)
    for i in range(6):
        noir[i][8] = bit(i)
        noir[8][5 - i] = bit(9 + i)
    noir[7][8], noir[8][8], noir[8][7] = bit(6), bit(7), bit(8)
    for i in range(8):
        noir[8][cote - 1 - i] = bit(i)
    for i in range(8, 15):
        noir[cote - 15 + i][8] = bit(i)


MASQUES = (
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)


def _penalite(noir):
    """Note de lisibilité : la plus basse est la meilleure."""
    cote, total = len(noir), 0
    lignes = ["".join("1" if m else "0" for m in ligne) for ligne in noir]
    colonnes = ["".join(ligne[x] for ligne in lignes) for x in range(cote)]
    for suite in lignes + colonnes:
        longueur = 1
        for a, b in zip(suite, suite[1:] + "."):
            if a == b:
                longueur += 1
            else:
                total += longueur - 2 if longueur >= 5 else 0
                longueur = 1
        for motif in ("10111010000", "00001011101"):
            total += 40 * sum(suite.startswith(motif, i) for i in range(cote - 10))
    for y in range(cote - 1):
        for x in range(cote - 1):
            if noir[y][x] == noir[y][x + 1] == noir[y + 1][x] == noir[y + 1][x + 1]:
                total += 3
    noirs = sum(map(sum, noir)) * 100 / cote ** 2
    return total + 10 * int(abs(noirs - 50) / 5)


def code_qr(texte):
    octets = texte.encode("utf-8")
    for version in range(1, 7):
        if len(octets) <= TOTAL[version - 1] - CORRECTION[version - 1] * BLOCS[version - 1] - 2:
            break
    else:
        raise ValueError("texte trop long pour un code QR")
    codes = _codes(octets, version)
    motifs, fixe = _motifs(version)
    cote = len(motifs)

    i, bits = 0, [bool((c >> k) & 1) for c in codes for k in range(7, -1, -1)]
    for droite in range(cote - 1, 0, -2):   # deux colonnes à la fois, en serpentant
        droite -= droite <= 6
        monte = (droite + 1) & 2 == 0
        for pas in range(cote):
            y = cote - 1 - pas if monte else pas
            for x in (droite, droite - 1):
                if not fixe[y][x]:
                    motifs[y][x] = i < len(bits) and bits[i]
                    i += 1

    meilleur = None
    for masque, regle in enumerate(MASQUES):
        essai = [[m != (not fixe[y][x] and regle(x, y)) for x, m in enumerate(ligne)]
                 for y, ligne in enumerate(motifs)]
        _format(essai, masque)
        note = _penalite(essai)
        if meilleur is None or note < meilleur[0]:
            meilleur = (note, essai)
    return meilleur[1]


def texte_wifi(nom, mot_de_passe):
    """Texte d'un code QR qui connecte un téléphone à un Wi-Fi (WPA)."""
    def proteger(texte):
        return "".join("\\" + c if c in '\\;,:"' else c for c in texte)
    return f"WIFI:T:WPA;S:{proteger(nom)};P:{proteger(mot_de_passe)};;"

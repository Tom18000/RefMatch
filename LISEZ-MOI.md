# RefMatch v4 (version 4.0, factures + tickets + vérification avec le FEC) : mode d'emploi
La fenêtre affiche « RefMatch 4.0 ». Tout ce que fait la v3 est inchangé ; la v4 change uniquement la présentation (voir en bas).

RefMatch renomme les pièces d'un dossier (factures PDF, tickets scannés ou photographiés) avec la **PieceRef**
de leur écriture dans le FEC, pour que le logiciel comptable (ACD…) les lie automatiquement à l'import.

## Utilisation
1. Mettez dans un même dossier : le FEC (.txt ou .csv), toutes les pièces et `RefMatch.exe`.
   Pièces acceptées : PDF (texte ou scanné) et photos `.jpg .jpeg .png .tif .tiff .bmp .webp`.
2. Double-cliquez sur `RefMatch.exe`. Après quelques secondes de préparation, la fenêtre s'ouvre et analyse le dossier.
3. Vérifiez la liste :
   - **Certain** (vert) : montant TTC + au moins 2 indices parmi date, nom du tiers, PieceRef.
     Pour un ticket de caisse : le TOTAL payé (ligne TOTAL / MONTANT / NET A PAYER / CB) + la date exacte suffisent,
     car l'enseigne imprimée diffère souvent de la raison sociale du FEC. Coché par défaut.
   - **Probable** (orange) : montant + 1 indice. Non coché : cochez-le vous-même après vérification.
   - **Note de frais** (orange) : plusieurs tickets pour une seule écriture (voir plus bas). Non coché.
   - **Ambigu** (rouge) : deux écritures aussi plausibles l'une que l'autre. Jamais renommé : à traiter à la main.
   - **Aucun** (gris) : aucune écriture du FEC ne correspond, ou la photo est trop abîmée pour être lue.
4. **Survolez une ligne** : un aperçu montre la page et des zooms sur le montant, la date et le nom trouvés.
   Si une information n'a pas pu être localisée, l'aperçu le dit et montre la page entière.
5. Cliquez sur **Renommer la sélection**. Un journal est créé ; **Annuler le dernier renommage** remet les noms d'origine.
6. **Contrôle automatique** : juste après le renommage, RefMatch vérifie tout (voir ci-dessous).
7. **Ouvrir le rapport** : tableau détaillé (Excel) de toutes les correspondances.

Double-clic sur une ligne : ouvre la pièce. Réglages : `refmatch.ini` (créé au premier lancement dans le dossier).
Une photo garde son extension : `IMG_1234.jpg` devient `TCK-002.jpg`.

## Nouveau en v3 : « Pièces à vérifier »
Le bouton orange **Pièces à vérifier : N ▶** (en haut à droite), ou un **double-clic** sur une ligne incertaine,
ouvre une fenêtre en trois colonnes :
1. **À gauche** : toutes les pièces qui ne sont pas certaines (probables, ambiguës, sans correspondance), avec leur état.
2. **Au centre** : l'aperçu de la pièce ; la ligne du FEC sélectionnée y est encadrée (montant en vert, date en bleu, nom en violet).
3. **À droite** : **le FEC complet**, une ligne par écriture (PieceRef, journal, n°, date, tiers, TTC), trié avec les
   meilleures propositions en tête (vert : montant + date ou nom ; orange : montant seul) et les critères ✔ / · pour la pièce choisie.
   - **Recherche (Ctrl+F)**, à la frappe. Montant dans tous les formats : `45,5`, `45.50`, `1 234,56 €`, ou `45` pour 45,00 à 45,99.
     Date : `08/01/2026`, `8/1/26`, `2026-01-08`, `08/01` ou `01/2026`. Texte : tiers, PieceRef, n° d'écriture, libellé.
     Plusieurs mots se combinent : `esso 60` = ESSO et 60 €.
   - **Filtres** : journal, « Masquer les lignes qui ont déjà une pièce » (coché par défaut), « Achats / ventes seulement ».
   - **Relier la pièce à cette ligne ✔** (ou double-clic, ou Entrée) : la pièce passe en « Validé » (bleu) et se coche.
     Si la ligne était déjà reliée à une autre pièce, RefMatch demande avant de la lui retirer.
   - **Ignorer la pièce** : elle ne sera pas renommée.

Rien n'est renommé dans cette fenêtre. Fermez-la, puis **Renommer la sélection** : le contrôle de conformité suit,
et les pièces reliées à la main y sont marquées « rattachement validé à la main ».

## Tickets de restaurant, de carburant, de péage…
- Les photos et scans de tickets thermiques passent par une lecture renforcée (plusieurs versions retouchées de l'image :
  agrandie, contrastée, adoucie) uniquement quand la lecture normale ne trouve pas le montant et la date d'une écriture.
  Les factures classiques ne sont donc pas ralenties.
- Dates reconnues : `08/01/21`, `08-01-2026`, `08.01.2026`, `2026-01-08`, `VEN 07 AOU 2015`, `14 JANV 2026`… y compris
  les confusions typiques de l'impression par points (0 lu 6 ou G).
- **Deux tickets identiques** (même montant, même jour, même fournisseur, deux écritures) : ils sont interchangeables,
  RefMatch les attribue dans l'ordre au lieu de les bloquer en « ambigu ».
- **Note de frais** : quand une seule écriture regroupe plusieurs tickets, RefMatch cherche la seule combinaison de tickets
  dont les TOTAL additionnés font exactement le TTC de l'écriture, datés dans les 3 mois qui précèdent. Si vous la validez
  (case à cocher, les tickets se cochent ensemble), il **crée** `<PieceRef>.pdf` qui réunit les tickets (une page par ticket)
  et renomme les originaux `regroupe_<PieceRef>__<ancien nom>` (conservés, non modifiés). L'annulation remet les noms
  d'origine et met le PDF créé de côté sous le nom `annule_…` (RefMatch ne supprime jamais rien).

### Ce qui reste manuel (franchement)
- **Ticket trop abîmé** (encre thermique effacée, photo floue ou de très loin) : il sort en « Aucun » ou « Probable ».
  Rien n'est renommé à tort, mais il faut le rattacher à la main. Conseil : photo à plat, de près, bien éclairée.
- **Tickets dont seul le montant est lisible** : « Probable », à cocher après un coup d'œil à l'aperçu.
- **Plusieurs tickets de même montant le même jour chez des commerçants différents** dont le nom n'est pas lisible : « Ambigu ».
- **Note de frais** dont un ticket est illisible ou manque : la somme ne tombe pas juste, rien n'est proposé.
- Photos **HEIC** d'iPhone : non lues. Réglez l'appareil sur « Le plus compatible » (JPG) ou exportez en JPG.
- **ACD et les photos** : je n'ai pas pu vérifier qu'ACD accepte des pièces `.jpg` liées par leur nom. Si ce n'est pas le cas,
  scannez les tickets en PDF (application de scan du téléphone) : RefMatch les lit de la même façon.

### Résultats des tests (version 2.2)
- 20 et 30 factures de vos dossiers de test : toujours 20/20 et 30/30, aucune différence avec la 2.1.
- 2 vrais tickets (un restaurant, un plein de carburant) : rattachés, statut Certain.
- 12 tickets fictifs (restaurants, carburant, péage, photos JPG, mêmes montants, note de frais de 4 tickets) :
  tous justes sauf un ticket volontairement effacé (laissé en « Aucun ») ; note de frais retrouvée.
- 80 tickets aléatoires photographiés : nets 21/21, moyens 35/39, très abîmés 5/20 renommés d'office ;
  **aucun renommage faux**, les autres sont laissés à vérifier.
- Pièges : ticket absent du FEC, même montant chez un autre fournisseur à une autre date → jamais coché.

## Contrôle après renommage
Lancé automatiquement après **Renommer la sélection**, ou à tout moment avec le bouton **Contrôler**
(il porte sur le dernier journal de renommage). Pour chaque pièce renommée :
- **Présent** : le fichier existe bien sous son nouveau nom.
- **Nom exact** : le nom est exactement la PieceRef du FEC (majuscules comprises), sans suffixe.
- **Contenu** : le fichier est identique octet pour octet à l'original (empreinte SHA-256 prise avant renommage).
- **Montant / Date / Tiers** : la pièce est relue et doit encore correspondre à l'écriture.
- **Note de frais** : le PDF créé est présent et intact, il a une page par ticket, les tickets d'origine sont intacts
  et leurs montants additionnés font le TTC de l'écriture.

Contrôles globaux (**anomalies**) : deux pièces pour une même PieceRef (même avec des extensions différentes),
nom en `_2`, `_3`…, casse différente du FEC. Enfin, la liste des **factures du FEC sans pièce**.

Résultat : bandeau vert « tout est conforme » ou orange avec les lignes à vérifier en tête, et fichier
`controle_renommage_<date>.csv` dans le dossier.

## Fichiers créés dans le dossier (et nulle part ailleurs)
`refmatch.ini`, `rapport_rapprochement_<date>.csv`, `journal_renommage_<date>.csv`, `controle_renommage_<date>.csv`,
les PDF de notes de frais validées, et, pendant l'exécution seulement, le sous-dossier caché `_moteur_temporaire_RefMatch`
(supprimé à la fermeture).

## Si quelque chose ne va pas
- Message « empreinte du moteur invalide » : l'exe a été modifié ou abîmé. Retéléchargez-le.
- Fichier `refmatch_erreur.txt` dans le dossier : le détail de l'erreur, à me transmettre.
- `RefMatch.exe --diagnostic` : enregistre le texte lu dans chaque pièce (`diagnostic_lecture_pdf.txt`).

Sécurité : voir `SECURITE.md`. L'exe n'est pas signé : au premier lancement, Windows peut afficher « Windows a protégé votre ordinateur » → « Informations complémentaires » → « Exécuter quand même ».

## Changements 3.1 (18/12/2026)
- Recherche Ctrl+F : une année seule (« 2026 ») trouve maintenant les écritures de cette année.
- Si vous reliez une ligne déjà reliée à une autre pièce (après confirmation), l'autre pièce repasse en
  « à vérifier » au lieu de rester affichée « Reliée ». Elle n'était déjà plus renommée en 3.0 : seul l'affichage était trompeur.

## Nouveautés de la v4 (4.0, 20/12/2026)
- Nouvelle présentation : fond bleu nuit à diagonales, titres vert d'eau, pastilles arrondies, petits libellés en
  majuscules espacées, accent orange, police Poppins (fournie dans l'exe, rien n'est installé sur le PC).
- Même présentation pour la fenêtre principale, l'aperçu au survol, « Pièces à vérifier » et le contrôle.
- Aucun changement dans le rapprochement, le renommage, le contrôle ou la sécurité.

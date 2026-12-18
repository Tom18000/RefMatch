# RefMatch v1 (version 2.1, factures PDF) : mode d'emploi

RefMatch renomme les factures PDF d'un dossier avec la **PieceRef** de leur écriture dans le FEC,
pour que le logiciel comptable (ACD…) les lie automatiquement à l'import.
Cette version ne lit que les PDF (texte ou scannés). Pour les tickets et les photos, utilisez RefMatch v2.
La fenêtre affiche « RefMatch 2.1 » : c'est bien cette version (exe identique octet pour octet à celui que vous avez validé).

## Utilisation
1. Mettez dans un même dossier : le FEC (.txt ou .csv), toutes les pièces PDF et `RefMatch.exe`.
2. Double-cliquez sur `RefMatch.exe`. Après quelques secondes de préparation, la fenêtre s'ouvre et analyse le dossier.
3. Vérifiez la liste :
   - **Certain** (vert) : montant TTC + au moins 2 indices parmi date, nom du tiers, PieceRef. Coché par défaut.
   - **Probable** (orange) : montant + 1 indice. Non coché : cochez-le vous-même après vérification.
   - **Ambigu** (rouge) : deux écritures aussi plausibles l'une que l'autre. Jamais renommé : à traiter à la main.
   - **Aucun** (gris) : aucune écriture du FEC ne correspond.
4. **Survolez une ligne** : un aperçu montre la page et des zooms sur le montant, la date et le nom trouvés.
   Si une information n'a pas pu être localisée, l'aperçu le dit et montre la page entière.
5. Cliquez sur **Renommer la sélection**. Un journal est créé ; **Annuler le dernier renommage** remet les noms d'origine.
6. **Contrôle automatique** : juste après le renommage, RefMatch vérifie tout (voir ci-dessous).
7. **Ouvrir le rapport** : tableau détaillé (Excel) de toutes les correspondances.

Double-clic sur une ligne : ouvre le PDF. Réglages : `refmatch.ini` (créé au premier lancement dans le dossier).

## Contrôle après renommage
Lancé automatiquement après **Renommer la sélection**, ou à tout moment avec le bouton **Contrôler**
(il porte sur le dernier journal de renommage). Pour chaque PDF renommé :
- **Présent** : le fichier existe bien sous son nouveau nom.
- **Nom exact** : le nom est exactement la PieceRef du FEC (majuscules comprises), sans suffixe.
- **Contenu** : le fichier est identique octet pour octet à l'original (empreinte SHA-256 prise avant renommage).
- **Montant / Date / Tiers** : le PDF est relu et doit encore correspondre à l'écriture.

Contrôles globaux (**anomalies**) : deux PDF pour une même PieceRef, nom en `_2`, `_3`…, casse différente du FEC.
Enfin, la liste des **factures du FEC sans PDF** (écritures d'achat/vente avec tiers dont aucun PDF ne porte la PieceRef).

Résultat : bandeau vert « tout est conforme » ou orange avec les lignes à vérifier en tête, et fichier
`controle_renommage_<date>.csv` dans le dossier.

## Fichiers créés dans le dossier (et nulle part ailleurs)
`refmatch.ini`, `rapport_rapprochement_<date>.csv`, `journal_renommage_<date>.csv`, `controle_renommage_<date>.csv`, et, pendant l'exécution
seulement, le sous-dossier caché `_moteur_temporaire_RefMatch` (supprimé à la fermeture).

## Si quelque chose ne va pas
- Message « empreinte du moteur invalide » : l'exe a été modifié ou abîmé. Retéléchargez-le.
- Fichier `refmatch_erreur.txt` dans le dossier : le détail de l'erreur, à me transmettre.
- `RefMatch.exe --diagnostic` : enregistre le texte lu dans chaque PDF (`diagnostic_lecture_pdf.txt`).

Sécurité : voir `SECURITE.md`. L'exe n'est pas signé : au premier lancement, Windows peut afficher « Windows a protégé votre ordinateur » → « Informations complémentaires » → « Exécuter quand même ».

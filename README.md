# RefMatch

Renomme les pièces comptables d'un dossier (factures, tickets) avec la PieceRef de leur écriture dans le FEC, pour l'import dans ACD. Exe Windows 100 % local : rien n'est installé, aucun accès réseau.

## Télécharger
| Version | Contenu | Zip |
|---|---|---|
| **v4 (4.0)** — recommandée | v3 avec la nouvelle présentation | [RefMatch_v4.zip](https://github.com/Tom18000/RefMatch/raw/main/telecharger/RefMatch_v4.zip) |
| v3 (3.1) | factures + tickets + fenêtre de vérification avec le FEC | [RefMatch_v3.zip](https://github.com/Tom18000/RefMatch/raw/main/telecharger/RefMatch_v3.zip) |
| v2 (2.2) | factures + tickets | [RefMatch_v2.zip](https://github.com/Tom18000/RefMatch/raw/main/telecharger/RefMatch_v2.zip) |
| v1 (2.1) | factures PDF seules (validée sous Windows) | [RefMatch_v1.zip](https://github.com/Tom18000/RefMatch/raw/main/telecharger/RefMatch_v1.zip) |

Chaque zip contient l'exe Windows, le code source complet, le mode d'emploi et la note de sécurité.

Mode d'emploi : [LISEZ-MOI.md](LISEZ-MOI.md) · Sécurité : [SECURITE.md](SECURITE.md) · Empreintes : [EMPREINTES_SHA256.txt](EMPREINTES_SHA256.txt)

## RefMatch v4 (4.0)
Nouvelle présentation, même moteur que la v3.
- Fond bleu nuit à grandes diagonales, titres en vert d'eau, texte blanc
- Pastilles arrondies, petits libellés en majuscules espacées, accent orange pour les pièces à vérifier
- Compteurs du dossier en colonnes (certains, à valider, ambigus, sans correspondance, sélectionnés)
- Même style pour la fenêtre principale, l'aperçu au survol, « Pièces à vérifier » et le contrôle
- Police Poppins (licence libre SIL OFL) intégrée à l'exe, chargée seulement pendant l'exécution : rien n'est installé
- Aucun changement dans le rapprochement, le renommage, le contrôle ou la sécurité (20/20 et 30/30 factures, 0 renommage faux)

## RefMatch v3 (3.1)
Ajoute une fenêtre de vérification des pièces incertaines.
- Liste des pièces non certaines, aperçu, et FEC complet côte à côte
- Propositions classées, avec ✔ quand montant, date ou nom concordent
- Recherche Ctrl+F dans le FEC par montant, date, tiers, PieceRef ou n° d'écriture
- Rattachement manuel en un clic, marqué « manuel » dans le journal et le contrôle
- Corrections : recherche par année seule, affichage d'une pièce dont la ligne est reprise

## RefMatch v2 (2.2)
Ajoute la prise en charge des tickets (restaurant, carburant, péage).
- Photos JPG, PNG et TIFF lues directement
- Totaux « TOTAL » / « CB », dates du type « VEN 07 AOU » ou « 08/01/21 »
- Ticket reconnu même si l'enseigne diffère du libellé du FEC
- Détection des notes de frais qui regroupent plusieurs tickets (jamais validées d'office)
- 61/80 tickets rattachés sur un jeu de test, 0 renommage faux

## RefMatch v1 (2.1 dans la fenêtre)
Renomme chaque PDF de facture selon la PieceRef du FEC pour l'import dans ACD.
- Lecture du texte et OCR intégré (Tesseract), exe 100 % local sans installation ni réseau
- Fenêtre avec aperçu au survol (montant, date, tiers)
- Contrôle automatique après renommage : nom exact, contenu intact, doublons, factures du FEC sans PDF
- Journal pour annuler le renommage
- Validé sur 20/20 et 30/30 factures

> La v1 a été validée sous Windows ; les v2, v3 et v4 ont été testées sous Linux avec les mêmes bibliothèques.

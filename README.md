# RefMatch

Renomme les pièces comptables d'un dossier (factures, tickets) avec la PieceRef de leur écriture dans le FEC, pour l'import dans ACD. Exe Windows 100 % local : rien n'est installé, aucun accès réseau.

## Télécharger
| Version | Contenu | Zip |
|---|---|---|
| **v3 (3.1)** — recommandée | factures + tickets + fenêtre de vérification avec le FEC | [RefMatch_v3.zip](https://github.com/Tom18000/RefMatch/raw/main/telecharger/RefMatch_v3.zip) |
| v2 (2.2) | factures + tickets | [RefMatch_v2.zip](https://github.com/Tom18000/RefMatch/raw/main/telecharger/RefMatch_v2.zip) |
| v1 (2.1) | factures PDF seules (validée sous Windows) | [RefMatch_v1.zip](https://github.com/Tom18000/RefMatch/raw/main/telecharger/RefMatch_v1.zip) |

Chaque zip contient l'exe Windows, le code source complet, le mode d'emploi et la note de sécurité. Le code de chaque version est aussi dans l'historique du dépôt (commits « RefMatch v1 », « v2 », « v3 »).

Mode d'emploi : [LISEZ-MOI.md](LISEZ-MOI.md) · Sécurité : [SECURITE.md](SECURITE.md) · Empreintes : [EMPREINTES_SHA256.txt](EMPREINTES_SHA256.txt)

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

> Les v2 et v3 ont été testées sous Linux avec les mêmes bibliothèques ; la v1 a été validée sous Windows.

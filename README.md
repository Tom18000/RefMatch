# RefMatch

Renomme les pièces comptables d'un dossier (factures, tickets) avec la PieceRef de leur écriture dans le FEC, pour l'import dans ACD. Exe Windows 100 % local : rien n'est installé, aucun accès réseau.

**L'exe se télécharge dans les [Releases](../../releases)** (un zip par version : exe, code source, notes de sécurité). Ce dépôt contient le code source ; l'exe n'y est pas versionné.

Mode d'emploi : [LISEZ-MOI.md](LISEZ-MOI.md) · Sécurité : [SECURITE.md](SECURITE.md) · Empreintes : [EMPREINTES_SHA256.txt](EMPREINTES_SHA256.txt)

## RefMatch v1 (2.1 dans la fenêtre)
Renomme chaque PDF de facture selon la PieceRef du FEC pour l'import dans ACD.
- Lecture du texte et OCR intégré (Tesseract), exe 100 % local sans installation ni réseau
- Fenêtre avec aperçu au survol (montant, date, tiers)
- Contrôle automatique après renommage : nom exact, contenu intact, doublons, factures du FEC sans PDF
- Journal pour annuler le renommage
- Validé sur 20/20 et 30/30 factures


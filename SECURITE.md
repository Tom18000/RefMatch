# RefMatch v4 (version 4.0) : note de sécurité (à destination d'un service informatique)

**Empreinte SHA-256 de RefMatch.exe tel que livré (non signé) :**
`bdc263f2a53a70052069a15480b8d430a0a34cffaa384255c4eb1e8bc9dd053d`
Contrôle : `Get-FileHash .\RefMatch.exe -Algorithm SHA256` (PowerShell). L'exe n'est pas signé (Authenticode).

## 1. Ce que fait le programme
Il lit un FEC et des pièces (PDF et photos JPG/PNG/TIFF de tickets) dans **le dossier où se trouve l'exe**,
rapproche chaque pièce d'une écriture (montant TTC, date, nom du tiers, référence), puis, sur confirmation de
l'utilisateur, **renomme** les pièces. Pour une note de frais (plusieurs tickets pour une seule écriture), et
seulement si l'utilisateur la valide, il **crée** dans le même dossier un PDF qui réunit les tickets, et renomme
les tickets d'origine `regroupe_…` (conservés tels quels).
Il ne supprime ni ne modifie le contenu d'aucun fichier existant.

## 2. Architecture
`RefMatch.exe` = un lanceur natif de 45 Ko (code source : `code_source/launcher.c`) suivi d'une archive zip
contenant un Python 3.12 officiel (package NuGet de la PSF), les bibliothèques de lecture PDF/OCR et le
programme (`code_source/refmatch.py`). Liste complète et empreintes : `code_source/COMPOSANTS_ET_EMPREINTES.md`.
Recompilation : `code_source/COMPILER.md`.

## 3. Aucune installation, aucune trace hors du dossier
| Point | Garantie |
|---|---|
| Installation | Aucune. Pas d'installeur, pas de service, pas de tâche planifiée, pas de droits administrateur. |
| Registre | Aucune écriture. Le code ne contient aucun appel d'écriture au registre (`winreg` est en plus bloqué à l'exécution). |
| AppData, %TEMP% | Non utilisés. Le moteur est décompressé dans `<dossier>\_moteur_temporaire_RefMatch` (caché), supprimé à la sortie (ou au lancement suivant si le programme a été tué). `TEMP`/`TMP` sont redirigés vers ce sous-dossier. |
| Fichiers créés | Uniquement dans le dossier de l'exe : `refmatch.ini`, rapports, journaux et contrôles CSV (`controle_renommage_<date>.csv`), et les PDF de notes de frais validées (`<PieceRef>.pdf`). Le journal enregistre l'empreinte SHA-256 de chaque pièce avant renommage (et celle du PDF créé), pour prouver ensuite que rien n'a changé. L'annulation ne supprime rien : le PDF créé est renommé `annule_…`. |
| Écritures | Un « audit hook » Python (impossible à retirer une fois posé) refuse toute ouverture en écriture, tout renommage et toute suppression **hors du dossier** (sous-dossiers et `..` compris). Les suppressions de fichiers sont refusées partout. |
| Liens | Les fichiers qui sont des liens symboliques, jonctions ou points d'analyse NTFS sont ignorés ; le lanceur refuse de démarrer si le sous-dossier temporaire est un lien. |

## 4. Aucun accès réseau
1. **Retiré du moteur** : modules réseau de Python (`_socket.pyd`, `_ssl.pyd`, OpenSSL `libssl`/`libcrypto`, `_overlapped`, `_asyncio`), paquet Tcl `http`.
2. **Neutralisé** : la bibliothèque OCR (Tesseract) est liée à libcurl pour lire des images par URL ; libcurl est remplacée par une DLL de 5 fonctions qui échouent toujours (`code_source/curl_stub.c`). libssh2 et sa copie d'OpenSSL sont retirées.
3. **Bloqué à l'exécution** : l'audit hook refuse l'import de tout module réseau (socket, ssl, http, urllib.request, ftplib, smtplib…) et la création de processus (subprocess, os.system, exec…).
4. Aucune télémétrie, aucune mise à jour automatique, aucune licence en ligne.

## 5. Intégrité et chargement de code
- Le lanceur calcule le SHA-256 du moteur embarqué (API Windows CNG) et refuse de démarrer s'il ne correspond pas à l'empreinte enregistrée.
- Le lanceur restreint la recherche de DLL à System32 ; `tar.exe` (décompression) est appelé par son chemin absolu dans System32.
- Python est lancé en mode isolé (`-I -B`) : variables PYTHON* ignorées, dossier courant hors des chemins d'import, aucun fichier .pyc écrit. Le dossier courant est retiré de la recherche de DLL. Un `.py` ou `.dll` déposé dans le dossier des pièces n'est donc jamais chargé.
- Les DLL Python et Tcl/Tk portent la signature Authenticode de la Python Software Foundation (vérifiée lors de la construction).
- Police de l'interface (Poppins, licence libre SIL OFL, fichiers dans `app/fonts`, empreintes dans `code_source/COMPOSANTS_ET_EMPREINTES.md`) : chargée en mémoire pour le seul processus RefMatch (`AddFontResourceExW` avec `FR_PRIVATE`), avant la pose du verrou. Rien n'est installé ni copié dans Windows ; elle disparaît à la fermeture.

## 6. Fichiers d'entrée hostiles
Pièces de plus de 50 Mo et images de plus de 60 mégapixels ignorées ; 10 pages lues au maximum (5 en OCR). Les cellules CSV commençant par `= + - @` sont neutralisées
(pas d'exécution de formule à l'ouverture dans Excel). Le journal d'annulation refuse les noms contenant un chemin.

## 7. Actions qui sortent du programme (à l'initiative de l'utilisateur uniquement)
« Ouvrir le rapport », « Ouvrir le dossier » et le double-clic sur une pièce demandent à Windows d'ouvrir le fichier avec
l'application par défaut (Excel, lecteur PDF, visionneuse de photos, Explorateur). Seuls le dossier lui-même et ses
fichiers .pdf, .csv et images (.jpg, .jpeg, .png, .tif, .tiff, .bmp, .webp) sont autorisés.

## 8. Limites (honnêtes)
- Les blocages de l'audit hook s'appliquent au code Python. Le code natif (pdfium, Tesseract, Tcl) n'est pas filtré par ce mécanisme ; c'est pourquoi les bibliothèques réseau ont été retirées ou neutralisées. Tesseract reste lié à `WS2_32.dll` (DLL système, pour son mode de débogage jamais activé ici) et l'interpréteur Tcl contient une commande `socket` native, jamais appelée par RefMatch. **Garantie absolue : une règle de pare-feu sortant bloquant `<dossier>\_moteur_temporaire_RefMatch\python\pythonw.exe`**, ou l'exécution sur un poste sans réseau.
- Lire un PDF revient à analyser un fichier potentiellement piégé : pdfium (moteur PDF de Chrome) et pypdf sont maintenus, mais une faille inconnue n'est jamais exclue. Ne traiter que des pièces de provenance connue.
- Pendant l'exécution, un processus ayant déjà les droits de l'utilisateur pourrait modifier les fichiers du sous-dossier temporaire (après la vérification d'empreinte). Cela ne donne aucun droit supplémentaire à cet attaquant.
- **L'empreinte SHA-256 prouve que le fichier est identique à celui livré, pas qu'il est sûr** : elle ne vaut que si elle est comparée à une valeur obtenue par un canal de confiance.
- Tests : le moteur a été testé sous Linux avec les mêmes versions ; l'exe Windows a été testé par l'utilisateur (versions 1.x) ; l'interface 2.1 (dont le contrôle après renommage) a été utilisée par l'utilisateur sous Windows ; les ajouts 2.2 (tickets, photos, notes de frais), 3.x (fenêtre « Pièces à vérifier ») et 4.0 (présentation) ont été testés sous Linux avec les mêmes bibliothèques, pas encore sous Windows. La fenêtre « Pièces à vérifier » ne fait que lire le FEC déjà chargé et préparer des renommages : elle n'écrit rien elle-même.

## 9. Autoriser RefMatch sur un parc (recommandé)
- Règle AppLocker / WDAC / antivirus **par empreinte** (SHA-256 ci-dessus).

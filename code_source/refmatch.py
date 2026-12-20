# -*- coding: utf-8 -*-
"""
RefMatch : rapproche les factures PDF d'un dossier avec les écritures d'un
fichier FEC, puis renomme les PDF selon la PieceRef du FEC.

Tout se fait en local. L'outil n'ouvre AUCUNE connexion réseau (OCR compris :
Tesseract et le modèle français sont intégrés).

Usage : placer l'exécutable dans le dossier qui contient le FEC et les PDF,
puis double-cliquer. Par défaut il fait une SIMULATION et écrit un rapport ;
rien n'est renommé tant que vous ne confirmez pas.
"""
import argparse
import configparser
import csv
import datetime as dt
import hashlib
import os
import re
import stat
import sys
import unicodedata
from collections import defaultdict


# --------------------------------------------------------------------------
# Sécurité : aucun réseau, aucun processus, écritures limitées au dossier
# --------------------------------------------------------------------------
MAX_PDF_BYTES = 50 * 1024 * 1024      # PDF plus gros : ignoré (protection mémoire)
MAX_FEC_BYTES = 300 * 1024 * 1024
MAX_PIXELS = 60_000_000                # image plus grande : ignorée (protection mémoire)
IMG_EXT = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp")
PIECE_EXT = (".pdf",) + IMG_EXT
SKIP_PREFIX = ("rapport_", "journal_", "controle_", "annule_", "diagnostic_", "refmatch", "regroupe_")
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}
NET_MODULES = ("socket", "_socket", "ssl", "_ssl", "select", "selectors", "asyncio", "http", "urllib.request",
               "ftplib", "smtplib", "poplib", "imaplib", "nntplib", "telnetlib", "xmlrpc", "webbrowser")
_GUARD = {"folder": None, "on": False}


class SecurityBlock(Exception):
    pass


def _real(path):
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def in_folder(path):
    """Vrai si path désigne un fichier situé directement dans le dossier traité."""
    folder = _GUARD["folder"]
    return folder is not None and os.path.dirname(_real(path)) == folder


def _audit(event, args):
    if not _GUARD["on"] or _GUARD.get("busy"):
        return
    _GUARD["busy"] = True
    try:
        _check(event, args)
    finally:
        _GUARD["busy"] = False


def _check(event, args):
    if event == "import":
        mod = args[0] or ""
        if any(mod == m or mod.startswith(m + ".") for m in NET_MODULES):
            raise SecurityBlock("module interdit : %s" % mod)
    elif event.startswith(("socket.", "urllib.", "http.", "ftplib.", "smtplib.", "poplib.", "imaplib.",
                           "nntplib.", "telnetlib.", "webbrowser.", "subprocess.", "os.exec", "os.spawn",
                           "os.posix_spawn", "os.fork", "_winapi.", "winreg.")) or \
            event in ("os.system", "os.kill", "os.remove", "os.rmdir", "os.mkdir",
                      "os.link", "os.symlink", "os.truncate", "os.chmod", "os.chown", "shutil.rmtree",
                      "shutil.copyfile", "shutil.copymode", "shutil.copystat", "shutil.move"):
        raise SecurityBlock("opération interdite : %s" % event)
    elif event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        if isinstance(path, int):
            return
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or \
            (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC))
        if writing and not in_folder(path):
            raise SecurityBlock("écriture hors du dossier refusée : %s" % path)
    elif event == "os.startfile":
        path = args[0]
        ok = _real(path) == _GUARD["folder"] or (in_folder(path) and str(path).lower().endswith(PIECE_EXT + (".csv",)))
        if not ok or (len(args) > 1 and args[1] not in (None, "", "open")):
            raise SecurityBlock("ouverture refusée : %s" % path)
    elif event in ("os.rename", "os.replace"):
        if not (in_folder(args[0]) and in_folder(args[1])):
            raise SecurityBlock("renommage hors du dossier refusé")


def load_private_fonts():
    """Police de l'interface (Poppins, licence SIL OFL) fournie dans app/fonts. Elle est chargée en mémoire
    pour ce seul processus (FR_PRIVATE) : rien n'est installé ni copié dans Windows."""
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
    try:
        import ctypes
        for f in sorted(os.listdir(d)):
            if f.lower().endswith(".ttf"):
                ctypes.windll.gdi32.AddFontResourceExW(os.path.join(d, f), 0x10, 0)   # 0x10 = FR_PRIVATE
    except Exception:
        pass


def install_guards(folder):
    """Verrouille le processus. Un audit hook Python ne peut plus être retiré une fois posé."""
    _GUARD["folder"] = _real(folder)
    if os.name == "nt":
        try:  # retire le dossier courant de la recherche de DLL (anti-détournement)
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW("")
        except Exception:
            pass
        load_private_fonts()
    # charge les bibliothèques de lecture avant le verrou (elles importent des modules
    # système au démarrage) ; ensuite, plus aucun module réseau ne peut être chargé
    for mod in ("pypdf", "pypdfium2", "PIL.Image", "PIL.ImageDraw", "PIL.PngImagePlugin", "tesserocr",
                "PIL.ImageOps", "PIL.ImageFilter", "PIL.ImageChops", "PIL.ImageEnhance", "PIL.PdfImagePlugin",
                "PIL.JpegImagePlugin", "PIL.TiffImagePlugin", "PIL.BmpImagePlugin", "PIL.WebPImagePlugin",
                "itertools", "tkinter", "tkinter.ttk", "tkinter.messagebox", "tkinter.font", "queue", "threading", "base64", "io"):
        try:
            __import__(mod)
        except Exception:
            pass
    try:
        import PIL.Image
        PIL.Image.preinit()
        PIL.Image.init()          # tous les formats d'image chargés avant le verrou
    except Exception:
        pass
    loaded = [m for m in NET_MODULES if m in sys.modules]
    sys.addaudithook(_audit)
    _GUARD["on"] = True
    return loaded


def is_plain_file(path):
    """Fichier ordinaire : pas un lien symbolique, pas une jonction, pas un raccourci réseau."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    if getattr(st, "st_file_attributes", 0) & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
        return False
    return in_folder(path)


def safe_filename(name):
    base = SAFE_RE.sub("_", name).strip(" .")
    if not base or base in (".", "..") or base.split(".")[0].upper() in RESERVED:
        base = "_" + (base or "piece")
    return base


class SafeWriter:
    def __init__(self, fh):
        self.w = csv.writer(fh, delimiter=";")

    def writerow(self, row):
        self.w.writerow([csv_safe(v) for v in row])


def csv_unsafe(v):
    return v[1:] if v[:2] in ("'=", "'+", "'-", "'@") else v


def csv_safe(v):
    """Empêche l'exécution de formules quand le rapport est ouvert dans Excel."""
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v

APP = "RefMatch"
VERSION = "4.0"

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
DEFAULT_CONFIG = """\
[general]
# Nom donné aux PDF rapprochés. Champs possibles : {PieceRef} {EcritureNum}
# {JournalCode} {Date} (AAAAMMJJ) {Tiers} {Montant}
format_nom = {PieceRef}

# Niveau minimum pour renommer : certain (montant + date + nom) ou
# probable (montant + date OU montant + nom). "certain" est le plus sûr.
niveau_min = certain

# Codes journaux à ignorer, séparés par des virgules (ex : BQ,BNK,OD).
# Vide = tous les journaux. Ignorer les banques évite qu'une facture soit
# rapprochée de son règlement.
journaux_exclus =

# Ecart de date toléré (jours) entre la date lue dans le PDF et la date de
# pièce du FEC. 0 = date identique exigée.
tolerance_jours = 0

# OCR des PDF scannés (oui/non). Tesseract et le français sont intégrés à
# l'outil : rien à installer, aucun service en ligne n'est utilisé.
ocr = oui
"""


def load_config(folder):
    path = os.path.join(folder, "refmatch.ini")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(DEFAULT_CONFIG)
    cp = configparser.ConfigParser(interpolation=None)
    cp.read_string(DEFAULT_CONFIG)
    cp.read(path, encoding="utf-8")
    g = cp["general"]
    return {
        "format_nom": g.get("format_nom", "{PieceRef}").strip() or "{PieceRef}",
        "niveau_min": g.get("niveau_min", "certain").strip().lower(),
        "journaux_exclus": {j.strip().upper() for j in g.get("journaux_exclus", "").split(",") if j.strip()},
        "tolerance_jours": g.getint("tolerance_jours", 0),
        "ocr": g.get("ocr", "oui").strip().lower() in ("oui", "yes", "1", "true"),
    }


# --------------------------------------------------------------------------
# Outils texte
# --------------------------------------------------------------------------
def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


STOP = {"sas", "sarl", "sa", "eurl", "sasu", "sci", "snc", "ste", "societe", "the", "les",
        "des", "and", "et", "de", "du", "la", "le", "fr", "france", "facture", "fact", "fac",
        "avoir", "ltd", "inc", "gmbh", "group", "groupe", "cie", "client", "fournisseur",
        # mots imprimés sur tous les tickets : ne disent rien du tiers
        "total", "montant", "ticket", "carte", "bancaire", "debit", "credit", "eur", "euro", "euros",
        "tva", "ttc", "net", "payer", "merci", "caisse", "conserver", "reel", "especes", "paiement"}


LEGAL = {"sas", "sarl", "sa", "eurl", "sasu", "sci", "snc"}


def name_tokens(s):
    return [t for t in norm(s).split() if len(t) >= 3 and t not in STOP and not t.isdigit()]


def to_cents(txt):
    """'1 234,56' / '1.234,56' / '1,234.56' / '1234.56' / '-12,00' -> centimes (int)."""
    t = (txt or "").strip().replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    if not t:
        return 0
    neg = t.startswith("-") or t.endswith("-")
    t = t.strip("-+")
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".")
    try:
        v = round(float(t) * 100)
    except ValueError:
        return 0
    return -v if neg else v


AMOUNT_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+[.,]\d{2}|\d+[.,]\d{2})(?![\d])"
)


def amounts_in(text):
    out = set()
    for m in AMOUNT_RE.finditer(text):
        raw = m.group(1)
        # interprète le séparateur décimal (2 derniers chiffres)
        dec = raw[-3]
        body = re.sub(r"[ \u00a0\u202f.,]", "", raw[:-3])
        try:
            out.add(int(body) * 100 + int(raw[-2:]))
        except ValueError:
            pass
        _ = dec
    return out


# Confusions typiques de l'OCR sur les tickets thermiques (impression par points)
_FUZZ_AMT = {"O": "0", "o": "0", "D": "0", "Q": "0", "S": "5", "s": "5", "B": "8", "l": "1", "I": "1",
             "|": "1", "i": "1", "Z": "2", "z": "2", "g": "9"}
_FUZZ_DATE = {"0": "06", "6": "60", "8": "8", "G": "06", "O": "0", "o": "0", "D": "0", "Q": "0", "S": "5",
              "s": "5", "B": "8", "l": "1", "I": "1", "|": "1", "i": "1", "Z": "2", "z": "2", "?": "7", "C": "0", "c": "0"}


def amounts_fuzzy(text):
    """Montants relus en corrigeant les confusions lettre/chiffre (« S3.,03 » -> 53,03)."""
    out = set()
    for tok in re.findall(r"[0-9OoDQSsBlI|iZzg][0-9OoDQSsBlI|iZzg .,\u00a0]{0,12}[.,][ ]?[0-9OoDQSsBlI|iZzg]{2}(?![0-9])", text):
        if not re.search(r"\d", tok):
            continue
        t = "".join(_FUZZ_AMT.get(c, c) for c in tok)
        t = re.sub(r"[.,]\s*[.,]", ",", t)          # « 3.,03 »
        t = re.sub(r"([.,]) (\d{2})$", r"\1\2", t)
        out |= amounts_in(t)
    return out


def dates_fuzzy(text):
    """Dates jj/mm/aa(aa) relues avec les confusions 0/6/G de l'impression thermique."""
    import itertools
    out = set()
    pat = r"(?<![0-9A-Za-z])([0-9GOoDQSsBlI|iZz?Cc]{2}) ?[/.\-] ?([0-9GOoDQSsBlI|iZz?Cc]{2}) ?[/.\-] ?([0-9GOoDQSsBlI|iZz?Cc]{2}(?:[0-9GOoDQSsBlI|iZz?Cc]{2})?)(?![0-9])"
    for d, m, y in re.findall(pat, text):
        raw = d + m + y
        if sum(c.isdigit() for c in raw) < len(raw) - 3:
            continue
        opts = [_FUZZ_DATE.get(c, c) for c in raw]
        if any(not o.isdigit() for o in opts):
            continue
        n = 1
        for o in opts:
            n *= len(o)
        if n > 64:
            continue
        for combo in itertools.product(*opts):
            c = "".join(combo)
            x = _mk(c[4:], c[2:4], c[0:2])
            if x and 2000 <= x.year <= 2100:
                out.add(x)
    return out


KEY_RE = re.compile(r"total|montant|net a payer|a payer|ttc|\bcb\b|carte|debit|\bdu\b|reste|regle|paye|especes|somme")
RECEIPT_RE = re.compile(r"\bticket\b|\bcb\b|carte bancaire|\bcaisse\b|addition|couverts|\bpompe\b|carburant|"
                        r"especes|a conserver|montant reel|\ba payer\b|\brecu\b")


def key_amounts(text):
    """Montants situés sur une ligne « TOTAL / MONTANT / NET A PAYER / CB… » ou juste en dessous."""
    out = set()
    lines = [l for l in text.splitlines() if l.strip()]
    for i, line in enumerate(lines):
        if KEY_RE.search(norm(line)):
            for l in lines[i:i + 2]:
                out |= amounts_in(l) | amounts_fuzzy(l)
    return out


MONTHS = {"janvier": 1, "janv": 1, "jan": 1, "fevrier": 2, "fevr": 2, "fev": 2, "feb": 2,
          "february": 2, "mars": 3, "mar": 3, "march": 3, "avril": 4, "avr": 4, "apr": 4,
          "april": 4, "mai": 5, "may": 5, "juin": 6, "jun": 6, "june": 6, "juillet": 7,
          "juil": 7, "juill": 7, "jul": 7, "july": 7, "aout": 8, "aou": 8, "aug": 8, "august": 8, "septembre": 9,
          "sept": 9, "sep": 9, "september": 9, "octobre": 10, "oct": 10, "october": 10,
          "novembre": 11, "nov": 11, "november": 11, "decembre": 12, "dec": 12, "december": 12,
          "january": 1}


def _mk(y, m, d):
    y = int(y)
    if y < 100:
        y += 2000
    try:
        return dt.date(y, int(m), int(d))
    except ValueError:
        return None


def dates_in(text):
    out = set()
    for d, m, y in re.findall(r"(?<!\d)(\d{1,2}) ?[/.\-] ?(\d{1,2}) ?[/.\-] ?(\d{4}|\d{2})(?!\d)", text):
        x = _mk(y, m, d)
        if x:
            out.add(x)
    for y, m, d in re.findall(r"(?<!\d)(\d{4}) ?[/.\-] ?(\d{1,2}) ?[/.\-] ?(\d{1,2})(?!\d)", text):
        x = _mk(y, m, d)
        if x:
            out.add(x)
    n = norm(text)
    for d, mo, y in re.findall(r"\b(\d{1,2})(?:er)? ([a-z]{3,9}) (\d{4})\b", n):
        if mo in MONTHS:
            x = _mk(y, MONTHS[mo], d)
            if x:
                out.add(x)
    for mo, d, y in re.findall(r"\b([a-z]{3,9}) (\d{1,2}) (\d{4})\b", n):
        if mo in MONTHS:
            x = _mk(y, MONTHS[mo], d)
            if x:
                out.add(x)
    return out


# --------------------------------------------------------------------------
# Lecture du FEC
# --------------------------------------------------------------------------
def read_fec(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1252", "iso8859-15"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    lines = text.splitlines()
    head = lines[0]
    sep = max(["\t", "|", ";", ","], key=lambda s: head.count(s))
    rows = list(csv.reader(lines, delimiter=sep))
    header = [h.strip() for h in rows[0]]
    idx = {h.lower(): i for i, h in enumerate(header)}

    def g(r, name):
        i = idx.get(name.lower())
        return r[i].strip() if i is not None and i < len(r) else ""

    entries = {}
    for r in rows[1:]:
        if not any(c.strip() for c in r):
            continue
        key = (g(r, "JournalCode"), g(r, "EcritureNum"))
        e = entries.setdefault(key, {
            "JournalCode": key[0], "EcritureNum": key[1], "PieceRef": g(r, "PieceRef"),
            "PieceDate": g(r, "PieceDate"), "EcritureDate": g(r, "EcritureDate"),
            "lines": [], "tiers": "", "libelles": set(),
        })
        debit, credit = to_cents(g(r, "Debit")), to_cents(g(r, "Credit"))
        # format alternatif Montant + Sens
        if not debit and not credit and g(r, "Montant"):
            m = to_cents(g(r, "Montant"))
            if g(r, "Sens").upper().startswith("C"):
                credit = m
            else:
                debit = m
        compte = g(r, "CompteNum")
        e["lines"].append((compte, g(r, "CompAuxNum"), debit, credit))
        if g(r, "CompAuxLib") and not e["tiers"]:
            e["tiers"] = g(r, "CompAuxLib")
        if g(r, "EcritureLib"):
            e["libelles"].add(g(r, "EcritureLib"))

    result = []
    for e in entries.values():
        tiers_lines = [l for l in e["lines"] if l[1] or l[0][:3] in ("401", "411", "404", "403", "408", "418") or l[0][:2] in ("40", "41")]
        if tiers_lines:
            ttc = abs(sum(l[2] - l[3] for l in tiers_lines))
        else:
            ttc = sum(l[2] for l in e["lines"])
        e["ttc"] = ttc
        e["has_charge_produit"] = any(l[0][:1] in ("6", "7") for l in e["lines"])
        d = e["PieceDate"] or e["EcritureDate"]
        e["date"] = _mk(d[:4], d[4:6], d[6:8]) if re.fullmatch(r"\d{8}", d or "") else None
        e["tokens"] = set(name_tokens(e["tiers"])) or set(
            t for lib in e["libelles"] for t in name_tokens(lib))
        e["tiers_affiche"] = e["tiers"] or next(iter(e["libelles"]), "")
        del e["lines"]
        result.append(e)
    return result


def find_fec(folder):
    cands = []
    for f in os.listdir(folder):
        p = os.path.join(folder, f)
        if not f.lower().endswith((".txt", ".csv")) or not is_plain_file(p) or os.path.getsize(p) > MAX_FEC_BYTES:
            continue
        if f.lower().startswith(("rapport_", "journal_", "controle_", "annule_", "diagnostic_", "refmatch")):
            continue
        try:
            head = open(p, "rb").read(4000).decode("utf-8", "ignore").lower()
        except OSError:
            continue
        if all(k in head for k in ("journalcode", "ecriturenum", "comptenum", "pieceref")):
            cands.append(p)
    return cands


# --------------------------------------------------------------------------
# Lecture des PDF (local uniquement)
# --------------------------------------------------------------------------
def bundled_tessdata():
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tessdata")
    return d if os.path.exists(os.path.join(d, "fra.traineddata")) else None


def ocr_available():
    if not bundled_tessdata():
        return False
    try:
        import tesserocr  # noqa: F401
        return True
    except Exception:
        return False


def load_images(path, max_pages=5):
    """Pages d'un PDF scanné ou d'une photo, en niveaux de gris (en couleur, Tesseract saute des colonnes)."""
    from PIL import Image, ImageOps
    if path.lower().endswith(IMG_EXT):
        with Image.open(path) as im:
            if im.width * im.height > MAX_PIXELS:
                raise ValueError("image trop grande")
            im = ImageOps.exif_transpose(im)          # photo de téléphone prise de travers
            imgs = [im.convert("L")]
    else:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(path)
        try:
            imgs = []
            for i in range(min(len(pdf), max_pages)):
                w, h = pdf[i].get_size()
                # 300 dpi, plafonné : une photo de ticket collée dans un PDF peut faire 2 m de haut
                scale = min(300 / 72, 3600 / max(w, h, 1))
                imgs.append(pdf[i].render(scale=scale).to_pil().convert("L"))
        finally:
            pdf.close()
    out = []
    for im in imgs:
        if max(im.size) > 3600:
            k = 3600 / max(im.size)
            im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
        out.append(im)
    return out


def _tess(img, psm):
    import tesserocr
    with tesserocr.PyTessBaseAPI(path=bundled_tessdata(), lang="fra", psm=psm) as api:
        api.SetImage(img)
        return api.GetUTF8Text()


def _ticket_variants(img):
    """Versions retouchées d'une photo de ticket : agrandie, contrastée, adoucie (points d'impression
    thermique), binarisée. L'OCR de chaque version est cumulé."""
    from PIL import Image, ImageFilter, ImageOps
    import tesserocr
    P = tesserocr.PSM
    for H in (1800, 2600):
        k = H / max(img.size)
        b = img if abs(k - 1) < 0.1 else img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)
        ac = ImageOps.autocontrast(b, cutoff=2)
        blur = ImageOps.autocontrast(b.filter(ImageFilter.GaussianBlur(H / 1500)), cutoff=2)
        blurbin = blur.point(lambda v: 255 if v > 140 else 0)
        if H == 1800:
            yield ac, P.AUTO
            yield blur, P.SINGLE_BLOCK
            yield blurbin, P.SINGLE_BLOCK
            yield b, P.SPARSE_TEXT
        else:
            yield b, P.SINGLE_BLOCK
            yield blurbin, P.AUTO
            yield blurbin, P.SPARSE_TEXT
            yield ImageOps.autocontrast(b.filter(ImageFilter.MinFilter(3)), cutoff=2), P.AUTO


def ocr_images(images, wanted=None):
    """OCR local (Tesseract intégré). Retourne (texte, mots positionnés en fraction de page).
    wanted = {montant: {dates}} attendus du FEC : si la lecture standard ne trouve aucun couple
    montant + date d'une écriture (ticket thermique, photo), des passes renforcées sont ajoutées."""
    import tesserocr
    texts, words = [], []
    bw = [img.point(lambda v: 255 if v > 170 else 0) for img in images]
    # trois passes standard, textes cumulés : l'OCR peut varier d'un PC à l'autre
    for k, (psm, imgs) in enumerate(((tesserocr.PSM.AUTO, images), (tesserocr.PSM.SPARSE_TEXT, images),
                                     (tesserocr.PSM.AUTO, bw))):
        with tesserocr.PyTessBaseAPI(path=bundled_tessdata(), lang="fra", psm=psm) as api:
            for pno, img in enumerate(imgs):
                api.SetImage(img)
                texts.append(api.GetUTF8Text())
                if k == 2 and words:
                    continue
                W, H = img.size
                it = api.GetIterator()
                for w in tesserocr.iterate_level(it, tesserocr.RIL.WORD):
                    try:
                        t = w.GetUTF8Text(tesserocr.RIL.WORD)
                        x0, y0, x1, y1 = w.BoundingBox(tesserocr.RIL.WORD)
                    except Exception:
                        continue
                    if t and t.strip():
                        words.append((pno, x0 / W, y0 / H, x1 / W, y1 / H, t.strip()))
    if wanted is not None:
        def found():
            txt = "\n".join(texts)
            amts = (amounts_in(txt) | amounts_fuzzy(txt)) & set(wanted)
            if not amts:
                return False
            dates = dates_in(txt) | dates_fuzzy(txt)
            return any(wanted[a] & dates for a in amts)
        for img in images[:2]:
            if found():
                break
            for var, psm in _ticket_variants(img):
                texts.append(_tess(var, psm))
                if found():
                    break
    return "\n".join(texts), words


def ocr_pdf(path, wanted=None):
    return ocr_images(load_images(path), wanted)


def text_words(path, max_pages=3):
    """Mots positionnés d'un PDF texte (via pdfium). Positions en fraction de page."""
    import pypdfium2 as pdfium
    words = []
    pdf = pdfium.PdfDocument(path)
    try:
        for pno in range(min(len(pdf), max_pages)):
            page = pdf[pno]
            W, H = page.get_size()
            tp = page.get_textpage()
            cur, box = [], None
            n = min(tp.count_chars(), 20000)

            def flush():
                if cur and box:
                    words.append((pno, box[0] / W, 1 - box[3] / H, box[2] / W, 1 - box[1] / H, "".join(cur)))

            for c in range(n):
                ch = tp.get_text_range(c, 1)
                if not ch or ch.isspace():
                    flush()
                    cur, box = [], None
                    continue
                l, b, r, t = tp.get_charbox(c)
                hgt = (box[3] - box[1]) if box else 0
                if box and (l < box[0] - 1 or b > box[3] or t < box[1] or l - box[2] > hgt * 0.6):
                    flush()
                    cur, box = [], None
                cur.append(ch)
                box = [l, b, r, t] if not box else [min(box[0], l), min(box[1], b), max(box[2], r), max(box[3], t)]
            flush()
    finally:
        pdf.close()
    return words


def pdf_text(path, cfg, wanted=None):
    """Texte d'une pièce (PDF texte, PDF scanné ou photo). Retourne (texte, mode de lecture, mots positionnés)."""
    text, how, words = "", "texte", []
    if not path.lower().endswith(IMG_EXT):
        try:
            from pypdf import PdfReader
            r = PdfReader(path)
            text = "\n".join((p.extract_text() or "") for p in r.pages[:10])
        except Exception:
            text = ""
    if len(text.strip()) < 30:
        if cfg["ocr"] and ocr_available():
            try:
                (text, words), how = ocr_pdf(path, wanted), "ocr"
            except Exception:
                text, how = "", "illisible"
        else:
            how = "scanne_sans_ocr"
    else:
        try:
            words = text_words(path)
        except Exception:
            words = []
    return text, how, words


def _union(ws):
    return (ws[0][0], min(w[1] for w in ws), min(w[2] for w in ws), max(w[3] for w in ws), max(w[4] for w in ws))


def locate(words, entry):
    """Zones (page, x0, y0, x1, y1) où figurent le montant, la date et le nom. None si non trouvé."""
    found = {"montant": None, "date": None, "nom": None}
    n = len(words)
    for i in range(n):
        for k in range(0, 3):
            j = i - k
            if j < 0 or words[j][0] != words[i][0]:
                break
            grp = words[j:i + 1]
            txt = " ".join(w[5] for w in grp)
            if found["montant"] is None and entry["ttc"] and entry["ttc"] in amounts_in(txt) and \
                    entry["ttc"] in amounts_in(grp[-1][5] if k == 0 else txt):
                found["montant"] = _union(grp)
            if found["date"] is None and entry["date"] and entry["date"] in dates_in(txt):
                found["date"] = _union(grp)
    toks = entry["tokens"]
    for i, w in enumerate(words):
        if any(t in toks for t in norm(w[5]).split()):
            grp = [w]
            for nxt in words[i + 1:i + 4]:
                nn = norm(nxt[5])
                close = nxt[0] == w[0] and abs(nxt[2] - grp[-1][2]) < 0.01 and 0 <= nxt[1] - grp[-1][3] < 0.03
                if close and nn and (nn in toks or nn in LEGAL):
                    grp.append(nxt)
                else:
                    break
            found["nom"] = _union(grp)
            break
    return found


# --------------------------------------------------------------------------
# Rapprochement
# --------------------------------------------------------------------------
def score(entry, pdf, cfg):
    if not entry["ttc"] or entry["ttc"] not in pdf["amounts"]:
        return None
    date_ok = date_fz = False
    if entry["date"]:
        tol = cfg["tolerance_jours"]
        date_ok = any(abs((d - entry["date"]).days) <= tol for d in pdf["dates"])
        # date relue en corrigeant les confusions OCR (0 lu 6, etc.) : indice un peu moins fort
        date_fz = not date_ok and any(abs((d - entry["date"]).days) <= tol for d in pdf.get("dates_fz", ()))
    toks = entry["tokens"]
    found = sum(1 for t in toks if t in pdf["words"] or t in pdf["fname"] or
                (len(t) >= 5 and t in pdf["compact"]))
    name_ratio = found / len(toks) if toks else 0.0
    name_ok = name_ratio >= 0.5
    ref_ok = bool(entry["PieceRef"]) and len(norm(entry["PieceRef"]).replace(" ", "")) >= 4 and \
        norm(entry["PieceRef"]).replace(" ", "") in pdf["compact"]
    # une facture se rattache à l'écriture d'achat/vente (comptes 6/7), pas à son règlement
    receipt = pdf.get("receipt", False)
    is_invoice = "facture" in pdf["words"] or "invoice" in pdf["words"] or receipt
    bonus = (15 if is_invoice else 3) if entry["has_charge_produit"] else 0
    key = receipt and entry["ttc"] in pdf.get("key", ())
    pts = 40 + (30 if date_ok else 22 if date_fz else 0) + int(30 * name_ratio) + (20 if ref_ok else 0) + bonus + \
        (5 if key else 0)
    criteria = sum([date_ok or date_fz, name_ok, ref_ok])
    if criteria >= 2:
        level = "certain"
    elif criteria == 1:
        level = "probable"
    else:
        level = "faible"
    # ticket de caisse : l'enseigne diffère souvent de la raison sociale du FEC. Le TOTAL payé
    # (ligne TOTAL / MONTANT / CB) + la date exacte suffisent alors à être certain.
    if level == "probable" and key and date_ok:
        level = "certain"
    return {"points": pts, "level": level, "date_ok": date_ok or date_fz, "name_ratio": name_ratio, "ref_ok": ref_ok,
            "key": key}


def match(entries, pdfs, cfg):
    pairs = []
    by_amount = defaultdict(list)
    for e in entries:
        by_amount[e["ttc"]].append(e)
    for p in pdfs:
        for a in p["amounts"]:
            for e in by_amount.get(a, ()):
                s = score(e, p, cfg)
                if s:
                    pairs.append((s["points"], p, e, s))
    pairs.sort(key=lambda x: -x[0])
    best_for_pdf, best_for_entry = defaultdict(list), defaultdict(list)
    for pts, p, e, s in pairs:
        best_for_pdf[p["file"]].append((pts, e, s))
        best_for_entry[id(e)].append((pts, p, s))

    def sig(e):   # deux écritures de même montant, date, tiers et journal sont interchangeables
        return (e["ttc"], e["date"], frozenset(e["tokens"]), e["JournalCode"], e["has_charge_produit"])

    def only_twins(pdf_file, e):
        cands = [x for x in best_for_pdf[pdf_file] if id(x[1]) not in used_entry]
        if not cands:
            return True
        top = cands[0][0]
        return all(sig(x[1]) == sig(e) for x in cands if x[0] >= top - 10)

    results, used_pdf, used_entry = [], set(), set()
    for pts, p, e, s in pairs:
        if p["file"] in used_pdf or id(e) in used_entry:
            continue
        rivals_p = [x for x in best_for_pdf[p["file"]] if x[1] is not e and id(x[1]) not in used_entry and x[0] >= pts - 10]
        rivals_e = [x for x in best_for_entry[id(e)] if x[1] is not p and x[1]["file"] not in used_pdf and x[0] >= pts - 10]
        twins = [x for x in rivals_p if sig(x[1]) == sig(e)]
        rivals_p = [x for x in rivals_p if sig(x[1]) != sig(e)]
        twin_pdfs = [x for x in rivals_e if only_twins(x[1]["file"], e)]
        rivals_e = [x for x in rivals_e if not only_twins(x[1]["file"], e)]
        status = s["level"]
        note = ""
        if rivals_p or rivals_e:
            status = "ambigu"
            others = [r[1]["EcritureNum"] for r in rivals_p] + [r[1]["file"] for r in rivals_e]
            note = "Autres candidats proches : " + ", ".join(others[:5])
        if status != "ambigu" and (twins or twin_pdfs):
            note = ("Écritures identiques (même montant, date et tiers) : %s. Leurs pièces sont interchangeables, "
                    "l'attribution est faite dans l'ordre." % ", ".join([e["PieceRef"]] + [x[1]["PieceRef"] for x in twins]))
        results.append({"pdf": p, "entry": e, "s": s, "status": status, "note": note})
        if status != "ambigu":
            used_pdf.add(p["file"])
            used_entry.add(id(e))
        else:
            used_pdf.add(p["file"])
    return results


SAFE_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def target_name(e, cfg, ext=".pdf"):
    vals = {"PieceRef": e["PieceRef"] or e["EcritureNum"], "EcritureNum": e["EcritureNum"],
            "JournalCode": e["JournalCode"], "Date": e["date"].strftime("%Y%m%d") if e["date"] else "",
            "Tiers": e["tiers_affiche"], "Montant": "%d,%02d" % divmod(e["ttc"], 100)}
    try:
        name = cfg["format_nom"].format(**vals)
    except (KeyError, IndexError, ValueError):
        name = vals["PieceRef"]
    return safe_filename(name)[:150] + ext


def ext_of(fname):
    e = os.path.splitext(fname)[1].lower()
    return ".jpg" if e == ".jpeg" else (".tif" if e == ".tiff" else e)


# --------------------------------------------------------------------------
# Programme principal
# --------------------------------------------------------------------------
def app_folder():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.getcwd()


def ask(q):
    try:
        return input(q).strip().lower()
    except EOFError:
        return ""


LEVELS = {"valide": 4, "certain": 3, "probable": 2, "faible": 1, "ambigu": 0}
LVL_TXT = {"valide": "Validé", "certain": "Certain", "probable": "Probable", "faible": "Faible", "ambigu": "Ambigu"}


def list_pdfs(folder):
    """Pièces du dossier : PDF et photos (JPG, PNG, TIFF…), hors fichiers produits par RefMatch."""
    files, skipped = [], []
    for f in sorted(os.listdir(folder), key=str.lower):
        if not f.lower().endswith(PIECE_EXT) or f.lower().startswith(SKIP_PREFIX):
            continue
        p = os.path.join(folder, f)
        if is_plain_file(p) and os.path.getsize(p) <= MAX_PDF_BYTES:
            files.append(f)
        else:
            skipped.append(f)
    return files, skipped


def piece_info(f, text, how, words):
    n = norm(text)
    ocr = how == "ocr"
    return {"file": f, "how": how, "boxes_src": words,
            "amounts": amounts_in(text) | (amounts_fuzzy(text) if ocr else set()),
            "dates": dates_in(text), "dates_fz": dates_fuzzy(text) if ocr else set(),
            "key": key_amounts(text), "receipt": bool(RECEIPT_RE.search(n)),
            "words": set(n.split()), "compact": n.replace(" ", ""), "fname": norm(f)}


def fec_candidates(pdf, entries, cfg, k=8, query=None, free=None):
    """Lignes du FEC à proposer pour une pièce, avec les critères qui concordent ou non.
    Sans requête : les k meilleures (montant, date, nom, référence). Avec requête : recherche libre
    dans PieceRef, tiers, libellés, montant (« 45,50 ») et date (« 08/01/2026 »)."""
    out = []
    tol = cfg.get("tolerance_jours", 0)
    q = norm(query or "")
    for e in entries:
        if q:
            hay = norm(" ".join([e["PieceRef"], e["EcritureNum"], e["JournalCode"], e["tiers_affiche"], " ".join(e["libelles"]),
                                 money(e["ttc"]), e["date"].strftime("%d/%m/%Y") if e["date"] else ""]))
            if not all(t in hay for t in q.split()):
                continue
        amount = bool(e["ttc"]) and e["ttc"] in pdf["amounts"]
        date = bool(e["date"]) and any(abs((d - e["date"]).days) <= tol for d in pdf["dates"] | pdf.get("dates_fz", set()))
        toks = e["tokens"]
        ratio = (sum(1 for t in toks if t in pdf["words"] or t in pdf["fname"] or (len(t) >= 5 and t in pdf["compact"]))
                 / len(toks)) if toks else 0.0
        ref = bool(e["PieceRef"]) and len(norm(e["PieceRef"]).replace(" ", "")) >= 4 and \
            norm(e["PieceRef"]).replace(" ", "") in pdf["compact"]
        pts = (40 if amount else 0) + (30 if date else 0) + int(30 * ratio) + (20 if ref else 0) + \
            (5 if e["has_charge_produit"] else 0)
        if not q and pts < 30 and free is None:
            continue
        if free is not None and id(e) not in free:
            continue
        out.append({"entry": e, "amount": amount, "date": date, "name_ratio": ratio, "ref": ref, "points": pts})
    out.sort(key=lambda c: (-c["points"], natkey(c["entry"]["PieceRef"])))
    return out[:200 if q else (30 if free is not None else k)]


def fec_match_query(e, query):
    """Recherche type Ctrl+F dans une écriture. Chaque mot doit être trouvé. Un nombre est comparé au TTC
    quel que soit le format (45,5 / 45.50 / 45,50 € / 1 234,56 ; « 45 » trouve 45,00 à 45,99), une date
    à la date de pièce (08/01/2026, 8/1/26, 2026-01-08, 08/01 ou 01/2026), le reste au texte
    (PieceRef, n° d'écriture, journal, tiers, libellés)."""
    q = (query or "").strip()
    if not q:
        return True
    hay = norm(" ".join([e["PieceRef"], e["EcritureNum"], e["JournalCode"], e["tiers_affiche"], " ".join(e["libelles"])]))
    hay_c = hay.replace(" ", "")
    # montants écrits avec espaces des milliers : on les recolle avant de découper
    q = re.sub(r"(?<=\d) (?=\d{3}(?:[.,]\d{1,2})?(?:\D|$))", "", q.replace("€", " ").replace("\u00a0", " "))
    for tok in q.split():
        t = tok.strip(",;")
        m = re.fullmatch(r"(\d+)(?:[.,](\d{1,2}))?", t)
        if m and e["ttc"]:
            euros, dec = int(m.group(1)), m.group(2)
            if dec is not None:
                if e["ttc"] == euros * 100 + int(dec.ljust(2, "0")):
                    continue
            elif e["ttc"] // 100 == euros:
                continue
        d = e["date"]
        if d and re.fullmatch(r"(19|20)\d\d", t) and int(t) == d.year:    # année seule : « 2026 »
            continue
        if d and re.fullmatch(r"[\d/.\-]+", t) and any(c in t for c in "/.-"):
            parts = [x for x in re.split(r"[/.\-]", t) if x]
            try:
                nums = [int(x) for x in parts]
                if len(parts) == 3 and len(parts[0]) == 4:
                    ok = (nums[0], nums[1], nums[2]) == (d.year, d.month, d.day)
                elif len(parts) == 3:
                    ok = (nums[0], nums[1], nums[2] % 100) == (d.day, d.month, d.year % 100)
                elif len(parts) == 2 and len(parts[1]) == 4:
                    ok = (nums[0], nums[1]) == (d.month, d.year)
                elif len(parts) == 2:
                    ok = (nums[0], nums[1]) == (d.day, d.month)
                else:
                    ok = False
            except ValueError:
                ok = False
            if ok:
                continue
        n = norm(t)
        if n and (n in hay or n.replace(" ", "") in hay_c):
            continue
        return False
    return True


def score_entry(pdf, e, cfg):
    """Critères d'une écriture face à une pièce (pour l'affichage et le tri)."""
    tol = cfg.get("tolerance_jours", 0)
    amount = bool(e["ttc"]) and e["ttc"] in pdf["amounts"]
    date = bool(e["date"]) and any(abs((d - e["date"]).days) <= tol for d in pdf["dates"] | pdf.get("dates_fz", set()))
    toks = e["tokens"]
    ratio = (sum(1 for t in toks if t in pdf["words"] or t in pdf["fname"] or (len(t) >= 5 and t in pdf["compact"]))
             / len(toks)) if toks else 0.0
    ref = bool(e["PieceRef"]) and len(norm(e["PieceRef"]).replace(" ", "")) >= 4 and \
        norm(e["PieceRef"]).replace(" ", "") in pdf["compact"]
    pts = (40 if amount else 0) + (30 if date else 0) + int(30 * ratio) + (20 if ref else 0) + \
        (5 if e["has_charge_produit"] else 0)
    return {"entry": e, "amount": amount, "date": date, "name_ratio": ratio, "ref": ref, "points": pts}


def group_tickets(entries, pdfs, results, cfg, files):
    """Note de frais : une seule écriture regroupe plusieurs tickets. On cherche, parmi les pièces sans
    correspondance, l'unique combinaison de tickets dont les TOTAL additionnés font exactement le TTC
    de l'écriture, avec des dates compatibles. Proposé « à valider », jamais coché d'office."""
    used_files = {r["pdf"]["file"] for r in results}
    used_entries = {id(r["entry"]) for r in results if r["status"] != "ambigu"}
    named = {os.path.splitext(f)[0].lower() for f in files}
    free = [p for p in pdfs if p["file"] not in used_files and p["key"]]
    if len(free) < 2:
        return []
    proposals = []
    for e in entries:
        if id(e) in used_entries or not e["ttc"] or not e["date"] or not e["has_charge_produit"]:
            continue
        if (e["PieceRef"] or "").lower() in named:
            continue
        lo, hi = e["date"] - dt.timedelta(days=92), e["date"] + dt.timedelta(days=7)
        cands = []
        for p in free:
            ds = p["dates"] | p["dates_fz"]
            if not ds or not any(lo <= d <= hi for d in ds):
                continue
            opts = sorted(a for a in p["key"] if 0 < a < e["ttc"])
            if opts:
                cands.append((p, opts[-3:]))
        if len(cands) < 2 or len(cands) > 30:
            continue
        sols, target = [], e["ttc"]

        def dfs(i, rest, chosen):
            if len(sols) > 1:
                return
            if rest == 0 and len(chosen) >= 2:
                sols.append(list(chosen))
                return
            if i == len(cands) or rest <= 0:
                return
            p, opts = cands[i]
            for a in opts:
                if a <= rest:
                    chosen.append((p, a))
                    dfs(i + 1, rest - a, chosen)
                    chosen.pop()
            dfs(i + 1, rest, chosen)
        dfs(0, target, [])
        if len(sols) == 1:
            proposals.append((e, sols[0]))
    # une pièce ne peut appartenir qu'à un regroupement
    count = defaultdict(int)
    for e, sol in proposals:
        for p, _ in sol:
            count[p["file"]] += 1
    out = []
    for e, sol in proposals:
        if any(count[p["file"]] > 1 for p, _ in sol):
            continue
        g = {"entry": e, "members": [(p["file"], a) for p, a in sol], "rows": [], "selected": False, "new": ""}
        n = len(sol)
        for i, (p, a) in enumerate(sorted(sol, key=lambda x: natkey(x[0]["file"])), 1):
            r = {"pdf": p, "entry": e, "group": g, "part": a, "status": "probable",
                 "s": {"points": 0, "level": "probable", "date_ok": False, "name_ratio": 0.0, "ref_ok": False, "key": True},
                 "note": "Note de frais : ticket %d/%d (%s €). Les %d tickets additionnés font exactement %s €, "
                         "TTC de %s. Validez pour les réunir dans un seul PDF %s (originaux conservés, renommés regroupe_…)."
                         % (i, n, money(a), n, money(e["ttc"]), e["PieceRef"], e["PieceRef"] + ".pdf")}
            g["rows"].append(r)
            out.append(r)
    return out


def analyze(folder, cfg, progress=None):
    """Lit le FEC et les PDF, propose les correspondances. Ne modifie rien."""
    fecs = find_fec(folder)
    if len(fecs) != 1:
        raise ValueError("Il faut exactement UN fichier FEC (.txt ou .csv) dans le dossier ; trouvé : %d. %s"
                         % (len(fecs), ", ".join(os.path.basename(f) for f in fecs)))
    fec = fecs[0]
    entries = [e for e in read_fec(fec) if e["JournalCode"].upper() not in cfg["journaux_exclus"]]
    files, skipped = list_pdfs(folder)
    wanted = defaultdict(set)          # montant -> dates des écritures (sert à renforcer l'OCR des tickets)
    for e in entries:
        if e["ttc"]:
            wanted[e["ttc"]].add(e["date"])
    pdfs, diag = [], []
    for i, f in enumerate(files, 1):
        if progress:
            progress(i, len(files), f)
        text, how, words = pdf_text(os.path.join(folder, f), cfg, wanted)
        if cfg.get("diagnostic"):
            diag.append("===== %s (%s)\n%s\n" % (f, how, text))
        pdfs.append(piece_info(f, text, how, words))
    if diag:
        with open(os.path.join(folder, "diagnostic_lecture_pdf.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(diag))

    results = match(entries, pdfs, cfg)
    results += group_tickets(entries, pdfs, results, cfg, files)
    for r in results:
        try:
            ent = dict(r["entry"], ttc=r["part"], date=None) if r.get("group") else r["entry"]
            r["zones"] = locate(r["pdf"]["boxes_src"], ent)
        except Exception:
            r["zones"] = {"montant": None, "date": None, "nom": None}
    min_lvl = LEVELS.get(cfg["niveau_min"], 3)
    taken = set(f.lower() for f in files)
    for r in sorted(results, key=lambda r: -LEVELS[r["status"]]):
        r["new"], r["selected"], r["action"] = "", False, "a_verifier"
        if r["status"] == "ambigu":
            continue
        if r.get("group"):
            continue
        new = target_name(r["entry"], cfg, ext_of(r["pdf"]["file"]))
        if new.lower() == r["pdf"]["file"].lower():
            r["new"], r["action"] = new, "deja_bon_nom"
            continue
        base, ext = os.path.splitext(new)
        k = 2
        while new.lower() in taken or any(new.lower()[:-len(ext)] + x in taken for x in PIECE_EXT):
            new = "%s_%d%s" % (base, k, ext)
            k += 1
        taken.add(new.lower())
        r["new"] = new
        if LEVELS[r["status"]] >= min_lvl:
            r["selected"], r["action"] = True, "a_renommer"
    for g in {id(r["group"]): r["group"] for r in results if r.get("group")}.values():
        new = target_name(g["entry"], cfg, ".pdf")
        stem = new[:-4].lower()
        if any(stem + x in taken for x in PIECE_EXT):
            g["new"], g["note_fin"] = "", "une pièce porte déjà le nom %s : regroupement non proposé" % new
            for r in g["rows"]:
                r["new"], r["note"] = "", g["note_fin"]
            continue
        taken.add(new.lower())
        g["new"] = new
        for r in g["rows"]:
            r["new"] = new
            r["action"] = "a_regrouper"
            r["selected"] = g["selected"] = LEVELS[r["status"]] >= min_lvl
    matched = {r["pdf"]["file"] for r in results}
    unmatched = [p for p in pdfs if p["file"] not in matched]
    refs = {e["PieceRef"] for e in entries if e["PieceRef"]}
    for p in unmatched:     # déjà nommée d'après le FEC (ex. note de frais regroupée) : rien à faire
        p["named_ref"] = os.path.splitext(p["file"])[0] in refs
    return {"folder": folder, "fec": fec, "entries": entries, "pdfs": pdfs, "results": results,
            "unmatched": unmatched, "skipped": skipped, "diagnostic": bool(diag)}


def write_report(an):
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    report = os.path.join(an["folder"], "rapport_rapprochement_%s.csv" % stamp)
    with open(report, "w", encoding="utf-8-sig", newline="") as fh:
        w = SafeWriter(fh)
        w.writerow(["PDF", "lecture", "statut", "action", "nouveau_nom", "JournalCode", "EcritureNum",
                    "PieceRef", "date_FEC", "tiers", "montant_TTC", "date_ok", "nom_trouve_%", "ref_trouvee", "remarque"])
        for r in an["results"]:
            e, s = r["entry"], r["s"]
            action = ("a_regrouper" if r.get("group") else "a_renommer") if r["selected"] else r["action"]
            w.writerow([r["pdf"]["file"], r["pdf"]["how"], LVL_TXT[r["status"]], action, r["new"],
                        e["JournalCode"], e["EcritureNum"], e["PieceRef"],
                        e["date"].isoformat() if e["date"] else "", e["tiers_affiche"],
                        money(e["ttc"]), "oui" if s["date_ok"] else "non",
                        int(s["name_ratio"] * 100), "oui" if s["ref_ok"] else "non", r["note"]])
        for p in an["unmatched"]:
            if p.get("named_ref"):
                w.writerow([p["file"], p["how"], "Déjà nommé", "rien", p["file"], "", "", os.path.splitext(p["file"])[0],
                            "", "", "", "", "", "", "Le nom est déjà une PieceRef du FEC"])
                continue
            w.writerow([p["file"], p["how"], "Aucun", "a_traiter_main", "", "", "", "", "", "", "", "", "", "",
                        "Pièce scannée sans texte" if p["how"] == "scanne_sans_ocr"
                        else "Aucun montant TTC du FEC lu dans cette pièce (photo trop abîmée ?)"])
    return report


def natkey(name):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def money(cents):
    return "%d,%02d" % divmod(cents, 100)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


JOURNAL_HEAD = ["ancien_nom", "nouveau_nom", "action", "EcritureNum", "PieceRef", "date_fec", "JournalCode", "sha256",
                "pdf_regroupe", "montant_ticket", "origine"]


def merge_to_pdf(folder, members, dst):
    """Réunit des tickets (PDF ou photos) dans un seul PDF. Rien n'est envoyé nulle part : tout est fait en mémoire
    puis écrit dans le dossier."""
    import io
    from pypdf import PdfReader, PdfWriter
    from PIL import Image, ImageOps
    w = PdfWriter()
    for f in members:
        path = os.path.join(folder, f)
        if f.lower().endswith(IMG_EXT):
            with Image.open(path) as im:
                if im.width * im.height > MAX_PIXELS:
                    raise ValueError("image trop grande : %s" % f)
                im = ImageOps.exif_transpose(im).convert("RGB")
                buf = io.BytesIO()
                im.save(buf, "PDF", resolution=max(72.0, im.width / 3.5))   # ~9 cm de large
            buf.seek(0)
            src = PdfReader(buf)
        else:
            src = PdfReader(path)
        for page in src.pages:
            w.add_page(page)
    with open(dst, "wb") as fh:
        w.write(fh)
    return len(w.pages)


def apply_renames(folder, items):
    """Renomme les pièces choisies (et réunit les tickets d'une note de frais) ; journal pour annuler.
    Retourne (journal, nb traités, nb ignorés)."""
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    journal = os.path.join(folder, "journal_renommage_%s.csv" % stamp)
    done = skipped = 0
    groups = {}
    with open(journal, "w", encoding="utf-8-sig", newline="") as fh:
        w = SafeWriter(fh)
        w.writerow(JOURNAL_HEAD)
        for r in items:
            e = r["entry"]
            if r.get("group"):
                groups.setdefault(id(r["group"]), r["group"])
                continue
            src = os.path.join(folder, r["pdf"]["file"])
            dst = os.path.join(folder, r["new"])
            if os.path.lexists(dst) or os.path.basename(r["new"]) != r["new"] or not is_plain_file(src):
                w.writerow([r["pdf"]["file"], r["new"], "ignore", e["EcritureNum"], e["PieceRef"], "", e["JournalCode"], ""])
                skipped += 1
                continue
            digest = sha256_file(src)          # empreinte AVANT renommage
            os.rename(src, dst)
            w.writerow([r["pdf"]["file"], r["new"], "renomme", e["EcritureNum"], e["PieceRef"],
                        e["date"].isoformat() if e["date"] else "", e["JournalCode"], digest, "", "",
                        "manuel" if r.get("status") == "valide" else "auto"])
            fh.flush()
            done += 1
        for g in groups.values():
            e, new = g["entry"], g["new"]
            members = sorted(g["members"], key=lambda x: natkey(x[0]))
            dst = os.path.join(folder, new)
            ok = new and os.path.basename(new) == new and not os.path.lexists(dst) and \
                all(is_plain_file(os.path.join(folder, f)) for f, _ in members)
            if not ok:
                for f, a in members:
                    w.writerow([f, new, "ignore", e["EcritureNum"], e["PieceRef"], "", e["JournalCode"], "", new, a])
                    skipped += 1
                continue
            digests = {f: sha256_file(os.path.join(folder, f)) for f, _ in members}
            merge_to_pdf(folder, [f for f, _ in members], dst)
            w.writerow(["", new, "cree", e["EcritureNum"], e["PieceRef"], e["date"].isoformat() if e["date"] else "",
                        e["JournalCode"], sha256_file(dst), new, sum(a for _, a in members)])
            for f, a in members:
                kept = safe_filename("regroupe_%s__%s" % (os.path.splitext(new)[0], f))[:200]
                if os.path.lexists(os.path.join(folder, kept)):
                    kept = f
                else:
                    os.rename(os.path.join(folder, f), os.path.join(folder, kept))
                w.writerow([f, kept, "regroupe", e["EcritureNum"], e["PieceRef"],
                            e["date"].isoformat() if e["date"] else "", e["JournalCode"], digests[f], new, a])
                done += 1
            fh.flush()
    return journal, done, skipped


# --------------------------------------------------------------------------
# Contrôle après renommage
# --------------------------------------------------------------------------
def list_pieces_all(folder):
    return [f for f in os.listdir(folder) if f.lower().endswith(PIECE_EXT) and not f.lower().startswith(SKIP_PREFIX)
            and is_plain_file(os.path.join(folder, f))]


def controle(folder, journal, cfg, progress=None):
    """Vérifie un renommage. Retourne (lignes de contrôle, anomalies globales, factures sans pièce, chemin CSV)."""
    fecs = find_fec(folder)
    if len(fecs) != 1:
        raise ValueError("Il faut exactement un FEC dans le dossier pour le contrôle.")
    all_entries = read_fec(fecs[0])
    refs = {e["PieceRef"] for e in all_entries if e["PieceRef"]}
    by_num = {(e["JournalCode"], e["EcritureNum"]): e for e in all_entries}
    by_num_only = defaultdict(list)
    for e in all_entries:
        by_num_only[e["EcritureNum"]].append(e)
    jpath = os.path.join(folder, os.path.basename(journal))
    allrows = list(csv.DictReader(open(jpath, encoding="utf-8-sig"), delimiter=";"))
    rows = [r for r in allrows if r.get("action") in ("renomme", "cree")]
    members = defaultdict(list)
    for r in allrows:
        if r.get("action") == "regroupe":
            members[csv_unsafe(r.get("pdf_regroupe") or "")].append(r)
    checks = []
    for i, r in enumerate(rows, 1):
        new, old = csv_unsafe(r["nouveau_nom"]), csv_unsafe(r["ancien_nom"])
        if progress:
            progress(i, len(rows), new)
        path = os.path.join(folder, new)
        e = by_num.get((r.get("JournalCode", ""), r["EcritureNum"])) or (by_num_only.get(r["EcritureNum"]) or [None])[0]
        stem, ext = os.path.splitext(new)
        c = {"fichier": new, "ancien": old, "PieceRef": r["PieceRef"], "notes": []}
        c["existe"] = is_plain_file(path)
        c["nom_exact"] = stem in refs and ext.lower() in PIECE_EXT and stem == r["PieceRef"]
        want = r.get("sha256") or ""
        if not c["existe"]:
            c["contenu"] = None
        elif not want:
            c["contenu"] = None
            c["notes"].append("empreinte d'origine absente (journal ancien)")
        else:
            c["contenu"] = sha256_file(path) == want
        c["montant"] = c["date"] = c["tiers"] = None
        if r["action"] == "cree":
            # note de frais : PDF réunissant plusieurs tickets
            mem = members.get(new, [])
            c["ancien"] = " + ".join(csv_unsafe(m["ancien_nom"]) for m in mem)
            parts = 0
            intact = True
            for m in mem:
                kept = os.path.join(folder, csv_unsafe(m["nouveau_nom"]))
                if not is_plain_file(kept) or (m.get("sha256") and sha256_file(kept) != m["sha256"]):
                    intact = False
                    c["notes"].append("ticket d'origine absent ou modifié : %s" % csv_unsafe(m["nouveau_nom"]))
                try:
                    parts += int(m.get("montant_ticket") or 0)
                except ValueError:
                    pass
            if c["existe"] and mem:
                try:
                    from pypdf import PdfReader
                    npages = len(PdfReader(path).pages)
                except Exception:
                    npages = -1
                if npages < len(mem):
                    intact = False
                    c["notes"].append("le PDF regroupé n'a que %d page(s) pour %d tickets" % (max(npages, 0), len(mem)))
            c["montant"] = bool(e) and bool(mem) and parts == e["ttc"]
            c["date"] = intact and bool(mem)
            c["notes"].append("note de frais : %d tickets réunis (%s €)" % (len(mem), money(parts)))
        elif c["existe"] and e:
            text, how, _ = pdf_text(path, cfg, {e["ttc"]: {e["date"]}})
            amounts = amounts_in(text) | amounts_fuzzy(text)
            dates = dates_in(text) | dates_fuzzy(text)
            words, compact = set(norm(text).split()), norm(text).replace(" ", "")
            c["montant"] = e["ttc"] in amounts
            tol = cfg.get("tolerance_jours", 0)
            c["date"] = bool(e["date"]) and any(abs((d - e["date"]).days) <= tol for d in dates)
            toks = e["tokens"]
            c["tiers"] = bool(toks) and sum(1 for t in toks if t in words or (len(t) >= 5 and t in compact)) / len(toks) >= 0.5
        elif not e:
            c["notes"].append("écriture introuvable dans le FEC")
        crit = [c["existe"], c["nom_exact"], c["contenu"] is not False, c["montant"], c["date"] or c["tiers"]]
        c["ok"] = all(bool(x) for x in crit) and c["contenu"] is not None
        if r.get("origine") == "manuel":
            # rattachement choisi par l'utilisateur : on vérifie le fichier, la relecture n'est qu'indicative
            c["ok"] = bool(c["existe"] and c["nom_exact"] and c["contenu"])
            c["notes"].append("rattachement validé à la main" +
                              ("" if c["montant"] and (c["date"] or c["tiers"]) else " (montant/date non relus automatiquement)"))
        if c["ok"] and r["action"] != "cree" and r.get("origine") != "manuel" and not (c["date"] and c["tiers"]):
            c["notes"].append("date ou tiers non relu : vérifier visuellement")
        checks.append(c)

    # contrôles globaux sur tout le dossier
    pieces = list_pieces_all(folder)
    anomalies = []
    seen = defaultdict(list)
    for f in pieces:
        seen[os.path.splitext(f)[0].casefold()].append(f)
    for k, fs in seen.items():
        if len(fs) > 1:
            anomalies.append("Plusieurs pièces pour la même PieceRef (à la casse ou à l'extension près) : " + ", ".join(fs))
    for f in pieces:
        stem = os.path.splitext(f)[0]
        m = re.match(r"^(.*)_(\d+)$", stem)
        if m and m.group(1) in refs:
            anomalies.append("Suffixe en trop : %s (ne sera pas lié, la PieceRef est %s)" % (f, m.group(1)))
        if stem not in refs and stem.casefold() in {x.casefold() for x in refs}:
            anomalies.append("Casse différente de la PieceRef du FEC : %s" % f)
    named = {os.path.splitext(f)[0] for f in pieces}
    missing = sorted({e["PieceRef"] for e in all_entries
                      if e["PieceRef"] and e["has_charge_produit"] and e["tiers"] and e["PieceRef"] not in named})

    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out = os.path.join(folder, "controle_renommage_%s.csv" % stamp)
    yn = lambda v: "non vérifiable" if v is None else ("OK" if v else "ÉCHEC")
    with open(out, "w", encoding="utf-8-sig", newline="") as fh:
        w = SafeWriter(fh)
        w.writerow(["fichier", "ancien_nom", "PieceRef", "resultat", "fichier_present", "nom_=_PieceRef_exacte",
                    "contenu_identique", "montant_relu", "date_relue", "tiers_relu", "remarques"])
        for c in checks:
            w.writerow([c["fichier"], c["ancien"], c["PieceRef"], "CONFORME" if c["ok"] else "A VÉRIFIER",
                        yn(c["existe"]), yn(c["nom_exact"]), yn(c["contenu"]), yn(c["montant"]), yn(c["date"]),
                        yn(c["tiers"]), " ; ".join(c["notes"])])
        w.writerow([])
        for a in anomalies:
            w.writerow(["ANOMALIE", a])
        for m in missing:
            w.writerow(["FACTURE SANS PIECE", m])
    return checks, anomalies, missing, out


def last_journal(folder):
    js = sorted(f for f in os.listdir(folder) if f.startswith("journal_renommage_") and f.endswith(".csv"))
    return js[-1] if js else None


def run(folder, apply_mode, cfg, interactive):
    print("%s v%s  —  dossier : %s" % (APP, VERSION, folder))
    print("Traitement 100 % local. Aucune donnée n'est envoyée sur Internet.\n")

    def prog(i, n, f):
        print("\rLecture des pièces : %d/%d" % (i, n), end="", flush=True)
    an = analyze(folder, cfg, prog)
    print()
    if an["skipped"]:
        print("PDF ignorés (lien, raccourci ou fichier > 50 Mo) : " + ", ".join(an["skipped"][:10]))
    report = write_report(an)
    planned = [r for r in an["results"] if r["selected"]]
    n_amb = sum(1 for r in an["results"] if r["status"] == "ambigu")
    n_ver = sum(1 for r in an["results"] if r["action"] == "a_verifier") - n_amb
    n_grp = len({id(r["group"]) for r in an["results"] if r.get("group") and r["new"]})
    print("Résultat : %d pièces, %d à renommer, %d à vérifier, %d ambiguës, %d sans correspondance, "
          "%d note(s) de frais à valider (dans la fenêtre)."
          % (len(an["pdfs"]), len(planned), n_ver, n_amb, sum(1 for p in an["unmatched"] if not p.get("named_ref")), n_grp))
    print("Rapport détaillé : %s" % os.path.basename(report))
    if not planned:
        return 0
    if not apply_mode:
        if not interactive:
            print("Simulation uniquement (rien n'a été renommé).")
            return 0
        for r in planned[:10]:
            print("  %s  ->  %s" % (r["pdf"]["file"], r["new"]))
        if ask("\nRenommer ces %d PDF maintenant ? Tapez OUI pour confirmer : " % len(planned)) != "oui":
            print("Aucun fichier renommé.")
            return 0
    journal, done, _ = apply_renames(folder, planned)
    print("%d pièces renommées. Journal (sert à annuler) : %s" % (done, os.path.basename(journal)))
    checks, anomalies, missing, out = controle(folder, journal, cfg)
    print("Contrôle : %d/%d conformes, %d anomalie(s), %d facture(s) du FEC sans pièce. Détail : %s"
          % (sum(c["ok"] for c in checks), len(checks), len(anomalies), len(missing), os.path.basename(out)))
    return 0


def undo(folder, journal):
    journal = os.path.join(folder, os.path.basename(journal))
    if not is_plain_file(journal):
        return 0
    rows = list(csv.DictReader(open(journal, encoding="utf-8-sig"), delimiter=";"))
    n = 0
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    for r in reversed(rows):
        if r.get("action") == "cree":
            # aucun fichier n'est jamais supprimé : le PDF regroupé est mis de côté sous le nom annule_…
            new = csv_unsafe(r["nouveau_nom"])
            src = os.path.join(folder, new)
            if os.path.basename(new) == new and is_plain_file(src):
                os.rename(src, os.path.join(folder, "annule_%s_%s" % (stamp, new)))
            continue
        if r.get("action") not in ("renomme", "regroupe"):
            continue
        old, new = csv_unsafe(r["ancien_nom"]), csv_unsafe(r["nouveau_nom"])
        if os.path.basename(old) != old or os.path.basename(new) != new:
            continue
        src, dst = os.path.join(folder, new), os.path.join(folder, old)
        if is_plain_file(src) and not os.path.lexists(dst):
            os.rename(src, dst)
            n += 1
    return n


# --------------------------------------------------------------------------
# Interface graphique (Tk, native Windows : ni serveur, ni navigateur)
# --------------------------------------------------------------------------
def gui_main(folder, diagnostic=False):
    import queue
    import threading
    import tkinter as tk
    from tkinter import messagebox, ttk

    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    # ---- charte graphique : bleu nuit, vert d'eau, accent orange, police Poppins (embarquée)
    NAVY, BG, CARD, LINE = "#1C2C42", "#15233A", "#1A2A40", "#2C3F57"
    TEAL, TEAL_D, ORANGE, RED, BLUE = "#5DBE9F", "#4AA588", "#E9A23B", "#E5786A", "#8AB8F0"
    TEXT, MUTED, LABEL, ACCENT = "#FFFFFF", "#9FB0C2", "#B7C3D0", TEAL
    COLORS = {"valide": ("#1E3452", BLUE), "certain": ("#16333A", TEAL), "probable": ("#352F24", ORANGE),
              "ambigu": ("#3E2631", RED), "aucun": ("#1B293C", MUTED), "fait": ("#1F3148", "#C9D5E3")}

    root = tk.Tk()
    root.title("%s %s" % (APP, VERSION))
    root.geometry("1280x800")
    root.minsize(1040, 640)
    root.configure(bg=BG)

    import tkinter.font as tkfont
    fams = set(tkfont.families(root))
    FONT = "Poppins" if "Poppins" in fams else ("Segoe UI" if os.name == "nt" else "DejaVu Sans")
    SEMI = ("Poppins SemiBold", "normal") if "Poppins SemiBold" in fams else (FONT, "bold")

    def F(size, w="normal"):
        if w == "semi":
            return (SEMI[0], size, SEMI[1])
        return (FONT, size, w)

    def caps(t):
        """Petits libellés en majuscules espacées, comme sur la maquette."""
        return "  ".join(" ".join(word) for word in t.upper().split())

    # pastilles arrondies (dessinées en 4x puis réduites : bords lissés)
    from PIL import Image as _Im, ImageDraw as _Dr
    import base64 as _b64
    import io as _io
    _keep = []

    def pill_img(fill, outline=None, h=36, r=None, bg=None):
        k, w = 4, h * 2
        r = h // 2 if r is None else r
        im = _Im.new("RGBA", (w * k, h * k), bg or (0, 0, 0, 0))
        d = _Dr.Draw(im)
        d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius=r * k, fill=fill,
                            outline=outline, width=(2 * k if outline else 0))
        im = im.resize((w, h), _Im.LANCZOS)
        buf = _io.BytesIO()
        im.save(buf, "PNG")
        ph = tk.PhotoImage(data=_b64.b64encode(buf.getvalue()), master=root)
        _keep.append(ph)
        return ph

    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", font=F(10), background=BG, foreground=TEXT, bordercolor=LINE, lightcolor=BG, darkcolor=BG,
                 troughcolor=BG, focuscolor=TEAL, selectbackground="#2C5E5A", selectforeground=TEXT,
                 fieldbackground=CARD, insertcolor=TEXT, arrowcolor=MUTED)
    st.configure("Treeview", rowheight=32, font=F(10), background=CARD, fieldbackground=CARD, foreground=TEXT,
                 borderwidth=0, relief="flat")
    st.configure("Treeview.Heading", font=F(8, "semi"), background=NAVY, foreground=TEAL, relief="flat",
                 padding=(8, 8), borderwidth=0, lightcolor=NAVY, darkcolor=NAVY, bordercolor=NAVY)
    st.map("Treeview.Heading", background=[("active", "#22354E")])
    st.map("Treeview", background=[("selected", "#2C5E5A")], foreground=[("selected", TEXT)])
    st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    for nm, fill, fg, hov, dis in (("Primary", TEAL, "#0E1C2B", "#74CDB0", "#2F5A55"),
                                    ("Review", ORANGE, "#1B1406", "#F2B75E", "#5A4628"),
                                    ("Ghost", CARD, TEXT, "#22354E", CARD)):
        outline = LINE if nm == "Ghost" else None
        n, a, d_ = pill_img(fill, outline), pill_img(hov, outline), pill_img(dis, outline)
        st.element_create(nm + ".pill", "image", n, ("disabled", d_), ("pressed", a), ("active", a),
                          border=(17, 17), padding=0, sticky="nsew")
        st.layout(nm + ".TButton", [(nm + ".pill", {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})])
        st.configure(nm + ".TButton", font=F(10, "semi") if nm != "Ghost" else F(10), foreground=fg,
                     background=BG, padding=(18, 7), anchor="center")
        st.map(nm + ".TButton", foreground=[("disabled", "#7E8C9C" if nm != "Ghost" else "#5E6E80")],
               background=[("disabled", BG), ("active", BG), ("pressed", BG)])
    st.configure("Primary.TButton", padding=(22, 8))
    st.configure("TProgressbar", troughcolor="#24364D", background=TEAL, thickness=6, borderwidth=0,
                 lightcolor=TEAL, darkcolor=TEAL, bordercolor=NAVY)
    st.configure("Vertical.TScrollbar", background=LINE, troughcolor=CARD, bordercolor=CARD, arrowcolor=MUTED,
                 lightcolor=LINE, darkcolor=LINE, gripcount=0)
    st.map("Vertical.TScrollbar", background=[("active", "#3B5470")])
    st.configure("TEntry", fieldbackground=CARD, foreground=TEXT, bordercolor=LINE, lightcolor=CARD,
                 insertcolor=TEXT, padding=6)
    st.map("TEntry", bordercolor=[("focus", TEAL)])
    st.configure("TCombobox", fieldbackground=CARD, background=CARD, foreground=TEXT, arrowcolor=TEAL,
                 bordercolor=LINE, lightcolor=CARD, darkcolor=CARD, padding=4)
    st.map("TCombobox", fieldbackground=[("readonly", CARD)], foreground=[("readonly", TEXT)],
           selectbackground=[("readonly", CARD)], selectforeground=[("readonly", TEXT)])
    root.option_add("*TCombobox*Listbox.background", CARD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", "#2C5E5A")
    root.option_add("*TCombobox*Listbox.font", F(10))
    st.configure("TCheckbutton", background=BG, foreground=TEXT, indicatorbackground=CARD,
                 indicatorforeground=TEAL, upperbordercolor=LINE, lowerbordercolor=LINE, font=F(9))
    st.map("TCheckbutton", background=[("active", BG)], indicatorbackground=[("selected", CARD)])
    st.configure("TPanedwindow", background=BG)
    st.configure("Sash", sashthickness=8, background=BG, bordercolor=BG, lightcolor=BG)

    def hero(parent, height, draw_content):
        """Bandeau à fond dégradé bleu nuit et grandes diagonales, comme la maquette."""
        cv = tk.Canvas(parent, height=height, bg=BG, highlightthickness=0, bd=0)
        cv._img = None

        def paint(_ev=None):
            w = max(cv.winfo_width(), 200)
            h = height
            base = _Im.new("RGB", (2, 2))
            base.putpixel((0, 0), (0x22, 0x34, 0x4E)); base.putpixel((1, 0), (0x1A, 0x2B, 0x43))
            base.putpixel((0, 1), (0x1A, 0x2A, 0x41)); base.putpixel((1, 1), (0x15, 0x23, 0x3A))
            im = base.resize((w, h), _Im.BILINEAR)
            ov = _Im.new("RGBA", (w, h), (0, 0, 0, 0))
            d = _Dr.Draw(ov)
            for x0, wd, a in ((-0.10, 0.22, 16), (0.30, 0.10, 10), (0.62, 0.30, 12), (0.95, 0.12, 9)):
                X, W = x0 * w, wd * w
                d.polygon([(X, h), (X + W, h), (X + W + h * 1.4, 0), (X + h * 1.4, 0)], fill=(255, 255, 255, a))
            im = _Im.alpha_composite(im.convert("RGBA"), ov).convert("RGB")
            buf = _io.BytesIO()
            im.save(buf, "PNG")
            cv._img = tk.PhotoImage(data=_b64.b64encode(buf.getvalue()), master=cv)
            cv.delete("all")
            cv.create_image(0, 0, image=cv._img, anchor="nw")
            draw_content(cv, w, h)

        cv.bind("<Configure>", paint)
        return cv

    def rich_title(cv, x, y, parts, size=24):
        """Titre en deux couleurs : partie vert d'eau puis partie blanche."""
        for txt, col in parts:
            it = cv.create_text(x, y, text=txt, fill=col, font=F(size, "bold"), anchor="w")
            x = cv.bbox(it)[2]
        return x

    def pill(cv, x, y, text, filled=True, color=TEAL, anchor="w"):
        """Pastille arrondie dessinée dans un canevas ; renvoie sa largeur."""
        t = cv.create_text(0, 0, text=text, font=F(8, "semi"), fill="#0E1C2B" if filled else color, anchor="w")
        x0, y0, x1, y1 = cv.bbox(t)
        w, h = (x1 - x0) + 30, 26
        if anchor == "e":
            x -= w
        r = h / 2
        fc = color if filled else "#20344B"
        cv.create_oval(x, y - r, x + h, y + r, fill=fc, outline=fc)
        cv.create_oval(x + w - h, y - r, x + w, y + r, fill=fc, outline=fc)
        cv.create_rectangle(x + r, y - r, x + w - r, y + r, fill=fc, outline=fc)
        cv.tag_raise(t)
        cv.coords(t, x + 15, y)
        return w

    # ---- en-tête
    head_state = {"fec": "", "n": ""}

    def draw_head(cv, w, h):
        cv.create_text(28, 26, text=caps(APP), font=F(9, "semi"), fill=TEXT, anchor="w")
        cv.create_text(w - 28, 26, text="◆  " + caps("100 % local · hors ligne"), font=F(9, "semi"),
                       fill=TEAL, anchor="e")
        rich_title(cv, 26, 74, (("Rapprochement", TEAL), (" des pièces avec le FEC", TEXT)), size=24)
        cv.create_text(28, 118, text=caps("Pièces renommées selon la PieceRef pour l'import"),
                       font=F(8, "semi"), fill=LABEL, anchor="w")
        x = 28
        if head_state["fec"]:
            x += pill(cv, x + 0, 150, caps("FEC")) + 8
            x += pill(cv, x, 150, head_state["fec"], filled=False) + 8
            pill(cv, x, 150, head_state["n"], filled=False)
        else:
            pill(cv, x, 150, caps("Analyse en cours"), filled=False)

    head = hero(root, 178, draw_head)
    head.pack(fill="x")

    sub = tk.Frame(root, bg=BG, padx=26, pady=8)
    sub.pack(fill="x")
    btn_review = ttk.Button(sub, text="Pièces à vérifier", style="Review.TButton")
    btn_review.pack(side="right")
    info = tk.Label(sub, text="Dossier : " + folder, font=F(9), fg=MUTED, bg=BG, anchor="w")
    info.pack(side="left", fill="x", expand=True)
    _info_cfg = info.configure

    def _info_set(**kw):      # le texte « Dossier · FEC · écritures » alimente aussi les pastilles de l'en-tête
        t = kw.get("text", "")
        m = re.search(r"FEC : (.+?) \((\d+) écritures\)\s+(\d+) pièces", t)
        if m:
            head_state.update(fec=m.group(1), n="%s écritures  ·  %s pièces" % (m.group(2), m.group(3)))
            head.event_generate("<Configure>")
            kw["text"] = "Dossier : " + folder
        _info_cfg(**kw)
    info.configure = _info_set

    # ---- synthèse : un panneau arrondi en colonnes, comme le « calendrier » de la maquette
    card_vals = {}
    SUM = (("certain", "Certains", "rattachées au FEC", TEAL), ("probable", "À valider", "proposition à confirmer", ORANGE),
           ("ambigu", "Ambigus", "plusieurs lignes possibles", RED), ("aucun", "Sans correspondance", "à relier à la main", LABEL),
           ("fait", "Sélectionnés", "seront renommées", BLUE))
    summ = tk.Canvas(root, height=122, bg=BG, highlightthickness=0, bd=0)
    summ.pack(fill="x", padx=24, pady=(2, 6))
    sum_vals = {k: "–" for k, *_ in SUM}

    class _Val:
        def __init__(self, k):
            self.k = k

        def configure(self, text=""):
            sum_vals[self.k] = text
            draw_summary()

    def draw_summary(_ev=None):
        cv = summ
        cv.delete("all")
        w, h = max(cv.winfo_width(), 400), 122
        r = 12
        x0, y0, x1, y1 = 1, 1, w - 2, h - 2
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1,
               x0, y1 - r, x0, y0 + r, x0, y0]
        cv.create_polygon(pts, smooth=True, fill=CARD, outline=LINE)
        cv.create_text(22, 22, text=caps("Le dossier"), font=F(8, "semi"), fill=LABEL, anchor="w")
        cw = (w - 44) / len(SUM)
        for i, (k, t, sub_t, col) in enumerate(SUM):
            x = 22 + i * cw
            cv.create_line(x, 42, x, 106, fill="#2F4A66", width=2)
            cv.create_text(x + 16, 50, text=caps(t), font=F(8, "semi"), fill=col, anchor="w")
            cv.create_text(x + 16, 78, text=sum_vals[k], font=F(18, "bold"), fill=TEXT, anchor="w")
            cv.create_text(x + 16, 100, text=sub_t, font=F(9), fill=MUTED, anchor="w")

    summ.bind("<Configure>", draw_summary)
    for k, *_ in SUM:
        card_vals[k] = _Val(k)

    # ---- tableau
    body = tk.Frame(root, bg=BG, padx=24, pady=4)
    body.pack(fill="both", expand=True)
    tk.Label(body, text=caps("Pièces du dossier"), font=F(8, "semi"), fg=LABEL, bg=BG, anchor="w").pack(fill="x", pady=(0, 6))
    tbox = tk.Frame(body, bg=CARD, highlightthickness=1, highlightbackground=LINE)
    tbox.pack(fill="both", expand=True)
    cols = ("sel", "pdf", "new", "statut", "tiers", "montant", "date", "criteres")
    tree = ttk.Treeview(tbox, columns=cols, show="headings", selectmode="browse")
    for c, t, w, anc in (("sel", "✓", 44, "center"), ("pdf", "Pièce actuelle", 220, "w"), ("new", "Nouveau nom (PieceRef)", 220, "w"),
                         ("statut", "Statut", 120, "center"), ("tiers", "Tiers / libellé", 210, "w"),
                         ("montant", "TTC", 130, "e"), ("date", "Date FEC", 100, "center"),
                         ("criteres", "Mt · Date · Nom · Réf", 170, "center")):
        tree.heading(c, text=t.upper() if c != "sel" else t)
        tree.column(c, width=w, anchor=anc, stretch=c in ("pdf", "new", "tiers"))
    for key, (bgc, fgc) in COLORS.items():
        tree.tag_configure(key, background=bgc)
    sb = ttk.Scrollbar(tbox, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")

    detail = tk.Label(root, text="Survolez une ligne pour voir l'aperçu (montant, date, nom). Cliquez sur la case ✓ pour ajouter ou retirer une pièce. Double-clic : pièce incertaine → vérification avec le FEC ; sinon ouvre la pièce.",
                      font=F(9), fg=MUTED, bg=BG, anchor="w", justify="left", padx=26, pady=4, wraplength=1200)
    detail.pack(fill="x")

    # ---- barre d'actions
    bar = tk.Frame(root, bg=NAVY, padx=24, pady=12, highlightthickness=1, highlightbackground=LINE)
    bar.pack(fill="x", side="bottom", before=head)       # réservée en premier : toujours visible
    detail.pack_forget()
    detail.pack(fill="x", side="bottom", before=head)
    for nm in ("Primary", "Ghost", "Review"):
        st.configure("Bar%s.TButton" % nm, background=NAVY)
        st.layout("Bar%s.TButton" % nm, st.layout(nm + ".TButton"))
        st.configure("Bar%s.TButton" % nm, **{k: st.lookup(nm + ".TButton", k) for k in ("font", "foreground", "padding")})
        st.map("Bar%s.TButton" % nm, foreground=[("disabled", "#7E8C9C" if nm != "Ghost" else "#5E6E80")],
               background=[("disabled", NAVY), ("active", NAVY), ("pressed", NAVY)])
    brow = tk.Frame(bar, bg=NAVY)
    brow.pack(side="bottom", fill="x")
    btn_apply = ttk.Button(brow, text="Renommer la sélection", style="BarPrimary.TButton")
    btn_apply.pack(side="right")
    btn_undo = ttk.Button(brow, text="Annuler le dernier renommage", style="BarGhost.TButton")
    btn_undo.pack(side="right", padx=8)
    btn_report = ttk.Button(brow, text="Ouvrir le rapport", style="BarGhost.TButton")
    btn_report.pack(side="right")
    btn_folder = ttk.Button(brow, text="Ouvrir le dossier", style="BarGhost.TButton")
    btn_folder.pack(side="right", padx=8)
    btn_ctrl = ttk.Button(brow, text="Contrôler", style="BarGhost.TButton")
    btn_ctrl.pack(side="right", padx=(0, 8))
    btn_rescan = ttk.Button(brow, text="Réanalyser", style="BarGhost.TButton")
    btn_rescan.pack(side="right")

    left = tk.Frame(bar, bg=NAVY)
    left.pack(side="top", fill="x", pady=(0, 8))
    status = tk.Label(left, text="", font=F(9), fg=MUTED, bg=NAVY, anchor="w")
    status.pack(fill="x")
    prog = ttk.Progressbar(left, mode="determinate", length=260)
    prog.pack(side="right")
    status.pack_forget()
    status.pack(side="left", fill="x", expand=True)

    state = {"an": None, "report": None, "rows": {}, "busy": False}
    q = queue.Queue()

    def set_busy(b):
        state["busy"] = b
        for w in (btn_apply, btn_undo, btn_report, btn_rescan, btn_ctrl, btn_review):
            w.state(["disabled"] if b else ["!disabled"])
        if not b:
            refresh_buttons()

    def refresh_buttons():
        an = state["an"]
        n = sum(1 for r in an["results"] if r["selected"]) if an else 0
        btn_apply.configure(text="Renommer la sélection (%d)" % n)
        btn_apply.state(["!disabled"] if n and not state["busy"] else ["disabled"])
        btn_undo.state(["!disabled"] if last_journal(folder) and not state["busy"] else ["disabled"])
        btn_ctrl.state(["!disabled"] if last_journal(folder) and not state["busy"] else ["disabled"])
        btn_report.state(["!disabled"] if state["report"] and not state["busy"] else ["disabled"])
        card_vals["fait"].configure(text=str(n))

    def crit(r):
        if r.get("group"):
            return "somme des tickets ✔"
        s = r["s"]
        return "  ".join(["✔", "✔" if s["date_ok"] else "✘", "✔" if s["name_ratio"] >= 0.5 else "✘",
                          "✔" if s["ref_ok"] else "✘"])

    def fill():
        an = state["an"]
        tree.delete(*tree.get_children())
        state["rows"].clear()
        order = sorted(an["results"], key=lambda r: (-LEVELS[r["status"]], bool(r.get("group")),
                                                     r["entry"]["PieceRef"] if r.get("group") else "",
                                                     natkey(r["pdf"]["file"])))
        for r in order:
            e = r["entry"]
            mt = money(e["ttc"]) + " €"
            if r["action"] == "deja_bon_nom":
                sel, stat, tag = "•", "Déjà nommé", "fait"
            elif r["status"] == "ambigu":
                sel, stat, tag = "", "Ambigu", "ambigu"
            elif r.get("group"):
                sel, stat, tag = ("☑" if r["group"]["selected"] else "☐") if r["new"] else "", "Note de frais", "probable"
                mt = "%s / %s €" % (money(r["part"]), money(e["ttc"]))
            else:
                sel, stat, tag = ("☑" if r["selected"] else "☐"), LVL_TXT[r["status"]], r["status"]
            iid = tree.insert("", "end", values=(sel, r["pdf"]["file"], r["new"] or "—", stat, e["tiers_affiche"],
                                                 mt, e["date"].strftime("%d/%m/%Y") if e["date"] else "",
                                                 crit(r)), tags=(tag,))
            state["rows"][iid] = r
        for p in sorted(an["unmatched"], key=lambda p: natkey(p["file"])):
            why = "Pièce illisible : à rattacher à la main" if p["how"] in ("scanne_sans_ocr", "illisible") \
                else "Aucun montant du FEC lu : à vérifier à la main"
            if p.get("named_ref"):
                iid = tree.insert("", "end", values=("•", p["file"], p["file"], "Déjà nommé", "Nom = PieceRef du FEC",
                                                     "", "", ""), tags=("fait",))
                state["rows"][iid] = {"pdf": p, "none": True}
                continue
            iid = tree.insert("", "end", values=("", p["file"], "—", "Aucun", why, "", "", ""), tags=("aucun",))
            state["rows"][iid] = {"pdf": p, "none": True}
        c = {k: 0 for k in COLORS}
        for r in an["results"]:
            if r["action"] != "deja_bon_nom":
                c[r["status"] if r["status"] in c else "probable"] += 1
        c["aucun"] = sum(1 for p in an["unmatched"] if not p.get("named_ref"))
        c["certain"] += c["valide"]
        lst = review_list()
        nrev = sum(1 for p in lst if not p.get("ignored") and (result_of(p) or {}).get("status") != "valide")
        btn_review.configure(text="Pièces à vérifier : %d  ▶" % nrev)
        btn_review.state(["!disabled"] if lst and not state["busy"] else ["disabled"])
        for k in ("certain", "probable", "ambigu", "aucun"):
            card_vals[k].configure(text=str(c[k]))
        refresh_buttons()

    def on_click(ev):
        if tree.identify_region(ev.x, ev.y) != "cell" or tree.identify_column(ev.x) != "#1":
            return
        iid = tree.identify_row(ev.y)
        r = state["rows"].get(iid)
        if not r or r.get("none") or r["status"] == "ambigu" or r["action"] == "deja_bon_nom" or state["busy"] \
                or not r["new"]:
            return
        if r.get("group"):     # les tickets d'une note de frais se cochent ensemble
            g = r["group"]
            g["selected"] = not g["selected"]
            for k, x in state["rows"].items():
                if x.get("group") is g:
                    x["selected"] = g["selected"]
                    tree.set(k, "sel", "☑" if g["selected"] else "☐")
            refresh_buttons()
            return
        r["selected"] = not r["selected"]
        tree.set(iid, "sel", "☑" if r["selected"] else "☐")
        refresh_buttons()

    def on_select(_ev):
        sel = tree.selection()
        r = state["rows"].get(sel[0]) if sel else None
        if not r:
            return
        if r.get("none"):
            detail.configure(text="%s : aucune écriture du FEC ne correspond (montant TTC introuvable). À rattacher à la main."
                             % r["pdf"]["file"])
            return
        e, s = r["entry"], r["s"]
        txt = "%s  →  %s    |  Journal %s · écriture %s · PieceRef %s · %s € · %s    |  Date %s · Nom trouvé à %d %% · Réf %s" % (
            r["pdf"]["file"], r["new"] or "(non renommé)", e["JournalCode"], e["EcritureNum"], e["PieceRef"],
            money(e["ttc"]), e["tiers_affiche"], "trouvée" if s["date_ok"] else "absente",
            int(s["name_ratio"] * 100), "trouvée" if s["ref_ok"] else "absente")
        if r.get("group"):
            txt = "%s  →  réuni dans %s    |  Journal %s · écriture %s · PieceRef %s · %s · %s\n%s" % (
                r["pdf"]["file"], r["new"] or "(non proposé)", e["JournalCode"], e["EcritureNum"], e["PieceRef"],
                e["tiers_affiche"], e["date"].strftime("%d/%m/%Y") if e["date"] else "", r["note"])
        elif r["status"] == "ambigu":
            txt += "\n⚠ " + r["note"] + " — à traiter à la main, rien ne sera renommé."
        elif r["note"]:
            txt += "\nℹ " + r["note"]
        detail.configure(text=txt)

    def on_double(ev):
        r = state["rows"].get(tree.identify_row(ev.y))
        if r and not state["busy"] and any(p is r["pdf"] for p in review_list()):
            open_review(r["pdf"]["file"])      # pièce incertaine : on ouvre la vérification avec le FEC
            return
        if r:
            try:
                os.startfile(os.path.join(folder, r["pdf"]["file"]))
            except Exception:
                pass

    tree.bind("<Button-1>", on_click, add="+")
    tree.bind("<<TreeviewSelect>>", on_select)
    tree.bind("<Double-1>", on_double)

    # ---- aperçu au survol : zooms sur le montant, la date et le nom
    import base64
    import io
    from PIL import ImageDraw
    ZC = {"montant": "#2FA37F", "date": "#3B82F6", "nom": "#E08A1E"}
    page_cache = {}
    pv = {"win": None, "iid": None, "job": None, "imgs": []}

    def page_image(fname, pno):
        key = (fname, pno)
        if key not in page_cache:
            if fname.lower().endswith(IMG_EXT):
                from PIL import Image, ImageOps
                with Image.open(os.path.join(folder, fname)) as im:
                    if im.width * im.height > MAX_PIXELS:
                        raise ValueError("image trop grande")
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    if max(im.size) > 2400:
                        k = 2400 / max(im.size)
                        im = im.resize((int(im.width * k), int(im.height * k)))
                    page_cache[key] = im
            else:
                import pypdfium2 as pdfium
                pdf = pdfium.PdfDocument(os.path.join(folder, fname))
                try:
                    w_, h_ = pdf[min(pno, len(pdf) - 1)].get_size()
                    page_cache[key] = pdf[min(pno, len(pdf) - 1)].render(
                        scale=min(2.2, 2400 / max(w_, h_, 1))).to_pil().convert("RGB")
                finally:
                    pdf.close()
            if len(page_cache) > 12:
                page_cache.pop(next(iter(page_cache)))
        return page_cache[key]

    def photo(im):
        buf = io.BytesIO()
        im.save(buf, "PNG")
        ph = tk.PhotoImage(data=base64.b64encode(buf.getvalue()))
        pv["imgs"].append(ph)
        return ph

    def fit(im, mw, mh):
        k = min(mw / im.width, mh / im.height)
        return im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))))

    def hide_preview(*_):
        if pv["job"]:
            root.after_cancel(pv["job"])
            pv["job"] = None
        if pv["win"]:
            pv["win"].destroy()
            pv["win"] = None
        pv["iid"], pv["imgs"] = None, []

    def show_preview(iid, x, y):
        pv["job"] = None
        r = state["rows"].get(iid)
        if not r:
            return
        try:
            fname = r["pdf"]["file"]
            zones = {} if r.get("none") else r.get("zones") or {}
            pno = next((z[0] for z in zones.values() if z), 0)
            page = page_image(fname, pno)
        except Exception:
            return
        W, H = page.size
        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.configure(bg=TEAL)
        pv["win"] = win
        box = tk.Frame(win, bg=CARD, padx=16, pady=14)
        box.pack(padx=1, pady=1)
        title = fname + ("" if r.get("none") else "  →  " + (r["new"] or "non renommé"))
        tk.Label(box, text=title, font=F(10, "semi"), fg=TEXT, bg=CARD).grid(row=0, column=0, columnspan=2, sticky="w")
        thumb = page.copy()
        d = ImageDraw.Draw(thumb)
        for key, z in zones.items():
            if z and z[0] == pno:
                d.rectangle((z[1] * W - 6, z[2] * H - 6, z[3] * W + 6, z[4] * H + 6), outline=ZC[key], width=6)
        tk.Label(box, image=photo(fit(thumb, 300, 420)), bg=CARD, bd=0, highlightthickness=1, highlightbackground=LINE).grid(
            row=1, column=0, rowspan=3, padx=(0, 14), pady=(8, 0), sticky="n")
        if r.get("none"):
            tk.Label(box, text="Aucune écriture du FEC ne correspond à cette pièce\n(ou la photo est trop abîmée pour être lue).\nPage entière affichée.",
                     font=F(10), fg=MUTED, bg=CARD, justify="left").grid(row=1, column=1, sticky="nw", pady=8)
        else:
            e = r["entry"]
            vals = {"montant": ("Montant du ticket : %s € (note de frais %s : %s €)" % (money(r["part"]), e["PieceRef"],
                                money(e["ttc"]))) if r.get("group") else "Montant TTC attendu : %s €" % money(e["ttc"]),
                    "date": "Date attendue : %s" % (e["date"].strftime("%d/%m/%Y") if e["date"] else "—"),
                    "nom": "Tiers attendu : %s" % e["tiers_affiche"]}
            if r.get("group"):
                vals["date"] = "Note de frais du %s : le ticket est daté avant" % (
                    e["date"].strftime("%d/%m/%Y") if e["date"] else "—")
                vals["nom"] = "Salarié : %s (le ticket porte le nom du commerçant)" % e["tiers_affiche"]
            for i, key in enumerate(("montant", "date", "nom")):
                f = tk.Frame(box, bg=CARD)
                f.grid(row=1 + i, column=1, sticky="nw", pady=(8, 0))
                tk.Label(f, text=vals[key], font=F(9, "semi"), fg={"montant": TEAL, "date": BLUE, "nom": ORANGE}[key], bg=CARD).pack(anchor="w")
                z = zones.get(key)
                if z:
                    pg = thumb if z[0] == pno else page_image(fname, z[0])
                    PW, PH = pg.size
                    padx, pady = 0.05 * PW, 0.018 * PH
                    crop = pg.crop((max(0, z[1] * PW - padx), max(0, z[2] * PH - pady),
                                    min(PW, z[3] * PW + padx), min(PH, z[4] * PH + pady)))
                    tk.Label(f, image=photo(fit(crop, 380, 96)), bg=CARD, bd=0,
                             highlightthickness=2, highlightbackground=ZC[key]).pack(anchor="w", pady=(2, 0))
                else:
                    tk.Label(f, text="Sans objet pour un ticket de note de frais." if r.get("group") and key != "montant"
                             else "Zone non localisée dans la page : regardez la page entière à gauche.",
                             font=F(9), fg=ORANGE, bg=COLORS["probable"][0], padx=8, pady=4).pack(anchor="w", pady=(2, 0))
        win.update_idletasks()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        px = x + 24 if x + 24 + w < sw else max(0, x - w - 24)
        py = min(max(0, y - 40), max(0, sh - h - 40))
        win.geometry("+%d+%d" % (px, py))

    def on_motion(ev):
        iid = tree.identify_row(ev.y)
        if iid == pv["iid"]:
            return
        hide_preview()
        if iid and not state["busy"]:
            pv["iid"] = iid
            pv["job"] = root.after(350, lambda: show_preview(iid, ev.x_root, ev.y_root))

    tree.bind("<Motion>", on_motion, add="+")
    def on_leave(_ev):
        x, y = root.winfo_pointerxy()
        tx, ty = tree.winfo_rootx(), tree.winfo_rooty()
        if not (tx <= x < tx + tree.winfo_width() and ty <= y < ty + tree.winfo_height()):
            hide_preview()

    tree.bind("<Leave>", on_leave, add="+")
    tree.bind("<MouseWheel>", hide_preview, add="+")
    root.refmatch_preview = (show_preview, tree)   # accès pour les tests automatiques

    def worker():
        try:
            cfg = load_config(folder)
            cfg["diagnostic"] = diagnostic
            an = analyze(folder, cfg, lambda i, n, f: q.put(("prog", i, n, f)))
            rep = write_report(an)
            q.put(("done", an, rep))
        except SecurityBlock as ex:
            q.put(("err", "Arrêt de sécurité : %s" % ex))
        except Exception as ex:
            q.put(("err", str(ex)))

    def poll():
        try:
            while True:
                m = q.get_nowait()
                if m[0] == "prog":
                    prog.configure(maximum=m[2], value=m[1])
                    status.configure(text="Lecture %d/%d : %s" % (m[1], m[2], m[3][:40]))
                elif m[0] == "done":
                    state["an"], state["report"] = m[1], m[2]
                    info.configure(text="Dossier : %s      FEC : %s (%d écritures)      %d pièces analysées" % (
                        folder, os.path.basename(m[1]["fec"]), len(m[1]["entries"]), len(m[1]["pdfs"])))
                    status.configure(text="Analyse terminée. Rapport : " + os.path.basename(m[2]))
                    prog.configure(value=0)
                    set_busy(False)
                    fill()
                    return
                elif m[0] == "ctrl":
                    prog.configure(value=0)
                    set_busy(False)
                    show_controle(*m[1:])
                    start_analysis()
                    return
                elif m[0] == "err":
                    status.configure(text="")
                    set_busy(False)
                    messagebox.showerror(APP, m[1])
                    return
        except queue.Empty:
            pass
        root.after(80, poll)

    def ctrl_worker(journal):
        try:
            cfg = load_config(folder)
            res = controle(folder, journal, cfg,
                           lambda i, n, f: q.put(("prog", i, n, "contrôle " + f)))
            q.put(("ctrl",) + res)
        except SecurityBlock as ex:
            q.put(("err", "Arrêt de sécurité : %s" % ex))
        except Exception as ex:
            q.put(("err", "Contrôle impossible : %s" % ex))

    def start_controle(journal=None):
        journal = journal or last_journal(folder)
        if not journal:
            messagebox.showinfo(APP, "Aucun renommage à contrôler dans ce dossier.")
            return
        hide_preview()
        set_busy(True)
        status.configure(text="Contrôle après renommage en cours…")
        threading.Thread(target=ctrl_worker, args=(journal,), daemon=True).start()
        root.after(80, poll)

    def show_controle(checks, anomalies, missing, out):
        nok = sum(1 for c in checks if not c["ok"])
        win = tk.Toplevel(root)
        win.title("%s : contrôle après renommage" % APP)
        win.geometry("1160x700")
        win.configure(bg=BG)
        good = nok == 0 and not anomalies
        head_txt = ("Tout est conforme", " : %d pièces vérifiées" % len(checks)) if good else \
            ("%d pièce(s) à vérifier" % nok, ", %d anomalie(s) dans le dossier" % len(anomalies))

        def draw_ctrl(cv, w, h):
            cv.create_text(24, 24, text=caps("Contrôle après renommage"), font=F(9, "semi"), fill=TEXT, anchor="w")
            cv.create_text(w - 24, 24, text="◆  " + caps("conforme" if good else "à vérifier"), font=F(9, "semi"),
                           fill=TEAL if good else ORANGE, anchor="e")
            rich_title(cv, 22, 66, ((head_txt[0], TEAL if good else ORANGE), (head_txt[1], TEXT)), size=20)
            x = 24
            for t in ("Fichier présent", "Nom = PieceRef", "Contenu identique", "Montant · date · tiers relus"):
                x += pill(cv, x, 108, caps(t), filled=False) + 8

        hero(win, 132, draw_ctrl).pack(fill="x")
        cols = ("f", "ex", "nom", "cont", "mt", "dt", "ti", "res")
        tv = ttk.Treeview(win, columns=cols, show="headings", height=12)
        for c, t, w in (("f", "Fichier", 230), ("ex", "Présent", 80), ("nom", "Nom = PieceRef", 140),
                        ("cont", "Contenu identique", 150), ("mt", "Montant", 85), ("dt", "Date", 70),
                        ("ti", "Tiers", 70), ("res", "Résultat", 260)):
            tv.heading(c, text=t.upper())
            tv.column(c, width=w, anchor="w" if c in ("f", "res") else "center", stretch=c in ("f", "res"))
        tv.tag_configure("ok", background=COLORS["certain"][0])
        tv.tag_configure("ko", background=COLORS["ambigu"][0])
        ic = lambda v: "—" if v is None else ("✔" if v else "✘")
        for c in sorted(checks, key=lambda c: (c["ok"], natkey(c["fichier"]))):
            res = "Conforme" if c["ok"] else "À vérifier"
            if c["notes"]:
                res += " — " + " ; ".join(c["notes"])
            tv.insert("", "end", values=(c["fichier"], ic(c["existe"]), ic(c["nom_exact"]), ic(c["contenu"]),
                                         ic(c["montant"]), ic(c["date"]), ic(c["tiers"]), res),
                      tags=("ok" if c["ok"] else "ko",))
        tv.pack(fill="both", expand=True, padx=20, pady=(14, 6))
        low = tk.Frame(win, bg=BG, padx=20)
        low.pack(fill="x", side="bottom", before=tv)
        lines = ["Anomalies dans le dossier : " + ("aucune" if not anomalies else "")] + ["  • " + a for a in anomalies]
        lines.append("Factures (achats/ventes) du FEC sans pièce : " +
                     ("aucune" if not missing else "%d — %s" % (len(missing), ", ".join(missing[:30]) + (" …" if len(missing) > 30 else ""))))
        tk.Label(low, text="\n".join(lines), font=F(10), fg=TEXT, bg=BG, justify="left", anchor="w",
                 wraplength=1060).pack(fill="x")
        btns = tk.Frame(win, bg=BG, padx=20, pady=12)
        btns.pack(fill="x", side="bottom", before=low)
        ttk.Button(btns, text="Fermer", style="Primary.TButton", command=win.destroy).pack(side="right")
        ttk.Button(btns, text="Ouvrir le contrôle (CSV)", style="Ghost.TButton",
                   command=lambda: os.startfile(out)).pack(side="right", padx=8)
        tk.Label(btns, text="Enregistré : " + os.path.basename(out), font=F(9), fg=MUTED, bg=BG).pack(side="left")
        win.transient(root)
        win.lift()

    # ---- v3 : validation à la main des pièces non certaines
    def review_list():
        an = state["an"]
        if not an:
            return []
        items = [r["pdf"] for r in an["results"]
                 if not r.get("group") and r["action"] != "deja_bon_nom" and (r["status"] == "valide" or not r["selected"])]
        items += [p for p in an["unmatched"] if not p.get("named_ref")]
        return sorted(items, key=lambda p: natkey(p["file"]))

    def result_of(p):
        return next((r for r in state["an"]["results"] if r["pdf"] is p and not r.get("group")), None)

    def open_review(start_file=None):
        """Pièces non certaines à gauche, aperçu au centre, FEC complet à droite avec recherche type Ctrl+F.
        On relie la pièce choisie à une ligne du FEC ; rien n'est renommé avant « Renommer la sélection »."""
        items = review_list()
        if not items or state["busy"]:
            return
        hide_preview()
        cfg = load_config(folder)
        entries = state["an"]["entries"]
        rv = {"p": None, "rows": {}, "imgs": [], "scores": {}}
        win = tk.Toplevel(root)
        win.title("%s : pièces à vérifier et FEC" % APP)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        win.geometry("%dx%d+10+10" % (min(sw - 20, 1600), min(sh - 80, 880)))
        win.configure(bg=BG)
        band = tk.Frame(win, bg=NAVY, padx=22, pady=12, highlightthickness=1, highlightbackground=LINE)
        band.pack(fill="x")
        tk.Label(band, text="◆  " + caps("Vérification avec le FEC"), font=F(8, "semi"), fg=ORANGE, bg=NAVY,
                 anchor="w").pack(fill="x")
        title = tk.Label(band, text="Pièces à vérifier", font=F(16, "bold"), fg=TEAL, bg=NAVY, anchor="w")
        title.pack(fill="x")
        tk.Label(band, text="1. Choisissez une pièce à gauche.   2. Cherchez la ligne dans le FEC (Ctrl+F : montant, date, "
                 "tiers, PieceRef).   3. « Relier » (ou double-clic).   Rien n'est renommé avant « Renommer la sélection ».",
                 font=F(9), fg=LABEL, bg=NAVY, anchor="w").pack(fill="x")
        btns = tk.Frame(win, bg=NAVY, padx=14, pady=10, highlightthickness=1, highlightbackground=LINE)
        btns.pack(fill="x", side="bottom")
        hint = tk.Label(win, text="", font=F(10, "semi"), fg=TEAL, bg=BG, anchor="w", justify="left", padx=14)
        hint.pack(fill="x", side="bottom")
        pane = ttk.PanedWindow(win, orient="horizontal")
        pane.pack(fill="both", expand=True, padx=10, pady=8)

        # -- colonne 1 : pièces incertaines
        c1 = tk.Frame(pane, bg=BG)
        tk.Label(c1, text=caps("Pièces non certaines"), font=F(8, "semi"), fg=LABEL, bg=BG, anchor="w").pack(fill="x")
        lt = ttk.Treeview(c1, columns=("f", "e"), show="headings", selectmode="browse")
        lt.heading("f", text="PIÈCE")
        lt.heading("e", text="ÉTAT")
        lt.column("f", width=170, anchor="w")
        lt.column("e", width=150, anchor="w")
        for key in ("valide", "probable", "ambigu", "aucun", "certain"):
            lt.tag_configure(key, background=COLORS[key][0])
        lt.tag_configure("ign", foreground=MUTED)
        lt.pack(fill="both", expand=True, pady=(4, 0))
        pane.add(c1, weight=1)

        # -- colonne 2 : aperçu
        c2 = tk.Frame(pane, bg=BG)
        cur_lbl = tk.Label(c2, text="", font=F(9), fg=TEXT, bg=BG, anchor="w", justify="left", wraplength=400)
        cur_lbl.pack(fill="x")
        img_lbl = tk.Label(c2, bg=CARD, bd=0, highlightthickness=1, highlightbackground=LINE)
        img_lbl.pack(anchor="n", pady=(4, 0))
        pane.add(c2, weight=1)

        # -- colonne 3 : FEC complet
        c3 = tk.Frame(pane, bg=BG)
        sr = tk.Frame(c3, bg=BG)
        sr.pack(fill="x")
        tk.Label(sr, text=caps("Rechercher") + "  (Ctrl+F)", font=F(8, "semi"), fg=TEAL, bg=BG).pack(side="left")
        qvar = tk.StringVar()
        qent = ttk.Entry(sr, textvariable=qvar, width=34)
        qent.pack(side="left", padx=6)
        ttk.Button(sr, text="Effacer", style="Ghost.TButton", command=lambda: (qvar.set(""), refresh_fec())).pack(side="left")
        fr = tk.Frame(c3, bg=BG)
        fr.pack(fill="x", pady=(4, 0))
        tk.Label(fr, text="Journal :", font=F(9), fg=MUTED, bg=BG).pack(side="left")
        jvar = tk.StringVar(value="Tous")
        jcb = ttk.Combobox(fr, textvariable=jvar, width=8, state="readonly",
                           values=["Tous"] + sorted({e["JournalCode"] for e in entries}))
        jcb.pack(side="left", padx=(4, 10))
        free_var = tk.BooleanVar(value=True)
        av_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(fr, text="Masquer les lignes qui ont déjà une pièce", variable=free_var,
                        command=lambda: refresh_fec()).pack(side="left")
        ttk.Checkbutton(fr, text="Achats / ventes seulement", variable=av_var,
                        command=lambda: refresh_fec()).pack(side="left", padx=10)
        count_lbl = tk.Label(fr, text="", font=F(9), fg=MUTED, bg=BG)
        count_lbl.pack(side="right")
        cols = ("ref", "j", "num", "date", "tiers", "ttc", "mt", "dt", "nom", "lien")
        ft = ttk.Treeview(c3, columns=cols, show="headings", selectmode="browse")
        for c, t, w, anc in (("ref", "PieceRef", 120, "w"), ("j", "Jnl", 45, "center"), ("num", "N° écriture", 95, "w"),
                             ("date", "Date", 85, "center"), ("tiers", "Tiers / libellé", 200, "w"),
                             ("ttc", "TTC", 90, "e"), ("mt", "Montant", 70, "center"), ("dt", "Date", 50, "center"),
                             ("nom", "Nom", 55, "center"), ("lien", "Pièce liée", 150, "w")):
            ft.heading(c, text=t.upper())
            ft.column(c, width=w, anchor=anc, stretch=c in ("tiers", "lien"))
        ft.tag_configure("top", background=COLORS["certain"][0])
        ft.tag_configure("mid", background=COLORS["probable"][0])
        ft.tag_configure("pris", foreground=MUTED)
        fsb = ttk.Scrollbar(c3, orient="vertical", command=ft.yview)
        ft.configure(yscrollcommand=fsb.set)
        ft.pack(side="left", fill="both", expand=True, pady=(6, 0))
        fsb.pack(side="left", fill="y", pady=(6, 0))
        pane.add(c3, weight=3)

        def linked():
            """écriture -> pièce déjà liée (sélection en cours, déjà nommée, ou fichier portant la PieceRef)"""
            out = {}
            for r in state["an"]["results"]:
                if r["selected"] or r["action"] == "deja_bon_nom":
                    out[id(r["entry"])] = r["new"] if r["selected"] else r["pdf"]["file"]
            stems = {os.path.splitext(f)[0]: f for f in os.listdir(folder)}
            for e in entries:
                if id(e) not in out and e["PieceRef"] in stems:
                    out[id(e)] = stems[e["PieceRef"]]
            return out

        def etat(p):
            r = result_of(p)
            if p.get("ignored"):
                return "Ignorée", "ign"
            if r and r["status"] == "valide":
                return "Reliée : " + r["entry"]["PieceRef"], "valide"
            if r:
                return LVL_TXT[r["status"]] + " ? " + r["entry"]["PieceRef"], "ambigu" if r["status"] == "ambigu" else "probable"
            return "Aucune proposition", "aucun"

        def fill_list(select=None):
            lt.delete(*lt.get_children())
            for k, p in enumerate(items):
                txt, tag = etat(p)
                lt.insert("", "end", iid=str(k), values=(p["file"], txt), tags=(tag,))
            if select is not None:
                lt.selection_set(str(select))
                lt.see(str(select))

        def draw(p, entry):
            try:
                zones = locate(p["boxes_src"], entry) if entry else {}
                pno = next((z[0] for z in zones.values() if z), 0)
                page = page_image(p["file"], pno).copy()
            except Exception:
                img_lbl.configure(image="", text="Aperçu impossible")
                return
            W, H = page.size
            d = ImageDraw.Draw(page)
            for key, z in zones.items():
                if z and z[0] == pno:
                    d.rectangle((z[1] * W - 6, z[2] * H - 6, z[3] * W + 6, z[4] * H + 6), outline=ZC[key], width=6)
            buf = io.BytesIO()
            fit(page, 400, max(300, win.winfo_height() - 220)).save(buf, "PNG")
            ph = tk.PhotoImage(data=base64.b64encode(buf.getvalue()))
            rv["imgs"] = [ph]
            img_lbl.configure(image=ph)

        def refresh_fec(*_):
            ft.delete(*ft.get_children())
            rv["rows"].clear()
            p = rv["p"]
            q = qvar.get()
            lk = linked()
            r = result_of(p) if p else None
            rows = []
            for e in entries:
                if jvar.get() != "Tous" and e["JournalCode"] != jvar.get():
                    continue
                if av_var.get() and not e["has_charge_produit"]:
                    continue
                mine = r is not None and r["entry"] is e
                if free_var.get() and id(e) in lk and not mine and not q.strip():
                    continue
                if not fec_match_query(e, q):
                    continue
                sc = rv["scores"].get(id(e)) if p else None
                rows.append((sc, e, mine))
            rows.sort(key=lambda x: (-(x[0]["points"] if x[0] else 0), x[1]["date"] or dt.date.min, natkey(x[1]["PieceRef"])))
            ic = lambda v: "✔" if v else "·"
            for k, (sc, e, mine) in enumerate(rows[:3000]):
                lien = lk.get(id(e), "")
                if mine and r["status"] == "valide":
                    lien = "← cette pièce"
                tag = "pris" if lien and not mine else (
                    "top" if sc and sc["amount"] and (sc["date"] or sc["name_ratio"] >= 0.5)
                    else ("mid" if sc and (sc["amount"] or sc["points"] >= 30) else ""))
                ft.insert("", "end", iid=str(k), tags=(tag,), values=(
                    e["PieceRef"], e["JournalCode"], e["EcritureNum"], e["date"].strftime("%d/%m/%Y") if e["date"] else "",
                    e["tiers_affiche"], money(e["ttc"]) + " €", ic(sc and sc["amount"]), ic(sc and sc["date"]),
                    ("%d %%" % int(sc["name_ratio"] * 100)) if sc else "", lien))
                rv["rows"][str(k)] = (e, sc)
            count_lbl.configure(text="%d ligne(s)%s" % (len(rows), " (3000 affichées)" if len(rows) > 3000 else ""))
            kids = ft.get_children()
            if kids:
                ft.selection_set(kids[0])
                ft.focus(kids[0])
                ft.see(kids[0])
            else:
                hint.configure(text="Aucune ligne. Essayez un autre montant (45,50), une date (08/01/2026) ou un nom.")

        def on_piece(_ev=None):
            sel = lt.selection()
            if not sel:
                return
            p = items[int(sel[0])]
            rv["p"] = p
            rv["scores"] = {id(e): score_entry(p, e, cfg) for e in entries}
            txt, _ = etat(p)
            title.configure(text="Pièce %d / %d : %s" % (int(sel[0]) + 1, len(items), p["file"]))
            cur_lbl.configure(text="%s  ·  Lecture : %s  ·  Montants lus : %s" % (
                txt, p["how"], ", ".join(money(a) for a in sorted(p["key"] or p["amounts"])[:6]) or "aucun"))
            refresh_fec()

        def on_fec(_ev=None):
            sel = ft.selection()
            p = rv["p"]
            if not sel or not p:
                return
            e, sc = rv["rows"][sel[0]]
            draw(p, e)
            new = target_name(e, cfg, ext_of(p["file"]))
            hint.configure(text="Relier ⇒ %s sera renommé %s   (écriture %s %s · %s · %s €)" % (
                p["file"], new, e["JournalCode"], e["EcritureNum"], e["tiers_affiche"], money(e["ttc"])))

        def taken_names(r_self):
            t = {f.lower() for f in os.listdir(folder)}
            for r in state["an"]["results"]:
                if r is not r_self and r["selected"] and r["new"]:
                    t.add(r["new"].lower())
            return t

        def link(_ev=None):
            sel, p = ft.selection(), rv["p"]
            if not sel or not p:
                return
            e, sc = rv["rows"][sel[0]]
            sc = sc or score_entry(p, e, cfg)
            an = state["an"]
            others = [x for x in an["results"] if x["selected"] and x["entry"] is e and x["pdf"] is not p]
            if others:
                if not messagebox.askyesno(APP, "La ligne %s est déjà reliée à %s.\n\nLa lui retirer et la relier à %s ?"
                                           % (e["PieceRef"], ", ".join(x["pdf"]["file"] for x in others), p["file"]),
                                           parent=win):
                    return
                for x in others:
                    x["selected"] = False
                    if x.get("group"):
                        x["group"]["selected"] = False
                    else:    # la pièce qui perd la ligne redevient « à vérifier » (plus affichée comme reliée)
                        x.update(status="faible", action="a_verifier",
                                 note="Ligne %s reprise à la main par %s." % (e["PieceRef"], p["file"]))
            r = result_of(p)
            if r is None:
                r = {"pdf": p}
                an["results"].append(r)
                if p in an["unmatched"]:
                    an["unmatched"].remove(p)
            p.pop("ignored", None)
            r.update(entry=e, status="valide", note="Rattachement validé à la main (fenêtre « Pièces à vérifier »).",
                     s={"points": sc["points"], "level": "valide", "date_ok": sc["date"], "name_ratio": sc["name_ratio"],
                        "ref_ok": sc["ref"], "key": False})
            try:
                r["zones"] = locate(p["boxes_src"], e)
            except Exception:
                r["zones"] = {"montant": None, "date": None, "nom": None}
            new = target_name(e, cfg, ext_of(p["file"]))
            if new.lower() == p["file"].lower():
                r.update(new=new, selected=False, action="deja_bon_nom")
            else:
                base, ext = os.path.splitext(new)
                taken, k = taken_names(r), 2
                taken.discard(p["file"].lower())
                if new.lower() in taken:
                    messagebox.showwarning(APP, "Une pièce s'appelle déjà %s dans le dossier : ce rattachement créerait "
                                           "un doublon. Vérifiez laquelle des deux est la bonne." % new, parent=win)
                    while new.lower() in taken:
                        new = "%s_%d%s" % (base, k, ext)
                        k += 1
                r.update(new=new, selected=True, action="a_renommer")
            fill()
            go_next()

        def ignore():
            p = rv["p"]
            if not p:
                return
            p["ignored"] = True
            r = result_of(p)
            if r:
                r["selected"] = False
                if r["status"] == "valide":
                    r.update(status="faible", action="a_verifier", note="Rattachement retiré à la main.")
            fill()
            go_next()

        def go_next():
            i = items.index(rv["p"])
            rest = [k for k in list(range(i + 1, len(items))) + list(range(0, i))
                    if not items[k].get("ignored") and (result_of(items[k]) or {}).get("status") != "valide"]
            fill_list(rest[0] if rest else i)
            if rest:
                on_piece()
            else:
                on_piece()
                hint.configure(text="Toutes les pièces sont traitées. Fermez puis cliquez sur « Renommer la sélection » : "
                                    "le contrôle de conformité suivra.")

        def focus_search(_ev=None):
            qent.focus_set()
            qent.select_range(0, "end")
            return "break"

        lt.bind("<<TreeviewSelect>>", on_piece)
        ft.bind("<<TreeviewSelect>>", on_fec)
        ft.bind("<Double-1>", link)
        ft.bind("<Return>", link)
        qent.bind("<KeyRelease>", lambda _e: refresh_fec())
        qent.bind("<Return>", lambda _e: (ft.focus_set(), "break")[1])
        jcb.bind("<<ComboboxSelected>>", refresh_fec)
        for seq in ("<Control-f>", "<Control-F>"):
            win.bind(seq, focus_search)
        ttk.Button(btns, text="Fermer", style="BarGhost.TButton", command=win.destroy).pack(side="right")
        ttk.Button(btns, text="Relier la pièce à cette ligne ✔", style="BarPrimary.TButton", command=link).pack(side="right", padx=8)
        ttk.Button(btns, text="Ignorer la pièce", style="BarGhost.TButton", command=ignore).pack(side="right")
        ttk.Button(btns, text="Ouvrir la pièce", style="BarGhost.TButton",
                   command=lambda: rv["p"] and os.startfile(os.path.join(folder, rv["p"]["file"]))).pack(side="left")
        win.transient(root)
        start = next((k for k, p in enumerate(items) if p["file"] == start_file), 0) if start_file else 0
        fill_list(start)
        on_piece()
        win.lift()
        root.refmatch_review = (win, ft, link, ignore, qvar, refresh_fec)    # accès pour les tests automatiques

    btn_review.configure(command=open_review)

    def start_analysis():
        hide_preview()
        page_cache.clear()
        set_busy(True)
        status.configure(text="Analyse en cours…")
        threading.Thread(target=worker, daemon=True).start()
        root.after(80, poll)

    def do_apply():
        an = state["an"]
        items = [r for r in an["results"] if r["selected"]]
        if not items:
            return
        ex = "\n".join("  %s  →  %s%s" % (r["pdf"]["file"], r["new"], " (réuni)" if r.get("group") else "")
                       for r in items[:8])
        more = "\n  … et %d autres" % (len(items) - 8) if len(items) > 8 else ""
        ng = len({id(r["group"]) for r in items if r.get("group")})
        extra = ("\n\n%d note(s) de frais : les tickets sont réunis dans un nouveau PDF ; les originaux sont gardés, "
                 "renommés regroupe_…" % ng) if ng else ""
        if not messagebox.askyesno(APP, "Traiter %d pièces ?\n\n%s%s%s\n\nUn journal permet d'annuler." % (
                len(items), ex, more, extra)):
            return
        try:
            journal, done, skipped = apply_renames(folder, items)
        except SecurityBlock as e:
            messagebox.showerror(APP, "Arrêt de sécurité : %s" % e)
            return
        msg = "%d pièces traitées." % done
        if skipped:
            msg += "\n%d ignorés (un fichier porte déjà ce nom)." % skipped
        messagebox.showinfo(APP, msg + "\n\nJournal : " + os.path.basename(journal) +
                            "\n\nLe contrôle de conformité va maintenant relire chaque pièce renommée.")
        start_controle(journal)

    def do_undo():
        j = last_journal(folder)
        if not j or not messagebox.askyesno(APP, "Remettre les noms d'origine d'après %s ?" % j):
            return
        n = undo(folder, j)
        try:
            os.rename(os.path.join(folder, j), os.path.join(folder, j.replace("journal_", "annule_journal_")))
        except Exception:
            pass
        messagebox.showinfo(APP, "%d fichiers remis à leur nom d'origine." % n)
        start_analysis()

    def open_report():
        if state["report"]:
            try:
                os.startfile(state["report"])
            except Exception as e:
                messagebox.showerror(APP, str(e))

    def open_folder():
        try:
            os.startfile(folder)
        except Exception as e:
            messagebox.showerror(APP, str(e))

    btn_apply.configure(command=do_apply)
    btn_undo.configure(command=do_undo)
    btn_report.configure(command=open_report)
    btn_folder.configure(command=open_folder)
    btn_rescan.configure(command=start_analysis)
    btn_ctrl.configure(command=start_controle)
    root.refmatch_controle = start_controle        # accès pour les tests automatiques
    root.refmatch_state, root.refmatch_apply, root.refmatch_fill = state, do_apply, fill
    root.refmatch_open_review = open_review
    root.after(200, start_analysis)
    root.mainloop()


def main():
    ap = argparse.ArgumentParser(description="Rapproche les PDF d'un dossier avec un FEC (100 % local).")
    ap.add_argument("--dossier", help="Dossier à traiter (par défaut : celui de l'exécutable)")
    ap.add_argument("--simulation", action="store_true", help="Rapport seulement, ne renomme rien")
    ap.add_argument("--appliquer", action="store_true", help="Renomme sans demander confirmation")
    ap.add_argument("--annuler", metavar="JOURNAL_CSV", help="Annule un renommage à partir de son journal")
    ap.add_argument("--diagnostic", action="store_true", help="Enregistre le texte lu dans chaque PDF")
    ap.add_argument("--console", action="store_true", help="Mode texte (sans fenêtre)")
    ap.add_argument("--pause", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    folder = os.path.abspath(a.dossier) if a.dossier else app_folder()
    interactive = not a.simulation and not a.appliquer
    install_guards(folder)
    try:
        if not (a.console or a.simulation or a.appliquer or a.annuler):
            try:
                return gui_main(folder, a.diagnostic)
            except BaseException as ex:  # pythonw n'a pas de console : on laisse une trace lisible
                if isinstance(ex, SystemExit):
                    raise
                import traceback
                with open(os.path.join(folder, "refmatch_erreur.txt"), "w", encoding="utf-8") as fh:
                    fh.write("".join(traceback.format_exception(ex)))
                sys.exit(2)
        if a.annuler:
            print("%d fichiers remis à leur nom d'origine." % undo(folder, a.annuler))
        else:
            cfg = load_config(folder)
            cfg["diagnostic"] = a.diagnostic
            run(folder, a.appliquer, cfg, interactive and not a.simulation)
    except SecurityBlock as ex:
        print("\nArrêt de sécurité : %s" % ex)
    except Exception as ex:  # message lisible plutôt qu'une fenêtre qui se ferme
        print("\nErreur : %s" % ex)
    if a.pause or len(sys.argv) == 1:
        ask("\nAppuyez sur Entrée pour fermer.")


if __name__ == "__main__":
    main()

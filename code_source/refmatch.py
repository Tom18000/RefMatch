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
        ok = _real(path) == _GUARD["folder"] or (in_folder(path) and str(path).lower().endswith((".pdf", ".csv")))
        if not ok or (len(args) > 1 and args[1] not in (None, "", "open")):
            raise SecurityBlock("ouverture refusée : %s" % path)
    elif event in ("os.rename", "os.replace"):
        if not (in_folder(args[0]) and in_folder(args[1])):
            raise SecurityBlock("renommage hors du dossier refusé")


def install_guards(folder):
    """Verrouille le processus. Un audit hook Python ne peut plus être retiré une fois posé."""
    _GUARD["folder"] = _real(folder)
    if os.name == "nt":
        try:  # retire le dossier courant de la recherche de DLL (anti-détournement)
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW("")
        except Exception:
            pass
    # charge les bibliothèques de lecture avant le verrou (elles importent des modules
    # système au démarrage) ; ensuite, plus aucun module réseau ne peut être chargé
    for mod in ("pypdf", "pypdfium2", "PIL.Image", "PIL.ImageDraw", "PIL.PngImagePlugin", "tesserocr",
                "tkinter", "tkinter.ttk", "tkinter.messagebox", "queue", "threading", "base64", "io"):
        try:
            __import__(mod)
        except Exception:
            pass
    try:
        import PIL.Image
        PIL.Image.preinit()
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
VERSION = "2.1"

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
        "avoir", "ltd", "inc", "gmbh", "group", "groupe", "cie", "client", "fournisseur"}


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


MONTHS = {"janvier": 1, "janv": 1, "jan": 1, "fevrier": 2, "fevr": 2, "fev": 2, "feb": 2,
          "february": 2, "mars": 3, "mar": 3, "march": 3, "avril": 4, "avr": 4, "apr": 4,
          "april": 4, "mai": 5, "may": 5, "juin": 6, "jun": 6, "june": 6, "juillet": 7,
          "juil": 7, "jul": 7, "july": 7, "aout": 8, "aug": 8, "august": 8, "septembre": 9,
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


def ocr_pdf(path):
    """Retourne (texte, mots positionnés). Positions en fraction de page (0..1)."""
    import pypdfium2 as pdfium
    import tesserocr
    pdf = pdfium.PdfDocument(path)
    # niveaux de gris : en couleur, Tesseract saute les colonnes de montants
    images = [pdf[i].render(scale=300 / 72).to_pil().convert("L") for i in range(min(len(pdf), 5))]
    pdf.close()
    texts, words = [], []
    # trois passes, textes cumulés : l'OCR peut varier d'un PC à l'autre
    bw = [img.point(lambda v: 255 if v > 170 else 0) for img in images]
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
    return "\n".join(texts), words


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


def pdf_text(path, cfg):
    text, how, words = "", "texte", []
    try:
        from pypdf import PdfReader
        r = PdfReader(path)
        text = "\n".join((p.extract_text() or "") for p in r.pages[:10])
    except Exception:
        text = ""
    if len(text.strip()) < 30:
        if cfg["ocr"] and ocr_available():
            try:
                (text, words), how = ocr_pdf(path), "ocr"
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
    date_ok = False
    if entry["date"]:
        tol = cfg["tolerance_jours"]
        date_ok = any(abs((d - entry["date"]).days) <= tol for d in pdf["dates"])
    toks = entry["tokens"]
    found = sum(1 for t in toks if t in pdf["words"] or t in pdf["fname"])
    name_ratio = found / len(toks) if toks else 0.0
    name_ok = name_ratio >= 0.5
    ref_ok = bool(entry["PieceRef"]) and len(norm(entry["PieceRef"]).replace(" ", "")) >= 4 and \
        norm(entry["PieceRef"]).replace(" ", "") in pdf["compact"]
    # une facture se rattache à l'écriture d'achat/vente (comptes 6/7), pas à son règlement
    is_invoice = "facture" in pdf["words"] or "invoice" in pdf["words"]
    bonus = (15 if is_invoice else 3) if entry["has_charge_produit"] else 0
    pts = 40 + (30 if date_ok else 0) + int(30 * name_ratio) + (20 if ref_ok else 0) + bonus
    criteria = sum([date_ok, name_ok, ref_ok])
    if criteria >= 2:
        level = "certain"
    elif criteria == 1:
        level = "probable"
    else:
        level = "faible"
    return {"points": pts, "level": level, "date_ok": date_ok, "name_ratio": name_ratio, "ref_ok": ref_ok}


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

    results, used_pdf, used_entry = [], set(), set()
    for pts, p, e, s in pairs:
        if p["file"] in used_pdf or id(e) in used_entry:
            continue
        rivals_p = [x for x in best_for_pdf[p["file"]] if x[1] is not e and id(x[1]) not in used_entry and x[0] >= pts - 10]
        rivals_e = [x for x in best_for_entry[id(e)] if x[1] is not p and x[1]["file"] not in used_pdf and x[0] >= pts - 10]
        status = s["level"]
        note = ""
        if rivals_p or rivals_e:
            status = "ambigu"
            others = [r[1]["EcritureNum"] for r in rivals_p] + [r[1]["file"] for r in rivals_e]
            note = "Autres candidats proches : " + ", ".join(others[:5])
        results.append({"pdf": p, "entry": e, "s": s, "status": status, "note": note})
        if status != "ambigu":
            used_pdf.add(p["file"])
            used_entry.add(id(e))
        else:
            used_pdf.add(p["file"])
    return results


SAFE_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def target_name(e, cfg):
    vals = {"PieceRef": e["PieceRef"] or e["EcritureNum"], "EcritureNum": e["EcritureNum"],
            "JournalCode": e["JournalCode"], "Date": e["date"].strftime("%Y%m%d") if e["date"] else "",
            "Tiers": e["tiers_affiche"], "Montant": "%d,%02d" % divmod(e["ttc"], 100)}
    try:
        name = cfg["format_nom"].format(**vals)
    except (KeyError, IndexError, ValueError):
        name = vals["PieceRef"]
    return safe_filename(name)[:150] + ".pdf"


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


LEVELS = {"certain": 3, "probable": 2, "faible": 1, "ambigu": 0}
LVL_TXT = {"certain": "Certain", "probable": "Probable", "faible": "Faible", "ambigu": "Ambigu"}


def list_pdfs(folder):
    files, skipped = [], []
    for f in sorted(os.listdir(folder), key=str.lower):
        if not f.lower().endswith(".pdf"):
            continue
        p = os.path.join(folder, f)
        if is_plain_file(p) and os.path.getsize(p) <= MAX_PDF_BYTES:
            files.append(f)
        else:
            skipped.append(f)
    return files, skipped


def analyze(folder, cfg, progress=None):
    """Lit le FEC et les PDF, propose les correspondances. Ne modifie rien."""
    fecs = find_fec(folder)
    if len(fecs) != 1:
        raise ValueError("Il faut exactement UN fichier FEC (.txt ou .csv) dans le dossier ; trouvé : %d. %s"
                         % (len(fecs), ", ".join(os.path.basename(f) for f in fecs)))
    fec = fecs[0]
    entries = [e for e in read_fec(fec) if e["JournalCode"].upper() not in cfg["journaux_exclus"]]
    files, skipped = list_pdfs(folder)
    pdfs, diag = [], []
    for i, f in enumerate(files, 1):
        if progress:
            progress(i, len(files), f)
        text, how, words = pdf_text(os.path.join(folder, f), cfg)
        if cfg.get("diagnostic"):
            diag.append("===== %s (%s)\n%s\n" % (f, how, text))
        n = norm(text)
        pdfs.append({"file": f, "how": how, "boxes_src": words, "amounts": amounts_in(text), "dates": dates_in(text),
                     "words": set(n.split()), "compact": n.replace(" ", ""), "fname": norm(f)})
    if diag:
        with open(os.path.join(folder, "diagnostic_lecture_pdf.txt"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(diag))

    results = match(entries, pdfs, cfg)
    for r in results:
        try:
            r["zones"] = locate(r["pdf"]["boxes_src"], r["entry"])
        except Exception:
            r["zones"] = {"montant": None, "date": None, "nom": None}
    min_lvl = LEVELS.get(cfg["niveau_min"], 3)
    taken = set(f.lower() for f in files)
    for r in sorted(results, key=lambda r: -LEVELS[r["status"]]):
        r["new"], r["selected"], r["action"] = "", False, "a_verifier"
        if r["status"] == "ambigu":
            continue
        new = target_name(r["entry"], cfg)
        if new.lower() == r["pdf"]["file"].lower():
            r["new"], r["action"] = new, "deja_bon_nom"
            continue
        base, k = new[:-4], 2
        while new.lower() in taken:
            new = "%s_%d.pdf" % (base, k)
            k += 1
        taken.add(new.lower())
        r["new"] = new
        if LEVELS[r["status"]] >= min_lvl:
            r["selected"], r["action"] = True, "a_renommer"
    matched = {r["pdf"]["file"] for r in results}
    unmatched = [p for p in pdfs if p["file"] not in matched]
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
            action = "a_renommer" if r["selected"] else r["action"]
            w.writerow([r["pdf"]["file"], r["pdf"]["how"], LVL_TXT[r["status"]], action, r["new"],
                        e["JournalCode"], e["EcritureNum"], e["PieceRef"],
                        e["date"].isoformat() if e["date"] else "", e["tiers_affiche"],
                        money(e["ttc"]), "oui" if s["date_ok"] else "non",
                        int(s["name_ratio"] * 100), "oui" if s["ref_ok"] else "non", r["note"]])
        for p in an["unmatched"]:
            w.writerow([p["file"], p["how"], "Aucun", "a_traiter_main", "", "", "", "", "", "", "", "", "", "",
                        "PDF scanné sans texte" if p["how"] == "scanne_sans_ocr"
                        else "Aucun montant TTC du FEC trouvé dans ce PDF"])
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


JOURNAL_HEAD = ["ancien_nom", "nouveau_nom", "action", "EcritureNum", "PieceRef", "date_fec", "JournalCode", "sha256"]


def apply_renames(folder, items):
    """Renomme les PDF choisis ; journal pour annuler. Retourne (journal, nb renommés, nb ignorés)."""
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    journal = os.path.join(folder, "journal_renommage_%s.csv" % stamp)
    done = skipped = 0
    with open(journal, "w", encoding="utf-8-sig", newline="") as fh:
        w = SafeWriter(fh)
        w.writerow(JOURNAL_HEAD)
        for r in items:
            src = os.path.join(folder, r["pdf"]["file"])
            dst = os.path.join(folder, r["new"])
            e = r["entry"]
            if os.path.lexists(dst) or os.path.basename(r["new"]) != r["new"] or not is_plain_file(src):
                w.writerow([r["pdf"]["file"], r["new"], "ignore", e["EcritureNum"], e["PieceRef"], "", e["JournalCode"], ""])
                skipped += 1
                continue
            digest = sha256_file(src)          # empreinte AVANT renommage
            os.rename(src, dst)
            w.writerow([r["pdf"]["file"], r["new"], "renomme", e["EcritureNum"], e["PieceRef"],
                        e["date"].isoformat() if e["date"] else "", e["JournalCode"], digest])
            fh.flush()
            done += 1
    return journal, done, skipped


# --------------------------------------------------------------------------
# Contrôle après renommage
# --------------------------------------------------------------------------
def controle(folder, journal, cfg, progress=None):
    """Vérifie un renommage. Retourne (lignes de contrôle, anomalies globales, factures sans PDF, chemin CSV)."""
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
    rows = [r for r in csv.DictReader(open(jpath, encoding="utf-8-sig"), delimiter=";") if r.get("action") == "renomme"]
    checks = []
    for i, r in enumerate(rows, 1):
        new, old = csv_unsafe(r["nouveau_nom"]), csv_unsafe(r["ancien_nom"])
        if progress:
            progress(i, len(rows), new)
        path = os.path.join(folder, new)
        e = by_num.get((r.get("JournalCode", ""), r["EcritureNum"])) or (by_num_only.get(r["EcritureNum"]) or [None])[0]
        c = {"fichier": new, "ancien": old, "PieceRef": r["PieceRef"], "notes": []}
        c["existe"] = is_plain_file(path)
        c["nom_exact"] = new[:-4] in refs and new.endswith(".pdf") and new[:-4] == r["PieceRef"]
        want = r.get("sha256") or ""
        if not c["existe"]:
            c["contenu"] = None
        elif not want:
            c["contenu"] = None
            c["notes"].append("empreinte d'origine absente (journal ancien)")
        else:
            c["contenu"] = sha256_file(path) == want
        c["montant"] = c["date"] = c["tiers"] = None
        if c["existe"] and e:
            text, how, _ = pdf_text(path, cfg)
            amounts, dates, words = amounts_in(text), dates_in(text), set(norm(text).split())
            c["montant"] = e["ttc"] in amounts
            tol = cfg.get("tolerance_jours", 0)
            c["date"] = bool(e["date"]) and any(abs((d - e["date"]).days) <= tol for d in dates)
            toks = e["tokens"]
            c["tiers"] = bool(toks) and sum(1 for t in toks if t in words) / len(toks) >= 0.5
        elif not e:
            c["notes"].append("écriture introuvable dans le FEC")
        crit = [c["existe"], c["nom_exact"], c["contenu"] is not False, c["montant"], c["date"] or c["tiers"]]
        c["ok"] = all(bool(x) for x in crit) and c["contenu"] is not None
        if c["ok"] and not (c["date"] and c["tiers"]):
            c["notes"].append("date ou tiers non relu : vérifier visuellement")
        checks.append(c)

    # contrôles globaux sur tout le dossier
    pdfs = [f for f in os.listdir(folder) if f.lower().endswith(".pdf") and is_plain_file(os.path.join(folder, f))]
    anomalies = []
    seen = defaultdict(list)
    for f in pdfs:
        seen[f[:-4].casefold()].append(f)
    for k, fs in seen.items():
        if len(fs) > 1:
            anomalies.append("Plusieurs PDF pour la même PieceRef (à la casse près) : " + ", ".join(fs))
    for f in pdfs:
        m = re.match(r"^(.*)_(\d+)$", f[:-4])
        if m and m.group(1) in refs:
            anomalies.append("Suffixe en trop : %s (ne sera pas lié, la PieceRef est %s)" % (f, m.group(1)))
        stem = f[:-4]
        if stem not in refs and stem.casefold() in {x.casefold() for x in refs}:
            anomalies.append("Casse différente de la PieceRef du FEC : %s" % f)
    named = {f[:-4] for f in pdfs}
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
            w.writerow(["FACTURE SANS PDF", m])
    return checks, anomalies, missing, out


def last_journal(folder):
    js = sorted(f for f in os.listdir(folder) if f.startswith("journal_renommage_") and f.endswith(".csv"))
    return js[-1] if js else None


def run(folder, apply_mode, cfg, interactive):
    print("%s v%s  —  dossier : %s" % (APP, VERSION, folder))
    print("Traitement 100 % local. Aucune donnée n'est envoyée sur Internet.\n")

    def prog(i, n, f):
        print("\rLecture des PDF : %d/%d" % (i, n), end="", flush=True)
    an = analyze(folder, cfg, prog)
    print()
    if an["skipped"]:
        print("PDF ignorés (lien, raccourci ou fichier > 50 Mo) : " + ", ".join(an["skipped"][:10]))
    report = write_report(an)
    planned = [r for r in an["results"] if r["selected"]]
    n_amb = sum(1 for r in an["results"] if r["status"] == "ambigu")
    n_ver = sum(1 for r in an["results"] if r["action"] == "a_verifier") - n_amb
    print("Résultat : %d PDF, %d à renommer, %d à vérifier, %d ambigus, %d sans correspondance."
          % (len(an["pdfs"]), len(planned), n_ver, n_amb, len(an["unmatched"])))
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
    print("%d PDF renommés. Journal (sert à annuler) : %s" % (done, os.path.basename(journal)))
    checks, anomalies, missing, out = controle(folder, journal, cfg)
    print("Contrôle : %d/%d conformes, %d anomalie(s), %d facture(s) du FEC sans PDF. Détail : %s"
          % (sum(c["ok"] for c in checks), len(checks), len(anomalies), len(missing), os.path.basename(out)))
    return 0


def undo(folder, journal):
    journal = os.path.join(folder, os.path.basename(journal))
    if not is_plain_file(journal):
        return 0
    rows = list(csv.DictReader(open(journal, encoding="utf-8-sig"), delimiter=";"))
    n = 0
    for r in reversed(rows):
        if r.get("action") != "renomme":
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

    NAVY, ACCENT, BG, CARD, MUTED, TEXT = "#14213D", "#2F6FED", "#F4F6FA", "#FFFFFF", "#6B7280", "#111827"
    COLORS = {"certain": ("#E7F6EC", "#1E7B3A"), "probable": ("#FFF6E0", "#9A6700"),
              "ambigu": ("#FDECEC", "#B42318"), "aucun": ("#F1F2F4", "#6B7280"), "fait": ("#EAF1FF", "#2F6FED")}
    FONT = "Segoe UI" if os.name == "nt" else "DejaVu Sans"

    root = tk.Tk()
    root.title("%s %s" % (APP, VERSION))
    root.geometry("1280x780")
    root.minsize(1000, 620)
    root.configure(bg=BG)

    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", font=(FONT, 10), background=BG, foreground=TEXT)
    st.configure("Treeview", rowheight=30, font=(FONT, 10), background=CARD, fieldbackground=CARD, borderwidth=0)
    st.configure("Treeview.Heading", font=(FONT, 10, "bold"), background="#E9EDF5", foreground=TEXT,
                 relief="flat", padding=(8, 6))
    st.map("Treeview", background=[("selected", "#CFE0FF")], foreground=[("selected", TEXT)])
    st.configure("Primary.TButton", font=(FONT, 11, "bold"), foreground="white", background=ACCENT,
                 padding=(18, 9), borderwidth=0)
    st.map("Primary.TButton", background=[("disabled", "#A9BFEF"), ("active", "#2459C4")])
    st.configure("Ghost.TButton", font=(FONT, 10), background=CARD, foreground=TEXT, padding=(14, 8),
                 bordercolor="#D5DAE3", borderwidth=1)
    st.map("Ghost.TButton", background=[("active", "#EEF2F8")])
    st.configure("TProgressbar", troughcolor="#E5E9F0", background=ACCENT, thickness=6, borderwidth=0)

    # ---- en-tête
    head = tk.Frame(root, bg=NAVY, padx=24, pady=16)
    head.pack(fill="x")
    tk.Label(head, text=APP, font=(FONT, 20, "bold"), fg="white", bg=NAVY).pack(side="left")
    tk.Label(head, text="  Rapprochement des pièces avec le FEC", font=(FONT, 11), fg="#C8D3EA",
             bg=NAVY).pack(side="left", pady=(8, 0))
    tk.Label(head, text="  100 % local · hors ligne  ", font=(FONT, 9, "bold"), fg="#14213D",
             bg="#BFE9CC", padx=6, pady=3).pack(side="right")

    sub = tk.Frame(root, bg=BG, padx=24, pady=10)
    sub.pack(fill="x")
    info = tk.Label(sub, text="Dossier : " + folder, font=(FONT, 9), fg=MUTED, bg=BG, anchor="w")
    info.pack(fill="x")

    # ---- cartes de synthèse
    cards = tk.Frame(root, bg=BG, padx=18)
    cards.pack(fill="x")
    card_vals = {}
    for key, title in (("certain", "Certains"), ("probable", "À valider"), ("ambigu", "Ambigus"),
                       ("aucun", "Sans correspondance"), ("fait", "Sélectionnés")):
        bgc, fgc = COLORS[key]
        f = tk.Frame(cards, bg=CARD, highlightthickness=1, highlightbackground="#E3E7EE", padx=16, pady=10)
        f.pack(side="left", padx=6, pady=6, fill="x", expand=True)
        tk.Frame(f, bg=fgc, width=4, height=38).pack(side="left", padx=(0, 12))
        v = tk.Label(f, text="–", font=(FONT, 20, "bold"), fg=fgc, bg=CARD)
        v.pack(side="left")
        tk.Label(f, text="  " + title, font=(FONT, 10), fg=MUTED, bg=CARD).pack(side="left", pady=(8, 0))
        card_vals[key] = v

    # ---- tableau
    body = tk.Frame(root, bg=BG, padx=24, pady=8)
    body.pack(fill="both", expand=True)
    cols = ("sel", "pdf", "new", "statut", "tiers", "montant", "date", "criteres")
    tree = ttk.Treeview(body, columns=cols, show="headings", selectmode="browse")
    for c, t, w, anc in (("sel", "✓", 44, "center"), ("pdf", "PDF actuel", 220, "w"), ("new", "Nouveau nom (PieceRef)", 220, "w"),
                         ("statut", "Statut", 110, "center"), ("tiers", "Tiers / libellé", 210, "w"),
                         ("montant", "TTC", 100, "e"), ("date", "Date FEC", 100, "center"),
                         ("criteres", "Mt · Date · Nom · Réf", 170, "center")):
        tree.heading(c, text=t)
        tree.column(c, width=w, anchor=anc, stretch=c in ("pdf", "new", "tiers"))
    for key, (bgc, fgc) in COLORS.items():
        tree.tag_configure(key, background=bgc)
    sb = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")

    detail = tk.Label(root, text="Survolez une ligne pour voir l'aperçu (montant, date, nom). Cliquez sur la case ✓ pour ajouter ou retirer un PDF. Double-clic : ouvrir le PDF.",
                      font=(FONT, 9), fg=MUTED, bg=BG, anchor="w", justify="left", padx=24, wraplength=1200)
    detail.pack(fill="x")

    # ---- barre d'actions
    bar = tk.Frame(root, bg=CARD, padx=24, pady=12, highlightthickness=1, highlightbackground="#E3E7EE")
    bar.pack(fill="x", side="bottom")
    btn_apply = ttk.Button(bar, text="Renommer la sélection", style="Primary.TButton")
    btn_apply.pack(side="right")
    btn_undo = ttk.Button(bar, text="Annuler le dernier renommage", style="Ghost.TButton")
    btn_undo.pack(side="right", padx=8)
    btn_report = ttk.Button(bar, text="Ouvrir le rapport", style="Ghost.TButton")
    btn_report.pack(side="right")
    btn_folder = ttk.Button(bar, text="Ouvrir le dossier", style="Ghost.TButton")
    btn_folder.pack(side="right", padx=8)
    btn_ctrl = ttk.Button(bar, text="Contrôler", style="Ghost.TButton")
    btn_ctrl.pack(side="right", padx=(0, 8))
    btn_rescan = ttk.Button(bar, text="Réanalyser", style="Ghost.TButton")
    btn_rescan.pack(side="right")
    left = tk.Frame(bar, bg=CARD)
    left.pack(side="left", fill="x", expand=True)
    status = tk.Label(left, text="", font=(FONT, 9), fg=MUTED, bg=CARD, anchor="w")
    status.pack(fill="x")
    prog = ttk.Progressbar(left, mode="determinate", length=220)
    prog.pack(anchor="w", pady=(4, 0))

    state = {"an": None, "report": None, "rows": {}, "busy": False}
    q = queue.Queue()

    def set_busy(b):
        state["busy"] = b
        for w in (btn_apply, btn_undo, btn_report, btn_rescan, btn_ctrl):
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
        s = r["s"]
        return "  ".join(["✔", "✔" if s["date_ok"] else "✘", "✔" if s["name_ratio"] >= 0.5 else "✘",
                          "✔" if s["ref_ok"] else "✘"])

    def fill():
        an = state["an"]
        tree.delete(*tree.get_children())
        state["rows"].clear()
        order = sorted(an["results"], key=lambda r: (-LEVELS[r["status"]], natkey(r["pdf"]["file"])))
        for r in order:
            e = r["entry"]
            if r["action"] == "deja_bon_nom":
                sel, stat, tag = "•", "Déjà nommé", "fait"
            elif r["status"] == "ambigu":
                sel, stat, tag = "", "Ambigu", "ambigu"
            else:
                sel, stat, tag = ("☑" if r["selected"] else "☐"), LVL_TXT[r["status"]], r["status"]
            iid = tree.insert("", "end", values=(sel, r["pdf"]["file"], r["new"] or "—", stat, e["tiers_affiche"],
                                                 money(e["ttc"]) + " €", e["date"].strftime("%d/%m/%Y") if e["date"] else "",
                                                 crit(r)), tags=(tag,))
            state["rows"][iid] = r
        for p in sorted(an["unmatched"], key=lambda p: natkey(p["file"])):
            why = "PDF scanné illisible" if p["how"] in ("scanne_sans_ocr", "illisible") else "Aucun montant du FEC trouvé"
            iid = tree.insert("", "end", values=("", p["file"], "—", "Aucun", why, "", "", ""), tags=("aucun",))
            state["rows"][iid] = {"pdf": p, "none": True}
        c = {k: 0 for k in COLORS}
        for r in an["results"]:
            if r["action"] != "deja_bon_nom":
                c[r["status"] if r["status"] in c else "probable"] += 1
        c["aucun"] = len(an["unmatched"])
        for k in ("certain", "probable", "ambigu", "aucun"):
            card_vals[k].configure(text=str(c[k]))
        refresh_buttons()

    def on_click(ev):
        if tree.identify_region(ev.x, ev.y) != "cell" or tree.identify_column(ev.x) != "#1":
            return
        iid = tree.identify_row(ev.y)
        r = state["rows"].get(iid)
        if not r or r.get("none") or r["status"] == "ambigu" or r["action"] == "deja_bon_nom" or state["busy"]:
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
        if r["note"]:
            txt += "\n⚠ " + r["note"] + " — à traiter à la main, rien ne sera renommé."
        detail.configure(text=txt)

    def on_double(ev):
        r = state["rows"].get(tree.identify_row(ev.y))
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
    ZC = {"montant": "#1E7B3A", "date": "#2F6FED", "nom": "#8E44AD"}
    page_cache = {}
    pv = {"win": None, "iid": None, "job": None, "imgs": []}

    def page_image(fname, pno):
        key = (fname, pno)
        if key not in page_cache:
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(os.path.join(folder, fname))
            try:
                page_cache[key] = pdf[min(pno, len(pdf) - 1)].render(scale=2.2).to_pil().convert("RGB")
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
        win.configure(bg="#D5DAE3")
        pv["win"] = win
        box = tk.Frame(win, bg=CARD, padx=14, pady=12)
        box.pack(padx=1, pady=1)
        title = fname + ("" if r.get("none") else "  →  " + (r["new"] or "non renommé"))
        tk.Label(box, text=title, font=(FONT, 10, "bold"), fg=TEXT, bg=CARD).grid(row=0, column=0, columnspan=2, sticky="w")
        thumb = page.copy()
        d = ImageDraw.Draw(thumb)
        for key, z in zones.items():
            if z and z[0] == pno:
                d.rectangle((z[1] * W - 6, z[2] * H - 6, z[3] * W + 6, z[4] * H + 6), outline=ZC[key], width=6)
        tk.Label(box, image=photo(fit(thumb, 300, 420)), bg=CARD, bd=1, relief="solid").grid(
            row=1, column=0, rowspan=3, padx=(0, 14), pady=(8, 0), sticky="n")
        if r.get("none"):
            tk.Label(box, text="Aucune écriture du FEC ne correspond à cette pièce.\\nPage entière affichée.",
                     font=(FONT, 10), fg=MUTED, bg=CARD, justify="left").grid(row=1, column=1, sticky="nw", pady=8)
        else:
            e = r["entry"]
            vals = {"montant": "Montant TTC attendu : %s €" % money(e["ttc"]),
                    "date": "Date attendue : %s" % (e["date"].strftime("%d/%m/%Y") if e["date"] else "—"),
                    "nom": "Tiers attendu : %s" % e["tiers_affiche"]}
            for i, key in enumerate(("montant", "date", "nom")):
                f = tk.Frame(box, bg=CARD)
                f.grid(row=1 + i, column=1, sticky="nw", pady=(8, 0))
                tk.Label(f, text=vals[key], font=(FONT, 9, "bold"), fg=ZC[key], bg=CARD).pack(anchor="w")
                z = zones.get(key)
                if z:
                    pg = thumb if z[0] == pno else page_image(fname, z[0])
                    PW, PH = pg.size
                    padx, pady = 0.05 * PW, 0.018 * PH
                    crop = pg.crop((max(0, z[1] * PW - padx), max(0, z[2] * PH - pady),
                                    min(PW, z[3] * PW + padx), min(PH, z[4] * PH + pady)))
                    tk.Label(f, image=photo(fit(crop, 380, 96)), bg=CARD, bd=2, relief="solid",
                             highlightthickness=0).pack(anchor="w", pady=(2, 0))
                else:
                    tk.Label(f, text="Zone non localisée dans la page : regardez la page entière à gauche.",
                             font=(FONT, 9), fg="#B54708", bg="#FFF6E0", padx=6, pady=4).pack(anchor="w", pady=(2, 0))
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
                    info.configure(text="Dossier : %s      FEC : %s (%d écritures)      %d PDF analysés" % (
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
        win.geometry("1120x640")
        win.configure(bg=BG)
        good = nok == 0 and not anomalies
        band = tk.Frame(win, bg="#1E7B3A" if good else "#B54708", padx=20, pady=14)
        band.pack(fill="x")
        head_txt = ("✔ Tout est conforme : %d PDF vérifiés" % len(checks)) if good else \
            ("⚠ %d PDF à vérifier, %d anomalie(s) dans le dossier" % (nok, len(anomalies)))
        tk.Label(band, text=head_txt, font=(FONT, 15, "bold"), fg="white", bg=band["bg"]).pack(anchor="w")
        tk.Label(band, text="Fichier présent · nom = PieceRef exacte du FEC · contenu identique (empreinte SHA-256 avant/après) · "
                 "montant, date et tiers relus dans le PDF", font=(FONT, 9), fg="#F0F4F8", bg=band["bg"]).pack(anchor="w")
        cols = ("f", "ex", "nom", "cont", "mt", "dt", "ti", "res")
        tv = ttk.Treeview(win, columns=cols, show="headings", height=12)
        for c, t, w in (("f", "Fichier", 230), ("ex", "Présent", 80), ("nom", "Nom = PieceRef", 140),
                        ("cont", "Contenu identique", 150), ("mt", "Montant", 85), ("dt", "Date", 70),
                        ("ti", "Tiers", 70), ("res", "Résultat", 260)):
            tv.heading(c, text=t)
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
        low.pack(fill="x")
        lines = ["Anomalies dans le dossier : " + ("aucune" if not anomalies else "")] + ["  • " + a for a in anomalies]
        lines.append("Factures (achats/ventes) du FEC sans PDF : " +
                     ("aucune" if not missing else "%d — %s" % (len(missing), ", ".join(missing[:30]) + (" …" if len(missing) > 30 else ""))))
        tk.Label(low, text="\n".join(lines), font=(FONT, 10), fg=TEXT, bg=BG, justify="left", anchor="w",
                 wraplength=1060).pack(fill="x")
        btns = tk.Frame(win, bg=BG, padx=20, pady=12)
        btns.pack(fill="x")
        ttk.Button(btns, text="Fermer", style="Primary.TButton", command=win.destroy).pack(side="right")
        ttk.Button(btns, text="Ouvrir le contrôle (CSV)", style="Ghost.TButton",
                   command=lambda: os.startfile(out)).pack(side="right", padx=8)
        tk.Label(btns, text="Enregistré : " + os.path.basename(out), font=(FONT, 9), fg=MUTED, bg=BG).pack(side="left")
        win.transient(root)
        win.lift()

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
        ex = "\n".join("  %s  →  %s" % (r["pdf"]["file"], r["new"]) for r in items[:8])
        more = "\n  … et %d autres" % (len(items) - 8) if len(items) > 8 else ""
        if not messagebox.askyesno(APP, "Renommer %d PDF ?\n\n%s%s\n\nUn journal permet d'annuler." % (len(items), ex, more)):
            return
        try:
            journal, done, skipped = apply_renames(folder, items)
        except SecurityBlock as e:
            messagebox.showerror(APP, "Arrêt de sécurité : %s" % e)
            return
        msg = "%d PDF renommés." % done
        if skipped:
            msg += "\n%d ignorés (un fichier porte déjà ce nom)." % skipped
        messagebox.showinfo(APP, msg + "\n\nJournal : " + os.path.basename(journal) +
                            "\n\nLe contrôle de conformité va maintenant relire chaque PDF renommé.")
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

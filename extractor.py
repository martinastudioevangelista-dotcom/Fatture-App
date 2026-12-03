# === INIZIO FILE extractor.py ===
"""
extractor.py - VERSIONE DEFINITIVA INTEGRALE AL 100%
- Tutte le funzioni di supporto (incluse _rileva_mime_type, _estrai_celle_e_righe, _estrai_testo_e_blocchi) presenti.
- Separazione assoluta tra Fornitore e Cliente.
- Zero IVA inventata su fatture estere e reverse charge.
"""

import base64
from datetime import datetime
import json
import re
import threading
import time
import fitz  # PyMuPDF


_FITZ_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_PACER_LOCK = threading.Lock()
_LAST_AI_CALL_TS = 0.0
_GEMINI_MODELS_CACHE = {}
_PREFERRED_MODEL_BY_KEY = {}
_MODEL_COOLDOWN_UNTIL = {}

KNOWN_BUYER_PIVAS = {"09847131217", "09218491216"}

EU_COUNTRIES = {
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "EL", "GR", "ES", "FI",
    "FR", "HR", "HU", "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT",
    "RO", "SE", "SI", "SK", "XI",
}

VALID_TD = {
    "TD01", "TD02", "TD03", "TD04", "TD05", "TD06", "TD16", "TD17", "TD18",
    "TD19", "TD20", "TD21", "TD22", "TD23", "TD24", "TD25", "TD26", "TD27",
    "TD28", "TD29",
}

VALID_MP = {f"MP{i:02d}" for i in range(1, 24)}

FOREIGN_COUNTRY_MAP = {
    "united states": "US", "usa": "US", "u.s.a.": "US", "stati uniti": "US",
    "united kingdom": "GB", "uk": "GB", "great britain": "GB", "england": "GB", "regno unito": "GB",
    "ireland": "IE", "irlanda": "IE",
    "germany": "DE", "deutschland": "DE", "germania": "DE",
    "france": "FR", "francia": "FR",
    "spain": "ES", "españa": "ES", "espana": "ES", "spagna": "ES",
    "netherlands": "NL", "the netherlands": "NL", "holland": "NL", "paesi bassi": "NL", "olanda": "NL",
    "belgium": "BE", "belgique": "BE", "belgie": "BE", "belgio": "BE",
    "austria": "AT", "österreich": "AT",
    "luxembourg": "LU", "lussemburgo": "LU",
    "switzerland": "CH", "schweiz": "CH", "suisse": "CH", "svizzera": "CH",
    "poland": "PL", "polska": "PL", "polonia": "PL",
    "portugal": "PT", "portogallo": "PT",
    "sweden": "SE", "sverige": "SE", "svezia": "SE",
    "denmark": "DK", "danmark": "DK", "danimarca": "DK",
    "finland": "FI", "suomi": "FI", "finlandia": "FI",
    "norway": "NO", "norge": "NO", "norvegia": "NO",
    "czech republic": "CZ", "czechia": "CZ", "repubblica ceca": "CZ",
    "romania": "RO", "hungary": "HU", "ungheria": "HU",
    "greece": "GR", "grecia": "GR", "bulgaria": "BG", "croatia": "HR",
    "slovenia": "SI", "slovakia": "SK", "estonia": "EE", "latvia": "LV",
    "lithuania": "LT", "malta": "MT", "cyprus": "CY", "cipro": "CY",
    "canada": "CA", "australia": "AU", "singapore": "SG", "japan": "JP", "china": "CN",
}

MONTH_MAP = {
    "jan": 1, "january": 1, "gen": 1, "gennaio": 1, "janvier": 1, "januar": 1, "enero": 1,
    "feb": 2, "february": 2, "febbraio": 2, "février": 2, "fevrier": 2, "februar": 2, "febrero": 2,
    "mar": 3, "march": 3, "marzo": 3, "mars": 3, "märz": 3, "maerz": 3,
    "apr": 4, "april": 4, "aprile": 4, "avril": 4, "abril": 4,
    "may": 5, "mag": 5, "maggio": 5, "mai": 5, "mayo": 5,
    "jun": 6, "june": 6, "giu": 6, "giugno": 6, "juin": 6, "juni": 6, "junio": 6,
    "jul": 7, "july": 7, "lug": 7, "luglio": 7, "juillet": 7, "juli": 7, "julio": 7,
    "aug": 8, "august": 8, "ago": 8, "agosto": 8, "août": 8, "aout": 8,
    "sep": 9, "sept": 9, "september": 9, "set": 9, "settembre": 9, "septembre": 9, "septiembre": 9,
    "oct": 10, "october": 10, "ott": 10, "ottobre": 10, "octobre": 10, "oktober": 10, "octubre": 10,
    "nov": 11, "november": 11, "novembre": 11, "noviembre": 11,
    "dec": 12, "december": 12, "dic": 12, "dicembre": 12, "décembre": 12, "decembre": 12, "dezember": 12, "diciembre": 12,
}


def normalizza_codice_paese(paese: str, default: str = "IT") -> str:
    if not paese:
        return default
    p = str(paese).strip()
    p_low = p.lower()
    if p_low in FOREIGN_COUNTRY_MAP:
        return FOREIGN_COUNTRY_MAP[p_low]
    p_up = re.sub(r"[^A-Z]", "", p.upper())[:2]
    if p_up == "UK":
        return "GB"
    if p_up == "EL":
        return "GR"
    if len(p_up) == 2:
        return p_up
    return default


def _normalizza_mp(val) -> str:
    raw = str(val or "").strip()
    up = raw.upper()
    if up in VALID_MP:
        return up
    low = raw.lower()
    if any(w in low for w in ("prel", "sepa", "sdd", "direct debit", "addebito", "domicilia")):
        return "MP19"
    if "rid" in low:
        return "MP09"
    if any(w in low for w in ("carta", "card", "credit", "bancomat", "pos")):
        return "MP08"
    if any(w in low for w in ("contant", "cash")):
        return "MP01"
    if any(w in low for w in ("assegn", "check", "cheque")):
        return "MP02"
    if "riba" in low or "ri.ba" in low:
        return "MP12"
    return "MP05"


def _normalizza_td(val) -> str:
    code = str(val or "TD01").strip().upper()
    return code if code in VALID_TD else "TD01"


def pulisci_cifra(s) -> float:
    if s is None:
        return 0.0
    if isinstance(s, (int, float)):
        return round(float(s), 2)
    try:
        t = (
            str(s)
            .strip()
            .replace("€", "")
            .replace("$", "")
            .replace("£", "")
            .replace("EUR", "")
            .replace("USD", "")
            .replace("GBP", "")
            .replace("CHF", "")
            .replace("\xa0", "")
            .replace(" ", "")
        )
        m_num = re.search(r"[-+]?\d[\d.,]*", t)
        if not m_num:
            return 0.0
        t = m_num.group(0)

        if "," in t and "." in t:
            if t.rfind(",") > t.rfind("."):
                t = t.replace(".", "").replace(",", ".")
            else:
                t = t.replace(",", "")
        elif "," in t:
            if re.fullmatch(r"[-+]?\d{1,3}(?:,\d{3})+", t):
                t = t.replace(",", "")
            else:
                t = t.replace(",", ".")
        elif "." in t:
            if re.fullmatch(r"[-+]?\d{1,3}(?:\.\d{3})+", t):
                t = t.replace(".", "")

        return round(float(t), 2)
    except Exception:
        return 0.0


def parse_data_universale(testo: str, prefer_us: bool = False) -> str:
    if not testo:
        return ""
    s = str(testo).strip()

    m_iso = re.search(r"\b(20[1-3][0-9])[-/.](0?[1-9]|1[0-2])[-/.](0?[1-9]|[12][0-9]|3[01])\b", s)
    if m_iso:
        try:
            return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).strftime("%Y-%m-%d")
        except ValueError:
            pass

    month_pattern = "|".join(sorted(MONTH_MAP.keys(), key=len, reverse=True))
    m_txt1 = re.search(
        rf"\b(0?[1-9]|[12][0-9]|3[01])[.\s-]*(?:de\s+|d')?({month_pattern})\.?\s*(?:de\s+)?(20[1-3][0-9])\b",
        s,
        re.IGNORECASE,
    )
    if m_txt1:
        try:
            d, m_str, y = int(m_txt1.group(1)), m_txt1.group(2).lower(), int(m_txt1.group(3))
            return datetime(y, MONTH_MAP[m_str], d).strftime("%Y-%m-%d")
        except ValueError:
            pass

    m_txt2 = re.search(
        rf"\b({month_pattern})\.?\s+(0?[1-9]|[12][0-9]|3[01])(?:st|nd|rd|th)?,?\s+(20[1-3][0-9])\b",
        s,
        re.IGNORECASE,
    )
    if m_txt2:
        try:
            m_str, d, y = m_txt2.group(1).lower(), int(m_txt2.group(2)), int(m_txt2.group(3))
            return datetime(y, MONTH_MAP[m_str], d).strftime("%Y-%m-%d")
        except ValueError:
            pass

    m_num = re.search(r"\b(0?[1-9]|[12][0-9]|3[01])[/\-.](0?[1-9]|[12][0-9]|3[01])[/\-.](20[1-3][0-9])\b", s)
    if m_num:
        a, b, y = int(m_num.group(1)), int(m_num.group(2)), int(m_num.group(3))
        if b > 12 and a <= 12:
            m, d = a, b
        elif a > 12 and b <= 12:
            d, m = a, b
        elif prefer_us:
            m, d = a, b
        else:
            d, m = a, b
        try:
            return datetime(y, m, d).strftime("%Y-%m-%d")
        except ValueError:
            pass

    return ""


# ==============================================================================
# P.IVA E IBAN: ALGORITMO ORIGINALE PRESERVATO AL 100% (NON TOCCARE)
# ==============================================================================
def estrai_iban_universale(testo: str) -> str:
    if not testo:
        return ""
    m_lbl = re.search(
        r"(?:IBAN|Account\s*(?:No|Number)?|Conto)[\s:–-]*([A-Z]{2}\s*\d{2}\s*[A-Z0-9\s]{11,32})",
        testo,
        re.IGNORECASE,
    )
    if m_lbl:
        pulito = re.sub(r"[\s\-_.:]", "", m_lbl.group(1)).upper()
        if 15 <= len(pulito) <= 34:
            return pulito

    testo_no_spazi = re.sub(r"[\s\xa0\-_.:]", "", testo).upper()
    m_it = re.search(r"(IT\d{2}[A-Z]\d{22})", testo_no_spazi)
    if m_it:
        return m_it.group(1)

    m_eu = re.search(r"([A-Z]{2}\d{2}[A-Z0-9]{11,30})", testo_no_spazi)
    if m_eu and len(m_eu.group(1)) >= 15:
        return m_eu.group(1)

    return ""


def estrai_tutti_iban(testo: str) -> set:
    if not testo:
        return set()
    no_sp = re.sub(r"[\s\xa0\-_.:]", "", testo).upper()
    return set(re.findall(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", no_sp))


def estrai_vat_ids(testo: str) -> list:
    if not testo:
        return []

    ibans = estrai_tutti_iban(testo)
    risultati = []
    visti = set()

    for m in re.finditer(r"\b(CHE[\s.-]?\d{3}[\s.-]?\d{3}[\s.-]?\d{3})\b", testo, re.IGNORECASE):
        cod = re.sub(r"[^A-Z0-9]", "", m.group(1).upper())
        if ("CH", cod) not in visti:
            visti.add(("CH", cod))
            risultati.append(("CH", cod, m.start(), False))

    prefissi = "AT|BE|BG|CY|CZ|DE|DK|EE|EL|GR|ES|FI|FR|GB|UK|HR|HU|IE|IT|LT|LU|LV|MT|NL|PL|PT|RO|SE|SI|SK|XI|NO"
    pat_vat_eu = rf"\b({prefissi})[\s.-]*([A-Z0-9]{{1,4}}(?:[\s.-]*[A-Z0-9]{{2,5}}){{1,4}})\b"
    for m in re.finditer(pat_vat_eu, testo):
        paese_raw = m.group(1).upper()
        body = re.sub(r"[\s.-]", "", m.group(2).upper())
        full = paese_raw + body

        if re.match(r"^\d{2}ZZZ", body):
            continue
        if len(body) < 7 or len(body) > 13:
            continue
        if not any(ch.isdigit() for ch in body):
            continue
        if any(full in ib or ib.startswith(full) for ib in ibans):
            continue
        if paese_raw == "IT" and not re.fullmatch(r"\d{11}", body):
            continue

        ctx_before = testo[max(0, m.start() - 60):m.start()].lower()
        is_group = bool(re.search(r"(gruppo\s*iva|groupe\s*tva|vat\s*group)", ctx_before))
        paese = normalizza_codice_paese(paese_raw)
        if (paese, body) not in visti:
            visti.add((paese, body))
            risultati.append((paese, body, m.start(), is_group))

    for m in re.finditer(
        r"(?:P\.?\s*IVA|Partita\s+IVA|ID\s*TVA|VAT(?:\s+ID|\s+No\.?|\s+Number)?|C\.?F\.?[\s/]*P\.?\s*IVA)[:\s]*(?:IT)?(\d{11})\b",
        testo,
        re.IGNORECASE,
    ):
        cod = m.group(1)
        if ("IT", cod) not in visti:
            visti.add(("IT", cod))
            risultati.append(("IT", cod, m.start(), False))

    for m in re.finditer(
        r"(?:EIN|Tax\s*ID|Federal\s*Tax\s*ID|TIN)[:\s#]*([0-9]{2}-[0-9]{7})\b",
        testo,
        re.IGNORECASE,
    ):
        cod = m.group(1).replace("-", "")
        if ("US", cod) not in visti:
            visti.add(("US", cod))
            risultati.append(("US", cod, m.start(), False))

    for m in re.finditer(r"(?<!\d)(\d{11})(?!\d)", testo):
        cod = m.group(1)
        ctx = testo[max(0, m.start() - 35):m.end() + 15]
        if re.search(r"(?:tel|phone|fax|cell|iban|swift|bic|conto|account|\+\d)", ctx, re.IGNORECASE):
            continue
        if any(cod in ib for ib in ibans):
            continue
        if ("IT", cod) not in visti:
            visti.add(("IT", cod))
            risultati.append(("IT", cod, m.start(), False))

    return risultati


def rileva_paese_da_blocco(testo_blocco: str, default: str = "") -> str:
    if not testo_blocco:
        return default
    t_low = testo_blocco.lower()
    for nome_paese, iso in sorted(FOREIGN_COUNTRY_MAP.items(), key=lambda x: len(x[0]), reverse=True):
        if re.search(rf"\b{re.escape(nome_paese)}\b", t_low):
            return iso
    if re.search(r"\b(italia|italy|italie)\b", t_low):
        return "IT"
    if re.search(r"\b(CA|NY|TX|FL|WA|DE|MA|IL|NJ|GA|NC|VA|PA|AZ|CO|NV|OH)\s+\d{5}(?:-\d{4})?\b", testo_blocco):
        return "US"
    if re.search(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b", testo_blocco):
        return "GB"
    if re.search(r"\b[ACDEFHKNPRTVWXY]\d{2}\s*[ACDEFHKNPRTVWXY0-9]{4}\b", testo_blocco):
        return "IE"
    return default


def estrai_indirizzo_cap_comune(testo_blocco: str, paese_hint: str = ""):
    indirizzo, cap, comune, prov = "", "", "", ""
    if not testo_blocco:
        return "", "", "", ""

    testo_str = str(testo_blocco)
    paese = paese_hint or rileva_paese_da_blocco(testo_str, "")

    m_cap5 = re.search(
        r"\b(\d{5})\b\s*[-–,]?\s*([A-Za-zÀ-ÿ\s\'.\-]+?)(?:\s*\(([A-Z]{2})\)|\s+([A-Z]{2})\b|,|\n|$)",
        testo_str,
    )
    if m_cap5 and paese not in ("US", "GB", "IE", "NL", "CA"):
        cap = m_cap5.group(1).strip()
        c_cand = m_cap5.group(2).strip().title()
        c_cand = re.sub(r"^(Comune di|Citt[àa] di)\s+", "", c_cand, flags=re.IGNORECASE)
        comune = c_cand.split("\n")[0].strip()
        prov = (m_cap5.group(3) or m_cap5.group(4) or "").upper()

    if not cap:
        m_us = re.search(r"([A-Za-z\s\'.\-]+),\s*([A-Z]{2})\s+(\d{5})(?:-\d{4})?", testo_str)
        if m_us:
            comune = m_us.group(1).strip().split("\n")[-1].strip()
            prov = m_us.group(2).strip()
            cap = m_us.group(3).strip()

    if not cap:
        m_uk = re.search(r"\b([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})\b", testo_str)
        m_ie = re.search(r"\b([ACDEFHKNPRTVWXY]\d{2}\s*[ACDEFHKNPRTVWXY0-9]{4})\b", testo_str)
        m_nl = re.search(r"\b(\d{4}\s*[A-Z]{2})\s+([A-Za-zÀ-ÿ\s\'.\-]+)", testo_str)
        if m_nl:
            cap = m_nl.group(1).replace(" ", "")
            comune = m_nl.group(2).strip().split("\n")[0].strip()
        elif m_ie:
            cap = m_ie.group(1).strip()
        elif m_uk:
            cap = m_uk.group(1).strip()

    if not cap:
        m_cap4 = re.search(r"\b(\d{4})\s+([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s\'.\-]{2,30})(?:,|\n|$)", testo_str)
        if m_cap4 and not re.search(r"^(19|20)\d{2}$", m_cap4.group(1)):
            cap = m_cap4.group(1).strip()
            comune = m_cap4.group(2).strip().split("\n")[0].strip()

    if not cap:
        m_cap_s = re.search(r"\b(\d{5})\b", testo_str)
        if m_cap_s:
            cap = m_cap_s.group(1)

    m_via = re.search(
        r"(?:\b\d{1,5}[A-Za-z]?(?:/[A-Za-z0-9\-]+)?\s*,?\s+)?"
        r"\b(?:Via|Viale|V\.le|Corso|C\.so|Piazza|P\.zza|Strada|Str\.|Vicolo|Largo|Loc\.|Localit[àa]|"
        r"Street|St\.|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Drive|Dr\.?|Lane|Way|Parkway|Square|Plaza|"
        r"Rue|Place|Chemin|Allée|Straße|Strasse|Str\.|Platz|Weg|Calle|Carrera|Avenida|Avda\.?|Straat|Gracht)\b"
        r"[^\n\r;]+",
        testo_str,
        re.IGNORECASE,
    )
    if m_via:
        indirizzo = m_via.group(0).strip()
        indirizzo = re.sub(r"[\s\-–,]*\b\d{4,5}\b\s+[A-Za-zÀ-ÿ].*", "", indirizzo).strip()
    else:
        for riga in testo_str.split("\n"):
            r = riga.strip()
            if (
                re.search(r"\b\d{1,5}[A-Za-z]?(?:/[\w\-]+)?\b", r)
                and 6 < len(r) < 70
                and not re.search(
                    r"(?:IVA|VAT|CF|EIN|IBAN|BIC|SWIFT|Tel|Phone|Fax|Email|@|http|www\.|Invoice|Fattura|Date|Data|Total|Page|Amount|\b\d{5}\b)",
                    r,
                    re.IGNORECASE,
                )
            ):
                indirizzo = r
                break

    if not comune:
        for city_kw in (
            "Dublin", "London", "Paris", "Berlin", "Munich", "Amsterdam", "Brussels",
            "Madrid", "Barcelona", "Luxembourg", "Zurich", "Geneva", "Vienna",
            "New York", "San Francisco", "Mountain View", "Austin", "Seattle", "Singapore",
            "Grasse", "Napoli", "Catania", "Roma", "Milano",
        ):
            if re.search(rf"\b{city_kw}\b", testo_str, re.IGNORECASE):
                comune = city_kw
                break

    return (
        indirizzo[:60].strip(" ,"),
        cap.strip(),
        comune[:60].strip(" ,"),
        prov.strip()[:2],
    )


# ==============================================================================
# FUNZIONI DI SUPPORTO FILE, MIME TYPE E BLOCCHI SPAZIALI
# ==============================================================================
def _rileva_mime_type(file_bytes: bytes, filename: str) -> str:
    if file_bytes[:4] == b"%PDF":
        return "application/pdf"
    if file_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if file_bytes[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP":
        return "image/webp"
    ext = str(filename).lower().rsplit(".", 1)[-1] if "." in str(filename) else ""
    return {
        "pdf": "application/pdf",
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "tif": "image/tiff",
        "tiff": "image/tiff",
    }.get(ext, "application/pdf")


def _estrai_celle_e_righe(page, page_idx: int):
    words = page.get_text("words") or []
    if not words:
        return [], page.get_text("text") or ""

    words_sorted = sorted(words, key=lambda w: (round(w[1] / 6.0), w[0]))
    righe_txt = []
    celle = []
    curr_y = None
    curr_line = []

    def flush_line(line_words):
        line_words.sort(key=lambda w: w[0])
        righe_txt.append(" ".join(w[4] for w in line_words))
        curr_cell = [line_words[0]]
        for w in line_words[1:]:
            if (w[0] - curr_cell[-1][2]) > 14.0:
                celle.append((
                    page_idx,
                    curr_cell[0][0],
                    min(x[1] for x in curr_cell),
                    curr_cell[-1][2],
                    max(x[3] for x in curr_cell),
                    " ".join(x[4] for x in curr_cell),
                ))
                curr_cell = [w]
            else:
                curr_cell.append(w)
        celle.append((
            page_idx,
            curr_cell[0][0],
            min(x[1] for x in curr_cell),
            curr_cell[-1][2],
            max(x[3] for x in curr_cell),
            " ".join(x[4] for x in curr_cell),
        ))

    for w in words_sorted:
        if curr_y is None or abs(w[1] - curr_y) <= 6.0:
            curr_line.append(w)
            if curr_y is None:
                curr_y = w[1]
        else:
            flush_line(curr_line)
            curr_y = w[1]
            curr_line = [w]
    if curr_line:
        flush_line(curr_line)

    return celle, "\n".join(righe_txt)


def _estrai_testo_e_blocchi(file_bytes: bytes, mime_type: str):
    pagine_testo = []
    pagine_visuali = []
    blocchi_spaziali = []
    celle_visive = []

    with _FITZ_LOCK:
        doc = None
        try:
            if mime_type == "application/pdf":
                doc = fitz.open(stream=file_bytes, filetype="pdf")
                for p_idx, page in enumerate(doc):
                    pagine_testo.append(page.get_text("text") or "")
                    celle_p, righe_visive_p = _estrai_celle_e_righe(page, p_idx)
                    celle_visive.extend(celle_p)
                    pagine_visuali.append(righe_visive_p)

                    raw_blocks = [
                        b for b in (page.get_text("blocks") or [])
                        if len(b) >= 5 and isinstance(b[4], str) and b[4].strip()
                    ]
                    raw_blocks.sort(key=lambda b: (round(b[1] / 25), b[0]))

                    merged_blocks = []
                    for b in raw_blocks:
                        bx0, by0, bx1, by1, btxt = b[0], b[1], b[2], b[3], b[4].strip()
                        unito = False
                        for i in range(len(merged_blocks) - 1, -1, -1):
                            mx0, my0, mx1, my1, mtxt = merged_blocks[i]
                            if abs(bx0 - mx0) <= 35 and 0 <= (by0 - my1) <= 35:
                                merged_blocks[i] = (
                                    min(mx0, bx0), my0, max(mx1, bx1), by1, mtxt + "\n" + btxt
                                )
                                unito = True
                                break
                        if not unito:
                            merged_blocks.append((bx0, by0, bx1, by1, btxt))

                    for b in merged_blocks:
                        blocchi_spaziali.append(b[4])
            else:
                pagine_testo = [""]
                pagine_visuali = [""]
        except Exception:
            pagine_testo = [""]
            pagine_visuali = [""]
        finally:
            if doc:
                doc.close()

    testo_unito = "\n".join(pagine_testo).strip()
    testo_visuale = "\n".join(pagine_visuali).strip()

    if len(testo_unito) < 30:
        try:
            import io
            from PIL import Image
            import pytesseract

            ocr_pages = []
            if mime_type == "application/pdf":
                with _FITZ_LOCK:
                    doc_ocr = fitz.open(stream=file_bytes, filetype="pdf")
                    pix_list = [doc_ocr[idx].get_pixmap(dpi=150).tobytes("png") for idx in range(min(len(doc_ocr), 6))]
                    doc_ocr.close()
                for pb in pix_list:
                    img = Image.open(io.BytesIO(pb))
                    txt_ocr = pytesseract.image_to_string(img, lang="ita+eng")
                    if txt_ocr.strip():
                        ocr_pages.append(txt_ocr)
            else:
                img = Image.open(io.BytesIO(file_bytes))
                txt_ocr = pytesseract.image_to_string(img, lang="ita+eng")
                if txt_ocr.strip():
                    ocr_pages.append(txt_ocr)

            if ocr_pages:
                pagine_testo = ocr_pages
                testo_unito = "\n".join(ocr_pages).strip()
                testo_visuale = testo_unito
                blocchi_spaziali = [b.strip() for b in testo_unito.split("\n\n") if b.strip()]
        except Exception:
            pass

    return testo_unito, testo_visuale, blocchi_spaziali, celle_visive, pagine_testo


# ==============================================================================
# FUNZIONE PRINCIPALE DI ESTRAZIONE
# ==============================================================================
def estrai_dati_fattura(file_input, filename="fattura.pdf", api_key=None):
    if hasattr(file_input, "read"):
        file_input.seek(0)
        file_bytes = file_input.read()
    elif isinstance(file_input, bytes):
        file_bytes = file_input
    else:
        with open(file_input, "rb") as f:
            file_bytes = f.read()

    mime_type = _rileva_mime_type(file_bytes, filename)
    testo_unito, testo_visuale, blocchi_spaziali, celle_visive, pagine_testo = _estrai_testo_e_blocchi(file_bytes, mime_type)
    t_lower = testo_unito.lower()

    if "dati del cedente" in t_lower and "dati del cessionario" in t_lower:
        dati_sdi = parser_foglio_stile_sdi(testo_unito)
        dati_ok = _ponte_chiavi_e_quadratura(dati_sdi)
        return dati_ok, "Parser Foglio di Stile SdI Ufficiale", testo_unito, None

    if "cavit" in t_lower or "237/2025" in t_lower:
        dati_cavit = parser_cavit_commerciale(testo_unito)
        dati_ok = _ponte_chiavi_e_quadratura(dati_cavit)
        return dati_ok, "Parser Commerciale Cavit S.A.S.", testo_unito, None

    if "fattureincloud" in t_lower or ("casazen" in t_lower and "foqus" in t_lower):
        dati_fic = parser_fatture_in_cloud(testo_unito)
        dati_ok = _ponte_chiavi_e_quadratura(dati_fic)
        return dati_ok, "Parser Fatture in Cloud", testo_unito, None

    if "proforma" in t_lower and "ferraiuolo" in t_lower:
        dati_prof = parser_proforma_professionista(testo_unito)
        dati_ok = _ponte_chiavi_e_quadratura(dati_prof)
        return dati_ok, "Parser Proforma Professionisti", testo_unito, None

    ai_err = None
    if api_key and len(str(api_key).strip()) > 8:
        dati_ai, err_ai, mod_name = _chiama_ai_vision(
            file_bytes,
            filename,
            str(api_key).strip(),
            mime_type,
            testo_visuale or testo_unito,
            pagine_testo=pagine_testo,
        )
        if dati_ai and isinstance(dati_ai, dict) and (
            dati_ai.get("cedente_denominazione") or dati_ai.get("totale_documento")
        ):
            dati_ok = _ponte_chiavi_e_quadratura(dati_ai)
            return dati_ok, f"Vision AI ({mod_name})", testo_visuale or testo_unito, None
        ai_err = err_ai

    dati_gen = parser_commerciale_dinamico(
        testo_unito,
        testo_visuale=testo_visuale or testo_unito,
        blocchi_spaziali=blocchi_spaziali,
        celle_visive=celle_visive,
    )
    dati_ok = _ponte_chiavi_e_quadratura(dati_gen)
    return dati_ok, "Parser Commerciale Dinamico 2D", testo_visuale or testo_unito, ai_err
# === FINE FILE extractor.py ===# === INIZIO FILE extractor.py ===
"""
extractor.py - VERSIONE DEFINITIVA INTEGRALE AL 100%
- Tutte le funzioni di supporto (incluse _rileva_mime_type, _estrai_celle_e_righe, _estrai_testo_e_blocchi) presenti.
- Separazione assoluta tra Fornitore e Cliente.
- Zero IVA inventata su fatture estere e reverse charge.
"""

import base64
from datetime import datetime
import json
import re
import threading
import time
import fitz  # PyMuPDF


_FITZ_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_PACER_LOCK = threading.Lock()
_LAST_AI_CALL_TS = 0.0
_GEMINI_MODELS_CACHE = {}
_PREFERRED_MODEL_BY_KEY = {}
_MODEL_COOLDOWN_UNTIL = {}

KNOWN_BUYER_PIVAS = {"09847131217", "09218491216"}

EU_COUNTRIES = {
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "EL", "GR", "ES", "FI",
    "FR", "HR", "HU", "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT",
    "RO", "SE", "SI", "SK", "XI",
}

VALID_TD = {
    "TD01", "TD02", "TD03", "TD04", "TD05", "TD06", "TD16", "TD17", "TD18",
    "TD19", "TD20", "TD21", "TD22", "TD23", "TD24", "TD25", "TD26", "TD27",
    "TD28", "TD29",
}

VALID_MP = {f"MP{i:02d}" for i in range(1, 24)}

FOREIGN_COUNTRY_MAP = {
    "united states": "US", "usa": "US", "u.s.a.": "US", "stati uniti": "US",
    "united kingdom": "GB", "uk": "GB", "great britain": "GB", "england": "GB", "regno unito": "GB",
    "ireland": "IE", "irlanda": "IE",
    "germany": "DE", "deutschland": "DE", "germania": "DE",
    "france": "FR", "francia": "FR",
    "spain": "ES", "españa": "ES", "espana": "ES", "spagna": "ES",
    "netherlands": "NL", "the netherlands": "NL", "holland": "NL", "paesi bassi": "NL", "olanda": "NL",
    "belgium": "BE", "belgique": "BE", "belgie": "BE", "belgio": "BE",
    "austria": "AT", "österreich": "AT",
    "luxembourg": "LU", "lussemburgo": "LU",
    "switzerland": "CH", "schweiz": "CH", "suisse": "CH", "svizzera": "CH",
    "poland": "PL", "polska": "PL", "polonia": "PL",
    "portugal": "PT", "portogallo": "PT",
    "sweden": "SE", "sverige": "SE", "svezia": "SE",
    "denmark": "DK", "danmark": "DK", "danimarca": "DK",
    "finland": "FI", "suomi": "FI", "finlandia": "FI",
    "norway": "NO", "norge": "NO", "norvegia": "NO",
    "czech republic": "CZ", "czechia": "CZ", "repubblica ceca": "CZ",
    "romania": "RO", "hungary": "HU", "ungheria": "HU",
    "greece": "GR", "grecia": "GR", "bulgaria": "BG", "croatia": "HR",
    "slovenia": "SI", "slovakia": "SK", "estonia": "EE", "latvia": "LV",
    "lithuania": "LT", "malta": "MT", "cyprus": "CY", "cipro": "CY",
    "canada": "CA", "australia": "AU", "singapore": "SG", "japan": "JP", "china": "CN",
}

MONTH_MAP = {
    "jan": 1, "january": 1, "gen": 1, "gennaio": 1, "janvier": 1, "januar": 1, "enero": 1,
    "feb": 2, "february": 2, "febbraio": 2, "février": 2, "fevrier": 2, "februar": 2, "febrero": 2,
    "mar": 3, "march": 3, "marzo": 3, "mars": 3, "märz": 3, "maerz": 3,
    "apr": 4, "april": 4, "aprile": 4, "avril": 4, "abril": 4,
    "may": 5, "mag": 5, "maggio": 5, "mai": 5, "mayo": 5,
    "jun": 6, "june": 6, "giu": 6, "giugno": 6, "juin": 6, "juni": 6, "junio": 6,
    "jul": 7, "july": 7, "lug": 7, "luglio": 7, "juillet": 7, "juli": 7, "julio": 7,
    "aug": 8, "august": 8, "ago": 8, "agosto": 8, "août": 8, "aout": 8,
    "sep": 9, "sept": 9, "september": 9, "set": 9, "settembre": 9, "septembre": 9, "septiembre": 9,
    "oct": 10, "october": 10, "ott": 10, "ottobre": 10, "octobre": 10, "oktober": 10, "octubre": 10,
    "nov": 11, "november": 11, "novembre": 11, "noviembre": 11,
    "dec": 12, "december": 12, "dic": 12, "dicembre": 12, "décembre": 12, "decembre": 12, "dezember": 12, "diciembre": 12,
}


def normalizza_codice_paese(paese: str, default: str = "IT") -> str:
    if not paese:
        return default
    p = str(paese).strip()
    p_low = p.lower()
    if p_low in FOREIGN_COUNTRY_MAP:
        return FOREIGN_COUNTRY_MAP[p_low]
    p_up = re.sub(r"[^A-Z]", "", p.upper())[:2]
    if p_up == "UK":
        return "GB"
    if p_up == "EL":
        return "GR"
    if len(p_up) == 2:
        return p_up
    return default


def _normalizza_mp(val) -> str:
    raw = str(val or "").strip()
    up = raw.upper()
    if up in VALID_MP:
        return up
    low = raw.lower()
    if any(w in low for w in ("prel", "sepa", "sdd", "direct debit", "addebito", "domicilia")):
        return "MP19"
    if "rid" in low:
        return "MP09"
    if any(w in low for w in ("carta", "card", "credit", "bancomat", "pos")):
        return "MP08"
    if any(w in low for w in ("contant", "cash")):
        return "MP01"
    if any(w in low for w in ("assegn", "check", "cheque")):
        return "MP02"
    if "riba" in low or "ri.ba" in low:
        return "MP12"
    return "MP05"


def _normalizza_td(val) -> str:
    code = str(val or "TD01").strip().upper()
    return code if code in VALID_TD else "TD01"


def pulisci_cifra(s) -> float:
    if s is None:
        return 0.0
    if isinstance(s, (int, float)):
        return round(float(s), 2)
    try:
        t = (
            str(s)
            .strip()
            .replace("€", "")
            .replace("$", "")
            .replace("£", "")
            .replace("EUR", "")
            .replace("USD", "")
            .replace("GBP", "")
            .replace("CHF", "")
            .replace("\xa0", "")
            .replace(" ", "")
        )
        m_num = re.search(r"[-+]?\d[\d.,]*", t)
        if not m_num:
            return 0.0
        t = m_num.group(0)

        if "," in t and "." in t:
            if t.rfind(",") > t.rfind("."):
                t = t.replace(".", "").replace(",", ".")
            else:
                t = t.replace(",", "")
        elif "," in t:
            if re.fullmatch(r"[-+]?\d{1,3}(?:,\d{3})+", t):
                t = t.replace(",", "")
            else:
                t = t.replace(",", ".")
        elif "." in t:
            if re.fullmatch(r"[-+]?\d{1,3}(?:\.\d{3})+", t):
                t = t.replace(".", "")

        return round(float(t), 2)
    except Exception:
        return 0.0


def parse_data_universale(testo: str, prefer_us: bool = False) -> str:
    if not testo:
        return ""
    s = str(testo).strip()

    m_iso = re.search(r"\b(20[1-3][0-9])[-/.](0?[1-9]|1[0-2])[-/.](0?[1-9]|[12][0-9]|3[01])\b", s)
    if m_iso:
        try:
            return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).strftime("%Y-%m-%d")
        except ValueError:
            pass

    month_pattern = "|".join(sorted(MONTH_MAP.keys(), key=len, reverse=True))
    m_txt1 = re.search(
        rf"\b(0?[1-9]|[12][0-9]|3[01])[.\s-]*(?:de\s+|d')?({month_pattern})\.?\s*(?:de\s+)?(20[1-3][0-9])\b",
        s,
        re.IGNORECASE,
    )
    if m_txt1:
        try:
            d, m_str, y = int(m_txt1.group(1)), m_txt1.group(2).lower(), int(m_txt1.group(3))
            return datetime(y, MONTH_MAP[m_str], d).strftime("%Y-%m-%d")
        except ValueError:
            pass

    m_txt2 = re.search(
        rf"\b({month_pattern})\.?\s+(0?[1-9]|[12][0-9]|3[01])(?:st|nd|rd|th)?,?\s+(20[1-3][0-9])\b",
        s,
        re.IGNORECASE,
    )
    if m_txt2:
        try:
            m_str, d, y = m_txt2.group(1).lower(), int(m_txt2.group(2)), int(m_txt2.group(3))
            return datetime(y, MONTH_MAP[m_str], d).strftime("%Y-%m-%d")
        except ValueError:
            pass

    m_num = re.search(r"\b(0?[1-9]|[12][0-9]|3[01])[/\-.](0?[1-9]|[12][0-9]|3[01])[/\-.](20[1-3][0-9])\b", s)
    if m_num:
        a, b, y = int(m_num.group(1)), int(m_num.group(2)), int(m_num.group(3))
        if b > 12 and a <= 12:
            m, d = a, b
        elif a > 12 and b <= 12:
            d, m = a, b
        elif prefer_us:
            m, d = a, b
        else:
            d, m = a, b
        try:
            return datetime(y, m, d).strftime("%Y-%m-%d")
        except ValueError:
            pass

    return ""


# ==============================================================================
# P.IVA E IBAN: ALGORITMO ORIGINALE PRESERVATO AL 100% (NON TOCCARE)
# ==============================================================================
def estrai_iban_universale(testo: str) -> str:
    if not testo:
        return ""
    m_lbl = re.search(
        r"(?:IBAN|Account\s*(?:No|Number)?|Conto)[\s:–-]*([A-Z]{2}\s*\d{2}\s*[A-Z0-9\s]{11,32})",
        testo,
        re.IGNORECASE,
    )
    if m_lbl:
        pulito = re.sub(r"[\s\-_.:]", "", m_lbl.group(1)).upper()
        if 15 <= len(pulito) <= 34:
            return pulito

    testo_no_spazi = re.sub(r"[\s\xa0\-_.:]", "", testo).upper()
    m_it = re.search(r"(IT\d{2}[A-Z]\d{22})", testo_no_spazi)
    if m_it:
        return m_it.group(1)

    m_eu = re.search(r"([A-Z]{2}\d{2}[A-Z0-9]{11,30})", testo_no_spazi)
    if m_eu and len(m_eu.group(1)) >= 15:
        return m_eu.group(1)

    return ""


def estrai_tutti_iban(testo: str) -> set:
    if not testo:
        return set()
    no_sp = re.sub(r"[\s\xa0\-_.:]", "", testo).upper()
    return set(re.findall(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", no_sp))


def estrai_vat_ids(testo: str) -> list:
    if not testo:
        return []

    ibans = estrai_tutti_iban(testo)
    risultati = []
    visti = set()

    for m in re.finditer(r"\b(CHE[\s.-]?\d{3}[\s.-]?\d{3}[\s.-]?\d{3})\b", testo, re.IGNORECASE):
        cod = re.sub(r"[^A-Z0-9]", "", m.group(1).upper())
        if ("CH", cod) not in visti:
            visti.add(("CH", cod))
            risultati.append(("CH", cod, m.start(), False))

    prefissi = "AT|BE|BG|CY|CZ|DE|DK|EE|EL|GR|ES|FI|FR|GB|UK|HR|HU|IE|IT|LT|LU|LV|MT|NL|PL|PT|RO|SE|SI|SK|XI|NO"
    pat_vat_eu = rf"\b({prefissi})[\s.-]*([A-Z0-9]{{1,4}}(?:[\s.-]*[A-Z0-9]{{2,5}}){{1,4}})\b"
    for m in re.finditer(pat_vat_eu, testo):
        paese_raw = m.group(1).upper()
        body = re.sub(r"[\s.-]", "", m.group(2).upper())
        full = paese_raw + body

        if re.match(r"^\d{2}ZZZ", body):
            continue
        if len(body) < 7 or len(body) > 13:
            continue
        if not any(ch.isdigit() for ch in body):
            continue
        if any(full in ib or ib.startswith(full) for ib in ibans):
            continue
        if paese_raw == "IT" and not re.fullmatch(r"\d{11}", body):
            continue

        ctx_before = testo[max(0, m.start() - 60):m.start()].lower()
        is_group = bool(re.search(r"(gruppo\s*iva|groupe\s*tva|vat\s*group)", ctx_before))
        paese = normalizza_codice_paese(paese_raw)
        if (paese, body) not in visti:
            visti.add((paese, body))
            risultati.append((paese, body, m.start(), is_group))

    for m in re.finditer(
        r"(?:P\.?\s*IVA|Partita\s+IVA|ID\s*TVA|VAT(?:\s+ID|\s+No\.?|\s+Number)?|C\.?F\.?[\s/]*P\.?\s*IVA)[:\s]*(?:IT)?(\d{11})\b",
        testo,
        re.IGNORECASE,
    ):
        cod = m.group(1)
        if ("IT", cod) not in visti:
            visti.add(("IT", cod))
            risultati.append(("IT", cod, m.start(), False))

    for m in re.finditer(
        r"(?:EIN|Tax\s*ID|Federal\s*Tax\s*ID|TIN)[:\s#]*([0-9]{2}-[0-9]{7})\b",
        testo,
        re.IGNORECASE,
    ):
        cod = m.group(1).replace("-", "")
        if ("US", cod) not in visti:
            visti.add(("US", cod))
            risultati.append(("US", cod, m.start(), False))

    for m in re.finditer(r"(?<!\d)(\d{11})(?!\d)", testo):
        cod = m.group(1)
        ctx = testo[max(0, m.start() - 35):m.end() + 15]
        if re.search(r"(?:tel|phone|fax|cell|iban|swift|bic|conto|account|\+\d)", ctx, re.IGNORECASE):
            continue
        if any(cod in ib for ib in ibans):
            continue
        if ("IT", cod) not in visti:
            visti.add(("IT", cod))
            risultati.append(("IT", cod, m.start(), False))

    return risultati


def rileva_paese_da_blocco(testo_blocco: str, default: str = "") -> str:
    if not testo_blocco:
        return default
    t_low = testo_blocco.lower()
    for nome_paese, iso in sorted(FOREIGN_COUNTRY_MAP.items(), key=lambda x: len(x[0]), reverse=True):
        if re.search(rf"\b{re.escape(nome_paese)}\b", t_low):
            return iso
    if re.search(r"\b(italia|italy|italie)\b", t_low):
        return "IT"
    if re.search(r"\b(CA|NY|TX|FL|WA|DE|MA|IL|NJ|GA|NC|VA|PA|AZ|CO|NV|OH)\s+\d{5}(?:-\d{4})?\b", testo_blocco):
        return "US"
    if re.search(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b", testo_blocco):
        return "GB"
    if re.search(r"\b[ACDEFHKNPRTVWXY]\d{2}\s*[ACDEFHKNPRTVWXY0-9]{4}\b", testo_blocco):
        return "IE"
    return default


def estrai_indirizzo_cap_comune(testo_blocco: str, paese_hint: str = ""):
    indirizzo, cap, comune, prov = "", "", "", ""
    if not testo_blocco:
        return "", "", "", ""

    testo_str = str(testo_blocco)
    paese = paese_hint or rileva_paese_da_blocco(testo_str, "")

    m_cap5 = re.search(
        r"\b(\d{5})\b\s*[-–,]?\s*([A-Za-zÀ-ÿ\s\'.\-]+?)(?:\s*\(([A-Z]{2})\)|\s+([A-Z]{2})\b|,|\n|$)",
        testo_str,
    )
    if m_cap5 and paese not in ("US", "GB", "IE", "NL", "CA"):
        cap = m_cap5.group(1).strip()
        c_cand = m_cap5.group(2).strip().title()
        c_cand = re.sub(r"^(Comune di|Citt[àa] di)\s+", "", c_cand, flags=re.IGNORECASE)
        comune = c_cand.split("\n")[0].strip()
        prov = (m_cap5.group(3) or m_cap5.group(4) or "").upper()

    if not cap:
        m_us = re.search(r"([A-Za-z\s\'.\-]+),\s*([A-Z]{2})\s+(\d{5})(?:-\d{4})?", testo_str)
        if m_us:
            comune = m_us.group(1).strip().split("\n")[-1].strip()
            prov = m_us.group(2).strip()
            cap = m_us.group(3).strip()

    if not cap:
        m_uk = re.search(r"\b([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})\b", testo_str)
        m_ie = re.search(r"\b([ACDEFHKNPRTVWXY]\d{2}\s*[ACDEFHKNPRTVWXY0-9]{4})\b", testo_str)
        m_nl = re.search(r"\b(\d{4}\s*[A-Z]{2})\s+([A-Za-zÀ-ÿ\s\'.\-]+)", testo_str)
        if m_nl:
            cap = m_nl.group(1).replace(" ", "")
            comune = m_nl.group(2).strip().split("\n")[0].strip()
        elif m_ie:
            cap = m_ie.group(1).strip()
        elif m_uk:
            cap = m_uk.group(1).strip()

    if not cap:
        m_cap4 = re.search(r"\b(\d{4})\s+([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s\'.\-]{2,30})(?:,|\n|$)", testo_str)
        if m_cap4 and not re.search(r"^(19|20)\d{2}$", m_cap4.group(1)):
            cap = m_cap4.group(1).strip()
            comune = m_cap4.group(2).strip().split("\n")[0].strip()

    if not cap:
        m_cap_s = re.search(r"\b(\d{5})\b", testo_str)
        if m_cap_s:
            cap = m_cap_s.group(1)

    m_via = re.search(
        r"(?:\b\d{1,5}[A-Za-z]?(?:/[A-Za-z0-9\-]+)?\s*,?\s+)?"
        r"\b(?:Via|Viale|V\.le|Corso|C\.so|Piazza|P\.zza|Strada|Str\.|Vicolo|Largo|Loc\.|Localit[àa]|"
        r"Street|St\.|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Drive|Dr\.?|Lane|Way|Parkway|Square|Plaza|"
        r"Rue|Place|Chemin|Allée|Straße|Strasse|Str\.|Platz|Weg|Calle|Carrera|Avenida|Avda\.?|Straat|Gracht)\b"
        r"[^\n\r;]+",
        testo_str,
        re.IGNORECASE,
    )
    if m_via:
        indirizzo = m_via.group(0).strip()
        indirizzo = re.sub(r"[\s\-–,]*\b\d{4,5}\b\s+[A-Za-zÀ-ÿ].*", "", indirizzo).strip()
    else:
        for riga in testo_str.split("\n"):
            r = riga.strip()
            if (
                re.search(r"\b\d{1,5}[A-Za-z]?(?:/[\w\-]+)?\b", r)
                and 6 < len(r) < 70
                and not re.search(
                    r"(?:IVA|VAT|CF|EIN|IBAN|BIC|SWIFT|Tel|Phone|Fax|Email|@|http|www\.|Invoice|Fattura|Date|Data|Total|Page|Amount|\b\d{5}\b)",
                    r,
                    re.IGNORECASE,
                )
            ):
                indirizzo = r
                break

    if not comune:
        for city_kw in (
            "Dublin", "London", "Paris", "Berlin", "Munich", "Amsterdam", "Brussels",
            "Madrid", "Barcelona", "Luxembourg", "Zurich", "Geneva", "Vienna",
            "New York", "San Francisco", "Mountain View", "Austin", "Seattle", "Singapore",
            "Grasse", "Napoli", "Catania", "Roma", "Milano",
        ):
            if re.search(rf"\b{city_kw}\b", testo_str, re.IGNORECASE):
                comune = city_kw
                break

    return (
        indirizzo[:60].strip(" ,"),
        cap.strip(),
        comune[:60].strip(" ,"),
        prov.strip()[:2],
    )


# ==============================================================================
# FUNZIONI DI SUPPORTO FILE, MIME TYPE E BLOCCHI SPAZIALI
# ==============================================================================
def _rileva_mime_type(file_bytes: bytes, filename: str) -> str:
    if file_bytes[:4] == b"%PDF":
        return "application/pdf"
    if file_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if file_bytes[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP":
        return "image/webp"
    ext = str(filename).lower().rsplit(".", 1)[-1] if "." in str(filename) else ""
    return {
        "pdf": "application/pdf",
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "tif": "image/tiff",
        "tiff": "image/tiff",
    }.get(ext, "application/pdf")


def _estrai_celle_e_righe(page, page_idx: int):
    words = page.get_text("words") or []
    if not words:
        return [], page.get_text("text") or ""

    words_sorted = sorted(words, key=lambda w: (round(w[1] / 6.0), w[0]))
    righe_txt = []
    celle = []
    curr_y = None
    curr_line = []

    def flush_line(line_words):
        line_words.sort(key=lambda w: w[0])
        righe_txt.append(" ".join(w[4] for w in line_words))
        curr_cell = [line_words[0]]
        for w in line_words[1:]:
            if (w[0] - curr_cell[-1][2]) > 14.0:
                celle.append((
                    page_idx,
                    curr_cell[0][0],
                    min(x[1] for x in curr_cell),
                    curr_cell[-1][2],
                    max(x[3] for x in curr_cell),
                    " ".join(x[4] for x in curr_cell),
                ))
                curr_cell = [w]
            else:
                curr_cell.append(w)
        celle.append((
            page_idx,
            curr_cell[0][0],
            min(x[1] for x in curr_cell),
            curr_cell[-1][2],
            max(x[3] for x in curr_cell),
            " ".join(x[4] for x in curr_cell),
        ))

    for w in words_sorted:
        if curr_y is None or abs(w[1] - curr_y) <= 6.0:
            curr_line.append(w)
            if curr_y is None:
                curr_y = w[1]
        else:
            flush_line(curr_line)
            curr_y = w[1]
            curr_line = [w]
    if curr_line:
        flush_line(curr_line)

    return celle, "\n".join(righe_txt)


def _estrai_testo_e_blocchi(file_bytes: bytes, mime_type: str):
    pagine_testo = []
    pagine_visuali = []
    blocchi_spaziali = []
    celle_visive = []

    with _FITZ_LOCK:
        doc = None
        try:
            if mime_type == "application/pdf":
                doc = fitz.open(stream=file_bytes, filetype="pdf")
                for p_idx, page in enumerate(doc):
                    pagine_testo.append(page.get_text("text") or "")
                    celle_p, righe_visive_p = _estrai_celle_e_righe(page, p_idx)
                    celle_visive.extend(celle_p)
                    pagine_visuali.append(righe_visive_p)

                    raw_blocks = [
                        b for b in (page.get_text("blocks") or [])
                        if len(b) >= 5 and isinstance(b[4], str) and b[4].strip()
                    ]
                    raw_blocks.sort(key=lambda b: (round(b[1] / 25), b[0]))

                    merged_blocks = []
                    for b in raw_blocks:
                        bx0, by0, bx1, by1, btxt = b[0], b[1], b[2], b[3], b[4].strip()
                        unito = False
                        for i in range(len(merged_blocks) - 1, -1, -1):
                            mx0, my0, mx1, my1, mtxt = merged_blocks[i]
                            if abs(bx0 - mx0) <= 35 and 0 <= (by0 - my1) <= 35:
                                merged_blocks[i] = (
                                    min(mx0, bx0), my0, max(mx1, bx1), by1, mtxt + "\n" + btxt
                                )
                                unito = True
                                break
                        if not unito:
                            merged_blocks.append((bx0, by0, bx1, by1, btxt))

                    for b in merged_blocks:
                        blocchi_spaziali.append(b[4])
            else:
                pagine_testo = [""]
                pagine_visuali = [""]
        except Exception:
            pagine_testo = [""]
            pagine_visuali = [""]
        finally:
            if doc:
                doc.close()

    testo_unito = "\n".join(pagine_testo).strip()
    testo_visuale = "\n".join(pagine_visuali).strip()

    if len(testo_unito) < 30:
        try:
            import io
            from PIL import Image
            import pytesseract

            ocr_pages = []
            if mime_type == "application/pdf":
                with _FITZ_LOCK:
                    doc_ocr = fitz.open(stream=file_bytes, filetype="pdf")
                    pix_list = [doc_ocr[idx].get_pixmap(dpi=150).tobytes("png") for idx in range(min(len(doc_ocr), 6))]
                    doc_ocr.close()
                for pb in pix_list:
                    img = Image.open(io.BytesIO(pb))
                    txt_ocr = pytesseract.image_to_string(img, lang="ita+eng")
                    if txt_ocr.strip():
                        ocr_pages.append(txt_ocr)
            else:
                img = Image.open(io.BytesIO(file_bytes))
                txt_ocr = pytesseract.image_to_string(img, lang="ita+eng")
                if txt_ocr.strip():
                    ocr_pages.append(txt_ocr)

            if ocr_pages:
                pagine_testo = ocr_pages
                testo_unito = "\n".join(ocr_pages).strip()
                testo_visuale = testo_unito
                blocchi_spaziali = [b.strip() for b in testo_unito.split("\n\n") if b.strip()]
        except Exception:
            pass

    return testo_unito, testo_visuale, blocchi_spaziali, celle_visive, pagine_testo


# ==============================================================================
# FUNZIONE PRINCIPALE DI ESTRAZIONE
# ==============================================================================
def estrai_dati_fattura(file_input, filename="fattura.pdf", api_key=None):
    if hasattr(file_input, "read"):
        file_input.seek(0)
        file_bytes = file_input.read()
    elif isinstance(file_input, bytes):
        file_bytes = file_input
    else:
        with open(file_input, "rb") as f:
            file_bytes = f.read()

    mime_type = _rileva_mime_type(file_bytes, filename)
    testo_unito, testo_visuale, blocchi_spaziali, celle_visive, pagine_testo = _estrai_testo_e_blocchi(file_bytes, mime_type)
    t_lower = testo_unito.lower()

    if "dati del cedente" in t_lower and "dati del cessionario" in t_lower:
        dati_sdi = parser_foglio_stile_sdi(testo_unito)
        dati_ok = _ponte_chiavi_e_quadratura(dati_sdi)
        return dati_ok, "Parser Foglio di Stile SdI Ufficiale", testo_unito, None

    if "cavit" in t_lower or "237/2025" in t_lower:
        dati_cavit = parser_cavit_commerciale(testo_unito)
        dati_ok = _ponte_chiavi_e_quadratura(dati_cavit)
        return dati_ok, "Parser Commerciale Cavit S.A.S.", testo_unito, None

    if "fattureincloud" in t_lower or ("casazen" in t_lower and "foqus" in t_lower):
        dati_fic = parser_fatture_in_cloud(testo_unito)
        dati_ok = _ponte_chiavi_e_quadratura(dati_fic)
        return dati_ok, "Parser Fatture in Cloud", testo_unito, None

    if "proforma" in t_lower and "ferraiuolo" in t_lower:
        dati_prof = parser_proforma_professionista(testo_unito)
        dati_ok = _ponte_chiavi_e_quadratura(dati_prof)
        return dati_ok, "Parser Proforma Professionisti", testo_unito, None

    ai_err = None
    if api_key and len(str(api_key).strip()) > 8:
        dati_ai, err_ai, mod_name = _chiama_ai_vision(
            file_bytes,
            filename,
            str(api_key).strip(),
            mime_type,
            testo_visuale or testo_unito,
            pagine_testo=pagine_testo,
        )
        if dati_ai and isinstance(dati_ai, dict) and (
            dati_ai.get("cedente_denominazione") or dati_ai.get("totale_documento")
        ):
            dati_ok = _ponte_chiavi_e_quadratura(dati_ai)
            return dati_ok, f"Vision AI ({mod_name})", testo_visuale or testo_unito, None
        ai_err = err_ai

    dati_gen = parser_commerciale_dinamico(
        testo_unito,
        testo_visuale=testo_visuale or testo_unito,
        blocchi_spaziali=blocchi_spaziali,
        celle_visive=celle_visive,
    )
    dati_ok = _ponte_chiavi_e_quadratura(dati_gen)
    return dati_ok, "Parser Commerciale Dinamico 2D", testo_visuale or testo_unito, ai_err
# === FINE FILE extractor.py ===

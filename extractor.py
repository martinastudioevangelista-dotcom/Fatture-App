"""
extractor.py - Motore di Estrazione AI Multimodale con Auto-Discovery Modelli
Supporto: gemini-3.5-flash-lite, Ordini Amazon, Fatture Italiane ed Estere.
"""

from datetime import datetime
import io
import json
import os
import re
import threading
import time
import fitz  # PyMuPDF
import google.generativeai as genai
from PIL import Image

_FITZ_LOCK = threading.Lock()
_PACER_LOCK = threading.Lock()
_MODELLI_CACHE_LOCK = threading.Lock()
_MODELLI_DISPONIBILI = []
_LAST_CALL_TS = 0.0

MESI_ITA = {
    "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "giugno": 6,
    "luglio": 7, "agosto": 8, "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12,
    "gen": 1, "feb": 2, "mar": 3, "apr": 4, "mag": 5, "giu": 6,
    "lug": 7, "ago": 8, "set": 9, "ott": 10, "nov": 11, "dic": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12
}

FOREIGN_COUNTRY_MAP = {
    "united states": "US", "usa": "US", "stati uniti": "US",
    "united kingdom": "GB", "uk": "GB", "gran bretagna": "GB",
    "germany": "DE", "deutschland": "DE", "germania": "DE",
    "france": "FR", "francia": "FR",
    "spain": "ES", "spagna": "ES",
    "netherlands": "NL", "olanda": "NL", "paesi bassi": "NL",
    "belgium": "BE", "belgio": "BE",
    "austria": "AT", "luxembourg": "LU", "lussemburgo": "LU",
    "ireland": "IE", "irlanda": "IE", "switzerland": "CH", "svizzera": "CH",
    "china": "CN", "cina": "CN"
}

def normalizza_codice_paese(paese, default="IT"):
    if not paese:
        return default
    p = str(paese).strip().lower()
    if p in FOREIGN_COUNTRY_MAP:
        return FOREIGN_COUNTRY_MAP[p]
    clean = re.sub(r"[^A-Z]", "", str(paese).upper())
    return clean[:2] if len(clean) >= 2 else default

def pulisci_cifra(s):
    try:
        if isinstance(s, (int, float)):
            return round(float(s), 2)
        t = str(s).strip().replace("€", "").replace("$", "").replace("£", "").replace(" ", "").replace("\xa0", "")
        if "," in t and "." in t:
            if t.rfind(",") > t.rfind("."):
                t = t.replace(".", "").replace(",", ".")
            else:
                t = t.replace(",", "")
        elif "," in t:
            t = t.replace(",", ".")
        val = re.sub(r"[^\d.-]", "", t)
        return round(float(val), 2) if val else 0.0
    except Exception:
        return 0.0

def _estrai_testo_pdf(file_bytes):
    testo = []
    with _FITZ_LOCK:
        doc = fitz.open(stream=file_bytes, filetype="pdf")
        for page in doc:
            testo.append(page.get_text("text"))
        doc.close()
    return "\n".join(testo)

def _renderizza_prima_pagina_pil(file_bytes):
    with _FITZ_LOCK:
        doc = fitz.open(stream=file_bytes, filetype="pdf")
        if len(doc) == 0:
            doc.close()
            return None
        page = doc[0]
        pix = page.get_pixmap(dpi=150)
        img_bytes = pix.tobytes("jpeg")
        doc.close()
        return Image.open(io.BytesIO(img_bytes))

def _pacing_chiamata_ai():
    global _LAST_CALL_TS
    with _PACER_LOCK:
        now = time.time()
        diff = now - _LAST_CALL_TS
        if diff < 1.0:
            time.sleep(1.0 - diff)
        _LAST_CALL_TS = time.time()

PROMPT_SISTEMA = """
Sei un revisore contabile per uno Studio Commerciale. 
Analizza questo documento (Fattura, Ordine d'acquisto, Ricevuta Amazon, documento UE o Extra-UE) ed estrai i dati contabili e fiscali.

REGOLE CRITICHE:
1. DISTINZIONE SOGGETTI:
   - FORNITORE (Cedente / Prestatore / Venditore / Sold by / Seller): chi vende o emette l'ordine.
     * Se è Amazon: Fornitore = "Amazon EU S.à r.l., succursale italiana" (P.IVA 08973230967) oppure il venditore terzo specificato dopo "Venduto da:".
   - CLIENTE (Cessionario / Committente / Intestatario / Spedito a / Sold To / Bill To): chi riceve la merce o acquista.
2. INDIRIZZI: Dividi accuratamente Indirizzo (Via e Civico), CAP (codice postale), Comune (Città), Provincia (sigla 2 lettere) e Codice ISO Nazione (IT, US, GB, DE, FR, LU...).
3. DATI FISCALI: Estrai Partita IVA o VAT ID o Tax ID, e Codice Fiscale se presente.
4. DOCUMENTO: Numero documento/ordine (es. 408-1234567-1234567 o INV-2024-01) e data in formato YYYY-MM-DD.
5. TOTALI: Imponibile netto, Imposta IVA, Totale complessivo. Se l'IVA è inclusa al 22%, scorporala correttamente.

Rispondi SOLO con questo oggetto JSON, senza markdown e senza spiegazioni:
{
  "cedente_denominazione": "Nome fornitore",
  "cedente_paese": "IT",
  "cedente_piva": "P.IVA o VAT",
  "cedente_cf": "",
  "cedente_indirizzo": "Via e civico fornitore",
  "cedente_cap": "00100",
  "cedente_comune": "Città fornitore",
  "cedente_provincia": "MI",
  "cessionario_denominazione": "Nome cliente",
  "cessionario_paese": "IT",
  "cessionario_piva": "",
  "cessionario_cf": "",
  "cessionario_indirizzo": "Via e civico cliente",
  "cessionario_cap": "00100",
  "cessionario_comune": "Città cliente",
  "cessionario_provincia": "RM",
  "tipo_documento": "TD01",
  "numero_documento": "Numero fattura o ordine",
  "data_documento": "YYYY-MM-DD",
  "imponibile": 0.00,
  "aliquota_prevalente": 22.0,
  "imposta": 0.00,
  "totale_documento": 0.00,
  "ritenuta": 0.00,
  "acconto": 0.00,
  "natura": "",
  "iban": "",
  "data_scadenza": "YYYY-MM-DD",
  "modalita_pagamento": "MP08"
}
"""

def _ottieni_modelli_gemini_attivi(api_key):
    global _MODELLI_DISPONIBILI
    with _MODELLI_CACHE_LOCK:
        if _MODELLI_DISPONIBILI:
            return _MODELLI_DISPONIBILI

        trovati = []
        try:
            genai.configure(api_key=api_key)
            for m in genai.list_models():
                metodi = getattr(m, "supported_generation_methods", [])
                if "generateContent" in metodi:
                    nome_c = m.name.replace("models/", "")
                    if "embedding" not in nome_c.lower() and "aqa" not in nome_c.lower():
                        trovati.append(nome_c)
        except Exception:
            pass

        if trovati:
            def priorita_modello(nome):
                nl = nome.lower()
                if "3.5-flash-lite" in nl: return 0
                if "3.5-flash" in nl: return 1
                if "3.5" in nl: return 2
                if "flash-lite" in nl: return 3
                if "flash" in nl: return 4
                return 10
            trovati.sort(key=priorita_modello)
            _MODELLI_DISPONIBILI = trovati
            return _MODELLI_DISPONIBILI

        return ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-1.5-flash-latest"]

def _chiama_gemini(file_bytes, filename, api_key, testo_pdf=""):
    _pacing_chiamata_ai()
    try:
        genai.configure(api_key=api_key)
    except Exception as e:
        return None, None, f"Configurazione API fallita: {e}"

    pil_img = None
    if filename.lower().endswith(".pdf"):
        try:
            pil_img = _renderizza_prima_pagina_pil(file_bytes)
        except Exception:
            pass
    elif filename.lower().endswith((".jpg", ".jpeg", ".png")):
        try:
            pil_img = Image.open(io.BytesIO(file_bytes))
        except Exception:
            pass

    parti_input = [PROMPT_SISTEMA]
    if testo_pdf:
        parti_input.append(f"\n--- TESTO DOCUMENTO ---\n{testo_pdf[:15000]}")
    if pil_img:
        parti_input.append(pil_img)

    modelli_da_provare = _ottieni_modelli_gemini_attivi(api_key)
    ultimo_errore = ""

    for m_name in modelli_da_provare:
        try:
            model = genai.GenerativeModel(m_name)
            risposta = model.generate_content(parti_input)
            if not risposta or not risposta.text:
                continue

            testo_risp = risposta.text.strip()
            if "```" in testo_risp:
                m_j = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", testo_risp)
                if m_j:
                    testo_risp = m_j.group(1).strip()
            
            m_braces = re.search(r"(\{[\s\S]*\})", testo_risp)
            if m_braces:
                testo_risp = m_braces.group(1)

            dati = json.loads(testo_risp)
            return dati, f"Google Gemini ({m_name})", None
        except Exception as e:
            ultimo_errore = str(e)
            continue

    return None, None, f"Google Gemini non ha risposto: {ultimo_errore}"

# =========================================================================
# PARSER LOCALE AUTOMATICO (Interviene sempre per Amazon ed Estero)
# =========================================================================
def parser_locale_amazon_ed_estero(testo, filename=""):
    dati = {
        "tipo_documento": "TD01",
        "numero_documento": "1",
        "data_documento": datetime.today().strftime("%Y-%m-%d"),
        "cedente_denominazione": "Amazon EU S.à r.l.",
        "cedente_paese": "IT",
        "cedente_piva": "08973230967",
        "cedente_cf": "",
        "cedente_indirizzo": "Via Monte Grappa 3/5",
        "cedente_cap": "20124",
        "cedente_comune": "Milano",
        "cedente_provincia": "MI",
        "cessionario_denominazione": "CLIENTE",
        "cessionario_paese": "IT",
        "cessionario_piva": "",
        "cessionario_cf": "",
        "cessionario_indirizzo": "",
        "cessionario_cap": "00100",
        "cessionario_comune": "Roma",
        "cessionario_provincia": "RM",
        "imponibile": 0.0,
        "aliquota_prevalente": 22.0,
        "imposta": 0.0,
        "totale_documento": 0.0,
        "ritenuta": 0.0,
        "acconto": 0.0,
        "natura": "",
        "iban": "",
        "data_scadenza": datetime.today().strftime("%Y-%m-%d"),
        "modalita_pagamento": "MP08"
    }

    # Numero Ordine Amazon (es. 408-1234567-1234567)
    m_ord = re.search(r"\b(\d{3}-\d{7}-\d{7})\b", testo)
    if m_ord:
        dati["numero_documento"] = m_ord.group(1)
    else:
        m_doc = re.search(r"(?:numero\s*(?:ordine|fattura|documento)|order\s*#|invoice\s*#)[:\s]*([A-Z0-9\-_/]+)", testo, re.IGNORECASE)
        if m_doc:
            dati["numero_documento"] = m_doc.group(1).strip()

    # Data Documento
    m_data = re.search(r"(?:data\s*(?:dell['\s]ordine|ordine|fattura)|order\s*date)[:\s]*([0-9]{1,2}[\s\/\-.][A-Za-z0-9]+[\s\/\-.][0-9]{2,4})", testo, re.IGNORECASE)
    if m_data:
        d_str = m_data.group(1).strip().lower()
        trovato_mese = False
        for nome_m, num_m in MESI_ITA.items():
            if nome_m in d_str:
                m_giorno = re.search(r"\b([0-9]{1,2})\b", d_str)
                m_anno = re.search(r"\b(20[2-3][0-9])\b", d_str)
                if m_giorno and m_anno:
                    dati["data_documento"] = f"{m_anno.group(1)}-{num_m:02d}-{int(m_giorno.group(1)):02d}"
                    trovato_mese = True
                    break
        if not trovato_mese:
            m_std = re.search(r"(\d{1,2})[/-](\d{1,2})[/-](20\d{2})", d_str)
            if m_std:
                dati["data_documento"] = f"{m_std.group(3)}-{int(m_std.group(2)):02d}-{int(m_std.group(1)):02d}"

    # Fornitore (Amazon o Marketplace Venduto da:)
    m_vend = re.search(r"(?:venduto\s*da|sold\s*by)[:\s]*([^\n\r,]+)", testo, re.IGNORECASE)
    if m_vend:
        v_nome = m_vend.group(1).strip()
        if "amazon" not in v_nome.lower():
            dati["cedente_denominazione"] = v_nome
            dati["cedente_piva"] = ""
            dati["cedente_indirizzo"] = ""

    # Ricerca P.IVA Fornitore
    m_piva = re.search(r"(?:partita\s*iva|p\.?\s*iva|vat\s*(?:id|number)?|cif|nif)[:\s]*([A-Z0-9]{8,15})", testo, re.IGNORECASE)
    if m_piva:
        p_trovata = m_piva.group(1).strip().upper()
        if dati["cedente_piva"] == "08973230967" and "amazon" not in dati["cedente_denominazione"].lower():
            dati["cedente_piva"] = p_trovata

    # Cliente (Indirizzo Spedizione / Intestatario)
    m_cli = re.search(r"(?:indirizzo\s*di\s*(?:spedizione|consegna|fatturazione)|invia\s*a|spedito\s*a|shipping\s*address)[:\s]*\n*([^\n\r]+)\n+([^\n\r]+)", testo, re.IGNORECASE)
    if m_cli:
        dati["cessionario_denominazione"] = m_cli.group(1).strip()
        dati["cessionario_indirizzo"] = m_cli.group(2).strip()

    m_cap_com = re.search(r"\b(\d{5})\b\s+([A-Za-z\s]+?)(?:\s*\(([A-Z]{2})\))?(?:\n|$)", testo)
    if m_cap_com:
        dati["cessionario_cap"] = m_cap_com.group(1)
        dati["cessionario_comune"] = m_cap_com.group(2).strip()
        if m_cap_com.group(3):
            dati["cessionario_provincia"] = m_cap_com.group(3)

    # Totali
    m_tot = re.search(r"(?:totale\s*(?:complessivo|ordine|fattura|eur)?|order\s*total|grand\s*total)[:\s]*[€$£]?\s*([0-9.,]+)", testo, re.IGNORECASE)
    if m_tot:
        tot_val = pulisci_cifra(m_tot.group(1))
        dati["totale_documento"] = tot_val
        m_iva = re.search(r"(?:di\s*cui\s*iva|imposta|vat|tax)[:\s]*[€$£]?\s*([0-9.,]+)", testo, re.IGNORECASE)
        m_sub = re.search(r"(?:totale\s*prima\s*delle\s*imposte|subtotale|imponibile|subtotal)[:\s]*[€$£]?\s*([0-9.,]+)", testo, re.IGNORECASE)
        if m_iva and m_sub:
            dati["imponibile"] = pulisci_cifra(m_sub.group(1))
            dati["imposta"] = pulisci_cifra(m_iva.group(1))
        else:
            dati["imponibile"] = round(tot_val / 1.22, 2)
            dati["imposta"] = round(tot_val - dati["imponibile"], 2)

    return dati

def estrai_dati_fattura(file_input, filename="fattura.pdf", api_key=None):
    if hasattr(file_input, "read"):
        file_input.seek(0)
        file_bytes = file_input.read()
    else:
        file_bytes = file_input

    testo_pdf = ""
    if filename.lower().endswith(".pdf"):
        try:
            testo_pdf = _estrai_testo_pdf(file_bytes)
        except Exception:
            pass

    # 1. Tentativo con Gemini Auto-Discovery
    if api_key and len(str(api_key).strip()) > 10:
        dati_ai, motore, err_ai = _chiama_gemini(file_bytes, filename, str(api_key).strip(), testo_pdf)
        if dati_ai:
            return _normalizza_dati(dati_ai), motore, testo_pdf, None
    else:
        err_ai = "Chiave Google non configurata"

    # 2. Fallback Deterministico Locale
    dati_locali = parser_locale_amazon_ed_estero(testo_pdf, filename)
    motore_locale = "Parser Locale Amazon/Documenti"
    
    return _normalizza_dati(dati_locali), motore_locale, testo_pdf, (f"⚠️ AI non attiva ({err_ai}). Dati letti con Parser Locale." if err_ai else None)

def _normalizza_dati(dati):
    ced_p = normalizza_codice_paese(dati.get("cedente_paese"), "IT")
    cess_p = normalizza_codice_paese(dati.get("cessionario_paese"), "IT")
    dati["cedente_paese"] = ced_p
    dati["cessionario_paese"] = cess_p

    imp = pulisci_cifra(dati.get("imponibile", 0.0))
    iva = pulisci_cifra(dati.get("imposta", 0.0))
    tot = pulisci_cifra(dati.get("totale_documento", 0.0))
    aliq = pulisci_cifra(dati.get("aliquota_prevalente", 22.0 if ced_p == "IT" else 0.0))

    if tot > 0.0 and imp == 0.0 and iva == 0.0:
        if ced_p != "IT" or aliq == 0.0:
            imp = tot
            iva = 0.0
        else:
            imp = round(tot / (1 + (aliq / 100.0)), 2)
            iva = round(tot - imp, 2)
    elif tot == 0.0 and imp > 0.0:
        tot = round(imp + iva, 2)

    natura = str(dati.get("natura") or "").strip().upper()
    if aliq == 0.0 or ced_p != "IT":
        if not natura:
            natura = "N3.2" if ced_p in {"AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "EL", "GR", "ES", "FI", "FR", "HR", "HU", "IE", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK"} else "N2.2"

    dati["imponibile"] = imp
    dati["imposta"] = iva
    dati["totale_documento"] = tot
    dati["ritenuta"] = pulisci_cifra(dati.get("ritenuta", 0.0))
    dati["acconto"] = pulisci_cifra(dati.get("acconto", 0.0))
    dati["aliquota_prevalente"] = aliq
    dati["natura"] = natura
    dati["tipo_documento"] = str(dati.get("tipo_documento") or "TD01").upper()
    dati["modalita_pagamento"] = str(dati.get("modalita_pagamento") or "MP08" if "amazon" in str(dati.get("cedente_denominazione", "")).lower() else "MP05").upper()

    return dati

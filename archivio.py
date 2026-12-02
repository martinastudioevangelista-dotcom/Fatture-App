# === INIZIO FILE archivio.py ===
"""
archivio.py - VERSIONE DEFINITIVA
Gestisce archiviazione per Cliente/Anno/Mese e autenticazione Google OAuth.
"""
from datetime import datetime
import difflib
import io
import json
import os
import re
import unicodedata
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
import streamlit as st

MESI_ITALIANI = {
    1: "01 - Gennaio", 2: "02 - Febbraio", 3: "03 - Marzo", 4: "04 - Aprile",
    5: "05 - Maggio", 6: "06 - Giugno", 7: "07 - Luglio", 8: "08 - Agosto",
    9: "09 - Settembre", 10: "10 - Ottobre", 11: "11 - Novembre", 12: "12 - Dicembre",
}

def _pulisci_nome_cartella(nome: str, fallback: str = "CLIENTE_GENERICO") -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", str(nome or "")).strip()
    return re.sub(r"\s+", " ", s)[:80] or fallback

def _nomi_compatibili(nome_a: str, nome_b: str) -> bool:
    ka = re.sub(r"[^A-Z0-9]", "", str(nome_a).upper())
    kb = re.sub(r"[^A-Z0-9]", "", str(nome_b).upper())
    return difflib.SequenceMatcher(None, ka, kb).ratio() >= 0.85

def _estrai_anno_mese(data_doc: str):
    try: dt = datetime.strptime(str(data_doc).strip()[:10], "%Y-%m-%d")
    except: dt = datetime.today()
    return str(dt.year), MESI_ITALIANI[dt.month]

def _ottieni_servizio_drive():
    scopes = ["https://www.googleapis.com/auth/drive"]
    oa = st.secrets.get("GOOGLE_OAUTH")
    if not oa: return None, "Manca sezione [GOOGLE_OAUTH] nei Secrets"
    creds = Credentials.from_authorized_user_info(dict(oa), scopes)
    if creds.expired: creds.refresh(Request())
    return build("drive", "v3", credentials=creds, cache_discovery=False), None

def _drive_lista_sottocartelle(service, parent_id: str) -> list:
    ris = []
    q = f"'{parent_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
    resp = service.files().list(q=q, fields="files(id, name, description)").execute()
    return resp.get("files", [])

def _drive_crea_cartella(service, nome, parent_id=None, desc=""):
    meta = {"name": nome, "mimeType": "application/vnd.google-apps.folder"}
    if parent_id: meta["parents"] = [parent_id]
    if desc: meta["description"] = desc
    return service.files().create(body=meta, fields="id, name, description").execute()

def salva_su_google_drive(drive_id, cliente_nome, cliente_piva, data_doc, xml_name, xml_cont, pdf_name=None, pdf_bytes=None):
    service, err = _ottieni_servizio_drive()
    if err: return False, err, False
    
    root_id = drive_id
    sotto = _drive_lista_sottocartelle(service, root_id)
    folder_cliente = next((f for f in sotto if _nomi_compatibili(cliente_nome, f["name"])), None)
    
    nuovo = False
    if not folder_cliente:
        folder_cliente = _drive_crea_cartella(service, _pulisci_nome_cartella(cliente_nome), root_id)
        nuovo = True
        
    anno, mese = _estrai_anno_mese(data_doc)
    f_anno = _drive_crea_cartella(service, anno, folder_cliente["id"]) if not any(f["name"] == anno for f in _drive_lista_sottocartelle(service, folder_cliente["id"])) else next(f for f in _drive_lista_sottocartelle(service, folder_cliente["id"]) if f["name"] == anno)
    f_mese = _drive_crea_cartella(service, mese, f_anno["id"]) if not any(f["name"] == mese for f in _drive_lista_sottocartelle(service, f_anno["id"])) else next(f for f in _drive_lista_sottocartelle(service, f_anno["id"]) if f["name"] == mese)
    
    from googleapiclient.http import MediaIoBaseUpload
    media = MediaIoBaseUpload(io.BytesIO(xml_cont.encode()), mimetype="application/xml")
    service.files().create(body={"name": xml_name, "parents": [f_mese["id"]]}, media_body=media).execute()
    return True, f"{cliente_nome}/{anno}/{mese}", nuovo

def salva_in_cartella_locale(root, cli_nome, cli_piva, data_doc, xml_name, xml_cont, precrea=True, pdf_name=None, pdf_bytes=None):
    cartella = os.path.join(root, _pulisci_nome_cartella(cli_nome))
    anno, mese = _estrai_anno_mese(data_doc)
    path = os.path.join(cartella, anno, mese)
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, xml_name), "w", encoding="utf-8") as f: f.write(xml_cont)
    return True, path, False
    def trova_ultimo_progressivo_fornitore(root_path: str, piva_fornitore: str) -> int:
    """Scansiona ricorsivamente tutte le cartelle per trovare il massimo progressivo usato per questa P.IVA."""
    root = os.path.expanduser(str(root_path or "./Archivio_Fatture_XML").strip())
    if not os.path.exists(root): return 0
    
    piva_clean = re.sub(r"[^A-Za-z0-9]", "", str(piva_fornitore or "")).upper()
    max_prog = 0
    
    # Pattern: IT<PIVA>_xxxxx.xml
    pattern = re.compile(rf"IT{re.escape(piva_clean)}_(\d{{5}})\.xml", re.IGNORECASE)
    
    for dirpath, _, filenames in os.walk(root):
        for f in filenames:
            m = pattern.match(f)
            if m:
                prog = int(m.group(1))
                if prog > max_prog:
                    max_prog = prog
    return max_prog
# === FINE FILE archivio.py ===

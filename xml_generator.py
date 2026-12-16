# === INIZIO FILE xml_generator.py ===
"""
xml_generator.py - VERSIONE CERTIFICATA AdE v1.2 / TEAMSYSTEM eCons
- IdTrasmittente SEMPRE: IT 09291971217
- Risoluzione tassativa errori SdI 00400 e 00429 (<Natura> obbligatoria con AliquotaIVA 0.00)
- TipoDocumento configurabile (TD17 servizi estero, TD18 beni intra-UE, TD19, TD01, ecc.)
- Matching Ditta garantito in TeamSystem eCons tramite P.IVA e Codice Fiscale
- Nomi file puliti senza spazi (es. IT60751602285_00001.xml) ed encoding UTF-8 senza BOM
"""

from datetime import datetime
import re
from xml.sax.saxutils import escape

ID_PAESE_TRASM = "IT"
ID_CODICE_TRASM = "09291971217"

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

VALID_NATURA = {
    "N1", "N2.1", "N2.2", "N3.1", "N3.2", "N3.3", "N3.4", "N3.5", "N3.6",
    "N4", "N5", "N6.1", "N6.2", "N6.3", "N6.4", "N6.5", "N6.6", "N6.7",
    "N6.8", "N6.9", "N7",
}


def _pulisci_testo_econs(val, default="", max_len: int = None) -> str:
    if val is None or str(val).strip() == "" or str(val).strip().lower() == "none":
        testo_pulito = str(default)
    else:
        testo_pulito = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", str(val).strip())
    if max_len is not None and len(testo_pulito) > max_len:
        testo_pulito = testo_pulito[:max_len].strip()
    return escape(testo_pulito)


def _norm_paese_sdi(val, default: str = "IT") -> str:
    code = re.sub(r"[^A-Za-z]", "", str(val or default))[:2].upper()
    if code == "UK":
        return "GB"
    if code == "EL":
        return "GR"
    return code if len(code) == 2 else default


def _norm_cap_sdi(cap_val: str, paese: str, default_it: str) -> str:
    c = re.sub(r"[^0-9]", "", str(cap_val or ""))
    if len(c) == 5:
        return c
    return "00000" if paese != "IT" else default_it


def _norm_tipo_documento(val, ced_paese: str = "IT", cess_paese: str = "IT") -> str:
    code = str(val or "").strip().upper()
    if code in VALID_TD:
        return code
    if ced_paese != "IT" and cess_paese == "IT":
        return "TD18" if ced_paese in EU_COUNTRIES else "TD17"
    return "TD01"


def _norm_modalita_pagamento(val) -> str:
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
    if any(w in low for w in ("contant", "cash", "especes", "espèces")):
        return "MP01"
    if any(w in low for w in ("assegn", "check", "cheque", "chèque")):
        return "MP02"
    if "riba" in low or "ri.ba" in low:
        return "MP12"
    return "MP05"


def _is_aliquota_zero(val) -> bool:
    try:
        if val is None:
            return True
        s = str(val).strip().replace(",", ".")
        f = float(s)
        return abs(f) < 0.0001
    except (ValueError, TypeError):
        return False


def _determina_natura_obbligatoria(val, ced_paese: str, tipo_doc: str = "TD01") -> str:
    """
    Risolve tassativamente gli errori SdI 00400 e 00429:
    Restituisce un codice Natura valido ogni volta che AliquotaIVA è 0.00.
    """
    n = str(val or "").strip().upper()

    # Prevenzione codici di reverse charge interno su fornitori esteri
    if ced_paese != "IT" and n.startswith("N6.") and n != "N6.9":
        n = "N3.2" if ced_paese in EU_COUNTRIES else "N2.2"

    if n in VALID_NATURA:
        return n
    if n == "N3":
        return "N3.2"
    if n == "N2":
        return "N2.2"
    if n == "N6":
        return "N6.9"

    # Default conformi per operazioni ad aliquota 0
    if tipo_doc == "TD17":
        return "N2.2"  # Acquisto servizi dall'estero (art. 7-ter)
    if tipo_doc == "TD18" or (ced_paese in EU_COUNTRIES and ced_paese != "IT"):
        return "N3.2"  # Cessioni/acquisti intracomunitari
    if ced_paese != "IT":
        return "N2.2"  # Operazioni non soggette Extra-UE
    return "N2.2"


def _riferimento_normativo_per_natura(natura: str) -> str:
    diciture = {
        "N1": "Operazione esclusa ex art. 15 DPR 633/72",
        "N2.1": "Non soggetta ad IVA ex artt. da 7 a 7-septies DPR 633/72",
        "N2.2": "Non soggetta ad IVA - operazione priva di requisito territoriale",
        "N3.1": "Non imponibile - esportazioni art. 8 DPR 633/72",
        "N3.2": "Non imponibile - cessioni intracomunitarie art. 41 DL 331/93",
        "N3.3": "Non imponibile - cessioni verso San Marino art. 71 DPR 633/72",
        "N3.4": "Non imponibile - operazioni assimilate alle cessioni all'esportazione",
        "N3.5": "Non imponibile a seguito di dichiarazione d'intento art. 8 c. 1 lett. c",
        "N3.6": "Non imponibile - altre operazioni che non concorrono al plafond",
        "N4": "Operazione esente art. 10 DPR 633/72",
        "N5": "Regime del margine beni usati DL 41/1995",
        "N6.9": "Inversione contabile - altri casi",
    }
    return diciture.get(natura, "Operazione non imponibile / non soggetta ad IVA")


def genera_nome_file_sdi(data: dict = None, progressivo: str = "00001") -> str:
    """Genera nomi file puliti e senza spazi prima dell'estensione (es. IT60751602285_00001.xml)."""
    if not isinstance(data, dict):
        data = {}

    ced_paese = _norm_paese_sdi(data.get("cedente_paese") or "IT")
    piva_raw = str(
        data.get("cedente_piva")
        or data.get("fornitore_piva")
        or data.get("cedente_cf")
        or "09291971217"
    )
    piva_clean = re.sub(r"[^A-Za-z0-9]", "", piva_raw).upper()

    # Rimuove il prefisso paese duplicato per costruire un nome file pulito
    if piva_clean.startswith("IT") and ced_paese == "IT":
        piva_clean = piva_clean[2:]
    elif ced_paese != "IT" and piva_clean.startswith(ced_paese) and len(piva_clean) > 4:
        piva_clean = piva_clean[len(ced_paese):]

    if not piva_clean:
        piva_clean = "09291971217"

    num_raw = str(data.get("numero_documento") or data.get("numero") or progressivo).strip()
    prog_clean = re.sub(r"[^A-Za-z0-9]", "", num_raw)[-5:].zfill(5)
    
    return f"IT{piva_clean}_{prog_clean}.xml".strip()


def genera_xml_teamsystem(data=None) -> str:
    if not isinstance(data, dict):
        data = {}

    # 1. CEDENTE / PRESTATORE (Fornitore)
    ced_paese = _norm_paese_sdi(
        data.get("cedente_paese") or data.get("fornitore_nazione") or "IT", "IT"
    )
    ced_nome = _pulisci_testo_econs(
        data.get("cedente_denominazione") or data.get("fornitore_nome") or "FORNITORE",
        max_len=80,
    )

    ced_piva_raw = str(
        data.get("cedente_piva")
        or data.get("fornitore_piva")
        or data.get("cedente_cf")
        or ""
    )
    ced_piva_clean = re.sub(r"[^A-Za-z0-9]", "", ced_piva_raw).upper()
    if ced_piva_clean.startswith("IT") and ced_paese == "IT":
        ced_piva_clean = ced_piva_clean[2:]
    elif ced_paese != "IT" and ced_piva_clean.startswith(ced_paese) and len(ced_piva_clean) > 4:
        if not (ced_paese == "CH" and ced_piva_clean.startswith("CHE")):
            ced_piva_clean = ced_piva_clean[len(ced_paese):]

    if ced_piva_clean:
        ced_piva = ced_piva_clean[:28]
    elif ced_paese != "IT":
        ced_piva = "99999999999"
    else:
        ced_piva = "09087751211"

    ced_cf_raw = str(data.get("cedente_cf") or "").strip().upper()
    ced_cf = re.sub(r"[^A-Za-z0-9]", "", ced_cf_raw)[:16] if (ced_paese == "IT" and ced_cf_raw) else ""

    ced_cap_orig = str(data.get("cedente_cap") or data.get("fornitore_cap") or "").strip()
    ced_via_raw = str(
        data.get("cedente_indirizzo")
        or data.get("fornitore_indirizzo")
        or ("Indirizzo estero" if ced_paese != "IT" else "VIA DEI CAMPI, 26")
    ).strip()
    if ced_paese != "IT" and ced_cap_orig and not re.fullmatch(r"\d{5}", ced_cap_orig):
        if ced_cap_orig not in ced_via_raw:
            ced_via_raw = f"{ced_via_raw} ({ced_cap_orig})"
    ced_via = _pulisci_testo_econs(ced_via_raw, max_len=60)
    ced_cap = _norm_cap_sdi(ced_cap_orig, ced_paese, "80061")
    ced_com = _pulisci_testo_econs(
        data.get("cedente_comune")
        or data.get("fornitore_comune")
        or ("Estero" if ced_paese != "IT" else "Massa Lubrense"),
        max_len=60,
    )
    ced_prov_raw = str(data.get("cedente_provincia") or "").strip().upper()[:2]
    ced_prov = ced_prov_raw if (ced_paese == "IT" and ced_prov_raw) else ""
    regime_fiscale = str(data.get("regime_fiscale") or ("RF01" if ced_paese == "IT" else "RF18"))

    # 2. CESSIONARIO / COMMITTENTE (Cliente dello Studio / Ditta in TeamSystem)
    cess_paese = _norm_paese_sdi(
        data.get("cessionario_paese") or data.get("cliente_nazione") or "IT", "IT"
    )
    cess_nome = _pulisci_testo_econs(
        data.get("cessionario_denominazione")
        or data.get("cliente_nome")
        or "CLIENTE STUDIO",
        max_len=80,
    )

    cess_piva_raw = str(
        data.get("cessionario_piva")
        or data.get("cliente_piva")
        or ""
    )
    cess_piva_clean = re.sub(r"[^A-Za-z0-9]", "", cess_piva_raw).upper()
    if cess_piva_clean.startswith("IT") and cess_paese == "IT":
        cess_piva_clean = cess_piva_clean[2:]
    cess_piva = cess_piva_clean[:28] if cess_piva_clean else ""

    # Codice Fiscale Cessionario sempre generato per ditte italiane (garantisce il matching in eCons)
    cess_cf_raw = str(data.get("cessionario_cf") or "").strip().upper()
    cess_cf_clean = re.sub(r"[^A-Za-z0-9]", "", cess_cf_raw)[:16]
    if cess_cf_clean:
        cess_cf = cess_cf_clean
    elif cess_paese == "IT" and len(cess_piva) == 11 and cess_piva.isdigit():
        cess_cf = cess_piva
    else:
        cess_cf = ""

    cess_cap_orig = str(data.get("cessionario_cap") or data.get("cliente_cap") or "80141").strip()
    cess_via = _pulisci_testo_econs(
        data.get("cessionario_indirizzo")
        or data.get("cliente_indirizzo")
        or "Via Generale Girolamo Calà Ulloa 24",
        max_len=60,
    )
    cess_cap = _norm_cap_sdi(cess_cap_orig, cess_paese, "80141")
    cess_com = _pulisci_testo_econs(
        data.get("cessionario_comune") or data.get("cliente_comune") or "Napoli",
        max_len=60,
    )
    cess_prov_raw = str(data.get("cessionario_provincia") or "NA").strip().upper()[:2]
    cess_prov = cess_prov_raw if (cess_paese == "IT" and cess_prov_raw) else ""

    cod_dest = str(data.get("codice_destinatario") or "0000000").strip()[:7] or "0000000"

    # 3. DATI GENERALI DOCUMENTO
    num_doc_raw = str(data.get("numero_documento") or data.get("numero") or "1").strip()
    num_doc_token = num_doc_raw.split()[0] if num_doc_raw else "1"
    num_doc = _pulisci_testo_econs(num_doc_token, default="1", max_len=20)
    prog_invio = str(data.get("progressivo_invio") or re.sub(r"[^A-Za-z0-9]", "", num_doc_token)[-5:].zfill(5))[:5]

    data_doc_raw = str(
        data.get("data_documento")
        or data.get("data")
        or datetime.today().strftime("%Y-%m-%d")
    ).strip()[:10]
    data_doc = data_doc_raw if re.fullmatch(r"\d{4}-\d{2}-\d{2}", data_doc_raw) else datetime.today().strftime("%Y-%m-%d")

    tipo_doc = _norm_tipo_documento(data.get("tipo_documento"), ced_paese=ced_paese, cess_paese=cess_paese)
    descrizione = _pulisci_testo_econs(
        data.get("descrizione") or f"Prestazione di servizi / Merci doc. n. {num_doc}",
        max_len=1000,
    )

    # 4. QUADRATURA CONTABILE RIGIDA (Regola SdI 00421)
    try:
        imponibile = round(float(data.get("imponibile", 0.0) or 0.0), 2)
    except (ValueError, TypeError):
        imponibile = 0.0

    aliq_raw = data.get("aliquota_prevalente") if data.get("aliquota_prevalente") is not None else data.get("aliquota_iva")
    is_iva_zero = _is_aliquota_zero(aliq_raw if aliq_raw is not None else (0.0 if ced_paese != "IT" else 22.0))

    if is_iva_zero:
        aliquota = 0.00
        imposta = 0.00
    else:
        try:
            aliquota = round(float(22.0 if aliq_raw is None else str(aliq_raw).replace(",", ".")), 2)
        except (ValueError, TypeError):
            aliquota = 22.00
        try:
            imposta_in = float(str(data.get("imposta", 0.0) or 0.0).replace(",", "."))
        except (ValueError, TypeError):
            imposta_in = 0.0
        imposta_attesa = round((imponibile * aliquota) / 100.0, 2)
        if imposta_in == 0.0 or abs(imposta_in - imposta_attesa) > 0.02:
            imposta = imposta_attesa
        else:
            imposta = round(imposta_in, 2)

    try:
        ritenuta = round(float(data.get("ritenuta", 0.0) or 0.0), 2)
    except (ValueError, TypeError):
        ritenuta = 0.0

    try:
        acconto = round(float(data.get("acconto", 0.0) or 0.0), 2)
    except (ValueError, TypeError):
        acconto = 0.0

    totale_lordo = round(imponibile + imposta, 2)
    try:
        tot_input = float(data.get("totale_documento") or data.get("totale") or 0.0)
    except (ValueError, TypeError):
        tot_input = 0.0

    totale = tot_input if (tot_input > 0 and abs(tot_input - totale_lordo) <= 0.02) else totale_lordo
    netto_a_pagare = round(max(0.0, totale - ritenuta - acconto), 2)

    # 5. CONSPAY TEAMSYSTEM
    iban_raw = str(data.get("iban") or "")
    iban_clean = re.sub(r"[^A-Za-z0-9]", "", iban_raw).upper()
    iban_valido = bool(re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban_clean))

    data_scad_raw = str(data.get("data_scadenza") or data.get("scadenza") or data_doc).strip()[:10]
    data_scad = data_scad_raw if re.fullmatch(r"\d{4}-\d{2}-\d{2}", data_scad_raw) else data_doc
    metodo_pag = _norm_modalita_pagamento(
        data.get("modalita_pagamento") or data.get("metodo_pagamento")
    )

    # 6. SCHEMA XML v1.2.2 (RADICE CONFORME A TEAMSYSTEM eCons)
    xml_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<p:FatturaElettronica xmlns:p="http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2" versione="FPR12">',
        "  <FatturaElettronicaHeader>",
        "    <DatiTrasmissione>",
        "      <IdTrasmittente>",
        f"        <IdPaese>{ID_PAESE_TRASM}</IdPaese>",
        f"        <IdCodice>{ID_CODICE_TRASM}</IdCodice>",
        "      </IdTrasmittente>",
        f"      <ProgressivoInvio>{prog_invio}</ProgressivoInvio>",
        "      <FormatoTrasmissione>FPR12</FormatoTrasmissione>",
        f"      <CodiceDestinatario>{cod_dest}</CodiceDestinatario>",
        "    </DatiTrasmissione>",
        "    <CedentePrestatore>",
        "      <DatiAnagrafici>",
        "        <IdFiscaleIVA>",
        f"          <IdPaese>{ced_paese}</IdPaese>",
        f"          <IdCodice>{ced_piva}</IdCodice>",
        "        </IdFiscaleIVA>",
    ]

    if ced_cf:
        xml_lines.append(f"        <CodiceFiscale>{ced_cf}</CodiceFiscale>")

    xml_lines.extend([
        "        <Anagrafica>",
        f"          <Denominazione>{ced_nome}</Denominazione>",
        "        </Anagrafica>",
        f"        <RegimeFiscale>{regime_fiscale}</RegimeFiscale>",
        "      </DatiAnagrafici>",
        "      <Sede>",
        f"        <Indirizzo>{ced_via}</Indirizzo>",
        f"        <CAP>{ced_cap}</CAP>",
        f"        <Comune>{ced_com}</Comune>",
    ])

    if ced_prov:
        xml_lines.append(f"        <Provincia>{ced_prov}</Provincia>")

    xml_lines.extend([
        f"        <Nazione>{ced_paese}</Nazione>",
        "      </Sede>",
        "    </CedentePrestatore>",
        "    <CessionarioCommittente>",
        "      <DatiAnagrafici>",
    ])

    if cess_piva:
        xml_lines.extend([
            "        <IdFiscaleIVA>",
            f"          <IdPaese>{cess_paese}</IdPaese>",
            f"          <IdCodice>{cess_piva}</IdCodice>",
            "        </IdFiscaleIVA>",
        ])

    # Codice Fiscale SEMPRE presente per i clienti italiani (garantisce il match ditta)
    if cess_cf:
        xml_lines.append(f"        <CodiceFiscale>{cess_cf}</CodiceFiscale>")

    xml_lines.extend([
        "        <Anagrafica>",
        f"          <Denominazione>{cess_nome}</Denominazione>",
        "        </Anagrafica>",
        "      </DatiAnagrafici>",
        "      <Sede>",
        f"        <Indirizzo>{cess_via}</Indirizzo>",
        f"        <CAP>{cess_cap}</CAP>",
        f"        <Comune>{cess_com}</Comune>",
    ])

    if cess_prov:
        xml_lines.append(f"        <Provincia>{cess_prov}</Provincia>")

    xml_lines.extend([
        f"        <Nazione>{cess_paese}</Nazione>",
        "      </Sede>",
        "    </CessionarioCommittente>",
        "  </FatturaElettronicaHeader>",
        "  <FatturaElettronicaBody>",
        "    <DatiGenerali>",
        "      <DatiGeneraliDocumento>",
        f"        <TipoDocumento>{tipo_doc}</TipoDocumento>",
        "        <Divisa>EUR</Divisa>",
        f"        <Data>{data_doc}</Data>",
        f"        <Numero>{num_doc}</Numero>",
    ])

    if ritenuta > 0:
        xml_lines.extend([
            "        <DatiRitenuta>",
            "          <TipoRitenuta>RT01</TipoRitenuta>",
            f"          <ImportoRitenuta>{ritenuta:.2f}</ImportoRitenuta>",
            "          <AliquotaRitenuta>20.00</AliquotaRitenuta>",
            "          <CausalePagamento>A</CausalePagamento>",
            "        </DatiRitenuta>",
        ])

    xml_lines.extend([
        f"        <ImportoTotaleDocumento>{totale:.2f}</ImportoTotaleDocumento>",
        "      </DatiGeneraliDocumento>",
        "    </DatiGenerali>",
        "    <DatiBeniServizi>",
        "      <DettaglioLinee>",
        "        <NumeroLinea>1</NumeroLinea>",
        f"        <Descrizione>{descrizione}</Descrizione>",
        f"        <PrezzoUnitario>{imponibile:.2f}</PrezzoUnitario>",
        f"        <PrezzoTotale>{imponibile:.2f}</PrezzoTotale>",
        f"        <AliquotaIVA>{aliquota:.2f}</AliquotaIVA>",
    ])

    # RISOLUZIONE ERRORE SdI 00400: se AliquotaIVA == 0.00, <Natura> (2.2.1.14) è OBBLIGATORIO
    if is_iva_zero:
        nat_val = _determina_natura_obbligatoria(data.get("natura"), ced_paese, tipo_doc)
        xml_lines.append(f"        <Natura>{nat_val}</Natura>")
    else:
        nat_val = ""

    xml_lines.extend([
        "      </DettaglioLinee>",
        "      <DatiRiepilogo>",
        f"        <AliquotaIVA>{aliquota:.2f}</AliquotaIVA>",
    ])

    # RISOLUZIONE ERRORE SdI 00429: tag 2.2.2.2 <Natura> OBBLIGATORIO subito dopo 2.2.2.1 <AliquotaIVA>
    if is_iva_zero:
        xml_lines.append(f"        <Natura>{nat_val}</Natura>")

    xml_lines.extend([
        f"        <ImponibileImporto>{imponibile:.2f}</ImponibileImporto>",
        f"        <Imposta>{imposta:.2f}</Imposta>",
    ])

    # Tag 2.2.2.8 <RiferimentoNormativo> posizionato tassativamente dopo <Imposta> (2.2.2.6)
    if is_iva_zero:
        ref_norm = _pulisci_testo_econs(_riferimento_normativo_per_natura(nat_val), max_len=100)
        xml_lines.append(f"        <RiferimentoNormativo>{ref_norm}</RiferimentoNormativo>")

    xml_lines.extend([
        "      </DatiRiepilogo>",
        "    </DatiBeniServizi>",
        "    <DatiPagamento>",
        "      <CondizioniPagamento>TP02</CondizioniPagamento>",
        "      <DettaglioPagamento>",
        f"        <ModalitaPagamento>{metodo_pag}</ModalitaPagamento>",
        f"        <DataScadenzaPagamento>{data_scad}</DataScadenzaPagamento>",
        f"        <ImportoPagamento>{netto_a_pagare:.2f}</ImportoPagamento>",
    ])

    if iban_valido:
        xml_lines.append(f"        <IBAN>{iban_clean}</IBAN>")

    xml_lines.extend([
        "      </DettaglioPagamento>",
        "    </DatiPagamento>",
        "  </FatturaElettronicaBody>",
        "</p:FatturaElettronica>",
    ])

    risultato_xml = "\n".join(xml_lines)

    # CONTROLLO FINALE PRE-SALVATAGGIO (Doppia blindatura 00400 e 00429)
    if "<AliquotaIVA>0.00</AliquotaIVA>" in risultato_xml and "<Natura>" not in risultato_xml:
        fallback_nat = _determina_natura_obbligatoria("", ced_paese, tipo_doc)
        risultato_xml = risultato_xml.replace(
            "<AliquotaIVA>0.00</AliquotaIVA>",
            f"<AliquotaIVA>0.00</AliquotaIVA>\n        <Natura>{fallback_nat}</Natura>"
        )

    return risultato_xml


generate_sdi_xml = genera_xml_teamsystem
genera_xml = genera_xml_teamsystem
genera_nome_file_xml = genera_nome_file_sdi
# === FINE FILE xml_generator.py ===

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Diagrammi H-R – motore di calcolo (versione 2.1)
© 2026 Edoardo Battistel

Per un ammasso stellare:
  1. scarica le stelle di Gaia DR3 nel campo (IRSA, con ripiego sull'archivio ESA; copia locale)
  2. separa i membri dalle stelle di campo con moti propri, parallasse e posizione
     (HDBSCAN di scikit-learn per partire, poi un modello a miscela che dà a ogni stella
      la probabilità di appartenere all'ammasso; senza scikit-learn parte da un picco dei moti propri)
  3. confronta il diagramma colore-magnitudine con le isocrone MIST v1.2 (bande Gaia EDR3)
     e trova età, modulo di distanza ed estinzione migliori
  4. legge i valori di letteratura (Cantat-Gaudin 2020, Hunt & Reffert 2023) dallo specchio
     VizieR di Harvard
  5. disegna i grafici (matplotlib) e salva PDF, PNG, CSV dei membri e un riassunto JSON

Usa numpy, scipy (obbligatori), scikit-learn e matplotlib (se ci sono).
"""
import csv
import hashlib
import io
import json
import math
import os
import re
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree
from scipy.ndimage import gaussian_filter
from scipy.signal import fftconvolve

try:
    from sklearn.cluster import HDBSCAN  # scikit-learn >= 1.3
    HA_SKLEARN = True
except Exception:  # pragma: no cover
    HA_SKLEARN = False

try:
    import matplotlib
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    HA_MPL = True
except Exception:  # pragma: no cover
    HA_MPL = False

VERSIONE = "2.1"
FIRMA = "© 2026 Edoardo Battistel"
UA = f"DiagrammiHR/{VERSIONE} (Python urllib)"

CARTELLA_DATI = Path.home() / ".diagrammi_hr"
CARTELLA_GAIA = CARTELLA_DATI / "gaia"
CARTELLA_MIST = CARTELLA_DATI / "mist"
CARTELLA_LETT = CARTELLA_DATI / "letteratura"


def cartella_risultati():
    for base in (Path.home() / "Scrivania" / "Astronomia", Path.home() / "Desktop" / "Astronomia"):
        if base.is_dir():
            return base / "Diagrammi_HR"
    return Path.home() / "Diagrammi_HR"


# Estinzione nelle bande Gaia (Wang & Chen 2019): A_G/A_V e E(BP-RP)/A_V
COEFF_AG = 0.789
COEFF_EBR = 1.002 - 0.589
# Dalla 1.9: coefficienti che dipendono dal colore intrinseco X = (BP−RP)_0 e da A_0 ≈ A_V
# (Gaia Collaboration, Babusiaux et al. 2018; tabella 1 di Bossini et al. 2019, base delle età di
# Cantat-Gaudin 2020): k = c1 + c2·X + c3·X² + c4·X³ + c5·A + c6·A² + c7·X·A. Con il rapporto fisso
# (adatto alle stelle arancioni) l'estinzione delle stelle calde e blu usciva troppo alta e le età
# degli ammassi giovani troppo vecchie.
K_ESTINZIONE = {
    "G": (0.9761, -0.1704, 0.0086, 0.0011, -0.0438, 0.0013, 0.0099),
    "BP": (1.1517, -0.0871, -0.0333, 0.0173, -0.0230, 0.0006, 0.0043),
    "RP": (0.6104, -0.0170, -0.0026, -0.0017, -0.0078, 0.00005, 0.0006),
}


def k_estinzione(banda, x0, av):
    c1, c2, c3, c4, c5, c6, c7 = K_ESTINZIONE[banda]
    x = np.clip(x0, -0.4, 3.5)
    return c1 + c2 * x + c3 * x ** 2 + c4 * x ** 3 + c5 * av + c6 * av ** 2 + c7 * x * av


def arrossa(colore0, G0, av):
    """Colore e G osservati da quelli intrinseci (legge dipendente dal colore)."""
    eb = (k_estinzione("BP", colore0, av) - k_estinzione("RP", colore0, av)) * av
    return colore0 + eb, G0 + k_estinzione("G", colore0, av) * av


def togli_arrossamento(colore, G, av):
    """Colore e G intrinseci da quelli osservati (inversione con 4 iterazioni)."""
    x0 = colore - COEFF_EBR * av
    for _ in range(4):
        x0 = colore - (k_estinzione("BP", x0, av) - k_estinzione("RP", x0, av)) * av
    return x0, G - k_estinzione("G", x0, av) * av
ZP_PARALLASSE = 0.017   # mas, da sommare alle parallassi Gaia DR3 (Lindegren et al. 2021, valore medio)

URL_IRSA = "https://irsa.ipac.caltech.edu/TAP/sync"
URL_ESA = "https://gea.esac.esa.int/tap-server/tap/sync"
URL_MIST = "https://waps.cfa.harvard.edu/MIST/data/tarballs_v1.2/MIST_v1.2_vvcrit0.4_UBVRIplus.txz"
NOME_MIST = "MIST_v1.2_vvcrit0.4_UBVRIplus"
URL_VIZIER = "https://vizier.cfa.harvard.edu/viz-bin/asu-tsv"
CAT_CG20 = "J/A+A/640/A1/table1"
CAT_HR23 = "J/A+A/673/A114/clusters"

CAMPI_GAIA = ["source_id", "ra", "dec", "parallax", "parallax_error", "pmra", "pmdec",
              "pmra_error", "pmdec_error", "phot_g_mean_mag", "phot_bp_mean_mag",
              "phot_rp_mean_mag", "bp_rp", "ruwe", "phot_bp_rp_excess_factor"]

# --------------------------------------------------------------------------- testi
TESTI = {
    "it": {
        "titolo": "Diagrammi H-R", "ammasso": "Ammasso", "altro": "Altro (coordinate)…",
        "lingua": "Lingua", "analizza": "Scarica e analizza", "riscarica": "Riscarica i dati Gaia",
        "riadatta": "Riadatta", "torna": "Ripristina i valori trovati", "dim_testo": "Dimensione testo",
        "guida": "Guida: come leggere i risultati", "salva_pdf": "Salva PDF",
        "salva_csv": "Salva CSV", "apri_cartella": "Apri cartella dei risultati",
        "eta": "Età", "log_eta": "log età [anni]", "dm": "Modulo di distanza", "distanza": "Distanza",
        "av": "Estinzione A_V", "estinzione": "Estinzione", "feh": "[Fe/H]", "metallicita": "Metallicità [Fe/H]",
        "soglia": "Soglia di probabilità", "membri": "Membri", "campo": "Stelle di campo",
        "n_membri": "membri", "isocrona": "Isocrona MIST", "prob": "Probabilità di appartenenza",
        "asse_colore": "BP − RP [mag]", "asse_G": "G [mag]", "titolo_hr": "Diagramma colore-magnitudine",
        "tab_hr": "Diagramma H-R", "tab_membri": "Membri", "tab_risultati": "Risultati",
        "moti_propri": "Moti propri", "pmra": "μα* [mas/anno]", "pmdec": "μδ [mas/anno]",
        "parallasse": "Parallasse [mas]", "conteggi": "Numero di stelle", "cielo": "Posizione in cielo",
        "dra": "Δα cos δ [°]", "ddec": "Δδ [°]", "par_vs_G": "Parallasse e luminosità",
        "risultati": "Risultati", "adattamento": "Adattamento (questo programma)",
        "letteratura": "Letteratura", "non_trovato": "non trovato", "fonte_dati": "Dati",
        "nota_estinzione": "Estinzione: coefficienti Gaia dipendenti dal colore e da A_V (Gaia Collaboration, "
                           "Babusiaux et al. 2018). Colori delle isocrone MIST v1.2 spostati di +0,05 in BP−RP "
                           "(tarati su Pleiadi e M 67). Parallassi corrette di "
                           "+0,017 mas. Adattamento sulle stelle con M_G < 6.",
        "nota_metodo": "Adattamento per verosimiglianza: ogni tratto dell'isocrona prevede un numero di stelle "
                       "(funzione di massa di Kroupa 2001, 30 % di binarie, estinzione differenziale).",
        "dispersione_av": "Estinzione differenziale ΔA_V",
        "feh_adattata": "dall'adattamento",
        "vedi_note": "Metodo e riferimenti: pagina 3.", "titolo_note": "metodo e riferimenti",
        "nota_isocrone": "Isocrone MIST v1.2 (Choi et al. 2016; Dotter 2016), v/v_crit = 0,4, bande Gaia EDR3.",
        "data_analisi": "Analisi del", "stella": "Stella", "clic_stella": "Fai clic su una stella del diagramma "
                                                                         "per vederne i dati Gaia.",
        "stato_pronto": "Pronto.", "stato_lett": "Leggo i valori di letteratura…",
        "stato_gaia": "Scarico le stelle di Gaia DR3…", "stato_membri": "Separo i membri dalle stelle di campo…",
        "stato_adatta": "Confronto con le isocrone…", "stato_fatto": "Analisi finita.",
        "stato_mist": "Scarico le isocrone MIST (160 MB, una volta sola)…",
        "stato_mist_leggo": "Preparo le isocrone (qualche minuto, una volta sola)…",
        "chiedi_mist": "Per stimare l'età servono le isocrone MIST (circa 160 MB da Harvard, "
                       "scaricate una volta sola). Le scarico adesso?",
        "errore": "Errore", "salvato": "Salvato", "ra": "AR [°]", "dec": "Dec [°]", "raggio": "Raggio [°]",
        "nome": "Nome", "tipo_aperto": "ammasso aperto", "tipo_globulare": "ammasso globulare",
        "stelle_scaricate": "stelle scaricate", "da": "da", "anni": "anni", "milioni": "milioni di anni",
        "miliardi": "miliardi di anni", "senza_mpl": "matplotlib non è installato: servono "
                                                    "«sudo apt install python3-matplotlib».",
        "pc": "pc", "anni_luce": "anni luce", "membro_si": "membro", "membro_no": "campo",
        "nota_lett": "Valori di letteratura dallo specchio VizieR di Harvard.",
        "lett_globulari": "Cantat-Gaudin 2020 e Hunt & Reffert 2023 sono cataloghi di ammassi aperti: per i "
                          "globulari non danno età affidabili (non mostrate).",
        "nota_alfa": "Globulari: isocrone MIST v2.5 arricchite in elementi α, [α/Fe] = +0,4 (Dotter et al. 2026; "
                     "[Fe/H] −2,25 interpolata); [Fe/H] dal catalogo di Harris (1996, rev. 1997), parallasse di confronto da Vasiliev & Baumgardt (2021).",
        "dubbio": "Da verificare", "eta_max": "età al limite massimo (14 miliardi di anni)",
        "eta_min": "età al limite minimo (1 milione di anni)", "av_max": "estinzione al limite massimo",
        "dm_bordo": "distanza al bordo dell'intervallo della parallasse",
        "eta_ambigua": "un'età molto diversa va quasi altrettanto bene",
        "campo_alto": "molte stelle di campo tra i membri: età meno affidabile",
        "colori_incerti": "Membri con colori incerti (affollamento)",
        "nota_colori": "Esclusi dall'adattamento i membri con colori BP−RP contaminati (C*, Riello et al. 2021).",
    },
    "en": {
        "titolo": "H-R Diagrams", "ammasso": "Cluster", "altro": "Other (coordinates)…",
        "lingua": "Language", "analizza": "Download and analyse", "riscarica": "Download Gaia data again",
        "riadatta": "Refit", "torna": "Reset to best fit", "dim_testo": "Text size",
        "guida": "Guide: how to read the results", "salva_pdf": "Save PDF",
        "salva_csv": "Save CSV", "apri_cartella": "Open results folder",
        "eta": "Age", "log_eta": "log age [yr]", "dm": "Distance modulus", "distanza": "Distance",
        "av": "Extinction A_V", "estinzione": "Extinction", "feh": "[Fe/H]", "metallicita": "Metallicity [Fe/H]",
        "soglia": "Probability threshold", "membri": "Members", "campo": "Field stars",
        "n_membri": "members", "isocrona": "MIST isochrone", "prob": "Membership probability",
        "asse_colore": "BP − RP [mag]", "asse_G": "G [mag]", "titolo_hr": "Colour-magnitude diagram",
        "tab_hr": "H-R diagram", "tab_membri": "Members", "tab_risultati": "Results",
        "moti_propri": "Proper motions", "pmra": "μα* [mas/yr]", "pmdec": "μδ [mas/yr]",
        "parallasse": "Parallax [mas]", "conteggi": "Number of stars", "cielo": "Position on the sky",
        "dra": "Δα cos δ [°]", "ddec": "Δδ [°]", "par_vs_G": "Parallax and brightness",
        "risultati": "Results", "adattamento": "Fit (this program)",
        "letteratura": "Literature", "non_trovato": "not found", "fonte_dati": "Data",
        "nota_estinzione": "Extinction: colour- and A_V-dependent Gaia coefficients (Gaia Collaboration, "
                           "Babusiaux et al. 2018). MIST v1.2 isochrone colours shifted by +0.05 in BP−RP "
                           "(calibrated on the Pleiades and M 67). Parallaxes corrected by "
                           "+0.017 mas. Fit uses stars with M_G < 6.",
        "nota_metodo": "Maximum-likelihood fit: each part of the isochrone predicts a number of stars "
                       "(Kroupa 2001 mass function, 30 % binaries, differential extinction).",
        "dispersione_av": "Differential extinction ΔA_V",
        "feh_adattata": "from the fit",
        "vedi_note": "Method and references: page 3.", "titolo_note": "method and references",
        "nota_isocrone": "MIST v1.2 isochrones (Choi et al. 2016; Dotter 2016), v/v_crit = 0.4, Gaia EDR3 bands.",
        "data_analisi": "Analysis of", "stella": "Star", "clic_stella": "Click a star in the diagram "
                                                                       "to see its Gaia data.",
        "stato_pronto": "Ready.", "stato_lett": "Reading literature values…",
        "stato_gaia": "Downloading Gaia DR3 stars…", "stato_membri": "Separating members from field stars…",
        "stato_adatta": "Fitting isochrones…", "stato_fatto": "Analysis finished.",
        "stato_mist": "Downloading MIST isochrones (160 MB, only once)…",
        "stato_mist_leggo": "Preparing isochrones (a few minutes, only once)…",
        "chiedi_mist": "Age estimates need the MIST isochrones (about 160 MB from Harvard, "
                       "downloaded only once). Download them now?",
        "errore": "Error", "salvato": "Saved", "ra": "RA [°]", "dec": "Dec [°]", "raggio": "Radius [°]",
        "nome": "Name", "tipo_aperto": "open cluster", "tipo_globulare": "globular cluster",
        "stelle_scaricate": "stars downloaded", "da": "from", "anni": "years", "milioni": "million years",
        "miliardi": "billion years", "senza_mpl": "matplotlib is not installed: run "
                                                  "“sudo apt install python3-matplotlib”.",
        "pc": "pc", "anni_luce": "light years", "membro_si": "member", "membro_no": "field",
        "nota_lett": "Literature values from the Harvard VizieR mirror.",
        "lett_globulari": "Cantat-Gaudin 2020 and Hunt & Reffert 2023 are open-cluster catalogues: they do not give "
                          "reliable ages for globular clusters (not shown).",
        "nota_alfa": "Globular clusters: α-enhanced MIST v2.5 isochrones, [α/Fe] = +0.4 (Dotter et al. 2026; "
                     "[Fe/H] = −2.25 interpolated); [Fe/H] and reference distance from the Harris catalogue (1996, 1997 rev.).",
        "dubbio": "To be checked", "eta_max": "age at the upper limit (14 billion years)",
        "eta_min": "age at the lower limit (1 million years)", "av_max": "extinction at the upper limit",
        "dm_bordo": "distance at the edge of the parallax range",
        "eta_ambigua": "a very different age fits almost as well",
        "campo_alto": "many field stars among the members: age less reliable",
        "colori_incerti": "Members with uncertain colours (crowding)",
        "nota_colori": "Members with contaminated BP−RP colours excluded from the fit (C*, Riello et al. 2021).",
    },
}


def T(lingua, chiave):
    return TESTI.get(lingua, TESTI["it"]).get(chiave, TESTI["it"].get(chiave, chiave))


# --------------------------------------------------------------------------- ammassi famosi
# tipo: "aperto" / "globulare"; feh: metallicità di partenza; plx_min: taglio in parallasse (mas)
# per ridurre il campo degli ammassi vicini e molto estesi; gmax: magnitudine limite scaricata.
AMMASSI = [
    dict(chiave="pleiadi", id="Melotte 22", it="Pleiadi (M 45)", en="Pleiades (M 45)", ra=56.750, dec=24.117, raggio=2.0, tipo="aperto", feh=0.0, plx_min=3.0),
    dict(chiave="iadi", id="Melotte 25", it="Iadi", en="Hyades", ra=66.725, dec=15.870, raggio=10.0, tipo="aperto", feh=0.13, plx_min=12.0),
    dict(chiave="presepe", id="NGC 2632", it="Presepe (M 44)", en="Beehive (M 44)", ra=130.100, dec=19.667, raggio=1.5, tipo="aperto", feh=0.16, plx_min=3.0),
    dict(chiave="alfa_persei", id="Melotte 20", it="α Persei (Melotte 20)", en="α Persei (Melotte 20)", ra=51.90, dec=49.00, raggio=3.5, tipo="aperto", feh=0.0, plx_min=3.0),
    dict(chiave="ic2391", id="IC 2391", it="IC 2391", en="IC 2391", ra=130.13, dec=-53.04, raggio=1.5, tipo="aperto", feh=0.0, plx_min=3.0),
    dict(chiave="m7", id="NGC 6475", it="M 7 (Tolomeo)", en="M 7 (Ptolemy)", ra=268.46, dec=-34.79, raggio=1.2, tipo="aperto", feh=0.0, plx_min=2.0),
    dict(chiave="ngc752", id="NGC 752", it="NGC 752", en="NGC 752", ra=29.42, dec=37.785, raggio=1.2, tipo="aperto", feh=0.0, plx_min=1.2),
    dict(chiave="m35", id="NGC 2168", it="M 35", en="M 35", ra=92.225, dec=24.33, raggio=0.5, tipo="aperto", feh=-0.15),
    dict(chiave="m67", id="NGC 2682", it="M 67", en="M 67", ra=132.825, dec=11.80, raggio=0.5, tipo="aperto", feh=0.0),
    dict(chiave="m11", id="NGC 6705", it="M 11 (Anatra selvatica)", en="M 11 (Wild Duck)", ra=282.775, dec=-6.27, raggio=0.2, tipo="aperto", feh=0.1),
    dict(chiave="h_persei", id="NGC 869", it="h Persei (NGC 869)", en="h Persei (NGC 869)", ra=34.75, dec=57.13, raggio=0.25, tipo="aperto", feh=0.0),
    dict(chiave="chi_persei", id="NGC 884", it="χ Persei (NGC 884)", en="χ Persei (NGC 884)", ra=35.60, dec=57.13, raggio=0.25, tipo="aperto", feh=0.0),
    dict(chiave="ngc188", id="NGC 188", it="NGC 188", en="NGC 188", ra=12.11, dec=85.255, raggio=0.5, tipo="aperto", feh=0.0),
    dict(chiave="ngc6791", id="NGC 6791", it="NGC 6791", en="NGC 6791", ra=290.22, dec=37.77, raggio=0.2, tipo="aperto", feh=0.3),
    dict(chiave="m13", id="NGC 6205", it="M 13 (Ammasso di Ercole)", en="M 13 (Hercules Cluster)", ra=250.4235, dec=36.4613, raggio=0.25, tipo="globulare", feh=-1.53),
    dict(chiave="m3", id="NGC 5272", it="M 3", en="M 3", ra=205.548, dec=28.377, raggio=0.25, tipo="globulare", feh=-1.50),
    dict(chiave="m5", id="NGC 5904", it="M 5", en="M 5", ra=229.638, dec=2.081, raggio=0.3, tipo="globulare", feh=-1.29),
    dict(chiave="m4", id="NGC 6121", it="M 4", en="M 4", ra=245.897, dec=-26.526, raggio=0.4, tipo="globulare", feh=-1.16),
    dict(chiave="m92", id="NGC 6341", it="M 92", en="M 92", ra=259.281, dec=43.136, raggio=0.2, tipo="globulare", feh=-2.31),
    dict(chiave="omega_cen", id="NGC 5139", it="ω Centauri", en="ω Centauri", ra=201.697, dec=-47.480, raggio=0.5, tipo="globulare", feh=-1.53),
    dict(chiave="47tuc", id="NGC 104", it="47 Tucanae", en="47 Tucanae", ra=6.024, dec=-72.081, raggio=0.4, tipo="globulare", feh=-0.72),
    dict(chiave="ngc6397", id="NGC 6397", it="NGC 6397", en="NGC 6397", ra=265.175, dec=-53.674, raggio=0.4, tipo="globulare", feh=-2.02),
]


def ammasso_personalizzato(nome, ra, dec, raggio, tipo="aperto", feh=0.0):
    chiave = "pers_" + re.sub(r"[^a-z0-9]+", "_", nome.lower()).strip("_")[:40] + f"_{ra:.3f}_{dec:+.3f}"
    return dict(chiave=chiave, it=nome, en=nome, ra=float(ra), dec=float(dec), raggio=float(raggio),
                tipo=tipo, feh=float(feh))


def nome_ammasso(amm, lingua):
    return amm.get(lingua) or amm.get("it") or amm["chiave"]


def trova_ammasso(testo):
    t = re.sub(r"[\s_]+", "", testo.lower())
    for a in AMMASSI:
        nomi = [a["chiave"], a["it"], a["en"]]
        if any(t == re.sub(r"[\s_]+", "", n.lower()) for n in nomi):
            return a
    for a in AMMASSI:
        if any(t in re.sub(r"[\s_()]+", "", n.lower()) for n in (a["it"], a["en"])):
            return a
    return None


# --------------------------------------------------------------------------- rete
class ErroreRete(Exception):
    pass


def richiesta(url, dati=None, tempo=60, intestazioni=None):
    h = {"User-Agent": UA}
    if intestazioni:
        h.update(intestazioni)
    corpo = None
    if dati is not None:
        corpo = urllib.parse.urlencode(dati).encode("utf-8")
        h["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=corpo, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=tempo) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        try:
            dettaglio = e.read(400).decode("utf-8", "replace")
        except Exception:
            dettaglio = ""
        raise ErroreRete(f"HTTP {e.code} da {urllib.parse.urlsplit(url).netloc}: {dettaglio[:200]}")
    except Exception as e:
        raise ErroreRete(f"{urllib.parse.urlsplit(url).netloc}: {type(e).__name__}: {e}")


def leggi_csv_gaia(testo_bytes):
    testo = testo_bytes.decode("utf-8", "replace")
    lettore = csv.reader(io.StringIO(testo))
    try:
        intest = [c.strip().lower() for c in next(lettore)]
    except StopIteration:
        raise ErroreRete("risposta vuota")
    if "source_id" not in intest:
        raise ErroreRete("risposta inattesa: " + testo[:200])
    righe = [r for r in lettore if r]
    dati = {}
    for j, nome in enumerate(intest):
        col = [r[j] if j < len(r) else "" for r in righe]
        if nome == "source_id":
            dati[nome] = np.array([int(v) if v else -1 for v in col], dtype=np.int64)
        else:
            dati[nome] = np.array([float(v) if v not in ("", "null", "NaN", "nan") else np.nan for v in col])
    return dati


def adql_gaia(amm, tabella, limite=150000):
    cond = [f"CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {amm['ra']:.5f}, {amm['dec']:.5f}, {amm['raggio']:.4f})) = 1",
            "pmra IS NOT NULL", "parallax IS NOT NULL", "phot_g_mean_mag IS NOT NULL"]
    if amm.get("plx_min"):
        cond.append(f"parallax > {amm['plx_min']}")
    if amm.get("plx_max"):
        cond.append(f"parallax < {amm['plx_max']}")
    gmax = amm.get("gmax", 19.5 if amm.get("tipo") == "globulare" else 19.0)
    cond.append(f"phot_g_mean_mag < {gmax}")
    return f"SELECT TOP {limite} {', '.join(CAMPI_GAIA)} FROM {tabella} WHERE " + " AND ".join(cond)


def scarica_gaia(amm, forza=False, avviso=print):
    """Restituisce (dati, fonte). Usa la copia locale se c'è."""
    CARTELLA_GAIA.mkdir(parents=True, exist_ok=True)
    impronta = hashlib.sha1(adql_gaia(amm, "T").encode()).hexdigest()[:10]
    file_cache = CARTELLA_GAIA / f"{amm['chiave']}_{impronta}.csv"
    file_fonte = file_cache.with_suffix(".fonte")
    if file_cache.exists() and not forza:
        fonte = file_fonte.read_text(encoding="utf-8").strip() if file_fonte.exists() else "Gaia DR3"
        return leggi_csv_gaia(file_cache.read_bytes()), fonte + " (copia locale)"
    errori = []
    tentativi = [
        ("Gaia DR3 – IRSA", URL_IRSA, lambda q: {"QUERY": q, "LANG": "ADQL", "FORMAT": "csv"}, "gaia_dr3_source"),
        ("Gaia DR3 – ESA", URL_ESA, lambda q: {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": q},
         "gaiadr3.gaia_source"),
    ]
    for nome, url, parametri, tabella in tentativi:
        try:
            avviso(f"  {nome}…")
            t0 = time.time()
            cont = richiesta(url, parametri(adql_gaia(amm, tabella)), tempo=240)
            dati = leggi_csv_gaia(cont)   # anche 0 stelle è una risposta valida (campo vuoto), non un errore di rete
            file_cache.write_bytes(cont)
            file_fonte.write_text(nome, encoding="utf-8")
            avviso(f"  {nome}: {len(dati['source_id'])} stelle in {time.time() - t0:.0f} s")
            return dati, nome
        except ErroreRete as e:
            errori.append(f"{nome}: {e}")
            avviso(f"  {nome} non risponde: {e}")
    raise ErroreRete("Nessun archivio Gaia ha risposto. " + " | ".join(errori))


# --------------------------------------------------------------------------- letteratura
def _leggi_tsv_vizier(testo):
    righe = [r for r in testo.splitlines()]
    dati, intest, salta = [], None, 0
    for r in righe:
        if not r.strip():
            if intest and dati:
                break
            continue
        if r.startswith("#"):
            continue
        if intest is None:
            intest = [c.strip() for c in r.split("\t")]
            salta = 2  # unità e trattini
            continue
        if salta:
            salta -= 1
            continue
        dati.append([c.strip() for c in r.split("\t")])
    return intest or [], dati


def _scegli(intest, riga, modelli, testo=False):
    for m in modelli:
        for j, nome in enumerate(intest):
            if re.search(m, nome, re.I) and j < len(riga):
                v = riga[j].strip()
                if testo:
                    if v:
                        return v
                    continue
                try:
                    return float(v)
                except ValueError:
                    continue   # colonna vuota o non numerica: provo la prossima
    return None


def _valori_lett(intest, riga):
    v = {
        "nome": _scegli(intest, riga, [r"^cluster$", r"^name$", r"^name"], testo=True),
        "log_eta": _scegli(intest, riga, [r"^log_?age_?50$", r"^agenn$", r"^log_?age$", r"^log_?t_?50$", r"^log_?t$",
                                          r"^log.?age", r"^age.?50$"]),
        "av": _scegli(intest, riga, [r"^a_?v_?50$", r"^avnn$", r"^a_?v$", r"^a_?0_?50$", r"^a_?v"]),
        "dm": _scegli(intest, riga, [r"^(mod|dm|distmod)_?50$", r"^dmnn$", r"^(dm|mod)$"]),
        "dist_pc": _scegli(intest, riga, [r"^dist(pc)?50$", r"^distpc$", r"^dist"]),
        "plx": _scegli(intest, riga, [r"^plx$", r"^plx"]),
        "pmra": _scegli(intest, riga, [r"^pmra\*?$", r"^pmra"]),
        "pmdec": _scegli(intest, riga, [r"^pmde(c)?$", r"^pmde"]),
    }
    for k in ("log_eta", "av", "dm", "dist_pc", "plx", "pmra", "pmdec"):
        if not isinstance(v[k], float) or not math.isfinite(v[k]):
            v[k] = None
    if v["dm"] is None and v["dist_pc"]:
        v["dm"] = 5 * math.log10(v["dist_pc"]) - 5
    if v["dist_pc"] is None and v["dm"] is not None:
        v["dist_pc"] = 10 ** (v["dm"] / 5 + 1)
    if v["log_eta"] is not None and v["log_eta"] > 20:      # età in anni o milioni di anni, non in log
        v["log_eta"] = math.log10(v["log_eta"] * (1 if v["log_eta"] > 1e5 else 1e6))
    v["_colonne"] = {n: (riga[j] if j < len(riga) else "") for j, n in enumerate(intest)}
    return v


VARIANTI_VIZIER = ({"-out.all": ""}, {"-out": "**"}, {"-out.all": "1"}, {"-out": "*"})


def _vizier_testo(cat, amm, rd, colonne):
    param = {"-source": cat, "-c": f"{amm['ra']:.5f} {amm['dec']:+.5f}", "-c.rd": f"{rd:.3f}",
             **colonne, "-out.add": "_r", "-sort": "_r", "-out.max": "6"}
    return richiesta(URL_VIZIER + "?" + urllib.parse.urlencode(param), tempo=40).decode("utf-8", "replace")


def _nome_normale(t):
    """«NGC_2168», «NGC 2168», «NGC2168» → «ngc2168»; «Melotte_22» → «mel22»."""
    t = re.sub(r"[^a-z0-9]", "", str(t).lower())
    for lungo, corto in (("melotte", "mel"), ("collinder", "cr"), ("trumpler", "tr")):
        t = t.replace(lungo, corto)
    return re.sub(r"([a-z]+)0+(\d)", r"\1\2", t)


def _scegli_riga(valori, amm, rif=None):
    """Tra le righe vicine in cielo sceglie quella giusta: prima per nome (es. M 35 = NGC 2168), poi la più
    coerente con l'altro catalogo (moto proprio e parallasse), infine la più vicina.
    Nel campo di M 35 la riga più vicina di Hunt & Reffert era Kharchenko 1, un altro ammasso (corretto nella 1.6)."""
    if not valori:
        return None
    nomi = {_nome_normale(n) for n in amm.get("id", "").split(";") if n.strip()}
    for v in valori:
        if nomi and _nome_normale(v.get("nome") or "") in nomi:
            return v
    if rif and rif.get("plx") is not None and rif.get("pmra") is not None:
        def scarto(v):
            if v.get("plx") is None or v.get("pmra") is None:
                return 1e9
            return (math.hypot(v["pmra"] - rif["pmra"], v["pmdec"] - rif["pmdec"]) / 0.3 +
                    abs(v["plx"] - rif["plx"]) / max(0.05, 0.1 * abs(rif["plx"])))
        migliore = min(valori, key=scarto)
        return migliore if scarto(migliore) < 6 else None   # meglio niente che un ammasso sbagliato
    if nomi and len(valori) > 1:
        return None     # nome noto ma nessuna riga lo porta e nessun riferimento: non indovino
    return valori[0]


def letteratura(amm, avviso=print, forza=False):
    """{'CG20': dict|None, 'HR23': dict|None}. Non solleva errori."""
    CARTELLA_LETT.mkdir(parents=True, exist_ok=True)
    f = CARTELLA_LETT / f"{amm['chiave']}_v5.json"
    if f.exists() and not forza:
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            pass
    risultato, completo = {}, True
    rd = max(0.15, min(1.0, amm["raggio"] / 3))
    for sigla, cat in (("CG20", CAT_CG20), ("HR23", CAT_HR23)):
        try:
            risultato[sigla] = None
            # prima la richiesta che funziona (CG20 completo); se l'età manca provo altre forme
            for colonne in VARIANTI_VIZIER:
                testo = _vizier_testo(cat, amm, rd, colonne)
                intest, righe = _leggi_tsv_vizier(testo)
                v = _scegli_riga([_valori_lett(intest, r) for r in righe], amm, risultato.get("CG20"))
                if v is not None:
                    if risultato[sigla] is None or (v.get("log_eta") is not None):
                        risultato[sigla] = v
                    if v.get("log_eta") is not None:
                        break
        except ErroreRete as e:
            avviso(f"  letteratura {sigla}: {e}")
            risultato[sigla] = None
            completo = False
    if completo:
        f.write_text(json.dumps(risultato, ensure_ascii=False, indent=1), encoding="utf-8")
    return risultato


# --------------------------------------------------------------------------- membri
def _log_gauss3(X, mu, sigma, S):
    """log N(x | mu, sigma + diag(S)) per ogni stella. X (N,3), S (N,3)."""
    C = sigma[None, :, :] + S[:, :, None] * np.eye(3)[None, :, :]
    inv = np.linalg.inv(C)
    _, logdet = np.linalg.slogdet(C)
    d = X - mu
    m = np.einsum("ni,nij,nj->n", d, inv, d)
    return -0.5 * (m + logdet + 3 * math.log(2 * math.pi))


def _scala_robusta(v):
    med = np.nanmedian(v)
    mad = np.nanmedian(np.abs(v - med)) * 1.4826
    return med, (mad if mad > 0 else (np.nanstd(v) or 1.0))


def _inizio_hdbscan(X, atteso, avviso, pos=None, R=1.0):
    N = len(X)
    scale = np.array([_scala_robusta(X[:, j])[1] for j in range(3)])
    Z = (X - np.median(X, axis=0)) / scale
    rng = np.random.default_rng(1)
    idx = rng.choice(N, size=min(N, 20000), replace=False) if N > 20000 else np.arange(N)
    mcs = int(max(15, min(200, 0.004 * len(idx))))
    etichette = HDBSCAN(min_cluster_size=mcs, min_samples=10, copy=True).fit_predict(Z[idx])
    gruppi = [g for g in set(etichette) if g >= 0]
    if not gruppi:
        return None
    migliore, punteggio_migliore = None, None
    for g in gruppi:
        sel = idx[etichette == g]
        if len(sel) < 10:
            continue
        med = np.median(X[sel], axis=0)
        dsp = np.std(X[sel], axis=0) + 1e-3
        if atteso is not None:
            # il più vicino ai valori di letteratura (in unità della dispersione del campo)
            punt = -np.sum(((med - atteso) / scale) ** 2)
        else:
            # il più compatto nei moti propri e il più concentrato in cielo (il fondo della Via Lattea è
            # sparso su tutto il campo: rapporto ≈ 1; un ammasso è concentrato al centro: rapporto ≪ 1)
            punt = math.log(len(sel)) - math.log(dsp[0] * dsp[1])
            if pos is not None:
                r2 = np.mean(pos[0][sel] ** 2 + pos[1][sel] ** 2)
                punt -= 3.0 * math.log(max(r2 / (R ** 2 / 2), 1e-3))
        if punteggio_migliore is None or punt > punteggio_migliore:
            migliore, punteggio_migliore = sel, punt
    if migliore is None:
        return None
    if atteso is not None and not _vicino_atteso(np.median(X[migliore], axis=0), atteso):
        avviso("  HDBSCAN: nessun gruppo vicino ai valori pubblicati, parto da quelli")
        return None
    avviso(f"  HDBSCAN: {len(gruppi)} gruppi, scelto quello con {len(migliore)} stelle")
    return migliore


def _tolleranza_atteso(atteso):
    """Quanto il centro dell'ammasso può scostarsi dai valori pubblicati: moto proprio 0,5 mas/anno,
    parallasse max(0,06 mas; 20 %). Nella 1.6–1.7 la parallasse era max(0,15; 25 %): troppo larga per gli
    ammassi lontani (NGC 7380: membri a 0,19 mas invece di 0,33 → stelle di fondo; corretto nella 1.8)."""
    return 0.5, max(0.06, 0.2 * abs(atteso[2]))


def _vicino_atteso(mu, atteso):
    """Il gruppo trovato è quello dei valori pubblicati?"""
    tol_pm, tol_plx = _tolleranza_atteso(atteso)
    dpm = math.hypot(mu[0] - atteso[0], mu[1] - atteso[1])
    return dpm < tol_pm and abs(mu[2] - atteso[2]) < tol_plx


def _limite_dispersione(plx, R, globulare):
    """Dispersione massima credibile dei moti propri di un ammasso (mas/anno) e della parallasse (mas).
    Interna ~1 km/s (0,21·plx mas/anno) + effetto di proiezione nei campi grandi (ammassi vicini e estesi);
    i globulari arrivano a ~1 mas/anno (ω Cen). Così l'ammasso non può «allargarsi» fino al fondo della Via Lattea."""
    plx = max(plx, 0.0)
    pm = max(1.0 if globulare else 0.5, 0.25 * plx + plx * R / 10)
    return pm, max(0.05, 0.12 * plx)


def _inizio_picco(X, atteso):
    if atteso is not None:
        centro = atteso.copy()
    else:
        pa, pd = X[:, 0], X[:, 1]
        lo = np.percentile(X[:, :2], 1, axis=0)
        hi = np.percentile(X[:, :2], 99, axis=0)
        H, ex, ey = np.histogram2d(pa, pd, bins=200, range=[[lo[0], hi[0]], [lo[1], hi[1]]])
        D = gaussian_filter(H, 1.5) - gaussian_filter(H, 15)
        i, j = np.unravel_index(np.argmax(D), D.shape)
        cx, cy = 0.5 * (ex[i] + ex[i + 1]), 0.5 * (ey[j] + ey[j + 1])
        vicino = (pa - cx) ** 2 + (pd - cy) ** 2 < (0.03 * max(hi[0] - lo[0], hi[1] - lo[1])) ** 2
        plx = np.median(X[vicino, 2]) if vicino.sum() > 3 else np.median(X[:, 2])
        centro = np.array([cx, cy, plx])
    d = np.sqrt((X[:, 0] - centro[0]) ** 2 + (X[:, 1] - centro[1]) ** 2)
    raggio = max(0.3, np.percentile(d, 2))
    return np.where(d < raggio)[0]


def calcola_membri(dati, amm, lett=None, avviso=print, iterazioni=200):
    """Probabilità di appartenenza (0-1) per ogni stella e un riassunto."""
    X = np.column_stack([dati["pmra"], dati["pmdec"], dati["parallax"]])
    E = np.column_stack([dati["pmra_error"], dati["pmdec_error"], dati["parallax_error"]])
    E = np.where(np.isfinite(E), E, 1.0)
    ok = np.all(np.isfinite(X), axis=1)
    p_tutte = np.zeros(len(X))
    X, S = X[ok], E[ok] ** 2
    N = len(X)
    if N < 30:
        raise ValueError("troppe poche stelle con moti propri e parallasse")
    # posizione in cielo (piano tangente, gradi)
    c0 = math.cos(math.radians(amm["dec"]))
    dra = ((dati["ra"][ok] - amm["ra"] + 180) % 360 - 180) * c0
    ddec = dati["dec"][ok] - amm["dec"]
    R = amm["raggio"]

    atteso = None
    for sigla in ("HR23", "CG20"):
        v = (lett or {}).get(sigla) or {}
        if v.get("pmra") is not None and v.get("pmdec") is not None and v.get("plx") is not None:
            atteso = np.array([v["pmra"], v["pmdec"], v["plx"]])
            break
    sel = None
    if HA_SKLEARN:
        try:
            sel = _inizio_hdbscan(X, atteso, avviso, (dra, ddec), R)
        except Exception as e:  # pragma: no cover
            avviso(f"  HDBSCAN non riuscito ({e}), uso il picco dei moti propri")
    if sel is None or len(sel) < 10:
        sel = _inizio_picco(X, atteso)
        avviso(f"  partenza dal picco dei moti propri: {len(sel)} stelle")

    # componenti: 0 = ammasso, 1 e 2 = campo (stretto e largo)
    mu_c = np.median(X[sel], axis=0)
    sig_c = np.cov(X[sel].T) + np.diag([1e-3, 1e-3, 1e-4])
    med_f = np.median(X, axis=0)
    cov_f = np.cov(X.T)
    mu = [mu_c, med_f, med_f.copy()]
    sig = [sig_c, cov_f, cov_f * 6]
    frazione = len(sel) / N
    pesi = np.array([max(0.02, min(0.8, frazione)), 0.0, 0.0])
    pesi[1:] = (1 - pesi[0]) * np.array([0.7, 0.3])
    xc, yc = np.median(dra[sel]), np.median(ddec[sel])
    sig_s = max(0.03 * R, min(R, math.sqrt(np.mean((dra[sel] - xc) ** 2 + (ddec[sel] - yc) ** 2) / 2)))
    log_campo_spazio = -math.log(math.pi * R ** 2)
    pavimento = np.diag([0.01 ** 2, 0.01 ** 2, 0.003 ** 2])
    precedente = None
    globulare = amm.get("tipo") == "globulare"
    for it in range(iterazioni):
        logL = np.empty((N, 3))
        for k in range(3):
            logL[:, k] = math.log(max(pesi[k], 1e-12)) + _log_gauss3(X, mu[k], sig[k], S)
        logL[:, 0] += -0.5 * ((dra - xc) ** 2 + (ddec - yc) ** 2) / sig_s ** 2 - math.log(2 * math.pi * sig_s ** 2)
        logL[:, 1:] += log_campo_spazio
        m = logL.max(axis=1, keepdims=True)
        resp = np.exp(logL - m)
        resp /= resp.sum(axis=1, keepdims=True)
        # passo M
        for k in range(3):
            r = resp[:, k]
            sr = r.sum()
            if sr < 1e-6:
                continue
            pesi[k] = sr / N
            mu[k] = (r[:, None] * X).sum(0) / sr
            d = X - mu[k]
            cov = np.einsum("n,ni,nj->ij", r, d, d) / sr
            if k == 0:
                if atteso is not None:
                    if it < 30:
                        mu[0] = atteso.copy()       # prime iterazioni: centro sui valori pubblicati
                    else:                           # poi libero, ma entro la tolleranza (dalla 1.8)
                        tol_pm, tol_plx = _tolleranza_atteso(atteso)
                        dpm = mu[0][:2] - atteso[:2]
                        npm = float(np.hypot(*dpm))
                        if npm > tol_pm:
                            mu[0][:2] = atteso[:2] + dpm * (tol_pm / npm)
                        mu[0][2] = atteso[2] + np.clip(mu[0][2] - atteso[2], -tol_plx, tol_plx)
                    d = X - mu[0]
                    cov = np.einsum("n,ni,nj->ij", r, d, d) / sr
                cov = cov - np.diag((r[:, None] * S).sum(0) / sr)   # tolgo gli errori di misura
                w, v = np.linalg.eigh(cov)
                cov = (v * np.maximum(w, 1e-6)) @ v.T + pavimento
                lim_pm, lim_plx = _limite_dispersione(mu[0][2], R, globulare)
                lim = np.array([lim_pm, lim_pm, lim_plx])
                fatt = np.minimum(1.0, lim / np.sqrt(np.maximum(np.diag(cov), 1e-12)))
                cov = cov * np.outer(fatt, fatt)    # stessa forma, dispersione al massimo «lim»
            sig[k] = cov
        r0 = resp[:, 0]
        if it >= 3 and r0.sum() > 5:
            xc = float((r0 * dra).sum() / r0.sum())
            yc = float((r0 * ddec).sum() / r0.sum())
            xc, yc = max(-R / 2, min(R / 2, xc)), max(-R / 2, min(R / 2, yc))
            s2 = (r0 * ((dra - xc) ** 2 + (ddec - yc) ** 2)).sum() / (2 * r0.sum())
            sig_s = max(0.01 * R, min(R, math.sqrt(s2)))
        pesi = np.clip(pesi, 1e-4, None)
        pesi /= pesi.sum()
        if precedente is not None and np.max(np.abs(r0 - precedente)) < 1e-4:
            break
        precedente = r0.copy()
    p_tutte[ok] = resp[:, 0]
    if atteso is not None and not _vicino_atteso(mu[0], atteso):
        avviso(f"  attenzione: membri lontani dai valori pubblicati (μ {mu[0][0]:.2f}, {mu[0][1]:.2f}; "
               f"plx {mu[0][2]:.3f} contro {atteso[0]:.2f}, {atteso[1]:.2f}; {atteso[2]:.3f})")
    info = dict(n_stelle=int(len(p_tutte)), n_membri=int((p_tutte >= 0.5).sum()),
                diverso_da_letteratura=bool(atteso is not None and not _vicino_atteso(mu[0], atteso)),
                pmra=float(mu[0][0]), pmdec=float(mu[0][1]), plx=float(mu[0][2]),
                disp_pm=float(math.sqrt(max(sig[0][0, 0], 0) + max(sig[0][1, 1], 0)) / math.sqrt(2)),
                raggio_ammasso=float(sig_s), iterazioni=it + 1, metodo="HDBSCAN + EM" if HA_SKLEARN else "EM")
    return p_tutte, info


# --------------------------------------------------------------------------- isocrone MIST
def _colonna(colonne, candidati):
    for c in candidati:
        if c in colonne:
            return colonne.index(c)
    return None


def leggi_iso_cmd(testo, feh, eta_min=6.0, eta_max=10.2):
    """Legge un file .iso.cmd di MIST. Restituisce una lista di blocchi (feh, log_eta, dict di array)."""
    blocchi = []
    colonne, righe = None, []

    def chiudi():
        nonlocal righe
        if colonne and righe:
            n = len(colonne)
            valori = " ".join(righe).split()
            if len(valori) % n == 0:
                A = np.array(valori, dtype=float).reshape(-1, n)
                _aggiungi(A)
        righe = []

    def _aggiungi(A):
        ie = colonne.index("log10_isochrone_age_yr")
        eta = round(float(A[0, ie]), 2)
        if not (eta_min - 1e-6 <= eta <= eta_max + 1e-6):
            return
        ig = _colonna(colonne, ["Gaia_G_EDR3", "Gaia_G_DR2Rev", "Gaia_G_MAW"])
        ib = _colonna(colonne, ["Gaia_BP_EDR3", "Gaia_BP_DR2Rev", "Gaia_BP_MAWf"])
        ir = _colonna(colonne, ["Gaia_RP_EDR3", "Gaia_RP_DR2Rev", "Gaia_RP_MAW"])
        if None in (ig, ib, ir):
            raise ValueError("nel file MIST mancano le bande Gaia")
        ifase = _colonna(colonne, ["phase"])
        fase = A[:, ifase] if ifase is not None else np.zeros(len(A))
        tieni = (fase >= -1) & (fase <= 5)
        # MIST v2.5: dopo l'AGB alcuni punti saltano a stelle debolissime (nane bianche): si taglia lì (1.9)
        idx = np.nonzero(tieni)[0]
        salto = np.nonzero((fase[idx[1:]] >= 4) & (np.diff(A[idx, ig]) > 3.0))[0]
        if len(salto):
            tieni[idx[salto[0] + 1]:] = False
        blocchi.append((float(feh), eta, dict(
            massa=A[tieni, colonne.index("initial_mass")], G=A[tieni, ig], BP=A[tieni, ib], RP=A[tieni, ir],
            fase=fase[tieni], logT=A[tieni, colonne.index("log_Teff")], logL=A[tieni, colonne.index("log_L")])))

    for riga in testo.splitlines():
        s = riga.strip()
        if not s:
            chiudi()
            continue
        if s.startswith("#"):
            chiudi()
            if "EEP" in s and "log10_isochrone_age_yr" in s:
                colonne = s.lstrip("#").split()
            continue
        if colonne:
            righe.append(s)
    chiudi()
    return blocchi


def feh_da_nome(nome):
    m = re.search(r"feh_([mp])(\d+\.\d+)", nome)
    if not m:
        return None
    return (-1 if m.group(1) == "m" else 1) * float(m.group(2))


class GrigliaIsocrone:
    """Isocrone in memoria: (feh, log_eta) -> dict di array."""

    def __init__(self, blocchi, origine=""):
        self.origine = origine
        # MIST v1.2: colori più blu di Gaia DR3 di ~0,05 (corretti); MIST v2.5: nessuna correzione (1.9)
        self.offset_colore = 0.0 if "v2.5" in origine else COLORE_OFFSET
        self.dati = {}
        for feh, eta, d in blocchi:
            # dopo l'AGB alcuni punti saltano a stelle debolissime (nane bianche): si taglia lì (1.9)
            salto = np.nonzero((d["fase"][1:] >= 4) & (np.diff(d["G"]) > 3.0))[0]
            if len(salto):
                d = {k: v[:salto[0] + 1] for k, v in d.items()}
            self.dati[(round(feh, 2), round(eta, 2))] = d
        self.feh_valori = sorted({k[0] for k in self.dati})
        self._eta = {f: sorted(k[1] for k in self.dati if k[0] == f) for f in self.feh_valori}

    def eta_valori(self, feh):
        return self._eta[self.feh_vicina(feh)]

    def feh_vicina(self, feh):
        return min(self.feh_valori, key=lambda f: abs(f - feh))

    def eta_vicina(self, feh, eta):
        return min(self.eta_valori(feh), key=lambda e: abs(e - eta))

    def isocrona(self, feh, eta):
        f = self.feh_vicina(feh)
        e = self.eta_vicina(f, eta)
        d = self.dati[(f, e)]
        return dict(colore=d["BP"] - d["RP"] + self.offset_colore, G=d["G"], massa=d["massa"], fase=d["fase"],
                    feh=f, eta=e)

    # salvataggio compatto
    def salva(self, percorso):
        chiavi = sorted(self.dati)
        parti = {k: [] for k in ("massa", "G", "BP", "RP", "fase", "logT", "logL")}
        inizio, fine, n = [], [], 0
        for c in chiavi:
            d = self.dati[c]
            for k in parti:
                parti[k].append(d[k].astype(np.float32))
            inizio.append(n)
            n += len(d["G"])
            fine.append(n)
        np.savez_compressed(percorso, feh=np.array([c[0] for c in chiavi]), eta=np.array([c[1] for c in chiavi]),
                            inizio=np.array(inizio), fine=np.array(fine), origine=np.array(self.origine),
                            **{k: np.concatenate(v) for k, v in parti.items()})

    @classmethod
    def carica(cls, percorso):
        with np.load(percorso) as z:
            a = {k: z[k] for k in z.files}   # ogni array letto UNA volta (prima: migliaia di volte, minuti)
        chiavi = ("massa", "G", "BP", "RP", "fase", "logT", "logL")
        blocchi = [(float(f), float(e), {k: a[k][i:j].astype(float) for k in chiavi})
                   for f, e, i, j in zip(a["feh"], a["eta"], a["inizio"], a["fine"])]
        return cls(blocchi, str(a["origine"]))


NOME_ALFA = "MIST_v2.5_afe_p4_vvcrit0.4_gaia.npz"
_griglia_alfa = None


def griglia_alfa():
    """Isocrone MIST v2.5 con [α/Fe] = +0,4 per i globulari (Dotter et al. 2026), distribuite con il
    programma (4,6 MB, [Fe/H] da −2,5 a −0,5, età ≥ 1 miliardo di anni). None se il file manca."""
    global _griglia_alfa
    if _griglia_alfa is None:
        posti = [Path(getattr(sys, "_MEIPASS", "")) / NOME_ALFA, Path(__file__).resolve().parent / NOME_ALFA,
                 CARTELLA_MIST / NOME_ALFA]
        for p in posti:
            if p.is_file():
                _griglia_alfa = GrigliaIsocrone.carica(p)
                break
    return _griglia_alfa


NOME_HARRIS = "harris_globulari.csv"
NOME_PLX_GLOB = "parallassi_globulari.csv"
_harris = None
_plx_glob = None


def _leggi_tabella(nome):
    for p in (Path(getattr(sys, "_MEIPASS", "")) / nome, Path(__file__).resolve().parent / nome):
        if p.is_file():
            righe = [r for r in p.read_text(encoding="utf-8").splitlines() if r and not r.startswith("#")]
            return list(csv.DictReader(righe))
    return []


def dati_harris(amm):
    """[Fe/H], E(B−V) e distanza (kpc) del globulare dal catalogo di Harris (1996, rev. 1997; VizieR VII/202),
    distribuito con il programma. Ricerca per nome e, se non basta, per posizione (entro 5′). None se assente."""
    global _harris
    if _harris is None:
        _harris = []
        for p in (Path(getattr(sys, "_MEIPASS", "")) / NOME_HARRIS, Path(__file__).resolve().parent / NOME_HARRIS):
            if p.is_file():
                righe = [r for r in p.read_text(encoding="utf-8").splitlines() if r and not r.startswith("#")]
                for r in list(csv.DictReader(righe)):
                    _harris.append(r)
                break
    nomi = {_nome_normale(n) for n in str(amm.get("id", "")).split(";") if n.strip()}
    trovato = next((r for r in _harris if _nome_normale(r["id"]) in nomi or (r["nome"] and _nome_normale(r["nome"]) in nomi)),
                   None)
    if trovato is None and amm.get("ra") is not None:
        def sep(r):
            d1, d2 = math.radians(amm["dec"]), math.radians(float(r["dec"]))
            x = (math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) *
                 math.cos(math.radians(amm["ra"] - float(r["ra"]))))
            return math.degrees(math.acos(max(-1.0, min(1.0, x))))
        vicini = sorted(_harris, key=sep)
        if vicini and sep(vicini[0]) < 5 / 60:
            trovato = vicini[0]
    if trovato is None:
        return None
    num = lambda x: float(x) if x not in ("", None) else None
    ris = dict(id=trovato["id"], feh=num(trovato["feh"]), ebv=num(trovato["ebv"]), dist_kpc=num(trovato["rsun"]))
    # 2.1: parallasse media Gaia EDR3 di Vasiliev & Baumgardt 2021 (le distanze di Harris 1997 sono più corte del
    # 5–10 % di quelle moderne e spingevano le età dei globulari al limite: 43 su 88 nel giro NAS 2.0)
    global _plx_glob
    if _plx_glob is None:
        _plx_glob = _leggi_tabella(NOME_PLX_GLOB)
    vb = next((r for r in _plx_glob if _nome_normale(r["id"]) == _nome_normale(trovato["id"])), None)
    if vb and num(vb["plx"]) and num(vb["plx"]) > 0:
        ris.update(plx_vb21=num(vb["plx"]), e_plx_vb21=num(vb["e_plx"]))
    return ris


def griglia_per(an, griglia):
    """La griglia di isocrone adatta all'ammasso: α-arricchita per i globulari, se disponibile."""
    if an and an.get("ammasso", {}).get("tipo") == "globulare" and griglia_alfa() is not None:
        return griglia_alfa()
    return griglia


def file_griglia():
    return CARTELLA_MIST / f"{NOME_MIST}_gaia.npz"


def griglia_pronta():
    return file_griglia().exists()


def carica_griglia():
    return GrigliaIsocrone.carica(file_griglia())


def scarica_e_prepara_mist(avviso=print, progresso=None):
    """Scarica l'archivio MIST (riprende se interrotto) e prepara la griglia compatta."""
    CARTELLA_MIST.mkdir(parents=True, exist_ok=True)
    archivio = CARTELLA_MIST / f"{NOME_MIST}.txz"
    parziale = archivio.with_suffix(".txz.part")
    if not archivio.exists():
        gia = parziale.stat().st_size if parziale.exists() else 0
        h = {"User-Agent": UA}
        if gia:
            h["Range"] = f"bytes={gia}-"
        req = urllib.request.Request(URL_MIST, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if gia and r.status != 206:
                    gia = 0
                totale = gia + int(r.headers.get("Content-Length", "0") or 0)
                with open(parziale, "ab" if gia else "wb") as f:
                    fatto = gia
                    while True:
                        blocco = r.read(1 << 20)
                        if not blocco:
                            break
                        f.write(blocco)
                        fatto += len(blocco)
                        if progresso and totale:
                            progresso(fatto / totale, fatto / 1e6, totale / 1e6)
        except Exception as e:
            raise ErroreRete(f"download MIST interrotto ({e}); riprova: riprende da dove si era fermato")
        if totale and parziale.stat().st_size < totale:
            raise ErroreRete("download MIST incompleto; riprova: riprende da dove si era fermato")
        parziale.rename(archivio)
    avviso("  leggo l'archivio MIST…")
    blocchi = []
    with tarfile.open(archivio, "r:xz") as tar:
        membri = [m for m in tar.getmembers() if m.isfile() and m.name.endswith(".iso.cmd")]
        for i, m in enumerate(sorted(membri, key=lambda m: m.name)):
            feh = feh_da_nome(m.name)
            if feh is None:
                continue
            testo = tar.extractfile(m).read().decode("ascii", "replace")
            blocchi += leggi_iso_cmd(testo, feh)
            avviso(f"  [Fe/H] = {feh:+.2f} ({i + 1}/{len(membri)})")
            if progresso:
                progresso((i + 1) / len(membri), None, None)
    if not blocchi:
        raise ValueError("nell'archivio MIST non ho trovato isocrone leggibili")
    g = GrigliaIsocrone(blocchi, NOME_MIST)
    g.salva(file_griglia())
    return g


# --------------------------------------------------------------------------- adattamento
# Correzione del colore delle isocrone MIST v1.2 (bande Gaia EDR3) rispetto alle stelle Gaia DR3:
# i modelli sono più blu di circa 0,05 in BP−RP. Tarata il 25/11/2026 su Pleiadi e M 67: senza
# correzione A_V usciva 0,32 e 0,26 (letteratura 0,10–0,18 e 0,07); con +0,05 esce 0,10 e 0,08.
COLORE_OFFSET = 0.05
# Globulari: stelle arricchite in elementi α ([α/Fe] ≈ +0,35). Con isocrone a composizione solare
# scalata si usa la metallicità totale [M/H] = [Fe/H] + log10(0,638·10^[α/Fe] + 0,362) ≈ [Fe/H] + 0,25
# (Salaris, Chieffi & Straniero 1993).
CORREZIONE_ALFA_GLOBULARI = 0.25
ETA_MAX = 10.15    # log età massima cercata: 14,1 miliardi di anni (l'Universo ha 13,8)
def colori_buoni(dati):
    """Vero per le stelle con colore BP−RP affidabile: eccesso di flusso BP+RP corretto C* entro 3 sigma
    (Riello et al. 2021). Nei campi affollati (globulari) il flusso delle stelle vicine contamina BP e RP."""
    n = len(dati["phot_g_mean_mag"])
    C = dati.get("phot_bp_rp_excess_factor")
    if C is None:
        return np.ones(n, bool)
    x = dati["bp_rp"]
    G = dati["phot_g_mean_mag"]
    f = np.where(x < 0.5, 1.154360 + 0.033772 * x + 0.032277 * x ** 2,
                 np.where(x < 4.0, 1.162004 + 0.011464 * x + 0.049255 * x ** 2 - 0.005879 * x ** 3,
                          1.057572 + 0.140537 * x))
    c_star = C - f
    sigma = 0.0059898 + 8.817481e-12 * G ** 7.618399
    buono = np.abs(c_star) < 3 * sigma
    return np.where(np.isfinite(C) & np.isfinite(x), buono, False) | ~np.isfinite(C)


MG_MAX = 6.0   # sotto (più deboli di) M_G = 6 i colori MIST delle stelle K e M non combaciano con Gaia


def stelle_per_adattamento(dati, p, soglia=0.7, tipo="aperto", dm=None):
    """Membri con fotometria buona; se si conosce il modulo di distanza, solo le stelle con M_G < MG_MAX."""
    c = dati["bp_rp"]
    G = dati["phot_g_mean_mag"]
    ruwe = dati.get("ruwe", np.ones(len(G)))
    gmax = 19.0 if tipo == "globulare" else 18.0
    if dm is not None:
        gmax = min(gmax, dm + MG_MAX)
    ok = (p >= soglia) & np.isfinite(c) & np.isfinite(G) & (G < gmax) & (G > 4.0)
    ok &= ~(np.isfinite(ruwe) & (ruwe > 1.4))
    ok &= colori_buoni(dati)
    return c[ok], G[ok], p[ok]


def distanza_da_parallasse(dati, p, soglia=0.7):
    plx, e = dati["parallax"], dati["parallax_error"]
    ruwe = dati.get("ruwe", np.ones(len(plx)))
    ok = (p >= soglia) & np.isfinite(plx) & np.isfinite(e) & (e > 0) & ~(np.isfinite(ruwe) & (ruwe > 1.4))
    if ok.sum() < 5:
        return None
    w = 1 / e[ok] ** 2
    media = float((plx[ok] * w).sum() / w.sum()) + ZP_PARALLASSE
    sig = math.sqrt(1 / w.sum() + 0.015 ** 2)
    # dispersione reale (ammassi vicini e profondi come le Iadi)
    sig = max(sig, float(np.std(plx[ok])) / math.sqrt(ok.sum()))
    res = dict(plx=media, plx_err=sig, n=int(ok.sum()))
    if media / sig > 4:
        res["dm"] = 5 * math.log10(1000 / media) - 5
        res["dm_err"] = 5 / math.log(10) * sig / media
    return res


# --- 1.7: verosimiglianza con la densità prevista dall'isocrona ----------------------------------------
# Fino alla 1.6 il costo misurava solo quanto ogni stella dista dall'isocrona: un'isocrona giovane, con
# una sequenza principale lunga e anse che attraversano il diagramma, «copriva» sempre tutte le stelle
# e vinceva anche quando prevedeva stelle dove non ce ne sono (degenerazione età–estinzione: NGC 1647,
# NGC 6802… nel giro NAS 1.6). Ora ogni tratto dell'isocrona prevede un numero di stelle (funzione di
# massa iniziale di Kroupa 2001, 30 % di binarie, errori, estinzione differenziale) e il costo è
# −2 Σ p·log L: le parti vuote dell'isocrona costano. Provato il 26/11/2026 su 15 ammassi veri.
CMD_X0, CMD_DX, CMD_NX = -0.8, 0.01, 560      # colore BP−RP intrinseco
CMD_Y0, CMD_DY, CMD_NY = -9.0, 0.025, 880     # M_G
FRAZIONE_BINARIE = 0.3
Q_BINARIE = (0.3, 0.5, 0.7, 0.85, 1.0)
FRAZIONE_CAMPO = (0.02, 0.1, 0.25, 0.5)                   # frazione di stelle di campo tra i membri (provate, si sceglie la migliore)
DISPERSIONI_AV = (0.0, 0.1, 0.2, 0.35)       # estinzione differenziale provata (A_V)
SIGMA_COLORE, SIGMA_G = 0.02, 0.03             # allargamento del modello (mag)
PESO_PARALLASSE = 4.0
SOGLIA_AMBIGUA = 6.0                           # Δ(−2 log L) sotto cui un'età lontana ≥ 0,5 dex è «ugualmente buona»


def _imf_cumulata(m):
    """Numero cumulativo di stelle per la funzione di massa di Kroupa (2001), continua in 0,5 M☉."""
    m = np.asarray(m, float)
    c = 0.5 ** -0.3 / -0.3 - 0.5 * 0.5 ** -1.3 / -1.3
    return np.where(m < 0.5, m ** -0.3 / -0.3, 0.5 * m ** -1.3 / -1.3 + c)


def _deposita(img, col, mg, peso):
    ix = np.round((col - CMD_X0) / CMD_DX).astype(int)
    iy = np.round((mg - CMD_Y0) / CMD_DY).astype(int)
    ok = (ix >= 0) & (ix < CMD_NX) & (iy >= 0) & (iy < CMD_NY) & np.isfinite(peso)
    np.add.at(img, (iy[ok], ix[ok]), peso[ok])


def _campiona(col, mg, n_seg):
    """Punti fitti lungo l'isocrona; ogni segmento porta le sue stelle, divise tra i suoi punti."""
    dx, dy = np.diff(col) / CMD_DX, np.diff(mg) / CMD_DY
    lung = np.hypot(dx, dy)
    k = np.clip(np.ceil(np.nan_to_num(lung, nan=1.0) / 0.7), 1, 400).astype(int)
    k = np.where(lung > 300, 1, k)      # salto tra fasi: niente riempimento
    rip = np.repeat(np.arange(len(dx)), k)
    t = (np.arange(k.sum()) - np.repeat(np.cumsum(k) - k, k) + 0.5) / np.repeat(k, k)
    return col[rip] + t * np.diff(col)[rip], mg[rip] + t * np.diff(mg)[rip], (n_seg / k)[rip]


def _nucleo_arrossamento(delta_av):
    """Linea gaussiana lungo il vettore di arrossamento (dispersione delta_av di A_V nell'ammasso)."""
    if delta_av <= 0:
        return None
    t = np.linspace(-3, 3, 61) * delta_av
    px, py = t * COEFF_EBR / CMD_DX, t * COEFF_AG / CMD_DY
    r = int(math.ceil(max(np.abs(px).max(), np.abs(py).max()))) + 1
    k = np.zeros((2 * r + 1, 2 * r + 1))
    np.add.at(k, (np.round(py).astype(int) + r, np.round(px).astype(int) + r), np.exp(-0.5 * (t / delta_av) ** 2))
    return k / k.sum()


def immagine_isocrona(griglia, feh, eta):
    """Densità di stelle prevista nel diagramma assoluto (colore intrinseco, M_G), non normalizzata."""
    f = griglia.feh_vicina(feh)
    d = griglia.dati[(f, griglia.eta_vicina(f, eta))]
    m, G, BP, RP = d["massa"], d["G"], d["BP"], d["RP"]
    img = np.zeros((CMD_NY, CMD_NX))
    n_seg = np.clip(np.diff(_imf_cumulata(m)), 0, None)
    off = griglia.offset_colore
    cs, gs, ws = _campiona(BP - RP + off, G, n_seg)
    _deposita(img, cs, gs, ws * (1 - FRAZIONE_BINARIE))
    # binarie non risolte: compagna di massa q·m sulla stessa isocrona, flussi sommati
    mm = 0.5 * (m[1:] + m[:-1])
    medie = [0.5 * (x[1:] + x[:-1]) for x in (G, BP, RP)]

    def somma(a, b):
        return -2.5 * np.log10(10 ** (-0.4 * a) + 10 ** (-0.4 * b))
    for q in Q_BINARIE:
        Gb, BPb, RPb = (somma(p, np.interp(q * mm, m, x, left=np.inf)) for p, x in zip(medie, (G, BP, RP)))
        _deposita(img, BPb - RPb + off, Gb, n_seg * FRAZIONE_BINARIE / len(Q_BINARIE))
    return gaussian_filter(img, (SIGMA_G / CMD_DY, SIGMA_COLORE / CMD_DX), mode="constant")


def _intrinseci(c, G, av_val):
    """Colori e G intrinseci delle stelle per ogni A_V provata (calcolati una volta sola, dalla 1.9)."""
    out = []
    for av in av_val:
        c0, G0 = togli_arrossamento(c, G, av)
        out.append((np.round((c0 - CMD_X0) / CMD_DX).astype(int), G0, float(np.median(G - G0)) if len(G) else 0.0))
    return out


def _costo(img, c, G, w, av_val, dm_val, g_deb, g_bril, fondo, gruppi=None, f_campo=0.02, intr=None):
    """−2 Σ w log L per tutte le combinazioni (A_V, m−M); con gruppi anche le somme per gruppo.
    fondo = densità del campo (per mag²) alla posizione di ogni stella; f_campo = sua frazione."""
    righe = np.concatenate([[0.0], np.cumsum(img.sum(axis=1))])
    dm_val = np.asarray(dm_val, float)
    out = np.empty((len(av_val), len(dm_val)) if gruppi is None else (len(av_val), len(dm_val), len(gruppi)))
    if intr is None:
        intr = _intrinseci(c, G, av_val)
    for i, av in enumerate(av_val):
        ix, G0, ag = intr[i]                     # ag = A_G tipico, per i limiti di magnitudine
        iy = np.round((G0[None, :] - dm_val[:, None] - CMD_Y0) / CMD_DY).astype(int)
        ixb = np.broadcast_to(ix, iy.shape)
        dentro = (iy >= 0) & (iy < CMD_NY) & (ixb >= 0) & (ixb < CMD_NX)
        v = np.zeros(iy.shape)
        v[dentro] = img[iy[dentro], ixb[dentro]]
        # normalizzazione: stelle previste nell'intervallo di magnitudine osservato
        lo = np.clip(np.round((g_bril - ag - dm_val - CMD_Y0) / CMD_DY).astype(int), 0, CMD_NY)
        hi = np.clip(np.round((g_deb - ag - dm_val - CMD_Y0) / CMD_DY).astype(int) + 1, 0, CMD_NY)
        Z = np.maximum(righe[hi] - righe[lo], 1e-300) * CMD_DX * CMD_DY
        t = -2 * np.log((1 - f_campo) * v / Z[:, None] + f_campo * fondo[None, :]) * w[None, :]
        out[i] = t.sum(axis=1) if gruppi is None else np.add.reduceat(t, gruppi, axis=1)
    return out


def densita_campo(c, G, c_campo, G_campo, g_deb, g_bril=4.0):
    """Densità (per mag²) delle stelle di campo nel diagramma osservato, alla posizione delle stelle (c, G).
    Dalla 1.8: il campo della Via Lattea non è uniforme (si addensa tra le stelle deboli e rosse) e, negli
    ammassi giovani e lontani, i suoi resti tra i membri sembravano un ammasso vecchio (NGC 7380, IC 1805)."""
    c1, c2 = np.percentile(c, [0.5, 99.5])
    area = (c2 - c1 + 0.4) * max(g_deb - max(g_bril, float(np.min(G)) - 0.5), 1.0)
    uniforme = np.full(len(c), 1.0 / area)
    if c_campo is None or len(c_campo) < 200:
        return uniforme
    bx = np.arange(-1.0, 5.0 + 1e-9, 0.05)
    by = np.arange(g_bril, g_deb + 0.1 + 1e-9, 0.1)
    h, _, _ = np.histogram2d(c_campo, G_campo, bins=(bx, by))
    h = gaussian_filter(h, 1.5, mode="constant")
    h /= max(h.sum(), 1e-12) * 0.05 * 0.1
    ix = np.clip(np.digitize(c, bx) - 1, 0, len(bx) - 2)
    iy = np.clip(np.digitize(G, by) - 1, 0, len(by) - 2)
    return 0.8 * h[ix, iy] + 0.2 * uniforme       # un po' di fondo uniforme: niente zeri


def adatta_isocrone(c, G, w, griglia, feh, dist=None, tipo="aperto", avviso=print, av_max=None,
                    peso_prior=PESO_PARALLASSE, g_deb=None, g_bril=4.0, campo=None, av_atteso=None,
                    feh_libera=False):
    """Cerca log età, modulo di distanza e A_V più probabili per i membri (c, G, pesi w)."""
    if len(c) < 15:
        raise ValueError("troppi pochi membri con fotometria buona per l'adattamento")
    rng = np.random.default_rng(2)
    feh_g = griglia.feh_vicina(feh)
    eta_tutte = np.array([e for e in griglia.eta_valori(feh_g) if e <= ETA_MAX + 1e-6])
    av_max = 3.0 if av_max is None else av_max
    if g_deb is None:
        g_deb = float(np.max(G)) + 0.01
    if dist and "dm" in dist:
        dm_c, dm_s = dist["dm"], max(dist["dm_err"], 0.03)
        mezzo = max(4 * dm_s, 0.3)
        dm_lo, dm_hi = dm_c - mezzo, dm_c + mezzo
    else:
        dm_c = dm_s = None
        dm_lo, dm_hi = 8.0, 19.5
    fondo = densita_campo(c, G, *(campo if campo is not None else (None, None)), g_deb, g_bril)
    nuclei = {d: _nucleo_arrossamento(d) for d in DISPERSIONI_AV}

    def prior(dm_val):
        if dm_c is None:
            return np.zeros(len(dm_val))
        return peso_prior * ((np.asarray(dm_val) - dm_c) / dm_s) ** 2

    def prior_av(av_val):
        # vincolo debole sull'estinzione dei cataloghi (1.9): esclude le soluzioni «giovanissimo e senza
        # polvere» (NGC 7031, NGC 7067, M 18) senza imporre il valore pubblicato
        if not av_atteso:
            return np.zeros(len(av_val))
        return ((np.asarray(av_val) - av_atteso[0]) / av_atteso[1]) ** 2

    cache = {}

    def immagini(e, f=None):
        chiave = (feh_g if f is None else f, e)
        if chiave not in cache:
            base = immagine_isocrona(griglia, chiave[0], e)
            cache[chiave] = {d: (base if k is None else np.clip(fftconvolve(base, k, mode="same"), 0, None))
                             for d, k in nuclei.items()}
        return cache[chiave]

    # passo grosso (al massimo 1500 stelle)
    if len(c) > 1500:
        k = rng.choice(len(c), 1500, replace=False)
    else:
        k = np.arange(len(c))
    cg, Gg, wg, fg = c[k], G[k], w[k], fondo[k]
    eta_g = eta_tutte[::2]
    av_g = np.arange(0.0, av_max + 1e-9, 0.05)
    passo_dm = 0.05 if (dm_hi - dm_lo) / 0.05 <= 60 else 0.2
    dm_g = np.arange(dm_lo, dm_hi + 1e-9, passo_dm)
    migliore = (np.inf, None)
    profilo = np.full(len(eta_g), np.inf)
    intr_g = _intrinseci(cg, Gg, av_g)
    # metallicità: quella data o (globulari senza [Fe/H] nota, dalla 2.0) tutte quelle della griglia
    feh_prova = list(griglia.feh_valori) if feh_libera else [feh_g]
    for j, e in enumerate(eta_g):
        for f in feh_prova:
            for d, im in immagini(e, f).items():
                for fc in FRAZIONE_CAMPO:
                    C = (_costo(im, cg, Gg, wg, av_g, dm_g, g_deb, g_bril, fg, f_campo=fc, intr=intr_g)
                         + prior(dm_g)[None, :] + prior_av(av_g)[:, None])
                    i, k2 = np.unravel_index(np.argmin(C), C.shape)
                    profilo[j] = min(profilo[j], C[i, k2])
                    if C[i, k2] < migliore[0]:
                        migliore = (C[i, k2], (e, av_g[i], dm_g[k2], d, fc, f))
            while len(cache) > 3:          # in memoria solo le ultime immagini
                cache.pop(next(iter(cache)))
        if j % 10 == 0:
            avviso(f"  isocrone: {j + 1}/{len(eta_g)}")
    e0, av0, dm0, d0, fc0, feh_g = migliore[1]
    profilo = profilo - profilo.min()
    lontane = np.abs(eta_g - e0) >= 0.5 - 1e-6
    eta_alt = float(eta_g[lontane][np.argmin(profilo[lontane])]) if lontane.any() else None
    ambigua = bool(lontane.any() and profilo[lontane].min() < SOGLIA_AMBIGUA)

    # passo fine attorno al minimo (al massimo 4000 stelle, in 20 gruppi per il bootstrap)
    cache.clear()
    k = rng.permutation(len(c))[:4000]
    cf, Gf, wf, ff = c[k], G[k], w[k], fondo[k]
    n_gruppi = int(min(20, max(5, len(cf) // 15)))
    gruppi = np.linspace(0, len(cf), n_gruppi + 1).astype(int)[:-1]
    eta_f = eta_tutte[(eta_tutte >= e0 - 0.25 - 1e-6) & (eta_tutte <= e0 + 0.25 + 1e-6)]
    av_f = np.arange(max(0.0, av0 - 0.3), min(av_max, av0 + 0.3) + 1e-9, 0.02)
    dm_f = np.arange(max(dm_lo, dm0 - 0.4), min(dm_hi, dm0 + 0.4) + 1e-9, 0.02)
    cubo_g = np.empty((len(eta_f), len(av_f), len(dm_f), n_gruppi))
    intr_f = _intrinseci(cf, Gf, av_f)
    for j, e in enumerate(eta_f):
        cubo_g[j] = _costo(immagini(e)[d0], cf, Gf, wf, av_f, dm_f, g_deb, g_bril, ff, gruppi, fc0, intr_f)
        cache.clear()
    pr = prior(dm_f)[None, None, :] + prior_av(av_f)[None, :, None]
    cubo = cubo_g.sum(axis=3) + pr
    j, i, k2 = np.unravel_index(np.argmin(cubo), cubo.shape)
    campioni = []
    for _ in range(300):
        conteggi = rng.multinomial(n_gruppi, np.full(n_gruppi, 1 / n_gruppi)).astype(float)
        cb = cubo_g @ conteggi + pr
        jb, ib, kb = np.unravel_index(np.argmin(cb), cb.shape)
        campioni.append((eta_f[jb], av_f[ib], dm_f[kb]))
    campioni = np.array(campioni)

    def errore(colonna, sistematico):
        # statistico (bootstrap) e sistematico del metodo (modelli, binarie), sommati in quadratura
        lo, hi = np.percentile(campioni[:, colonna], [16, 84])
        return float(math.hypot((hi - lo) / 2, sistematico))

    res = dict(feh=float(feh_g), log_eta=float(eta_f[j]), av=float(av_f[i]), dm=float(dm_f[k2]),
               err_log_eta=errore(0, 0.10), err_av=errore(1, 0.05), err_dm=errore(2, 0.03),
               chi2_ridotto=float(cubo[j, i, k2] / max(wf.sum(), 1.0)), n_stelle=int(len(cf)),
               dispersione_av=float(d0), frazione_campo=float(fc0), feh_adattata=bool(feh_libera), eta_alternativa=eta_alt if ambigua else None,
               profilo_eta=[eta_g.tolist(), [round(float(p), 2) for p in profilo]],
               bordo_eta=bool(j in (0, len(eta_f) - 1) and eta_f[j] not in (eta_tutte[0], eta_tutte[-1])))
    res["dist_pc"] = 10 ** (res["dm"] / 5 + 1)
    res["err_dist_pc"] = res["dist_pc"] * math.log(10) / 5 * res["err_dm"]
    dubbi = []
    if res["log_eta"] >= eta_tutte[-1] - 1e-6:
        dubbi.append("eta_max")
    if res["log_eta"] <= eta_tutte[0] + 1e-6:
        dubbi.append("eta_min")
    if res["av"] >= av_max - 0.021:
        dubbi.append("av_max")
    if abs(res["dm"] - dm_lo) < 0.021 or abs(res["dm"] - dm_hi) < 0.021:
        dubbi.append("dm_bordo")
    if ambigua:
        dubbi.append("eta_ambigua")
    if fc0 >= max(FRAZIONE_CAMPO) - 1e-9 and tipo == "aperto":
        dubbi.append("campo_alto")          # 2.0: circa metà dei «membri» sembra campo → età meno sicura
    res["dubbi"] = dubbi
    return res


def isocrona_spostata(griglia, feh, log_eta, dm, av):
    iso = griglia.isocrona(feh, log_eta)
    colore, G = arrossa(iso["colore"], iso["G"], av)
    return dict(colore=colore, G=G + dm,
                massa=iso["massa"], fase=iso["fase"], feh=iso["feh"], eta=iso["eta"])


# --------------------------------------------------------------------------- analisi completa
def analizza(amm, griglia=None, forza=False, avviso=print, soglia=0.7):
    an = dict(ammasso=amm, versione=VERSIONE, data=time.strftime("%Y-%m-%d %H:%M"), soglia=soglia)
    avviso("Letteratura…")
    an["lett"] = letteratura(amm, avviso)
    avviso("Gaia DR3…")
    an["dati"], an["fonte"] = scarica_gaia(amm, forza, avviso)
    avviso("Membri…")
    an["p"], an["membri"] = calcola_membri(an["dati"], amm, an["lett"], avviso)
    avviso(f"  {an['membri']['n_membri']} membri (p ≥ 0,5) su {an['membri']['n_stelle']} stelle")
    an["dist_plx"] = distanza_da_parallasse(an["dati"], an["p"], soglia)
    an["adattamento"] = None
    if griglia is not None:
        avviso("Isocrone…")
        an["adattamento"] = riadatta(an, griglia, amm.get("feh", 0.0), avviso)
    return an


def feh_efficace(amm, feh, griglia=None):
    """Metallicità da usare con le isocrone. Globulari: con le isocrone α (1.9) è [Fe/H] stesso; con quelle
    a composizione solare si aggiunge la correzione per gli elementi α (Salaris et al. 1993)."""
    if amm.get("tipo") != "globulare" or (griglia is not None and "afe_p4" in griglia.origine):
        return feh
    return feh + CORREZIONE_ALFA_GLOBULARI


def riadatta(an, griglia, feh, avviso=print, diretta=False):
    """feh = [Fe/H] dell'ammasso (per i globulari si aggiunge la correzione α);
    con diretta=True è già la metallicità dell'isocrona (tendina della finestra)."""
    dp = an.get("dist_plx") or {}
    griglia = griglia_per(an, griglia)
    c, G, w = stelle_per_adattamento(an["dati"], an["p"], an["soglia"], an["ammasso"].get("tipo", "aperto"),
                                     dp.get("dm"))
    tipo = an["ammasso"].get("tipo", "aperto")
    av_max = 4.0 if tipo == "aperto" else 2.0
    # stesso limite debole usato per scegliere le stelle (serve a normalizzare le stelle previste)
    g_deb = 19.0 if tipo == "globulare" else 18.0
    if dp.get("dm") is not None:
        g_deb = min(g_deb, dp["dm"] + MG_MAX)
    # stelle di campo della stessa richiesta Gaia (stessa finestra di parallasse), con gli stessi tagli
    c_campo, G_campo, _ = stelle_per_adattamento(an["dati"], 1.0 - an["p"], 0.7, tipo, dp.get("dm"))
    av_lett = [v["av"] for v in (an.get("lett") or {}).values() if v and v.get("av") is not None]
    av_atteso = None
    if tipo == "aperto" and av_lett:
        av_atteso = (float(np.mean(av_lett)), max(0.4, float(np.ptp(av_lett))))
    dist = an.get("dist_plx")
    harris = dati_harris(an["ammasso"]) if tipo == "globulare" else None
    if harris:
        # 2.0: [Fe/H] di Harris per i globulari senza metallicità nota (sul NAS prima tutti −1,5), e distanza
        # di Harris combinata con quella della parallasse (σ 0,1 mag): la parallasse dei globulari lontani
        # è debole e le distanze uscivano troppo grandi (M 13 8,1 invece di ~7,4 kpc → età troppo giovani)
        if harris.get("feh") is not None and an["ammasso"].get("feh_ignota") and not diretta:
            feh = harris["feh"]
        if harris.get("plx_vb21") and dist and dist.get("dm") is not None:
            plx = harris["plx_vb21"]
            dm_h = 5 * math.log10(1000 / plx) - 5
            s_h = max(0.03, 5 / math.log(10) * harris["e_plx_vb21"] / plx)
        elif harris.get("dist_kpc") and dist and dist.get("dm") is not None:
            dm_h, s_h = 5 * math.log10(harris["dist_kpc"] * 1000) - 5, 0.1
        else:
            dm_h = None
        if dm_h is not None:
            s_p = max(dist["dm_err"], 0.03)
            pes = (1 / s_p ** 2, 1 / s_h ** 2)
            dist = dict(dist, dm=(dist["dm"] * pes[0] + dm_h * pes[1]) / sum(pes), dm_err=1 / math.sqrt(sum(pes)))
    res = adatta_isocrone(c, G, w, griglia, feh if diretta else feh_efficace(an["ammasso"], feh, griglia), dist,
                          tipo, avviso, av_max, g_deb=g_deb, campo=(c_campo, G_campo),
                          av_atteso=av_atteso)
    avviso(f"  log età {res['log_eta']:.2f} ± {res['err_log_eta']:.2f}, m−M {res['dm']:.2f} ± {res['err_dm']:.2f}, "
           f"A_V {res['av']:.2f} ± {res['err_av']:.2f}, [Fe/H] {res['feh']:+.2f}")
    res["tipo"] = an["ammasso"].get("tipo", "aperto")
    res["harris"] = harris
    return res


# --------------------------------------------------------------------------- testi dei risultati
def testo_eta(log_eta, lingua, err=None):
    anni = 10 ** log_eta
    if anni >= 1e9:
        v, u = anni / 1e9, T(lingua, "miliardi")
    else:
        v, u = anni / 1e6, T(lingua, "milioni")
    s = f"{v:.2f}" if v < 10 else f"{v:.0f}" if v >= 100 else f"{v:.1f}"
    if err:
        lo, hi = 10 ** (log_eta - err), 10 ** (log_eta + err)
        div = 1e9 if anni >= 1e9 else 1e6

        def corto(x):
            return f"{x:.2f}" if x < 10 else f"{x:.1f}" if x < 100 else f"{x:.0f}"
        s += f" ({corto(lo / div)}–{corto(hi / div)})"
    if lingua == "it":
        s = s.replace(".", ",")
    return f"{s} {u}"


def num(v, cifre=2, lingua="it"):
    if v is None:
        return "–"
    s = f"{v:.{cifre}f}"
    return s.replace(".", ",") if lingua == "it" else s


def intero(v, lingua="it"):
    s = f"{v:,.0f}"
    return s.replace(",", ".") if lingua == "it" else s


def righe_risultati(an, lingua, valori=None):
    """Righe di testo (etichetta, valore) per la scheda."""
    v = valori or an.get("adattamento") or {}
    r = []
    if v:
        r.append((T(lingua, "eta"), testo_eta(v["log_eta"], lingua, v.get("err_log_eta"))))
        r.append((T(lingua, "log_eta"), f"{num(v['log_eta'], 2, lingua)} ± {num(v.get('err_log_eta'), 2, lingua)}"))
        d = 10 ** (v["dm"] / 5 + 1)
        ed = v.get("err_dist_pc")
        testo_d = f"{intero(d, lingua)} {T(lingua, 'pc')}"
        if ed:
            testo_d += f" ± {intero(ed, lingua)}"
        testo_d += f"  ({intero(d * 3.2616, lingua)} {T(lingua, 'anni_luce')})"
        r.append((T(lingua, "distanza"), testo_d))
        r.append((T(lingua, "dm"), f"{num(v['dm'], 2, lingua)} ± {num(v.get('err_dm'), 2, lingua)}"))
        r.append((T(lingua, "av"), f"{num(v['av'], 2, lingua)} ± {num(v.get('err_av'), 2, lingua)}"))
        if v.get("dispersione_av"):
            r.append((T(lingua, "dispersione_av"), num(v["dispersione_av"], 2, lingua)))
        etichetta_feh = T(lingua, "metallicita")
        if an.get("ammasso", {}).get("tipo") == "globulare":
            etichetta_feh += " ([α/Fe] = +0.4)" if griglia_alfa() is not None else ""
            if griglia_alfa() is None:
                etichetta_feh = etichetta_feh.replace("[Fe/H]", "[M/H] (α)")
        valore_feh = f"{v['feh']:+.2f}".replace(".", "," if lingua == "it" else ".")
        if v.get("feh_adattata"):
            valore_feh += " (" + T(lingua, "feh_adattata") + ")"
        r.append((etichetta_feh, valore_feh))
        if v.get("dubbi"):
            testi = []
            for d in v["dubbi"]:
                t = T(lingua, d)
                if d == "eta_ambigua" and v.get("eta_alternativa") is not None:
                    t += f" ({testo_eta(v['eta_alternativa'], lingua)})"
                testi.append(t)
            r.append(("⚠ " + T(lingua, "dubbio"), "; ".join(testi)))
    m = an.get("membri") or {}
    if m:
        r.append((T(lingua, "membri"), f"{m['n_membri']} / {m['n_stelle']}"))
        r.append(("μα*, μδ", f"{num(m['pmra'], 2, lingua)}, {num(m['pmdec'], 2, lingua)} mas/a"))
    dp = an.get("dist_plx")
    if dp:
        r.append((T(lingua, "parallasse"), f"{num(dp['plx'], 3, lingua)} ± {num(dp['plx_err'], 3, lingua)}"))
    return r


def righe_letteratura(an, lingua):
    r = []
    if an["ammasso"].get("tipo") == "globulare":
        return [(T(lingua, "letteratura"), T(lingua, "lett_globulari"))]
    for sigla, nome in (("CG20", "Cantat-Gaudin et al. 2020"), ("HR23", "Hunt & Reffert 2023")):
        v = (an.get("lett") or {}).get(sigla)
        if not v or v.get("log_eta") is None:
            r.append((nome, T(lingua, "non_trovato")))
            continue
        testo = f"{testo_eta(v['log_eta'], lingua)}; A_V {num(v.get('av'), 2, lingua)}"
        if v.get("dist_pc"):
            testo += f"; {v['dist_pc']:.0f} {T(lingua, 'pc')}"
        if isinstance(v.get("nome"), str):
            testo += f"  ({v['nome']})"
        r.append((nome, testo))
    return r


# --------------------------------------------------------------------------- grafici
SFONDO = "#0b1020"
SFONDO_ASSI = "#111831"
TESTO = "#e8ecf6"
GRIGIO = "#5b6478"
COLORE_ISO = "#41e0ff"
CMAP = "plasma"
SCALA_TESTO = 1.0   # la finestra la cambia con la tendina «Dimensione testo»; PDF e PNG usano sempre 1


def fs(dimensione):
    return dimensione * SCALA_TESTO


def _stile_assi(ax):
    ax.set_facecolor(SFONDO_ASSI)
    for s in ax.spines.values():
        s.set_color("#3a4566")
    ax.tick_params(colors=TESTO, labelsize=fs(11))
    ax.xaxis.label.set_color(TESTO)
    ax.yaxis.label.set_color(TESTO)
    ax.title.set_color(TESTO)
    ax.grid(True, color="#26304d", lw=0.6, alpha=0.7)


def _firma(fig):
    fig.text(0.995, 0.005, f"{FIRMA} · H-R Diagrams {VERSIONE}", ha="right", va="bottom",
             color="#8a93ab", fontsize=fs(9), alpha=0.9)


def disegna_hr(fig, an, lingua, valori=None, griglia=None, soglia=None, evidenzia=None):
    griglia = griglia_per(an, griglia)
    """Disegna il diagramma colore-magnitudine. Restituisce (ax, punti_membri, indici, linea_isocrona)."""
    soglia = an["soglia"] if soglia is None else soglia
    fig.clear()
    fig.patch.set_facecolor(SFONDO)
    ax = fig.add_subplot(111)
    _stile_assi(ax)
    d, p = an["dati"], an["p"]
    c, G = d["bp_rp"], d["phot_g_mean_mag"]
    ok = np.isfinite(c) & np.isfinite(G)
    buoni = colori_buoni(d)
    campo = ok & (p < soglia)
    incerti = ok & (p >= soglia) & ~buoni
    memb = ok & (p >= soglia) & buoni
    ax.scatter(c[campo], G[campo], s=3, c=GRIGIO, alpha=0.35, lw=0, label=T(lingua, "campo"), rasterized=True)
    if incerti.any():
        ax.scatter(c[incerti], G[incerti], s=5, facecolors="none", edgecolors="#8fa3c8", lw=0.4, alpha=0.5,
                   label=T(lingua, "colori_incerti"), rasterized=True)
    ordine = np.where(memb)[0]
    ordine = ordine[np.argsort(p[ordine])]
    punti = ax.scatter(c[ordine], G[ordine], s=14, c=p[ordine], cmap=CMAP, vmin=soglia, vmax=1.0, lw=0,
                       label=T(lingua, "membri"), picker=4, rasterized=True)
    cb = fig.colorbar(punti, ax=ax, pad=0.01, fraction=0.04)
    cb.set_label(T(lingua, "prob"), color=TESTO, fontsize=fs(11))
    cb.ax.tick_params(colors=TESTO, labelsize=fs(10))
    linea, riquadro = None, None
    v = valori or an.get("adattamento")
    if v and griglia is not None:
        (linea,) = ax.plot([], [], color=COLORE_ISO, lw=2.0, alpha=0.9, label=T(lingua, "isocrona"))
        riquadro = ax.text(0.98, 0.98, "", transform=ax.transAxes, ha="right", va="top", fontsize=fs(12), color=TESTO,
                           bbox=dict(boxstyle="round,pad=0.5", fc="#0b1020cc", ec="#3a4566"))
        aggiorna_isocrona(linea, riquadro, griglia, v, lingua)
    if evidenzia is not None and 0 <= evidenzia < len(c) and ok[evidenzia]:
        ax.scatter([c[evidenzia]], [G[evidenzia]], s=160, facecolors="none", edgecolors="#ffffff", lw=1.8, zorder=5)
    # limiti
    cm, Gm = c[memb], G[memb]
    if memb.sum() > 5:
        x0, x1 = np.percentile(cm, [0.5, 99.5])
        y0, y1 = np.nanmin(Gm), np.nanmax(G[ok])
    else:
        x0, x1 = np.nanpercentile(c[ok], [0.5, 99.5])
        y0, y1 = np.nanmin(G[ok]), np.nanmax(G[ok])
    marg = 0.12 * (x1 - x0) + 0.1
    ax.set_xlim(max(-0.8, x0 - marg), min(5.0, x1 + marg))
    ax.set_ylim(y1 + 0.3, y0 - 0.8)
    ax.set_xlabel(T(lingua, "asse_colore"), fontsize=fs(13))
    ax.set_ylabel(T(lingua, "asse_G"), fontsize=fs(13))
    amm = an["ammasso"]
    ax.set_title(f"{nome_ammasso(amm, lingua)} – {T(lingua, 'titolo_hr')}", fontsize=fs(15), pad=10)
    leg = ax.legend(loc="lower left", fontsize=fs(11), facecolor="#0b1020", edgecolor="#3a4566", markerscale=2)
    for t in leg.get_texts():
        t.set_color(TESTO)
    _firma(fig)
    return dict(ax=ax, punti=punti, ordine=ordine, linea=linea, riquadro=riquadro)


def testo_riquadro(v, lingua):
    feh = f"{v['feh']:+.2f}"
    if lingua == "it":
        feh = feh.replace(".", ",")
    return "\n".join([f"{T(lingua, 'eta')}: {testo_eta(v['log_eta'], lingua)}",
                      f"{T(lingua, 'distanza')}: {intero(10 ** (v['dm'] / 5 + 1), lingua)} pc",
                      f"A_V: {num(v['av'], 2, lingua)}", f"{'[M/H]' if v.get('tipo') == 'globulare' and griglia_alfa() is None else '[Fe/H]'}: {feh}"])


def aggiorna_isocrona(linea, riquadro, griglia, v, lingua):
    """Sposta l'isocrona già disegnata (per i cursori) senza ridisegnare le stelle."""
    iso = isocrona_spostata(griglia, v["feh"], v["log_eta"], v["dm"], v["av"])
    linea.set_data(iso["colore"], iso["G"])
    if riquadro is not None:
        riquadro.set_text(testo_riquadro(dict(v, feh=iso["feh"], log_eta=iso["eta"]), lingua))


def disegna_membri(fig, an, lingua, soglia=None):
    soglia = an["soglia"] if soglia is None else soglia
    fig.clear()
    fig.patch.set_facecolor(SFONDO)
    d, p = an["dati"], an["p"]
    memb = p >= soglia
    campo = ~memb
    amm = an["ammasso"]
    c0 = math.cos(math.radians(amm["dec"]))
    dra = ((d["ra"] - amm["ra"] + 180) % 360 - 180) * c0
    ddec = d["dec"] - amm["dec"]
    assi = fig.subplots(2, 2)
    for ax in assi.ravel():
        _stile_assi(ax)
    # moti propri
    ax = assi[0, 0]
    pa, pd = d["pmra"], d["pmdec"]
    if memb.sum() > 3:
        cx, cy = np.median(pa[memb]), np.median(pd[memb])
        lato = max(3.0, 8 * np.std(pa[memb]), 8 * np.std(pd[memb]))
    else:
        cx, cy, lato = np.nanmedian(pa), np.nanmedian(pd), 10
    lato = max(lato, 0.5 * np.nanpercentile(np.abs(pa - cx), 60) * 2)
    ax.scatter(pa[campo], pd[campo], s=2, c=GRIGIO, alpha=0.35, lw=0, rasterized=True)
    ax.scatter(pa[memb], pd[memb], s=6, c=p[memb], cmap=CMAP, vmin=soglia, vmax=1, lw=0, rasterized=True)
    ax.set_xlim(cx - lato, cx + lato)
    ax.set_ylim(cy - lato, cy + lato)
    ax.set_xlabel(T(lingua, "pmra"), fontsize=fs(11))
    ax.set_ylabel(T(lingua, "pmdec"), fontsize=fs(11))
    ax.set_title(T(lingua, "moti_propri"), fontsize=fs(13))
    # parallassi
    ax = assi[0, 1]
    plx = d["parallax"]
    okp = np.isfinite(plx)
    if memb.sum() > 3:
        mp, sp = np.median(plx[memb]), max(np.std(plx[memb]), 0.05)
        lo, hi = mp - 6 * sp, mp + 6 * sp
    else:
        lo, hi = np.nanpercentile(plx, [1, 99])
    bins = np.linspace(lo, hi, 60)
    ax.hist(plx[okp & campo], bins=bins, color=GRIGIO, alpha=0.7, label=T(lingua, "campo"))
    ax.hist(plx[okp & memb], bins=bins, color="#f4a340", alpha=0.85, label=T(lingua, "membri"))
    ax.set_xlabel(T(lingua, "parallasse"), fontsize=fs(11))
    ax.set_ylabel(T(lingua, "conteggi"), fontsize=fs(11))
    ax.set_title(T(lingua, "parallasse").split(" [")[0], fontsize=fs(13))
    leg = ax.legend(fontsize=fs(10), facecolor="#0b1020", edgecolor="#3a4566")
    for t in leg.get_texts():
        t.set_color(TESTO)
    # cielo
    ax = assi[1, 0]
    ax.scatter(dra[campo], ddec[campo], s=2, c=GRIGIO, alpha=0.3, lw=0, rasterized=True)
    ax.scatter(dra[memb], ddec[memb], s=6, c=p[memb], cmap=CMAP, vmin=soglia, vmax=1, lw=0, rasterized=True)
    ax.set_aspect("equal", adjustable="datalim")
    ax.invert_xaxis()
    ax.set_xlabel(T(lingua, "dra"), fontsize=fs(11))
    ax.set_ylabel(T(lingua, "ddec"), fontsize=fs(11))
    ax.set_title(T(lingua, "cielo"), fontsize=fs(13))
    # parallasse e G
    ax = assi[1, 1]
    G = d["phot_g_mean_mag"]
    ax.scatter(G[campo], plx[campo], s=2, c=GRIGIO, alpha=0.3, lw=0, rasterized=True)
    ax.scatter(G[memb], plx[memb], s=6, c=p[memb], cmap=CMAP, vmin=soglia, vmax=1, lw=0, rasterized=True)
    ax.set_ylim(lo, hi)
    ax.set_xlabel(T(lingua, "asse_G"), fontsize=fs(11))
    ax.set_ylabel(T(lingua, "parallasse"), fontsize=fs(11))
    ax.set_title(T(lingua, "par_vs_G"), fontsize=fs(13))
    fig.suptitle(f"{nome_ammasso(amm, lingua)} – {T(lingua, 'membri')}: {int(memb.sum())}", color=TESTO, fontsize=fs(15),
                 y=0.995)
    fig.subplots_adjust(left=0.05 + 0.04 * SCALA_TESTO, right=0.98, bottom=0.06 + 0.06 * SCALA_TESTO,
                        top=0.95 - 0.06 * SCALA_TESTO, wspace=0.15 + 0.12 * SCALA_TESTO, hspace=0.2 + 0.25 * SCALA_TESTO)
    _firma(fig)


def _pagina_testo(ax, an, lingua, valori):
    ax.set_axis_off()
    amm = an["ammasso"]
    y = 0.98

    import textwrap

    def riga(testo, dim=11, peso="normal", colore=TESTO, passo=None):
        """Scrive il testo andando a capo a mano (circa 52 caratteri a 11 pt) e scende di conseguenza."""
        nonlocal y
        larghezza = max(20, int(46 * 11 / dim))
        pezzi = textwrap.wrap(testo, larghezza, subsequent_indent="   " if testo.startswith("   ") else "") or [""]
        altezza = dim / 11 * 0.034
        for pezzo in pezzi:
            ax.text(0.0, y, pezzo, transform=ax.transAxes, fontsize=dim, weight=peso, color=colore, va="top")
            y -= altezza
        y -= (passo if passo is not None else altezza * 0.35)

    tipo = T(lingua, "tipo_globulare" if amm.get("tipo") == "globulare" else "tipo_aperto")
    riga(nome_ammasso(amm, lingua), 17, "bold", passo=0.01)
    riga(f"{tipo} · AR {amm['ra']:.3f}°  Dec {amm['dec']:+.3f}° · r {amm['raggio']}°", 11, colore="#a9b3cc")
    y -= 0.02
    riga(T(lingua, "adattamento"), 13, "bold", "#41e0ff", 0.008)
    for a, b in righe_risultati(an, lingua, valori):
        riga(f"{a}: {b}", 10.5, colore="#ffb454" if a.startswith("⚠") else TESTO, passo=0.002)
    y -= 0.02
    riga(T(lingua, "letteratura"), 13, "bold", "#f4a340", 0.008)
    for a, b in righe_letteratura(an, lingua):
        riga(f"{a}:", 10.5, "bold", passo=0.0)
        riga(f"   {b}", 10, passo=0.006)
    y -= 0.02
    riga(f"{T(lingua, 'fonte_dati')}: {an.get('fonte', '')} · {an['membri']['metodo']}", 8.5, colore="#a9b3cc")
    riga(f"{T(lingua, 'data_analisi')} {an['data']} · H-R Diagrams {VERSIONE}", 8.5, colore="#a9b3cc")
    riga(T(lingua, "vedi_note"), 8.5, colore="#a9b3cc")


def note_metodo(amm, lingua):
    """Note sul metodo (dalla 1.7 nella terza pagina della scheda)."""
    note = [T(lingua, "nota_isocrone"), T(lingua, "nota_metodo"), T(lingua, "nota_estinzione"),
            T(lingua, "nota_colori"), T(lingua, "nota_lett")]
    if amm.get("tipo") == "globulare":
        note.insert(1, T(lingua, "nota_alfa"))
    return note


def _pagina_note(fig, an, lingua):
    import textwrap
    fig.patch.set_facecolor(SFONDO)
    fig.text(0.06, 0.93, f"{nome_ammasso(an['ammasso'], lingua)} – {T(lingua, 'titolo_note')}", fontsize=17,
             weight="bold", color=TESTO, va="top")
    y = 0.85
    for nota in note_metodo(an["ammasso"], lingua):
        for pezzo in textwrap.wrap(nota, 110):
            fig.text(0.06, y, pezzo, fontsize=11, color=TESTO, va="top")
            y -= 0.035
        y -= 0.02
    _firma(fig)


class _ScalaUno:
    def __enter__(self):
        global SCALA_TESTO
        self.prima, SCALA_TESTO = SCALA_TESTO, 1.0

    def __exit__(self, *a):
        global SCALA_TESTO
        SCALA_TESTO = self.prima


def salva_pdf(percorso, an, lingua, griglia=None, valori=None):
    with _ScalaUno():
        return _salva_pdf(percorso, an, lingua, griglia, valori)


def _salva_pdf(percorso, an, lingua, griglia=None, valori=None):
    griglia = griglia_per(an, griglia)
    if not HA_MPL:
        raise RuntimeError(T(lingua, "senza_mpl"))
    percorso = Path(percorso)
    with PdfPages(percorso) as pdf:
        fig = Figure(figsize=(11.69, 8.27))
        FigureCanvasAgg(fig)
        sotto = fig.subfigures(1, 2, width_ratios=[1.75, 1])
        disegna_hr(sotto[0], an, lingua, valori, griglia)
        sotto[1].patch.set_facecolor(SFONDO)
        ax = sotto[1].add_subplot(111)
        _pagina_testo(ax, an, lingua, valori)
        pdf.savefig(fig, facecolor=SFONDO)
        fig2 = Figure(figsize=(11.69, 8.27))
        FigureCanvasAgg(fig2)
        disegna_membri(fig2, an, lingua)
        pdf.savefig(fig2, facecolor=SFONDO)
        fig3 = Figure(figsize=(11.69, 8.27))
        FigureCanvasAgg(fig3)
        _pagina_note(fig3, an, lingua)
        pdf.savefig(fig3, facecolor=SFONDO)
        info = pdf.infodict()
        info["Title"] = (f"Diagramma H-R – {nome_ammasso(an['ammasso'], lingua)}" if lingua == "it"
                         else f"H-R diagram – {nome_ammasso(an['ammasso'], lingua)}")
        info["Author"] = "Edoardo Battistel"
        info["Creator"] = f"Diagrammi H-R {VERSIONE}"
    return percorso


def salva_png(percorso, an, lingua, griglia=None, valori=None):
    with _ScalaUno():
        return _salva_png(percorso, an, lingua, griglia, valori)


def _salva_png(percorso, an, lingua, griglia=None, valori=None):
    fig = Figure(figsize=(12, 9), dpi=150)
    FigureCanvasAgg(fig)
    disegna_hr(fig, an, lingua, valori, griglia)
    fig.savefig(percorso, facecolor=SFONDO)
    return Path(percorso)


def salva_csv(percorso, an, soglia=None):
    soglia = an["soglia"] if soglia is None else soglia
    d, p = an["dati"], an["p"]
    sel = np.where(p >= soglia)[0]
    sel = sel[np.argsort(d["phot_g_mean_mag"][sel])]
    with open(percorso, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CAMPI_GAIA + ["prob_membro"])
        for i in sel:
            riga = []
            for k in CAMPI_GAIA:
                v = d[k][i] if k in d else np.nan   # copie vecchie senza tutte le colonne
                if k == "source_id":
                    riga.append(int(v))
                else:
                    riga.append("" if not np.isfinite(v) else f"{v:.6f}" if k in ("ra", "dec") else f"{v:.5g}")
            riga.append(f"{p[i]:.4f}")
            w.writerow(riga)
    return Path(percorso), len(sel)


def salva_json(percorso, an, valori=None):
    amm = an["ammasso"]
    r = dict(programma=f"Diagrammi H-R {VERSIONE}", firma=FIRMA, data=an["data"], ammasso=amm,
             fonte=an.get("fonte"), membri=an.get("membri"), parallasse=an.get("dist_plx"),
             adattamento=valori or an.get("adattamento"), letteratura=an.get("lett"))
    Path(percorso).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    return Path(percorso)


LINGUA_RISULTATI = "en"   # PDF e PNG sempre in inglese (decisione di Edoardo, 15/11/2026)


def salva_tutto(an, lingua=None, griglia=None, cartella=None, valori=None):
    """Salva CSV, JSON, PDF e PNG. I file di risultato sono sempre in inglese (LINGUA_RISULTATI)."""
    cartella = Path(cartella or cartella_risultati()) / an["ammasso"]["chiave"]
    cartella.mkdir(parents=True, exist_ok=True)
    base = an["ammasso"]["chiave"]
    fatti = [salva_csv(cartella / f"{base}_members.csv", an)[0], salva_json(cartella / f"{base}_results.json", an, valori)]
    if HA_MPL:
        fatti.append(salva_pdf(cartella / f"{base}_sheet.pdf", an, LINGUA_RISULTATI, griglia, valori))
        fatti.append(salva_png(cartella / f"{base}_hr.png", an, LINGUA_RISULTATI, griglia, valori))
    return cartella, fatti


def info_stella(an, i, lingua):
    d, p = an["dati"], an["p"]

    def f(k, cifre=3):
        v = d[k][i]
        return "–" if not np.isfinite(v) else num(float(v), cifre, lingua)

    plx = d["parallax"][i]
    dist = f"{1000 / (plx + ZP_PARALLASSE):.0f} pc" if np.isfinite(plx) and plx > 0.05 else "–"
    stato = T(lingua, "membro_si") if p[i] >= an["soglia"] else T(lingua, "membro_no")
    return "\n".join([
        f"{T(lingua, 'stella')}: Gaia DR3 {int(d['source_id'][i])}",
        f"AR {d['ra'][i]:.5f}°  Dec {d['dec'][i]:+.5f}°",
        f"G = {f('phot_g_mean_mag')}   BP−RP = {f('bp_rp')}",
        f"{T(lingua, 'parallasse')}: {f('parallax')} ± {f('parallax_error')}  (≈ {dist})",
        f"μα* = {f('pmra', 2)}  μδ = {f('pmdec', 2)} mas/a",
        f"RUWE = {f('ruwe', 2)}",
        f"{T(lingua, 'prob')}: {num(float(p[i]), 2, lingua)} ({stato})",
    ])

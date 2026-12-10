#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Diagrammi H-R – prova della rete e dei pacchetti (versione 1.0)
© 2026 Edoardo Battistel

Prova dal PC quali fonti rispondono, prima di scrivere il programma:
  1. Gaia DR3 su IRSA (TAP)            – piccola e grande interrogazione
  2. Gaia DR3 su ESA (gea.esac.esa.int) – piccola e grande interrogazione
  3. Isocrone MIST (Harvard)            – pagina e archivio UBVRIplus
  4. Isocrone PARSEC (Padova, CMD)      – pagina e un'isocrona vera in banda Gaia
  5. Cataloghi di confronto (Cantat-Gaudin 2020, Hunt & Reffert 2023):
     specchio VizieR di Harvard e Zenodo
  6. Pacchetti Python sul PC (sistema e venv_compila)

Usa solo la libreria standard. Ogni prova ha un tempo massimo.
Uso:   python3 prova_rete_hr.py
Il risultato viene scritto anche in prova_rete_risultati.txt (stessa cartella).
"""
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "DiagrammiHR-prova/1.0 (Python urllib)"
CARTELLA = os.path.dirname(os.path.abspath(__file__))
FILE_RISULTATI = os.path.join(CARTELLA, "prova_rete_risultati.txt")
righe_rapporto = []


def scrivi(testo=""):
    print(testo, flush=True)
    righe_rapporto.append(testo)


def richiesta(url, dati=None, tempo=30, intestazioni=None, max_byte=None):
    """Restituisce (esito, codice, secondi, contenuto_bytes, info_header, errore)."""
    h = {"User-Agent": UA}
    if intestazioni:
        h.update(intestazioni)
    corpo = None
    if dati is not None:
        corpo = urllib.parse.urlencode(dati).encode("utf-8")
        h["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=corpo, headers=h)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=tempo) as r:
            contenuto = r.read(max_byte) if max_byte else r.read()
            return True, r.status, time.time() - t0, contenuto, dict(r.headers), ""
    except urllib.error.HTTPError as e:
        try:
            testo = e.read(600).decode("utf-8", "replace")
        except Exception:
            testo = ""
        return False, e.code, time.time() - t0, b"", {}, f"HTTP {e.code} {e.reason} {testo[:300]}"
    except Exception as e:  # timeout, DNS, rifiuto…
        return False, None, time.time() - t0, b"", {}, f"{type(e).__name__}: {e}"


def esito(nome, ok, sec, dettaglio):
    segno = "OK  " if ok else "NO  "
    scrivi(f"  [{segno}] {nome:<44} {sec:6.1f} s  {dettaglio}")


def conta_csv(contenuto):
    testo = contenuto.decode("utf-8", "replace").strip()
    if not testo:
        return 0, ""
    righe = testo.splitlines()
    return max(len(righe) - 1, 0), righe[0][:120]


# Campi Gaia che serviranno al programma
CAMPI = ("source_id, ra, dec, parallax, parallax_error, pmra, pmdec, "
         "pmra_error, pmdec_error, phot_g_mean_mag, phot_bp_mean_mag, "
         "phot_rp_mean_mag, bp_rp, ruwe")
PLEIADI = (56.75, 24.12)   # gradi
M13 = (250.4235, 36.4613)


def adql_piccola(tabella):
    return (f"SELECT TOP 5 {CAMPI} FROM {tabella} WHERE "
            f"CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {PLEIADI[0]}, {PLEIADI[1]}, 0.1)) = 1")


def adql_pleiadi(tabella):
    return (f"SELECT {CAMPI} FROM {tabella} WHERE "
            f"CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {PLEIADI[0]}, {PLEIADI[1]}, 2.0)) = 1 "
            f"AND parallax > 3")


def adql_m13(tabella):
    return (f"SELECT {CAMPI} FROM {tabella} WHERE "
            f"CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {M13[0]}, {M13[1]}, 0.25)) = 1")


# ---------------------------------------------------------------- 1. IRSA
def prova_irsa():
    scrivi("\n1. Gaia DR3 su IRSA")
    url = "https://irsa.ipac.caltech.edu/TAP/sync"
    tabella = "gaia_dr3_source"

    def tap(query, tempo):
        return richiesta(url, {"QUERY": query, "LANG": "ADQL", "FORMAT": "csv"}, tempo=tempo)

    ok, cod, sec, cont, _, err = tap(adql_piccola(tabella), 60)
    if ok:
        n, testa = conta_csv(cont)
        esito("piccola (5 stelle, Pleiadi)", n > 0, sec, f"{n} righe; colonne: {testa}")
    else:
        esito("piccola (5 stelle, Pleiadi)", False, sec, err)
        # cerca il nome giusto della tabella
        q = ("SELECT table_name FROM TAP_SCHEMA.tables "
             "WHERE table_name LIKE '%gaia%'")
        ok2, _, sec2, cont2, _, err2 = tap(q, 60)
        nomi = cont2.decode("utf-8", "replace").split()[1:30] if ok2 else [err2]
        esito("tabelle Gaia presenti su IRSA", ok2, sec2, ", ".join(nomi))
        return
    ok, cod, sec, cont, _, err = tap(adql_pleiadi(tabella), 180)
    n = conta_csv(cont)[0] if ok else 0
    esito("Pleiadi r=2°, parallasse>3", ok and n > 0, sec,
          f"{n} stelle, {len(cont)/1e6:.2f} MB" if ok else err)
    ok, cod, sec, cont, _, err = tap(adql_m13(tabella), 300)
    n = conta_csv(cont)[0] if ok else 0
    esito("M 13 r=0.25° (campo denso)", ok and n > 0, sec,
          f"{n} stelle, {len(cont)/1e6:.2f} MB" if ok else err)


# ---------------------------------------------------------------- 2. ESA
def prova_esa():
    scrivi("\n2. Gaia DR3 sull'archivio ESA")
    url = "https://gea.esac.esa.int/tap-server/tap/sync"
    tabella = "gaiadr3.gaia_source"

    def tap(query, tempo):
        return richiesta(url, {"REQUEST": "doQuery", "LANG": "ADQL",
                               "FORMAT": "csv", "QUERY": query}, tempo=tempo)

    ok, cod, sec, cont, _, err = tap(adql_piccola(tabella), 60)
    n = conta_csv(cont)[0] if ok else 0
    esito("piccola (5 stelle, Pleiadi)", ok and n > 0, sec, f"{n} righe" if ok else err)
    if not ok:
        return
    ok, cod, sec, cont, _, err = tap(adql_pleiadi(tabella), 180)
    n = conta_csv(cont)[0] if ok else 0
    esito("Pleiadi r=2°, parallasse>3", ok and n > 0, sec,
          f"{n} stelle, {len(cont)/1e6:.2f} MB" if ok else err)
    ok, cod, sec, cont, _, err = tap(adql_m13(tabella), 300)
    n = conta_csv(cont)[0] if ok else 0
    esito("M 13 r=0.25° (campo denso)", ok and n > 0, sec,
          f"{n} stelle, {len(cont)/1e6:.2f} MB" if ok else err)


# ---------------------------------------------------------------- 3. MIST
def prova_mist():
    scrivi("\n3. Isocrone MIST (Harvard)")
    ok, cod, sec, cont, _, err = richiesta("https://waps.cfa.harvard.edu/MIST/model_grids.html", tempo=30)
    esito("pagina delle griglie", ok, sec, f"HTTP {cod}, {len(cont)} byte" if ok else err)
    # cerca nella pagina i nomi degli archivi con le bande Gaia
    if ok:
        testo = cont.decode("utf-8", "replace")
        trovati = sorted(set(re.findall(r'[\w./-]*UBVRIplus[\w.]*\.txz', testo)))
        scrivi(f"         archivi UBVRIplus nella pagina: {', '.join(trovati[:6]) or 'nessuno trovato'}")
    url_tar = "https://waps.cfa.harvard.edu/MIST/data/tarballs_v1.2/MIST_v1.2_vvcrit0.4_UBVRIplus.txz"
    ok, cod, sec, cont, hdr, err = richiesta(url_tar, tempo=30, intestazioni={"Range": "bytes=0-2047"}, max_byte=2048)
    if ok:
        dim = hdr.get("Content-Range", "") or hdr.get("Content-Length", "?")
        esito("archivio UBVRIplus (primi 2 kB)", True, sec, f"HTTP {cod}, dimensione: {dim}")
    else:
        esito("archivio UBVRIplus (primi 2 kB)", False, sec, err)
    ok, cod, sec, cont, _, err = richiesta("https://waps.cfa.harvard.edu/MIST/interp_isos.html", tempo=30)
    esito("pagina dell'interpolatore web", ok, sec, f"HTTP {cod}" if ok else err)


# ---------------------------------------------------------------- 4. PARSEC
def prova_parsec():
    scrivi("\n4. Isocrone PARSEC (CMD di Padova)")
    base = "http://stev.oapd.inaf.it/cgi-bin/cmd"
    ok, cod, sec, cont, _, err = richiesta(base, tempo=40)
    esito("pagina del modulo CMD", ok, sec, f"HTTP {cod}, {len(cont)} byte" if ok else err)
    if not ok:
        return
    testo = cont.decode("utf-8", "replace")
    m = re.search(r'name="cmd_version"\s+value="([^"]+)"', testo)
    versione = m.group(1) if m else "3.8"
    m = re.search(r'<form[^>]*action="([^"]+)"', testo, re.I)
    azione = urllib.parse.urljoin(base, m.group(1)) if m else base + "_" + versione
    m = re.search(r'value="([^"]*tab_mag_gaiaEDR3[^"]*)"', testo)
    fotometria = m.group(1) if m else "YBC_tab_mag_odfnew/tab_mag_gaiaEDR3.dat"
    scrivi(f"         versione CMD: {versione}; modulo inviato a: {azione}; fotometria: {fotometria}")
    dati = {
        "cmd_version": versione, "track_parsec": "parsec_CAF09_v1.2S",
        "track_colibri": "parsec_CAF09_v1.2S_S_LMC_08_web", "track_postagb": "no",
        "n_inTPC": "10", "eta_reimers": "0.2", "kind_interp": "1", "kind_postagb": "-1",
        "photsys_file": fotometria, "photsys_version": "YBCnewVega",
        "dust_sourceM": "dpmod60alox40", "dust_sourceC": "AMCSIC15",
        "kind_mag": "2", "kind_dust": "0", "extinction_av": "0.0",
        "extinction_coeff": "constant", "extinction_curve": "cardelli", "kind_LPV": "3",
        "imf_file": "tab_imf/imf_kroupa_orig.dat",
        "isoc_isagelog": "1", "isoc_lagelow": "9.6", "isoc_lageupp": "9.6", "isoc_dlage": "0.0",
        "isoc_ismetlog": "0", "isoc_zlow": "0.0152", "isoc_zupp": "0.0152", "isoc_dz": "0.0",
        "output_kind": "0", "output_evstage": "1", "output_gzip": "0", "submit_form": "Submit",
    }
    ok, cod, sec, cont, _, err = richiesta(azione, dati, tempo=120)
    if not ok:
        esito("isocrona 4 Gyr Z=0.0152 (banda Gaia)", False, sec, err)
        return
    risposta = cont.decode("utf-8", "replace")
    m = re.search(r'(\.\./tmp/[\w.]+\.dat|/tmp/output[\w.]+\.dat|output\d+\.dat)', risposta)
    if not m:
        errore = re.sub(r"<[^>]+>", " ", risposta)
        errore = re.sub(r"\s+", " ", errore)
        i = errore.lower().find("error")
        esito("isocrona 4 Gyr Z=0.0152 (banda Gaia)", False, sec,
              "nessun file nella risposta: " + (errore[i:i + 250] if i >= 0 else errore[:250]))
        return
    url_file = urllib.parse.urljoin(azione, m.group(1))
    ok2, cod2, sec2, cont2, _, err2 = richiesta(url_file, tempo=60)
    if ok2:
        righe = [r for r in cont2.decode("utf-8", "replace").splitlines() if r and not r.startswith("#")]
        intest = [r for r in cont2.decode("utf-8", "replace").splitlines() if r.startswith("# Zini")]
        esito("isocrona 4 Gyr Z=0.0152 (banda Gaia)", len(righe) > 10, sec + sec2,
              f"{len(righe)} punti; colonne: {(intest[0][:150] if intest else '?')}")
    else:
        esito("isocrona 4 Gyr Z=0.0152 (banda Gaia)", False, sec + sec2, err2)


# ---------------------------------------------------------------- 5. Cataloghi
def prova_cataloghi():
    scrivi("\n5. Cataloghi di confronto")
    for nome, sorgente in (("Cantat-Gaudin 2020 (specchio VizieR CfA)", "J/A+A/640/A1/table1"),
                           ("Hunt & Reffert 2023 (specchio VizieR CfA)", "J/A+A/673/A114/clusters")):
        url = ("https://vizier.cfa.harvard.edu/viz-bin/asu-tsv?-source="
               + urllib.parse.quote(sorgente, safe="/+") + "&-out.max=3")
        ok, cod, sec, cont, _, err = richiesta(url, tempo=40)
        if ok:
            dati = [r for r in cont.decode("utf-8", "replace").splitlines() if r and not r.startswith("#")]
            esito(nome, len(dati) > 2, sec, f"{len(dati)} righe (attese ~6 con intestazione)")
        else:
            esito(nome, False, sec, err)
    url = "https://zenodo.org/api/records?q=" + urllib.parse.quote('Hunt Reffert open clusters Gaia') + "&size=3"
    ok, cod, sec, cont, _, err = richiesta(url, tempo=30, intestazioni={"Accept": "application/json"})
    if ok:
        titoli = re.findall(r'"title"\s*:\s*"([^"]{5,120})"', cont.decode("utf-8", "replace"))
        esito("Zenodo (ricerca Hunt & Reffert)", True, sec, " | ".join(titoli[:3]))
    else:
        esito("Zenodo (ricerca Hunt & Reffert)", False, sec, err)


# ---------------------------------------------------------------- 6. Pacchetti
CODICE_PACCHETTI = r'''
import importlib, sys
print("python", sys.version.split()[0])
for nome in ("numpy", "scipy", "sklearn", "astropy", "matplotlib", "PIL", "pandas", "hdbscan", "reportlab", "tkinter"):
    try:
        m = importlib.import_module(nome)
        v = getattr(m, "__version__", None) or getattr(m, "TkVersion", "") or "ok"
        print(nome, v)
    except Exception as e:
        print(nome, "MANCA (" + type(e).__name__ + ")")
try:
    from sklearn.cluster import HDBSCAN
    print("sklearn.cluster.HDBSCAN ok")
except Exception as e:
    print("sklearn.cluster.HDBSCAN MANCA (" + type(e).__name__ + ")")
'''


def prova_pacchetti():
    scrivi("\n6. Pacchetti Python sul PC")
    pitoni = [("python3 di sistema", "/usr/bin/python3"),
              ("venv_compila", os.path.expanduser("~/Claude/Astropy/venv_compila/bin/python"))]
    for nome, percorso in pitoni:
        if not os.path.exists(percorso):
            scrivi(f"  {nome}: non trovato ({percorso})")
            continue
        try:
            r = subprocess.run([percorso, "-c", CODICE_PACCHETTI], capture_output=True, text=True, timeout=60)
            uscita = (r.stdout + r.stderr).strip().splitlines()
            scrivi(f"  {nome} ({percorso}):")
            for riga in uscita:
                scrivi(f"      {riga}")
        except Exception as e:
            scrivi(f"  {nome}: errore {e}")


def main():
    scrivi("Diagrammi H-R – prova della rete e dei pacchetti  (© 2026 Edoardo Battistel)")
    scrivi("Data: " + time.strftime("%Y-%m-%d %H:%M:%S"))
    t0 = time.time()
    for prova in (prova_irsa, prova_esa, prova_mist, prova_parsec, prova_cataloghi, prova_pacchetti):
        try:
            prova()
        except Exception as e:
            scrivi(f"  errore imprevisto in {prova.__name__}: {type(e).__name__}: {e}")
    scrivi(f"\nFinito in {time.time() - t0:.0f} s.")
    try:
        with open(FILE_RISULTATI, "w", encoding="utf-8") as f:
            f.write("\n".join(righe_rapporto) + "\n")
        scrivi(f"Risultati salvati in {FILE_RISULTATI}")
    except Exception as e:
        scrivi(f"Non riesco a salvare i risultati: {e}")


if __name__ == "__main__":
    main()

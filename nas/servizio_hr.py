#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Diagrammi H-R 1.3 – versione per il NAS (Docker): analizza TUTTI gli ammassi e si ferma.
© 2026 Edoardo Battistel

Uso (dentro il container):  python servizio_hr.py /dati
    /dati/programma/   questo file, motore_hr.py, openngc_compatto.csv
    /dati/schede/      RISULTATO: una scheda PDF per ammasso + 00_riepilogo.pdf
    /dati/_lavoro/     dati temporanei (Gaia, isocrone, letteratura, stato): cancellati alla fine

Ammassi: i 22 famosi del programma per il PC + tutti gli ammassi aperti, globulari e con nebulosa
del catalogo dell'Atlante Celeste (OpenNGC, 938). Se il container si riavvia riprende da dove era.
Alla fine scrive 00_riepilogo.pdf, cancella _lavoro e termina (il container si ferma).
Opzioni: --solo N (prova con i primi N ammassi), --lingua en
Dati OpenNGC di Mattia Verga (CC-BY-SA-4.0).
"""
import argparse
import csv
import json
import math
import os
import re
import shutil
import sys
import time
import traceback
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np  # noqa: E402
import motore_hr as M  # noqa: E402

from matplotlib.figure import Figure  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402

PAUSA_TRA_AMMASSI = 2.0      # secondi: per non affollare gli archivi
MIN_MEMBRI = 30


def registro(testo, file_registro=None):
    riga = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {testo}"
    print(riga, flush=True)
    if file_registro:
        try:
            with open(file_registro, "a", encoding="utf-8") as f:
                f.write(riga + "\n")
        except Exception:
            pass


# --------------------------------------------------------------------------- elenco degli ammassi
def _gradi_ra(t):
    h, m, s = (float(x) for x in t.split(":"))
    return 15 * (h + m / 60 + s / 3600)


def _gradi_dec(t):
    segno = -1 if t.strip().startswith("-") else 1
    d, m, s = (float(x) for x in t.strip().lstrip("+-").split(":"))
    return segno * (d + m / 60 + s / 3600)


def nome_leggibile(nome):
    m = re.match(r"^([A-Za-z]+)0*(\d+)(.*)$", nome)
    if not m:
        return nome
    sigla = {"Mel": "Melotte", "Cr": "Collinder", "Tr": "Trumpler"}.get(m.group(1), m.group(1))
    return f"{sigla} {m.group(2)}{m.group(3)}"


def elenco_ammassi(cartella_programma):
    famosi = [dict(a) for a in M.AMMASSI]
    elenco = list(famosi)
    righe = [r for r in open(Path(cartella_programma) / "openngc_compatto.csv", encoding="utf-8")
             if not r.startswith("#")]
    for r in csv.DictReader(righe, delimiter=";"):
        if r["tipo"] not in ("OCl", "GCl", "Cl+N"):
            continue
        try:
            ra, dec = _gradi_ra(r["ra"]), _gradi_dec(r["dec"])
        except Exception:
            continue
        # già tra i famosi (stesse coordinate entro 0,3°)?
        if any(abs(dec - f["dec"]) < 0.3 and abs(((ra - f["ra"] + 180) % 360 - 180) * math.cos(math.radians(dec))) < 0.3
               for f in famosi):
            continue
        nome = nome_leggibile(r["nome"])
        if r.get("messier"):
            nome += f" (M {int(r['messier'])})"
        elif r.get("nomi_comuni"):
            nome += f" ({r['nomi_comuni'].split(',')[0].strip()})"
        try:
            asse = float(r["asse_maggiore_arcmin"])
        except ValueError:
            asse = 10.0
        globulare = r["tipo"] == "GCl"
        raggio = max(0.1, min(1.5, 1.5 * asse / 60))   # 3 volte il raggio apparente
        a = dict(chiave=re.sub(r"[^a-z0-9]+", "_", r["nome"].lower()), it=nome, en=nome, ra=ra, dec=dec,
                 raggio=round(raggio, 3), tipo="globulare" if globulare else "aperto",
                 feh=-1.5 if globulare else 0.0, dal_catalogo=True)
        elenco.append(a)
    return elenco


def regola_con_letteratura(amm, lett):
    """Per gli ammassi del catalogo: raggio e finestra di parallasse dai valori pubblicati (meno stelle di campo)."""
    if not amm.get("dal_catalogo"):
        return amm
    for sigla in ("HR23", "CG20"):
        v = (lett or {}).get(sigla) or {}
        plx = v.get("plx")
        if plx and plx > 0.2:
            larg = max(0.4, 0.35 * plx)
            amm["plx_min"] = round(max(0.0, plx - larg), 3)
            amm["plx_max"] = round(plx + larg, 3)
            break
    for sigla in ("HR23", "CG20"):
        r50 = (((lett or {}).get(sigla) or {}).get("_colonne") or {}).get("r50")
        try:
            r50 = float(r50)
        except (TypeError, ValueError):
            continue
        if r50 > 0:
            amm["raggio"] = round(max(0.1, min(1.5, 4 * r50)), 3)
            break
    return amm


# --------------------------------------------------------------------------- riepilogo
def scrivi_riepilogo(percorso, stato, lingua):
    righe = sorted(stato.values(), key=lambda s: s["nome"].lower())
    fatti = [s for s in righe if s["esito"] == "ok"]
    saltati = [s for s in righe if s["esito"] != "ok"]
    intest = (["Ammasso", "Tipo", "Membri", "Età", "log età", "Distanza", "A_V", "CG20 log età", "HR23 log età"]
              if lingua == "it" else
              ["Cluster", "Type", "Members", "Age", "log age", "Distance", "A_V", "CG20 log age", "HR23 log age"])
    per_pagina = 30

    def n(v, c=2):
        return "–" if v is None else (f"{v:.{c}f}".replace(".", ",") if lingua == "it" else f"{v:.{c}f}")

    tabella = []
    for s in fatti:
        v = s["valori"]
        tabella.append([s["nome"][:38], ("glob." if s["tipo"] == "globulare" else "aperto") if lingua == "it" else
                        ("glob." if s["tipo"] == "globulare" else "open"), str(s.get("membri", "")),
                        M.testo_eta(v["log_eta"], lingua), f"{n(v['log_eta'])} ± {n(v['err_log_eta'])}",
                        f"{M.intero(v['dist_pc'], lingua)} pc", n(v["av"]), n(s.get("cg20")), n(s.get("hr23"))])
    with PdfPages(percorso) as pdf:
        # copertina
        fig = Figure(figsize=(11.69, 8.27))
        FigureCanvasAgg(fig)
        fig.patch.set_facecolor(M.SFONDO)
        t = "Diagrammi H-R – riepilogo" if lingua == "it" else "H-R Diagrams – summary"
        fig.text(0.06, 0.85, t, color=M.TESTO, fontsize=26, weight="bold")
        testo = (f"Ammassi analizzati: {len(fatti)}   ·   non analizzati: {len(saltati)}\n"
                 f"Data: {time.strftime('%d/%m/%Y %H:%M')}   ·   Diagrammi H-R {M.VERSIONE} (NAS)\n\n"
                 "Ogni ammasso ha la sua scheda PDF in questa cartella (diagramma H-R, membri, confronto con la "
                 "letteratura).\n" + M.T(lingua, "nota_isocrone") + "\n" + M.T(lingua, "nota_estinzione")
                 if lingua == "it" else
                 f"Clusters analysed: {len(fatti)}   ·   not analysed: {len(saltati)}\n"
                 f"Date: {time.strftime('%Y-%m-%d %H:%M')}   ·   H-R Diagrams {M.VERSIONE} (NAS)\n\n"
                 "Each cluster has its own PDF sheet in this folder.\n" + M.T(lingua, "nota_isocrone") + "\n" +
                 M.T(lingua, "nota_estinzione"))
        fig.text(0.06, 0.75, testo, color=TESTO_CHIARO, fontsize=12, va="top", wrap=True)
        if fatti:
            ax = fig.add_axes([0.08, 0.1, 0.5, 0.38])
            M._stile_assi(ax)
            eta = [s["valori"]["log_eta"] for s in fatti]
            ax.hist(eta, bins=np.arange(6.0, 10.3, 0.1), color="#41e0ff", alpha=0.8)
            ax.set_xlabel("log età [anni]" if lingua == "it" else "log age [yr]", color=M.TESTO)
            ax.set_ylabel("Ammassi" if lingua == "it" else "Clusters", color=M.TESTO)
        fig.text(0.995, 0.005, M.FIRMA, ha="right", va="bottom", color="#8a93ab", fontsize=9)
        pdf.savefig(fig, facecolor=M.SFONDO)
        # tabelle
        for i in range(0, max(len(tabella), 1), per_pagina):
            blocco = tabella[i:i + per_pagina]
            if not blocco:
                break
            fig = Figure(figsize=(11.69, 8.27))
            FigureCanvasAgg(fig)
            ax = fig.add_axes([0.03, 0.05, 0.94, 0.88])
            ax.set_axis_off()
            tab = ax.table(cellText=blocco, colLabels=intest, loc="upper center", cellLoc="left",
                           colWidths=[0.24, 0.07, 0.07, 0.17, 0.11, 0.1, 0.06, 0.09, 0.09])
            tab.auto_set_font_size(False)
            tab.set_fontsize(8.5)
            tab.scale(1, 1.25)
            fig.text(0.03, 0.96, f"{'Risultati' if lingua == 'it' else 'Results'} {i + 1}–{i + len(blocco)}",
                     fontsize=13, weight="bold")
            fig.text(0.995, 0.005, M.FIRMA, ha="right", va="bottom", color="#666", fontsize=8)
            pdf.savefig(fig)
        # ammassi non analizzati, con il motivo
        for i in range(0, len(saltati), 45):
            fig = Figure(figsize=(11.69, 8.27))
            FigureCanvasAgg(fig)
            fig.text(0.03, 0.96, "Non analizzati" if lingua == "it" else "Not analysed", fontsize=13, weight="bold")
            y = 0.92
            for s in saltati[i:i + 45]:
                fig.text(0.03, y, f"{s['nome'][:40]}", fontsize=8.5)
                fig.text(0.33, y, s.get("motivo", "")[:120], fontsize=8.5, color="#444")
                y -= 0.019
            fig.text(0.995, 0.005, M.FIRMA, ha="right", va="bottom", color="#666", fontsize=8)
            pdf.savefig(fig)


TESTO_CHIARO = "#c9d1e6"


# --------------------------------------------------------------------------- lavoro
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cartella")
    ap.add_argument("--solo", type=int, default=0, help="prova: solo i primi N ammassi")
    ap.add_argument("--lingua", default="it", choices=["it", "en"])
    a = ap.parse_args()
    base = Path(a.cartella)
    schede = base / "schede"
    lavoro = base / "_lavoro"
    schede.mkdir(parents=True, exist_ok=True)
    riepilogo = schede / "00_riepilogo.pdf"
    if riepilogo.exists() and not lavoro.exists():
        registro("Lavoro già finito: le schede sono in " + str(schede) +
                 ". Per rifare tutto cancella schede/00_riepilogo.pdf e riavvia il container.")
        return 0
    lavoro.mkdir(parents=True, exist_ok=True)
    reg = lavoro / "registro.txt"
    M.CARTELLA_DATI = lavoro
    M.CARTELLA_GAIA = lavoro / "gaia"
    M.CARTELLA_MIST = lavoro / "mist"
    M.CARTELLA_LETT = lavoro / "letteratura"
    file_stato = lavoro / "stato.json"
    stato = json.loads(file_stato.read_text(encoding="utf-8")) if file_stato.exists() else {}

    registro(f"Diagrammi H-R {M.VERSIONE} sul NAS – {M.FIRMA}", reg)
    if not M.griglia_pronta():
        registro("Isocrone MIST: scarico 160 MB e le preparo (una volta sola)…", reg)
        ultimo = [0.0]

        def prog(fr, mb=None, tot=None):
            if mb is not None and fr - ultimo[0] >= 0.1:
                ultimo[0] = fr
                registro(f"  MIST {mb:.0f}/{tot:.0f} MB", reg)
        for tentativo in range(20):
            try:
                M.scarica_e_prepara_mist(lambda s: registro(s, reg), prog)
                break
            except Exception as e:
                registro(f"  MIST non riuscito ({e}): riprovo tra 10 minuti", reg)
                time.sleep(600)
        else:
            registro("MIST non disponibile: mi fermo (riavvia il container più tardi).", reg)
            return 1
    griglia = M.carica_griglia()
    (M.CARTELLA_MIST / f"{M.NOME_MIST}.txz").unlink(missing_ok=True)   # l'archivio non serve più

    ammassi = elenco_ammassi(Path(__file__).parent)
    if a.solo:
        ammassi = ammassi[:a.solo]
    da_fare = [x for x in ammassi if x["chiave"] not in stato]
    registro(f"Ammassi: {len(ammassi)} in tutto, {len(ammassi) - len(da_fare)} già fatti, {len(da_fare)} da fare", reg)

    for i, amm in enumerate(da_fare, 1):
        nome = M.nome_ammasso(amm, a.lingua)
        t0 = time.time()
        voce = dict(nome=nome, tipo=amm["tipo"], esito="errore")
        try:
            lett = M.letteratura(amm, lambda s: None)
            amm = regola_con_letteratura(amm, lett)
            an = dict(ammasso=amm, versione=M.VERSIONE, data=time.strftime("%Y-%m-%d %H:%M"), soglia=0.7, lett=lett)
            an["dati"], an["fonte"] = M.scarica_gaia(amm, False, lambda s: None)
            if len(an["dati"]["source_id"]) < 50:
                raise ValueError(f"solo {len(an['dati']['source_id'])} stelle Gaia nel campo")
            an["p"], an["membri"] = M.calcola_membri(an["dati"], amm, lett, lambda s: None)
            voce["membri"] = an["membri"]["n_membri"]
            if an["membri"]["n_membri"] < MIN_MEMBRI:
                raise ValueError(f"troppi pochi membri ({an['membri']['n_membri']})")
            an["dist_plx"] = M.distanza_da_parallasse(an["dati"], an["p"], 0.7)
            if not an["dist_plx"] or "dm" not in an["dist_plx"]:
                raise ValueError("parallasse troppo piccola: distanza non misurabile con Gaia")
            an["adattamento"] = M.riadatta(an, griglia, amm.get("feh", 0.0), lambda s: None)
            pdf = schede / f"{amm['chiave']}.pdf"
            M.salva_pdf(pdf, an, a.lingua, griglia)
            voce.update(esito="ok", pdf=pdf.name, valori=an["adattamento"],
                        cg20=((lett.get("CG20") or {}).get("log_eta")), hr23=((lett.get("HR23") or {}).get("log_eta")))
            r = an["adattamento"]
            registro(f"[{i}/{len(da_fare)}] {nome}: {voce['membri']} membri, log età {r['log_eta']:.2f}, "
                     f"{r['dist_pc']:.0f} pc, A_V {r['av']:.2f}  ({time.time() - t0:.0f} s)", reg)
        except Exception as e:
            voce["motivo"] = f"{type(e).__name__}: {e}"[:200]
            registro(f"[{i}/{len(da_fare)}] {nome}: non analizzato – {voce['motivo']}", reg)
            if not isinstance(e, (ValueError, M.ErroreRete)):
                traceback.print_exc()
        # dati Gaia di questo ammasso: non servono più
        for f in M.CARTELLA_GAIA.glob(f"{amm['chiave']}_*"):
            f.unlink(missing_ok=True)
        stato[amm["chiave"]] = voce
        tmp = file_stato.with_suffix(".tmp")
        tmp.write_text(json.dumps(stato, ensure_ascii=False), encoding="utf-8")
        tmp.replace(file_stato)
        time.sleep(PAUSA_TRA_AMMASSI)

    registro("Tutti gli ammassi fatti: scrivo il riepilogo.", reg)
    scrivi_riepilogo(riepilogo, stato, a.lingua)
    fatti = sum(1 for s in stato.values() if s["esito"] == "ok")
    registro(f"FINITO: {fatti} schede in {schede}. Cancello i dati temporanei.", reg)
    shutil.rmtree(lavoro, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

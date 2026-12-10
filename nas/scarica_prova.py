#!/usr/bin/env python3
"""
Diagrammi H-R – scarica sul PC le stelle Gaia e i valori di letteratura di alcuni ammassi del NAS,
con le stesse impostazioni del NAS, per provare la versione nuova su dati veri.
© 2026 Edoardo Battistel

Uso:  cd ~/Claude/Astropy/programma_diagrammi_hr/versione_2.1/nas
      python3 scarica_prova.py
Scrive in ~/.diagrammi_hr (gaia/, letteratura/) e ~/.diagrammi_hr/prova_ammassi.json.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import motore_hr as M
import servizio_hr as S

NOMI = [
    # età sbagliate nella 1.6 (degenerazione età–estinzione)
    "NGC 1647", "NGC 6802", "NGC 2384", "NGC 2335", "NGC 6451", "NGC 7031", "NGC 6683",
    "NGC 1348", "NGC 6603", "NGC 2439",
    # di controllo: età giuste nella 1.6
    "NGC 7789", "NGC 7654", "NGC 7243", "IC 2714", "NGC 2682",
]

if len(sys.argv) > 1:          # nomi dalla riga di comando: python3 scarica_prova.py "NGC 7380" "IC 1805"
    NOMI = sys.argv[1:]
elenco = S.elenco_ammassi(str(Path(__file__).resolve().parent))
pronti = []
for nome in NOMI:
    cerca = M._nome_normale(nome)
    amm = next((a for a in elenco if M._nome_normale(a.get("id", "")) == cerca), None)
    if amm is None:
        print(f"{nome}: non trovato nell'elenco")
        continue
    t0 = time.time()
    try:
        lett = M.letteratura(amm, print)
        amm = S.regola_con_letteratura(dict(amm), lett)
        dati, fonte = M.scarica_gaia(amm, False, print)
        print(f"{nome}: {len(dati['source_id'])} stelle Gaia ({fonte}), {time.time() - t0:.0f} s")
        pronti.append(amm)
    except Exception as e:
        print(f"{nome}: ERRORE {e}")
M.CARTELLA_DATI.mkdir(parents=True, exist_ok=True)
uscita = M.CARTELLA_DATI / "prova_ammassi.json"
if uscita.exists():           # aggiunge agli ammassi già scaricati
    vecchi = [a for a in json.loads(uscita.read_text(encoding="utf-8")) if a["chiave"] not in {b["chiave"] for b in pronti}]
    pronti = vecchi + pronti
uscita.write_text(json.dumps(pronti, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"\nFatto: {len(pronti)} ammassi pronti. Elenco in {uscita}")

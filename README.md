<p align="center"><img src="diagrammi_hr.png" width="128" alt="HR Diagrams icon"></p>

# HR Diagrams

*Hertzsprung–Russell diagrams of star clusters from Gaia DR3, with age, distance and extinction from MIST isochrones* — original Italian name: «Diagrammi H-R»

Builds the colour–magnitude diagram of open and globular clusters from Gaia DR3 members and fits MIST isochrones to estimate age, distance and extinction, then compares them with published catalogues. It runs as a desktop window for single clusters, or as a one-off Docker job (`nas/`) that processes 939 clusters and writes a card for each plus a summary PDF.

## Features

* Members from Gaia DR3 (HDBSCAN + a 3-component mixture model with measurement errors, anchored to the published cluster motion and parallax), contaminated colours (C*) filtered out
* Maximum-likelihood isochrone fit: each part of the isochrone predicts a number of stars (Kroupa 2001 mass function, 30 % binaries, differential extinction, field stars modelled from the real field of the same query); weak priors from the Gaia parallax and the catalogue extinction; bootstrap uncertainties
* Colour-dependent Gaia extinction coefficients (Gaia Collaboration, Babusiaux et al. 2018)
* Open clusters: MIST v1.2 isochrones; globular clusters: α-enhanced MIST v2.5 isochrones ([α/Fe] = +0.4), [Fe/H] from Harris (1996, 1997 rev.), reference parallax from Vasiliev & Baumgardt (2021) – the compact grid and both tables ship with the program
* Comparison with Cantat-Gaudin et al. 2020 and Hunt & Reffert 2023 (row matched by name, then by motion and parallax)
* *To be checked* flags: age or extinction at the limit, distance at the edge of the parallax range, ambiguous age, many field stars among the members
* Window in Italian or English; cards always in English (3-page PDF, PNG, CSV, JSON) and `00_summary.pdf`; adjustable text size 100–200 %
* Docker job with retries when the network drops, resumable state, low priority

## Tested on real data

Full NAS run of version 2.1 (548 clusters analysed, 30 November 2026):

| | Result |
|---|---|
| Open clusters without flags, log age within 0.3 dex of Cantat-Gaudin+2020 | 88.5 % (scatter 0.13 dex, median offset 0.00) |
| Open clusters, log age within 0.3 dex of at least one catalogue | 88 % |
| Extinction A_V vs Cantat-Gaudin+2020 (25-cluster test set) | median offset +0.01 (version 1.8: +0.48) |
| Globular clusters, median age | 12.6 Gyr (47 Tuc and M 13 11.2 Gyr; M 92 and NGC 6397 12.6 Gyr) |
| Globular clusters at the 14.1 Gyr limit | 38 of 88 |

Known limits: young clusters (below ~30 Myr) only reach 62 % within 0.3 dex, mostly because many field stars remain among the members (they are flagged *many field stars*). Globular ages tend to come out about 1 Gyr old, within the usual 1–2 Gyr uncertainty of isochrone ages.

> **Language note.** The interface is in **Italian or English** (menu «Lingua», large adjustable text); plots, PDF/PNG cards and scientific output are always in **English**. Code comments are in Italian. The original Italian guide is [`LEGGIMI.txt`](LEGGIMI.txt).

**Version:** 2.1 (2026-11-29). **Status:** **Stable**: built and self-tested on the PC; full NAS run of 939 clusters completed on 2026-11-30.

## Quick start

Requirements: Python 3.10+ (tested with Python 3.14 on Ubuntu) with `tkinter` (Ubuntu: `sudo apt install python3-tk`) and Docker for the server part.

```bash
git clone https://github.com/EDOKILLER/hr-diagrams.git
cd hr-diagrams
python3 -m pip install -r requirements.txt

python3 diagrammi_hr.py --autotest
python3 diagrammi_hr.py --analizza "NGC 2682"   # one cluster from the terminal
python3 diagrammi_hr.py        # opens the window
```

### Standalone executable

`bash crea_eseguibile_ubuntu.sh` builds a single-file executable with PyInstaller in a temporary virtual environment, runs the self-test, and adds the program with its icon to the application menu and the desktop (first time on GNOME: right-click → *Allow launching*).

The build scripts were written for the author's machine: check the paths at the top before running them.

### Server / NAS part

The `nas/` folder runs in a `python:3.12` Docker container (tested on a UGREEN NAS with UGOS Docker, any Linux box works). Copy the files into the shared folder, edit the volume path in `nas/docker-compose.yml`, and deploy it; the container installs its libraries on first start and runs at the lowest CPU and disk priority. Step-by-step Italian instructions: `nas/LEGGIMI_NAS.txt`.

## Data sources and acknowledgements

Data are downloaded at run time from public services. If you publish results, please follow their acknowledgement policies:

* [ESA Gaia archive](https://gea.esac.esa.int/archive/)
* [VizieR catalogue service, CDS, Strasbourg (the Harvard mirror is used)](https://vizier.cds.unistra.fr/)
* [MESA Isochrones and Stellar Tracks](https://waps.cfa.harvard.edu/MIST/) v1.2 and [v2.5](https://mist.science/) (Dotter et al. 2026, α-enhanced models)
* Cantat-Gaudin et al. 2020 (A&A 640, A1) and Hunt & Reffert 2023 (A&A 673, A114), via VizieR
* Harris 1996 (AJ 112, 1487; 1997 revision, VizieR VII/202) and Vasiliev & Baumgardt 2021 (MNRAS 505, 5978, VizieR J/MNRAS/505/5978): the files `harris_globulari.csv` and `parallassi_globulari.csv` are compact extracts of these catalogues
* [NASA/IPAC Infrared Science Archive: 2MASS, WISE, Spitzer, Euclid, Planck](https://irsa.ipac.caltech.edu/)

The file `openngc_compatto.csv` is a compact copy of [OpenNGC](https://github.com/mattiaverga/OpenNGC) by Mattia Verga, licensed under CC BY-SA 4.0 (see `OpenNGC_licenza_CC-BY-SA-4.0.txt`); it keeps that licence, not the BSD licence of the code.

This project is independent and not endorsed by any of these institutions.

## License

Code: [BSD 3-Clause](LICENSE) © 2026 Edoardo Battistel. You can use, modify and redistribute it, also commercially, as long as you keep the copyright notice; the author's name may not be used to promote derived works without permission. If you use it in research, see [`CITATION.cff`](CITATION.cff).

---
Part of a series of astronomy programs by Edoardo Battistel — see also [X-rays from Black Holes](https://github.com/EDOKILLER/x-rays-from-black-holes) and the other repositories on [this profile](https://github.com/EDOKILLER?tab=repositories).

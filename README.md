# prospect-hub

A self-hosted web app where an exploration team keeps one shared, versioned register of its oil and gas prospects. Each prospect has probabilistic volumes, a geological chance of success and an expected value, and every change is traced to who made it and why. There is also a portfolio view, and a login-protected feature service shows the prospects on a map in ArcGIS Pro, QGIS and GeoLibre.

![CI](https://github.com/mvittorio-dev/prospect-hub/actions/workflows/ci.yml/badge.svg)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

![inventory](docs/figures/inventory.png)

## Background

In many companies, especially small and mid-size ones, prospect information lives in spreadsheets emailed between geologists, managers and partners. Versions diverge, risk factors are applied inconsistently, nobody can say which numbers went to the investment committee, and the map in the GIS is out of date. Structured, consistent prospect evaluation (Otis & Schneidermann 1997; Rose 2001) only works if everyone uses the same inputs and the history is kept. Prospect Hub is a small server the company runs itself, so the data stays on its own network.

## Features

- **Prospect register:** basin, block, play, status (lead → prospect → drill-ready → drilled), location, owner.
- **Probabilistic volumetrics:** inputs are entered as 80% ranges, then a 20,000-iteration Monte Carlo gives in-place and recoverable P90 / P50 / P10 / mean (oil in MMbbl, gas in Bcf).
- **Chance of success:** the product of source, reservoir, trap, seal and timing/migration factors; also the risked mean and EMV = Pg × NPV − (1 − Pg) × dry-hole cost.
- **Versions and audit trail:** every edit creates an immutable version with a change note. The audit log records who did what and when, and a discussion thread sits on each prospect.
- **Portfolio:** expected number of discoveries, chance of no discovery and the total-volume distribution, separately for oil and gas.
- **Roles:** viewer (read and comment), editor (create and version) and admin (users and audit log). Passwords are stored as PBKDF2 hashes; sessions are signed.
- **API and exports:** JSON API with token or Basic auth, plus CSV and GeoJSON exports.
- **GIS:** an authenticated OGC API – Features service at `/ogc`, plus plug-ins for ArcGIS Pro, QGIS and GeoLibre.

![prospect](docs/figures/prospect.png)

## Quick start

```bash
pip install -e ".[dev]"
export PROSPECTHUB_SECRET=$(python -c "import secrets; print(secrets.token_hex(32))")
prospecthub init --admin alice          # prompts for a password
prospecthub demo-data                   # five fictitious prospects to explore
prospecthub serve                       # http://127.0.0.1:8000
python examples/demo.py                 # evaluation and risk-reward chart without the server
```

To run it as a company deployment with PostgreSQL:

```bash
echo "POSTGRES_PASSWORD=...  PROSPECTHUB_SECRET=..." > .env
docker compose up -d && docker compose run --rm app prospecthub init --admin alice
```

Put it behind your HTTPS reverse proxy and, ideally, your single sign-on provider. The built-in login is designed for a private network.

## GIS: ArcGIS Pro, QGIS and GeoLibre

The OGC API – Features service at `http://<server>:8000/ogc` uses the same logins and roles as the web app (HTTP Basic):

- **ArcGIS Pro:** Insert > Connections > Server > *New OGC API Server*, entering the URL and your username/password. Or add `integrations/arcgis_pro/ProspectHub.pyt` to copy the prospects into a geodatabase.
- **QGIS:** add a *WFS / OGC API – Features* connection with your credentials, or install the plugin in `integrations/qgis/`.
- **GeoLibre:** install the plugin in `integrations/geolibre/prospect-hub/`, or open an export (`prospecthub export layers/ --format parquet`).

Prospects without coordinates are kept in the register but left off the map. See [`integrations/README.md`](integrations/README.md).

## Method notes and limits

- Positive inputs (gross rock volume) are lognormal and fractions are truncated normals, each fitted to the 10th and 90th percentiles you enter. Equal low and high values give a deterministic input. A unit test checks the deterministic case against a hand calculation.
- Risk factors are multiplied as independent probabilities, and the portfolio treats prospects as independent. Prospects sharing a play are correlated in reality. Handle shared play risk deliberately, as Rose (2001) describes, before relying on portfolio probabilities.
- Volumes are prospective resources in the SPE-PRMS sense: report them with their chance of success, and never add them to reserves or contingent resources.

## Learning with this repo

If you are studying exploration risk or building data applications, this repo doubles as a course module: Monte Carlo volumetrics and chance of success, shared play risk, and the engineering behind authentication, audit trails and concurrent edits. The questions and exercises are in [LEARNING.md](LEARNING.md), with answer sketches you can open after trying them. Corrections and better answers are welcome.

## References

- Otis, R. M., & Schneidermann, N. (1997). A process for evaluating exploration prospects. *AAPG Bulletin*, 81(7), 1087–1109. https://doi.org/10.1306/522B49F1-1727-11D7-8645000102C1865D
  The structured prospect-evaluation process (geological risk factors, probabilistic volumes, economics on a consistent basis) that the data model and `evaluation.py` follow.
- Rose, P. R. (2001). *Risk Analysis and Management of Petroleum Exploration Ventures* (AAPG Methods in Exploration 12). American Association of Petroleum Geologists. https://doi.org/10.1306/Mth12792
  Standard reference for chance of success, expected value and portfolio thinking; the basis of the EMV and portfolio calculations.
- Society of Petroleum Engineers et al. (2018). *Petroleum Resources Management System* (PRMS, revised June 2018).
  Defines prospective resources and how they must be reported, which the app's labels and warnings follow.

## Citation and license

See [`CITATION.cff`](CITATION.cff). MIT-licensed.

---
Maintained by Michele Vittorio.

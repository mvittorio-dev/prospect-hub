# Technical notes

How Prospect Hub is built, what the evaluation assumes, and what to check before relying on it. Each section points to the code. Corrections are welcome as issues or pull requests.

To try the numbers below: `pip install -e ".[dev]"` and `python examples/demo.py` (evaluation only), or `prospecthub init --admin you`, `prospecthub demo-data` and `prospecthub serve` for the full app. All prospects in the demo data are fictitious.

---

## 1. Architecture

*Code:* [`app.py`](src/prospecthub/app.py), [`db.py`](src/prospecthub/db.py), [`ogcapi.py`](src/prospecthub/ogcapi.py), [`docker-compose.yml`](docker-compose.yml), [`integrations/`](integrations/).

- **One server process (FastAPI)** serves three interfaces from the same code and the same permission checks:
  - server-rendered HTML pages for people;
  - a JSON API (`/api/...`) for scripts and other systems;
  - an OGC API - Features service (`/ogc`) for GIS clients.

  There is no separate JavaScript frontend, so there are fewer moving parts to run and secure.
- **Database.** SQLAlchemy, with SQLite by default (one file, fine for a pilot) and PostgreSQL in production through `DATABASE_URL`. The code is the same for both.
- **Data model:**
  - `Prospect` holds identity and location.
  - `ProspectVersion` holds immutable inputs and results. Every edit appends a version; nothing is overwritten.
  - `Comment` and `AuditLog` record the discussion and every action.
- **GIS.** ArcGIS Pro, QGIS and GeoLibre connect to the OGC API with the same logins. The plug-ins are thin convenience layers; CSV, GeoJSON and Parquet exports cover offline use.
- **Trade-offs.** Self-hosted and standards-based, so data stays on the company network and is not tied to one GIS vendor. Server-rendered pages are less interactive, and SQLite does not handle many concurrent writers well.

**Request path for an update** (`PUT /api/prospects/{id}`):

1. authentication (`user_from_request`);
2. authorisation (`need("editor")`);
3. validation of the inputs (`ProspectInputs.validate`);
4. Monte Carlo evaluation;
5. new `ProspectVersion` and `AuditLog` row, written in the same transaction.

A version check against `expected_version` runs before step 3 (see [Concurrent edits](#concurrent-edits)). If validation fails, the request stops before the transaction, so no version and no audit entry are written.

---

## 2. Monte Carlo evaluation

*Code:* `sample_lognormal()`, `sample_fraction()`, `evaluate()` and `portfolio()` in [`evaluation.py`](src/prospecthub/evaluation.py).

### Method

- **Volumetrics.** In place = GRV × N/G × φ × (1 − Sw) / FVF; recoverable = in place × recovery factor.
- **Inputs as ranges.** Each uncertain input is entered as a P90-P10 range (80% confidence), and a distribution is fitted through it:
  - lognormal for gross rock volume (positive, right-skewed);
  - truncated normal for fractions (net-to-gross, porosity, water saturation, recovery), kept inside [0, 1] by resampling.
- **Sampling.** 20,000 draws per input. Results follow the **exceedance convention**: P90 is the value exceeded with 90% probability (the 10th percentile, the low case). Volumes are reported as P90 / P50 / P10 and the mean.
- **Chance of success (Pg)** is the product of source, reservoir, trap, seal and timing/migration. It is separate from the volume distribution, which describes the volume *if* the prospect works.
- **Economics.** Risked mean = Pg × mean. EMV = Pg × NPV − (1 − Pg) × dry-hole cost.
- **Checks.** The P10/P90 ratio measures uncertainty; ratios of 10 or more are common for prospects, and a very narrow range usually means overconfident inputs. Swanson's mean (0.3·P90 + 0.4·P50 + 0.3·P10) is a quick check on the simulated mean.

### Worked example

```python
from prospecthub.evaluation import ProspectInputs, evaluate
inp = ProspectInputs(risk={"source": 0.8, "reservoir": 0.6, "trap": 0.7, "seal": 0.7, "timing_migration": 0.9},
                     npv_success_musd=300, dry_hole_cost_musd=40)
r = evaluate(inp)
print(r["pg"], r["emv_musd"], r["p10_p90_ratio"])
```

Pg = 0.8 × 0.6 × 0.7 × 0.7 × 0.9 = 0.2117. EMV = 0.2117 × 300 − 0.7883 × 40 ≈ 31.97 MUSD. The P10/P90 ratio of recoverable volumes is about 9.7.

### Assumptions to keep in mind

- **Inputs are sampled independently.** In real rocks, porosity and water saturation are usually negatively correlated (higher porosity, lower Sw). Since the volume uses φ × (1 − Sw), that correlation pushes the two factors in the same direction and *widens* the range. The current results may therefore understate the spread. A Gaussian copula is the usual way to add correlation.
- **Risk factors are independent** of each other.
- **The portfolio treats prospects as independent.** For prospects in the same play this overstates the chance of at least one discovery. Example: three prospects with Pg = 0.3 each, where 0.5 is shared play risk and 0.6 is prospect-specific. Treated as independent, P(at least one discovery) = 1 − 0.7³ ≈ 0.66. With the shared factor, all three fail together when the play fails, and P(at least one) = 0.5 × (1 − 0.4³) ≈ 0.47. Rose (2001) covers separating play risk from prospect risk. A play level between prospect and portfolio is on the list of improvements.

### Reporting

Results are *prospective resources* under the SPE-PRMS. They must never be added to reserves or contingent resources, and every exported number should carry that label and the chance of success.

---

## 3. Security and data integrity

*Code:* [`security.py`](src/prospecthub/security.py), `need()` and `audit()` in `app.py`, `save_version()`.

- **Passwords:** PBKDF2-SHA256, random 16-byte salt, 310,000 iterations, constant-time comparison (`hmac.compare_digest`). Plain passwords are never stored.
- **Sessions and API tokens:** HMAC-SHA256 over "username | expiry", keyed by `PROSPECTHUB_SECRET`. Without that variable a random per-process key is used, so all sessions end on restart. HTTP Basic is accepted for GIS clients.
- **Roles:** `viewer < editor < admin`; every route declares its minimum role with `Depends(need(...))`. Viewers read and comment, editors create and version, admins manage users and read the audit log.
- **Audit trail:** every create and update writes an `AuditLog` row in the same transaction as the change. Versions are append-only, so any number shown to an investment committee can be reproduced.

### Concurrent edits

Two people can open the same prospect and save at the same time. Three safeguards keep versions consistent:

1. **Version check (optimistic locking).** The edit form carries the version it was opened at, and API clients can send `"expected_version": N` with `PUT /api/prospects/{id}`. If someone else has saved since, the app answers HTTP 409 Conflict and nothing is written; the user reloads, reviews the other change and saves again. API clients that omit `expected_version` are not checked, so older scripts keep working.
2. **Unique version numbers.** The database has a unique constraint on `(prospect_id, version)`, and the next number is read from the database at save time. If two saves still race, the second commit fails and is reported as a 409.
3. **Older databases.** For a database created before the constraint existed, the app adds a unique index on start-up. If that database already holds duplicate version numbers, it leaves them untouched and prints a warning listing them, so an admin can review them.

### Input checks

Inputs of the wrong type or shape (text where a number is expected, a range with one value, NaN or infinite values, unknown risk factor names, a negative dry-hole cost, latitude or longitude out of range, an unknown status) are rejected with HTTP 422 and a readable message, from the API and the web forms alike. A risk factor left out counts as 1.0 (not risked), as in the default inputs, and is stored explicitly so the saved version shows every factor.

### Before a real deployment

- Put the app behind HTTPS and the company's single sign-on.
- Set and rotate `PROSPECTHUB_SECRET`.
- Add rate limiting on login.
- Back up the database.
- Limit OGC access to the roles that need it.

The OWASP Cheat Sheet Series (password storage, session management, authorisation) is a practical checklist.

---

## References

See the [README](README.md#references): Otis & Schneidermann (1997) on prospect evaluation, Rose (2001) on risk, expected value and portfolios, and the SPE-PRMS (2018) on resource classification.

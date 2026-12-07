# Learning with Prospect Hub

These are the questions and exercises I use when teaching with this repo. They are meant for students, but anyone interested in exploration risk analysis or in building a small, secure data application is welcome to use them. Each question points to the code where the idea lives. The answer sketches are short and deliberately incomplete: try first, then open them. If you find a better answer or a mistake, please open an issue or a pull request.

**Before you start:** `pip install -e ".[dev]"`, then `python examples/demo.py` (evaluation only). For the full app: `prospecthub init --admin you`, then `prospecthub demo-data`, then `prospecthub serve`. All prospects in the demo data are fictitious.

**Levels:** ● foundations · ●● working with the code · ●●● open-ended

---

## 1. Architecture

### 1.1 ● Explain the architecture. How do the web interface, the server, the database and the GIS components communicate, and why this design?

*Look at:* [`app.py`](src/prospecthub/app.py), [`db.py`](src/prospecthub/db.py), [`ogcapi.py`](src/prospecthub/ogcapi.py), [`docker-compose.yml`](docker-compose.yml) and [`integrations/`](integrations/).

<details><summary>Answer sketch</summary>

- **One server process (FastAPI)** serves three interfaces from the same code and the same permission checks:
  - server-rendered HTML pages for people;
  - a JSON API (`/api/...`) for scripts and other systems;
  - an OGC API - Features service (`/ogc`) for GIS clients.

  There is no separate JavaScript frontend. That is deliberate: fewer moving parts for a small company to run and secure.
- **The database is reached through SQLAlchemy.** By default it is SQLite (a single file, fine for a pilot). In production it is PostgreSQL, through `DATABASE_URL` in `docker-compose.yml`. The ORM keeps the code the same for both.
- **The data model:**
  - `Prospect` holds identity and location.
  - `ProspectVersion` holds immutable *inputs* and *results*. Every edit appends a version and nothing is overwritten.
  - `Comment` and `AuditLog` record the discussion and every action.
- **GIS.** ArcGIS Pro, QGIS and GeoLibre connect to the standard OGC API with the same logins. The plug-ins are thin convenience layers. Exports (CSV, GeoJSON, Parquet) cover offline use.
- **Why this design.** It is self-hosted, so confidential data stays on the company network. It uses open standards, so it is not tied to one GIS vendor. It is small enough for one person to audit. The trade-offs: server-rendered pages are less interactive, and SQLite does not handle many concurrent writers well.
</details>

### 1.2 ●● Draw the request path

Draw the path of `PUT /api/prospects/3` from the HTTP request to the database row. Mark where authentication happens (`user_from_request`), where authorisation happens (`need("editor")`), where validation happens (`ProspectInputs.validate`), where the Monte Carlo runs, and where the audit entry is written. What happens to the audit entry if validation fails?

---

## 2. Monte Carlo evaluation

### 2.1 ● How is Monte Carlo simulation used to evaluate a prospect? Which distributions are used, how is uncertainty modelled, and how do you read the results?

*Look at:* `sample_lognormal()`, `sample_fraction()`, `evaluate()` and `portfolio()` in [`evaluation.py`](src/prospecthub/evaluation.py).

<details><summary>Answer sketch</summary>

- **Volumetrics.** Hydrocarbons initially in place = GRV × N/G × φ × (1 − Sw) / FVF, then × recovery factor for recoverable volumes.
- **Inputs as ranges.** Each uncertain input is entered as a P90-P10 range (80% confidence), and a distribution is fitted through it:
  - *Lognormal* for gross rock volume: positive and right-skewed, because volumes multiply.
  - *Truncated normal* for fractions (net-to-gross, porosity, water saturation, recovery), kept inside [0, 1] by resampling.
- **Sampling.** 20,000 draws from each input are combined, giving a distribution of volumes. The **exceedance convention** applies: P90 is the value exceeded with 90% probability, so it is the 10th percentile and the pessimistic end. Volumes are reported as P90 / P50 / P10 and the mean.
- **Chance of success (Pg)** is the product of source, reservoir, trap, seal and timing/migration. It is *separate* from the volume distribution, which describes the volume *if* the prospect works.
- **Reading the results:**
  - Risked mean = Pg × mean.
  - EMV = Pg × NPV − (1 − Pg) × dry-hole cost.
  - The P10/P90 ratio measures uncertainty. Ratios of 10 or more are common for prospects; a very narrow range is a warning sign of overconfidence.
  - *Swanson's mean* (0.3·P90 + 0.4·P50 + 0.3·P10) is a quick check on the Monte Carlo mean.
- **Assumptions to state.** The inputs are sampled independently (in reality porosity and Sw are correlated), the risk factors are independent, and the portfolio treats prospects as independent.
</details>

### 2.2 ●● Run it, then break the independence assumption

```python
from prospecthub.evaluation import ProspectInputs, evaluate
inp = ProspectInputs(risk={"source": 0.8, "reservoir": 0.6, "trap": 0.7, "seal": 0.7, "timing_migration": 0.9},
                     npv_success_musd=300, dry_hole_cost_musd=40)
r = evaluate(inp)
print(r["recoverable"], r["pg"], r["emv_musd"], r["p10_p90_ratio"])
```

1. Check that Pg is the product of the five factors and that EMV matches the formula.
2. In a high-porosity rock, water saturation tends to be lower, so porosity and Sw are *negatively* correlated. Write a version of `evaluate()` that samples them with correlation −0.6, for example through a Gaussian copula.
3. Does the P10/P90 ratio get wider or narrower? Why does the sign of the correlation matter?

### 2.3 ●● Shared play risk in the portfolio

`portfolio()` treats prospects as independent. Take three prospects in the same play, each with Pg = 0.3, of which 0.5 is shared play risk (the play works or it does not) and 0.6 is prospect-specific (0.5 × 0.6 = 0.3).

- Simulate the chance of no discovery with and without the shared factor.
- Explain to a manager why "three 30% prospects give a 66% chance of at least one discovery" is wrong here.

<details><summary>Hint</summary>

Independent: 1 − 0.7³ ≈ 0.66. With the shared play factor, if the play fails (probability 0.5) all three fail together. So P(at least one) = 0.5 × (1 − 0.4³) ≈ 0.47. Rose (2001) covers how to separate play risk from prospect risk.
</details>

---

## 3. Production engineering

### 3.1 ● How are authentication, role-based authorisation and audit trails implemented?

*Look at:* [`security.py`](src/prospecthub/security.py), `need()` and `audit()` in `app.py`.

<details><summary>Answer sketch</summary>

- **Passwords** are hashed with PBKDF2-SHA256: a random 16-byte salt and 310,000 iterations, compared in constant time (`hmac.compare_digest`). The plain password is never stored.
- **Sessions and API tokens** are an HMAC-SHA256 signature over "username | expiry", keyed by `PROSPECTHUB_SECRET`. Without that variable a random per-process key is used, so all sessions end on restart. HTTP Basic is accepted for GIS clients.
- **Authorisation.** Roles are ordered `viewer < editor < admin`, and every route declares the minimum role with `Depends(need(...))`. Viewers can read and comment, editors can create and version, admins manage users and read the audit log.
- **Audit trail.** Every create and update writes an `AuditLog` row in the *same transaction* as the change, so you cannot get one without the other. Versions are append-only, so any past number shown to an investment committee can be reproduced.
- **For a real deployment:** put the app behind HTTPS and the company's single sign-on (SSO), rotate the secret, add rate limiting on login, and back up the database.
</details>

### 3.2 ●●● Two people edit the same prospect at once. How do you protect integrity?

Read `save_version()`: the new version number is `latest + 1`, computed in Python.

- What can happen if two editors submit at the same moment?
- Is there a database constraint that would catch it?

<details><summary>Answer sketch</summary>

- **The race.** Both requests can read version 4 and both write version 5. You end up with two "v5" rows, or one silently hides the other in the summary. Nothing in the schema prevents it.
- **Fixes, from simplest:**
  - *Unique constraint* on `(prospect_id, version)`. The second write fails and the user retries. It is the database's job to guarantee this.
  - *Optimistic locking.* The client sends the version it edited (an `If-Match` header or an `expected_version` field). The server rejects with HTTP 409 Conflict if the latest version has moved on, and the user sees the other person's change before re-applying their own.
  - *Row locking* inside the transaction: `SELECT ... FOR UPDATE` on the prospect row in PostgreSQL. Simple, but it holds locks while the Monte Carlo runs. To avoid that, compute the results first and lock only for the write.
- **SQLite** serialises writers at the file level. That avoids some races but not this logical one.
- **Exercise:** add the unique constraint and an `expected_version` check, and write a test that fires two concurrent updates and asserts that exactly one succeeds.
</details>

---

## 4. Going further

- ●●● Add **correlated inputs** and a **tornado chart** showing which input drives the spread of recoverable volumes.
- ●●● Add an **aggregation level** between prospect and portfolio: the play, with its shared risk.
- ●●● **Reporting rules.** Under the SPE-PRMS, why must prospective resources never be added to reserves? What label and caveats should every exported number carry?
- ●●● **Threat model.** List what an attacker on the company network could try (stolen session cookie, brute-force login, SQL injection, overly broad OGC access). Which of these does the current code address, and what would you add first?

## Further reading

The references in the [README](README.md#references): Otis & Schneidermann (1997) on the prospect-evaluation process, Rose (2001) on risk, expected value and portfolios, and the SPE-PRMS (2018) on resource classification and reporting. For the security side, the OWASP Cheat Sheet Series (password storage, session management, authorisation) is a practical free companion.

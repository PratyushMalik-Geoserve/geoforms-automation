# RUNBOOK — start here if you're not sure what's going on

This is the plain-English guide to the project: what each piece does, what to
check, what to fill in, and how to test the mapping. If you read one doc, read
this one.

---

## 1. The whole thing in one picture

```
        ┌─────────────┐   ┌──────────────┐   ┌───────────────┐   ┌─────────────┐   ┌──────────────┐
 STEP:  │  1. FETCH   │──▶│  2. SELECT   │──▶│  3. MAP+BUILD │──▶│ 4. ENCRYPT  │──▶│  5. EMAIL    │
        └─────────────┘   └──────────────┘   └───────────────┘   └─────────────┘   └──────────────┘
 does:   download the      pick the ONE       turn that row into   turn the form     send it to
         vessel's CSVs      row for the day    the form's fields    object into the   forms@geoserves
         from Databricks    (e.g. the noon     using the mapping    encrypted "code"  .com via Graph
         into data/         entry for July13)  file + transforms                      (or write .eml)
        ────────────────   ───────────────    ──────────────────   ───────────────   ───────────────
 code:   fetch.py           selection.py       mapping.py +         codegen.py        emailbody.py +
                                               transforms.py +                        graph_mailer.py
                                               formobject.py
```

Everything is stitched together by `pipeline.py`, and you drive it with the
`geoforms` command (`python -m geoforms ...`).

**One run = one vessel + one report type (noon/arrival/departure/bunker) + one date.**

### Which file does what (you rarely need to open these)

| File | Its one job |
|------|-------------|
| `geoforms/fetch.py` | Download the CSVs from Databricks into `data/<vessel>/`. |
| `geoforms/datastore.py` | Load those CSVs so the rest of the code can read them. |
| `geoforms/selection.py` | Pick the single row that becomes the report for a date. |
| `geoforms/formspec.py` | Read the HTML form → field names, types, dropdown options, recipient. |
| `mappings/*.yaml` | **You edit these.** Which CSV column feeds which form field. |
| `geoforms/transforms.py` | The unit conversions (metres→nm, kg→MT, °→DMS, …). |
| `geoforms/formobject.py` | Combine mapping + row + form → the finished form object. |
| `geoforms/codegen.py` | Encrypt the form object → the "code" (matches the form's JS exactly). |
| `geoforms/emailbody.py` | Build the subject + readable body + code block + `.eml`. |
| `geoforms/graph_mailer.py` | Send the email via Microsoft Graph. |
| `geoforms/pipeline.py` | Runs steps 1→5 in order. |
| `geoforms/cli.py` | The `geoforms` command you type. |

---

## 2. PART A — Things to CHECK from your end

Run these from inside the repo folder. `PY` below = your Python
(`.\.venv\Scripts\python.exe`, or `python` if the env is active).

| # | Check | Command | What "good" looks like |
|---|-------|---------|------------------------|
| A1 | Python + deps installed | `python -c "import delta_sharing, cryptography, yaml, msal; print('ok')"` | prints `ok` |
| A2 | Tests pass (incl. the encryption parity test) | `python -m pytest -q` | `19 passed` |
| A3 | Vessels are configured | `python -m geoforms list` | lists `eagle_passos` + its reports |
| A4 | The form is found & parsed | `python -m geoforms explain --vessel eagle_passos --report noon --date 2026-07-13` | prints the field table (Part C) |
| A5 | A full dry run works | `python -m geoforms run --vessel eagle_passos --report noon --date 2026-07-13 --dry-run` | `[OK ]`, writes files to `output/` |
| A6 | The generated email looks right | open `output\eagle_passos\noon_2026-07-13.eml` (double-click) | opens a draft to forms@geoserves.com with the code block |
| A7 | The code decrypts back correctly | `python tools/decode_code.py output\eagle_passos\noon_2026-07-13.code.txt` | prints the form object as JSON |

If A1–A2 fail → environment problem (re-run `setup.ps1`). If A4–A7 fail →
read the error; it will name the file/field.

---

## 3. PART B — Things to FILL IN (credentials & config)

Nothing secret is in the code. You fill in **two files**, both gitignored.

### B1. `.env` — created by `setup.ps1` from `.env.example`  → open it in Notepad

| Variable | What to put | Where to get it |
|----------|-------------|-----------------|
| `AZURE_TENANT_ID` | your Entra/Azure AD tenant (directory) ID | Azure Portal → Entra ID → Overview |
| `AZURE_CLIENT_ID` | the app registration's client ID | Azure Portal → App registrations → your app |
| `AZURE_CLIENT_SECRET` | the client secret **value** | App registration → Certificates & secrets → New client secret |
| `GRAPH_SENDER` | the mailbox to send **from** (e.g. `noonreports@geoserves.com`) | your IT/Exchange admin |
| `RECIPIENT_OVERRIDE` | *(testing only)* your own email, to send to yourself first | leave blank in production |
| `DRY_RUN` | `true` while testing, `false` to actually send | — |

Full step-by-step for the Azure app registration is in
[`credentials/README.md`](credentials/README.md) (needs a tenant admin once).

### B2. `credentials/delta_sharing_profile.json` — the Databricks token

Created by `setup.ps1` from the example. Paste your real `bearerToken` and
`endpoint` (same values as your existing `cred_misc.json`). This is what lets
Step 1 (fetch) download the data.

> **That's all you fill in.** Everything else (which columns map to which fields,
> the recipient address, the form IDs) is either in the editable mapping YAML or
> read automatically from the HTML form.

---

## 4. PART C — How to TEST the mapping and verify the data is correct

This is the important part. You have the HTML form + the CSVs; here's how to
prove the transformation is right, **without sending anything**.

### The data flow for one field (example: latitude)

```
 CSV column          raw value        transform             form field value
 Latitude       ->   -0.40924773  ->  decimal_deg_to_lat -> "00 24' 33\" S"
 (logabstractentries)                 (transforms.py)        (goes into the code)
```

The mapping file says *which column* and *which transform*; `explain` shows you
the result of every one at once.

### Step-by-step

**C1. See every field's transformation at a glance:**

```
python -m geoforms explain --vessel eagle_passos --report noon --date 2026-07-13
```

You get a table like:

```
FORM FIELD                        SOURCE COLUMN(S)              RAW            -> FINAL VALUE          !
voyagenumber                      VoyageName                    02762CPZ-2     -> 2762                 ?
latitude                          Latitude                      -0.40924773    -> 00 24' 33" S
observeddistancesincelastreport   DistanceOverGround            166680.0       -> 90.00
mainwindforce                     WindForce                     9.346765       -> 09 STRONG GALE (snap<-9) ?
...
```

Read each row as: *"form field ← this CSV column's raw value, turned into this
final value."* A `?` in the last column means I flagged it as a **best guess**
you should confirm.

**C2. Confirm a value by hand.** Pick a field, look at the RAW value, and check
the FINAL value is the right conversion. E.g. `DistanceOverGround 166680 m` ÷
1852 = `90.0 nm` ✓. If a conversion is wrong, it's because of the *transform* or
*column* chosen — both are in the mapping file (see C4).

**C3. The ground-truth test (do this once per report type).** This proves the
whole code is byte-identical to what the real form produces:

1. Open `forms\eagle_passos\GeoPerform-EAGLE PASSOS.html` in a browser.
2. Fill in the Noon Report **by hand** using the same day's figures, click
   **Submit**, and copy the code shown in the preview dialog.
3. Decode BOTH and compare:
   ```
   python tools/decode_code.py "<paste the code from the browser>"   > browser.json
   python tools/decode_code.py output\eagle_passos\noon_2026-07-13.code.txt > pipeline.json
   ```
4. Diff `browser.json` vs `pipeline.json`. Every field that matches is proven
   correct. Every field that differs tells you exactly what to fix in the
   mapping — and confirms which of the `?` guesses were right.

**C4. Fix a mapping** (no Python needed). Open `mappings/noon_report.yaml` (or
`mappings/_common.yaml` for shared fields). Change the column or transform:

```yaml
enginedistance:
  source: DistanceThroughWater     # <- change to the right column
  transform: meters_to_nm          # <- or a different transform
```

Available transforms are listed in [`mappings/README.md`](mappings/README.md).
Re-run `explain` to see the effect immediately. When you've confirmed a `?`
field, delete its `verify: true` line so it drops off the warning list.

**C5. When the table looks right**, do the dry run (`--dry-run`) and open the
`.eml`. When you're confident, set `DRY_RUN=false` (or use `--send`) to send for
real — ideally with `RECIPIENT_OVERRIDE` set to yourself for the very first send.

---

## 5. PART D — The CSV files, and which ones feed the mapping

Your extract has 10 CSVs. Three carry the real operational data. Here's what
each is and how it's used:

| CSV file | Rows (sample) | What it is | Used for |
|----------|---------------|------------|----------|
| **`logabstractentries`** | 43 | The **flattened "log abstract"** — one tidy row per event with 457 ready-to-use columns (drafts, ROB by fuel class, distances, consumptions, position, times). | ✅ **Primary source** for Noon/Arrival/Departure. This is what the mapping reads. |
| **`eventreports`** | 63 | The **raw event** behind each log-abstract row. Column `EventReportData` is a big nested blob (134 sections: per-engine, per-boiler, weather detail, berthings, speed orders, fuel ROBs by id…). Joins via `eventreports.Id == logabstractentries.EventId`. | ✅ **Now wired for the WEATHER block** (air temp, sea temp, barometric pressure, wind force/direction, sea height) via `table: eventdata`. More sections available on request. |
| **`fuels`** | **0 (empty)** | BDN / bunkering records (fuel grade, density, sulphur, BDN number…). | Needed for the **Bunker Report**. Empty in your sample, so the bunker mapping is a documented skeleton until a bunkering appears. |
| voyages, ships, managementdata, officers, operatingmaterials, configurations, billofladings | small/empty | Reference/dimension tables (vessel name, voyage, master, oil densities). | ships/officers used for identity & master's name; others available to mappings via `table:`. |

### Did I use all three? — honest answer

- **`logabstractentries`: yes, fully.** It's the correct primary source — it *is*
  the standardized noon abstract, already flattened and unit-consistent, so it's
  the cleanest thing to map from. The current mapping is built on it and works.
- **`eventreports.EventReportData`: now wired for the WEATHER block.** It's a
  *raw* view of the same events with things `logabstractentries` lacks. The
  weather fields (`airtemp`, `seatemp`, `barpressure`, `mainwindforce`,
  `winddirection`, `seaheight`) are mapped from it in `mappings/_common.yaml`
  using `table: eventdata` and a dotted path (e.g.
  `source: Weather.AirTemperature`). Units there are different and converted by
  transforms — **Kelvin** → °C (`kelvin_to_celsius`), **Pascal** → bar
  (`pa_to_bar`), **radians** → degrees, Beaufort as-is. The reader
  (`geoforms/eventdata.py`) handles both the Python-repr blob (as in your sample
  CSVs) and clean JSON. Still available but not yet wired: per-engine/boiler
  hours, speed orders, berthings — ask if you want those too.
- **`fuels`: empty**, so the Bunker Report can't be exercised with this extract.

To point any field at the raw event data, add `table: eventdata` and a dotted
path, e.g. `swellheight: {source: Weather.Swell1WaveHeight, table: eventdata}`.

---

## 5b. The trigger model (`poll`) — how new reports flow

The real entry point for automation is **`poll`**, which processes **every new
report since the last run** (handles many reports/events arriving in one update):

```
python -m geoforms poll --vessel eagle_passos --fetch --dry-run
python -m geoforms poll --vessel all --fetch --send        # live
```

How it decides what's new (points 7 & 10):

- **Report triggers only.** A Geoforms *report* (`NoonSea` / `NoonPort*` = Noon,
  `EndOfSeaPassage` = Arrival, `BeginOfSeaPassage` = Departure) triggers an email.
  Everything else (`Arrival`, `Departure`, `Stoppage*` …) is an **event** that is
  *folded into* a report, and never emails on its own. See `classification.py`.
- **Watermark.** Each report's `ReportingTime` advances a watermark stored in
  **`state/<vessel>.json`**, so the same report is never sent twice and only new
  ones are processed. Bunker reports use a separate `BdnDateTime` watermark on the
  fuels extract (point 4).
- **Event proration (point 10).** For each report, consumption over the window
  `[previous report, this report]` = the **drop in ROB**, split across the events
  in that window **proportional to each event's duration**. This fills the form's
  bunker-ROB (report totals) and event-ROB (per prorated event) tables. See
  `aggregate.py`.
- **Local state is required** because a trigger only fetches *new* rows — the
  *previous* report (needed for the coverage window + opening ROB) is kept in
  `state/<vessel>.json` and reused on the next trigger.
- **Source-row export (point 8).** The exact CSV rows used for each report are
  written to `output/<vessel>/source/<report>_<localtime>_<type>.csv` for the
  analyst to verify.

Ports: UNLOCODE → name is resolved via the GeoPerform SQL Server
(`ports.py`, creds in `.env`), cached to `state/ports_cache.json`, and falls back
to the CSV `PortName` when the DB is unavailable.

## 6. The commands you'll actually use

```powershell
# See the mapping result for a day (no side effects) — your main verification tool
python -m geoforms explain --vessel eagle_passos --report noon --date 2026-07-13

# Build everything and write a draft .eml (sends nothing)
python -m geoforms run --vessel eagle_passos --report noon --date 2026-07-13 --dry-run

# Decode any code back to JSON (compare pipeline vs. a real browser submission)
python tools/decode_code.py output\eagle_passos\noon_2026-07-13.code.txt
```

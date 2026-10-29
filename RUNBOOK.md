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
| A2 | Tests pass (incl. the encryption parity test) | `python -m pytest -q` | `41 passed` |
| A3 | Vessels are configured | `python -m geoforms list` | lists `eagle_passos` + its reports |
| A4 | The form is found & parsed | `python -m geoforms explain --vessel eagle_passos --report noon --date 2026-07-13` | prints the field table (Part C) |
| A5 | A full dry run works | `python -m geoforms run --vessel eagle_passos --report noon --date 2026-07-13 --dry-run` | `[OK ]`, writes files to `output/` |
| A6 | The generated email looks right | open `output\eagle_passos\eml\noon_2026-07-13.eml` (double-click) | opens a draft to forms@geoserves.com with the code block |
| A7 | The code decrypts back correctly | `python tools/decode_code.py output\eagle_passos\code\noon_2026-07-13.code.txt` | prints the form object as JSON |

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
   python tools/decode_code.py output\eagle_passos\code\noon_2026-07-13.code.txt > pipeline.json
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
| **`voyages`** | one row per passage | Voyage rows (one per passage, e.g. `2620` / `2620D`) with `SpeedOrders` (ordered speed in **m/s**) and `Stages` (ballast/laden, `TurnPort`). Fetched as a **full export** for the vessel's ShipId (no date window). | ✅ **CP / Ordered Speed** (`geoforms/speedorder.py`): the report's linked `SpeedOrderId`, else its voyage row's order. |
| ships, managementdata, officers, operatingmaterials, configurations, billofladings | small/empty | Reference/dimension tables (vessel name, master, oil densities). | ships/officers used for identity & master's name; others available to mappings via `table:`. |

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

## 5b. The daily run — end to end

The automation entry point is **`poll`** (Task Scheduler runs
`scripts/run_daily.ps1`, which calls `python -m geoforms poll --vessel all
--fetch --send`). What happens each day, per vessel:

**Step 1 — Fetch (incremental, gap-proof).** Downloads from Databricks Delta
Sharing filtered to this vessel's `ShipId` and a trailing time window. The window
**ends today and starts `hold_days + 7` days back (≈28 days)** so any report still
inside the hold window is re-pulled every run (nothing is missed after an outage);
`--since` extends the start further back for a manual backfill. Per-table
incremental key: `logabstractentries` = **`ReportingTime`** (when a report was
*submitted/received*), `fuels` = **`BdnDateTime`**. CSVs land in `data/<vessel>/`,
overwriting the window; every fetch is also archived day-wise under
`data/<vessel>/_archive/`.

**Step 2 — Find the NEW reports.** From `logabstractentries`, take the **report**
rows whose `Id` isn't already in the sent-list (`sent_ids`); `--since` bounds them
by local (event) date for a manual backfill. Only reports trigger emails:
`NoonSea` → Noon At Sea, `NoonPort`/`NoonRiver`/`NoonStoppage` → Noon In Port,
`EndOfSeaPassage` → Arrival, `BeginOfSeaPassage` → Departure. Everything else
(`Arrival`, `Departure`, `StoppageArrival`, `StoppageDeparture`, fuel changeover)
is an **event** folded into a report's event table, and `Bunkering` is ignored
(the Bunker report comes from the `fuels` table) — none email on their own
(`classification.py`).

**Missing-noon rule.** There must be a noon at 12:00 local every day. If a day
has **no noon** and the crew logged an **event at exactly 12:00** instead (e.g. a
berth `Departure` or a `StoppageArrival`), that event is promoted to the day's
noon (`StoppageArrival` → NoonStoppage; other port movements → NoonPort; anything
else takes At Sea / In Port from the last noon or passage report). It still acts
as the event on both sides: the noon's window ends with it, and the next report
starts from it (e.g. a 12:00 `Departure` still opens "Shifting from Last Berth to
Sea"). Not promoted: days that already have a noon, days whose 12:00 entry is a
`BeginOfSeaPassage`/`EndOfSeaPassage` (that report stands in for the noon), and
ignored types. A day with nothing at 12:00 cannot be filled. The original type is
kept in the row as `OriginalEventType` (`promote_missing_noons`).

**Step 3 — For each new report (in `ReportingTime` order):**
1. Coverage window = `(previous report, this report]`. The previous report comes
   from the fetched data, or from the `last_report` snapshot in state if it's
   older than the fetch window.
2. Aggregate (`aggregate.py`): the report total per fuel = **sum of the reported
   consumption** across the window (the **ROB drop is a validation figure only**).
   The event table is a **continuous, non-overlapping partition** of the window on
   the vessel's **local** timeline: cargo operations (Loading/Discharging) are read
   from `eventreports.EventReportData.CargoOperations` — reported once on their
   **closing Departure** event and **sliced into every report window they span** —
   and the remaining gaps are labelled from the bounding event rows (`Arrival`→
   Shifting to Berth, `Departure`→Shifting from Last Berth to Sea, `StoppageArrival`
   →Shifting to Anchorage, else Idle In Port). Distances are window sums;
   noon-at-sea speed is the window average.
3. Build the form object: map CSV columns → form fields, resolve the port
   (UNLOCODE → name via SQL, carried forward from the last arrival), carry the
   last cargo weight forward, snap selects, fill the bunker-ROB + event-ROB
   tables.
4. Encrypt → the code (AES, identical to the form's JS).
5. **Email #1** → the code to `forms@geoserves.com`.
6. **Email #2** (if `email.source_copy_to` / `SOURCE_COPY_TO` is set) → the raw
   source-data **CSV attached**, to the analyst copy address.
7. Write artifacts to `output/<vessel>/`: the code, the decrypted JSON, and (dry
   run) the `.eml`; and the exact raw rows used to
   `output/<vessel>/source/<report>_<localtime>_<type>.csv` (point 8).
8. Advance the watermark to this report's `ReportingTime`, save the report
   snapshot, and record its `Id`.

**Step 4 — Bunker reports.** From `fuels`, group the BDN rows by `BdnDateTime`
(one bunkering = one Bunker report) and send each one not yet in
`sent_bunkers` — tracked per bunkering exactly like `sent_ids`. `--since` /
`--until` bound the report's local date (the `Bunkering` event's LocalTime);
without them only the last `hold_days`+7 days are checked. A held bunker is
retried next run and does not stop the later ones.

The bunker's port comes from its own BDN location (`fuels.BdnLocation`), never
from the port call: (1) its UNLOCODE / port name in the ports master; else (2)
the closest master port within `ports.max_distance_nm` of the bunkering position
(the BDN location's own position, else the `Bunkering` event's) — this covers STS
spots reported with only a position and `OtherLocationName`; else (3) the
analyst's decision from the port review (6.14, Call ID `bunker:<BdnDateTime>`);
else HELD and listed in the port review CSV.

**Step 5 — Persist state** (`state/<vessel>.json`): report watermark, sent
report IDs, sent bunkerings (`sent_bunkers`), previous-report snapshot.

### Late-arriving / out-of-order data — "complete-or-hold"

The source stamps a whole submission **batch** with one `ReportingTime`, and
batches arrive **out of order by event date** — an event for July-10 can be
submitted July-27, *after* July-17's events are already in. So when a report is
first seen, its predecessor report and/or some window events may not have
arrived. With "send once", firing then would permanently drop them.

So a report is sent **only when its window is COMPLETE**:

- **Completeness signal.** Every row carries `DurationSinceLastReport` = the true
  gap to its immediate predecessor. Walking the timeline back from the report, if
  any `gap_to_previous_row > DurationSinceLastReport`, a row (predecessor report or
  event) is missing → **incomplete**. (Verified: settled data → 0 gaps; a
  mid-backfill snapshot correctly flags the hole.)
- **Genesis / window start.** A report at the very start of the fetched data whose
  own `DurationSinceLastReport` still points to a predecessor that isn't present is
  held — its window can't be anchored. In steady state the previous-report snapshot
  in `state` anchors it; a genuine first-ever report holds, then STUCKs for an
  analyst to confirm the start of tracking.
- **Cargo-op completeness.** A berth call's Loading/Discharging is reported only on
  its **closing Departure** event (`eventreports.CargoOperations` — commence +
  completion). So a report at a berth is held until that Departure arrives —
  otherwise its cargo events would be missing or the type mis-guessed. The last
  in-port report before a departure therefore holds until the vessel sails.
- **Hold + re-check.** Incomplete reports are **held** and re-evaluated every run
  (the fetch re-pulls a >`hold_days` window), and send **automatically** the
  moment their missing pieces arrive in a later batch.
- **Stuck → alert.** If a report is still incomplete after `hold_days` (default
  **21**), it is **never auto-sent** — it's flagged `STUCK` in the run output and
  an alert email goes to `email.source_copy_to`, so an analyst can chase the
  vessel and re-run (or force-send). Config: `completeness.hold_days`.
- **Sent-once.** State tracks `sent_ids`; a report is emailed exactly once.

### Why it can't miss data, and handles bursts (point 4)

- **Catch-up by design.** `poll` processes *every* report with `ReportingTime >
  watermark`, however many. If the API is down for days and then a week of
  reports arrive at once, the next run sends them all (each its own email), in
  submission order, and advances the watermark past each.
- **`ReportingTime` is the right key.** A late/back-dated report submitted today
  carries a recent `ReportingTime` even if its event `LocalTime` is days old, so
  the fetch (windowed on `ReportingTime`) still pulls it. The watermark-derived
  fetch start guarantees the rows are present even after a long outage.
- **Proration stays correct across runs.** The previous report needed for a
  report's window/opening ROB is kept in `state`, so a report processed in a
  later run still prorates against the right predecessor — this is exactly the
  "discharging shown on the last day" case (point 10): each day's row carries its
  own reported consumption, and the events tile each report's window.
- **Idempotent.** The watermark + processed IDs mean the same report is never
  emailed twice, even if the fetch window overlaps previous runs.

Ports: UNLOCODE → name via the GeoPerform SQL Server (`ports.py`, pure-Python
`pymssql`, creds in `.env`), cached to `state/ports_cache.json`; falls back to
the CSV `PortName`/UNLOCODE when the DB is unreachable.

## 6. Operating the sender — run scenarios

Everything real goes through **`poll`**. This is the recipe book — find the
scenario that matches your situation. All commands run from the repo root.

**Ports:** UNLOCODE→name resolution reads a **cached copy of the ports table**
(`state/ports_cache.json`), so runs need no DB connectivity. Refresh that cache
with **`--fetch-ports`** (pulls the whole table once, up front — like `--fetch
--fresh` for API data) whenever you're on a whitelisted host; otherwise the cache
is reused and any code not in it falls back to the source `PortName` or the raw
code. `GEOFORMS_SKIP_PORT_DB` is now just a hard offline guard: leave it `0`/blank
so `--fetch-ports` works; set it to `1` only to force fully offline (then
`--fetch-ports` is a no-op that reuses the cache).

### 6.1 Which command
| Command | Use it for | Tracks state? |
|---|---|---|
| `poll` | **all real sending** — processes every new report, applies complete-or-hold, dedupes, persists state | ✅ yes (only with `--send`) |
| `run` | debugging one (vessel, report, date) build | ❌ **no** — never for production |
| `fetch` | download data only | — |
| `explain` / `decode` | verify a mapping / decrypt a code | — |

### 6.2 Dry run vs real send — and the state file
- A run **sends and writes `state/<vessel>.json` only when you pass `--send`.**
  Anything else is a **dry run**: it emails nothing and saves no vessel state
  (it still refreshes `state/ports_cache.json`).
- **Artifacts are always written**, both dry-run and send, into per-type folders
  `output\<vessel>\{eml,code,json,source}\` — so every processed form has its
  exact `.eml`, encrypted `.code.txt`, decoded `.json`, and raw `source\*.csv` on
  disk even if the send later errors. (`json` presence = a form was built; on a
  `--send` run that means it was sent — see 6.13 to rebuild state from it.)
- So *if there's no `state/<vessel>.json` after a "test send", it was a dry run.*
  Check your inbox — if nothing arrived, you forgot `--send`. (`run` also never
  writes state, by design.)
- **State is saved INCREMENTALLY** — the moment each send succeeds (atomic write +
  `.bak`), and the file is created up front. A crash / Ctrl-C / throttle-abort in
  the middle of a vessel **cannot lose or re-send** the reports already sent; the
  next run resumes from exactly where it stopped. (Before this fix, state saved
  only at the end, so an interruption discarded the whole vessel's progress and
  the next run re-sent it — the cause of the earlier duplicates.)
- State path is `<repo>\state\<vessel>.json`, fixed regardless of where you run
  from. **Delete it to reset** the sent-list + watermark.

### 6.3 The flags that bound a run
| Flag | Meaning |
|---|---|
| `--fetch` | download fresh data first (poll pulls a window ≥ `hold_days`+7 back, or bounded by `--since`/`--until`) |
| `--fetch-ports` | refresh the whole ports table from the SQL Server into `state/ports_cache.json` once, up front (needs `GEOFORMS_SKIP_PORT_DB` unset + a whitelisted host); otherwise the cached table is reused |
| `--fresh` | with `--fetch`, re-download instead of reusing cached CSVs |
| `--since YYYY-MM-DD` | process reports whose **local (event) date** ≥ this; also sets the fetch window start (minus a `hold_days` completeness buffer). The manual-backfill lower bound. |
| `--until YYYY-MM-DD` | process reports whose **local (event) date** ≤ this; also **caps** the fetch window at `until`+buffer instead of pulling up to today. The manual-backfill upper bound — see 6.6. |
| `--limit N` | cap the **performance reports** (noon/arrival/departure) to N this run — **`--limit 0` = none, i.e. bunker reports only**. Bunkers are a separate pass and are never limited by this (they do follow `--since` / `--until`). |
| `--verbose` / `-v` | print full per-report detail. **Default** shows a compact live progress line + per-vessel and grand-total summaries (see 6.4). |
| `--dry-run` | build + write artifacts, send nothing, don't touch state |
| `--send` | actually email **and** persist state (incrementally) |

### 6.4 Reading the result
**Default (summary) mode** — compact by design; you don't want thousands of lines
scrolling past. You get:
- a **live progress line** per vessel that overwrites itself:
  `eagle_hanover  212/338  sent=210 done=211 held=1 blocked=0 fail=1 left=126`;
- a **per-vessel summary** line when each vessel finishes;
- a **GRAND TOTAL** block at the end: `completed` (passed the complete-gate),
  `sent`, `held`, `blocked` (stuck), `failed` (send error), and — if a vessel
  aborted — `not processed`.

Summary mode prints a line **per held/stuck report** (with its date/time + event
type — these need attention), plus `[FAIL]` send errors and structural notices,
but **no line per sent/completed report** (those are just the counts). Progress is
printed only on **large runs** (≥50 candidates), every 50 reports, as normal lines
(no overwriting `\r` — some terminals/logs concatenate it). A steady daily run has
~0–1 candidates per vessel, so you typically see just the summary. The per-table
`[fetch]` lines are also suppressed (one window line per vessel).

Add **`--verbose`** to get the full per-report detail instead, each printed as:
- **`[OK ]`** — built and (with `--send`) emailed to forms@geoserves.com; Id recorded.
- **`[HELD]`** — window not complete yet (see 6.10). **Not an error**; re-checks and auto-sends on a later run.
- **`[STUCK]`** — still incomplete after `hold_days` (21); never auto-sent, an analyst alert is emailed.
- **`[FAIL]`** — a send/build error (the message says what). Summary mode still surfaces these.

A vessel stops early with **`[ABORT]`** only after 8 consecutive send failures
(something systemic — auth, or sustained throttling that outlived the retries);
state is saved, so a re-run resumes cleanly.

### 6.5 Scenario A — Fresh start (new deployment / new vessel)
Nothing ingested yet; begin tracking from now and send going forward.
```powershell
python -m geoforms poll --vessel eagle_passos --fetch --fresh --dry-run   # preview
python -m geoforms poll --vessel eagle_passos --fetch --fresh --send      # go live
```
First run has no watermark, so it looks back `backfill_hours` (default 24h).
Complete reports send; the earliest may `[HELD]` as "genesis" if its predecessor
is older than the fetch — expected (6.10). Thereafter the watermark advances and
each day's new reports send automatically.

### 6.6 Scenario B — Historical pull (send a settled past range)
Backfill a known, fully-reported range you never sent.
```powershell
# preview from the start date; --limit caps the batch
python -m geoforms poll --vessel eagle_passos --fetch --fresh --since 2026-06-29 --limit 10 --dry-run
# send (reuse the fetched data — no --fetch)
python -m geoforms poll --vessel eagle_passos --since 2026-06-29 --limit 10 --send
```
- `--since` is the **local (event) date** lower bound **and** pulls the fetch
  window back to there.
- Re-run with the same/adjusted `--since --limit` to continue — sent Ids are
  skipped. Because the range is settled, everything should be `[OK]`; a trailing
  `[HELD]` just means the last berth call hasn't closed yet.

**Bounded range with `--until`** — send only a specific window (e.g. December
2025) *without* fetching everything up to today:
```powershell
python -m geoforms poll --vessel all --since 2025-12-01 --until 2025-12-31 --fetch --fresh --send
```
- The **send range** is `[since, until]` on the local date.
- With `--fetch`, the **fetch window** is padded to `[since−buffer, until+buffer]`
  (buffer = `hold_days`), so December sends pull only ~**Nov→Jan**, not Nov→today.
  The buffer gives completeness the predecessor before `since` and the closing
  Departure after `until`.
- Already-sent Ids are still skipped, so overlapping ranges are safe — `--until`
  just avoids *processing then discarding* thousands of out-of-range reports.
- `fetch` alone also takes `--since/--until` for a pure ranged data pull.

### 6.7 Scenario C — Resuming mid-stream (manual ingestion done up to a known report)
You've already ingested up to a specific report (e.g. the **28 Jun noon**) and
want the automation to continue from the **next** one (e.g. the **28 Jun
departure**), without re-sending what's ingested.

The catch: the next report's coverage window reaches **back into the
last-ingested report**. For it to build correctly (and not be held as "genesis"),
that predecessor window must be in the fetch; and the ingested report must be
marked already-sent so it's never re-emailed (an Id is never created twice).

```powershell
# 1. Wide dry-run so the predecessor window (back through the ingested report) is pulled
python -m geoforms poll --vessel eagle_passos --fetch --fresh --since 2026-06-01 --dry-run
```
2. Find the target report in the preview and open its JSON:
   ```powershell
   Get-Content output\eagle_passos\json\departure_2026-06-28T1842_BeginOfSeaPassage.json
   ```
   Confirm it's `[OK]` and its event table is complete (Loading slice + Shifting
   from Last Berth to Sea, sensible "since last report" numbers). **If it's
   `[HELD]`/truncated, its predecessor isn't in the share — don't force it;** start
   at the first `[OK]` report instead.
3. Mark the last-ingested report already-sent. Find its Id:
   ```powershell
   Import-Csv data\eagle_passos\deltashare_prod.silver_slog_logabstractentries.csv |
     Where-Object { $_.ShipId -like '121*' -and $_.LocalTime -like '2026-06-28*' -and $_.EventType -like 'Noon*' } |
     Select-Object Id, EventType, LocalTime
   ```
   Create `state\eagle_passos.json`:
   ```json
   { "last_reporting_time": null, "sent_ids": ["<PASTE-INGESTED-REPORT-ID>"], "last_report": null, "last_bdn_time": null }
   ```
4. Re-preview the boundary (reuse fetched data — no `--fetch`):
   ```powershell
   python -m geoforms poll --vessel eagle_passos --since 2026-06-28 --limit 10 --dry-run
   ```
   The **first** report should be your target; the ingested one should be gone.
5. Send for real:
   ```powershell
   python -m geoforms poll --vessel eagle_passos --since 2026-06-28 --limit 10 --send
   ```

### 6.8 Scenario D — First live send (do this once, safely)
Before the very first send to forms@geoserves.com, prove delivery to yourself:
```powershell
# .env:  RECIPIENT_OVERRIDE=you@geoserves.com   (optionally SOURCE_COPY_TO=you@…)
python -m geoforms poll --vessel eagle_passos --since <date> --limit 3 --send
```
Check your inbox + the code block. Then **delete `state\eagle_passos.json`** (so
those Ids aren't marked sent), **clear `RECIPIENT_OVERRIDE`**, and run the real
send. Never leave `RECIPIENT_OVERRIDE` set in production — it silently redirects
away from forms@geoserves.com.

### 6.9 Scenario E — Ongoing daily (scheduled)
Task Scheduler runs `scripts/run_daily.ps1` → `poll --vessel all --fetch
--fetch-ports --send`. Nothing to do by hand: late/out-of-order data is handled by
complete-or-hold; held reports send automatically once complete; STUCK reports
alert an analyst.

**Why the daily run is cheap** (it does NOT re-scan the year): the fetch pulls only
a **`hold_days`+7 window by `ReportingTime`** (the *submission* time), so it sees
just recently-submitted rows — including late/out-of-order ones with old event
dates. `--fetch --fresh` overwrites the data folder to that window, and `sent_ids`
skips everything already delivered, so a steady-state day has **~0–1 candidates**
per vessel (plus any still inside the hold window being re-checked). The window is
sized to `hold_days` on purpose so a held report gets re-checked until it completes
or STUCKs — shrinking it would drop held reports, so the hold/buffer stays.

### 6.10 What "HELD" means (so you don't panic)
A report is held — correctly, not an error — until its window is complete:
- a **missing predecessor** report/event (a batch hasn't arrived yet);
- a **genesis** report at the very start of the data whose predecessor is older
  than the fetch (in steady state the state snapshot anchors it; a true first-ever
  report holds, then STUCKs for analyst sign-off);
- an **open berth call** — a report at a berth waits until its Loading/Discharging
  is reported, which only happens on the **closing Departure** event; so the last
  in-port report before a departure holds until the vessel sails.

Held reports auto-send on a later run. After `hold_days` (21) they become STUCK
and alert `SOURCE_COPY_TO`. **A trailing `[HELD]` at the end of a batch is normal.**

### 6.11 Verifying a report (any time, no side effects)
```powershell
python -m geoforms explain --vessel eagle_passos --report noon --date 2026-06-30       # field-by-field trace
python -m geoforms decode  output\eagle_passos\code\noon_2026-06-30T1200_NoonPort.code.txt   # decrypt the code to JSON
```
Files are split by type under `output\eagle_passos\`: `eml\*.eml` (the exact
email), `code\*.code.txt` (the encrypted code), `json\*.json` (decoded form
object — check the event table), `source\*.csv` (the raw rows used).

### 6.12 Gotchas
- **`--send` is mandatory to actually email.** No `--send` = safe dry run.
- **Never re-send an ingested report Id** — seed it into `sent_ids` (6.7 / 6.13).
- **Clear `RECIPIENT_OVERRIDE`** for production; it overrides forms@geoserves.com.
- **Ports must be in the ports master** (the cached GeoPerform ports table,
  `state/ports_cache.json`). A form's port is accepted only when its UNLOCODE is
  in the master, or the source port name, upper-cased and with its commas removed
  ("FPSO, PIONEIRO DE LIBRA" → "FPSO PIONEIRO DE LIBRA"), is EXACTLY a master name
  (no other tolerance); the MASTER's name is sent, always in UPPER CASE.
  **API vessels — one port per port call** (`geoforms/portcalls.py`; a call =
  Arrival report → Departure report). Every form of the call (Arrival, in-port
  noons, Departure) takes its port in this order:
  0. **The port a form of the call was already SENT with** — locked after each
     live send in `state/<vessel>.port_calls.json` (`"sent"`). What was sent stays
     the call's port, even if the vessel later edits the Arrival's PortTo.
  1. The Arrival's PortTo (or PortUnlocode) matched against the master, carried
     forward to the noons and the Departure.
  2. **Position fallback:** the closest master port **within
     `ports.max_distance_nm` (default 5 nm, `config/settings.yaml`)** of, in order:
     the call's all-fast event (first `Arrival` row), then its in-port noons
     (NoonPort / NoonRiver / NoonStoppage; first one within the limit decides), then —
     only once the call is finished — its unberthing event (last `Departure` row).
     Decided ONCE per call and cached (real runs only). The Arrival / Departure
     REPORT positions (2-10 nm out) are never used. While no position decides it,
     the Arrival is held and goes out with the first in-port report that does.
     ⚠ Campos / Santos FPSOs sit 2.6-5 nm apart, so an FPSO missing from the
     master can be matched to its neighbour — spot-check the `port` of FPSO calls.
  3. **Your port-review decision** (finished calls only): a call you **accepted**
     in the review CSV is sent with that port (the nearest master port, or the one
     you typed in `Use port`); a **rejected** call stays held. Saved in
     `config/port_decisions/<vessel>.json` by `ports --apply-review` — see 6.14.
  4. Otherwise the form is **HELD** (`port … is not in the ports master`), nothing
     is sent, and after `hold_days` it turns STUCK and alerts the analyst. Every
     `poll` lists these calls in `output/ports_to_add_<date>.csv` (one row per
     place: master-format Lat/Long, reported names, nearest master ports, held
     forms, suggested action) and `output/port_review_<date>.csv` (one row per
     finished call, to accept / reject). Fix: add the port to the master and run
     with `--fetch-ports`, or accept the call in the review (6.14) — the held
     forms send on the next run.
  - `python -m geoforms ports --seed-locks [--vessel all] [--write]` (one-off, done
    2026-10-23): locks calls whose forms were sent before locks existed and still
    have unsent forms, to the port of their earliest sent form (read from
    `output/<vessel>/json/`). Preview unless `--write`.
  - `python -m geoforms ports --refresh` re-pulls the WHOLE live `Ports` table
    (IsDeleted = 0) and REPLACES `state/ports_cache.json` (old file → `.bak`); it
    fails loudly and leaves the cache untouched if the DB can't be read. The cache
    keeps every live name, including the ~4,300 ports with no real UNLOCODE (most
    FPSOs / STS areas), and each port's position (`DD MM' N` → decimal degrees;
    ~190 ports with unparseable coordinates are left out of the distance check).
    `poll --fetch-ports` does the same refresh up front.
  - `python -m geoforms ports --missing --history` lists every port in the API
    vessels' data (current window + archives) that would hold, with the action to
    take in the master → `output/ports_missing_<date>.csv`. Add `--refresh` to do
    both in one go. A held **bunker** is retried next run; it does not stop the
    later bunkers (each bunkering is tracked on its own in `sent_bunkers`).
  Note the plain string `"0"` is truthy, so `GEOFORMS_SKIP_PORT_DB` is parsed as a
  real bool now (`0`/blank = DB allowed).
- **Steaming hours / Main Engine Hrs** are filled only on **noon-at-sea and
  arrival** reports; every other report leaves them blank. Over the report's
  window: **Steaming Hrs** = total time at sea INCLUDING events and stoppages
  (`SeaPassageTime` + time stopped/drifting); **Main Engine Hrs** = Steaming Hrs
  minus the stoppage/drifting time (rows inside `StoppageArrival` →
  `StoppageDeparture`). (`SteamingTime` was used before — a
  carried-forward passage total, so in-port reports showed stale hours.)
- **A 503 from Graph does not mean the mail failed to send** — `sendMail` can
  deliver and still return 503 under throttling. The sender retries transient
  errors, so you rarely see one; if a send ultimately fails, its Id is *not*
  recorded (so it may re-send once next run — acceptable, and far better than
  dropping it).

- **Fetch is fail-closed per vessel.** Every table is requested with the vessel's
  `ShipId` predicate, re-filtered client-side, and checked to hold only that
  ShipId before it is saved (atomically). Any schema/download error, or a table
  with no `ShipId`, stops that vessel with `[FAIL] <vessel>` — nothing is built or
  sent — and the other vessels continue. The pipeline also refuses a data folder
  holding another ship's rows. (2026-09-30: a swallowed probe error saved Eagle
  Passos's `logabstractentries` for all 79 ships and 64 other ships' reports were
  sent as Passos; the mixed file is kept in `data/eagle_passos/_quarantine/`.)
- **Multi-vessel runs fetch ONCE.** `poll --vessel all --fetch` (and `fetch
  --vessel all`) downloads each table once for the whole fleet
  (`fetch_fleet_data`), splits it by `ShipId` into every `data/<vessel>/`, then
  processes the vessels — ~3–4 min for all 9 instead of ~2–3 min *per vessel*.
  It is **all-or-nothing**: files are staged and moved into place only after every
  table succeeded; if any table fails, no folder changes and **no vessel is
  processed or sent** (`[FAIL] fleet fetch`). A single-vessel run fetches just
  that vessel through the same code. (2026-09-30: Eagle Paraiso's eventreports
  download failed, the old fetch carried on with the 29 Sep file, and 7 forms
  went out with no weather/generator data and missing cargo-op events.)
- **Why a one-vessel fetch still takes ~2–3 min:** the provider stores each table
  as 1–3 unpartitioned whole-fleet files (logabstractentries ≈ 61 MB,
  eventreports ≈ 241 MB). Delta Sharing predicates only skip whole files, so the
  server returns the full files for any ShipId and the rows are selected locally.
  It becomes a true per-vessel download only if the provider partitions or
  clusters these tables by `ShipId` (no code change needed here).

### 6.13 Throttling, retries, and rebuilding a lost state file
**Rate-limit & retries (large backfills).** Microsoft Graph throttles `sendMail`
(≈30/min per mailbox, plus burst 429/503). The sender handles this automatically:
it spaces sends and retries transient errors with backoff. Tune via `.env` if
needed:
| env var | default | meaning |
|---|---|---|
| `GRAPH_SEND_MIN_INTERVAL_S` | `2.0` | minimum seconds between sends |
| `GRAPH_SEND_RETRIES` | `6` | retry attempts on 429/500/502/503/504/network |
| `GRAPH_SEND_MAX_BACKOFF_S` | `120` | cap on the per-retry wait |

A ~3,000-email backfill at 2 s/send takes ≈1.5–2 h — let it run; the live
progress line (6.4) shows where it is.

**Rebuild a state file from the output folder.** If a run sent forms but the
state file is missing (e.g. an old crash before incremental saving existed), you
can reconstruct `sent_ids` from `output\<vessel>\json\` — every sent form left a
`.json`. Match each json's stem back to its report Id and write the state, so
those forms are never re-sent. (This is a one-off recovery — with incremental
saving, state can no longer be lost this way.) Ask the maintainer for the
reconstruction snippet, or see the pattern: for each `is_report` row compute
`"{report_key}_{LocalTime:%Y-%m-%dT%H%M}_{EventType}"`; if that `.json` exists,
add `row["Id"]` to `sent_ids`. Bunkers are tracked in `sent_bunkers` (one
`BdnDateTime` per sent bunkering — the `BdnDateTime` column of
`output\<vessel>\source\bunker_*.csv`), not `sent_ids`.

**States from before per-bunker tracking** (only a `last_bdn_time` watermark,
no `sent_bunkers`) are migrated automatically on the first run: every bunkering
up to that watermark whose `source\bunker_*.csv` was written by a live send
(i.e. no later than the state file) is recorded as sent — the run prints
`[state] N bunker report(s) … recorded as already sent`. Bunkerings older than the
watermark that were never sent (e.g. outside the window of the first run) are not,
so a `--since` backfill now sends them.

### 6.14 Unmatched ports: update the cache, or accept / reject in bulk
**Update only the ports cache** (after adding ports to the master; needs the
whitelisted host and `GEOFORMS_SKIP_PORT_DB` unset):
```powershell
python -m geoforms ports --refresh
```
It replaces `state\ports_cache.json` with the whole live `Ports` table (old file
kept as `.bak`) and leaves the cache untouched if the DB can't be read. The next
`poll` (no `--fetch-ports` needed) sends the forms that were held for those ports.

**Accept / reject the nearest port in bulk** — for a historical backfill where an
STS area / FPSO doesn't belong in the master. Let the run finish; nothing stops for
input. At the end every `poll` (dry run or send) writes
`output\port_review_<date>.csv`: one row per **finished** port call still held for
its port (open calls are left out — a later in-port noon may still resolve them),
plus one row per **bunker report** held for its port (Call ID
`bunker:<BdnDateTime>`, Held forms `Bunker <local time>`). A bunker row is decided
on its own — accepting it does not touch the port call it happened in.

| Column | Meaning |
|---|---|
| Vessel, Call ID | the call (Call ID = the Arrival report's EventId, or `bunker:<BdnDateTime>` for a bunker report) — don't edit |
| Arrival / Departure (UTC) | the call's span (a bunker row: the BDN time in both) |
| Reported port, Reported UNLOCODE | what the vessel reported |
| Forms held, Held forms | how many / which reports wait on this call |
| Latitude, Longitude, Position from | the position checked (all-fast event, else first in-port noon, else unberthing; a bunker row: the BDN location, else the Bunkering event) |
| Nearest master port, Distance (nm) | the single closest master port to that position |
| Other nearby master ports | the next two, for reference |
| **Decision** | **you fill:** `accept` (or a / y / yes) or `reject` (r / n / no); blank = undecided |
| **Use port** | optional: a different master port name to send instead (implies accept) |
| Note | e.g. no position in the data — such calls can only be fixed in the master |

Then apply it, and run the poll again:
```powershell
python -m geoforms ports --apply-review output\port_review_2026-10-27.csv
python -m geoforms poll --vessel all --since 2024-12-01 --until 2025-12-01 --send
```
- Every filled row is checked first (decision value, master port name, vessel); on
  any error **nothing** is saved and the bad rows are listed — fix and re-run.
- **accept** → every report of the call (or the bunker report, for a `bunker:`
  row) is sent with that port on the next run.
  **reject** → the call stays held, and is listed again in the next review with
  `reject` pre-filled (change it to `accept` any time). Blank rows are ignored.
- Decisions are saved in `config\port_decisions\<vessel>.json` — kept outside
  `state\`, so a state reset doesn't lose them; every later run (dry run, send,
  scheduled) reads them. You can also edit that JSON directly.

---

## 7. The commands you'll actually use

```powershell
# See the mapping result for a day (no side effects) — your main verification tool
python -m geoforms explain --vessel eagle_passos --report noon --date 2026-07-13

# Preview ALL new reports since the last run — build + write .eml, send nothing
python -m geoforms poll --vessel eagle_passos --fetch --fresh --dry-run

# Send for real (and persist state) — compact summary output; recipient from the form
python -m geoforms poll --vessel eagle_passos --fetch --fresh --send

# Same, with full per-report detail
python -m geoforms poll --vessel eagle_passos --fetch --fresh --send --verbose

# Bounded backfill — send only December, fetch only ~Nov..Jan (not up to today)
python -m geoforms poll --vessel all --since 2025-12-01 --until 2025-12-31 --fetch --fresh --send

# Update ONLY the ports cache (whole live Ports table -> state\ports_cache.json; old file -> .bak)
python -m geoforms ports --refresh

# Accept / reject the held port calls in bulk (fill Decision in the CSV the poll wrote first)
python -m geoforms ports --apply-review output\port_review_2026-10-27.csv

# Decode any code back to JSON (compare pipeline vs. a real browser submission)
python -m geoforms decode output\eagle_passos\code\noon_2026-07-13T1200_NoonPort.code.txt
```

---

## 8. Deploying on a Windows VM (scheduled, unattended)

The fetch needs the **corporate network / whitelisted IP** (Databricks + the ports
SQL Server), so run on an on-prem / VPN Windows VM — not a public CI runner.

1. **Provision & network.** A Windows Server/10/11 VM on the corp network; confirm
   its IP is whitelisted for **Databricks Delta Sharing** and the **ports SQL
   Server**. Install **Python 3.11+** (or Miniconda).
2. **Get the code.** `git clone` the repo (or copy it) to e.g. `C:\GeoForms`, then
   `powershell -ExecutionPolicy Bypass -File setup.ps1` (creates `.venv`, installs
   `requirements.txt`).
3. **Secrets & config.** Fill `.env` (Azure Graph app creds + `GRAPH_SENDER`; the
   `SQL_*` ports creds; leave `GEOFORMS_SKIP_PORT_DB=0` and `RECIPIENT_OVERRIDE`
   **blank**) and `credentials\delta_sharing_profile.json` (Databricks token).
   Add each vessel's `config\vessels\<key>.yaml` + `forms\<key>\...html`.
4. **Prove it by hand first** (as the account that will own the task):
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\run_daily.ps1            # dry run, all vessels
   powershell -ExecutionPolicy Bypass -File scripts\run_daily.ps1 -Send      # live once you're happy
   ```
   Check a `.eml`/inbox, and that ports resolve to names (`[ports] refreshed N`).
5. **One-time cache warm-up** (fixes the port backlog): `poll --vessel all
   --fetch-ports --dry-run` once, so `state\ports_cache.json` holds the whole table.
6. **Register the schedule** (see 6.4/register_task.ps1 §4 below):
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Time 13:30 -Send
   ```
   Pick a time **after** the noon reports land at the source. It prompts for the
   run-as account's password and installs a daily task that runs whether or not
   anyone is logged on.
7. **Operate.** Watch the first few days: Task Scheduler → History, and the run's
   stdout (redirect to a log if you want — `... run_daily.ps1 -Send *>> logs\daily.log`).
   STUCK reports e-mail the analyst (`SOURCE_COPY_TO`). Keep the VM patched; the
   token/secret expiries (Databricks, Azure client secret) are the usual break
   points — rotate before they lapse.

**State/data live on the VM** (`state\`, `data\`, `output\` — all gitignored), so
don't wipe them between runs: `sent_ids` is what prevents re-sends.

# Excel Ingestion — GeoForms

A **standalone** path that fills and sends GeoServe vessel forms from a filled-in
**Excel template**, instead of from the Databricks API. It reuses the exact same
form encryption ("code"), email, and per-vessel state machinery, so a report
sent this way is byte-for-byte what the browser form would produce.

> The existing API path (`python -m geoforms poll ...`) is **completely
> unchanged**. This is a separate command, separate folders, separate config.
> The two only share the low-level building blocks (`formspec`, `codegen`,
> `emailbody`, `graph_mailer`, `state`).

---

## 1. What it does

For **one vessel per Excel file**:

1. Reads the workbook's two data sheets:
   - **`Vessel Report Template`** — one row per Noon / Arrival / Departure report.
   - **`Bunker reports`** — one row per bunker delivery.
2. Resolves the vessel from the **IMO number** in the file to a config in
   `config/excel_vessels/`.
3. For each report row → builds the matching form object (Noon / Arrival /
   Departure), encrypts it, writes artifacts, and emails the code to
   `forms@geoserves.com` (same recipient as before).
4. For each bunker row → builds a Bunker Report form the same way.
5. Skips anything already sent (per-vessel state), then moves the file to
   `excel_ingested/`.

**Not** done on this path (by design / per instruction):
- No Databricks fetch, no completeness-hold, no proration/aggregation, no
  port-name database — the Excel is already the final, analyst-curated data.
- **No source data is emailed to the analyst and no source CSV is saved.** Only
  the `.eml`, `.code.txt`, and `.json` artifacts are written for audit.

---

## 2. Folder layout

```
excel_new/                       drop .xlsx files here (one vessel per file)
excel_ingested/                  files are moved here after a successful --send
config/excel_vessels/<key>.yaml  per-vessel config (IMO, form, client, fuels, form types)
mappings/excel/columns.yaml      template column -> form field map (shared)
mappings/excel/fuel_aliases.yaml global fuel-name -> form fuel-type groups
output/<key>/{eml,code,json}/    per-report artifacts (reused; NO source CSV)
state/<key>.json                 reused state model; holds the sent natural keys
```

---

## 3. Per-vessel config

One file per vessel in `config/excel_vessels/`. The file's IMO is matched to the
IMO column in any incoming workbook.

```yaml
# config/excel_vessels/boyne.yaml
key: boyne
imo: "9369928"
vessel_name: Boyne
vessel_code: BOYN
client_name: Geoserve                       # -> recipient forms@geoserves.com
form_html: "forms/GeoPerform-BOYNE.html"

# The form fuelType options this vessel actually uses. Used to resolve a bunker
# grade to a concrete form option (see fuel mapping below). Boyne burns one fuel.
fuel_types: [LSMGO]

# Excel `Form Identifier` -> form id in THIS vessel's form HTML (see §5.1).
form_types:
  Noon At Sea:  NoonReportForm
  Noon In Port: NoonReportForm
  Arrival:      ArrivalNoticeForm
  Departure:    DepartureNoticeForm

# Bunker-sheet rows fill this form id.
bunker_form_type: BunkerReportForm
```

Optional **`constants`** (form field → value) are written on every report whose
form has that field; Al Sene uses it for the LNG fields the sheet doesn't carry:

```yaml
constants:
  fueloilequivalent: "0.492"                # Fuel Oil Equivalent Factor
  modeofoperation: "Boil Off - Gas Mode"    # Mode Of Operation
  typeofboiloff: "NBOG"                     # Type of Boil Off
```

A select value must be one of the field's form options (case-insensitive). Each
run checks this first and stops with the valid options listed if one isn't.

**Adding another vessel later:** drop its form HTML under `forms/`, copy this
file, change the values (including `form_types` / `bunker_form_type`, set to the
`<form id="...">`s in its own HTML), done. Different client → set `client_name` (only
`abb` routes to the ABB recipient; everything else → `forms@geoserves.com`).

---

## 4. Fuel-name mapping

Excel fuel names are not always the form's option strings (e.g. the Bunker sheet
says **`LGO`**; the form option is **`LSMGO`**). A shared, extensible table maps
**a group of source names → a list of candidate form fuel-types**; the chosen
type is the first candidate that is in the vessel's `fuel_types`.

```yaml
# mappings/excel/fuel_aliases.yaml
- source:     [LGO, MGO, MDO]
  form_types: [LSMGO, MDO]
# add more groups over time
```

Resolution rules, in order:

1. **The winner must be a type the vessel's own form actually offers.** Among
   those, one listed in the vessel's `fuel_types` wins — that is what the config
   is for (it disambiguates, it does not decide on its own).
2. **If the name matched a group but none of that group's `form_types` exist in
   the form, that is an error.** The old behaviour forced the first candidate
   onto a form that could not accept it, and the fuel type silently rendered
   blank. Now the affected records are **not sent** and the run reports it (see
   §6.2).
3. **A name in no alias group is a manual text entry and passes through
   verbatim.** This is how biofuels work: their fuel type is typed by hand on the
   form, so it is never a dropdown option (see §4.1).

Both the bunker-sheet names (`LGO`, `LFO`, `LS LFO`) and the report-sheet block
labels (`LSMGO`, `VLSFO>20cst`, `VLSFO<=20cst`) go through this table — the block
labels are *not* the form's option strings, so they must be aliased.

### 4.1 Biofuels
Some vessels burn biofuels whose fuel type is a per-bunkering string — vessel
code + port + bunkering date/time, e.g. `BEZE-LIS-091120252020`. On the form
these are a **manual text entry**, never a dropdown option, so:
- do **not** add them to `fuel_aliases.yaml` (they are unbounded, one per
  bunkering), and
- do **not** list them in a vessel's `fuel_types`.

They match no alias group, so rule 3 emits them verbatim — exactly what the form
expects. Nothing needs updating when a new biofuel is bunkered: the new column
name in the workbook carries straight through. The trade-off is that a *typo* in
a fuel column name also looks like a manual entry and passes through, so it
cannot be auto-detected.

---

## 5. How rows map to forms

### One report = one or more rows (main row + event rows)
A single report is a **group of consecutive template rows sharing the same
`IMO | Report Date/Time`**:
- **Main row** — the one row in the group with a **blank Event Type**. It holds
  all the common report data (position, weather, drafts, ROB, officer, …) and the
  **report-level** fuel figures. (Invariant: exactly one main row per report;
  verified across all 331 Boyne reports.)
- **Event rows** — the remaining rows, each carrying one **event** (Event Type +
  obs distance + start/end time & position) and that event's own fuel figures.

The event rows must all be read together with the main row to build one form.
Every Departure and in-port Noon is expected to be fully tiled by its events —
see §5.4.

### 5.1 Report routing (`Form Identifier` column → form)
Which HTML form a `Form Identifier` fills is **per vessel**, set by `form_types`
in its YAML (§3), because form builds name their forms differently:

| Form Identifier in Excel | Standard form build     | LNG build (e.g. Al Sene)                     | Fuel/event tables used |
|--------------------------|-------------------------|----------------------------------------------|------------------------|
| `Noon At Sea`            | `NoonReportForm`        | `NoonReportPerformanceReportingLNGForm`      | `atsea*` (location At Sea) |
| `Noon In Port`           | `NoonReportForm`        | `NoonReportPerformanceReportingLNGForm`      | `inport*` (location In Port) |
| `Arrival`                | `ArrivalNoticeForm`     | `ArrivalNoticePerformanceReportingLNGForm`   | `atsea*` |
| `Departure`              | `DepartureNoticeForm`   | `DepartureNoticePerformanceReportingLNGForm` | `inport*` |
| *(Bunker sheet rows)*    | `BunkerReportForm` or `BunkeringFormForm` | `BunkeringFormForm`  | — (`bunker_form_type`) |

- Identifiers match case-insensitively. An identifier not listed in the vessel's
  `form_types` is skipped as **unroutable**. A vessel whose workbook uses another
  identifier just needs an extra `form_types` entry; the report kind (which drives
  the §5.4 hold gate and file names) comes from the four names above, or is
  inferred from the form id (`Noon…`, `Arrival…`, `Departure…`).
- At the start of each file, every `form_types` / `bunker_form_type` value is
  checked against the `<form id>`s in the vessel's HTML. A wrong id stops that
  file with an error listing the ids the HTML has, so nothing half-built goes out.
- A YAML with no `form_types` falls back to the standard-build ids above. With
  no `bunker_form_type`, the first of `BunkerReportForm` / `BunkeringFormForm`
  found in the HTML is used.

### 5.2 Scalar column mapping
The full template-column → form-field map lives in `mappings/excel/columns.yaml`
(derived from the workbook's own **`DB_Mapping`** sheet), all read from the
**main row**.

**Columns are addressed by header NAME, never by position** — so adding,
removing or reordering columns for another vessel keeps working. Matching is
case/punctuation-insensitive with a unique-containment fallback (`Density`
matches a `Density (MT/m³)` header). The layout is discovered per file:
- the header row is found by locating the `Report Date/Time` label;
- each fuel-grade block is found by locating a `Start (MT)` header, with its
  grade read from the row above and its span running to the next block — so a
  vessel with more (or differently ordered) fuel grades needs no code change.
  The **last** block ends at the first header that isn't one of the previous
  block's column names, so vessel-specific columns placed *after* the fuel
  blocks (the LNG columns, §5.2.1) are read as ordinary scalar columns;
- the Bunker sheet's data start is found by the first real date in the
  `Delivery Date` column, each column named by its most specific header cell.

Highlights:
- **Report Date/Time** → `reporttime` (already carries a `+HH:MM` offset).
- **Position** (lat/long DMS strings), drafts, DWT, displacement, weather, oils
  and water ROB, remarks, officer name (`firstname`/`lastname`) → their form
  fields, 1:1.

A field is only written when the target form has it, so one shared map serves
both the standard and the LNG form builds.

### 5.2.1 LNG-carrier columns (e.g. Al Sene)
The LNG workbook adds columns after the fuel blocks. They are mapped to the LNG
performance-reporting forms like this:

| Excel column | Form field | Form section |
|---|---|---|
| LNG Volume Remaining Onboard (m3) | `lngvolumeremainingonboard` | Estimated LNG Onboard |
| Daily Boil Off Gas Generated (m3) | `boiloffgasconsumed` | Estimated LNG Onboard |
| CT1–CT4 Liquid Temperature (deg. C) | `ctone…ctfourliquidtemperature` | Cargo Tank Condition |
| CT1–CT4 Pressure (kpa) | `ctone…ctfourpressure` | Cargo Tank Condition |
| LNG LCV | `lcv` on the **LNG** row of the fuel table | Bunkers ROB |

- The form **computes** Average Liquid Temperature, Average Vapour Temperature
  and Average Pressure from CT1–CT4, so they are not sent. The sheet has no
  vapour-temperature columns, so the vapour average stays blank.
- `LNG LCV` is configured under `fuel_row_scalars` in `columns.yaml`: a single
  column written onto the fuel row of the listed fuel type(s).
- **No form field exists for:** Vessel Type, Call Sign, ETA (UTC) (the upcoming
  port ETA comes from `ETA`), 24 Hr Boil Off (MT), Boil Off - FO Equivalent (MT),
  Total Consumption (m3 / MT / FO Equivalent MT), Total Boil Off (m3), and Cargo
  Loaded/Discharged (m3). Departure's *Total Cargo Volume* is cargo **on board**,
  not the quantity loaded or discharged, so it is not filled from this column.

**Later LNG layout (Adam LNG, Celsius Gandhinagar).** One row per report (the
report's single event, if any, sits on the same row), plus an *ADDITIONAL FIELDS
— named per GeoPerform* block. Additionally mapped:

| Excel column | Form field |
|---|---|
| Mean Draft (when `MID Draft (m)` is empty) | `meandraft` |
| Required Arrival Time | `requiredarrivaltime` (datetime) |
| Generator 1–4 Hrs / KWhrs | `generatorone…four`, `generatorone…fourkwhrs` |
| CT1–CT4 Vapor Temperature (deg. C) | `ctone…ctfourvaportemperature` |
| Reliquification Plant Running Hrs | `reliquificationplantrunninghrs` |
| Main Engine Hrs, Average KW, Average RPM (ME1), ME Output %, Turbocharger RPM, Scavenge Air Pressure (bar), air-cooler temps, Drop After Air Cooler | the **ME 1** fields (`mainengineonehours`, `averagekwmeone`, …) — the LNG forms are twin-engine and have no generic ME fields; the workbook notes say these columns carry ME1 |
| Torque (kNm) | `meonetorquenm`, ×1000 (form unit is Nm) |
| Main Engine 2 Hours, Average RPM/KW (ME2), ME 2 T/Chrgr RPM, ME 2 Scavenge air pressure, ME 2 air-cooler temps | the **ME 2** fields; listed under `exact_columns` so a workbook without them never borrows the ME1 value via the containment fallback |

**Type of Boil Off** comes per report from `NBOG (source flag)` (`value_maps` in
`columns.yaml`): Yes → `NBOG`, No → `NBOG plus FBOG`, blank → `NBOG`. These two
vessels therefore don't fix `typeofboiloff` under `constants` (a constant would
override it); Mode of Operation stays the constant `Boil Off - Gas Mode`.

Fuel blocks `LNG Otto DFMS` / `LNG Diesel` → `LNG`; `VLSFO (<=80 CST)` (the
vessel's LFO) → `VLSFO (>20 CST)`. Not mapped: the Event ROB Start/End/Consumption
columns (the nested event fuel table comes from the fuel blocks, identical when
the event spans the report period), the Pump-Log loading volumes, and the
*SOURCE FIELDS WITH NO GEOPERFORM EQUIVALENT* block.

### 5.3 Report-level fuel table (from the main row)
The main row's fuel block → one row per fuel grade in `atseabunkerrobdetails`
(at sea) or `inportbunkerrobdetails` (in port):
`robstart` (Start), `remaining`, and the "used for" columns `propulsion,
maneuver, generator, loaddischarge, deballast, igs, boiler, incinerator,
cargoheating, tankcleaning, others`. Consumption is **derived from those
columns** (not copied from the sheet's Main/Aux/Total):
- `mainEngineConsumption` = Propulsion + Manoeuvring
- `auxEngineConsumption` = sum of all other "used for" columns
- `consumption` = main + aux
- `adjustment` is **left unset** — the form computes it automatically on load.

### 5.4 Per-event tables (from the event rows)
Each event row → one row in `atseaeventrobdetails` / `inporteventrobdetails`:
`gs<atsea|inport>eventtypes` (Event Type, snapped to the form's option),
`observeddistance`, `startTime`, `endTime`, `startlatitude/longitude`,
`endlatitude/longitude`. Each such row also carries a **nested per-event fuel
table** (`gs<atsea|inport>eventtypesbunkerrobdetails`) with one entry per fuel
grade: `fuelType`, `robstart` (event Start), `robend` (event Remaining), the
"used for" columns, and `consumption` (same main/aux rule as §5.3).

**Verification / hold (per your requirement):** for every **Departure** and
**Noon In Port** report, the events must **tile the report period** — sorted by
time they must be contiguous (each event's end = the next event's start), start at
the previous report's time, and end at this report's Report Date/Time. A report
whose events do **not** tile cleanly (gap, overlap, wrong boundary, or no events)
is **held — not sent** — and listed in the run summary as *needs-attention* so the
sheet can be corrected and re-ingested. (Noon At Sea and Arrival are not gated on
tiling.)

### Bunker rows (`Bunker reports` sheet)
Each delivery → one `BunkerReportForm`, filling `gsfueltypeandquantity`:
- `fuelType` — from the Fuel Grade via the alias table (`LGO`→`LSMGO`).
- `quantitylifted` — the **BDN** quantity figure.
- `fueldensity`, `fuelsulphurcontent`, `fuelviscosity` — the density / sulphur /
  viscosity columns.
- `reporttime` — the **Delivery Date/Time** column, used as-is.
- `bdnnumber` — blank (the sheet has no BDN document number yet).
- `port` — the Port column.

---

## 6. Duplicate protection (per-vessel state)

The sheet has no row-ID column, so a stable **natural key** identifies each item
and is stored in `state/<key>.json`. Re-ingesting the same file, or a later
updated file for the same vessel, never re-sends what already went out.

- **Reports:** `IMO | Report Date/Time` (a report's date/time is unique per
  vessel; all rows sharing it are one report).
- **Bunkers:** `IMO | fuel grade | delivery date-time`, canonicalised to
  `YYYY-MM-DDTHH:MM:SS` so the same delivery keys identically however the sheet
  stores it (a date-only cell keys at `T00:00:00`). Two deliveries of the same
  grade on the same day are therefore distinct.

### 6.1 Mandatory key columns
Every data row must carry all four of **IMO Number**, **Form Identifier**,
**Report Date/Time** and **Voyage No**. Any row with one of these empty is
reported with its **1-based Excel row number**, the column(s) missing, and the
key values that *are* present — and the report it belongs to is **not sent**:

```
[INCOMPLETE] Excel row 5: missing Voyage No  [IMO Number=9369928,
             Form Identifier='Noon At Sea', Report Date/Time='02-01-2026 12:00+00:00']
```

They are counted in their own **INCOMPLETE** summary category and listed again at
the end of the run, so the sheet can be corrected and re-ingested. An incomplete
**event** row blocks its whole report (it is never silently dropped). A row with
no IMO/Report Date/Time at all belongs to no report and is reported separately.
Fully blank spacer rows are ignored.

Reports already delivered are skipped first, so INCOMPLETE only ever lists rows
that are actually blocking a pending send. Apart from these four columns the
sheet is trusted — other blank fields are not flagged.

### 6.2 Fuel validation (FUEL)
Every fuel column must resolve to a fuel type the vessel's **own form** offers
(biofuels excepted — see §4.1). If a column's alias group maps only to types the
form does not have, the affected records are **not sent** and the run reports
which column, which form, and which Excel rows:

```
[FUEL  ] fuel column 'VLSFO>20cst': none of its mapped form types
         ['VLSFO (>20 CST)'] exist in GeoPerform-X.html  -- affected reports NOT SENT
...
FUEL MISMATCH — 12 record(s) NOT SENT, 1 fuel column(s) affected:
    - fuel column 'VLSFO>20cst': none of its mapped form types [...] exist in ...
      affects 12 record(s); Excel rows: 4, 7, 8, 10, 13, 16, 18, 20 ...
  TO FIX, either:
    (a) correct the fuel column name in the Excel ...
    (b) add that vessel's actual form fuel type to the matching group's
        form_types in mappings/excel/fuel_aliases.yaml, or
    (c) if this fuel really is a manual-entry biofuel, remove its name from
        the alias table so it passes through verbatim.
```

Only records that actually carry data in the offending fuel column are blocked —
a report with no value in that column still sends. The alert is printed once per
fuel column (not once per record), so a fleet-wide mismatch can't flood the
output. **Run the dry run until `FUEL 0` before sending.**

A **dry run never advances state and never moves the file**, so it is a safe,
repeatable preview.

---

## 7. Running it

```powershell
# Dry run (default): build artifacts for every not-yet-sent row, send nothing.
python -m geoforms ingest --file excel_new\Boyne_Vessel_Reports....xlsx

# Live send:
python -m geoforms ingest --file excel_new\Boyne_Vessel_Reports....xlsx --send

# Process every file waiting in excel_new\:
python -m geoforms ingest --all --send

# A line per report/bunker instead of periodic progress:
python -m geoforms ingest --all --send --verbose
```

Each run prints what it is about to do (new vs already-sent), a live progress
counter, any `[INCOMPLETE]` / `[HELD ]` / `[FAIL ]` lines as they happen, and a
closing summary. Sends are recorded in state the moment each one succeeds.

**Progress display.** In an interactive terminal the counter rewrites **one line
in place**, so the count ticks up as each form goes out:

```
      reports    137/331   ok=137  held=0  failed=0
```

When output is redirected (a Task Scheduler log, a pipe) carriage returns don't
render and would concatenate into one huge line, so there it prints a permanent
line every 25 items instead. `--verbose` replaces the counter with one line per
form.

**Send pacing.** This path uses the same `GraphMailer` as the API path, so the
same rate limit applies: **one email every `GRAPH_SEND_MIN_INTERVAL_S` seconds
(default 2.0)**, plus retry-with-backoff on 429/5xx (`GRAPH_SEND_RETRIES`,
default 6). A large batch therefore takes a while, and the run says so up front:

```
    pacing 2s between emails -> ~11.7 min minimum for 352 email(s)
```

Any transient retries are counted and reported as `throttled retries` in the
summary.

On a successful `--send`, the file moves to `excel_ingested/`. See
`EXCEL_INGESTION_RUNBOOK.md` for first-time setup, scheduling, and
troubleshooting.

---

## 8. Safety notes (same as the API path)

- `RECIPIENT_OVERRIDE` in `.env` must be **empty** for production sends to
  `forms@geoserves.com`; set it to your own address only for testing.
- The AES key is client-side obfuscation shared with the form, not confidential
  protection.
- `.env`, `credentials/`, `data/`, `state/`, `output/`, and `*.xlsx` are
  gitignored — no secrets or vessel data are committed.

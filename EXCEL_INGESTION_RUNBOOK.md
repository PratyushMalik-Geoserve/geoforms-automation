# Excel Ingestion — Runbook

Operational steps for the Excel-file report path. For the design/overview see
`EXCEL_INGESTION_README.md`. For the Databricks API path see `RUNBOOK.md` (that
path is untouched by this one).

---

## 1. One-time setup for a new vessel

1. **Add the form HTML** under `forms/` (e.g. `forms/GeoPerform-BOYNE.html`).
2. **Create the vessel config** `config/excel_vessels/<key>.yaml`:
   ```yaml
   key: boyne
   imo: "9369928"
   vessel_name: Boyne
   vessel_code: BOYN
   client_name: Geoserve
   form_html: "forms/GeoPerform-BOYNE.html"
   fuel_types: [LSMGO]
   form_types:
     Noon At Sea:  NoonReportForm
     Noon In Port: NoonReportForm
     Arrival:      ArrivalNoticeForm
     Departure:    DepartureNoticeForm
   bunker_form_type: BunkerReportForm
   ```
   - `imo` **must** match the IMO column in that vessel's workbooks — it is how a
     file is routed to this config.
   - `fuel_types` = the form fuelType options the vessel actually uses.
   - `form_types` = each Excel `Form Identifier` -> the `<form id="...">` it fills
     in **this vessel's** HTML; `bunker_form_type` = the bunker form's id. List
     the ids with `Select-String -Path "<form html>" -Pattern '<form id="[^"]*"' -AllMatches | % { $_.Matches.Value } | Sort-Object -Unique`.
3. **Check the fuel alias table** `mappings/excel/fuel_aliases.yaml` covers the
   fuel names that appear in the vessel's Bunker sheet. Add a group if not:
   ```yaml
   - source:     [LGO, MGO, MDO]
     form_types: [LSMGO, MDO]
   ```
4. **Confirm `.env`** (shared with the API path) has valid Microsoft Graph
   credentials and that `RECIPIENT_OVERRIDE` is **empty** for production.

---

## 2. Daily / per-file operation

1. Drop the vessel's `.xlsx` into `excel_new/` (one vessel per file).
2. **Preview first (dry run):**
   ```powershell
   python -m geoforms ingest --file excel_new\<file>.xlsx
   ```
   Review the summary: how many reports/bunkers are new vs already-sent, and the
   artifacts written under `output/<key>/`. Decrypt a `.code.txt` if you want to
   verify a form object (`python -m geoforms decode ...`, same as the API path).
3. **Send for real:**
   ```powershell
   python -m geoforms ingest --file excel_new\<file>.xlsx --send
   ```
   Each new report/bunker is emailed to `forms@geoserves.com`; its natural key is
   recorded in `state/<key>.json` the moment it sends (so a crash never
   re-sends). On success the file is moved to `excel_ingested/`.
4. **Batch mode** — process everything waiting:
   ```powershell
   python -m geoforms ingest --all --send
   ```

---

## 3. Re-sending / updated files

- Dropping an **updated** workbook for the same vessel and re-running is safe:
  rows whose natural key was already sent are skipped; only genuinely new or
  changed-key rows go out.
- To **force** a re-send of a specific report, remove its key from
  `state/<key>.json` (keep the `.bak`), then re-run.
- A dry run can be repeated any number of times — it changes no state and moves
  no files.

---

## 4. What the summary tells you

Per vessel/file the run prints, up front, how many reports/bunkers it is about to
send vs how many are already sent; then a progress line every 25 items (or one
line per item with `--verbose`); then a summary with these categories:

| Category | Meaning |
|---|---|
| `SENT` / `built (dry-run)` | delivered (or built, on a dry run) |
| `already` | dedupe: the key is already in `state/<key>.json` |
| `HELD` | a Departure / Noon-In-Port whose events don't tile the period — not sent |
| `INCOMPLETE` | a row is missing a mandatory key column — not sent; each offending Excel row is listed |
| `FUEL` | a fuel column maps to no fuel type this vessel's form offers — not sent; the column, form and affected Excel rows are listed |
| `PORT` | a port name is not in the ports master (or the Port is blank on an in-port / arrival / departure report or bunker) — **held**, not sent; each problem and its Excel rows are listed, and the file stays in `excel_new/` |
| `unroutable` | the Form Identifier isn't a key of the vessel's `form_types` |
| `failed` | a send error (retried by the mailer first) |

A grand total closes a `--all` run.

---

## 5. Scheduling on the Windows VM

Mirror the API path's Task Scheduler setup (see `RUNBOOK.md` §8), but point the
action at the Excel driver:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_excel.ps1 -Send
```

`run_excel.ps1` runs `ingest --all` over `excel_new/`. Because ingestion is
file-driven, the usual trigger is **on file arrival** rather than a fixed clock:
either schedule it a few times a day, or add a folder-watch trigger on
`excel_new/`. State + `excel_ingested/` make repeated runs idempotent.

---

## 6. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `No vessel config matches IMO <n>` | Add/adjust `config/excel_vessels/<key>.yaml` with that `imo`. |
| `<key>.yaml maps to form id(s) not in <form>.html` | A `form_types` / `bunker_form_type` value isn't a `<form id>` in that vessel's HTML (the error lists the ones it has). Fix the YAML; nothing was built for that file. |
| `[SKIP  ] Excel row N: unknown Form Identifier 'X'` | Add `X: <form id>` under `form_types` in the vessel YAML. |
| A fuel grade comes out blank on the form | The Bunker/template grade isn't in `fuel_aliases.yaml`, or none of its candidates is in the vessel's `fuel_types`. Add the mapping. |
| All rows show as "already sent" | Their keys are in `state/<key>.json`. Expected on a re-run; clear specific keys to resend. |
| `Graph sendMail failed [4xx/5xx]` | Same as the API path — the send is retried with backoff; the key is only recorded after a real success, so no duplicate send. |
| File didn't move to `excel_ingested/` | Only `--send` runs move it, and only after all rows are processed without an abort. Dry runs never move it. |
| `NOTE: all sends above SUCCEEDED ... file could not be moved` | The emails went out and are recorded in state; only the file move failed (e.g. the workbook is open in Excel). Close it and move/delete it by hand — re-running is safe, everything already sent is skipped. |
| Want a line per report | Add `--verbose`; otherwise a live counter updates in place (terminal) or prints every 25 items (redirected log). |
| A big send looks slow / stalled | Expected: Graph is rate-limited to one email every `GRAPH_SEND_MIN_INTERVAL_S` (default 2.0s), so ~350 emails take ~12 min. The run prints the estimate up front and the counter ticks per email. Raise/lower via `.env`. |
| `[FUEL  ] fuel column 'X': none of its mapped form types [...] exist in <form>.html` | That fuel column resolves only to types this vessel's form doesn't offer, so those records were **not sent**. Fix by (a) correcting the column name in the Excel, (b) adding the vessel's real form fuel type to that group's `form_types` in `mappings/excel/fuel_aliases.yaml`, or (c) if it's genuinely a manual-entry biofuel, removing its name from the alias table so it passes through verbatim. Re-run the dry run until `FUEL` is 0. |
| `[PORT ] Port 'X' is not in the ports master` / `Port is blank` | The report **Port** and bunker **Port** are upper-cased and must EXACTLY equal a name in the ports master (the cached GeoPerform `Ports` table) — or be a UNLOCODE in it; the master's UPPER-CASE name is what is sent. Otherwise the record is **held**. (**Upcoming Port** never holds: a match takes the master name, an unmatched value is sent as-is in upper case and listed as `[NOTE ]`, blank is fine.) Fix by adding the port (exact name + UNLOCODE) to the ports master and running `python -m geoforms ports --refresh`, or by correcting the name in the Excel to the master's exact spelling; then re-ingest (the file stayed in `excel_new/`; already-sent records are skipped). |
| `[INCOMPLETE] Excel row N: missing <column>` | That row is missing one of the four mandatory key columns (IMO Number / Form Identifier / Report Date/Time / Voyage No), so its report was **not sent**. Open the `Vessel Report Template` sheet at the row number shown, fill the column, and re-ingest. |
| Report Date/Time not parsing | Expected format `dd-mm-yyyy HH:MM+HH:MM` (offset included). Fix the cell and re-run. |

---

## 7. Guarantees

- The API path (`poll`) and this path never touch each other's fetch logic; they
  only share `codegen`/`emailbody`/`graph_mailer`/`state`.
- Sends are idempotent: the natural key is recorded per successful send.
- No source data leaves the machine beyond the encrypted form code in the email;
  no source CSV is written.

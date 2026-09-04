# GeoForms Noon-Report Automation

Fetch a vessel's daily noon data from Databricks (Delta Sharing), map it onto
the GeoServe offline form fields, generate the encrypted submission **code**
exactly as the form's own JavaScript would, and e-mail it to the GeoServe intake
address via Microsoft Graph — where an existing automated process ingests it.

Built to run **manually per day now** and be flipped to **fully unattended**
(Windows Task Scheduler) later, for **any number of vessels**.

> **New here / not sure what runs what? Read [RUNBOOK.md](RUNBOOK.md) first** —
> it explains the data flow, what to check, what to fill in, and how to verify
> the mapping, in plain English.

```
  Databricks                                                     Microsoft Graph
  Delta Sharing        this repository                          (app-only send)
 ┌───────────┐   fetch  ┌──────────────────────────────────────┐   send   ┌──────────────────┐
 │ silver_slog│ ───────▶ │ CSV → mapping → form object → AES code │ ───────▶ │ forms@geoserves… │
 │  *_extract │          │      → e-mail (subject/body/.eml)      │          │  (auto-ingested) │
 └───────────┘          └──────────────────────────────────────┘          └──────────────────┘
```

## How the "code" is generated (and why this is safe)

The GeoServe form is an **offline** form: clicking *Submit* builds a form object,
encrypts it, and shows it for e-mailing. From the form's own JavaScript
(`PreviewControl.getEncryptedFormData`):

```js
CryptoJS.AES.encrypt(
   JSON.stringify(formObject),
   "secret9320052021",                    // key (16 bytes → AES-128), iv == key
   {mode: CBC, padding: Pkcs7}
).toString()                              // base64 of the raw ciphertext
```

This project reproduces that in Python (`geoforms/codegen.py`) and a
**known-answer test** (`tests/test_codegen.py`) locks the output to be
**byte-for-byte identical** to the form's CryptoJS. So the pipeline needs no
browser — it builds the same code directly, which is fast, deterministic, and
easy to schedule. The key is a shared obfuscation constant embedded in the
client HTML, not a data-protection secret.

> **Verify against the real form any time:** submit the form by hand, copy the
> code, and run `python tools/decode_code.py "<code>"` to see the exact JSON —
> then diff it against the pipeline's `output/<vessel>/<report>_<date>.json`.

## Repository layout

```
config/
  settings.example.yaml       global settings (fetch window, selection, email)
  vessels/eagle_passos.yaml    one file per vessel (ShipId, IMO, form path, …)
credentials/                   secrets (gitignored) + setup guide
forms/<vessel>/*.html          each vessel's offline form HTML
mappings/                      ← THE customizable field mapping (YAML, no code)
  _common.yaml  noon_report.yaml  arrival_notice.yaml  departure_notice.yaml  bunker_report.yaml
geoforms/                      the Python package
  config  fetch  datastore  selection  formspec  mapping  transforms
  tablebuilders  formobject  codegen  emailbody  graph_mailer  pipeline  cli
scripts/run_daily.ps1          manual daily driver (Task Scheduler ready)
scripts/register_task.ps1      one-shot Scheduled-Task registration
tools/decode_code.py           decrypt any code back to JSON (verification)
tests/                         pytest suite (incl. CryptoJS parity + integration)
data/    output/               runtime CSVs / generated .eml+code+json (gitignored)
```

## Quick start

```powershell
# 1. Clone, then set up the environment (creates .venv, installs deps, copies templates)
powershell -ExecutionPolicy Bypass -File .\setup.ps1
#    (or, to reuse your existing conda "misc" env:)
#    conda activate misc ; pip install -r requirements.txt

# 2. Fill in secrets
#    - .env                                   Graph creds + DRY_RUN
#    - credentials\delta_sharing_profile.json Databricks token   (see credentials\README.md)

# 3. First run — a DRY RUN (builds everything, writes a .eml, sends nothing)
python -m geoforms run --vessel eagle_passos --report noon --date 2026-07-13 --dry-run
#    Inspect output\eagle_passos\eml\noon_2026-07-13*.eml (+ code\, json\, source\)

# 4. When happy, send for real (needs Graph configured, DRY_RUN=false or --send)
python -m geoforms run --vessel eagle_passos --report noon --send
```

## Usage

```powershell
python -m geoforms list                                   # vessels & reports
python -m geoforms explain --vessel eagle_passos --report noon --date 2026-07-13   # field-by-field mapping trace
python -m geoforms fetch  --vessel eagle_passos --since 2025-12-01 --until 2025-12-31   # ranged data pull
python -m geoforms poll   --vessel all --fetch --fresh --dry-run   # preview every new report
python -m geoforms poll   --vessel all --fetch --fresh --send      # go live (compact summary output)
python -m geoforms poll   --vessel all --since 2025-12-01 --until 2025-12-31 --fetch --fresh --send  # bounded backfill
python -m geoforms decode output\eagle_passos\code\noon_2026-07-13T1200_NoonPort.code.txt
```

**`poll` is the real entry point** (see RUNBOOK §6) — it processes every new
report, applies complete-or-hold, dedupes against `state/<vessel>.json`, and
persists state **incrementally** (each send is recorded the instant it succeeds,
so a crash/interruption never loses or re-sends work). Sends are rate-limited and
retried on transient Graph throttling (429/503). Its flags: `--fetch`, `--fresh`,
`--since`/`--until` (bound the send range; with `--fetch` also bound the fetch
window), `--limit N` (cap performance reports; `0` = bunkers only), `--verbose`
(per-report detail; default is a live progress line + per-vessel/grand-total
summary), `--dry-run` / `--send`. Artifacts (`.eml`, `.code.txt`, `.json`,
`source\*.csv`) are always written under `output\<vessel>\{eml,code,json,source}\`.

`explain` is your mapping-verification tool: it prints, per field, the source
column → raw value → transform → final value (see RUNBOOK Part C).

`run` is for **debugging one build only** (no state): `--vessel <key|all>`,
`--report <noon|arrival|departure|bunker|all>`, `--date <YYYY-MM-DD|today|
yesterday>`, `--fetch`, `--fresh`, `--dry-run` / `--send`.

Dry run vs. send is controlled by (in order) `--dry-run`/`--send` → `DRY_RUN` in
`.env` → `runtime.dry_run` in settings. **Default is dry run** — nothing is sent
until you opt in.

## The daily selection logic

For a target date (default: *yesterday*), the pipeline picks **one** source row:
the `logabstractentries` entry for this ShipId whose `EventType` matches the
report (`NoonSea`/`NoonPort`/… for noon) and whose **local date** equals the
target. Ties prefer a `Complete` status and the latest entry. All configurable in
`config/settings.yaml` (`selection:`) and the mapping's `event_types`.

The fetch pulls a small **trailing window** (`fetch.lookback_days`, default 3) so
a late-arriving or edited report for the target day is still captured.

## Customizing the mapping

The mapping is intentionally **data, not code** — see
[`mappings/README.md`](mappings/README.md). Each form field is bound to a CSV
column (+ optional transform) in a commented YAML file. Best-guess bindings carry
`verify: true`; every run prints a **VERIFY** list of them, and the decode tool
lets you confirm against a real submission. Nothing about adding/adjusting a
binding requires touching Python.

## Adding a vessel

1. Copy `config/vessels/eagle_passos.yaml` → `config/vessels/<key>.yaml`; set
   `key`, `ship_id`, `imo`, `vessel_name`, `vessel_code`, `client_name`.
2. Drop that vessel's form HTML at `forms/<key>/...` and point `form_html` at it.
3. `python -m geoforms run --vessel <key> --report noon --fetch --dry-run`.

The form-specific metadata (refId, version, select options, recipient) is read
straight from that vessel's HTML, so different form versions per vessel just work.

## E-mail (Microsoft Graph, app-only)

Unattended sending uses an Azure AD app registration with the **application**
`Mail.Send` permission. Full setup (incl. scoping to a single sender mailbox) is
in [`credentials/README.md`](credentials/README.md). Config lives in `.env`
(`AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` or a certificate,
`GRAPH_SENDER`). The recipient defaults to the address embedded in the form
(`forms@geoserves.com`); set `RECIPIENT_OVERRIDE` in `.env` to send to yourself
while testing.

## Automating (later)

When manual runs look right, register the scheduled task:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Time 13:30        # dry run
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Time 13:30 -Send  # live
```

> The data fetch needs the corporate network / proxy (the code routes TLS through
> the OS trust store via `truststore`, as the original downloader did). Run the
> schedule on an on-prem/VPN Windows host, not a public CI runner.

## Development

```powershell
pip install -r requirements.txt -r requirements-dev.txt
pytest -q
```

`tests/test_codegen.py` is the guardrail: if a change ever makes the generated
code diverge from the form's CryptoJS, it fails.

## Status

- ✅ Fetch, selection, mapping engine, transforms, form-object build, AES code
  generation (CryptoJS-verified), e-mail body/.eml, Graph sender, CLI, multi-vessel,
  dry-run/live, tests — all working end-to-end on the sample data.
- ✅ **Send hardening** (production-scale backfills): Graph 429/503 retry + backoff
  + rate-limit; **incremental, atomic state** (per-send `sent_ids`, crash-safe — no
  lost work, no duplicate re-sends); artifacts always written before sending;
  bounded backfill (`--since/--until`, fetch capped at the range + buffer); compact
  summary output by default (`--verbose` for detail); unique bunker artifact names.
  Completeness gaps are measured in UTC (correct across at-sea clock changes).
- 📋 **Coverage** (see [FIELD_CHECKLIST.md](FIELD_CHECKLIST.md), regenerate with
  `python tools/field_checklist.py`): Noon 65/115 fields mapped, Arrival 61/109,
  Departure 53/93 (+ auto metadata/master + table builders). The remaining
  unmapped fields are all things genuinely absent from the extract (engine-room
  gauges, swell/sea-state, cargo-tank ops, free-text) — a human would leave those
  blank too.
- ⚠️ Mapping bindings flagged `verify: true` are best-guesses (units / exact
  column) from a single sample extract. Confirm them with `geoforms explain` +
  the decode tool against one real manual submission per report before going
  live (RUNBOOK Part C).
- 📄 **Data sources:** the mapping reads `logabstractentries` (the flattened noon
  abstract — primary source) **and** `eventreports.EventReportData` (the richer
  *raw* view of the same events, joined on `EventId`). The weather block
  (air temp, sea temp, barometric pressure, wind force/direction, sea height) is
  now wired from `eventreports` via `table: eventdata` — see `mappings/_common.yaml`.
  Units there differ (Kelvin, Pascal, radians) and are converted by transforms.
  `fuels` (bunker BDNs) was empty in the sample. See RUNBOOK Part D.
- ✅ The consumption / ROB tables are fully built by the aggregate engine
  (`formobject.py` step 4b overrides the mapping's `builder: manual`): per-fuel
  bunker-ROB (`in/atseabunkerrobdetails`), per-event ROB start/end + per-use
  consumption (`in/atseaeventrobdetails`), and the FUEL CHANGEOVER table
  (`fuelchangeoverrob`) — Begin/EndFuelChangeOver pairs sliced per report window,
  distance + consumption pro-rated by time, ROB start/end chained from the
  pro-rated consumption (grade From/To, per-fuel ROB, machinery consumption). BDN
  bunker lines are built by the pipeline's bunker-report path from `fuels` + the
  `Bunkering` event.
- 🔜 Still `builder: manual` (left blank on the form for the crew): forward-looking
  planning sub-tables only — `upcomingPorts`, `expectedrobandintake`,
  `berthingdetails`. These are not in the noon/event source (crew-entered).
```

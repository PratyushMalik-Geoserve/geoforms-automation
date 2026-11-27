# forms-ingestion-simulator — build spec

Status: **ready to build** (decisions D1–D36; final steps done 2026-11-27) · module for **gp-internal** (`Geoservedmcc/gp-internal`, branch from `prod`, PR to `prod`).

## 0. How to use this document

This is the brief for building a new gp-internal module that replaces the command-line Excel
ingestion in this repository (`python -m geoforms ingest`). It is written for the Claude Code
session that builds the module and for the people reviewing that work.

- **Work in gp-internal.** Open Claude Code in a gp-internal clone with this repository added for
  reading: `claude --add-dir <path-to>\geoforms-automation`.
- **gp-internal's own rules come first** for structure, naming, security and style: its root
  `CLAUDE.md`, `backend/src/modules/CLAUDE.md`, `frontend/src/app/modules/CLAUDE.md` and
  `docs/MODULE_DEVELOPER_GUIDE.md`. Section 3 lists what this module needs from them.
- **The Python code is the reference implementation** for how a workbook becomes a form, a code
  and an email (section 15 maps each piece to its file). Where this document and the Python differ,
  **this document wins**; section 16 lists every deliberate difference.
- Items marked **OPEN** need a decision from the module owner before or during the build.

## 1. Goal and scope

Users with access upload a vessel's Excel workbook, see every problem in it, fix the problems
(some automatically, with their approval), review the forms the workbook produces, open any form
to check it, and send chosen forms to the GeoServe forms mailbox for UAT or Prod. Every send is
recorded in MariaDB, which replaces the per-vessel JSON state files.

**In scope:** everything in sections 4–13.

**Out of scope for v1:** the Databricks/API path (`poll`) and everything only it uses
(aggregation, completeness holds, port-call locks); fuel-name aliases; the other form types in the
vessel HTMLs (Statement of Facts, Pump Log, Cargo Handling, Delay/Off-hire); checks across files
against what was sent before;
saved or resumable sessions; a per-session audit log; a "send test copy to me" button;
Claude-proposed fixes (the hook exists; the prompt comes later, see 8.3); starting a send job
immediately (D29).

## 2. Decisions already made

| # | Decision |
|---|---|
| D1 | The module key is `forms-ingestion-simulator`. |
| D2 | The logic is ported to C# (.NET 8) and Angular 14 to match gp-internal. It does not call Python. |
| D3 | Forms are filled and emailed as today. The **sender is the Optimisation mailbox** (`IOptimisationMailboxConnector`, optimisation@geoserves.com). |
| D4 | The recipient is chosen by the user: **UAT** → `forms.gpuat@geoserves.com`, **Prod** → `forms@geoserves.com`. A separate **recipient override** may be set to `optimisation@geoserves.com` or `performance@geoserves.com` only (a dropdown, not free text). |
| D5 | State files are replaced by MariaDB tables owned by this module. |
| D6 | The platform owner adds a **UAT GeoPerform connector** to gp-internal Core. This module depends on it (section 14). |
| D7 | Check rules come from what the form requires and are then fixed in code. Datetime cells must use the form's format (section 7.1). Enumerated columns must hold one of a fixed set of values. |
| D8 | Fuel names in the workbook must exactly match the form's fuel types; there are no aliases. A biofuel is written with a reserved prefix, which is removed before the name goes into the form (section 7.3). |
| D9 | The duplicate key for bunker forms includes the fuel grade. |
| D10 | Uploading a vessel's form creates its config automatically. If the form needs values the HTML cannot supply (the LNG constants), the vessel is **not ready** until a Write user fills them in, and ingestion is blocked until then. |
| D11 | The uploaded form HTML must belong to the vessel selected in the dropdown. |
| D12 | Access levels are cumulative (Read ⊂ Write ⊂ Full). See section 3.2. |
| D13 | Checks have three severities: Error blocks, Warning must be acknowledged, Info is display only. |
| D14 | The validation download is the user's workbook with problem cells highlighted, and nothing else. |
| D15 | Proposed fixes are listed in a popup and accepted or rejected one at a time. Accepted fixes can be downloaded as a partly fixed workbook. |
| D16 | The forms table lists **every** form the workbook produces and shows two statuses for each. **Validation**: Valid, Valid with warnings, or Failed. **Send**: New, Changed since sent, or Already sent. A Failed form cannot be selected. An Already-sent form can be selected only when a recipient override is set (D23). |
| D17 | Sending runs on the server in the background, so it continues if the browser is closed. The UI shows each form's status as it is sent. Because gp-internal forbids background services in modules, this is done with a scheduled job (10.1). |
| D18 | Duplicate protection is enforced by MariaDB constraints. |
| D19 | A UAT/PROD banner appears on every page, and sending needs a confirmation. |
| D20 | A summary email goes to the user who started the send, at the address on their GeoPerform user record. |
| D21 | Every send attempt is recorded. Every table has audit columns. Deleting a sent-form record is a soft delete. |
| D22 | The Mapping page is generated from the same mapping definition the code uses. |
| D23 | Already-sent forms **may** be sent to an override address, for testing. Override sends never write `sent_form` rows. |
| D24 | **Validation covers every row, and an Error blocks only the form it belongs to.** The user can send the valid forms and leave the failed ones, or fix the workbook and re-upload. Only problems that prevent reading the workbook at all block the whole file (7.0). The form-type ticks are **filters on the forms table only**. |
| D25 | A form is checked by downloading it **filled in** (13.3), not by viewing it inside the application. |
| D26 | A form HTML whose `EmailId` is the UAT address while Prod is chosen, or the reverse, raises a **Warning** (V05). |
| D27 | The biofuel prefix is `biofuel` (W04). |
| D28 | **Every field the form marks required must be filled**, which is an Error (R19). A required field that the workbook template has no column for blocks the vessel's config (V06). |
| D29 | Starting a send job immediately, instead of at the next scheduler tick, is deferred. v1 starts within a minute (10.1). |
| D30 | The checks in section 7 are confirmed for now (OPEN-7). |
| D31 | **The template is generated per vessel** from the Vessel Configs page (section 19). It is built from the vessel's own form plus the column catalogue, with options such as LNG units, twin main engines and optional fields. This replaces "template issued separately". |
| D32 | **A generated template has a column for every fillable field** of the vessel's Noon, Arrival, Departure and Bunker forms, so every required field has a source (resolves OPEN-9). Fields the form calculates itself are never asked for. |
| D33 | **Conditional required fields follow the form's own workflow** (resolves OPEN-10). The rules are **read from each form's `fieldMaster`**: per field and per form, `isRequired`, `visibility = {trigger field, equals, value}` and `formula`. A field the form hides is not required and not sent, and a field the form calculates is never asked for; the module calculates it (9.2). The table and row rules common to every build are in the catalogue. The full analysis is in `docs/fis-template/form-workflow/`. |
| D34 | Form Identifier is `Noon`, `Arrival` or `Departure`. Location is `N` (at sea) or `S` (in port) and is required for Noon. This matches the base template and the ingestion tool. Dates follow the form's format (D7), not the base README's `yyyy-mm-dd`. |
| D35 | Exact fuel names (D8) come from the form. **Fuel-group headers** must be one of the report fuel table's pre-filled fuel types (`defaultData`). **Bunker Fuel Grade** must be one of the bunker form's fuel list. |
| D36 | Confirmed on 2026-11-27: R21–R25 (the form's own submit checks), dates as `dd-mm-yyyy HH:MM±HH:MM`, and Location `N`/`S` (D34). |

## 3. Module identity and access

### 3.1 Identity (gp-internal "five places" contract)

| Place | Value |
|---|---|
| Frontend folder | `frontend/src/app/modules/forms-ingestion-simulator/` |
| Frontend route + `data.moduleKey` | `/modules/forms-ingestion-simulator` |
| `ModuleDescriptor.Key` | `forms-ingestion-simulator` |
| Backend route prefix | `api/modules/forms-ingestion-simulator` |
| `[RequireModule]` and `ModuleAccess` grant | `forms-ingestion-simulator` |
| Backend project | `GpInternal.Modules.FormsIngestionSimulator` |

### 3.2 Access levels

| Feature | Read | Write | Full |
|---|---|---|---|
| Mapping page | ✓ | ✓ | ✓ |
| Sent Forms page: view | ✓ | ✓ | ✓ |
| Ingest page: upload form HTML, upload workbook, validate, review fixes, download filled forms, send | | ✓ | ✓ |
| Vessel Configs page: view and edit vessel configs | | ✓ | ✓ |
| Sent Forms page: **delete** records so forms can be re-sent | | | ✓ |
| Module Settings page (recipients, pacing, biofuel prefix, and settings added later) | | | ✓ |

Enforce every row on the API with `[RequireModule("forms-ingestion-simulator", ModulePolicy.X)]`.
The frontend only hides what the user cannot use; it is not the security boundary.

### 3.3 Platform conventions this module must follow

Read from `gp-internal@prod` on 2026-11-27. The module recipes are the authority; this list covers
only what this module depends on.

**Module shape**
- Backend folders: `FormsIngestionSimulatorModule.cs` (`IAppModule`: `Descriptor` +
  `RegisterServices`), `Controllers/`, `Services/`, `Repositories/`, `Contracts/`, plus
  `Database/`, `Jobs/` and `Domain/` as needed. The project may reference only `GpInternal.Core`.
- Every controller carries `[ApiController] [Route("api/modules/forms-ingestion-simulator/...")]
  [Authorize] [RequireModule("forms-ingestion-simulator")]`. Raise the level per action, or per
  controller (an `Admin` controller at `ModulePolicy.Full`, as in data-iq's
  `DataIqAdminController`).

**Things that switch the module off at startup** (`ModuleConventionValidator`,
`ModuleEndpointProbe`; logged as `MODULE SWITCHED OFF`):
- registering an `IHostedService` or `IStartupFilter`;
- replacing platform services;
- calling `ValidateOnStart()`;
- `RegisterServices` throwing;
- a controller missing its route prefix or `[RequireModule]`.

That is why sending uses a **scheduled job**, not a background service (10.1).

**MariaDB**
- Tables must be named `forms_ingestion_simulator__<name>` (`MariaDbStatementGuard.TablePrefixFor`).
- The guard allows DML and DDL (`CREATE`/`ALTER`/`DROP TABLE`, `CREATE`/`DROP INDEX`) on the
  module's own tables only, and foreign keys only between own tables. It refuses views,
  procedures, triggers, `SET`, `USE`, `LOAD DATA`, `/*! */` comments, schema-qualified names and
  batches, and bulk copy is unavailable. Insert many rows with multi-row `INSERT`s in one
  transaction.
- The writing module is identified when the connection opens: from the endpoint's
  `[RequireModule]` key, or from `ModuleExecutionScope` inside a scheduled job. Nothing may write
  after its request has ended (no fire-and-forget `Task.Run`).
- **There is no migration runner.** Use idempotent DDL in `Database/` (`CREATE TABLE IF NOT
  EXISTS`, `ADD COLUMN IF NOT EXISTS`), embedded in the DLL, and applied from a Full endpoint
  (`POST admin/install-tables`). The Settings page shows missing tables and has a "Create missing
  tables" button. Follow data-iq's `Database/DataIq.sql` + `Repositories/SchemaRepository.cs`
  (`ApplyAsync`, `MissingAsync`). Never create tables at startup.
- Use `ENGINE=InnoDB`, `utf8mb4_unicode_ci`, and UTC columns with the `_utc` suffix.

**Users**
- `ICurrentUserAccessor` gives `UserId` (the GeoPerform user id, a long) and `Username`, but **no
  email**.
- Email comes from `IModuleAccessResolver.ResolveAsync(userId)` → `User.Email`.
- The caller's level comes from `IModuleAccessResolver.GetPolicyAsync(userId, key)`. The pattern
  is data-iq's `Services/DataIqAccess.cs`.

**Mail**
- `IOptimisationMailboxConnector.Mailbox.SendMail.PostAsync(new SendMailPostRequestBody {
  Message = …, SaveToSentItems = true }, cancellationToken: ct)`.
- This module is the **first** to use the Optimisation connector. daily-report's
  `Services/ReportMailer.cs` shows the same pattern with the Performance connector.

**Excel**
- Use **ClosedXML 0.105.1**, already referenced by DailyReport and EovTracker. Do not add EPPlus
  or NPOI.

**Uploads**
- **This is the first file upload in gp-internal.** There is no `IFormFile` endpoint and no
  request-size configuration (Kestrel's default limit is about 28.6 MB).
- Put an explicit `[RequestSizeLimit]` on each upload action: 20 MB for form HTML, 10 MB for
  workbooks.
- Check that the frontend `HttpService` can post `FormData` without forcing a JSON content type.

**Frontend**
- Angular 14 NgModules only (no standalone components, `inject()` or signals). **No new npm
  packages**; PrimeNG modules not yet imported anywhere (`FileUploadModule`, `StepsModule`) are
  fine, because PrimeNG is already a dependency.
- Every data view has loading, error (`error.displayMessage`) and loaded states.
- Sub-pages are child routes with an in-module tab bar, as in data-iq's
  `components/dq-header/` (`routerLink` + `routerLinkActive`; the Full-only tab hidden with
  `*ngIf`).
- Gate in-module features with `moduleAccess.hasAccess('forms-ingestion-simulator', 'Write' |
  'Full')`. The top-level route uses `data: { moduleKey, policy: 'Read' }`.

**Shared files a module PR may touch**
- `GpInternal.Api.csproj` (the ProjectReference)
- `GpInternal.sln`
- `appsettings.json` (`ModuleAccess` grants, with `ModuleAccessResolverTests.ConfiguredGrants`
  updated to match)
- `modules-routing.module.ts` (one block, alphabetical)

Everything else outside the module folders belongs to the platform owner.

## 4. Environments, recipients and sender

- **Environment** (UAT or PROD) is the first choice on the Ingest page, and nothing else on the
  page works until it is chosen. It decides:
  - the default recipient (D4);
  - which GeoPerform database supplies the vessel dropdown and the ports list:
    - **Prod**: the Snowflake replica, gp-internal's default. Vessels come from `RAW."gp_Vessels"`
      (`"IMONumber"` is VARCHAR, so use `TRIM`, plus `"VesselName"`, `"Status"`, `"IsDeleted"`
      and `deleted_in_src`; see DailyReport `QueryConstants.VesselMasterQuery` and DataIq
      `Database/ActiveVessels.snowflake.sql`). Ports come from `RAW."gp_Ports"` (`"PortId"`,
      `"Name"`, `"UNCode"`, `"IsDeleted"`, `deleted_in_src`). A vessel or port added in
      GeoPerform appears only after the replica's sync delay.
    - **UAT**: the new UAT connector (section 14), using `dbo.Vessels` and `dbo.Ports` with the
      same columns.
    - Cache each environment's port list in memory (for example for 1 hour).
  - which vessel config and form HTML are used (section 6), because **a vessel's UAT and Prod
    forms differ** (Eagle Passos: different `refId`, sections added or removed, different
    mandatory fields and defaults);
  - which sent-forms history is used to detect duplicates.
- **Recipient override**: a separate, optional field holding one of the two allowed addresses
  (D4). It changes only where the email goes. Sends to an override address:
  - are recorded in the send-attempt table (D21) but **not** in the sent-forms table, so they
    never block or mark a UAT/Prod send, and never appear on the Sent Forms page;
  - **may include already-sent forms** (D23).
- The **sender** is always the Optimisation mailbox connector. Recipient addresses and the
  override list are Full-only module settings, seeded with the values in D4.

## 5. User journey

### 5.1 Pages (child routes of the module)

| Page | Route | Minimum level |
|---|---|---|
| Ingest | `/ingest` (default) | Write |
| Sent Forms | `/sent-forms` | Read |
| Mapping | `/mapping` | Read |
| Vessel Configs | `/vessel-configs` | Write |
| Settings | `/settings` | Full |

A Read-only user lands on Sent Forms. The banner shows the chosen environment in a distinct colour
(PROD clearly different from UAT) on every page that has one chosen.

### 5.2 Ingest page, in order

1. **Environment**: UAT or PROD, plus the optional recipient override (section 4).
2. **Vessel**: a searchable dropdown loaded from the chosen environment's vessels table
   (name, IMO, code).
3. **Vessel form**:
   - If the vessel has a form on file for this environment, show "on file, uploaded <date> by
     <user>" with a Replace button.
   - If not, upload is required. On upload, run checks V01–V06 (section 7.2), parse the form,
     and create or update the vessel config (section 6).
   - If the config is not ready, show which items are missing with a link to Vessel Configs,
     and stop here.
4. **Workbook**: upload an `.xlsx`, then click **Validate**. Every row is validated (D24).
5. **Results**: the issues and the forms table are shown together.
   - **Issues**:
     - counts by severity;
     - an issues list with columns: severity, check ID, Excel sheet, row(s), column, value found,
       expected, what to fix, and the form(s) affected. Filter by severity and by check;
     - **Download highlighted workbook** (D14);
     - **Review proposed fixes (n)** opens the fixes popup (section 8).
   - If a file-level check fails (7.0), no forms can be built. Only the issues are shown, and the
     user must fix the workbook and re-upload.
6. **Forms table** (requirement 7). It lists every form the workbook produces, including failed
   ones. Columns:
   - Form date (report time as written, with offset)
   - Form identifier
   - Location (At sea / In port)
   - Port
   - Voyage No
   - Fuel grade (bunkers)
   - Excel row(s)
   - **Validation**: Valid, Valid with warnings, or Failed (with the issue count; clicking it
     filters the issues list to that form)
   - **Send status**: New, Changed since sent, or Already sent

   Filters (requirement 17): form type (Noon at sea, Noon in port, Arrival, Departure, Bunker,
   in any combination), validation, and send status.

   Selection rules: a Failed form cannot be selected. An Already-sent form can be selected only
   when a recipient override is set (D23).
7. **Fix and re-upload (optional)**: the user may fix the workbook and validate again as often as
   needed, or go on and send only the valid forms.
8. **Check a form**: each row has a **Download filled form** action (D25, 13.3).
9. **Send**: select some rows or "select all (filtered)", then click Send. A confirmation shows:
   - "Ready to send **N** forms to **<address>**"
   - the environment badge
   - a count per form type
   - the estimated time (N × pacing interval)
   - if any selected form has warnings, "**n** of these forms have warnings" with a required
     "I have reviewed the warnings" tick

   The user must confirm.
10. **Progress**: each row's status updates live (Queued → Sending → Sent or Failed). The page
    also shows counters plus **Pause**, **Resume**, **Cancel** and **Retry failed**. The job
    starts within a minute (10.1), keeps running if the browser is closed, and reopening the page
    shows the user's active job.
11. **Summary email** to the user when the job ends (D20).

### 5.3 Sent Forms page (Read; delete is Full)

- Choose the environment (UAT or PROD; override sends are never listed), then the vessel. Every
  active sent record for that vessel is shown: form date, form type, fuel grade, sent at, sent by,
  recipient and job.
- Full users can select records and click **Delete**. The confirmation asks: "Have these forms
  been rejected on GeoServe? Deleting lets them be sent again; if they were not rejected,
  re-sending creates duplicates." Choosing **Yes, delete** soft-deletes the records
  (`is_deleted = 1` plus the audit columns), which frees the duplicate key. Cancel does nothing.
  The system cannot check rejections itself yet.

### 5.4 Mapping page (Read)

- A plain-language view of how workbook columns fill form fields, generated from the module's
  mapping definition (D22).
- Grouped by form section. Each line: Excel column(s) → form field label (from the chosen
  vessel's form when a vessel is chosen, otherwise the field name) → rule in words (for example
  "first non-empty of …", "× 1000", "only on the LNG fuel row").
- Also lists constants, value maps, the derived consumption rules (9.3), and form fields that no
  column fills.

### 5.5 Vessel Configs page (Write)

- A list per environment: vessel, IMO, form on file (date and user), status (**Ready** or
  **Incomplete — n fields missing**).
- Edit a config: view what was derived from the form (read-only), fill or change the editable
  fields (6.2), and replace the form HTML.
- **Download template** (D31, section 19). Allowed for Write users once the vessel has a form on
  file; the config does not need to be Ready. The options dialog shows:
  - **Fuel types**: the form's fuel types, all ticked by default, plus "add n biofuel groups".
  - **Field groups**: only the groups the vessel's form has (twin main engines, generators, shaft
    generator, CPP, auxiliary boilers, scrubber, LNG cargo, LNG units, charterers' orders, IGS and
    heating, water, shore power, anchorage, fuel changeover, berthing details), all ticked by
    default. A group whose fields the form requires unconditionally is ticked and **locked**.
  - **Optional fields**: include (default) or leave out the fields the form does not require.

  The file is named `<vessel>_<env>_template_<yyyy-mm-dd>.xlsx` and is generated on demand,
  never stored.

### 5.6 Settings page (Full)

- Recipient addresses for UAT and Prod.
- The override address list.
- Pacing interval between emails (default 2 s).
- Maximum retries per email (default 6) and backoff.
- Consecutive-failure limit before a job pauses itself (default 8).
- The biofuel prefix (7.3).
- The email subject prefix (default `Geoserve Forms`).
- More settings will be added later.

## 6. Vessel config and form HTML

Configs are keyed by **environment + vessel**, because UAT and Prod forms differ.

### 6.1 Derived automatically when the form HTML is uploaded

Parse the form the way `geoforms/formspec.py` does (fields from `data-field-name`,
`data-field-type` and `data-field-label`; section from the preceding `<legend>`; select options;
table columns; required flag; `EmailId`; `TimeZoneList`). Store the parsed result as JSON so that
the 4–11 MB file is not re-parsed on every validation.

| Config item | Derived from |
|---|---|
| Identity: `imo`, `vesselName`, `vesselCode`, `refId`, `clientName`, `principalId` | Hidden or read-only metadata inputs in the HTML (the `META_NAMES` in formspec) |
| `form_types` (Form Identifier → form id) | `<form id>`s in the HTML. Standard build: `NoonReportForm` / `ArrivalNoticeForm` / `DepartureNoticeForm`. LNG build: `…PerformanceReportingLNGForm`. Some builds use `ArrivalReportForm` / `DepartureReportForm`. Identify by prefix (`Noon…`, `Arrival…`, `Departure…`), as `report_kind` in `geoforms/excel/mapping.py` does. |
| `bunker_form_type` | The first of `BunkerReportForm`, `BunkeringFormForm`, `BunkeringFormLNGForm`, `BunkeringReportForm` present |
| Report fuel types | The `fuelType` of the pre-filled rows (`defaultData`) of the `atseabunkerrobdetails` / `inportbunkerrobdetails` groups in the form's `masterData`. This works for all 44 vessels; the dropdown itself is built by script, so it is not in the markup. |
| Bunker fuel types | The options of the `fuelType` column of the `gsfueltypeandquantity` group in `masterData`, falling back to the report fuel types |
| Tables | The `masterData` groups (`var masterData = [...]`, sometimes wrapped in `__hydrateMasterOptions(...)`). Each has column definitions (label, name, type, precision, options), `defaultData`, and `rowAddFuncName`, which links the table to its form section. |
| **Field rules** | `var fieldMaster = [...]` (one line of JSON, with nested `fields`). Per field and per form (`reportIndex`; match it to a `<form id>` by field-name overlap), store `isRequired`, `visibility` (`{name, criteria: "equals", value}`), `formula` (an arithmetic expression over `@field` operands) and `value` (the default, which matters for triggers such as Reliquification Plant Type = Partial). `isReadOnly` there is unreliable; use the HTML `readonly` attribute. |
| Allowed values for select fields, timezone offsets | From the form |

### 6.2 Filled in by a user (Write)

- **Constants** — form fields the workbook does not carry. They are **mandatory** when the
  vessel's form has the field:
  - `fueloilequivalent`
  - `modeofoperation`

  Seed this list from the LNG configs in `config/excel_vessels/*.yaml` (`constants`), and keep
  the list in module code so it can grow. A select-type constant must be one of the form's
  options.
- **Form-type routing overrides**, if auto-detection is ambiguous.

A config is **Ready** when every mandatory item is filled and valid and checks V03–V04 pass.
Vessels that need nothing extra (every non-LNG vessel today) are Ready straight after upload.

### 6.3 Form HTML storage

Store every upload as a version (gzip-compressed, with its SHA-256, size, file name and audit
columns) and mark one version current per environment and vessel. Old versions are kept for
traceability and are never served for new sends.

## 7. Validation

**This catalogue is a DRAFT; the final list is confirmed by the module owner.** It merges:

- (A) the Python Excel path (`geoforms/excel/*`, EXCEL_INGESTION_README.md §6);
- (B) the tech team's ingestion tool (`ingestion-tool-v2_19 2 (1).html`, `runValidation`,
  lines 1021–1180);
- (N) new checks from this module's requirements;
- (Form) the vessel form's own submit checks, from the form-workflow analysis (D33). R21–R25 were
  confirmed on 2026-11-27 (D36).

Severity is **E**, **W** or **I** (D13, D24). "Fix" names the mechanical fix that is proposed
(section 8).

- **E — Error**: the affected form is Failed and cannot be sent. An error on an event row fails
  its report. An error on a bunker row fails that bunker form.
- **W — Warning**: the form can be sent once the user ticks "I have reviewed the warnings" in the
  send confirmation.
- **I — Info**: display only.

### 7.0 File-level errors (nothing can be built)

These stop the whole file, because no form can be built reliably:

- W01 (missing sheet) and W02 (header not found);
- W03 when **no** row carries the selected vessel's IMO (the wrong workbook);
- the vessel config not Ready (V-checks).

Every other check fails only the forms it touches. That includes W04–W06 (fuel headers), which
fail the forms with data in the affected fuel block.

### 7.1 The datetime rule (from the form)

The form's date picker uses `dd-mm-yy` (jQuery for `dd-mm-yyyy`), a separate `HH:mm` time, and a
timezone chosen from the form's `TimeZoneList`. The **workbook rule** is therefore:

- text in the form `dd-mm-yyyy HH:MM±HH:MM`;
- the offset must be one of the vessel form's `TimeZoneList` values;
- a cell holding an Excel date value, or text with no offset, is an **Error** with no automatic
  fix, because the offset cannot be guessed. (Python silently assumed `+00:00`; do not port that.)

The form object stores every datetime as `YYYY-MM-DDTHH:MM:SS±HH:MM`, wall-clock time with the
offset and no UTC conversion (`to_form_iso`, `geoforms/excel/mapping.py:155`).

### 7.2 Vessel, form and config (checked when the form is uploaded or a config is saved)

| ID | Sev | Rule | Src |
|---|---|---|---|
| V01 | E | The HTML's `imo` equals the selected vessel's IMO (D11). If `vesselName` differs, that is a Warning shown with it. | N |
| V02 | E | The HTML contains at least one routable report form and fields beyond metadata (formspec's "metadata-only shell" guard). | A |
| V03 | E | Every `form_types` and `bunker_form_type` value is a `<form id>` in the HTML. | A |
| V04 | E | Every constant is set, and a select-type constant is one of the form's options. | A |
| V05 | W | The HTML's `EmailId` is the **UAT** address while **Prod** is chosen, or the reverse (D26). This catches a form uploaded under the wrong environment. | N |
| V06 | E | Every field the form marks **required** in a routed form has a source: a workbook column in the mapping definition, a config constant, or a value the module derives. Otherwise the config is **Incomplete**, and the missing fields are listed by form type. See Appendix A for today's gaps. | N (D28) |

### 7.3 Workbook structure

| ID | Sev | Rule | Src | Fix |
|---|---|---|---|---|
| W01 | E | The `Vessel Report Template` sheet exists. The `Bunker reports` sheet exists when Bunker is ticked. | A | — |
| W02 | E | The header row is found (the `Report Date/Time` label), and so is the bunker header (`Delivery Date`). | A | — |
| W03 | E | Every row's IMO equals the selected vessel's IMO. If no row does, the whole file is rejected (7.0). | A/N | — |
| W04 | E | Every fuel-group header is **exactly** one of the report fuel types, and every Fuel Grade (bunker sheet) is exactly one of the bunker fuel types (D35, 6.1). Either may instead be a **biofuel**. A biofuel is written as `biofuel` (any case) + one separator (space, `:`, `-` or `_`) + the name, for example `biofuel BEZE-LIS-091120252020`. The name after the separator is sent as written. An empty name is an error. The prefix text is a module setting with default `biofuel` (D27). | N (D8) | F2 when the only difference is case or spacing |
| W05 | E | No two fuel blocks have the same header. | B | — |
| W06 | E | No fuel block has data under a blank header. | B | — |

### 7.4 Report rows (`Vessel Report Template`)

A report is a group of consecutive rows sharing `IMO | Report Date/Time`. It has one main row
(blank Event Type) plus event rows (README §5).

| ID | Sev | Rule | Src | Fix |
|---|---|---|---|---|
| R01 | E | IMO Number, Form Identifier, Report Date/Time and Voyage No are filled on every data row. An incomplete event row blocks its report. | A/B | — |
| R02 | E | Each report has exactly one main row. | A/B | — |
| R03 | E | Form Identifier is `Noon`, `Arrival` or `Departure` (D34), and the vessel's form has that form. | A/B | F1, F2 |
| R04 | E | Location is `N` or `S`, and it is required when Form Identifier is Noon (D34). | A/B | F1, F2 |
| R05 | E | Every datetime column follows 7.1: Report Date/Time, event start and end, Start and End of Sea Passage, Required Arrival Time, SBE engine at berth, and the upcoming-port ETA. | A/B/N | F3 |
| R06 | E | No report key appears twice in the file (same time in two separate groups). | N | — |
| R07 | E | The main row has Latitude and Longitude in the position format the form uses (`DD° MM' SS" N`) and within range. | B | F4 |
| R08 | E | Port is filled for Arrival, Departure and Noon in port, and matches the environment's Ports table by exact upper-case name or UNLOCODE. The matched master name is what gets sent. An unmatched **Upcoming Port** is Info only and is sent upper-cased. | A/B | F2 |
| R09 | E | Every value written to a **select** field is one of that field's options in this vessel's form: Vessel Condition, event types (`gs…eventtypes`), weather and sea selects, value-map results (Type of Boil Off), and so on. | B/N | F1, F2 |
| R10 | E | Cargo Quantity is filled on a Laden Departure (when the form has the field). | B | — |
| R11 | E | Within Ice Edge and Refuge Port Call are `Yes` or `No` (when the form has the fields). | B | F2 |
| R12 | E / W | Event rows: start and end datetimes are required (E). Missing event start or end position is a W. | B | — |
| R13 | E | For Departure and Noon in port, the events tile the report period: contiguous with no gap or overlap, ending at the report time, and starting at the previous report's time when that report is in the file. Tolerance 60 s. | A | — |
| R14 | E | In a fuel block with data (main or event row), Remaining is filled, and it is also required when any consumption value is filled or Total Consumption ≠ 0. | B | — |
| R15 | — | Replaced by R23: the form itself requires the fuel balance to close (adjustment 0). | B | — |
| R16 | W | DWT is the same on every row. | B | — |
| R17 | W | Steaming Hours is filled on Noon at sea. | B | — |
| R18 | E | Every column mapped to a numeric field holds a number. | N | — |
| R19 | E | Every field that is **required and visible** for this report is filled (D28, D33). "Required" is `fieldMaster.isRequired` for this form type in the chosen environment's form; UAT forms require more fields. "Visible" means the field has no `visibility` rule, or its trigger field's value in this report (or the trigger's default when blank) equals the rule's value. Examples: Location = In Port / At Sea, Scrubber In Operation = Yes, STS Operation = Yes, Vessel Condition = Laden, LNG unit "in use" = Yes. Table rows follow the catalogue's row rules: upcoming-port columns all-or-none; event Obs Distance except on IDLE IN PORT; event positions only on NAVIGATING IN ICE; fuel Start and Remaining as a pair; every column of a Fuel Changeover or Berthing Details row. | N (D28, D33) | — |
| R21 | E | **Noon In Port and every Departure:** at least one in-port event, and the events' Obs Distances add up to Observed Distance (form submit check). | Form | — |
| R22 | E | **Noon In Port and every Departure:** the total event time is at most 26 h (form submit check). | Form | — |
| R23 | E | **Every fuel table:** adjustment = Start − Remaining − consumption is 0 (to the form's 3 decimals), where consumption is the sum of the "used for" columns. On in-port reports this is checked per event. If the event remarks mention "bunker", it is a W instead, as in the form. This replaces R15's Info. | Form | — |
| R24 | E | A DISCHARGING event has an L/D consumption above 0 (form submit check). | Form | — |
| R25 | W | On in-port reports, the main row's fuel groups are ignored because the form rolls the in-port fuel table up from the events (9.3). If they are filled and differ from the roll-up, this is shown as a W. | Form | — |
| R20 | I | Summary: reports with no weather data, and rows with an officer name. | B | — |

### 7.5 Bunker rows (`Bunker reports`)

| ID | Sev | Rule | Src | Fix |
|---|---|---|---|---|
| B01 | E | Delivery Date/Time follows 7.1. | A/N | F3 |
| B02 | E | Fuel Grade follows W04. | A/N | F2 |
| B03 | E | Port is filled and matches the Ports table (as R08). | A | F2 |
| B04 | E | The BDN quantity is a number. Density, sulphur and viscosity are numbers when filled. | N | — |
| B05 | E | No two rows have the same Fuel Grade and Delivery Date/Time. | N | — |
| B06 | W | A bunker form with the **same delivery date/time** is already sent for this vessel and environment under a **different fuel grade**. Imported history (14.4) and older forms used other names, for example `VLSFO (>20 CST)` where the bunker form now says `VLSFO`. Check before sending. | N | — |

### 7.6 Ingestion-tool checks deliberately not carried over

- Voyage pairing (Departure without a later Arrival): only matters for the tool's direct database
  load.
- Fuel master-list lookup: replaced by W04.
- The tool's SQL generation and password step.

### 7.7 Data-type and format checks (from the catalogue)

These apply to every column of a workbook. They come from the column catalogue
(`docs/fis-template/template-catalogue.yaml`, section 19) and the vessel's form. They extend R18
and replace the base template README's per-column rules, which are carried into the catalogue.

| ID | Sev | Rule | Fix |
|---|---|---|---|
| T01 | E | **Integer** columns (form type `integer`, or `decimal` with precision 0) hold a whole number. | — |
| T02 | E | **Decimal** columns hold a number. A value with more decimals than the form's precision is rounded when the form is built (shown as I). | — |
| T03 | E | A number is within the column's hard limits (`min` / `max`), for example ≥ 0 for quantities, 0–100 for percentages, 0–360 for heading, and 7 digits for the IMO. | — |
| T04 | W | A number is within the column's plausibility range (`warn_min` / `warn_max`), for example drafts ≤ 30 m, air temperature −60 to 60 °C, barometric pressure 870–1090 mbar, density 0.6–1.2 MT/m³, and sulphur ≤ 5 %. | — |
| T05 | E | **Text** is no longer than the column's `max_length` (for example Remarks 500, names 100). | — |
| T06 | E | **Datetime** columns follow 7.1. | F3 |
| T07 | E | **Latitude / longitude** columns follow the formats in 7.1 and R07. | F4 |
| T08 | E | **Select** columns hold one of the form's options (as R09). Scale columns (wind force, swell, sea state, directions) take the form's option text. A bare number or compass point that matches exactly one option is offered fix F5. | F1, F2, F5 |
| T09 | E / W | The workbook's `_meta` (section 19.3) names a **different vessel or environment** from the one selected (E), or a **different form version** from the one on file (W, "the form has changed since this template was made; download a new template"). | — |
| T10 | W | A workbook without `_meta` (not generated by the module) is read by header names (9.1). Columns that match no known header are listed as "ignored". | — |
| T11 | E | A required table-sheet row (Fuel Changeover, Berthing Details) links to a report that exists in the workbook (same Report Date/Time and Form Identifier). | — |

F5 (new mechanical fix): map a bare scale number or compass point to the form's option when
exactly one option matches. For example, `3` becomes the Douglas option starting `3`, and `NE`
becomes the direction option for NE.

## 8. Fixes

### 8.1 Flow

1. Validation produces **fix proposals** alongside issues. Each proposal has: id, check id, sheet,
   cell, value before, value after, and a reason.
2. **Review proposed fixes** opens a modal popup listing them. The user accepts or rejects each
   one in turn and can move back and forth through the list.
3. **Apply and download** writes the accepted fixes into a copy of the uploaded workbook. The
   copy keeps the highlights of any remaining issues.
4. The user finishes the rest by hand and re-uploads (requirement 6).

### 8.2 Mechanical fixes (v1, in code)

| ID | Fix |
|---|---|
| F1 | Trim leading and trailing spaces, and collapse repeated inner spaces, in enumerated and key text cells. |
| F2 | Change a value to the exact spelling of its allowed value when the only difference is case or spacing: Form Identifier, Location, select-field values, Yes/No, fuel headers and grades, port names. |
| F3 | Rewrite unambiguous datetime text that already has an offset, such as `yyyy-mm-dd HH:MM±HH:MM` or `dd/mm/yyyy HH:MM±HH:MM`, as `dd-mm-yyyy HH:MM±HH:MM`. Never for values without an offset. |
| F4 | Rewrite positions given as decimal degrees or `DD° MM.MM' N` into `DD° MM' SS" N`. The ingestion tool's `coordToDB` (line 847) is the reference. |
| F5 | Map a bare scale number or compass point to the form's option text when exactly one option matches (T08). |

### 8.3 Claude-proposed fixes (later)

Define an `IFixProposalProvider` interface. The mechanical fixes are one implementation; a
Claude-backed one (using gp-internal's `ClaudeConnector`) is added later and runs automatically
after each upload. Its proposals go into the **same** popup and are never applied without the
user accepting them. Do not build the Claude provider in v1, but make sure adding it needs no
change to the flow or the UI.

## 9. Building forms, codes and emails (port of the Python)

Port this behaviour exactly unless section 16 says otherwise.

### 9.1 Reading the workbook (`geoforms/excel/reader.py`)

- **A generated template is read through its hidden `_meta` sheet** (19.3). It maps every
  sheet, column and header to a binding (`field:x`, `fuel:<type>:<col>`, `event:x`,
  `upcoming:x`, `table:<t>:<col>`, `link:x`, `key:x`). Check that the header at each listed column
  still matches. If a user moved a column, find it by its header within the same sheet. A header
  that cannot be found is a W ("column missing").
- **Any other workbook** (no `_meta`) is read as Python does: address columns by header **name**,
  never by position. Normalise the label (`_norm`), try an exact match, then a unique containment
  match. Labels in `exact_columns` get no containment fallback. The names known are the
  catalogue's headers plus the vessel form's field labels.
- Find the header row by the `Report Date/Time` label (`build_template_layout`, :209).
- Find each fuel block by its `Start (MT)` header, with the grade in the row above. A block runs
  to the next block. The last block ends at the first header that is not one of the previous
  block's columns.
- Group rows into reports and bunker rows (`read_workbook`, :310; `_read_bunkers`, :413). Order
  event rows by **parsed** start time.

### 9.2 Form object (`geoforms/excel/mapping.py` `build_report_form_object`, :403; `build_bunker_form_object`, :512)

- Start from the HTML metadata, in `META_NAMES` order.
- Then add, in this order: `location`, the scalars (in columns.yaml order), value maps,
  constants, datetimes, `upcomingPorts`, the fuel table, and the event table.
- Bunker forms: metadata, `reporttime`, `port`, `mainremarks: ""`, then the fuel table. The table
  is called `gsfueltypeandquantity` in most builds but `fueltypeandquantity` in the
  `BunkeringForm…` builds (Amasya, Anatolia, Ankara, Besiktas GH, Harbiye, Ulus 1, Van). Take its
  name from the form.
- A field is written only if the target form has it.
- **Every leaf value is a string.** Numbers use `_fmt2` (`f"{n:.2f}"`) or `_scalar_str` (an
  integer value prints as an integer; otherwise six decimals with trailing zeros removed).
  `scalar_scale` multiplies and then rounds to one decimal.
- Zero "used for" and consumption values are left out.
- **Fields the form calculates** (D33): when a field has a `fieldMaster.formula` in this form,
  calculate it as the form does and ignore any workbook value. Examples: `averagerpm =
  @mainenginerevs/@mainenginehrs/60`, `averagekw`, `reportedspeed`, `meandraft`, `slip`, and the
  LNG averages per engine, generator and cargo tank.
  - Implement a small arithmetic evaluator (`+ - * /`, parentheses, numbers, `@field`). Never use
    a general-purpose `eval`.
  - Calculate only when every operand is filled. Round to the field's `data-precision`, as the
    form's `NumericControl.input` does.
  - LNG Arrival `slip` has no `× 100` in the form; reproduce it as is.
  - The list of formulas per build is in `docs/fis-template/form-workflow/computed_fields.md`.
- **Hidden fields are not sent** (D33). Remove from the form object every field whose
  `visibility` rule is false for this report, as the form's `submitForm` does. When Location is
  At Sea, also remove `port` and `portetd`. Python sent them.

### 9.3 Fuel and event tables (README §5.3–5.4)

- `mainEngineConsumption` = Propulsion + Manoeuvring.
- `auxEngineConsumption` = the sum of the other "used for" columns.
- `consumption` = main + aux.
- `adjustment` is left unset.
- Each event row adds a row to `atsea…`/`inport…eventrobdetails`, with its own nested fuel table.
- **In-port reports (Noon In Port, Departure):** the report-level `inportbunkerrobdetails` is
  **rolled up from the in-port events**, as the form does. Per fuel:
  - `robstart` = the first event's start;
  - `remaining` = the last event's end;
  - every "used for" column, the consumptions and `adjustment` = the sum over the events.

  The main row's fuel groups are not used for these reports (R25). Python built this table from
  the main row.
- LNG: `lcv` from `LNG LCV` goes on the LNG fuel row only (`fuel_row_scalars`).

### 9.4 Code (`geoforms/codegen.py`)

`base64( AES-128-CBC( PKCS7( UTF-8( json ) ) ) )`, with key = IV = UTF-8 bytes of
`secret9320052021` and no "Salted__" header. The JSON must be byte-identical to Python's
`json.dumps(obj, separators=(",", ":"), ensure_ascii=False)`:

- no whitespace;
- insertion key order (use an ordered map);
- non-ASCII characters such as `°` written raw;
- only `"`, `\` and control characters escaped.

`System.Text.Json`'s defaults escape non-ASCII and HTML characters, so use a custom writer or
encoder. Known-answer test: `tests/test_codegen.py:8–26` (`REF_OBJECT` → `REF_CODE`, captured from
the form's own CryptoJS). Port it as the first unit test.

### 9.5 Email (`geoforms/emailbody.py`)

- **Subject**: `"{prefix}: {vesselName} - {reportName} - {dd-mm-yyyy of reporttime}"`, with
  missing parts left out. Example: `Geoserve Forms: BOYNE - Noon Report - 31-07-2026`.
- **Body**: `readable_body` (:56), then a blank line, `BEGIN_MARKER`, the code, and
  `END_MARKER`, sent as HTML via `content_to_html` (:106).
  - `readable_body` starts with `Report:`, `Vessel Name:`, `IMO Number:`, `Vessel Code:` and
    `Principal ID:`.
  - Every field follows in form order under its section; the Vessel and Instructions sections
    are skipped.
  - HTML conversion: html-escape, `<br>` line breaks, and the code block in `<pre>`.
- No attachments and no CC. Save to Sent Items.
- The receiving mailbox reads the code between the markers, so **the markers and the code block
  must match exactly**.

## 10. Sending

### 10.1 Job

**Send** creates a job (status `QUEUED`). Its items are the selected forms, already built, with
their subject, HTML body, code and form hash stored in the item. The job therefore does not depend
on the browser or on any upload kept in memory.

**Who runs the jobs.** gp-internal does not allow a module to register a background service, and
it does not allow writes after the request that started them has ended (3.3). The send worker is
therefore a scheduled job:

- `[ScheduledJob("forms-ingestion-simulator", "send-queue")] class SendQueueJob : IScheduledJob`.
  It is found automatically and runs inside `ModuleExecutionScope`, so its MariaDB writes are
  allowed.
- The platform's outside scheduler calls `POST /api/jobs/forms-ingestion-simulator/send-queue`
  (header `X-Scheduled-Job-Key`) **every minute**. The runner returns 409 if a run is already
  going in the process.
- Each run takes the oldest `QUEUED` or `RUNNING` job, claiming it with a claim row or an
  `UPDATE … WHERE` on its status. It sends items until about one minute before
  `ScheduledJobs:TimeoutMinutes` (default 10) and then stops cleanly. The next run continues the
  job. Pause and cancel requests are checked between items.
- The job ID is returned at once, and the UI shows "Queued, starting within a minute" until the
  first item is sent.
- Starting a job immediately (a Core trigger the platform owner may add later) is deferred (D29).
  Keep the job's claim logic independent of how the run was triggered, so adding the trigger
  later needs no change in the module.

The alternative used by data-iq's refresh, where the browser drives one request per item, was
rejected: it stops when the browser is closed (D17).

### 10.2 Per item

1. Reserve the duplicate key: insert a `sent_form` row with status `SENDING`. A unique-key clash
   means the form was already sent or is being sent, so mark the item `SKIPPED`.
2. Send through the Optimisation mailbox. Record a `send_attempt` row for every Graph call.
3. On success, set `sent_form` to `SENT` and the item to `SENT`.
4. On a final failure (retries exhausted, or a non-retryable 4xx), release the key by setting the
   reservation's status to `FAILED`, which takes it out of the unique key, and mark the item
   `FAILED`.
5. Wait for the pacing interval before the next item.

### 10.3 Retries and limits

- Retry 429 and 5xx with exponential backoff, honouring `Retry-After`. The maximum number of
  retries is a setting. This is the lesson from `geoforms/graph_mailer.py`.
- When the consecutive-failure limit is reached, the job pauses itself (`PAUSED_ON_ERRORS`).

### 10.4 Unknown outcome

A 503 can still deliver the email. If a run ends abnormally while an item is `SENDING` (an app
restart or a killed run), the next run finds it still `SENDING` and older than 2 minutes. That
item becomes `UNKNOWN`, its `sent_form` row stays `UNKNOWN` (still holding the key), and the job
becomes `PAUSED`. The user checks the recipient mailbox. If the form did not arrive, a Full user deletes
the record and the form can be re-sent.

### 10.5 One job at a time and job control

- Only one active job (`QUEUED`, `RUNNING` or `PAUSED*`) is allowed per environment and vessel,
  enforced by a unique key.
- Pause, Resume, Cancel and "Retry failed" (a new job containing the failed items) are Write
  actions.
- Override-recipient jobs follow the same rules but write no `sent_form` rows.

### 10.6 Summary email

When the job ends, email the user who started it: vessel, environment, recipient, counts (sent,
failed, skipped, unknown), duration, and a list of the failed forms.

- Send it from the Optimisation mailbox.
- Look up the address **when Send is clicked**, with `IModuleAccessResolver.ResolveAsync(userId)` →
  `User.Email`, and store it on the job. The scheduled job has no user request to look it up from.

## 11. Data model (MariaDB)

All tables are named `forms_ingestion_simulator__<name>` (3.3); the short names below omit the
prefix. The DDL lives in `Database/FormsIngestionSimulator.sql` (embedded, idempotent) and is
applied from the Settings page's "Create missing tables" button.

**Audit columns on every table (D21).** These follow eov-tracker's style, because gp-internal has
no single standard:

| Column | Type | Notes |
|---|---|---|
| `created_at_utc` | `DATETIME(3) NOT NULL DEFAULT UTC_TIMESTAMP(3)` | |
| `created_by_user_id` | `BIGINT NULL` | `NULL` when the scheduled job writes |
| `created_by` | `VARCHAR(256) NULL` | The username, or `job:send-queue` |
| `modified_at_utc` | `DATETIME(3) NULL` | |
| `modified_by_user_id` | `BIGINT NULL` | |
| `modified_by` | `VARCHAR(256) NULL` | |
| `is_deleted` | `TINYINT(1) NOT NULL DEFAULT 0` | |

Writes made by the job on a user's behalf (`send_job_item`, `sent_form`) copy the job's requester
into `created_by_user_id` / `created_by`.

| Table | Purpose | Key columns |
|---|---|---|
| `vessel_config` | One per environment + vessel | `environment` (`UAT`/`PROD`), `vessel_db_id`, `imo`, `vessel_name`, `vessel_code`, `current_form_html_id`, `derived_json` (6.1), `config_json` (6.2), `status` (`READY`/`INCOMPLETE`), `missing_items_json`. Unique: active (`environment`, `imo`). |
| `vessel_form_html` | Form HTML versions | `vessel_config_id`, `html_gz` (LONGBLOB), `sha256`, `file_name`, `size_bytes`, `html_imo`, `html_vessel_name`, `html_email_id`, `is_current` |
| `sent_form` | Replaces the state files (UAT/PROD only) | `environment`, `imo`, `vessel_config_id`, `form_kind` (`NOON`/`ARRIVAL`/`DEPARTURE`/`BUNKER`), `form_identifier`, `report_time` (`YYYY-MM-DDTHH:MM:SS±HH:MM`), `report_time_utc` (DATETIME), `fuel_grade` (`''` for reports), `natural_key`, `form_hash`, `status` (`SENDING`/`SENT`/`UNKNOWN`/`FAILED`), `sent_at`, `send_job_item_id`, `recipient`, `delete_confirmed_rejected` (bool, set on delete), `source` (`MODULE`/`IMPORTED`), and for imported rows `legacy_sent_id`, `sent_fuel_grade` and `import_match` (14.4) |
| `send_job` | One per Send | `environment`, `recipient`, `is_override`, `vessel_config_id`, `requester_email` (for the summary), `status`, the counters, `claimed_at_utc`, `started_at_utc`, `finished_at_utc`, `requested_action` (`PAUSE`/`CANCEL`) |
| `send_job_item` | One per form in a job | `send_job_id`, `seq`, `natural_key`, `form_kind`, `report_time`, `fuel_grade`, `subject`, `body_html`, `code`, `form_hash`, `status`, `last_error` |
| `send_attempt` | Every Graph call (D21) | `send_job_item_id`, `attempt_no`, `recipient`, `started_at`, `finished_at`, `http_status`, `graph_request_id`, `outcome`, `error` |
| `module_setting` | Settings (5.6) | `setting_key` (unique), `value_json` |

### 11.1 Duplicate key

`natural_key = environment | imo | form_kind | report_time | fuel_grade`.

- Noon at sea and Noon in port are both `NOON`.
- `report_time` is the normalised form value from 7.1, not the raw cell.
- Enforce the key with a generated column: `active_key = IF(is_deleted = 0 AND status IN
  ('SENDING','SENT','UNKNOWN'), natural_key, NULL)`, with a **UNIQUE** index on it (MariaDB allows
  many NULLs).
- Use the same pattern for "one active job per environment + vessel" on `send_job`.

### 11.2 Changed since sent

`form_hash` is the SHA-256 of the form object's JSON (9.4 serialisation) **without** the HTML
metadata keys, so replacing a vessel's form HTML does not mark everything as changed. A form is
**Changed since sent** when an active `sent_form` row exists for its key with a different hash.
Imported rows (section 14) have no hash, so they show as Already sent only.

Check that `MariaDbStatementGuard` accepts the generated-column syntax in `CREATE TABLE`. If it
does not, keep `active_key` as an ordinary column that the repository sets in the same statement
as `status` and `is_deleted`.

## 12. API (backend)

All routes are under `api/modules/forms-ingestion-simulator`. The level is the minimum required.

| Method and route | Level | Purpose |
|---|---|---|
| `GET vessels?env=` | Write | Vessel dropdown from the environment's database |
| `GET vessel-configs?env=` / `GET vessel-configs/{id}` | Write | List and detail |
| `PUT vessel-configs/{id}` | Write | Save the editable fields (6.2) and recompute the status |
| `POST vessel-configs/form-html` (multipart: `env`, `vesselDbId`, file) | Write | Upload a form, run V01–V05, create or update the config |
| `POST ingest/validate` (multipart: `env`, `vesselConfigId`, file) | Write | Returns `uploadId`, summary, issues, fix proposals, and the forms table rows, each with its validation and send status. The rows are omitted only on a file-level error (7.0). |
| `GET ingest/{uploadId}/highlighted.xlsx` | Write | Highlighted workbook (D14) |
| `POST ingest/{uploadId}/fixes` (accepted proposal ids) | Write | Returns a download id for the partly fixed workbook |
| `GET ingest/{uploadId}/forms/{formKey}/filled-form.html` | Write | Download the filled form (13.3). Allowed for any form that could be built, including failed ones, so a user can see what is wrong. |
| `POST send-jobs` (`uploadId`, `formKeys[]`, `recipientChoice`, `warningsAcknowledged`) | Write | Creates a job and returns `jobId`. Rejects Failed forms, rejects already-sent forms unless the recipient is an override, and rejects selected forms with warnings unless `warningsAcknowledged` is true. |
| `GET send-jobs/active` / `GET send-jobs/{id}` | Write | Progress (poll every 2 s) |
| `POST send-jobs/{id}/pause`, `/resume`, `/cancel`, `/retry-failed` | Write | Job control |
| `GET sent-forms?env=&vesselConfigId=` | Read | Sent Forms page |
| `POST sent-forms/delete` (`ids[]`, `confirmedRejected: true`) | Full | Soft delete |
| `GET mapping?env=&vesselConfigId=` | Read | Mapping page |
| `GET admin/settings` / `PUT admin/settings` | Full | Module settings (`AdminController`, class-level `ModulePolicy.Full`) |
| `GET admin/schema` / `POST admin/install-tables` | Full | Missing-table status, and applying the embedded DDL (3.3) |
| `POST admin/import-sent-history` (JSON seed file, 14.4) | Full | One-off import of the Python send history into `sent_form`. It is idempotent: a row whose active key already exists is skipped. It returns the counts of rows inserted, skipped and rejected, in one transaction with multi-row `INSERT`s. |
| `POST /api/jobs/forms-ingestion-simulator/send-queue` | Scheduler key | The platform's job endpoint (10.1). It is not a module controller. |

**Uploads in memory.** An upload's parsed workbook and built forms are held server-side under
`uploadId`, expiring after about 4 hours. Use a module-owned singleton store (for example a
`ConcurrentDictionary` with expiry checked on access), not a timer or hosted service, and only
for the uploading user. Sessions are not saved (section 1). A Send copies everything it needs into
`send_job_item`, so a restart only loses previews that were never sent.

**Upload size limits.** Form HTML is 4–11 MB today: put `[RequestSizeLimit(20 * 1024 * 1024)]` on
the form-HTML upload and 10 MB on workbook uploads (3.3).

## 13. Frontend

### 13.1 Structure

A lazy-loaded NgModule with child routes for the five pages (5.1):

- An in-module tab bar, following data-iq's `dq-header`, with the Ingest and Vessel Configs tabs
  shown at Write and Settings at Full.
- The standard folder layout: `models/`, `services/forms-ingestion-simulator.service.ts` (with
  `basePath`), `components/`, `pages/<name>/`.
- PrimeNG as in eov-tracker: `TableModule` (filters, selection), `DialogModule`,
  `ConfirmDialogModule`, `DropdownModule`, `MultiSelectModule`, `ToastModule`, `TooltipModule`
  and `TagModule`.
- `FileUploadModule` or a plain `<input type="file">` for uploads.
- No new npm packages (3.3).

### 13.2 Required behaviour

- The environment banner on every page (D19).
- Disabled checkboxes for already-sent rows.
- The fixes popup works one item at a time with Accept and Reject (D15).
- The send confirmation follows 5.2 step 10.
- The progress view follows 5.2 step 11 and finds the active job again when the page reloads.

### 13.3 Download filled form (requirement 8, D25)

The vessel forms have **no "load a code" function** (only `AES.encrypt`), so the module produces a
downloadable copy of the vessel's own form HTML that **fills itself when opened** in a browser:

- **The file** is the current form HTML for the environment and vessel, plus one appended
  `<script>` holding the form object (JSON) and a filler. It is named
  `<vessel>_<kind>_<yyyy-mm-dd_HHmm>_filled.html`, is about 4–11 MB, and is built on demand,
  never stored.
- **The filler** is a static JavaScript file kept in the module as an embedded resource. It:
  1. selects the form (`formIdentifier`) the way the form's own navigation does;
  2. sets simple fields by `name` within that form and fires `input`, `change` and `blur` so the
     form's own calculations and validations run;
  3. splits each datetime into the date input (`dd-mm-yyyy`), the `…TIME` input (`HH:mm`) and the
     timezone select;
  4. fills **tables with the form's own add-row functions**. Every form build has a global
     `addT_<r>_<s>_<i>_<table>_Row(el, rowData, rowAdd, formRef)` that calls
     `TableControl.addRow(formObj, el, rowData, …)`, with the matching `onRowAdd_<table>_…` named
     in the form's `rowAddFuncName` metadata. This holds for all four builds in use today
     (standard, LNG, Caravos/Lila, Besiktas GH);
  5. finally shows a small banner: "Filled by forms-ingestion-simulator from <workbook>, rows
     <n…m>", plus any field it could not fill.
- **Spike first.** Before building the rest of the UI, prove the filler on one vessel of each
  build. Acceptance: after filling, the form's **own** code generation (its `AES.encrypt` step)
  produces a code that decrypts to the same JSON the module would send, ignoring key order and
  fields the form computes itself. That round trip also checks the form-object builder
  independently.
- If a build cannot be filled reliably, fall back for that build to a module-generated read-only
  HTML file in the form's section and label order (the email's readable body). The UI says which
  kind the user got.

## 14. Go-live prerequisites

1. **UAT GeoPerform connector** in gp-internal Core (D6), by the platform owner. It should mirror
   `ISqlServerConnectionFactory`:

   ```cs
   bool IsConfigured { get; }
   Task<DbConnection> OpenConnectionAsync(CancellationToken ct = default)
   ```

   This module reads `dbo.Vessels` (`IMONumber`, `VesselName`, `Status`, `IsDeleted`) and
   `dbo.Ports` (`UNCode`, `Name`, `PortId`, `IsDeleted`) through it. Until the connector exists,
   UAT is shown as unavailable.
2. **Scheduler entry** for `POST /api/jobs/forms-ingestion-simulator/send-queue` every minute
   (10.1). Starting a job immediately is deferred (D29).
3. **Optimisation mailbox** configured in gp-internal, with the Graph `Mail.Send` permission and
   an Exchange application access policy that includes optimisation@geoserves.com.
4. **Import the existing Prod send history.** The Python Excel path has already sent **12,496
   forms** (44 vessels; per-vessel counts are in `state/*.json`). Without importing them, every one
   of those forms could be sent again to Prod.
   - **Built on 2026-11-27.** `tools/fis_template/build_sent_seed.py` produced
     `output/fis_seed/sent_form_seed_PROD_2026-11-27.json` (plus a `.csv` copy for review). That
     file is gitignored because it holds vessel data; rerun the script for a fresh copy just before
     go-live.
   - **Contents:** 12,496 rows: 9,705 Noon, 1,239 Arrival, 1,240 Departure and 312 Bunker. All
     unique, none unresolved.
   - **How each row was recovered.** Every send's code artifact (`output/<vessel>/code/`) was
     decrypted to get the exact form object sent.
     - The form kind comes from the artifact name. The report time is the sent `reporttime`, which
       equals the state key parsed as Python parsed it.
     - 1 row (Amasya, Noon 19-04-2026) matched by local time only, because its artifact was later
       rewritten with another offset. It keeps the sent time from the state file and is marked
       `match = local-time`.
     - Bunker rows are keyed by **the bunker form's own fuel option**, as the module will send it
       (D35). 68 rows sent as `VLSFO (>20 CST)` / `VLSFO (<=20 CST)` are keyed `VLSFO` where that
       vessel's bunker form lists only `VLSFO`. The name actually sent is kept in
       `sent_fuel_grade`, and B06 warns on any near-duplicate.
   - **Row fields:** `environment`, `imo`, `vessel_name`, `form_kind`, `report_time`,
     `report_time_utc`, `fuel_grade`, `natural_key`, `status = SENT`, `source = IMPORTED`,
     `form_hash = null`, `legacy_sent_id`, `sent_fuel_grade`, `artifact`, `artifact_written_utc`,
     `match`.
   - **Loading:** load it once with `POST admin/import-sent-history` (Full) before the first Prod
     send from the module. Its audit `created_by` is `import:geoforms-automation`.
   - **Out of scope:** vessels on the automated Databricks/API path (the Eagle vessels) are not in
     the seed, and that path keeps sending outside the module. Do not ingest those vessels through
     the module, or add their history first.
5. ModuleAccess grants for the new key (managed separately by the platform owner).

## 15. Reference implementation map (Python)

| Concern | File (geoforms-automation) |
|---|---|
| Per-vessel config, defaults | `geoforms/excel/config.py` (`DEFAULT_FORM_TYPES` :26) |
| Workbook reading, layout, grouping, key-column issues | `geoforms/excel/reader.py` |
| Routing, datetimes, fuel, form-object builders, tiling | `geoforms/excel/mapping.py` |
| Orchestration and checks (form ids, constants, ports, holds) | `geoforms/excel/ingest.py` (`run_file` :230) |
| Form HTML parsing | `geoforms/formspec.py` (`parse_form` :143) |
| Code (AES + JSON) | `geoforms/codegen.py` (`js_json` :37) |
| Email subject and body | `geoforms/emailbody.py` |
| Graph send, retry, pacing | `geoforms/graph_mailer.py` |
| Ports master and matching | `geoforms/ports.py` (`refresh` :172, `match` :229) |
| Column map (becomes the module's embedded mapping definition) | `mappings/excel/columns.yaml` |
| Vessel configs, including LNG constants | `config/excel_vessels/*.yaml` |
| Tests | `tests/test_codegen.py`, `tests/test_excel_ingest.py`, `tests/test_ports_and_hours.py` |
| Ingestion tool checks | `ingestion-tool-v2_19 2 (1).html`, `runValidation` (lines 1021–1180) |
| **Column catalogue** (the module's mapping definition, D22) | `docs/fis-template/template-catalogue.yaml` |
| **Template generator** (prototype for the C# port) | `tools/fis_template/generate_template.py` |
| Prod sent-history seed builder (14.4) | `tools/fis_template/build_sent_seed.py` → `output/fis_seed/` |
| Parity fixture builder (17) | `tools/fis_template/make_fixtures.py` → `output/fis_fixtures/` |
| Sample generated templates | `docs/fis-template/samples/*.xlsx` |
| Base template the catalogue was built from | `docs/ExcelDataIngestion_Template_v3  updated nov 18 1.xlsx` (README sheet) |
| **Form workflow analysis** (show/hide rules, row rules, submit checks, calculated fields; 6 builds) | `docs/fis-template/form-workflow/conditional_required_rules.md`, `computed_fields.md` |

Port `columns.yaml` to an embedded JSON resource with the same structure (minus fuel aliases).
That resource is the single source for both form building and the Mapping page (D22).

## 16. Deliberate differences from the Python

1. There is no fuel alias table. Fuel names must be exact; biofuels use the prefix (W04).
2. Vessel config comes from MariaDB, per environment, derived from the uploaded form plus user
   fields. There are no YAML files.
3. The recipient is chosen by the user (D4). Python used the HTML's `EmailId` and `client_name`
   (the ABB route); no Excel vessel uses ABB.
4. The sender is optimisation@ (Python used `GRAPH_SENDER`).
5. State is in MariaDB, the key includes the form kind, and times are normalised.
6. A Report Date/Time that cannot be parsed is an Error. Python silently left `reporttime` out
   and still sent the form.
7. Naive datetimes are rejected. Python assumed `+00:00`.
8. Timezone offsets are checked against the form's list. The Python Excel path did not check
   them.
9. Event types and value-map results must be form options. Python only upper-cased event types
   and wrote `null` for a value-map miss.
10. Event rows are sorted by parsed time. Python sorted the raw cell text.
11. An Error fails only its own form (as Python's holds did), but the user sees every failed form
    in the table and chooses what to send. Python sent all unblocked records automatically.
    File-level errors (7.0) stop the whole file.
12. Every field the form marks required and shows must be filled (D28, D33). Python sent forms
    with required fields blank; Appendix A lists them.
13. Fields the form calculates are calculated by the module from the form's own formulas.
    Python copied workbook values such as Average KW, Obs Speed and Mean Draft.
14. Hidden fields are left out of the payload, as the form does at submit.
15. The in-port fuel table is rolled up from the events, as the form does.
16. The form's own submit checks (R21–R24) are enforced. Python enforced only event tiling.
17. Nothing writes `.eml` or `.code.txt` files and no files are moved. The email and code are
    kept in `send_job_item`.

## 17. Testing and acceptance

- **Known-answer test** for the code (9.4).
- **Parity fixtures.** `tools/fis_template/make_fixtures.py` writes them to
  `output/fis_fixtures/` (gitignored: they hold vessel data; read them via `--add-dir`).
  `index.json` lists every file.
  - **`codegen_email/` (29 files):** real forms the Python path sent: 10 Noon, 8 Arrival,
    7 Departure and 4 Bunker, across the standard, LNG, Caravos/Lila and BunkeringForm builds;
    23 contain non-ASCII such as `°`. Each holds `plaintext` (the exact JSON bytes), `code`,
    `subject`, `body_text` and `body_html`. Given the decoded form object and the vessel's form, the
    C# serializer (9.4), AES and email builder (9.5) must reproduce **all of them byte for byte**.
    The script verified the Python round trip for each.
  - **`form_model/` (6 files):** the parsed form model (6.1) of Boyne, Adam LNG, Caravos Triumph,
    Besiktas GH, Lila Norfolk and Eagle Passos (UAT). It covers form ids, metadata, per-kind fields
    with their `fieldMaster` rules, tables, fuel types and time zones. The C# parser must match it.
  - **`template_plan/` (6 files):** the column plan (19.2) for the same forms with default
    options. It gives sheet, column, header, binding, type, mandatory rule, limits and dropdown
    values (long lists as count + SHA-256). The C# generator must match it.
  - **No Python reference** exists for form-object **building** under the new rules (calculated
    fields, hidden-field removal, in-port roll-up, exact fuel names). It is accepted by the per-rule
    unit tests below and the filled-form round trip.
- A unit test for every check in section 7, with a fixture row that triggers it and one that
  does not.
- Duplicate-key tests: a concurrent reservation of the same key, a soft delete freeing the key,
  and an `UNKNOWN` status keeping it.
- **Filled-form round trip** (13.3) on one vessel per form build.
- Selection rules: a Failed form is rejected by `POST send-jobs`; an already-sent form is accepted
  only with an override recipient; a form with warnings needs `warningsAcknowledged`.
- gp-internal's RBAC tests still pass. Add tests for the access levels in 3.2.
- Manual end-to-end in UAT: send one form of each kind to `forms.gpuat@geoserves.com` and confirm
  GeoServe UAT accepts it.

## 18. Open items

OPEN-1 to OPEN-6 and OPEN-8 were resolved on 2026-11-27 (D23–D29).

| # | Question |
|---|---|
OPEN-7, OPEN-9 and OPEN-10 were resolved on 2026-11-27 (D30, D32, D33).

| # | Question |
|---|---|
| — | None open. R21–R25, the date format and Location N/S were confirmed (D36); the seed and fixtures are built (14.4, 17). |


## 19. Template generation (Vessel Configs → Download template)

A vessel's template is generated from **its own form HTML** (on file for the environment) and the
**column catalogue**. The template then fits that form exactly: every fillable field has a column,
every dropdown lists the form's own options, and the fuel groups are the form's fuel types.

Port the prototype `tools/fis_template/generate_template.py` (Python, openpyxl) to C# with
ClosedXML. The samples in `docs/fis-template/samples/` show its output for each form build.

### 19.1 Inputs

- **The form model.** Parsed once at form upload and stored in `derived_json` (6.1):
  - per form kind (Noon, Arrival, Departure, Bunker): the fields, each with name, label, type,
    precision (`data-precision`), select options, section (`<legend>`), required flag, and
    read-only flag;
  - the `fieldMaster` rules for each field: `isRequired`, `visibility`, `formula` and default
    (6.1);
  - the `masterData` tables;
  - the report and bunker fuel types;
  - the `TimeZoneList` offsets;
  - the metadata (IMO, name, code) and the form's SHA-256.
- **The catalogue** (`template-catalogue.yaml`, embedded in the module). It holds the key
  columns, base-template headers, formats and ranges, option groups, exclusions, and conditional
  rules.
- **The options from the dialog** (5.5): the fuel types, the number of biofuel groups, the groups
  left out, and whether to include optional fields.

### 19.2 Column plan

1. **Report sheet**:
   - the key columns (catalogue `report.keys`);
   - then every field of the vessel's Noon, Arrival and Departure forms, in the **form's order**
     (Noon first, then fields only the other forms have), so the coloured bands follow the form's
     sections. A field listed in the catalogue keeps its base-template header; any other field is
     headed with its form label;
   - then the event columns, the upcoming-port columns, and one fuel group per chosen fuel type
     (only the sub-columns the vessel's fuel table has).
2. **Bunker sheet**: the key columns, then the catalogue bunker columns, then every other field of
   the bunker form.
3. **Table sheets**: Fuel Changeover and Berthing Details, when the form has the table and the
   group is on. Each has link columns (Report Date/Time and Form Identifier) and then the table's
   editable columns.
4. **Never a column**:
   - metadata;
   - fields that are read-only in the form, or listed in `exclude.computed_by_form`;
   - fields with a `fieldMaster.formula` in every form that has them. These are listed in the
     README as "Calculated by the form". A field calculated on only some forms keeps its column,
     with a note saying where it is entered. For example, on some builds Average RPM is calculated
     on Noon and Arrival but entered on Departure;
   - config constants;
   - fields the module derives (fuel Main, Aux and Total; Type of Boil Off comes from its source
     column).
5. **Groups.** A field belongs to a group by name pattern or section (catalogue `groups`). A group
   is offered only if the form has its fields.
   - A group the user turns off drops its columns, with two exceptions. A non-trigger field the
     form requires with no visibility rule is kept, and that group is shown **locked**. A trigger
     field (named by some field's `visibility`) is kept, so the "in use" column stays and the
     unit's other columns go.
   - `twin_me` off drops only the ME2 columns.
6. **Mandatory marker** (row-3 underline and README), from `fieldMaster`:
   - `YES` = `isRequired` with no visibility rule on every form that has the field;
   - `YES on Departure` = required on only some forms;
   - `Conditional: when <trigger label> = <value>` = `isRequired` with a visibility rule. The
     catalogue's row rules (events, upcoming ports, fuel pairs, table sheets) are also shown this
     way;
   - `No` = optional.
7. **Header uniqueness.** If two columns would have the same header (ignoring case and
   punctuation), add the section, then the field name.

### 19.3 Workbook content

| Sheet | Content |
|---|---|
| README (first) | Vessel, IMO, environment, the form's SHA-256 and the generation time. Then how to fill, the conventions (datetime format with the form's offset list, latitude and longitude, fuel types and biofuel naming, decimals), the legend, and the options used. Then a **column reference** table: sheet, column, header, form field, form label, section, type, mandatory, format / allowed values, forms it is used on, notes. |
| Vessel Report Template | Row 1 title. Row 2 bands: section names, and each fuel group's exact fuel type. Row 3 headers, coloured by band and underlined (thick orange = required, dashed orange = conditional), each with a comment giving the mandatory rule and format. Data from row 4. Panes frozen after IMO, Voyage No and Report Date/Time. |
| Bunker reports | The same layout. One row per fuel grade per delivery. |
| Fuel Changeover, Berthing Details | The same layout, linked to their report. |
| Fuel Types | The report fuel types and the bunker fuel types. |
| `_lists` (hidden) | Sources for dropdowns longer than Excel's 255-character inline limit, such as ports and event types. |
| `_meta` (hidden) | Template version, generation time, environment, IMO, vessel name and code, form SHA-256, form ids, fuel types and options. Then one row per column: sheet, column letter, header, binding, type and mandatory rule. The reader (9.1) and check T09 use it. |

### 19.4 Excel data validation (in the template)

Excel's data validation makes typing errors visible early. The module's checks (section 7) remain
the authority.

- **Select columns**: a dropdown of the form's options. It is strict, except for Fuel Grade and
  Upcoming Port, which allow other text with a warning (biofuels; ports from the master list).
- **Integer and decimal columns**: Excel "whole number" or "decimal", with the hard limits only.
- **Text with `max_length`**: Excel text length.
- **Every column** has an input message with its format and mandatory rule.

### 19.5 Sizes seen in the samples (2026-11-27)

| Sample (build) | Report columns (YES / Conditional) | Bunker | Table sheets | Locked groups |
|---|---|---|---|---|
| Boyne (standard) | 162 (64 / 22) | 21 | Fuel Changeover, Berthing Details | generators, shaft generator, CPP, scrubber |
| Boyne, required fields only | 129 (64 / 22) | 20 | Fuel Changeover, Berthing Details | as above |
| Adam LNG (LNG, twin ME) | 218 (72 / 54) | 18 | — | charterers' orders, LNG cargo, twin ME, generators, aux boilers, LNG units |
| Caravos Triumph | 113 (24 / 19) | 16 | — | — |
| Besiktas GH | 163 (53 / 22) | 22 | Fuel Changeover, Berthing Details | CPP, shaft generator, scrubber |
| Eagle Passos (UAT form) | 152 (49 / 19) | 21 | Fuel Changeover, Berthing Details | scrubber |

Notes on the samples:
- On LNG forms the FVU, GCU, sub-cooler, spray-cooling and reliquification fields are Conditional
  on their "in use" field.
- The LNG units group stays locked only because the LNG Departure form requires Sub-Cooler Running
  Hours unconditionally.
- The UAT Passos form names one fuel "VLSF". The template reproduces the form exactly.

## Appendix A — Required form fields with no workbook source today

Generated on 2026-11-27 from the **Prod** forms of all 44 Excel-path vessels. It uses
`geoforms/formspec.py`'s required-field detection (`required` attribute or `mandatory` class)
against `mappings/excel/columns.yaml` plus each vessel's `constants`.

Limits of this list:
- It covers top-level fields only. Required columns inside tables (fuel, events, upcoming ports)
  are not listed.
- It does not resolve fields that are only conditionally required (OPEN-10).
- UAT forms mark more fields required. Eagle Passos UAT adds lube-oil ROB, stern-tube and weather
  fields, among others, so expect a longer list per vessel in UAT.

The Python pipeline sent forms with all of these fields blank. Under D28 (R19, V06) each one needs
a source: a template column, a config constant, or a derivation. "LNG only" means only the 9 LNG
vessels have the field.

| Form field | Label | Type | Form section | Required on | Vessels (of 44) | LNG only |
|---|---|---|---|---|---|---|
| `voyagenumber` | Voyage Number | integer | VOYAGE | Bunker | 44 |  |
| `firstname` | First | text | MASTER'S NAME | Bunker | 42 |  |
| `lastname` | Last | text | MASTER'S NAME | Bunker | 42 |  |
| `ecaregion` | ECA Region | select | VOYAGE | Noon, Arrival, Departure | 40 |  |
| `mainenginekwhrs` | Main Engine KWhrs | decimal | DISTANCE AND VESSEL | Noon, Arrival, Departure | 35 |  |
| `mainenginerevs` | Main Engine Revs | integer | DISTANCE AND VESSEL | Noon, Arrival, Departure | 35 |  |
| `bargealongside` | Barge Alongside | datetime | VOYAGE | Bunker | 33 |  |
| `bargecasteoff` | Barge Cast Off | datetime | VOYAGE | Bunker | 33 |  |
| `bunkerhoseconnected` | Bunker Hose Connected | datetime | VOYAGE | Bunker | 33 |  |
| `bunkerhosedisconnected` | Bunker Hose disconnected | datetime | VOYAGE | Bunker | 33 |  |
| `commencedbunkering` | Commenced Bunkering | datetime | VOYAGE | Bunker | 33 |  |
| `stsoperation` | STS Operation | select | VOYAGE | Noon, Arrival, Departure | 33 |  |
| `currentmodeofscrubber` | Current Mode of Scrubber | select | SCRUBBER | Noon, Arrival, Departure | 27 |  |
| `propellerpitch` | Propeller Pitch | decimal | DISTANCE AND VESSEL | Noon, Arrival, Departure | 14 |  |
| `shaftgenhrs` | Shaft Generator Hrs | decimal | DISTANCE AND VESSEL | Noon, Arrival, Departure | 14 |  |
| `shaftgenkwhrs` | Shaft Generator kWhrs | integer | DISTANCE AND VESSEL | Noon, Arrival, Departure | 14 |  |
| `distancetocover` | Distance To Cover (nm) | decimal | CHARTERERS VOYAGE ORDERS | Departure | 7 | yes |
| `orderedstarttimevoyage` | Ordered Start Time | datetime | CHARTERERS VOYAGE ORDERS | Departure | 7 | yes |
| `revisioninvoyageorders` | Revision In Voyage Orders | select | CHARTERERS VOYAGE ORDERS | Noon, Arrival | 7 | yes |
| `auxboileronehours` | Aux Boiler 1 Hours | decimal | DISTANCE AND VESSEL | Noon, Arrival | 7 | yes |
| `auxboilertwohours` | Aux Boiler 2 Hours | decimal | DISTANCE AND VESSEL | Noon, Arrival | 7 | yes |
| `currentaftdraft` | Current Aft Draft | decimal | DISTANCE AND VESSEL | Departure | 7 | yes |
| `currentfwddraft` | Current Fwd Draft | decimal | DISTANCE AND VESSEL | Departure | 7 | yes |
| `mainengineonekwhrs` | Main Engine 1 KWhrs | decimal | DISTANCE AND VESSEL | Noon, Arrival | 7 | yes |
| `mainengineonerevs` | Main Engine 1 Revs | decimal | DISTANCE AND VESSEL | Noon, Arrival | 7 | yes |
| `mainenginetwokwhrs` | Main Engine 2 KWhrs | decimal | DISTANCE AND VESSEL | Noon, Arrival | 7 | yes |
| `mainenginetworevs` | Main Engine 2 Revs | decimal | DISTANCE AND VESSEL | Noon, Arrival | 7 | yes |
| `totalcargo` | Total Cargo Volume (M3) | decimal | ESTIMATED LNG ONBOARD | Departure | 7 | yes |
| `fbogorderedendtime` | End of FVU / FBOG | datetime | FORCED VAPORISATION UNIT (FVU) | Noon, Arrival, Departure | 7 | yes |
| `fbogorderedstarttime` | Start of FVU / FBOG | datetime | FORCED VAPORISATION UNIT (FVU) | Noon, Arrival, Departure | 7 | yes |
| `forcedvaporizationunitinuse` | Forced Vaporization Unit in Use | select | FORCED VAPORISATION UNIT (FVU) | Noon, Arrival, Departure | 7 | yes |
| `fvuflowmeterreading` | FVU Flowmeter Reading | decimal | FORCED VAPORISATION UNIT (FVU) | Noon, Arrival, Departure | 7 | yes |
| `fvulnginlettemperature` | FVU LNG Inlet Temperature (deg. C) | decimal | FORCED VAPORISATION UNIT (FVU) | Noon, Arrival, Departure | 7 | yes |
| `fvulngoutlettemperature` | FVU LNG Outlet Temperature (deg .C) | decimal | FORCED VAPORISATION UNIT (FVU) | Noon, Arrival, Departure | 7 | yes |
| `fvurunninghrs` | FVU Running Hours (hrs) | decimal | FORCED VAPORISATION UNIT (FVU) | Noon, Arrival, Departure | 7 | yes |
| `quantityoflngutilizedforfbog` | Quantity of LNG Utilized For FBOG (m3) | decimal | FORCED VAPORISATION UNIT (FVU) | Noon, Arrival, Departure | 7 | yes |
| `gassenttogcu` | Gas Sent to GCU (m3) | decimal | GAS COMBUSTION UNIT (GCU) | Noon, Arrival, Departure | 7 | yes |
| `gcuendtime` | GCU End Time | datetime | GAS COMBUSTION UNIT (GCU) | Noon, Arrival, Departure | 7 | yes |
| `gcuflowmeterreading` | GCU Flowmeter Reading | decimal | GAS COMBUSTION UNIT (GCU) | Noon, Arrival, Departure | 7 | yes |
| `gcuinuse` | GCU in Use | select | GAS COMBUSTION UNIT (GCU) | Noon, Arrival, Departure | 7 | yes |
| `gcurunninghrs` | GCU Running Hrs | decimal | GAS COMBUSTION UNIT (GCU) | Noon, Arrival, Departure | 7 | yes |
| `gcustarttime` | GCU Start Time | datetime | GAS COMBUSTION UNIT (GCU) | Noon, Arrival, Departure | 7 | yes |
| `gcuutilizingreason` | GCU Utilizing Reason | text | GAS COMBUSTION UNIT (GCU) | Noon, Arrival, Departure | 7 | yes |
| `reasonsforutilizinggcu` | Reasons For Utilizing GCU | select | GAS COMBUSTION UNIT (GCU) | Noon, Arrival, Departure | 7 | yes |
| `lngreliquifiedviaprs` | LNG Reliquified via Reliquification Plant (m3) | decimal | RELIQUIFICATION PLANT | Noon, Arrival, Departure | 7 | yes |
| `prsendtime` | Reliquification Plant End Time | datetime | RELIQUIFICATION PLANT | Noon, Arrival, Departure | 7 | yes |
| `prsflowmeterreading` | Reliquification Plant Flowmeter Reading | decimal | RELIQUIFICATION PLANT | Noon, Arrival, Departure | 7 | yes |
| `prsinuse` | Full/Partial Reliquification Plant in Use | select | RELIQUIFICATION PLANT | Noon, Arrival, Departure | 7 | yes |
| `prslnginlettemperature` | Reliquification LNG Inlet Temperature (deg. C) | decimal | RELIQUIFICATION PLANT | Noon, Arrival, Departure | 7 | yes |
| `prslngoutlettemperature` | Reliquification LNG Outlet Temperature (deg. C) | decimal | RELIQUIFICATION PLANT | Noon, Arrival, Departure | 7 | yes |
| `prsrunningefficiency` | Reliquification Running Efficiency (%) | decimal | RELIQUIFICATION PLANT | Noon, Arrival, Departure | 7 | yes |
| `prsstarttime` | Reliquification Plant Start Time | datetime | RELIQUIFICATION PLANT | Noon, Arrival, Departure | 7 | yes |
| `prsrunninghours` | Reliquification Plant Running Hours (hrs) | decimal | RELIQUIFICATION UNIT | Arrival, Departure | 7 | yes |
| `endofspraycooling` | End of Spray Cooling | datetime | SPRAY COOLING UNIT | Noon, Arrival, Departure | 7 | yes |
| `lngquantityutilizedforspraycooling` | LNG Quantity Utilized for Spray Cooling | decimal | SPRAY COOLING UNIT | Noon, Arrival, Departure | 7 | yes |
| `spraycooling` | Spray Cooling | select | SPRAY COOLING UNIT | Noon, Arrival, Departure | 7 | yes |
| `spraycoolingrunninghours` | Spray Cooling Running Hours (hrs) | decimal | SPRAY COOLING UNIT | Noon, Arrival, Departure | 7 | yes |
| `startofspraycooling` | Start of Spray Cooling | datetime | SPRAY COOLING UNIT | Noon, Arrival, Departure | 7 | yes |
| `lngrecirculatedviasubcooler` | LNG Recirculated via Sub-Cooler (m3) | decimal | SUBCOOLER UNIT | Noon, Arrival, Departure | 7 | yes |
| `subcoolerefficiency` | Sub-Cooler Efficiency (%) | decimal | SUBCOOLER UNIT | Noon, Arrival, Departure | 7 | yes |
| `subcoolerendtime` | Sub-Cooler End Time | datetime | SUBCOOLER UNIT | Noon, Arrival, Departure | 7 | yes |
| `subcoolerflowmeterreading` | Sub-Cooler Flowmeter Reading | decimal | SUBCOOLER UNIT | Noon, Arrival, Departure | 7 | yes |
| `subcoolerinuse` | Sub-Cooler in Use | select | SUBCOOLER UNIT | Noon, Arrival, Departure | 7 | yes |
| `subcoolerlnginlettemperature` | Sub-Cooler LNG Inlet Temperature (deg. C) | decimal | SUBCOOLER UNIT | Noon, Arrival, Departure | 7 | yes |
| `subcoolerlngoutlettemperature` | Sub-Cooler LNG Outlet Temperature (deg. C) | decimal | SUBCOOLER UNIT | Noon, Arrival, Departure | 7 | yes |
| `subcoolerrunninghours` | Sub-Cooler Running Hours (hrs) | decimal | SUBCOOLER UNIT | Noon, Arrival, Departure | 7 | yes |
| `subcoolerstarttime` | Sub-Cooler Start Time | datetime | SUBCOOLER UNIT | Noon, Arrival, Departure | 7 | yes |
| `badweatherdistance` | Bad Weather Distance | decimal | WEATHER | Noon, Arrival, Departure | 7 | yes |
| `badweatherhours` | Bad Weather Hours | decimal | WEATHER | Noon, Arrival, Departure | 7 | yes |
| `middraft` | Mid Draft (m) | decimal | DISTANCE AND VESSEL | Departure | 6 |  |
| `gassenttoreliquificationplant` | Gas Sent to Reliquification Plant (m3) | decimal | CARGO HANDLING EQUIPMENT | Departure | 3 | yes |
| `reliquificationplanttype` | Reliquification Plant Type | select | CARGO HANDLING EQUIPMENT | Departure | 3 | yes |
| `portetd` | Port ETD | datetime | VOYAGE | Bunker | 2 |  |

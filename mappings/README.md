# Field mappings

This folder is the **customisable heart** of the pipeline. Each file binds the
GeoServe form fields to columns in the fetched CSVs. Editing a mapping needs no
Python — just YAML.

```
_common.yaml          shared bindings for Noon / Arrival / Departure
noon_report.yaml      -> NoonReportForm      (include: _common)
arrival_notice.yaml   -> ArrivalNoticeForm   (include: _common)
departure_notice.yaml -> DepartureNoticeForm (include: _common)
bunker_report.yaml    -> BunkerReportForm    (standalone)
```

## Where the data comes from

The mapping's `source` columns are read from the CSV named by `meta.source_table`
(default `logabstractentries`), or from another table via `table:` on an entry.

- **`logabstractentries`** — the flattened "log abstract": one tidy row per event,
  457 ready-to-use columns. **Primary source** for noon/arrival/departure.
- **`eventreports.EventReportData`** — the *raw* nested version of the same events
  (richer weather/engine detail; joins `Id == logabstractentries.EventId`). Read
  it with `table: eventdata` + a dotted path (e.g. `source: Weather.AirTemperature`).
  The weather block is already wired this way. See RUNBOOK Part D.
- **`fuels`** — BDN/bunkering records for the Bunker Report (was empty in the sample).

To read a value from a reference table instead of the primary one:

```yaml
someField: {source: Name, table: ships}
```

## Anatomy of a mapping file

```yaml
meta:
  report: noon                 # logical name (matches the CLI --report)
  form_id: NoonReportForm      # the <form id="..."> in the vessel HTML
  source_table: logabstractentries   # which fetched CSV the row comes from
  event_types: [NoonSea, NoonPort]   # rows that qualify (used by selection)

include: _common               # optional: pull shared field bindings first

fields:
  <formfield>: <binding>       # one line per form field

tables:
  <formtable>: {builder: ..., ...}   # nested array fields
```

## Binding forms

| You want…                              | Write                                                            |
|----------------------------------------|-----------------------------------------------------------------|
| a plain column, auto transform         | `steaminghours: SteamingTime`                                    |
| a column + transform + options         | `latitude: {source: Latitude, transform: decimal_deg_to_lat}`   |
| a fixed value                          | `refugeportcall: {const: "No"}`                                  |
| several columns into one transform     | `x: {source: [A, B], transform: sum}`                            |
| a value with a note / “check me” flag  | `slip: {source: ApparentSlip, transform: scale, factor: 100, verify: true, note: "..."}` |

Any key other than `source / const / transform / note / verify / default /
table` is passed straight to the transform (e.g. `precision`, `factor`, `by`,
`values`).

`table:` on an entry overrides which fetched CSV the `source` is read from
(default is `meta.source_table`), e.g. `table: ships`.

## Available transforms

Defined in [`geoforms/transforms.py`](../geoforms/transforms.py) — the source is
the reference. The common ones:

`identity`, `string`, `round`/`decimal` (`precision`), `integer`, `scale`
(`factor`), `divide` (`by`), `kg_to_mt`, `g_to_mt`, `meters_to_nm`,
`seconds_to_hours`, `minutes_to_hours`, `sum`, `subtract`,
`radians_to_degrees`, `decimal_deg_to_lat`, `decimal_deg_to_lon`,
`bool_to_yesno`, `bool_to_noyes`, `map_values` (`values`, `default`),
`extract_int`, `upper`, `title`, `first_token`, `iso_datetime`,
`iso_datetime_from_local_utc`.

Add your own: write a function in `transforms.py`, decorate `@register("name")`,
then use `transform: name` here.

## Select fields snap automatically

If a form field is a `<select>` (wind direction, wind force, vessel condition…),
the builder snaps your mapped value to the nearest allowed option:

- numeric leading options (e.g. `292.5 WNW …`, `09 STRONG GALE`) → nearest number;
- text options → case-insensitive / substring match.

So `winddirection` only needs degrees; `mainwindforce` only needs a Beaufort
number.

## Tables (nested arrays)

Configured under `tables:` and produced by a **builder**
([`geoforms/tablebuilders.py`](../geoforms/tablebuilders.py)):

```yaml
tables:
  atseabunkerrobdetails:
    builder: bunker_rob
    when: {column: SystemCondition, equals: Sea}   # optional gate
    rob_unit: kg
    fuels:
      - {fuelType: "VLSFO", rob: TotalHfoRob, me: MeVlsHfoConsumptionMass}
```

`builder: manual` emits nothing (placeholder for hand-entered / not-yet-mapped
tables).

## The `verify: true` flag

Best-guess bindings carry `verify: true`. The build prints a **VERIFY** summary
listing them. To confirm one:

1. Open the vessel HTML in a browser, fill the same report by hand, submit, and
   copy the generated code from the preview dialog.
2. `python tools/decode_code.py "<code>"` → prints the exact form-object JSON.
3. Compare against `output/<vessel>/<report>_<date>.json` (the build writes it).
4. Fix the binding, then delete the `verify` flag.

This is the ground-truth check that the generated code matches what the real
form produces.

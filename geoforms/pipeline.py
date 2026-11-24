"""End-to-end orchestration for one (vessel, report, date).

fetch (optional) -> select row -> build form object -> encrypt -> build email
-> dry-run (.eml + code + json to output/) OR send via Graph.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import codegen, emailbody
from .config import Settings, VesselConfig, env, env_bool, load_settings, load_vessel
from .datastore import Datastore
from .fetch import fetch_vessel_data
from .portcalls import CallPortCache, PortDecisions
from .formobject import build_form_object
from .formspec import load_formspec
from .mapping import load_mapping
from .selection import resolve_target_date, select_report_row

# report name -> mapping file (mappings/<file>.yaml)
REPORT_MAPPINGS = {
    "noon": "noon_report",
    "arrival": "arrival_notice",
    "departure": "departure_notice",
    "bunker": "bunker_report",
}


@dataclass
class RunResult:
    ok: bool
    vessel: str
    report: str
    target: str
    message: str
    sent: bool = False
    recipient: str = ""
    subject: str = ""
    code: str = ""
    artifacts: dict[str, str] = field(default_factory=dict)
    verify_notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    held: bool = False      # complete-or-hold: waiting for late data (not an error)
    stuck: bool = False     # incomplete past the hold window — needs an analyst
    port_call: tuple[str, str] | None = None   # (call key, port) to lock once sent


def run_report(
    vessel_key: str,
    report: str,
    date_arg: str | None = None,
    *,
    do_fetch: bool = False,
    fresh: bool = False,
    dry_run: bool | None = None,
    settings: Settings | None = None,
) -> RunResult:
    settings = settings or load_settings()
    vessel = load_vessel(vessel_key)
    report = report.lower()
    if report not in REPORT_MAPPINGS:
        raise ValueError(f"Unknown report '{report}'. Choose from {list(REPORT_MAPPINGS)}.")
    if dry_run is None:
        dry_run = env_bool("DRY_RUN", settings.runtime.get("dry_run", True))

    target = resolve_target_date(date_arg, settings)
    tgt = target.isoformat()

    # 1. fetch (optional)
    if do_fetch:
        fetch_vessel_data(vessel, settings, end=target, fresh=fresh)

    data_dir = settings.path("data_dir") / vessel.key
    if not data_dir.exists():
        return RunResult(False, vessel.key, report, tgt,
                         f"No data folder {data_dir}. Run a fetch first (--fetch).")
    store = Datastore.load(data_dir)
    _assert_single_vessel(store, vessel)
    store.port_calls = _port_call_cache(vessel, settings, dry_run)

    # 2. mapping + form spec
    mapping = load_mapping(REPORT_MAPPINGS[report])
    spec = load_formspec(str(vessel.form_html), mapping.form_id)

    # 3. select the row
    sel = select_report_row(store, mapping, vessel, settings, target)
    if sel.row is None:
        return RunResult(False, vessel.key, report, tgt, f"No data: {sel.reason}")

    # 4-8. build + deliver
    stem = f"{report}_{tgt}"
    res = _deliver(vessel, settings, report, sel.row, store, spec, mapping,
                   dry_run, stem=stem, message=sel.reason,
                   source_rows=_window_rows(store, sel.row))
    if res.sent and res.port_call:
        store.port_calls.lock(*res.port_call,
                              form=f"{sel.row.get('EventType')} {str(sel.row.get('LocalTime'))[:16]}")
    return res


def _port_call_cache(vessel: VesselConfig, settings: Settings, dry_run: bool) -> CallPortCache:
    """Ports decided per port call from the vessel's position (portcalls.py),
    remembered across runs only when this run really sends, plus the analyst's
    accept / reject decisions from the port review (config/port_decisions)."""
    cache = CallPortCache(vessel.key, persist=not dry_run)
    cache.max_nm = float(settings.ports.get("max_distance_nm", cache.max_nm))
    cache.decisions = PortDecisions(vessel.key)
    return cache


def _assert_single_vessel(store: Datastore, vessel: VesselConfig) -> None:
    """Refuse to build anything from a data folder holding another ship's rows.
    The fetch already filters and validates by ShipId; this guards against stale
    or hand-copied CSVs (2026-09-30: EAGLE PASSOS's logabstractentries held 79
    ships and 64 other ships' reports were sent under its name)."""
    for table in ("logabstractentries", "eventreports", "fuels"):
        if not store.has(table):
            continue
        df = store.table(table)
        if df.empty or "ShipId" not in df.columns:
            continue
        ids = {str(v).strip() for v in df["ShipId"].dropna()}
        bad = sorted(i for i in ids if i.split(".")[0] != str(vessel.ship_id))
        if bad:
            raise RuntimeError(
                f"{vessel.key}: data/{vessel.key}/{table} holds rows for other ShipIds "
                f"{bad[:5]}{' ...' if len(bad) > 5 else ''} (expected {vessel.ship_id}) — "
                f"nothing built or sent. Re-fetch this vessel (--fetch --fresh).")


def _recipient(vessel, settings, spec) -> str:
    override = env("RECIPIENT_OVERRIDE", "")
    if override:
        return override
    return spec.recipient_for(vessel.client_name)


def _window_rows(store: Datastore, report_row: dict) -> list[dict]:
    """The report row + the event rows in its coverage window (for the analyst
    source-row export, point 8)."""
    from . import classification as C
    from .aggregate import aggregate_report

    try:
        agg = aggregate_report(report_row, store.rows("logabstractentries"))
    except Exception:
        return [report_row]
    rows = store.rows("logabstractentries")
    cs = str(agg.coverage_start) if agg.coverage_start else ""
    ce = str(report_row.get("LocalTime", ""))
    picked = [r for r in rows
              if (not cs or str(r.get("LocalTime", "")) > cs) and str(r.get("LocalTime", "")) <= ce
              and (C.is_event(r.get("EventType", "")) or C.is_report(r.get("EventType", "")))]
    return picked or [report_row]


def _utc_key(row: dict | None) -> str:
    """Sortable UTC of a report row ('' when there is none)."""
    return str((row or {}).get("UniversalTimeCoordinated") or "")[:19]


def _seed_sent_bunkers(settings: Settings, vessel_key: str, st) -> list[str]:
    """One-off migration of a state written before per-bunker tracking: the bunkers
    that state's watermark (last_bdn_time) stands for, i.e. the BdnDateTimes in
    output/<vessel>/source/bunker_*.csv that are <= the watermark and were written
    no later than the state file. A live send writes that CSV and then saves the
    state; a dry run saves no state, so a bunker only ever built in a dry run (or
    first built after this change) is not counted as sent."""
    import csv as _csv

    from .state import STATE_DIR

    state_file = STATE_DIR / f"{vessel_key}.json"
    if not st.last_bdn_time or not state_file.exists():
        return []
    saved = state_file.stat().st_mtime
    keys: set[str] = set()
    for p in (settings.path("output_dir") / vessel_key / "source").glob("bunker_*.csv"):
        if p.stat().st_mtime > saved:
            continue
        with p.open(encoding="utf-8", newline="") as fh:
            for r in _csv.DictReader(fh):
                k = str(r.get("BdnDateTime") or "")
                if k and k <= st.last_bdn_time:
                    keys.add(k)
    return sorted(keys)


def _export_source(settings: Settings, vessel_key: str, stem: str, rows: list[dict]) -> str:
    """Write the exact CSV rows used to build a report, for analyst verification."""
    import csv as _csv

    out_dir = settings.path("output_dir") / vessel_key / "source"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{stem}.csv"
    cols: list[str] = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})
    return str(path)


def _row_bunker_masses(ev_row: dict | None) -> list[dict]:
    """Fuel MASS lifted per grade for ONE `Bunkering` event row (heavy=HFO,
    light=MDO-MGO, bio). Returns [{"type": grade, "category": ..., "mass_kg": ...}]."""
    from .transforms import _to_float
    out: list[dict] = []
    if not ev_row:
        return out
    for type_col, mass_col, cat in (
        ("BunkeringHfoType", "BunkeringHfoMass", "heavy"),
        ("BunkeringMdoMgoType", "BunkeringMdoMgoMass", "light"),
        (None, "BunkeringBioFuelMass", "bio"),
    ):
        kg = _to_float(ev_row.get(mass_col))
        if not kg:
            continue
        out.append({"type": (str(ev_row.get(type_col) or "").strip() if type_col else ""),
                    "category": cat, "mass_kg": kg})
    return out


def _bunkering_masses(store: Datastore) -> list[dict]:
    """Fuel masses across ALL `Bunkering` events (kept for callers that want the
    whole list; the per-bunkering report uses `_row_bunker_masses` for the matched
    event only, so a repeated grade isn't matched to the wrong port's mass)."""
    out: list[dict] = []
    if not store.has("logabstractentries"):
        return out
    for r in store.rows("logabstractentries"):
        if r.get("EventType") == "Bunkering":
            out += _row_bunker_masses(r)
    return out


def _fuel_category(fuels_row: dict) -> str:
    s = (str(fuels_row.get("StereoType") or "") + " " + str(fuels_row.get("FuelClass") or "")).lower()
    if "bio" in s:
        return "bio"
    if "heavy" in s or "hfo" in s or "residual" in s:
        return "heavy"
    return "light"


def _match_mass_kg(fuels_row: dict, category: str, masses: list[dict]) -> float | None:
    """kg lifted for this BDN grade — matched to a Bunkering mass by fuel type
    (e.g. RMG380 -> BunkeringHfoType=RMG380), else by category when unambiguous."""
    tk = str(fuels_row.get("TypeKey") or "").strip()
    for m in masses:
        if tk and m["type"] == tk:
            return m["mass_kg"]
    same = [m for m in masses if m["category"] == category]
    return same[0]["mass_kg"] if len(same) == 1 else None


def _bunker_tables(fuels_grp: list[dict], masses: list[dict],
                   fuel_types: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Build the (gsfueltypeandquantity, bdnbiofuel) rows for one bunkering: BDN
    details (fuel type, density, sulphur, viscosity, BDN no.) from `fuels`, and the
    quantity lifted (MT) from the logabstract Bunkering mass matched by grade.
    Bio fuels go to the bdnbiofuel table. Units: density kg/m3; sulphur fraction ->
    % (confirmed); viscosity m2/s -> cSt (confirmed).

    The form's fuelType must be one of its predefined options, so it is taken from
    the vessel's `bunker_fuel_types` map by category (heavy/light/bio) — e.g. the
    heavy mass -> VLSFO, the light mass -> LSMGO — NOT the raw StereoType. Falls
    back to StereoType only if the vessel hasn't configured a type for a category."""
    from .transforms import _to_float
    fuel_types = fuel_types or {}
    fuel_rows: list[dict] = []
    bio_rows: list[dict] = []
    for r in fuels_grp:
        cat = _fuel_category(r)
        ftype = fuel_types.get(cat) or r.get("StereoType")
        row: dict = {"fuelType": ftype, "bdnnumber": r.get("BdnNumber")}
        kg = _match_mass_kg(r, cat, masses)
        if kg:
            row["quantitylifted"] = f"{kg / 1000.0:.2f}"          # kg -> MT
        d, s, v = _to_float(r.get("Density")), _to_float(r.get("Sulphur")), _to_float(r.get("Viscosity"))
        if d is not None:
            row["fueldensity"] = f"{d:g}"                          # kg/m3
        if s is not None:
            row["fuelsulphurcontent"] = f"{s * 100:g}"            # fraction -> %
        if v is not None:
            row["fuelviscosity"] = f"{v * 1e6:g}"                 # m2/s -> cSt
        row = {k: val for k, val in row.items() if val not in (None, "", "None")}
        (bio_rows if cat == "bio" else fuel_rows).append(row)
    return fuel_rows, bio_rows


def _bdn_port(fuels_row: dict, event_row: dict | None = None, cache: CallPortCache | None = None,
              form: str = ""):
    """Bunkering port: (master name, "") or (None, hold reason). The fuels row's
    nested `BdnLocation` UNLOCODE / port name checked against the ports master (see
    PortResolver.match); failing that (e.g. an STS spot with only a position and
    OtherLocationName), with a `cache`, the nearest master port to the bunkering
    position or the analyst's port-review decision (portcalls.resolve_bunkering)."""
    from .eventdata import parse_event_report_data
    from .ports import get_resolver
    from .portcalls import bunker_key, resolve_bunkering
    resolver = get_resolver()
    loc = parse_event_report_data(fuels_row.get("BdnLocation"))
    loc = loc if isinstance(loc, dict) else None
    code = str((loc or {}).get("Unlocode") or "").strip()
    name = str((loc or {}).get("PortName") or "").strip()
    if loc:
        port, why = resolver.match(code, name)
        if port:
            return port, ""
    else:
        why = "no bunkering location (BdnLocation) in the source data"
    if cache is None:
        return None, why
    bdn_time = str(fuels_row.get("BdnDateTime") or "")
    return resolve_bunkering(bunker_key(bdn_time),
                             [("bunkering location (BDN)", loc), ("bunkering event", event_row)],
                             resolver, cache, why, at=bdn_time[:16], form=form, code=code,
                             name=name or str((loc or {}).get("OtherLocationName") or "").strip())


# form field -> BunkeringDetails datetime keys (local, UTC) for the offset.
# reporttime is NOT here — it comes from the Bunkering event's own LocalTime.
_BUNKER_DT_FIELDS = {
    "bargealongside": ("BargeAlongsideLt", "BargeAlongsideUtc"),
    "bunkerhoseconnected": ("HoseConnectedLt", "HoseConnectedUtc"),
    "commencedbunkering": ("MetersReadingStartLt", "MetersReadingStartUtc"),
    "bunkerhosedisconnected": ("HoseDisconnectedLt", "HoseDisconnectedUtc"),
    "bargecasteoff": ("BargeOffLt", "BargeOffUtc"),
}
_BUNKER_STR_FIELDS = {"bargename": "BargeName", "Supplier": "SupplierName"}


def _match_bunkering_event(fuels_row: dict, bunker_events: list[dict]) -> dict | None:
    """The logabstract `Bunkering` event for this BDN: the event whose UTC time is
    closest to the BDN's `BdnDateTime` (the same physical bunkering), preferring one
    whose fuel type also matches. It carries the report's LOCAL time, the lifted
    mass, and the BunkeringDetails.

    Matching on fuel type ALONE (the old behaviour) is wrong when a vessel lifts the
    same grade at several ports over the year — every RMD80 BDN then collapsed onto
    the first RMD80 event, giving the wrong report time and mass."""
    from .transforms import _parse_dt
    tk = str(fuels_row.get("TypeKey") or "").strip()
    bdn = _parse_dt(fuels_row.get("BdnDateTime"))

    def evt_utc(ev):
        return _parse_dt(ev.get("UniversalTimeCoordinated")) or _parse_dt(ev.get("LocalTime"))

    def type_ok(ev):
        return tk and tk in (str(ev.get("BunkeringHfoType") or "").strip(),
                             str(ev.get("BunkeringMdoMgoType") or "").strip())

    if bdn is not None:
        timed = [ev for ev in bunker_events if evt_utc(ev) is not None]
        pool = [ev for ev in timed if type_ok(ev)] or timed
        if pool:
            return min(pool, key=lambda ev: abs((evt_utc(ev) - bdn).total_seconds()))
    for ev in bunker_events:               # no BDN time -> fall back to type match
        if type_ok(ev):
            return ev
    return None


def _bunker_details(store: Datastore, event_row: dict | None) -> dict:
    """Barge / hose / supplier details from THIS Bunkering event's eventreports
    BunkeringDetails block. Datetimes -> local + offset. Empty when the block
    isn't populated in the extract (those fields then stay manual)."""
    from . import transforms as T
    from .eventdata import load_event_data_for_row
    out: dict = {}
    if not event_row:
        return out
    data = load_event_data_for_row(store, event_row)
    bd = data.get("BunkeringDetails") if isinstance(data, dict) else None
    if not isinstance(bd, dict):
        return out
    for ff, (lt, utc) in _BUNKER_DT_FIELDS.items():
        v = T.iso_datetime_from_local_utc([bd.get(lt), bd.get(utc)])
        if v:
            out[ff] = v
    for ff, key in _BUNKER_STR_FIELDS.items():
        if bd.get(key) not in (None, "", "None"):
            out[ff] = str(bd.get(key))
    return out


def _deliver(vessel, settings, report, report_row, store, spec, mapping, dry_run,
             *, stem, message, extra_rows=None, source_rows=None, fuel_rows=None,
             form_overrides=None, mailer=None) -> RunResult:
    build = build_form_object(spec, mapping, report_row, store, vessel, extra_rows=extra_rows)
    fo = build.form_object
    if (form_overrides or {}).get("_hold_reason"):
        build.hold_reason = form_overrides["_hold_reason"]
    if build.hold_reason:
        # not sendable yet (e.g. port not in the ports master): nothing is encrypted,
        # written or emailed; the poller holds it and re-checks every run
        return RunResult(True, vessel.key, report, stem, f"{message} — HELD: {build.hold_reason}",
                         held=True, verify_notes=build.verify_notes, warnings=build.warnings)
    if fuel_rows and "gsfueltypeandquantity" in spec.fields:
        fo["gsfueltypeandquantity"] = fuel_rows
    for _k, _v in (form_overrides or {}).items():
        if _v and _k in spec.fields:
            fo[_k] = _v
    # Only offsets the form's time-zone dropdown offers may go out: a bad report
    # time holds the form, a bad secondary time is left blank (formspec).
    from .formspec import enforce_timezone_offsets
    tz_hold, tz_notes = enforce_timezone_offsets(fo, spec)
    build.warnings = list(build.warnings or []) + tz_notes
    if tz_hold:
        return RunResult(True, vessel.key, report, stem, f"{message} — HELD: {tz_hold}",
                         held=True, verify_notes=build.verify_notes, warnings=build.warnings)
    code = codegen.encrypt_form_object(fo)
    subject = emailbody.subject_for(fo, settings.email.get("subject_prefix", "Geoserve Forms"))
    as_html = settings.email.get("body_format", "html") == "html"
    recipient = _recipient(vessel, settings, spec)
    content = emailbody.dialog_content(spec, fo, code)

    result = RunResult(ok=True, vessel=vessel.key, report=report, target=stem,
                       message=message, recipient=recipient, subject=subject, code=code,
                       verify_notes=build.verify_notes, warnings=build.warnings,
                       port_call=build.port_call)

    # Each artifact type goes in its own per-vessel subfolder:
    # output/<vessel>/{eml,code,json,source}/
    def _artifact(sub: str, name: str) -> Path:
        d = settings.path("output_dir") / vessel.key / sub
        d.mkdir(parents=True, exist_ok=True)
        return d / name

    # Always persist the exact .eml and .code.txt — whether sending or dry-run — so
    # every processed/sent form has its artifacts on disk for audit and re-decode.
    p = _artifact("eml", f"{stem}.eml")
    p.write_text(emailbody.build_eml(recipient, subject, content, as_html=as_html), encoding="utf-8")
    result.artifacts["eml"] = str(p)
    p = _artifact("code", f"{stem}.code.txt")
    p.write_text(code, encoding="utf-8")
    result.artifacts["code"] = str(p)
    if settings.runtime.get("write_debug_json", True):
        p = _artifact("json", f"{stem}.json")
        p.write_text(json.dumps(fo, indent=2, ensure_ascii=False), encoding="utf-8")
        result.artifacts["json"] = str(p)
    if source_rows:
        result.artifacts["source"] = _export_source(settings, vessel.key, stem, source_rows)

    # Analyst copy recipients (SOURCE_COPY_TO in .env overrides the setting).
    source_copy_to = (env("SOURCE_COPY_TO", "") or settings.email.get("source_copy_to", "") or "").strip()

    if not dry_run:
        if mailer is None:
            from .graph_mailer import GraphConfig, GraphMailer
            cfg = GraphConfig.from_env()
            missing = cfg.validate()
            if missing:
                result.ok = False
                result.message = f"Graph not configured; missing: {', '.join(missing)}"
                return result
            mailer = GraphMailer(cfg)
        body = emailbody.content_to_html(content) if as_html else content
        mailer.send_mail(to=recipient, subject=subject, body=body,
                         body_type="HTML" if as_html else "Text")
        result.sent = True
        result.message = f"{message}  ->  sent to {recipient}"

        # Second email: the raw source-data CSV attached, to the analyst copy.
        src_path = result.artifacts.get("source")
        if source_copy_to and src_path:
            data = Path(src_path).read_bytes()
            prefix = settings.email.get("source_copy_subject_prefix", "GeoForms source data")
            mailer.send_mail(
                to=source_copy_to,
                subject=f"{prefix}: {fo.get('vesselName','')} - {report} - {stem}",
                body=("Attached: the exact raw API-extract rows used to build the "
                      f"'{subject}' submission, for verification."),
                body_type="Text",
                attachments=[(Path(src_path).name, data, "text/csv")],
            )
            result.artifacts["source_copy_to"] = source_copy_to
    elif source_copy_to:
        # dry run: the source CSV is already written; record the intended copy.
        result.artifacts["source_copy_to"] = f"{source_copy_to} (dry-run: not sent)"
    return result


def report_stem(r: dict) -> str:
    """Artifact name of a polled report's form (output/<vessel>/<kind>/<stem>.*)."""
    from . import classification as C
    rkey = C.report_key(r.get("EventType", "")) or "noon"
    lt = str(r.get("LocalTime", ""))[:16].replace(":", "").replace(" ", "T")
    return f"{rkey}_{lt}_{r.get('EventType', '')}"


def seed_port_call_locks(vessel_key: str, settings: Settings | None = None,
                         write: bool = False) -> list[dict]:
    """One-off (`ports --seed-locks`): lock each port call in the vessel's current
    data whose forms were sent before locks existed, to the port on its EARLIEST
    sent form (output/<vessel>/json/<stem>.json) — portcalls step 0. Writes
    state/<vessel>.port_calls.json only with write=True. No fetch, no DB, no send."""
    from .portcalls import seed_locks
    from .state import load_state

    settings = settings or load_settings()
    vessel = load_vessel(vessel_key)
    store = Datastore.load(settings.path("data_dir") / vessel.key)
    _assert_single_vessel(store, vessel)
    rows = sorted(store.rows("logabstractentries"),
                  key=lambda r: (str(r.get("LocalTime", "")), str(r.get("SortNumber", ""))))
    json_dir = settings.path("output_dir") / vessel.key / "json"

    def form_port(r: dict) -> str | None:
        try:
            fo = json.loads((json_dir / f"{report_stem(r)}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return str(fo.get("port") or "").strip() or None

    cache = CallPortCache(vessel.key, persist=write)
    return seed_locks(rows, set(load_state(vessel_key).sent_ids), form_port, cache)


def poll_fetch_window(settings: Settings, since: str | None, until: str | None,
                      today: date | None = None) -> tuple[date, date]:
    """(start, end) of the data a `poll` fetches — the same for every vessel, so a
    `--vessel all` run can fetch the fleet once (fetch.fetch_fleet_data)."""
    from datetime import timedelta

    from .transforms import _parse_dt

    today = today or date.today()
    hold_days = int(settings.completeness.get("hold_days", 21))
    s_date = (_parse_dt(since).date() if since and _parse_dt(since) else None)
    u_date = (_parse_dt(until).date() if until and _parse_dt(until) else None)
    buf = timedelta(days=hold_days)
    fetch_end = min(today, (u_date + buf)) if u_date else today
    fetch_start = (s_date - buf) if s_date else (today - timedelta(days=hold_days + 7))
    return fetch_start, fetch_end


def run_new_reports(
    vessel_key: str,
    *,
    do_fetch: bool = False,
    fresh: bool = False,
    dry_run: bool | None = None,
    settings: Settings | None = None,
    backfill_hours: float = 24.0,
    limit: int | None = None,
    since: str | None = None,
    until: str | None = None,
    verbose: bool = False,
    totals: dict | None = None,
) -> list[RunResult]:
    """Process EVERY new Geoforms report since the last watermark (point 7) —
    handles multiple reports/events arriving in one trigger. Persists a watermark
    + previous-report snapshot to state/<vessel>.json so proration works across
    triggers.

    `since` (YYYY-MM-DD) overrides the watermark lower bound for MANUAL BACKFILL
    of a missed range (still skips already-processed IDs). A dry run never
    persists state, so it is a safe, repeatable preview."""
    from . import classification as C
    from .ports import get_resolver
    from .selection import _parse_date  # noqa: F401 (kept for parity)
    from .state import load_state, save_state

    from datetime import date, timedelta

    from .transforms import _parse_dt

    settings = settings or load_settings()
    vessel = load_vessel(vessel_key)
    if dry_run is None:
        dry_run = env_bool("DRY_RUN", settings.runtime.get("dry_run", True))
    st = load_state(vessel_key)

    from datetime import date as _date

    from .completeness import report_completeness, sort_timeline

    hold_days = int(settings.completeness.get("hold_days", 21))
    complete_gate = bool(settings.completeness.get("enabled", True))
    today = _date.today()

    s_date = (_parse_dt(since).date() if since and _parse_dt(since) else None)
    u_date = (_parse_dt(until).date() if until and _parse_dt(until) else None)

    if do_fetch:
        # Fetch a bit WIDER than the SEND range on both sides (by hold_days) so the
        # completeness check has the predecessor report before `since` and the
        # closing Departure after `until`. With `until` set (a bounded backfill),
        # cap the fetch at until+buffer instead of pulling everything up to today —
        # e.g. sending December only fetches ~Nov..Jan, not Nov..today.
        fetch_start, fetch_end = poll_fetch_window(settings, since, until, today)
        fetch_vessel_data(vessel, settings, end=fetch_end, start=fetch_start,
                          fresh=True, quiet=not verbose)

    data_dir = settings.path("data_dir") / vessel.key
    if not data_dir.exists():
        return [RunResult(False, vessel.key, "-", "-", f"No data folder {data_dir}.")]
    store = Datastore.load(data_dir)
    _assert_single_vessel(store, vessel)
    store.port_calls = _port_call_cache(vessel, settings, dry_run)
    all_rows = store.rows("logabstractentries")

    # Timeline for the completeness check = all fetched rows + the stored
    # previous-report snapshot (so the predecessor is present across runs).
    tl = list(all_rows)
    if st.last_report and not any(str(x.get("Id")) == str(st.last_report.get("Id")) for x in all_rows):
        tl.append(st.last_report)
    timeline = sort_timeline(tl)

    def rt(r):
        return str(r.get("ReportingTime") or r.get("LocalTime") or "")

    def localdate(r):
        d = _parse_dt(r.get("LocalTime"))
        return d.date() if d else today

    sent = set(st.sent_ids)
    candidates = [r for r in sort_timeline(all_rows)
                  if C.is_report(r.get("EventType", "")) and str(r.get("Id")) not in sent]
    if s_date is not None:
        candidates = [r for r in candidates if localdate(r) >= s_date]
    elif u_date is None:
        # DEFAULT window (no --since/--until): only the last hold_days+7 by
        # ReportingTime (the fetch's own key), so a stale/wide data folder — or a
        # run without --fetch — still checks just the recent window instead of
        # re-scanning thousands of already-sent reports. Late/out-of-order rows keep
        # a recent ReportingTime, so they're still included; held reports within the
        # hold window likewise. Rows with no ReportingTime are kept (edge case).
        rt_floor = today - timedelta(days=hold_days + 7)

        def _rt_date(r):
            d = _parse_dt(r.get("ReportingTime") or r.get("LocalTime"))
            return d.date() if d else None
        candidates = [r for r in candidates if (_rt_date(r) or today) >= rt_floor]
    if u_date is not None:
        candidates = [r for r in candidates if localdate(r) <= u_date]
    if limit is not None:
        candidates = candidates[:limit]   # --limit 0 -> no performance reports (bunkers only)

    _sm: dict[str, tuple] = {}

    def spec_map(rkey):
        if rkey not in _sm:
            m = load_mapping(REPORT_MAPPINGS[rkey])
            _sm[rkey] = (load_formspec(str(vessel.form_html), m.form_id), m)
        return _sm[rkey]

    # One mailer for the whole vessel run: shares the token and the send-rate clock,
    # and lets us validate Graph config once up front.
    mailer = None
    if not dry_run:
        from .graph_mailer import GraphConfig, GraphMailer
        cfg = GraphConfig.from_env()
        missing = cfg.validate()
        if missing:
            return [RunResult(False, vessel.key, "-", "-",
                              f"Graph not configured; missing: {', '.join(missing)}")]
        mailer = GraphMailer(cfg)
        save_state(vessel_key, st)   # create the state file up front (survives a crash)

    results: list[RunResult] = []
    extra = [st.last_report] if st.last_report else []
    stuck: list[RunResult] = []
    total = len(candidates)
    cnt = {"completed": 0, "sent": 0, "held": 0, "blocked": 0, "failed": 0, "throttled": 0}
    consecutive_fail = 0
    aborted = False
    processed = 0
    max_fail = int(settings.runtime.get("max_consecutive_send_failures", 8))

    for i, r in enumerate(candidates):
        processed = i + 1
        rkey = C.report_key(r.get("EventType", "")) or "noon"
        stem = report_stem(r)
        complete, reason = report_completeness(r, timeline) if complete_gate else (True, "")
        age = (today - localdate(r)).days
        if complete:
            cnt["completed"] += 1
            spec, mapping = spec_map(rkey)
            msg = f"{r.get('EventType')} @ {r.get('LocalTime','')[:16]}"
            try:
                res = _deliver(vessel, settings, rkey, r, store, spec, mapping, dry_run,
                               stem=stem, message=msg, extra_rows=extra,
                               source_rows=_window_rows(store, r), mailer=mailer)
            except Exception as e:
                res = RunResult(False, vessel.key, rkey, stem, f"send failed: {e}")
            if res.held:
                # built but not sendable (port not in the ports master): HELD like an
                # incomplete report — re-checked every run, STUCK + analyst alert
                # after hold_days
                cnt["completed"] -= 1
                if age > hold_days:
                    res.held, res.stuck = False, True
                    res.message = f"{res.message} — STUCK ({age}d old)"
                    stuck.append(res); cnt["blocked"] += 1
                else:
                    cnt["held"] += 1
            results.append(res)
            if res.held or res.stuck:
                pass
            elif res.ok:
                extra = [r]                       # proration continuity
                consecutive_fail = 0
                if res.sent and not dry_run:
                    # INCREMENTAL: record each send the moment it succeeds, so a later
                    # crash/kill never loses it and never re-sends it next run.
                    st.sent_ids.append(str(r.get("Id")))
                    if res.port_call:
                        # what was sent stays the call's port (portcalls step 0)
                        store.port_calls.lock(*res.port_call,
                                              form=f"{r.get('EventType')} {str(r.get('LocalTime'))[:16]}")
                    # a backfill / re-send of OLD reports must not move the
                    # snapshot back in time: the daily run continues from it
                    if _utc_key(r) >= _utc_key(st.last_report):
                        st.last_report = r
                    st.last_reporting_time = max(st.last_reporting_time or "", rt(r))
                    save_state(vessel_key, st)
                    cnt["sent"] += 1
            else:
                cnt["failed"] += 1
                consecutive_fail += 1
        elif age > hold_days:
            res = RunResult(True, vessel.key, rkey, stem,
                            f"{str(r.get('LocalTime',''))[:16]} {r.get('EventType')} — STUCK "
                            f"({age}d old, still incomplete): {reason}", stuck=True)
            results.append(res); stuck.append(res); cnt["blocked"] += 1
        else:
            res = RunResult(True, vessel.key, rkey, stem,
                            f"{str(r.get('LocalTime',''))[:16]} {r.get('EventType')} — HELD "
                            f"({age}d, waiting for data): {reason}", held=True)
            results.append(res); cnt["held"] += 1

        if verbose:
            print_result(res)
        elif total >= 50 and (processed % 50 == 0 or processed == total):
            # Sparse progress for LARGE runs only, as permanent lines (no \r, which
            # some terminals / task-scheduler logs don't render — it just concatenates
            # a line per report). Small runs print nothing here; the per-vessel summary
            # and any held/stuck lines are enough.
            cnt["throttled"] = mailer.throttled if mailer else 0
            _progress_line(vessel.key, processed, total, cnt)

        if consecutive_fail >= max_fail:
            aborted = True
            if not verbose:
                print()   # end the in-place progress line
            print(f"[ABORT] {vessel.key}: {consecutive_fail} consecutive send failures "
                  f"— stopping this vessel. State saved; {total - processed} not processed. "
                  f"Last error: {results[-1].message}", flush=True)
            break

    # Bunker reports, ONE per bunkering. BDN details (grade, density, sulphur,
    # viscosity, BDN no.) come from `fuels`; the quantity lifted (MT) and the
    # report's LOCAL time come from the matching logabstract `Bunkering` event
    # (fuels.BdnDateTime is UTC, so it is only the bunkering's key, never the
    # reported time). Tracked like the other reports: each bunkering's BdnDateTime
    # goes into st.sent_bunkers once delivered and is never re-sent; --since /
    # --until bound the report's local date; without them only the last
    # hold_days+7 days are checked (as for the performance reports).
    if st.sent_bunkers is None:
        st.sent_bunkers = _seed_sent_bunkers(settings, vessel_key, st)
        if st.sent_bunkers:
            print(f"    [state] {len(st.sent_bunkers)} bunker report(s) up to "
                  f"{st.last_bdn_time[:16]} recorded as already sent (per-bunker tracking)",
                  flush=True)
    if store.has("fuels") and not aborted:
        from .transforms import iso_datetime_from_local_utc
        bunker_events = [r for r in store.rows("logabstractentries")
                         if r.get("EventType") == "Bunkering"]
        sent_bdn = set(st.sent_bunkers)
        new_bdn = sorted((r for r in store.rows("fuels")
                          if str(r.get("BdnDateTime", "")) and str(r.get("BdnDateTime")) not in sent_bdn),
                         key=lambda r: str(r.get("BdnDateTime", "")))
        if s_date is None and u_date is None:
            bdn_floor = today - timedelta(days=hold_days + 7)
            new_bdn = [r for r in new_bdn
                       if not _parse_dt(r.get("BdnDateTime"))
                       or _parse_dt(r.get("BdnDateTime")).date() >= bdn_floor]
        if new_bdn:
            from itertools import groupby
            bmap = load_mapping(REPORT_MAPPINGS["bunker"])
            bspec = load_formspec(str(vessel.form_html), bmap.form_id)
            fuel_types = vessel.raw.get("bunker_fuel_types") or {}
            # ONE report per bunkering: every fuel grade delivered at the same time
            # (all `fuels` rows sharing a BdnDateTime — e.g. RME180 + DMA on one
            # BDN) goes into a SINGLE form's gsfueltypeandquantity table, not a
            # separate email per grade. new_bdn is sorted by BdnDateTime, so
            # groupby yields one group per bunkering.
            for bdn_time, grp in groupby(new_bdn, key=lambda r: str(r.get("BdnDateTime", ""))):
                frs = list(grp)
                head = frs[0]
                ev = _match_bunkering_event(head, bunker_events)
                reporttime = iso_datetime_from_local_utc(
                    [ev.get("LocalTime"), ev.get("UniversalTimeCoordinated")]) if ev else None
                # masses from THIS bunkering's event only (not the global list), so a
                # grade lifted at several ports gets its own port's quantity.
                key_time = reporttime or bdn_time
                # --since / --until on the report's local date (LocalTime of the
                # Bunkering event; the UTC BdnDateTime when there is no event)
                bdn_dt = _parse_dt(key_time[:10])
                if bdn_dt and ((s_date and bdn_dt.date() < s_date)
                               or (u_date and bdn_dt.date() > u_date)):
                    continue
                fuel_rows, bio_rows = _bunker_tables(frs, _row_bunker_masses(ev), fuel_types)
                # BDN location, else nearest master port / port-review decision
                # (a held one is listed in the port_review CSV like a port call)
                port, port_why = _bdn_port(head, ev, store.port_calls, form=f"Bunker {key_time[:16]}")
                overrides = {"bdnbiofuel": bio_rows, "port": port, "_hold_reason": port_why}
                if reporttime:
                    overrides["reporttime"] = reporttime
                # voyage number: the Bunkering event's VoyageName, digits kept
                # verbatim like the noon/arrival/departure ('02762CPZ-2' -> '02762')
                from .transforms import extract_digits
                voy = extract_digits(ev.get("VoyageName")) if ev else None
                if voy:
                    overrides["voyagenumber"] = voy
                overrides.update(_bunker_details(store, ev))
                stem = "bunker_" + key_time[:16].replace(":", "").replace(" ", "T")
                src = frs + ([ev] if ev is not None else [])
                bdns = ", ".join(sorted({str(f.get("BdnNumber", "")) for f in frs if f.get("BdnNumber")}))
                grades = "+".join(str(f.get("TypeKey", "")) for f in frs)
                try:
                    res = _deliver(vessel, settings, "bunker", head, store, bspec, bmap, dry_run,
                                   stem=stem,
                                   message=f"Bunker {bdns} [{grades}] @ {key_time[:16]}",
                                   fuel_rows=fuel_rows, source_rows=src, form_overrides=overrides,
                                   mailer=mailer)
                except Exception as e:
                    res = RunResult(False, vessel.key, "bunker", stem, f"send failed: {e}")
                results.append(res)
                if res.held:
                    # each bunkering is tracked on its own: a held one is retried on
                    # the next run and does not stop the later ones
                    cnt["held"] += 1
                    if verbose:
                        print_result(res)
                    continue
                cnt["completed"] += 1
                if res.ok:
                    if res.sent and not dry_run:
                        # INCREMENTAL: record this bunkering as delivered.
                        st.sent_bunkers.append(bdn_time)
                        save_state(vessel_key, st)
                        cnt["sent"] += 1
                else:
                    cnt["failed"] += 1
                if verbose:
                    print_result(res)

    # Alert an analyst about reports stuck incomplete past the hold window
    # (never auto-sent — they'd permanently drop the missing events).
    if stuck:
        _alert_stuck(vessel, settings, stuck, dry_run)

    # A dry run is a side-effect-free preview: do NOT advance state, so it can be
    # re-run and a later live run still sends those reports.
    if not dry_run:
        save_state(vessel_key, st)
    if not results:
        results.append(RunResult(True, vessel.key, "-", "-",
                                 "No new reports to send (all up to date)."))

    remaining = (total - processed) if aborted else 0
    _print_vessel_summary(vessel.key, cnt, remaining, aborted, dry_run)
    if totals is not None:
        for k in ("completed", "sent", "held", "blocked", "failed"):
            totals[k] = totals.get(k, 0) + cnt[k]
        totals["remaining"] = totals.get("remaining", 0) + remaining
        totals["vessels"] = totals.get("vessels", 0) + 1
        # port calls no master port is within reach of -> the run's ports-to-add list
        totals.setdefault("ports_to_add", []).extend(
            {"vessel": vessel.key, "call": k, **e} for k, e in store.port_calls.unresolved.items())
        if aborted:
            totals["aborted_vessels"] = totals.get("aborted_vessels", 0) + 1
    return results


def _minus_hours(ts: str, hours: float) -> str:
    from datetime import timedelta

    from .transforms import _parse_dt
    dt = _parse_dt(ts)
    if dt is None:
        return ""
    return (dt - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def _alert_stuck(vessel, settings, stuck: list[RunResult], dry_run: bool) -> None:
    hold = settings.completeness.get("hold_days", 21)
    print(f"\n[ALERT] {len(stuck)} report(s) for {vessel.key} STUCK incomplete past {hold} days "
          f"(NOT sent — need an analyst):")
    for r in stuck:
        print(f"        - {r.target}: {r.message}")
    to = (env("SOURCE_COPY_TO", "") or settings.email.get("source_copy_to", "") or "").strip()
    if dry_run or not to:
        return
    body = "\n".join(
        [f"{len(stuck)} report(s) for {vessel.vessel_name} are STUCK incomplete past the "
         f"{hold}-day hold window and were NOT sent (a predecessor report or event has not "
         f"arrived from the vessel):", ""]
        + [f"  - {r.target}: {r.message}" for r in stuck]
        + ["", "Chase the vessel/client for the missing data, then re-run the poll — it will "
           "send automatically once the report is complete."])
    try:
        from .graph_mailer import GraphConfig, GraphMailer
        cfg = GraphConfig.from_env()
        if not cfg.validate():
            GraphMailer(cfg).send_mail(
                to=to, subject=f"[ACTION] GeoForms stuck reports: {vessel.vessel_name}",
                body=body, body_type="Text")
    except Exception as e:
        print(f"        (alert email failed: {e})")


def _progress_line(vessel: str, done: int, total: int, cnt: dict) -> None:
    """A sparse, permanent progress line (printed every 50 reports on large runs) —
    a normal newline-terminated line so it renders in any terminal / log, rather
    than an overwriting \\r line that some environments just concatenate."""
    rem = max(total - done, 0)
    thr = f" throttled={cnt['throttled']}" if cnt.get("throttled") else ""
    print(f"    {vessel:<20} {done:>5}/{total:<5}  sent={cnt['sent']} "
          f"done={cnt['completed']} held={cnt['held']} blocked={cnt['blocked']} "
          f"fail={cnt['failed']} left={rem}{thr}", flush=True)


def _print_vessel_summary(vessel: str, cnt: dict, remaining: int, aborted: bool,
                          dry_run: bool) -> None:
    verb = "built (dry-run)" if dry_run else "SENT"
    tag = "  [ABORTED]" if aborted else ""
    print(f"\n  {vessel:<20} => {verb} {cnt['sent'] if not dry_run else cnt['completed']:<5} "
          f"| completed {cnt['completed']:<5} | held {cnt['held']:<4} "
          f"| blocked {cnt['blocked']:<4} | failed {cnt['failed']:<4}"
          + (f" | not-processed {remaining}" if remaining else "") + tag, flush=True)


def print_grand_total(totals: dict, dry_run: bool) -> None:
    n = totals.get("vessels", 0)
    line = "=" * 64
    print(f"\n{line}")
    print(f" GRAND TOTAL over {n} vessel(s){'  (DRY-RUN — nothing emailed)' if dry_run else ''}")
    print(f"{line}")
    print(f"   completed (passed complete-gate) : {totals.get('completed', 0)}")
    print(f"   {'would send' if dry_run else 'SENT via Graph':<32}: {totals.get('sent', 0)}")
    print(f"   held (waiting for late data)      : {totals.get('held', 0)}")
    print(f"   blocked (stuck, incomplete)       : {totals.get('blocked', 0)}")
    print(f"   failed (send error)               : {totals.get('failed', 0)}")
    if totals.get("remaining"):
        print(f"   NOT processed (aborted vessels)   : {totals['remaining']}"
              f"  across {totals.get('aborted_vessels', 0)} vessel(s)")
    try:
        from .graph_mailer import GraphMailer
        if GraphMailer.throttled:
            print(f"   throttled retries (Graph)         : {GraphMailer.throttled}")
    except Exception:
        pass
    print(f"{line}", flush=True)


def print_result(r: RunResult) -> None:
    if r.stuck:
        head = "STUCK"
    elif r.held:
        head = "HELD"
    elif not r.ok:
        head = "FAIL"
    else:
        head = "OK "
    print(f"\n[{head}] {r.vessel} / {r.report} / {r.target}")
    print(f"       {r.message}")
    if not r.ok or r.held or r.stuck or not r.code:
        return
    print(f"       subject : {r.subject}")
    print(f"       to      : {r.recipient}")
    print(f"       code    : {len(r.code)} chars"
          + (f"  ({r.code[:40]}...)" if r.code else ""))
    for kind, path in r.artifacts.items():
        print(f"       {kind:7} : {path}")
    if r.warnings:
        print(f"       warnings ({len(r.warnings)}):")
        for w in r.warnings:
            print(f"         - {w}")
    if r.verify_notes:
        print(f"       VERIFY these best-guess bindings ({len(r.verify_notes)}):")
        for n in r.verify_notes:
            print(f"         ? {n}")
    print(f"       {'DRY RUN (not sent)' if not r.sent else 'SENT via Microsoft Graph'}")

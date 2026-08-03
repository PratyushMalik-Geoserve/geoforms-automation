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

    # 2. mapping + form spec
    mapping = load_mapping(REPORT_MAPPINGS[report])
    spec = load_formspec(str(vessel.form_html), mapping.form_id)

    # 3. select the row
    sel = select_report_row(store, mapping, vessel, settings, target)
    if sel.row is None:
        return RunResult(False, vessel.key, report, tgt, f"No data: {sel.reason}")

    # 4-8. build + deliver
    stem = f"{report}_{tgt}"
    return _deliver(vessel, settings, report, sel.row, store, spec, mapping,
                    dry_run, stem=stem, message=sel.reason,
                    source_rows=_window_rows(store, sel.row))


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


def _bunker_fuel_row(r: dict) -> dict:
    """One GS Fuel Type & Quantity row from a fuels/BDN record."""
    row = {"fuelType": r.get("TypeKey")}
    for field_name, col in (("bdnnumber", "BdnNumber"), ("fueldensity", "Density"),
                            ("fuelsulphurcontent", "Sulphur"), ("fuelviscosity", "Viscosity")):
        v = r.get(col)
        if v not in (None, "", "None"):
            row[field_name] = str(v)
    return {k: v for k, v in row.items() if v is not None}


def _deliver(vessel, settings, report, report_row, store, spec, mapping, dry_run,
             *, stem, message, extra_rows=None, source_rows=None, fuel_rows=None) -> RunResult:
    build = build_form_object(spec, mapping, report_row, store, vessel, extra_rows=extra_rows)
    fo = build.form_object
    if fuel_rows and "gsfueltypeandquantity" in spec.fields:
        fo["gsfueltypeandquantity"] = fuel_rows
    code = codegen.encrypt_form_object(fo)
    subject = emailbody.subject_for(fo, settings.email.get("subject_prefix", "Geoserve Forms"))
    as_html = settings.email.get("body_format", "html") == "html"
    recipient = _recipient(vessel, settings, spec)
    content = emailbody.dialog_content(spec, fo, code)

    result = RunResult(ok=True, vessel=vessel.key, report=report, target=stem,
                       message=message, recipient=recipient, subject=subject, code=code,
                       verify_notes=build.verify_notes, warnings=build.warnings)

    out_dir = settings.path("output_dir") / vessel.key
    out_dir.mkdir(parents=True, exist_ok=True)
    if dry_run:
        (out_dir / f"{stem}.eml").write_text(
            emailbody.build_eml(recipient, subject, content, as_html=as_html), encoding="utf-8")
        result.artifacts["eml"] = str(out_dir / f"{stem}.eml")
        (out_dir / f"{stem}.code.txt").write_text(code, encoding="utf-8")
        result.artifacts["code"] = str(out_dir / f"{stem}.code.txt")
    if settings.runtime.get("write_debug_json", True):
        (out_dir / f"{stem}.json").write_text(json.dumps(fo, indent=2, ensure_ascii=False), encoding="utf-8")
        result.artifacts["json"] = str(out_dir / f"{stem}.json")
    if source_rows:
        result.artifacts["source"] = _export_source(settings, vessel.key, stem, source_rows)

    # Analyst copy recipients (SOURCE_COPY_TO in .env overrides the setting).
    source_copy_to = (env("SOURCE_COPY_TO", "") or settings.email.get("source_copy_to", "") or "").strip()

    if not dry_run:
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

    if do_fetch:
        # Fetch a bit WIDER than the hold window (by ReportingTime) so a report
        # about to be flagged STUCK is still re-pulled; also honour --since.
        start = today - timedelta(days=hold_days + 7)
        if since:
            s = _parse_dt(since)
            if s is not None:
                start = min(start, s.date())
        fetch_vessel_data(vessel, settings, end=today, start=start, fresh=True)

    data_dir = settings.path("data_dir") / vessel.key
    if not data_dir.exists():
        return [RunResult(False, vessel.key, "-", "-", f"No data folder {data_dir}.")]
    store = Datastore.load(data_dir)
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
    if since:
        s = _parse_dt(since)
        if s is not None:
            candidates = [r for r in candidates if localdate(r) >= s.date()]
    if limit:
        candidates = candidates[:limit]

    _sm: dict[str, tuple] = {}

    def spec_map(rkey):
        if rkey not in _sm:
            m = load_mapping(REPORT_MAPPINGS[rkey])
            _sm[rkey] = (load_formspec(str(vessel.form_html), m.form_id), m)
        return _sm[rkey]

    results: list[RunResult] = []
    extra = [st.last_report] if st.last_report else []
    stuck: list[RunResult] = []
    for r in candidates:
        rkey = C.report_key(r.get("EventType", "")) or "noon"
        lt = str(r.get("LocalTime", ""))[:16].replace(":", "").replace(" ", "T")
        stem = f"{rkey}_{lt}_{r.get('EventType','')}"
        complete, reason = report_completeness(r, timeline) if complete_gate else (True, "")
        age = (today - localdate(r)).days
        if complete:
            spec, mapping = spec_map(rkey)
            msg = f"{r.get('EventType')} @ {r.get('LocalTime','')[:16]}"
            res = _deliver(vessel, settings, rkey, r, store, spec, mapping, dry_run,
                           stem=stem, message=msg, extra_rows=extra,
                           source_rows=_window_rows(store, r))
            results.append(res)
            if res.ok and not dry_run:
                st.sent_ids.append(str(r.get("Id")))
                st.last_report = r
                st.last_reporting_time = max(st.last_reporting_time or "", rt(r))
                extra = [r]
        elif age > hold_days:
            res = RunResult(True, vessel.key, rkey, stem,
                            f"STUCK ({age}d old, still incomplete): {reason}", stuck=True)
            results.append(res)
            stuck.append(res)
        else:
            results.append(RunResult(True, vessel.key, rkey, stem,
                                     f"HELD ({age}d, waiting for data): {reason}", held=True))

    # Bunker reports from new BDN rows (fuels.BdnDateTime watermark, point 4).
    if store.has("fuels"):
        from itertools import groupby
        fuels = [r for r in store.rows("fuels") if str(r.get("BdnDateTime", ""))]
        new_bdn = sorted(
            (r for r in fuels if not st.last_bdn_time or str(r.get("BdnDateTime", "")) > st.last_bdn_time),
            key=lambda r: str(r.get("BdnDateTime", "")),
        )
        if new_bdn:
            bmap = load_mapping(REPORT_MAPPINGS["bunker"])
            bspec = load_formspec(str(vessel.form_html), bmap.form_id)
            # one bunker report per BDN datetime (all fuels lifted at that time)
            for bdt, grp in groupby(new_bdn, key=lambda r: str(r.get("BdnDateTime", ""))):
                grp = list(grp)
                stem = f"bunker_{bdt[:16].replace(':', '').replace(' ', 'T')}"
                res = _deliver(vessel, settings, "bunker", grp[0], store, bspec, bmap, dry_run,
                               stem=stem, message=f"Bunker BDN @ {bdt[:16]} ({len(grp)} fuel(s))",
                               fuel_rows=[_bunker_fuel_row(r) for r in grp], source_rows=grp)
                results.append(res)
                if res.ok:
                    st.last_bdn_time = max(st.last_bdn_time or "", bdt)

    # Alert an analyst about reports stuck incomplete past the hold window
    # (never auto-sent — they'd permanently drop the missing events).
    if stuck:
        _alert_stuck(vessel, settings, stuck, dry_run)

    # A dry run is a side-effect-free preview: do NOT advance state, so it can be
    # re-run and a later live run still sends those reports.
    if not dry_run:
        save_state(vessel_key, st)
    get_resolver().save()
    if not results:
        results.append(RunResult(True, vessel.key, "-", "-",
                                 "No new reports to send (all up to date)."))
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

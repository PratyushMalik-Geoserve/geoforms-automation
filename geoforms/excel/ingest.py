"""Orchestrate Excel ingestion: read a workbook, build/encrypt/send each new
report and bunker, dedupe via per-vessel state, hold non-tiling reports, and move
the file to excel_ingested/ on success.

Reuses codegen / emailbody / graph_mailer / state — the API path is untouched.
No source data is emailed to the analyst and no source CSV is written.
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import codegen, emailbody
from ..config import Settings, env, load_settings
from ..formspec import load_formspec
from ..state import load_state, save_state
from . import mapping as M
from . import reader as R
from .config import (INGESTED_DIR, ExcelVesselConfig, load_column_map,
                     load_fuel_aliases, vessel_for_imo)

PROGRESS_EVERY = 25


@dataclass
class IngestSummary:
    vessel: str = ""
    file: str = ""
    reports_sent: int = 0
    reports_skipped: int = 0        # already sent
    reports_held: int = 0           # tiling failure
    reports_incomplete: int = 0     # a key column (IMO/Form Id/Report Date/Voyage) is empty
    reports_fuel: int = 0           # a fuel column has no valid fuel type on this form
    reports_port: int = 0           # a port name is not in the ports master (held)
    bunkers_port: int = 0
    reports_unroutable: int = 0     # unknown Form Identifier
    reports_failed: int = 0         # send error
    bunkers_sent: int = 0
    bunkers_skipped: int = 0
    bunkers_failed: int = 0
    held_details: list[str] = field(default_factory=list)
    incomplete_details: list[str] = field(default_factory=list)
    fuel_rows: dict = field(default_factory=dict)      # fuel name -> [excel rows affected]
    fuel_reason: dict = field(default_factory=dict)    # fuel name -> what to fix
    port_rows: dict = field(default_factory=dict)      # port problem -> [excel rows affected]
    upcoming_rows: dict = field(default_factory=dict)  # unmatched upcoming port -> [excel rows] (sent)
    orphan_rows: int = 0            # rows that couldn't even be attributed to a report
    throttled: int = 0              # transient Graph retries (429/5xx) during this run
    emails_sent: int = 0            # actual Graph calls made
    send_seconds: float = 0.0       # wall time inside send_mail (pacing + HTTP + backoff)
    moved_to: str = ""
    move_error: str = ""


def _check_ports(fo: dict, location: str | None,
                 needs_port: bool) -> tuple[list[str], list[str]]:
    """Port names are upper-cased and checked against the ports master (the cached
    GeoPerform Ports table, state/ports_cache.json): an EXACT master name (or a
    UNLOCODE in the master); matched values are replaced by the master name.
    Returns (problems, notes):
      * `port` — must match; required when `needs_port` (in-port / arrival /
        departure / bunker), blank on a noon at sea is fine. A problem HOLDS the
        record.
      * upcoming `upcomingport` — never holds: a match takes the master name, an
        unmatched value is sent as-is in UPPER CASE and returned as a note; blank
        is fine (the table is optional)."""
    from ..ports import get_resolver, is_unlocode

    res = get_resolver()

    def check(value):
        # the Excel column holds a port NAME: always try it as an exact name; a
        # code-shaped value (e.g. "BRSSO") is also tried as a UNLOCODE. (Five-letter
        # names like VARNA or DAKAR are code-shaped too, so never skip the name.)
        v = str(value or "").strip().upper()
        return res.match(v if is_unlocode(v) else None, v)

    problems: list[str] = []
    val = fo.get("port")
    if str(val or "").strip():
        name, _ = check(val)
        if name:
            fo["port"] = name
        else:
            problems.append(f"Port {str(val).strip().upper()!r} is not in the ports master")
    elif needs_port:
        fo.pop("port", None)
        problems.append(f"Port is blank (required: {location or 'arrival/departure'} report)")
    notes: list[str] = []
    for row in fo.get("upcomingPorts") or []:
        up = row.get("upcomingport")
        if not str(up or "").strip():
            continue
        name, _ = check(up)
        if name:
            row["upcomingport"] = name
        else:
            row["upcomingport"] = str(up).strip().upper()
            notes.append(f"Upcoming Port {row['upcomingport']!r} is not in the ports master")
    return problems, notes


def _recipient(vessel: ExcelVesselConfig, spec) -> str:
    override = env("RECIPIENT_OVERRIDE", "")
    return override or spec.recipient_for(vessel.client_name)


def _compact(dt: datetime | None, fallback: Any) -> str:
    if dt is not None:
        return dt.strftime("%Y-%m-%dT%H%M")
    return "".join(ch for ch in str(fallback) if ch.isalnum() or ch in "-T")[:20]


def _write_artifacts(settings: Settings, vessel_key: str, stem: str,
                     recipient: str, subject: str, content, code: str,
                     fo: dict, as_html: bool) -> None:
    def _dir(sub: str) -> Path:
        d = settings.path("output_dir") / vessel_key / sub
        d.mkdir(parents=True, exist_ok=True)
        return d

    (_dir("eml") / f"{stem}.eml").write_text(
        emailbody.build_eml(recipient, subject, content, as_html=as_html), encoding="utf-8")
    (_dir("code") / f"{stem}.code.txt").write_text(code, encoding="utf-8")
    if settings.runtime.get("write_debug_json", True):
        import json
        (_dir("json") / f"{stem}.json").write_text(
            json.dumps(fo, indent=2, ensure_ascii=False), encoding="utf-8")


def _deliver(settings: Settings, vessel: ExcelVesselConfig, spec, fo: dict,
             stem: str, dry_run: bool, mailer) -> tuple[bool, str, float]:
    """Build code + artifacts and (unless dry_run) send.
    Returns (sent, recipient, seconds_spent_sending)."""
    code = codegen.encrypt_form_object(fo)
    subject = emailbody.subject_for(fo, settings.email.get("subject_prefix", "Geoserve Forms"))
    as_html = settings.email.get("body_format", "html") == "html"
    recipient = _recipient(vessel, spec)
    content = emailbody.dialog_content(spec, fo, code)
    _write_artifacts(settings, vessel.key, stem, recipient, subject, content, code, fo, as_html)
    if dry_run:
        return False, recipient, 0.0
    body = emailbody.content_to_html(content) if as_html else content
    t0 = time.monotonic()
    mailer.send_mail(to=recipient, subject=subject, body=body,
                     body_type="HTML" if as_html else "Text")
    return True, recipient, time.monotonic() - t0


def _make_mailer():
    from ..graph_mailer import GraphConfig, GraphMailer
    cfg = GraphConfig.from_env()
    missing = cfg.validate()
    if missing:
        raise RuntimeError(f"Graph not configured; missing: {', '.join(missing)}")
    return GraphMailer(cfg)


class _Progress:
    """Live counter for a long send.

    In an interactive terminal it rewrites ONE line in place, so the count ticks
    up as each form goes out. When output is redirected (a Task Scheduler log, a
    pipe) carriage returns don't render and would concatenate into one huge line,
    so there it prints a permanent line every `every` items instead.

    Any other output (HELD / FAIL / --verbose) must call close() first so it isn't
    written over the top of the in-place line.
    """

    def __init__(self, kind: str, total: int, every: int = PROGRESS_EVERY) -> None:
        self.kind, self.total, self.every = kind, total, every
        self.tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
        self.open = False

    def update(self, done: int, **counts: int) -> None:
        if self.total <= 0:
            return
        body = "  ".join(f"{k}={v}" for k, v in counts.items())
        text = f"      {self.kind:8} {done:>4}/{self.total:<4}  {body}"
        if self.tty:
            print("\r" + text.ljust(78), end="", flush=True)
            self.open = True
        elif done % self.every == 0 or done == self.total:
            print(text, flush=True)

    def close(self) -> None:
        if self.open:
            print("", flush=True)          # terminate the in-place line
            self.open = False


def _check_form_types(vessel: ExcelVesselConfig, form_html: str) -> None:
    """Fail fast if the vessel YAML's form_types / bunker_form_type name a form id
    its HTML does not carry, rather than failing every report one by one."""
    have = M.html_form_ids(form_html)
    want = dict(vessel.form_types)
    if vessel.bunker_form_type:
        want["(bunker_form_type)"] = vessel.bunker_form_type
    bad = {ident: fid for ident, fid in want.items() if fid not in have}
    if bad:
        raise RuntimeError(
            f"config/excel_vessels/{vessel.key}.yaml maps to form id(s) not in "
            f"{vessel.form_html.name}: "
            + ", ".join(f"{i!r} -> {f!r}" for i, f in bad.items())
            + f". Form ids in that HTML: {have}")


def _check_constants(vessel: ExcelVesselConfig, form_ids) -> None:
    """Fail fast if a select-field constant in the vessel YAML is not one of that
    field's options on a form that carries it (it would render blank)."""
    bad = []
    for fid in dict.fromkeys(form_ids):
        spec = load_formspec(str(vessel.form_html), fid)
        for fld, val in vessel.constants.items():
            fs = spec.fields.get(fld)
            if fs is not None and fs.is_select and M.match_option(val, fs.options) is None:
                bad.append(f"{fld}={val!r} on {fid} (options: {fs.options})")
    if bad:
        raise RuntimeError(f"config/excel_vessels/{vessel.key}.yaml constants are not "
                           f"form options: " + "; ".join(bad))


def run_file(path: Path, *, send: bool, settings: Settings | None = None,
             verbose: bool = False) -> IngestSummary:
    settings = settings or load_settings()
    dry_run = not send
    colmap = load_column_map()
    aliases = load_fuel_aliases()

    wb = R.read_workbook(path, colmap)       # handle is closed before returning
    summ = IngestSummary(file=path.name)
    vessel = vessel_for_imo(wb.imo) if wb.imo else None
    if vessel is None:
        raise RuntimeError(f"No vessel config matches IMO {wb.imo!r} "
                           f"(add config/excel_vessels/<key>.yaml). File: {path.name}")
    summ.vessel = vessel.key

    # Resolve every fuel name in this workbook against THIS vessel's form once.
    form_html = vessel.form_html.read_text(encoding="utf-8", errors="replace")
    _check_form_types(vessel, form_html)
    _check_constants(vessel, vessel.form_types.values())
    fuel_res = M.resolve_workbook_fuels(
        wb.layout, {str(b.fuel_grade).strip() for b in wb.bunkers}, vessel, aliases, form_html)

    st = load_state(vessel.key)
    sent = set(st.sent_ids)
    mailer = _make_mailer() if send else None

    # order reports chronologically so 'previous report' is well-defined
    reports = sorted(wb.reports, key=lambda r: (M.parse_excel_dt(r.report_dt_raw)
                                                or datetime.max, str(r.report_dt_raw)))
    _spec_cache: dict[str, Any] = {}

    def spec_for(form_id: str):
        if form_id not in _spec_cache:
            _spec_cache[form_id] = load_formspec(str(vessel.form_html), form_id)
        return _spec_cache[form_id]

    print(f"\n  {vessel.key}  [{path.name}]  IMO {wb.imo}", flush=True)

    # Rows that carry no IMO / Report Date/Time at all can't belong to any report.
    for issue in wb.orphan_issues:
        summ.orphan_rows += 1
        detail = issue.describe()
        summ.incomplete_details.append(detail)
        print(f"    [INCOMPLETE] {detail}", flush=True)

    # Classify up front so the run can report what it is about to do.
    todo: list[tuple[int, R.ReportGroup, tuple[str, str]]] = []
    for i, report in enumerate(reports):
        # Already-delivered reports are skipped silently first, so INCOMPLETE only
        # ever lists rows that are actually blocking a pending send.
        if report.key in sent:
            summ.reports_skipped += 1
            continue
        # A report with ANY row missing a key column is never sent: the analyst
        # must fix the sheet. Report every offending Excel row so it can be found.
        if report.issues:
            summ.reports_incomplete += 1
            for issue in report.issues:
                detail = issue.describe()
                summ.incomplete_details.append(detail)
                print(f"    [INCOMPLETE] {detail}", flush=True)
            continue
        route = M.route_report(report.form_identifier, vessel)
        if route is None:
            summ.reports_unroutable += 1
            print(f"    [SKIP  ] Excel row {report.main_row_no}: unknown Form Identifier "
                  f"{report.form_identifier!r} (not in form_types of "
                  f"config/excel_vessels/{vessel.key}.yaml)", flush=True)
            continue
        todo.append((i, report, route))
    new_bunkers = [b for b in wb.bunkers if b.key not in sent]
    summ.bunkers_skipped = len(wb.bunkers) - len(new_bunkers)

    print(f"    {'SENDING' if send else 'BUILDING (dry-run)'}: "
          f"{len(todo)} report(s) + {len(new_bunkers)} bunker(s)   "
          f"(already sent: {summ.reports_skipped} reports, {summ.bunkers_skipped} bunkers"
          + (f"; INCOMPLETE: {summ.reports_incomplete}" if summ.reports_incomplete else "")
          + (f"; unroutable: {summ.reports_unroutable}" if summ.reports_unroutable else "")
          + ")", flush=True)

    # Graph is rate-limited to one send every GRAPH_SEND_MIN_INTERVAL_S (default 2s),
    # so a large batch takes a while — say so up front.
    n_send = len(todo) + len(new_bunkers)
    if send and n_send:
        interval = float(env("GRAPH_SEND_MIN_INTERVAL_S", "2.0") or 2.0)
        print(f"    pacing {interval:g}s between emails -> ~{n_send * interval / 60.0:.1f} "
              f"min minimum for {n_send} email(s)", flush=True)

    prog = _Progress("reports", len(todo))
    for n, (i, report, (form_id, rkey)) in enumerate(todo, 1):
        spec = spec_for(form_id)
        fo, location, bad_fuel = M.build_report_form_object(spec, vessel, report, colmap,
                                                            aliases, wb.layout, fuel_res)
        if bad_fuel:
            summ.reports_fuel += 1
            for g in sorted(bad_fuel):
                first = g not in summ.fuel_rows
                summ.fuel_rows.setdefault(g, []).append(report.main_row_no)
                summ.fuel_reason[g] = fuel_res[g].describe(vessel.form_html.name)
                if first:          # alert once per fuel column, not once per report
                    prog.close()
                    print(f"    [FUEL  ] {summ.fuel_reason[g]}  -- affected reports NOT SENT",
                          flush=True)
            continue

        # port gate: the report's port must be in the ports master (an unmatched
        # Upcoming Port is only noted — the report is still sent)
        port_problems, port_notes = _check_ports(fo, location, needs_port=(location != "At Sea"))
        if port_problems:
            summ.reports_port += 1
            prog.close()
            for pr in port_problems:
                if pr not in summ.port_rows:      # alert once per problem, rows in summary
                    print(f"    [PORT ] {pr} (first: Excel row {report.main_row_no}, "
                          f"{rkey} @ {report.report_dt_raw}) -- affected records HELD", flush=True)
                summ.port_rows.setdefault(pr, []).append(report.main_row_no)
            continue
        for nt in port_notes:
            if nt not in summ.upcoming_rows:
                prog.close()
                print(f"    [NOTE ] {nt} (first: Excel row {report.main_row_no}) -- sent as-is",
                      flush=True)
            summ.upcoming_rows.setdefault(nt, []).append(report.main_row_no)

        # hold gate: Departure and Noon-In-Port must have events tiling the period
        if rkey == "departure" or (rkey == "noon" and location == "In Port"):
            prev_dt = reports[i - 1].report_dt_raw if i > 0 else None
            ok, why = M.check_tiling(report, prev_dt, wb.layout, colmap)
            if not ok:
                summ.reports_held += 1
                detail = f"{rkey} @ {report.report_dt_raw}: {why}"
                summ.held_details.append(detail)
                prog.close()
                print(f"    [HELD ] {detail}", flush=True)
                continue

        rt = M.parse_excel_dt(report.report_dt_raw)
        stem = f"{rkey}_{_compact(rt, report.report_dt_raw)}"
        try:
            was_sent, recipient, secs = _deliver(settings, vessel, spec, fo, stem,
                                                 dry_run, mailer)
        except Exception as e:
            summ.reports_failed += 1
            prog.close()
            print(f"    [FAIL ] {stem}: {e}", flush=True)
            continue
        summ.reports_sent += 1              # built (dry-run) or SENT
        if was_sent:                        # real send: record + persist incrementally
            summ.emails_sent += 1
            summ.send_seconds += secs
            sent.add(report.key)
            st.sent_ids.append(report.key)
            save_state(vessel.key, st)
        if verbose:
            prog.close()
            print(f"    [{'SENT ' if was_sent else 'BUILT'}] {stem}"
                  + (f" -> {recipient}" if was_sent else ""), flush=True)
        else:
            prog.update(n, ok=summ.reports_sent, held=summ.reports_held,
                        failed=summ.reports_failed)
    prog.close()

    # The bunker form id differs between form builds: the vessel YAML's
    # bunker_form_type if set, else the first known build this form carries.
    bunker_spec = None
    for _fid in ([vessel.bunker_form_type] if vessel.bunker_form_type else M.BUNKER_FORM_IDS):
        try:
            bunker_spec = spec_for(_fid)
            break
        except ValueError:
            continue
    if new_bunkers and bunker_spec is None:
        print(f"    [SKIP  ] {len(new_bunkers)} bunker(s): this vessel's form has none of "
              f"{list(M.BUNKER_FORM_IDS)}", flush=True)
        new_bunkers = []

    prog = _Progress("bunkers", len(new_bunkers))
    for n, bunker in enumerate(new_bunkers, 1):
        spec = bunker_spec
        fo, bres = M.build_bunker_form_object(spec, vessel, bunker, aliases, fuel_res)
        if not bres.ok:
            summ.reports_fuel += 1
            g = f"{bres.source} (bunker sheet)"
            first = g not in summ.fuel_rows
            summ.fuel_rows.setdefault(g, []).append(bunker.excel_row)
            summ.fuel_reason[g] = bres.describe(vessel.form_html.name)
            if first:
                prog.close()
                print(f"    [FUEL  ] {summ.fuel_reason[g]}  -- affected bunkers NOT SENT",
                      flush=True)
            continue
        port_problems, _ = _check_ports(fo, None, needs_port=True)
        if port_problems:
            summ.bunkers_port += 1
            prog.close()
            for pr in port_problems:
                key = f"(bunker sheet) {pr}"
                if key not in summ.port_rows:
                    print(f"    [PORT ] {key} (first: row {bunker.excel_row}, "
                          f"{bunker.delivery_dt_raw}) -- affected bunkers HELD", flush=True)
                summ.port_rows.setdefault(key, []).append(bunker.excel_row)
            continue
        bdt = M.parse_excel_dt(bunker.delivery_dt_raw)
        grade = str(bunker.fuel_grade or "fuel").replace(" ", "")
        stem = f"bunker_{_compact(bdt, bunker.delivery_dt_raw)}_{grade}"
        try:
            was_sent, recipient, secs = _deliver(settings, vessel, spec, fo, stem,
                                                 dry_run, mailer)
        except Exception as e:
            summ.bunkers_failed += 1
            prog.close()
            print(f"    [FAIL ] {stem}: {e}", flush=True)
            continue
        summ.bunkers_sent += 1
        if was_sent:
            summ.emails_sent += 1
            summ.send_seconds += secs
            sent.add(bunker.key)
            st.sent_ids.append(bunker.key)
            save_state(vessel.key, st)
        if verbose:
            prog.close()
            print(f"    [{'SENT ' if was_sent else 'BUILT'}] {stem}", flush=True)
        else:
            prog.update(n, ok=summ.bunkers_sent, failed=summ.bunkers_failed)
    prog.close()

    if send:
        try:
            from ..graph_mailer import GraphMailer
            summ.throttled = GraphMailer.throttled
        except Exception:
            pass
        save_state(vessel.key, st)
        # Move the ingested file aside. NEVER fatal: the sends already happened and
        # are recorded, so a locked/undeletable file must not hide the summary.
        # A port hold is fixed in the ports master, not the workbook: keep the file in
        # excel_new/ so a re-run after the master update sends the held records
        # (already-sent ones are skipped).
        if summ.reports_failed == 0 and summ.bunkers_failed == 0                 and summ.reports_port == 0 and summ.bunkers_port == 0:
            try:
                summ.moved_to = _move_file(path)
            except OSError as e:
                summ.move_error = str(e)

    _print_summary(summ, dry_run)
    return summ


def _move_file(path: Path) -> str:
    INGESTED_DIR.mkdir(parents=True, exist_ok=True)
    dest = INGESTED_DIR / path.name
    if dest.exists():
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = INGESTED_DIR / f"{path.stem}__{ts}{path.suffix}"
    try:
        os.replace(str(path), str(dest))     # atomic; never leaves a duplicate behind
    except OSError:
        shutil.move(str(path), str(dest))    # cross-volume fallback
    return str(dest)


def _print_summary(s: IngestSummary, dry_run: bool) -> None:
    verb = "built (dry-run)" if dry_run else "SENT"
    print(f"    {'-'*62}")
    print(f"    reports  => {verb} {s.reports_sent:<4} | already {s.reports_skipped:<4} "
          f"| HELD {s.reports_held:<3} | INCOMPLETE {s.reports_incomplete:<3} "
          f"| FUEL {s.reports_fuel:<3} | PORT {s.reports_port:<3} "
          f"| unroutable {s.reports_unroutable:<3} | failed {s.reports_failed}")
    print(f"    bunkers  => {verb} {s.bunkers_sent:<4} | already {s.bunkers_skipped:<4} "
          f"| PORT {s.bunkers_port:<3} | failed {s.bunkers_failed}")
    if s.emails_sent:
        interval = float(env("GRAPH_SEND_MIN_INTERVAL_S", "2.0") or 2.0)
        avg = s.send_seconds / s.emails_sent
        paced = s.emails_sent * interval
        print(f"    timing   => {s.emails_sent} email(s) in {s.send_seconds / 60:.1f} min "
              f"(avg {avg:.2f}s each)")
        print(f"                of which pacing ~{paced / 60:.1f} min at "
              f"GRAPH_SEND_MIN_INTERVAL_S={interval:g}s; the rest is Graph "
              f"round-trip{' + retry backoff' if s.throttled else ''}")
    if s.throttled:
        print(f"    throttled retries (Graph 429/5xx, auto-retried): {s.throttled}"
              f"  <- Graph is rate-limiting; a LOWER interval will not go faster")
    if s.incomplete_details:
        n = len(s.incomplete_details)
        print(f"    INCOMPLETE — {n} row(s) missing a mandatory key column "
              f"(IMO / Form Identifier / Report Date/Time / Voyage No).")
        print(f"    NOT SENT. Open the 'Vessel Report Template' sheet, fix these rows, "
              f"then re-ingest:")
        for d in s.incomplete_details:
            print(f"        - {d}")
        if s.orphan_rows:
            print(f"      ({s.orphan_rows} of these carry no IMO/Report Date/Time at all, "
                  f"so they belong to no report.)")
    if s.fuel_rows:
        print(f"    FUEL MISMATCH — {s.reports_fuel} record(s) NOT SENT, "
              f"{len(s.fuel_rows)} fuel column(s) affected:")
        for name, rows in s.fuel_rows.items():
            shown = ", ".join(str(r) for r in rows[:8]) + (" ..." if len(rows) > 8 else "")
            print(f"        - {s.fuel_reason[name]}")
            print(f"          affects {len(rows)} record(s); Excel rows: {shown}")
        print( "      TO FIX, either:")
        print( "        (a) correct the fuel column name in the Excel so it maps to a type the")
        print( "            form offers, or")
        print( "        (b) add that vessel's actual form fuel type to the matching group's")
        print( "            form_types in mappings/excel/fuel_aliases.yaml, or")
        print( "        (c) if this fuel really is a manual-entry biofuel, remove its name from")
        print( "            the alias table so it passes through verbatim.")
        print( "      Re-run the dry run until FUEL is 0 before sending.")
    if s.port_rows:
        n = s.reports_port + s.bunkers_port
        print(f"    PORT NOT IN PORTS MASTER - {n} record(s) HELD (not sent):")
        for prob, rows in s.port_rows.items():
            shown = ", ".join(str(r) for r in rows[:10]) + (" ..." if len(rows) > 10 else "")
            print(f"        - {prob}: {len(rows)} record(s); Excel rows: {shown}")
        print( "      TO FIX: add the port (exact name, and its UNLOCODE) to the ports master,")
        print( "      run `python -m geoforms ports --refresh`, then re-ingest this file (it")
        print( "      stays in excel_new/; already-sent records are skipped). Or correct the")
        print( "      port name in the Excel to the master's exact name.")
    if s.upcoming_rows:
        print("    UPCOMING PORT not in the ports master (reports SENT, value as-is in upper case):")
        for nt, rows in s.upcoming_rows.items():
            shown = ", ".join(str(r) for r in rows[:10]) + (" ..." if len(rows) > 10 else "")
            print(f"        - {nt}: {len(rows)} report(s); Excel rows: {shown}")
    if s.held_details:
        print("    HELD (events don't tile — fix & re-ingest):")
        for d in s.held_details:
            print(f"        - {d}")
    if s.moved_to:
        print(f"    moved -> {s.moved_to}")
    if s.move_error:
        print(f"    NOTE: all sends above SUCCEEDED and are recorded in state, but the "
              f"file could not be moved to excel_ingested/: {s.move_error}")
        print("          Move/delete it by hand; re-running is safe (already-sent is skipped).")
    print("", flush=True)


def run_all(*, send: bool, settings: Settings | None = None,
            verbose: bool = False) -> list[IngestSummary]:
    from .config import INBOX_DIR
    files = sorted(INBOX_DIR.glob("*.xlsx")) if INBOX_DIR.exists() else []
    files = [f for f in files if not f.name.startswith("~$")]
    if not files:
        print(f"No .xlsx files in {INBOX_DIR}")
        return []
    out = []
    for f in files:
        try:
            out.append(run_file(f, send=send, settings=settings, verbose=verbose))
        except Exception as e:
            print(f"\n  [FILE ERROR] {f.name}: {e}", flush=True)
    return out

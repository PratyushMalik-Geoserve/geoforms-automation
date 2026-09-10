"""Command-line entry point.

    python -m geoforms run   --vessel eagle_passos --report noon --dry-run
    python -m geoforms run   --vessel all --report all --send
    python -m geoforms fetch --vessel eagle_passos --date 2026-07-14
    python -m geoforms list
    python -m geoforms decode "<code or path to .code.txt / .eml>"
"""
from __future__ import annotations

import argparse
import sys

from .config import list_vessels, load_dotenv, load_settings, load_vessel
from .pipeline import REPORT_MAPPINGS, print_result, run_report


def _reports_for(vessel_key: str, requested: str) -> list[str]:
    if requested != "all":
        return [requested]
    v = load_vessel(vessel_key)
    enabled = list(v.reports.keys()) if v.reports else list(REPORT_MAPPINGS)
    return [r for r in enabled if r in REPORT_MAPPINGS]


def _vessels_for(requested: str) -> list[str]:
    return list_vessels() if requested == "all" else [requested]


def cmd_run(args) -> int:
    settings = load_settings()
    dry_run = None
    if args.send:
        dry_run = False
    elif args.dry_run:
        dry_run = True

    failures = 0
    any_run = False
    for vkey in _vessels_for(args.vessel):
        for report in _reports_for(vkey, args.report):
            any_run = True
            try:
                r = run_report(
                    vkey, report, args.date,
                    do_fetch=args.fetch, fresh=args.fresh,
                    dry_run=dry_run, settings=settings,
                )
                print_result(r)
                if not r.ok:
                    failures += 1
            except Exception as e:
                print(f"\n[FAIL] {vkey} / {report}: {e}")
                if args.debug:
                    raise
                failures += 1
    if not any_run:
        print("Nothing to run.")
        return 1
    return 1 if failures else 0


def cmd_poll(args) -> int:
    """Process EVERY new report since the last run (the trigger entry point).
    Handles multiple reports/events arriving in one update; persists a watermark."""
    from .pipeline import print_grand_total, run_new_reports

    settings = load_settings()
    dry_run = False if args.send else (True if args.dry_run else None)
    verbose = getattr(args, "verbose", False)
    vessels = _vessels_for(args.vessel)

    # Ports: refresh the whole cached ports table from the DB ONCE up front when
    # --fetch-ports is given (like --fetch --fresh for the API data); otherwise the
    # existing state/ports_cache.json is used for the whole run.
    if getattr(args, "fetch_ports", False):
        from .ports import get_resolver
        n = get_resolver().load_all()
        print(f"[ports] refreshed {n} ports into the cache" if n else
              "[ports] ports DB unavailable/skipped — using the existing cache", flush=True)

    totals: dict = {}
    failures = 0
    for i, vkey in enumerate(vessels, 1):
        print(f"\n[{i}/{len(vessels)}] {vkey} ...", flush=True)
        try:
            results = run_new_reports(
                vkey, do_fetch=args.fetch, fresh=args.fresh, dry_run=dry_run,
                settings=settings, backfill_hours=args.backfill_hours, limit=args.limit,
                since=args.since, until=args.until, verbose=verbose, totals=totals,
            )
            for r in results:
                if r.stuck or not r.ok:
                    failures += 1
                if not verbose:
                    # Compact output: a line per HELD/STUCK report (with date/time —
                    # these need attention) and per send error / structural notice.
                    # Sent/completed reports do NOT print a line each (only the counts
                    # in the per-vessel + grand-total summary); use --verbose for those.
                    if not r.ok:
                        print(f"    [FAIL ] {r.target}: {r.message}", flush=True)
                    elif r.stuck:
                        print(f"    [STUCK] {r.message}", flush=True)
                    elif r.held:
                        print(f"    [HELD ] {r.message}", flush=True)
                    elif r.report == "-":
                        print(f"    {r.message}", flush=True)
        except Exception as e:
            print(f"\n[FAIL] {vkey}: {e}", flush=True)
            if args.debug:
                raise
            failures += 1
    print_grand_total(totals, bool(dry_run))
    return 1 if failures else 0


def cmd_fetch(args) -> int:
    from datetime import date

    from .fetch import fetch_vessel_data
    from .selection import resolve_target_date
    from .transforms import _parse_dt

    settings = load_settings()
    end_arg = args.until or args.date
    end = resolve_target_date(end_arg, settings) if end_arg else date.today()
    start = None
    if args.since:
        sd = _parse_dt(args.since)
        start = sd.date() if sd else None
    rc = 0
    for vkey in _vessels_for(args.vessel):
        try:
            written = fetch_vessel_data(load_vessel(vkey), settings, end=end, start=start, fresh=args.fresh)
            print(f"[fetch] {vkey}: {len(written)} table(s) -> {settings.path('data_dir')/vkey}")
        except Exception as e:
            print(f"[fetch] {vkey}: ERROR {e}")
            if args.debug:
                raise
            rc = 1
    return rc


def cmd_list(_args) -> int:
    vessels = list_vessels()
    if not vessels:
        print("No vessels configured. Add config/vessels/<key>.yaml.")
        return 1
    print("Configured vessels:")
    for vkey in vessels:
        v = load_vessel(vkey)
        reports = ", ".join(v.reports.keys()) if v.reports else "(none)"
        print(f"  {vkey:16} ShipId={v.ship_id:<5} IMO={v.imo:<10} reports: {reports}")
    print(f"\nAvailable report types: {', '.join(REPORT_MAPPINGS)}")
    return 0


def cmd_explain(args) -> int:
    """Print a field-by-field trace of the mapping for one report/date, so you
    can eyeball that each transform produced the right value."""
    from .config import load_settings, load_vessel
    from .datastore import Datastore
    from .formobject import trace_fields
    from .formspec import load_formspec
    from .mapping import load_mapping
    from .pipeline import REPORT_MAPPINGS
    from .selection import resolve_target_date, select_report_row

    settings = load_settings()
    vessel = load_vessel(args.vessel)
    report = args.report.lower()
    if report not in REPORT_MAPPINGS:
        print(f"Unknown report '{report}'. Choose from {list(REPORT_MAPPINGS)}.")
        return 1
    store = Datastore.load(settings.path("data_dir") / vessel.key)
    mapping = load_mapping(REPORT_MAPPINGS[report])
    spec = load_formspec(str(vessel.form_html), mapping.form_id)
    target = resolve_target_date(args.date, settings)
    sel = select_report_row(store, mapping, vessel, settings, target)
    print(f"\n{vessel.key} / {report} / {target.isoformat()} - {sel.reason}\n")
    if sel.row is None:
        return 1

    def clip(v, n):
        s = "" if v is None else str(v)
        return s if len(s) <= n else s[: n - 2] + ".."

    rows = trace_fields(spec, mapping, sel.row, store, vessel)
    hdr = f"{'FORM FIELD':<34}{'SOURCE COLUMN(S)':<34}{'RAW':<20}{'->':<3}{'FINAL VALUE':<26}{'!':<2}"
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        flag = "?" if r["verify"] else ""
        raw = r["raw"]
        raw = "[" + ", ".join(clip(x, 8) for x in raw) + "]" if isinstance(raw, list) else clip(raw, 18)
        val = clip(r["value"], 24)
        if r["snapped_from"] is not None:
            val = f"{clip(r['value'],16)} (snap<-{clip(r['snapped_from'],6)})"
        print(f"{clip(r['field'],33):<34}{clip(r['source'],33):<34}{raw:<20}{'->':<3}{val:<26}{flag:<2}")
    nverify = sum(1 for r in rows if r["verify"])
    print(f"\n{len(rows)} mapped fields, {nverify} flagged '?' = verify. "
          f"Tables and metadata are added on top of these (see the .json output).")
    return 0


def cmd_decode(args) -> int:
    import json
    from pathlib import Path

    from . import codegen

    text = args.code
    p = Path(text)
    if p.exists():
        text = p.read_text(encoding="utf-8")
    code = codegen.extract_code_from_text(text)
    if not code:
        print("No code found.")
        return 1
    try:
        obj = codegen.decrypt_form_object(code)
    except Exception as e:
        print(f"Decrypt failed: {e}")
        return 1
    print(json.dumps(obj, indent=2, ensure_ascii=False))
    return 0


def cmd_ingest(args) -> int:
    """Fill + send forms from a filled-in Excel workbook (standalone path).
    Default is a dry run; pass --send to email. One vessel per file."""
    from pathlib import Path

    from .excel.ingest import run_all, run_file

    settings = load_settings()
    send = bool(args.send)          # default: dry-run
    verbose = getattr(args, "verbose", False)
    try:
        if args.all:
            summaries = run_all(send=send, settings=settings, verbose=verbose)
        else:
            summaries = [run_file(Path(args.file), send=send, settings=settings,
                                  verbose=verbose)]
    except Exception as e:
        print(f"[FAIL] {e}", flush=True)
        if args.debug:
            raise
        return 1

    if len(summaries) > 1:
        rs = sum(s.reports_sent for s in summaries)
        bs = sum(s.bunkers_sent for s in summaries)
        held = sum(s.reports_held for s in summaries)
        inc = sum(s.reports_incomplete for s in summaries)
        print(f"\n{'='*56}\n GRAND TOTAL over {len(summaries)} file(s)"
              f"{'  (DRY-RUN)' if not send else ''}\n{'='*56}")
        print(f"   reports {'sent' if send else 'built'}: {rs}   bunkers: {bs}"
              f"   HELD: {held}   INCOMPLETE: {inc}")
        print("=" * 56, flush=True)
    failed = sum(s.reports_failed + s.bunkers_failed for s in summaries)
    return 1 if failed else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="geoforms", description="GeoForms noon-report automation.")
    p.add_argument("--debug", action="store_true", help="re-raise exceptions with traceback")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="fetch/build/send a report")
    r.add_argument("--vessel", required=True, help="vessel key, or 'all'")
    r.add_argument("--report", default="noon",
                   help="noon|arrival|departure|bunker|all (default: noon)")
    r.add_argument("--date", help="YYYY-MM-DD | today | yesterday (default: settings)")
    r.add_argument("--fetch", action="store_true", help="fetch fresh data first")
    r.add_argument("--fresh", action="store_true", help="with --fetch, re-download (ignore cached CSVs)")
    g = r.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="build + write .eml, do NOT send")
    g.add_argument("--send", action="store_true", help="send via Microsoft Graph")
    r.set_defaults(func=cmd_run)

    po = sub.add_parser("poll", help="process ALL new reports since the last run (trigger entry point)")
    po.add_argument("--vessel", required=True, help="vessel key, or 'all'")
    po.add_argument("--fetch", action="store_true", help="fetch fresh data first")
    po.add_argument("--fresh", action="store_true", help="with --fetch, re-download")
    po.add_argument("--fetch-ports", action="store_true",
                    help="refresh the whole ports table from the SQL Server into "
                    "state/ports_cache.json once before the run (like --fetch/--fresh "
                    "for API data); otherwise the cached table is reused. Needs "
                    "GEOFORMS_SKIP_PORT_DB unset and a whitelisted host.")
    po.add_argument("--backfill-hours", type=float, default=24.0,
                    help="first run: how far back to process (default 24h)")
    po.add_argument("--since", help="MANUAL BACKFILL: process reports whose LOCAL date "
                    ">= this (YYYY-MM-DD), ignoring the watermark. With --fetch, also "
                    "sets the fetch window start (minus a completeness buffer).")
    po.add_argument("--until", help="MANUAL BACKFILL upper bound: process reports whose "
                    "LOCAL date <= this (YYYY-MM-DD). With --fetch, caps the fetch window "
                    "at until+buffer so a bounded backfill (e.g. December) does not pull "
                    "everything up to today.")
    po.add_argument("--limit", type=int, help="max performance reports this run "
                    "(0 = none, i.e. bunker reports only). Does not limit bunkers.")
    po.add_argument("--verbose", "-v", action="store_true",
                    help="print full per-report detail; default shows a compact live "
                    "progress line + per-vessel and grand-total summaries")
    g2 = po.add_mutually_exclusive_group()
    g2.add_argument("--dry-run", action="store_true")
    g2.add_argument("--send", action="store_true")
    po.set_defaults(func=cmd_poll)

    f = sub.add_parser("fetch", help="fetch data only")
    f.add_argument("--vessel", required=True, help="vessel key, or 'all'")
    f.add_argument("--date", help="window END date (default: today); alias of --until")
    f.add_argument("--since", help="window START date (YYYY-MM-DD) for a bounded range fetch")
    f.add_argument("--until", help="window END date (YYYY-MM-DD); overrides --date")
    f.add_argument("--fresh", action="store_true", help="re-download (ignore cached CSVs)")
    f.set_defaults(func=cmd_fetch)

    l = sub.add_parser("list", help="list configured vessels")
    l.set_defaults(func=cmd_list)

    e = sub.add_parser("explain", help="show the field-by-field mapping trace for a report/date")
    e.add_argument("--vessel", required=True)
    e.add_argument("--report", default="noon", help="noon|arrival|departure|bunker")
    e.add_argument("--date", help="YYYY-MM-DD | today | yesterday")
    e.set_defaults(func=cmd_explain)

    d = sub.add_parser("decode", help="decrypt a code (string, .code.txt, or .eml) to JSON")
    d.add_argument("code", help="the code, or a path to a file containing it")
    d.set_defaults(func=cmd_decode)

    ing = sub.add_parser("ingest",
                         help="fill+send forms from a filled-in Excel workbook (standalone path)")
    src = ing.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", help="path to one .xlsx workbook (one vessel per file)")
    src.add_argument("--all", action="store_true", help="process every .xlsx in excel_new/")
    ing.add_argument("--verbose", "-v", action="store_true",
                     help="print a line per report/bunker instead of periodic progress")
    g3 = ing.add_mutually_exclusive_group()
    g3.add_argument("--dry-run", action="store_true", help="build + write .eml, do NOT send (default)")
    g3.add_argument("--send", action="store_true", help="send via Microsoft Graph")
    ing.set_defaults(func=cmd_ingest)
    return p


def main(argv: list[str] | None = None) -> int:
    # Windows consoles default to cp1252 and choke on glyphs like — / …
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

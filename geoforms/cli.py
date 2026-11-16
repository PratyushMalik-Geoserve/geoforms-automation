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
from pathlib import Path

from .config import list_vessels, load_dotenv, load_settings, load_vessel
from .pipeline import REPORT_MAPPINGS, print_result, run_report


def _reports_for(vessel_key: str, requested: str) -> list[str]:
    if requested != "all":
        return [requested]
    v = load_vessel(vessel_key)
    enabled = list(v.reports.keys()) if v.reports else list(REPORT_MAPPINGS)
    return [r for r in enabled if r in REPORT_MAPPINGS]


def _vessels_for(requested: str) -> list[str]:
    """'all', one vessel key, or a comma-separated list of keys
    (e.g. "eagle_halifax,eagle_hanover"). Every key is checked up front, so a typo
    stops the run before anything is fetched or sent."""
    known = list_vessels()
    if requested.strip().lower() == "all":
        return known
    keys = list(dict.fromkeys(k.strip() for k in requested.split(",") if k.strip()))
    unknown = [k for k in keys if k not in known]
    if not keys or unknown:
        raise SystemExit(f"Unknown vessel key(s): {', '.join(unknown) or '(none given)'}. "
                         f"Known: {', '.join(known)}")
    return keys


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

    # Several vessels + --fetch: download each table ONCE for the whole fleet and
    # split it into every vessel's data folder (fetch_fleet_data), then process the
    # vessels from those folders. If the fleet fetch fails NOTHING is processed or
    # sent and every folder is left as it was (sending from stale data is what this
    # avoids). A single-vessel run keeps its own per-vessel fetch (same code path).
    per_vessel_fetch = args.fetch
    if args.fetch and len(vessels) > 1:
        from .fetch import fetch_fleet_data
        from .pipeline import poll_fetch_window

        start, end = poll_fetch_window(settings, args.since, args.until)
        try:
            fetch_fleet_data([load_vessel(v) for v in vessels], settings, end=end,
                             start=start, fresh=True, quiet=not verbose)
        except Exception as e:
            print(f"\n[FAIL] fleet fetch: {e}\n       No vessel was processed or sent; "
                  f"data folders are unchanged. Re-run when the API is reachable.", flush=True)
            if args.debug:
                raise
            return 1
        per_vessel_fetch = False

    totals: dict = {}
    failures = 0
    for i, vkey in enumerate(vessels, 1):
        print(f"\n[{i}/{len(vessels)}] {vkey} ...", flush=True)
        try:
            results = run_new_reports(
                vkey, do_fetch=per_vessel_fetch, fresh=args.fresh, dry_run=dry_run,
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
    if totals.get("ports_to_add"):
        from .portcheck import print_ports_to_add, write_port_review, write_ports_to_add
        out = settings.path("output_dir")
        try:
            print_ports_to_add(*write_ports_to_add(totals["ports_to_add"], out))
            path, n = write_port_review(totals["ports_to_add"], out)
            print(f"\n PORT REVIEW: {n} finished call(s) / bunkering(s) held for their port -> {path}\n"
                  f"   fill Decision (accept / reject, or a master name in Use port), then run\n"
                  f"   python -m geoforms ports --apply-review \"{path}\"", flush=True)
        except PermissionError as e:
            print(f"\n[WARN] could not write the ports CSVs (open in Excel?): {e}", flush=True)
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
    vkeys = _vessels_for(args.vessel)
    if len(vkeys) > 1:
        from .fetch import fetch_fleet_data
        try:
            out = fetch_fleet_data([load_vessel(v) for v in vkeys], settings, end=end,
                                   start=start, fresh=args.fresh)
        except Exception as e:
            print(f"[fetch] ERROR (no vessel folder changed): {e}")
            if args.debug:
                raise
            return 1
        for vkey in vkeys:
            print(f"[fetch] {vkey}: {len(out[vkey])} table(s) -> {settings.path('data_dir')/vkey}")
        return 0
    rc = 0
    for vkey in vkeys:
        try:
            written = fetch_vessel_data(load_vessel(vkey), settings, end=end, start=start, fresh=args.fresh)
            print(f"[fetch] {vkey}: {len(written)} table(s) -> {settings.path('data_dir')/vkey}")
        except Exception as e:
            print(f"[fetch] {vkey}: ERROR {e}")
            if args.debug:
                raise
            rc = 1
    return rc


def cmd_ports(args) -> int:
    from .ports import PortsDBError, get_resolver

    if not (args.refresh or args.missing or args.seed_locks or args.apply_review):
        print("Nothing to do: pass --refresh, --missing, --seed-locks and/or --apply-review.")
        return 1
    res = get_resolver()
    if args.refresh:
        try:
            n = res.refresh()
        except PortsDBError as e:
            print(f"[ports] REFRESH FAILED (cache unchanged): {e}")
            return 1
        print(f"[ports] refreshed {res.cache_path}: {n['rows']} live ports, {n['names']} names, "
              f"{n['codes']} UNLOCODEs ({n['no_code']} ports have no UNLOCODE), "
              f"{n['positions']} with a position; "
              f"previous cache kept as {res.cache_path.name}.bak")
    if args.missing:
        from .portcheck import action_for, default_report_path, find_missing, write_report

        settings = load_settings()
        print(f"[ports] master: {len(res.names)} names, {len(res.by_code)} UNLOCODEs "
              f"(refreshed {res.meta.get('refreshed') or 'unknown'})")
        missing = find_missing(_vessels_for(args.vessel), settings.path("data_dir"), history=args.history)
        path = write_report(missing, default_report_path(settings.path("output_dir")), res)
        print(f"[ports] {len(missing)} port(s) not in the master "
              f"({sum(m.in_current_window for m in missing)} block current reports) -> {path}")
        for m in missing:
            print(f"  {'NOW' if m.in_current_window else '   '} {m.unlocode or '-':6s} "
                  f"{(m.name or m.api_name or '(no name in API data)'):38s} "
                  f"{','.join(sorted(v.replace('eagle_', '') for v in m.vessels)):24s} "
                  f"{m.reports:3d}x  -> {action_for(m, res)}")
    if args.seed_locks:
        from .pipeline import seed_port_call_locks

        print(f"[ports] seed port-call locks from the sent forms "
              f"({'WRITING state' if args.write else 'preview - pass --write to save'})")
        for vkey in _vessels_for(args.vessel):
            for c in seed_port_call_locks(vkey, write=args.write):
                port = c["port"] or "NOT LOCKED - no sent form JSON in output/"
                clash = f"  [sent forms disagree: {' | '.join(c['ports'])}]" if len(c["ports"]) > 1 else ""
                print(f"  {vkey:16} call {c['call']} (arrival {c['arrival']}): "
                      f"{c['sent_forms']} sent form(s) -> {port}{clash}; "
                      f"unsent: {', '.join(c['unsent'])}")
    if args.apply_review:
        from .portcheck import apply_port_review

        counts, errors = apply_port_review(Path(args.apply_review), res, vessels=set(list_vessels()))
        if errors:
            print(f"[ports] review NOT applied - fix these rows in {args.apply_review} and re-run:")
            for e in errors:
                print(f"  {e}")
            return 1
        if not counts:
            print("[ports] no decisions in the review (Decision / Use port all blank)")
        for vkey, c in sorted(counts.items()):
            print(f"[ports] {vkey}: {c['accept']} accepted, {c['reject']} rejected "
                  f"-> config/port_decisions/{vkey}.json")
        if counts:
            print("[ports] the next poll sends the accepted calls")
    return 0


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
    r.add_argument("--vessel", required=True, help="vessel key, comma-separated keys, or 'all'")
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
    po.add_argument("--vessel", required=True, help="vessel key, comma-separated keys, or 'all'")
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
    f.add_argument("--vessel", required=True, help="vessel key, comma-separated keys, or 'all'")
    f.add_argument("--date", help="window END date (default: today); alias of --until")
    f.add_argument("--since", help="window START date (YYYY-MM-DD) for a bounded range fetch")
    f.add_argument("--until", help="window END date (YYYY-MM-DD); overrides --date")
    f.add_argument("--fresh", action="store_true", help="re-download (ignore cached CSVs)")
    f.set_defaults(func=cmd_fetch)

    l = sub.add_parser("list", help="list configured vessels")
    l.set_defaults(func=cmd_list)

    pt = sub.add_parser("ports", help="refresh the ports master cache / list ports missing from it")
    pt.add_argument("--refresh", action="store_true",
                    help="re-pull the whole live Ports table from the DB (replaces state/ports_cache.json)")
    pt.add_argument("--missing", action="store_true",
                    help="list ports in the vessels' API data that are not in the ports master")
    pt.add_argument("--vessel", default="all", help="vessel key, comma-separated keys, or 'all' (with --missing / --seed-locks)")
    pt.add_argument("--seed-locks", action="store_true",
                    help="one-off: lock each port call's port to its earliest sent form "
                         "(preview unless --write)")
    pt.add_argument("--write", action="store_true",
                    help="with --seed-locks: save the locks to state/<vessel>.port_calls.json")
    pt.add_argument("--history", action="store_true",
                    help="with --missing: also scan the archived fetches, not just the current window")
    pt.add_argument("--apply-review", metavar="CSV",
                    help="save the accept / reject decisions of a filled "
                         "output/port_review_<date>.csv to config/port_decisions/<vessel>.json; "
                         "the next poll sends the accepted calls")
    pt.set_defaults(func=cmd_ports)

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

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


def cmd_fetch(args) -> int:
    from datetime import date

    from .fetch import fetch_vessel_data
    from .selection import resolve_target_date

    settings = load_settings()
    end = resolve_target_date(args.date, settings) if args.date else date.today()
    rc = 0
    for vkey in _vessels_for(args.vessel):
        try:
            written = fetch_vessel_data(load_vessel(vkey), settings, end=end, fresh=args.fresh)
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

    f = sub.add_parser("fetch", help="fetch data only")
    f.add_argument("--vessel", required=True, help="vessel key, or 'all'")
    f.add_argument("--date", help="window end date (default: today)")
    f.add_argument("--fresh", action="store_true", help="re-download (ignore cached CSVs)")
    f.set_defaults(func=cmd_fetch)

    l = sub.add_parser("list", help="list configured vessels")
    l.set_defaults(func=cmd_list)

    d = sub.add_parser("decode", help="decrypt a code (string, .code.txt, or .eml) to JSON")
    d.add_argument("code", help="the code, or a path to a file containing it")
    d.set_defaults(func=cmd_decode)
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

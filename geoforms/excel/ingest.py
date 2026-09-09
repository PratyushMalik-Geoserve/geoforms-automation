"""Orchestrate Excel ingestion: read a workbook, build/encrypt/send each new
report and bunker, dedupe via per-vessel state, hold non-tiling reports, and move
the file to excel_ingested/ on success.

Reuses codegen / emailbody / graph_mailer / state — the API path is untouched.
No source data is emailed to the analyst and no source CSV is written.
"""
from __future__ import annotations

import os
import shutil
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
    reports_unroutable: int = 0     # unknown Form Identifier
    reports_failed: int = 0         # send error
    bunkers_sent: int = 0
    bunkers_skipped: int = 0
    bunkers_failed: int = 0
    held_details: list[str] = field(default_factory=list)
    moved_to: str = ""
    move_error: str = ""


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
             stem: str, dry_run: bool, mailer) -> tuple[bool, str]:
    """Build code + artifacts and (unless dry_run) send. Returns (sent, recipient)."""
    code = codegen.encrypt_form_object(fo)
    subject = emailbody.subject_for(fo, settings.email.get("subject_prefix", "Geoserve Forms"))
    as_html = settings.email.get("body_format", "html") == "html"
    recipient = _recipient(vessel, spec)
    content = emailbody.dialog_content(spec, fo, code)
    _write_artifacts(settings, vessel.key, stem, recipient, subject, content, code, fo, as_html)
    if dry_run:
        return False, recipient
    body = emailbody.content_to_html(content) if as_html else content
    mailer.send_mail(to=recipient, subject=subject, body=body,
                     body_type="HTML" if as_html else "Text")
    return True, recipient


def _make_mailer():
    from ..graph_mailer import GraphConfig, GraphMailer
    cfg = GraphConfig.from_env()
    missing = cfg.validate()
    if missing:
        raise RuntimeError(f"Graph not configured; missing: {', '.join(missing)}")
    return GraphMailer(cfg)


def _progress(kind: str, done: int, total: int, sent: int, held: int, failed: int) -> None:
    print(f"      {kind:8} {done:>4}/{total:<4}  ok={sent} held={held} failed={failed}",
          flush=True)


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

    # Classify up front so the run can report what it is about to do.
    todo: list[tuple[int, R.ReportGroup, tuple[str, str]]] = []
    for i, report in enumerate(reports):
        route = M.FORM_ROUTING.get(report.form_identifier.lower())
        if route is None:
            summ.reports_unroutable += 1
            continue
        if report.key in sent:
            summ.reports_skipped += 1
            continue
        todo.append((i, report, route))
    new_bunkers = [b for b in wb.bunkers if b.key not in sent]
    summ.bunkers_skipped = len(wb.bunkers) - len(new_bunkers)

    print(f"\n  {vessel.key}  [{path.name}]  IMO {wb.imo}", flush=True)
    print(f"    {'SENDING' if send else 'BUILDING (dry-run)'}: "
          f"{len(todo)} report(s) + {len(new_bunkers)} bunker(s)   "
          f"(already sent: {summ.reports_skipped} reports, {summ.bunkers_skipped} bunkers"
          + (f"; unroutable: {summ.reports_unroutable}" if summ.reports_unroutable else "")
          + ")", flush=True)

    for n, (i, report, (form_id, rkey)) in enumerate(todo, 1):
        spec = spec_for(form_id)
        fo, location = M.build_report_form_object(spec, vessel, report, colmap,
                                                  aliases, wb.layout)

        # hold gate: Departure and Noon-In-Port must have events tiling the period
        if rkey == "departure" or (rkey == "noon" and location == "In Port"):
            prev_dt = reports[i - 1].report_dt_raw if i > 0 else None
            ok, why = M.check_tiling(report, prev_dt, wb.layout, colmap)
            if not ok:
                summ.reports_held += 1
                detail = f"{rkey} @ {report.report_dt_raw}: {why}"
                summ.held_details.append(detail)
                print(f"    [HELD ] {detail}", flush=True)
                continue

        rt = M.parse_excel_dt(report.report_dt_raw)
        stem = f"{rkey}_{_compact(rt, report.report_dt_raw)}"
        try:
            was_sent, recipient = _deliver(settings, vessel, spec, fo, stem, dry_run, mailer)
        except Exception as e:
            summ.reports_failed += 1
            print(f"    [FAIL ] {stem}: {e}", flush=True)
            continue
        summ.reports_sent += 1              # built (dry-run) or SENT
        if was_sent:                        # real send: record + persist incrementally
            sent.add(report.key)
            st.sent_ids.append(report.key)
            save_state(vessel.key, st)
        if verbose:
            print(f"    [{'SENT ' if was_sent else 'BUILT'}] {stem}"
                  + (f" -> {recipient}" if was_sent else ""), flush=True)
        elif n % PROGRESS_EVERY == 0 or n == len(todo):
            _progress("reports", n, len(todo), summ.reports_sent,
                      summ.reports_held, summ.reports_failed)

    for n, bunker in enumerate(new_bunkers, 1):
        spec = spec_for("BunkerReportForm")
        fo = M.build_bunker_form_object(spec, vessel, bunker, aliases)
        bdt = M.parse_excel_dt(bunker.delivery_dt_raw)
        grade = str(bunker.fuel_grade or "fuel").replace(" ", "")
        stem = f"bunker_{_compact(bdt, bunker.delivery_dt_raw)}_{grade}"
        try:
            was_sent, recipient = _deliver(settings, vessel, spec, fo, stem, dry_run, mailer)
        except Exception as e:
            summ.bunkers_failed += 1
            print(f"    [FAIL ] {stem}: {e}", flush=True)
            continue
        summ.bunkers_sent += 1
        if was_sent:
            sent.add(bunker.key)
            st.sent_ids.append(bunker.key)
            save_state(vessel.key, st)
        if verbose:
            print(f"    [{'SENT ' if was_sent else 'BUILT'}] {stem}", flush=True)
        elif n % PROGRESS_EVERY == 0 or n == len(new_bunkers):
            _progress("bunkers", n, len(new_bunkers), summ.bunkers_sent, 0,
                      summ.bunkers_failed)

    if send:
        save_state(vessel.key, st)
        # Move the ingested file aside. NEVER fatal: the sends already happened and
        # are recorded, so a locked/undeletable file must not hide the summary.
        if summ.reports_failed == 0 and summ.bunkers_failed == 0:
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
          f"| HELD {s.reports_held:<3} | unroutable {s.reports_unroutable:<3} "
          f"| failed {s.reports_failed}")
    print(f"    bunkers  => {verb} {s.bunkers_sent:<4} | already {s.bunkers_skipped:<4} "
          f"| failed {s.bunkers_failed}")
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

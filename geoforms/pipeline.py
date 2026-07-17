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

    # 4. build the form object
    build = build_form_object(spec, mapping, sel.row, store, vessel)
    fo = build.form_object

    # 5. the code
    code = codegen.encrypt_form_object(fo)

    # 6. the email
    subject = emailbody.subject_for(fo, settings.email.get("subject_prefix", "Geoserve Forms"))
    as_html = settings.email.get("body_format", "html") == "html"
    if settings.email.get("trust_form_recipient", True):
        recipient = spec.recipient_for(vessel.client_name)
    else:
        recipient = env("RECIPIENT_OVERRIDE", "") or spec.recipient_for(vessel.client_name)
    override = env("RECIPIENT_OVERRIDE", "")
    if override:
        recipient = override
    content = emailbody.dialog_content(spec, fo, code)

    result = RunResult(
        ok=True, vessel=vessel.key, report=report, target=tgt,
        message=sel.reason, recipient=recipient, subject=subject, code=code,
        verify_notes=build.verify_notes, warnings=build.warnings,
    )

    # 7. output artifacts (always write on dry-run; write code/json if configured)
    out_dir = settings.path("output_dir") / vessel.key
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{report}_{tgt}"

    if dry_run:
        eml = emailbody.build_eml(recipient, subject, content, as_html=as_html)
        eml_path = out_dir / f"{stem}.eml"
        eml_path.write_text(eml, encoding="utf-8")
        result.artifacts["eml"] = str(eml_path)
        (out_dir / f"{stem}.code.txt").write_text(code, encoding="utf-8")
        result.artifacts["code"] = str(out_dir / f"{stem}.code.txt")

    if settings.runtime.get("write_debug_json", True):
        jpath = out_dir / f"{stem}.json"
        jpath.write_text(json.dumps(fo, indent=2, ensure_ascii=False), encoding="utf-8")
        result.artifacts["json"] = str(jpath)

    # 8. send (live only)
    if not dry_run:
        from .graph_mailer import GraphConfig, GraphMailer

        cfg = GraphConfig.from_env()
        missing = cfg.validate()
        if missing:
            result.ok = False
            result.message = f"Graph not configured; missing: {', '.join(missing)}"
            return result
        body = emailbody.content_to_html(content) if as_html else content
        GraphMailer(cfg).send_mail(
            to=recipient, subject=subject, body=body,
            body_type="HTML" if as_html else "Text",
        )
        result.sent = True
        result.message = f"{sel.reason}  ->  sent to {recipient}"

    return result


def print_result(r: RunResult) -> None:
    head = "OK " if r.ok else "FAIL"
    print(f"\n[{head}] {r.vessel} / {r.report} / {r.target}")
    print(f"       {r.message}")
    if not r.ok:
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

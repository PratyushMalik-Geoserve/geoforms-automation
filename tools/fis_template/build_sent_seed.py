"""Build the one-off PROD sent-history seed for the forms-ingestion-simulator module (spec §14.4).

The Python Excel path recorded each send in state/<vessel>.json `sent_ids`:
    reports  "<imo>|<raw Report Date/Time cell>"            (no form kind)
    bunkers  "<imo>|<raw fuel grade>|<YYYY-MM-DDTHH:MM:SS>"  (offset dropped)
The module's duplicate key is  PROD|imo|form_kind|report_time|fuel_grade  with report_time in the
form's ISO format and fuel_grade the form's own fuel name. Both are recovered from what was actually
sent: every send wrote output/<vessel>/code/<stem>.code.txt, which decrypts to the exact form object.

Writes (gitignored, vessel data):
    output/fis_seed/sent_form_seed_PROD_<date>.json     rows for POST admin/import-sent-history
    output/fis_seed/sent_form_seed_PROD_<date>.csv      the same, for review
    output/fis_seed/unresolved_<date>.csv               sent ids that could not be matched (not seeded)
Usage (misc env):  python tools/fis_template/build_sent_seed.py
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from geoforms.codegen import decrypt_form_object  # noqa: E402
from geoforms.excel.mapping import parse_excel_dt, to_form_iso  # noqa: E402

KINDS = {"noon": "NOON", "arrival": "ARRIVAL", "departure": "DEPARTURE", "bunker": "BUNKER"}


def _load_generator():
    """The template generator's form model (bunker fuel list = the bunker form's own fuelType options)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("fis_generate_template", Path(__file__).with_name(
        "generate_template.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def to_bunker_option(sent: str, options: list[str]) -> str | None:
    """Python sent e.g. 'VLSFO (>20 CST)' where the bunker form's list says 'VLSFO'. The module sends
    the form's option (spec D35), so history is keyed by the option the sent name belongs to."""
    if sent in options:
        return sent
    hits = [o for o in options if sent.upper().startswith(o.upper() + " ") or sent.upper() == o.upper()]
    return max(hits, key=len) if hits else None


def kind_of(stem: str, fo: dict) -> str | None:
    prefix = stem.split("_", 1)[0].lower()
    if prefix in KINDS:
        return KINDS[prefix]
    name = f"{fo.get('reportName', '')} {fo.get('formIdentifier', '')}".lower()
    for k, v in KINDS.items():
        if k in name:
            return v
    return None


def bunker_fuel(fo: dict) -> str | None:
    # The bunker table is `gsfueltypeandquantity` in most builds, `fueltypeandquantity` in BunkeringForm builds.
    for table in ("gsfueltypeandquantity", "fueltypeandquantity"):
        rows = fo.get(table) or []
        if isinstance(rows, list) and rows and isinstance(rows[0], dict) and rows[0].get("fuelType"):
            return rows[0]["fuelType"]
    return None


def utc_of(iso: str) -> str:
    return dt.datetime.fromisoformat(iso).astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    today = dt.date.today().isoformat()
    out_dir = REPO / "output" / "fis_seed"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    unresolved: list[dict] = []
    per_vessel: dict[str, Counter] = {}
    seen: set[str] = set()
    gen = _load_generator()
    for cfg_path in sorted((REPO / "config" / "excel_vessels").glob("*.yaml")):
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        key, imo = cfg["key"], str(cfg["imo"]).removesuffix(".0")
        state_path = REPO / "state" / f"{key}.json"
        if not state_path.exists():
            continue
        sent_ids = json.loads(state_path.read_text(encoding="utf-8")).get("sent_ids") or []
        bunker_options: list[str] | None = None
        # index what was actually built/sent
        reports: dict[str, list[tuple]] = defaultdict(list)      # reporttime -> [(kind, stem, mtime)]
        bunkers: dict[tuple, list[tuple]] = defaultdict(list)    # (local minute, grade w/o spaces) -> [...]
        by_local: dict[str, list[tuple]] = defaultdict(list)     # local minute -> [(kind, stem, mtime)]
        code_dir = REPO / "output" / key / "code"
        for p in sorted(code_dir.glob("*.code.txt")) if code_dir.exists() else []:
            stem = p.name[: -len(".code.txt")]
            try:
                fo = decrypt_form_object(p.read_text(encoding="utf-8").strip())
            except Exception:  # noqa: BLE001
                continue
            k = kind_of(stem, fo)
            rt = fo.get("reporttime")
            mtime = dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            if k == "BUNKER":
                grade = stem.split("_", 2)[2] if stem.count("_") >= 2 else ""
                bunkers[(str(rt)[:16], grade)].append((bunker_fuel(fo), rt, stem, mtime))
            elif k and rt:
                reports[rt].append((k, stem, mtime))
                by_local[str(rt)[:16]].append((k, stem, mtime))
        c = per_vessel.setdefault(key, Counter())
        for sid in sent_ids:
            parts = sid.split("|")
            row = None
            if len(parts) == 2:
                rt = to_form_iso(parse_excel_dt(parts[1]))
                cands = reports.get(rt or "", [])
                kinds = {x[0] for x in cands}
                if rt and len(kinds) == 1:
                    kind, stem, mtime = max(cands, key=lambda x: x[2])
                    row = dict(form_kind=kind, report_time=rt, fuel_grade="", artifact=stem, artifact_utc=mtime,
                               match="exact")
                else:
                    # The artifact may have been rewritten by a later dry run with a corrected offset:
                    # fall back to the local date-time, keep the SENT time from the state key.
                    loc = by_local.get((rt or "")[:16], [])
                    lkinds = {x[0] for x in loc}
                    if rt and not kinds and len(lkinds) == 1:
                        kind, stem, mtime = max(loc, key=lambda x: x[2])
                        row = dict(form_kind=kind, report_time=rt, fuel_grade="", artifact=stem,
                                   artifact_utc=mtime, match="local-time (offset differs in artifact)")
                    reason = "no artifact for this report time" if not kinds else f"several kinds {sorted(kinds)}"
            elif len(parts) == 3:
                grade_raw, local = parts[1], parts[2]
                cands = bunkers.get((local[:16], grade_raw.replace(" ", "")), [])
                if len(cands) >= 1 and cands[-1][0]:
                    fuel, rt, stem, mtime = max(cands, key=lambda x: x[3])
                    if bunker_options is None:
                        bunker_options = gen.load_form(REPO / cfg["form_html"]).bunker_fuels
                    option = to_bunker_option(fuel, bunker_options)
                    if option is None:
                        reason = f"sent fuel '{fuel}' maps to none of the bunker form's {bunker_options}"
                    else:
                        row = dict(form_kind="BUNKER", report_time=rt, fuel_grade=option, artifact=stem,
                                   artifact_utc=mtime, match="exact", sent_fuel_grade=fuel)
                else:
                    reason = "no bunker artifact for this delivery and grade"
            else:
                reason = "unrecognised sent id"
            if row is None:
                unresolved.append({"vessel": key, "imo": imo, "sent_id": sid, "reason": reason})
                c["unresolved"] += 1
                continue
            nk = f"PROD|{imo}|{row['form_kind']}|{row['report_time']}|{row['fuel_grade']}"
            if nk in seen:
                # e.g. 'VLSFO (<=20 CST)' and 'VLSFO (>20 CST)' delivered at the same time both map to 'VLSFO'
                unresolved.append({"vessel": key, "imo": imo, "sent_id": sid,
                                   "reason": f"key collision after mapping to the bunker form's names: {nk}"})
                c["collision"] += 1
                continue
            seen.add(nk)
            rows.append({"environment": "PROD", "imo": imo, "vessel_name": cfg.get("vessel_name"),
                         "form_kind": row["form_kind"], "report_time": row["report_time"],
                         "report_time_utc": utc_of(row["report_time"]), "fuel_grade": row["fuel_grade"],
                         "natural_key": nk, "status": "SENT", "source": "IMPORTED", "form_hash": None,
                         "legacy_sent_id": sid, "sent_fuel_grade": row.get("sent_fuel_grade", ""),
                         "artifact": row["artifact"], "artifact_written_utc": row["artifact_utc"],
                         "match": row["match"]})
            c[row["form_kind"]] += 1
    seed_json = out_dir / f"sent_form_seed_PROD_{today}.json"
    seed_json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(out_dir / f"sent_form_seed_PROD_{today}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["natural_key"])
        w.writeheader()
        w.writerows(rows)
    with open(out_dir / f"unresolved_{today}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["vessel", "imo", "sent_id", "reason"])
        w.writeheader()
        w.writerows(unresolved)
    total = Counter()
    for v in per_vessel.values():
        total.update(v)
    print(json.dumps({"seed_rows": len(rows), "unresolved": len(unresolved), "by_kind": dict(total),
                      "vessels": len(per_vessel), "seed_file": str(seed_json.relative_to(REPO)),
                      "vessels_with_unresolved": {k: v["unresolved"] for k, v in per_vessel.items()
                                                  if v["unresolved"]}}, indent=1))


if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""Undo the 2026-10-28 UAT backfill in the API vessels' state, so the same
history (2024-12-01 .. 2025-11-30, and all of EAGLE LYON) can be sent to Prod.

The state files hold BOTH sets: the live Prod sends (Dec 2025 onwards, emailed to
forms@geoserves.com since 2026-09-04) and, appended after them, the UAT backfill
(emailed to forms.gpuat@geoserves.com on 2026-10-28). Only the UAT part is removed:

  * sent_ids     - the IDs after the last ID of a form emailed to Prod
  * sent_bunkers - the keys dated before the vessel's first Prod form
  * port-call locks set by a UAT send ("sent" on/after 2026-10-27)
  * last_report  - cleared when it is a UAT-sent report

    python tools/prod_reset_uat.py freeze   # once, NOW: record what to remove (evidence = output\ eml headers)
    python tools/prod_reset_uat.py check    # show what apply would do (default; changes nothing)
    python tools/prod_reset_uat.py apply    # back up state\eagle_* then remove it

`freeze` must run before any Prod send: the Prod run rewrites output\ under the
same file names and the evidence is gone. The manifest lives in
state\_uat_backfill_2026-10-28\manifest.json; apply backs up to the same folder.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE, OUTPUT = ROOT / "state", ROOT / "output"
DIR = STATE / "_uat_backfill_2026-10-28"
MANIFEST = DIR / "manifest.json"
UAT_DAY = "2026-10-27"                     # UAT sends / locks are on or after this day
PROD_TO, UAT_TO = "forms@geoserves.com", "forms.gpuat@geoserves.com"
csv.field_size_limit(10**9)


def _to(eml: str) -> str:
    with open(eml, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.lower().startswith("to:"):
                return line[3:].strip().lower()
    return ""


def _ids(src: str) -> set[str]:
    if not os.path.exists(src):
        return set()
    with open(src, encoding="utf-8", newline="") as fh:
        return {r.get("Id") for r in csv.DictReader(fh)}


def _vessels() -> list[str]:
    return sorted(Path(p).stem for p in glob.glob(str(STATE / "eagle_*.json"))
                  if ".port_calls" not in p)


def freeze(force: bool) -> None:
    if MANIFEST.exists() and not force:
        sys.exit(f"{MANIFEST} exists - pass --force to rebuild it")
    cut = datetime.fromisoformat(UAT_DAY).timestamp()
    out = {"frozen": datetime.now().isoformat(timespec="seconds"), "vessels": {}}
    for v in _vessels():
        st = json.loads((STATE / f"{v}.json").read_text(encoding="utf-8"))
        ids, bunkers = st["sent_ids"], st.get("sent_bunkers") or []
        prod_ids, prod_dates, uat_reports = set(), [], 0
        for eml in glob.glob(str(OUTPUT / v / "eml" / "*.eml")):
            stem, to = Path(eml).stem, _to(eml)
            if to == UAT_TO and not stem.startswith("bunker"):
                uat_reports += 1
            elif to == PROD_TO and os.path.getmtime(eml) < cut:
                prod_dates.append(stem.split("_")[1][:10])
                if not stem.startswith("bunker"):
                    prod_ids |= _ids(str(OUTPUT / v / "source" / f"{stem}.csv"))
        keep = max((i for i, x in enumerate(ids) if x in prod_ids), default=-1) + 1
        first_prod = min(prod_dates, default="9999")
        drop_b = [k for k in bunkers if k[:10] < first_prod]
        if bunkers[len(bunkers) - len(drop_b):] != drop_b:
            sys.exit(f"{v}: the UAT bunkers are not the tail of sent_bunkers - check by hand")
        calls = json.loads((STATE / f"{v}.port_calls.json").read_text(encoding="utf-8"))
        locks = sorted(k for k, e in calls.items() if str(e.get("sent", "")) >= UAT_DAY)
        out["vessels"][v] = {"remove_ids": ids[keep:], "remove_bunkers": drop_b,
                             "unlock_calls": locks, "uat_report_emails": uat_reports,
                             "kept_ids": keep, "first_prod_form": first_prod}
        print(f"{v:16} remove {len(ids) - keep:4} ids (UAT report emails {uat_reports}), "
              f"{len(drop_b):2} bunkers, {len(locks):3} locks; keep {keep} Prod ids")
    DIR.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"\nwritten {MANIFEST}")


def run(apply: bool) -> None:
    if not MANIFEST.exists():
        sys.exit(f"no {MANIFEST} - run `freeze` first")
    man = json.loads(MANIFEST.read_text(encoding="utf-8"))["vessels"]
    if apply:
        bak = DIR / f"backup_{datetime.now():%Y%m%d-%H%M%S}"
        bak.mkdir(parents=True)
        for v in man:
            for f in (f"{v}.json", f"{v}.port_calls.json"):
                if (STATE / f).exists():
                    shutil.copy2(STATE / f, bak / f)
        print(f"backed up to {bak}\n")
    for v, m in man.items():
        sp, cp = STATE / f"{v}.json", STATE / f"{v}.port_calls.json"
        st = json.loads(sp.read_text(encoding="utf-8"))
        calls = json.loads(cp.read_text(encoding="utf-8")) if cp.exists() else {}
        drop = set(m["remove_ids"])
        ids = [x for x in st["sent_ids"] if x not in drop]
        bunkers = [k for k in st.get("sent_bunkers") or [] if k not in set(m["remove_bunkers"])]
        unlocked = 0
        for k in m["unlock_calls"]:
            e = calls.get(k)
            if not e or not e.get("sent"):
                continue
            unlocked += 1
            if e.get("from") == "name/code match":          # made by the lock alone
                del calls[k]
            else:                                            # keep the position decision
                for f in ("sent", "sent_form"):
                    e.pop(f, None)
        clear = bool(st.get("last_report")) and str(st["last_report"].get("Id")) in drop
        print(f"{v:16} sent_ids {len(st['sent_ids'])} -> {len(ids)}, "
              f"bunkers {len(st.get('sent_bunkers') or [])} -> {len(bunkers)}, "
              f"unlock {unlocked} calls{', clear last_report' if clear else ''}")
        if not apply:
            continue
        st["sent_ids"], st["sent_bunkers"] = ids, bunkers
        if clear:
            st["last_report"] = None
        sp.write_text(json.dumps(st, indent=1), encoding="utf-8")
        if cp.exists():
            cp.write_text(json.dumps(calls, indent=1, ensure_ascii=False), encoding="utf-8")
    print("\napplied" if apply else "\ncheck only - nothing changed (run `apply` to do it)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", nargs="?", default="check", choices=["freeze", "check", "apply"])
    ap.add_argument("--force", action="store_true", help="freeze: overwrite an existing manifest")
    a = ap.parse_args()
    freeze(a.force) if a.step == "freeze" else run(a.step == "apply")

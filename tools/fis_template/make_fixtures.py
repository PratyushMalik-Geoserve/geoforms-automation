"""Parity fixtures for the forms-ingestion-simulator C# port (spec §17).

Three sets, written to output/fis_fixtures/ (gitignored: they hold vessel data):

  codegen_email/   Real sent forms (one per kind per sample vessel, taken from output/<vessel>/code):
                   the exact plaintext JSON, the code, the email subject, the text body and the HTML
                   body. The C# serializer, AES and email builder must reproduce them BYTE FOR BYTE.
  form_model/      The parsed form model (derived_json, spec 6.1) of each sample form: form ids, metadata,
                   per-kind fields with fieldMaster rules, tables, fuel types, time zones.
  template_plan/   The template column plan (spec 19.2) of each sample form with default options:
                   sheet, column, header, binding, type, mandatory rule, limits, dropdown values.

These lock the layers where Python is the reference. Form-object BUILDING under the new rules
(calculated fields, hidden-field removal, in-port roll-up) has no Python reference: it is accepted by
the unit tests per rule and the filled-form round trip (spec 13.3, 17).

Usage (misc env):  python tools/fis_template/make_fixtures.py
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from geoforms import codegen, emailbody  # noqa: E402
from geoforms.formspec import load_formspec  # noqa: E402

CODEGEN_VESSELS = ["boyne", "besiktas_gh", "eske", "adam_lng", "al_sene", "gui_ying", "bw_lesmes",
                   "caravos_triumph", "lila_norfolk", "ankara"]
SAMPLE_FORMS = {
    "BOYNE_PROD": ("forms/excel_ingestion/GeoPerform-BOYNE.html", "PROD"),
    "ADAM-LNG_PROD": ("forms/excel_ingestion/GeoPerform-ADAM LNG.html", "PROD"),
    "CARAVOS-TRIUMPH_PROD": ("forms/excel_ingestion/GeoPerform-CARAVOS TRIUMPH.html", "PROD"),
    "BESIKTAS-GH_PROD": ("forms/excel_ingestion/GeoPerform-BESIKTAS GH.html", "PROD"),
    "LILA-NORFOLK_PROD": ("forms/excel_ingestion/GeoPerform-LILA NORFOLK.html", "PROD"),
    "EAGLE-PASSOS_UAT": ("forms/eagle_passos/GeoPerform-EAGLE PASSOS-UAT.html", "UAT"),
}
PREFIX = "Geoserve Forms"


def _gen():
    spec = importlib.util.spec_from_file_location("fis_generate_template", Path(__file__).with_name(
        "generate_template.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _values(vals):
    if not vals:
        return None
    if len(vals) <= 60:
        return vals
    return {"count": len(vals), "first": vals[:5], "sha256": hashlib.sha256("\n".join(vals).encode()).hexdigest()}


def codegen_email(out: Path) -> list[dict]:
    index = []
    for key in CODEGEN_VESSELS:
        cfg = yaml.safe_load((REPO / "config" / "excel_vessels" / f"{key}.yaml").read_text(encoding="utf-8"))
        html = str(REPO / cfg["form_html"])
        ftypes = cfg.get("form_types") or {}
        form_for = {"noon": ftypes.get("Noon At Sea"), "arrival": ftypes.get("Arrival"),
                    "departure": ftypes.get("Departure"), "bunker": cfg.get("bunker_form_type")}
        code_dir = REPO / "output" / key / "code"
        for kind, fid in form_for.items():
            files = sorted(code_dir.glob(f"{kind}_*.code.txt"))
            if not fid or not files:
                continue
            p = files[-1]                                        # newest by name (date-stamped)
            code = p.read_text(encoding="utf-8").strip()
            plaintext = codegen.decrypt_text(code)
            fo = json.loads(plaintext)
            assert codegen.js_json(fo) == plaintext, f"{p.name}: serializer does not round-trip"
            assert codegen.encrypt_text(plaintext) == code, f"{p.name}: re-encryption differs"
            spec = load_formspec(html, fid)
            content = emailbody.dialog_content(spec, fo, code)
            fx = {"vessel": key, "kind": kind, "form_id": fid, "form_html": cfg["form_html"],
                  "artifact": p.name, "plaintext": plaintext, "code": code,
                  "subject": emailbody.subject_for(fo, PREFIX), "body_text": content,
                  "body_html": emailbody.content_to_html(content)}
            name = f"{key}_{p.name[:-len('.code.txt')]}.json"
            (out / name).write_text(json.dumps(fx, ensure_ascii=False, indent=1), encoding="utf-8")
            index.append({"file": f"codegen_email/{name}", "vessel": key, "kind": kind, "form_id": fid,
                          "non_ascii": any(ord(ch) > 127 for ch in plaintext)})
    return index


def form_model(gen, out: Path) -> list[dict]:
    index = []
    for name, (rel, env) in SAMPLE_FORMS.items():
        fm = gen.load_form(REPO / rel)
        model = {
            "form_html": rel, "environment": env, "sha256": fm.sha256, "metadata": fm.meta,
            "form_ids": fm.form_ids, "report_fuel_types": fm.report_fuels, "bunker_fuel_types": fm.bunker_fuels,
            "timezone_offsets": fm.timezone_labels,
            "fields": {k: {n: {"label": f.label, "type": f.type, "section": f.section, "required": f.required,
                               "precision": f.precision, "readonly": f.readonly, "formula": f.formula,
                               "visible_when": list(f.visible_when) if f.visible_when else None,
                               "default": f.default, "options": _values(f.options)}
                           for n, f in flds.items()} for k, flds in fm.fields.items()},
            "tables": {t: {"kinds": ti.kinds, "columns": [c.get("name") for c in ti.columns],
                           "default_rows": len(ti.default_rows)} for t, ti in fm.tables.items()},
        }
        (out / f"{name}.json").write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
        index.append({"file": f"form_model/{name}.json", "form_html": rel,
                      "fields_per_kind": {k: len(v) for k, v in fm.fields.items()}})
    return index


def template_plan(gen, out: Path) -> list[dict]:
    index = []
    cat = yaml.safe_load((REPO / "docs" / "fis-template" / "template-catalogue.yaml").read_text(encoding="utf-8"))
    for name, (rel, env) in SAMPLE_FORMS.items():
        opts = argparse.Namespace(env=env, fuels=None, biofuels=0, off=[], required_only=False)
        fm = gen.load_form(REPO / rel)
        cols, bcols, tsheets, fuels, offered, notes, computed = gen.build_plan(fm, cat, opts)
        sheets = [("Vessel Report Template", cols), ("Bunker reports", bcols), *tsheets.items()]
        plan = {"form_html": rel, "environment": env, "options": vars(opts), "fuel_groups": fuels,
                "calculated_by_form": computed,
                "groups_offered": {k: {"locked": v["locked"], "fields": v["fields"]} for k, v in offered.items()},
                "sheets": {}}
        for sheet, cs in sheets:
            gen._unique(cs)
            plan["sheets"][sheet] = [
                {"column": gen.get_column_letter(i), "header": c.header, "bind": c.bind, "type": c.type,
                 "required": c.required, "min": c.min, "max": c.max, "warn_min": c.warn_min,
                 "warn_max": c.warn_max, "max_length": c.max_length, "precision": c.precision,
                 "values": _values(c.values), "list_strict": c.list_strict}
                for i, c in enumerate(cs, start=1)]
        (out / f"{name}.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
        index.append({"file": f"template_plan/{name}.json", "columns": {s: len(c) for s, c in sheets}})
    return index


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    root = REPO / "output" / "fis_fixtures"
    dirs = {d: root / d for d in ("codegen_email", "form_model", "template_plan")}
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    gen = _gen()
    index = {"codegen_email": codegen_email(dirs["codegen_email"]),
             "form_model": form_model(gen, dirs["form_model"]),
             "template_plan": template_plan(gen, dirs["template_plan"])}
    (root / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: len(v) for k, v in index.items()}, indent=1))
    kinds: dict[str, int] = {}
    for x in index["codegen_email"]:
        kinds[x["kind"]] = kinds.get(x["kind"], 0) + 1
    print("codegen_email by kind:", kinds, "| with non-ASCII:", sum(x["non_ascii"] for x in index["codegen_email"]))


if __name__ == "__main__":
    main()

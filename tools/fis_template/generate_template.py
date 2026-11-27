"""Prototype: generate a vessel-specific ingestion template for the forms-ingestion-simulator module.

Reference implementation for the gp-internal (C# / ClosedXML) port — see
docs/forms-ingestion-simulator-spec.md section 19. Everything the template contains comes from
two inputs:

  * the vessel's own form HTML (which fields exist, their types, precision, options, labels,
    required flags, the vessel's fuel types, the tables), and
  * docs/fis-template/template-catalogue.yaml (key columns, base-template headers, formats and
    ranges, option groups, exclusions, conditional-required rules).

Usage (misc env; --form is relative to the repo root):
  python tools/fis_template/generate_template.py --form "forms/excel_ingestion/GeoPerform-BOYNE.html"
      --out out.xlsx [--env PROD] [--fuels "LSMGO,VLSFO (>20 CST)"] [--biofuels 1]
      [--off twin_me,generators] [--required-only]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from geoforms.formspec import META_NAMES, parse_form  # noqa: E402

TEMPLATE_VERSION = "fis-template-1"
KIND_ORDER = ["Noon", "Arrival", "Departure", "Bunker"]
BUNKER_FORM_IDS = ["BunkerReportForm", "BunkeringFormForm", "BunkeringFormLNGForm", "BunkeringReportForm"]
FUEL_TABLES = ("atseabunkerrobdetails", "inportbunkerrobdetails")
EVENT_TABLES = ("atseaeventrobdetails", "inporteventrobdetails")
HANDLED_TABLES = set(FUEL_TABLES) | set(EVENT_TABLES) | {
    "upcomingPorts", "gsfueltypeandquantity", "gsatseaeventtypesbunkerrobdetails",
    "gsinporteventtypesbunkerrobdetails"}
INLINE_LIST_MAX = 250          # Excel's inline list limit is 255 characters

# ---------------------------------------------------------------------------------------------
# Form model
# ---------------------------------------------------------------------------------------------


@dataclass
class FieldInfo:
    name: str
    label: str
    type: str
    section: str
    required: bool
    options: list[str]
    precision: int | None
    readonly: bool
    formula: str | None = None              # fieldMaster.formula: the form calculates this field
    visible_when: tuple[str, str] | None = None   # fieldMaster.visibility: shown only when <field> == <value>
    default: str | None = None
    kinds: list[str] = field(default_factory=list)
    required_kinds: list[str] = field(default_factory=list)


@dataclass
class TableInfo:
    name: str
    kinds: list[str]
    columns: list[dict]          # masterData column dicts
    default_rows: list[dict]


@dataclass
class FormModel:
    html: str
    sha256: str
    meta: dict
    form_ids: dict[str, str]                      # kind -> form id
    fields: dict[str, dict[str, FieldInfo]]       # kind -> name -> info
    tables: dict[str, TableInfo]                  # table name -> info (union over kinds)
    report_fuels: list[str]
    bunker_fuels: list[str]
    timezone_labels: list[str]


def _kind(form_id: str) -> str | None:
    for k in ("Noon", "Arrival", "Departure"):
        if form_id.startswith(k):
            return k
    return "Bunker" if form_id in BUNKER_FORM_IDS else None


def _opt_value(o) -> str | None:
    if isinstance(o, dict):
        return o.get("value") or o.get("label")
    return o if isinstance(o, str) else None


def _field_master(html: str) -> list[dict]:
    """The form's own field list: `var fieldMaster = [...]` on one line. Per field and per form
    (reportIndex): isRequired, isReadOnly, formula, visibility {name, criteria, value}, value."""
    i = html.find("var fieldMaster = ")
    if i < 0:
        return []
    txt = html[html.find("[", i):html.find("\n", i)].rstrip().rstrip(";").rstrip()
    if txt.endswith(")"):
        txt = txt[:-1]
    out: list[dict] = []

    def walk(fields):
        for f in fields:
            if isinstance(f, dict):
                out.append(f)
                if isinstance(f.get("fields"), list):
                    walk(f["fields"])
    walk(json.loads(txt))
    return out


def load_form(path: Path) -> FormModel:
    html = path.read_text(encoding="utf-8", errors="replace")
    fmaster = _field_master(html)
    fm_by_ri: dict[int, dict[str, dict]] = {}
    for f in fmaster:
        if f.get("reportIndex") is not None and f.get("name"):
            fm_by_ri.setdefault(int(f["reportIndex"]), {}).setdefault(f["name"], f)
    ids = list(dict.fromkeys(re.findall(r'<form id="(\w+)"', html)))
    form_ids: dict[str, str] = {}
    for fid in ids:
        k = _kind(fid)
        if k and k not in form_ids:
            if k == "Bunker":
                fid = next(b for b in BUNKER_FORM_IDS if b in ids)
            form_ids[k] = fid
    m = re.search(r"var masterData\s*=\s*(?:__hydrateMasterOptions\()?\[", html)
    groups = json.JSONDecoder().raw_decode(html, m.end() - 1)[0] if m else []
    fields: dict[str, dict[str, FieldInfo]] = {}
    tables: dict[str, TableInfo] = {}
    meta: dict = {}
    for kind in KIND_ORDER:
        fid = form_ids.get(kind)
        if not fid:
            continue
        spec = parse_form(html, fid)
        if len(spec.fields) <= len(META_NAMES) + 2:          # a metadata-only shell
            form_ids.pop(kind)
            continue
        meta = meta or dict(spec.metadata)
        start = html.find(f'<form id="{fid}"')
        sect = html[start:html.find("</form>", start)]
        # this form's fieldMaster entries: the reportIndex whose names overlap the form's fields most
        names = set(spec.fields)
        ri_best = max(fm_by_ri, key=lambda r: len(names & set(fm_by_ri[r])), default=None)
        fmk = fm_by_ri.get(ri_best, {}) if ri_best is not None else {}
        out: dict[str, FieldInfo] = {}
        for name, f in spec.fields.items():
            if name in META_NAMES or f.is_table:
                continue
            tag_m = re.search(r'<(?:input|select|textarea)[^>]*\bname="' + re.escape(name) + r'"[^>]*>', sect)
            tag = tag_m.group(0) if tag_m else ""
            prec = re.search(r'data-precision="(\d+)"', tag)
            m_ = fmk.get(name) or {}
            vis = m_.get("visibility") or {}
            req = m_.get("isRequired")
            dflt = m_.get("value")
            out[name] = FieldInfo(
                name=name, label=(f.label or name).strip(), type=f.type, section=f.section,
                required=bool(req) if req is not None else f.required, options=list(f.options),
                precision=int(prec.group(1)) if prec else None,
                # HTML readonly only: fieldMaster.isReadOnly is unreliable on some trigger dropdowns.
                # Formula fields are readonly in the HTML too; they are handled through `formula`.
                readonly=bool(re.search(r"\breadonly\b|\bdisabled\b", tag)) and f.type != "datetime"
                and not m_.get("formula"),
                formula=m_.get("formula") or None,
                visible_when=(vis["name"], str(vis.get("value"))) if vis.get("name") else None,
                default=_opt_value(dflt) if isinstance(dflt, (dict, str)) else None)
        fields[kind] = out
        for g in groups:
            if isinstance(g, dict) and g.get("rowAddFuncName") and g["rowAddFuncName"] in sect:
                t = tables.setdefault(g["name"], TableInfo(g["name"], [], g.get("data") or [],
                                                           g.get("defaultData") or []))
                if kind not in t.kinds:
                    t.kinds.append(kind)
    # vessel fuel types: the report fuel table's pre-filled rows (exact names the form uses)
    report_fuels: list[str] = []
    for g in groups:
        if isinstance(g, dict) and g.get("name") in FUEL_TABLES:
            for row in g.get("defaultData") or []:
                v = _opt_value(row.get("fuelType")) if isinstance(row, dict) else None
                if v and v not in report_fuels:
                    report_fuels.append(v)
    bunker_fuels: list[str] = []
    for g in groups:
        if isinstance(g, dict) and g.get("name") == "gsfueltypeandquantity":
            for c in g.get("data") or []:
                if c.get("name") == "fuelType":
                    bunker_fuels += [v for v in map(_opt_value, c.get("options") or []) if v and v not in bunker_fuels]
    bunker_fuels = bunker_fuels or list(report_fuels)
    tz = re.search(r"\bTimeZoneList\s*=\s*(\[.*?\])\s*[;,\n]", html, re.S)
    tz_labels = [x["label"].replace("GMT", "") or "+00:00" for x in json.loads(tz.group(1))] if tz else []
    return FormModel(html, hashlib.sha256(html.encode("utf-8")).hexdigest(), meta, form_ids, fields,
                     tables, report_fuels, bunker_fuels, tz_labels)


# ---------------------------------------------------------------------------------------------
# Column plan
# ---------------------------------------------------------------------------------------------


@dataclass
class Col:
    header: str
    bind: str
    type: str                     # integer | decimal | datetime | latitude | longitude | enum | text | port | fuel
    required: str = "No"          # "YES (kinds)" | "Conditional: ..." | "No"
    values: list[str] | None = None
    min: float | None = None
    max: float | None = None
    max_length: int | None = None
    precision: int | None = None
    warn_min: float | None = None   # plausibility range: a Warning, not an Error, and not enforced by Excel
    warn_max: float | None = None
    section: str = ""
    band: str = ""
    label: str = ""
    kinds: str = ""
    note: str = ""
    list_strict: bool = True      # False: dropdown offered but other text allowed (warning only)


def _type_of(fi: FieldInfo, override: str | None = None) -> str:
    if override:
        return override
    if fi.type in ("select",):
        return "enum"
    if fi.type == "checkbox":
        return "enum"
    if fi.type == "datetime":
        return "datetime"
    if fi.type == "integer" or (fi.type == "decimal" and fi.precision == 0):
        return "integer"
    if fi.type == "decimal":
        return "decimal"
    return "text"


def _required_text(fi_by_kind: dict[str, FieldInfo], labels: dict[str, str]) -> str:
    """YES / YES on <forms> / Conditional: when <trigger> = <value> / No — from the form's
    fieldMaster (isRequired + visibility). A required field that the form hides unless a trigger
    has a value is required only then (the form's submit check skips hidden fields)."""
    uncond = [k for k, fi in fi_by_kind.items() if fi.required and not fi.visible_when]
    cond: dict[str, list[str]] = {}
    for k, fi in fi_by_kind.items():
        if fi.required and fi.visible_when:
            t, v = fi.visible_when
            cond.setdefault(f"{labels.get(t, t)} = {v}", []).append(k)
    parts = []
    if uncond:
        parts.append("YES" if len(uncond) == len(fi_by_kind) else "YES on " + ", ".join(uncond))
    for t, ks in cond.items():
        parts.append(f"Conditional: when {t}" + ("" if len(ks) == len(fi_by_kind) else f" (on {', '.join(ks)})"))
    return "; ".join(parts) or "No"


def _uncond_required(fi_by_kind: dict[str, FieldInfo]) -> bool:
    return any(fi.required and not fi.visible_when for fi in fi_by_kind.values())


def _group_of(name: str, section: str, groups: dict) -> str | None:
    for gk, g in groups.items():
        if section and section in (g.get("sections") or []):
            return gk
        for rx in g.get("match") or []:
            if re.search(rx, name):
                return gk
    return None


def build_plan(fm: FormModel, cat: dict, opts: argparse.Namespace):
    groups = cat["groups"]
    off = set(opts.off or [])
    excl = set(cat["exclude"]["metadata"]) | set(cat["exclude"]["computed_by_form"]) \
        | set(cat["exclude"]["from_config"]) | set(cat["exclude"]["replaced_by_module"])
    # Conditional-required rules come from each form's own fieldMaster.visibility (spec D33).
    labels: dict[str, str] = {"location": "Location"}
    triggers: set[str] = set()
    for flds in fm.fields.values():
        for n, fi in flds.items():
            labels.setdefault(n, fi.label)
            if fi.visible_when:
                triggers.add(fi.visible_when[0])
    report_kinds = [k for k in ("Noon", "Arrival", "Departure") if k in fm.fields]
    offered: dict[str, dict] = {}
    notes: list[str] = []
    computed: dict[str, str] = {}        # field -> formula, for fields the form calculates everywhere

    def keep(name: str, section: str, uncond_required: bool, any_required: bool = False) -> bool:
        if name in excl:
            return False
        g = _group_of(name, section, groups)
        if g:
            offered.setdefault(g, {"label": groups[g]["label"], "fields": [], "locked": False})
            offered[g]["fields"].append(name)
            if uncond_required and name not in triggers:     # a trigger stays anyway when the group is off
                offered[g]["locked"] = True
            if g in off:
                if g == "twin_me":
                    return not re.search(r"two", name)
                if name in triggers:
                    return True
                if uncond_required:
                    notes.append(f"'{name}' is required by the form; kept although group '{g}' is off")
                    return True
                return False
        if opts.required_only and not (uncond_required or any_required) and name not in triggers:
            return False
        return True

    def entered_only(f: str, by_kind: dict[str, FieldInfo]) -> tuple[dict[str, FieldInfo], str]:
        """Drop the forms where the form calculates the field itself (fieldMaster.formula)."""
        ent = {k: x for k, x in by_kind.items() if not x.formula and not x.readonly}
        calc = [k for k, x in by_kind.items() if x.formula]
        if not ent and calc:
            computed[f] = next(x.formula for x in by_kind.values() if x.formula)
        note = (f"Calculated by the form on {', '.join(calc)} ({next(x.formula for x in by_kind.values() if x.formula)});"
                f" entered on {', '.join(ent)} only." if ent and calc else "")
        return ent, note

    # ---- report sheet ----
    def union(kinds):
        u: dict[str, dict[str, FieldInfo]] = {}
        for k in kinds:
            for n, fi in fm.fields[k].items():
                u.setdefault(n, {})[k] = fi
        return u

    rep = union(report_kinds)
    cols: list[Col] = []
    used: set[str] = set()
    for kc in cat["report"]["keys"]:
        c = Col(header=kc["header"], bind=kc["bind"], type=kc["type"],
                required="YES" if kc.get("required") == "always" else f"Conditional: {kc['required']}",
                values=kc.get("values"), band="Identification", note=kc.get("note", ""),
                min=kc.get("min"))
        if kc["type"] == "integer" and kc.get("digits"):
            c.min, c.max = 10 ** (kc["digits"] - 1), 10 ** kc["digits"] - 1
        if kc["bind"].startswith("field:"):
            used.add(kc["bind"][6:])
        cols.append(c)

    def col_for(fname: str, fi_by_kind: dict[str, FieldInfo], cat_entry: dict | None) -> Col:
        fi = next(iter(fi_by_kind.values()))
        ce = cat_entry or {}
        typ = _type_of(fi, ce.get("type"))
        values = ce.get("values")
        if typ == "enum" and not values:
            values = fi.options or (["Yes", "No"] if fi.type == "checkbox" else None)
        return Col(header=ce.get("header") or fi.label, bind=ce.get("bind") or f"field:{fname}", type=typ,
                   required=_required_text(fi_by_kind, labels), values=values, min=ce.get("min"),
                   max=ce.get("max"), max_length=ce.get("max_length"), precision=fi.precision,
                   warn_min=ce.get("warn_min"), warn_max=ce.get("warn_max"),
                   section=fi.section, band=fi.section or "Other", label=fi.label,
                   kinds=", ".join(fi_by_kind), note=ce.get("note", ""))

    # Every other report field, in the FORM's order (Noon form first, then fields only the Arrival /
    # Departure forms have) so the sheet's bands follow the form's sections. A field listed in the
    # catalogue keeps its base-template header; any other field is headed with its form label.
    curated = {c["field"]: c for c in cat["report"]["columns"] if "field" in c}
    valuemaps = {c["bind"].split(":", 1)[1]: c for c in cat["report"]["columns"]
                 if c.get("bind", "").startswith("valuemap:")}
    for f, by_kind in rep.items():
        fi = next(iter(by_kind.values()))
        if f in valuemaps:
            ce = valuemaps[f]
            cols.append(Col(header=ce["header"], bind=ce["bind"], type="enum", values=ce["values"],
                            section=fi.section, band=fi.section, note=ce.get("note", ""), kinds=", ".join(by_kind)))
            continue
        if f in used:
            continue
        ent, calc_note = entered_only(f, by_kind)
        if not ent:
            continue
        if not keep(f, fi.section, _uncond_required(ent), any(x.required for x in ent.values())):
            continue
        c = col_for(f, ent, curated.get(f))
        c.note = "; ".join(x for x in (c.note, calc_note) if x)
        cols.append(c)
        used.add(f)
    # events
    if any(t in fm.tables for t in EVENT_TABLES):
        for ce in cat["report"]["events"]:
            c = Col(header=ce["header"], bind=ce["bind"], type=ce["type"], min=ce.get("min"),
                    max_length=ce.get("max_length"), band="Events", note=ce.get("note", ""),
                    required=ce.get("required", "No"))
            if c.type == "enum_from_form":
                vals: list[str] = []
                for t in EVENT_TABLES:
                    for col in (fm.tables[t].columns if t in fm.tables else []):
                        if col.get("type") == "select":
                            vals += [v for v in map(_opt_value, col.get("options") or []) if v and v not in vals]
                c.type, c.values = "enum", vals
            cols.append(c)
    # upcoming port (first row of the table)
    if "upcomingPorts" in fm.tables:
        tcols = {c.get("name"): c for c in fm.tables["upcomingPorts"].columns}
        for ce in cat["report"]["upcoming_port"]:
            name = ce["bind"].split(":", 1)[1]
            c = Col(header=ce["header"], bind=ce["bind"], type=ce["type"], min=ce.get("min"),
                    band="Upcoming Port", note=ce.get("note", ""), required=ce.get("required", "No"))
            if c.type == "enum_from_form":
                c.type = "enum"
                c.values = [v for v in map(_opt_value, (tcols.get(name) or {}).get("options") or []) if v]
                c.list_strict = name != "upcomingport"
            cols.append(c)
    # fuel groups
    fuels = [f.strip() for f in opts.fuels.split(",")] if opts.fuels else list(fm.report_fuels)
    bad = [f for f in fuels if f not in fm.report_fuels]
    if bad:
        raise SystemExit(f"--fuels {bad} are not fuel types of this form: {fm.report_fuels}")
    fuels += [f"biofuel <name {i + 1}>" for i in range(opts.biofuels)]
    tcols = set()
    for t in FUEL_TABLES:
        if t in fm.tables:
            tcols |= {c.get("name") for c in fm.tables[t].columns}
    for fuel in fuels:
        for sc in cat["report"]["fuel_group"]["subcolumns"]:
            if sc["field"] not in tcols:
                continue
            cols.append(Col(header=sc["header"], bind=f"fuel:{fuel}:{sc['field']}", type="decimal",
                            min=sc.get("min"), precision=3, band=fuel, note=sc.get("note", ""),
                            required=("Conditional: " + sc["required"]) if sc.get("required") else "No"))

    # ---- bunker sheet ----
    bcols: list[Col] = []
    if "Bunker" in fm.fields:
        bun = {n: {"Bunker": fi} for n, fi in fm.fields["Bunker"].items()}
        bused: set[str] = set()
        for kc in cat["bunker"]["keys"]:
            c = Col(header=kc["header"], bind=kc["bind"], type=kc["type"], required="YES", band="Identification",
                    note=kc.get("note", ""))
            if kc["type"] == "integer" and kc.get("digits"):
                c.min, c.max = 10 ** (kc["digits"] - 1), 10 ** kc["digits"] - 1
            if kc["type"] == "fuel":
                c.type, c.values, c.list_strict = "enum", list(fm.bunker_fuels), False
            if kc["bind"].startswith("field:"):
                bused.add(kc["bind"][6:])
            bcols.append(c)
        for ce in cat["bunker"]["columns"]:
            if "field" in ce:
                f = ce["field"]
                if f in bun:
                    bcols.append(col_for(f, bun[f], ce))
                    bused.add(f)
            else:
                bcols.append(Col(header=ce["header"], bind=ce["bind"], type=ce["type"], min=ce.get("min"),
                                 max=ce.get("max"), max_length=ce.get("max_length"), band="Bunker",
                                 warn_min=ce.get("warn_min"), warn_max=ce.get("warn_max"),
                                 note=ce.get("note", ""),
                                 required="YES" if ce.get("required") == "always" else "No"))
        for f, by_kind in bun.items():
            fi = by_kind["Bunker"]
            ent, _ = entered_only(f, by_kind)
            if f in bused or not ent or not keep(f, fi.section, _uncond_required(ent), fi.required):
                continue
            bcols.append(col_for(f, ent, None))

    # ---- extra table sheets ----
    tsheets: dict[str, list[Col]] = {}
    for tname, tdef in cat["sheets"]["tables"].items():
        if tname not in fm.tables:
            continue
        g = _group_of(tname, "", {k: v for k, v in groups.items() if tname in (v.get("tables") or [])}) or \
            next((k for k, v in groups.items() if tname in (v.get("tables") or [])), None)
        if g:
            offered.setdefault(g, {"label": groups[g]["label"], "fields": [tname], "locked": False})
            if g in off:
                continue
        tc = [Col(header="Report Date/Time", bind="link:reporttime", type="datetime", required="YES", band="Link"),
              Col(header="Form Identifier", bind="link:formIdentifier", type="enum",
                  values=[k for k in tdef["forms"] if k in fm.fields], required="YES", band="Link")]
        for c in fm.tables[tname].columns:
            if c.get("isReadOnly"):
                continue
            typ = {"select": "enum", "datetime": "datetime", "integer": "integer"}.get(c.get("type"), "decimal"
                                                                                       if c.get("type") == "decimal"
                                                                                       else "text")
            vals = [v for v in map(_opt_value, c.get("options") or []) if v] if typ == "enum" else None
            tc.append(Col(header=c.get("label") or c.get("name"), bind=f"table:{tname}:{c.get('name')}", type=typ,
                          values=vals, min=0 if typ in ("decimal", "integer") else None, band=tdef["name"],
                          precision=int(c.get("precision") or 0) if typ == "decimal" else None,
                          required="Conditional: on every row of this sheet (the form requires every column)"))
        tsheets[tdef["name"]] = tc
    return cols, bcols, tsheets, fuels, offered, notes, computed


# ---------------------------------------------------------------------------------------------
# Workbook
# ---------------------------------------------------------------------------------------------
ORANGE = "E46C0A"
FILLS = ["DCE6F1", "EBF1DE", "FDE9D9", "E4DFEC", "DAEEF3", "FDEADA", "F2F2F2", "FFF2CC"]
THIN = Side(style="thin", color="BFBFBF")


def _unique(cols: list[Col]) -> None:
    seen: dict[str, int] = {}
    for c in cols:
        if c.bind.startswith("fuel:"):
            continue
        k = re.sub(r"[^a-z0-9]", "", c.header.lower())
        if k in seen:
            c.header = f"{c.header} ({(c.section or c.band).capitalize()})"
            k = re.sub(r"[^a-z0-9]", "", c.header.lower())
            if k in seen:
                c.header = f"{c.header} [{c.bind.split(':')[-1]}]"
        seen[k] = 1


def _format_text(c: Col, tz: list[str]) -> str:
    if c.type == "datetime":
        return "dd-mm-yyyy HH:MM±HH:MM, e.g. 09-12-2024 06:30+03:00 (offset from the form's time-zone list)"
    if c.type == "latitude":
        return "DD° MM' SS\" N|S, e.g. 23° 24' 15\" N"
    if c.type == "longitude":
        return "DDD° MM' SS\" E|W, e.g. 038° 25' 14\" E"
    if c.type == "enum" and c.values:
        shown = " | ".join(c.values[:12]) + (f" … ({len(c.values)} values, see dropdown)" if len(c.values) > 12 else "")
        return shown + ("" if c.list_strict else "  (other text allowed)")
    if c.type == "port":
        return "Port name or UNLOCODE from the GeoPerform Ports list"
    parts = []
    if c.type == "integer":
        parts.append("Whole number")
    elif c.type == "decimal":
        parts.append("Number" + (f", up to {c.precision} decimals" if c.precision else ""))
    elif c.type == "text":
        parts.append("Text" + (f", max {c.max_length} characters" if c.max_length else ""))
    if c.min is not None or c.max is not None:
        parts.append(f"{c.min if c.min is not None else '…'} to {c.max if c.max is not None else '…'}")
    if c.warn_min is not None or c.warn_max is not None:
        parts.append(f"usually {c.warn_min if c.warn_min is not None else '…'} to "
                     f"{c.warn_max if c.warn_max is not None else '…'} (warning outside)")
    return ", ".join(parts)


class ListStore:
    def __init__(self, wb: Workbook):
        self.ws = wb.create_sheet("_lists")
        self.ws.sheet_state = "hidden"
        self.col = 0
        self.cache: dict[tuple, str] = {}

    def ref(self, values: list[str]) -> str:
        key = tuple(values)
        if key not in self.cache:
            self.col += 1
            for i, v in enumerate(values, start=1):
                self.ws.cell(i, self.col, v)
            L = get_column_letter(self.col)
            self.cache[key] = f"'_lists'!${L}$1:${L}${len(values)}"
        return self.cache[key]


def _add_validation(ws, c: Col, letter: str, first: int, lists: ListStore, fmt: str) -> None:
    rng = f"{letter}{first}:{letter}5000"
    dv = None
    if c.type == "enum" and c.values:
        inline = ",".join(c.values)
        if len(inline) <= INLINE_LIST_MAX and "," not in "".join(c.values) and '"' not in inline:
            dv = DataValidation(type="list", formula1=f'"{inline}"', allow_blank=True)
        else:
            dv = DataValidation(type="list", formula1=lists.ref(c.values), allow_blank=True)
        if not c.list_strict:
            dv.errorStyle = "warning"
    elif c.type in ("integer", "decimal"):
        lo = c.min if c.min is not None else -1e12
        hi = c.max if c.max is not None else 1e12
        dv = DataValidation(type="whole" if c.type == "integer" else "decimal", operator="between",
                            formula1=str(lo), formula2=str(hi), allow_blank=True)
    elif c.type == "text" and c.max_length:
        dv = DataValidation(type="textLength", operator="lessThanOrEqual", formula1=str(c.max_length),
                            allow_blank=True)
    else:
        dv = DataValidation(type="custom", formula1="TRUE", allow_blank=True)   # input message only
    dv.promptTitle = c.header[:32]
    dv.prompt = fmt[:250]
    dv.showInputMessage = True
    dv.errorTitle = "Not a valid value"
    dv.error = fmt[:220]                       # Excel's limit is 225 characters
    ws.add_data_validation(dv)
    dv.add(rng)


def write_sheet(wb: Workbook, title: str, cols: list[Col], lists: ListStore, tz: list[str], heading: str,
                freeze: str | None) -> None:
    ws = wb.create_sheet(title)
    ws.cell(1, 1, heading).font = Font(bold=True, size=12)
    band_fill: dict[str, str] = {}
    start = 0
    for i, c in enumerate(cols, start=1):
        L = get_column_letter(i)
        fill = band_fill.setdefault(c.band, FILLS[len(band_fill) % len(FILLS)])
        h = ws.cell(3, i, c.header)
        h.font = Font(bold=True)
        h.alignment = Alignment(wrap_text=True, vertical="top")
        h.fill = PatternFill("solid", fgColor=fill)
        bottom = Side(style="thick", color=ORANGE) if c.required.startswith("YES") else (
            Side(style="mediumDashed", color=ORANGE) if c.required.startswith("Conditional") else THIN)
        h.border = Border(left=THIN, right=THIN, top=THIN, bottom=bottom)
        fmt = _format_text(c, tz)
        h.comment = Comment(f"{c.required}\n{fmt}" + (f"\n{c.note}" if c.note else ""), "template")
        ws.column_dimensions[L].width = max(11, min(36, len(c.header) * 0.95 + 2))
        _add_validation(ws, c, L, 4, lists, fmt)
        # band row 2: merge consecutive columns of the same band
        if i == len(cols) or cols[i].band != c.band:
            b = ws.cell(2, start + 1, c.band)
            b.font = Font(bold=True)
            b.fill = PatternFill("solid", fgColor=fill)
            if i > start + 1:
                ws.merge_cells(start_row=2, start_column=start + 1, end_row=2, end_column=i)
            start = i
    ws.row_dimensions[3].height = 45
    if freeze:
        ws.freeze_panes = freeze


def write_readme(wb: Workbook, fm: FormModel, env: str, sheets: list[tuple[str, list[Col]]], fuels, offered,
                 opts, cat) -> None:
    ws = wb.create_sheet("README", 0)
    v = fm.meta
    rows = [
        [f"{v.get('vesselName', '')} (IMO {v.get('imo', '')}) — {env} — vessel report template"],
        [f"Generated {dt.datetime.utcnow():%d-%m-%Y %H:%M} UTC by forms-ingestion-simulator from the vessel's {env} form "
         f"(sha256 {fm.sha256[:12]}…). Template version {TEMPLATE_VERSION}."],
        [],
        ["HOW TO FILL"],
        ["1. One row per report on 'Vessel Report Template'. A report with events has a MAIN row (Event Type blank) "
         "plus one row per event with the same Report Date/Time and Form Identifier."],
        ["2. Form Identifier is Noon, Arrival or Departure. For Noon, Location says N (at sea) or S (in port)."],
        ["3. Each fuel group's header in row 2 is the form's exact fuel type. Do not rename it. A biofuel group "
         "header is 'biofuel <name>': replace <name> with the biofuel's name, which goes to the form as written."],
        ["3a. Noon In Port and Departure: enter the fuel figures on the EVENT rows (every in-port period is "
         "an event). The form rolls the report's fuel table up from the events, so the main row's fuel "
         "groups are not used. Every fuel table must balance: Start − Remaining = the sum of the 'used for' "
         "columns."],
        ["4. 'Bunker reports': one row per fuel grade per delivery."],
        ["5. Extra sheets (Fuel Changeover, Berthing Details): one row per table row, linked to its report by "
         "Report Date/Time and Form Identifier."],
        ["6. Do not rename, delete or move header cells (row 3) or the fuel-type cells (row 2). Hidden sheets "
         "_lists and _meta must stay."],
        [],
        ["CONVENTIONS"],
        ["Date/time", cat["conventions"]["datetime"]["format"] + "  e.g. " + cat["conventions"]["datetime"]["example"]
         + ". The offset must be one of: " + ", ".join(fm.timezone_labels)],
        ["Latitude", cat["conventions"]["latitude"]["format"]],
        ["Longitude", cat["conventions"]["longitude"]["format"]],
        ["Fuel types", ", ".join(fuels)],
        ["Decimals", cat["conventions"]["decimals"]],
        ["Location", "N = At Sea, S = In Port. Arrival is At Sea and Departure In Port. 'Conditional: when "
                     "Location = …' in the Mandatory column refers to this."],
        ["Calculated by the form", ("; ".join(f"{k} = {v.replace('@', '')}" for k, v in
                                              sorted(getattr(opts, 'computed', {}).items())) or "none")
         + " — no column: the module calculates these exactly as the form does."],
        [],
        ["LEGEND (row 3 underline)"],
        ["YES", "Required by the form (thick orange underline). A report missing it fails validation."],
        ["Conditional", "Required in some cases (dashed orange underline): see the Mandatory column."],
        ["No", "Optional."],
        [],
        ["OPTIONS USED"],
        ["Groups left out", ", ".join(opts.off or []) or "none"],
        ["Required fields only", "yes" if opts.required_only else "no"],
        [],
        ["COLUMN REFERENCE"],
        ["Sheet", "Column", "Header", "Form field", "Form label", "Section", "Type", "Mandatory",
         "Format / allowed values", "Used on", "Notes"],
    ]
    for r in rows:
        ws.append(r)
    hdr = ws.max_row
    for name, cols in sheets:
        for i, c in enumerate(cols, start=1):
            ws.append([name, get_column_letter(i), c.header, c.bind, c.label, c.section, c.type, c.required,
                       _format_text(c, fm.timezone_labels), c.kinds, c.note])
    for cell in ws[hdr]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DCE6F1")
    for r in (1, 4, 12, 19, 24, 28):
        ws.cell(r, 1).font = Font(bold=True, size=12 if r == 1 else 11)
    for L, w in zip("ABCDEFGHIJK", (24, 8, 34, 34, 30, 26, 10, 34, 60, 22, 50)):
        ws.column_dimensions[L].width = w


def write_meta(wb: Workbook, fm: FormModel, env: str, sheets, fuels, opts) -> None:
    ws = wb.create_sheet("_meta")
    ws.sheet_state = "hidden"
    for k, v in [("template_version", TEMPLATE_VERSION), ("generated_at_utc", dt.datetime.utcnow().isoformat()),
                 ("environment", env), ("imo", fm.meta.get("imo")), ("vessel_name", fm.meta.get("vesselName")),
                 ("vessel_code", fm.meta.get("vesselCode")), ("form_sha256", fm.sha256),
                 ("form_ids", json.dumps(fm.form_ids)), ("report_fuel_types", json.dumps(fuels)),
                 ("options", json.dumps({"off": opts.off or [], "required_only": opts.required_only,
                                         "biofuels": opts.biofuels}))]:
        ws.append([k, v])
    ws.append([])
    ws.append(["sheet", "column", "header", "bind", "type", "required"])
    for name, cols in sheets:
        for i, c in enumerate(cols, start=1):
            ws.append([name, get_column_letter(i), c.header, c.bind, c.type, c.required])


def generate(form_path: Path, out: Path, opts: argparse.Namespace) -> dict:
    cat = yaml.safe_load((REPO / "docs" / "fis-template" / "template-catalogue.yaml").read_text(encoding="utf-8"))
    fm = load_form(form_path)
    cols, bcols, tsheets, fuels, offered, notes, computed = build_plan(fm, cat, opts)
    opts.computed = computed
    for cs in [cols, bcols, *tsheets.values()]:
        _unique(cs)
    wb = Workbook()
    wb.remove(wb.active)
    lists = ListStore(wb)
    title = f"{fm.meta.get('vesselName', '')} (IMO {fm.meta.get('imo', '')}) — {opts.env}"
    write_sheet(wb, "Vessel Report Template", cols, lists, fm.timezone_labels,
                f"VESSEL REPORT TEMPLATE — {title} — one row per report (+ event rows)", "D4")
    sheets = [("Vessel Report Template", cols)]
    if bcols:
        write_sheet(wb, "Bunker reports", bcols, lists, fm.timezone_labels,
                    f"BUNKER REPORTS — {title} — one row per fuel grade per delivery", "C4")
        sheets.append(("Bunker reports", bcols))
    for name, tc in tsheets.items():
        write_sheet(wb, name, tc, lists, fm.timezone_labels, f"{name.upper()} — {title}", "C4")
        sheets.append((name, tc))
    ft = wb.create_sheet("Fuel Types")
    ft.append(["Report fuel types (fuel-group headers)", "Bunker fuel types (Fuel Grade)"])
    for i in range(max(len(fm.report_fuels), len(fm.bunker_fuels))):
        ft.append([fm.report_fuels[i] if i < len(fm.report_fuels) else None,
                   fm.bunker_fuels[i] if i < len(fm.bunker_fuels) else None])
    ft.column_dimensions["A"].width = ft.column_dimensions["B"].width = 40
    write_readme(wb, fm, opts.env, sheets, fuels, offered, opts, cat)
    write_meta(wb, fm, opts.env, sheets, fuels, opts)
    wb.move_sheet("_lists", offset=len(wb.sheetnames))
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return {"out": str(out), "report_cols": len(cols), "bunker_cols": len(bcols),
            "table_sheets": {k: len(v) for k, v in tsheets.items()},
            "required_report": sum(c.required.startswith("YES") for c in cols),
            "conditional_report": sum(c.required.startswith("Conditional") for c in cols),
            "fuels": fuels, "bunker_fuels": fm.bunker_fuels, "forms": fm.form_ids,
            "groups_offered": {k: {"label": v["label"], "locked": v["locked"], "n": len(v["fields"])}
                               for k, v in offered.items()},
            "notes": notes}


def main(argv=None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--form", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--env", default="PROD", choices=["PROD", "UAT"])
    ap.add_argument("--fuels", help="comma-separated subset of the form's fuel types (default: all)")
    ap.add_argument("--biofuels", type=int, default=0, help="number of biofuel groups to add")
    ap.add_argument("--off", type=lambda s: [x.strip() for x in s.split(",") if x.strip()],
                    help="option groups to leave out (catalogue 'groups' keys)")
    ap.add_argument("--required-only", action="store_true")
    opts = ap.parse_args(argv)
    form = Path(opts.form)
    if not form.is_absolute():
        form = REPO / form
    print(json.dumps(generate(form, Path(opts.out), opts), indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()

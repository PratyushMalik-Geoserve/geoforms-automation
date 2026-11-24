"""Parse a GeoServe offline form HTML into a structured spec.

The HTML *is* the source of truth for the form: field names, types, select
options, hidden metadata (refId, principalId, version, ...), table columns, and
the recipient e-mail. Reading it at runtime means the pipeline auto-tracks form
updates — replace the HTML and the metadata/options follow.

Only the standard library + regex is used (the form is well-structured XHTML and
we only need a handful of attributes; a full HTML parser is overkill for 11 MB).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

# Hidden/readonly metadata fields that travel INTO the encrypted form object.
META_NAMES = [
    "imo", "vesselName", "vesselCode", "formIdentifier", "reportName",
    "version", "refId", "clientIds", "principalId", "isBarge", "clientName",
]

# Fallbacks if the HTML scrape can't find the recipients.
DEFAULT_GENERAL_EMAIL = "forms@geoserves.com"
DEFAULT_ABB_EMAIL = "forms.abb.prod@geoserves.com"


@dataclass
class FieldSpec:
    name: str
    type: str                      # data-field-type: text|select|decimal|integer|datetime|textarea|checkbox|table
    label: str = ""
    section: str = ""
    required: bool = False
    options: list[str] = field(default_factory=list)   # select option VALUES (non-empty)
    table_columns: list[str] = field(default_factory=list)  # for type == table

    @property
    def is_table(self) -> bool:
        return self.type == "table"

    @property
    def is_select(self) -> bool:
        return self.type == "select"


@dataclass
class FormSpec:
    form_id: str
    metadata: dict[str, str]
    fields: dict[str, FieldSpec]
    recipient_general: str = DEFAULT_GENERAL_EMAIL
    recipient_abb: str = DEFAULT_ABB_EMAIL
    # UTC offsets (minutes) in the form's time-zone dropdown (window.TimeZoneList).
    # None = the HTML has no list (then no offset check is possible).
    timezone_offsets: frozenset[int] | None = None

    def field_names(self) -> list[str]:
        return list(self.fields)

    def recipient_for(self, client_name: str) -> str:
        return self.recipient_abb if (client_name or "").lower() == "abb" else self.recipient_general


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #
_FORM_OPEN = '<form id="{fid}">'


def _extract_form_section(html: str, form_id: str) -> str:
    start = html.find(f'<form id="{form_id}"')
    if start == -1:
        raise ValueError(f"Form id '{form_id}' not found in HTML.")
    end = html.find("</form>", start)
    if end == -1:
        raise ValueError(f"No closing </form> for '{form_id}'.")
    return html[start:end]


def _extract_recipients(html: str) -> tuple[str, str]:
    general, abb = DEFAULT_GENERAL_EMAIL, DEFAULT_ABB_EMAIL
    # Pattern in the bundle: `... EmailId = "someone@domain"`
    for m in re.finditer(r'EmailId\s*=\s*"([^"@]+@[^"]+)"', html):
        addr = m.group(1)
        if "abb" in addr.lower():
            abb = addr
        else:
            general = addr
    return general, abb


_CONTAINER_RE = re.compile(
    r'data-field-name="([^"]*)"\s+data-field-type="([^"]*)"(?:\s+data-field-label="([^"]*)")?'
)


def _find_section(pos: int, sections: list[tuple[int, str]]) -> str:
    cur = ""
    for p, name in sections:
        if p <= pos:
            cur = name
        else:
            break
    return cur


def _select_options(section_html: str, field_name: str) -> list[str]:
    """Return the non-empty <option value=...> values for a select by name/id."""
    m = re.search(
        r'<select[^>]*\b(?:id|name)="' + re.escape(field_name) + r'"[\s\S]*?</select>',
        section_html,
    )
    if not m:
        return []
    return [v for v in re.findall(r'<option value="([^"]*)"', m.group(0)) if v != ""]


def _table_columns(section_html: str, field_name: str) -> list[str]:
    """Return the thead data-field column names for a table by name."""
    m = re.search(
        r'<table[^>]*\bname="' + re.escape(field_name) + r'"[\s\S]*?</thead>',
        section_html,
    )
    if not m:
        return []
    return re.findall(r'data-field="([^"]+)"', m.group(0))


def _is_required(section_html: str, field_name: str) -> bool:
    # Look at the first input/select/textarea with this name.
    m = re.search(
        r'<(?:input|select|textarea)[^>]*\bname="' + re.escape(field_name) + r'"[^>]*>',
        section_html,
    )
    if not m:
        return False
    tag = m.group(0)
    return ("required" in tag) or ('class="mandatory"' in tag) or ("mandatory" in tag)


def parse_form(html: str, form_id: str) -> FormSpec:
    section = _extract_form_section(html, form_id)

    # metadata
    metadata: dict[str, str] = {}
    for name in META_NAMES:
        m = re.search(
            r'<input[^>]*\bname="' + re.escape(name) + r'"[^>]*\bvalue="([^"]*)"',
            section,
        )
        if not m:  # value may precede name for a couple of fields
            m = re.search(
                r'<input[^>]*\bvalue="([^"]*)"[^>]*\bname="' + re.escape(name) + r'"',
                section,
            )
        if m:
            metadata[name] = m.group(1)

    # fields
    legend_pat = re.compile(r"<legend[^>]*>([^<]*)</legend>")
    sections = [(m.start(), m.group(1).strip()) for m in legend_pat.finditer(section)]

    fields: dict[str, FieldSpec] = {}
    for m in _CONTAINER_RE.finditer(section):
        name, ftype, label = m.group(1), m.group(2), (m.group(3) or "")
        if name in fields:
            continue
        sect = _find_section(m.start(), sections)
        spec = FieldSpec(name=name, type=ftype, label=label, section=sect)
        if spec.is_select:
            spec.options = _select_options(section, name)
        if spec.is_table:
            spec.table_columns = _table_columns(section, name)
        spec.required = _is_required(section, name)
        fields[name] = spec

    general, abb = _extract_recipients(html)
    return FormSpec(
        form_id=form_id, metadata=metadata, fields=fields,
        recipient_general=general, recipient_abb=abb,
        timezone_offsets=_timezone_offsets(html),
    )


_DT_WITH_OFFSET = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?([+-])(\d{2}):(\d{2})$")
# the report's own date/time: an invalid offset here HOLDS the whole form
PRIMARY_DATETIME_FIELDS = ("reporttime",)


def enforce_timezone_offsets(fo: dict, spec: FormSpec) -> tuple[str | None, list[str]]:
    """Allow only offsets the form's dropdown offers. Every 'YYYY-MM-DDTHH:MM[:SS]±HH:MM'
    string in the form object (top level and table rows) is checked against
    spec.timezone_offsets:
      * the report's own time (PRIMARY_DATETIME_FIELDS) -> returns a hold reason; the
        caller must not send the form;
      * any other datetime -> the value is removed (left blank) and named in the
        returned notes, so one bad secondary time never reaches the form.
    Returns (hold_reason or None, notes). fo is changed in place."""
    allowed = spec.timezone_offsets
    if not allowed:
        return None, []
    hold, notes = None, []

    def bad(v) -> int | None:
        m = _DT_WITH_OFFSET.match(v) if isinstance(v, str) else None
        if not m:
            return None
        off = (int(m.group(2)) * 60 + int(m.group(3))) * (1 if m.group(1) == "+" else -1)
        return None if off in allowed else off

    def label(off: int) -> str:
        return f"{'+' if off >= 0 else '-'}{abs(off) // 60:02d}:{abs(off) % 60:02d}"

    def walk(obj, path: str):
        nonlocal hold
        items = obj.items() if isinstance(obj, dict) else enumerate(obj)
        for k, v in list(items):
            p = f"{path}.{k}" if path else str(k)
            if isinstance(v, (dict, list)):
                walk(v, p)
                continue
            off = bad(v)
            if off is None:
                continue
            if not path and k in PRIMARY_DATETIME_FIELDS:
                hold = (f"{k} {v}: offset {label(off)} is not in the form's time-zone list "
                        f"(GMT-12:00..GMT+14:00)")
            else:
                if isinstance(obj, dict):
                    del obj[k]
                else:
                    obj[k] = ""
                notes.append(f"{p} {v}: offset {label(off)} not in the form's time-zone list - left blank")

    walk(fo, "")
    return hold, notes


def _timezone_offsets(html: str) -> frozenset[int] | None:
    """The offsets the form's time-zone dropdown offers: window.TimeZoneList =
    [{"value": -720, "label": "GMT-12:00"}, ...] (minutes). 41 values from -12:00 to
    +14:00 in the current forms, including -09:30, +05:45, +12:45 and the like."""
    import json

    m = re.search(r"\bTimeZoneList\s*=\s*(\[.*?\])\s*[;,\n]", html, re.S)
    if not m:
        return None
    try:
        return frozenset(int(x["value"]) for x in json.loads(m.group(1)))
    except (ValueError, KeyError, TypeError):
        return None


@lru_cache(maxsize=8)
def load_formspec(html_path: str, form_id: str) -> FormSpec:
    """The form spec of a vessel's form HTML. Refuses a form that carries only the
    hidden header (imo, refId, ...) and no report fields: every report built from
    it would go out empty (2026-10-27: EAGLE LYON's first form was such a shell)."""
    html = Path(html_path).read_text(encoding="utf-8", errors="replace")
    spec = parse_form(html, form_id)
    if all(name in META_NAMES for name in spec.fields):
        raise ValueError(
            f"{Path(html_path).name}: {form_id} has no report fields, only the hidden header "
            f"({len(spec.fields)} fields) - the form HTML is incomplete; nothing is built or "
            f"sent for this vessel until it is replaced with the full form")
    return spec

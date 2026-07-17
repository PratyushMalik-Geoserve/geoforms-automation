"""Build the e-mail: subject, recipient, human-readable body + encrypted block,
and a ready-to-send .eml (for dry runs / manual sending).

The readable layout mirrors the form's own PreviewControl output so the message
looks identical to one produced by clicking Submit + "Open in mail". The
machine-readable part the ingestion needs is the BEGIN/END GEOFORM FORM DATA
block containing the code.
"""
from __future__ import annotations

import html as _html
import re
from datetime import datetime

from .codegen import BEGIN_MARKER, END_MARKER
from .formspec import FormSpec

# Metadata / helper field names that are NOT rendered in the readable section.
_SKIP_IN_BODY = {
    "imo", "vesselName", "vesselCode", "formIdentifier", "reportName", "version",
    "refId", "clientIds", "principalId", "isBarge", "clientName",
}


def _decamel(name: str) -> str:
    return re.sub(r"([A-Z])", r" \1", name).strip().title()


def subject_for(form_object: dict, prefix: str = "Geoserve Forms") -> str:
    parts = []
    if form_object.get("vesselName"):
        parts.append(form_object["vesselName"])
    if form_object.get("reportName"):
        parts.append(form_object["reportName"])
    rt = form_object.get("reporttime")
    if rt:
        d = _report_date(rt)
        if d:
            parts.append(d)
    return f"{prefix}: {' - '.join(parts)}" if parts else prefix


def _report_date(reporttime: str) -> str | None:
    """'2026-07-13T12:00:00-03:00' -> '13-07-2026' (matches the form's display)."""
    try:
        dt = datetime.fromisoformat(str(reporttime))
    except ValueError:
        head = str(reporttime)[:10]
        try:
            dt = datetime.fromisoformat(head)
        except ValueError:
            return None
    return dt.strftime("%d-%m-%Y")


def readable_body(spec: FormSpec, form_object: dict) -> str:
    """Human-readable field dump, grouped by the form's sections."""
    lines: list[str] = [
        "--------------- BEGIN FORM DETAILS -----------------",
        f"Report: {form_object.get('formIdentifier', '')}",
        "",
        "----------------- VESSEL DETAILS -------------------",
        f"Vessel Name: {form_object.get('vesselName', '')}",
        f"IMO Number: {form_object.get('imo', '')}",
        f"Vessel Code: {form_object.get('vesselCode', '')}",
        f"Principal ID: {form_object.get('clientName', '')}",
        "",
    ]

    # group filled fields by their section, preserving form order
    by_section: dict[str, list[str]] = {}
    order: list[str] = []
    for name, fspec in spec.fields.items():
        if name in _SKIP_IN_BODY or name not in form_object:
            continue
        val = form_object[name]
        sect = fspec.section or "DETAILS"
        if sect not in by_section:
            by_section[sect] = []
            order.append(sect)
        label = fspec.label or _decamel(name)
        if fspec.is_table and isinstance(val, list):
            by_section[sect].append(f"{label}:")
            for i, rowobj in enumerate(val, 1):
                cells = ", ".join(f"{k}: {v}" for k, v in rowobj.items())
                by_section[sect].append(f"  ({i}) {cells}")
        else:
            by_section[sect].append(f"{label}: {val}")

    for sect in order:
        if sect in ("Vessel", "Instructions"):
            continue
        lines.append(sect)
        lines.extend(by_section[sect])
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def dialog_content(spec: FormSpec, form_object: dict, code: str) -> str:
    """Readable body + the BEGIN/END encrypted block (== the form's dialog)."""
    body = readable_body(spec, form_object)
    return "\n".join([body.rstrip(), "", BEGIN_MARKER, code, END_MARKER]) + "\n"


def content_to_html(content: str) -> str:
    """Replicate generateAndDownloadEml: readable part as <br>, the GEOFORM block
    inside a <pre>."""
    esc = _html.escape
    if BEGIN_MARKER in content:
        head, _, tail = content.partition(BEGIN_MARKER)
        block = BEGIN_MARKER + tail
        return (
            '<html><body style="font-family: Calibri, Arial, sans-serif; font-size: 11pt;">'
            + esc(head.rstrip()).replace("\n", "<br>")
            + '<br><pre style="font-family: Consolas, monospace; font-size:10pt; white-space: pre-wrap;">\n'
            + esc(block)
            + "\n</pre></body></html>"
        )
    return (
        '<html><body style="font-family: Calibri, Arial, sans-serif; font-size: 11pt;">'
        + esc(content).replace("\n", "<br>")
        + "</body></html>"
    )


def build_eml(to: str, subject: str, content: str, cc: str = "", as_html: bool = True) -> str:
    """A self-contained .eml (RFC 822, X-Unsent) — double-click to open in a
    mail client, or inspect in a dry run."""
    headers = [f"To: {to}"]
    if cc:
        headers.append(f"Cc: {cc}")
    headers += [f"Subject: {subject}", "MIME-Version: 1.0", "X-Unsent: 1"]
    if as_html:
        headers += ["Content-Type: text/html; charset=UTF-8", "Content-Transfer-Encoding: 8bit", ""]
        body = content_to_html(content)
    else:
        headers += ["Content-Type: text/plain; charset=UTF-8", "Content-Transfer-Encoding: 8bit", ""]
        body = content
    return "\r\n".join(headers) + "\r\n" + body.replace("\r\n", "\n").replace("\n", "\r\n")

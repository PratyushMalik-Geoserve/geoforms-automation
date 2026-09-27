"""Read a filled-in vessel workbook into structured reports + bunker rows.

Columns are resolved by their HEADER NAME, never by a fixed position, so adding,
removing or reordering columns for another vessel does not break the mapping:

  * the template header row is found by locating the 'Report Date/Time' label;
  * each fuel-grade block is found by locating a 'Start (MT)' header, its grade
    label read from the row above, and its span running to the next block;
  * the Bunker sheet's data start is found by locating the first real date in the
    'Delivery Date' column, with the most specific header cell naming each column.

Label matching is case/punctuation-insensitive with a unique-containment fallback
(so 'Density' still matches a 'Density (MT/m3)' header).

One *report* is a group of rows sharing (IMO, Report Date/Time): exactly one MAIN
row (blank Event Type) carrying the common data, plus zero or more EVENT rows.

Every row is checked for the four key columns (IMO, Form Identifier, Report
Date/Time, Voyage No). Rows with a gap are recorded as a `RowIssue` carrying the
1-based EXCEL row number so an analyst can find and fix them; a report with any
such row is never sent.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date as _date
from datetime import datetime
from pathlib import Path
from typing import Any

# Defaults, overridden by mappings/excel/columns.yaml.
_D_REPORT_DT = "Report Date/Time"
_D_ROBSTART = "Start (MT)"
_D_EVENT_TYPE = "Event Type"
_HEADER_SCAN_ROWS = 10

_DT_FORMATS = ("%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d-%m-%Y",
               "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
               "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y")


def _clean(v: Any) -> Any:
    """NaN / empty-string -> None; strip strings; leave numbers/Timestamps as-is."""
    try:
        import pandas as pd
        if v is None or (not isinstance(v, str) and pd.isna(v)):
            return None
    except Exception:
        if v is None:
            return None
    if isinstance(v, str):
        s = v.strip()
        return s or None
    return v


def _norm(s: Any) -> str:
    """Normalise a header label for matching: lowercase, non-alphanumerics -> space."""
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def _norm_datetime(v: Any) -> str:
    """Delivery date-time canonicalised to 'YYYY-MM-DDTHH:MM:SS' for the bunker
    dedup key, so the same delivery keys identically however the sheet stores it
    (a date-only cell keys at T00:00:00). Any timezone suffix is dropped so the
    wall-clock reading is what identifies the delivery."""
    if v is None:
        return ""
    if hasattr(v, "to_pydatetime"):
        try:
            v = v.to_pydatetime()
        except Exception:
            pass
    dt: datetime | None = None
    if isinstance(v, datetime):
        dt = v
    elif isinstance(v, _date):
        dt = datetime(v.year, v.month, v.day)
    else:
        s = str(v).strip().split("+")[0].strip()
        for fmt in _DT_FORMATS:
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return str(v).strip()
    return dt.replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M:%S")


@dataclass
class ColumnIndex:
    """Resolves a header name to a column index (exact, then unique containment)."""
    by_label: dict[str, int] = field(default_factory=dict)

    def add(self, label: Any, idx: int) -> None:
        k = _norm(label)
        if k and k not in self.by_label:
            self.by_label[k] = idx

    def col(self, label: Any) -> int | None:
        if label is None:
            return None
        key = _norm(label)
        if not key:
            return None
        if key in self.by_label:
            return self.by_label[key]
        hits = {i for lab, i in self.by_label.items() if key in lab or lab in key}
        return hits.pop() if len(hits) == 1 else None

    def value(self, cells: dict[int, Any], label: Any) -> Any:
        c = self.col(label)
        return None if c is None else cells.get(c)


@dataclass
class FuelBlock:
    grade: str
    cols: ColumnIndex


@dataclass
class TemplateLayout:
    header_row: int
    data_start: int
    cols: ColumnIndex                       # the unique region (before fuel blocks)
    fuel_blocks: list[FuelBlock] = field(default_factory=list)


@dataclass
class RowIssue:
    """A data row missing one or more of the four key columns."""
    excel_row: int                          # 1-based, as shown in Excel
    missing: list[str]                      # the column NAMES that are empty
    context: dict[str, Any]                 # the key values that ARE present

    def describe(self) -> str:
        have = ", ".join(f"{k}={v!r}" for k, v in self.context.items() if v is not None)
        return (f"Excel row {self.excel_row}: missing "
                f"{', '.join(self.missing)}" + (f"  [{have}]" if have else ""))


@dataclass
class ReportGroup:
    imo: str
    report_dt_raw: Any
    form_identifier: str
    main: dict[int, Any]
    events: list[dict[int, Any]] = field(default_factory=list)
    main_row_no: int = 0
    issues: list[RowIssue] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.imo}|{self.report_dt_raw}"


@dataclass
class BunkerRow:
    imo: str
    supplier: Any = None
    port: Any = None
    country: Any = None
    fuel_grade: Any = None
    delivery_dt_raw: Any = None
    qty_ship: Any = None
    qty_bdn: Any = None
    density: Any = None
    viscosity: Any = None
    sulphur: Any = None
    excel_row: int = 0

    @property
    def key(self) -> str:
        return f"{self.imo}|{self.fuel_grade}|{_norm_datetime(self.delivery_dt_raw)}"


@dataclass
class WorkbookData:
    reports: list[ReportGroup]
    bunkers: list[BunkerRow]
    imo: str | None
    layout: TemplateLayout
    orphan_issues: list[RowIssue] = field(default_factory=list)


def _row_cells(series) -> dict[int, Any]:
    return {i: _clean(series.iloc[i]) for i in range(len(series))}


def _find_sheet(sheet_names: list[str], needle: str) -> str | None:
    for name in sheet_names:
        if needle.lower() in name.lower():
            return name
    return None


# --------------------------------------------------------------------------- #
# Layout detection
# --------------------------------------------------------------------------- #
def _labels_of_row(raw, r: int) -> list[Any]:
    row = raw.iloc[r]
    return [_clean(row.iloc[c]) for c in range(raw.shape[1])]


def build_template_layout(raw, colmap: dict) -> TemplateLayout:
    keyc = colmap.get("key_columns") or {}
    rdt_label = keyc.get("report_datetime", _D_REPORT_DT)
    robstart_label = (colmap.get("fuel_block") or {}).get("robstart", _D_ROBSTART)

    header_row = None
    for r in range(min(_HEADER_SCAN_ROWS, len(raw))):
        if any(_norm(l) == _norm(rdt_label) for l in _labels_of_row(raw, r) if l is not None):
            header_row = r
            break
    if header_row is None:
        raise ValueError(
            f"Could not locate the template header row: no '{rdt_label}' cell found "
            f"in the first {_HEADER_SCAN_ROWS} rows.")

    labels = _labels_of_row(raw, header_row)
    bases = [c for c, l in enumerate(labels)
             if l is not None and _norm(l) == _norm(robstart_label)]
    first_base = bases[0] if bases else raw.shape[1]

    # Each block runs to the next block. The LAST block has no next one: it ends
    # at the first header that is not one of the previous block's labels, so
    # vessel-specific columns placed after the fuel blocks (e.g. the LNG boil-off /
    # cargo-tank columns) resolve as ordinary scalar columns. With a single block
    # there is no shape to compare against, so it runs to the end of the sheet.
    ends = bases[1:] + [raw.shape[1]]
    tail_start = raw.shape[1]
    if len(bases) >= 2:
        shape = {_norm(l) for l in labels[bases[-2]:bases[-1]] if l is not None}
        c = bases[-1] + 1
        while c < raw.shape[1] and (labels[c] is None or _norm(labels[c]) in shape):
            c += 1
        ends[-1] = tail_start = c

    cols = ColumnIndex()
    for c in list(range(first_base)) + list(range(tail_start, raw.shape[1])):
        if labels[c] is not None:
            cols.add(labels[c], c)

    grade_labels = _labels_of_row(raw, header_row - 1) if header_row > 0 else []
    blocks: list[FuelBlock] = []
    for n, base in enumerate(bases):
        end = ends[n]
        grade = grade_labels[base] if base < len(grade_labels) else None
        if grade is None:
            continue                     # unlabelled/spare block -> ignored
        bc = ColumnIndex()
        for c in range(base, end):
            if labels[c] is not None:
                bc.add(labels[c], c)
        blocks.append(FuelBlock(grade=str(grade).strip(), cols=bc))

    return TemplateLayout(header_row=header_row, data_start=header_row + 1,
                          cols=cols, fuel_blocks=blocks)


def _build_bunker_layout(raw, colmap: dict) -> tuple[int, ColumnIndex]:
    """(data_start, columns) for the Bunker sheet."""
    bmap = colmap.get("bunker") or {}
    delivery_label = bmap.get("delivery_datetime", "Delivery Date")

    dcol = None
    for r in range(min(_HEADER_SCAN_ROWS, len(raw))):
        for c, l in enumerate(_labels_of_row(raw, r)):
            if l is not None and (_norm(l) == _norm(delivery_label)
                                  or _norm(delivery_label) in _norm(l)):
                dcol = c
                break
        if dcol is not None:
            break
    if dcol is None:
        raise ValueError(f"Bunker sheet: no '{delivery_label}' header found.")

    # data starts at the first row whose Delivery Date cell holds a real date
    data_start = None
    for r in range(len(raw)):
        v = _clean(raw.iloc[r].iloc[dcol])
        if v is None:
            continue
        if hasattr(v, "date") or (re.search(r"\d{2,4}", str(v))
                                  and _norm_datetime(v) != str(v).strip()):
            data_start = r
            break
    if data_start is None:
        data_start = min(len(raw), 4)

    cols = ColumnIndex()
    for c in range(raw.shape[1]):
        label = None
        for r in range(data_start):                 # most specific (lowest) header wins
            v = _clean(raw.iloc[r].iloc[c])
            if v is not None:
                label = v
        if label is not None:
            cols.add(label, c)
    return data_start, cols


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #
def read_workbook(path: Path, colmap: dict | None = None) -> WorkbookData:
    """Parse a workbook. The file handle is always closed before returning, so the
    caller can move/rename the file afterwards (Windows locks open handles)."""
    import pandas as pd

    colmap = colmap or {}
    keyc = colmap.get("key_columns") or {}
    imo_label = keyc.get("imo", "IMO Number")
    rdt_label = keyc.get("report_datetime", _D_REPORT_DT)
    fi_label = keyc.get("form_identifier", "Form Identifier")
    voy_label = keyc.get("voyage_number", "Voyage No")
    ev = colmap.get("events") or {}
    ev_label = ev.get("event_type", _D_EVENT_TYPE)
    ev_start_label = ev.get("startTime", "Event Start Date/Time")

    with pd.ExcelFile(path) as xl:
        names = list(xl.sheet_names)
        tmpl = _find_sheet(names, "Vessel Report Template") or _find_sheet(names, "template")
        if tmpl is None:
            raise ValueError(f"No 'Vessel Report Template' sheet in {path.name}")
        raw = pd.read_excel(xl, sheet_name=tmpl, header=None)
        bunker_sheet = _find_sheet(names, "Bunker")
        braw = pd.read_excel(xl, sheet_name=bunker_sheet, header=None) if bunker_sheet else None

    layout = build_template_layout(raw, colmap)
    c_imo = layout.cols.col(imo_label)
    c_rdt = layout.cols.col(rdt_label)
    c_fi = layout.cols.col(fi_label)
    c_voy = layout.cols.col(voy_label)
    c_ev = layout.cols.col(ev_label)
    c_evs = layout.cols.col(ev_start_label)
    if c_imo is None or c_rdt is None:
        raise ValueError(f"Template is missing an '{imo_label}' or '{rdt_label}' column.")

    # The four key columns every data row must carry.
    key_checks = [(imo_label, c_imo), (fi_label, c_fi),
                  (rdt_label, c_rdt), (voy_label, c_voy)]

    data = raw.iloc[layout.data_start:]

    def _imo_str(v: Any) -> str:
        s = str(v).strip()
        return s[:-2] if s.endswith(".0") else s

    file_imo: str | None = None
    orphan_issues: list[RowIssue] = []
    # gkey -> list of (cells, excel_row, missing)
    groups: dict[tuple, list[tuple[dict[int, Any], int, list[str]]]] = {}
    order: list[tuple] = []

    for offset, (_, r) in enumerate(data.iterrows()):
        excel_row = layout.data_start + offset + 1          # 1-based Excel row
        cells = _row_cells(r)
        if all(v is None for v in cells.values()):
            continue                                        # blank spacer row
        missing = [label for label, col in key_checks
                   if col is None or cells.get(col) is None]
        imo, rdt = cells.get(c_imo), cells.get(c_rdt)
        ctx = {
            imo_label: imo,
            fi_label: cells.get(c_fi) if c_fi is not None else None,
            rdt_label: rdt,
            voy_label: cells.get(c_voy) if c_voy is not None else None,
        }
        if imo is None or rdt is None:
            # cannot be attributed to a report at all
            orphan_issues.append(RowIssue(excel_row, missing, ctx))
            continue
        imo_s = _imo_str(imo)
        if file_imo is None:
            file_imo = imo_s
        gkey = (imo_s, str(rdt))
        if gkey not in groups:
            groups[gkey] = []
            order.append(gkey)
        groups[gkey].append((cells, excel_row, missing))

    reports: list[ReportGroup] = []
    for gkey in order:
        rows = groups[gkey]
        mains = [t for t in rows if c_ev is None or t[0].get(c_ev) is None]
        events = [t for t in rows if c_ev is not None and t[0].get(c_ev) is not None]
        main_cells, main_row_no, _ = mains[0] if mains else rows[0]
        if c_evs is not None:
            events.sort(key=lambda t: str(t[0].get(c_evs) or ""))
        issues = [RowIssue(row_no, miss, {
            imo_label: cells.get(c_imo),
            fi_label: cells.get(c_fi) if c_fi is not None else None,
            rdt_label: cells.get(c_rdt),
            voy_label: cells.get(c_voy) if c_voy is not None else None,
        }) for cells, row_no, miss in rows if miss]
        reports.append(ReportGroup(
            imo=gkey[0], report_dt_raw=main_cells.get(c_rdt),
            form_identifier=str((main_cells.get(c_fi) if c_fi is not None else "") or "").strip(),
            main=main_cells, events=[t[0] for t in events],
            main_row_no=main_row_no, issues=issues,
        ))

    bunkers = _read_bunkers(braw, colmap, file_imo) if braw is not None else []
    return WorkbookData(reports=reports, bunkers=bunkers, imo=file_imo,
                        layout=layout, orphan_issues=orphan_issues)


def _read_bunkers(braw, colmap: dict, file_imo: str | None) -> list[BunkerRow]:
    bmap = colmap.get("bunker") or {}
    if braw is None or braw.empty:
        return []
    data_start, cols = _build_bunker_layout(braw, colmap)

    def lab(name: str, default: str) -> str:
        return bmap.get(name, default)

    out: list[BunkerRow] = []
    for i in range(data_start, len(braw)):
        cells = _row_cells(braw.iloc[i])
        grade = cols.value(cells, lab("fuel_grade", "Fuel Grade"))
        delivery = cols.value(cells, lab("delivery_datetime", "Delivery Date"))
        if grade is None or delivery is None:
            continue                              # not a real delivery row
        out.append(BunkerRow(
            imo=str(file_imo or "").strip(),
            supplier=cols.value(cells, lab("supplier", "Supplier")),
            port=cols.value(cells, lab("port", "Port")),
            country=cols.value(cells, lab("country", "Country")),
            fuel_grade=grade, delivery_dt_raw=delivery,
            qty_ship=cols.value(cells, lab("qty_ship", "Ship")),
            qty_bdn=cols.value(cells, lab("qty_bdn", "BDN")),
            density=cols.value(cells, lab("density", "Density")),
            viscosity=cols.value(cells, lab("viscosity", "Viscosity")),
            sulphur=cols.value(cells, lab("sulphur", "Sulphur")),
            excel_row=i + 1,
        ))
    return out

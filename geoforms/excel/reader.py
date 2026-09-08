"""Read a filled-in vessel workbook into structured reports + bunker rows.

The `Vessel Report Template` sheet has a title row (0) and two header rows (1-2);
data starts at row 3. One *report* is a group of rows sharing (IMO, Report
Date/Time): exactly one MAIN row (blank Event Type) carrying the common data, plus
zero or more EVENT rows. The `Bunker reports` sheet has a 3-tier header; data
starts at row 4.

Cells are returned by 0-based column index with NaN/blank normalised to None.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ---- Column indices in the Vessel Report Template sheet --------------------
IMO_COL, VOY_COL, RDT_COL, FI_COL = 0, 3, 8, 9
EVENT_TYPE_COL = 80
EVENT_START_DT_COL, EVENT_END_DT_COL = 84, 85
TEMPLATE_DATA_START = 3

# Repeating fuel-grade consumption blocks: 17 columns each, from col 100.
FUEL_BLOCK_BASE = 100
FUEL_BLOCK_WIDTH = 17
FUEL_BLOCK_COUNT = 4
FUEL_LABEL_ROW = 1   # row 1 carries each block's grade label

# ---- Column indices in the Bunker reports sheet ----------------------------
B_SUPPLIER, B_PORT, B_COUNTRY, B_GRADE, B_DELIVERY = 1, 2, 3, 4, 5
B_QTY_SHIP, B_QTY_BDN, B_DENSITY, B_VISCOSITY, B_SULPHUR = 6, 7, 8, 9, 10
BUNKER_DATA_START = 4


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


def _row_cells(series) -> dict[int, Any]:
    return {i: _clean(series.iloc[i]) for i in range(len(series))}


def _norm_date(v: Any) -> str:
    """Delivery date normalised to YYYY-MM-DD for the bunker dedup key, so a
    date-only sheet and a later date+time sheet dedupe the same delivery."""
    if v is None:
        return ""
    if hasattr(v, "date"):                       # pandas Timestamp / datetime
        try:
            return v.date().isoformat()
        except Exception:
            pass
    s = str(v).strip()
    from datetime import datetime
    for fmt in ("%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d-%m-%Y",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            return datetime.strptime(s.split("+")[0].strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return s


@dataclass
class ReportGroup:
    imo: str
    report_dt_raw: Any
    form_identifier: str
    main: dict[int, Any]
    events: list[dict[int, Any]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.imo}|{self.report_dt_raw}"


@dataclass
class BunkerRow:
    imo: str
    supplier: Any
    port: Any
    country: Any
    fuel_grade: Any
    delivery_dt_raw: Any
    qty_ship: Any
    qty_bdn: Any
    density: Any
    viscosity: Any
    sulphur: Any

    @property
    def key(self) -> str:
        return f"{self.imo}|{self.fuel_grade}|{_norm_date(self.delivery_dt_raw)}"


def _find_sheet(xl, needle: str) -> str | None:
    for name in xl.sheet_names:
        if needle.lower() in name.lower():
            return name
    return None


def read_workbook(path: Path):
    """Return (reports, bunkers, file_imo, fuel_blocks). Reports are grouped and
    ordered by Report Date/Time; event rows are ordered by event start time.
    fuel_blocks is [(base_col, grade_label), ...] for the labelled blocks."""
    import pandas as pd

    xl = pd.ExcelFile(path)
    tmpl_name = _find_sheet(xl, "Vessel Report Template") or _find_sheet(xl, "template")
    if tmpl_name is None:
        raise ValueError(f"No 'Vessel Report Template' sheet in {path.name}")
    raw = pd.read_excel(path, sheet_name=tmpl_name, header=None)
    data = raw.iloc[TEMPLATE_DATA_START:].reset_index(drop=True)

    # Fuel-grade labels from row 1, one per 17-col block.
    fuel_blocks: list[tuple[int, str]] = []
    if len(raw) > FUEL_LABEL_ROW:
        row1 = raw.iloc[FUEL_LABEL_ROW]
        for n in range(FUEL_BLOCK_COUNT):
            base = FUEL_BLOCK_BASE + n * FUEL_BLOCK_WIDTH
            label = _clean(row1.iloc[base]) if base < len(row1) else None
            if label is not None:
                fuel_blocks.append((base, str(label).strip()))

    # file IMO = the single non-empty IMO value in the sheet
    file_imo: str | None = None
    for _, r in data.iterrows():
        v = _clean(r.iloc[IMO_COL])
        if v is not None:
            file_imo = str(v).strip()
            if file_imo.endswith(".0"):
                file_imo = file_imo[:-2]
            break

    groups: dict[tuple, list[dict[int, Any]]] = {}
    order: list[tuple] = []
    for _, r in data.iterrows():
        cells = _row_cells(r)
        imo, rdt = cells.get(IMO_COL), cells.get(RDT_COL)
        if imo is None or rdt is None:
            continue  # unidentifiable row: no key
        imo_s = str(imo).strip()
        if imo_s.endswith(".0"):
            imo_s = imo_s[:-2]
        gkey = (imo_s, str(rdt))
        if gkey not in groups:
            groups[gkey] = []
            order.append(gkey)
        groups[gkey].append(cells)

    reports: list[ReportGroup] = []
    for gkey in order:
        rows = groups[gkey]
        mains = [c for c in rows if c.get(EVENT_TYPE_COL) is None]
        events = [c for c in rows if c.get(EVENT_TYPE_COL) is not None]
        main = mains[0] if mains else rows[0]  # fall back to first row if no blank-event row
        events.sort(key=lambda c: str(c.get(EVENT_START_DT_COL) or ""))
        reports.append(ReportGroup(
            imo=gkey[0], report_dt_raw=main.get(RDT_COL),
            form_identifier=str(main.get(FI_COL) or "").strip(),
            main=main, events=events,
        ))

    bunkers = _read_bunkers(path, xl, file_imo)
    return reports, bunkers, file_imo, fuel_blocks


def _read_bunkers(path: Path, xl, file_imo: str | None) -> list[BunkerRow]:
    import pandas as pd

    name = _find_sheet(xl, "Bunker")
    if name is None:
        return []
    raw = pd.read_excel(path, sheet_name=name, header=None)
    out: list[BunkerRow] = []
    for i in range(BUNKER_DATA_START, len(raw)):
        r = raw.iloc[i]

        def c(idx):
            return _clean(r.iloc[idx]) if idx < len(r) else None

        grade, delivery = c(B_GRADE), c(B_DELIVERY)
        if grade is None or delivery is None:
            continue  # not a real delivery row
        out.append(BunkerRow(
            imo=str(file_imo or "").strip(),
            supplier=c(B_SUPPLIER), port=c(B_PORT), country=c(B_COUNTRY),
            fuel_grade=grade, delivery_dt_raw=delivery,
            qty_ship=c(B_QTY_SHIP), qty_bdn=c(B_QTY_BDN),
            density=c(B_DENSITY), viscosity=c(B_VISCOSITY), sulphur=c(B_SULPHUR),
        ))
    return out

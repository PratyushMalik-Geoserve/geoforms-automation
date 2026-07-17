"""Builders for the form's nested *table* fields (arrays of row objects).

Table fields (bunker ROB by fuel grade, upcoming ports, berthing details, ...)
can't be expressed as one column -> one field. Each is produced by a named
builder, selected in a mapping file's `tables:` section, e.g.

    tables:
      atseabunkerrobdetails:
        builder: bunker_rob
        fuels:
          - {fuelType: "VLSFO", rob: TotalHfoRob, me: MeHfoConsumptionMass, ae: AeHfoConsumptionMass}
          - {fuelType: "ULSMGO", rob: TotalMdoMgoRob, me: MeMdoMgoConsumptionMass}

A builder receives (row, params) and returns a list[dict] (possibly empty).
`row` is the selected data record as {column: value}. Values are converted to
the units the form expects inside the builder.

Add your own builder: write a function, @register("name"), reference it from a
mapping. Unknown/empty tables are simply omitted from the form object.
"""
from __future__ import annotations

from typing import Any, Callable

from . import transforms as T

TABLE_BUILDERS: dict[str, Callable[..., list[dict]]] = {}


def register(name: str):
    def deco(fn):
        TABLE_BUILDERS[name] = fn
        return fn
    return deco


@register("manual")
@register("skip")
def manual(row: dict, params: dict) -> list[dict]:
    """Placeholder: emits no rows. Use for tables that are entered by hand or
    not yet mapped. The form field is then omitted from the code."""
    return []


@register("bunker_rob")
def bunker_rob(row: dict, params: dict) -> list[dict]:
    """One row per configured fuel grade that has a non-empty ROB.

    params:
      fuels: list of {fuelType, rob, [robstart], [me], [ae], [boiler], [lcv], [viscosity]}
      rob_unit: 'kg' (default; converted to MT) or 'mt'
    Columns map onto the form's bunker-ROB row schema (fuelType, remaining,
    robstart, mainEngineConsumption, auxEngineConsumption, boiler, consumption).
    """
    fuels = params.get("fuels") or []
    rob_unit = (params.get("rob_unit") or "kg").lower()

    def num(colname, unit=None):
        if not colname:
            return None
        raw = row.get(colname)
        if T.is_empty(raw):
            return None
        u = unit or rob_unit
        return T.kg_to_mt(raw) if u == "kg" else T.to_decimal(raw, precision=2)

    rows: list[dict] = []
    for f in fuels:
        remaining = num(f.get("rob"))
        if remaining is None:
            continue
        me = num(f.get("me"))
        ae = num(f.get("ae"))
        boiler = num(f.get("boiler"))
        total = None
        parts = [p for p in (me, ae, boiler) if p is not None]
        if parts:
            total = f"{sum(float(p) for p in parts):.2f}"
        rowobj: dict[str, Any] = {"fuelType": f.get("fuelType", ""), "remaining": remaining}
        if f.get("robstart"):
            rowobj["robstart"] = num(f.get("robstart"))
        if me is not None:
            rowobj["mainEngineConsumption"] = me
        if ae is not None:
            rowobj["auxEngineConsumption"] = ae
        if boiler is not None:
            rowobj["boiler"] = boiler
        if total is not None:
            rowobj["consumption"] = total
        if f.get("lcv") and not T.is_empty(row.get(f["lcv"])):
            rowobj["lcv"] = T.to_decimal(row.get(f["lcv"]), precision=2)
        if f.get("viscosity") and not T.is_empty(row.get(f["viscosity"])):
            rowobj["viscosity"] = T.to_decimal(row.get(f["viscosity"]), precision=1)
        rows.append({k: v for k, v in rowobj.items() if v is not None})
    return rows


@register("rows_from_list")
def rows_from_list(row: dict, params: dict) -> list[dict]:
    """Emit fixed rows defined inline in the mapping (constants), e.g. a static
    fuel list. params: rows: [ {col: val, ...}, ... ]"""
    return [dict(r) for r in (params.get("rows") or [])]


def build_table(builder_name: str, row: dict, params: dict) -> list[dict]:
    fn = TABLE_BUILDERS.get(builder_name)
    if fn is None:
        raise ValueError(
            f"Unknown table builder '{builder_name}'. "
            f"Available: {', '.join(sorted(TABLE_BUILDERS))}"
        )
    return fn(row, params)

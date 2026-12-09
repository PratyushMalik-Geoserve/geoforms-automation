"""Reusable value transforms referenced by name from the mapping files.

A transform converts a raw CSV value (or a list of raw values, when the mapping
`source` is a list) into the value the form expects. Every transform is:

  * null-safe   -> returns None for empty/None input (so the field is omitted),
  * pure        -> no I/O, easy to unit-test,
  * registered  -> exposed in TRANSFORMS so mappings can reference it by name.

Add your own: write a function, decorate with @register("name"), then reference
`transform: name` in a mapping file. Extra YAML keys on the mapping entry
(precision, factor, by, values, ...) are passed as keyword arguments.

Unit conventions observed in the silver_slog_logabstractentries extract:
  * distances (DistanceOverGround, ...)  -> METRES        -> use meters_to_nm
  * durations (SteamingTime, ...)        -> SECONDS       -> use seconds_to_hours
  * fuel mass / ROB (TotalHfoRob, ...)   -> KILOGRAMS     -> use kg_to_mt
  * displacement                         -> KILOGRAMS     -> use kg_to_mt
  * fresh water (FreshWaterRob, ...)     -> METRIC TONNES -> passthrough
  * lat / long                           -> DECIMAL DEG   -> decimal_deg_to_lat/lon
  * wind/current direction               -> RADIANS       -> radians_to_degrees (+ select snap)
Always VERIFY units against a known-good manual submission (tools/decode_code.py).
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any, Callable

TRANSFORMS: dict[str, Callable[..., Any]] = {}

NM_IN_METRES = 1852.0


def register(name: str):
    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        TRANSFORMS[name] = fn
        return fn
    return deco


# --------------------------------------------------------------------------- #
# Null handling
# --------------------------------------------------------------------------- #
def is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    if isinstance(value, str) and value.strip().lower() in ("", "none", "nan", "null"):
        return True
    return False


def _to_float(value: Any) -> float | None:
    if is_empty(value):
        return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _fmt_number(x: float, precision: int | None) -> str:
    """Format a number the way the form stores it: a plain string, trimmed of a
    pointless trailing '.0', respecting an optional fixed precision."""
    if precision is not None:
        return f"{x:.{int(precision)}f}"
    # No fixed precision: keep it clean. 90.0 -> "90", 12.34 -> "12.34".
    if x == int(x):
        return str(int(x))
    return repr(x)


# --------------------------------------------------------------------------- #
# Passthrough / numeric
# --------------------------------------------------------------------------- #
@register("identity")
@register("passthrough")
def identity(value: Any, **_) -> Any:
    return None if is_empty(value) else value


@register("string")
def to_string(value: Any, **_) -> str | None:
    return None if is_empty(value) else str(value).strip()


@register("round")
@register("decimal")
def to_decimal(value: Any, precision: int | None = None, **_) -> str | None:
    x = _to_float(value)
    return None if x is None else _fmt_number(x, precision)


@register("integer")
@register("int")
def to_int(value: Any, **_) -> str | None:
    x = _to_float(value)
    return None if x is None else str(int(round(x)))


@register("scale")
@register("multiply")
def scale(value: Any, factor: float = 1.0, precision: int | None = None, **_) -> str | None:
    x = _to_float(value)
    return None if x is None else _fmt_number(x * float(factor), precision)


@register("divide")
def divide(value: Any, by: float = 1.0, precision: int | None = None, **_) -> str | None:
    x = _to_float(value)
    if x is None:
        return None
    if float(by) == 0:
        return None
    return _fmt_number(x / float(by), precision)


@register("kg_to_mt")
def kg_to_mt(value: Any, precision: int | None = 2, **_) -> str | None:
    return divide(value, by=1000.0, precision=precision)


@register("g_to_mt")
def g_to_mt(value: Any, precision: int | None = 2, **_) -> str | None:
    return divide(value, by=1_000_000.0, precision=precision)


@register("meters_to_nm")
def meters_to_nm(value: Any, precision: int | None = 2, **_) -> str | None:
    return divide(value, by=NM_IN_METRES, precision=precision)


@register("kelvin_to_celsius")
def kelvin_to_celsius(value: Any, precision: int | None = 1, **_) -> str | None:
    x = _to_float(value)
    return None if x is None else _fmt_number(x - 273.15, precision)


@register("pa_to_bar")
def pa_to_bar(value: Any, precision: int | None = 3, **_) -> str | None:
    """Pascals -> bar (101600 Pa -> 1.016 bar)."""
    return divide(value, by=100000.0, precision=precision)


@register("pa_to_mbar")
def pa_to_mbar(value: Any, precision: int | None = 1, **_) -> str | None:
    """Pascals -> millibar / hPa (101600 Pa -> 1016.0 mbar)."""
    return divide(value, by=100.0, precision=precision)


@register("seconds_to_hours")
def seconds_to_hours(value: Any, precision: int | None = 2, **_) -> str | None:
    return divide(value, by=3600.0, precision=precision)


@register("minutes_to_hours")
def minutes_to_hours(value: Any, precision: int | None = 2, **_) -> str | None:
    return divide(value, by=60.0, precision=precision)


# --------------------------------------------------------------------------- #
# Direction (radians -> degrees). Select fields are then snapped to the nearest
# allowed option by the form-object builder, so returning degrees is enough.
# --------------------------------------------------------------------------- #
@register("sum")
def sum_values(value: Any, precision: int | None = 2, **_) -> str | None:
    """Sum a list of source columns (mapping `source` must be a list).
    Empty parts are treated as 0; all-empty -> None."""
    if not isinstance(value, (list, tuple)):
        value = [value]
    nums = [_to_float(v) for v in value]
    present = [n for n in nums if n is not None]
    if not present:
        return None
    return _fmt_number(sum(present), precision)


@register("subtract")
def subtract(value: Any, precision: int | None = 2, **_) -> str | None:
    """value = [a, b] -> a - b. Missing part -> None."""
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    a, b = _to_float(value[0]), _to_float(value[1])
    if a is None or b is None:
        return None
    return _fmt_number(a - b, precision)


@register("product")
def product(value: Any, precision: int | None = None, **_) -> str | None:
    """Multiply a list of source columns. e.g. rev/s * seconds -> total revs.
    Any missing part -> None."""
    if not isinstance(value, (list, tuple)):
        value = [value]
    r = 1.0
    seen = False
    for v in value:
        n = _to_float(v)
        if n is None:
            return None
        r *= n
        seen = True
    return _fmt_number(r, precision) if seen else None


@register("speed_from_m_s")
def speed_from_m_s(value: Any, precision: int | None = 2, **_) -> str | None:
    """Observed speed in knots from [distance_metres, duration_seconds].
    (m/1852) / (s/3600) = m/s * 1.94384. Matches the Excel 'Obs Speed'."""
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    dist, dur = _to_float(value[0]), _to_float(value[1])
    if dist is None or not dur:
        return None
    return _fmt_number((dist / dur) * 3600.0 / NM_IN_METRES, precision)


@register("knots_from_m_s")
def knots_from_m_s(value: Any, precision: int | None = 2, **_) -> str | None:
    """Speed in knots from a single reported average speed in m/s.
    m/s * 3600 / 1852 = knots. Used for the arrival/departure Obs Speed
    (AverageSpeedSinceLastReport), which the crew report directly and which the
    analyst trusts over distance/duration when DistanceOverGround is left at a
    placeholder (e.g. exactly 10 nm)."""
    n = _to_float(value)
    if n is None:
        return None
    return _fmt_number(n * 3600.0 / NM_IN_METRES, precision)


@register("extract_percent")
def extract_percent(value: Any, **_) -> str | None:
    """Number before a '%'. 'ME1 : 32%' -> '32'. Falls back to the last number."""
    if is_empty(value):
        return None
    s = str(value)
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", s)
    if m:
        return m.group(1)
    nums = re.findall(r"\d+(?:\.\d+)?", s)
    return nums[-1] if nums else None


# --- eventdata EngineOperations helpers (per-engine RunningHours / AveragePower) ---
def _find_engine(engines: Any, key: str | None):
    if not isinstance(engines, (list, tuple)) or not key:
        return None
    for e in engines:
        if isinstance(e, dict) and key.lower() in str(e.get("EngineKey", "")).lower():
            return e
    return None


@register("engine_hours")
def engine_hours(value: Any, engine: str | None = None, precision: int | None = 2, **_) -> str | None:
    """RunningHours (seconds) of the engine whose EngineKey contains `engine`
    (e.g. 'AE_AE1') -> hours."""
    e = _find_engine(value, engine)
    return None if not e else seconds_to_hours(e.get("RunningHours"), precision=precision)


@register("engine_kwh")
def engine_kwh(value: Any, engine: str | None = None, precision: int | None = 1, **_) -> str | None:
    """AveragePower (W) * RunningHours (s) / 3.6e6 -> kWh for the named engine."""
    e = _find_engine(value, engine)
    if not e:
        return None
    p, h = _to_float(e.get("AveragePower")), _to_float(e.get("RunningHours"))
    return None if (p is None or h is None) else _fmt_number(p * h / 3.6e6, precision)


@register("engine_power_kw")
def engine_power_kw(value: Any, engine: str | None = None, precision: int | None = 1, **_) -> str | None:
    """AveragePower (W) -> kW for the named engine."""
    e = _find_engine(value, engine)
    return None if not e else divide(e.get("AveragePower"), by=1000.0, precision=precision)


@register("ae_load_kw")
def ae_load_kw(value: Any, precision: int | None = 1, **_) -> str | None:
    """Total AveragePower (W) of all A/E engines (EngineKey contains 'AE_') -> kW."""
    if not isinstance(value, (list, tuple)):
        return None
    total, found = 0.0, False
    for e in value:
        if isinstance(e, dict) and "ae_" in str(e.get("EngineKey", "")).lower():
            p = _to_float(e.get("AveragePower"))
            if p is not None:
                total += p
                found = True
    return _fmt_number(total / 1000.0, precision) if found else None


@register("radians_to_degrees")
def radians_to_degrees(value: Any, precision: int | None = 1, **_) -> str | None:
    x = _to_float(value)
    if x is None:
        return None
    deg = math.degrees(x) % 360.0
    return _fmt_number(deg, precision)


@register("degrees_normalize")
def degrees_normalize(value: Any, precision: int | None = 1, **_) -> str | None:
    x = _to_float(value)
    if x is None:
        return None
    return _fmt_number(x % 360.0, precision)


# --------------------------------------------------------------------------- #
# Weather scales
# --------------------------------------------------------------------------- #
@register("ms_to_beaufort")
def ms_to_beaufort(value: Any, **_) -> str | None:
    """Wind speed (m/s) -> Beaufort force 0..12, as a plain number string.

    The source's Weather.WindSpeedBft (and logabstract WindForce) is NOT a force
    number: it is the m/s wind speed of the crew's Beaufort class, generated with
    the WMO relation v = 0.836 * B**1.5 (every stored value is exactly that: 4.344
    -> B3, 6.688 -> B4, 12.29 -> B6). Inverting the relation returns the crew's
    force exactly; any other speed lands in its standard band."""
    v = _to_float(value)
    if v is None or v < 0:
        return None
    b = round((v / 0.836) ** (2.0 / 3.0))
    return str(max(0, min(12, b)))


# Douglas sea scale: (upper wave-height limit in m, degree). Wind-sea height.
_DOUGLAS_SEA = ((0.0, 0), (0.1, 1), (0.5, 2), (1.25, 3), (2.5, 4), (4.0, 5),
                (6.0, 6), (9.0, 7), (14.0, 8))


@register("douglas_sea_state")
def douglas_sea_state(value: Any, **_) -> str | None:
    """Wind-wave height (m) -> Douglas sea state 0..9 (0 calm-glassy, 3 slight,
    4 moderate, 5 rough ... 9 phenomenal), as a plain number string."""
    h = _to_float(value)
    if h is None or h < 0:
        return None
    for upper, deg in _DOUGLAS_SEA:
        if h <= upper:
            return str(deg)
    return "9"


@register("swell_code")
def swell_code(value: Any, **_) -> str | None:
    """[swell height m, swell period s] -> Douglas swell code 0..8, as a plain
    number string.

    Height: low < 2 m, moderate 2-4 m, heavy > 4 m. Length from the deep-water
    wavelength L = g*T^2/(2*pi) (about 1.56*T^2): short < 100 m (T < 8.0 s),
    average 100-200 m, long > 200 m (T > 11.3 s). Codes: 1 low short/average,
    2 low long, 3/4/5 moderate short/average/long, 6/7/8 heavy short/average/long.
    Height 0 -> 0 (no swell). The length needs the period, so a swell without one
    is left blank; 9 (confused swell) is never derived."""
    if not isinstance(value, (list, tuple)):
        value = [value, None]
    h, t = (_to_float(x) for x in (list(value) + [None, None])[:2])
    if h is None or h < 0:
        return None
    if h == 0:
        return "0"
    if t is None or t <= 0:
        return None
    wavelength = 9.80665 * t * t / (2 * math.pi)
    length = 0 if wavelength < 100 else (1 if wavelength <= 200 else 2)  # short/avg/long
    if h < 2.0:
        return "2" if length == 2 else "1"
    base = 3 if h <= 4.0 else 6
    return str(base + length)


@register("tank_sounding_volume")
def tank_sounding_volume(value: Any, tank_type: str = "Bilge", precision: int | None = 2,
                         **_) -> str | None:
    """Event-report TankSoundings -> total volume (m3) of the tanks of one Type
    ("Bilge", "Sludge", ...): the sum of their Volume. Tanks without a volume are
    skipped; no sounding of that type with a volume -> None. Summing the Sludge
    soundings reproduces the flat SludgeRob exactly, which is what makes the sum
    the tank-group ROB."""
    if not isinstance(value, (list, tuple)):
        return None
    vols = [_to_float(t.get("Volume")) for t in value
            if isinstance(t, dict) and str(t.get("Type", "")).lower() == tank_type.lower()]
    vols = [v for v in vols if v is not None and v >= 0]
    return _fmt_number(sum(vols), precision) if vols else None


# --------------------------------------------------------------------------- #
# Latitude / Longitude:  decimal degrees -> DD MM' SS" H  (the form's format)
# --------------------------------------------------------------------------- #
def _dms(dec: float, degree_width: int) -> tuple[int, int, int, float]:
    dec_abs = abs(dec)
    d = int(dec_abs)
    m_full = (dec_abs - d) * 60
    m = int(m_full)
    s = round((m_full - m) * 60)
    # carry rounding
    if s == 60:
        s = 0
        m += 1
    if m == 60:
        m = 0
        d += 1
    return d, m, s, dec_abs


@register("decimal_deg_to_lat")
def decimal_deg_to_lat(value: Any, **_) -> str | None:
    x = _to_float(value)
    if x is None:
        return None
    d, m, s, _abs = _dms(x, 2)
    hemi = "N" if x >= 0 else "S"
    return f"{d:02d} {m:02d}' {s:02d}\" {hemi}"


@register("decimal_deg_to_lon")
def decimal_deg_to_lon(value: Any, **_) -> str | None:
    x = _to_float(value)
    if x is None:
        return None
    d, m, s, _abs = _dms(x, 3)
    hemi = "E" if x >= 0 else "W"
    return f"{d:03d} {m:02d}' {s:02d}\" {hemi}"


# --- Position from RADIANS (the logabstractentries Latitude/Longitude unit) ---
# Verified against the analyst Excel: -0.40386918 rad -> 23° 08.40' S.
# Default output is degrees + decimal minutes ("DD° MM.MM' N/S"), matching the
# Excel. Set style="dms" for the HTML form's "DD MM' SS\"" instead.
def _rad_to_dm(value: Any, deg_width: int, pos: str, neg: str, style: str) -> str | None:
    x = _to_float(value)
    if x is None:
        return None
    deg = math.degrees(x)
    hemi = pos if deg >= 0 else neg
    a = abs(deg)
    d = int(a)
    if style == "dms":
        m_full = (a - d) * 60
        m = int(m_full)
        s = round((m_full - m) * 60)
        if s == 60:
            s, m = 0, m + 1
        if m == 60:
            m, d = 0, d + 1
        return f"{d:0{deg_width}d} {m:02d}' {s:02d}\" {hemi}"
    m = (a - d) * 60
    return f"{d:0{deg_width}d}° {m:05.2f}' {hemi}"


@register("radians_to_lat")
def radians_to_lat(value: Any, style: str = "dm", **_) -> str | None:
    return _rad_to_dm(value, 2, "N", "S", style)


@register("radians_to_lon")
def radians_to_lon(value: Any, style: str = "dm", **_) -> str | None:
    return _rad_to_dm(value, 3, "E", "W", style)


# --------------------------------------------------------------------------- #
# Booleans / lookups / text
# --------------------------------------------------------------------------- #
def _truthy(value: Any) -> bool | None:
    if is_empty(value):
        return None
    s = str(value).strip().lower()
    if s in ("true", "1", "yes", "y", "t"):
        return True
    if s in ("false", "0", "no", "n", "f"):
        return False
    return None


@register("bool_to_yesno")
def bool_to_yesno(value: Any, **_) -> str | None:
    b = _truthy(value)
    return None if b is None else ("Yes" if b else "No")


@register("bool_to_noyes")
def bool_to_noyes(value: Any, **_) -> str | None:
    """Inverted: True -> No, False -> Yes (for 'not in ...' style fields)."""
    b = _truthy(value)
    return None if b is None else ("No" if b else "Yes")


@register("map_values")
def map_values(value: Any, values: dict | None = None, default: Any = None, **_) -> Any:
    """Lookup table, e.g. values={Sea: 'At Sea', Port: 'In Port'}. If `value` is a
    list (multiple source columns), the first non-empty element is used."""
    if isinstance(value, (list, tuple)):
        value = next((v for v in value if not is_empty(v)), None)
    if is_empty(value):
        return default
    values = values or {}
    key = str(value).strip()
    if key in values:
        return values[key]
    # case-insensitive fallback
    low = {str(k).lower(): v for k, v in values.items()}
    return low.get(key.lower(), default)


@register("extract_int")
def extract_int(value: Any, **_) -> str | None:
    """First run of digits in a string, leading zeros stripped.
    '02762CPZ-2' -> '2762'."""
    if is_empty(value):
        return None
    m = re.search(r"\d+", str(value))
    if not m:
        return None
    return str(int(m.group(0)))


@register("extract_digits")
@register("extract_voyage_number")
def extract_digits(value: Any, **_) -> str | None:
    """First run of digits, kept VERBATIM (leading zeros preserved).
    '02762CPZ-2' -> '02762'."""
    if is_empty(value):
        return None
    m = re.search(r"\d+", str(value))
    return m.group(0) if m else None


@register("upper")
def upper(value: Any, **_) -> str | None:
    return None if is_empty(value) else str(value).strip().upper()


@register("title")
def title(value: Any, **_) -> str | None:
    return None if is_empty(value) else str(value).strip().title()


@register("first_token")
def first_token(value: Any, sep: str = None, **_) -> str | None:
    """First whitespace/`sep`-delimited token. 'BRESF - BRADR' -> 'BRESF'."""
    if is_empty(value):
        return None
    return str(value).strip().split(sep)[0].strip()


# --------------------------------------------------------------------------- #
# Date / time  ->  ISO 8601 the way the form stores it: YYYY-MM-DDThh:mm:ss±HH:MM
# Source is [LocalTime, UniversalTimeCoordinated]; local wall-clock + the offset
# derived from (LocalTime - UTC).  Centralised here: if the ingestion needs a
# different shape, change ONLY this function.
# --------------------------------------------------------------------------- #
def _parse_dt(s: Any) -> datetime | None:
    if is_empty(s):
        return None
    txt = str(s).strip()
    # pandas stringifies tz-aware timestamps as '2026-07-13 15:00:00+00:00'
    for fmt in (
        "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S.%f%z",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            return datetime.strptime(txt, fmt)
        except ValueError:
            continue
    # last resort: fromisoformat (handles most ISO variants)
    try:
        return datetime.fromisoformat(txt.replace(" ", "T"))
    except ValueError:
        return None


def _offset_str(minutes: int) -> str:
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(int(round(minutes)))
    return f"{sign}{minutes // 60:02d}:{minutes % 60:02d}"


@register("iso_datetime_from_local_utc")
def iso_datetime_from_local_utc(value: Any, **_) -> str | None:
    """value is [LocalTime, UTC]. Returns 'YYYY-MM-DDThh:mm:ss±HH:MM' where the
    wall-clock is the LOCAL time and the offset is (LocalTime - UTC)."""
    if not isinstance(value, (list, tuple)):
        value = [value, None]
    local_raw, utc_raw = (value + [None, None])[:2]
    local = _parse_dt(local_raw)
    if local is None:
        return None
    utc = _parse_dt(utc_raw)
    if utc is not None:
        # Compare naive wall-clocks (both columns are stored tz-labelled UTC but
        # carry the local vs. UTC wall-clock respectively).
        lw = local.replace(tzinfo=None)
        uw = utc.replace(tzinfo=None)
        offset_min = round((lw - uw).total_seconds() / 60.0)
    else:
        offset_min = 0
    return local.strftime("%Y-%m-%dT%H:%M:%S") + _offset_str(offset_min)


@register("iso_datetime")
def iso_datetime(value: Any, **_) -> str | None:
    """Single tz-aware timestamp -> ISO 8601 with offset. Uses the stored offset
    if present, else +00:00."""
    dt = _parse_dt(value)
    if dt is None:
        return None
    if dt.tzinfo is not None:
        off = dt.utcoffset()
        offmin = round(off.total_seconds() / 60.0) if off is not None else 0
        return dt.strftime("%Y-%m-%dT%H:%M:%S") + _offset_str(offmin)
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + "+00:00"


def apply_transform(name: str | None, value: Any, params: dict | None = None) -> Any:
    """Look up and run a transform by name. Unknown name -> ValueError."""
    params = params or {}
    if name is None:
        return identity(value)
    fn = TRANSFORMS.get(name)
    if fn is None:
        raise ValueError(
            f"Unknown transform '{name}'. Available: {', '.join(sorted(TRANSFORMS))}"
        )
    return fn(value, **params)

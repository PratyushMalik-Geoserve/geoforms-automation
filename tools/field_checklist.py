#!/usr/bin/env python
"""Regenerate FIELD_CHECKLIST.md: every form field, mapped-or-not, with reasons.

    python tools/field_checklist.py
"""
import sys
from pathlib import Path
_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
from geoforms.config import load_vessel
from geoforms.formspec import load_formspec, META_NAMES
from geoforms.mapping import load_mapping
from geoforms.pipeline import REPORT_MAPPINGS

vessel = load_vessel("eagle_passos")
META = set(META_NAMES)
MASTER = {"firstname", "lastname"}

# category: A = wireable now (data present), B = column exists but empty in this
# window, C = not in extract / crew-entered.
REASON = {
 "meoutput": ("A", "MeLoad populated (31/43) e.g. 'ME1 : 32%' -> parse the percent"),
 "totalbilgewatertankcontentofmax": ("A", "FillingRatioBilgeTanks populated (27/43) x100 -> %"),
 "totalsludgetankcontentofmax": ("A", "FillingRatioSludgeTanks populated (27/43) x100 -> %"),
 "igsrunninghours": ("A", "InertGasGeneratorOperatingHours populated (5/43, in port) -> hrs"),
 "aeseaload": ("A", "eventdata EngineOperations AE AveragePower (806000 W -> 806 kW)"),
 "generatorone": ("A", "eventdata EngineOperations AE_AE1 RunningHours -> hrs (needs AE builder)"),
 "generatoronekwhrs": ("A", "eventdata AE_AE1 AveragePower x hours -> kWh (needs AE builder)"),
 "cpspeed": ("A", "voyages.SpeedOrders present (7/7) but nested -> parse the speed-order blob"),
 "portetd": ("B", "EtdEts column exists, empty in this window"),
 "avgcargotemp": ("B", "AverageCargoTemperature exists, empty in this window"),
 "shoreelectricitykwhrs": ("B", "ShorePowerWork exists, empty (only on shore power in port)"),
 "shoreelectricityrunninghrs": ("B", "ShorePowerDuration exists, empty (only on shore power)"),
 "generatortwo": ("B", "eventdata AE_AE2 exists but idle this event"),
 "generatortwokwhrs": ("B", "eventdata AE_AE2 exists but idle this event"),
 "generatorthree": ("B", "eventdata AE_AE3 exists but idle this event"),
 "generatorthreekwhrs": ("B", "eventdata AE_AE3 exists but idle this event"),
 "generatorfour": ("B", "eventdata AE_AE4 exists but idle this event"),
 "generatorfourkwhrs": ("B", "eventdata AE_AE4 exists but idle this event"),
 "mainenginerevs": ("B", "MeAverageRotationalSpeed is a rate; 'total revs' definition unclear"),
 "metorque": ("C", "engine-room gauge reading; no column in the extract"),
 "metchrgrrpm": ("C", "engine-room gauge reading; no column in the extract"),
 "meaircoolerairtempindegc": ("C", "engine-room gauge reading; no column in the extract"),
 "meaircoolerairtempoutdegc": ("C", "engine-room gauge reading; no column in the extract"),
 "meaircoolerwatertempin": ("C", "engine-room gauge reading; no column in the extract"),
 "meaircoolerwatertempout": ("C", "engine-room gauge reading; no column in the extract"),
 "dropafteraircooler": ("C", "engine-room gauge reading; no column in the extract"),
 "scavengeairpressuremmwg": ("C", "engine-room gauge reading; no column in the extract"),
 "egbexhgastempin": ("C", "engine-room gauge reading; no column in the extract"),
 "egbexhgastempoutdegc": ("C", "engine-room gauge reading; no column in the extract"),
 "fueltempatflowmeter": ("C", "engine-room gauge reading; no column in the extract"),
 "sterntubelublosttosealtr": ("C", "no 'lost to sea' column (only a stern-tube ROB)"),
 "swell": ("C", "eventdata Weather.Swell1* null in the sample"),
 "swellheight": ("C", "eventdata Weather.Swell1WaveHeight null in the sample"),
 "swelldirection": ("C", "eventdata Weather.Swell1WaveDir null in the sample"),
 "mainseastate": ("C", "sea-state code not present in the extract"),
 "seadirection": ("C", "sea direction not present in the extract"),
 "fwgeneratorhours": ("C", "no FW-generator running-hours column"),
 "Incineratorhours": ("C", "only incinerator consumption MASS exists, not running hours"),
 "hourscargotankheatingmaintained": ("C", "cargo-tank op; crew-entered"),
 "numberoftanksheatingmaintained": ("C", "cargo-tank op; crew-entered"),
 "hourscargotankheatingincreased": ("C", "cargo-tank op; crew-entered"),
 "numberoftanksheatingincreased": ("C", "cargo-tank op; crew-entered"),
 "hourscargotankscleaned": ("C", "cargo-tank op; crew-entered"),
 "numberoftankscleaned": ("C", "cargo-tank op; crew-entered"),
 "slopswater": ("C", "only total SlopRob exists (empty here); water/oil split is a desk entry"),
 "slopsoil": ("C", "only total SlopRob exists (empty here); water/oil split is a desk entry"),
 "charterercleaningchemicalsrob": ("C", "charterer/cargo desk entry; no column"),
 "charterercleaningkitonboard": ("C", "charterer/cargo desk entry; no column"),
 "twentyfourhrsotherconstypereasonduration": ("C", "free-text remark; no data source"),
 "stslocation": ("C", "only relevant if STS Operation = Yes; crew-entered"),
 "watertype": ("C", "Sea/Fresh/Brackish; crew-entered, no column"),
 "scrubberinoperation": ("C", "scrubber columns empty (0/43); vessel likely has none - could default No"),
 "currentmodeofscrubber": ("C", "scrubber columns empty (0/43); vessel likely has none"),
 "voyagenumber": ("C", "bunker: needs the bunkering voyage context (fuels extract empty)"),
 "port": ("C", "bunker: bunkering port; fuels extract empty"),
 "Supplier": ("C", "bunker: eventdata.BunkeringDetails, only on an actual bunkering"),
 "bargealongside": ("C", "bunker: eventdata.BunkeringDetails barge times, only on a bunkering"),
 "bunkerhoseconnected": ("C", "bunker: eventdata.BunkeringDetails, only on a bunkering"),
 "commencedbunkering": ("C", "bunker: eventdata.BunkeringDetails, only on a bunkering"),
 "bunkerhosedisconnected": ("C", "bunker: eventdata.BunkeringDetails, only on a bunkering"),
 "bargecasteoff": ("C", "bunker: eventdata.BunkeringDetails, only on a bunkering"),
}
DEF = ("C", "no matching column found in the extract")

lines = [
 "# Field coverage checklist - EAGLE PASSOS", "",
 "Auto-generated (`python tools/field_checklist.py`). Legend: `[x]` covered, `[ ]` not mapped.",
 "`(data)` = from a CSV column | `(const)` = fixed value | `(auto)` = filled from the HTML / officers | "
 "`(table)` = nested-table builder | `(stub)` = table placeholder (emits nothing yet).", "",
 "Unmapped reason categories: **A** = wireable now (data present) | "
 "**B** = column exists but empty in this data window | **C** = not in the extract / crew-entered.", "",
]
summary = []
for rk in ["noon", "arrival", "departure", "bunker"]:
    m = load_mapping(REPORT_MAPPINGS[rk])
    spec = load_formspec(str(vessel.form_html), m.form_id)
    lines.append(f"\n## {rk.upper()}  ({m.form_id}) - {len(spec.fields)} fields\n")
    cur = None
    nmap = nauto = nstub = nun = A = B = C = 0
    for name, f in spec.fields.items():
        if f.section != cur:
            cur = f.section
            lines.append(f"\n**{cur}**\n")
        if f.is_table:
            cfg = m.tables.get(name) or {}
            if cfg.get("builder", "manual") != "manual":
                lines.append(f"- [x] `{name}` (table: {cfg['builder']})"); nmap += 1
            else:
                lines.append(f"- [ ] `{name}` (table stub - emits nothing yet)"); nstub += 1
        elif name in META:
            lines.append(f"- [x] `{name}` (auto: from form HTML)"); nauto += 1
        elif name in MASTER:
            lines.append(f"- [x] `{name}` (auto: officers / vessel config)"); nauto += 1
        elif name in m.fields and m.fields[name].has_const:
            lines.append(f"- [x] `{name}` (const: {m.fields[name].const!r})"); nmap += 1
        elif name in m.fields:
            fm = m.fields[name]
            src = fm.source
            src = ", ".join(src) if isinstance(src, list) else src
            tbl = f"{fm.table}:" if fm.table else ""
            lines.append(f"- [x] `{name}` (data: {tbl}{src} -> {fm.transform or 'auto'})"); nmap += 1
        else:
            cat, reason = REASON.get(name, DEF)
            lines.append(f"- [ ] `{name}` [{f.type}] - **{cat}**: {reason}"); nun += 1
            A += cat == "A"; B += cat == "B"; C += cat == "C"
    summary.append((rk, len(spec.fields), nmap, nauto, nstub, nun, A, B, C))

out = str(_ROOT / "FIELD_CHECKLIST.md")
open(out, "w", encoding="utf-8").write("\n".join(lines))
print("Wrote FIELD_CHECKLIST.md\n")
print(f"{'REPORT':10}{'fields':>7}{'mapped':>7}{'auto':>6}{'stub':>6}{'UNMAP':>6} | {'A now':>6}{'B empty':>8}{'C none':>7}")
for rk, t, nm, na, ns, nu, A, B, C in summary:
    print(f"{rk:10}{t:>7}{nm:>7}{na:>6}{ns:>6}{nu:>6} | {A:>6}{B:>8}{C:>7}")

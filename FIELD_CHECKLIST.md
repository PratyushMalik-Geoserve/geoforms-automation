# Field coverage checklist - Eagle fleet (API vessels)

Auto-generated 2026-11-20 by `python tools/field_checklist.py`. Do not edit by hand.

Field list from the EAGLE PASSOS form HTML (the Eagle forms share one template).
Fill % = share of forms where the field has a value, measured by rebuilding a random sample of reports from 2025-01-01 on (40 per vessel per report type, all 10 Eagle vessels; noon 202, arrival 45, departure 46 forms) with the current code, in memory. Bunker % is counted from the 400 bunker forms already generated in output/ (built before the bunker voyage-number change).

Legend: `[x]` filled by the pipeline | `[ ]` left blank for the crew / analyst.
Sources: `map` = mappings/*.yaml binding (`eventdata:` = the linked EventReportData blob) | `code` = set by the builder | `const` = fixed value | `auto` = form HTML metadata.
Blank-field reasons: **N** = no source in the API data (checked against the two-year Eagle archive) | **E** = the source has the field but it is (almost) never populated | **H** = on hold, data exists but waiting on a decision.


## Summary

| Report | Fields | Filled by pipeline | Left blank | N (no source) | E (never populated) | H (on hold) |
|---|---|---|---|---|---|---|
| noon | 113 | 90 | 23 | 20 | 0 | 3 |
| arrival | 107 | 84 | 23 | 19 | 0 | 4 |
| departure | 91 | 74 | 17 | 15 | 0 | 2 |
| bunker | 24 | 16 | 8 | 0 | 7 | 1 |

## NOON  (NoonReportForm) - 113 fields


**Vessel**

- [x] `imo` [text] - auto: form HTML - **100%**
- [x] `vesselName` [text] - auto: form HTML - **100%**
- [x] `vesselCode` [text] - auto: form HTML - **100%**
- [x] `formIdentifier` [text] - auto: form HTML - **100%**
- [x] `refId` [text] - auto: form HTML - **100%**
- [x] `clientIds` [text] - auto: form HTML - **100%**
- [x] `principalId` [text] - auto: form HTML - **100%**
- [x] `isBarge` [text] - auto: form HTML - **100%**
- [x] `clientName` [text] - auto: form HTML - **100%**

**VOYAGE**

- [x] `voyagenumber` [integer] - map: VoyageName -> extract_digits - **100%**
- [x] `location` [select] - map: EventType -> map_values - **100%**
- [x] `reporttime` [datetime] - map: LocalTime, UniversalTimeCoordinated -> iso_datetime_from_local_utc - **100%**
- [x] `latitude` [text] - map: Latitude -> radians_to_lat; code: in-port carry-forward of the last report's fix - **100%**
- [x] `longitude` [text] - map: Longitude -> radians_to_lon; code: in-port carry-forward of the last report's fix - **100%**
- [x] `vesselcondition` [select] - map: VoyageStage -> map_values; code: overridden from cargo onboard (> 1,000 MT = Laden) - **100%**
- [x] `mainremarks` [textarea] - map: Remarks -> auto - **22%**
- [x] `port` [select] - code: current port call matched to the ports master (code / name / position / port review); blank at sea - **71%**
- [x] `portetd` [datetime] - map: EtdEts -> iso_datetime _(verify: unit/column still unconfirmed)_ - note: EtdEts is on about a quarter of in-port rows - **16%**
- [x] `withiniceedge` [select] - map: IsInIceConditions -> bool_to_yesno - **100%**
- [x] `refugeportcall` [select] - const: 'No' - **100%**
- [x] `stsoperation` [select] - const: 'No' - **100%**
- [ ] `stslocation` [select] - **N**: no STS location in the source (STS Operation is fixed to No)
- [x] `upcomingPorts` [table] - code: enrich.upcoming_ports - **56%**
  - columns never filled in the sample: via
  - via: **N** no source. ETA only when the crew reported one and it is still ahead (about 40% of passage reports). No table when the destination is not in the ports master.
- [ ] `expectedrobandintake` [table] - **N**: no planned arrival ROB / max intake in the source

**DISTANCE AND VESSEL**

- [x] `cpspeed` [decimal] - code: speedorder.py: the report's linked voyage speed order, m/s -> kn - **19%**
- [x] `observeddistancesincelastreport` [decimal] - code: window sum of DistanceOverGround since the last report (blank for berth noons) - **38%**
- [ ] `enginedistance` [decimal] - **N**: needs propeller pitch x revolutions; pitch is a ratio on 4 vessels only - left for the crew
- [x] `distbyspeedlognm` [decimal] - code: window sum of DistanceThroughWater since the last report - **73%**
- [x] `slip` [decimal] - map: ApparentSlip -> scale - **39%**
- [x] `mainenginehrs` [decimal] - code: window SeaPassageTime excluding stoppages (noon at sea / arrival only) - **29%**
- [x] `steaminghours` [decimal] - code: window SeaPassageTime + stoppage time (noon at sea / arrival only) - **29%**
- [x] `reportedspeed` [decimal] - map: DistanceOverGround, DurationSinceLastReport -> speed_from_m_s; code: noon at sea = window average; arrival/departure = AverageSpeedSinceLastReport - **52%**
- [ ] `mainenginerevs` [integer] - **H**: on hold: PropellerOperations.RevolutionCounter exists; the analyst leaves ME counter blank
- [x] `averagerpm` [decimal] - map: MeAverageRotationalSpeed -> scale - **59%**
- [x] `mainenginekwhrs` [decimal] - map: MeWork -> divide - **59%**
- [x] `averagekw` [decimal] - map: MePower -> divide - **59%**
- [x] `generatorone` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **28%**
- [x] `generatoronekwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **28%**
- [x] `generatortwo` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **21%**
- [x] `generatortwokwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **21%**
- [x] `generatorthree` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **21%**
- [x] `generatorthreekwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **21%**
- [x] `generatorfour` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **24%**
- [x] `generatorfourkwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **24%**
- [x] `meoutput` [decimal] - map: MeLoad -> extract_percent - **59%**
- [ ] `fwgeneratorhours` [decimal] - **N**: no fresh-water generator running hours in the source
- [x] `avgcargotemp` [decimal] - map: AverageCargoTemperature -> round _(verify: unit/column still unconfirmed)_ - note: AverageCargoTemperature is never populated on the Eagle fleet - **0%**
- [x] `heading` [integer] - map: GeneralCourse -> radians_to_degrees - **40%**
- [x] `auxboilerhours` [decimal] - map: BoilerRunningHours -> seconds_to_hours - **73%**
- [ ] `Incineratorhours` [decimal] - **N**: only incinerator fuel mass exists, no running hours
- [x] `fwddraft` [decimal] - map: DraftFore -> round; code: carried forward when the row has none - **100%**
- [x] `aftdraft` [decimal] - map: DraftAft -> round; code: carried forward when the row has none - **100%**
- [x] `meandraft` [decimal] - map: MeanDraft -> round; code: carried forward when the row has none - **100%**
- [x] `dwt` [decimal] - map: Deadweight -> kg_to_mt; code: carried forward when the row has none - **100%**
- [x] `displacement` [decimal] - map: Displacement -> kg_to_mt; code: carried forward when the row has none - **100%**

**TECHNICAL PARAMETERS**

- [x] `metorque` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine Power / (2*pi*RPM), N*m - **13%**
- [x] `metchrgrrpm` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine turbocharger Speed, rev/s x 60 - **13%**
- [ ] `meaircoolerairtempindegc` [decimal] - **N**: no main-engine charge-air temperature before the cooler (ChargeAirTemp is on the A/Es only)
- [x] `meaircoolerairtempoutdegc` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine ScavAirTemp (after the cooler), K -> degC - **13%**
- [x] `meaircoolerwatertempin` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine AirCoolantTemp, K -> degC - **13%**
- [ ] `meaircoolerwatertempout` [decimal] - **N**: no air cooler water outlet temperature in the source
- [x] `dropafteraircooler` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine turbocharger PressureDrop, Pa -> mmWG - **13%**
- [x] `scavengeairpressuremmwg` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine ScavAirPressure, Pa -> mmWG - **13%**
- [x] `egbexhgastempin` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine turbocharger ExhaustTempAfter (= EGB inlet), K -> degC - **13%**
- [ ] `egbexhgastempoutdegc` [decimal] - **N**: no exhaust gas boiler outlet temperature in the source
- [ ] `fueltempatflowmeter` [decimal] - **N**: no fuel temperature at the flowmeter in the source
- [x] `aeseaload` [decimal] - map: eventdata:EngineOperations -> ae_load_kw _(verify: unit/column still unconfirmed)_ - **39%**
- [ ] `sterntubelublosttosealtr` [decimal] - **N**: only a stern-tube oil ROB exists (one vessel, constant 0.5), no loss figure
- [x] `robhightbncylinderoilltr` [decimal] - map: MeCylinderOilHSRob -> scale - **50%**
- [x] `roblowtbncylinderoilltr` [decimal] - map: MeCylinderOilLSRob -> scale - **100%**
- [x] `robmecrankcaseluboil` [decimal] - map: MeCirculatingOilRob -> scale - **100%**
- [x] `robaeluboilltr` [decimal] - map: AeCirculatingOilRob -> scale - **100%**
- [x] `totalbilgewatertankrobcubm` [decimal] - map: eventdata:TankSoundings -> tank_sounding_volume - **100%**
- [x] `totalbilgewatertankcontentofmax` [decimal] - map: FillingRatioBilgeTanks -> scale _(verify: unit/column still unconfirmed)_ - **100%**
- [x] `totalsludgetankcontentofmax` [decimal] - map: FillingRatioSludgeTanks -> scale _(verify: unit/column still unconfirmed)_ - **100%**
- [x] `totalsludgetankrobcubm` [decimal] - map: SludgeRob -> auto - **100%**

**WEATHER**

- [x] `airtemp` [decimal] - map: eventdata:Weather.AirTemperature -> kelvin_to_celsius - **99%**
- [x] `seatemp` [decimal] - map: eventdata:Weather.SeaWaterTemperature -> kelvin_to_celsius - **10%**
- [x] `barpressure` [decimal] - map: eventdata:Weather.BarometricPressure -> pa_to_bar - **91%**
- [x] `mainwindforce` [select] - map: eventdata:Weather.WindSpeedBft -> ms_to_beaufort - **99%**
- [x] `winddirection` [select] - map: eventdata:Weather.WindDir -> radians_to_degrees - **99%**
- [x] `swell` [select] - map: eventdata:Weather.Swell1WaveHeight, Weather.Swell1WavePeriod -> swell_code - note: needs a swell height AND period; swell is reported on a minority of reports - **9%**
- [x] `swellheight` [decimal] - map: SwellHeight -> round, else eventdata:Weather.Swell1WaveHeight - note: swell is reported on a minority of reports (mostly 5 vessels) - **9%**
- [x] `swelldirection` [select] - map: SwellDirection -> radians_to_degrees, else eventdata:Weather.Swell1WaveDir - note: swell is reported on a minority of reports (mostly 5 vessels) - **1%**
- [x] `mainseastate` [select] - map: eventdata:Weather.WindWaveHeight -> douglas_sea_state - **95%**
- [x] `seaheight` [decimal] - map: eventdata:Weather.WindWaveHeight -> round - **95%**
- [ ] `seadirection` [select] - **H**: on hold: WindWaveDir is never filled; could assume the wind direction

**EVENTS**

- [x] `atseaeventrobdetails` [table] - code: aggregate.py: events in the window (maneuvers / cargo ops / idle) with prorated fuel - **0%**
  - remarks: **N** free text, no source. Start position is only set for logged events (cargo / idle slices have no fix of their own).
- [x] `inporteventrobdetails` [table] - code: aggregate.py: events in the window (maneuvers / cargo ops / idle) with prorated fuel - **71%**
  - columns never filled in the sample: remarks
  - remarks: **N** free text, no source. Start position is only set for logged events (cargo / idle slices have no fix of their own).

**BUNKER ROB**

- [x] `atseabunkerrobdetails` [table] - code: aggregate.py FUEL_SPEC: ROB + consumption per machine, grade-TOTAL columns, kg -> MT - **29%**
  - columns never filled in the sample: viscosity, lcv, maneuver, loaddischarge, deballast, incinerator, cargoheating, tankcleaning, others, flushing
  - Operation-based columns (maneuver, loaddischarge, deballast, cargoheating, tankcleaning, flushing): **H** on hold - FuelConsumptions.ReasonKey has the split; needs a no-double-count decision.
  - lcv / viscosity: **H** on hold - per-BDN values exist; needs the BDN-in-use decision.
  - Blend (biofuel) ROB / consumption: **H** on hold: blend / biofuel handling (needs the blend register + fuel-type code).
- [x] `inportbunkerrobdetails` [table] - code: aggregate.py FUEL_SPEC: ROB + consumption per machine, grade-TOTAL columns, kg -> MT - **71%**
  - columns never filled in the sample: viscosity, lcv, maneuver, loaddischarge, deballast, incinerator, cargoheating, tankcleaning, others, flushing
  - Operation-based columns (maneuver, loaddischarge, deballast, cargoheating, tankcleaning, flushing): **H** on hold - FuelConsumptions.ReasonKey has the split; needs a no-double-count decision.
  - lcv / viscosity: **H** on hold - per-BDN values exist; needs the BDN-in-use decision.
  - Blend (biofuel) ROB / consumption: **H** on hold: blend / biofuel handling (needs the blend register + fuel-type code).
- [ ] `twentyfourhrsotherconstypereasonduration` [textarea] - **H**: on hold: could be text from FuelConsumptions reasons

**SLOPS AND FRESH WATER**

- [x] `slopsrob` [decimal] - map: SlopRob -> round - note: SlopRob: 7 rows on one vessel in two years - **0%**
- [ ] `slopswater` [decimal] - **N**: only a total SlopRob (7 rows, one vessel); no water/oil split
- [x] `freshwaterreceived` [decimal] - map: FreshWaterBunkered -> round - note: only when water was received - **1%**
- [x] `dailyfwproduction` [decimal] - map: FreshWaterProduced -> round - **41%**
- [ ] `charterercleaningchemicalsrob` [decimal] - **N**: charterer desk entry; not in the source
- [ ] `slopsoil` [decimal] - **N**: only a total SlopRob (7 rows, one vessel); no water/oil split
- [x] `freshwaterrob` [decimal] - map: FreshWaterRob -> round - **100%**
- [x] `freshwaterconsumed` [decimal] - map: FreshWaterConsumptionDrinking, FreshWaterConsumptionTechnical, FreshWaterConsumptionWashing, FreshWaterConsumptionMiscellaneous -> sum - **93%**
- [ ] `charterercleaningkitonboard` [checkbox] - **N**: charterer desk entry; not in the source

**FUEL CHANGEOVER**

- [x] `fuelchangeoverrob` [table] - code: aggregate.py: Begin/EndFuelChangeOver pairs clipped to the window - **1%**

**IGS / HEATING / CLEANING INFORMATION**

- [x] `igsrunninghours` [decimal] - map: InertGasGeneratorOperatingHours -> seconds_to_hours - note: only while the IGS ran (in port) - **7%**
- [ ] `hourscargotankheatingmaintained` [decimal] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `numberoftanksheatingmaintained` [integer] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `hourscargotankheatingincreased` [decimal] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `numberoftanksheatingincreased` [integer] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `hourscargotankscleaned` [decimal] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `numberoftankscleaned` [decimal] - **N**: cargo-tank heating/cleaning is not in the source

**SHORE-SIDE ELECTRICITY (AT BERTH)**

- [x] `shoreelectricitykwhrs` [decimal] - map: ShorePowerWork -> divide _(verify: unit/column still unconfirmed)_ - note: ShorePowerWork is never populated on the Eagle fleet - **0%**
- [x] `shoreelectricityrunninghrs` [decimal] - map: ShorePowerDuration -> seconds_to_hours - note: ShorePowerDuration only while on shore power (rare) - **0%**

**MASTER'S NAME**

- [x] `firstname` [text] - code: officers extract (Master in command at the report time), else vessel config - **61%**
- [x] `lastname` [text] - code: officers extract (Master in command at the report time), else vessel config - **61%**

## ARRIVAL  (ArrivalNoticeForm) - 107 fields


**Vessel**

- [x] `imo` [text] - auto: form HTML - **100%**
- [x] `vesselName` [text] - auto: form HTML - **100%**
- [x] `vesselCode` [text] - auto: form HTML - **100%**
- [x] `formIdentifier` [text] - auto: form HTML - **100%**
- [x] `refId` [text] - auto: form HTML - **100%**
- [x] `clientIds` [text] - auto: form HTML - **100%**
- [x] `principalId` [text] - auto: form HTML - **100%**
- [x] `isBarge` [text] - auto: form HTML - **100%**
- [x] `clientName` [text] - auto: form HTML - **100%**

**VOYAGE**

- [x] `voyagenumber` [integer] - map: VoyageName -> extract_digits - **100%**
- [x] `port` [select] - code: current port call matched to the ports master (code / name / position / port review); blank at sea - **96%**
- [x] `reporttime` [datetime] - map: LocalTime, UniversalTimeCoordinated -> iso_datetime_from_local_utc - **100%**
- [x] `vesselcondition` [select] - map: VoyageStage -> map_values; code: overridden from cargo onboard (> 1,000 MT = Laden) - **100%**
- [x] `latitude` [text] - map: Latitude -> radians_to_lat; code: in-port carry-forward of the last report's fix - **100%**
- [x] `longitude` [text] - map: Longitude -> radians_to_lon; code: in-port carry-forward of the last report's fix - **100%**
- [x] `withiniceedge` [select] - map: IsInIceConditions -> bool_to_yesno - **100%**
- [x] `refugeportcall` [select] - const: 'No' - **100%**
- [x] `stsoperation` [select] - const: 'No' - **100%**
- [ ] `stslocation` [select] - **N**: no STS location in the source (STS Operation is fixed to No)
- [x] `mainremarks` [textarea] - map: Remarks -> auto - **20%**

**DISTANCE AND VESSEL**

- [x] `cpspeed` [decimal] - code: speedorder.py: the report's linked voyage speed order, m/s -> kn - **56%**
- [x] `observeddistancesincelastreport` [decimal] - code: window sum of DistanceOverGround since the last report (blank for berth noons) - **96%**
- [ ] `enginedistance` [decimal] - **N**: needs propeller pitch x revolutions; pitch is a ratio on 4 vessels only - left for the crew
- [x] `distbyspeedlognm` [decimal] - code: window sum of DistanceThroughWater since the last report - **96%**
- [x] `slip` [decimal] - map: ApparentSlip -> scale - **100%**
- [x] `mainenginehrs` [decimal] - code: window SeaPassageTime excluding stoppages (noon at sea / arrival only) - **100%**
- [x] `steaminghours` [decimal] - code: window SeaPassageTime + stoppage time (noon at sea / arrival only) - **100%**
- [x] `reportedspeed` [decimal] - map: DistanceOverGround, DurationSinceLastReport -> speed_from_m_s; code: noon at sea = window average; arrival/departure = AverageSpeedSinceLastReport - **100%**
- [ ] `mainenginerevs` [integer] - **H**: on hold: PropellerOperations.RevolutionCounter exists; the analyst leaves ME counter blank
- [x] `averagerpm` [decimal] - map: MeAverageRotationalSpeed -> scale - **100%**
- [x] `mainenginekwhrs` [decimal] - map: MeWork -> divide - **100%**
- [x] `averagekw` [decimal] - map: MePower -> divide - **100%**
- [x] `generatorone` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **38%**
- [x] `generatoronekwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **38%**
- [x] `generatortwo` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **0%**
- [x] `generatortwokwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **0%**
- [x] `generatorthree` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **4%**
- [x] `generatorthreekwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **4%**
- [x] `generatorfour` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **24%**
- [x] `generatorfourkwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **24%**
- [x] `meoutput` [decimal] - map: MeLoad -> extract_percent - **100%**
- [ ] `fwgeneratorhours` [decimal] - **N**: no fresh-water generator running hours in the source
- [x] `avgcargotemp` [decimal] - map: AverageCargoTemperature -> round _(verify: unit/column still unconfirmed)_ - note: AverageCargoTemperature is never populated on the Eagle fleet - **0%**
- [x] `heading` [integer] - map: GeneralCourse -> radians_to_degrees; code: latest value in the window when the report row has none - **100%**
- [x] `auxboilerhours` [decimal] - map: BoilerRunningHours -> seconds_to_hours - **9%**
- [ ] `Incineratorhours` [decimal] - **N**: only incinerator fuel mass exists, no running hours
- [x] `fwddraft` [decimal] - map: DraftFore -> round; code: carried forward when the row has none - **100%**
- [x] `aftdraft` [decimal] - map: DraftAft -> round; code: carried forward when the row has none - **100%**
- [x] `meandraft` [decimal] - map: MeanDraft -> round; code: carried forward when the row has none - **100%**
- [x] `dwt` [decimal] - map: Deadweight -> kg_to_mt; code: carried forward when the row has none - **100%**
- [x] `displacement` [decimal] - map: Displacement -> kg_to_mt; code: carried forward when the row has none - **100%**
- [ ] `milesinseca` [decimal] - **H**: on hold: could sum distance on rows flagged in an ECA; the analyst leaves it blank
- [x] `watertype` [select] - const: 'Salt' - **100%**

**TECHNICAL PARAMETERS**

- [x] `metorque` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine Power / (2*pi*RPM), N*m - **0%**
- [x] `metchrgrrpm` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine turbocharger Speed, rev/s x 60 - **0%**
- [ ] `meaircoolerairtempindegc` [decimal] - **N**: no main-engine charge-air temperature before the cooler (ChargeAirTemp is on the A/Es only)
- [x] `meaircoolerairtempoutdegc` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine ScavAirTemp (after the cooler), K -> degC - **0%**
- [x] `meaircoolerwatertempin` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine AirCoolantTemp, K -> degC - **0%**
- [ ] `meaircoolerwatertempout` [decimal] - **N**: no air cooler water outlet temperature in the source
- [x] `dropafteraircooler` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine turbocharger PressureDrop, Pa -> mmWG - **0%**
- [x] `scavengeairpressuremmwg` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine ScavAirPressure, Pa -> mmWG - **0%**
- [x] `egbexhgastempin` [decimal] - code: enrich.engine_performance: EnginePerformanceStatus event within 1 h of the report, main engine turbocharger ExhaustTempAfter (= EGB inlet), K -> degC - **0%**
- [ ] `egbexhgastempoutdegc` [decimal] - **N**: no exhaust gas boiler outlet temperature in the source
- [ ] `fueltempatflowmeter` [decimal] - **N**: no fuel temperature at the flowmeter in the source
- [x] `aeseaload` [decimal] - map: eventdata:EngineOperations -> ae_load_kw _(verify: unit/column still unconfirmed)_ - **64%**
- [ ] `sterntubelublosttosealtr` [decimal] - **N**: only a stern-tube oil ROB exists (one vessel, constant 0.5), no loss figure
- [x] `robhightbncylinderoilltr` [decimal] - map: MeCylinderOilHSRob -> scale - **33%**
- [x] `roblowtbncylinderoilltr` [decimal] - map: MeCylinderOilLSRob -> scale - **100%**
- [x] `robmecrankcaseluboil` [decimal] - map: MeCirculatingOilRob -> scale - **100%**
- [x] `robaeluboilltr` [decimal] - map: AeCirculatingOilRob -> scale - **100%**
- [x] `totalbilgewatertankrobcubm` [decimal] - map: eventdata:TankSoundings -> tank_sounding_volume; code: latest value in the window when the report row has none - **53%**
- [x] `totalbilgewatertankcontentofmax` [decimal] - map: FillingRatioBilgeTanks -> scale; code: latest value in the window when the report row has none _(verify: unit/column still unconfirmed)_ - **53%**
- [x] `totalsludgetankcontentofmax` [decimal] - map: FillingRatioSludgeTanks -> scale; code: latest value in the window when the report row has none _(verify: unit/column still unconfirmed)_ - **53%**
- [x] `totalsludgetankrobcubm` [decimal] - map: SludgeRob -> auto; code: latest value in the window when the report row has none - **53%**

**WEATHER**

- [x] `airtemp` [decimal] - map: eventdata:Weather.AirTemperature -> kelvin_to_celsius - **84%**
- [x] `seatemp` [decimal] - map: eventdata:Weather.SeaWaterTemperature -> kelvin_to_celsius - **0%**
- [x] `barpressure` [decimal] - map: eventdata:Weather.BarometricPressure -> pa_to_bar - **82%**
- [x] `mainwindforce` [select] - map: eventdata:Weather.WindSpeedBft -> ms_to_beaufort - **96%**
- [x] `winddirection` [select] - map: eventdata:Weather.WindDir -> radians_to_degrees - **82%**
- [x] `swell` [select] - map: eventdata:Weather.Swell1WaveHeight, Weather.Swell1WavePeriod -> swell_code - note: needs a swell height AND period; swell is reported on a minority of reports - **0%**
- [x] `swellheight` [decimal] - map: SwellHeight -> round, else eventdata:Weather.Swell1WaveHeight - note: swell is reported on a minority of reports (mostly 5 vessels) - **0%**
- [x] `swelldirection` [select] - map: SwellDirection -> radians_to_degrees, else eventdata:Weather.Swell1WaveDir - note: swell is reported on a minority of reports (mostly 5 vessels) - **0%**
- [x] `mainseastate` [select] - map: eventdata:Weather.WindWaveHeight -> douglas_sea_state - **96%**
- [x] `seaheight` [decimal] - map: eventdata:Weather.WindWaveHeight -> round - **96%**
- [ ] `seadirection` [select] - **H**: on hold: WindWaveDir is never filled; could assume the wind direction

**EVENTS**

- [x] `atseaeventrobdetails` [table] - code: aggregate.py: events in the window (maneuvers / cargo ops / idle) with prorated fuel - **0%**
  - remarks: **N** free text, no source. Start position is only set for logged events (cargo / idle slices have no fix of their own).

**BUNKER ROB**

- [x] `atseabunkerrobdetails` [table] - code: aggregate.py FUEL_SPEC: ROB + consumption per machine, grade-TOTAL columns, kg -> MT - **100%**
  - columns never filled in the sample: viscosity, lcv, maneuver, loaddischarge, deballast, igs, incinerator, cargoheating, tankcleaning, others, flushing
  - Operation-based columns (maneuver, loaddischarge, deballast, cargoheating, tankcleaning, flushing): **H** on hold - FuelConsumptions.ReasonKey has the split; needs a no-double-count decision.
  - lcv / viscosity: **H** on hold - per-BDN values exist; needs the BDN-in-use decision.
  - Blend (biofuel) ROB / consumption: **H** on hold: blend / biofuel handling (needs the blend register + fuel-type code).
- [ ] `twentyfourhrsotherconstypereasonduration` [textarea] - **H**: on hold: could be text from FuelConsumptions reasons

**FUEL CHANGEOVER**

- [x] `fuelchangeoverrob` [table] - code: aggregate.py: Begin/EndFuelChangeOver pairs clipped to the window - **0%**

**IGS / HEATING / CLEANING INFORMATION**

- [x] `igsrunninghours` [decimal] - map: InertGasGeneratorOperatingHours -> seconds_to_hours - note: only while the IGS ran (in port) - **0%**
- [ ] `hourscargotankheatingmaintained` [decimal] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `numberoftanksheatingmaintained` [integer] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `hourscargotankheatingincreased` [decimal] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `numberoftanksheatingincreased` [integer] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `hourscargotankscleaned` [decimal] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `numberoftankscleaned` [decimal] - **N**: cargo-tank heating/cleaning is not in the source

**SLOPS AND FRESH WATER**

- [x] `slopsrob` [decimal] - map: SlopRob -> round - note: SlopRob: 7 rows on one vessel in two years - **0%**
- [ ] `slopswater` [decimal] - **N**: only a total SlopRob (7 rows, one vessel); no water/oil split
- [x] `freshwaterreceived` [decimal] - map: FreshWaterBunkered -> round - note: only when water was received - **0%**
- [x] `dailyfwproduction` [decimal] - map: FreshWaterProduced -> round - **78%**
- [ ] `charterercleaningchemicalsrob` [decimal] - **N**: charterer desk entry; not in the source
- [ ] `slopsoil` [decimal] - **N**: only a total SlopRob (7 rows, one vessel); no water/oil split
- [x] `freshwaterrob` [decimal] - map: FreshWaterRob -> round - **100%**
- [x] `freshwaterconsumed` [decimal] - map: FreshWaterConsumptionDrinking, FreshWaterConsumptionTechnical, FreshWaterConsumptionWashing, FreshWaterConsumptionMiscellaneous -> sum - **84%**
- [ ] `charterercleaningkitonboard` [checkbox] - **N**: charterer desk entry; not in the source

**MASTER'S NAME**

- [x] `firstname` [text] - code: officers extract (Master in command at the report time), else vessel config - **36%**
- [x] `lastname` [text] - code: officers extract (Master in command at the report time), else vessel config - **36%**

## DEPARTURE  (DepartureNoticeForm) - 91 fields


**Vessel**

- [x] `imo` [text] - auto: form HTML - **100%**
- [x] `vesselName` [text] - auto: form HTML - **100%**
- [x] `vesselCode` [text] - auto: form HTML - **100%**
- [x] `formIdentifier` [text] - auto: form HTML - **100%**
- [x] `refId` [text] - auto: form HTML - **100%**
- [x] `clientIds` [text] - auto: form HTML - **100%**
- [x] `principalId` [text] - auto: form HTML - **100%**
- [x] `isBarge` [text] - auto: form HTML - **100%**
- [x] `clientName` [text] - auto: form HTML - **100%**

**VOYAGE**

- [x] `voyagenumber` [integer] - map: VoyageName -> extract_digits - **100%**
- [x] `port` [select] - code: current port call matched to the ports master (code / name / position / port review); blank at sea - **98%**
- [x] `reporttime` [datetime] - map: LocalTime, UniversalTimeCoordinated -> iso_datetime_from_local_utc - **100%**
- [x] `vesselcondition` [select] - map: NextVoyageStage, VoyageStage -> map_values; code: overridden from cargo onboard (> 1,000 MT = Laden) - **100%**
- [x] `latitude` [text] - map: Latitude -> radians_to_lat; code: in-port carry-forward of the last report's fix - **100%**
- [x] `longitude` [text] - map: Longitude -> radians_to_lon; code: in-port carry-forward of the last report's fix - **100%**
- [x] `withiniceedge` [select] - map: IsInIceConditions -> bool_to_yesno - **100%**
- [x] `refugeportcall` [select] - const: 'No' - **100%**
- [x] `stsoperation` [select] - const: 'No' - **100%**
- [ ] `stslocation` [select] - **N**: no STS location in the source (STS Operation is fixed to No)
- [x] `sbeengineatberth` [datetime] - map: StandByEngineLocal, StandByEngineUTC -> iso_datetime_from_local_utc; code: latest value in the window when the report row has none - **89%**
- [x] `mainremarks` [textarea] - map: Remarks -> auto - **17%**
- [x] `upcomingPorts` [table] - code: enrich.upcoming_ports - **57%**
  - columns never filled in the sample: via
  - via: **N** no source. ETA only when the crew reported one and it is still ahead (about 40% of passage reports). No table when the destination is not in the ports master.
- [ ] `expectedrobandintake` [table] - **N**: no planned arrival ROB / max intake in the source

**DISTANCE AND VESSEL**

- [x] `cpspeed` [decimal] - code: speedorder.py: the report's linked voyage speed order, m/s -> kn - **59%**
- [x] `observeddistancesincelastreport` [decimal] - code: window sum of DistanceOverGround since the last report (blank for berth noons) - **100%**
- [x] `mainenginehrs` [decimal] - code: window SeaPassageTime excluding stoppages (noon at sea / arrival only) - **0%**
- [x] `reportedspeed` [decimal] - map: DistanceOverGround, DurationSinceLastReport -> speed_from_m_s; code: noon at sea = window average; arrival/departure = AverageSpeedSinceLastReport - **100%**
- [x] `generatorone` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **59%**
- [x] `generatoronekwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **59%**
- [x] `generatortwo` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **59%**
- [x] `generatortwokwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **59%**
- [x] `generatorthree` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **39%**
- [x] `generatorthreekwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **39%**
- [x] `generatorfour` [decimal] - map: eventdata:EngineOperations -> engine_hours _(verify: unit/column still unconfirmed)_ - **46%**
- [x] `generatorfourkwhrs` [decimal] - map: eventdata:EngineOperations -> engine_kwh _(verify: unit/column still unconfirmed)_ - **46%**
- [x] `auxboilerhours` [decimal] - map: BoilerRunningHours -> seconds_to_hours - **96%**
- [ ] `Incineratorhours` [decimal] - **N**: only incinerator fuel mass exists, no running hours
- [ ] `fwgeneratorhours` [decimal] - **N**: no fresh-water generator running hours in the source
- [x] `fwddraft` [decimal] - map: DraftFore -> round; code: carried forward when the row has none - **100%**
- [x] `aftdraft` [decimal] - map: DraftAft -> round; code: carried forward when the row has none - **100%**
- [x] `meandraft` [decimal] - map: MeanDraft -> round; code: carried forward when the row has none - **100%**
- [x] `dwt` [decimal] - map: Deadweight -> kg_to_mt; code: carried forward when the row has none - **100%**
- [x] `displacement` [decimal] - map: Displacement -> kg_to_mt; code: carried forward when the row has none - **100%**
- [x] `watertype` [select] - const: 'Salt' - **100%**
- [x] `cargoonboard` [decimal] - code: last non-empty TotalCargoWeight at/before the report, kg -> MT - **100%**

**TECHNICAL PARAMETERS**

- [x] `aeseaload` [decimal] - map: eventdata:EngineOperations -> ae_load_kw _(verify: unit/column still unconfirmed)_ - **65%**
- [ ] `sterntubelublosttosealtr` [decimal] - **N**: only a stern-tube oil ROB exists (one vessel, constant 0.5), no loss figure
- [x] `robhightbncylinderoilltr` [decimal] - map: MeCylinderOilHSRob -> scale - **33%**
- [x] `roblowtbncylinderoilltr` [decimal] - map: MeCylinderOilLSRob -> scale - **100%**
- [x] `robmecrankcaseluboil` [decimal] - map: MeCirculatingOilRob -> scale - **100%**
- [x] `robaeluboilltr` [decimal] - map: AeCirculatingOilRob -> scale - **100%**
- [x] `totalbilgewatertankrobcubm` [decimal] - map: eventdata:TankSoundings -> tank_sounding_volume; code: latest value in the window when the report row has none - **85%**
- [x] `totalbilgewatertankcontentofmax` [decimal] - map: FillingRatioBilgeTanks -> scale; code: latest value in the window when the report row has none _(verify: unit/column still unconfirmed)_ - **85%**
- [x] `totalsludgetankcontentofmax` [decimal] - map: FillingRatioSludgeTanks -> scale; code: latest value in the window when the report row has none _(verify: unit/column still unconfirmed)_ - **85%**
- [x] `totalsludgetankrobcubm` [decimal] - map: SludgeRob -> auto; code: latest value in the window when the report row has none - **85%**

**WEATHER**

- [x] `airtemp` [decimal] - map: eventdata:Weather.AirTemperature -> kelvin_to_celsius - **61%**
- [x] `seatemp` [decimal] - map: eventdata:Weather.SeaWaterTemperature -> kelvin_to_celsius - **0%**
- [x] `barpressure` [decimal] - map: eventdata:Weather.BarometricPressure -> pa_to_bar - **61%**
- [x] `mainwindforce` [select] - map: eventdata:Weather.WindSpeedBft -> ms_to_beaufort - **61%**
- [x] `winddirection` [select] - map: eventdata:Weather.WindDir -> radians_to_degrees - **61%**
- [x] `swell` [select] - map: eventdata:Weather.Swell1WaveHeight, Weather.Swell1WavePeriod -> swell_code - note: needs a swell height AND period; swell is reported on a minority of reports - **0%**
- [x] `swellheight` [decimal] - map: SwellHeight -> round, else eventdata:Weather.Swell1WaveHeight - note: swell is reported on a minority of reports (mostly 5 vessels) - **0%**
- [x] `swelldirection` [select] - map: SwellDirection -> radians_to_degrees, else eventdata:Weather.Swell1WaveDir - note: swell is reported on a minority of reports (mostly 5 vessels) - **0%**
- [x] `mainseastate` [select] - map: eventdata:Weather.WindWaveHeight -> douglas_sea_state - **61%**
- [x] `seaheight` [decimal] - map: eventdata:Weather.WindWaveHeight -> round - **61%**
- [ ] `seadirection` [select] - **H**: on hold: WindWaveDir is never filled; could assume the wind direction

**EVENTS**

- [x] `inporteventrobdetails` [table] - code: aggregate.py: events in the window (maneuvers / cargo ops / idle) with prorated fuel - **91%**
  - columns never filled in the sample: remarks
  - remarks: **N** free text, no source. Start position is only set for logged events (cargo / idle slices have no fix of their own).

**BUNKER ROB**

- [x] `inportbunkerrobdetails` [table] - code: aggregate.py FUEL_SPEC: ROB + consumption per machine, grade-TOTAL columns, kg -> MT - **100%**
  - columns never filled in the sample: viscosity, lcv, maneuver, loaddischarge, deballast, incinerator, cargoheating, tankcleaning, others, flushing
  - Operation-based columns (maneuver, loaddischarge, deballast, cargoheating, tankcleaning, flushing): **H** on hold - FuelConsumptions.ReasonKey has the split; needs a no-double-count decision.
  - lcv / viscosity: **H** on hold - per-BDN values exist; needs the BDN-in-use decision.
  - Blend (biofuel) ROB / consumption: **H** on hold: blend / biofuel handling (needs the blend register + fuel-type code).
- [ ] `twentyfourhrsotherconstypereasonduration` [textarea] - **H**: on hold: could be text from FuelConsumptions reasons

**SLOPS AND FRESH WATER**

- [x] `slopsrob` [decimal] - map: SlopRob -> round - note: SlopRob: 7 rows on one vessel in two years - **0%**
- [ ] `slopswater` [decimal] - **N**: only a total SlopRob (7 rows, one vessel); no water/oil split
- [x] `freshwaterreceived` [decimal] - map: FreshWaterBunkered -> round; code: window sum when the report row has none - note: only when water was received - **2%**
- [x] `dailyfwproduction` [decimal] - map: FreshWaterProduced -> round; code: window sum when the report row has none - **22%**
- [ ] `charterercleaningchemicalsrob` [decimal] - **N**: charterer desk entry; not in the source
- [ ] `slopsoil` [decimal] - **N**: only a total SlopRob (7 rows, one vessel); no water/oil split
- [x] `freshwaterrob` [decimal] - map: FreshWaterRob -> round; code: latest value in the window when the report row has none - **89%**
- [x] `freshwaterconsumed` [decimal] - map: FreshWaterConsumptionDrinking, FreshWaterConsumptionTechnical, FreshWaterConsumptionWashing, FreshWaterConsumptionMiscellaneous -> sum; code: window sum when the report row has none - **76%**
- [ ] `charterercleaningkitonboard` [checkbox] - **N**: charterer desk entry; not in the source

**BERTHING-UNBERTHING DETAILS**

- [x] `berthingdetails` [table] - code: enrich.berthing_details - **98%**
  - columns never filled in the sample: berthnameship, ltallfast
  - ltallfast: **N** no all-fast time in the source. berthnameship: **N** the source has one free-text terminal/berth value, sent as terminalnamests. Tugs only when recorded (~4%).

**FUEL CHANGEOVER**

- [x] `fuelchangeoverrob` [table] - code: aggregate.py: Begin/EndFuelChangeOver pairs clipped to the window - **0%**

**IGS / HEATING / CLEANING INFORMATION**

- [x] `igsrunninghours` [decimal] - map: InertGasGeneratorOperatingHours -> seconds_to_hours; code: window sum when the report row has none - note: only while the IGS ran (in port) - **17%**
- [ ] `hourscargotankheatingmaintained` [decimal] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `numberoftanksheatingmaintained` [integer] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `hourscargotankheatingincreased` [decimal] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `numberoftanksheatingincreased` [integer] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `hourscargotankscleaned` [decimal] - **N**: cargo-tank heating/cleaning is not in the source
- [ ] `numberoftankscleaned` [decimal] - **N**: cargo-tank heating/cleaning is not in the source

**SHORE-SIDE ELECTRICITY (AT BERTH)**

- [x] `shoreelectricitykwhrs` [decimal] - map: ShorePowerWork -> divide _(verify: unit/column still unconfirmed)_ - note: ShorePowerWork is never populated on the Eagle fleet - **0%**
- [x] `shoreelectricityrunninghrs` [decimal] - map: ShorePowerDuration -> seconds_to_hours; code: window sum when the report row has none - note: ShorePowerDuration only while on shore power (rare) - **0%**

**MASTER'S NAME**

- [x] `firstname` [text] - code: officers extract (Master in command at the report time), else vessel config - **35%**
- [x] `lastname` [text] - code: officers extract (Master in command at the report time), else vessel config - **35%**

## BUNKER  (BunkerReportForm) - 24 fields


**Vessel**

- [x] `imo` [text] - auto: form HTML - **100%**
- [x] `vesselName` [text] - auto: form HTML - **100%**
- [x] `vesselCode` [text] - auto: form HTML - **100%**
- [x] `formIdentifier` [text] - auto: form HTML - **100%**
- [x] `refId` [text] - auto: form HTML - **100%**
- [x] `clientIds` [text] - auto: form HTML - **100%**
- [x] `principalId` [text] - auto: form HTML - **100%**
- [x] `isBarge` [text] - auto: form HTML - **100%**
- [x] `clientName` [text] - auto: form HTML - **100%**

**VOYAGE**

- [x] `voyagenumber` [integer] - code: pipeline: the Bunkering event's VoyageName, digits kept verbatim (new: on 222 of 224 archived bunkerings; the % below predates it) - **51%**
- [x] `port` [select] - code: pipeline: fuels.BdnLocation matched to the ports master, else nearest port / port review - **99%**
- [ ] `Supplier` [select] - **E**: BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)
- [ ] `bargename` [text] - **E**: BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)
- [ ] `bargealongside` [datetime] - **E**: BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)
- [ ] `bunkerhoseconnected` [datetime] - **E**: BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)
- [ ] `commencedbunkering` [datetime] - **E**: BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)
- [x] `reporttime` [datetime] - code: pipeline: the matched Bunkering event's LocalTime + offset - **100%**
- [ ] `bunkerhosedisconnected` [datetime] - **E**: BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)
- [ ] `bargecasteoff` [datetime] - **E**: BunkeringDetails is empty in all 26,555 event reports (the pipeline reads it when present)
- [x] `gsfueltypeandquantity` [table] - code: pipeline: fuels BDN rows (type, BDN no., density, sulphur %, viscosity cSt) + Bunkering masses - **100%**
  - Blend BDNs are mislabelled as the light fuel with no quantity: **H** on hold: blend / biofuel handling (needs the blend register + fuel-type code).
- [ ] `bdnbiofuel` [table] - **H**: on hold: blend / biofuel handling (needs the blend register + fuel-type code)
- [x] `mainremarks` [textarea] - const: '' - **0%**

**MASTER'S NAME**

- [x] `firstname` [text] - code: officers extract / vessel config - **94%**
- [x] `lastname` [text] - code: officers extract / vessel config - **94%**

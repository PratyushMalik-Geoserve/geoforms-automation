# Field coverage checklist - EAGLE PASSOS

Auto-generated (`python tools/field_checklist.py`). Legend: `[x]` covered, `[ ]` not mapped.
`(data)` = from a CSV column | `(const)` = fixed value | `(auto)` = filled from the HTML / officers | `(table)` = nested-table builder | `(stub)` = table placeholder (emits nothing yet).

Unmapped reason categories: **A** = wireable now (data present) | **B** = column exists but empty in this data window | **C** = not in the extract / crew-entered.


## NOON  (NoonReportForm) - 115 fields


**Vessel**

- [x] `imo` (auto: from form HTML)
- [x] `vesselName` (auto: from form HTML)
- [x] `vesselCode` (auto: from form HTML)
- [x] `formIdentifier` (auto: from form HTML)
- [x] `refId` (auto: from form HTML)
- [x] `clientIds` (auto: from form HTML)
- [x] `principalId` (auto: from form HTML)
- [x] `isBarge` (auto: from form HTML)
- [x] `clientName` (auto: from form HTML)

**VOYAGE**

- [x] `voyagenumber` (data: VoyageName -> extract_digits)
- [x] `location` (data: SystemCondition -> map_values)
- [x] `reporttime` (data: LocalTime, UniversalTimeCoordinated -> iso_datetime_from_local_utc)
- [x] `latitude` (data: Latitude -> decimal_deg_to_lat)
- [x] `longitude` (data: Longitude -> decimal_deg_to_lon)
- [x] `vesselcondition` (data: VoyageStage -> map_values)
- [x] `mainremarks` (data: Remarks -> auto)
- [x] `port` (data: PortName -> auto)
- [ ] `portetd` [datetime] - **B**: EtdEts column exists, empty in this window
- [x] `withiniceedge` (data: IsInIceConditions -> bool_to_yesno)
- [x] `refugeportcall` (const: 'No')
- [x] `stsoperation` (const: 'No')
- [ ] `stslocation` [select] - **C**: only relevant if STS Operation = Yes; crew-entered
- [ ] `upcomingPorts` (table stub - emits nothing yet)
- [ ] `expectedrobandintake` (table stub - emits nothing yet)

**DISTANCE AND VESSEL**

- [ ] `cpspeed` [decimal] - **A**: voyages.SpeedOrders present (7/7) but nested -> parse the speed-order blob
- [x] `observeddistancesincelastreport` (data: DistanceOverGround -> meters_to_nm)
- [x] `enginedistance` (data: DistanceThroughWater -> meters_to_nm)
- [x] `distbyspeedlognm` (data: DistanceThroughWater -> meters_to_nm)
- [x] `slip` (data: ApparentSlip -> scale)
- [x] `mainenginehrs` (data: SteamingTime -> seconds_to_hours)
- [x] `steaminghours` (data: SteamingTime -> seconds_to_hours)
- [x] `reportedspeed` (data: AverageSpeedSinceLastReport -> round)
- [ ] `mainenginerevs` [integer] - **B**: MeAverageRotationalSpeed is a rate; 'total revs' definition unclear
- [x] `averagerpm` (data: MeAverageRotationalSpeed -> scale)
- [x] `mainenginekwhrs` (data: MeWork -> divide)
- [x] `averagekw` (data: MePower -> divide)
- [ ] `generatorone` [decimal] - **A**: eventdata EngineOperations AE_AE1 RunningHours -> hrs (needs AE builder)
- [ ] `generatoronekwhrs` [decimal] - **A**: eventdata AE_AE1 AveragePower x hours -> kWh (needs AE builder)
- [ ] `generatortwo` [decimal] - **B**: eventdata AE_AE2 exists but idle this event
- [ ] `generatortwokwhrs` [decimal] - **B**: eventdata AE_AE2 exists but idle this event
- [ ] `generatorthree` [decimal] - **B**: eventdata AE_AE3 exists but idle this event
- [ ] `generatorthreekwhrs` [decimal] - **B**: eventdata AE_AE3 exists but idle this event
- [ ] `generatorfour` [decimal] - **B**: eventdata AE_AE4 exists but idle this event
- [ ] `generatorfourkwhrs` [decimal] - **B**: eventdata AE_AE4 exists but idle this event
- [ ] `meoutput` [decimal] - **A**: MeLoad populated (31/43) e.g. 'ME1 : 32%' -> parse the percent
- [ ] `fwgeneratorhours` [decimal] - **C**: no FW-generator running-hours column
- [ ] `avgcargotemp` [decimal] - **B**: AverageCargoTemperature exists, empty in this window
- [x] `heading` (data: GeneralCourse -> radians_to_degrees)
- [x] `auxboilerhours` (data: BoilerRunningHours -> seconds_to_hours)
- [ ] `Incineratorhours` [decimal] - **C**: only incinerator consumption MASS exists, not running hours
- [x] `fwddraft` (data: DraftFore -> round)
- [x] `aftdraft` (data: DraftAft -> round)
- [x] `meandraft` (data: MeanDraft -> round)
- [x] `dwt` (data: Deadweight -> kg_to_mt)
- [x] `displacement` (data: Displacement -> kg_to_mt)

**TECHNICAL PARAMETERS**

- [ ] `metorque` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `metchrgrrpm` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `meaircoolerairtempindegc` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `meaircoolerairtempoutdegc` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `meaircoolerwatertempin` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `meaircoolerwatertempout` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `dropafteraircooler` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `scavengeairpressuremmwg` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `egbexhgastempin` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `egbexhgastempoutdegc` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `fueltempatflowmeter` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `aeseaload` [decimal] - **A**: eventdata EngineOperations AE AveragePower (806000 W -> 806 kW)
- [ ] `sterntubelublosttosealtr` [decimal] - **C**: no 'lost to sea' column (only a stern-tube ROB)
- [x] `robhightbncylinderoilltr` (data: MeCylinderOilHSRob -> auto)
- [x] `roblowtbncylinderoilltr` (data: MeCylinderOilLSRob -> auto)
- [x] `robmecrankcaseluboil` (data: MeCirculatingOilRob -> auto)
- [x] `robaeluboilltr` (data: AeCirculatingOilRob -> auto)
- [ ] `totalbilgewatertankrobcubm` [decimal] - **C**: no matching column found in the extract
- [ ] `totalbilgewatertankcontentofmax` [decimal] - **A**: FillingRatioBilgeTanks populated (27/43) x100 -> %
- [ ] `totalsludgetankcontentofmax` [decimal] - **A**: FillingRatioSludgeTanks populated (27/43) x100 -> %
- [x] `totalsludgetankrobcubm` (data: SludgeRob -> auto)

**WEATHER**

- [x] `airtemp` (data: eventdata:Weather.AirTemperature -> kelvin_to_celsius)
- [x] `seatemp` (data: eventdata:Weather.SeaWaterTemperature -> kelvin_to_celsius)
- [x] `barpressure` (data: eventdata:Weather.BarometricPressure -> pa_to_bar)
- [x] `mainwindforce` (data: eventdata:Weather.WindSpeedBft -> round)
- [x] `winddirection` (data: eventdata:Weather.WindDir -> radians_to_degrees)
- [ ] `swell` [select] - **C**: eventdata Weather.Swell1* null in the sample
- [ ] `swellheight` [decimal] - **C**: eventdata Weather.Swell1WaveHeight null in the sample
- [ ] `swelldirection` [select] - **C**: eventdata Weather.Swell1WaveDir null in the sample
- [ ] `mainseastate` [select] - **C**: sea-state code not present in the extract
- [x] `seaheight` (data: eventdata:Weather.WindWaveHeight -> round)
- [ ] `seadirection` [select] - **C**: sea direction not present in the extract

**EVENTS**

- [ ] `atseaeventrobdetails` (table stub - emits nothing yet)
- [ ] `inporteventrobdetails` (table stub - emits nothing yet)

**BUNKER ROB**

- [x] `atseabunkerrobdetails` (table: bunker_rob)
- [x] `inportbunkerrobdetails` (table: bunker_rob)
- [ ] `twentyfourhrsotherconstypereasonduration` [textarea] - **C**: free-text remark; no data source

**SCRUBBER**

- [ ] `scrubberinoperation` [select] - **C**: scrubber columns empty (0/43); vessel likely has none - could default No
- [ ] `currentmodeofscrubber` [select] - **C**: scrubber columns empty (0/43); vessel likely has none

**SLOPS AND FRESH WATER**

- [x] `slopsrob` (data: SlopRob -> round)
- [ ] `slopswater` [decimal] - **C**: only total SlopRob exists (empty here); water/oil split is a desk entry
- [x] `freshwaterreceived` (data: FreshWaterBunkered -> round)
- [x] `dailyfwproduction` (data: FreshWaterProduced -> round)
- [ ] `charterercleaningchemicalsrob` [decimal] - **C**: charterer/cargo desk entry; no column
- [ ] `slopsoil` [decimal] - **C**: only total SlopRob exists (empty here); water/oil split is a desk entry
- [x] `freshwaterrob` (data: FreshWaterRob -> round)
- [x] `freshwaterconsumed` (data: FreshWaterConsumptionDrinking, FreshWaterConsumptionTechnical, FreshWaterConsumptionWashing, FreshWaterConsumptionMiscellaneous -> sum)
- [ ] `charterercleaningkitonboard` [checkbox] - **C**: charterer/cargo desk entry; no column

**FUEL CHANGEOVER**

- [ ] `fuelchangeoverrob` (table stub - emits nothing yet)

**IGS / HEATING / CLEANING INFORMATION**

- [ ] `igsrunninghours` [decimal] - **A**: InertGasGeneratorOperatingHours populated (5/43, in port) -> hrs
- [ ] `hourscargotankheatingmaintained` [decimal] - **C**: cargo-tank op; crew-entered
- [ ] `numberoftanksheatingmaintained` [integer] - **C**: cargo-tank op; crew-entered
- [ ] `hourscargotankheatingincreased` [decimal] - **C**: cargo-tank op; crew-entered
- [ ] `numberoftanksheatingincreased` [integer] - **C**: cargo-tank op; crew-entered
- [ ] `hourscargotankscleaned` [decimal] - **C**: cargo-tank op; crew-entered
- [ ] `numberoftankscleaned` [decimal] - **C**: cargo-tank op; crew-entered

**SHORE-SIDE ELECTRICITY (AT BERTH)**

- [ ] `shoreelectricitykwhrs` [decimal] - **B**: ShorePowerWork exists, empty (only on shore power in port)
- [ ] `shoreelectricityrunninghrs` [decimal] - **B**: ShorePowerDuration exists, empty (only on shore power)

**MASTER'S NAME**

- [x] `firstname` (auto: officers / vessel config)
- [x] `lastname` (auto: officers / vessel config)

## ARRIVAL  (ArrivalNoticeForm) - 109 fields


**Vessel**

- [x] `imo` (auto: from form HTML)
- [x] `vesselName` (auto: from form HTML)
- [x] `vesselCode` (auto: from form HTML)
- [x] `formIdentifier` (auto: from form HTML)
- [x] `refId` (auto: from form HTML)
- [x] `clientIds` (auto: from form HTML)
- [x] `principalId` (auto: from form HTML)
- [x] `isBarge` (auto: from form HTML)
- [x] `clientName` (auto: from form HTML)

**VOYAGE**

- [x] `voyagenumber` (data: VoyageName -> extract_digits)
- [x] `port` (data: PortName -> auto)
- [x] `reporttime` (data: LocalTime, UniversalTimeCoordinated -> iso_datetime_from_local_utc)
- [x] `vesselcondition` (data: VoyageStage -> map_values)
- [x] `latitude` (data: Latitude -> decimal_deg_to_lat)
- [x] `longitude` (data: Longitude -> decimal_deg_to_lon)
- [x] `withiniceedge` (data: IsInIceConditions -> bool_to_yesno)
- [x] `refugeportcall` (const: 'No')
- [x] `stsoperation` (const: 'No')
- [ ] `stslocation` [select] - **C**: only relevant if STS Operation = Yes; crew-entered
- [x] `mainremarks` (data: Remarks -> auto)

**DISTANCE AND VESSEL**

- [ ] `cpspeed` [decimal] - **A**: voyages.SpeedOrders present (7/7) but nested -> parse the speed-order blob
- [x] `observeddistancesincelastreport` (data: DistanceOverGround -> meters_to_nm)
- [x] `enginedistance` (data: DistanceThroughWater -> meters_to_nm)
- [x] `distbyspeedlognm` (data: DistanceThroughWater -> meters_to_nm)
- [x] `slip` (data: ApparentSlip -> scale)
- [x] `mainenginehrs` (data: SteamingTime -> seconds_to_hours)
- [x] `steaminghours` (data: SteamingTime -> seconds_to_hours)
- [x] `reportedspeed` (data: AverageSpeedSinceLastReport -> round)
- [ ] `mainenginerevs` [integer] - **B**: MeAverageRotationalSpeed is a rate; 'total revs' definition unclear
- [x] `averagerpm` (data: MeAverageRotationalSpeed -> scale)
- [x] `mainenginekwhrs` (data: MeWork -> divide)
- [x] `averagekw` (data: MePower -> divide)
- [ ] `generatorone` [decimal] - **A**: eventdata EngineOperations AE_AE1 RunningHours -> hrs (needs AE builder)
- [ ] `generatoronekwhrs` [decimal] - **A**: eventdata AE_AE1 AveragePower x hours -> kWh (needs AE builder)
- [ ] `generatortwo` [decimal] - **B**: eventdata AE_AE2 exists but idle this event
- [ ] `generatortwokwhrs` [decimal] - **B**: eventdata AE_AE2 exists but idle this event
- [ ] `generatorthree` [decimal] - **B**: eventdata AE_AE3 exists but idle this event
- [ ] `generatorthreekwhrs` [decimal] - **B**: eventdata AE_AE3 exists but idle this event
- [ ] `generatorfour` [decimal] - **B**: eventdata AE_AE4 exists but idle this event
- [ ] `generatorfourkwhrs` [decimal] - **B**: eventdata AE_AE4 exists but idle this event
- [ ] `meoutput` [decimal] - **A**: MeLoad populated (31/43) e.g. 'ME1 : 32%' -> parse the percent
- [ ] `fwgeneratorhours` [decimal] - **C**: no FW-generator running-hours column
- [ ] `avgcargotemp` [decimal] - **B**: AverageCargoTemperature exists, empty in this window
- [x] `heading` (data: GeneralCourse -> radians_to_degrees)
- [x] `auxboilerhours` (data: BoilerRunningHours -> seconds_to_hours)
- [ ] `Incineratorhours` [decimal] - **C**: only incinerator consumption MASS exists, not running hours
- [x] `fwddraft` (data: DraftFore -> round)
- [x] `aftdraft` (data: DraftAft -> round)
- [x] `meandraft` (data: MeanDraft -> round)
- [x] `dwt` (data: Deadweight -> kg_to_mt)
- [x] `displacement` (data: Displacement -> kg_to_mt)
- [x] `milesinseca` (data: DistanceOverGround -> meters_to_nm)
- [ ] `watertype` [select] - **C**: Sea/Fresh/Brackish; crew-entered, no column

**TECHNICAL PARAMETERS**

- [ ] `metorque` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `metchrgrrpm` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `meaircoolerairtempindegc` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `meaircoolerairtempoutdegc` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `meaircoolerwatertempin` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `meaircoolerwatertempout` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `dropafteraircooler` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `scavengeairpressuremmwg` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `egbexhgastempin` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `egbexhgastempoutdegc` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `fueltempatflowmeter` [decimal] - **C**: engine-room gauge reading; no column in the extract
- [ ] `aeseaload` [decimal] - **A**: eventdata EngineOperations AE AveragePower (806000 W -> 806 kW)
- [ ] `sterntubelublosttosealtr` [decimal] - **C**: no 'lost to sea' column (only a stern-tube ROB)
- [x] `robhightbncylinderoilltr` (data: MeCylinderOilHSRob -> auto)
- [x] `roblowtbncylinderoilltr` (data: MeCylinderOilLSRob -> auto)
- [x] `robmecrankcaseluboil` (data: MeCirculatingOilRob -> auto)
- [x] `robaeluboilltr` (data: AeCirculatingOilRob -> auto)
- [ ] `totalbilgewatertankrobcubm` [decimal] - **C**: no matching column found in the extract
- [ ] `totalbilgewatertankcontentofmax` [decimal] - **A**: FillingRatioBilgeTanks populated (27/43) x100 -> %
- [ ] `totalsludgetankcontentofmax` [decimal] - **A**: FillingRatioSludgeTanks populated (27/43) x100 -> %
- [x] `totalsludgetankrobcubm` (data: SludgeRob -> auto)

**WEATHER**

- [x] `airtemp` (data: eventdata:Weather.AirTemperature -> kelvin_to_celsius)
- [x] `seatemp` (data: eventdata:Weather.SeaWaterTemperature -> kelvin_to_celsius)
- [x] `barpressure` (data: eventdata:Weather.BarometricPressure -> pa_to_bar)
- [x] `mainwindforce` (data: eventdata:Weather.WindSpeedBft -> round)
- [x] `winddirection` (data: eventdata:Weather.WindDir -> radians_to_degrees)
- [ ] `swell` [select] - **C**: eventdata Weather.Swell1* null in the sample
- [ ] `swellheight` [decimal] - **C**: eventdata Weather.Swell1WaveHeight null in the sample
- [ ] `swelldirection` [select] - **C**: eventdata Weather.Swell1WaveDir null in the sample
- [ ] `mainseastate` [select] - **C**: sea-state code not present in the extract
- [x] `seaheight` (data: eventdata:Weather.WindWaveHeight -> round)
- [ ] `seadirection` [select] - **C**: sea direction not present in the extract

**EVENTS**

- [ ] `atseaeventrobdetails` (table stub - emits nothing yet)

**BUNKER ROB**

- [x] `atseabunkerrobdetails` (table: bunker_rob)
- [ ] `twentyfourhrsotherconstypereasonduration` [textarea] - **C**: free-text remark; no data source

**SCRUBBER**

- [ ] `scrubberinoperation` [select] - **C**: scrubber columns empty (0/43); vessel likely has none - could default No
- [ ] `currentmodeofscrubber` [select] - **C**: scrubber columns empty (0/43); vessel likely has none

**FUEL CHANGEOVER**

- [ ] `fuelchangeoverrob` (table stub - emits nothing yet)

**IGS / HEATING / CLEANING INFORMATION**

- [ ] `igsrunninghours` [decimal] - **A**: InertGasGeneratorOperatingHours populated (5/43, in port) -> hrs
- [ ] `hourscargotankheatingmaintained` [decimal] - **C**: cargo-tank op; crew-entered
- [ ] `numberoftanksheatingmaintained` [integer] - **C**: cargo-tank op; crew-entered
- [ ] `hourscargotankheatingincreased` [decimal] - **C**: cargo-tank op; crew-entered
- [ ] `numberoftanksheatingincreased` [integer] - **C**: cargo-tank op; crew-entered
- [ ] `hourscargotankscleaned` [decimal] - **C**: cargo-tank op; crew-entered
- [ ] `numberoftankscleaned` [decimal] - **C**: cargo-tank op; crew-entered

**SLOPS AND FRESH WATER**

- [x] `slopsrob` (data: SlopRob -> round)
- [ ] `slopswater` [decimal] - **C**: only total SlopRob exists (empty here); water/oil split is a desk entry
- [x] `freshwaterreceived` (data: FreshWaterBunkered -> round)
- [x] `dailyfwproduction` (data: FreshWaterProduced -> round)
- [ ] `charterercleaningchemicalsrob` [decimal] - **C**: charterer/cargo desk entry; no column
- [ ] `slopsoil` [decimal] - **C**: only total SlopRob exists (empty here); water/oil split is a desk entry
- [x] `freshwaterrob` (data: FreshWaterRob -> round)
- [x] `freshwaterconsumed` (data: FreshWaterConsumptionDrinking, FreshWaterConsumptionTechnical, FreshWaterConsumptionWashing, FreshWaterConsumptionMiscellaneous -> sum)
- [ ] `charterercleaningkitonboard` [checkbox] - **C**: charterer/cargo desk entry; no column

**MASTER'S NAME**

- [x] `firstname` (auto: officers / vessel config)
- [x] `lastname` (auto: officers / vessel config)

## DEPARTURE  (DepartureNoticeForm) - 93 fields


**Vessel**

- [x] `imo` (auto: from form HTML)
- [x] `vesselName` (auto: from form HTML)
- [x] `vesselCode` (auto: from form HTML)
- [x] `formIdentifier` (auto: from form HTML)
- [x] `refId` (auto: from form HTML)
- [x] `clientIds` (auto: from form HTML)
- [x] `principalId` (auto: from form HTML)
- [x] `isBarge` (auto: from form HTML)
- [x] `clientName` (auto: from form HTML)

**VOYAGE**

- [x] `voyagenumber` (data: VoyageName -> extract_digits)
- [x] `port` (data: PortName -> auto)
- [x] `reporttime` (data: LocalTime, UniversalTimeCoordinated -> iso_datetime_from_local_utc)
- [x] `vesselcondition` (data: VoyageStage -> map_values)
- [x] `latitude` (data: Latitude -> decimal_deg_to_lat)
- [x] `longitude` (data: Longitude -> decimal_deg_to_lon)
- [x] `withiniceedge` (data: IsInIceConditions -> bool_to_yesno)
- [x] `refugeportcall` (const: 'No')
- [x] `stsoperation` (const: 'No')
- [ ] `stslocation` [select] - **C**: only relevant if STS Operation = Yes; crew-entered
- [x] `sbeengineatberth` (data: StandByEngineLocal, StandByEngineUTC -> iso_datetime_from_local_utc)
- [x] `mainremarks` (data: Remarks -> auto)
- [ ] `upcomingPorts` (table stub - emits nothing yet)
- [ ] `expectedrobandintake` (table stub - emits nothing yet)

**DISTANCE AND VESSEL**

- [ ] `cpspeed` [decimal] - **A**: voyages.SpeedOrders present (7/7) but nested -> parse the speed-order blob
- [x] `observeddistancesincelastreport` (data: DistanceOverGround -> meters_to_nm)
- [x] `mainenginehrs` (data: SteamingTime -> seconds_to_hours)
- [x] `reportedspeed` (data: AverageSpeedSinceLastReport -> round)
- [ ] `generatorone` [decimal] - **A**: eventdata EngineOperations AE_AE1 RunningHours -> hrs (needs AE builder)
- [ ] `generatoronekwhrs` [decimal] - **A**: eventdata AE_AE1 AveragePower x hours -> kWh (needs AE builder)
- [ ] `generatortwo` [decimal] - **B**: eventdata AE_AE2 exists but idle this event
- [ ] `generatortwokwhrs` [decimal] - **B**: eventdata AE_AE2 exists but idle this event
- [ ] `generatorthree` [decimal] - **B**: eventdata AE_AE3 exists but idle this event
- [ ] `generatorthreekwhrs` [decimal] - **B**: eventdata AE_AE3 exists but idle this event
- [ ] `generatorfour` [decimal] - **B**: eventdata AE_AE4 exists but idle this event
- [ ] `generatorfourkwhrs` [decimal] - **B**: eventdata AE_AE4 exists but idle this event
- [x] `auxboilerhours` (data: BoilerRunningHours -> seconds_to_hours)
- [ ] `Incineratorhours` [decimal] - **C**: only incinerator consumption MASS exists, not running hours
- [ ] `fwgeneratorhours` [decimal] - **C**: no FW-generator running-hours column
- [x] `fwddraft` (data: DraftFore -> round)
- [x] `aftdraft` (data: DraftAft -> round)
- [x] `meandraft` (data: MeanDraft -> round)
- [x] `dwt` (data: Deadweight -> kg_to_mt)
- [x] `displacement` (data: Displacement -> kg_to_mt)
- [ ] `watertype` [select] - **C**: Sea/Fresh/Brackish; crew-entered, no column
- [x] `cargoonboard` (data: TotalCargoWeight -> kg_to_mt)

**TECHNICAL PARAMETERS**

- [ ] `aeseaload` [decimal] - **A**: eventdata EngineOperations AE AveragePower (806000 W -> 806 kW)
- [ ] `sterntubelublosttosealtr` [decimal] - **C**: no 'lost to sea' column (only a stern-tube ROB)
- [x] `robhightbncylinderoilltr` (data: MeCylinderOilHSRob -> auto)
- [x] `roblowtbncylinderoilltr` (data: MeCylinderOilLSRob -> auto)
- [x] `robmecrankcaseluboil` (data: MeCirculatingOilRob -> auto)
- [x] `robaeluboilltr` (data: AeCirculatingOilRob -> auto)
- [ ] `totalbilgewatertankrobcubm` [decimal] - **C**: no matching column found in the extract
- [ ] `totalbilgewatertankcontentofmax` [decimal] - **A**: FillingRatioBilgeTanks populated (27/43) x100 -> %
- [ ] `totalsludgetankcontentofmax` [decimal] - **A**: FillingRatioSludgeTanks populated (27/43) x100 -> %
- [x] `totalsludgetankrobcubm` (data: SludgeRob -> auto)

**WEATHER**

- [x] `airtemp` (data: eventdata:Weather.AirTemperature -> kelvin_to_celsius)
- [x] `seatemp` (data: eventdata:Weather.SeaWaterTemperature -> kelvin_to_celsius)
- [x] `barpressure` (data: eventdata:Weather.BarometricPressure -> pa_to_bar)
- [x] `mainwindforce` (data: eventdata:Weather.WindSpeedBft -> round)
- [x] `winddirection` (data: eventdata:Weather.WindDir -> radians_to_degrees)
- [ ] `swell` [select] - **C**: eventdata Weather.Swell1* null in the sample
- [ ] `swellheight` [decimal] - **C**: eventdata Weather.Swell1WaveHeight null in the sample
- [ ] `swelldirection` [select] - **C**: eventdata Weather.Swell1WaveDir null in the sample
- [ ] `mainseastate` [select] - **C**: sea-state code not present in the extract
- [x] `seaheight` (data: eventdata:Weather.WindWaveHeight -> round)
- [ ] `seadirection` [select] - **C**: sea direction not present in the extract

**EVENTS**

- [ ] `inporteventrobdetails` (table stub - emits nothing yet)

**BUNKER ROB**

- [x] `inportbunkerrobdetails` (table: bunker_rob)
- [ ] `twentyfourhrsotherconstypereasonduration` [textarea] - **C**: free-text remark; no data source

**SCRUBBER**

- [ ] `scrubberinoperation` [select] - **C**: scrubber columns empty (0/43); vessel likely has none - could default No
- [ ] `currentmodeofscrubber` [select] - **C**: scrubber columns empty (0/43); vessel likely has none

**SLOPS AND FRESH WATER**

- [x] `slopsrob` (data: SlopRob -> round)
- [ ] `slopswater` [decimal] - **C**: only total SlopRob exists (empty here); water/oil split is a desk entry
- [x] `freshwaterreceived` (data: FreshWaterBunkered -> round)
- [x] `dailyfwproduction` (data: FreshWaterProduced -> round)
- [ ] `charterercleaningchemicalsrob` [decimal] - **C**: charterer/cargo desk entry; no column
- [ ] `slopsoil` [decimal] - **C**: only total SlopRob exists (empty here); water/oil split is a desk entry
- [x] `freshwaterrob` (data: FreshWaterRob -> round)
- [x] `freshwaterconsumed` (data: FreshWaterConsumptionDrinking, FreshWaterConsumptionTechnical, FreshWaterConsumptionWashing, FreshWaterConsumptionMiscellaneous -> sum)
- [ ] `charterercleaningkitonboard` [checkbox] - **C**: charterer/cargo desk entry; no column

**BERTHING-UNBERTHING DETAILS**

- [ ] `berthingdetails` (table stub - emits nothing yet)

**FUEL CHANGEOVER**

- [ ] `fuelchangeoverrob` (table stub - emits nothing yet)

**IGS / HEATING / CLEANING INFORMATION**

- [ ] `igsrunninghours` [decimal] - **A**: InertGasGeneratorOperatingHours populated (5/43, in port) -> hrs
- [ ] `hourscargotankheatingmaintained` [decimal] - **C**: cargo-tank op; crew-entered
- [ ] `numberoftanksheatingmaintained` [integer] - **C**: cargo-tank op; crew-entered
- [ ] `hourscargotankheatingincreased` [decimal] - **C**: cargo-tank op; crew-entered
- [ ] `numberoftanksheatingincreased` [integer] - **C**: cargo-tank op; crew-entered
- [ ] `hourscargotankscleaned` [decimal] - **C**: cargo-tank op; crew-entered
- [ ] `numberoftankscleaned` [decimal] - **C**: cargo-tank op; crew-entered

**SHORE-SIDE ELECTRICITY (AT BERTH)**

- [ ] `shoreelectricitykwhrs` [decimal] - **B**: ShorePowerWork exists, empty (only on shore power in port)
- [ ] `shoreelectricityrunninghrs` [decimal] - **B**: ShorePowerDuration exists, empty (only on shore power)

**MASTER'S NAME**

- [x] `firstname` (auto: officers / vessel config)
- [x] `lastname` (auto: officers / vessel config)

## BUNKER  (BunkerReportForm) - 24 fields


**Vessel**

- [x] `imo` (auto: from form HTML)
- [x] `vesselName` (auto: from form HTML)
- [x] `vesselCode` (auto: from form HTML)
- [x] `formIdentifier` (auto: from form HTML)
- [x] `refId` (auto: from form HTML)
- [x] `clientIds` (auto: from form HTML)
- [x] `principalId` (auto: from form HTML)
- [x] `isBarge` (auto: from form HTML)
- [x] `clientName` (auto: from form HTML)

**VOYAGE**

- [ ] `voyagenumber` [integer] - **C**: bunker: needs the bunkering voyage context (fuels extract empty)
- [ ] `port` [select] - **C**: bunker: bunkering port; fuels extract empty
- [ ] `Supplier` [select] - **C**: bunker: eventdata.BunkeringDetails, only on an actual bunkering
- [x] `bargename` (data: BdnLocation -> auto)
- [ ] `bargealongside` [datetime] - **C**: bunker: eventdata.BunkeringDetails barge times, only on a bunkering
- [ ] `bunkerhoseconnected` [datetime] - **C**: bunker: eventdata.BunkeringDetails, only on a bunkering
- [ ] `commencedbunkering` [datetime] - **C**: bunker: eventdata.BunkeringDetails, only on a bunkering
- [x] `reporttime` (data: BdnDateTime -> iso_datetime)
- [ ] `bunkerhosedisconnected` [datetime] - **C**: bunker: eventdata.BunkeringDetails, only on a bunkering
- [ ] `bargecasteoff` [datetime] - **C**: bunker: eventdata.BunkeringDetails, only on a bunkering
- [ ] `gsfueltypeandquantity` (table stub - emits nothing yet)
- [ ] `bdnbiofuel` (table stub - emits nothing yet)
- [x] `mainremarks` (const: '')

**MASTER'S NAME**

- [x] `firstname` (auto: officers / vessel config)
- [x] `lastname` (auto: officers / vessel config)
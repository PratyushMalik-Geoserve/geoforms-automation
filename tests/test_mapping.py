from geoforms.mapping import load_mapping


def test_include_merge_and_overrides():
    noon = load_mapping("noon_report")
    # inherited from _common
    assert noon.fields["displacement"].source == "Displacement"
    assert noon.fields["displacement"].transform == "kg_to_mt"
    # defined in noon itself
    assert noon.fields["location"].transform == "map_values"
    assert noon.fields["reporttime"].source == ["LocalTime", "UniversalTimeCoordinated"]
    # meta + event types
    assert noon.form_id == "NoonReportForm"
    assert "NoonSea" in noon.event_types


def test_const_and_verify_parsing():
    noon = load_mapping("noon_report")
    assert noon.fields["refugeportcall"].has_const is True
    assert noon.fields["refugeportcall"].const == "No"
    assert noon.fields["generatorone"].verify is True   # a still-unconfirmed field
    assert noon.fields["averagerpm"].verify is False   # confirmed against the data
    # params passthrough (precision/factor)
    slip = noon.fields["slip"]
    assert slip.transform == "scale"
    assert slip.params.get("factor") == 100


def test_all_reports_load():
    for rep in ("noon_report", "arrival_notice", "departure_notice", "bunker_report"):
        m = load_mapping(rep)
        assert m.form_id
        # every transform referenced must exist
        from geoforms.transforms import TRANSFORMS
        for name, fm in m.fields.items():
            if fm.transform:
                assert fm.transform in TRANSFORMS, f"{rep}:{name} unknown transform {fm.transform}"

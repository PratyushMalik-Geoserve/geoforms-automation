"""load_formspec refuses a form HTML that carries only the hidden header (EAGLE
LYON's first form, 2026-10-27): every report built from it would go out empty."""
import pytest

from geoforms.formspec import load_formspec

HEADER = ('<div data-field-name="imo" data-field-type="text"><input name="imo" value="9795115"></div>'
          '<div data-field-name="refId" data-field-type="text"><input name="refId" value="x"></div>')
FIELD = ('<div data-field-name="averagespeed" data-field-type="decimal">'
         '<input name="averagespeed"></div>')


def _form(tmp_path, body, name):
    p = tmp_path / name
    p.write_text(f'<html><form id="NoonReportForm">{body}</form></html>', encoding="utf-8")
    return str(p)


def test_header_only_form_is_refused(tmp_path):
    with pytest.raises(ValueError, match="no report fields"):
        load_formspec(_form(tmp_path, HEADER, "shell.html"), "NoonReportForm")


def test_form_with_report_fields_loads(tmp_path):
    spec = load_formspec(_form(tmp_path, HEADER + FIELD, "full.html"), "NoonReportForm")
    assert "averagespeed" in spec.fields

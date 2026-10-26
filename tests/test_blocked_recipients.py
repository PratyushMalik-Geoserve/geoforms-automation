"""BLOCKED_RECIPIENTS (graph_mailer.check_not_blocked): the hard stop that keeps
UAT test sends away from the Prod form mailboxes."""
import pytest

from geoforms.graph_mailer import GraphConfig, GraphMailer, check_not_blocked

PROD = "forms@geoserves.com,forms.abb.prod@geoserves.com"


def test_blocked_address_is_refused_case_insensitively(monkeypatch):
    monkeypatch.setenv("BLOCKED_RECIPIENTS", PROD)
    with pytest.raises(RuntimeError, match="BLOCKED_RECIPIENTS"):
        check_not_blocked("Forms@GeoServes.com")
    with pytest.raises(RuntimeError, match="forms.abb.prod"):
        check_not_blocked("me@geoserves.com", "x@geoserves.com; forms.abb.prod@geoserves.com")


def test_other_addresses_and_blank_list_pass(monkeypatch):
    monkeypatch.setenv("BLOCKED_RECIPIENTS", PROD)
    check_not_blocked("forms.gpuat@geoserves.com", "")
    monkeypatch.setenv("BLOCKED_RECIPIENTS", "")
    check_not_blocked("forms@geoserves.com")


def test_send_mail_stops_before_any_graph_call(monkeypatch):
    monkeypatch.setenv("BLOCKED_RECIPIENTS", PROD)
    mailer = GraphMailer.__new__(GraphMailer)          # no MSAL app: stays offline
    mailer.cfg = GraphConfig("t", "c", "sender@geoserves.com", client_secret="s")
    mailer._token = lambda: pytest.fail("token requested")
    with pytest.raises(RuntimeError, match="not sent"):
        mailer.send_mail(to="forms@geoserves.com", subject="s", body="b")

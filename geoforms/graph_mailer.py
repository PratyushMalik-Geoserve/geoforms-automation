"""Send the report e-mail via Microsoft Graph using app-only (client-credentials)
auth, so it runs unattended.

Requires an Azure AD app registration with the APPLICATION permission Mail.Send
(admin-consented). See credentials/README.md. Config comes from environment
variables (loaded from .env):

    AZURE_TENANT_ID, AZURE_CLIENT_ID,
    AZURE_CLIENT_SECRET  (or AZURE_CLIENT_CERT_PATH + AZURE_CLIENT_CERT_THUMBPRINT),
    GRAPH_SENDER         (the mailbox to send AS)
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

import msal
import requests

GRAPH = "https://graph.microsoft.com/v1.0"
SCOPE = ["https://graph.microsoft.com/.default"]

# Microsoft Graph throttles sendMail hard (~30 msg/min per mailbox, plus burst
# "service protection" that returns 429/503). A high-volume backfill trips it, so
# we (a) space sends out and (b) retry transient failures with backoff instead of
# treating them as hard failures (which previously aborted a whole vessel run and,
# because a 503 can still deliver the mail, caused duplicate re-sends next run).
_RETRY_STATUSES = {429, 500, 502, 503, 504}
_MAX_RETRIES = int(os.environ.get("GRAPH_SEND_RETRIES", "6"))
_MIN_SEND_INTERVAL_S = float(os.environ.get("GRAPH_SEND_MIN_INTERVAL_S", "2.0"))
_MAX_BACKOFF_S = float(os.environ.get("GRAPH_SEND_MAX_BACKOFF_S", "120"))


def _addresses(addrs: str) -> list[str]:
    return [a.strip() for a in (addrs or "").replace(";", ",").split(",") if a.strip()]


def check_not_blocked(*addr_lists: str) -> None:
    """Refuse to send to any address in BLOCKED_RECIPIENTS (.env, comma-separated).
    The hard stop for UAT testing with Prod forms: list the Prod form mailboxes
    there and nothing reaches them, whatever RECIPIENT_OVERRIDE / the form says.
    Every e-mail (form, source-data copy, stuck alert) passes through send_mail."""
    blocked = {a.lower() for a in _addresses(os.environ.get("BLOCKED_RECIPIENTS", ""))}
    hit = sorted({a for lst in addr_lists for a in _addresses(lst) if a.lower() in blocked})
    if hit:
        raise RuntimeError(f"recipient {', '.join(hit)} is in BLOCKED_RECIPIENTS - not sent")


@dataclass
class GraphConfig:
    tenant_id: str
    client_id: str
    sender: str
    client_secret: str | None = None
    cert_path: str | None = None
    cert_thumbprint: str | None = None

    @classmethod
    def from_env(cls) -> "GraphConfig":
        return cls(
            tenant_id=os.environ.get("AZURE_TENANT_ID", "").strip(),
            client_id=os.environ.get("AZURE_CLIENT_ID", "").strip(),
            sender=os.environ.get("GRAPH_SENDER", "").strip(),
            client_secret=(os.environ.get("AZURE_CLIENT_SECRET") or "").strip() or None,
            cert_path=(os.environ.get("AZURE_CLIENT_CERT_PATH") or "").strip() or None,
            cert_thumbprint=(os.environ.get("AZURE_CLIENT_CERT_THUMBPRINT") or "").strip() or None,
        )

    def validate(self) -> list[str]:
        missing = []
        if not self.tenant_id:
            missing.append("AZURE_TENANT_ID")
        if not self.client_id:
            missing.append("AZURE_CLIENT_ID")
        if not self.sender:
            missing.append("GRAPH_SENDER")
        if not self.client_secret and not self.cert_path:
            missing.append("AZURE_CLIENT_SECRET or AZURE_CLIENT_CERT_PATH")
        return missing


class GraphMailer:
    # Shared across per-report instances so the rate limit holds for the whole run.
    _last_send_monotonic: float = 0.0
    throttled: int = 0   # count of transient retries (surfaced in the run summary)

    def __init__(self, cfg: GraphConfig):
        self.cfg = cfg
        authority = f"https://login.microsoftonline.com/{cfg.tenant_id}"
        if cfg.cert_path:
            private_key = Path(cfg.cert_path).read_text(encoding="utf-8")
            cred = {"private_key": private_key, "thumbprint": cfg.cert_thumbprint}
        else:
            cred = cfg.client_secret
        self._app = msal.ConfidentialClientApplication(
            cfg.client_id, authority=authority, client_credential=cred
        )

    def _token(self) -> str:
        result = self._app.acquire_token_silent(SCOPE, account=None)
        if not result:
            result = self._app.acquire_token_for_client(scopes=SCOPE)
        if "access_token" not in result:
            raise RuntimeError(
                f"Graph token error: {result.get('error')}: {result.get('error_description')}"
            )
        return result["access_token"]

    def send_mail(
        self,
        to: str,
        subject: str,
        body: str,
        cc: str = "",
        body_type: str = "HTML",
        save_to_sent: bool = True,
        attachments: list[tuple[str, bytes, str]] | None = None,
    ) -> None:
        """attachments: list of (filename, content_bytes, mime_type)."""
        import base64

        check_not_blocked(to, cc)

        def recips(addrs: str):
            return [{"emailAddress": {"address": a}} for a in _addresses(addrs)]

        message = {
            "subject": subject,
            "body": {"contentType": body_type, "content": body},
            "toRecipients": recips(to),
        }
        if cc:
            message["ccRecipients"] = recips(cc)
        if attachments:
            message["attachments"] = [
                {
                    "@odata.type": "#microsoft.graph.fileAttachment",
                    "name": name,
                    "contentType": ctype,
                    "contentBytes": base64.b64encode(data).decode("ascii"),
                }
                for name, data, ctype in attachments
            ]

        url = f"{GRAPH}/users/{self.cfg.sender}/sendMail"
        headers = {"Authorization": f"Bearer {self._token()}",
                   "Content-Type": "application/json"}
        payload = {"message": message, "saveToSentItems": save_to_sent}

        last_err = ""
        for attempt in range(_MAX_RETRIES + 1):
            self._throttle()
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=90)
            except requests.RequestException as e:
                GraphMailer._last_send_monotonic = time.monotonic()
                last_err = f"network error: {e}"
                if attempt < _MAX_RETRIES:
                    self._sleep_backoff(None, attempt, last_err)
                    continue
                raise RuntimeError(f"Graph sendMail failed ({last_err})")
            GraphMailer._last_send_monotonic = time.monotonic()
            if resp.status_code in (200, 202):
                return
            last_err = f"[{resp.status_code}]: {resp.text[:200]}"
            if resp.status_code in _RETRY_STATUSES and attempt < _MAX_RETRIES:
                self._sleep_backoff(resp, attempt, last_err)
                continue
            raise RuntimeError(f"Graph sendMail failed {last_err}")
        raise RuntimeError(f"Graph sendMail failed after {_MAX_RETRIES} retries {last_err}")

    @staticmethod
    def _throttle() -> None:
        """Space consecutive sends by at least _MIN_SEND_INTERVAL_S (shared clock)."""
        if _MIN_SEND_INTERVAL_S <= 0:
            return
        wait = _MIN_SEND_INTERVAL_S - (time.monotonic() - GraphMailer._last_send_monotonic)
        if wait > 0:
            time.sleep(wait)

    @staticmethod
    def _sleep_backoff(resp, attempt: int, why: str) -> None:
        """Honour Retry-After if present, else exponential backoff (capped)."""
        wait = None
        if resp is not None:
            ra = resp.headers.get("Retry-After")
            if ra:
                try:
                    wait = float(ra)
                except ValueError:
                    wait = None
        if wait is None:
            wait = 2.0 ** attempt
        wait = min(wait, _MAX_BACKOFF_S)
        # Count throttles instead of printing a line per retry (which floods the
        # single-line progress output); the run summary reports the total.
        GraphMailer.throttled += 1
        time.sleep(wait)

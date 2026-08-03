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
from dataclasses import dataclass
from pathlib import Path

import msal
import requests

GRAPH = "https://graph.microsoft.com/v1.0"
SCOPE = ["https://graph.microsoft.com/.default"]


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

        def recips(addrs: str):
            return [
                {"emailAddress": {"address": a.strip()}}
                for a in addrs.replace(";", ",").split(",")
                if a.strip()
            ]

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
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {self._token()}",
                     "Content-Type": "application/json"},
            json={"message": message, "saveToSentItems": save_to_sent},
            timeout=60,
        )
        if resp.status_code not in (200, 202):
            raise RuntimeError(f"Graph sendMail failed [{resp.status_code}]: {resp.text}")

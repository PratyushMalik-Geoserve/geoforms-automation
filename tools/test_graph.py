#!/usr/bin/env python
"""Standalone Microsoft Graph auth check — diagnose token/secret problems WITHOUT
sending any mail. It shows which credentials are in effect and where each came
from (OS environment vs .env), the client secret's shape (never its value), then
attempts a live client-credentials token.

    python tools/test_graph.py

Common cause of "worked yesterday, fails today on another machine":
AZURE_CLIENT_SECRET is set in the OS/shell environment and SHADOWS the .env value
(load_dotenv uses setdefault, so an existing env var wins).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

KEYS = ["AZURE_TENANT_ID", "AZURE_CLIENT_ID", "AZURE_CLIENT_SECRET", "GRAPH_SENDER",
        "AZURE_CLIENT_CERT_PATH", "AZURE_CLIENT_CERT_THUMBPRINT"]
_GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                   r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _shape(secret: str | None) -> str:
    """Describe a secret without revealing it."""
    if not secret:
        return "EMPTY / unset"
    flags = []
    if secret != secret.strip():
        flags.append("HAS SURROUNDING WHITESPACE")
    if _GUID.match(secret):
        flags.append("LOOKS LIKE A GUID -> this is probably the secret ID, not the VALUE")
    if "your-client-secret" in secret.lower() or "xxxx" in secret.lower():
        flags.append("PLACEHOLDER value from .env.example")
    preview = f"{secret[:3]}...{secret[-2:]}" if len(secret) > 6 else "***"
    return f"len={len(secret)} preview={preview}" + (("  <-- " + "; ".join(flags)) if flags else "")


def main() -> int:
    # (1) capture what the OS/shell already has BEFORE .env is read — these shadow .env
    preset = {k: os.environ.get(k) for k in KEYS if os.environ.get(k) is not None}

    from geoforms.config import REPO_ROOT, load_dotenv
    env_file = REPO_ROOT / ".env"
    file_vals = load_dotenv()   # setdefault: will NOT override anything in `preset`

    print(f".env file: {env_file}  (exists={env_file.exists()})\n")
    print("Effective credentials (what the mailer will actually use):")
    for k in KEYS:
        v = os.environ.get(k)
        source = ("OS ENV (shadows .env!)" if k in preset
                  else ".env" if k in file_vals else "unset")
        shown = _shape(v) if k == "AZURE_CLIENT_SECRET" else repr(v)
        print(f"  {k:30} [{source:22}] {shown}")

    # (2) shadowing warning
    sec_os = preset.get("AZURE_CLIENT_SECRET")
    sec_file = file_vals.get("AZURE_CLIENT_SECRET")
    if sec_os is not None and sec_file and sec_os != sec_file:
        print("\n!! AZURE_CLIENT_SECRET is set in the OS environment AND differs from .env.")
        print("   The OS value WINS (load_dotenv uses setdefault) — almost certainly your bug.")
        print("   Clear it for this shell, then retry:")
        print("     PowerShell:  Remove-Item Env:AZURE_CLIENT_SECRET")
        print("     (also check System Properties > Environment Variables for a stale one)")

    # (3) live token attempt
    print("\nLive client-credentials token attempt:")
    from geoforms.graph_mailer import GraphConfig
    import msal
    cfg = GraphConfig.from_env()
    missing = cfg.validate()
    if missing:
        print("  cannot try — missing:", ", ".join(missing))
        return 1
    print(f"  tenant={cfg.tenant_id}  client_id={cfg.client_id}  sender={cfg.sender}")
    cred = (cfg.client_secret if not cfg.cert_path
            else {"private_key": Path(cfg.cert_path).read_text(encoding="utf-8"),
                  "thumbprint": cfg.cert_thumbprint})
    try:
        # NB: MSAL does tenant discovery in the constructor, so a bad tenant or a
        # proxy/TLS problem surfaces here rather than at acquire_token.
        app = msal.ConfidentialClientApplication(
            cfg.client_id, authority=f"https://login.microsoftonline.com/{cfg.tenant_id}",
            client_credential=cred)
        res = app.acquire_token_for_client(scopes=["https://graph.microsoft.com/.default"])
    except Exception as e:
        msg = str(e)
        if "AADSTS" in msg:
            print(f"  FAIL — {msg[:400]}")
            return 3
        print(f"  NETWORK/TLS/authority error (not the client secret): {msg[:300]}")
        print("  -> likely a bad tenant id or a proxy/certificate issue; the secret diagnosis above still holds.")
        return 2
    if "access_token" in res:
        print(f"  OK — token acquired ({len(res['access_token'])} chars). Graph auth works.")
        print("  (Mail.Send permission + admin consent are still needed to actually send.)")
        return 0
    print(f"  FAIL — {res.get('error')}: {str(res.get('error_description',''))[:400]}")
    return 3


if __name__ == "__main__":
    sys.exit(main())

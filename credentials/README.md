# Credentials

**Nothing in this folder is committed** (see `.gitignore`) except the `*.example.*`
templates. Put the real secret files here.

## 1. Databricks Delta Sharing profile

The data fetch uses a Delta Sharing profile file (the same format as the original
`cred_misc.json`).

1. Copy the template:
   ```powershell
   Copy-Item delta_sharing_profile.example.json delta_sharing_profile.json
   ```
2. Paste your real `bearerToken` and `endpoint`.
3. Point `DELTA_SHARING_PROFILE` in `.env` at this file (default already does).

## 2. Microsoft Graph (app-only / client credentials)

Used to email the generated code. This is **application** auth — no user is
signed in — so it can run unattended.

### One-time Azure AD (Entra) setup (needs a tenant admin)

1. **Azure Portal → Entra ID → App registrations → New registration.**
   - Name: e.g. `GeoForms Noon Automation`.
   - Supported account types: *Single tenant*.
2. Copy the **Application (client) ID** and **Directory (tenant) ID** into `.env`
   (`AZURE_CLIENT_ID`, `AZURE_TENANT_ID`).
3. **Certificates & secrets → New client secret.** Copy the *Value* immediately
   into `.env` (`AZURE_CLIENT_SECRET`). *(Or use a certificate — see below.)*
4. **API permissions → Add a permission → Microsoft Graph → Application
   permissions → `Mail.Send` → Add.** Then **Grant admin consent**.
5. `Mail.Send` (application) can, by default, send as *any* mailbox in the
   tenant. Best practice is to scope it to just the sender mailbox with an
   **Application Access Policy** (PowerShell, run by an Exchange admin):
   ```powershell
   New-ApplicationAccessPolicy -AppId <AZURE_CLIENT_ID> `
     -PolicyScopeGroupId noonreports@geoserves.com `
     -AccessRight RestrictAccess `
     -Description "GeoForms automation may send only as noonreports"
   ```
6. Set `GRAPH_SENDER` in `.env` to the mailbox chosen above.

### Certificate instead of a secret (optional, more secure)

- Generate a cert, upload the public key under **Certificates & secrets**.
- Put the private key PEM here (e.g. `graph_cert.pem`) and set
  `AZURE_CLIENT_CERT_PATH` / `AZURE_CLIENT_CERT_THUMBPRINT` in `.env`.

## Security notes

- Never commit `.env`, `*.json` tokens, or `*.pem`/`*.pfx` keys.
- Rotate the Databricks token and client secret per your org policy.
- Prefer a **certificate** over a client secret for production.

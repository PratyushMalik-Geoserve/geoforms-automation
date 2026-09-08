"""Standalone Excel-file ingestion path.

Fills and sends GeoServe vessel forms from a filled-in Excel template instead of
from the Databricks API. It reuses the low-level building blocks (`formspec`,
`codegen`, `emailbody`, `graph_mailer`, `state`) so the emitted "code" is
byte-for-byte identical to what the browser form produces. The API path
(`geoforms poll`) is not touched.

See EXCEL_INGESTION_README.md / EXCEL_INGESTION_RUNBOOK.md.
"""

"""GeoForms noon-report automation.

Fetch daily vessel data (Databricks Delta Sharing) -> map CSV columns onto the
GeoServe offline form fields -> build the encrypted submission "code" exactly as
the form's own JavaScript would -> email it via Microsoft Graph.

See README.md for the pipeline overview and mappings/README.md for how to
customise the field mapping.
"""

__version__ = "0.1.0"

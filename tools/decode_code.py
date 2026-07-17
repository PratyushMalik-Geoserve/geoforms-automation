#!/usr/bin/env python
"""Decrypt a GeoForms code back into the form-object JSON.

Use it to VERIFY that the pipeline's output matches a real manual submission:

    # 1. submit the form by hand in a browser, copy the code from the dialog
    python tools/decode_code.py "U2FsdGVk...=="

    # 2. or point it at a file (the pipeline writes output/<v>/<r>_<date>.code.txt,
    #    or an exported .eml)
    python tools/decode_code.py output/eagle_passos/noon_2026-07-13.code.txt

Then diff against output/<vessel>/<report>_<date>.json and adjust the mapping.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from geoforms import codegen  # noqa: E402


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    arg = argv[0]
    p = Path(arg)
    text = p.read_text(encoding="utf-8") if p.exists() else arg
    code = codegen.extract_code_from_text(text)
    if not code:
        print("No code found in input.")
        return 1
    try:
        obj = codegen.decrypt_form_object(code)
    except Exception as e:
        print(f"Decrypt failed: {e}")
        return 1
    print(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""The critical test: the Python code generator must match the form's CryptoJS
byte-for-byte. The expected ciphertext below was produced by running the form's
own bundled CryptoJS (getEncryptedFormData) on the same object.
"""
from geoforms import codegen

# Reference object + its CryptoJS output (captured from the form's own JS).
REF_OBJECT = {
    "imo": "9858589",
    "vesselName": "EAGLE PASSOS",
    "voyagenumber": "2762",
    "latitude": "00 24' 33\" S",
    "reporttime": "2026-07-13T120000+00:00",
    "cpspeed": "12.5",
    "nested": [{"fuelType": "RMG380", "robend": "1721.2"}],
}
REF_CODE = (
    "dtERjyTlgKIEgcpOu2gIKzfQ2EHWjS1c1ZlX2pOP9MkenvMdU7vPZO8yvx2Kdnu1Wn4HwVXGue4"
    "7v5JBdWX0UPpO0Lp3h2l8ejjE7ursnbDHLreyrMJ8Gni2zntKOj5oXjRnGrITjB7m2SqNoyJla"
    "tQd07b2vaxPSI2QbR0cg6P5W4UthSROcDWfSMDVkX8LI8o5Ge8Vjx6DK8Y3cSqGO/BeUjpP4R+B"
    "EmjFHInzhezVzG+jQH7lycv2MjOFfdxxk4FXXauRyaq+Ts2tt1l86g=="
)


def test_matches_cryptojs_byte_for_byte():
    assert codegen.encrypt_form_object(REF_OBJECT) == REF_CODE


def test_js_json_no_spaces_keeps_unicode():
    assert codegen.js_json({"a": 1, "b": "x"}) == '{"a":1,"b":"x"}'
    assert codegen.js_json({"n": "Ångström"}) == '{"n":"Ångström"}'


def test_roundtrip():
    obj = {"x": "1", "list": [{"k": "v"}], "u": "café"}
    assert codegen.decrypt_form_object(codegen.encrypt_form_object(obj)) == obj


def test_extract_code_from_markers():
    blob = f"junk\n{codegen.BEGIN_MARKER}\n{REF_CODE}\n{codegen.END_MARKER}\nmore"
    assert codegen.extract_code_from_text(blob) == REF_CODE
    assert codegen.decrypt_form_object(codegen.extract_code_from_text(blob)) == REF_OBJECT

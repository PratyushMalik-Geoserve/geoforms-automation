"""Generate the encrypted submission "code" — byte-for-byte identical to the
form's own JavaScript.

The GeoServe form builds the code as (see PreviewControl.getEncryptedFormData):

    CryptoJS.AES.encrypt(
        Utf8.parse(JSON.stringify(formObject)),
        Utf8.parse("secret9320052021"),                 // key (16 bytes -> AES-128)
        {iv: Utf8.parse("secret9320052021"),            // iv == key
         mode: CBC, padding: Pkcs7}
    ).toString()                                         // base64 of raw ciphertext

Because the key is passed as a WordArray (not a passphrase string), CryptoJS
emits the *raw* ciphertext base64 — no OpenSSL "Salted__" header. That is a
plain AES-128-CBC/PKCS7, which we reproduce exactly with `cryptography`.

Verified equal to the form's CryptoJS output (same plaintext + same base64).
The key lives in the client-side HTML; it is an obfuscation shared secret, not a
protection of confidential data.
"""
from __future__ import annotations

import base64
import json
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

# From PreviewControl.getEncryptedFormData / getEncryptedEmailMessage in the form.
SECRET = "secret9320052021"

BEGIN_MARKER = "------------- BEGIN GEOFORM FORM DATA ---------------"
END_MARKER = "-------------- END GEOFORM FORM DATA ----------------"


def js_json(obj: Any) -> str:
    """Match JavaScript JSON.stringify: no spaces, keep non-ASCII (JS escapes
    only " and \\, not accented chars)."""
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def _cipher(secret: str = SECRET) -> tuple[bytes, bytes]:
    key = secret.encode("utf-8")
    return key, key  # iv == key in this form


def encrypt_text(plaintext: str, secret: str = SECRET) -> str:
    key, iv = _cipher(secret)
    padder = PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(plaintext.encode("utf-8")) + padder.finalize()
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ct = enc.update(padded) + enc.finalize()
    return base64.b64encode(ct).decode("ascii")


def encrypt_form_object(form_object: dict, secret: str = SECRET) -> str:
    """The "code": AES(JSON.stringify(formObject)) -> base64."""
    return encrypt_text(js_json(form_object), secret)


def decrypt_text(code: str, secret: str = SECRET) -> str:
    key, iv = _cipher(secret)
    ct = base64.b64decode(code)
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    padded = dec.update(ct) + dec.finalize()
    unpadder = PKCS7(algorithms.AES.block_size).unpadder()
    return (unpadder.update(padded) + unpadder.finalize()).decode("utf-8")


def decrypt_form_object(code: str, secret: str = SECRET) -> Any:
    """Reverse of encrypt_form_object -> the form object (dict)."""
    return json.loads(decrypt_text(code, secret))


def extract_code_from_text(blob: str) -> str | None:
    """Pull the base64 code out of an email body / preview that contains the
    BEGIN/END GEOFORM FORM DATA markers."""
    if BEGIN_MARKER in blob and END_MARKER in blob:
        inner = blob.split(BEGIN_MARKER, 1)[1].split(END_MARKER, 1)[0]
        return inner.strip()
    return blob.strip() or None

#!/usr/bin/env python3
"""Check that a Veritas verification report is authentic and unmodified.

    python scripts/verify-report.py report.pdf --key <base64 public key>
    python scripts/verify-report.py report.pdf --api https://api.veritas.example

The signature is the last line of the PDF: `%%VERITAS-SIG-V1 <base64>`, an
Ed25519 signature over every byte before it. Nothing here is Veritas-specific
beyond that one line — reimplement it in any language if you would rather not
run our script.

Exit code 0 = OK, 1 = FAIL. Needs `cryptography` (pip install cryptography).
"""

import argparse
import base64
import hashlib
import json
import sys
import urllib.request

MARKER = b"%%VERITAS-SIG-V1 "


def unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def fetch_key(api: str) -> str:
    with urllib.request.urlopen(api.rstrip("/") + "/v1/report-key", timeout=15) as r:
        return json.load(r)["public_key"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--key", help="base64url public key (printed on the report's last page)")
    ap.add_argument("--api", help="fetch the published key from this API base URL instead")
    args = ap.parse_args()

    blob = open(args.report, "rb").read()
    at = blob.rfind(MARKER)
    if at < 0:
        print("FAIL: no Veritas signature in this file")
        return 1
    body = blob[: at - 1] if blob[at - 1 : at] == b"\n" else blob[:at]
    signature = unb64(blob[at + len(MARKER) :].strip().decode())

    key_b64 = args.key or (fetch_key(args.api) if args.api else None)
    if not key_b64:
        print("FAIL: pass --key or --api so there is something to check against")
        return 1

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    key_id = "vk1_" + hashlib.sha256(unb64(key_b64)).hexdigest()[:16]
    try:
        Ed25519PublicKey.from_public_bytes(unb64(key_b64)).verify(signature, body)
    except InvalidSignature:
        print(f"FAIL: signature does not match this file (key {key_id})")
        print("      the report was modified after signing, or signed by another key")
        return 1
    print(f"OK: {args.report} is authentic and unmodified ({len(body)} bytes signed, key {key_id})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

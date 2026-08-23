"""Revocation, published (G6.4).

A verifier who has never spoken to us has to be able to ask whether a
credential still stands, without telling us which credential they are asking
about. That rules out an endpoint per credential: the question itself would
leak who is being checked, and by whom, on every login.

The W3C Bitstring Status List answers it the other way round. One bit per
credential in a single list, the whole list published as a signed credential,
and the verifier reads the bit they care about out of a document that also
carries a hundred thousand bits they do not. We learn that somebody fetched
the list. We learn nothing about which credential they hold.

The list is 131072 bits — the spec's floor, and the floor exists for exactly
that herd-privacy reason, not because 16 KB was convenient. It gzips to a few
dozen bytes while it is mostly zeroes, so the size costs nothing until it is
carrying real revocations.

The bits are ordered most-significant-first within each byte, which is what
the spec means by "index into the bitstring" and is the one detail an
independent implementation gets wrong.
"""

import base64
import gzip
from datetime import datetime, timezone

from app.config import settings
from app.db import store
from app.vc.keys import issuer_did, sign

CAPACITY = 131072
_BYTES = CAPACITY // 8

TYP = "statuslist+jwt"
PURPOSE = "revocation"
# A verifier that re-fetched the list per verification would turn every check
# into a round trip to us. Five minutes is the cost: a revocation is visible to
# a verifier holding a cached copy within that window, not instantly.
CACHE_S = 300


def list_id_for(index: int) -> int:
    """Which published list carries this credential's bit. One list holds
    CAPACITY of them; the id is the shard number, so the scheme keeps working
    past the first 131072 credentials without a schema change."""
    return index // CAPACITY


def status_list_url(list_id: int) -> str:
    return f"{settings().verify_base_url}/api/v1/credentials/status/{list_id}"


def entry_for(index: int) -> dict:
    """The `credentialStatus` an issued credential carries: where to look and
    which bit to read. Embedded at issuance because a verifier who has only the
    token has no other way to find either."""
    list_id = list_id_for(index)
    url = status_list_url(list_id)
    return {
        "id": f"{url}#{index}",
        "type": "BitstringStatusListEntry",
        "statusPurpose": PURPOSE,
        "statusListIndex": str(index),
        "statusListCredential": url,
    }


def encode(revoked: list[int], list_id: int) -> str:
    """-> multibase base64url of the gzipped bitstring for one list."""
    bits = bytearray(_BYTES)
    base = list_id * CAPACITY
    for index in revoked:
        offset = index - base
        if 0 <= offset < CAPACITY:
            # Most significant bit first within the byte (spec §Bitstring
            # Encoding). Getting this backwards silently reports the wrong
            # credential revoked.
            bits[offset // 8] |= 0x80 >> (offset % 8)
    # mtime=0: the same revocation set has to encode to the same bytes, or the
    # published list changes on every fetch and nothing downstream can cache.
    packed = gzip.compress(bytes(bits), mtime=0)
    return "u" + base64.urlsafe_b64encode(packed).decode().rstrip("=")


def decode(encoded: str) -> bytes:
    return gzip.decompress(base64.urlsafe_b64decode(
        encoded.removeprefix("u") + "=" * (-len(encoded.removeprefix("u")) % 4)
    ))


def is_set(bitstring: bytes, index: int, list_id: int = 0) -> bool:
    offset = index - list_id * CAPACITY
    if not 0 <= offset < CAPACITY or offset // 8 >= len(bitstring):
        return False
    return bool(bitstring[offset // 8] & (0x80 >> (offset % 8)))


def status_credential(list_id: int) -> str:
    """The published list, itself a signed credential — so a verifier can tell
    our list from an attacker's, which is the whole point of publishing it as a
    credential rather than as a file."""
    url = status_list_url(list_id)
    base = list_id * CAPACITY
    revoked = store().revoked_status_indexes(base, CAPACITY)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return sign({
        "@context": ["https://www.w3.org/ns/credentials/v2"],
        "id": url,
        "type": ["VerifiableCredential", "BitstringStatusListCredential"],
        "issuer": issuer_did(),
        "validFrom": now,
        "credentialSubject": {
            "id": f"{url}#list",
            "type": "BitstringStatusList",
            "statusPurpose": PURPOSE,
            "encodedList": encode(revoked, list_id),
        },
        "iss": issuer_did(),
        "sub": url,
    }, typ=TYP)


def revoked_bits(list_id: int) -> bytes:
    """The bitstring as a verifier would read it: built the same way, encoded
    the same way, decoded back. Our own verify endpoint goes through here
    rather than reading the `revoked` column, so it answers the question an
    outside verifier actually asks and a bug in the encoding cannot hide behind
    a local shortcut."""
    return decode(encode(store().revoked_status_indexes(list_id * CAPACITY, CAPACITY), list_id))

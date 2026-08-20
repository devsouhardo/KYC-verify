"""Velocity and reuse features (G3.3): how often this customer has seen this
device, this address, and this ID number lately, plus what the face step already
learned about reuse.

Computed once at decision time and frozen onto the session, because these are
the numbers the decision was actually made on — recomputing them next week gives
a different answer and would make the audit trail a lie. That snapshot is also
what G3.6's reviewer labels train on.

Nothing here decides anything; it counts. The weighing is G3.4's job.
"""

from app.db import store
from app.risk.network import pseudonym

# What goes into the device bucket: properties of the hardware, not of the
# person or the moment. Language and network are deliberately out — the same
# phone on wifi and on mobile data must land in the same bucket.
_DEVICE_FIELDS = ("user_agent", "platform", "screen_w", "screen_h", "pixel_ratio", "cores", "touch_points", "timezone")

WINDOW_H = 24  # ponytail: one window for both rate features; split it if the two ever want different spans


def device_hash(signals: dict) -> str:
    """A coarse device *bucket*, not an identifier — every same-model phone in
    the same timezone hashes alike, and that is the point. G3.1 promised no
    fingerprinting and this keeps that promise: it can say "twelve sessions from
    this kind of device in an hour", never "this is the same person".

    Empty when the browser sent no hints, so a missing collector counts as
    unknown rather than as a hash every silent client would share.
    """
    parts = [str(signals.get(f, "")) for f in _DEVICE_FIELDS if signals.get(f) not in (None, "", 0)]
    return pseudonym("device", "|".join(parts)) if parts else ""


def features(doc: dict, *, face_reuse: bool = False, returning: bool = False) -> dict:
    """Velocity + reuse snapshot for one session. Never raises — a count the
    store can't answer comes back absent and the aggregator weighs what it has,
    which is the same fail-open stance the rest of the risk inputs take."""
    signals = doc.get("signals") or {}
    out: dict = {
        # attempts is already tracked per stage; the total is the "kept trying"
        # signal, and a genuine applicant rarely passes two or three.
        "attempts_total": sum((doc.get("attempts") or {}).values()),
        "face_reuse": face_reuse,
        "returning": returning,
    }
    if not doc.get("live", True):
        # Sandbox traffic is synthetic and repetitive by construction: every
        # fixture extracts the same stub id_number, and integration tests run
        # from one address on every deploy. Counting that as velocity measures
        # our own test loop, not fraud — and since the ID-number repeat is
        # unwindowed, it eventually flags *every* sandbox session and takes the
        # e2e gate's approve journey down with it. The counts are simply not
        # collected here; aggregate.EMPTY supplies the innocent zeros, and
        # per-session signals (attempts, tamper, face, network) still score, so
        # a customer can still exercise risk in the sandbox.
        return out
    try:
        counts = store().velocity_counts(
            doc["customer_id"],
            live=doc.get("live", True),
            exclude_session=doc["id"],
            since_h=WINDOW_H,
            # Read the hashes written at consent rather than recomputing: these
            # are exactly the values the query matches against on other rows.
            device_hash=signals.get("device_hash", ""),
            ip_hash=(signals.get("network") or {}).get("ip_hash", ""),
            id_number_key=doc.get("id_number_key", ""),
        )
    except Exception:
        return out
    return {
        **out,
        "sessions_same_device_24h": counts["device"],
        "sessions_same_ip_24h": counts["ip"],
        # Not windowed: an ID number seen months ago is the interesting repeat,
        # and the partial index on (customer_id, id_number_key) makes it cheap.
        "id_number_repeat": counts["id_number"],
    }

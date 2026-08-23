"""IP intelligence (G3.2): country, ASN, and whether the address belongs to a
hosting provider or a VPN operator.

No paid vendor. The data is the free, keyless ip2asn table (iptoasn.com, public
domain) plus a hosting/VPN ASN list, both refreshed by
`/internal/cron/geoip-refresh` into the assets bucket. `network_facts()` is the
whole interface a caller sees, so swapping in MaxMind or a commercial feed later
is one function body, not a call-site migration — the same "free data now,
vendor drop-in behind the interface later" stance DEVIATIONS.md takes for
sanctions screening.

Disabled — a clean no-op returning None — until the cron has written a table,
so this ships before the Scheduler job has ever run and enabling it is pure
config. It is a risk *signal*: it can only ever add a flag for the aggregator to
weigh, never authorize anything, which is also why a spoofable X-Forwarded-For
is an acceptable source for the address.
"""

import gzip
import ipaddress
import logging
import time

from app.config import settings

log = logging.getLogger("veritas.risk.network")

# Packed table layout, written by the cron and mmap-cheap to load: a header,
# then four parallel columns. Flat bytes rather than a list of tuples — half a
# million rows as Python objects is ~150 MB, as columns it is ~20 MB, and the
# API runs in 512 Mi.
MAGIC = b"VNET1"
_KEY = 16  # every address is stored as a 16-byte v6 key (v4 mapped into ::ffff:0:0/96)
TABLE_PATH = "geoip/ip2asn.bin"
ASN_SETS_PATH = "geoip/asn-sets.json"

# Sources. Both are free and need no account — the reason this does not use
# MaxMind GeoLite2, which requires a licensed account key for every download.
IP2ASN_URL = "https://iptoasn.com/data/ip2asn-combined.tsv.gz"
BAD_ASN_URL = "https://raw.githubusercontent.com/brianhama/bad-asn-list/master/bad-asn-list.csv"

# Fallback so a session verified before the first cron run still gets the
# obvious calls right. The refreshed list replaces these wholesale.
DEFAULT_DATACENTER_ASNS = frozenset({
    16509, 14618,          # Amazon
    15169, 396982,         # Google / Google Cloud
    8075,                  # Microsoft Azure
    14061,                 # DigitalOcean
    24940,                 # Hetzner
    16276,                 # OVH
    63949,                 # Linode / Akamai
    20473,                 # Vultr / Choopa
    13335,                 # Cloudflare (WARP exits here)
    9009,                  # M247
    51167,                 # Contabo
    45102,                 # Alibaba
    30633, 60781,          # Leaseweb
    62240,                 # Clouvider
    212238,                # Datacamp
})
# ponytail: only VPN operators that run their own AS are knowable from free
# data — everything else rents from the hosting ASNs above and surfaces as
# is_datacenter instead. A paid feed behind network_facts() is the upgrade.
DEFAULT_VPN_ASNS = frozenset({
    136787,                # TEFINCOM (NordVPN)
    39351,                 # 31173 Services (Mullvad)
})

_CACHE_TTL_S = 21600  # 6 h: a table refreshed weekly, an instance that rarely lives that long


def client_ip(request) -> str:
    """The applicant's address, first X-Forwarded-For hop when the request came
    through Firebase Hosting, else the socket peer.

    ponytail: the first hop is client-spoofable — a caller can prepend anything
    and the proxy appends behind it. That ceiling is fine here because this
    address is only ever a risk signal and an audit note; never route an
    authorization or a rate-limit *exemption* off it.
    """
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else ""


def pseudonym(namespace: str, value: str) -> str:
    """A stable, non-reversible key for counting repeats of `value` without
    keeping it. Peppered so the digest is useless outside this deployment, and
    namespaced so the same input in two features never produces the same key.

    Derives its own sub-key from the API-key pepper rather than adding a second
    Secret Manager entry — the pepper is already the deployment's one shared
    salt, and domain separation keeps the two uses independent.
    """
    import hashlib
    import hmac

    key = hashlib.sha256(b"veritas.pseudonym|" + settings().api_key_pepper.encode()).digest()
    return hmac.new(key, f"{namespace}|{value}".encode(), hashlib.sha256).hexdigest()[:16]


def _key(ip: str) -> bytes | None:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    return b"\x00" * 10 + b"\xff\xff" + addr.packed if addr.version == 4 else addr.packed


class AsnTable:
    """Sorted, non-overlapping address ranges -> (asn, country). Lookup is a
    binary search over the packed `starts` column, then one containment check
    against the matching `end` — ranges the source leaves unrouted are simply
    absent, so a gap falls out as a miss."""

    __slots__ = ("_starts", "_ends", "_asns", "_ccs", "count")

    def __init__(self, starts: bytes, ends: bytes, asns: bytes, ccs: bytes, count: int) -> None:
        self._starts, self._ends, self._asns, self._ccs, self.count = starts, ends, asns, ccs, count

    @classmethod
    def unpack(cls, blob: bytes) -> "AsnTable":
        if not blob.startswith(MAGIC):
            raise ValueError("not an ip2asn table")
        count = int.from_bytes(blob[len(MAGIC):len(MAGIC) + 4], "little")
        o = len(MAGIC) + 4
        starts, o = blob[o:o + count * _KEY], o + count * _KEY
        ends, o = blob[o:o + count * _KEY], o + count * _KEY
        asns, o = blob[o:o + count * 4], o + count * 4
        return cls(starts, ends, asns, blob[o:o + count * 2], count)

    def lookup(self, ip: str) -> tuple[int, str] | None:
        key = _key(ip)
        if key is None or not self.count:
            return None
        lo, hi = 0, self.count
        while lo < hi:  # -> first index whose start is > key
            mid = (lo + hi) // 2
            if self._starts[mid * _KEY:(mid + 1) * _KEY] <= key:
                lo = mid + 1
            else:
                hi = mid
        i = lo - 1
        if i < 0 or key > self._ends[i * _KEY:(i + 1) * _KEY]:
            return None
        asn = int.from_bytes(self._asns[i * 4:(i + 1) * 4], "little")
        return asn, self._ccs[i * 2:(i + 1) * 2].decode().strip("\x00")


def pack_table(rows: list[tuple[str, str, int, str]]) -> bytes:
    """(start_ip, end_ip, asn, country) rows -> the packed blob the API reads.
    Rows with no AS (the source's unrouted filler) are dropped rather than
    stored as asn 0, so a lookup inside one is an honest miss."""
    keyed = []
    for start, end, asn, cc in rows:
        a, b = _key(start), _key(end)
        if a is None or b is None or not asn:
            continue
        keyed.append((a, b, asn, (cc if len(cc) == 2 else "")))
    keyed.sort()
    return b"".join([
        MAGIC,
        len(keyed).to_bytes(4, "little"),
        b"".join(r[0] for r in keyed),
        b"".join(r[1] for r in keyed),
        b"".join(r[2].to_bytes(4, "little") for r in keyed),
        b"".join(r[3].ljust(2, "\x00").encode("ascii", "replace") for r in keyed),
    ])


def parse_ip2asn(raw: bytes) -> list[tuple[str, str, int, str]]:
    """ip2asn-combined.tsv(.gz): start<TAB>end<TAB>asn<TAB>country<TAB>name."""
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    rows = []
    for line in raw.decode("utf-8", "replace").splitlines():
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        try:
            asn = int(parts[2])
        except ValueError:
            continue
        cc = parts[3] if parts[3] != "None" else ""
        rows.append((parts[0], parts[1], asn, cc))
    return rows


def parse_bad_asns(raw: bytes) -> list[int]:
    """bad-asn-list.csv: `ASN,Entity` with a header row. The list does not
    separate VPN operators from plain hosting, so everything in it lands in the
    datacenter set and the VPN set stays the built-in one."""
    out = []
    for line in raw.decode("utf-8", "replace").splitlines()[1:]:
        try:
            out.append(int(line.split(",")[0].strip().strip('"')))
        except (ValueError, IndexError):
            continue
    return out


_cache: tuple[float, AsnTable | None, frozenset[int], frozenset[int]] | None = None


def _loaded() -> tuple[AsnTable | None, frozenset[int], frozenset[int]]:
    """Table + ASN sets for this instance, re-read periodically so a refreshed
    table reaches long-lived instances. A missing table is the disabled state,
    not an error."""
    global _cache
    if _cache is not None and time.time() - _cache[0] < _CACHE_TTL_S:
        return _cache[1], _cache[2], _cache[3]

    import json

    from app.storage import objects

    bucket = settings().assets_bucket
    table: AsnTable | None = None
    dc, vpn = DEFAULT_DATACENTER_ASNS, DEFAULT_VPN_ASNS
    try:
        store = objects()
        if store.exists(bucket, TABLE_PATH):
            table = AsnTable.unpack(store.read(bucket, TABLE_PATH))
        if store.exists(bucket, ASN_SETS_PATH):
            sets = json.loads(store.read(bucket, ASN_SETS_PATH))
            dc = frozenset(sets.get("datacenter") or dc)
            vpn = frozenset(sets.get("vpn") or vpn)
    except Exception as exc:  # a bad blob must not take the journey down
        log.warning("geoip table unavailable: %s", exc)
    _cache = (time.time(), table, dc, vpn)
    return table, dc, vpn


def reset_cache() -> None:
    """Drop the per-instance cache — the cron calls this after a refresh so the
    writing instance doesn't serve the old table for another six hours."""
    global _cache
    _cache = None


def network_facts(ip: str) -> dict | None:
    """-> {ip_hash, country, asn, is_datacenter, is_vpn}, or None when there is
    nothing useful to say. Never raises: an outage here costs the aggregator one
    input, it does not strand an applicant.

    ip_hash is what makes "how many sessions from this address today" answerable
    (G3.3) without keeping the address a second time — see pseudonym(). It is
    present even when the table can't resolve the address, because a repeat is
    worth counting whether or not we know whose network it is, and because the
    velocity feature must work on day one, before the refresh cron has ever run.
    Anything that isn't a parseable address gets nothing at all."""
    if not ip or _key(ip) is None:
        return None
    facts = {"ip_hash": pseudonym("ip", ip)}
    try:
        table, datacenter, vpn = _loaded()
        hit = table.lookup(ip) if table else None
    except Exception as exc:
        log.warning("network lookup skipped: %s", exc)
        return facts
    if hit is None:
        return facts
    asn, country = hit
    return {
        **facts,
        "country": country,
        "asn": asn,
        "is_datacenter": asn in datacenter or asn in vpn,
        "is_vpn": asn in vpn,
    }

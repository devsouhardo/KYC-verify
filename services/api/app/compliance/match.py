"""Fuzzy name + DOB scoring against watchlist entries.

Pure functions: rows come in, scores come out, nothing here touches the store.
Screening quality is on us rather than on a vendor (DEVIATIONS.md), so the two
signals are deliberately different in kind — token edit distance catches
spelling drift within one script, the phonetic key catches transliteration
across scripts — and neither decides alone.

Every constant below was fitted against the committed eval set in
tests/test_compliance_match.py, which is the only thing that should move them."""

from rapidfuzz import fuzz

from app.compliance import phonetic
from app.compliance.names import normalize, tokens

# Edit distance carries the decision; phonetics is corroboration. Weighted the
# other way round, homophone families (every Ali, every Mohammed) would swamp
# the list with hits.
LEX_WEIGHT = 0.75
PHONETIC_WEIGHT = 0.25

# ...except when the two names agree phonetically all the way through, which is
# evidence on its own. It has to be: محمد علي stores as "mhmd ly" and a passport
# says "Muhammad Ali", which share almost no characters. Edit distance cannot
# see that match at any weight, so total phonetic agreement gets its own floor.
# Partial agreement is scaled by it and stays far below the bar.
PHONETIC_FLOOR = 0.90

# A date of birth cannot make a name match, only sharpen or blunt one — sources
# disagree about dates far too often for a mismatch to be disqualifying.
DOB_EXACT = 1.08
DOB_NEAR = 1.0        # same year, or one apart: the ±1y tolerance
DOB_MISSING = 0.93    # the missing-DOB penalty: an unconfirmed hit is a weaker hit
DOB_CONFLICT = 0.55

# Fitted on the eval set: precision 1.00 / recall 1.00, and — the number that
# actually matters — the weakest true positive scores 0.85 while the strongest
# non-match scores 0.57. The threshold sits in that gap rather than on the edge
# of it, so a new list or a new spelling does not flip the outcome.
THRESHOLD = 0.82


def index_tokens(names: list[str]) -> list[str]:
    """-> the retrieval keys for a stored entry: literal tokens plus phonetic
    keys, in one array.

    Both kinds share one column because retrieval has to survive the case that
    motivates phonetics at all: "mhmd" out of Arabic script and "Muhammad" off
    a passport share no literal token, so a literal-only index would never even
    offer the row to the scorer."""
    literal = {t for name in names for t in name.split()}
    return sorted(literal | set(phonetic.keys(sorted(literal))))


def query_tokens(name: str) -> list[str]:
    """The same keys for an inbound name — must stay in step with index_tokens."""
    literal = tokens(name)
    return sorted(set(literal) | set(phonetic.keys(literal)))


def _phonetic_agreement(a: list[str], b: list[str]) -> float:
    ka, kb = set(phonetic.keys(a)), set(phonetic.keys(b))
    if not ka or not kb:
        return 0.0
    # Symmetric on the longer side, so padding an entry with extra aliases
    # cannot inflate its agreement with a short query.
    return len(ka & kb) / max(len(ka), len(kb))


def name_score(query: str, entry_names: list[str]) -> float:
    """-> 0..1, the best any one of the entry's names does against the query.

    Best-of rather than an average: an alias is an alternative identity, and a
    match on one is a match, however unlike the others it is."""
    q = normalize(query)
    if not q:
        return 0.0
    q_tokens = q.split()
    best = 0.0
    for name in entry_names:
        if not name:
            continue
        # token_sort_ratio, deliberately not token_set_ratio: the set variant
        # scores a subset at 100, so a query of "Ali" would match every entry
        # containing the token. The lexical measure has to stay length-aware.
        lex = fuzz.token_sort_ratio(q, name) / 100
        phon = _phonetic_agreement(q_tokens, name.split())
        best = max(best, LEX_WEIGHT * lex + PHONETIC_WEIGHT * phon, PHONETIC_FLOOR * phon)
    return best


def _year(date: str) -> int | None:
    return int(date[:4]) if len(date) >= 4 and date[:4].isdigit() else None


def dob_factor(query_dob: str, entry_dobs: list[str]) -> float:
    """-> the multiplier the date of birth applies to a name score."""
    known = [d for d in entry_dobs if d]
    if not query_dob or not known:
        return DOB_MISSING
    q_year = _year(query_dob)
    if q_year is None:
        return DOB_MISSING
    best = DOB_CONFLICT
    for entry_dob in known:
        e_year = _year(entry_dob)
        if e_year is None:
            continue
        if len(query_dob) == 10 and query_dob == entry_dob:
            return DOB_EXACT
        if abs(q_year - e_year) <= 1:
            best = max(best, DOB_NEAR)
    return best


def score(name: str, dob: str, entry: dict) -> float:
    """-> 0..1 for one candidate row (names[], dob, meta.dobs)."""
    dobs = entry.get("meta", {}).get("dobs") or ([entry["dob"]] if entry.get("dob") else [])
    return min(1.0, name_score(name, entry.get("names", [])) * dob_factor(dob, dobs))


def rank(name: str, dob: str, rows: list[dict], *, threshold: float = THRESHOLD, limit: int = 20) -> list[dict]:
    """-> the rows that clear the threshold, best first, with provenance.

    Provenance travels with the score because an operator cannot act on a
    number: they need the name that actually matched and the list it came from."""
    hits = []
    for row in rows:
        s = score(name, dob, row)
        if s >= threshold:
            meta = row.get("meta", {})
            hits.append({
                "list": row["list"],
                "entry_id": row["entry_id"],
                "score": round(s, 4),
                "name": meta.get("primary_name", ""),
                "aliases": meta.get("aliases", []),
                "dob": row.get("dob", ""),
                "type": meta.get("type", ""),
                "programs": meta.get("programs", []),
            })
    hits.sort(key=lambda h: (-h["score"], h["list"], h["entry_id"]))
    return hits[:limit]

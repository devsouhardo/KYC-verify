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

# Edit distance carries the decision; phonetics corroborates it, closing part of
# the distance that is left. Weighted as a straight sum instead, phonetics did
# not corroborate the lexical score, it *capped* it: a perfect name match with no
# usable phonetic key topped out at 0.75 and fell under the bar. Every token of
# "Ali Lee" keys shorter than MIN_KEY, so an identical query with an identical
# date of birth scored 0.698 against that listing and was never flagged.
PHONETIC_WEIGHT = 0.20

# ...except when the two names agree phonetically all the way through, which is
# evidence on its own. It has to be: محمد علي stores as "mhmd ly" and a passport
# says "Muhammad Ali", which share almost no characters. Edit distance cannot
# see that match at any weight, so total phonetic agreement gets its own floor.
# Partial agreement is scaled by it and stays far below the bar.
PHONETIC_FLOOR = 0.92

# A date of birth cannot make a name match, only sharpen or blunt one — sources
# disagree about dates far too often for a mismatch to be disqualifying.
DOB_EXACT = 1.08
DOB_NEAR = 1.0        # same year, or one apart: the ±1y tolerance
DOB_MISSING = 0.95    # the missing-DOB penalty: an unconfirmed hit is a weaker hit
DOB_CONFLICT = 0.55

# Fitted on the eval set: precision 1.00 / recall 1.00, with the weakest true
# positive at 0.874 and the strongest non-match at 0.743. The threshold sits in
# that gap rather than on the edge of it.
#
# The gap used to read 0.28 and now reads 0.13. Nothing got worse — the eval
# got harder. It gained the pairs that were passing silently: names whose
# phonetic keys agree only as a permuted set, and the same name written solid
# rather than split.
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


def _ordered_agreement(a: list[str], b: list[str]) -> float:
    """Phonetic agreement that also respects the order the keys appear in.

    Set agreement alone calls "Hassan Ansari" and "Nasser Hussain" the same
    person — hsn+nsr against nsr+hsn is a perfect set match between two
    unrelated names. Since PHONETIC_FLOOR is strong enough to clear the
    threshold with no other evidence, the evidence it rests on has to be worth
    more than a permutation. Longest common subsequence, so a middle name
    present on one side only still aligns the rest."""
    ka, kb = phonetic.keys(a), phonetic.keys(b)
    if not ka or not kb:
        return 0.0
    prev = [0] * (len(kb) + 1)
    for x in ka:
        cur = [0]
        for j, y in enumerate(kb):
            cur.append(prev[j] + 1 if x == y else max(cur[j], prev[j + 1]))
        prev = cur
    return prev[-1] / max(len(ka), len(kb))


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
        #
        # The de-spaced comparison beside it is for the join: Arabic given names
        # arrive written solid about as often as split, and "Abdulrahman Yasin"
        # against a listed "Abdul Rahman Yasin" scored 0.787 on tokens alone —
        # under the bar, for the same letters in the same order.
        lex = max(
            fuzz.token_sort_ratio(q, name),
            fuzz.ratio(q.replace(" ", ""), name.replace(" ", "")),
        ) / 100
        phon = _phonetic_agreement(q_tokens, name.split())
        best = max(
            best,
            lex + PHONETIC_WEIGHT * phon * (1 - lex),
            PHONETIC_FLOOR * _ordered_agreement(q_tokens, name.split()),
        )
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

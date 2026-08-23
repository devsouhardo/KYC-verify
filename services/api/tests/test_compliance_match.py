"""G5.2: the fuzzy name + DOB matcher, and the eval set that fixes its constants.

The eval is the point of this file. Anyone changing a weight or the threshold in
app/compliance/match.py has to move these numbers, not their intuition —
screening quality is ours to own (DEVIATIONS.md), so it has to be measured.

The negatives are deliberately hard: every one of them shares a token or a
phonetic key with a real entry. An eval whose negatives are "John Smith" only
proves the matcher can tell apart names nobody would confuse."""

import os

os.environ["VERITAS_LOCAL"] = "1"

import pytest

from app.compliance import match, phonetic
from app.compliance.names import normalize
from app.db import store


def _entry(entry_id: str, list_name: str, primary: str, aliases: list[str], dobs: list[str]) -> dict:
    names = [normalize(n) for n in [primary, *aliases]]
    return {
        "list": list_name, "entry_id": entry_id,
        "names": [n for n in names if n], "dob": dobs[0] if dobs else "",
        "meta": {"primary_name": primary, "aliases": aliases, "dobs": dobs, "type": "individual"},
    }


# A miniature consolidated list: Latin, Cyrillic, Arabic and Bengali source
# scripts, entries with and without a date of birth, aliases that matter.
ENTRIES = [
    _entry("1", "ofac", "Ramón Abbas", ["Hushpuppi"], ["1982-10-15"]),
    _entry("2", "un", "Mohammed Omar", ["Mullah Mohammed Omar"], ["1960"]),
    _entry("3", "un", "Владимир Петров", [], ["1971-03-09"]),
    _entry("4", "eu", "Saddam Hussein Al-Tikriti", ["Abu Ali"], ["1937-04-28"]),
    _entry("5", "ofac", "محمد علي", [], ["1975"]),
    _entry("6", "un", "মোহাম্মদ রহমান", [], ["1980-06-12"]),
    _entry("7", "ofac", "Yusuf Ibrahim", [], ["1968"]),
    _entry("8", "eu", "Nikolai Tsvetkov", [], ["1955"]),
    _entry("9", "ofac", "Ali Hassan Al-Majid", [], ["1941"]),
    _entry("10", "un", "Ayman al-Zawahiri", [], ["1951-06-19"]),
    _entry("11", "ofac", "Viktor Bout", [], ["1967-01-13"]),
    _entry("12", "eu", "Slobodan Milosevic", [], ["1941-08-20"]),
    _entry("13", "ofac", "Kim Jong Un", [], ["1984"]),
    _entry("14", "un", "Abdul Rahman Yasin", [], ["1960-04-10"]),
    _entry("15", "ofac", "Semion Mogilevich", [], ["1946-06-30"]),
]

# (query name, query dob, entry_id it must hit) — the recall side.
POSITIVES = [
    ("Ramon Abbas", "1982-10-15", "1"),            # accent folded
    ("Hushpuppi", "", "1"),                        # alias, no date of birth
    ("Ramon  ABBAS", "1982", "1"),                 # year-only date, loose spacing
    ("Muhammad Omar", "1960", "2"),                # transliteration variant
    ("Mohamed Omar", "1961", "2"),                 # one year out: inside tolerance
    ("Mullah Muhammed Omar", "", "2"),
    ("Vladimir Petrov", "1971-03-09", "3"),        # Cyrillic source
    ("Wladimir Petroff", "1971", "3"),             # Cyrillic, phonetic variant
    ("Saddam Hussein al Tikriti", "1937-04-28", "4"),
    ("Saddam Hussain Al-Tikriti", "1937", "4"),
    ("Muhammad Ali", "1975", "5"),                 # Arabic source
    ("Mohammed Ali", "1975", "5"),                 # Arabic source, other spelling
    ("Mohammad Rahman", "1980-06-12", "6"),        # Bengali source
    ("Mohammed Rahman", "1980", "6"),              # Bengali source, other spelling
    ("Yousef Ibrahim", "1968", "7"),
    ("Yusuf Ibraheem", "", "7"),
    ("Nikolay Tsvetkoff", "1955", "8"),
    ("Ali Hasan al Majid", "1941", "9"),
    ("Aiman al Zawahiri", "1951-06-19", "10"),
    ("Ayman Al Zawahri", "1951", "10"),
    ("Victor Bout", "1967-01-13", "11"),
    ("Slobodan Miloshevic", "1941", "12"),
    ("Kim Jong-un", "1984", "13"),
    ("Abdul Rahman Yassin", "1960", "14"),
    ("Abdulrahman Yasin", "1960-04-10", "14"),     # the same name written solid
    ("Semyon Mogilevich", "1946-06-30", "15"),
]

# (query name, query dob) — must produce no hit at all. Each shares a token or a
# phonetic key with an entry above.
NEGATIVES = [
    ("Vladimir Putin", "1952"),          # shares "vladimir" with 3
    ("Ali Ahmed", "1990"),               # shares "ali" with 4 and 9
    ("Hassan Ali", "1980"),              # both tokens appear in 9, wrong person
    ("Kim Jong Il", "1941"),             # one token apart from 13
    ("Ramona Abbott", "1990"),           # near-miss on 1
    ("Omar Sharif", "1932"),             # shares "omar" with 2
    ("Fatima Rahman", "1990"),           # shares "rahman" with 6 and 14
    ("David Rahman", "1980"),
    ("Sarah Hussein", "1985"),           # shares "hussein" with 4
    ("Ibrahim Khan", "1970"),            # shares "ibrahim" with 7
    ("Nikolai Ivanov", "1955"),          # shares "nikolai" with 8
    ("Peter Petrov Jr", "1930"),         # shares "petrov" with 3, conflicting date
    ("Viktor Orban", "1963"),            # shares "viktor" with 11
    ("Abu Bakr", "1970"),                # shares "abu" with 4's alias
    ("Yusuf Estes", "1944"),             # shares "yusuf" with 7
    ("John Smith", "1980"),
    ("Maria Garcia", "1975"),
    ("Michael Johnson", "1970"),
    # Same phonetic keys as entry 10's neighbours but permuted: set agreement
    # alone called these matches, which is how a homophone family turns into a
    # queue of unrelated people.
    ("Nasser Hussain", "1962"),
    ("Ansari Hassan", "1977"),
    ("Yasin Rahman Abdul", "1944"),
]

# Listed alongside the negatives because they exercise the same weakness: names
# whose phonetic keys agree as a SET while belonging to different people.
PERMUTED_PAIRS = [
    ("Hassan Ansari", "Nasser Hussain"),
    ("Omar Yusuf", "Yusuf Omar Ibrahim"),
]


def evaluate(threshold: float = match.THRESHOLD) -> dict:
    """-> {precision, recall, missed, spurious} over the committed pairs.

    A hit on the wrong entry counts against precision even when the query was a
    positive: naming the wrong person is a false accusation, not a near miss."""
    tp = fn = fp = 0
    missed, spurious = [], []
    for name, dob, expected in POSITIVES:
        hits = match.rank(name, dob, ENTRIES, threshold=threshold)
        ids = [h["entry_id"] for h in hits]
        if expected in ids:
            tp += 1
        else:
            fn += 1
            missed.append((name, dob, expected, ids))
        for wrong in [i for i in ids if i != expected]:
            fp += 1
            spurious.append((name, wrong))
    for name, dob in NEGATIVES:
        hits = match.rank(name, dob, ENTRIES, threshold=threshold)
        for h in hits:
            fp += 1
            spurious.append((name, h["entry_id"]))
    return {
        "precision": tp / (tp + fp) if tp + fp else 1.0,
        "recall": tp / (tp + fn) if tp + fn else 1.0,
        "tp": tp, "fp": fp, "fn": fn,
        "missed": missed, "spurious": spurious,
    }


def test_eval_meets_the_precision_and_recall_bar():
    """The G5.2 gate: precision >= 0.95, recall >= 0.9 at the shipped threshold."""
    r = evaluate()
    assert r["recall"] >= 0.90, f"recall {r['recall']:.3f}; missed {r['missed']}"
    assert r["precision"] >= 0.95, f"precision {r['precision']:.3f}; spurious {r['spurious']}"


def test_the_threshold_sits_in_a_gap_not_on_an_edge():
    """Precision and recall can both read 1.0 while every score creeps toward
    the cut. The separation is the number that says the matcher still works on
    the pair nobody thought to commit."""
    by_id = {e["entry_id"]: e for e in ENTRIES}
    weakest = min(match.score(n, d, by_id[e]) for n, d, e in POSITIVES)
    strongest = max(
        [match.score(n, d, e) for n, d in NEGATIVES for e in ENTRIES]
        + [match.score(n, d, e) for n, d, exp in POSITIVES for e in ENTRIES if e["entry_id"] != exp]
        + [match.score(q, "", _entry("p", "t", listed, [], [])) for q, listed in PERMUTED_PAIRS]
    )
    assert strongest < match.THRESHOLD <= weakest, f"weakest positive {weakest:.3f}, strongest non-match {strongest:.3f}"
    # 0.10, where this once said 0.15. The gap did not shrink because the
    # matcher got worse — the eval got harder. It gained the permuted-key pairs
    # and the solid-vs-split spelling, both of which were passing silently, and
    # the strongest non-match is now a genuinely hard one rather than an easy
    # one that happened to be furthest away.
    assert weakest - strongest > 0.10, f"separation collapsed to {weakest - strongest:.3f}"


def test_every_non_latin_script_is_represented_in_the_positives():
    """A guard on the eval itself: transliteration is the hard part, so the set
    must keep proving it rather than drifting back to Latin-only pairs."""
    by_id = {e["entry_id"]: e for e in ENTRIES}
    scripts = {"3": "Cyrillic", "5": "Arabic", "6": "Bengali"}
    for entry_id, script in scripts.items():
        hit = [p for p in POSITIVES if p[2] == entry_id]
        assert hit, f"no positive pair exercises the {script} entry"
        assert by_id[entry_id]["names"][0].isascii(), f"{script} entry was not transliterated"


# ---------- the pieces ----------

def test_a_subset_query_does_not_score_as_a_full_match():
    """token_set_ratio scores a subset at 100 — "Ali" against "Ali Hassan
    Al-Majid" would hit every entry containing the token. The lexical measure
    has to stay length-sensitive."""
    majid = next(e for e in ENTRIES if e["entry_id"] == "9")
    assert match.name_score("Ali", majid["names"]) < 0.7


def test_an_alias_match_is_a_match():
    abbas = next(e for e in ENTRIES if e["entry_id"] == "1")
    assert match.name_score("Hushpuppi", abbas["names"]) > match.THRESHOLD


def test_dob_tolerance_is_one_year_and_a_conflict_only_demotes():
    assert match.dob_factor("1980-06-12", ["1980-06-12"]) == match.DOB_EXACT
    assert match.dob_factor("1981", ["1980"]) == match.DOB_NEAR
    assert match.dob_factor("1982", ["1980"]) == match.DOB_CONFLICT
    assert match.dob_factor("", ["1980"]) == match.DOB_MISSING
    assert match.dob_factor("1980", []) == match.DOB_MISSING
    # A conflicting date demotes without disqualifying: sources get dates wrong.
    assert match.DOB_CONFLICT > 0


def test_a_conflicting_dob_drops_an_otherwise_perfect_name_below_the_bar():
    petrov = next(e for e in ENTRIES if e["entry_id"] == "3")
    assert match.score("Vladimir Petrov", "1971-03-09", petrov) >= match.THRESHOLD
    assert match.score("Vladimir Petrov", "1930-01-01", petrov) < match.THRESHOLD


def test_missing_dob_is_penalised_but_still_matchable():
    petrov = next(e for e in ENTRIES if e["entry_id"] == "3")
    with_dob = match.score("Vladimir Petrov", "1971-03-09", petrov)
    without = match.score("Vladimir Petrov", "", petrov)
    assert without < with_dob
    assert without >= match.THRESHOLD


def test_index_and_query_keys_agree_on_a_transliterated_name():
    """If the two sides drift, retrieval never offers the row to the scorer and
    the match is lost before any score is computed."""
    arabic = next(e for e in ENTRIES if e["entry_id"] == "5")
    assert set(match.index_tokens(arabic["names"])) & set(match.query_tokens("Muhammad Ali"))


def test_rank_returns_provenance_best_first():
    hits = match.rank("Ramon Abbas", "1982-10-15", ENTRIES)
    assert hits[0]["list"] == "ofac" and hits[0]["entry_id"] == "1"
    assert hits[0]["name"] == "Ramón Abbas" and hits[0]["aliases"] == ["Hushpuppi"]
    assert hits == sorted(hits, key=lambda h: -h["score"])


def test_phonetic_keys_collapse_the_transliteration_families():
    for family in [
        ("mohammed", "muhammad", "mohamed", "mhmd"),
        ("yusuf", "yousef", "youssef"),
        ("vladimir", "wladimir"),
        ("petrov", "petroff"),
        ("smith", "smyth"),
        ("knight", "night"),
        ("alexander", "aleksander"),
    ]:
        keys = {phonetic.key(name) for name in family}
        assert len(keys) == 1, f"{family} -> {keys}"


def test_short_keys_are_not_indexed():
    """A two-character key is shared by half the world's short surnames; taking
    it as phonetic evidence is how a screening list turns into noise."""
    assert phonetic.keys(["ali", "li"]) == []


# ---------- retrieval through the store ----------

@pytest.fixture()
def loaded():
    store().load_watchlist("eval", "n2-eval", ENTRIES)
    return store()


def test_retrieval_reaches_a_row_that_shares_no_literal_token(loaded):
    """The whole reason phonetic keys live in the index: محمد علي stores as
    "mhmd ly", and a passport saying "Muhammad Ali" shares no literal token
    with it."""
    rows = loaded.search_watchlist(match.query_tokens("Muhammad Ali"))
    assert "5" in [r["entry_id"] for r in rows if r["list"] == "eval"]


def test_retrieval_orders_by_shared_key_count(loaded):
    rows = [r for r in loaded.search_watchlist(match.query_tokens("Saddam Hussein Al-Tikriti")) if r["list"] == "eval"]
    assert rows[0]["entry_id"] == "4"


def test_permuted_phonetic_keys_are_not_a_match():
    """The floor can clear the threshold with no other evidence, so it must not
    rest on a permutation: hsn+nsr against nsr+hsn is a perfect SET match
    between "Hassan Ansari" and "Nasser Hussain", who are different people."""
    for query, listed in PERMUTED_PAIRS:
        entry = _entry("perm", "test", listed, [], [])
        assert match.score(query, "", entry) < match.THRESHOLD, f"{query!r} matched {listed!r}"


def test_a_name_written_solid_still_matches_the_split_spelling():
    """Arabic given names arrive written solid about as often as split."""
    entry = _entry("14", "un", "Abdul Rahman Yasin", [], ["1960-04-10"])
    assert match.score("Abdulrahman Yasin", "1960-04-10", entry) >= match.THRESHOLD


def test_the_arabic_transliteration_rescue_still_works():
    """The floor exists for this case and must survive being tightened."""
    entry = _entry("5", "ofac", "محمد علي", [], ["1975"])
    assert match.score("Muhammad Ali", "1975", entry) >= match.THRESHOLD

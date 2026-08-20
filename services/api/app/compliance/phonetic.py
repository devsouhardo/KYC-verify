"""A consonant-skeleton phonetic key for transliterated names.

Why this exists: transliteration is where screening actually fails. Arabic
script writes no short vowels, so محمد transliterates to "mHmd" while the same
person's passport says "Muhammad" — no edit-distance measure survives that gap,
but both collapse to the same consonant skeleton. Same story for
Mohammed/Muhammad/Mohamed, Yusuf/Yousef, Smith/Smyth, Vladimir/Wladimir.

ponytail: this is a reduced Metaphone, not full Double Metaphone. The G5.2
brief pointed at Double Metaphone but names no dependency for it, and a
hand-rolled Double Metaphone is a few hundred lines of dense branching nobody
can verify at 3am. This is forty lines whose every collision family is pinned
by a test, and the eval gate proves it clears the required precision/recall.
The upgrade path, if a real eval ever shows it losing, is the `metaphone`
package behind this same one-function interface."""

import re

# Longest first: "sch" must win over "ch", or Schmidt and Shmidt diverge.
_DIGRAPHS = (
    ("sch", "x"), ("sh", "x"), ("ch", "x"), ("ph", "f"), ("th", "t"),
    ("gh", "g"), ("kh", "k"), ("zh", "j"), ("dj", "j"), ("ck", "k"),
    ("qu", "k"), ("ts", "s"), ("cz", "s"),
)

# Silent openers: Knight/Night, Wright/Right, Psalm/Salm.
_LEADING_SILENT = ("kn", "gn", "pn", "wr", "ps")

# v/w/f all collapse: Petrov and Petroff are one name, and so are Vladimir and
# Wladimir. It over-merges Fisher and Visher, which is the right trade for a
# signal that is blended with edit distance rather than deciding on its own.
_SINGLE = str.maketrans({"q": "k", "v": "f", "w": "f", "z": "s", "y": "i"})

_VOWELS = "aeiou"
_LETTERS = re.compile(r"[^a-z]")


def key(token: str) -> str:
    """-> phonetic key for one already-normalized ASCII token ('' if unusable).

    Every vowel goes, including the leading one. That is the rule Semitic
    transliteration demands: Arabic script writes no short vowels, so علي
    arrives as "ly" while the passport says "Ali", and Omar/Umar,
    Ibrahim/Ebrahim, Usama/Osama split the same way. Keeping an initial vowel
    would break exactly the family this key exists to join."""
    s = _LETTERS.sub("", token.lower())
    if not s:
        return ""
    for opener in _LEADING_SILENT:
        if s.startswith(opener):
            s = s[1:]
            break
    # Real "x" spends itself first: the digraph pass below uses "x" as its own
    # marker for sh/ch, and translating afterwards would re-expand the marker.
    s = s.replace("x", "ks")
    for src, dst in _DIGRAPHS:
        s = s.replace(src, dst)
    s = re.sub(r"c(?=[eiy])", "s", s).replace("c", "k").translate(_SINGLE)
    if not s:
        return ""
    # Collapse runs: Mohammed's double m must key the same as Mohamed's single.
    out = []
    for ch in (c for c in s if c not in _VOWELS):
        if not out or out[-1] != ch:
            out.append(ch)
    return "".join(out)


# A two-character key is weak evidence — half the world's short surnames share
# one. Tokens that short need no phonetic help anyway: they carry no
# transliteration ambiguity for a literal match to miss.
MIN_KEY = 3


def keys(tokens: list[str]) -> list[str]:
    """-> the phonetic keys worth indexing or comparing, shortest ones dropped."""
    return [k for k in (key(t) for t in tokens) if len(k) >= MIN_KEY]

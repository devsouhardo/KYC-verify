"""Name normalization, shared by watchlist loading and screening.

The same function has to run over a list entry at load time and over an
applicant name at check time, or the two never meet. That makes it a schema
concern, not a helper: NORMALIZER_VERSION rides in the stored load_version, so
bumping the rules forces the next refresh to rewrite its rows instead of
leaving the table normalized under the old ones."""

import unicodedata

NORMALIZER_VERSION = "n1"


def _fold_marks(name: str) -> str:
    """Drop combining marks that sit on a Latin base, keep every other one.

    A Latin accent is decoration — Ramón and Ramon are the same person. An
    Indic vowel sign or a Cyrillic breve is a letter: strip it and মোহাম্মদ
    collapses to ম হ মমদ, which matches nothing. NFKD exposes Latin accents as
    separate marks over an ASCII base, so the base test is just isascii()."""
    out: list[str] = []
    base_ascii = False
    for ch in unicodedata.normalize("NFKD", name):
        if unicodedata.combining(ch):
            if not base_ascii:
                out.append(ch)
            continue
        base_ascii = ch.isascii()
        out.append(ch)
    # Recompose so a surviving mark has one canonical form, whatever the source
    # typed: a stored NFD name must match a query sent as NFC.
    return unicodedata.normalize("NFC", "".join(out))


def normalize(name: str) -> str:
    """-> casefolded, Latin-accent-stripped, punctuation-free, single-spaced.

    Punctuation becomes a space rather than vanishing, so "al-Bashir" tokenizes
    as two tokens instead of welding into one."""
    if not name:
        return ""
    # Letters, numbers and marks survive; everything else is a separator. A
    # category test rather than \w, because \w excludes combining marks and
    # would blank out every Indic vowel sign.
    kept = "".join(ch if unicodedata.category(ch)[0] in "LNM" else " " for ch in _fold_marks(name))
    return " ".join(kept.casefold().split())


def tokens(name: str) -> list[str]:
    return normalize(name).split()

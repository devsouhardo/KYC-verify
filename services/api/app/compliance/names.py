"""Name normalization, shared by watchlist loading and screening.

The same function has to run over a list entry at load time and over an
applicant name at check time, or the two never meet. That makes it a schema
concern, not a helper: NORMALIZER_VERSION rides in the stored load_version, so
bumping the rules forces the next refresh to rewrite its rows instead of
leaving the table normalized under the old ones."""

import unicodedata

from unidecode import unidecode

# n2 (G5.2): transliterate to ASCII instead of folding Latin accents only.
NORMALIZER_VERSION = "n2"


def normalize(name: str) -> str:
    """-> transliterated, casefolded, punctuation-free, single-spaced ASCII.

    Transliteration is what makes cross-script screening possible at all:
    Владимир Петров and "Vladimir Petrov" are one person and must produce one
    string. Punctuation becomes a space rather than vanishing, so "al-Bashir"
    tokenizes as two tokens instead of welding into one.

    A script unidecode has no table for normalizes to '' — the entry is then
    dropped at the parser rather than stored as something that matches nothing."""
    if not name:
        return ""
    ascii_name = unidecode(unicodedata.normalize("NFKC", name))
    # Letters and digits survive; everything else separates. Arabic
    # transliterations arrive carrying ` and ' for ayin and hamza, which are
    # noise for matching and would otherwise split a token in two.
    kept = "".join(ch if ch.isalnum() else " " for ch in ascii_name)
    return " ".join(kept.casefold().split())


def tokens(name: str) -> list[str]:
    return normalize(name).split()

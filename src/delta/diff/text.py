"""Tokenizer, normalization and similarity for the paragraph and inline diffs.

The word class is ASCII on purpose: the reference engine's regexes use JavaScript's \\w and \\d,
which are ASCII-only, and the change-list gate compares tokens through the rendered rows. Numbers
with internal , . - / : stay one token so money and dates replace as a whole.
"""
from __future__ import annotations

import re

from ..model import WS_CHARS
from .lcs import lcs_ops

_TOKEN = re.compile(rf"[0-9][0-9,.\-/:]*[0-9]|[A-Za-z0-9_]+|[^A-Za-z0-9_{WS_CHARS}]|[{WS_CHARS}]+")
_WORD = re.compile(r"[A-Za-z0-9_]+")
_WS = re.compile(f"[{WS_CHARS}]+")


def tokenize(t: str) -> list[str]:
    return _TOKEN.findall(t or "")


def words_only(t: str) -> list[str]:
    return _WORD.findall((t or "").lower())


def content_tokens(t: str) -> list[str]:
    return [x for x in tokenize(t) if not _WS.fullmatch(x)]


def norm(t: str, ignore_case: bool = False) -> str:
    t = _WS.sub(" ", t or "").strip()
    return t.lower() if ignore_case else t


def sim(a: str, b: str) -> float:
    ta, tb = content_tokens(a), content_tokens(b)
    if not ta and not tb:
        return 1.0
    c = sum(1 for tag, _i, _j in lcs_ops(ta, tb) if tag == "equal")
    return (2 * c) / (len(ta) + len(tb))


def sim_upper(ta: list[str], tb: list[str]) -> float:
    """Cheap upper bound on sim(): the multiset intersection and the length ratio both bound
    the LCS, so a pair that cannot reach a threshold is skipped without the full DP."""
    la, lb = len(ta), len(tb)
    if not la and not lb:
        return 1.0
    if not la or not lb:
        return 0.0
    ratio = (2 * min(la, lb)) / (la + lb)
    counts: dict[str, int] = {}
    for w in ta:
        counts[w] = counts.get(w, 0) + 1
    inter = 0
    for w in tb:
        k = counts.get(w, 0)
        if k > 0:
            inter += 1
            counts[w] = k - 1
    return min(ratio, (2 * inter) / (la + lb))


CONTAIN_MIN = 4         # tokens a paragraph needs before it can be found kept inside a longer one
CONTAIN_SHARE = 0.8     # share of the shorter paragraph's tokens kept, in runs of CONTAIN_RUN or more
CONTAIN_RUN = 3
OPENING_MIN = 8         # tokens each opening sentence needs before a shared opening pairs two paragraphs
OPENING_SIM = 0.8       # how alike the two opening sentences must be (as sim())
_STOPS = {".", "?", "!"}


def _grams(t: list[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(t[i:i + n]) for i in range(len(t) - n + 1)}


def contained(ta: list[str], tb: list[str]) -> bool:
    """The shorter of two token lists kept almost whole inside the longer: CONTAIN_SHARE of its
    tokens in runs of CONTAIN_RUN or more, in order. A title that grew a prefix and suffix, a
    sentence that grew a long tail. Words found only here and there do not count."""
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(short) < CONTAIN_MIN:
        return False
    # cheap first: the tokens a run of the longer could cover, order ignored
    grams = _grams(long_, CONTAIN_RUN)
    cover = [False] * len(short)
    for i in range(len(short) - CONTAIN_RUN + 1):
        if tuple(short[i:i + CONTAIN_RUN]) in grams:
            cover[i:i + CONTAIN_RUN] = [True] * CONTAIN_RUN
    if sum(cover) < CONTAIN_SHARE * len(short):
        return False
    kept = run = 0
    for tag, _i, _j in lcs_ops(short, long_):       # a run is unbroken on both sides
        if tag == "equal":
            run += 1
            continue
        kept += run if run >= CONTAIN_RUN else 0
        run = 0
    kept += run if run >= CONTAIN_RUN else 0
    return kept >= CONTAIN_SHARE * len(short)


def opening(t: list[str]) -> list[str]:
    """The tokens of the first sentence: up to and including its first full stop, ? or !."""
    for k, x in enumerate(t):
        if x in _STOPS:
            return t[:k + 1]
    return t


def same_opening(ta: list[str], tb: list[str]) -> bool:
    """Both paragraphs open with the same sentence, lightly edited at most, of OPENING_MIN tokens or
    more, and go on past it: the rest rewritten."""
    oa, ob = opening(ta), opening(tb)
    if len(oa) < OPENING_MIN or len(ob) < OPENING_MIN or len(oa) == len(ta) or len(ob) == len(tb):
        return False
    c = sum(1 for tag, _i, _j in lcs_ops(oa, ob) if tag == "equal")
    return 2 * c >= OPENING_SIM * (len(oa) + len(ob))


def categorize(o: str, n: str) -> str:
    wa, wb = " ".join(words_only(o)), " ".join(words_only(n))
    return "punctuation" if wa == wb and o != n else "content"

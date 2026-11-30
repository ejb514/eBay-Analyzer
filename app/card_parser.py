"""Parse trading-card listing titles: grading company, grade, and identity attributes.

The goal is to compare like with like: a PSA 10 is only compared with PSA 10 sales,
a BGS 9.5 with BGS 9.5, and a raw card only with raw sales.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Canonical grader -> aliases seen in titles.
GRADERS: dict[str, list[str]] = {
    "PSA": ["PSA"],
    "BGS": ["BGS", "BECKETT", "BVG"],
    "SGC": ["SGC"],
    "CGC": ["CGC", "CSG"],  # CSG was CGC's sports-card brand
    "TAG": ["TAG"],
    "HGA": ["HGA"],
    "ISA": ["ISA"],
    "BCCG": ["BCCG"],
    "GMA": ["GMA"],
    "KSA": ["KSA"],
    "MNT": ["MNT"],
    "AGS": ["AGS"],
}
_ALIAS_TO_GRADER = {alias: g for g, aliases in GRADERS.items() for alias in aliases}
_ALIAS_RE = "|".join(sorted(_ALIAS_TO_GRADER, key=len, reverse=True))

# Words that may sit between the grader and the number, e.g. "PSA GEM MT 10", "BGS Pristine 10".
_GRADE_WORDS = r"(?:GEM\s*(?:MT|MINT)|MINT|NM-?MT\+?|NM|EX-?MT|EX|VG-?EX|VG|GOOD|PRISTINE|PERFECT|BLACK\s*LABEL|GOLD\s*LABEL|GRADED|GRADE)"
_GRADE_RE = re.compile(
    rf"\b(?P<grader>{_ALIAS_RE})(?![a-z])[\s:#\-]*(?:{_GRADE_WORDS}[\s:#\-]*)*(?P<grade>10|[1-9](?:\.5)?)(?!\d|\.\d)",
    re.IGNORECASE,
)
_AUTH_RE = re.compile(rf"\b(?P<grader>{_ALIAS_RE})\b[\s\-]*(?:AUTH(?:ENTIC)?|AA|ALTERED)\b", re.IGNORECASE)
_BLACK_LABEL_RE = re.compile(r"\bBLACK\s*LABEL\b|\bBGS\s*(?:10\s*)?BL\b", re.IGNORECASE)
# PSA qualifiers: OC (off-center), ST (stain), PD (print defect), OF (out of focus), MK (marks), MC (miscut)
_QUALIFIER_RE = re.compile(r"\b(?:PSA|SGC)\s*\d{1,2}\s*\(?\s*(OC|ST|PD|OF|MK|MC)\s*\)?(?=\W|$)", re.IGNORECASE)
_GRADED_HINT_RE = re.compile(r"\b(?:graded|slab(?:bed)?|encased)\b", re.IGNORECASE)

_SERIAL_RE = re.compile(r"(?<![\w/])(?:#\s*)?\d{0,4}\s*/\s*(\d{1,4})\b")
_ONE_OF_ONE_RE = re.compile(r"\b1\s*/\s*1\b|\bone of one\b", re.IGNORECASE)
_AUTO_RE = re.compile(r"\b(?:auto|autos|autograph(?:ed)?|signed|on[- ]card auto|rpa)\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(19[5-9]\d|20[0-4]\d)(?:[-/](\d{2}))?\b")
_CARD_NO_RE = re.compile(r"#\s*([A-Z0-9][A-Z0-9\-]*)", re.IGNORECASE)

# Listings that are not a single real copy of the card.
_JUNK_RE = re.compile(
    r"\b(?:lot|lots|reprint|rp|custom|proxy|replica|facsimile|digital|nft|"
    r"you pick|pick your|choose your|u-?pick|break|case break|pack|box|blaster|hobby box|empty|"
    r"read description|no card|photo only)\b",
    re.IGNORECASE,
)

_STOPWORDS = {
    "the", "and", "a", "of", "card", "cards", "rc", "rookie", "mint", "gem", "mt", "nm", "graded",
    "new", "look", "wow", "hot", "invest", "rare", "sp", "ssp", "free", "shipping", "ship", "w",
    "with", "for", "in", "on", "-", "/", "|", "nice", "beautiful", "pristine", "slab",
}


@dataclass
class CardAttributes:
    grader: str | None = None          # canonical grader ("PSA", "BGS", ...) or None for raw
    grade: str | None = None           # "10", "9.5", "AUTH", ... or None for raw
    black_label: bool = False
    qualifier: str | None = None       # PSA qualifier such as "OC"
    graded_hint: bool = False          # title says "graded"/"slab" without a parseable grade
    serial_of: int | None = None       # print run, e.g. 99 for "/99"
    one_of_one: bool = False
    auto: bool = False
    year: str | None = None
    card_number: str | None = None
    junk: bool = False
    tokens: set[str] = field(default_factory=set)

    @property
    def is_graded(self) -> bool:
        return self.grader is not None

    @property
    def grade_key(self) -> str:
        """Bucket used to group comparable sales, e.g. 'PSA 10', 'BGS 9.5 BL', 'RAW'."""
        if not self.grader:
            return "RAW"
        key = f"{self.grader} {self.grade}"
        if self.black_label:
            key += " BL"
        if self.qualifier:
            key += f" ({self.qualifier})"
        return key


def _normalise_grade(g: str) -> str:
    return g[:-2] if g.endswith(".0") else g


def tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and w not in {a.lower() for a in _ALIAS_TO_GRADER}}


def parse_title(title: str) -> CardAttributes:
    attrs = CardAttributes()
    m = _GRADE_RE.search(title)
    if m:
        attrs.grader = _ALIAS_TO_GRADER[m.group("grader").upper()]
        attrs.grade = _normalise_grade(m.group("grade"))
    else:
        a = _AUTH_RE.search(title)
        if a:
            attrs.grader = _ALIAS_TO_GRADER[a.group("grader").upper()]
            attrs.grade = "AUTH"
    if attrs.grader == "BGS" and _BLACK_LABEL_RE.search(title):
        attrs.black_label = True
    q = _QUALIFIER_RE.search(title)
    if q and attrs.grader in {"PSA", "SGC"}:
        attrs.qualifier = q.group(1).upper()
    attrs.graded_hint = attrs.grader is None and bool(_GRADED_HINT_RE.search(title))

    attrs.one_of_one = bool(_ONE_OF_ONE_RE.search(title))
    s = _SERIAL_RE.search(title)
    if s:
        attrs.serial_of = int(s.group(1))
    attrs.auto = bool(_AUTO_RE.search(title))
    y = _YEAR_RE.search(title)
    if y:
        attrs.year = y.group(1)
    c = _CARD_NO_RE.search(title)
    if c:
        attrs.card_number = c.group(1).upper().lstrip("0") or "0"
    attrs.junk = bool(_JUNK_RE.search(title))

    stripped = _GRADE_RE.sub(" ", title)
    attrs.tokens = tokenize(stripped)
    return attrs


@dataclass
class MatchResult:
    ok: bool
    score: float
    reason: str = ""


def match(query: CardAttributes, candidate: CardAttributes, min_overlap: float = 0.6) -> MatchResult:
    """Is `candidate` (a listing or a sale) the same card, in the same condition tier, as `query`?

    `query` is the card the user is looking for. Grading must match exactly; identity
    attributes (year, card number, print run, autograph) must agree when the query names them.
    """
    if candidate.junk:
        return MatchResult(False, 0, "lot/reprint/non-single listing")
    if query.grader != candidate.grader:
        return MatchResult(False, 0, f"grading differs ({query.grade_key} vs {candidate.grade_key})")
    if query.grader and query.grade != candidate.grade:
        return MatchResult(False, 0, f"grade differs ({query.grade_key} vs {candidate.grade_key})")
    if query.black_label != candidate.black_label:
        return MatchResult(False, 0, "black label mismatch")
    if query.qualifier != candidate.qualifier:
        return MatchResult(False, 0, "qualifier mismatch")
    if not query.grader and candidate.graded_hint:
        return MatchResult(False, 0, "looks graded but grade not stated")
    if query.year and candidate.year and query.year != candidate.year:
        return MatchResult(False, 0, "different year")
    if query.card_number and candidate.card_number and query.card_number != candidate.card_number:
        return MatchResult(False, 0, "different card number")
    if query.serial_of != candidate.serial_of:
        return MatchResult(False, 0, "different print run / parallel")
    if query.one_of_one != candidate.one_of_one:
        return MatchResult(False, 0, "1/1 mismatch")
    if query.auto != candidate.auto:
        return MatchResult(False, 0, "autograph mismatch")
    if not query.tokens:
        return MatchResult(True, 1.0)
    overlap = len(query.tokens & candidate.tokens) / len(query.tokens)
    if overlap < min_overlap:
        return MatchResult(False, overlap, f"title overlap {overlap:.0%} below {min_overlap:.0%}")
    return MatchResult(True, overlap)


def merge_query(title: str | None, grader: str | None = None, grade: str | None = None) -> CardAttributes:
    """Build the query attributes from the user's title plus optional explicit grader/grade."""
    attrs = parse_title(title or "")
    if grader:
        g = grader.strip().upper()
        if g == "RAW":
            attrs.grader, attrs.grade, attrs.black_label, attrs.qualifier = None, None, False, None
        else:
            attrs.grader = _ALIAS_TO_GRADER.get(g, g)
            if grade:
                attrs.grade = _normalise_grade(grade.strip().upper())
    return attrs


def search_keywords(title: str, attrs: CardAttributes) -> str:
    """Keywords to send to eBay. Keep the grade in the query so eBay ranks slabs of that grade first."""
    base = _GRADE_RE.sub(" ", title)
    base = re.sub(r"\s+", " ", base).strip()
    if attrs.grader:
        base = f"{base} {attrs.grader} {attrs.grade if attrs.grade != 'AUTH' else 'Authentic'}"
        if attrs.black_label:
            base += " Black Label"
    return base.strip()

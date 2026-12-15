"""Text utilities for the evaluation engine: tokenization, claims, overlap."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

STOPWORDS = frozenset(
    """
    a an the and or but if then else of at by for with about into through after over
    between out against during without before under around among is are was were be
    been being have has had do does did will would shall should can could may might
    must i you he she it we they me him her us them my your his its our their this
    that these those am an as to in on from up down off again further once here there
    when where why how all any both each few more most other some such no nor not
    only own same so than too very just also because until while per via
    """.split()
)

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|(?<=[a-z0-9\"')][.!?])(?=[A-Z\"'])|\n+")
_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")
_ENTITY_RE = re.compile(r"\b[A-Z][a-zA-Z0-9_-]{1,30}(?:\s+[A-Z][a-zA-Z0-9_-]{1,30})*\b")

# Patterns for claim decomposition
_CONJUNCTION_RE = re.compile(r"\b(and|but|however|although|while|whereas|,)\s+")
_COMPARATIVE_RE = re.compile(
    r"\b(more|less|greater|smaller|higher|lower|better|worse|increase|decrease|rise|fall)\b",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(
    r"\b(not|no|never|without|cannot|can't|don't|doesn't|didn't|isn't|aren't|wasn't|weren't|won't|none|neither|nor)\b",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b",
    re.IGNORECASE,
)
_QUANTITY_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:%|percent|dollars?|euros?|pounds?|USD|EUR|GBP|million|billion|trillion|thousand|K|M|B|T)\b",
    re.IGNORECASE,
)


def normalize_text(text: str | None) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_text = decomposed.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", ascii_text).strip()


def stem(token: str) -> str:
    """Very light suffix stemming for overlap robustness (no external deps)."""
    t = token.lower()
    for suffix, _min_len in (
        ("ingly", 6),
        ("edly", 5),
        ("ing", 5),
        ("edly", 5),
        ("ed", 4),
        ("es", 4),
        ("s", 4),
    ):
        if t.endswith(suffix) and len(t) - len(suffix) >= 3:
            return t[: -len(suffix)]
    return t


def tokenize(text: str | None) -> list[str]:
    if not text:
        return []
    return _TOKEN_RE.findall(normalize_text(text).lower())


def content_tokens(text: str | None, *, stemmed: bool = True) -> set[str]:
    toks = [t for t in tokenize(text) if t not in STOPWORDS and len(t) > 1]
    if stemmed:
        return {stem(t) for t in toks}
    return set(toks)


def content_token_counts(text: str | None) -> Counter:
    return Counter(stem(t) for t in tokenize(text) if t not in STOPWORDS and len(t) > 1)


def numbers_in(text: str | None) -> set[str]:
    if not text:
        return set()
    out = set()
    for n in _NUMBER_RE.findall(text):
        try:
            out.add(str(float(n)).rstrip("0").rstrip(".") if "." in n else str(int(float(n))))
        except ValueError:
            out.add(n)
    return out


def entities_in(text: str | None) -> set[str]:
    if not text:
        return set()
    # sentence-initial words are noisy; keep multiword + mid-sentence capitals
    found = set()
    for m in _ENTITY_RE.findall(text):
        words = m.split()
        if len(words) == 1 and m.lower() in STOPWORDS:
            continue
        found.add(m.lower())
    return found


def dates_in(text: str | None) -> set[str]:
    """Extract date-like strings from text."""
    if not text:
        return set()
    return set(_DATE_RE.findall(text))


def quantities_in(text: str | None) -> set[str]:
    """Extract quantity-like strings (numbers with units) from text."""
    if not text:
        return set()
    return set(_QUANTITY_RE.findall(text))


def has_negation(text: str | None) -> bool:
    """Check if text contains negation."""
    if not text:
        return False
    return bool(_NEGATION_RE.search(text))


def has_comparative(text: str | None) -> bool:
    """Check if text contains comparative language."""
    if not text:
        return False
    return bool(_COMPARATIVE_RE.search(text))


def split_sentences(text: str | None) -> list[str]:
    if not text:
        return []
    parts: list[str] = []
    for chunk in _SENTENCE_RE.split(text):
        chunk = chunk.strip(" \t\r\n-•*")
        # bullets / semicolons inside a chunk are separate claims
        for piece in re.split(r"[;•]\s*|^\s*[-*]\s+", chunk):
            piece = piece.strip()
            if piece:
                parts.append(piece)
    return parts


def decompose_compound_claim(sentence: str) -> list[str]:
    """Decompose a compound sentence into atomic claims.

    Splits on coordinating conjunctions and comparative structures
    while preserving semantic units.
    """
    # Split on strong conjunctions that connect independent clauses
    # Pattern: ", and " or " and " or ", but " or " but " etc.
    # when followed by a subject (pronoun/noun) + verb

    # First, split on semicolons and commas with conjunctions
    parts = re.split(
        r";\s*|\s*,\s*(?:and|but|however|although|while|whereas)\s+", sentence, flags=re.IGNORECASE
    )

    # Further split remaining parts on " and " / " but " when they connect clauses
    # Heuristic: split on " and " or " but " if both sides have at least 3 tokens
    new_parts = []
    for part in parts:
        # Split on " and " or " but "
        subparts = re.split(r"\s+(?:and|but)\s+", part, flags=re.IGNORECASE)
        if len(subparts) > 1:
            # Check if each part is substantial enough
            valid_parts = [p.strip() for p in subparts if len(tokenize(p)) >= 3]
            if len(valid_parts) == len(subparts):
                new_parts.extend(valid_parts)
            else:
                new_parts.append(part.strip())
        else:
            new_parts.append(part.strip())

    return [p for p in new_parts if p]


@dataclass
class ClaimFeatures:
    """Extracted features of a claim for evaluation."""

    text: str
    has_numbers: bool = False
    has_dates: bool = False
    has_quantities: bool = False
    has_entities: bool = False
    has_negation: bool = False
    has_comparative: bool = False
    is_compound: bool = False
    numbers: list[str] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    quantities: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)


def analyze_claim(text: str) -> ClaimFeatures:
    """Analyze a claim and extract its linguistic features."""
    return ClaimFeatures(
        text=text,
        has_numbers=bool(numbers_in(text)),
        has_dates=bool(dates_in(text)),
        has_quantities=bool(quantities_in(text)),
        has_entities=bool(entities_in(text)),
        has_negation=has_negation(text),
        has_comparative=has_comparative(text),
        is_compound=bool(_CONJUNCTION_RE.search(text)),
        numbers=list(numbers_in(text)),
        dates=list(dates_in(text)),
        quantities=list(quantities_in(text)),
        entities=list(entities_in(text)),
    )


def extract_claims(text: str | None, *, max_claims: int = 50) -> list[str]:
    """Split an answer into atomic, checkable claims (sentences/bullets).

    Handles:
    - Sentence splitting
    - Bullet points
    - Compound claims (split on conjunctions)
    - Numerical claims
    - Dates and quantities
    - Named entities
    - Negated statements
    - Comparative claims
    """
    claims: list[str] = []
    for sent in split_sentences(text):
        toks = tokenize(sent)
        if len(toks) < 3:
            continue
        if sent.lower().strip() in {"ok", "okay", "sure", "thanks", "thank you"}:
            continue

        # Decompose compound claims
        sub_claims = decompose_compound_claim(sent)
        for sub in sub_claims:
            if len(tokenize(sub)) >= 3:
                claims.append(sub.strip())
                if len(claims) >= max_claims:
                    return claims

    return claims


def extract_claims_with_features(text: str | None, *, max_claims: int = 50) -> list[ClaimFeatures]:
    """Extract claims with their linguistic features."""
    claims = extract_claims(text, max_claims=max_claims)
    return [analyze_claim(c) for c in claims]


@dataclass
class Overlap:
    precision: float
    recall: float
    f1: float
    jaccard: float
    shared: set[str] = field(default_factory=set)


def token_overlap(reference: str | None, hypothesis: str | None) -> Overlap:
    """Content-token overlap treating hypothesis as prediction, reference as truth."""
    ref = content_tokens(reference)
    hyp = content_tokens(hypothesis)
    if not ref and not hyp:
        return Overlap(1.0, 1.0, 1.0, 1.0)
    if not ref or not hyp:
        return Overlap(0.0, 0.0, 0.0, 0.0)
    shared = ref & hyp
    precision = len(shared) / len(hyp) if hyp else 0.0
    recall = len(shared) / len(ref) if ref else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    union = ref | hyp
    jaccard = len(shared) / len(union) if union else 0.0
    return Overlap(round(precision, 6), round(recall, 6), round(f1, 6), round(jaccard, 6), shared)


def normalized_exact(text: str | None) -> str:
    t = normalize_text(text).lower()
    t = re.sub(r"[^\w\s.]", " ", t)
    return re.sub(r"\s+", " ", t).strip()

"""Question-aware QA-to-declarative claim conversion, FEVER normalization, and grounding signals."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.evaluation.text import (
    content_tokens,
    dates_in,
    numbers_in,
    quantities_in,
    split_sentences,
    tokenize,
)

_ABSTENTION_RE = re.compile(
    r"\b(?:"
    r"i (?:don'?t|do not) know|"
    r"not enough (?:information|context|evidence|details?)|"
    r"(?:cannot|can'?t|unable to) (?:determine|answer|verify|confirm)|"
    r"insufficient (?:information|context|evidence)|"
    r"(?:no|not) (?:information|evidence|data) (?:available|provided|found)|"
    r"it is unclear|cannot be determined|unknown from the context"
    r")\b",
    re.IGNORECASE,
)

_YES_TOKENS = frozenset({"yes", "yeah", "yep", "true", "correct", "indeed"})
_NO_TOKENS = frozenset({"no", "nope", "false", "incorrect", "neither"})
_YEAR_RE = re.compile(r"^\d{4}$")
_PURE_NUMBER_RE = re.compile(r"^-?\d+(?:[.,]\d+)?(?:\s*%|\s*(?:million|billion|thousand))?$")
_PRONOUN_START_RE = re.compile(r"^(?:it|he|she|they|this|that|these|those)\b", re.IGNORECASE)
_QUESTION_WORD_RE = re.compile(
    r"^(?:who|whom|whose|what|which|where|when|why|how|is|are|was|were|"
    r"do|does|did|can|could|has|have|had|will|would|should)\b",
    re.IGNORECASE,
)
_FINITE_VERB_HINT_RE = re.compile(
    r"\b(?:is|are|was|were|be|been|has|have|had|do|does|did|can|could|will|would|may|might|must|"
    r"started|founded|born|died|directed|wrote|written|played|won|aired|located|based|known|called|"
    r"released|created|invented|discovered|built|contains|includes|originated|starred|named)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class QAClaimConversion:
    original_question: str | None
    original_answer: str
    generated_claim: str
    answer_kind: str  # boolean | year | number | date | quantity | entity_or_phrase | full_sentence
    conversion_type: str
    is_abstention: bool = False
    abstention_reason: str | None = None


def looks_like_question(text: str | None) -> bool:
    if not text or not text.strip():
        return False
    cleaned = text.strip()
    return cleaned.endswith("?") or bool(_QUESTION_WORD_RE.match(cleaned))


def normalize_fever_title(title: str | None) -> str:
    """Decode FEVER Wikipedia title markers (-LRB-, -RRB-, underscores)."""
    if not title:
        return ""
    out = title.replace("_", " ")
    for src, dst in (
        ("-LRB-", "("),
        ("-RRB-", ")"),
        ("-LSB-", "["),
        ("-RSB-", "]"),
        ("-LCB-", "{"),
        ("-RCB-", "}"),
        ("-COLON-", ":"),
    ):
        out = out.replace(src, dst)
    return re.sub(r"\s+", " ", out).strip()


def normalize_fever_sentence(text: str | None) -> str:
    """Normalize Penn Treebank / Wikipedia tokenization artifacts in FEVER sentences."""
    if not text:
        return ""
    out = text
    for src, dst in (
        ("-LRB-", "("),
        ("-RRB-", ")"),
        ("-LSB-", "["),
        ("-RSB-", "]"),
        ("-LCB-", "{"),
        ("-RCB-", "}"),
        ("-COLON-", ":"),
        ("``", '"'),
        ("''", '"'),
        ("--", "—"),
    ):
        out = out.replace(src, dst)
    # Remove spaces before punctuation marks and possessives produced by PTB tokenizer
    out = re.sub(r"\s+([,.;:!?%])", r"\1", out)
    out = re.sub(r"\s+'s\b", "'s", out)
    out = re.sub(r"\(\s+", "(", out)
    out = re.sub(r"\s+\)", ")", out)
    return re.sub(r"\s+", " ", out).strip()


def normalize_fever_evidence(raw_evidence: Any) -> str:
    """Normalize FEVER evidence preserving Wikipedia article title context."""
    if raw_evidence is None:
        return ""
    if isinstance(raw_evidence, str):
        stripped = raw_evidence.strip()
        if not stripped.startswith("["):
            return normalize_fever_sentence(stripped)
        import ast

        try:
            raw_evidence = ast.literal_eval(stripped)
        except Exception:
            return normalize_fever_sentence(stripped)

    if not isinstance(raw_evidence, (list, tuple)):
        return normalize_fever_sentence(str(raw_evidence))

    parts: list[str] = []
    seen: set[str] = set()
    for item in raw_evidence:
        if isinstance(item, (list, tuple)) and len(item) >= 3 and isinstance(item[2], str):
            title = normalize_fever_title(item[0] if isinstance(item[0], str) else "")
            sent = normalize_fever_sentence(item[2])
            if not sent:
                continue
            formatted = f"[{title}] {sent}" if title else sent
            if formatted not in seen:
                seen.add(formatted)
                parts.append(formatted)
        elif isinstance(item, str):
            sent = normalize_fever_sentence(item)
            if sent and sent not in seen:
                seen.add(sent)
                parts.append(sent)
    return " ".join(parts)


def classify_short_answer(answer: str) -> str:
    """Classify concise QA answer format without altering meaning."""
    a = answer.strip()
    lower_clean = re.sub(r"[^\w\s]", "", a).lower().strip()
    if _ABSTENTION_RE.search(a):
        return "abstention"
    if lower_clean in _YES_TOKENS or lower_clean in _NO_TOKENS:
        return "boolean"
    if _YEAR_RE.match(lower_clean):
        return "year"
    if quantities_in(a) and len(tokenize(a)) <= 4:
        return "quantity"
    if dates_in(a) and len(tokenize(a)) <= 5:
        return "date"
    if _PURE_NUMBER_RE.match(a.rstrip(".")):
        return "number"
    toks = tokenize(a)
    if len(toks) >= 8 or (
        a.endswith((".", "!"))
        and len(toks) >= 5
        and bool(_FINITE_VERB_HINT_RE.search(a))
        and not _PRONOUN_START_RE.match(a)
    ):
        return "full_sentence"
    if len(toks) <= 7 and not (_FINITE_VERB_HINT_RE.search(a) and len(toks) >= 5):
        return "entity_or_phrase"
    if _PRONOUN_START_RE.match(a) and len(toks) < 10:
        return "entity_or_phrase"
    return "full_sentence"


def _strip_end_qmark(question: str) -> str:
    return re.sub(r"\s+", " ", question.strip()).rstrip("?.! ").strip()


def _lowercase_initial(text: str) -> str:
    if not text:
        return text
    if len(text) > 1 and text[1].isupper():
        return text
    return text[0].lower() + text[1:]


def _convert_yes_no(question: str, is_yes: bool) -> str | None:
    q = _strip_end_qmark(question)
    m_aux = re.match(
        r"^(Is|Are|Was|Were|Can|Could|Will|Would|Should|Has|Have|Had)\s+(.+)$",
        q,
        re.IGNORECASE,
    )
    if m_aux:
        aux = m_aux.group(1).lower()
        rest = m_aux.group(2).strip()
        # Move copula/auxiliary after first noun-like subject span when possible
        # Clean general declarative form that avoids misplacing auxiliary in long clauses:
        polarity = "" if is_yes else "not "
        return f"It is {'true' if is_yes else 'false'} ({aux} {polarity}) that {rest}."

    m_do = re.match(r"^(Do|Does|Did)\s+(.+)$", q, re.IGNORECASE)
    if m_do:
        verb = m_do.group(1).lower()
        rest = m_do.group(2).strip()
        if is_yes:
            return f"Yes, it is true that {rest} ({verb})."
        return f"No, it is false that {rest} ({verb} not)."
    return None


def _convert_choice_question(q: str, answer: str) -> str | None:
    """Rewrite 'Which <noun> <predicate> A or B?' when answer matches A or B."""
    m = re.match(
        r"^Which\s+([A-Za-z\s]{1,30}?)\s+"
        r"(was|is|were|are|won|started|had|did|has|contains|features?|makes?)\s+"
        r"(.+?),\s*([^,?]+?)\s+or\s+([^?]+)$",
        q,
        re.IGNORECASE,
    )
    if not m:
        m = re.match(
            r"^Which\s+([A-Za-z\s]{1,25}?)\s+(was|is|were|are|won|started|had)\s+"
            r"(.+?)\s+([A-Z][^?]*?)\s+or\s+([A-Z][^?]*)$",
            q,
        )
    if not m:
        return None
    verb_phrase = f"{m.group(2)} {m.group(3)}".strip()
    opt_a, opt_b = m.group(4).strip(), m.group(5).strip()
    ans_l = answer.lower()
    if ans_l in opt_a.lower() or ans_l in opt_b.lower():
        return f"{answer} {verb_phrase}."
    return None


def convert_qa_to_claim(question: str | None, answer: str | None) -> QAClaimConversion:
    """Convert short QA outputs into standalone declarative claims preserving provenance."""
    raw_ans = (answer or "").strip()
    raw_q = question.strip() if question and question.strip() else None

    if not raw_ans:
        return QAClaimConversion(
            original_question=raw_q,
            original_answer="",
            generated_claim="",
            answer_kind="abstention",
            conversion_type="empty_answer",
            is_abstention=True,
            abstention_reason="empty_output",
        )

    kind = classify_short_answer(raw_ans)
    if kind == "abstention":
        return QAClaimConversion(
            original_question=raw_q,
            original_answer=raw_ans,
            generated_claim=raw_ans,
            answer_kind="abstention",
            conversion_type="explicit_abstention",
            is_abstention=True,
            abstention_reason="explicit_uncertainty_expression",
        )

    if kind == "full_sentence" or not raw_q or not looks_like_question(raw_q):
        return QAClaimConversion(
            original_question=raw_q,
            original_answer=raw_ans,
            generated_claim=raw_ans,
            answer_kind=kind,
            conversion_type=(
                "passthrough_sentence" if kind == "full_sentence" else "no_question_anchor"
            ),
        )

    q = _strip_end_qmark(raw_q)
    a_clean = raw_ans.rstrip(". ").strip()

    # 1. Boolean yes/no conversion
    if kind == "boolean":
        is_yes = re.sub(r"[^\w]", "", a_clean.lower()) in _YES_TOKENS
        yn_claim = _convert_yes_no(q, is_yes)
        if yn_claim:
            return QAClaimConversion(
                original_question=raw_q,
                original_answer=raw_ans,
                generated_claim=yn_claim,
                answer_kind=kind,
                conversion_type="boolean_yes" if is_yes else "boolean_no",
            )

    # 2. Choice question conversion ("Which X was ... A or B?")
    choice_claim = _convert_choice_question(q, a_clean)
    if choice_claim:
        return QAClaimConversion(
            original_question=raw_q,
            original_answer=raw_ans,
            generated_claim=choice_claim,
            answer_kind=kind,
            conversion_type="choice_substitution",
        )

    # 3. Embedded/trailing prepositional wh-slot substitution ("... in what year")
    # Match prepositional/trailing wh-clauses before relative pronouns.
    prep_tail_rules = [
        (
            r"\b(?:in|on|during)\s+(?:what|which)\s+(?:year|century|decade|era|date|month)\b",
            f"in {a_clean}",
        ),
        (
            r"\b(?:in|at)\s+(?:what|which)\s+(?:city|country|state|town|village|region|place|location)\b",
            f"in {a_clean}",
        ),
        (r"\b(by|after|for|from|to|with|of|as|into)\s+(?:whom?)$", rf"\1 {a_clean}"),
        (
            r"\b(from|in|at|on|by|for|with|of|to)\s+(?:what|which)\s+[A-Za-z0-9\s,'\"-]{2,40}$",
            rf"\1 {a_clean}",
        ),
        (
            r"\b(?:what|which)\s+(?:year|city|country|nationality|date|name|person|actor|actress|"
            r"director|team|album|film|movie|song|company|chemical|highway|genus|genre)\b",
            a_clean,
        ),
        (r"\bhow many\b", a_clean),
        (r"\bwhich\s+[A-Za-z][A-Za-z0-9\s,'\"-]{2,45}$", a_clean),
        (r"\b(?:who|whom|what)$", a_clean),
    ]
    for pat, repl in prep_tail_rules:
        matches = list(re.finditer(pat, q, flags=re.IGNORECASE))
        if matches:
            m_emb = matches[-1]
            if m_emb.start() > 4:
                rep_text = m_emb.expand(repl) if "\\" in repl else repl
                substituted = (q[: m_emb.start()] + rep_text + q[m_emb.end() :]).strip()
                return QAClaimConversion(
                    original_question=raw_q,
                    original_answer=raw_ans,
                    generated_claim=re.sub(r"\s+", " ", substituted).rstrip("., ") + ".",
                    answer_kind=kind,
                    conversion_type="embedded_wh_slot",
                )

    # 3b. Initial prepositional wh-clause ("In which game was X named MVP?")
    m_init_prep = re.match(
        r"^(In|On|At|During|By|From|For|Under)\s+(?:what|which)\s+"
        r"[^,?]{2,45}?\s+(was|were|is|are|did|does|do)\s+(.+)$",
        q,
        re.IGNORECASE,
    )
    if m_init_prep:
        prep = m_init_prep.group(1)
        aux = m_init_prep.group(2).lower()
        rest = m_init_prep.group(3).strip()
        if aux in {"was", "were", "is", "are"}:
            claim = f"{rest} ({aux}) {prep.lower()} {a_clean}."
        else:
            claim = f"{rest} {prep.lower()} {a_clean}."
        return QAClaimConversion(
            original_question=raw_q,
            original_answer=raw_ans,
            generated_claim=re.sub(r"\s+", " ", claim),
            answer_kind=kind,
            conversion_type="initial_prep_wh",
        )

    # 4. Initial wh-copula inversion: "What nationality was X's wife?" -> "X's wife was American."
    m_cop = re.match(
        r"^(?:What(?:\s+[A-Za-z.]+){0,3}|Which(?:\s+[A-Za-z.]+){1,3}|Who)\s+"
        r"(is|was|are|were)\s+(.+)$",
        q,
        re.IGNORECASE,
    )
    if m_cop:
        cop, subj = m_cop.group(1).lower(), m_cop.group(2).strip()
        if not re.search(r"\b(?:in|on|at|by|for|of|with|from|to)$", subj, re.IGNORECASE):
            claim = f"{subj} {cop} {a_clean}."
            return QAClaimConversion(
                original_question=raw_q,
                original_answer=raw_ans,
                generated_claim=re.sub(r"\s+", " ", claim),
                answer_kind=kind,
                conversion_type="initial_wh_copula",
            )
        claim = f"{subj} {a_clean}."
        return QAClaimConversion(
            original_question=raw_q,
            original_answer=raw_ans,
            generated_claim=re.sub(r"\s+", " ", claim),
            answer_kind=kind,
            conversion_type="initial_wh_dangling_prep",
        )

    # 5. Subject wh-verb ("Who wrote Hamlet?" / "What U.S Highway gives access to ...?")
    m_subj = re.match(
        r"^(?:Who|Which(?:\s+[A-Za-z.]+){1,3}|What(?:\s+[A-Za-z.]+){1,3})\s+(.+)$",
        q,
        re.IGNORECASE,
    )
    if m_subj and not re.match(r"^(?:did|does|do)\b", m_subj.group(1), re.IGNORECASE):
        predicate = m_subj.group(1).strip()
        # Strip trailing alternative clause "A or B" if answer matches one
        predicate = re.sub(
            rf",\s*{re.escape(a_clean)}\s+or\s+.+$",
            "",
            predicate,
            flags=re.IGNORECASE,
        ).strip()
        claim = f"{a_clean} {_lowercase_initial(predicate)}."
        return QAClaimConversion(
            original_question=raw_q,
            original_answer=raw_ans,
            generated_claim=re.sub(r"\s+", " ", claim),
            answer_kind=kind,
            conversion_type="subject_wh_verb",
        )

    # 6. Initial Where/When with did/was: strip question framing conservatively
    m_loc_time = re.match(r"^(Where|When)\s+(?:did|does|do)\s+(.+)$", q, re.IGNORECASE)
    if m_loc_time:
        clause = m_loc_time.group(2).strip()
        prep = (
            "in"
            if (kind in {"year", "entity_or_phrase", "number"} and not dates_in(a_clean))
            else "on"
        )
        return QAClaimConversion(
            original_question=raw_q,
            original_answer=raw_ans,
            generated_claim=f"{clause} {prep} {a_clean}.",
            answer_kind=kind,
            conversion_type="where_when_did",
        )

    # 7. Conservative semantic proposition without altering entities
    return QAClaimConversion(
        original_question=raw_q,
        original_answer=raw_ans,
        generated_claim=f"{q} The answer is {a_clean}.",
        answer_kind=kind,
        conversion_type="qa_proposition_fallback",
    )


def build_evidence_windows(
    evidence_chunks: list[str], *, max_window_chars: int = 1200
) -> tuple[list[str], list[str]]:
    """Split evidence into single sentences and 2-sentence windows for multi-hop QA."""
    single_sentences: list[str] = []
    for chunk in evidence_chunks:
        sents = split_sentences(chunk)
        single_sentences.extend(sents or ([chunk] if chunk and chunk.strip() else []))
    single_sentences = [s.strip() for s in single_sentences if s and s.strip()]

    windows: list[str] = []
    for i in range(len(single_sentences) - 1):
        pair = f"{single_sentences[i]} {single_sentences[i + 1]}"
        if len(pair) <= max_window_chars:
            windows.append(pair)
    if len(single_sentences) >= 3:
        joined = " ".join(single_sentences)
        if len(joined) <= max_window_chars and joined not in windows:
            windows.append(joined)
    return single_sentences, windows


def factual_anchor_alignment(
    answer: str,
    evidence_text: str,
    *,
    question: str | None = None,
) -> dict[str, Any]:
    """Compute factual anchor consistency signals (numbers, dates, entity presence)."""
    ans_nums = numbers_in(answer)
    ev_nums = numbers_in(evidence_text)
    num_match = None if not ans_nums else ans_nums.issubset(ev_nums)

    ans_toks = content_tokens(answer, stemmed=True)
    ev_toks = content_tokens(evidence_text, stemmed=True)
    # Also check unstemmed substring for exact proper names, acronyms, and highway codes ("US 60")
    ans_norm = re.sub(r"\s+", " ", answer.lower()).strip(" .")
    ev_norm = re.sub(r"\s+", " ", evidence_text.lower())
    exact_phrase_in_ev = bool(ans_norm) and (ans_norm in ev_norm)

    token_recall_in_ev = (len(ans_toks & ev_toks) / len(ans_toks)) if ans_toks else 0.0
    kind = classify_short_answer(answer)

    q_toks = content_tokens(question or "", stemmed=True)
    q_ev_overlap = (len(q_toks & ev_toks) / len(q_toks)) if q_toks else 0.0

    return {
        "answer_kind": kind,
        "exact_phrase_in_evidence": exact_phrase_in_ev,
        "number_subset_match": num_match,
        "token_recall_in_evidence": round(token_recall_in_ev, 4),
        "question_evidence_overlap": round(q_ev_overlap, 4),
    }

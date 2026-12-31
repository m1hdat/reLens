"""Grounded answers: retrieve, let a generator draft, then verify the draft in code.

The generator is never trusted. A claim survives only if its quote occurs word for word in
the review it cites and every number it states is in the evidence. The same checks run for
Claude and for the offline generator, so CI covers them without an API key.
"""
import re
from itertools import zip_longest
from typing import Protocol

from pydantic import BaseModel, Field

from relens.data import ASPECTS, SENTIMENTS
from relens.privacy import redact
from relens.text import normalize, strip_accents

ASPECT_NAMES = {"BATTERY": "pin", "CAMERA": "camera", "DESIGN": "thiết kế", "FEATURES": "tính năng", "GENERAL": "tổng quan",
                "PERFORMANCE": "hiệu năng", "PRICE": "giá", "SCREEN": "màn hình", "SER&ACC": "dịch vụ và phụ kiện",
                "STORAGE": "bộ nhớ"}
MIN_QUOTE = 6
RANKED = 3            # aspects quoted when the question asks what is praised or criticised most
ASKS_FOR = {"Positive": re.compile(r"\b(?:khen|uu diem|diem manh)\b"),
            "Negative": re.compile(r"\b(?:che|phan nan|nhuoc diem|diem yeu|khuyet diem|han che)\b")}
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


class Claim(BaseModel):
    statement: str = Field(description="One finding, in the language of the question.")
    review: str = Field(description="The key of the review that supports it, such as R3.")
    quote: str = Field(description="Words copied exactly from that review.")


class Draft(BaseModel):
    enough_evidence: bool
    summary: str = Field(description="Two or three sentences that answer the question.")
    claims: list[Claim]


class GenerationError(RuntimeError):
    """The generator gave no usable draft; the reason is safe to show."""


class Generator(Protocol):
    name: str

    def draft(self, question: str, evidence: list, statistics: dict) -> tuple[Draft, dict]: ...


def numbers(text):
    return {n.replace(",", ".").removesuffix(".0") for n in NUMBER.findall(text)}


def statistic_numbers(statistics):
    found = set()
    for row in statistics["aspects"]:
        values = [row["reviews_mentioning"], row["reviews_total"], *row["counts"].values(), *row["percent"].values()]
        for value in values:
            if value is not None:
                found |= {str(value).removesuffix(".0"), str(round(value))}
    return found


def verify(draft, evidence, statistics):
    """Split a draft into supported claims and rejected ones, with the reason."""
    by_key = {e["key"]: e for e in evidence}
    known = statistic_numbers(statistics)
    accepted, rejected = [], []
    for claim in draft.claims:
        source = by_key.get(claim.review.strip("[] "))
        quote = normalize(claim.quote)
        if source is None:
            reason = "unknown_review"
        elif len(quote) < MIN_QUOTE or quote not in normalize(source["text"]):
            reason = "quote_not_in_review"
        elif numbers(claim.statement) - numbers(source["text"]) - known:
            reason = "unsupported_number"
        else:
            accepted.append({"statement": claim.statement, "quote": claim.quote, "review_id": source["review_id"],
                             "aspect": source["aspect"], "sentiment": source["sentiment"]})
            continue
        rejected.append({"review": claim.review, "reason": reason})
    cited = " ".join(a["quote"] for a in accepted)
    summary_ok = not numbers(draft.summary) - numbers(cited) - known
    return accepted, rejected, summary_ok


class ExtractiveGenerator:
    """No language model: statistics in a template plus the clause that mentions the aspect."""
    name = "extractive"

    def draft(self, question, evidence, statistics):
        claims = [Claim(statement=e["clause"], review=e["key"], quote=e["clause"])
                  for e in evidence if len(normalize(e["clause"])) >= MIN_QUOTE]
        parts = [f"{ASPECT_NAMES[r['aspect']].capitalize()}: {r['reviews_mentioning']} review nhắc tới, "
                 f"{r['percent']['Positive']}% khen, {r['percent']['Negative']}% chê, {r['percent']['Neutral']}% trung tính."
                 for r in statistics["aspects"] if r["reviews_mentioning"]]
        if len(statistics["aspects"]) == len(ASPECTS):        # no aspect in the question: rank them
            parts = [f"{label} nhiều nhất: " + ", ".join(
                f"{ASPECT_NAMES[r['aspect']]} ({r['counts'][side]} review)" for r in most_mentioned(statistics, side)) + "."
                for side, label in [("Negative", "Bị chê"), ("Positive", "Được khen")] if side in sides(question)]
        return Draft(enough_evidence=bool(claims), summary=" ".join(parts) + " (Nhãn do model dự đoán.)", claims=claims), {}


def sides(question):
    """Polarities that the question asks for: complaints, praise, or both when it does not say."""
    asked = [s for s, words in ASKS_FOR.items() if words.search(strip_accents(normalize(question)))]
    return asked if len(asked) == 1 else ["Positive", "Negative"]


def most_mentioned(statistics, side):
    """The specific aspects with the most reviews of one polarity; GENERAL names no part of the phone."""
    rows = [r for r in statistics["aspects"] if r["aspect"] != "GENERAL"]
    return sorted(rows, key=lambda r: -r["counts"][side])[:RANKED]


def collect_evidence(index, question, k):
    """Search once per polarity, so that praise cannot hide complaints.

    'What do people complain about?' names no aspect. Searching for its words finds reviews that
    say 'nothing to complain about', so take the aspects with the most complaints instead.
    """
    first = index.search(question, k)
    aspects, stated = first["filter"]["aspects"], first["filter"]["sentiment"]
    wanted = [stated] if stated else sides(question)
    searches = []
    if aspects:
        searches = [(aspects, side) for side in wanted]
    elif len(wanted) == 1:
        searches = [([r["aspect"]], wanted[0]) for r in most_mentioned(index.statistics(), wanted[0])]
    found = [[(h, among) for h in index.search(question, -(-k // len(searches)), aspects=among, sentiment=side)["hits"]]
             for among, side in searches]
    hits = [pair for group in zip_longest(*found) for pair in group if pair][:k]
    hits = hits or [(h, aspects or ["GENERAL"]) for h in first["hits"]]
    out = index.model.predict([h["text"] for h, _ in hits]) if hits else None
    evidence, seen = [], set()
    for i, (hit, among) in enumerate(hits):
        if hit["review_id"] in seen:
            continue
        seen.add(hit["review_id"])
        # The clause and polarity shown belong to the most probable aspect that was searched for.
        column = max((ASPECTS.index(a) for a in among), key=lambda c: out["probability"][i, c])
        polarity = int(out["sentiment"][i, column])
        clause = out["clauses"][out["best_clause"][i, column]] if out["clauses"] else hit["text"]
        evidence.append({"key": f"R{len(evidence) + 1}", "review_id": hit["review_id"], "text": redact(hit["text"]),
                         "clause": redact(clause), "aspect": ASPECTS[column],
                         "sentiment": SENTIMENTS[polarity] if polarity >= 0 else None})
    return first, evidence


def ask(index, question, generator=None, k=8):
    """Answer from reviews, or say that the reviews do not answer the question."""
    fallback = ExtractiveGenerator()
    generator = generator or fallback
    search, evidence = collect_evidence(index, question, k)
    aspects = search["filter"]["aspects"]
    result = {"question": question, "status": "out_of_scope", "summary": None, "claims": [], "rejected_claims": [],
              "aspects": aspects, "statistics": None, "generator": None, "fallback_reason": None, "usage": {},
              "index_id": index.index_id}
    if not search["in_scope"] or not evidence:
        return result
    statistics = index.statistics(aspects)       # every aspect when the question names none
    try:
        draft, usage = generator.draft(question, evidence, statistics)
        name = generator.name
    except GenerationError as exc:
        draft, usage = fallback.draft(question, evidence, statistics)
        name, result["fallback_reason"] = fallback.name, str(exc)
    accepted, rejected, summary_ok = verify(draft, evidence, statistics)
    answered = draft.enough_evidence and bool(accepted)
    summary = draft.summary if summary_ok else " ".join(a["statement"] for a in accepted)
    result.update(status="answered" if answered else "insufficient_evidence", summary=summary if answered else None,
                  claims=accepted if answered else [], rejected_claims=rejected, statistics=statistics,
                  generator=name, usage=usage)
    return result

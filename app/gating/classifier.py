"""Rule-based document classification with evidence.

Decision procedure (all numbers in config.py):
  1. Score every type with rules.py (points = weight x distinct hits).
  2. best < min_type_score            -> "unknown" (not enough signal)
  3. runner-up >= min_type_score and
     runner-up >= ambiguity_ratio x best -> "unknown", is_ambiguous=True
  4. otherwise                        -> the best type

Confidence (0..1) = strength x (0.5 + 0.5 x separation)
  strength   = min(best / strong_score, 1)   how much evidence there is
  separation = (best - runner_up) / best     how clearly it beats the rest
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.gating.config import GatingConfig
from app.gating.rules import RULES, Rule
from app.gating.schemas import KNOWN_TYPES, Evidence, TypeScore
from app.gating.text_utils import head_lines, make_evidence, text_pages
from app.parser.schemas import ParsedDocument


@dataclass
class Classification:
    document_type: str
    confidence: float
    label: str
    best_score: float
    is_ambiguous: bool
    candidates: list[TypeScore] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    explanation: str = ""


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


def _apply_rule(rule: Rule, doc: ParsedDocument, cfg: GatingConfig) -> tuple[float, list[Evidence]]:
    pages = text_pages(doc, cfg.classify_max_pages)
    if not pages:
        return 0.0, []
    seen: set[str] = set()
    evidence: list[Evidence] = []
    targets = [pages[0]] if rule.scope == "title" else pages
    for page in targets:
        endpos = len(head_lines(page, cfg.title_lines)) if rule.scope == "title" else len(page.text)
        for m in rule.pattern.finditer(page.text, 0, endpos):
            if rule.exclude is not None and rule.exclude.search(m.group(0)):
                continue
            key = _norm(m.group(0))
            if not key or key in seen:
                continue
            seen.add(key)
            if len(evidence) < cfg.max_evidence_per_rule:
                evidence.append(make_evidence(page, m, rule.id, rule.description, weight=rule.weight))
            if len(seen) >= rule.max_hits:
                break
        if len(seen) >= rule.max_hits:
            break
    return rule.weight * len(seen), evidence


def score_types(doc: ParsedDocument, cfg: GatingConfig) -> list[TypeScore]:
    scores = {t: TypeScore(document_type=t, score=0.0) for t in KNOWN_TYPES}
    for rule in RULES:
        points, ev = _apply_rule(rule, doc, cfg)
        if points:
            scores[rule.doc_type].score += points
            scores[rule.doc_type].evidence.extend(ev)
    ranked = sorted(scores.values(), key=lambda s: (-s.score, KNOWN_TYPES.index(s.document_type)))
    return [s for s in ranked if s.score > 0]


def classify(doc: ParsedDocument, cfg: GatingConfig) -> Classification:
    candidates = score_types(doc, cfg)
    if not candidates:
        return Classification("unknown", 0.0, "none", 0.0, False, [], [],
                              "No classification rule matched any text in the document.")

    best = candidates[0]
    runner = candidates[1] if len(candidates) > 1 else None
    runner_score = runner.score if runner else 0.0

    if best.score < cfg.min_type_score:
        return Classification(
            "unknown", 0.0, "none", best.score, False, candidates, [],
            f"Best candidate '{best.document_type}' scored {best.score:g} points, below the "
            f"minimum of {cfg.min_type_score:g}; not enough evidence to classify.",
        )

    if runner and runner_score >= cfg.min_type_score and runner_score >= cfg.ambiguity_ratio * best.score:
        return Classification(
            "unknown", 0.0, "low", best.score, True, candidates,
            best.evidence + runner.evidence,
            f"Ambiguous: '{best.document_type}' scored {best.score:g} and '{runner.document_type}' "
            f"scored {runner_score:g} (>= {cfg.ambiguity_ratio:.0%} of the best). "
            f"Not choosing between them; manual review needed.",
        )

    strength = min(best.score / cfg.strong_score, 1.0)
    separation = (best.score - runner_score) / best.score
    confidence = round(strength * (0.5 + 0.5 * separation), 3)
    label = ("high" if confidence >= cfg.high_confidence
             else "medium" if confidence >= cfg.medium_confidence else "low")

    rule_names = ", ".join(dict.fromkeys(e.rule_id.split(".", 1)[1] for e in best.evidence))
    runner_txt = (f"runner-up '{runner.document_type}' {runner_score:g} points"
                  if runner else "no other type matched")
    explanation = (
        f"'{best.document_type}' scored {best.score:g} points ({rule_names}); {runner_txt}. "
        f"Confidence {confidence:.2f} = strength {strength:.2f} x (0.5 + 0.5 x separation {separation:.2f})."
    )
    return Classification(best.document_type, confidence, label, best.score, False,
                          candidates, list(best.evidence), explanation)

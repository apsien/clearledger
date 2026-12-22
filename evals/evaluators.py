"""Citation-faithfulness evaluators (deterministic $0 baseline + optional Gateway LLM judge)."""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from clearledger_core.gateway_client import (
    ChatMessage,
    ChatRequest,
    GatewayClient,
    GatewayTraceMetadata,
)

_DOLLAR_RE = re.compile(r"\$[0-9,]+(?:\.[0-9]{2})?")
_GL_RE = re.compile(r"\bGL\s+([0-9]{4}(?:-[A-Z]+)?)\b", re.I)
_SECTION_RE = re.compile(
    r"\b((?:Section|Schedule)\s+[A-Za-z0-9]+(?:\.[0-9]+)?(?:\([a-z]\))?)\b", re.I
)
_VERSION_RE = re.compile(r"\bv([0-9]+(?:\.[0-9]+)?)\b", re.I)


class CitationFaithfulnessResult(BaseModel):
    """Structured verdict assessing whether a rationale is grounded in its cited clauses."""

    model_config = ConfigDict(frozen=True)

    faithful: bool
    score: float
    unsupported_claims: list[str] = Field(default_factory=list)
    mode: Literal["deterministic", "llm_judge"] = "deterministic"


def _normalize_money(token: str) -> str:
    cleaned = token.replace(",", "")
    if "." not in cleaned:
        return f"{cleaned}.00"
    return cleaned


def evaluate_citation_faithfulness(
    rationale: str,
    cited_clauses: list[dict[str, str]],
) -> CitationFaithfulnessResult:
    """Deterministically verify that all cited dollar caps, GLs, sections, and versions exist."""
    if not rationale.strip() or not cited_clauses:
        return CitationFaithfulnessResult(
            faithful=False,
            score=0.0,
            unsupported_claims=["Missing rationale or cited_clauses."],
            mode="deterministic",
        )

    corpus_text = " ".join(
        f"{c.get('section_ref', '')} v{c.get('version', '')} {c.get('content', '')}"
        for c in cited_clauses
    )
    corpus_lower = corpus_text.lower()
    corpus_dollars = {_normalize_money(m) for m in _DOLLAR_RE.findall(corpus_text)}
    corpus_versions = {str(c.get("version", "")).lower() for c in cited_clauses if c.get("version")}

    unsupported: list[str] = []
    checks = 0

    for raw_amt in _DOLLAR_RE.findall(rationale):
        checks += 1
        norm = _normalize_money(raw_amt)
        if norm not in corpus_dollars and raw_amt not in corpus_text:
            unsupported.append(f"Unsupported dollar figure: {raw_amt}")

    for gl_code in _GL_RE.findall(rationale):
        checks += 1
        if gl_code.lower() not in corpus_lower:
            unsupported.append(f"Unsupported GL account: GL {gl_code}")

    for section in _SECTION_RE.findall(rationale):
        checks += 1
        if section.lower() not in corpus_lower:
            unsupported.append(f"Unsupported section reference: {section}")

    for ver in _VERSION_RE.findall(rationale):
        checks += 1
        if ver.lower() not in corpus_versions and f"v{ver.lower()}" not in corpus_lower:
            unsupported.append(f"Unsupported policy version: v{ver}")

    if checks == 0:
        # Require meaningful token overlap if rationale made no explicit structured claims
        r_tokens = set(re.findall(r"[a-z0-9]{4,}", rationale.lower()))
        c_tokens = set(re.findall(r"[a-z0-9]{4,}", corpus_lower))
        overlap = len(r_tokens & c_tokens) / max(1, len(r_tokens))
        return CitationFaithfulnessResult(
            faithful=(overlap >= 0.4),
            score=round(overlap, 4),
            unsupported_claims=[] if overlap >= 0.4 else ["Low lexical grounding against clauses."],
            mode="deterministic",
        )

    score = round(max(0.0, (checks - len(unsupported)) / checks), 4)
    return CitationFaithfulnessResult(
        faithful=(len(unsupported) == 0),
        score=score,
        unsupported_claims=unsupported,
        mode="deterministic",
    )


async def evaluate_citation_faithfulness_with_judge(
    rationale: str,
    cited_clauses: list[dict[str, str]],
    *,
    gateway_client: GatewayClient | None = None,
) -> CitationFaithfulnessResult:
    """Run deterministic grounding check first, then optional Gateway LLM-as-a-judge."""
    det = evaluate_citation_faithfulness(rationale, cited_clauses)
    if gateway_client is None or not det.faithful:
        return det

    prompt = (
        'Return strict JSON: {"faithful": true|false, "reason": "..."}.\n'
        f"Rationale: {rationale}\n"
        f"Cited Clauses: {json.dumps(cited_clauses)}"
    )
    resp = await gateway_client.chat(
        ChatRequest(
            tier="fast",
            system=(
                "You are an audit citation verifier. Mark faithful=false if the rationale "
                "claims any number, GL code, or rule not supported by the cited clauses."
            ),
            messages=[ChatMessage(role="user", content=prompt)],
            max_tokens=160,
            metadata=GatewayTraceMetadata(step_name="eval_citation_judge"),
        )
    )
    try:
        parsed = json.loads(resp.text)
        judge_faithful = bool(parsed.get("faithful", det.faithful))
        reason = str(parsed.get("reason", ""))
        return CitationFaithfulnessResult(
            faithful=(det.faithful and judge_faithful),
            score=1.0 if (det.faithful and judge_faithful) else 0.0,
            unsupported_claims=[] if judge_faithful else [reason or "Rejected by LLM judge."],
            mode="llm_judge",
        )
    except (ValueError, TypeError):
        return det

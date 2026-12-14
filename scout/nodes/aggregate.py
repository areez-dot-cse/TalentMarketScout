"""aggregate: merge batch results, canonicalise skill names across batches, compute all stats."""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

from langchain_core.messages import HumanMessage, SystemMessage

from scout import llm
from scout.analytics import compute_stats
from scout.config import COUNTRY_CURRENCY
from scout.prompts import CANONICALISE_SYSTEM
from scout.schemas import SkillGroups
from scout.state import ScoutState

MAX_SKILLS_TO_MERGE = 300


def _tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9+#]+", name.lower()) if t]


def same_skill(variant: str, canonical: str) -> bool:
    """Is `variant` plausibly another name for `canonical`, not just something in the same category?

    Seen live: the model put hundreds of skills (Python, AWS, React...) under "Software Development".
    """
    a, b = "".join(_tokens(variant)), "".join(_tokens(canonical))
    if not a or not b:
        return False
    if a == b:  # Node.js / nodejs
        return True
    if SequenceMatcher(None, a, b).ratio() >= 0.8:  # Postgres / PostgreSQL
        return True
    short, long_ = sorted((_tokens(variant), _tokens(canonical)), key=len)
    if set(short) <= set(long_) and any(len(t) >= 3 for t in short):  # Excel / Microsoft Excel
        return True
    initials = "".join(t[0] for t in long_)
    acronym = "".join(short)
    # GCP / Google Cloud Platform; LLMs / Large Language Models
    return len(long_) >= 2 and initials.rstrip("s") == acronym.rstrip("s")


def build_skill_map(raw_skills: list[str]) -> tuple[dict[str, str], str | None]:
    """lowercased variant -> canonical name. Falls back to case-insensitive merging."""
    skill_map: dict[str, str] = {}
    error = None
    rejected = 0
    if len(raw_skills) > 1:
        try:
            groups = llm.structured_call(
                SkillGroups,
                [SystemMessage(content=CANONICALISE_SYSTEM), HumanMessage(content="\n".join(raw_skills))],
                effort="low",
            )
            for g in groups.groups:
                canonical = g.canonical.strip()
                for variant in g.variants + [canonical]:
                    if not variant.strip():
                        continue
                    if same_skill(variant, canonical):
                        skill_map[variant.strip().lower()] = canonical
                    else:
                        rejected += 1
        except (llm.LLMUnavailable, llm.StructuredOutputError) as exc:
            error = f"aggregate: skill merging failed ({str(exc)[:120]}); merged by spelling only"
    for s in raw_skills:
        skill_map.setdefault(s.lower(), s)
    if rejected and not error:
        error = f"aggregate: rejected {rejected} skill merge(s) that grouped different skills under one name"
    return skill_map, error


def aggregate(state: ScoutState) -> dict:
    rows = state.get("batch_results", [])
    analyses = {r["id"]: r for r in rows}
    plan = state["plan"]
    request = state["request"]

    counts = Counter(s.strip() for r in rows for s in r.get("skills", []) if s.strip())
    raw_skills = [s for s, _ in counts.most_common(MAX_SKILLS_TO_MERGE)]
    skill_map, error = build_skill_map(raw_skills)

    stats = compute_stats(
        postings=state["postings"],
        analyses=analyses,
        request=request,
        currency=COUNTRY_CURRENCY[plan.country],
        levels_allowed=set(plan.allowed_levels),
        skill_map=skill_map,
        source_total=state.get("source_total"),
    )

    assumptions = []
    salary = stats.salary
    if salary:
        how = {"hourly": "2,080 working hours a year", "daily": "260 working days a year",
               "weekly": "52 weeks a year", "monthly": "12 months a year"}
        for kind, count in sorted(salary.conversions.items()):
            assumptions.append(f"{count} {kind} salaries were turned into yearly pay ({how.get(kind, kind)})")
        if salary.period_inferred:
            assumptions.append(f"{salary.period_inferred} salaries did not say per hour, month or year, "
                               f"so we judged from the amount")
        if salary.n_unusable:
            assumptions.append(f"{salary.n_unusable} ads gave a salary we could not use (unclear, or in another "
                               f"currency), so they count as not listing one")
    if stats.unspecified_level:
        assumptions.append(
            f"{stats.unspecified_level} ads did not say the level and were kept; "
            f"{stats.excluded_other_level} ads for other levels were left out"
        )

    distinct = len(set(skill_map.values()))
    return {
        "stats": stats,
        "assumptions": assumptions,
        "errors": [error] if error else [],
        "progress": [f"Working out the numbers from the {stats.postings_analysed} ads that fit."],
        "notes": [
            f"aggregate: kept {stats.postings_analysed} of {stats.postings_fetched} postings "
            f"({stats.excluded_other_level} other level, {stats.excluded_irrelevant} off-role excluded); "
            f"{len(raw_skills)} skill names merged into {distinct}"
        ],
    }

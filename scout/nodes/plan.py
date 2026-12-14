"""plan_search: turn the clarified request into a concrete search plan."""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage

from scout import llm
from scout.analytics import allowed_levels
from scout.config import COUNTRY_CURRENCY, COUNTRY_NAMES, settings
from scout.prompts import PLAN_SYSTEM, PLAN_USER
from scout.schemas import SearchPlan, SearchPlanDraft
from scout.state import ScoutState

# Words that mark a conflicting level, always excluded from the search for that level.
LEVEL_EXCLUDES = {
    "intern": ["senior", "lead", "principal", "manager"],
    "junior": ["senior", "lead", "principal", "manager"],
    "mid": ["intern", "internship", "trainee"],
    "senior": ["intern", "internship", "trainee", "junior", "graduate", "fresher"],
    "lead": ["intern", "internship", "trainee", "junior", "graduate", "fresher"],
}


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for item in items:
        key = item.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(item.strip())
    return out


def plan_search(state: ScoutState) -> dict:
    req = state["request"].model_copy()
    assumptions: list[str] = []
    errors: list[str] = []

    if not req.seniority:
        req.seniority = "any"
        assumptions.append("The experience level stayed unclear, so ads at every level were included")
    level = req.seniority
    country = req.country_code or "us"
    local_currency = COUNTRY_CURRENCY[country]
    if not req.currency:
        req.currency = local_currency
        assumptions.append(f"Pay is shown in {local_currency}, the local currency")
    if req.work_mode == "any":
        assumptions.append("You did not say remote, hybrid or office, so all of them were included")
    if req.employment_type == "any":
        assumptions.append("You did not say permanent or contract, so both were included")
    if not req.location_area:
        assumptions.append(f"No city was given, so all of {COUNTRY_NAMES[country]} was searched")

    where = req.location_area or ""
    base_title = req.role if level == "any" else f"{level.capitalize()} {req.role}"
    try:
        draft = llm.structured_call(
            SearchPlanDraft,
            [
                SystemMessage(content=PLAN_SYSTEM),
                HumanMessage(
                    content=PLAN_USER.format(
                        role=req.role,
                        level=level,
                        where=where or "anywhere",
                        country_name=COUNTRY_NAMES[country],
                        skills=", ".join(req.must_have_skills) or "none given",
                    )
                ),
            ],
            effort="low",
        )
        titles = _unique([base_title] + draft.title_variants)[:4]
        excludes = draft.exclude_terms
        rationale = draft.rationale
    except (llm.LLMUnavailable, llm.StructuredOutputError) as exc:
        titles, excludes, rationale = [base_title], [], "Fallback plan: the model could not draft title variants"
        errors.append(f"plan_search: {exc}")

    plan = SearchPlan(
        title_variants=titles,
        country=country,
        where=where,
        max_days_old=30,
        target_postings=min(150, settings.max_postings),
        exclude_terms=_unique(LEVEL_EXCLUDES.get(level, []) + excludes)[:8],
        employment_type=req.employment_type,
        allowed_levels=sorted(allowed_levels(level)),
        rationale=rationale,
    )
    summary = (
        f"Plan: titles {plan.title_variants} in {where or 'whole country'} ({country}), "
        f"last {plan.max_days_old} days, excluding {plan.exclude_terms or 'nothing'}"
    )
    plain = (f"Searched for {', '.join(plan.title_variants)} in {where or COUNTRY_NAMES[country]}, "
             f"ads from the last {plan.max_days_old} days")
    return {
        "request": req,
        "plan": plan,
        "plan_history": [plain],
        "fetch_attempts": 0,
        "api_calls": 0,
        "postings": [],
        "batch_cursor": 0,
        "batches_done": 0,
        "assumptions": assumptions,
        "errors": errors,
        "notes": [f"plan_search: {summary}"],
        "progress": [f"Planned the search: {len(plan.title_variants)} job titles, ads from the last "
                     f"{plan.max_days_old} days."],
    }

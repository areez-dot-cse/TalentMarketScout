"""broaden_search: a fixed, explainable ladder used when too few postings came back."""

from __future__ import annotations

from scout.analytics import allowed_levels
from scout.config import COUNTRY_NAMES
from scout.nodes.plan import LEVEL_EXCLUDES
from scout.state import ScoutState


def broaden_search(state: ScoutState) -> dict:
    plan = state["plan"].model_copy(deep=True)
    request = state["request"]
    attempt = state.get("fetch_attempts", 1)
    found = len(state.get("postings", []))
    steps: list[str] = []

    if attempt == 1:
        # Retry 1: same level, wider date window, plus the plain title.
        if plan.max_days_old < 90:
            plan.max_days_old = 90
            steps.append("looked at ads up to 90 days old")
        if request.role and request.role.lower() not in {t.lower() for t in plan.title_variants}:
            plan.title_variants = plan.title_variants[:3] + [request.role]
            steps.append(f"also searched the plain title '{request.role}'")
    else:
        # Retry 2: whole country and adjacent levels. The brief flags both.
        if plan.where:
            steps.append(f"searched all of {COUNTRY_NAMES[plan.country]} instead of only {plan.where}")
            plan.where = ""
        level = request.seniority or "any"
        if level != "any":
            plan.allowed_levels = sorted(allowed_levels(level, include_adjacent=True))
            adjacent = [lv for lv in plan.allowed_levels if lv not in (level, "unspecified")]
            plan.exclude_terms = [t for t in plan.exclude_terms if t not in LEVEL_EXCLUDES.get(level, [])]
            steps.append(f"included the levels just above and below ({', '.join(adjacent)})")
    if not steps:
        steps.append("nothing more to widen, so searched again")

    step_text = "; ".join(steps)
    if attempt == 1:
        progress = "Not enough ads yet, so I am also looking at older ads (up to 90 days)."
    else:
        progress = f"Still not enough, so I am searching all of {COUNTRY_NAMES[plan.country]}" + (
            " and the experience levels just above and below." if any("above and below" in s for s in steps)
            else ".")
    return {
        "plan": plan,
        "plan_history": [f"Widened the search: {step_text}"],
        "assumptions": [f"Only {found} matching ads were found at first, so the search was widened: {step_text}"],
        "notes": [f"broaden_search: {found} < minimum, retry {attempt} of 2: {step_text}"],
        "progress": [progress],
    }

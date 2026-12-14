"""review_plan: pause (interrupt #2) so the user can approve or edit the search plan."""

from __future__ import annotations

from typing import Any

from langgraph.types import interrupt
from pydantic import ValidationError

from scout.config import job_countries
from scout.schemas import SearchPlan
from scout.state import ScoutState

EDITABLE = ("title_variants", "where", "max_days_old", "exclude_terms", "country")


def _as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    return [str(v).strip() for v in value or [] if str(v).strip()]


def _show(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(map(str, value)) or "none"
    return str(value) or "whole country"


def review_plan(state: ScoutState) -> dict:
    if not state.get("review_plan", False):
        return {"notes": ["review_plan: skipped (auto mode)"], "progress": ["Starting the search."]}

    plan = state["plan"]
    decision = interrupt({
        "type": "plan_review",
        "plan": plan.model_dump(include=set(EDITABLE) | {"target_postings"}),
        "countries": sorted(job_countries()),
    })

    edits = decision.get("plan") if isinstance(decision, dict) else None
    if not edits:
        return {"notes": ["review_plan: approved by the user"], "plan_history": ["You approved the plan"],
                "progress": ["You approved the plan. Starting the search."]}

    changes = {k: v for k, v in edits.items() if k in EDITABLE}
    for key in ("title_variants", "exclude_terms"):
        if key in changes:
            changes[key] = _as_list(changes[key])
    try:
        edited = SearchPlan(**{**plan.model_dump(), **changes})
        if edited.country not in job_countries() or not edited.title_variants:
            raise ValueError("unsupported country or no titles")
    except (ValidationError, ValueError) as exc:
        return {
            "notes": ["review_plan: the edit was invalid, kept the original plan"],
            "progress": ["Your change could not be used, so I kept the original plan."],
            "errors": [f"review_plan: invalid edit ignored ({str(exc)[:120]})"],
        }

    diff = ", ".join(f"{k} → {getattr(edited, k)}" for k in changes if getattr(edited, k) != getattr(plan, k))
    summary = f"User edited the plan: {diff or 'no effective change'}"
    labels = {"title_variants": "job titles", "where": "location", "max_days_old": "ad age limit (days)",
              "exclude_terms": "words to leave out", "country": "country"}
    plain = "; ".join(f"{labels[k]} set to {_show(getattr(edited, k))}" for k in changes
                      if getattr(edited, k) != getattr(plan, k)) or "no real change"
    return {"plan": edited, "plan_history": [f"You changed the plan: {plain}"], "notes": [f"review_plan: {summary}"],
            "progress": ["Updated the plan with your changes. Starting the search."]}

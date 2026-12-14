"""fetch_postings: the model decides how to call the search_jobs tool; this node runs the calls.

Raw postings go into graph state and never back into the model's context, which keeps
token use flat however many ads come back.
"""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage

from scout import llm
from scout.analytics import dedupe, title_matches
from scout.config import settings
from scout.prompts import FETCH_SYSTEM, FETCH_USER
from scout.schemas import Posting
from scout.state import ScoutState
from scout.tools.jooble import JobsAPIError, search_jobs


def fetch_postings(state: ScoutState) -> dict:
    plan = state["plan"]
    request = state["request"]
    attempt = state.get("fetch_attempts", 0) + 1
    max_calls = settings.max_api_calls_per_attempt
    errors: list[str] = []

    calls: list[dict] = []
    try:
        message = llm.tool_call(
            [search_jobs],
            [
                SystemMessage(content=FETCH_SYSTEM.format(max_calls=max_calls)),
                HumanMessage(
                    content=FETCH_USER.format(
                        titles=plan.title_variants,
                        country=plan.country,
                        where=plan.where or "(whole country)",
                        days=plan.max_days_old,
                        exclude=" ".join(plan.exclude_terms) or "(none)",
                        employment=plan.employment_type,
                        target=plan.target_postings,
                    )
                ),
            ],
        )
        calls = [c["args"] for c in message.tool_calls if c["name"] == "search_jobs"]
    except llm.LLMUnavailable as exc:
        errors.append(f"fetch #{attempt}: {exc}")

    decided_by = "model"
    if not calls:
        decided_by = "plan (model made no tool calls)"
        calls = [{"what": t} for t in plan.title_variants]
    else:
        # The approved plan is a promise to the user: search any title the model skipped.
        searched = {str(c.get("what", "")).strip().lower() for c in calls}
        skipped = [t for t in plan.title_variants if t.strip().lower() not in searched]
        if skipped:
            decided_by = f"model (+{len(skipped)} plan title(s) it skipped)"
            calls += [{"what": t} for t in skipped]

    new: list[Posting] = []
    source_total = state.get("source_total")
    executed = filtered = 0
    for args in calls[:max_calls]:
        # The approved plan fixes the market; the model chooses keywords, pages and exclusions.
        args = {
            "what": str(args.get("what") or plan.title_variants[0]),
            "page": int(args.get("page") or 1),
            "what_exclude": str(args.get("what_exclude") or " ".join(plan.exclude_terms)),
            "country": plan.country,
            "where": plan.where,
            "max_days_old": plan.max_days_old,
            "employment_type": plan.employment_type,
        }
        try:
            result = search_jobs.invoke(args)
        except JobsAPIError as exc:
            errors.append(f"fetch #{attempt}: '{args['what']}' failed: {exc}")
            if exc.fatal:  # bad key, no key or daily limit: later calls would fail the same way
                break
            continue
        except Exception as exc:  # network errors after retries
            errors.append(f"fetch #{attempt}: '{args['what']}' failed: {type(exc).__name__}")
            continue
        executed += 1
        filtered += result.get("filtered_out", 0)
        if source_total is None and result.get("count") is not None:
            source_total = int(result["count"])
        new.extend(Posting(**p) for p in result["postings"])

    merged = dedupe(list(state.get("postings", [])) + new)
    variants = plan.title_variants + ([request.role] if request.role else [])
    relevant = [p for p in merged if title_matches(p.title, variants)][: settings.max_postings]

    queries = "; ".join(f"'{c.get('what')}' p{c.get('page', 1)}" for c in calls[:max_calls])
    note = (
        f"fetch_postings #{attempt}: {decided_by} chose {min(len(calls), max_calls)} search(es) [{queries}]; "
        f"{len(new)} ads kept ({filtered} dropped by the plan's date, type or word filters), "
        f"{len(relevant)} unique on-role postings so far"
    )
    return {
        "postings": relevant,
        "fetch_attempts": attempt,
        "api_calls": state.get("api_calls", 0) + executed,
        "source_total": source_total,
        "plan_history": [f"Search {attempt}: {len(relevant)} matching ads found"],
        "errors": errors,
        "notes": [note],
        "progress": [f"Searched job ads: {len(relevant)} matching ads found so far." if executed
                     else "Could not reach the job-ads service this time."],
    }

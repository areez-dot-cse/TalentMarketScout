"""analyse_batch: one token-budgeted batch per pass; the graph loops until every posting is done.

Batches run one after another (no parallel fan-out): free tiers limit requests per minute,
so parallel calls would only hit rate limits. Each pass is checkpointed, so a failure in
batch 5 does not lose batches 1-4.
"""

from __future__ import annotations

from langchain_core.messages import HumanMessage, SystemMessage

from scout import llm
from scout.analytics import next_batch, skill_in_text, title_level
from scout.config import settings
from scout.prompts import ANALYSE_SYSTEM
from scout.schemas import BatchAnalysis
from scout.state import ScoutState


def analyse_batch(state: ScoutState) -> dict:
    postings = state["postings"]
    request = state["request"]
    cursor = state.get("batch_cursor", 0)
    batch_no = state.get("batches_done", 0) + 1
    batch, new_cursor = next_batch(postings, cursor, settings.batch_token_budget)

    ads = "\n\n".join(
        f"id: {p.id}\ntitle: {p.title}\ncompany: {p.company}\ntext: {p.description}" for p in batch
    )
    errors: list[str] = []
    rows: list[dict] = []
    unsupported = 0
    try:
        result = llm.structured_call(
            BatchAnalysis,
            [
                SystemMessage(content=ANALYSE_SYSTEM.format(role=request.role, level=request.seniority or "any")),
                HumanMessage(content=f"{len(batch)} job ads:\n\n{ads}"),
            ],
            effort="low",
        )
        by_id = {r.id.strip(): r for r in result.postings}
        missing = unsupported = 0
        for p in batch:
            r = by_id.get(p.id)
            if r is None:
                missing += 1
                rows.append({"id": p.id, "relevant": True, "seniority": title_level(p.title, p.description),
                             "skills": [], "fallback": True})
            else:
                # Count a skill only if this ad's own text mentions it.
                text = f"{p.title} {p.description}"
                skills = [s for s in r.skills if skill_in_text(s, text)]
                unsupported += len(r.skills) - len(skills)
                rows.append({"id": p.id, "relevant": r.relevant, "seniority": r.seniority, "skills": skills})
        if missing:
            errors.append(f"Batch {batch_no}: the model skipped {missing} posting(s); their level came from the title")
    except (llm.LLMUnavailable, llm.StructuredOutputError) as exc:
        rows = [
            {"id": p.id, "relevant": True, "seniority": title_level(p.title, p.description), "skills": [],
             "fallback": True}
            for p in batch
        ]
        errors.append(
            f"Batch {batch_no}: analysis failed ({str(exc)[:120]}); {len(batch)} postings kept with title-based "
            "level and no skills counted"
        )

    return {
        "batch_results": rows,
        "progress": [f"Reading the job ads: {new_cursor} of {len(postings)} done."],
        "batch_cursor": new_cursor,
        "batches_done": batch_no,
        "errors": errors,
        "notes": [f"analyse_batch {batch_no}: postings {cursor + 1}-{new_cursor} of {len(postings)} "
                  f"(~{settings.batch_token_budget} token budget)"
                  + (f"; dropped {unsupported} skill(s) the ads do not mention" if unsupported else "")],
    }

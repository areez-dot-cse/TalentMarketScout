"""Graph state: one typed dict that every node reads and partially updates.

Fields with an `add` reducer accumulate across nodes (logs, batch results); every other
field is simply overwritten by the node that returns it.
"""

from __future__ import annotations

from operator import add
from typing import Annotated, Any, Optional, TypedDict

from scout.schemas import (
    QA,
    HiringRequest,
    MarketBrief,
    MarketStats,
    Posting,
    SearchPlan,
)


class ScoutState(TypedDict, total=False):
    # Input
    raw_input: str  # the user's request, verbatim
    user_id: str  # anonymous id; namespaces long-term preferences in the Store
    review_plan: bool  # whether to pause for plan approval (interrupt #2)

    # Intake and clarification (interrupt #1)
    request: HiringRequest  # structured reading of the request + answers
    unclear_fields: list[str]  # required fields still not clear after the last intake pass
    questions: list[str]  # questions intake wants answered next
    clarify_why: str  # why the agent is asking (shown to the user)
    qa_log: list[QA]  # every question asked and the answer given
    clarify_rounds: int  # how many times we have paused to ask

    # Search
    plan: SearchPlan  # the current search plan (approved or edited by the user)
    plan_history: Annotated[list[str], add]  # human-readable record of each plan/broadening
    fetch_attempts: int  # 1 after the first fetch; retries = attempts - 1
    api_calls: int  # jobs-API calls made so far in this run
    source_total: Optional[int]  # the jobs API's own count of matching ads for the main query
    postings: list[Posting]  # deduplicated, title-relevant postings

    # Analysis
    batch_cursor: int  # index of the next posting to analyse
    batches_done: int  # number of analysis batches completed
    batch_results: Annotated[list[dict[str, Any]], add]  # per-posting LLM analysis, accumulated
    stats: MarketStats  # everything computed in Python from postings + analysis

    # Output
    brief: MarketBrief
    brief_markdown: str

    # Logs, shown in the UI step log and in the brief's run notes
    notes: Annotated[list[str], add]  # technical step log (CLI transcript, 'technical details' in the UI)
    progress: Annotated[list[str], add]  # the same steps in plain words, shown to the user
    assumptions: Annotated[list[str], add]
    errors: Annotated[list[str], add]

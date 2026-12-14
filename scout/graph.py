"""The LangGraph StateGraph: 9 nodes, 3 routing decisions, 2 human-in-the-loop pauses.

START -> intake -?-> clarify (pause #1) -> intake ...            (LLM re-checks every answer)
              \\-> plan_search -> review_plan (pause #2) -> fetch_postings
fetch_postings -?-> broaden_search -> fetch_postings              (at most 2 retries)
              \\-> analyse_batch -?-> analyse_batch ...           (one token-budgeted batch per pass)
              |                \\-> aggregate -> write_brief -> END
              \\-> write_brief                                    (no postings at all)
"""

from __future__ import annotations

from typing import Optional

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore

from scout import schemas
from scout.config import job_countries, settings
from scout.nodes.aggregate import aggregate
from scout.nodes.analyse import analyse_batch
from scout.nodes.brief import write_brief
from scout.nodes.broaden import broaden_search
from scout.nodes.clarify import clarify
from scout.nodes.fetch import fetch_postings
from scout.nodes.intake import intake
from scout.nodes.plan import plan_search
from scout.nodes.review import review_plan
from scout.state import ScoutState

RECURSION_LIMIT = 200  # the batch loop can take many steps; LangGraph's default is lower


def checkpointer() -> InMemorySaver:
    """MemorySaver that is allowed to restore our own Pydantic models from checkpoints."""
    allowed = [("scout.schemas", name) for name, obj in vars(schemas).items()
               if isinstance(obj, type) and issubclass(obj, schemas.BaseModel) and obj.__module__ == "scout.schemas"]
    return InMemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=allowed))


def route_after_intake(state: ScoutState) -> str:
    """Decision 1: is the request clear enough to search?"""
    if not state.get("unclear_fields"):
        return "plan_search"
    if state.get("clarify_rounds", 0) < settings.max_clarify_rounds:
        return "clarify"
    request = state.get("request")
    if request and request.role and request.country_code in job_countries():
        return "plan_search"  # safety cap reached: proceed on stated assumptions
    return "write_brief"  # cannot search without a role and a supported country


def route_after_fetch(state: ScoutState) -> str:
    """Decision 2: enough postings, or broaden and fetch again?"""
    found = len(state.get("postings", []))
    retries_used = state.get("fetch_attempts", 0) - 1
    if found < settings.min_postings and retries_used < settings.max_fetch_retries:
        return "broaden_search"
    if found == 0:
        return "write_brief"
    return "analyse_batch"


def route_after_batch(state: ScoutState) -> str:
    """Decision 3: more postings to analyse?"""
    if state.get("batch_cursor", 0) < len(state.get("postings", [])):
        return "analyse_batch"
    return "aggregate"


def build_graph(saver: Optional[BaseCheckpointSaver] = None, store: Optional[BaseStore] = None):
    g = StateGraph(ScoutState)
    g.add_node("intake", intake)
    g.add_node("clarify", clarify)
    g.add_node("plan_search", plan_search)
    g.add_node("review_plan", review_plan)
    g.add_node("fetch_postings", fetch_postings)
    g.add_node("broaden_search", broaden_search)
    g.add_node("analyse_batch", analyse_batch)
    g.add_node("aggregate", aggregate)
    g.add_node("write_brief", write_brief)

    g.add_edge(START, "intake")
    g.add_conditional_edges("intake", route_after_intake, ["clarify", "plan_search", "write_brief"])
    g.add_edge("clarify", "intake")
    g.add_edge("plan_search", "review_plan")
    g.add_edge("review_plan", "fetch_postings")
    g.add_conditional_edges("fetch_postings", route_after_fetch, ["broaden_search", "analyse_batch", "write_brief"])
    g.add_edge("broaden_search", "fetch_postings")
    g.add_conditional_edges("analyse_batch", route_after_batch, ["analyse_batch", "aggregate"])
    g.add_edge("aggregate", "write_brief")
    g.add_edge("write_brief", END)
    return g.compile(checkpointer=saver or checkpointer(), store=store)


def run_config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}


def initial_state(raw_input: str, user_id: str = "anonymous", review: bool = True) -> dict:
    return {"raw_input": raw_input.strip(), "user_id": user_id, "review_plan": review,
            "qa_log": [], "clarify_rounds": 0}

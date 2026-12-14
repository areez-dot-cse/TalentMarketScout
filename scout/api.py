"""FastAPI wrapper around the graph, plus the built React UI.

    POST /api/runs               start a run          {request, user_id, review_plan}
    GET  /api/runs/{id}          poll its status      running | needs_input | done | error
    POST /api/runs/{id}/resume   answer a pause       {payload: <resume value>}
    GET  /health                 liveness + which services are configured (no secrets)

Each run executes in a worker thread with graph.stream(). The worker copies the step log,
the current node and any pause into a small in-memory record, so polling never touches
the checkpointer while the graph is writing to it.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from langgraph.errors import GraphRecursionError
from langgraph.types import Command
from pydantic import BaseModel, Field

from scout.config import job_countries, settings
from scout.graph import build_graph, initial_state, run_config
from scout.llm import LLMUnavailable, StructuredOutputError
from scout.store import open_store

log = logging.getLogger("scout.api")
ROOT = Path(__file__).resolve().parent.parent
RUN_TTL_SECONDS = 6 * 3600

LLM_BUSY = (
    "The free language-model endpoint is busy or unavailable right now. "
    "Please try again in a minute, or open one of the sample briefs."
)


class StartRun(BaseModel):
    request: str = Field(min_length=2, max_length=400)
    user_id: str = Field("anonymous", max_length=64)
    review_plan: bool = True


class Resume(BaseModel):
    payload: Any = None


class Run:
    def __init__(self, request: str):
        self.id = str(uuid.uuid4())
        self.request = request
        self.status = "running"
        self.current: Optional[str] = None
        self.notes: list[str] = []
        self.progress: list[str] = []
        self.pause: Optional[dict] = None
        self.brief: Optional[dict] = None
        self.markdown = ""
        self.error: Optional[str] = None
        self.updated = time.time()
        self.lock = threading.Lock()

    def view(self) -> dict:
        with self.lock:
            return {
                "id": self.id, "request": self.request, "status": self.status, "current": self.current,
                "notes": list(self.notes), "progress": list(self.progress), "pause": self.pause, "brief": self.brief,
                "markdown": self.markdown, "error": self.error,
            }


app = FastAPI(title="Talent Market Scout")
_graph = None
_graph_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="scout-run")
RUNS: dict[str, Run] = {}


def graph():
    global _graph
    with _graph_lock:
        if _graph is None:
            _graph = build_graph(store=open_store(settings.store_path))
        return _graph


def _prune() -> None:
    cutoff = time.time() - RUN_TTL_SECONDS
    for run_id in [k for k, r in RUNS.items() if r.updated < cutoff]:
        RUNS.pop(run_id, None)


def _execute(run: Run, payload: Any) -> None:
    g, config = graph(), run_config(run.id)
    try:
        for mode, chunk in g.stream(payload, config, stream_mode=["updates", "tasks"]):
            with run.lock:
                run.updated = time.time()
                if mode == "tasks" and "input" in chunk:  # a node is starting
                    run.current = chunk["name"]
                elif mode == "updates":
                    for update in chunk.values():
                        if isinstance(update, dict):
                            run.notes.extend(update.get("notes", []))
                            run.progress.extend(update.get("progress", []))
        snapshot = g.get_state(config)
        pauses = [i.value for t in snapshot.tasks for i in t.interrupts]
        with run.lock:
            run.current = None
            if pauses:
                run.status, run.pause = "needs_input", pauses[0]
            else:
                brief = snapshot.values.get("brief")
                run.brief = brief.model_dump(mode="json") if brief else None
                run.markdown = snapshot.values.get("brief_markdown", "")
                run.status = "done"
    except (LLMUnavailable, StructuredOutputError) as exc:
        log.warning("run %s: LLM unavailable: %s", run.id, exc)
        _fail(run, LLM_BUSY)
    except GraphRecursionError:
        _fail(run, "The run took more steps than allowed and was stopped.")
    except Exception as exc:  # never show a stack trace to the user
        log.exception("run %s failed", run.id)
        _fail(run, f"Something went wrong ({type(exc).__name__}). Please try again.")


def _fail(run: Run, message: str) -> None:
    with run.lock:
        run.status, run.error, run.current, run.updated = "error", message, None, time.time()


def _get(run_id: str) -> Run:
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "Run not found. The server may have restarted; please start a new run.")
    return run


@app.get("/health")
def health() -> dict:
    llm = {"model": settings.nvidia_model, "configured": bool(settings.nvidia_api_key)}
    return {"ok": True, "llm": llm, "job_countries": sorted(job_countries())}


@app.post("/api/runs")
def start_run(body: StartRun) -> dict:
    _prune()
    run = Run(body.request.strip())
    RUNS[run.id] = run
    _pool.submit(_execute, run, initial_state(run.request, body.user_id or "anonymous", body.review_plan))
    return run.view()


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    return _get(run_id).view()


@app.post("/api/runs/{run_id}/resume")
def resume_run(run_id: str, body: Resume) -> dict:
    run = _get(run_id)
    with run.lock:
        if run.status != "needs_input":
            raise HTTPException(409, f"This run is {run.status}, not waiting for input.")
        run.status, run.pause, run.updated = "running", None, time.time()
    _pool.submit(_execute, run, Command(resume=body.payload))
    return run.view()


# Pre-generated sample runs, readable from the UI even if the LLM quota is used up.
if (ROOT / "samples").is_dir():
    app.mount("/samples", StaticFiles(directory=ROOT / "samples"), name="samples")

# The built React app (frontend/dist). Mounted last so /api and /health win.
if (ROOT / "frontend" / "dist").is_dir():
    app.mount("/", StaticFiles(directory=ROOT / "frontend" / "dist", html=True), name="ui")

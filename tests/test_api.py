"""The HTTP layer the web UI uses: start, poll, answer both pauses, get the brief."""

import time

import pytest
from fastapi.testclient import TestClient
from langgraph.store.memory import InMemoryStore

from scout import api, llm
from scout.graph import build_graph
from test_graph_offline import offline  # noqa: F401  (fixture: fake LLM + fake jobs API)


@pytest.fixture
def client(offline, monkeypatch):  # noqa: F811
    monkeypatch.setattr(api, "_graph", build_graph(store=InMemoryStore()))
    return TestClient(api.app)


def wait(client, run_id, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.05)
    raise AssertionError("run did not settle")


def test_health_reports_configuration_without_secrets(client):
    body = client.get("/health").json()
    assert body["ok"] is True and set(body) == {"ok", "llm", "job_countries"}
    assert {"us", "in"} <= set(body["job_countries"])


def test_ambiguous_run_through_both_pauses(client):
    run = client.post("/api/runs", json={"request": "Engineer, Texas", "user_id": "web", "review_plan": True}).json()
    run = wait(client, run["id"])
    assert run["status"] == "needs_input" and run["pause"]["type"] == "clarify"

    questions = run["pause"]["questions"]
    answers = {questions[0]: "Software", questions[1]: "Senior"}
    client.post(f"/api/runs/{run['id']}/resume", json={"payload": {"answers": answers}})
    run = wait(client, run["id"])
    assert run["pause"]["type"] == "plan_review"

    # Answering twice is refused while the run is busy or finished.
    client.post(f"/api/runs/{run['id']}/resume", json={"payload": {"approved": True}})
    run = wait(client, run["id"])
    assert run["status"] == "done" and run["brief"]["hiring_outlook"]["rating"]
    assert run["markdown"].startswith("# Talent market brief")
    assert any(n.startswith("fetch_postings") for n in run["notes"])
    assert client.post(f"/api/runs/{run['id']}/resume", json={"payload": {}}).status_code == 409


def test_llm_outage_becomes_a_friendly_error(client, monkeypatch):
    def down(*args, **kwargs):
        raise llm.LLMUnavailable("429 from both hosts")

    monkeypatch.setattr(llm, "structured_call", down)
    run = client.post("/api/runs", json={"request": "Senior Data Analyst, Bangalore", "review_plan": False}).json()
    run = wait(client, run["id"])
    assert run["status"] == "error" and "busy or unavailable" in run["error"]
    assert "429" not in run["error"]


def test_unknown_run_is_404(client):
    assert client.get("/api/runs/nope").status_code == 404

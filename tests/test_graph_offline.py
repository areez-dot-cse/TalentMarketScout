"""End-to-end graph runs with a fake LLM and a fake jobs API, so the HITL flow, batching,
fallbacks and the Store are tested without any API keys or network."""

import re
from datetime import datetime, timedelta, timezone

import pytest
from langchain_core.messages import AIMessage
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from scout import llm
from scout.graph import build_graph, initial_state, run_config
from scout.schemas import (
    BatchAnalysis,
    BriefDraft,
    FieldCheck,
    InsightDraft,
    IntakeAssessment,
    PostingAnalysis,
    SearchPlanDraft,
    SkillGroup,
    SkillGroups,
)
from scout.tools import jooble

CLEAR = FieldCheck(status="clear", reason="ok")


def fake_structured(schema, messages, **_):
    text = messages[-1].content
    if schema is IntakeAssessment:
        answers = text.split("answers:", 1)[-1]
        if "Engineer, Texas" in text and "Software" not in answers:
            return IntakeAssessment(
                role=None, location_area="Texas", country_code="us", seniority=None,
                role_check=FieldCheck(status="vague", reason="Engineer could be software, civil or mechanical"),
                location_check=CLEAR, seniority_check=FieldCheck(status="missing", reason="no level given"),
                questions=["Which kind of engineer: Software, Civil or Mechanical?", "Which experience level?"],
            )
        if "Software" in answers and "senior" not in answers.lower():
            return IntakeAssessment(
                role="Software Engineer", location_area="Texas", country_code="us", seniority=None,
                role_check=CLEAR, location_check=CLEAR,
                seniority_check=FieldCheck(status="vague", reason="'a few years' is not a level"),
                questions=["'A few years' is unclear: Junior (0-2), Mid (3-4) or Senior (5-8)?"],
            )
        return IntakeAssessment(role="Software Engineer", location_area="Texas", country_code="us",
                                seniority="senior", currency="EUR" if "in EUR" in text else None,
                                role_check=CLEAR, location_check=CLEAR, seniority_check=CLEAR)
    if schema is SearchPlanDraft:
        return SearchPlanDraft(title_variants=["Senior Software Engineer", "Senior Software Developer"],
                               exclude_terms=["intern"], rationale="common titles")
    if schema is BatchAnalysis:
        ids = re.findall(r"^id: (\S+)", text, re.M)
        return BatchAnalysis(postings=[
            PostingAnalysis(id=i, relevant=True, seniority="senior",
                            skills=["Python", "postgres"] if int(i.split("-")[-1]) % 2 else ["PostgreSQL", "AWS"])
            for i in ids
        ])
    if schema is SkillGroups:
        return SkillGroups(groups=[SkillGroup(canonical="PostgreSQL", variants=["postgres", "PostgreSQL"]),
                                   SkillGroup(canonical="Python", variants=["Python"]),
                                   SkillGroup(canonical="AWS", variants=["AWS"])])
    if schema is BriefDraft:
        return BriefDraft(
            summary="Demand for senior software engineers in Texas is strong.",
            insights=[
                InsightDraft(dimension="demand", finding="Steady demand across many employers.",
                             fact_keys=["demand.volume"]),
                InsightDraft(dimension="skills", finding="PostgreSQL leads the skill list.", fact_keys=["skills.top"]),
                InsightDraft(dimension="demand", finding="999999 companies are hiring.", fact_keys=["demand.volume"]),
                InsightDraft(dimension="skills", finding="Made-up fact.", fact_keys=["no.such.key"]),
            ],
            recommended_title="Senior Software Engineer",
            lead_skills=["PostgreSQL", "Python", "Rust"],
            recommendation_rationale="Lead with the most requested skills.",
            outlook_rating="Competitive",
            outlook_reason="Many employers are chasing the same profile.",
        )
    raise AssertionError(f"unexpected schema {schema}")


def fake_tool_call(tools, messages, **_):
    return AIMessage(content="", tool_calls=[
        {"name": "search_jobs", "args": {"what": "Senior Software Engineer", "page": 1}, "id": "c1"},
        {"name": "search_jobs", "args": {"what": "Senior Software Developer", "page": 1}, "id": "c2"},
    ])


def make_jobs_api(n_per_call=25):
    now = datetime.now(timezone.utc)

    def fake_search(what, where="", country="us", page=1, max_days_old=30, what_exclude="", employment_type="any"):
        postings = []
        for i in range(n_per_call):
            postings.append({
                "id": f"{what.split()[-1][:4]}-{page}-{i}", "title": what, "company": f"Company {page}-{i}",
                "location": "Austin, Texas", "created": (now - timedelta(days=i % 20)).isoformat(),
                "salary_text": f"${120 + i}k - ${140 + i}k a year" if i % 3 else None,
                "salary_min": 120000 + i * 1000 if i % 3 else None, "salary_max": 140000 + i * 1000 if i % 3 else None,
                "salary_period": "year" if i % 3 else None, "job_type": "Full-time",
                "description": "Python and PostgreSQL on AWS. 6+ years. " * 10,
                "url": f"https://example.test/{i}",
            })
        return {"count": 1234, "postings": postings, "filtered_out": 0}

    return fake_search


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(llm, "structured_call", fake_structured)
    monkeypatch.setattr(llm, "tool_call", fake_tool_call)
    monkeypatch.setattr(jooble, "search_jooble", make_jobs_api())


def pending(graph, config):
    snap = graph.get_state(config)
    return [i.value for t in snap.tasks for i in t.interrupts]


def test_ambiguous_request_pauses_reasks_vague_answer_and_resumes(offline):
    graph = build_graph(store=InMemoryStore())
    config = run_config("t1")
    graph.invoke(initial_state("Engineer, Texas", "u1", review=True), config)

    first = pending(graph, config)
    assert first and first[0]["type"] == "clarify" and len(first[0]["questions"]) == 2

    # Vague answer on the level -> the LLM re-asks only that field.
    graph.invoke(Command(resume={"answers": {"Which kind of engineer: Software, Civil or Mechanical?": "Software",
                                             "Which experience level?": "a few years"}}), config)
    second = pending(graph, config)
    assert second[0]["type"] == "clarify" and second[0]["round"] == 2 and len(second[0]["questions"]) == 1

    graph.invoke(Command(resume={"answers": ["Senior"]}), config)
    third = pending(graph, config)
    assert third[0]["type"] == "plan_review"
    assert third[0]["plan"]["title_variants"][0] == "Senior Software Engineer"

    graph.invoke(Command(resume={"plan": {"max_days_old": 14}}), config)
    values = graph.get_state(config).values
    assert not pending(graph, config)

    brief = values["brief"]
    assert values["plan"].max_days_old == 14
    assert values["clarify_rounds"] == 2
    assert len(brief.run_notes.questions_and_answers) == 3
    assert brief.hiring_outlook.rating == "Competitive"
    # The invented-number insight and the unknown-fact insight were dropped; counts come from code.
    assert all("999999" not in i.finding for i in brief.insights)
    assert all(re.search(r"\d", i.finding) for i in brief.insights)
    assert [k.label for k in brief.key_numbers][:2] == ["Job ads found", "Employers hiring"]
    # "Steady demand" cites only demand.volume, which a headline tile already shows, so it is not repeated.
    assert all("Steady demand" not in i.finding for i in brief.insights)
    assert {"demand", "compensation", "skills"} <= {i.dimension for i in brief.insights}  # all three dimensions
    assert len({tuple(i.evidence_ids) + (i.finding,) for i in brief.insights}) == len(brief.insights)  # a numberless finding is replaced by its fact
    stats = values["stats"]
    assert any(i.postings_behind == stats.postings_analysed for i in brief.insights)
    assert brief.recommendations.lead_skills == ["PostgreSQL", "Python"]  # "Rust" is not in the data
    assert values["batches_done"] >= 2  # 50 postings do not fit one 4000-token batch
    assert len(brief.evidence) == stats.postings_analysed
    assert "# Talent market brief" in values["brief_markdown"]


def test_clear_request_goes_straight_through_without_pauses(offline):
    graph = build_graph(store=InMemoryStore())
    config = run_config("t2")
    graph.invoke(initial_state("Senior Software Engineer, Austin Texas", "u2", review=False), config)
    assert not pending(graph, config)
    values = graph.get_state(config).values
    assert values["clarify_rounds"] == 0 and values["brief"].run_notes.questions_and_answers == []


def test_jobs_api_failures_broaden_twice_then_brief_without_crashing(monkeypatch, offline):
    def failing(*args, **kwargs):
        raise jooble.JobsAPIError("Jooble HTTP 500")

    monkeypatch.setattr(jooble, "search_jooble", failing)
    graph = build_graph(store=InMemoryStore())
    config = run_config("t3")
    graph.invoke(initial_state("Senior Software Engineer, Austin Texas", "u3", review=False), config)
    values = graph.get_state(config).values
    assert values["fetch_attempts"] == 3  # first try + 2 broadenings
    assert values["brief"].run_notes.postings_analysed == 0
    assert values["brief"].run_notes.errors


def test_daily_limit_stops_each_fetch_after_one_call(monkeypatch, offline):
    calls = []

    def limited(*args, **kwargs):
        calls.append(args)
        raise jooble.JobsAPIError("Jooble's free daily limit for this country is used up (HTTP 429)", fatal=True)

    monkeypatch.setattr(jooble, "search_jooble", limited)
    graph = build_graph(store=InMemoryStore())
    config = run_config("t3b")
    graph.invoke(initial_state("Senior Software Engineer, Austin Texas", "u3b", review=False), config)
    values = graph.get_state(config).values
    assert len(calls) == values["fetch_attempts"] == 3  # one call per attempt, not one per title
    assert any("daily limit" in e for e in values["brief"].run_notes.errors)


def test_plan_titles_the_model_skips_are_still_searched(monkeypatch, offline):
    searched = []
    fake_search = make_jobs_api()

    def recording(what, *args, **kwargs):
        searched.append(what)
        return fake_search(what, *args, **kwargs)

    def one_call_only(tools, messages, **_):  # Nemotron sometimes makes a single call
        return AIMessage(content="", tool_calls=[
            {"name": "search_jobs", "args": {"what": "Senior Software Engineer", "page": 1}, "id": "c1"}])

    monkeypatch.setattr(jooble, "search_jooble", recording)
    monkeypatch.setattr(llm, "tool_call", one_call_only)
    graph = build_graph(store=InMemoryStore())
    config = run_config("t3c")
    graph.invoke(initial_state("Senior Software Engineer, Austin Texas", "u3c", review=False), config)
    assert searched[:2] == ["Senior Software Engineer", "Senior Software Developer"]
    assert "skipped" in graph.get_state(config).values["notes"][3]


def test_skills_the_ads_do_not_mention_are_not_counted(monkeypatch, offline):
    def inventive(schema, messages, **kw):
        if schema is BatchAnalysis:  # adds Tableau, which no fake ad mentions
            ids = re.findall(r"^id: (\S+)", messages[-1].content, re.M)
            return BatchAnalysis(postings=[PostingAnalysis(id=i, relevant=True, seniority="senior",
                                                           skills=["Python", "Tableau"]) for i in ids])
        return fake_structured(schema, messages, **kw)

    monkeypatch.setattr(llm, "structured_call", inventive)
    graph = build_graph(store=InMemoryStore())
    config = run_config("t3d")
    graph.invoke(initial_state("Senior Software Engineer, Austin Texas", "u3d", review=False), config)
    values = graph.get_state(config).values
    assert [k.name for k in values["stats"].top_skills] == ["Python"]
    assert any("do not mention" in n for n in values["notes"])


def test_more_than_200_postings_are_analysed_in_token_budgeted_batches(monkeypatch, offline):
    def four_searches(tools, messages, **_):  # two titles, two pages each
        return AIMessage(content="", tool_calls=[
            {"name": "search_jobs", "args": {"what": what, "page": page}, "id": f"c{what[-3:]}{page}"}
            for what in ("Senior Software Engineer", "Senior Software Developer") for page in (1, 2)])

    monkeypatch.setattr(llm, "tool_call", four_searches)
    monkeypatch.setattr(jooble, "search_jooble", make_jobs_api(n_per_call=60))  # 4 searches x 60 = 240 ads
    graph = build_graph(store=InMemoryStore())
    config = run_config("t200")
    graph.invoke(initial_state("Senior Software Engineer, Austin Texas", "u200", review=False), config)
    values = graph.get_state(config).values
    assert len(values["postings"]) > 200
    assert values["batches_done"] >= 5  # ~38 tokens a line x 240 ads does not fit one 4,000-token batch
    assert values["batch_cursor"] == len(values["postings"])  # every posting was analysed, none skipped
    assert values["stats"].postings_fetched == len(values["postings"])


def test_llm_failure_at_brief_gives_degraded_brief(monkeypatch, offline):
    def flaky(schema, messages, **kw):
        if schema is BriefDraft:
            raise llm.LLMUnavailable("quota exceeded")
        return fake_structured(schema, messages, **kw)

    monkeypatch.setattr(llm, "structured_call", flaky)
    graph = build_graph(store=InMemoryStore())
    config = run_config("t4")
    graph.invoke(initial_state("Senior Software Engineer, Austin Texas", "u4", review=False), config)
    brief = graph.get_state(config).values["brief"]
    assert brief.degraded and brief.insights and brief.hiring_outlook.rating


def test_store_remembers_currency_across_runs(offline):
    store = InMemoryStore()
    graph = build_graph(store=store)
    graph.invoke(initial_state("Senior Software Engineer, Austin Texas, in EUR", "same-user", review=False),
                 run_config("t5"))
    graph.invoke(initial_state("Senior Software Engineer, Austin Texas", "same-user", review=False), run_config("t6"))
    second = graph.get_state(run_config("t6")).values
    assert second["request"].currency == "EUR"
    assert second["brief"].currency_note and "EUR" in second["brief"].currency_note

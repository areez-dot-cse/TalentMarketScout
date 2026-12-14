from scout.graph import route_after_batch, route_after_fetch, route_after_intake
from scout.schemas import HiringRequest, Posting


def posts(n):
    return [Posting(id=str(i), title="Data Analyst") for i in range(n)]


def test_intake_routes():
    assert route_after_intake({"unclear_fields": []}) == "plan_search"
    assert route_after_intake({"unclear_fields": ["role"], "clarify_rounds": 0}) == "clarify"
    assert route_after_intake({"unclear_fields": ["role"], "clarify_rounds": 2}) == "clarify"
    # safety cap reached: proceed only if we can still search
    ok = HiringRequest(raw="x", role="Data Analyst", country_code="in")
    assert route_after_intake({"unclear_fields": ["seniority"], "clarify_rounds": 3, "request": ok}) == "plan_search"
    bad = HiringRequest(raw="x", role=None, country_code="xx")
    assert route_after_intake({"unclear_fields": ["role"], "clarify_rounds": 3, "request": bad}) == "write_brief"


def test_fetch_routes_broaden_at_most_twice():
    assert route_after_fetch({"postings": posts(5), "fetch_attempts": 1}) == "broaden_search"
    assert route_after_fetch({"postings": posts(5), "fetch_attempts": 2}) == "broaden_search"
    assert route_after_fetch({"postings": posts(5), "fetch_attempts": 3}) == "analyse_batch"
    assert route_after_fetch({"postings": [], "fetch_attempts": 3}) == "write_brief"
    assert route_after_fetch({"postings": posts(40), "fetch_attempts": 1}) == "analyse_batch"


def test_batch_loop():
    assert route_after_batch({"postings": posts(10), "batch_cursor": 4}) == "analyse_batch"
    assert route_after_batch({"postings": posts(10), "batch_cursor": 10}) == "aggregate"

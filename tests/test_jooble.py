"""The Jooble tool with HTTP mocked: field mapping, the plan's filters, and error handling."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from scout.tools import jooble

NOW = datetime.now(timezone.utc)


def job(i, title="Senior Data Analyst", days=2, salary="₹18,00,000 - ₹24,00,000 a year", jtype="Full-time"):
    return {
        "id": 1000 + i, "title": f"<b>{title}</b>", "location": "Bengaluru, Karnataka", "company": "Acme &amp; Co",
        "snippet": "SQL, Python and Power BI. 6+ years. " * 30, "salary": salary, "source": "naukri.com",
        "type": jtype, "link": f"https://in.jooble.org/desc/{1000 + i}", "updated": (NOW - timedelta(days=days)).isoformat(),
    }


class FakeHTTP:
    """Stands in for httpx.post: returns queued responses and records each request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, url, json=None, timeout=None):
        self.requests.append((url, json))
        status, body = self.responses.pop(0)
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))


@pytest.fixture
def http(monkeypatch):
    def install(*responses):
        fake = FakeHTTP(*responses)
        monkeypatch.setattr(jooble.httpx, "post", fake)
        monkeypatch.setattr(jooble._post.retry, "sleep", lambda seconds: None)  # no real back-off waits
        return fake
    return install


def test_normalize_maps_fields_and_parses_salary():
    p = jooble.normalize(job(1), "INR")
    assert p.id == "1001" and p.title == "Senior Data Analyst" and p.company == "Acme & Co"
    assert (p.salary_min, p.salary_max, p.salary_period) == (1800000, 2400000, "year")
    assert p.salary_text == "₹18,00,000 - ₹24,00,000 a year"
    assert p.job_type == "Full-time" and p.source == "naukri.com"
    assert len(p.description) == jooble.DESCRIPTION_CHARS


def test_search_applies_plan_filters_and_reports_them(http):
    fake = http((200, {"totalCount": 812, "jobs": [
        job(1),
        job(2, title="Junior Data Analyst"),  # excluded word in title
        job(3, days=45),  # older than the window
        job(4, jtype="Contract"),  # wrong job type
        job(5, salary="", jtype=""),  # unknown pay and type are kept
    ]}))
    out = jooble.search_jooble("senior data analyst", "", "in", 1, 30, "junior intern", "full_time")
    assert out["count"] == 812 and out["filtered_out"] == 3
    assert [p["id"] for p in out["postings"]] == ["1001", "1005"]
    url, body = fake.requests[0]
    assert url == "https://in.jooble.org/api/test-key-in"  # India's key, on India's domain
    assert body["location"] == "India"  # whole-country search names the country


def test_each_country_uses_its_own_domain():
    assert jooble.api_host("us") == "jooble.org"
    assert jooble.api_host("in") == "in.jooble.org"
    assert jooble.api_host("gb") == "uk.jooble.org"


def test_server_errors_are_retried(http):
    fake = http((503, {}), (200, {"totalCount": 1, "jobs": [job(1)]}))
    assert len(jooble.search_jooble("data analyst", "Bangalore", "in")["postings"]) == 1
    assert len(fake.requests) == 2


@pytest.mark.parametrize("status, text", [(403, "rejected the API key"), (429, "daily limit")])
def test_bad_key_and_daily_limit_are_fatal(http, status, text):
    http((status, {}))
    with pytest.raises(jooble.JobsAPIError, match=text) as err:
        jooble.search_jooble("data analyst", "Bangalore", "in")
    assert err.value.fatal


def test_country_without_a_key_is_refused_before_any_call(http):
    fake = http()
    with pytest.raises(jooble.JobsAPIError, match="No Jooble key") as err:
        jooble.search_jooble("data analyst", "Berlin", "de")
    assert err.value.fatal and fake.requests == []

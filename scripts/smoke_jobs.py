"""Live check of the jobs API: one Jooble search per configured country.

    python scripts/smoke_jobs.py

Uses one of each key's 100 free daily requests. Prints what came back and how much of the
pay text the salary parser could read. Never prints the keys.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scout.config import COUNTRY_NAMES, job_countries  # noqa: E402
from scout.tools.jooble import JobsAPIError, search_jooble  # noqa: E402

QUERIES = {"in": ("data analyst", "Bangalore"), "us": ("software engineer", "Texas")}


def main() -> int:
    countries = job_countries()
    if not countries:
        print("No Jooble keys found. Add JOOBLE_KEY_US=... and/or JOOBLE_KEY_IN=... to .env")
        return 1
    ok = True
    for country, currency in sorted(countries.items()):
        what, where = QUERIES.get(country, ("data analyst", ""))
        label = f"{COUNTRY_NAMES.get(country, country)} ({country}): '{what}' in {where or 'whole country'}"
        try:
            # A wide window and no filters, so this shows what Jooble itself returns.
            out = search_jooble(what, where, country, page=1, max_days_old=3650)
        except JobsAPIError as exc:
            print(f"FAIL {label}: {exc}")
            ok = False
            continue
        except Exception as exc:  # network trouble after retries
            print(f"FAIL {label}: {type(exc).__name__}: {exc}")
            ok = False
            continue
        posts = out["postings"]
        stated = [p for p in posts if p["salary_text"]]
        parsed = [p for p in stated if p["salary_min"] or p["salary_max"]]
        print(f"OK   {label}: total {out['count']}, {len(posts)} on page 1, "
              f"pay stated in {len(stated)}, parsed {len(parsed)} ({currency})")
        for p in stated[:3]:
            print(f"       '{p['salary_text']}' -> {p['salary_min']}-{p['salary_max']} per {p['salary_period'] or '?'}")
        if posts:
            p = posts[0]
            print(f"       e.g. {p['title']} | {p['company']} | {p['location']} | {p['created']}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

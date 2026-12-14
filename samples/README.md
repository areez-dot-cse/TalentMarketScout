# Sample runs

Two real runs, made with the CLI against the live Jooble API and NVIDIA Nemotron. Each folder holds:

| File | Contents |
|---|---|
| `brief.json` | The structured `MarketBrief`: headline numbers, findings with confidence and ad counts, recommendations, outlook, run notes, and every ad behind the numbers |
| `brief.md` | The same brief as readable Markdown |
| `transcript.md` | The request, **every question the agent asked and the answer given**, the plan review, and the full technical step log |

## 1. Clear request: `clear_senior-data-analyst-bangalore/`

**Request:** `Senior Data Analyst, Bangalore`. It goes straight through: no questions, and plan review switched off with `--auto`.

- **Data:** 51 job ads from 47 employers; 47% posted this week.
- **Pay:** no ad lists a usable salary, so the brief **declines to recommend a salary band** and says why. Indian job ads rarely state pay.
- **Skills:** only 17 of 51 ad snippets name a skill; SQL is named most (7 ads). The brief recommends leading with SQL and Python and doesn't guess more.
- **The code checks at work:** in `transcript.md`, the intake line ends "ignored details the user never gave: budget 100,000, 5 openings, must-have skill SQL…". The model invented these, and code dropped them because the request never mentioned them. 16 of the 67 ads found were left out: 10 for other levels and 6 for different jobs.

## 2. Ambiguous request: `ambiguous_engineer-texas/`

**Request:** `Engineer, Texas`. The run went like this:
1. **Pause 1, round 1:** three questions (which kind of engineer, which city, which level). Answers: *Software*, *Austin*, *a few years*.
2. **Pause 1, round 2:** "a few years" isn't a level, so the agent **asks again** with options. Answer: *Senior*.
3. **Pause 2:** the search plan is shown and approved.
4. **Result:** 80 job ads from 51 employers; typical pay USD 165,400 a year, from 41 ads that list pay; middle 50% USD 149,400–186,400; recommended band USD 165,400–186,400.

## Regenerating them

Live data changes, so a new run will give different numbers.

```bash
python -m scout.cli "Senior Data Analyst, Bangalore" --auto --out samples/clear_senior-data-analyst-bangalore
python -m scout.cli "Engineer, Texas" --out samples/ambiguous_engineer-texas
```

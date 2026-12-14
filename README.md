# Talent Market Scout

A human-in-the-loop **LangGraph** agent that turns a hiring request such as *"Engineer, Texas"* into a short, evidence-backed talent-market brief. The brief covers:
- how many jobs are open;
- what they pay;
- which skills employers name;
- how hard the role will be to hire.

It asks only what it must. It searches live job ads with LLM tool calling, and **every number in the brief is computed in Python from real ads**, each one traceable to the ads behind it.

| | |
|---|---|
| **Live demo** | https://talentmarketscout-es5w.onrender.com/ (the free server can take about 1 minute to wake up) |
| **Sample runs** | [clear: Senior Data Analyst, Bangalore](samples/clear_senior-data-analyst-bangalore/brief.md) · [ambiguous: Engineer, Texas](samples/ambiguous_engineer-texas/brief.md) |
| **Write-up (1 page)** | [docs/WRITEUP.md](docs/WRITEUP.md) |
| **Architecture and state, in depth** | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |

## Try it in one minute

1. Open the live URL.
2. Hover over the ⓘ for suggested inputs, then type **`Engineer, Texas`**.
3. The agent pauses with up to 3 questions. Answer *Software*, *Austin* and *a few years*. "A few years" is vague, so the agent asks again for a level. Answer *Senior*.
4. It pauses a second time to show its **search plan**. Approve it, or change a field first.
5. Watch the progress feed. The brief opens with headline numbers, then short findings, each tagged with how sure it is. Download it as JSON or Markdown, or open **"See all N job ads"** to check every ad behind the numbers.

For a request that goes straight through without questions, try **`Senior Data Analyst, Bangalore`**.

## How it works

![System overview](docs/diagrams/system.png)

The agent is one LangGraph `StateGraph`. It is driven either by a small FastAPI + React web app, or by a terminal CLI.

![The agent graph](docs/diagrams/graph.png)

*Yellow: human-in-the-loop pauses. Blue: steps that call the LLM. Green: pure Python. The diagram sources are in [`docs/diagrams/`](docs/diagrams/), and [`scout/graph.py`](scout/graph.py) is the code.*

### Nodes

| Node | What it does |
|---|---|
| `intake` | **One structured LLM call** reads the request plus **every answer so far**, and marks role, location and experience level as clear, vague or missing. **Code then checks the reading:** <ul><li>an optional detail (budget, openings, skills, currency…) is kept only if the user actually wrote it;</li><li>a supported country needs a configured jobs-API key;</li><li>saved preferences are loaded from the Store.</li></ul> |
| `clarify` | **Pause 1.** `interrupt()` with 1–3 targeted questions. The client resumes with `Command(resume=answers)`, and the answers go back to `intake`, which checks them again. A vague answer is re-asked. The loop is capped at 3 rounds. |
| `plan_search` | The LLM proposes job-title variants and words to exclude. Code adds the date window, location and level filters, and records each default it chose as an assumption. |
| `review_plan` | **Pause 2.** The user approves the plan or edits titles, location, country, date window or excluded words. Edits are validated. This pause can be switched off (`--auto` in the CLI, a checkbox in the UI). |
| `fetch_postings` | The model is bound to the `search_jobs` **`@tool`** and decides which searches and pages to request. Code enforces the approved plan and a call cap, searches any plan title the model skipped, then dedupes and filters for relevance. Raw ads stay in state; they never return to the LLM's context. |
| `broaden_search` | A fixed ladder, used at most twice: <ul><li>first, also look at older ads (up to 90 days) and the plain title;</li><li>then the whole country, plus the experience levels just above and below.</li></ul> Each step is written into the run notes. |
| `analyse_batch` | Packs ads into a batch of up to `BATCH_TOKEN_BUDGET` tokens. **One LLM call per batch** tags each ad's relevance, level and the skills it names. A self-loop runs until every ad is done, so 200+ ads never overflow the context window. |
| `aggregate` | One LLM call merges skill spellings (*Postgres* and *PostgreSQL*). **Python computes every statistic**: volume, recency, employers, pay percentiles, skill shares, budget percentile. |
| `write_brief` | The LLM writes the words from a list of numbered facts. Code sets each finding's count, confidence and evidence, and rejects any number not in the facts. If the LLM is down, the brief is built from the statistics alone. |

### The three routing decisions (`scout/graph.py`)

| Router | Decision |
|---|---|
| `route_after_intake` | Anything unclear and fewer than 3 rounds asked? Go to **clarify**. Otherwise **plan_search**. After 3 rounds with still no role or country, go straight to **write_brief**, which says why. |
| `route_after_fetch` | Fewer than `MIN_POSTINGS` (30) relevant ads and retries left? Go to **broaden_search**. Zero ads after both retries? **write_brief**, with an "insufficient evidence" brief. Otherwise **analyse_batch**. |
| `route_after_batch` | Ads left to analyse? Run **analyse_batch** again. Otherwise **aggregate**. |

### The state, field by field

`ScoutState` ([`scout/state.py`](scout/state.py)) is a `TypedDict`, and nested values are Pydantic models.
- Fields marked **add** use an `Annotated[list, operator.add]` reducer: nodes append to them.
- Every other field is overwritten by the node that returns it.

| Group | Field | Type | Meaning |
|---|---|---|---|
| Input | `raw_input` | `str` | The request, word for word |
| | `user_id` | `str` | Anonymous id; the Store namespace for preferences |
| | `review_plan` | `bool` | Whether to pause for plan approval |
| Intake and clarify | `request` | `HiringRequest` | The structured reading: role, location, country, level, and optional budget, openings, skills, currency |
| | `unclear_fields` | `list[str]` | Required fields still unclear after the last intake |
| | `questions` / `clarify_why` | `list[str]` / `str` | What to ask next, and why |
| | `qa_log` | `list[QA]` | Every question asked and the answer given |
| | `clarify_rounds` | `int` | How many times the graph has paused to ask |
| Search | `plan` | `SearchPlan` | Title variants, country, location, date window, exclusions, allowed levels |
| | `plan_history` | `list[str]` **add** | A plain record of the plan, the user's edits and each search |
| | `fetch_attempts` | `int` | 1 after the first fetch; retries = attempts − 1 |
| | `api_calls` | `int` | Jobs-API calls made in this run |
| | `source_total` | `int?` | The jobs API's own count of matching ads |
| | `postings` | `list[Posting]` | Deduplicated, relevant ads, with pay parsed from the ad text |
| Analysis | `batch_cursor` / `batches_done` | `int` | Next ad to analyse, and batches finished |
| | `batch_results` | `list[dict]` **add** | Per-ad LLM tags: relevant, level, skills (checked against the ad's text) |
| | `stats` | `MarketStats` | Every number, computed in Python |
| Output | `brief` / `brief_markdown` | `MarketBrief` / `str` | The final brief, as JSON and Markdown |
| Logs | `progress` | `list[str]` **add** | Plain-English progress, shown to the user |
| | `notes` | `list[str]` **add** | Technical step log, in the CLI transcript and under "Technical details" |
| | `assumptions` / `errors` | `list[str]` **add** | Become the brief's run notes |

**Persistence:**
- **MemorySaver checkpointer:** keyed by `thread_id`, so a paused run resumes exactly where it stopped.
- **SqliteStore:** long-term memory, holding per-user preferences. Say *"in EUR"* once, and later runs for the same user also show the band in EUR.

More detail, including what each node reads and writes, is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## The brief

`MarketBrief` ([`scout/schemas.py`](scout/schemas.py)) is assembled by code. The LLM only fills `BriefDraft`: the words, which facts to cite, and the outlook.

| Part | Contents |
|---|---|
| `key_numbers` | Headline tiles, computed by code: job ads found, employers hiring, share posted this week, typical pay, most-named skill |
| `summary` | 2 short sentences, the big picture in plain words |
| `insights` | One-line findings across **demand, pay and skills**. Each has `confidence`, `postings_behind` and `evidence_ids`. No finding repeats another one or a headline tile. |
| `recommendations` | Job title, salary band (with how it was derived) and the skills to lead the job description with |
| `hiring_outlook` | Exactly one of *Favourable / Competitive / Hard to fill*, with a one-line reason |
| `run_notes` | Questions and answers, ads found and used, search steps, assumptions, problems handled |
| `evidence` | Every ad behind the numbers: title, company, location, date, the salary as written, and a link |

**Confidence is a rule, not a guess.**
- **High** means 30 or more ads behind the finding, **Medium** 10–29, and **Low** fewer than 10.
- For pay, *n* is the number of ads that list a usable salary.
- A finding that combines facts takes the confidence of its weakest one.
- Why 30? Around 30 ads keep a median or a share stable. Below 10, a single unusual ad can swing it.

## Design decisions

- **Python computes, the LLM writes.**
  - The LLM never does arithmetic. Code turns statistics into numbered facts, and each finding must cite fact keys.
  - Code drops any finding whose numbers are not in the facts.
  - Spelled-out numbers are converted to digits first, so they get checked too.
  - That is how "every number traces back to real postings" is enforced, and why a free, mid-size open model is good enough.
- **Code checks what the LLM read.** Every check below came from a real failure seen on live data and now has a test:
  - Nemotron invented a budget, a number of openings and must-have skills for *"Senior Data Analyst, Bangalore"*. Optional details are now kept only if the user wrote them.
  - It claimed SQL in 42 of 46 Bangalore ads when 7 mentioned it. A skill now counts only if that ad's text names it.
  - It merged hundreds of skills into "Software Development". A merge now needs real synonyms.
  - Employer names and job titles had been counted as skills; they no longer are.
- **Experience level is a required question.** Pay differs 2–3× across levels, so a brief that mixes them misleads. Job APIs such as Jooble and Adzuna have no experience-level filter, so level is handled in three layers:
  1. Search words.
  2. A level tag on each ad (other levels are excluded and counted).
  3. The levels just above and below, allowed only on the last broadening step and flagged in the brief.
- **When data outgrows the context window.**
  - Ad text is trimmed to 500 characters.
  - Batches are packed by estimated tokens, not a fixed count, and run one after another; each is checkpointed.
  - The final brief prompt sees only aggregates, so its size is the same for 50 ads or 5,000.
  - Batches are sequential rather than parallel with `Send`: on a free, rate-limited endpoint, parallel calls only hit the limit sooner.
- **Retries stay on the same model.**
  - The client backs off on rate limits, 5xx errors and timeouts.
  - Malformed structured output, including schema-validation errors, is retried with the error message fed back to the model.
  - If it still fails, the run degrades and says so (a stats-only brief) instead of crashing.
- **Jooble instead of Adzuna.** The brief recommends Adzuna, but its free plan is now 25 test calls in total, and 500 a day needs a card. Jooble is free, with one key per country at 100 requests a day each. Everything Jooble-specific lives in [`scout/tools/jooble.py`](scout/tools/jooble.py). Its pay comes as free text, so a tested parser reads it:
  - ranges and "up to" amounts;
  - k, lakh and crore;
  - Indian and European digit grouping;
  - the stated period.
- **The model.** [NVIDIA Nemotron 3.5 Super](https://build.nvidia.com) is an open-weight model with 120B parameters, 12B of them active per token. It runs on NVIDIA's free endpoint, which limits requests per minute but not per day, so a reviewer can use the demo all day. Quick extraction calls turn its "thinking" mode off; intake and the brief keep it on.

## Edge cases

| Situation | What happens |
|---|---|
| More than 200 ads | Token-budgeted batches, a cap of `MAX_POSTINGS` (250), and progress shown per batch. Covered by a test. |
| Niche role or small place | The search widens at most twice, then the brief continues with what it has, marks weak findings Low and says why. Zero ads give an "insufficient evidence" brief. |
| Vague request or vague answer | The LLM re-checks every answer and re-asks only the unclear field, with options. After 3 rounds the agent proceeds and states its assumptions. |
| Hourly, monthly or missing pay | Pay is annualised from the stated period, or from the amount's size if no period is given; each conversion is noted. Foreign-currency or unreadable pay counts as not listed. The share of ads listing pay is always shown, and a band needs at least 5 salaries. |
| Jobs API rate limits, errors, timeouts | 5xx errors and timeouts back off and retry. A bad key or a used-up daily limit stops that search at once. Problems go into the run notes. |
| LLM down or malformed | Same-model retries with error feedback. A failed batch falls back to title-based levels; a failed brief becomes a stats-only brief marked `degraded`. |
| Server restarts mid-run | The UI retries for about 15 seconds, then explains that the run was lost and asks the user to run it again. |

## Run it yourself

You can run the project locally on **Windows, macOS or Linux**. Run the commands from the repository root unless a step says otherwise.

### Prerequisites

- **Python 3.10 or newer.** Python 3.12 is a good choice and matches the version used by the Docker image.
- **Git**, to clone the repository.
- **Node.js 20+ and npm**, only if you want to build and run the web UI locally. The CLI and tests do not require Node.js.
- Free API keys for live agent runs:
  - **NVIDIA:** [build.nvidia.com](https://build.nvidia.com). Sign in, open any model and click *Get API Key*; the key starts with `nvapi-` and works for every model.
  - **Jooble:** fill in the short form at [jooble.org/api/about](https://jooble.org/api/about) for the US and [in.jooble.org/api/about](https://in.jooble.org/api/about) for India. The key arrives by email. Only configure the countries you have keys for.

### 1. Clone the repository

The clone and `cd` commands are the same in PowerShell, Command Prompt, Git Bash and macOS/Linux terminals:

```bash
git clone https://github.com/areez-dot-cse/TalentMarketScout.git
cd TalentMarketScout
```

### 2. Create and activate a virtual environment

Choose the instructions for your operating system.

**Windows (PowerShell):**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If `py -3.12` is not recognised, check which Python versions are installed with `py --list`, then use an installed version that is **3.10 or newer** (for example, `py -3.11 -m venv .venv`). If the Python Launcher (`py`) is unavailable but `python --version` shows Python 3.10+, use:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks activation because script execution is disabled, allow it for the current terminal session and activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

In **Windows Command Prompt (cmd.exe)**, activate with:

```bat
.venv\Scripts\activate.bat
```

**macOS / Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

If `python3 --version` is below 3.10, install a supported Python version first and rerun these commands.

When activation succeeds, your terminal prompt normally shows `(.venv)`.

### 3. Install Python dependencies

With the virtual environment activated, run this on Windows, macOS or Linux:

```bash
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

### 4. Configure API keys

Create your local `.env` file.

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
```

**macOS / Linux / Git Bash:**

```bash
cp .env.example .env
```

Open `.env` in your editor and fill in the keys you have:

```dotenv
NVIDIA_API_KEY=your_nvidia_api_key
JOOBLE_KEY_US=your_us_jooble_key
JOOBLE_KEY_IN=your_india_jooble_key
```

The NVIDIA key is needed for live LLM calls. Each Jooble key enables searches for its corresponding country. Keep `.env` private and never commit API keys to Git.

### 5. Check the API keys

These smoke tests make live API requests (one model check and one Jooble search per configured country). They do not print the keys:

```bash
python scripts/smoke_llm.py    # tool calling and structured output on the model
python scripts/smoke_jobs.py   # one live Jooble search per configured country
```

### 6. Run the CLI

Both pauses are answered in the terminal. `--auto` skips plan review, and `--out` saves `brief.json`, `brief.md` and `transcript.md`.

```bash
python -m scout.cli "Engineer, Texas"
python -m scout.cli "Senior Data Analyst, Bangalore" --auto --out samples/my-run
```

### 7. Build and run the Web UI and API

Building the web UI requires **Node.js 20+**. With the Python virtual environment still activated, run:

```bash
cd frontend
npm install
npm run build
cd ..
python -m uvicorn scout.api:app --host 127.0.0.1 --port 8000
```

Then open [http://localhost:8000](http://localhost:8000). The built React app and FastAPI API are served from the same local server.

### 8. Run with Docker (optional)

Docker runs the same one-service image used for the Render deployment. Make sure you have created and populated `.env` first.

```bash
docker build -t talent-market-scout .
docker run --env-file .env -p 8000:8000 talent-market-scout
```

Then open [http://localhost:8000](http://localhost:8000).

### 9. Run the tests

The **59 tests run offline** using a fake LLM and fake HTTP clients. API keys are not required to run the test suite. They cover:
- the whole graph, both pauses and the vague-answer re-ask;
- plan edits and the more-than-200-ads batching path;
- broadening and both outage paths (jobs API and LLM);
- the Store and the HTTP API;
- the salary parser, and every code check on the LLM's output.

```bash
pytest -q
```

## HTTP API

| Method | Path | Body / result |
|---|---|---|
| `POST` | `/api/runs` | `{request, user_id, review_plan}` starts a run in a background thread |
| `GET` | `/api/runs/{id}` | `{status: running \| needs_input \| done \| error, progress, notes, current, pause, brief, markdown, error}` |
| `POST` | `/api/runs/{id}/resume` | `{payload}` resumes a pause. The payload is one of `{"answers": {...}}`, `{"approved": true}` or `{"plan": {...edits}}` |
| `GET` | `/health` | Model name, whether its key is set, and the searchable countries (never the keys) |



## Requirements checklist

| Requirement | Where |
|---|---|
| `StateGraph` with a typed state | [`scout/graph.py`](scout/graph.py), [`scout/state.py`](scout/state.py) |
| Pause with `interrupt()`, resume with `Command(resume=...)` | [`scout/nodes/clarify.py`](scout/nodes/clarify.py), [`scout/nodes/review.py`](scout/nodes/review.py), [`scout/api.py`](scout/api.py), [`scout/cli.py`](scout/cli.py) |
| Checkpointer (MemorySaver) | `checkpointer()` in [`scout/graph.py`](scout/graph.py) |
| Conditional edges: clarify or skip; enough ads or fetch again | `route_after_intake`, `route_after_fetch` |
| Jobs API as a `@tool` bound to the model | [`scout/tools/jooble.py`](scout/tools/jooble.py), [`scout/nodes/fetch.py`](scout/nodes/fetch.py) |
| Structured output through Pydantic | [`scout/schemas.py`](scout/schemas.py), `structured_call` in [`scout/llm.py`](scout/llm.py) |
| Web UI that handles the pause | [`frontend/`](frontend/) |
| Deployed app | https://talentmarketscout-es5w.onrender.com/ |
| Second pause: approve or edit the plan | `review_plan` |
| Retries on malformed output | `structured_call` in [`scout/llm.py`](scout/llm.py) |
| Parallel batches with `Send` | Deliberately not used: sequential batches suit a rate-limited free endpoint (see Design decisions) |
| Long-term memory (Store) | [`scout/store.py`](scout/store.py), used in `intake` |

## Known limitations

- **Jooble data:**
  - Ad snippets are short (about 300 characters), so many ads name no skills. The brief says how many do and won't recommend a skill named in fewer than 3 ads.
  - Indian ads rarely list pay, so the Bangalore sample recommends no salary band.
  - Recency uses Jooble's "updated" date.
  - Only countries with a configured key can be searched.
- **LLM variability:** Nemotron's output varies between runs, even at temperature 0.3. The code checks above catch the failures seen so far, but two runs on the same request can word things differently, and can include or exclude a borderline ad.
- **Free hosting:**
  - The instance sleeps when idle.
  - Paused runs live in server memory, so they are lost on a restart; the UI says so.
  - Saved preferences reset on redeploy, because the disk is ephemeral.
- **Pay conversion** to a preferred currency uses fixed approximate rates, which the brief states, not live exchange rates.

## Repository layout

```
scout/                  the agent (Python package)
  graph.py              StateGraph, the 3 routers, checkpointer
  state.py              ScoutState, the typed graph state
  schemas.py            Pydantic models: LLM outputs and the final MarketBrief
  nodes/                intake, clarify, plan, review, fetch, broaden, analyse, aggregate, brief
  tools/jooble.py       search_jobs @tool: per-country keys, retries, filters, normalisation
  analytics.py          pure-Python stats: dedupe, levels, salary parsing, batching, facts, confidence
  llm.py                Nemotron client, rate limiting, same-model retries with error feedback
  prompts.py            every prompt in one place
  render.py             brief JSON → Markdown
  store.py              SqliteStore preferences
  api.py, cli.py        web API and terminal runner
frontend/               React (Vite) UI
tests/                  59 offline tests
scripts/                live checks for the LLM and Jooble keys
samples/                two real runs: clear and ambiguous
docs/                   write-up, architecture, demo script, diagrams
Dockerfile, render.yaml one-service deployment
```

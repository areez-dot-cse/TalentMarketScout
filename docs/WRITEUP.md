# Talent Market Scout: write-up

**What it is.** A LangGraph agent that turns a hiring request such as *"Engineer, Texas"* into a short market brief: demand, pay, skills and how hard the hire is. It asks only what it must, fetches live job ads through tool calling, and every number in the brief is computed in Python from real ads. The live demo is at https://talent-market-scout-utdp.onrender.com, and the code is at https://github.com/areez-dot-cse/agent1.

## Architecture

The agent is one `StateGraph` with **9 nodes, 3 routing functions and 2 human pauses**:

`intake → (clarify ⇄ intake) → plan_search → review_plan → fetch_postings ⇄ broaden_search → analyse_batch (loop) → aggregate → write_brief`

- **State** is a typed `ScoutState` with Pydantic sub-models: the request, Q&A log, plan, postings, batch cursor, stats and brief. Logs and batch results accumulate through `add` reducers; every other field has one owning node.
- **Routing lives in the graph**, in three routers:
  - is the request clear?
  - are there enough ads, or should the search widen (at most twice)?
  - are there ads left to analyse?
- **The key decision: Python computes, the LLM writes.** The model reads requests, plans searches, tags each ad (relevance, level, skills) and writes the prose. Code computes every statistic, then hands the model numbered facts to cite. Code sets each finding's count and confidence (High ≥ 30 ads, Medium 10–29, Low < 10) and drops any finding that quotes a number not in the facts. That is what makes "every number traces back to real postings" true, rather than just hoped for. It also means a free open model (NVIDIA Nemotron 3.5 Super) is enough.
- **Scale:** ads are trimmed and packed into token-budgeted batches that run one after another, so 200+ ads never overflow the context window, and the brief prompt sees only aggregates. I chose sequential batches over parallel `Send`, because on a rate-limited free endpoint parallel calls only hit the limit sooner.

## Human-in-the-loop

- **Pause 1, `clarify`:** `interrupt()` with 1–3 questions when the role, location or level is missing or vague. The client resumes with `Command(resume=answers)` on the same `thread_id`, and the `MemorySaver` checkpointer restores the state. The answers go back to `intake`, so the **LLM re-checks every answer**: "a few years" is re-asked as "Junior, Mid, Senior or Lead?". Nothing expensive runs before `interrupt()`, because LangGraph re-runs the node on resume.
- **Experience level is required:** pay differs 2–3× across levels. This means the PDF's "Data Analyst, Bangalore" example pauses once to ask for the level.
- **Pause 2, `review_plan`:** the user approves or edits the search plan before any API quota is spent.
- **Memory:** a `SqliteStore` remembers preferences (currency) across runs.

## Failure modes (honest)

Running on live data exposed several failures that the offline tests could not. Each is now caught in code and covered by a test, but they show where the agent is weak:

- **The LLM invents things.**
  - Nemotron added a budget, openings and must-have skills that the user never gave.
  - It tagged SQL in 42 of 46 Bangalore ads when 7 mentioned it.
  - It merged hundreds of skills into "Software Development".
  - It counted employers and job titles as skills.

  Fix: code now keeps a detail or skill only if the user's words, or the ad's own text, contain it. A wrong reading that happens to match the text could still get through.
- **Thin data.** Jooble snippets are short, so in the Bangalore sample only 17 of 51 ads name any skill and none lists pay. The brief says so and declines to recommend a pay band or weak skills, but it cannot create evidence that isn't there.
- **Level is inferred.** Many ads state no level. They are kept and counted, so a "senior" brief can include some ads that were really mid-level.
- **Run-to-run variation.** Even at temperature 0.3, two runs can word findings differently, or include a borderline ad differently.
- **Data source and hosting.**
  - Adzuna's free plan is now 25 calls, so I switched to Jooble (one key per country, 100 calls a day). Only countries with a key can be searched.
  - Paused runs live in server memory, so a restart loses them; the UI explains this.

## What's next

1. **An evaluation set:** about 30 real requests with expected clarify decisions and hand-checked numbers, run on every change, to measure the LLM checks instead of trusting them.
2. **Richer evidence:** fetch the full ad text for better skill and level extraction, and add a second jobs source for coverage and cross-checks.
3. **Production state:** `PostgresSaver` and a Postgres store, so paused runs survive restarts; then server-sent events instead of polling, and authentication.
4. **Pay quality:** live exchange rates, and separate pay by level when adjacent levels are included.

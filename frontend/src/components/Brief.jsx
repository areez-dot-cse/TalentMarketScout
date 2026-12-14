// The final MarketBrief, rendered straight from its JSON.

function money(value, currency) {
  if (value == null) return "n/a";
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency, maximumFractionDigits: 0 }).format(value);
  } catch {
    return `${currency} ${Math.round(value).toLocaleString()}`;
  }
}

function download(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  a.click();
  URL.revokeObjectURL(url);
}

const TOPIC = { demand: "Demand", compensation: "Pay", skills: "Skills", competition: "Competition" };

const MEANING = {
  Favourable: "Should be easier to hire.",
  Competitive: "You will compete with other employers for the same people.",
  "Hard to fill": "Expect a long search or a higher offer.",
};

const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

export default function Brief({ brief, markdown }) {
  const rec = brief.recommendations;
  const band = rec.salary_band;
  const notes = brief.run_notes;
  const name = `brief-${slug(`${brief.seniority} ${brief.role} ${brief.location}`)}`;

  return (
    <article className="card brief">
      <div className="brief-head">
        <div>
          <h2>
            {brief.role} <span className="muted">· {brief.seniority} · {brief.location}</span>
          </h2>
          <p className="muted small">
            Based on {notes.postings_analysed} job ads · made {brief.generated_at}
          </p>
        </div>
        <div className="downloads">
          <button onClick={() => download(`${name}.json`, JSON.stringify(brief, null, 2), "application/json")}>
            JSON
          </button>
          {markdown && <button onClick={() => download(`${name}.md`, markdown, "text/markdown")}>Markdown</button>}
        </div>
      </div>

      {brief.degraded && (
        <p className="banner">
          The language model was unavailable, so this brief was built from the computed statistics only.
        </p>
      )}

      <div className={`outlook outlook-${slug(brief.hiring_outlook.rating)}`}>
        <span className="label">How hard is this hire?</span>
        <strong>{brief.hiring_outlook.rating}</strong>
        <span className="meaning">{MEANING[brief.hiring_outlook.rating]}</span>
        <span>{brief.hiring_outlook.reason}</span>
      </div>

      {brief.key_numbers?.length > 0 && (
        <div className="tiles">
          {brief.key_numbers.map((k) => (
            <div key={k.label} className="tile">
              <span className="tile-label">{k.label}</span>
              <strong className="tile-value">{k.value}</strong>
              {k.detail && <span className="tile-detail">{k.detail}</span>}
            </div>
          ))}
        </div>
      )}

      <p className="summary">{brief.summary}</p>

      <h3>Key findings</h3>
      <table className="insights">
        <tbody>
          {brief.insights.map((ins, i) => (
            <tr key={i} className={`topic-${ins.dimension}`}>
              <td className="topic">{TOPIC[ins.dimension] || ins.dimension}</td>
              <td className="finding">{ins.finding}</td>
              <td className="sure">
                <span className={`pill pill-${ins.confidence.toLowerCase()}`} title={`Based on ${ins.postings_behind} ads`}>
                  {ins.confidence}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">Confidence: High = based on 30 or more ads, Medium = 10 to 29, Low = fewer than 10.</p>

      <h3>Recommendations</h3>
      <dl className="recs">
        <dt>Job title</dt>
        <dd>{rec.job_title}</dd>
        <dt>Salary band</dt>
        <dd>
          {band.low != null ? (
            <>
              {money(band.low, band.currency)} – {money(band.high, band.currency)} a year{" "}
              <span className="muted small">({band.basis})</span>
            </>
          ) : (
            <span className="muted">Not recommended: {band.basis}</span>
          )}
          {brief.currency_note && <div className="muted small">{brief.currency_note}</div>}
        </dd>
        <dt>Lead with</dt>
        <dd>
          {rec.lead_skills.length ? (
            rec.lead_skills.map((s) => <span key={s} className="chip">{s}</span>)
          ) : (
            <span className="muted">No recommendation: too few ads name the same skill</span>
          )}
        </dd>
        {rec.rationale && (
          <>
            <dt>Why</dt>
            <dd>{rec.rationale}</dd>
          </>
        )}
      </dl>

      <details>
        <summary>How this brief was made</summary>
        <h4>Questions asked</h4>
        {notes.questions_and_answers.length ? (
          <ul>
            {notes.questions_and_answers.map((qa, i) => (
              <li key={i}>
                {qa.question} <strong>→ {qa.answer}</strong>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">None: the request was clear.</p>
        )}
        <p>
          <strong>Job ads:</strong> {notes.postings_fetched} found, {notes.postings_analysed} used (the rest were
          for other levels or different jobs)
        </p>
        <NoteList title="Search steps" items={notes.search_attempts} />
        <NoteList title="What we assumed" items={notes.assumptions} />
        {notes.errors?.length > 0 && (
          <details className="tech">
            <summary>Technical notes</summary>
            <NoteList title="Problems handled along the way" items={notes.errors} />
          </details>
        )}
      </details>

      {brief.evidence?.length > 0 && (
        <details>
          <summary>See all {brief.evidence.length} job ads behind these numbers</summary>
          <div className="scroll">
            <table className="evidence">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Company</th>
                  <th>Location</th>
                  <th>Posted</th>
                  <th>Salary listed</th>
                </tr>
              </thead>
              <tbody>
                {brief.evidence.map((e) => (
                  <tr key={e.id}>
                    <td>
                      {e.url ? (
                        <a href={e.url} target="_blank" rel="noreferrer">{e.title}</a>
                      ) : (
                        e.title
                      )}
                    </td>
                    <td>{e.company}</td>
                    <td>{e.location}</td>
                    <td>{e.created ? e.created.slice(0, 10) : "–"}</td>
                    <td>{e.salary || "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </article>
  );
}

function NoteList({ title, items }) {
  if (!items?.length) return null;
  return (
    <>
      <h4>{title}</h4>
      <ul>
        {items.map((x, i) => (
          <li key={i}>{x}</li>
        ))}
      </ul>
    </>
  );
}

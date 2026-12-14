// What the agent is doing, in plain words. The technical log stays one click away.

const NOW = {
  intake: "Reading your request",
  clarify: "Waiting for your answers",
  plan_search: "Planning the search",
  review_plan: "Waiting for you to check the plan",
  fetch_postings: "Searching job ads",
  broaden_search: "Widening the search",
  analyse_batch: "Reading the job ads",
  aggregate: "Working out the numbers",
  write_brief: "Writing your brief",
};

export default function StepLog({ progress, notes, current, status, reconnecting }) {
  const steps = progress || [];
  return (
    <div className="card steplog">
      <h2>Progress</h2>
      <ol>
        {steps.map((step, i) => (
          <li key={i}>{step}</li>
        ))}
        {status === "running" && (
          <li className="now">
            <span className="spinner" aria-hidden="true" />
            {reconnecting ? "Lost the connection to the server, trying again" : NOW[current] || "Working"}…
          </li>
        )}
      </ol>
      {status === "running" && steps.length === 0 && (
        <p className="muted small">This usually takes 1 to 3 minutes.</p>
      )}
      {notes?.length > 0 && (
        <details className="tech">
          <summary>Technical details</summary>
          <ol>
            {notes.map((note, i) => {
              const at = note.indexOf(": ");
              return (
                <li key={i}>
                  {at > 0 ? (
                    <>
                      <code>{note.slice(0, at)}</code> {note.slice(at + 2)}
                    </>
                  ) : (
                    note
                  )}
                </li>
              );
            })}
          </ol>
        </details>
      )}
    </div>
  );
}

const STEPS = [
  "Reads your request. If the job, the place or the experience level is unclear, it asks you up to 3 short questions.",
  "Shows you its search plan, so you can approve it or change it before anything is searched.",
  "Searches live job ads on Jooble. If it finds too few, it widens the search, at most twice.",
  "Reads the ads in small groups and notes each ad's experience level and the skills it names.",
  "Counts everything with plain maths, then writes a short brief. Every number links back to real ads.",
];

export default function HowItWorks() {
  return (
    <details className="card how">
      <summary>How it works</summary>
      <ol>
        {STEPS.map((text) => (
          <li key={text}>{text}</li>
        ))}
      </ol>
      <p className="muted small">
        Built with LangGraph, an open AI model (NVIDIA Nemotron) and the Jooble job-ads API. The AI writes the
        words; the numbers are counted by code.
      </p>
    </details>
  );
}

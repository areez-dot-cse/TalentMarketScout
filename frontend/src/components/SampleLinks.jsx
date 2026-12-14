// Pre-generated runs in samples/, viewable even when the free LLM quota is used up.
export const SAMPLES = [
  { folder: "clear_senior-data-analyst-bangalore", label: "Senior Data Analyst, Bangalore" },
  { folder: "ambiguous_engineer-texas", label: "Engineer, Texas (with questions)" },
];

export default function SampleLinks({ onSample }) {
  return (
    <p className="samples">
      Or see an example:{" "}
      {SAMPLES.map((s, i) => (
        <span key={s.folder}>
          {i > 0 && " · "}
          <button type="button" className="link" onClick={() => onSample(s.folder)}>
            {s.label}
          </button>
        </span>
      ))}
    </p>
  );
}

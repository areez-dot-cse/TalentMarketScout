import { useState } from "react";

// Pause #1: the graph is stopped at interrupt() until these answers come back.
export default function ClarifyCard({ pause, onAnswer, disabled }) {
  const [answers, setAnswers] = useState({});
  const ready = pause.questions.every((q) => (answers[q] || "").trim());

  function submit(e) {
    e.preventDefault();
    if (ready) onAnswer({ answers });
  }

  return (
    <form className="card pause" onSubmit={submit}>
      <h2>
        A few quick questions{pause.round > 1 && <span className="muted small"> (round {pause.round})</span>}
      </h2>
      {pause.why && <p className="muted">{pause.why}</p>}
      {pause.questions.map((q, i) => (
        <label key={q} className="question">
          <span>{q}</span>
          <input
            autoFocus={i === 0}
            value={answers[q] || ""}
            onChange={(e) => setAnswers({ ...answers, [q]: e.target.value })}
          />
        </label>
      ))}
      <button type="submit" className="primary" disabled={disabled || !ready}>
        Continue
      </button>
    </form>
  );
}

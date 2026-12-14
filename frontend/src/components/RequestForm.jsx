import { useState } from "react";

export default function RequestForm({ onSubmit, disabled }) {
  const [text, setText] = useState("");
  const [review, setReview] = useState(true);

  function submit(e) {
    e.preventDefault();
    if (text.trim().length >= 2) onSubmit(text.trim(), review);
  }

  return (
    <form className="card request" onSubmit={submit}>
      <label htmlFor="request" className="label-row">
        <span>What are you hiring for?</span>
        <span className="info" tabIndex={0} aria-describedby="suggestions">
          ⓘ
          <span role="tooltip" id="suggestions" className="tooltip">
            <strong>Try one of these</strong>
            <span>“Senior Data Analyst, Bangalore”: clear, runs straight through.</span>
            <span>“Engineer, Texas”: unclear, so it asks which kind, where and what level.</span>
            <span>You can also add a budget, the number of openings or must-have skills.</span>
          </span>
        </span>
      </label>
      <textarea
        id="request"
        rows={2}
        maxLength={400}
        placeholder="e.g. Senior Data Analyst, Bangalore"
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) submit(e);
        }}
      />
      <div className="form-row">
        <label className="check">
          <input type="checkbox" checked={review} onChange={(e) => setReview(e.target.checked)} />
          Let me check the search plan before it searches
        </label>
        <button type="submit" className="primary" disabled={disabled || text.trim().length < 2}>
          Get brief
        </button>
      </div>
    </form>
  );
}

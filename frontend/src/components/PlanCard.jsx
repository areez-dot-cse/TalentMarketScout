import { useState } from "react";

// Pause #2: approve the search plan as is, or edit it before any postings are fetched.
// `countries` are the ones this server has a Jooble key for.
export default function PlanCard({ plan, countries, onAnswer, disabled }) {
  const options = countries?.length ? countries : [plan.country];
  const [form, setForm] = useState({
    title_variants: plan.title_variants.join(", "),
    where: plan.where || "",
    max_days_old: plan.max_days_old,
    exclude_terms: (plan.exclude_terms || []).join(", "),
    country: plan.country,
  });
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });

  function edits() {
    const changed = {};
    if (form.title_variants !== plan.title_variants.join(", ")) changed.title_variants = form.title_variants;
    if (form.where !== (plan.where || "")) changed.where = form.where;
    if (Number(form.max_days_old) !== plan.max_days_old) changed.max_days_old = Number(form.max_days_old);
    if (form.exclude_terms !== (plan.exclude_terms || []).join(", ")) changed.exclude_terms = form.exclude_terms;
    if (form.country !== plan.country) changed.country = form.country;
    return changed;
  }

  function submit(e) {
    e.preventDefault();
    const changed = edits();
    onAnswer(Object.keys(changed).length ? { plan: changed } : { approved: true });
  }

  const edited = Object.keys(edits()).length > 0;

  return (
    <form className="card pause" onSubmit={submit}>
      <h2>Check the search plan</h2>
      <p className="muted">Nothing has been searched yet. Approve it, or change anything first.</p>
      <div className="plan-grid">
        <label className="wide">
          <span>Job titles to search for</span>
          <input value={form.title_variants} onChange={set("title_variants")} />
        </label>
        <label>
          <span>City or area (leave empty for the whole country)</span>
          <input value={form.where} onChange={set("where")} />
        </label>
        <label>
          <span>Country</span>
          <select value={form.country} onChange={set("country")}>
            {options.map((c) => (
              <option key={c} value={c}>{c.toUpperCase()}</option>
            ))}
          </select>
        </label>
        <label>
          <span>Only ads from the last … days</span>
          <input type="number" min={1} max={365} value={form.max_days_old} onChange={set("max_days_old")} />
        </label>
        <label>
          <span>Skip ads with these words in the title</span>
          <input value={form.exclude_terms} onChange={set("exclude_terms")} />
        </label>
      </div>
      <button type="submit" className="primary" disabled={disabled}>
        {edited ? "Search with my changes" : "Looks good, search"}
      </button>
    </form>
  );
}

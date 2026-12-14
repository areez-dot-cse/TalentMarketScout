import { useEffect, useRef, useState } from "react";
import { getRun, loadSample, resumeRun, startRun, userId } from "./api.js";
import RequestForm from "./components/RequestForm.jsx";
import StepLog from "./components/StepLog.jsx";
import ClarifyCard from "./components/ClarifyCard.jsx";
import PlanCard from "./components/PlanCard.jsx";
import Brief from "./components/Brief.jsx";
import HowItWorks from "./components/HowItWorks.jsx";
import SampleLinks from "./components/SampleLinks.jsx";

const POLL_MS = 1500;
const RETRY_MS = 3000;
const MAX_RETRIES = 5; // about 15 seconds of retrying before giving up on a lost connection

export default function App() {
  const [run, setRun] = useState(null);
  const [sample, setSample] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const timer = useRef(null);
  const failures = useRef(0);
  const latestRun = useRef(null); // poll() runs from timers, so it reads the run through a ref
  useEffect(() => {
    latestRun.current = run;
  }, [run]);

  // Keep the run id in the URL so a refresh does not lose the run.
  useEffect(() => {
    const id = new URLSearchParams(location.hash.slice(1)).get("run");
    if (id) poll(id);
    return () => clearTimeout(timer.current);
  }, []);

  async function poll(id) {
    clearTimeout(timer.current);
    try {
      const next = await getRun(id);
      failures.current = 0;
      setReconnecting(false);
      setRun(next);
      if (next.status === "running") timer.current = setTimeout(() => poll(id), POLL_MS);
    } catch (e) {
      // A dropped connection gets a few retries; a run the server no longer knows is gone for good.
      if (e.offline && failures.current < MAX_RETRIES) {
        failures.current += 1;
        setReconnecting(true);
        timer.current = setTimeout(() => poll(id), RETRY_MS);
        return;
      }
      failures.current = 0;
      setReconnecting(false);
      history.replaceState(null, "", location.pathname);
      const message = e.status === 404
        ? "The server restarted, and runs in progress live in its memory, so this one was lost. Please run the request again."
        : e.message;
      if (latestRun.current) setRun({ ...latestRun.current, status: "error", error: message, current: null });
      else setError(message);
    }
  }

  async function submit(request, reviewPlan) {
    reset();
    setBusy(true);
    try {
      const created = await startRun(request, userId(), reviewPlan);
      history.replaceState(null, "", `#run=${created.id}`);
      setRun(created);
      timer.current = setTimeout(() => poll(created.id), POLL_MS);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function answer(payload) {
    setBusy(true);
    try {
      setRun(await resumeRun(run.id, payload));
      timer.current = setTimeout(() => poll(run.id), POLL_MS);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function openSample(folder) {
    reset();
    try {
      setSample(await loadSample(folder));
    } catch {
      setError("That sample is not available on this server yet. See the samples/ folder in the repository.");
    }
  }

  function reset() {
    clearTimeout(timer.current);
    failures.current = 0;
    setReconnecting(false);
    setRun(null);
    setSample(null);
    setError("");
    history.replaceState(null, "", location.pathname);
  }

  const pause = run?.status === "needs_input" ? run.pause : null;

  return (
    <main>
      <header>
        <h1>Talent Market Scout</h1>
        <p className="lede">
          Tell it the job you are hiring for. It asks only what it needs, searches live job ads on Jooble, and
          gives you a short brief on demand, pay and skills. Every number comes from real ads.
        </p>
      </header>

      <RequestForm onSubmit={submit} disabled={busy || run?.status === "running"} />

      {error && (
        <div className="card error" role="alert">
          <strong>Something went wrong.</strong> {error}
        </div>
      )}

      {run && (
        <section className="run">
          <div className="run-head">
            <span className="muted">Request</span> <strong>{run.request}</strong>
            <button className="link" onClick={reset}>New request</button>
          </div>
          <StepLog progress={run.progress} notes={run.notes} current={run.current} status={run.status}
                   reconnecting={reconnecting} />
          {pause?.type === "clarify" && <ClarifyCard pause={pause} onAnswer={answer} disabled={busy} />}
          {pause?.type === "plan_review" && <PlanCard plan={pause.plan} countries={pause.countries} onAnswer={answer} disabled={busy} />}
          {run.status === "error" && (
            <div className="card error" role="alert">
              <strong>The run stopped.</strong> {run.error}
              <SampleLinks onSample={openSample} />
            </div>
          )}
          {run.status === "done" && run.brief && <Brief brief={run.brief} markdown={run.markdown} />}
        </section>
      )}

      {sample && (
        <section className="run">
          <div className="run-head">
            <span className="muted">Example brief (made earlier)</span>
            <button className="link" onClick={reset}>Close</button>
          </div>
          <Brief brief={sample.brief} markdown={sample.markdown} />
        </section>
      )}

      <HowItWorks />
    </main>
  );
}

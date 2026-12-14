// Thin wrapper around the FastAPI endpoints.

// Errors carry `status` (HTTP code) or `offline` (the server could not be reached at all).
async function call(path, options = {}) {
  let res;
  try {
    res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  } catch {
    throw Object.assign(new Error("Can't reach the server. It may be restarting or waking up; try again in a minute."), {
      offline: true,
    });
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(body.detail || `Request failed (${res.status})`), { status: res.status });
  return body;
}

export const startRun = (request, userId, reviewPlan) =>
  call("/api/runs", {
    method: "POST",
    body: JSON.stringify({ request, user_id: userId, review_plan: reviewPlan }),
  });

export const getRun = (id) => call(`/api/runs/${id}`);

export const resumeRun = (id, payload) =>
  call(`/api/runs/${id}/resume`, { method: "POST", body: JSON.stringify({ payload }) });

export async function loadSample(folder) {
  const [brief, markdown] = await Promise.all([
    fetch(`/samples/${folder}/brief.json`).then((r) => (r.ok ? r.json() : Promise.reject())),
    fetch(`/samples/${folder}/brief.md`).then((r) => (r.ok ? r.text() : "")),
  ]);
  return { brief, markdown };
}

// An anonymous id kept in this browser, so remembered preferences (currency) follow the user.
export function userId() {
  let id = localStorage.getItem("scout_user_id");
  if (!id) {
    id = crypto.randomUUID();
    localStorage.setItem("scout_user_id", id);
  }
  return id;
}
